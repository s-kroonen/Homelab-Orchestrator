"""OR-109: a device the push service has forgotten is dropped, also from an alert.

The push channel deletes a subscription the push service answers 404/410 for, in its own
short session. Sent from the alert engine, that delete waited on the engine's open write
(OR-106), failed with "database is locked" and was skipped, so the dead subscription
stayed and every alert tried it again.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pywebpush import WebPushException  # type: ignore[import-untyped]
from sqlmodel import Session, select

from orchestrator.config import get_settings
from orchestrator.db.models import Node, PushSubscription
from orchestrator.db.session import session_scope
from orchestrator.notify import push as push_mod
from orchestrator.notify.engine import Event, NotificationEngine


async def test_an_alert_to_a_forgotten_device_drops_it(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.add(PushSubscription(endpoint="https://push.example.lan/dead", p256dh="k",
                                 auth="a", label="old phone"))  # fmt: skip
    session.commit()

    def gone(**_kw: Any) -> None:
        raise WebPushException("gone", response=SimpleNamespace(status_code=410))

    monkeypatch.setattr(push_mod, "webpush", gone)
    settings = get_settings()
    engine = NotificationEngine(push_mod.WebPushNotifier(settings), settings)
    session.add(Node(name="node-a", always_on=True))
    session.flush()  # the caller's own write, not yet committed, as in a scan

    await engine.emit(
        session,
        Event(
            level="service", key="a", name="a", event="test", severity="info", title="t", body="b"
        ),
    )

    with session_scope() as s:
        assert s.exec(select(PushSubscription)).all() == []
