"""The tools an assistant can call.

Each tool names the scope it needs and how risky a call is:

* ``read``       looks, changes nothing
* ``act``        changes something, runs at once, is logged (and audited like any action)
* ``dangerous``  waits for a person to approve it (``mcp/approvals.py``); needs the ``propose``
                 scope as well, so a token that was never meant to ask for these cannot

The tools call the same code the dashboard's buttons do (the route functions), so every guard
those have - mid-backup refusals, deploy guards, the one switch - applies here unchanged.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func
from sqlmodel import Session, col, desc, select

from orchestrator import __version__
from orchestrator.config import Settings
from orchestrator.db.models import (
    McpGrant,
    Node,
    PendingApproval,
    PipelineRun,
    Service,
    ServiceState,
)
from orchestrator.db.session import get_engine
from orchestrator.domain.enums import ApprovalKind, ApprovalStatus, HealthState, PipelineKind
from orchestrator.logging_setup import get_logger

log = get_logger(__name__)

READ, ACT, DANGEROUS = "read", "act", "dangerous"


class ToolError(Exception):
    """A call that cannot be carried out; the message goes back to the assistant."""


@dataclass
class ToolContext:
    session: Session
    adapters: Any
    settings: Settings
    #: Who the audit log and the run history name: ``mcp:<connection label>``.
    actor: str
    grant: McpGrant | None = None

    @property
    def admin(self) -> Any:
        """Stands in for the logged-in admin the route functions expect (they read the name)."""
        return SimpleNamespace(username=self.actor)


Runner = Callable[[ToolContext, dict[str, Any]], Awaitable[Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    scope: str
    run: Runner
    properties: dict[str, dict[str, Any]] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    risk: str | Callable[[dict[str, Any]], str] = READ
    #: One line for the approval page: what happens if a person says yes.
    consequence: Callable[[dict[str, Any]], str] | None = None
    #: Raises ToolError for a call that could never succeed, before anyone is asked to
    #: approve it (the run checks again: things can change while it waits). May be async.
    precheck: Callable[[ToolContext, dict[str, Any]], Awaitable[None] | None] | None = None

    def risk_of(self, args: dict[str, Any]) -> str:
        return self.risk(args) if callable(self.risk) else self.risk

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
            "additionalProperties": False,
        }

    @property
    def possibly_dangerous(self) -> bool:
        return callable(self.risk) or self.risk == DANGEROUS

    @property
    def writes(self) -> bool:
        return callable(self.risk) or self.risk != READ

    def listing(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": not self.writes,
                "destructiveHint": self.possibly_dangerous,
                "idempotentHint": not self.writes,
                "openWorldHint": False,
            },
        }


# -- arguments ---------------------------------------------------------------------------------

_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
}


def validate(tool: Tool, args: Any) -> dict[str, Any]:
    """The arguments, or a ToolError saying what is wrong. No unknown keys, no wrong types."""
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("arguments must be an object")
    for key in tool.required:
        if key not in args:
            raise ToolError(f"missing argument: {key}")
    out: dict[str, Any] = {}
    for key, value in args.items():
        spec = tool.properties.get(key)
        if spec is None:
            raise ToolError(f"unknown argument: {key}")
        kind = spec.get("type", "string")
        ok = isinstance(value, _TYPES[kind]) and not (kind == "integer" and isinstance(value, bool))
        if not ok:
            raise ToolError(f"{key} must be a {kind}")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"{key} must be one of: {', '.join(map(str, spec['enum']))}")
        if kind == "integer":
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolError(f"{key} must be at least {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolError(f"{key} must be at most {spec['maximum']}")
        out[key] = value
    return out


def _s(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "string", "description": description, **extra}


def _i(description: str, **extra: Any) -> dict[str, Any]:
    return {"type": "integer", "description": description, **extra}


def _b(description: str) -> dict[str, Any]:
    return {"type": "boolean", "description": description}


SLUG = _s("The service's slug, as list_services shows it")


async def _call(coro: Awaitable[Any]) -> Any:
    """Run a route function; its HTTP errors become the message the assistant reads."""
    try:
        return await coro
    except HTTPException as exc:
        raise ToolError(f"{exc.status_code}: {exc.detail}") from exc


def _limit(a: dict[str, Any], default: int = 20, top: int = 100) -> int:
    return max(1, min(int(a.get("limit", default)), top))


# -- read --------------------------------------------------------------------------------------


async def _list_services(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dashboard

    rows = await dashboard.list_services(ctx.session)
    states = {s.service_id: s for s in ctx.session.exec(select(ServiceState)).all()}
    ids = {s.slug: s.id for s in ctx.session.exec(select(Service)).all()}
    out = []
    for row in rows:
        if a.get("group") and row["group"] != a["group"]:
            continue
        sid = ids.get(str(row["slug"]))
        st = states.get(sid) if sid is not None else None
        out.append(
            {
                **{k: row[k] for k in ("slug", "name", "enabled", "parent", "group", "node")},
                "guest": f"{row['guest_kind']}/{row['guest_id']}" if row["guest_id"] else None,
                "ip": row["effective_ip"] or None,
                "health": st.last_verdict.value if st else HealthState.UNKNOWN.value,
                "health_at": st.last_verdict_at.isoformat() if st and st.last_verdict_at else None,
            }
        )
    if a.get("health"):
        out = [r for r in out if r["health"] == a["health"]]
    return out


async def _get_service(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dashboard

    return await _call(dashboard.get_service(a["slug"], ctx.session))


async def _health_history(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dashboard

    return await _call(
        dashboard.get_service_health_history(a["slug"], ctx.session, _limit(a, 20, 200))
    )


async def _linked_state(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import linked

    if a.get("slug"):
        return await _call(linked.linked_state(a["slug"], ctx.session, ctx.adapters, ctx.settings))
    return await _call(linked.linked_all(ctx.session, ctx.adapters, ctx.settings))


async def _activity(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers.activity import KINDS, build_feed

    kind = a.get("kind")
    if kind and kind not in KINDS:
        raise ToolError(f"kind must be one of: {', '.join(KINDS)}")
    return build_feed(
        ctx.session,
        service=a.get("service"),
        kind=kind,
        problems=bool(a.get("problems", False)),
        since_hours=a.get("since_hours"),
        q=a.get("q"),
        limit=_limit(a, 30, 200),
    )


async def _list_backups(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import backup

    return await backup.list_backups(ctx.session, a.get("slug"), _limit(a, 20, 100))


async def _backup_plan(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import backup

    return await _call(backup.backup_plan(ctx.session, a["slug"], a.get("policy")))


def _retention_policy(ctx: ToolContext, slug: str) -> Any:
    """The backup policy whose retention applies to ``slug``, or a ToolError saying why none."""
    from orchestrator.db.models import BackupPolicy

    svc = ctx.session.exec(select(Service).where(Service.slug == slug)).one_or_none()
    if svc is None:
        raise ToolError(f"no service {slug!r}")
    policy = (
        ctx.session.get(BackupPolicy, svc.backup_policy_id)
        if svc.backup_policy_id is not None
        else None
    )
    if policy is None:
        raise ToolError(f"{slug} has no backup policy, so no retention to apply")
    return policy


async def _retention(ctx: ToolContext, a: dict[str, Any], *, preview: bool) -> Any:
    from orchestrator.adapters.errors import AdapterError
    from orchestrator.scheduler.retention import RetentionError, enforce_retention

    policy = _retention_policy(ctx, a["slug"])
    try:
        result = await enforce_retention(
            ctx.session, ctx.adapters.pbs, policy, a["slug"], settings=ctx.settings,
            actor=ctx.actor, preview=preview,
        )  # fmt: skip
    except (RetentionError, AdapterError, ValueError) as exc:
        ctx.session.rollback()
        raise ToolError(f"PBS would not prune {a['slug']}: {exc}") from exc
    ctx.session.commit()
    out = result.as_dict()
    out["policy"], out["retention"] = policy.name, policy.retention
    out["would_remove" if preview else "removed"] = out.pop("pruned")
    return out


async def _retention_preview(ctx: ToolContext, a: dict[str, Any]) -> Any:
    return await _retention(ctx, a, preview=True)


async def _apply_retention(ctx: ToolContext, a: dict[str, Any]) -> Any:
    return await _retention(ctx, a, preview=False)


def _apply_retention_precheck(ctx: ToolContext, a: dict[str, Any]) -> None:
    from orchestrator.scheduler.retention import COUNT_KEYS

    policy = _retention_policy(ctx, a["slug"])
    if not any(k in (policy.retention or {}) for k in COUNT_KEYS):
        raise ToolError(f"policy {policy.name!r} keeps everything: nothing would be pruned")


def _running_scheduler() -> Any:
    from orchestrator.scheduler import current

    scheduler = current()
    if scheduler is None or not scheduler.running:
        raise ToolError("the backup scheduler is not running (SCHEDULER_ENABLED=false?)")
    return scheduler


async def _list_cleanup_policies(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.db.models import CleanupPolicy
    from orchestrator.scheduler import current
    from orchestrator.web.routers.cleanup_policies import cleanup_to_dict

    rows = ctx.session.exec(select(CleanupPolicy).order_by(CleanupPolicy.name)).all()
    return [cleanup_to_dict(ctx.session, c, current()) for c in rows]


async def _backup_queue(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.scheduler import current

    scheduler = current()
    return scheduler.queue() if scheduler is not None else {"held": None, "jobs": []}


def _run_cleanup_precheck(ctx: ToolContext, a: dict[str, Any]) -> None:
    from orchestrator.db.models import CleanupPolicy

    name = a.get("name")
    if not ctx.session.exec(select(CleanupPolicy).where(CleanupPolicy.name == name)).first():
        raise ToolError(f"no cleanup policy {name!r}")
    _running_scheduler()


async def _run_cleanup(ctx: ToolContext, a: dict[str, Any]) -> Any:
    _run_cleanup_precheck(ctx, a)
    scheduler = _running_scheduler()
    name, actor = a["name"], ctx.actor
    task = asyncio.create_task(
        scheduler.run_cleanup(name, actor=actor, reason=f"asked by {actor}"),
        name=f"mcp-cleanup:{name}",
    )
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return {
        "queued": True,
        "cleanup": name,
        "queue": scheduler.queue(),
        "next": "poll list_runs with kind=cleanup, then get_run; it waits for PBS's GC",
    }


async def _list_runs(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import backup

    runs = await backup.list_runs(ctx.session, _limit(a, 20, 100), a.get("slug"), None)
    kind = a.get("kind")
    if kind:
        runs = [r for r in runs if r["kind"] == kind]
    return [{k: v for k, v in r.items() if k != "steps"} for r in runs]


async def _get_run(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import backup

    return await _call(backup.get_run(a["run_id"], ctx.session))


async def _deploy_history(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import deploys

    return await _call(deploys.deploy_history(a["slug"], ctx.session, _limit(a, 10, 50)))


async def _infra_status(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    return await infra.infra_status(ctx.adapters, ctx.settings, ctx.session)


async def _nodes(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    return await infra.nodes_status(ctx.session, ctx.adapters)


async def _guests(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    return await _call(infra.list_guests(ctx.adapters, ctx.session, a.get("node")))


async def _disk_usage(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    if a.get("refresh"):
        return await _call(
            infra.check_disks_now(ctx.session, ctx.adapters, ctx.settings, a.get("node"))
        )
    return await infra.disk_usage(ctx.session, a.get("node"))


async def _proxy_hosts(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import proxy_hosts

    rows = await proxy_hosts.list_proxy_hosts(ctx.session, ctx.settings, ctx.adapters)
    keep = (
        "hostname",
        "upstream",
        "service_model",
        "enabled",
        "router_provider",
        "service_slug",
        "sync_state",
        "sync_changes",
        "read_only",
        "live_status",
        "served",
    )
    from orchestrator.registry.proxy_push import TRAEFIK_MANAGER_ROUTE_REF_KEY

    return [
        {
            **{k: r[k] for k in keep if k in r},
            # Which Traefik Manager route this record points at (None: matched by hostname).
            "route_ref": (r.get("extra") or {}).get(TRAEFIK_MANAGER_ROUTE_REF_KEY),
        }
        for r in rows
    ]


async def _portainer_stacks(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import portainer

    return await _call(
        portainer.stacks(ctx.adapters, ctx.session, a.get("endpoint_id"), a.get("instance") or None)
    )


async def _portainer_containers(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import portainer

    return await _call(
        portainer.containers(
            a["endpoint_id"],
            ctx.adapters,
            ctx.session,
            a.get("stack"),
            not a.get("running_only"),
            a.get("instance") or None,
        )
    )


async def _container_logs(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import portainer

    out = await _call(
        portainer.container_logs(
            a["endpoint_id"],
            a["container"],
            ctx.adapters,
            _limit(a, 100, 1000),
            None,
            True,
            a.get("instance") or None,
        )
    )
    return out["lines"]


async def _list_dumps(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dumps

    if a.get("slug"):
        out = await _call(dumps.get_dump(a["slug"], ctx.session, ctx.settings))
        out.pop("restore_hint", None)
        return out
    return await dumps.all_dumps(ctx.session)


async def _status(ctx: ToolContext, a: dict[str, Any]) -> Any:
    states = ctx.session.exec(select(ServiceState)).all()
    bad = [s for s in states if s.last_verdict is not HealthState.HEALTHY]
    slugs = {s.id: s.slug for s in ctx.session.exec(select(Service)).all()}
    waiting = ctx.session.exec(
        select(PendingApproval).where(
            PendingApproval.kind == ApprovalKind.MCP_ACTION,
            PendingApproval.status == ApprovalStatus.PENDING,
        )
    ).all()
    return {
        "version": __version__,
        "dry_run": ctx.settings.dry_run,
        "services": len(slugs),
        "not_healthy": sorted(
            f"{slugs.get(s.service_id, s.service_id)}={s.last_verdict.value}" for s in bad
        ),
        "nodes": ctx.session.exec(select(func.count()).select_from(Node)).one(),
        "requests_waiting_for_a_person": len(waiting),
        "you": {
            "connection": ctx.grant.label if ctx.grant else None,
            "scopes": list(ctx.grant.scopes) if ctx.grant else [],
            "ask_before_every_change": bool(ctx.grant and ctx.grant.confirm_writes),
        },
    }


async def _get_request(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.mcp import approvals

    return approvals.request_view(ctx.session, ctx.settings, a["request_id"], ctx.grant)


# -- act ---------------------------------------------------------------------------------------

_BACKGROUND: set[asyncio.Task[Any]] = set()


async def _run_backup(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import backup

    slug = a["slug"]
    if ctx.session.exec(select(Service).where(Service.slug == slug)).first() is None:
        raise ToolError(f"no service {slug!r}")
    adapters, settings, actor = ctx.adapters, ctx.settings, ctx.actor
    verify, wake = a.get("verify", True), a.get("wake", True)

    from orchestrator import scheduler

    sched = scheduler.current()
    if sched is not None and sched.running:
        # In the queue like every other backup: one per service, in the same wake as the rest.
        try:
            out = await backup.start_backup(
                ctx.session, adapters, settings, slug, actor=actor, verify=verify, wake=wake
            )
        except HTTPException as exc:
            detail = exc.detail
            msg = detail.get("message") if isinstance(detail, dict) else detail
            raise ToolError(f"{exc.status_code}: {msg}") from exc
        return {
            "started": out.get("status") == "running",
            "queued": True,
            "service": slug,
            "job_id": out.get("job_id"),
            "run_id": out.get("run_id"),
            "ahead": out.get("ahead", 0),
            "next": "Queued behind what runs now. Poll get_run(run_id); with no run_id yet, "
            f"backup_queue shows it, or list_runs(slug='{slug}', kind='backup').",
        }

    async def go() -> dict[str, Any]:
        with Session(get_engine()) as s:
            try:
                return await backup.run_backup(
                    s, adapters, settings, slug, actor=actor, verify=verify, wake=wake
                )
            except HTTPException as exc:
                return {"status": "failed", "error": f"{exc.status_code}: {exc.detail}"}
            except Exception as exc:  # the run row records it; do not lose the task silently
                log.exception("mcp.backup.crashed", service=slug)
                return {"status": "failed", "error": str(exc)}

    task = asyncio.create_task(go(), name=f"mcp-backup:{slug}")
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    done, _ = await asyncio.wait({task}, timeout=3.0)
    if done:
        result = task.result()
        if result.get("status") == "failed" and result.get("error") and "id" not in result:
            raise ToolError(str(result["error"]))
        return {k: v for k, v in result.items() if k != "steps"}
    latest = ctx.session.exec(
        select(PipelineRun)
        .where(
            PipelineRun.kind == PipelineKind.BACKUP,
            col(PipelineRun.service_id).in_(select(Service.id).where(Service.slug == slug)),
        )
        .order_by(desc(PipelineRun.started_at))
        .limit(1)
    ).first()
    return {
        "started": True,
        "service": slug,
        "run_id": latest.id if latest else None,
        "next": "A backup takes a while (it may wake a node first). Poll get_run(run_id) or "
        f"list_runs(slug='{slug}', kind='backup').",
    }


async def _run_dump(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dumps

    out = await _call(dumps.run_dump(a["slug"], ctx.session, ctx.adapters, ctx.settings, ctx.admin))
    out["next"] = "A dump takes seconds to minutes. Poll get_run(run_id)."
    return {k: v for k, v in out.items() if k != "steps"}


async def _deploy(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import deploys

    body = deploys.DeployIn(
        guards=not a.get("skip_guards", False),
        guards_only=a.get("guards_only", False),
        reason=a.get("reason", ""),
    )
    out = await _call(
        deploys.deploy(a["slug"], body, ctx.session, ctx.adapters, ctx.settings, ctx.admin)
    )
    out["next"] = "A deploy takes minutes. Poll get_run(run_id) or deploy_history(slug)."
    return out


async def _wake(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import wake

    out = wake.start_wake(ctx.session, ctx.adapters, ctx.settings, a["slug"], actor=ctx.actor)
    out["next"] = "Waking takes a while. Poll get_run(run_id)."
    return {k: v for k, v in out.items() if k != "steps"}


async def _node_power(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    return await _call(
        infra.apply_node_power(
            ctx.session,
            ctx.adapters,
            ctx.actor,
            a["node"],
            a["action"],
            force=a.get("force", False),
        )
    )


async def _switch(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import linked

    body = linked.SwitchIn(
        state=a["state"],
        include_guest=a.get("include_guest", False),
        restore_children=a.get("restore_children", False),
    )
    return await _call(
        linked.switch(a["slug"], body, ctx.session, ctx.adapters, ctx.settings, ctx.admin)
    )


async def _service_action(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import actions

    message = await _call(
        actions.do_service_action(
            ctx.session,
            ctx.adapters,
            ctx.settings,
            ctx.actor,
            a["slug"],
            a["action"],
            target=a.get("target", "service"),
        )
    )
    return {"slug": a["slug"], "action": a["action"], "message": message}


async def _stack_action(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import stacks

    return await _call(
        stacks.stack_action(
            a["endpoint_id"], a["stack"], a["action"], ctx.session, ctx.adapters, ctx.admin
        )
    )


async def _container_action(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import stacks

    return await _call(
        stacks.container_action(
            a["endpoint_id"], a["container"], a["action"], ctx.session, ctx.adapters, ctx.admin
        )
    )


async def _propose_restore(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import approvals

    out = await _call(approvals.propose(a["slug"], ctx.session, ctx.settings, ctx.admin))
    out["next"] = "Nothing happens until a person approves the restore at the link in 'url'."
    return out


# -- configure ---------------------------------------------------------------------------------
# The same writes the Service page's drawers and the Portainer page's Adopt make. Secrets never
# pass through here: a deploy webhook's secret is made on the service page.


def _split(value: str) -> list[str]:
    return [x.strip() for x in value.replace(";", ",").split(",") if x.strip()]


def _service_row(ctx: ToolContext, slug: str) -> Service:
    svc = ctx.session.exec(select(Service).where(Service.slug == slug)).one_or_none()
    if svc is None:
        raise ToolError(f"no service {slug!r}")
    return svc


def _update(ctx: ToolContext, slug: str, **changes: Any) -> dict[str, Any]:
    from orchestrator.web.routers.dashboard import ServiceUpdate, apply_service_update

    try:
        return apply_service_update(ctx.session, ctx.actor, slug, ServiceUpdate(**changes))
    except HTTPException as exc:
        raise ToolError(f"{exc.status_code}: {exc.detail}") from exc


async def _adopt_stack(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.registry import adopt as adoption
    from orchestrator.registry.adopt import StackError

    try:
        found = await adoption.suggest(
            ctx.session,
            ctx.adapters,
            a["endpoint_id"],
            a["stack"],
            parent=a.get("parent"),
            instance=a.get("instance"),
        )
    except StackError as exc:
        raise ToolError(str(exc)) from exc
    parent = a.get("parent") or found.parent
    if not parent:
        raise ToolError(
            "say which service it runs under (parent): one of "
            + ", ".join(p["slug"] for p in found.parents)
        )
    hosts = (
        _split(a["hosts"]) if "hosts" in a else [h["hostname"] for h in found.hosts]
    )  # by default: the proxy hosts that point at a port the stack publishes
    plan = adoption.AdoptPlan(
        endpoint_id=a["endpoint_id"],
        stack=a["stack"],
        slug=a.get("slug") or found.slug,
        parent=parent,
        instance=a.get("instance") or found.instance,
        name=a.get("name") or found.name,
        group=a.get("group", ""),
        hosts=hosts,
        probes=a.get("probes", True),
        deploy=a.get("deploy") if a.get("deploy") != "" else None,
    )
    try:
        result = await adoption.adopt(ctx.session, ctx.adapters, ctx.settings, ctx.actor, plan)
    except StackError as exc:
        raise ToolError(str(exc)) from exc
    out = {k: v for k, v in result.as_dict().items() if k != "webhook_secret"}
    out["next"] = "Check it with get_service(slug). Proxy host changes are pushed by themselves."
    return out


_DUMP_KEYS = ("type", "database", "container", "user", "path", "command", "schedule")


async def _set_dump(ctx: ToolContext, a: dict[str, Any]) -> Any:
    svc = _service_row(ctx, a["slug"])
    if a.get("clear"):
        _update(ctx, a["slug"], dump={})
        return {"slug": a["slug"], "dump": None}
    cfg = dict(svc.dump or {})
    for key in (*_DUMP_KEYS, "keep", "keep_days", "enabled"):
        if key in a:
            cfg[key] = a[key]
    out = _update(ctx, a["slug"], dump=cfg)
    return {
        "slug": a["slug"],
        "dump": out.get("dump", cfg),
        "next": f"Try it with run_dump(slug='{a['slug']}'), then list_dumps(slug).",
    }


def _dump_risk(a: dict[str, Any]) -> str:
    # A command dump runs a shell command of the caller's choosing in a container.
    return DANGEROUS if a.get("type") == "command" or "command" in a else ACT


async def _set_deploy(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.deploy.policy import normalize_deploy, preset

    svc = _service_row(ctx, a["slug"])
    if a.get("clear"):
        _update(ctx, a["slug"], deploy={})
        return {"slug": a["slug"], "deploy": None}
    try:
        cfg = preset(a["preset"]) if "preset" in a else normalize_deploy(svc.deploy or {})
    except ValueError as exc:
        raise ToolError(str(exc)) from exc
    old_hook = normalize_deploy(svc.deploy or {})["trigger"]["webhook"] if svc.deploy else None
    hook = old_hook
    if "webhook" in a:
        hook = {"provider": a["webhook"], "branch": a.get("branch", "")} if a["webhook"] else None
    elif hook and "branch" in a:
        hook = {**hook, "branch": a["branch"]}
    cfg["trigger"] = {"webhook": hook}
    if "keep" in a:
        keep = cfg["guard"]["pre"].get("keep_previous")
        if not keep:
            raise ToolError("keep needs the probes+keep3 preset (or keep_previous) first")
        keep["keep"] = a["keep"]
    for key in ("on_failure", "enabled"):
        if key in a:
            cfg[key] = a[key]
    out = _update(ctx, a["slug"], deploy=cfg)
    note = (
        "Get the webhook's key and a ready deploy command with deploy_command(slug, "
        "create_if_missing=true), or on the service page (Deploys - Webhook and GitHub)."
        if hook
        else "Deploys run from deploy_service, the service page or the CLI."
    )
    return {"slug": a["slug"], "deploy": out.get("deploy", cfg), "next": note}


async def _deploy_command(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import hooks

    body = hooks.CommandIn(create=bool(a.get("create_if_missing", False)))
    out = await _call(hooks.deploy_command(a["slug"], ctx.session, ctx.settings, ctx.admin, body))
    out.pop("github_inline_key", None)  # long; the service page has it
    out["next"] = (
        "Run commands.deploy to deploy (guarded); its answer has run_id - put it in "
        "commands.status to read the result. This key was audited as shown to you."
    )
    return out


async def _set_stack_git(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.registry import stacks as stack_ops
    from orchestrator.registry.adopt import StackError

    reference = a.get("reference")
    if not reference:
        adapter = ctx.adapters.portainer_for(a.get("instance") or "")
        stack = (
            await adapter.get_stack(a["endpoint_id"], a["stack"]) if adapter is not None else None
        )
        if stack is None or stack.git is None:
            raise ToolError(f"{a['stack']!r} is not a Git stack on environment {a['endpoint_id']}")
        reference = stack.git.reference or "refs/heads/main"
    try:
        message = await stack_ops.set_git(
            ctx.session,
            ctx.adapters,
            ctx.actor,
            a["endpoint_id"],
            a["stack"],
            reference=reference,
            auto_update_interval=a.get("auto_update_interval") or None,
            instance=a.get("instance"),
        )
    except StackError as exc:
        raise ToolError(str(exc)) from exc
    return {"stack": a["stack"], "message": message}


async def _link_proxy_host(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.db.models import ProxyHost
    from orchestrator.registry import adopt as adoption

    ph = ctx.session.exec(
        select(ProxyHost).where(ProxyHost.hostname == a["hostname"])
    ).one_or_none()
    if ph is None:
        raise ToolError(f"no proxy host {a['hostname']!r}")
    svc = _service_row(ctx, a["slug"]) if a.get("slug") else None
    adoption.link_host(ctx.session, ctx.settings, ctx.actor, ph, svc)
    ctx.session.commit()
    return {
        "hostname": ph.hostname,
        "service": svc.slug if svc else None,
        "next": "The route in Traefik Manager follows on the next push (by itself).",
    }


def _proxy_host_row(ctx: ToolContext, hostname: str) -> Any:
    from orchestrator.db.models import ProxyHost

    ph = ctx.session.exec(
        select(ProxyHost).where(ProxyHost.hostname == hostname.strip().lower())
    ).first()
    if ph is None:
        raise ToolError(f"no proxy host {hostname!r}")
    return ph


async def _proxy_backends(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import proxy_hosts

    ph = _proxy_host_row(ctx, a["hostname"])
    assert ph.id is not None
    return await _call(proxy_hosts.get_backends(ph.id, ctx.session, ctx.adapters))


async def _proxy_inv(ctx: ToolContext, a: dict[str, Any]) -> tuple[Any, Any, str]:
    from orchestrator.registry import proxy_inventory as pi
    from orchestrator.registry.proxy_push import owned_hosts

    source = str(a.get("source") or "")
    scoped = ctx.adapters.with_proxy(source)
    src = source or getattr(ctx.adapters, "default_proxy", "") or "default"
    inv = await pi.read(
        scoped.proxy,
        source=src,
        hosts=owned_hosts(ctx.session, scoped),
        settings=ctx.settings,
        fresh=bool(a.get("fresh")),
    )
    if inv is None:
        raise ToolError("This proxy cannot list its routers (no Traefik Manager, or dry run).")
    return pi, inv, src


async def _proxy_inventory(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from dataclasses import asdict

    pi, inv, _src = await _proxy_inv(ctx, a)
    part = str(a.get("part") or "routers")
    q = str(a.get("q") or "").lower()
    rows: list[dict[str, Any]] = []
    if part == "routers":
        rows = [{**asdict(r), "goes_to": pi.goes_to(inv, r)} for r in inv.routers]
    elif part == "middlewares":
        rows = [asdict(m) for m in inv.middlewares]
    elif part == "backends":
        rows = [asdict(b) for b in inv.backends]
    elif part == "transports":
        rows = [asdict(t) for t in inv.transports]
    if q:
        rows = [r for r in rows if q in json.dumps(r, default=str).lower()]
    return {
        "read_at": inv.read_at,
        "part": part,
        "count": len(rows),
        "errors": inv.errors,
        "transports_known": inv.transports_known,
        "rows": rows,
    }


async def _proxy_review(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from sqlmodel import select

    from orchestrator.db.models import Service
    from orchestrator.registry.proxy_push import owned_hosts

    pi, inv, src = await _proxy_inv(ctx, a)
    slugs = list(ctx.session.exec(select(Service.slug)).all())
    hosts = owned_hosts(ctx.session, ctx.adapters.with_proxy(str(a.get("source") or "")))
    rep = pi.report(
        inv,
        pi.findings(inv, service_slugs=slugs, service_of=pi.linked_services(ctx.session, hosts)),
    )
    if a.get("markdown"):
        return pi.to_markdown(rep, source=src)
    return rep


# -- dangerous ---------------------------------------------------------------------------------


async def _adoptable(ctx: ToolContext, ph: Any) -> Any:
    """The route Adopt would point ``ph`` at, or a ToolError saying why there is none."""
    from orchestrator.registry.proxy_push import adoptable_route

    proxy = ctx.adapters.with_proxy(ph.source_id).proxy
    routes = await proxy.list_routes()
    if routes is None:
        raise ToolError(
            "Traefik Manager could not be read"
            + (f": {proxy.read_error}" if getattr(proxy, "read_error", None) else "")
        )
    route = adoptable_route(proxy, ph, routes)
    if route is None:
        raise ToolError(
            f"{ph.hostname} already points at its route, or no route this orchestrator did "
            "not create serves it: nothing to adopt"
        )
    return route


async def _adopt_route_precheck(ctx: ToolContext, a: dict[str, Any]) -> None:
    await _adoptable(ctx, _proxy_host_row(ctx, a["hostname"]))


async def _adopt_route(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import proxy_hosts

    ph = _proxy_host_row(ctx, a["hostname"])
    return await _call(proxy_hosts.adopt_live_route(ctx.session, ctx.actor, ctx.adapters, ph))


async def _edit_proxy_backends(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import proxy_hosts

    ph = _proxy_host_row(ctx, a["hostname"])
    edits = a.get("edits")
    if not isinstance(edits, list) or not edits:
        raise ToolError("edits must be a non-empty list")
    return await _call(
        proxy_hosts.apply_backend_edits(ctx.session, ctx.actor, ctx.adapters, ph, edits)
    )


def _edits_text(a: dict[str, Any]) -> str:
    parts = []
    for e in a.get("edits") or []:
        if not isinstance(e, dict):
            continue
        what = [
            k
            for k in ("servers", "health_check", "primary", "fallback", "weights", "mirrors")
            if k in e
        ]
        parts.append(f"{e.get('service')} ({', '.join(what) or 'nothing'})")
    return f"CHANGE the backends of {a.get('hostname')}: " + "; ".join(parts)


#: What edit_check may set on a check; the rest of its arguments say which check.
CHECK_FIELDS = (
    "name",
    "kind",
    "required",
    "enabled",
    "timeout_s",
    "config",
    "backup_waits",
    "needs_internet",
)


def _check_of(ctx: ToolContext, slug: str, check_id: int) -> Any:
    """The check ``check_id``, refused unless it belongs to ``slug`` (the approval page names
    the service, so a check of another service must never be the one changed)."""
    from orchestrator.web.routers import dashboard

    try:
        probe, svc = dashboard._get_probe(ctx.session, check_id)
    except HTTPException as exc:
        raise ToolError(f"{exc.status_code}: {exc.detail}") from exc
    if svc.slug != slug:
        raise ToolError(f"check {check_id} belongs to {svc.slug}, not {slug}")
    return probe


async def _edit_check(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from pydantic import ValidationError

    from orchestrator.web.routers import dashboard

    action, slug = a["action"], a["slug"]
    fields = {k: a[k] for k in CHECK_FIELDS if k in a}
    try:
        if action == "add":
            for key in ("name", "kind"):
                if key not in fields:
                    raise ToolError(f"add needs {key}")
            body = dashboard.ProbeCreate(**fields)
            return await _call(dashboard.create_probe(slug, body, ctx.session, ctx.admin))
        if "check_id" not in a:
            raise ToolError(f"{action} needs check_id (get_service lists each check's id)")
        probe = _check_of(ctx, slug, a["check_id"])
        if action == "delete":
            return await _call(dashboard.delete_probe(probe.id, ctx.session, ctx.admin))
        if not fields:
            raise ToolError("change needs at least one field to set")
        update = dashboard.ProbeUpdate(**fields)
        try:
            return dashboard.apply_probe_update(ctx.session, ctx.actor, probe.id, update)
        except HTTPException as exc:
            raise ToolError(f"{exc.status_code}: {exc.detail}") from exc
    except ValidationError as exc:
        raise ToolError(f"invalid check: {exc.errors()[0].get('msg', exc)}") from exc


def _edit_check_precheck(ctx: ToolContext, a: dict[str, Any]) -> None:
    """Refuse what could never apply, so a person is only asked about a change that will."""
    from orchestrator.web.routers import dashboard

    action, slug = a["action"], a["slug"]
    try:
        svc = dashboard._get_service(ctx.session, slug)
        if action == "add":
            for key in ("name", "kind"):
                if not a.get(key):
                    raise ToolError(f"add needs {key}")
            kind = dashboard._parse_probe_kind(a["kind"])
            assert svc.id is not None
            dashboard._check_probe_name_free(ctx.session, svc.id, a["name"])
            dashboard._validate_probe_config(kind, a.get("config") or {})
            return
        if "check_id" not in a:
            raise ToolError(f"{action} needs check_id (get_service lists each check's id)")
        probe = _check_of(ctx, slug, a["check_id"])
        if action == "delete":
            return
        if not any(k in a for k in CHECK_FIELDS):
            raise ToolError("change needs at least one field to set")
        if "name" in a:
            dashboard._check_probe_name_free(
                ctx.session, probe.service_id, a["name"], exclude_id=probe.id
            )
        if "kind" in a or "config" in a:
            kind = dashboard._parse_probe_kind(a["kind"]) if "kind" in a else probe.kind
            dashboard._validate_probe_config(kind, a.get("config", probe.config) or {})
    except HTTPException as exc:
        raise ToolError(f"{exc.status_code}: {exc.detail}") from exc


def _edit_check_text(a: dict[str, Any]) -> str:
    """The approval page's line: which service, which check, and exactly what is set."""
    slug, action = a.get("slug"), a.get("action")
    sets = ", ".join(
        f"{k}={json.dumps(a[k], sort_keys=True)}" for k in CHECK_FIELDS if k in a and k != "name"
    )
    if action == "add":
        req = "REQUIRED" if a.get("required", True) else "optional"
        return f"ADD {req} check {a.get('name')!r} to {slug}: {sets}"
    if action == "delete":
        return f"DELETE check {a.get('check_id')} of {slug}"
    rename = f" (rename to {a['name']!r})" if "name" in a else ""
    return f"CHANGE check {a.get('check_id')} of {slug}{rename}: {sets}"


async def _test_check(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import dashboard

    probe = _check_of(ctx, a["slug"], a["check_id"])
    return await _call(dashboard.test_probe(probe.id, ctx.session, ctx.settings))


async def _guest_power(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import infra

    body = infra.GuestPowerIn(action=a["action"])
    return await _call(
        infra.guest_power_action(a["node"], a["vmid"], body, ctx.session, ctx.adapters, ctx.admin)
    )


async def _delete_stack(ctx: ToolContext, a: dict[str, Any]) -> Any:
    from orchestrator.web.routers import stacks

    body = stacks.DeleteIn(
        confirm_name=a["confirm_name"],
        take_down=a.get("take_down", False),
        remove_services=a.get("remove_services", True),
    )
    return await _call(
        stacks.delete(
            a["endpoint_id"], a["stack"], body, ctx.session, ctx.adapters, ctx.settings, ctx.admin
        )
    )


def _deploy_risk(a: dict[str, Any]) -> str:
    return DANGEROUS if a.get("skip_guards") else ACT


def _node_risk(a: dict[str, Any]) -> str:
    return ACT if a.get("action") == "wake" else DANGEROUS


def _switch_risk(a: dict[str, Any]) -> str:
    return DANGEROUS if a.get("state") == "off" and a.get("include_guest") else ACT


def _service_action_risk(a: dict[str, Any]) -> str:
    guest = a.get("target") == "guest"
    return DANGEROUS if guest and a.get("action") in {"stop", "restart"} else ACT


def _guest_risk(a: dict[str, Any]) -> str:
    return DANGEROUS if a.get("action") == "stop" else ACT


def _slug_list(a: dict[str, Any]) -> str:
    return str(a.get("slug") or a.get("node") or "")


_ACTIONS = ["start", "stop", "restart"]

TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        # -- read
        Tool(
            "orchestrator_status",
            "Orchestrator status",
            "A one-call overview: version, dry-run mode, how many services and nodes, which "
            "services are not healthy, requests waiting for a person, and what this connection "
            "is allowed to do. Start here.",
            "read",
            _status,
        ),
        Tool(
            "list_services",
            "List services",
            "Every registered service with its parent, group, node, guest, IP and last health "
            "verdict (healthy / failed / unknown / down). Optionally only one group or verdict.",
            "read",
            _list_services,
            {
                "group": _s("Only services in this group"),
                "health": _s("Only this verdict", enum=[h.value for h in HealthState]),
            },
        ),
        Tool(
            "get_service",
            "Get a service",
            "Everything about one service: configuration, probes and their latest results, "
            "backup policy, controller, children, deploy settings.",
            "read",
            _get_service,
            {"slug": SLUG},
            ("slug",),
        ),
        Tool(
            "service_health_history",
            "Service health history",
            "The last health verdicts for a service, oldest first, with the reason for each.",
            "read",
            _health_history,
            {"slug": SLUG, "limit": _i("How many (default 20, max 200)", minimum=1, maximum=200)},
            ("slug",),
        ),
        Tool(
            "linked_state",
            "Linked state",
            "What is linked to a service (proxy hosts, Portainer stack or container, Proxmox "
            "guest), each as it is right now, and whether they agree. Without a slug: every "
            "service that has something linked.",
            "read",
            _linked_state,
            {"slug": SLUG},
        ),
        Tool(
            "recent_activity",
            "Recent activity",
            "The activity feed, newest first: wakes, backups, restores, switches, deploys, "
            "admin actions and alerts. Use problems=true to see only what failed.",
            "read",
            _activity,
            {
                "service": _s("Only this service"),
                "kind": _s("wake | backup | restore | switch | deploy | admin | alert"),
                "problems": _b("Only what failed"),
                "since_hours": _i("Only the last N hours", minimum=1, maximum=24 * 365),
                "q": _s("Text to look for"),
                "limit": _i("How many (default 30, max 200)", minimum=1, maximum=200),
            },
        ),
        Tool(
            "list_backups",
            "List backups",
            "Backup records (PBS snapshots), newest first, with size and whether they verified.",
            "read",
            _list_backups,
            {"slug": SLUG, "limit": _i("How many (default 20)", minimum=1, maximum=100)},
        ),
        Tool(
            "backup_plan",
            "Backup plan",
            "What a backup of a service would wake and in which order, and what could never "
            "be woken. Changes nothing.",
            "read",
            _backup_plan,
            {"slug": SLUG, "policy": _s("Preview under this backup policy instead")},
            ("slug",),
        ),
        Tool(
            "retention_preview",
            "Preview pruning old backups",
            "What the service's backup policy would remove from PBS now (PBS's own prune as a "
            "dry run), or PBS's reason when it would refuse. Changes nothing.",
            "read",
            _retention_preview,
            {"slug": SLUG},
            ("slug",),
        ),
        Tool(
            "list_cleanup_policies",
            "List cleanup policies",
            "The datastore cleanup policies: what each prunes, when it runs garbage collection, "
            "which backup policies run it (before or after their backups), its schedule and how "
            "its last run went (removed, GC result).",
            "read",
            _list_cleanup_policies,
        ),
        Tool(
            "backup_queue",
            "Show the backup queue",
            "Backup batches and cleanups running and waiting, in order, and what the queue "
            "holds awake between them (one wake of the storage for all of them).",
            "read",
            _backup_queue,
        ),
        Tool(
            "list_runs",
            "List pipeline runs",
            "Recent pipeline runs (backup, wake, restore, switch, deploy), newest first. "
            "Use get_run for the steps of one.",
            "read",
            _list_runs,
            {
                "slug": SLUG,
                "kind": _s("backup | wake | restore | switch | deploy"),
                "limit": _i("How many (default 20)", minimum=1, maximum=100),
            },
        ),
        Tool(
            "get_run",
            "Get a pipeline run",
            "One pipeline run with all its steps and any error. Poll this after starting a "
            "backup, deploy or wake.",
            "read",
            _get_run,
            {"run_id": _i("The run id", minimum=1)},
            ("run_id",),
        ),
        Tool(
            "deploy_history",
            "Deploy history",
            "A service's recent deploys with their steps and results.",
            "read",
            _deploy_history,
            {"slug": SLUG, "limit": _i("How many (default 10)", minimum=1, maximum=50)},
            ("slug",),
        ),
        Tool(
            "infra_status",
            "Infrastructure status",
            "Can the orchestrator reach Proxmox, PBS, the power manager, Portainer and every "
            "node? One check per system.",
            "read",
            _infra_status,
        ),
        Tool(
            "list_nodes",
            "List nodes",
            "The nodes with their live power state (power manager and Proxmox).",
            "read",
            _nodes,
        ),
        Tool(
            "list_guests",
            "List Proxmox guests",
            "Proxmox VMs and containers with their status and the service each one runs, and "
            "what each one's QEMU guest agent last reported (agent: state answers / not_answering "
            "/ not_enabled / no_permission, address, who is signed in and for how long, OS, "
            "freeze state, whether it is locked down). Read-only.",
            "read",
            _guests,
            {"node": _s("Only this node")},
        ),
        Tool(
            "disk_usage",
            "Disk usage of the guests",
            "How full each guest's filesystems are, fullest first: state full / low / ok, "
            "unmeasured (a VM without the QEMU guest agent) or off (not running), with every "
            "filesystem's mount, size and percent. From the last health cycle unless "
            "refresh=true, which reads them now.",
            "read",
            _disk_usage,
            {"node": _s("Only this node"), "refresh": _b("Read the disks now")},
        ),
        Tool(
            "list_proxy_hosts",
            "List proxy hosts",
            "The reverse-proxy hosts: hostname, upstream, enabled, which service, and where each "
            "stands against Traefik Manager (sync_state: in_sync, pending_create = not pushed "
            "yet, pending_update, detached, external, local) with what differs. service_model "
            "is what the live route really points at: its routers (by priority) and, for each, "
            "the strategy (single, failover, weighted, mirroring, internal) with every backend "
            "server, its role, health check, passHostHeader, transport and UP/DOWN.",
            "read",
            _proxy_hosts,
        ),
        Tool(
            "portainer_stacks",
            "Portainer stacks",
            "Portainer stacks with their containers and which service each is linked to.",
            "read",
            _portainer_stacks,
            {
                "endpoint_id": _i("Only this Portainer environment", minimum=1),
                "instance": _s("The Portainer connection id (default: the default one)"),
            },
        ),
        Tool(
            "portainer_containers",
            "Portainer containers",
            "Containers on a Portainer environment with their state and health.",
            "read",
            _portainer_containers,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "stack": _s("Only this stack's containers"),
                "running_only": _b("Leave out stopped containers"),
                "instance": _s("The Portainer connection id (default: the default one)"),
            },
            ("endpoint_id",),
        ),
        Tool(
            "container_logs",
            "Container logs",
            "The last log lines of a container. Secrets are redacted.",
            "read",
            _container_logs,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "container": _s("Container name or id"),
                "limit": _i("Lines (default 100, max 1000)", minimum=1, maximum=1000),
                "instance": _s("The Portainer connection id (default: the default one)"),
            },
            ("endpoint_id", "container"),
        ),
        Tool(
            "list_dumps",
            "List dumps",
            "The database dumps kept for services that are dumped on their own: how many, how "
            "big, the newest good one, the schedule. With a slug: that service's files and last run.",
            "read",
            _list_dumps,
            {"slug": SLUG},
        ),
        Tool(
            "get_request",
            "Check a request",
            "The state of a dangerous request you made earlier (waiting / approved / denied / "
            "expired) and, once a person approved it, what happened.",
            "read",
            _get_request,
            {"request_id": _s("The request_id you were given")},
            ("request_id",),
        ),
        # -- act
        Tool(
            "run_backup",
            "Run a backup",
            "Back up a service now (wakes what it needs first, dumps, verifies). It is queued "
            "behind the backups and cleanups running now, in the same wake; you get a job id "
            "and, once it started, a run id: poll get_run (backup_queue shows it while it "
            "waits). Refused when the service is excluded from backups or a backup of it is "
            "already running or queued.",
            "backup",
            _run_backup,
            {
                "slug": SLUG,
                "verify": _b("Run a PBS verify after the dump (default true)"),
                "wake": _b("Wake prerequisites and the target first (default true)"),
            },
            ("slug",),
            ACT,
        ),
        Tool(
            "run_dump",
            "Dump a database",
            "Dump one service's own database now (its dump tool runs inside its container, the "
            "output is compressed, checked and kept). Returns a run id; poll get_run. Refused "
            "when the service has no dump configured, its node or container is off, or one is running.",
            "backup",
            _run_dump,
            {"slug": SLUG},
            ("slug",),
            ACT,
        ),
        Tool(
            "propose_restore",
            "Propose a restore",
            "Ask for a service's guest to be restored from its latest verified backup. This "
            "only creates a proposal and alerts the admins; nothing is restored until a "
            "person approves it.",
            "backup",
            _propose_restore,
            {"slug": SLUG},
            ("slug",),
            ACT,
        ),
        Tool(
            "deploy_service",
            "Deploy a service",
            "Redeploy a service through its configured deploy method, with its pre-guards "
            "(health, fresh backup, ...) and post-checks. guards_only=true only runs the "
            "guards and reports. skip_guards=true bypasses them and needs a written reason "
            "and a person's approval.",
            "deploy",
            _deploy,
            {
                "slug": SLUG,
                "guards_only": _b("Run the pre-guards and report; change nothing"),
                "skip_guards": _b("Bypass the guards (needs reason; a person must approve)"),
                "reason": _s("Why, for an unguarded deploy (audited)"),
            },
            ("slug",),
            _deploy_risk,
            lambda a: (
                f"Deploy {a.get('slug')} WITHOUT its guards. Reason: {a.get('reason') or '-'}"
            ),
        ),
        Tool(
            "wake_service",
            "Wake a service",
            "Power on what a service needs (node, guest) and wait until it is healthy. Returns "
            "a run id; poll get_run.",
            "wake",
            _wake,
            {"slug": SLUG},
            ("slug",),
            ACT,
        ),
        Tool(
            "node_power",
            "Node power",
            "Wake a node (acts at once). power_off and restart cut or cycle the power of a "
            "whole host and need a person's approval.",
            "wake",
            _node_power,
            {
                "node": _s("Node name"),
                "action": _s("wake | power_off | restart", enum=["wake", "power_off", "restart"]),
                "force": _b("power_off / restart: skip the graceful path"),
            },
            ("node", "action"),
            _node_risk,
            lambda a: (
                f"{a.get('action')} node {a.get('node')}" + (" (forced)" if a.get("force") else "")
            ),
        ),
        Tool(
            "switch_service",
            "Switch a service on or off",
            "The one switch: turn a service and everything linked to it (proxy hosts, stack, "
            "children) on or off in the right order. include_guest=true also stops the "
            "Proxmox guest and needs a person's approval.",
            "control",
            _switch,
            {
                "slug": SLUG,
                "state": _s("on | off", enum=["on", "off"]),
                "include_guest": _b("Off only: also stop the Proxmox guest (needs approval)"),
                "restore_children": _b("On only: also start children that were on before"),
            },
            ("slug", "state"),
            _switch_risk,
            lambda a: f"Switch {a.get('slug')} off and stop its Proxmox guest",
        ),
        Tool(
            "service_action",
            "Start, stop or restart a service",
            "Act on one service through its controller (Portainer container, add-on, systemd "
            "unit). target=guest acts on its Proxmox guest; stopping or restarting a guest "
            "needs a person's approval. Refused while a backup of the tree is running.",
            "control",
            _service_action,
            {
                "slug": SLUG,
                "action": _s("start | stop | restart", enum=_ACTIONS),
                "target": _s("service (default) | guest", enum=["service", "guest"]),
            },
            ("slug", "action"),
            _service_action_risk,
            lambda a: f"{a.get('action')} the Proxmox guest of {a.get('slug')}",
        ),
        Tool(
            "stack_action",
            "Start, stop or restart a stack",
            "Start, stop or restart a Portainer stack.",
            "control",
            _stack_action,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "stack": _s("Stack name"),
                "action": _s("start | stop | restart", enum=_ACTIONS),
            },
            ("endpoint_id", "stack", "action"),
            ACT,
        ),
        Tool(
            "container_action",
            "Start, stop or restart a container",
            "Start, stop or restart one Portainer container.",
            "control",
            _container_action,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "container": _s("Container name or id"),
                "action": _s("start | stop | restart", enum=_ACTIONS),
            },
            ("endpoint_id", "container", "action"),
            ACT,
        ),
        # -- configure
        Tool(
            "adopt_stack",
            "Adopt a Portainer stack",
            "Register a Portainer stack as a sub-service of the service it runs under: its "
            "containers become checks on it, and the proxy hosts that point at a port it "
            "publishes are linked to it (moved from where they were). Leave slug, name and hosts "
            "out to take what the Portainer page would suggest.",
            "configure",
            _adopt_stack,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "stack": _s("Stack name"),
                "parent": _s("The service it runs under (a root with a guest)"),
                "slug": _s("Slug for the new sub-service (default: from the stack name)"),
                "name": _s("Display name"),
                "group": _s("Group"),
                "hosts": _s("Proxy hosts to link, comma-separated ('' for none)"),
                "probes": _b("Add the stack and container checks (default true)"),
                "deploy": _s(
                    "A deploy method preset",
                    enum=["", "none", "probes", "probes+backup", "probes+keep3"],
                ),
                "instance": _s("The Portainer connection id (default: the default one)"),
            },
            ("endpoint_id", "stack"),
            ACT,
        ),
        Tool(
            "set_dump",
            "Set a service's database dump",
            "Set up or change a service's own database dump (a stack: name the container). "
            "Only the arguments given change. No schedule = only when asked, or before each "
            "deploy with the keep-previous deploy preset. A 'command' dump runs a shell command "
            "in the container and needs a person's approval.",
            "configure",
            _set_dump,
            {
                "slug": SLUG,
                "type": _s(
                    "Which tool",
                    enum=["postgres", "mysql", "mariadb", "mongo", "sqlite", "command"],
                ),
                "container": _s("The container it runs in"),
                "database": _s("One database; blank = all"),
                "user": _s("Database user (default: the container's own)"),
                "path": _s("sqlite: the database file"),
                "command": _s("command: the shell command; its stdout is the dump"),
                "schedule": _s("cron, in the dashboard's timezone; blank = only when asked"),
                "keep": _i("Keep the newest N", minimum=1),
                "keep_days": _i("And nothing older than N days (0 = no limit)", minimum=0),
                "enabled": _b("false pauses it"),
                "clear": _b("Remove the dump settings"),
            },
            ("slug",),
            _dump_risk,
            lambda a: f"set a command dump on {a.get('slug')}: {a.get('command', '(unchanged)')}",
        ),
        Tool(
            "set_deploy",
            "Set a service's deploy settings",
            "Set how a stack's service is deployed: start from a preset (probes+keep3 keeps a "
            "dump and the images of the last 3 versions), the webhook provider and branch, what "
            "to do on failure. The webhook's key: deploy_command (or the service page).",
            "configure",
            _set_deploy,
            {
                "slug": SLUG,
                "preset": _s(
                    "Start from", enum=["none", "probes", "probes+backup", "probes+keep3"]
                ),
                "keep": _i("Versions to keep (with keep-previous)", minimum=1),
                "webhook": _s(
                    "Webhook provider, '' for none", enum=["", "github", "gitlab", "generic"]
                ),
                "branch": _s("Only deploy pushes to this branch (blank = any)"),
                "on_failure": _s(
                    "notify | stop | restore_backup", enum=["notify", "stop", "restore_backup"]
                ),
                "enabled": _b("Deploys allowed"),
                "clear": _b("Remove the deploy method"),
            },
            ("slug",),
            ACT,
        ),
        Tool(
            "deploy_command",
            "A service's deploy command, with its key",
            "The ready-to-paste command that deploys a service or sub-service through its "
            "webhook (guarded, like deploy_service), and the one that reads the result - with "
            "the service's deploy key written in, so a person, a script or another assistant "
            "can run it. Each showing is audited. create_if_missing=true makes a key when the "
            "service has none yet; an existing key is never replaced here.",
            "configure",
            _deploy_command,
            {
                "slug": SLUG,
                "create_if_missing": _b("No key yet: make one"),
            },
            ("slug",),
            ACT,
        ),
        Tool(
            "set_stack_git",
            "Set a stack's branch and Portainer polling",
            "A Git stack's branch or tag, and Portainer's own auto-update. Leave "
            "auto_update_interval out to turn Portainer's auto-update (and its webhook) off, so "
            "deploys go through the orchestrator's guards instead.",
            "configure",
            _set_stack_git,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "stack": _s("Stack name"),
                "reference": _s("refs/heads/<branch> (default: the current one)"),
                "auto_update_interval": _s("Portainer polls this often, like 5m; blank = off"),
                "instance": _s("The Portainer connection id (default: the default one)"),
            },
            ("endpoint_id", "stack"),
            ACT,
        ),
        Tool(
            "link_proxy_host",
            "Link a proxy host to a service",
            "Say which service a proxy host belongs to (moving it from another), or unlink it "
            "with an empty slug. Its route probe moves with it.",
            "configure",
            _link_proxy_host,
            {
                "hostname": _s("The proxy host's hostname"),
                "slug": _s("The service's slug; '' to unlink"),
            },
            ("hostname", "slug"),
            ACT,
        ),
        Tool(
            "proxy_backends",
            "A proxy host's backends",
            "For a host with several backends (failover, weighted, mirroring): every service "
            "of its tree that can be edited, each with its version (an edit must name it), its "
            "servers and health check (load balancers), primary and fallback (failover), "
            "weights or mirror percentages, and the services a failover may point at.",
            "read",
            _proxy_backends,
            {"hostname": _s("The proxy host's hostname")},
            ("hostname",),
            READ,
        ),
        Tool(
            "proxy_inventory",
            "Everything the proxy has",
            "Every router (from every provider: file, Docker, Traefik's own), middleware, "
            "service (backend) and servers transport the proxy runs, one part at a time: who "
            "made each (orchestrator, hand-written, docker, internal), the file it is in, the "
            "proxy host it serves and who uses it. Read only.",
            "read",
            _proxy_inventory,
            {
                "part": _s(
                    "routers | middlewares | backends | transports (default routers)",
                    enum=["routers", "middlewares", "backends", "transports"],
                ),
                "q": _s("Only rows containing this text"),
                "source": _s("The proxy connection id (default: the default proxy)"),
                "fresh": _b("Read the proxy again instead of the last 20 s"),
            },
            (),
            READ,
        ),
        Tool(
            "proxy_review",
            "The proxy review",
            "The orchestrator's review of the proxy: errors (files Traefik Manager cannot parse, "
            "routers Traefik reports), what the orchestrator cannot read yet, routes not in "
            "Traefik Manager's own form (and the form's version), and clean-up, each with how to "
            "fix it, plus what the orchestrator supports. Read only: nothing is changed.",
            "read",
            _proxy_review,
            {
                "source": _s("The proxy connection id (default: the default proxy)"),
                "markdown": _b("The review as Markdown, as the page exports it"),
                "fresh": _b("Read the proxy again instead of the last 20 s"),
            },
            (),
            READ,
        ),
        Tool(
            "test_check",
            "Test a check",
            "Run one of a service's checks (probes) right now and return its raw result: the "
            "request made, the status code, the error. Saves nothing and changes no verdict. "
            "Use it before making a check required.",
            "read",
            _test_check,
            {"slug": SLUG, "check_id": _i("The check's id, as get_service lists it", minimum=1)},
            ("slug", "check_id"),
            READ,
        ),
        # -- dangerous
        Tool(
            "edit_check",
            "Add, change or delete a check",
            "Add a check (probe) to a service, change one, or delete one. Required checks "
            "decide the service's health, its alerts and whether it may be backed up, so "
            "every call needs a person's approval. get_service lists the checks with their "
            "ids and config; test_check shows what a check gets now. Kinds and their config "
            "are those of the dashboard's check form (http: url, expect_status, host_header, "
            "verify_tls; tcp: host, port; portainer: endpoint and stack or container; ...).",
            "configure",
            _edit_check,
            {
                "slug": SLUG,
                "action": _s("add | change | delete", enum=["add", "change", "delete"]),
                "check_id": _i("change / delete: the check's id (get_service)", minimum=1),
                "name": _s("add: its name; change: a new name"),
                "kind": _s("http | tcp | portainer | systemd | mqtt | ... (add, or change)"),
                "required": _b("Required: decides health, alerts and backups (add: default on)"),
                "enabled": _b("Off: kept but not run"),
                "timeout_s": _i("Seconds before it counts as failed", minimum=1, maximum=300),
                "config": {
                    "type": "object",
                    "description": "The kind's settings, e.g. {url, expect_status} for http",
                },
                "backup_waits": _b("On a sub-service: its root's backup waits for this check"),
                "needs_internet": _b("It goes over the internet: skipped while that is down"),
            },
            ("slug", "action"),
            DANGEROUS,
            _edit_check_text,
            _edit_check_precheck,
        ),
        Tool(
            "edit_proxy_backends",
            "Change a proxy host's backends",
            "Change a failover, weighted or mirroring host through Traefik Manager's service "
            "form: a backend's servers or health check, which backend is primary and which "
            "fallback, weights, mirror percentages. Read proxy_backends first and pass each "
            "service's version. Live production routes: always needs a person's approval.",
            "configure",
            _edit_proxy_backends,
            {
                "hostname": _s("The proxy host's hostname"),
                "edits": {
                    "type": "array",
                    "description": (
                        "One object per service: {service, version, and one or more of: "
                        "servers: [urls]; health_check: {path, interval, timeout, hostname} "
                        "or null to remove it; primary, fallback: service names; weights: "
                        "{member: int}; mirrors: {mirror: percent}}"
                    ),
                    "items": {"type": "object"},
                },
            },
            ("hostname", "edits"),
            DANGEROUS,
            _edits_text,
        ),
        Tool(
            "adopt_route",
            "Adopt the route that serves a proxy host",
            "Point a proxy host's record at the route in Traefik Manager that serves its "
            "hostname, when that route was not created here and the record names no route or "
            "a route that is gone (list_proxy_hosts: route_ref, sync_changes). Only the "
            "orchestrator's record and services.yaml change; the route itself is never "
            "written. Live production routes: always needs a person's approval.",
            "configure",
            _adopt_route,
            {"hostname": _s("The proxy host's hostname")},
            ("hostname",),
            DANGEROUS,
            lambda a: (
                f"LINK proxy host {a.get('hostname')} to the Traefik Manager route that "
                "serves it (the orchestrator's record and services.yaml only; no route file is "
                "written)"
            ),
            _adopt_route_precheck,
        ),
        Tool(
            "apply_retention",
            "Prune old backups now",
            "Apply the service's backup policy to its PBS backups now, as the nightly run does "
            "after a backup: pin the newest verified one if the policy says so, then let PBS "
            "remove what the policy does not keep. Deletes backups: always needs a person's "
            "approval. Run retention_preview first.",
            "backup",
            _apply_retention,
            {"slug": SLUG},
            ("slug",),
            DANGEROUS,
            lambda a: (
                f"PRUNE old backups of {a.get('slug')} in PBS by its backup policy "
                "(snapshots the policy does not keep are deleted)"
            ),
            _apply_retention_precheck,
        ),
        Tool(
            "run_cleanup",
            "Clean a PBS datastore now",
            "Queue a cleanup policy now: wake its storage (or join the queue that holds it), "
            "prune every service's snapshots by its backup policy, run PBS's garbage collection "
            "and wait until it finishes, then put the node back. Deletes backups: always needs "
            "a person's approval. See list_cleanup_policies first.",
            "backup",
            _run_cleanup,
            {"name": _s("The cleanup policy's name, as list_cleanup_policies shows it")},
            ("name",),
            DANGEROUS,
            lambda a: (
                f"CLEAN datastore by cleanup policy {a.get('name')}: prune snapshots the "
                "backup policies do not keep, then garbage-collect"
            ),
            _run_cleanup_precheck,
        ),
        Tool(
            "guest_power",
            "Proxmox guest power",
            "Start (acts at once) or stop (needs a person's approval) any Proxmox VM or container.",
            "control",
            _guest_power,
            {
                "node": _s("Proxmox node"),
                "vmid": _i("Guest id", minimum=1),
                "action": _s("start | stop", enum=["start", "stop"]),
            },
            ("node", "vmid", "action"),
            _guest_risk,
            lambda a: f"{a.get('action')} guest {a.get('vmid')} on {a.get('node')}",
        ),
        Tool(
            "delete_stack",
            "Delete a Portainer stack",
            "Delete a Portainer stack, optionally tearing it down first and removing the "
            "services registered for it. Always needs a person's approval.",
            "control",
            _delete_stack,
            {
                "endpoint_id": _i("The Portainer environment id", minimum=1),
                "stack": _s("Stack name"),
                "confirm_name": _s("The stack name again, to confirm"),
                "take_down": _b("Stop and remove its containers first"),
                "remove_services": _b("Also remove the services registered for it (default true)"),
            },
            ("endpoint_id", "stack", "confirm_name"),
            DANGEROUS,
            lambda a: (
                f"DELETE stack {a.get('stack')} on environment {a.get('endpoint_id')}"
                + (" and take it down" if a.get("take_down") else "")
            ),
        ),
    )
}


def dump(value: Any, limit: int = 30000) -> str:
    """JSON text for the assistant, cut at ``limit`` characters (with a note)."""
    if hasattr(value, "__dataclass_fields__"):
        value = asdict(value)
    text = json.dumps(value, indent=1, default=str, ensure_ascii=False)
    if len(text) > limit:
        return text[:limit] + f"\n... cut at {limit} characters; ask for less (a filter or limit)."
    return text
