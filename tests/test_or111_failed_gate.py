"""OR-111: a backup refused because the woken service FAILED its checks is a failure.

On Dec 14 the nightly batch woke the storage node for minecraft-debian. The service then
failed its required checks. The run closed SKIPPED with an info ``backup_skipped``, the same
as a policy choice. The agreed rule:

* the service, or a sub-service the backup waits for, FAILED: run FAILED, ``backup_failed``,
  error;
* health UNKNOWN (a check could not run): SKIPPED, ``backup_skipped``, warn;
* no required check, excluded, may not be woken: SKIPPED, ``backup_skipped``, info.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, select

from orchestrator.db.models import AuditEntry, PipelineRun
from orchestrator.domain.enums import HealthState, PipelineKind, PipelineStatus
from orchestrator.pipelines.backup import BackupRefused, BackupSkipped
from tests import test_backup_wake as base
from tests.test_backup_retry_restore import Announcements
from tests.test_backup_retry_restore import announced as announced  # the fixture
from tests.test_backup_wake import _pipeline, _scheduler, _world

topo = base.topo
_fast_wake = base._fast_wake


def _one(announced: Announcements, kind: str) -> Any:
    (event,) = [e for e in announced.events if e.event == kind]
    return event


async def test_a_woken_service_that_fails_its_checks_fails_its_backup(
    session: Session, topo: dict[str, Any], announced: Announcements
) -> None:
    world = _world(topo, up={"storage", "compute"}, running={100, 101})

    with pytest.raises(BackupRefused, match="the service is FAILED"):
        await _pipeline(world, HealthState.FAILED).run_for_service(session, "app")

    run = session.exec(select(PipelineRun).where(PipelineRun.kind == PipelineKind.BACKUP)).one()
    assert run.status is PipelineStatus.FAILED
    assert "vzdump:101" not in world.events
    actions = [e.action for e in session.exec(select(AuditEntry)).all()]
    assert "backup.failed" in actions and "backup.skipped" not in actions
    event = _one(announced, "backup_failed")
    assert event.severity == "error"
    assert "backup_skipped" not in announced.kinds()


async def test_a_batch_reports_a_failed_service_as_failed_and_prunes_nothing(
    session: Session, topo: dict[str, Any], announced: Announcements
) -> None:
    world = _world(topo, up={"storage", "compute", "gw"}, running={100, 101, 102, 103})

    outcomes = await _scheduler(world, HealthState.FAILED).run_policy("nightly")

    assert outcomes and all(o["backup"] == "failed" for o in outcomes.values())
    assert all("retention" not in o for o in outcomes.values())


async def test_health_that_could_not_be_established_is_a_warning(
    session: Session, topo: dict[str, Any], announced: Announcements
) -> None:
    world = _world(topo, up={"storage", "compute"}, running={100, 101})

    with pytest.raises(BackupSkipped, match="UNKNOWN"):
        await _pipeline(world, HealthState.UNKNOWN).run_for_service(session, "app")

    run = session.exec(select(PipelineRun).where(PipelineRun.kind == PipelineKind.BACKUP)).one()
    assert run.status is PipelineStatus.SKIPPED
    assert _one(announced, "backup_skipped").severity == "warn"


async def test_a_policy_skip_stays_quiet(
    session: Session, topo: dict[str, Any], announced: Announcements
) -> None:
    topo["compute"].power_mgr_target = ""  # the target's node may not be woken
    session.add(topo["compute"])
    session.commit()

    with pytest.raises(BackupSkipped) as err:
        await _pipeline(_world(topo)).run_for_service(session, "app")

    assert err.value.why == "unwakeable"
    assert _one(announced, "backup_skipped").severity == "info"
