"""OR-106: a write held open through an await locked SQLite for every other writer.

The health scan added its samples, then awaited the announcements and the linked watch
(up to minutes) before it committed. Any other write in that window (the nightly
cleanup's GC progress) waited out ``busy_timeout`` on the event loop, then failed with
"database is locked". The cleanup died without closing its run, and the backup batch
behind it never ran. These tests pin each link of that chain.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, select
from structlog.testing import capture_logs

from orchestrator.config import get_settings
from orchestrator.db.models import Node, PipelineRun
from orchestrator.db.session import get_engine, session_scope
from orchestrator.domain.enums import PipelineKind, PipelineStatus
from orchestrator.health.probes.network import _why
from orchestrator.loop_watch import watch_loop
from orchestrator.notify.engine import Event
from orchestrator.pipelines import interrupted
from orchestrator.pipelines.backup_wake import WakeContext
from orchestrator.pipelines.cleanup import CleanupPipeline
from orchestrator.pipelines.steps import StepRecorder
from tests import test_backup_wake as base
from tests.test_cleanup import CleanPbs, _cleanup, _steps
from tests.test_health_scanner import _node, _probe, _scanner, _service
from tests.test_notifications import Recorder, engine_with

topo = base.topo


def _write_elsewhere(name: str) -> str:
    """One short write in its own session, as another job does. Returns "ok" or the error."""
    try:
        with Session(get_engine()) as other:
            other.add(Node(name=name, always_on=True))
            other.commit()
    except OperationalError as exc:
        return f"error: {exc.orig}"
    return "ok"


# -- the cause: no write held through an await ---------------------------------------------


async def test_the_health_scan_commits_before_its_slow_awaits(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = _node(session)
    svc = _service(session, node, "a", guest_id=1)
    session.add(_probe(svc, name="pa", unit="a"))
    session.commit()
    scanner = _scanner()
    # Its reads flush the samples, as in production.
    scanner._notifications = engine_with(Recorder(), notifications_enabled=True)
    seen: list[str] = []

    async def linked_watch(_session: Session, _guest_cache: Any) -> None:
        seen.append(_write_elsewhere("node-b"))

    monkeypatch.setattr(scanner, "_watch_linked", linked_watch)

    assert await scanner.poll_once() == 1
    assert seen == ["ok"]


async def test_a_send_does_not_hold_the_callers_write(session: Session) -> None:
    seen: list[str] = []

    class SlowChannel(Recorder):
        async def notify_via(self, channels: Any, **kw: Any) -> dict[str, str]:
            seen.append(_write_elsewhere("node-c"))
            return await super().notify_via(channels, **kw)

    session.add(Node(name="node-a", always_on=True))
    session.flush()  # the caller's own write, not yet committed

    await engine_with(SlowChannel()).emit(
        session,
        Event(
            level="service", key="a", name="a", event="test", severity="info", title="t", body="b"
        ),
    )

    assert seen == ["ok"]


# -- the follower: a failed progress write does not end the GC -----------------------------


@pytest.fixture
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "backup_power_off_grace_s", 0)
    monkeypatch.setattr(get_settings(), "cleanup_poll_s", 0.001)


@pytest.mark.usefixtures("_quick")
async def test_a_gc_progress_write_that_fails_does_not_stop_the_cleanup(
    session: Session, topo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    pbs = CleanPbs(base._world(topo), polls=3)
    record = StepRecorder.record
    failed: list[str] = []

    def locked_once(self: StepRecorder, name: str, status: str, **kw: Any) -> None:
        progress = name == "gc" and status == "running" and "percent" in (kw.get("detail") or {})
        if progress and not failed:
            failed.append(name)
            raise OperationalError("UPDATE pipelinerun", {}, Exception("database is locked"))
        record(self, name, status, **kw)

    monkeypatch.setattr(StepRecorder, "record", locked_once)

    run = await CleanupPipeline(pbs=pbs, settings=get_settings()).run(
        session, _cleanup(session), prepared=WakeContext(), actor="t"
    )

    assert failed == ["gc"]
    assert run.status is PipelineStatus.SUCCEEDED, run.error
    assert _steps(run)["gc"]["status"] == "ok"
    assert pbs.stopped == []


# -- the run: closed although the first close failed ---------------------------------------


async def test_a_run_its_pipeline_could_not_close_is_closed_on_a_retry(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = PipelineRun(kind=PipelineKind.CLEANUP, correlation_id="c1",
                      status=PipelineStatus.RUNNING)  # fmt: skip
    session.add(run)
    session.commit()
    session.refresh(run)
    real = interrupted.fail_unexpected
    tries: list[int] = []

    def locked_first(*a: Any, **kw: Any) -> bool:
        tries.append(1)
        return False if len(tries) == 1 else real(*a, **kw)

    monkeypatch.setattr(interrupted, "fail_unexpected", locked_first)
    exc = OperationalError("UPDATE pipelinerun", {}, Exception("database is locked"))

    closed = await interrupted.close_orphaned(
        session, run.id, exc, actor="scheduler", action="cleanup.failed", waits=(0.01,)
    )

    assert closed is True
    assert len(tries) == 2
    with session_scope() as s:
        row = s.exec(select(PipelineRun).where(PipelineRun.id == run.id)).one()
        assert row.status is PipelineStatus.FAILED
        assert "database is locked" in (row.error or "")


async def test_a_run_already_closed_is_left_alone(session: Session) -> None:
    run = PipelineRun(kind=PipelineKind.CLEANUP, correlation_id="c2",
                      status=PipelineStatus.SUCCEEDED, finished_at=datetime.now(UTC))  # fmt: skip
    session.add(run)
    session.commit()
    session.refresh(run)

    assert await interrupted.close_orphaned(
        session, run.id, RuntimeError("x"), actor="t", action="cleanup.failed", waits=()
    )
    session.refresh(run)
    assert run.status is PipelineStatus.SUCCEEDED


# -- the symptoms: a named timeout and a logged stall --------------------------------------


def test_a_timeout_says_what_timed_out() -> None:
    assert _why(httpx.ConnectTimeout(""), 5) == "no answer within 5 s (connect timeout)"
    assert _why(httpx.ReadTimeout(""), 2.5) == "no answer within 2.5 s (read timeout)"
    assert _why(httpx.TimeoutException(""), 5) == "no answer within 5 s (request timeout)"
    assert _why(httpx.ConnectError("refused"), 5) == "refused"
    assert _why(httpx.ConnectError(""), 5) == "ConnectError"


async def test_a_stalled_event_loop_is_logged() -> None:
    # One late wake-up (4.5 s), then on time from there on.
    times = iter([0.0, 4.5, *(float(5 + i) for i in range(1000))])

    with capture_logs() as logs:
        task = asyncio.create_task(watch_loop(tick_s=0, threshold_s=2, clock=lambda: next(times)))
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    stalls = [e for e in logs if e["event"] == "event_loop.stalled"]
    assert [e["stalled_s"] for e in stalls] == [4.5]
