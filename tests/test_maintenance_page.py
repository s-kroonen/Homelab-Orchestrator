"""The maintenance responder: renders HTML, never 5xxs, dedupes concurrent hits.

Runs through the real app + dry-run adapters (like test_healthz.py), not the
pipeline directly — this is about what the web layer does with it.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import NoReturn

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from orchestrator import config as config_module
from orchestrator.db import session as session_module
from orchestrator.db.models import PipelineRun, Service
from orchestrator.db.session import get_engine
from orchestrator.web.app import create_app

EXAMPLE = Path(__file__).parent.parent / "config" / "services.example.yaml"


@pytest.fixture
def app_with_registry(monkeypatch: pytest.MonkeyPatch):
    from orchestrator.config import get_settings

    monkeypatch.setenv("WAKE_POLL_INTERVAL_S", "0.001")
    config_module.reset_settings_cache()
    session_module.create_all_for_tests()  # bypass alembic, same as the `session` fixture
    shutil.copy(EXAMPLE, get_settings().services_yaml_path)
    return create_app()


def test_unknown_service_shows_an_info_page(app_with_registry) -> None:
    with TestClient(app_with_registry) as client:
        r = client.get("/maintenance/does-not-exist")

    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Unknown service" in r.text


def test_disabled_service_shows_not_managed(app_with_registry) -> None:
    from sqlmodel import Session, select

    with TestClient(app_with_registry) as client:
        with Session(get_engine()) as session:
            svc = session.exec(select(Service).where(Service.slug == "example-media")).one()
            svc.enabled = False
            session.add(svc)
            session.commit()

        r = client.get("/maintenance/example-media")

    assert r.status_code == 200
    assert "Not managed" in r.text


def test_first_hit_triggers_a_wake_and_shows_progress(app_with_registry) -> None:
    from sqlmodel import Session, select

    with TestClient(app_with_registry) as client:
        r = client.get("/maintenance/example-media")
        assert r.status_code == 200
        assert "Waking" in r.text or "Ready" in r.text  # dry-run may finish very fast

        with Session(get_engine()) as session:
            runs = session.exec(select(PipelineRun)).all()
    assert len(runs) == 1


def test_a_second_hit_does_not_duplicate_the_wake(app_with_registry) -> None:
    from sqlmodel import Session, select

    with TestClient(app_with_registry) as client:
        client.get("/maintenance/example-media")
        client.get("/maintenance/example-media")

        with Session(get_engine()) as session:
            runs = session.exec(select(PipelineRun)).all()
    assert len(runs) == 1


def test_node_with_no_power_management_shows_the_distinct_unsupported_page(
    app_with_registry,
) -> None:
    from sqlmodel import Session, select

    from orchestrator.db.models import Node, Service

    with TestClient(app_with_registry) as client:
        with Session(get_engine()) as session:
            svc = session.exec(select(Service).where(Service.slug == "example-media")).one()
            node = session.get(Node, svc.node_id)
            node.power_mgr_target = ""
            node.always_on = False
            session.add(node)
            session.commit()

        r = client.get("/maintenance/example-media")

        with Session(get_engine()) as session:
            runs = session.exec(select(PipelineRun)).all()

    assert r.status_code == 200
    assert "cannot be started automatically" in r.text
    assert "contact an administrator" in r.text.lower()
    assert "spinner unsupported" in r.text
    assert "Try again" not in r.text  # show_retry=False — retrying changes nothing
    assert runs == []  # never even attempted


def test_a_failed_wake_renders_the_failed_page(
    app_with_registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WAKE_TIMEOUT_S", "0")
    config_module.reset_settings_cache()

    with TestClient(app_with_registry) as client:
        client.get("/maintenance/example-media")
        for _ in range(20):
            time.sleep(0.1)
            r = client.get("/maintenance/example-media")
            if "Waking" not in r.text:
                break

    assert "Could not start" in r.text


def test_a_wake_that_cannot_start_renders_a_page_not_a_5xx(
    app_with_registry: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestrator.adapters.errors import AdapterError
    from orchestrator.pipelines.wake import WakePipeline

    def refuse(self: object, *args: object, **kwargs: object) -> NoReturn:
        raise AdapterError("node-a is unreachable")

    monkeypatch.setattr(WakePipeline, "get_or_start", refuse)

    with TestClient(app_with_registry) as client:
        r = client.get("/maintenance/example-media")

    assert r.status_code == 200
    assert "Could not start" in r.text
    assert "node-a is unreachable" in r.text


def test_a_template_that_fails_to_render_falls_back_to_a_static_page(
    app_with_registry: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestrator.web.routers import maintenance

    def broken(*args: object, **kwargs: object) -> NoReturn:
        raise RuntimeError("template missing")

    monkeypatch.setattr(maintenance._templates, "TemplateResponse", broken)

    with TestClient(app_with_registry) as client:
        r = client.get("/maintenance/does-not-exist")

    assert r.status_code == 200
    assert "Starting up" in r.text


def test_a_failed_query_renders_the_static_page_not_a_5xx(
    app_with_registry: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError
    from sqlmodel import Session

    def locked(self: object, *args: object, **kwargs: object) -> NoReturn:
        raise OperationalError("select", {}, Exception("database is locked"))

    with TestClient(app_with_registry, raise_server_exceptions=False) as client:
        monkeypatch.setattr(Session, "exec", locked)
        r = client.get("/maintenance/example-media")

    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "Starting up" in r.text
