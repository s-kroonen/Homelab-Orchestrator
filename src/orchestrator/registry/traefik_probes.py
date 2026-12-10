"""Auto-managed diagnostic HTTP probe for a linked :class:`ProxyHost`.

Traefik integration (drift detection, Resync, traffic metrics — see
``docs/proxy_hosts.md``) made a route's state visible on ``/proxy-hosts``,
but invisible to the health engine: a broken reverse-proxy route never
affected a service's own HEALTH verdict. This module closes that gap by
giving every ``ProxyHost`` linked to a ``Service`` a matching ``http`` probe
that checks the public route *through the gateway*, using exactly the
``url`` + ``host_header`` shape every other proxied HTTP probe in
``services.yaml`` already uses (see ``docs/probing_through_a_gateway.md``):

    url: "{PROBE_PROXY_BASE_URL}/"   # the gateway's LOCAL address
    host_header: "<the ProxyHost's hostname>"

No new probe kind, no new "severity" tier — this reuses ``ProbeKind.HTTP``
and ``Probe.required``. Every auto-created probe is ``required=False``: a
service can have several ``ProxyHost`` records (e.g. two hostnames fronting
the same app) and none of them individually has to be up for the service to
be healthy. An operator who wants one specific route's reachability to
actually gate a service flips ``required=True`` on that one probe via the
existing probe-edit UI — no code change needed. A later sync (Resync, a proxy
host edit) only rewrites the derived config, never ``required``.

Gateway-outage handling (UNKNOWN, not FAILED, downstream of a dead gateway)
falls out of ``Service.depends_on`` / the health engine for free, the same
way it already does for any other probe that routes through the gateway —
nothing here is gateway-aware on its own; it only has to point the probe's
``url`` at the gateway, which the ``probe_proxy_base_url`` + ``host_header``
shape above already does.

Each proxy host also gets ``public:<hostname>``: the way a visitor outside comes in.
It looks the hostname up with a public DNS server (``1.1.1.1``, whatever the LAN's own
DNS says), connects to that public address with the real hostname and checks the
certificate - so it tests public DNS, the WAN address, the router's port forward and the
proxy together. It needs the router to let the orchestrator reach its own public address
from inside (NAT loopback, "hairpin"). It is ticked ``needs_internet``: while the
orchestrator's internet check fails it is skipped, not counted. A hostname with no public
DNS record is not checked from outside at all.

Both probes are diagnostic (``required=False``); their results become route alerts of
their own (notify/monitor.py), so a broken route is reported whether or not it gates the
service.

The inside probe needs ``Settings.probe_proxy_base_url``; without it only the outside
one is kept.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, select

from orchestrator.config import Settings
from orchestrator.db.models import Probe
from orchestrator.domain.enums import ProbeKind
from orchestrator.logging_setup import get_logger
from orchestrator.registry.probe_specs import PROBE_SPECS

log = get_logger(__name__)

# Sits after any hand-written probes by convention; exact value doesn't
# matter since probe order is only display/run ordering, not a gate.
_AUTO_PROBE_ORDER = 1000


@dataclass(frozen=True)
class ProbeSyncEvent:
    """One create/update/delete a :func:`sync_traefik_probe` call performed.

    Callers (the proxy-host router) turn each of these into an audit entry
    using the same ``probe.created`` / ``probe.updated`` / ``probe.deleted``
    action names the manual probe-CRUD endpoints already use.
    """

    action: str  # "created" | "updated" | "deleted"
    probe_id: int
    service_id: int
    name: str
    config: dict[str, Any] | None = None
    #: The probe's ``enabled`` flag after the sync (it follows its proxy host).
    enabled: bool | None = None


PUBLIC_PREFIX = "public:"
#: The public DNS-over-HTTPS server the outside probes look hostnames up with.
PUBLIC_RESOLVER = "1.1.1.1"


def public_probe_name(hostname: str) -> str:
    return f"{PUBLIC_PREFIX}{hostname}"


def _public_config(hostname: str) -> dict[str, Any]:
    return {
        "url": f"https://{hostname}/",
        "expect_status": _EXPECT_STATUS,
        "resolve_via": PUBLIC_RESOLVER,
        # From outside the certificate must be right: visitors get it too.
        "verify_tls": True,
    }


def probe_name_for_hostname(hostname: str) -> str:
    """The stable, recognizable name an auto-created probe gets.

    ``Probe.name`` is only unique per-service (see ``_check_probe_name_free``
    in ``web/routers/dashboard.py``), not globally, so this never collides
    with a hand-written probe unless someone deliberately names one
    ``traefik:<hostname>`` too.
    """
    return f"traefik:{hostname}"


#: This probe answers "is Traefik routing this host to a live backend at
#: all", not "does the app's homepage render". A redirect (3xx) or an auth
#: wall (401, 403) at "/" proves the route works. A 404 does not: it is what
#: Traefik itself answers when no router matches the host, so a missing route
#: would look fine. 5xx (no backend, bad gateway, the app erroring) is broken.
_EXPECT_STATUS: list[int | str] = ["2xx", "3xx", 401, 403]
#: What these probes expected before (every 2xx-4xx, 404 included): rewritten once.
_OLD_EXPECT_STATUS = list(range(200, 500))


def _probe_config(settings: Settings, hostname: str) -> dict[str, Any]:
    return {
        "url": settings.probe_proxy_base_url.rstrip("/") + "/",
        "host_header": hostname,
        "expect_status": _EXPECT_STATUS,
        # This is a diagnostic-only probe (required=False) hitting the
        # gateway's bare LOCAL ip, which often carries a self-signed cert or
        # one that only validates for the public hostname via SNI — and SNI
        # here follows host_header, not verify_tls. Erring toward "likely to
        # pass when the route is actually fine" is more useful than a false
        # FAILED from a cert mismatch that has nothing to do with the route
        # actually working. An operator who wants strict TLS verification can
        # edit this probe by hand, same as any other.
        "verify_tls": False,
    }


def tighten_old(session: Session) -> int:
    """Rewrite the route probes that still accept every 2xx-4xx status (the old default) to
    :data:`_EXPECT_STATUS`. Only ``expect_status`` changes; a hand-edited list is left alone.
    Returns how many changed; commits when any did."""
    changed = 0
    for probe in session.exec(select(Probe).where(Probe.kind == ProbeKind.HTTP)).all():
        cfg = probe.config or {}
        if not probe.name.startswith("traefik:") or cfg.get("expect_status") != _OLD_EXPECT_STATUS:
            continue
        probe.config = {**cfg, "expect_status": list(_EXPECT_STATUS)}
        session.add(probe)
        changed += 1
    if changed:
        session.commit()
        log.info("traefik_probe.tightened", probes=changed)
    return changed


def backfill_public(session: Session) -> int:
    """Give every proxy host linked to a service its outside probe, if it has none yet
    (hosts linked before ``public:<hostname>`` existed). Returns how many were made; commits
    when any were."""
    from orchestrator.config import get_settings
    from orchestrator.db.models import ProxyHost

    settings = get_settings()
    made = 0
    for ph in session.exec(select(ProxyHost)).all():
        service_id = ph.service_id
        if service_id is None or not ph.hostname:
            continue
        if _find(session, service_id, public_probe_name(ph.hostname)) is not None:
            continue
        if _upsert(session, service_id, ph.hostname, settings, ph.enabled, public=True):
            made += 1
    if made:
        session.commit()
        log.info("traefik_probe.public_backfilled", probes=made)
    return made


def _find(session: Session, service_id: int, name: str) -> Probe | None:
    return session.exec(
        select(Probe).where(Probe.service_id == service_id, Probe.name == name)
    ).first()


def _remove(session: Session, service_id: int, hostname: str) -> list[ProbeSyncEvent]:
    events = []
    for name in (probe_name_for_hostname(hostname), public_probe_name(hostname)):
        probe = _find(session, service_id, name)
        if probe is None or probe.id is None:
            continue
        events.append(ProbeSyncEvent("deleted", probe.id, service_id, name))
        session.delete(probe)
    return events


def _upsert(
    session: Session,
    service_id: int,
    hostname: str,
    settings: Settings,
    enabled: bool,
    *,
    public: bool = False,
) -> ProbeSyncEvent | None:
    name = public_probe_name(hostname) if public else probe_name_for_hostname(hostname)
    config = _public_config(hostname) if public else _probe_config(settings, hostname)
    probe = _find(session, service_id, name)
    if probe is None:
        probe = Probe(
            service_id=service_id,
            name=name,
            kind=ProbeKind.HTTP,
            required=False,
            timeout_s=PROBE_SPECS[ProbeKind.HTTP].default_timeout_s,
            order=_AUTO_PROBE_ORDER + (1 if public else 0),
            config=config,
            enabled=enabled,
            needs_internet=public,
        )
        session.add(probe)
        session.flush()
        assert probe.id is not None
        return ProbeSyncEvent("created", probe.id, service_id, name, config, enabled)

    # Only what this sync derives (the URL/Host header, and ``enabled`` - a
    # disabled host is not served, so its probe must not run) is rewritten.
    # ``required`` and ``timeout_s`` are the operator's: a Resync, a proxy-host
    # edit or a disable -> enable must never undo "this route gates the service".
    changed = (
        probe.config != config
        or probe.kind is not ProbeKind.HTTP
        or probe.enabled != enabled
        or (public and not probe.needs_internet)
    )
    if not changed:
        return None
    probe.config = config
    probe.kind = ProbeKind.HTTP
    probe.enabled = enabled
    if public:
        probe.needs_internet = True
    session.add(probe)
    session.flush()
    return ProbeSyncEvent("updated", probe.id, service_id, name, config, enabled)


def sync_traefik_probe(
    session: Session,
    settings: Settings,
    *,
    hostname: str | None,
    service_id: int | None,
    old_hostname: str | None = None,
    old_service_id: int | None = None,
    enabled: bool = True,
) -> list[ProbeSyncEvent]:
    """Create, update or remove the one auto-managed probe for a ``ProxyHost``.

    Call this with the ``ProxyHost``'s CURRENT ``(hostname, service_id)`` and,
    when it changed, its PREVIOUS values (``old_hostname``/``old_service_id``).
    Both pairs defaulting to the same values models "nothing about this
    ProxyHost's identity changed" — the right call for a brand new
    ``ProxyHost`` (nothing existed before) and for an idempotent re-sync /
    backfill pass (ensure the probe matches what it should be at that moment).

    Covers the full lifecycle:

    * **create** — ``old_*`` omitted/equal to the new values: upserts once.
    * **update, hostname unchanged** — upserts in place if the config drifted
      (e.g. ``PROBE_PROXY_BASE_URL`` changed).
    * **update, hostname changed, same service** — the old ``traefik:<old
      hostname>`` probe is removed and a fresh ``traefik:<new hostname>`` one
      created, rather than leaving a stale duplicate.
    * **update, re-linked to a different service** — the probe is removed
      from the old service and (re)created on the new one.
    * **update, service_id cleared** (``None``) — the old probe is removed;
      nothing is created (no service to attach it to).
    * **enabled** — ``enabled`` is the proxy host's own flag; the probe's
      ``enabled`` is set to it on every run, so a disabled host's probe is not
      run (and does not affect the verdict) while ``required`` / timeout are
      kept for when the host is switched back on. This is a local change, not
      a push to the proxy.
    * **delete** — pass ``hostname=None, service_id=None`` with the
      ``ProxyHost``'s last known values as ``old_*``: only the removal runs.

    No-op, returns ``[]``, whenever ``settings.probe_proxy_base_url`` is
    unset (the whole feature is opt-in) or ``service_id``/``hostname`` and
    ``old_service_id``/``old_hostname`` are all unset (nothing to do, nothing
    to undo — the "exists unlinked at the DB level" case).
    """
    if old_service_id is None and old_hostname is None:
        old_service_id, old_hostname = service_id, hostname

    events: list[ProbeSyncEvent] = []

    moved_or_cleared = old_service_id is not None and old_service_id != service_id
    renamed_in_place = (
        not moved_or_cleared
        and old_hostname is not None
        and hostname is not None
        and old_hostname != hostname
    )

    if (moved_or_cleared or renamed_in_place) and old_service_id is not None and old_hostname:
        events.extend(_remove(session, old_service_id, old_hostname))

    if service_id is None or not hostname:
        return events

    if settings.probe_proxy_base_url:
        upserted = _upsert(session, service_id, hostname, settings, enabled)
        if upserted is not None:
            events.append(upserted)
    public = _upsert(session, service_id, hostname, settings, enabled, public=True)
    if public is not None:
        events.append(public)
    return events
