"""Manual backup trigger + pipeline run inspection.

The backup runs **synchronously** so the caller sees the real outcome. That
includes the wake phase (a cold storage node can take minutes), so the run row is
created up front and every step — wake steps included — is committed as it
happens: a client that wants progress polls ``GET /api/runs?slug=…&limit=1``
while its ``POST`` is still in flight. The scheduler drives the same pipeline in
the background; the run rows are identical either way.

``GET /api/backup/plan`` is the dry preview of what a backup would wake.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session, col, desc, select

from orchestrator.adapters.errors import AdapterError
from orchestrator.db.models import BackupPolicy, BackupRecord, PipelineRun, Service
from orchestrator.pipelines.backup import (
    BackupAlreadyRunning,
    BackupError,
    BackupPipeline,
    BackupSkipped,
)
from orchestrator.registry import boot
from orchestrator.registry.backup_plan import BackupPlan, resolve_backup_plan
from orchestrator.web.auth import require_admin
from orchestrator.web.deps import AdaptersDep, SessionDep, SettingsDep

router = APIRouter(prefix="/api", tags=["backup"], dependencies=[Depends(require_admin)])


def _run_to_dict(run: PipelineRun, service_slug: str | None = None) -> dict[str, Any]:
    return {
        "id": run.id,
        "kind": run.kind.value,
        "status": run.status.value,
        "correlation_id": run.correlation_id,
        "service_id": run.service_id,
        "service_slug": service_slug,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "error": run.error,
        "steps": run.steps,
    }


def _service_slugs(session: Session, service_ids: set[int]) -> dict[int, str]:
    if not service_ids:
        return {}
    rows = session.exec(
        select(Service.id, Service.slug).where(col(Service.id).in_(service_ids))
    ).all()
    return {sid: slug for sid, slug in rows if sid is not None}


@router.get("/backup/plan")
async def backup_plan(
    session: SessionDep,
    slug: str = Query(..., description="Service to preview the backup for"),
    policy: str | None = Query(
        None, description="Preview under this policy instead of the service's own"
    ),
) -> dict[str, Any]:
    """What a backup of ``slug`` would wake, in order, and what could never be
    woken. Pure DB read — wakes nothing."""
    service = session.exec(select(Service).where(Service.slug == slug)).one_or_none()
    if service is None:
        raise HTTPException(status_code=404, detail=f"no service registered with slug {slug!r}")
    if policy is not None:
        pol = session.exec(select(BackupPolicy).where(BackupPolicy.name == policy)).one_or_none()
        if pol is None:
            raise HTTPException(status_code=404, detail=f"no backup policy named {policy!r}")
    else:
        pol = (
            session.get(BackupPolicy, service.backup_policy_id)
            if service.backup_policy_id
            else None
        )
    plan = resolve_backup_plan(session, service, pol)
    return {
        **plan.as_dict(),
        "skips": would_skip(session, service, plan),
        "timeline": boot.backup_timeline(session, plan.steps),
    }


def would_skip(session: Session, service: Service, plan: BackupPlan) -> list[dict[str, str]]:
    """Why a backup of ``service`` would be skipped (``pipelines/backup.py`` ``_precheck``),
    as far as the registry can tell without asking anything: no required check, or its node
    is off and the backup may not wake it. Health is not in here: that is decided at the time."""
    from orchestrator.health.engine import can_verify
    from orchestrator.pipelines.backup import BackupPipeline
    from orchestrator.pipelines.wake import known_on, node_of

    out: list[dict[str, str]] = []
    unverified = [
        s.slug
        for s in [service, *BackupPipeline._required_subs(session, service)]
        if not can_verify(session, s)
    ]
    if unverified:
        out.append(
            {
                "why": "no_checks",
                "text": "no required check on "
                + ", ".join(unverified)
                + ": nothing could say it is healthy, so every backup is skipped",
            }
        )
    target = next((s for s in plan.steps if s.is_target), None)
    if target is None or target.blocker:
        node = node_of(session, service)
        why = (
            target.blocker
            if target is not None and target.blocker
            else (
                "this policy wakes nothing (wake mode never)"
                if plan.wake_mode == "never"
                else "this policy does not wake its target (Wake before backup is off)"
            )
        )
        state = "on now" if node is not None and known_on(session, node) else "off now"
        out.append(
            {
                "why": "unwakeable",
                "text": f"skipped whenever {node.name if node else 'its node'} is off: {why}"
                f" ({state})",
            }
        )
    return out


@router.post("/backup/{slug}")
async def trigger_backup(
    slug: str,
    session: SessionDep,
    adapters: AdaptersDep,
    settings: SettingsDep,
    verify: bool = Query(True, description="Run a PBS verify after the dump"),
    wake: bool = Query(
        True,
        description=(
            "Wake the backup's prerequisites and target first. false skips the wake "
            "phase (recorded and audited as an explicit override)."
        ),
    ),
    wait: bool = Query(
        False,
        description=(
            "Run it here and answer when it has finished, outside the queue. By default it is "
            "queued behind what runs now (in the same wake) and the answer comes at once."
        ),
    ),
) -> dict[str, Any]:
    if wait:
        return await run_backup(
            session, adapters, settings, slug, actor="api", verify=verify, wake=wake
        )
    return await start_backup(
        session, adapters, settings, slug, actor="api", verify=verify, wake=wake
    )


def _already(slug: str, busy: dict[str, Any]) -> HTTPException:
    run_id = busy.get("run_id")
    where = f" (run #{run_id})" if run_id else ""
    state = "waiting in the queue" if busy.get("state") == "waiting" else "running"
    return HTTPException(
        status_code=409,
        detail={
            "message": f"A backup of {slug} is already {state}{where}.",
            "run_id": run_id,
            "errors": {},
        },
    )


async def start_backup(
    session: Session,
    adapters: Any,
    settings: Any,
    slug: str,
    *,
    actor: str,
    verify: bool = True,
    wake: bool = True,
) -> dict[str, Any]:
    """Queue one service's backup (OR-98) and answer at once: ``{"queued": True, "job_id",
    "run_id" (once it started), "status": "running" | "queued", "ahead": jobs before it}``.
    A second backup of a service that is already queued or running is refused (409). With no
    scheduler running it runs here as :func:`run_backup` does."""
    from orchestrator import scheduler

    pipeline = BackupPipeline(proxmox=adapters.proxmox, pbs=adapters.pbs, settings=settings)
    try:
        pipeline.check_target(session, slug)
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    sched = scheduler.current()
    if sched is None or not sched.running:
        return {"queued": False, **(await run_backup(
            session, adapters, settings, slug, actor=actor, verify=verify, wake=wake
        ))}  # fmt: skip
    busy = sched.backup_busy(slug)
    if busy is not None:
        raise _already(slug, busy)
    job = sched.queue_backup(slug, actor=actor, verify=verify, wake=wake)
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(job.run_known.wait(), timeout=1.0)
    jobs = sched.queue()["jobs"]
    ahead = next((i for i, j in enumerate(jobs) if j["id"] == job.id), 0)
    return {
        "queued": True,
        "job_id": job.id,
        "run_id": job.run_id,
        "status": "running" if job.state == "running" else "queued",
        "ahead": ahead,
    }


async def run_backup(
    session: Session,
    adapters: Any,
    settings: Any,
    slug: str,
    *,
    actor: str,
    verify: bool = True,
    wake: bool = True,
) -> dict[str, Any]:
    """:func:`trigger_backup`, callable (reused by ``POST /api/bulk/services``).
    Synchronous like the endpoint: returns when the run has finished."""
    pipeline = BackupPipeline(
        proxmox=adapters.proxmox, pbs=adapters.pbs, settings=settings, power=adapters.power
    )
    try:
        run = await pipeline.run_for_service(session, slug, actor=actor, verify=verify, wake=wake)
    except BackupAlreadyRunning as exc:
        raise _already(slug, {"state": "running", "run_id": exc.run_id}) from exc
    except BackupSkipped as exc:
        # 409: nothing broke, but the service is not in a state a backup may be taken in.
        raise HTTPException(status_code=409, detail=f"Backup skipped: {exc}") from exc
    except BackupError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AdapterError as exc:
        # 502: the orchestrator is fine, the thing behind it isn't.
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _run_to_dict(run)


@router.get("/runs")
async def list_runs(
    session: SessionDep,
    limit: int = 20,
    slug: str | None = Query(None, description="Only runs for this service"),
    policy_id: int | None = Query(
        None,
        description=(
            "Filter to runs for every service currently attached to this backup "
            "policy (Service.backup_policy_id) — a policy's own run history "
            "across every service it covers, not just one. Services that were "
            "attached when a run happened but have since been moved or detached "
            "are not retroactively included: this reflects CURRENT membership, "
            "the same single source of truth backup_policies.py's "
            "_attached_services uses, not a historical snapshot."
        ),
    ),
) -> list[dict[str, Any]]:
    stmt = select(PipelineRun).order_by(desc(PipelineRun.started_at)).limit(limit)
    if policy_id is not None:
        # PipelineRun has no policy_id of its own — only service_id — so this
        # resolves "every service this policy currently covers"
        # (Service.backup_policy_id, the same single source of truth
        # backup_policies.py's _attached_services uses) to a set of ids
        # first, rather than adding a policy_id column to PipelineRun that
        # would need backfilling for every historical run. A dedicated
        # BackupRecord-based endpoint was considered instead — BackupRecord
        # already HAS policy_id — but it only covers successful backups
        # that got as far as writing one, and a failed run is exactly what
        # this view most needs to surface.
        covered_ids = session.exec(
            select(Service.id).where(Service.backup_policy_id == policy_id)
        ).all()
        stmt = stmt.where(col(PipelineRun.service_id).in_(covered_ids))
    if slug is not None:
        stmt = stmt.where(
            col(PipelineRun.service_id).in_(select(Service.id).where(Service.slug == slug))
        )
    runs = session.exec(stmt).all()
    slugs = _service_slugs(session, {r.service_id for r in runs if r.service_id is not None})
    return [
        _run_to_dict(r, slugs.get(r.service_id) if r.service_id is not None else None) for r in runs
    ]


@router.get("/runs/{run_id}")
async def get_run(run_id: int, session: SessionDep) -> dict[str, Any]:
    run = session.get(PipelineRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"no pipeline run with id {run_id}")
    return _run_to_dict(run)


@router.get("/backups")
async def list_backups(
    session: SessionDep, slug: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    stmt = select(BackupRecord).order_by(desc(BackupRecord.created_at)).limit(limit)
    if slug:
        stmt = stmt.where(BackupRecord.service_slug == slug)
    records = session.exec(stmt).all()
    return [
        {
            "id": r.id,
            "service_slug": r.service_slug,
            "pbs_snapshot_id": r.pbs_snapshot_id,
            "size_bytes": r.size_bytes,
            "verified": r.verified,
            "verified_at": r.verified_at.isoformat() if r.verified_at else None,
            "verify_state": r.verify_state,
            "protected": r.protected,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "pipeline_run_id": r.pipeline_run_id,
        }
        for r in records
    ]
