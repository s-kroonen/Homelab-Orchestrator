"""Health / scan engine — runs a service's probes and returns a three-state verdict.

Aggregation rule (spec section 4), applied over REQUIRED probes only:

    all required HEALTHY        -> HEALTHY   the only state that backs up
    any required FAILED         -> FAILED    skip backup, restore candidate
    otherwise                   -> UNKNOWN   skip backup, alert only

Two deliberate choices in that rule:

* **FAILED beats UNKNOWN.** If one probe says "definitely broken" and another
  says "could not tell", the service is broken. The definite signal wins.
* **No required probes at all -> UNKNOWN, not HEALTHY.** A service nobody wrote a
  check for has not been verified, and treating unverified as healthy would open
  the gate on exactly the services least understood. This is the single most
  important line in the file: it makes forgetting to configure a probe fail
  closed rather than silently permissive.

Non-required probes are recorded for the dashboard and ignored by the verdict.

A **disabled** probe (``Probe.enabled = False``) is not run at all. It is recorded
in the verdict's probe results as skipped ("disabled") so the dashboard can say
so, but it is never counted: not in the aggregation (even if it is ``required``),
not in the backup gate, not in the health history and not in the service badge —
those all derive from the verdict. If every probe is disabled the ordinary "no
required probe -> UNKNOWN" rule applies, unchanged.

Order of a scan (each stage short-circuits the ones after it):

    guest gate    node offline / guest not running -> DOWN    (no probes run)
    dependencies  any dependency not HEALTHY       -> UNKNOWN (no probes run)
    probes        the aggregation rule above

The guest gate (``health/guest_gate.py``) only runs when the engine was given a
Proxmox adapter and the service maps to a guest. DOWN is not FAILED: a stopped
VM says nothing about the integrity of its data, so it is never a restore
candidate — and it is not UNKNOWN either, because the orchestrator knows exactly why the
service is not answering. If Proxmox cannot be read, the gate steps aside and
the probes run as before, with "guest state unknown" noted in the reason.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlmodel import Session, select

from orchestrator.adapters.proxmox.base import ProxmoxAdapter
from orchestrator.config import Settings, get_settings
from orchestrator.db.models import Node, Service, ServiceState
from orchestrator.db.models import Probe as ProbeRow
from orchestrator.domain.enums import HealthState
from orchestrator.domain.schemas import ProbeResult, ServiceVerdict
from orchestrator.health import network as net
from orchestrator.health.guest_gate import GuestCheck, GuestStateCache, check_guest, has_guest
from orchestrator.health.probes import get_probe_class
from orchestrator.health.transports.base import (
    CommandTransport,
    TransportConfigError,
    TransportSpec,
)
from orchestrator.health.transports.dry_run import DryRunTransport
from orchestrator.health.transports.local import LocalTransport
from orchestrator.logging_setup import get_logger
from orchestrator.registry.tree import effective_guest

log = get_logger(__name__)


def _spec_from_config(config: dict[str, object]) -> TransportSpec:
    """Read the optional ``transport:`` block out of a probe's config."""
    raw = config.get("transport")
    if not isinstance(raw, dict):
        # No block: default to local. Correct for ansible_playbook (which runs on
        # the control host) and for scripts living on the Pi.
        return TransportSpec(type="local")
    known = {"type", "host", "user", "port"}
    return TransportSpec(
        type=str(raw.get("type", "local")),
        host=str(raw["host"]) if raw.get("host") else None,
        user=str(raw["user"]) if raw.get("user") else None,
        port=int(raw["port"]) if raw.get("port") else None,  # type: ignore[arg-type]
        extra={k: v for k, v in raw.items() if k not in known},
    )


class TransportFactory:
    """Builds transports from a probe's declarative ``transport:`` block.

    Injectable so tests and DRY_RUN can substitute a recording transport without
    the probes knowing.
    """

    def __init__(self, settings: Settings | None = None, *, force_dry_run: bool = False) -> None:
        self._settings = settings or get_settings()
        self._force_dry_run = force_dry_run or self._settings.dry_run
        self._dry_run_transport = DryRunTransport()

    def build(self, spec: TransportSpec) -> CommandTransport:
        if self._force_dry_run:
            return self._dry_run_transport

        kind = spec.type.lower()
        if kind in {"local", "control_host", ""}:
            return LocalTransport()
        if kind == "ssh":
            # Imported lazily so a deployment that never uses SSH probes does not
            # pay for asyncssh at startup.
            from orchestrator.health.transports.ssh import SshTransport

            if not spec.host:
                raise TransportConfigError(
                    "ssh transport requires `host` in the probe's transport block"
                )
            extra = spec.extra
            return SshTransport(
                host=spec.host,
                user=spec.user or "root",
                port=spec.port or 22,
                key_path=str(extra.get("key_path") or self._settings.ssh_key_path or "") or None,
                known_hosts_path=str(
                    extra.get("known_hosts_path") or self._settings.ssh_known_hosts_path or ""
                )
                or None,
                verify_host_key=bool(
                    extra.get("verify_host_key", self._settings.ssh_verify_host_key)
                ),
                # "" in a probe's block explicitly means "no jump", which is how
                # a host that IS directly routable is reached.
                jump_host=(
                    str(extra["jump_host"])
                    if "jump_host" in extra
                    else self._settings.ssh_jump_host
                )
                or None,
                jump_user=str(extra.get("jump_user") or self._settings.ssh_jump_user) or None,
                jump_port=int(extra.get("jump_port") or self._settings.ssh_jump_port),
            )
        if kind in {"host_agent", "ansible", "host_runner"}:
            # "ansible" is accepted as an alias because that is how an operator
            # thinks about it — but execution happens on the HOST, via the
            # runner. Nothing ansible-related lives in this container.
            from orchestrator.health.transports.host_agent import HostAgentTransport

            extra = spec.extra
            return HostAgentTransport(
                socket_path=str(
                    extra.get("socket_path") or self._settings.host_runner_socket or ""
                ),
                host=spec.host,
                action=str(extra.get("action") or "command"),
                playbook=str(extra["playbook"]) if extra.get("playbook") else None,
                extra_vars=dict(extra.get("extra_vars") or {}),  # type: ignore[arg-type]
            )
        raise TransportConfigError(
            f"unknown transport type {spec.type!r}. "
            f"Known types: local, ssh, host_agent (alias: ansible)"
        )


def judge_unreachable(
    verdict: ServiceVerdict,
    rows: Sequence[ProbeRow],
    results: Sequence[ProbeResult],
    guest: GuestCheck | None,
    network: net.NetworkStatus | None,
) -> ServiceVerdict:
    """What an UNKNOWN made of checks that could not connect really is.

    A check that never got through is not "could not tell" when the orchestrator's own
    network is fine: then the service is not reachable, and that is an outage.

        own network down          -> UNKNOWN (cause network:lan): nothing can be concluded
        guest running, or another
        required check answered   -> FAILED: it is up, but this part does not answer
        otherwise                 -> DOWN: not reachable (cause network:proxy when the
                                     checks go through a proxy that does not answer)

    UNKNOWN stays only for what really cannot be determined: no network of the orchestrator's own, no
    required check, a check that could not be run (bad config, a transport refusing).
    """
    if verdict.state is not HealthState.UNKNOWN or network is None:
        return verdict
    wanted = {r.name for r in rows if r.required and r.enabled}
    required = [r for r in results if r.probe_name in wanted and not r.details.get("skipped")]
    gone = [r for r in required if r.state is HealthState.UNKNOWN and r.details.get("unreachable")]
    if not gone:
        return verdict
    own = network.own_network_ok
    if own is None:
        return verdict  # nothing to judge by: no network check configured or answering
    names = ", ".join(f"{r.probe_name} ({r.message})" for r in gone)
    if own is False:
        lan = next((c for c in network.checks if c.name == "lan"), None)
        why = lan.message if lan is not None else "no network check answered"
        return verdict.model_copy(
            update={
                "reason": f"the orchestrator cannot reach its own network ({why}), so nothing "
                f"can be concluded: {verdict.reason}",
                "cause": "network:lan",
            }
        )
    answered = [r for r in required if r.state is HealthState.HEALTHY]
    if (guest is not None and guest.outcome == "up") or answered:
        up = "its guest is running" if guest is not None and guest.outcome == "up" else "it answers"
        return verdict.model_copy(
            update={
                "state": HealthState.FAILED,
                "reason": f"{up}, but {len(gone)} required probe(s) got no answer: {names}",
                "unreachable": True,
            }
        )
    via_proxy = network.proxy_ok is False and any(r.details.get("host_header") for r in gone)
    return verdict.model_copy(
        update={
            "state": HealthState.DOWN,
            "reason": f"not reachable: {names}"
            + (" (the proxy does not answer)" if via_proxy else ""),
            "cause": "network:proxy" if via_proxy else verdict.cause,
            "unreachable": True,
        }
    )


def can_verify(session: Session, service: Service) -> bool:
    """Whether ``service`` has an enabled, required probe: without one every verdict is
    UNKNOWN, so nothing can ever let a backup of it through."""
    rows = session.exec(select(ProbeRow).where(ProbeRow.service_id == service.id)).all()
    return any(r.required and r.enabled for r in rows)


class HealthEngine:
    """Scans services and persists the verdict."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        transport_factory: TransportFactory | None = None,
        proxmox: ProxmoxAdapter | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._transports = transport_factory or TransportFactory(self._settings)
        # Source for the guest gate. None -> no guest gate at all (exactly the
        # behaviour before it existed); every real construction site passes
        # the adapter bundle's Proxmox adapter.
        self._proxmox = proxmox

    def new_guest_cache(
        self, session: Session | None = None, network: net.NetworkStatus | None = None
    ) -> GuestStateCache | None:
        """A fresh guest-state cache, or None when there is no guest gate.
        The HealthScanner makes one per cycle and passes it to every scan.

        With a ``session`` the registry's node addresses become the Proxmox adapter's
        fallback hosts, and what nodes are judged by when no API answers at all."""
        if self._proxmox is None:
            return None
        nodes: list[tuple[str, str]] = []
        if session is not None:
            nodes = [(n.name, n.address) for n in session.exec(select(Node)).all() if n.address]
            self._proxmox.set_fallback_hosts([a for _, a in nodes])
        network = network or net.latest(max_age_s=2 * self._settings.health_scan_interval_s)
        return GuestStateCache(
            self._proxmox,
            nodes=nodes,
            own_network_ok=network.own_network_ok if network is not None else None,
            port=self._settings.proxmox_port,
        )

    def can_verify(self, session: Session, service: Service) -> bool:
        """Whether a scan of ``service`` could ever say HEALTHY: it has an enabled, required
        probe. Without one, :meth:`aggregate` always answers UNKNOWN, so a backup can tell it
        will be refused before waking anything for it."""
        return can_verify(session, service)

    async def scan(
        self,
        session: Session,
        service: Service,
        *,
        _cache: dict[str, ServiceVerdict] | None = None,
        _visiting: frozenset[str] | None = None,
        _guest_cache: GuestStateCache | None = None,
        _network: net.NetworkStatus | None = None,
    ) -> ServiceVerdict:
        """Run every probe for ``service`` and return the aggregated verdict.

        The guest gate runs first: if the service's node is offline or its
        guest is not running, the verdict is DOWN and no probe runs.

        Dependencies are scanned next. If one is not HEALTHY, this service
        short-circuits to UNKNOWN without running its own probes — they would be
        guaranteed to time out, and the resulting failures would describe the
        wrong problem.

        ``_guest_cache`` shares one Proxmox read across several scans (the
        HealthScanner's cycle). Without it this call makes its own, fresh one
        and shares that with the dependencies it scans — so the backup gate and
        the wake pipeline always judge the guest as it is at that moment.
        """
        cache = {} if _cache is None else _cache
        visiting = frozenset() if _visiting is None else _visiting
        # The cycle's own network check, or the last one when this is a one-off scan.
        network = _network or net.latest(max_age_s=2 * self._settings.health_scan_interval_s)
        guest_cache = (
            _guest_cache if _guest_cache is not None else self.new_guest_cache(session, network)
        )

        rows = session.exec(
            select(ProbeRow)
            .where(ProbeRow.service_id == service.id)
            .order_by(ProbeRow.order, ProbeRow.name)
        ).all()

        guest = await self._check_guest(session, service, guest_cache)
        if guest is not None and guest.down:
            down = self._down_verdict(guest, rows)
            cache[service.slug] = down
            self._persist(session, service, down)
            log.info(
                "health.scan.down",
                service=service.slug,
                verdict=down.state.value,
                reason=down.reason,
                skipped_probes=len(rows),
            )
            return down

        blocker = await self._check_dependencies(
            session, service, cache, visiting, guest_cache, network
        )
        if blocker is not None:
            if guest is not None:
                blocker = blocker.model_copy(
                    update={"probe_results": [guest.as_probe_result(), *blocker.probe_results]}
                )
            self._persist(session, service, blocker)
            log.info(
                "health.scan.blocked",
                service=service.slug,
                verdict=blocker.state.value,
                reason=blocker.reason,
            )
            cache[service.slug] = blocker
            return blocker

        results: list[ProbeResult] = []
        for row in rows:
            if not row.enabled:
                results.append(self._disabled_result(row))
                continue
            if row.needs_internet and network is not None and network.internet_ok is False:
                results.append(self._no_internet_result(row))
                continue
            results.append(await self.run_probe(row))

        verdict = judge_unreachable(self.aggregate(rows, results), rows, results, guest, network)
        if guest is not None:
            # The guest result is prepended AFTER aggregation: it is not a
            # probe row and must never count towards (or against) the verdict.
            reason = verdict.reason
            if guest.outcome == "unknown":
                reason = f"{reason} [{guest.message}; probes ran anyway]"
            verdict = verdict.model_copy(
                update={"reason": reason, "probe_results": [guest.as_probe_result(), *results]}
            )
        cache[service.slug] = verdict
        self._persist(session, service, verdict)
        log.info(
            "health.scan.complete",
            service=service.slug,
            verdict=verdict.state.value,
            reason=verdict.reason,
            probes=len(results),
        )
        return verdict

    async def _check_guest(
        self, session: Session, service: Service, guest_cache: GuestStateCache | None
    ) -> GuestCheck | None:
        """Run the guest gate, or return None when it does not apply (no
        Proxmox source given, or the service has no guest)."""
        # A sub-service has no guest of its own: it is judged against its root's.
        eg = effective_guest(session, service)
        if guest_cache is None or not has_guest(eg.kind, eg.guest_id):
            return None
        assert eg.guest_id is not None
        node = session.get(Node, eg.node_id) if eg.node_id is not None else None
        return await check_guest(
            guest_cache,
            node_name=node.name if node else None,
            guest_kind=eg.kind,
            guest_id=eg.guest_id,
        )

    @staticmethod
    def _disabled_result(row: ProbeRow) -> ProbeResult:
        """A switched-off probe: recorded as skipped, never run, never counted."""
        return ProbeResult(
            probe_name=row.name,
            kind=row.kind,
            state=HealthState.UNKNOWN,
            message="skipped — disabled",
            details={"skipped": True, "skipped_because": "disabled"},
        )

    @staticmethod
    def _no_internet_result(row: ProbeRow) -> ProbeResult:
        """A probe over the internet while the orchestrator has none: skipped, not counted."""
        return ProbeResult(
            probe_name=row.name,
            kind=row.kind,
            state=HealthState.UNKNOWN,
            message="skipped — the orchestrator's internet check fails",
            details={"skipped": True, "skipped_because": "no_internet"},
        )

    @staticmethod
    def _down_verdict(guest: GuestCheck, rows: Sequence[ProbeRow]) -> ServiceVerdict:
        """DOWN: the guest gate failed, so every probe is recorded as skipped."""
        why = "node offline" if guest.node_online is False else "guest stopped"
        skipped = [
            ProbeResult(
                probe_name=row.name,
                kind=row.kind,
                state=HealthState.UNKNOWN,
                message=f"skipped — {why}",
                details={"skipped": True, "skipped_because": "guest_down"},
            )
            for row in rows
        ]
        return ServiceVerdict(
            state=HealthState.DOWN,
            reason=(
                f"{guest.message} — probes not run. DOWN is not FAILED: nothing says "
                f"the data is bad, only that the service is not running."
            ),
            probe_results=[guest.as_probe_result(), *skipped],
        )

    async def _check_dependencies(
        self,
        session: Session,
        service: Service,
        cache: dict[str, ServiceVerdict],
        visiting: frozenset[str],
        guest_cache: GuestStateCache | None = None,
        network: net.NetworkStatus | None = None,
    ) -> ServiceVerdict | None:
        """Scan this service's dependencies. Return a blocking verdict, or None.

        The blocking verdict is always UNKNOWN, never FAILED — even when the
        dependency itself is FAILED. A broken gateway is definitive information
        about the *gateway*; about the service behind it nothing is learned,
        and marking it FAILED would make it a restore candidate on the strength
        of someone else's outage.
        """
        deps = list(service.depends_on or [])
        if not deps:
            return None

        for dep_slug in deps:
            if dep_slug in visiting:
                # validate_references catches cycles in the file; this guards the
                # DB path (a hand-edited row, or config drifted at runtime).
                return ServiceVerdict(
                    state=HealthState.UNKNOWN,
                    reason=(
                        f"dependency cycle detected at {dep_slug!r} — cannot establish "
                        f"health for {service.slug!r}"
                    ),
                    probe_results=[],
                )

            verdict = cache.get(dep_slug)
            if verdict is None:
                dep = session.exec(select(Service).where(Service.slug == dep_slug)).one_or_none()
                if dep is None:
                    return ServiceVerdict(
                        state=HealthState.UNKNOWN,
                        reason=(
                            f"depends on {dep_slug!r}, which is not in the registry — "
                            f"cannot establish health"
                        ),
                        probe_results=[],
                    )
                verdict = await self.scan(
                    session,
                    dep,
                    _cache=cache,
                    _visiting=visiting | {service.slug},
                    _guest_cache=guest_cache,
                    _network=network,
                )

            if verdict.state is HealthState.DOWN:
                # Name the cause plainly ("guest vm 9001 is stopped"), not the
                # whole DOWN explanation, which is about the dependency.
                cause = verdict.reason.split(" — ", 1)[0]
                return ServiceVerdict(
                    state=HealthState.UNKNOWN,
                    reason=(
                        f"blocked: dependency {dep_slug!r} is DOWN ({cause}). This service "
                        f"was not probed, so this is NOT evidence about {service.slug!r} "
                        f"itself."
                    ),
                    probe_results=[],
                    cause=f"service:{dep_slug}",
                )
            if verdict.state is not HealthState.HEALTHY:
                return ServiceVerdict(
                    state=HealthState.UNKNOWN,
                    reason=(
                        f"blocked: dependency {dep_slug!r} is {verdict.state.value.upper()} "
                        f"({verdict.reason}). This service was not probed, so this is "
                        f"NOT evidence about {service.slug!r} itself."
                    ),
                    probe_results=[],
                    cause=f"service:{dep_slug}",
                )

        return None

    async def run_probe(self, row: ProbeRow) -> ProbeResult:
        """Run exactly one probe and return its raw :class:`ProbeResult`.

        Public on purpose: this is what :meth:`scan` calls per-probe
        internally, and also the primitive behind "test this probe" in
        the CLI (``orchestrator-cli probe-test``) and the dashboard's
        service page — both bypass aggregation/persistence entirely and
        want to see exactly what one probe does, at once, for
        debugging a probe that's reporting UNKNOWN or FAILED.
        """
        probe_cls = get_probe_class(row.kind)
        if probe_cls is None:
            return ProbeResult(
                probe_name=row.name,
                kind=row.kind,
                state=HealthState.UNKNOWN,
                message=(f"no implementation registered for probe kind {row.kind.value!r}"),
                details={"config_error": True},
            )

        probe = probe_cls()
        transport: CommandTransport | None = None
        if probe.needs_transport:
            try:
                transport = self._transports.build(_spec_from_config(row.config))
            except TransportConfigError as exc:
                return ProbeResult(
                    probe_name=row.name,
                    kind=row.kind,
                    state=HealthState.UNKNOWN,
                    message=str(exc),
                    details={"config_error": True},
                )

        try:
            return await probe.run(row, transport=transport)
        except Exception as exc:
            # A probe implementation blowing up is an orchestrator bug, not a service verdict.
            # UNKNOWN keeps the gate closed without libelling the service.
            log.error(
                "health.probe.crashed",
                probe=row.name,
                kind=row.kind.value,
                error=str(exc),
                error_type=type(exc).__name__,
            )
            return ProbeResult(
                probe_name=row.name,
                kind=row.kind,
                state=HealthState.UNKNOWN,
                message=f"probe implementation raised {type(exc).__name__}: {exc}",
                details={"probe_bug": True, "indeterminate": True},
            )

    def aggregate(
        self, rows: list[ProbeRow] | tuple[ProbeRow, ...], results: list[ProbeResult]
    ) -> ServiceVerdict:
        """Combine probe results into one verdict. See the module docstring."""
        # A disabled probe never counts, even when it is required: its result is
        # only a "skipped" marker. With nothing else required this falls through to
        # the "no required probe -> UNKNOWN" rule below.
        required_by_name = {r.name for r in rows if r.required and r.enabled}
        required = [
            r for r in results if r.probe_name in required_by_name and not r.details.get("skipped")
        ]

        if not required:
            return ServiceVerdict(
                state=HealthState.UNKNOWN,
                reason=(
                    "no required probes are configured, so nothing has been verified — "
                    "add at least one probe with required: true before this service "
                    "can be backed up"
                ),
                probe_results=results,
            )

        failed = [r for r in required if r.state is HealthState.FAILED]
        if failed:
            names = ", ".join(f"{r.probe_name} ({r.message})" for r in failed)
            return ServiceVerdict(
                state=HealthState.FAILED,
                reason=f"{len(failed)} required probe(s) failed: {names}",
                probe_results=results,
            )

        unknown = [r for r in required if r.state is HealthState.UNKNOWN]
        if unknown:
            names = ", ".join(f"{r.probe_name} ({r.message})" for r in unknown)
            return ServiceVerdict(
                state=HealthState.UNKNOWN,
                reason=f"{len(unknown)} required probe(s) were indeterminate: {names}",
                probe_results=results,
            )

        return ServiceVerdict(
            state=HealthState.HEALTHY,
            reason=f"all {len(required)} required probe(s) passed",
            probe_results=results,
        )

    def _persist(self, session: Session, service: Service, verdict: ServiceVerdict) -> None:
        """Write the verdict to ServiceState so the dashboard and the gate agree."""
        state = session.get(ServiceState, service.id)
        if state is None:
            state = ServiceState(service_id=service.id)  # type: ignore[arg-type]
            session.add(state)
        state.last_verdict = verdict.state
        state.last_verdict_at = datetime.now(UTC)
        state.last_probe_results = [r.model_dump(mode="json") for r in verdict.probe_results]
        state.notes = verdict.reason
        session.add(state)
        session.commit()
