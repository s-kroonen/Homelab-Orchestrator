# Feature Specification: Sources and connections as built

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-132  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of sources and connections: the connector contract and how a new kind is
added, several instances per kind, ownership of nodes and guests, the known gaps of OR-90; every
requirement with its proof or a gap."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Behaviour the owner has already decided to change is marked **(changing: OR-nnn)**. Open
questions for the redesign are at the end.

## Overview

| Term | Meaning |
|---|---|
| **Connection** | One configured instance of something the orchestrator talks to: its kind, id, name, enabled, default, site, scope, plain `settings` and encrypted `secrets`. Stored in `config/connections.yaml` |
| **Kind** | The type of a connection, with its fields (`connections/kinds.py`) and a read-only check (`connections/checks.py`) |
| **Source** | A connection whose kind has a connector: it gets its own page, status, lists, raw data and links |
| **Connector** | The code for one kind of source (`connectors/kinds.py`): summary, overview, tabs, resources with actions, raw endpoints, links |
| **Adapter** | The client a pipeline acts through, with a dry-run twin (`adapters/`). One per enabled connection of an adapter kind |

| Kind | Source | Several enabled | Secret fields |
|---|---|---|---|
| `proxmox` (Proxmox VE) | yes | yes | `token_secret`, `restore_token_secret` |
| `pbs` (Proxmox Backup Server) | yes | yes | `token_secret` |
| `proxy` (Traefik Manager) | yes | yes | `api_key` |
| `traefik_api` (Traefik API, traffic) | yes | no | `password` |
| `power` (power manager over MQTT) | yes | yes | `password` |
| `portainer` | yes | yes | `api_key` |
| `haos` (Home Assistant) | yes | no | `token` |
| `ntfy`, `email`, `webhook` (alert channels) | no | no | `token` / `password` |
| `ssh` (SSH, jump host, host runner) | no | no | none (paths to key files) |

Not built: SSH machines as a source (OR-83), Pterodactyl (OR-88), Nextcloud, TrueNAS, pfSense
(OR-138), a threat detection tool (OR-137).

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Connect a system (Priority: P1)

The owner adds a connection for a system (a Proxmox cluster, a Portainer), tests it, and saves it.
It works at once, without a restart, and its credentials are stored encrypted and never shown
again.

**Why this priority**: every other feature reads or acts through a connection.

**Independent Test**: add a dry-run connection through the API, test it, read it back with its
secret hidden, and see its adapter live without a restart.

**Acceptance Scenarios**:

1. **Given** a kind's required fields, **When** the connection is added, **Then** it is validated
   against its kind, written to the file with its secrets encrypted, audited by field name, and its
   adapter is swapped in behind the same handle.
2. **Given** a saved secret, **When** the connection is read, **Then** the secret shows only as set
   or not set.

---

### User Story 2 - Look at a system through its source page (Priority: P1)

Each source has a page with its status, an Overview, one tab per list (nodes, guests, stacks,
proxy hosts, datastores, power targets), Settings and a Raw tab. Pages never wait on the system.

**Why this priority**: the source pages are where the owner sees each system.

**Independent Test**: open every page of a dry-run source and check its tabs, lists and raw data,
and that no secret appears.

**Acceptance Scenarios**:

1. **Given** a source, **When** its page opens, **Then** it shows its last known status at once and
   its tabs, lists and raw endpoints answer.
2. **Given** a switched-off source, **When** its page opens, **Then** only its settings show.

---

### User Story 3 - Several of a kind (Priority: P1)

The owner runs two Proxmox clusters, two proxies or two Portainers. Each is its own source with its
own data, and rows (nodes, proxy hosts) belong to one of them.

**Why this priority**: the homelab grows over several sites (OR-119).

**Independent Test**: configure two sources of one kind and see each list and act on its own data.

**Acceptance Scenarios**:

1. **Given** two Proxmox clusters, **When** their pages open, **Then** each lists and imports its
   own nodes and guests.
2. **Given** two proxies, **When** a push runs, **Then** each pushes its own hosts.

---

### User Story 4 - Move from `.env` and share between sites (Priority: P2)

An older install keeps working with connections in `.env`; the owner moves them into the file in
one step. Shared connections are exported for another orchestrator.

**Why this priority**: upgrades must not break a running install.

**Independent Test**: start with connections only in `.env`, list them as from `.env`, move them,
and export and import the shared ones.

**Acceptance Scenarios**:

1. **Given** a kind only in `.env`, **When** sources are listed, **Then** it shows as from `.env`
   and still works.
2. **Given** a move into the file, **When** it finishes, **Then** the file owns the kind and the
   keys that can be deleted from `.env` are listed.

### Edge Cases

- A `connections.yaml` that cannot be read: the error shows on Sources and the previous settings
  stay in force.
- The file is edited outside the dashboard (CLI, editor, a copy from the other site): the change is
  applied within seconds without a restart.
- A second Portainer is added while the first exists only in `.env`: the first is moved into the
  file so it does not vanish.
- A connection a service's controller or check uses is deleted: refused unless forced, and the
  services then stop working until they point elsewhere.
- A half-filled connection from the setup wizard (a host without its token): kept, switched off.
- The master key is missing or another key is found: the orchestrator refuses to start.

## Requirements *(mandatory)*

### Functional Requirements

**Connections and their file**

- **FR-001**: A connection MUST be validated against its kind: known fields only, required fields
  present, values typed (text, number, flag, list, choice, secret).
- **FR-002**: `connections.yaml` MUST be written whole and atomically, readable by its owner only,
  with the previous copies kept (the last five); it MUST round-trip without loss.
- **FR-003**: A file that cannot be read MUST be reported on Sources and MUST NOT replace the
  settings in force.
- **FR-004**: An edit made outside the dashboard MUST be applied within seconds without a restart.
- **FR-005**: Rules over the whole set MUST hold: unique ids; for a kind that is not `multi`, at most
  one enabled connection; at most one default per kind.
- **FR-006**: The connection in use for a kind MUST be its default connection, else its first
  enabled one; a kind whose connections are all off MUST be off (its dry-run adapter in use).
- **FR-007**: Adding, editing, making default and deleting MUST go through one service for the
  dashboard, the API and the CLI, MUST be admin-only, and MUST be audited with the names of the
  changed fields, never their values.
- **FR-008**: Making a connection the default MUST first pin the links that named no instance to the
  previous default, and MUST report that the registry changed.
- **FR-009**: Deleting a connection that a service's controller or check uses MUST be refused unless
  forced.

**Secrets**

- **FR-010**: Every secret field MUST be stored encrypted with the master key (AES-256-GCM,
  `enc:v1:<key-id>:…`); `connections.yaml` and its copies MUST hold no plain secret, and a saved
  secret MUST never be shown or reported again.
- **FR-011**: The master key MUST live outside the data it protects (a named file, a Docker secret,
  or `STATE_DIR/keys/master.key` made once with mode 0400); only its fingerprint MUST ever be shown.
- **FR-012**: The orchestrator MUST refuse to start when the database names a key that is missing or
  different, instead of running with blank credentials.
- **FR-013**: Plain secrets from before MUST be encrypted at start, except while an update could
  still roll back; rotation MUST re-encrypt everything under the new key; decrypt MUST write
  everything back in plain for a downgrade.
- **FR-014**: The session-cookie key MUST be derived from the master key unless set explicitly.

**`.env`, the setup wizard and sharing**

- **FR-015**: A kind with no connection in the file MUST be read from `.env` and shown as from
  `.env`; once a kind is in the file, the file MUST own it and its `.env` keys MUST be ignored.
- **FR-016**: Moving `.env` connections into the file MUST write every one that only exists in
  `.env` and list the keys that can be deleted.
- **FR-017**: The setup wizard MUST write adapter answers to `connections.yaml`, never to `.env`;
  only filled-in kinds become connections, a half-filled one is kept switched off, and saving
  again MUST edit the connection in use rather than add one.
- **FR-018**: Export MUST print the shared connections without secrets and switched off; import MUST
  add only the ids this orchestrator lacks.

**Adapters at run time**

- **FR-019**: Every enabled connection of an adapter kind MUST have its own adapter; the default one
  of each kind MUST also be reachable as that kind's attribute, so code that names no source keeps
  working.
- **FR-020**: When a connection changes, the adapters MUST be rebuilt and swapped in behind the same
  handles, so running schedulers and collectors use the new values without a restart.
- **FR-021**: A controller or check MAY name a Portainer connection (`instance`); without one it MUST
  use the default Portainer.

**The connector contract**

- **FR-022**: Every connector MUST declare its kind, title, group, family and blurb, a summary, an
  overview, its tabs, its resources (columns, chips, row and bulk actions), its raw endpoints and its
  links into other sources.
- **FR-023**: Only kinds with a connector MUST be sources; alert channels and SSH settings MUST be
  edited where they are used (Notifications, System).
- **FR-024**: Raw endpoints MUST return what the system returns, read-only, with credentials
  redacted.
- **FR-025**: A source's status MUST come from a cache refreshed in the background and by Test; pages
  MUST never wait on a source, and a source never checked MUST read as not checked.
- **FR-026**: A switched-off source MUST keep its page and settings and show no data; its data calls
  MUST answer 409, and a failing call to the system MUST answer 502 with what went wrong.
- **FR-027**: A resource action MUST be declared on its resource and reached through one endpoint
  (`POST /api/sources/{id}/resources/{key}/actions/{action}`); destructive actions MUST confirm and
  risky ones MUST ask for the name to be typed.
- **FR-028**: Every source API MUST need a signed-in admin.

**Safety per source**

- **FR-029**: A source MAY be set to dry run: it pretends (reads from sample data, sends nothing)
  while the others stay live; `DRY_RUN=true` MUST make every source pretend, and a Test in dry run
  MUST contact nothing.
- **FR-030**: A read-only Portainer MUST show everything and start, stop, deploy or edit nothing.
- **FR-031**: Protected Portainer stacks and containers (by name) MUST need the name typed to stop,
  restart, redeploy or delete them; the API MUST answer 409 without it, and the assistant MUST be
  refused.

**Several of a kind and ownership**

- **FR-032**: Nodes and proxy hosts MUST record their source; rows without one MUST be claimed by the
  default source of their kind at start and when connections change, and a row with an owner MUST
  never move.
- **FR-033**: Each Proxmox source MUST list and import its own nodes and guests, and a node entered by
  hand MUST name its cluster.
- **FR-034**: Each proxy source MUST list, import, format and push its own hosts only.
- **FR-035**: Pages that know only a kind or a hostname MUST resolve it (`/find/source/<kind>`,
  `/find/proxy-host`) to the default source or the owning proxy.

**What each kind offers (lists and actions)**

- **FR-036**: Proxmox MUST offer nodes, guests, storage, backup jobs and tasks, with node and guest
  power, node import and linking a guest to a service. **(changing: OR-143, guest boot settings
  become read-only)**
- **FR-037**: Portainer MUST offer environments, stacks (each with its own page), containers, images,
  volumes and networks, with start, stop, restart, redeploy, delete and linking; an environment MUST
  link to the service and guest it runs on.
- **FR-038**: A proxy MUST offer proxy hosts, middlewares, import and format routes, with add, edit,
  push, on/off, delete and linking.
- **FR-039**: PBS MUST offer datastores and snapshots, with verify, protect and unprotect for one or
  a selection.
- **FR-040**: The power manager MUST offer its power targets, with wake for one or a selection, and
  restart and power off only after the node's name is typed.

### Key Entities *(include if feature involves data)*

- **Connection**: id, kind, name, enabled, default, site, scope (`local` or `shared`), notes,
  `settings`, `secrets` (encrypted). Each field maps to one attribute of the global settings.
- **Source status**: per source, the last check's result, its summary line and when.
- **Ownership**: `source_id` on nodes and proxy hosts; `instance` in a Portainer controller or
  check. Services, guests and stacks carry no source of their own.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A connection change is in effect without a restart.
- **SC-002**: No secret value appears in `connections.yaml`, an API answer, a page, the raw data or
  the audit log.
- **SC-003**: Every connector passes the same contract test.

## Assumptions

- One orchestrator per site; sharing between sites is an export and an import, not a sync
  (`docs/redundancy.md`).
- Connections are few (around ten); the whole file is read and written each time.

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_connections.py::test_a_connection_is_validated_against_its_kind`, `::test_values_are_typed_and_secrets_are_never_reported`, `test_connections_api.py::test_validation_and_duplicates` | test |
| FR-002 | `test_connections.py::test_the_file_round_trips_private_and_keeps_the_previous_copy` | test |
| FR-003 | `test_connections.py::test_a_broken_file_is_reported_not_trusted`, `::test_a_broken_file_leaves_the_environment_in_force`, `test_connections_api.py::test_a_broken_file_is_reported_not_fatal` | test |
| FR-004 | `test_connections_api.py::test_the_watcher_applies_an_edit_made_outside` | test |
| FR-005 | `test_connections.py::test_rules_over_the_whole_set` | test |
| FR-006 | `test_connections.py::test_the_connection_in_use_is_the_default_else_the_first_enabled`, `::test_a_kind_whose_connections_are_all_off_is_off` | test |
| FR-007 | `test_connections_api.py::test_needs_an_admin`, `::test_add_edit_and_secrets_stay_hidden`, `test_source_pages.py::test_settings_cards_dry_run_and_protected_stacks` (audit `connection.updated`). GAP: no test asserts that the audit holds field names and no values; review of `web/routers/connections.py` (`_audit`) | test |
| FR-008 | `test_connections_api.py::test_default_pins_links_and_reports_dirty` | test |
| FR-009 | `test_connections_api.py::test_delete_refuses_while_a_service_uses_it` | test |
| FR-010 | `test_vault.py::test_a_value_round_trips_and_names_its_key`, `::test_connections_yaml_holds_no_plain_secret`, `::test_new_secrets_are_stored_encrypted`, `test_connections_api.py::test_add_edit_and_secrets_stay_hidden` | test |
| FR-011 | `test_vault.py::test_the_key_file_is_made_once_and_kept_private`, `::test_the_cli_reports_and_exports` | test |
| FR-012 | `test_vault.py::test_a_missing_key_stops_the_start_instead_of_blank_credentials`, `::test_a_wrong_key_is_refused` | test |
| FR-013 | `test_vault.py::test_startup_encrypts_everything_left_from_before`, `::test_plain_text_from_before_waits_until_an_update_cannot_roll_back`, `::test_rotation_re_encrypts_everything_under_the_new_key`, `::test_decrypt_writes_everything_back_for_a_downgrade` | test |
| FR-014 | `test_vault.py::test_the_session_key_is_derived_unless_set` | test |
| FR-015 | `test_connections.py::test_env_only_connections_are_worked_out_and_marked`, `::test_the_file_owns_a_kind_and_the_environment_keeps_the_rest` | test |
| FR-016 | `test_connections_api.py::test_import_env_moves_and_lists_keys`, `::test_second_portainer_keeps_the_env_one` | test |
| FR-017 | `test_setup_connections.py::test_only_filled_in_kinds_become_connections`, `::test_a_half_filled_connection_is_kept_but_switched_off`, `::test_the_wizard_edits_the_connection_in_use_not_a_new_one`, `test_envfile.py::test_connector_keys_are_not_written_to_env` | test |
| FR-018 | `test_connections_api.py::test_shared_bundle_round_trip`, `test_vault.py::test_an_export_for_another_orchestrator_is_plain` | test |
| FR-019 | `test_connections.py::test_the_bundle_has_one_portainer_per_connection_and_reloads_in_place`, `test_connectors.py::test_two_proxmox_clusters_each_list_their_own` | test |
| FR-020 | `test_connections.py::test_reload_updates_the_live_settings_in_place`, `::test_the_bundle_has_one_portainer_per_connection_and_reloads_in_place` | test |
| FR-021 | `test_connections.py::test_one_instances_own_view_leaves_the_others_alone`, `test_connections_api.py::test_default_pins_links_and_reports_dirty` | test |
| FR-022 | `test_connectors.py::test_every_connector_meets_the_standard` | test |
| FR-023 | `test_connectors.py::test_alert_channels_and_ssh_are_not_sources`, `test_source_pages.py::test_channels_and_ssh_are_edited_where_they_are_used` | test |
| FR-024 | `test_connectors.py::test_raw_data_is_plain_json_without_credentials`, `test_source_pages.py::test_overview_resources_and_raw_answer` | test |
| FR-025 | `test_source_pages.py::test_all_sources_lists_every_source_with_its_status` | test |
| FR-026 | `test_source_pages.py::test_a_switched_off_source_shows_nothing_but_its_settings`. GAP: no test of the 502 answer for a failing call was found by name; review of `web/routers/source_pages.py` | test |
| FR-027 | `test_source_pages.py::test_a_pbs_lists_snapshots_and_verifies_or_protects_them`, `::test_a_power_manager_wakes_and_asks_for_the_name_to_power_off` | test |
| FR-028 | `test_source_pages.py::test_the_api_needs_an_admin`, `test_sources.py::test_everything_needs_an_admin` | test |
| FR-029 | `test_source_pages.py::test_dry_run_switch_makes_one_source_pretend`, `test_connections_api.py::test_test_endpoints_honour_dry_run`, `test_connections.py::test_a_check_says_what_is_wrong_without_touching_anything` | test |
| FR-030 | `test_linked_switch.py::test_read_only_portainer_refuses_the_stop_but_the_proxy_is_still_unserved`, `test_stacks.py::test_read_only_portainer_creates_nothing`, `test_dumps.py::test_read_only_portainer_dumps_nothing` | test |
| FR-031 | `test_source_pages.py::test_settings_cards_dry_run_and_protected_stacks`, `::test_stack_page_has_compose_and_raw_and_knows_what_is_protected` | test |
| FR-032 | `test_connectors.py::test_unowned_rows_go_to_the_default_source_and_owned_ones_stay` | test |
| FR-033 | `test_sources.py::test_a_cluster_lists_and_imports_its_own_nodes`, `::test_a_node_added_by_hand_names_its_cluster`, `test_source_pages.py::test_two_proxmox_clusters_each_show_and_act_on_their_own` | test |
| FR-034 | `test_source_pages.py::test_two_proxies_each_list_and_push_their_own_hosts`, `test_sources.py::test_format_is_a_tab_of_each_proxy` | test |
| FR-035 | `test_sources.py::test_find_source_opens_the_default_one_of_a_kind`. GAP: no test of `/find/proxy-host` was found by name; review of `web/routers/source_pages.py` | test |
| FR-036 | `test_sources.py::test_proxmox_lists_nodes_and_guests_and_refresh_pulls_them`, `::test_nodes_and_guests_that_exist_only_in_proxmox_can_be_imported`, `test_source_pages.py::test_proxmox_storage_backup_jobs_tasks_and_overview` | test |
| FR-037 | `test_source_pages.py::test_a_portainer_has_its_stacks_containers_and_docker_lists`, `::test_an_environment_links_to_the_service_and_guest_it_runs_on`, `test_sources.py::test_portainer_lists_stacks` | test |
| FR-038 | `test_source_pages.py::test_a_proxy_lists_routers_middlewares_backends_and_its_review`, `test_sources.py::test_import_pulls_unknown_routes_into_records`, `::test_format_plan_then_run_rewrites_the_route_and_records_the_run` | test |
| FR-039 | `test_source_pages.py::test_a_pbs_lists_snapshots_and_verifies_or_protects_them` | test |
| FR-040 | `test_source_pages.py::test_a_power_manager_wakes_and_asks_for_the_name_to_power_off` | test |
| SC-001 | `test_connections.py::test_reload_updates_the_live_settings_in_place`, `test_connections_api.py::test_the_watcher_applies_an_edit_made_outside` | test |
| SC-002 | `test_vault.py::test_connections_yaml_holds_no_plain_secret`, `test_connectors.py::test_raw_data_is_plain_json_without_credentials`, `test_source_pages.py::test_a_source_page_has_its_tabs_and_never_its_secrets`. GAP: the audit log side is not tested (see FR-007) | test |
| SC-003 | `test_connectors.py::test_every_connector_meets_the_standard` | test |

## Security & Data *(mandatory, dev-standard preset)*

- **User input**: connection forms (dashboard, API, CLI), a hand-edited or imported
  `connections.yaml`, the setup wizard, and the systems' own answers. Forms and the file are
  validated against the kind; the file is read with errors reported and the previous settings kept.
  Answers from the systems are data shown on pages and raw tabs.
- **Dangerous operations**: each connection points the orchestrator at a URL or host with a
  credential, so whoever edits connections decides where credentials are sent; editing is admin
  only and audited. Resource actions (power, stack control, snapshot protect, push) are declared per
  resource, confirmed, and name-typed when risky.
- **Secrets and personal data**: API tokens, keys and passwords of every system, encrypted at rest
  with a master key kept outside the data; never shown, logged or audited. The master key itself is
  printed once by the CLI for safekeeping.
- **New dependencies**: none (an as-built spec).

## Findings for the review (OR-146)

Found while writing this spec; each needs an item or a fix.

1. **Stale document.** `docs/connections.md` says only Portainer may have several connections
   switched on; the code allows several for Proxmox, PBS, proxy, power and Portainer.
2. **Unused HTTP client.** `connectors/http.py` (`ApiClient`) is used nowhere, though
   `docs/connectors.md` tells new connectors to use it; every adapter keeps its own client.
3. **A new kind needs global settings.** Every field of a kind names an attribute of the global
   `Settings` (and so an `.env` key name). Adding a kind therefore adds settings, against OR-74
   ("no new `.env` keys").
4. **All connectors in one file.** `connectors/kinds.py` holds all seven connectors (1,514 lines);
   adding one edits a shared file.
5. **Pipelines use the default instance.** Wake, backup, health and guest disk checks use the
   default Proxmox (OR-90); a second cluster works on its own page but not in those pipelines.
6. **Power manager per node.** A node does not record which power manager switches it (OR-90).

## Open questions for the redesign

1. **One way to add a kind.** A kind today needs a `KindSpec`, a check, a `Connector`, an adapter
   with a dry-run twin, a factory entry and global settings. Is the target one module per kind with
   no global settings (OR-74), and does the configured source of OR-142 fit the same contract?
2. **Ownership everywhere.** Should guests, stacks and services carry their source, so every
   pipeline works per source instead of on the default (OR-90, and OR-131 question 5)?
3. **Actions against the collector principle.** Proxmox node and guest power and PBS protect and
   verify stay (owner, OR-119); guest boot settings go (OR-143). Should each connector declare which
   of its actions are "fault actions" and which are edits, so the rule for new sources is checked
   in code?
4. **Grants per source.** With several users (OR-139), is access to a source page and its lists
   granted per source, per resource, or only through the things a user was given?
5. **Connections in the backup.** `connections.yaml` is not part of the System page backups;
   OR-75 asks for the encrypted config in the orchestrator's backups.
