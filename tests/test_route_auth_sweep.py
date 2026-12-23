"""Every state-changing endpoint refuses a request without a session (SC-001 of
specs/006-control-surfaces, OR-150).

The sweep walks every route the app serves, not a hand-kept list, so a new router is covered the
day it is mounted. A few endpoints are public on purpose: they are the sign-in itself, or they
carry a guard of their own (a setup link, an invite, a webhook secret, an OAuth grant) that their
own tests prove. They are listed in PUBLIC with the reason; a new public endpoint fails here until
it is added there.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from orchestrator.db import session as session_module
from orchestrator.web.app import create_app

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

#: (method, path) -> why it answers without a session.
PUBLIC: dict[tuple[str, str], str] = {
    ("POST", "/api/auth/login/begin"): "the passkey sign-in itself",
    ("POST", "/api/auth/login/complete"): "the passkey sign-in itself",
    ("POST", "/api/auth/register/begin"): "needs the setup link or an invite (FR-001)",
    ("POST", "/api/auth/register/complete"): "needs the setup link or an invite (FR-001)",
    ("POST", "/api/auth/logout"): "clears the caller's own session, if any",
    ("POST", "/api/setup"): "first-run setup, open only while no admin exists",
    ("POST", "/hooks/deploy/{slug}"): "a deploy webhook, checked against its own secret",
    ("POST", "/oauth/register"): "OAuth client registration for an assistant (RFC 7591)",
    ("POST", "/oauth/authorize"): "OAuth consent; the grant needs a signed-in admin",
    ("POST", "/oauth/token"): "OAuth token exchange, checked against the grant",
    ("POST", "/oauth/revoke"): "OAuth token revocation answers 200 for any token (RFC 7009)",
    ("DELETE", "/mcp"): "MCP session close; the endpoint checks its bearer token",
}

#: Public endpoints that may answer 2xx to an empty request without doing anything.
EMPTY_OK = {("POST", "/api/auth/logout"), ("POST", "/oauth/revoke")}


def _walk(routes: Iterable[Any], prefix: str = "") -> Iterator[tuple[str, APIRoute]]:
    """Every APIRoute with its full path, also inside included routers."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, route
        elif hasattr(route, "original_router"):  # an included router keeps its own routes
            yield from _walk(route.original_router.routes, prefix + route.include_context.prefix)


def _state_changing(app: FastAPI) -> list[tuple[str, str]]:
    return sorted(
        (method, path)
        for path, route in _walk(app.routes)
        for method in (route.methods or set()) - SAFE_METHODS
    )


def _concrete(path: str) -> str:
    path = re.sub(r"\{[^}]+:path\}", "x", path)
    return re.sub(r"\{[^}]+\}", "1", path)


@pytest.fixture
def app() -> FastAPI:
    session_module.create_all_for_tests()
    return create_app()


def test_the_sweep_sees_every_route(app: FastAPI) -> None:
    walked = {path for path, _ in _walk(app.routes)}
    documented = set(app.openapi()["paths"])
    plain = {p for p in documented if "{rest}" not in p}  # `{rest:path}` is spelled differently

    assert plain <= walked
    assert len(_state_changing(app)) > 100


def test_every_public_endpoint_still_exists(app: FastAPI) -> None:
    assert set(PUBLIC) <= set(_state_changing(app))


def test_no_state_changing_endpoint_answers_without_a_session(app: FastAPI) -> None:
    answered: list[str] = []
    with TestClient(app, raise_server_exceptions=False, follow_redirects=False) as client:
        for method, path in _state_changing(app):
            r = client.request(
                method, _concrete(path), json={}, headers={"origin": "http://testserver"}
            )
            if (method, path) in PUBLIC:
                if 200 <= r.status_code < 300 and (method, path) not in EMPTY_OK:
                    answered.append(f"{method} {path} -> {r.status_code} (public, empty request)")
            elif r.status_code != 401:
                answered.append(f"{method} {path} -> {r.status_code}")

    assert answered == []
