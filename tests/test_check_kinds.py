"""Check kinds without a test of their own (OR-147): the database integrity checks, MQTT,
custom_script and ansible_ping. Each one passes on a good answer and fails on a bad one; a
broker or host that cannot be reached is UNKNOWN, never FAILED.

Command kinds run through the dry-run transport, which records the argv and returns a scripted
result; MQTT runs against a fake client. Nothing reaches a real host.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import TracebackType
from typing import Any

import pytest

from orchestrator.db.models import Probe as ProbeRow
from orchestrator.db.models import Service
from orchestrator.domain.enums import HealthState, ProbeKind
from orchestrator.domain.schemas import ProbeResult
from orchestrator.health.probes import get_probe_class
from orchestrator.health.probes.base import Probe
from orchestrator.health.transports.base import CommandResult
from orchestrator.health.transports.dry_run import DryRunTransport

OK = CommandResult(exit_code=0, stdout="ok")
BAD = CommandResult(exit_code=1, stderr="checksum mismatch")


def _probe(kind: ProbeKind) -> Probe:
    cls = get_probe_class(kind)
    assert cls is not None, f"no probe registered for {kind}"
    return cls()


def _row(service: Service, kind: ProbeKind, config: dict[str, Any]) -> ProbeRow:
    assert service.id is not None
    return ProbeRow(service_id=service.id, name="p", kind=kind, timeout_s=5, config=config)


async def _run(
    service: Service, kind: ProbeKind, config: dict[str, Any], result: CommandResult
) -> tuple[ProbeResult, list[list[str]]]:
    transport = DryRunTransport(default_result=result)
    out = await _probe(kind).run(_row(service, kind, config), transport=transport)
    return out, transport.calls


# ---------------------------------------------------------------------------
# Database integrity checks
# ---------------------------------------------------------------------------

DB_CASES = [
    (ProbeKind.DB_REDIS, {"dump_path": "/var/lib/redis/dump.rdb"}, "BGSAVE"),
    (ProbeKind.DB_MONGO, {"mongodump_uri": "mongodb://10.0.0.5:27017"}, "mongodump"),
    (ProbeKind.DB_SQLITE, {"db_path": "/srv/app/app.db"}, "PRAGMA integrity_check"),
    (ProbeKind.DB_MARIADB, {"mysql_defaults_file": "/etc/mysql/check.cnf"}, "mariadb-dump"),
]


@pytest.mark.parametrize(("kind", "config", "marker"), DB_CASES)
async def test_a_database_check_passes_on_a_clean_dump(
    service: Service, kind: ProbeKind, config: dict[str, Any], marker: str
) -> None:
    result, calls = await _run(service, kind, config, OK)

    assert result.state is HealthState.HEALTHY
    assert marker in " ".join(calls[0])


@pytest.mark.parametrize(("kind", "config", "marker"), DB_CASES)
async def test_a_database_check_fails_when_the_dump_does_not_validate(
    service: Service, kind: ProbeKind, config: dict[str, Any], marker: str
) -> None:
    result, _ = await _run(service, kind, config, BAD)

    assert result.state is HealthState.FAILED


@pytest.mark.parametrize(("kind", "config", "marker"), DB_CASES)
async def test_a_database_check_on_an_unreachable_host_is_unknown(
    service: Service, kind: ProbeKind, config: dict[str, Any], marker: str
) -> None:
    transport = DryRunTransport(unreachable=True)
    result = await _probe(kind).run(_row(service, kind, config), transport=transport)

    assert result.state is HealthState.UNKNOWN


async def test_redis_without_bgsave_only_checks_the_existing_dump(service: Service) -> None:
    config = {"dump_path": "/data/dump.rdb", "trigger_bgsave": False}
    result, calls = await _run(service, ProbeKind.DB_REDIS, config, OK)

    assert result.state is HealthState.HEALTHY
    assert calls[0] == ["redis-check-rdb", "/data/dump.rdb"]


async def test_mongo_validates_one_database_when_named(service: Service) -> None:
    config = {"mongodump_uri": "mongodb://10.0.0.5:27017", "validate_db": "app"}
    _, calls = await _run(service, ProbeKind.DB_MONGO, config, OK)

    assert calls[0][-2:] == ["--db", "app"]
    assert "--archive=/dev/null" in calls[0]


async def test_sqlite_reports_the_integrity_check_output(service: Service) -> None:
    bad = CommandResult(exit_code=1, stdout="*** in database main ***\nPage 7: btreeInitPage error")
    result, _ = await _run(service, ProbeKind.DB_SQLITE, {"db_path": "/srv/app/app.db"}, bad)

    assert result.state is HealthState.FAILED
    assert "btreeInitPage" in result.details["integrity_check_output"]


async def test_mariadb_checks_the_named_databases_in_one_transaction(service: Service) -> None:
    config = {"mysql_defaults_file": "/etc/mysql/check.cnf", "databases": ["app", "auth"]}
    _, calls = await _run(service, ProbeKind.DB_MARIADB, config, OK)

    script = calls[0][-1]
    assert '--check "app" "auth"' in script
    assert "--single-transaction --databases" in script
    assert "--all-databases" not in script


@pytest.mark.parametrize(
    ("kind", "config"),
    [(ProbeKind.DB_MONGO, {}), (ProbeKind.DB_SQLITE, {}), (ProbeKind.DB_MARIADB, {})],
)
async def test_a_database_check_without_its_target_is_a_config_error(
    service: Service, kind: ProbeKind, config: dict[str, Any]
) -> None:
    result, calls = await _run(service, kind, config, OK)

    assert result.state is HealthState.UNKNOWN
    assert result.details["config_error"] is True
    assert calls == []


# ---------------------------------------------------------------------------
# custom_script and ansible_ping
# ---------------------------------------------------------------------------


async def test_custom_script_runs_the_executable_with_its_args(service: Service) -> None:
    config = {"executable": "/opt/checks/app.sh", "args": ["--quick", 3]}
    result, calls = await _run(service, ProbeKind.CUSTOM_SCRIPT, config, OK)

    assert result.state is HealthState.HEALTHY
    assert calls[0] == ["/opt/checks/app.sh", "--quick", "3"]


async def test_custom_script_fails_on_a_nonzero_exit(service: Service) -> None:
    result, _ = await _run(service, ProbeKind.CUSTOM_SCRIPT, {"executable": "/opt/c.sh"}, BAD)

    assert result.state is HealthState.FAILED
    assert result.details["exit_code"] == 1


async def test_ansible_ping_passes_when_the_host_answers(service: Service) -> None:
    config = {"transport": {"host": "node-a.example.lan"}}
    result, _ = await _run(service, ProbeKind.ANSIBLE_PING, config, OK)

    assert result.state is HealthState.HEALTHY
    assert "node-a.example.lan answered" in (result.message or "")


async def test_ansible_ping_fails_when_the_host_answers_badly(service: Service) -> None:
    result, _ = await _run(service, ProbeKind.ANSIBLE_PING, {}, BAD)

    assert result.state is HealthState.FAILED
    assert "(inventory host)" in (result.message or "")


async def test_ansible_ping_on_an_unreachable_host_is_unknown(service: Service) -> None:
    row = _row(service, ProbeKind.ANSIBLE_PING, {})
    result = await _probe(ProbeKind.ANSIBLE_PING).run(
        row, transport=DryRunTransport(unreachable=True)
    )

    assert result.state is HealthState.UNKNOWN


# ---------------------------------------------------------------------------
# MQTT heartbeat
# ---------------------------------------------------------------------------


class _FakeClient:
    """Stands in for ``aiomqtt.Client``: yields the given messages, or refuses to connect."""

    def __init__(self, *, messages: list[str], refuse: bool) -> None:
        self._messages = messages
        self._refuse = refuse
        self.subscribed: list[str] = []

    async def __aenter__(self) -> _FakeClient:
        if self._refuse:
            raise OSError("connection refused")
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    async def subscribe(self, topic: str) -> None:
        self.subscribed.append(topic)

    @property
    def messages(self) -> AsyncIterator[str]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[str]:
        for m in self._messages:
            yield m
        if not self._messages:
            import asyncio

            await asyncio.sleep(10)  # silent broker: the probe's window ends first


def _fake_mqtt(
    monkeypatch: pytest.MonkeyPatch, *, messages: list[str], refuse: bool = False
) -> list[_FakeClient]:
    import aiomqtt

    made: list[_FakeClient] = []

    def build(**kwargs: object) -> _FakeClient:
        client = _FakeClient(messages=messages, refuse=refuse)
        made.append(client)
        return client

    monkeypatch.setattr(aiomqtt, "Client", build)
    return made


async def _mqtt(service: Service, within_seconds: int = 1) -> ProbeResult:
    row = _row(
        service,
        ProbeKind.MQTT,
        {"topic": "home/app/heartbeat", "within_seconds": within_seconds},
    )
    return await _probe(ProbeKind.MQTT).run(row)


async def test_mqtt_passes_when_a_heartbeat_arrives(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _fake_mqtt(monkeypatch, messages=["beat"])

    result = await _mqtt(service)

    assert result.state is HealthState.HEALTHY
    assert made[0].subscribed == ["home/app/heartbeat"]


async def test_mqtt_fails_when_the_topic_stays_silent(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_mqtt(monkeypatch, messages=[])

    result = await _mqtt(service, within_seconds=1)

    assert result.state is HealthState.FAILED
    assert result.details["silent"] is True


async def test_mqtt_with_an_unreachable_broker_is_unknown(
    service: Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake_mqtt(monkeypatch, messages=[], refuse=True)

    result = await _mqtt(service)

    assert result.state is HealthState.UNKNOWN
    assert result.details["indeterminate"] is True


@pytest.mark.parametrize(
    "config",
    [{}, {"topic": "home/app/heartbeat", "host": "10.0.0.9"}],
    ids=["no topic", "a broker host of its own"],
)
async def test_mqtt_with_bad_config_is_a_config_error(
    service: Service, config: dict[str, Any]
) -> None:
    # The broker comes from settings: the check config forbids a host or port of its own
    # (open question in specs/003-health, OR-147).
    result = await _probe(ProbeKind.MQTT).run(_row(service, ProbeKind.MQTT, config))

    assert result.state is HealthState.UNKNOWN
    assert result.details["config_error"] is True
