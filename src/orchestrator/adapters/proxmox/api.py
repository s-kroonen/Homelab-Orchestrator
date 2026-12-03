"""Live Proxmox VE API adapter."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from orchestrator.adapters.errors import (
    AdapterAuthError,
    AdapterError,
    AdapterUnreachable,
    TaskTimeout,
)
from orchestrator.adapters.proxmox.agent import agent_method
from orchestrator.adapters.proxmox.base import (
    BackupStorage,
    ClusterNode,
    ClusterStatus,
    Guest,
    GuestBoot,
    GuestFilesystems,
    GuestNetwork,
    NodeHealth,
    ProxmoxAdapter,
    TaskHandle,
    TaskStatus,
    VersionInfo,
    parse_startup,
)
from orchestrator.adapters.proxmox.disks import lxc_root, parse_fsinfo
from orchestrator.adapters.proxmox.net import (
    parse_agent_interfaces,
    parse_lxc_interfaces,
    parse_lxc_net,
    parse_qemu_net_macs,
    qemu_agent_enabled,
)
from orchestrator.adapters.proxmox_family import ProxmoxFamilyClient
from orchestrator.config import Settings
from orchestrator.domain.enums import GuestKind
from orchestrator.logging_setup import get_logger

log = get_logger(__name__)

# Proxmox calls VMs "qemu" and containers "lxc" in its URL space.
_KIND_TO_ENDPOINT: dict[GuestKind, str] = {
    GuestKind.VM: "qemu",
    GuestKind.CT: "lxc",
}
_TYPE_TO_KIND: dict[str, GuestKind] = {
    "qemu": GuestKind.VM,
    "lxc": GuestKind.CT,
}


def _split_address(address: str, default_port: int) -> tuple[str, int]:
    """``host`` / ``host:port`` -> (host, port); a bare IPv6 literal keeps its colons."""
    value = address.strip()
    if value.count(":") == 1:
        host, _, port = value.partition(":")
        if port.isdigit():
            return host, int(port)
    return value, default_port


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class _FailoverClient:
    """The configured Proxmox host, and the cluster's other nodes when it does not answer.

    Any node of a cluster serves the whole cluster's API, so with one node off the network
    (or switched off) the rest can still be read - and can say that node is offline. A
    fallback that answered is kept until the configured host answers again; that is tried
    first again after ``_RETRY_PRIMARY_S``. Only "could not connect" moves on: an auth or
    request error from a host that answered is the answer.
    """

    _RETRY_PRIMARY_S = 300.0

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.primary = self._make(settings.proxmox_host, settings.proxmox_port, connect=5.0)
        self._fallbacks: list[str] = []
        self._current: tuple[str, ProxmoxFamilyClient] | None = None
        self._current_since = 0.0

    def _make(self, host: str, port: int, *, connect: float = 4.0) -> ProxmoxFamilyClient:
        s = self._settings
        return ProxmoxFamilyClient(
            flavor="pve",
            host=host,
            port=port,
            token_id=s.proxmox_token_id,
            token_secret=s.proxmox_token_secret.get_secret_value(),
            verify_tls=s.proxmox_verify_tls,
            connect_timeout=connect,
        )

    def set_fallbacks(self, addresses: list[str]) -> None:
        primary = self._settings.proxmox_host.strip().lower()
        seen: list[str] = []
        for a in addresses:
            a = (a or "").strip()
            if a and _split_address(a, 0)[0].lower() != primary and a not in seen:
                seen.append(a)
        self._fallbacks = seen

    @property
    def serving(self) -> str:
        """Which host answers at this moment: the configured one, or a fallback."""
        return self._current[0] if self._current else self._settings.proxmox_host

    async def start(self) -> None:
        await self.primary.start()

    async def stop(self) -> None:
        await self.primary.stop()
        if self._current is not None:
            await self._current[1].stop()
            self._current = None

    async def request(self, method: str, path: str, **kw: Any) -> Any:
        if self._current is not None:
            if time.monotonic() - self._current_since < self._RETRY_PRIMARY_S:
                try:
                    return await self._current[1].request(method, path, **kw)
                except AdapterUnreachable:
                    pass
            await self._current[1].stop()
            self._current = None
        try:
            return await self.primary.request(method, path, **kw)
        except AdapterUnreachable as first:
            for address in self._fallbacks:
                host, port = _split_address(address, self._settings.proxmox_port)
                client = self._make(host, port)
                try:
                    out = await client.request(method, path, **kw)
                except AdapterUnreachable:
                    await client.stop()
                    continue
                except Exception:
                    await client.stop()
                    raise
                log.warning("proxmox.failover", primary=self._settings.proxmox_host, now=host)
                self._current, self._current_since = (host, client), time.monotonic()
                return out
            raise first


class LiveProxmoxAdapter(ProxmoxAdapter):
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = _FailoverClient(settings)

    def set_fallback_hosts(self, addresses: list[str]) -> None:
        self._client.set_fallbacks(addresses)

    async def start(self) -> None:
        await self._client.start()

    async def stop(self) -> None:
        await self._client.stop()

    async def version(self) -> VersionInfo:
        data = await self._client.request("GET", "/version")
        data = data or {}
        return VersionInfo(
            version=str(data.get("version", "")),
            release=str(data.get("release", "")),
            raw=data,
        )

    async def node_health(self, node: str, address: str) -> NodeHealth:
        host, port = _split_address(address, self._settings.proxmox_port)
        s = self._settings
        client = ProxmoxFamilyClient(
            flavor="pve",
            host=host,
            port=port,
            token_id=s.proxmox_token_id,
            token_secret=s.proxmox_token_secret.get_secret_value(),
            verify_tls=s.proxmox_verify_tls,
            connect_timeout=4.0,
            read_timeout=6.0,
        )
        started = time.monotonic()
        try:
            data = await client.request("GET", "/version") or {}
            latency = round((time.monotonic() - started) * 1000, 1)
            version = str(data.get("version", ""))
            uptime = cpu = mem_used = mem_total = None
            try:
                # Needs Sys.Audit; a token without it still proves the node is up.
                status = await client.request("GET", f"/nodes/{node}/status") or {}
                uptime = int(status["uptime"]) if "uptime" in status else None
                cpu = float(status["cpu"]) if "cpu" in status else None
                mem = status.get("memory") or {}
                mem_used = int(mem["used"]) if "used" in mem else None
                mem_total = int(mem["total"]) if "total" in mem else None
            except (AdapterError, KeyError, TypeError, ValueError):
                pass
            return NodeHealth(
                reachable=True,
                latency_ms=latency,
                version=version,
                uptime_s=uptime,
                cpu=cpu,
                memory_used=mem_used,
                memory_total=mem_total,
            )
        except AdapterError as exc:
            return NodeHealth(reachable=False, error=str(exc))
        finally:
            await client.stop()

    async def list_guests(self, node: str | None = None) -> list[Guest]:
        rows = await self._client.request("GET", "/cluster/resources", params={"type": "vm"})
        guests: list[Guest] = []
        for row in rows or []:
            kind = _TYPE_TO_KIND.get(str(row.get("type", "")))
            if kind is None:
                continue
            if node is not None and row.get("node") != node:
                continue
            guests.append(
                Guest(
                    node=str(row.get("node", "")),
                    vmid=int(row.get("vmid", 0)),
                    kind=kind,
                    name=str(row.get("name", "")),
                    status=str(row.get("status", "unknown")),
                    disk=_int(row.get("disk")),
                    maxdisk=_int(row.get("maxdisk")),
                )
            )
        return sorted(guests, key=lambda g: g.vmid)

    async def cluster_status(self) -> ClusterStatus:
        rows = await self._client.request("GET", "/cluster/status") or []
        nodes: list[ClusterNode] = []
        quorate: bool | None = None
        cluster_name = ""
        for row in rows:
            if row.get("type") == "cluster":
                quorate = bool(row.get("quorate"))
                cluster_name = str(row.get("name", ""))
            elif row.get("type") == "node":
                nodes.append(
                    ClusterNode(
                        name=str(row.get("name", "")),
                        online=bool(row.get("online")),
                        local=bool(row.get("local")),
                        ip=str(row.get("ip", "")),
                    )
                )
        return ClusterStatus(
            nodes=sorted(nodes, key=lambda n: n.name),
            quorate=quorate,
            cluster_name=cluster_name,
        )

    async def list_backup_storages(self) -> list[BackupStorage]:
        rows = await self._client.request("GET", "/storage", params={"type": "pbs"}) or []
        storages = [
            BackupStorage(
                storage=str(row.get("storage", "")),
                datastore=str(row.get("datastore", "")),
                server=str(row.get("server", "")),
            )
            for row in rows
            if row.get("type", "pbs") == "pbs"
        ]
        return sorted(storages, key=lambda s: s.storage)

    async def cluster_resources(self, kind: str) -> list[dict[str, Any]]:
        rows = await self._client.request("GET", "/cluster/resources", params={"type": kind})
        return [r for r in rows or [] if isinstance(r, dict)]

    async def backup_jobs(self) -> list[dict[str, Any]]:
        rows = await self._client.request("GET", "/cluster/backup")
        return [r for r in rows or [] if isinstance(r, dict)]

    async def recent_tasks(self) -> list[dict[str, Any]]:
        rows = await self._client.request("GET", "/cluster/tasks")
        return [r for r in rows or [] if isinstance(r, dict)]

    async def guest_network(self, node: str, vmid: int, kind: GuestKind) -> GuestNetwork:
        """MACs from the guest config (needs VM.Audit), IPs from the QEMU guest
        agent (needs VM.Monitor) or the container's config / interfaces.

        Permission problems and a missing agent degrade to an answer with no
        IPs instead of raising — the caller then tries ARP / DHCP with the MACs.
        """
        endpoint = self._endpoint_for(kind)
        base = f"/nodes/{node}/{endpoint}/{vmid}"
        try:
            config = await self._client.request("GET", f"{base}/config") or {}
        except AdapterAuthError as exc:
            return GuestNetwork(
                error=f"reading the {endpoint} config was refused ({exc.status_code}) — the "
                f"API token needs VM.Audit on /vms/{vmid}"
            )
        except AdapterError as exc:
            return GuestNetwork(error=f"could not read the {endpoint} config: {exc}")

        if kind is GuestKind.CT:
            macs, static_ips = parse_lxc_net(config)
            if static_ips:
                return GuestNetwork(macs=macs, ips=static_ips, source="lxc")
            try:
                rows = await self._client.request("GET", f"{base}/interfaces")
            except AdapterAuthError as exc:
                return GuestNetwork(
                    macs=macs,
                    error=f"reading the container's interfaces was refused "
                    f"({exc.status_code}) — the API token needs VM.Audit on /vms/{vmid}",
                )
            except AdapterError as exc:
                # Older PVE (no /interfaces) or a stopped container: a miss.
                log.debug("proxmox.lxc_interfaces.unavailable", vmid=vmid, error=str(exc))
                return GuestNetwork(macs=macs)
            ips = parse_lxc_interfaces(rows, macs)
            return GuestNetwork(macs=macs, ips=ips, source="lxc" if ips else None)

        macs = parse_qemu_net_macs(config)
        if not qemu_agent_enabled(config):
            return GuestNetwork(macs=macs)
        try:
            payload = await self.agent_read(node, vmid, "network-get-interfaces")
        except AdapterAuthError as exc:
            return GuestNetwork(
                macs=macs,
                error=f"the guest agent read was refused ({exc.status_code}) - the API token "
                f"needs VM.GuestAgent.Audit (VM.Monitor before Proxmox 9) on /vms/{vmid}",
            )
        except AdapterError as exc:
            # "QEMU guest agent is not running" (500) is the normal miss.
            log.debug("proxmox.guest_agent.unavailable", vmid=vmid, error=str(exc))
            return GuestNetwork(macs=macs)
        ips = parse_agent_interfaces(payload, macs)
        return GuestNetwork(macs=macs, ips=ips, source="guest_agent" if ips else None)

    async def guest_filesystems(self, node: str, vmid: int, kind: GuestKind) -> GuestFilesystems:
        """A container's root filesystem from Proxmox itself (current status); a VM's
        filesystems from the QEMU guest agent, which has to be installed, running and enabled
        on the VM (Options -> QEMU Guest Agent). Never raises."""
        endpoint = self._endpoint_for(kind)
        base = f"/nodes/{node}/{endpoint}/{vmid}"
        if kind is GuestKind.CT:
            try:
                status = await self._client.request("GET", f"{base}/status/current") or {}
            except AdapterAuthError as exc:
                return GuestFilesystems(
                    error=f"reading the container's status was refused ({exc.status_code}) - "
                    f"the API token needs VM.Audit on /vms/{vmid}"
                )
            except AdapterError as exc:
                return GuestFilesystems(error=f"could not read the container's status: {exc}")
            found = lxc_root(status.get("disk"), status.get("maxdisk"))
            return GuestFilesystems(filesystems=found, source="lxc" if found else None)
        try:
            payload = await self.agent_read(node, vmid, "get-fsinfo")
        except AdapterAuthError as exc:
            return GuestFilesystems(
                error=f"the guest agent read was refused ({exc.status_code}) - the API token "
                f"needs VM.GuestAgent.Audit (VM.Monitor before Proxmox 9) on /vms/{vmid}"
            )
        except AdapterError as exc:
            # "QEMU guest agent is not running" / not enabled (500): the normal miss.
            log.debug("proxmox.guest_agent.fsinfo_unavailable", vmid=vmid, error=str(exc))
            return GuestFilesystems(error="no guest agent answered (install qemu-guest-agent)")
        found = parse_fsinfo(payload, include_network=self._settings.disk_include_network_fs)
        if not found:
            return GuestFilesystems(error="the guest agent reported no filesystem sizes")
        return GuestFilesystems(filesystems=found, source="guest_agent")

    async def guest_config(self, node: str, vmid: int, kind: GuestKind) -> dict[str, Any]:
        endpoint = self._endpoint_for(kind)
        config = await self._client.request("GET", f"/nodes/{node}/{endpoint}/{vmid}/config")
        return config if isinstance(config, dict) else {}

    async def agent_read(self, node: str, vmid: int, command: str) -> Any:
        # The allow-list is checked before anything is sent (adapters/proxmox/agent.py).
        method = agent_method(command)
        payload = await self._client.request(method, f"/nodes/{node}/qemu/{vmid}/agent/{command}")
        return payload.get("result", payload) if isinstance(payload, dict) else payload

    async def guest_boot(self, node: str, vmid: int, kind: GuestKind) -> GuestBoot:
        endpoint = self._endpoint_for(kind)
        cfg = await self._client.request("GET", f"/nodes/{node}/{endpoint}/{vmid}/config") or {}
        order, up, down = parse_startup(cfg.get("startup"))
        return GuestBoot(onboot=str(cfg.get("onboot", 0)) == "1", order=order, up_s=up, down_s=down)

    async def set_guest_boot(self, node: str, vmid: int, kind: GuestKind, boot: GuestBoot) -> None:
        endpoint = self._endpoint_for(kind)
        data: dict[str, Any] = {"onboot": 1 if boot.onboot else 0}
        if boot.startup:
            data["startup"] = boot.startup
        else:
            data["delete"] = "startup"
        await self._client.request("PUT", f"/nodes/{node}/{endpoint}/{vmid}/config", data=data)
        log.info(
            "proxmox.set_guest_boot", node=node, vmid=vmid, onboot=boot.onboot, startup=boot.startup
        )

    async def node_onboot_delay(self, node: str) -> int | None:
        cfg = await self._client.request("GET", f"/nodes/{node}/config") or {}
        raw = cfg.get("startall-onboot-delay")
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    async def start_guest(self, node: str, vmid: int, kind: GuestKind) -> TaskHandle:
        endpoint = self._endpoint_for(kind)
        upid = await self._client.request("POST", f"/nodes/{node}/{endpoint}/{vmid}/status/start")
        log.info("proxmox.start_guest", node=node, vmid=vmid, upid=upid)
        return TaskHandle(node=node, upid=str(upid))

    async def stop_guest(self, node: str, vmid: int, kind: GuestKind) -> TaskHandle:
        endpoint = self._endpoint_for(kind)
        upid = await self._client.request(
            "POST", f"/nodes/{node}/{endpoint}/{vmid}/status/shutdown"
        )
        log.info("proxmox.stop_guest", node=node, vmid=vmid, upid=upid)
        return TaskHandle(node=node, upid=str(upid))

    async def vzdump(
        self,
        *,
        node: str,
        vmid: int,
        storage: str,
        mode: str,
        notes: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> TaskHandle:
        payload: dict[str, Any] = {
            "vmid": vmid,
            "storage": storage,
            "mode": mode,
        }
        if notes:
            # PBS shows this on the snapshot; makes orchestrator-made backups
            # identifiable in the PBS UI.
            payload["notes-template"] = notes
        if extra:
            payload.update(extra)

        upid = await self._client.request("POST", f"/nodes/{node}/vzdump", data=payload)
        log.info(
            "proxmox.vzdump.started",
            node=node,
            vmid=vmid,
            storage=storage,
            mode=mode,
            upid=upid,
        )
        return TaskHandle(node=node, upid=str(upid))

    async def restore_guest(
        self, *, node: str, vmid: int, kind: GuestKind, archive: str
    ) -> TaskHandle:
        s = self._settings
        if not s.proxmox_restore_token_id.strip():
            raise AdapterAuthError(
                "restoring needs the restore token: set PROXMOX_RESTORE_TOKEN_ID and "
                "PROXMOX_RESTORE_TOKEN_SECRET (docs/api_tokens.md)"
            )
        client = ProxmoxFamilyClient(
            flavor="pve",
            host=s.proxmox_host,
            port=s.proxmox_port,
            token_id=s.proxmox_restore_token_id,
            token_secret=s.proxmox_restore_token_secret.get_secret_value(),
            verify_tls=s.proxmox_verify_tls,
        )
        endpoint = self._endpoint_for(kind)
        data: dict[str, Any] = {"vmid": vmid, "force": 1}
        if kind is GuestKind.VM:
            data["archive"] = archive
        else:
            data.update({"ostemplate": archive, "restore": 1})
        try:
            upid = await client.request("POST", f"/nodes/{node}/{endpoint}", data=data)
        finally:
            await client.stop()
        log.warning("proxmox.restore.started", node=node, vmid=vmid, archive=archive, upid=upid)
        return TaskHandle(node=node, upid=str(upid))

    async def task_status(self, node: str, upid: str) -> TaskStatus:
        status = await self._client.request("GET", f"/nodes/{node}/tasks/{upid}/status")
        status = status or {}
        finished = str(status.get("status", "")) == "stopped"

        log_tail: list[str] = []
        try:
            # Proxmox returns the log from its first line, and why a task failed is at its
            # end: once it has finished, read all of it and keep the end. While it runs
            # (polled every few seconds) the first lines are enough.
            entries = await self._client.request(
                "GET",
                f"/nodes/{node}/tasks/{upid}/log",
                params={"limit": 5000 if finished else 50},
            )
            log_tail = [str(e.get("t", "")) for e in entries or []][-50:]
        except Exception as exc:  # log is a nicety — never fail the poll over it
            log.debug("proxmox.task_log.unavailable", upid=upid, error=str(exc))

        return TaskStatus(
            upid=upid,
            status=str(status.get("status", "unknown")),
            exit_status=status.get("exitstatus"),
            log_tail=log_tail,
        )

    async def wait_for_task(
        self,
        node: str,
        upid: str,
        *,
        timeout_s: int = 3600,
        poll_interval_s: float = 3.0,
    ) -> TaskStatus:
        deadline = time.monotonic() + timeout_s
        while True:
            status = await self.task_status(node, upid)
            if status.finished:
                log.info(
                    "proxmox.task.finished",
                    upid=upid,
                    exit_status=status.exit_status,
                    succeeded=status.succeeded,
                )
                return status
            if time.monotonic() >= deadline:
                raise TaskTimeout(f"task {upid} still running after {timeout_s}s", upid=upid)
            await asyncio.sleep(poll_interval_s)

    @staticmethod
    def _endpoint_for(kind: GuestKind) -> str:
        endpoint = _KIND_TO_ENDPOINT.get(kind)
        if endpoint is None:
            raise ValueError(f"guest kind {kind!r} has no Proxmox lifecycle endpoint")
        return endpoint
