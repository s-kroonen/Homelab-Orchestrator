"""Bits shared by the wake and backup pipelines: the step recorder and the
backup error type.

Lives in its own module so ``pipelines.backup`` can import ``pipelines.wake``
(a backup wakes its prerequisites) while ``pipelines.wake`` keeps using the
same recorder — without a circular import.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from sqlmodel import Session

from orchestrator.db.models import PipelineRun
from orchestrator.logging_setup import get_logger

log = get_logger(__name__)


class BackupError(Exception):
    """Raised when a backup run cannot proceed or did not succeed.

    ``retryable`` is True when trying again later could plausibly work (something
    could not be woken, the target was not healthy yet after boot, an adapter was
    unreachable) and False when it could not (the service is FAILED, the dump or
    verify failed): a scheduled run retries only the first kind, up to the
    policy's ``max_attempts``.
    """

    retryable: bool = False


class RetryableBackupError(BackupError):
    """A :class:`BackupError` that a later attempt may get past."""

    retryable = True


class BackupSkipped(BackupError):
    """The backup was deliberately not taken - not an error in the backup itself: the service
    is unhealthy, has no required check that could verify it, or is off and may not be woken.
    The run ends SKIPPED (not FAILED), the reason is logged and audited, and a
    ``backup_skipped`` event is announced: as a warning when health could not be established
    (``retryable``, an UNKNOWN verdict), otherwise as info. A FAILED verdict is not a skip:
    see :class:`BackupRefused`.

    ``retryable`` when a later try may find it healthy (an UNKNOWN verdict)."""

    def __init__(self, message: str, *, retryable: bool = False, why: str = "") -> None:
        super().__init__(message)
        self.retryable = retryable
        #: A short machine-readable reason: ``no_checks``, ``unwakeable``, ``unknown``,
        #: ``sub_unhealthy`` (a sub-service whose health could not be established).
        self.why = why


class BackupRefused(BackupError):
    """The integrity gate refused the backup because the service, or a sub-service the backup
    waits for, FAILED its required checks. No backup is taken and the last good one stays, as
    for :class:`BackupSkipped`, but this is a fault, not a choice: the run ends FAILED and
    ``backup_failed`` is announced as an error (OR-111). Never retried within the batch."""


class BackupAlreadyRunning(BackupError):
    """A backup of this service is already running (OR-98): a second one is refused before it
    starts, so two dumps and two verifies of one guest never fight over the same storage.
    No run is recorded for the refused one."""

    def __init__(self, slug: str, run_id: int | None) -> None:
        super().__init__(
            f"a backup of {slug!r} is already running"
            + (f" (run #{run_id})" if run_id is not None else "")
        )
        self.slug = slug
        self.run_id = run_id


class Recorder(Protocol):
    """What the pipelines need from a step sink. :class:`StepRecorder` writes to a
    ``PipelineRun``; a batch with no run of its own (a scheduled policy waking its
    shared prerequisites) passes a log-only one."""

    def record(
        self,
        name: str,
        status: str,
        *,
        detail: dict[str, Any] | None = None,
        started_at: datetime | None = None,
    ) -> None: ...


class StepRecorder:
    """Accumulates per-step timing into ``PipelineRun.steps``.

    Steps are flushed to the DB as they complete so the dashboard (and a
    restart) can see progress mid-run rather than only at the end.
    """

    def __init__(self, session: Session, run: PipelineRun) -> None:
        self._session = session
        self._run = run

    def record(
        self,
        name: str,
        status: str,
        *,
        detail: dict[str, Any] | None = None,
        started_at: datetime | None = None,
    ) -> None:
        now = datetime.now(UTC)
        entry = {
            "name": name,
            "status": status,
            "started_at": (started_at or now).isoformat(),
            "finished_at": now.isoformat(),
            "detail": detail or {},
        }
        steps = list(self._run.steps or [])
        # A step still "running" with this name is replaced, not repeated: a long step
        # (a GC followed to its end) reports progress in place, then its outcome.
        if steps and steps[-1].get("name") == name and steps[-1].get("status") == "running":
            entry["started_at"] = steps[-1].get("started_at", entry["started_at"])
            steps.pop()
        # Reassign (not append) so SQLAlchemy sees the JSON column as dirty.
        self._run.steps = [*steps, entry]
        self._session.add(self._run)
        self._session.commit()
        log.info("pipeline.step", run_id=self._run.id, step=name, status=status, **(detail or {}))
