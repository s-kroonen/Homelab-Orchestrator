"""OR-108: a service with a backup policy but no backup group on PBS is not a prune failure.

PBS answers a prune of a group it does not have with 400 ``ENOENT: No such file or
directory``. That failed the nightly cleanup's prune step, every night, for a service
that has never been backed up.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session

from orchestrator.adapters.errors import AdapterRequestError
from orchestrator.config import get_settings
from orchestrator.db.models import Service
from orchestrator.pipelines.backup_wake import WakeContext
from orchestrator.pipelines.cleanup import CleanupPipeline
from orchestrator.scheduler.retention import enforce_retention
from tests import test_backup_wake as base
from tests.test_cleanup import CleanPbs, _cleanup, _steps
from tests.test_scheduler import RecordingPbs, _policy

topo = base.topo

ENOENT = AdapterRequestError(
    "pbs returned 400 on POST /admin/datastore/example-datastore/prune: "
    "ENOENT: No such file or directory",
    status_code=400,
    body='{"data":null,"message":"ENOENT: No such file or directory\\n"}',
)
BUSY = AdapterRequestError(
    "pbs returned 400 on POST /admin/datastore/example-datastore/prune: datastore is busy",
    status_code=400,
    body='{"data":null,"message":"datastore is busy"}',
)


class NoGroupPbs(RecordingPbs):
    def __init__(self, error: AdapterRequestError) -> None:
        super().__init__([])
        self.error = error

    async def prune(self, **kwargs: Any) -> list[Any]:
        self.prune_calls.append(kwargs)
        raise self.error


async def test_a_group_pbs_does_not_have_is_nothing_to_prune(
    session: Session, service: Service
) -> None:
    policy = _policy(session, retention={"keep_daily": 7})

    result = await enforce_retention(
        session, NoGroupPbs(ENOENT), policy, "thing", settings=get_settings()
    )

    assert result.pruned == []
    assert result.prune_skipped_reason == (
        f"no backup group vm/100 on {get_settings().pbs_datastore} yet"
    )


async def test_any_other_prune_error_still_fails(session: Session, service: Service) -> None:
    policy = _policy(session, retention={"keep_daily": 7})

    with pytest.raises(AdapterRequestError, match="busy"):
        await enforce_retention(session, NoGroupPbs(BUSY), policy, "thing", settings=get_settings())


async def test_the_cleanup_stays_ok_for_a_service_never_backed_up(
    session: Session, topo: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "cleanup_poll_s", 0.001)
    topo["policy"].retention = {"keep_daily": 7}
    session.add(topo["policy"])
    session.commit()
    pbs = CleanPbs(base._world(topo), polls=0)
    prune = pbs.prune

    async def no_group_for_vm_101(**kw: Any) -> list[Any]:
        if kw["backup_id"] == "101":
            raise ENOENT
        return await prune(**kw)

    monkeypatch.setattr(pbs, "prune", no_group_for_vm_101)

    run = await CleanupPipeline(pbs=pbs, settings=get_settings()).run(
        session, _cleanup(session), prepared=WakeContext(), actor="t"
    )

    assert _steps(run)["prune"]["status"] == "ok", _steps(run)["prune"]
    assert "errors" not in _steps(run)["prune"]["detail"]
