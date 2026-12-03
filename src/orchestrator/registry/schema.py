"""Pydantic schema for the ``services.yaml`` file.

This is the on-disk (SAVED) shape of the registry. The DB holds the LIVE
version — the loader below reconciles YAML → DB on boot; the saver serialises
DB → YAML when the operator hits *Save* in the dashboard.

Anything the operator can edit through the dashboard MUST be representable
here, otherwise a save round-trip would drop it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from orchestrator.domain.enums import (
    BackupGate,
    BackupMode,
    BackupWakeMode,
    CleanupGcMode,
    CleanupWhen,
    GuestKind,
    ProbeKind,
    WakeTrigger,
)


def _collapse_slugs(value: list[str]) -> list[str]:
    """Strip + de-duplicate a slug list, keeping first position, so a YAML that
    names a service twice hashes equal to the DB copy (no phantom drift)."""
    out: list[str] = []
    for item in value:
        slug = str(item).strip()
        if slug and slug not in out:
            out.append(slug)
    return out


class NodeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    always_on: bool = False
    power_mgr_target: str = ""
    notes: str = ""
    #: See Node.address - where the node's own Proxmox API answers.
    address: str = ""
    #: See Node.wake_on_hit_enabled — a safety rail for the TrafficCollector
    #: "wake on hit" path, not a general wake toggle.
    wake_on_hit_enabled: bool = True


class BackupPolicySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    schedule_cron: str = ""
    mode: BackupMode = BackupMode.SNAPSHOT
    retention: dict[str, Any] = Field(default_factory=dict)
    targets: dict[str, Any] = Field(default_factory=dict)
    #: Service slugs that must be up before any backup under this policy. See
    #: BackupPolicy.requires and docs/backup_wake.md.
    requires: list[str] = Field(default_factory=list)
    #: Wake the services being backed up first. See BackupPolicy.wake_before_backup.
    wake_before_backup: bool = True
    #: follow (honour wake-on-hit switches) | always | never. See BackupPolicy.wake_mode.
    wake_mode: BackupWakeMode = BackupWakeMode.FOLLOW
    #: Tries before a blocked / not-healthy run gives up and notifies (>= 1).
    max_attempts: int = Field(default=3, ge=1, le=20)
    #: Stop what the backup started and power its node back off. See
    #: BackupPolicy.restore_power_state.
    restore_power_state: bool = True
    #: The cleanup policy run in the same wake ("" for none) and when. See
    #: BackupPolicy.cleanup_policy and docs/cleanup.md. Omitted from the YAML when unset.
    cleanup_policy: str = ""
    cleanup_when: CleanupWhen = CleanupWhen.BEFORE

    _collapse_requires = field_validator("requires")(_collapse_slugs)


class CleanupPolicySpec(BaseModel):
    """A ``cleanup_policies`` entry: see CleanupPolicy and docs/cleanup.md."""

    model_config = ConfigDict(extra="forbid")

    name: str
    datastore: str = ""
    schedule_cron: str = ""
    prune: bool = True
    prune_unowned_keep_last: int | None = Field(default=None, ge=1, le=1000)
    gc_mode: CleanupGcMode = CleanupGcMode.INTERVAL
    gc_interval_h: int = Field(default=20, ge=0, le=24 * 365)
    gc_above_pct: int = Field(default=80, ge=1, le=100)
    max_wait_h: int = Field(default=6, ge=1, le=72)
    requires: list[str] = Field(default_factory=list)
    wake_mode: BackupWakeMode = BackupWakeMode.FOLLOW
    restore_power_state: bool = True

    _collapse_requires = field_validator("requires")(_collapse_slugs)


class ProbeSpec(BaseModel):
    """A probe entry in YAML. ``config`` is validated per-``kind`` at use time
    against :mod:`orchestrator.domain.schemas` — here any dict is accepted so the
    YAML shape stays uniform."""

    model_config = ConfigDict(extra="forbid")

    name: str
    kind: ProbeKind
    required: bool = True
    timeout_s: int = 15
    order: int = 0
    config: dict[str, Any] = Field(default_factory=dict)
    #: See Probe.enabled. False = switched off (kept, not run). Omitted from
    #: the YAML when true.
    enabled: bool = True
    #: See Probe.backup_waits. Omitted from the YAML when false.
    backup_waits: bool = False
    #: See Probe.needs_internet. Omitted from the YAML when false.
    needs_internet: bool = False


class ProxyHostSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hostname: str
    upstream: str = ""
    router_provider: str = "traefik"
    extra: dict[str, Any] = Field(default_factory=dict)
    #: See ProxyHost.wake_on_hit — per-route opt-in for the TrafficCollector
    #: "wake on hit" stand-in. Defaults False (opt-in).
    wake_on_hit: bool = False
    #: See ProxyHost.entry_points / cert_resolver. Empty = not stored.
    entry_points: list[str] = Field(default_factory=list)
    cert_resolver: str = ""
    #: See ProxyHost.route_options. Empty = defaults.
    route_options: dict[str, Any] = Field(default_factory=dict)
    #: See ProxyHost.enabled. False = switched off (kept, not deleted).
    enabled: bool = True

    @field_validator("route_options", mode="before")
    @classmethod
    def _normalise_route_options(cls, value: Any) -> Any:
        # Same normalisation as the API, so a YAML spelling hashes equal to
        # the DB copy; an all-defaults mapping collapses to {}.
        from orchestrator.adapters.proxy.base import RouteOptions

        if not value:
            return {}
        if not isinstance(value, dict):
            return value
        unknown = set(value) - set(RouteOptions(hsts=True).to_dict())
        if unknown:
            raise ValueError(f"unknown route_options key(s): {', '.join(sorted(unknown))}")
        normal = RouteOptions.from_dict(value).to_dict()
        if normal["config_file"]:
            from orchestrator.registry.config_files import normalize_config_file

            normal["config_file"] = normalize_config_file(normal["config_file"])
        return {} if normal == RouteOptions().to_dict() else normal

    @field_validator("entry_points", mode="before")
    @classmethod
    def _clean_entry_points(cls, value: Any) -> Any:
        # Accept "web, websecure" as well as a list; trim and de-duplicate so a
        # YAML spelling hashes equal to the DB copy.
        from orchestrator.registry.proxy_validation import parse_entry_points

        if value is None:
            return []
        if isinstance(value, str | list | tuple):
            return parse_entry_points(value)
        return value

    @field_validator("cert_resolver")
    @classmethod
    def _strip_resolver(cls, value: str) -> str:
        return value.strip()


class ServiceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    description: str = ""
    #: Purely organisational — see Service.group. "" means ungrouped.
    group: str = ""
    #: -> NodeSpec.name. Required for a root; a sub-service (``parent`` set) takes
    #: its root's node and may leave this out.
    node: str = ""
    #: Slug of the parent service: this is then a sub-service (a container, an
    #: add-on) with no guest of its own. See Service.parent_id.
    parent: str | None = None
    guest_kind: GuestKind = GuestKind.NONE
    guest_id: int | None = None
    enabled: bool = True
    # See Service.backup_excluded — a hard, non-overridable "never back this up".
    backup_excluded: bool = False
    backup_excluded_reason: str = ""
    #: See Service.wake_on_hit_enabled — a safety rail for the
    #: TrafficCollector "wake on hit" path, not a general wake toggle.
    wake_on_hit_enabled: bool = True
    #: See Service.wake_trigger - "call" (any request wakes it) or "button"
    #: (the maintenance page shows a Start button).
    wake_trigger: WakeTrigger = WakeTrigger.CALL
    #: Slugs that must be HEALTHY before this service can be judged. See
    #: Service.depends_on — the gateway case.
    depends_on: list[str] = Field(default_factory=list)
    #: Extra slugs that must be up before THIS service's backup (on top of its
    #: policy's `requires`). Not the same as depends_on — see docs/backup_wake.md.
    backup_requires: list[str] = Field(default_factory=list)
    backup_policy: str | None = None  # -> BackupPolicySpec.name
    #: How to act on this service itself (start/stop/restart). See Service.controller.
    controller: dict[str, Any] = Field(default_factory=dict)
    #: Limited automatic recovery; {} = off. See Service.recovery.
    recovery: dict[str, Any] = Field(default_factory=dict)
    #: How the linked Portainer stack is redeployed and guarded; {} = no deploy method.
    deploy: dict[str, Any] = Field(default_factory=dict)
    #: How this service's own data (a database in a container) is dumped; {} = not dumped.
    dump: dict[str, Any] = Field(default_factory=dict)
    #: Sub-services only: does the root's backup wait for it? See Service.backup_gate.
    backup_gate: BackupGate = BackupGate.IGNORE
    #: The operator's manual address. See Service.ip_address — discovered
    #: addresses are runtime state and never appear in this file.
    ip_address: str = ""
    probes: list[ProbeSpec] = Field(default_factory=list)
    proxy_hosts: list[ProxyHostSpec] = Field(default_factory=list)

    _collapse_backup_requires = field_validator("backup_requires")(_collapse_slugs)

    @field_validator("ip_address", mode="before")
    @classmethod
    def _check_ip(cls, value: Any) -> str:
        from orchestrator.registry.ip_address import validate_ip_address

        return validate_ip_address(value)


class RegistryFile(BaseModel):
    """Top-level shape of ``services.yaml``."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    nodes: list[NodeSpec] = Field(default_factory=list)
    backup_policies: list[BackupPolicySpec] = Field(default_factory=list)
    cleanup_policies: list[CleanupPolicySpec] = Field(default_factory=list)
    services: list[ServiceSpec] = Field(default_factory=list)
