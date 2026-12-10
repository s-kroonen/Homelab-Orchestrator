"""Infrastructure inspection — connectivity checks, guests, snapshots — plus
one manual mutating action: node power.

Deliberately separate from ``/healthz``: those report on *the orchestrator*, these report on
what it can see of Proxmox and PBS. An unreachable Proxmox is not an
orchestrator health problem.

``POST /nodes/{name}/power`` is the one write in this module: a manual,
admin-triggered power action straight through ``adapters.power`` (wake/
power_off/restart), not the wake pipeline. See :func:`node_power_action`.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session, select

from orchestrator.adapters.errors import AdapterError, AdapterUnreachable
from orchestrator.audit import log as audit
from orchestrator.connectors.ownership import nodes_of, proxmox_for_node, proxmox_of
from orchestrator.db.models import BackupPolicy, BackupRecord, Node, Service, ServiceState
from orchestrator.domain.enums import GuestKind, PowerState
from orchestrator.registry.tree import TreeIndex
from orchestrator.web.auth import CurrentAdmin, require_admin
from orchestrator.web.deps import AdaptersDep, SessionDep, SettingsDep

router = APIRouter(prefix="/api/infra", tags=["infra"], dependencies=[Depends(require_admin)])


async def _probe(label: str, coro: Any) -> dict[str, Any]:
    """Run a connectivity check, mapping the adapter error hierarchy onto a
    machine-readable reachability verdict."""
    try:
        result = await coro
    except AdapterUnreachable as exc:
        return {"target": label, "reachable": False, "error": str(exc), "kind": "unreachable"}
    except AdapterError as exc:
        # A response came back — not a good one. Reachable but refusing.
        return {
            "target": label,
            "reachable": True,
            "ok": False,
            "error": str(exc),
            "kind": type(exc).__name__,
        }
    return {"target": label, "reachable": True, "ok": True, "result": result}


async def power_checks(session: Session, adapters: Any) -> list[dict[str, Any]]:
    """The power manager's own connectivity check plus one row per node's
    ``power_mgr_target``, in the shape :func:`_probe` produces."""
    nodes = session.exec(select(Node).order_by(Node.name)).all()
    targets = sorted({n.power_mgr_target.strip() for n in nodes if n.power_mgr_target.strip()})
    try:
        result = await asyncio.wait_for(adapters.power.check(targets), _POWER_CHECK_TIMEOUT_S)
    except TimeoutError:
        return [
            {
                "target": "power_manager",
                "reachable": False,
                "error": "the power manager did not answer",
                "kind": "unreachable",
            }
        ]
    except AdapterError as exc:
        return [
            {
                "target": "power_manager",
                "reachable": False,
                "error": str(exc),
                "kind": "unreachable",
            }
        ]

    if not result.connected:
        return [
            {
                "target": "power_manager",
                "reachable": False,
                "error": result.detail,
                "kind": "unreachable",
            }
        ]
    rows: list[dict[str, Any]] = [
        {
            "target": "power_manager",
            "reachable": True,
            "ok": True,
            "result": {"detail": result.detail, "endpoint": result.endpoint},
        }
    ]
    by_node = {n.power_mgr_target.strip(): n.name for n in nodes}
    for t in result.targets:
        label = f"power:{t.target} ({by_node.get(t.target, '?')})"
        if t.online:
            state = t.state.value if t.state else "unknown"
            rows.append(
                {
                    "target": label,
                    "reachable": True,
                    "ok": True,
                    "result": {"detail": f"online, power state {state}"},
                }
            )
        else:
            why = (
                "reports offline in the power manager"
                if t.online is False
                else (t.detail or "the power manager never reported this target")
            )
            rows.append({"target": label, "reachable": False, "error": why, "kind": "unreachable"})
    return rows


async def portainer_checks(adapters: Any) -> list[dict[str, Any]]:
    """Portainer's own check (reachable, key accepted, version) plus one row per Docker
    environment it manages. Empty when Portainer is not configured: it is optional."""
    adapter = getattr(adapters, "portainer", None)
    if adapter is None or not adapter.configured:
        return []
    check = await adapter.check()
    if not check.ok:
        return [
            {
                "target": "portainer",
                "reachable": check.reachable,
                "error": check.detail,
                "kind": "unreachable" if not check.reachable else "refused",
            }
        ]
    rows: list[dict[str, Any]] = [
        {"target": "portainer", "reachable": True, "ok": True, "result": {"detail": check.detail}}
    ]
    try:
        envs = await adapter.list_environments()
    except AdapterError as exc:
        return [
            *rows,
            {
                "target": "portainer:environments",
                "reachable": False,
                "error": str(exc),
                "kind": "unreachable",
            },
        ]
    for env in envs:
        label = f"portainer:env {env.id} ({env.name})"
        if env.status == "down":
            rows.append(
                {
                    "target": label,
                    "reachable": False,
                    "error": "Portainer reports this environment as down",
                    "kind": "unreachable",
                }
            )
        else:
            running = f", {env.running} running" if env.running is not None else ""
            rows.append(
                {
                    "target": label,
                    "reachable": True,
                    "ok": True,
                    "result": {"detail": f"{env.type}, {env.status}{running}"},
                }
            )
    return rows


#: Bounds the whole power check (the MQTT adapter waits on its own too).
_POWER_CHECK_TIMEOUT_S = 15.0


async def node_checks(session: Session, adapters: Any) -> list[dict[str, Any]]:
    """One connectivity row per node that has an address: its own Proxmox API."""
    nodes = [n for n in session.exec(select(Node).order_by(Node.name)).all() if n.address.strip()]
    views = await asyncio.gather(*(node_health_view(adapters, n) for n in nodes))
    rows: list[dict[str, Any]] = []
    for node, v in zip(nodes, views, strict=True):
        label = f"node:{node.name} ({node.address})"
        if v.get("reachable"):
            bits = [f"Proxmox {v.get('version') or '?'}", f"{v.get('latency_ms')} ms"]
            if v.get("uptime_s") is not None:
                bits.append(f"up {int(v['uptime_s']) // 3600}h")
            rows.append(
                {
                    "target": label,
                    "reachable": True,
                    "ok": True,
                    "result": {"detail": ", ".join(bits)},
                }
            )
        else:
            rows.append(
                {
                    "target": label,
                    "reachable": False,
                    "error": v.get("error") or "no answer",
                    "kind": "unreachable",
                }
            )
    return rows


@router.get("/status")
async def infra_status(
    adapters: AdaptersDep, settings: SettingsDep, session: SessionDep
) -> dict[str, Any]:
    """One call that answers 'can I reach everything?' — what to run first."""
    pve = await _probe("proxmox", adapters.proxmox.version())
    if pve.get("ok"):
        pve["result"] = {"version": pve["result"].version, "release": pve["result"].release}

    pbs = await _probe("pbs", adapters.pbs.version())
    if pbs.get("ok"):
        pbs["result"] = {"version": pbs["result"].version, "release": pbs["result"].release}

    datastore = await _probe("pbs_datastore", adapters.pbs.datastore_status(settings.pbs_datastore))
    if datastore.get("ok"):
        ds = datastore["result"]
        datastore["result"] = {
            "name": ds.name,
            "total_bytes": ds.total_bytes,
            "used_bytes": ds.used_bytes,
            "available_bytes": ds.available_bytes,
            "used_fraction": round(ds.used_fraction, 4),
        }

    return {
        "dry_run": settings.dry_run,
        "pve_backup_storage": settings.pve_backup_storage,
        "pbs_datastore": settings.pbs_datastore,
        "checks": [
            pve,
            pbs,
            datastore,
            *await node_checks(session, adapters),
            *await power_checks(session, adapters),
            *await portainer_checks(adapters),
            *await proxy_checks(adapters),
        ],
    }


async def proxy_checks(adapters: Any) -> list[dict[str, Any]]:
    """One row per proxy: can it list its routes? When it cannot, why - naming the config
    file it cannot open or parse (one such file makes Traefik Manager list nothing)."""
    rows: list[dict[str, Any]] = []
    ids = adapters.proxy_ids() if hasattr(adapters, "proxy_ids") else []
    for ident in ids or [""]:
        proxy = adapters.with_proxy(ident).proxy if ident else adapters.proxy
        if not getattr(proxy, "IMPLEMENTED", True) or not _proxy_configured(proxy):
            continue
        target = f"proxy:{ident}" if ident else "proxy"
        routes = await proxy.list_routes()
        if routes is not None:
            rows.append(
                {"target": target, "reachable": True, "ok": True, "result": {"routes": len(routes)}}
            )
            continue
        files = await proxy.unreadable_files()
        rows.append(
            {
                "target": target,
                "reachable": files is not None,
                "error": getattr(proxy, "read_error", None) or "could not list its routes",
                "kind": "unreadable" if files else "unreachable",
                **({"unreadable_files": files} if files else {}),
            }
        )
    return rows


def _proxy_configured(proxy: Any) -> bool:
    settings = getattr(proxy, "_settings", None)
    return settings is None or bool(getattr(settings, "traefik_manager_url", "x").strip())


class NodePowerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["wake", "power_off", "restart"]
    #: Only meaningful for power_off/restart, matching ``PowerAdapter``'s own
    #: semantics exactly (see ``orchestrator/adapters/power/base.py``):
    #: False (default) asks for a graceful action, True skips straight to an
    #: immediate power cut / full power-cycle. Ignored for "wake".
    force: bool = False


#: A power manager that never answers must not stall the dashboard.
_POWER_STATUS_TIMEOUT_S = 4.0


def combined_node_state(
    power: PowerState | None, proxmox_online: bool | None, reachable: bool | None = None
) -> str:
    """One word for the dashboard: ``on`` / ``off`` / ``booting`` /
    ``stopping`` / ``unknown``. Proxmox seeing the node online wins (it is
    serving the API at this moment); otherwise the power manager's own view; a
    node Proxmox reports offline with no power-manager answer counts as off.
    ``reachable`` is the node's own API answering, which also proves it is on."""
    if proxmox_online or reachable:
        return "on"
    if power in (PowerState.ON, PowerState.OFF, PowerState.BOOTING, PowerState.STOPPING):
        return power.value
    if proxmox_online is False:
        return "off"
    return "unknown"


async def node_health_view(adapters: Any, node: Node) -> dict[str, Any]:
    """The node's own Proxmox API, asked directly at ``node.address``. Always a
    dict: ``checked`` False when there is no address to ask."""
    if not node.address.strip():
        return {"checked": False, "reachable": None, "error": "no address set"}
    try:
        h = await asyncio.wait_for(
            proxmox_of(adapters, node.source_id).node_health(node.name, node.address),
            _NODE_HEALTH_TIMEOUT_S,
        )
    except TimeoutError:
        return {"checked": True, "reachable": False, "error": "no answer in time"}
    except Exception as exc:
        return {"checked": True, "reachable": False, "error": str(exc)}
    return {
        "checked": True,
        "reachable": h.reachable,
        "latency_ms": h.latency_ms,
        "version": h.version,
        "uptime_s": h.uptime_s,
        "cpu": h.cpu,
        "memory_used": h.memory_used,
        "memory_total": h.memory_total,
        "error": h.error,
    }


#: Per node; the dashboard asks for all of them at once.
_NODE_HEALTH_TIMEOUT_S = 10.0


@router.post("/nodes/{name}/check")
async def check_node(name: str, session: SessionDep, adapters: AdaptersDep) -> dict[str, Any]:
    """Health-check one node through its own Proxmox API."""
    node = session.exec(select(Node).where(Node.name == name)).one_or_none()
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no node named {name!r}")
    return {"node": node.name, "address": node.address, **await node_health_view(adapters, node)}


@router.post("/nodes/fill-addresses")
async def fill_node_addresses(
    session: SessionDep, adapters: AdaptersDep, settings: SettingsDep, admin: CurrentAdmin
) -> dict[str, Any]:
    """Fill blank node addresses from Proxmox: the node the setup talks to
    (``PROXMOX_HOST``) gets that host, the others the IP the cluster lists for
    them. Addresses already set (by hand) are never overwritten."""
    try:
        cluster = await adapters.proxmox.cluster_status()
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    from orchestrator.registry.node_addresses import fill_from_cluster

    filled, skipped = fill_from_cluster(session, cluster, settings, actor=admin.username)
    session.commit()
    return {"filled": filled, "skipped": skipped}


@router.get("/nodes/status")
async def nodes_status(
    session: SessionDep, adapters: AdaptersDep, source: str | None = None
) -> dict[str, Any]:
    """Live power state of every node (or one Proxmox source's): the power manager's report
    (when the node has a power target) and whether its cluster sees it online. Read-only,
    never raises for one unreachable cluster - its nodes read ``None``."""
    nodes = (
        nodes_of(session, source)
        if source
        else list(session.exec(select(Node).order_by(Node.name)).all())
    )

    # each cluster is asked once, for the nodes it owns
    proxmox_error: str | None = None
    online: dict[str, bool] = {}
    failed: set[str] = set()
    for owner in sorted({n.source_id for n in nodes}):
        try:
            cluster = await proxmox_of(adapters, owner).cluster_status()
            online |= {n.name: n.online for n in cluster.nodes}
        except Exception as exc:  # unreachable cluster: report it, keep the power view
            proxmox_error = str(exc)
            failed.add(owner)

    async def power_of(node: Node) -> tuple[PowerState | None, str | None]:
        if not node.power_mgr_target.strip():
            return None, "no power target"
        try:
            report = await asyncio.wait_for(
                adapters.power.get_status(node.power_mgr_target), _POWER_STATUS_TIMEOUT_S
            )
        except TimeoutError:
            return None, "power manager did not answer"
        except Exception as exc:
            return None, str(exc)
        return report.state, report.detail

    reports = await asyncio.gather(*(power_of(n) for n in nodes))
    healths = await asyncio.gather(*(node_health_view(adapters, n) for n in nodes))
    out = []
    for node, (power, detail), health in zip(nodes, reports, healths, strict=True):
        pve = online.get(node.name) if node.source_id not in failed else None
        out.append(
            {
                "name": node.name,
                "always_on": node.always_on,
                "address": node.address,
                "power": power.value if power else None,
                "power_detail": detail,
                "proxmox_online": pve,
                "health": health,
                "state": combined_node_state(power, pve, health.get("reachable")),
            }
        )
    return {"nodes": out, "proxmox_error": proxmox_error}


@router.post("/nodes/{name}/power")
async def node_power_action(
    name: str,
    body: NodePowerIn,
    session: SessionDep,
    adapters: AdaptersDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    """Manual, admin-triggered power action on a ``Node``, via
    ``adapters.power`` directly.

    Deliberately NOT the wake pipeline — no guest start, no health wait, no
    hold asserted. This is a genuinely destructive action for power_off/
    restart (cutting power to a physical/VM host); the dashboard button
    gates those two behind a ``confirm()`` dialog that spells out exactly
    what ``force=true`` means. ``wake`` is harmless and unconditional in the
    UI too.
    """
    return await apply_node_power(
        session, adapters, admin.username, name, body.action, force=body.force
    )


async def apply_node_power(
    session: Session, adapters: Any, actor: str, name: str, action: str, *, force: bool = False
) -> dict[str, Any]:
    """:func:`node_power_action`, callable (reused by ``POST /api/bulk/nodes``)."""
    node = session.exec(select(Node).where(Node.name == name)).one_or_none()
    if node is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no node named {name!r}")

    reason = f"manual dashboard action by {actor}"
    try:
        if action == "wake":
            await adapters.power.wake(node.power_mgr_target, reason=reason)
        elif action == "power_off":
            await adapters.power.power_off(node.power_mgr_target, reason=reason, force=force)
        elif action == "restart":
            await adapters.power.restart(node.power_mgr_target, reason=reason, force=force)
        else:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown power action {action!r}")
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    audit.record(
        session,
        actor=actor,
        action="node.power_action",
        target=f"node:{node.name}",
        details={"action": action, "force": force},
    )
    session.commit()
    return {"status": "ok", "node": node.name, "action": action, "force": force}


def _service_for_guest(session: Session, node: str, vmid: int) -> Service | None:
    """The registered service running guest ``vmid`` on ``node``, if any."""
    row = session.exec(select(Node).where(Node.name == node)).one_or_none()
    if row is None:
        return None
    return session.exec(
        select(Service).where(Service.node_id == row.id, Service.guest_id == vmid)
    ).first()


#: How old the copy of a node's boot settings may be before listing the guests reads them again.
_BOOT_FRESH_S = 600


def _boot_view(row: Any, slot: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "onboot": row.onboot,
        "order": row.order,
        "up_s": row.up_s,
        "down_s": row.down_s,
        "read_at": row.read_at.isoformat() if row.read_at else None,
        "position": slot.position if slot else None,
        "starts_after_s": slot.starts_after_s if slot else None,
    }


@router.get("/proxmox/guests")
async def list_guests(
    adapters: AdaptersDep,
    session: SessionDep,
    node: str | None = None,
    source: str | None = None,
) -> list[dict[str, Any]]:
    """Every guest a Proxmox lists (``source``: that one; blank: the default), with the service
    it is (if any) and its boot settings: start at boot, order, and where it falls in its node's
    boot sequence. The boot settings of a node that is on are read again when the kept copy is
    older than ten minutes."""
    proxmox = proxmox_of(adapters, source or "")
    guests = await proxmox.list_guests(node)
    await _refresh_boot(session, proxmox, guests)
    from orchestrator.guests import store as guest_store
    from orchestrator.guests import view as guest_view
    from orchestrator.health import disks as disks_mod
    from orchestrator.registry import boot as boot_mod

    nodes = {n.name: n for n in session.exec(select(Node)).all()}
    slots = {name: {s.vmid: s for s in boot_mod.sequence(session, n)} for name, n in nodes.items()}
    disk_rows = disks_mod.by_guest(disks_mod.load(session))
    readings = guest_store.by_key(session)
    out = []
    for g in guests:
        svc = _service_for_guest(session, g.node, g.vmid)
        out.append(
            {
                "node": g.node,
                "vmid": g.vmid,
                "kind": g.kind.value,
                "name": g.name,
                "status": g.status,
                # Registered as a service? Power actions then go through the
                # service's own endpoint (and its mid-backup guardrail).
                "service_slug": svc.slug if svc else None,
                "boot": _boot_view(
                    boot_mod.setting_for(session, g.node, g.vmid), slots.get(g.node, {}).get(g.vmid)
                ),
                # The last health cycle's disk check (health/disks.py); None = not checked yet.
                "disk": _disk_view(disk_rows.get(f"{g.node}/{g.vmid}")),
                # What its guest agent last reported (guests/): state, address, sign-ins.
                "agent": guest_view.summary(
                    readings.get(f"{g.node}/{g.vmid}"), _fallback_address(session, svc)
                ),
            }
        )
    return out


def _fallback_address(session: Session, svc: Service | None) -> dict[str, str] | None:
    """The address the guest's service has when its agent gave none (ARP, DHCP, manual)."""
    if svc is None or svc.id is None:
        return None
    from orchestrator.guests.view import ADDRESS_SOURCES
    from orchestrator.ipdiscovery.discovery import effective_ip

    ip, source = effective_ip(svc, session.get(ServiceState, svc.id))
    if not ip:
        return None
    return {"ip": ip, "source": source, "source_label": ADDRESS_SOURCES.get(source, source)}


def _guest_detail(session: Session, node: str, vmid: int) -> dict[str, Any]:
    from orchestrator.guests import store as guest_store
    from orchestrator.guests import view as guest_view
    from orchestrator.health import disks as disks_mod
    from orchestrator.registry import boot as boot_mod

    key = f"{node}/{vmid}"
    facts = guest_store.load_by_key(session, key)
    svc = _service_for_guest(session, node, vmid)
    row = session.exec(select(Node).where(Node.name == node)).one_or_none()
    slot = (
        next((x for x in boot_mod.sequence(session, row) if x.vmid == vmid), None)
        if row is not None
        else None
    )
    out = guest_view.detail(facts, _fallback_address(session, svc))
    out.update(
        {
            "node": node,
            "vmid": vmid,
            "key": key,
            "name": facts.name if facts else "",
            "kind": facts.kind if facts else "",
            "running": facts.running if facts else None,
            "service_slug": svc.slug if svc else None,
            "disk": _disk_view(disks_mod.by_guest(disks_mod.load(session)).get(key)),
            # The source's own section of the drawer.
            "proxmox": {
                "boot": _boot_view(boot_mod.setting_for(session, node, vmid), slot),
                "freeze_on_backup": facts.freeze_on_backup if facts else None,
            },
        }
    )
    return out


@router.get("/proxmox/guests/{node}/{vmid}/agent")
async def guest_agent(node: str, vmid: int, session: SessionDep) -> dict[str, Any]:
    """Everything known about one guest from inside it, and what is missing to know more
    (its setup steps). From the last reading; nothing is asked here."""
    return _guest_detail(session, node, vmid)


#: Read now: at most once per this many seconds per guest.
_READ_NOW_EVERY_S = 30.0
_read_now_at: dict[str, float] = {}


@router.post("/proxmox/guests/{node}/{vmid}/agent/read")
async def guest_agent_read(
    node: str,
    vmid: int,
    session: SessionDep,
    adapters: AdaptersDep,
    settings: SettingsDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    """Read one guest's agent at once (*Read now*): read-only, like every agent call, and at most
    once per 30 s per guest. Its service's address follows from the new reading."""
    import time

    from orchestrator.guests import runner
    from orchestrator.ipdiscovery.discovery import IpDiscoverer

    key = f"{node}/{vmid}"
    now = time.monotonic()
    last = _read_now_at.get(key)
    if last is not None and now - last < _READ_NOW_EVERY_S:
        wait = int(_READ_NOW_EVERY_S - (now - last)) + 1
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, f"read a moment ago: read again in {wait} s"
        )
    _read_now_at[key] = now
    proxmox = proxmox_for_node(session, adapters, node)
    try:
        guest = next((g for g in await proxmox.list_guests(node) if g.vmid == vmid), None)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Proxmox: {exc}") from exc
    if guest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no guest {vmid} on {node}")
    await runner.read_now(proxmox, settings, guest)
    svc = _service_for_guest(session, node, vmid)
    if svc is not None and svc.parent_id is None:
        session.expire_all()
        await IpDiscoverer(settings=settings, proxmox=proxmox).discover(
            session, svc, actor=admin.username
        )
    session.expire_all()
    return _guest_detail(session, node, vmid)


def _disk_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    keep = ("state", "filesystems", "worst", "source", "error", "at")
    return {k: row.get(k) for k in keep}


@router.get("/disks")
async def disk_usage(session: SessionDep, node: str | None = None) -> dict[str, Any]:
    """The last disk check of every guest, fullest first (health/disks.py)."""
    from orchestrator.health import disks as disks_mod

    snapshot = disks_mod.load(session)
    if snapshot is None:
        return {"at": None, "guests": [], "note": "not checked yet: the next health cycle does"}
    return _disk_listing(snapshot, node)


def _disk_listing(snapshot: dict[str, Any], node: str | None) -> dict[str, Any]:
    rank = {"full": 0, "low": 1, "ok": 2, "unmeasured": 3, "off": 4}
    guests = [g for g in snapshot.get("guests", []) if node is None or g.get("node") == node]
    guests.sort(
        key=lambda g: (rank.get(g.get("state", ""), 9), -((g.get("worst") or {}).get("percent", 0)))
    )
    return {**snapshot, "guests": guests}


@router.post("/disks/check")
async def check_disks_now(
    session: SessionDep, adapters: AdaptersDep, settings: SettingsDep, node: str | None = None
) -> dict[str, Any]:
    """Read every running guest's disks at once and keep the result. It is announced on the next
    health cycle, like any other change."""
    from orchestrator.health import disks as disks_mod

    previous = disks_mod.previous_states(session)
    try:
        status_ = await disks_mod.check_disks(adapters.proxmox, settings, previous=previous)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Proxmox: {exc}") from exc
    disks_mod.save(session, status_)
    session.commit()
    return _disk_listing(status_.as_dict(), node)


async def _refresh_boot(session: Session, proxmox: Any, guests: list[Any]) -> None:
    """Read the boot settings again for each online node whose copy is stale. Never raises."""
    from datetime import UTC, datetime

    from orchestrator.db.models import NodeState
    from orchestrator.registry import boot as boot_mod

    try:
        cluster = await proxmox.cluster_status()
    except AdapterError:
        return
    online = {n.name for n in cluster.nodes if n.online}
    now = datetime.now(UTC)
    for node in session.exec(select(Node)).all():
        if node.name not in online:
            continue
        state = session.get(NodeState, node.id) if node.id is not None else None
        read = state.boot_read_at if state else None
        if (
            read is not None
            and (now - (read if read.tzinfo else read.replace(tzinfo=UTC))).total_seconds()
            < _BOOT_FRESH_S
        ):
            continue
        await boot_mod.refresh_node(
            session, proxmox, node, [g for g in guests if g.node == node.name]
        )


class GuestBootIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    onboot: bool
    order: int | None = None
    up_s: int | None = None
    down_s: int | None = None


@router.put("/guests/{node}/{vmid}/boot")
async def set_guest_boot(
    node: str,
    vmid: int,
    body: GuestBootIn,
    session: SessionDep,
    adapters: AdaptersDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    """Change a guest's *Start at boot* and *Start/Shutdown order* in Proxmox (its node must be
    on), and keep the copy. Audited as ``infra.guest_boot``."""
    from orchestrator.adapters.proxmox.base import GuestBoot
    from orchestrator.registry import boot as boot_mod

    for name, value in (("order", body.order), ("up_s", body.up_s), ("down_s", body.down_s)):
        if value is not None and value < 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{name} cannot be negative")
    proxmox = proxmox_for_node(session, adapters, node)
    try:
        guests = await proxmox.list_guests(node)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    guest = next((g for g in guests if g.vmid == vmid and g.node == node), None)
    if guest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no guest {vmid} on node {node!r}")
    boot = GuestBoot(onboot=body.onboot, order=body.order, up_s=body.up_s, down_s=body.down_s)
    try:
        await proxmox.set_guest_boot(node, vmid, guest.kind, boot)
    except AdapterError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Proxmox did not take it ({exc}). A guest's settings can only be changed while "
            "its node is on.",
        ) from exc
    boot_mod.store(session, node, vmid, boot)
    audit.record(
        session,
        actor=admin.username,
        action="infra.guest_boot",
        target=f"guest:{node}/{vmid}",
        details={"onboot": boot.onboot, "startup": boot.startup, "name": guest.name},
    )
    session.commit()
    node_row = session.exec(select(Node).where(Node.name == node)).one_or_none()
    slot = (
        next((x for x in boot_mod.sequence(session, node_row) if x.vmid == vmid), None)
        if node_row
        else None
    )
    return {
        "node": node,
        "vmid": vmid,
        "boot": _boot_view(boot_mod.setting_for(session, node, vmid), slot),
    }


class GuestPowerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["start", "stop"]


@router.post("/guests/{node}/{vmid}/power")
async def guest_power_action(
    node: str,
    vmid: int,
    body: GuestPowerIn,
    session: SessionDep,
    adapters: AdaptersDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    """Raw start/stop of any Proxmox guest, registered or not - the guests
    page's Start/Stop. A guest that IS a registered service is handed to
    ``POST /api/services/{slug}/guest/power``'s code path instead, so its
    "never stop mid-backup" guardrail and audit entry still apply. Otherwise
    ``adapters.proxmox.start_guest``/``stop_guest`` straight through (graceful
    shutdown for stop), audited as ``infra.guest_power_action``."""
    from orchestrator.web.routers.dashboard import guest_power_for_service

    svc = _service_for_guest(session, node, vmid)
    if svc is not None and svc.guest_id == vmid and svc.guest_kind is not GuestKind.NONE:
        return await guest_power_for_service(
            session, adapters, admin.username, svc.slug, body.action
        )

    proxmox = proxmox_for_node(session, adapters, node)
    try:
        guests = await proxmox.list_guests(node)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    guest = next((g for g in guests if g.vmid == vmid and g.node == node), None)
    if guest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no guest {vmid} on node {node!r}")
    try:
        if body.action == "start":
            handle = await proxmox.start_guest(node, vmid, guest.kind)
        else:
            handle = await proxmox.stop_guest(node, vmid, guest.kind)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    audit.record(
        session,
        actor=admin.username,
        action="infra.guest_power_action",
        target=f"guest:{node}/{vmid}",
        details={
            "action": body.action,
            "node": node,
            "vmid": vmid,
            "guest_kind": guest.kind.value,
            "name": guest.name,
            "upid": handle.upid,
        },
    )
    session.commit()
    return {"status": "ok", "node": node, "vmid": vmid, "action": body.action, "upid": handle.upid}


@router.get("/pbs/datastore")
async def datastore_usage(adapters: AdaptersDep, settings: SettingsDep) -> dict[str, Any]:
    """How full the PBS datastore is (the Backups page's tile). Never raises for an unreachable
    PBS: ``reachable`` is false and ``error`` says why."""
    try:
        ds = await asyncio.wait_for(adapters.pbs.datastore_status(settings.pbs_datastore), 10)
    except Exception as exc:
        return {"name": settings.pbs_datastore, "reachable": False, "error": str(exc)}
    return {
        "name": ds.name,
        "reachable": ds.reachable,
        "total_bytes": ds.total_bytes,
        "used_bytes": ds.used_bytes,
        "available_bytes": ds.available_bytes,
        "used_fraction": ds.used_fraction,
        "error": None,
    }


def _group_services(session: Session) -> dict[str, str]:
    """PBS backup group ("vm/101") -> the service backed up into it."""
    kinds = {GuestKind.VM: "vm", GuestKind.CT: "ct"}
    out: dict[str, str] = {}
    for svc in session.exec(select(Service)).all():
        kind = kinds.get(svc.guest_kind)
        if kind and svc.guest_id is not None:
            out.setdefault(f"{kind}/{svc.guest_id}", svc.slug)
    return out


def _newest_verified(snapshots: list[Any]) -> set[str]:
    """Per group, the newest verified snapshot: never offered for deletion."""
    best: dict[str, Any] = {}
    for s in snapshots:
        if s.verified and (s.group not in best or s.backup_time > best[s.group].backup_time):
            best[s.group] = s
    return {s.snapshot_id for s in best.values()}


def _keep_reason(s: Any, newest: set[str]) -> str | None:
    if s.protected:
        return "protected in PBS: unprotect it there first if you really mean it"
    if s.snapshot_id in newest:
        return "the newest verified backup of its group"
    return None


@router.get("/pbs/snapshots")
async def list_snapshots(
    adapters: AdaptersDep,
    settings: SettingsDep,
    session: SessionDep,
    backup_type: str | None = None,
    backup_id: str | None = None,
) -> list[dict[str, Any]]:
    snapshots = await adapters.pbs.list_snapshots(
        settings.pbs_datastore, backup_type=backup_type, backup_id=backup_id
    )
    services = _group_services(session)
    newest = _newest_verified(snapshots)
    made_by = {r.pbs_snapshot_id: r.policy_id for r in session.exec(select(BackupRecord)).all()}
    policy_names = {p.id: p.name for p in session.exec(select(BackupPolicy)).all()}
    return [
        {
            "snapshot_id": s.snapshot_id,
            "group": s.group,
            "service": services.get(s.group),
            "backup_time": s.backup_time,
            "size_bytes": s.size_bytes,
            "verified": s.verified,
            "protected": s.protected,
            "owner": s.owner,
            "newest_verified": s.snapshot_id in newest,
            "made_by": (
                policy_names.get(made_by[s.snapshot_id], "manual")
                if s.snapshot_id in made_by
                else None
            ),
            "keep_reason": _keep_reason(s, newest),
        }
        for s in snapshots
    ]


class SnapshotDeleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_ids: list[str]


@router.post("/pbs/snapshots/delete")
async def delete_snapshots(
    body: SnapshotDeleteIn,
    session: SessionDep,
    adapters: AdaptersDep,
    settings: SettingsDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    """Delete snapshots by hand. Never a protected one or the newest verified one of a group
    (refused with the reason). The space comes back at the next garbage collection."""
    if not body.snapshot_ids:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "no snapshots given")
    try:
        snapshots = await adapters.pbs.list_snapshots(settings.pbs_datastore)
    except AdapterError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"PBS: {exc}") from exc
    by_id = {s.snapshot_id: s for s in snapshots}
    newest = _newest_verified(snapshots)
    deleted: list[str] = []
    refused: dict[str, str] = {}
    for sid in dict.fromkeys(body.snapshot_ids):
        snap = by_id.get(sid)
        if snap is None:
            refused[sid] = "PBS has no such snapshot (already gone?)"
            continue
        reason = _keep_reason(snap, newest)
        if reason:
            refused[sid] = reason
            continue
        try:
            await adapters.pbs.delete_snapshot(
                settings.pbs_datastore,
                backup_type=snap.backup_type,
                backup_id=snap.backup_id,
                backup_time=snap.backup_time,
            )
        except AdapterError as exc:
            refused[sid] = f"PBS: {exc}"
            continue
        deleted.append(sid)
        for rec in session.exec(
            select(BackupRecord).where(BackupRecord.pbs_snapshot_id == sid)
        ).all():
            session.delete(rec)
    audit.record(
        session,
        actor=admin.username,
        action="backup.snapshots_deleted",
        target=f"datastore:{settings.pbs_datastore}",
        details={"deleted": deleted, "refused": refused},
    )
    session.commit()
    return {"deleted": deleted, "refused": refused}


class ResyncIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Only services on this node ...
    node: str | None = None
    #: ... or only this one. Neither = every enabled service.
    slug: str | None = None


@router.post("/resync")
async def resync_guests(
    body: ResyncIn,
    session: SessionDep,
    adapters: AdaptersDep,
    settings: SettingsDep,
    admin: CurrentAdmin,
) -> dict[str, Any]:
    return await do_resync(
        session, adapters, settings, admin.username, node=body.node, slug=body.slug
    )


async def do_resync(
    session: Session,
    adapters: Any,
    settings: Any,
    actor: str,
    *,
    node: str | None = None,
    slug: str | None = None,
) -> dict[str, Any]:
    """Re-read the guests from Proxmox at once: scan the selected services (the
    guest gate first, then their probes) so the dashboard shows current state
    instead of waiting for the next scheduled scan. Reports each service's
    guest state, any whose guest is gone from Proxmox, and Proxmox guests no
    service points at."""
    from orchestrator.health.engine import HealthEngine
    from orchestrator.web.routers.ui import guest_gate_view

    if slug and node:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "pass a node or a slug, not both")
    stmt = select(Service).order_by(Service.slug)
    if slug:
        stmt = stmt.where(Service.slug == slug)
    elif node:
        row = session.exec(select(Node).where(Node.name == node)).one_or_none()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no node named {node!r}")
        stmt = stmt.where(Service.node_id == row.id)
    services = list(session.exec(stmt).all())
    if slug and not services:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no service {slug!r}")
    tree = TreeIndex.build(session)
    services = [s for s in services if tree.is_served(s)]

    engine = HealthEngine(settings=settings, proxmox=adapters.proxmox)
    guest_cache = engine.new_guest_cache()
    cache: dict[str, Any] = {}
    results: list[dict[str, Any]] = []
    for svc in services:
        if svc.slug in cache:
            continue
        try:
            verdict = await engine.scan(session, svc, _cache=cache, _guest_cache=guest_cache)
        except Exception as exc:
            results.append({"slug": svc.slug, "ok": False, "message": str(exc)})
            continue
        state = session.get(ServiceState, svc.id)
        gate = guest_gate_view(state)
        results.append(
            {
                "slug": svc.slug,
                "ok": True,
                "verdict": verdict.state.value,
                "guest": gate["guest_state"] if gate else None,
                "missing": bool(gate and "was not found" in gate["message"]),
                "message": verdict.reason,
            }
        )

    registered = {
        (s.guest_id) for s in session.exec(select(Service)).all() if s.guest_id is not None
    }
    unregistered: list[dict[str, Any]] = []
    try:
        for g in await adapters.proxmox.list_guests(node):
            if g.vmid not in registered:
                unregistered.append(
                    {"node": g.node, "vmid": g.vmid, "name": g.name, "status": g.status}
                )
    except AdapterError:
        pass

    audit.record(
        session,
        actor=actor,
        action="infra.guests_resynced",
        target=f"node:{node}" if node else f"service:{slug}" if slug else "all",
        details={"services": len(results)},
    )
    session.commit()
    return {
        "scanned": len(results),
        "results": results,
        "missing": [r["slug"] for r in results if r.get("missing")],
        "unregistered_guests": unregistered,
    }
