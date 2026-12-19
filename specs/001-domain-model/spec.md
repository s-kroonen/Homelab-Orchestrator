# Feature Specification: Domain model as built (services, sub-services, stacks, guests, nodes)

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-131  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of the domain model: every entity and every kind of sub-service, with
its fields, its rules and where it is stored; every requirement with its proof or a gap; open
questions for the redesign in OR-117."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Behaviour the owner has already decided to change is marked **(changing: OR-nnn)**. Open
questions for the redesign are at the end; they are not answered here.

## Overview

| Entity | What it is | Stored in | Saved in `services.yaml` |
|---|---|---|---|
| Node | A machine: a Proxmox host, or a machine of another source | `node` table | yes |
| Service | One thing the homelab runs and checks. A **root** service owns a guest; a **sub-service** has a parent | `service` table | yes |
| Guest | A Proxmox VM or container. **Not an entity:** the guest side of a root service, keyed by node and VMID | `service.guest_kind`, `guest_id`, `node_id`; `guest_boot_setting`; `guest_facts` | only on the root service |
| Stack | A Docker stack in Portainer. **Not an entity:** a sub-service whose controller names a Portainer stack | `service.controller` (JSON) | as the sub-service |
| Container | A container in a stack. **Not an entity:** a check on the stack's sub-service | `probe` (kind `portainer`, name `container:<name>`) | as a check |
| Check (probe) | One health check of a service | `probe` table | yes |
| Proxy host | One hostname routed by the reverse proxy to a service | `proxy_host` table | yes, under its service |
| Backup policy | When and how root services are backed up | `backup_policy` table | yes |
| Cleanup policy | When a backup datastore is pruned and garbage-collected | `cleanup_policy` table | yes |
| Group | A free-text label on a service. **Not an entity** | `service.group` | yes |
| Archived item | A deleted service, proxy host or backup policy kept for undo | `archived_service` table | no |
| Runtime state | Verdicts, discovered addresses, power state, guest readings | `service_state`, `node_state`, `guest_facts`, `guest_boot_setting` | no |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Describe what runs where (Priority: P1)

The owner records each node, each root service with its guest, and the sub-services inside it
(stacks, add-ons, units), with their checks and proxy hosts. The registry refuses a description
that does not hang together.

**Why this priority**: every other area (health, wake, backup, proxy, dashboard) reads this model.

**Independent Test**: load a registry file with nodes, roots, sub-services, checks and proxy hosts
and read it back; load files with broken references and see each refused with the reason.

**Acceptance Scenarios**:

1. **Given** a file whose references resolve, **When** it is loaded, **Then** every node, service,
   check, proxy host and policy exists in the live registry.
2. **Given** a sub-service with its own guest, a parent cycle, an unknown node or an unknown
   policy, **When** the file is loaded, **Then** loading stops and names each problem.

---

### User Story 2 - A sub-service lives on its root's guest (Priority: P1)

A sub-service (a stack on a VM, an add-on on Home Assistant) has no guest of its own. Everything
that needs a guest (health gate, wake, backup) uses the root's guest and node.

**Why this priority**: it decides how faults fold together and what a wake or a backup touches.

**Independent Test**: create a sub-service under a root, stop the root's guest, and see the
sub-service reported DOWN under it; move the root to another node and see the sub-service move.

**Acceptance Scenarios**:

1. **Given** a root on node A with a sub-service, **When** the root moves to node B, **Then** the
   sub-service is on node B.
2. **Given** a stopped root guest, **When** a health cycle runs, **Then** the sub-service is DOWN,
   not FAILED.

---

### User Story 3 - A stack is one sub-service (Priority: P1)

Adopting a Portainer stack makes one sub-service linked to the stack by endpoint and name, with a
check per container. The stack's data stays in Portainer.

**Why this priority**: stacks are the main kind of sub-service, and the deploy and switch flows
rely on this shape.

**Independent Test**: adopt a dry-run stack and see one sub-service, its container checks, its
proxy hosts and nothing copied from Portainer.

**Acceptance Scenarios**:

1. **Given** a stack in Portainer, **When** it is adopted, **Then** one sub-service exists with a
   check `container:<name>` per container.
2. **Given** a registry with a child per container (an older shape), **When** the orchestrator
   starts, **Then** those children become checks on the stack.

---

### User Story 4 - Switch a service and everything linked to it (Priority: P2)

One switch turns a service off or on with its proxy hosts, its stack or container and, when asked,
its guest. What is actually on is read back from the systems, never remembered.

**Why this priority**: it is how a service is parked without touching the systems by hand.

**Independent Test**: switch a dry-run service off and on and read the linked state.

**Acceptance Scenarios**:

1. **Given** a service with a proxy host and a stack, **When** it is switched off, **Then** the
   host stops being served first and the stack stops after.
2. **Given** a change made in Portainer directly, **When** the linked state is read, **Then** it
   shows *mixed* and names the part that differs, and nothing is changed back.

---

### User Story 5 - Edits are saved, kept and can be undone (Priority: P2)

Every registry change is saved to `services.yaml` on its own after a short quiet time, with the
previous file kept. A deleted item waits in an archive and can be restored.

**Why this priority**: the registry is the orchestrator's own data; losing an edit loses work.

**Independent Test**: change a service, wait, read the file and its history; delete a service and
restore it.

**Acceptance Scenarios**:

1. **Given** autosave on, **When** a service changes, **Then** `services.yaml` holds the change and
   the previous file is in the history.
2. **Given** a deleted service with sub-services, **When** it is restored within the retention,
   **Then** it and its sub-services come back as a load of their YAML would make them.

### Edge Cases

- A cycle in hand-edited data: walks stop at the depth limit, and loading refuses the file.
- A root whose `guest_kind` is `none`: it has a node but no guest; the guest gate does not apply.
- Several root services on one guest: allowed; guest-level alerts are per guest, not per service.
- A file that puts a never-backed-up service in a policy: it loads with a warning and the
  exclusion wins; an edit that does the same is refused.
- A service deleted from `services.yaml` while the orchestrator runs: a reset removes it, archives
  it, and keeps its backup history.
- A node still named by a kept service cannot be removed.

## Requirements *(mandatory)*

### Functional Requirements

**Nodes**

- **FR-001**: A node MUST have a unique name, and MAY have an address (where its own API answers),
  a power target (opaque, read by the power adapter), notes, an *always on* flag and a *wake on
  hit* rail.
- **FR-002**: A node MUST belong to one source (`source_id`). A node without an owner MUST be
  claimed by the default source of its kind, and a node that has an owner MUST keep it.
- **FR-003**: A node that a service names MUST NOT be deleted.

**Services and the tree**

- **FR-004**: A service MUST have a unique slug and a name; it MAY have a description, a group
  label, a manual IP address, and the flags `enabled`, `backup_excluded` (with a reason),
  `wake_on_hit_enabled` and `wake_trigger` (`call` or `button`).
- **FR-005**: A root service (no parent) MUST name a node, and MAY name a guest (`guest_kind` vm or
  ct, and `guest_id`), a backup policy and extra backup prerequisites (`backup_requires`).
- **FR-006**: A sub-service MUST name a parent, MUST NOT have a guest or a backup policy of its own,
  and MUST carry its root's node; moving the root to another node moves every sub-service with it.
- **FR-007**: The tree MUST be at most 4 levels deep and free of cycles; loading and editing MUST
  refuse a parent link that breaks either.
- **FR-008**: Deleting a service that has sub-services MUST require an explicit cascade; with it,
  the sub-services are deleted too.
- **FR-009**: The guest, node and root of any service MUST be resolved through its root (the
  effective guest).
- **FR-010**: A service is *served* only when it and every ancestor are enabled; disabling a
  service MUST park its whole subtree (its proxy hosts are not served, the scanner skips it) without
  rewriting any child's or host's own switch.
- **FR-011**: `depends_on` MUST list other services only (no self, no cycle); a dependency that is
  not HEALTHY MUST make the dependant UNKNOWN, not FAILED.
- **FR-012**: The group label MUST have no effect on behaviour (backups, routing, health); it only
  groups services for display and bulk selection.
- **FR-013**: A service's manual IP address MUST be a valid IPv4 or IPv6 address or blank, MUST win
  over a discovered address, and a discovered address MUST NOT mark the registry as changed.

**Kinds of sub-service (implicit)**

- **FR-014**: The kind of a service MUST follow from its `controller` block: `portainer` with
  `stack` (a stack), `portainer` with `container` (a single container), `haos` with `addon` or
  `core` (a Home Assistant add-on or the core), `docker` (a container through a transport),
  `systemd` (a unit through a transport), `command` (argument lists through a transport), or none.
  A root without a controller acts on its guest; a sub-service without one MUST NOT be acted on by
  itself.
- **FR-015**: A controller block MUST be validated on load and on edit: a known type, its required
  fields, exactly one of `container` and `stack` for Portainer, exactly one of `addon` and `core`
  for Home Assistant, commands as argument lists (never a shell string), and an optional Portainer
  connection (`instance`).

**Stacks and containers**

- **FR-016**: Adopting a Portainer stack MUST create one sub-service linked by endpoint and stack
  name, a check `container:<name>` per container, the proxy hosts that point at it and, where the
  stack comes from Git, a deploy method; nothing of the stack (compose file, Git URL, environment)
  MUST be copied.
- **FR-017**: Adopting MUST check everything before it changes anything, MUST undo what it made if a
  later step fails, and MUST refuse a stack that is already linked.
- **FR-018**: At start, a sub-service per container under a stack MUST become a check on the stack
  (keeping required, backup-wait, its other checks, proxy hosts, references and dump), unless it
  holds what a check cannot (its own recovery or deploy settings, or a second dump).
- **FR-019**: A stack's *running* state MUST mean: up in Portainer and every container its required
  container checks name is running (every container when it names none). Starting an up stack
  MUST start only those containers; a stack that is down MUST be started as a whole.
- **FR-020**: Creating a stack MUST show a preview with secrets masked and need a confirmation;
  deleting one MUST ask for its name and refuse while something linked to it is on. Environment
  values and Git passwords MUST go to Portainer and never be stored, logged or audited.
  **(changing: OR-144, admin-only)**

**Per-service settings blocks**

- **FR-021**: `recovery` MUST be `{}` (off) or a policy with `enabled`, `steps` (from `restart`,
  `restart_parent`, `restart_guest`, `propose_restore`), `max_attempts`, `window_s` and `settle_s`,
  validated on load and on edit.
- **FR-022**: `deploy` MUST be `{}` (no deploy method) or a validated block, and a deploy method
  MUST only be accepted on a service linked to a stack.
- **FR-023**: `dump` MUST be `{}` or a validated block whose target is a container of the service's
  stack; credentials MUST come from the container's own environment, never through the
  orchestrator.
- **FR-024**: `backup_gate` on a sub-service MUST be `ignore` (default) or `required`; with
  `required`, the root's backup MUST start the sub-service if stopped and wait until it is healthy,
  and MUST refuse to back up when it is not. A check MAY instead be marked `backup_waits`, and the
  backup then waits for those checks only.
- **FR-025**: A sub-service MUST NOT be backed up on its own.
- **FR-026**: A `backup_excluded` service MUST NOT be in a backup policy; an edit that puts it there
  MUST be refused, and a policy MUST never resolve it even if a file still names it.

**Checks and proxy hosts**

- **FR-027**: A check MUST belong to one service and have a name unique within it, a kind (one of
  the 15 kinds), `required`, `enabled`, `timeout_s`, `order`, `backup_waits`, `needs_internet` and a
  `config` validated per kind.
- **FR-028**: A proxy host MUST have a hostname and MAY name its service, upstream, provider, entry
  points, certificate resolver, route options, `wake_on_hit` and its own `enabled` switch; it MUST
  belong to one proxy source.
- **FR-029**: A request MAY wake a service only when the proxy host opts in (`wake_on_hit`), the
  service's rail is on, and the node's rail is on while the node is off; a `button` service MUST
  wake only when its Start button is pressed.

**Guests (implicit)**

- **FR-030**: A guest MUST be identified by its node and VMID; several root services MAY share one.
- **FR-031**: A guest's boot settings (start at boot, order, delays) MUST be kept as the last
  reading from Proxmox, so a plan for an off node still knows them.
  **(changing: OR-143, read-only; the write-through to Proxmox goes)**
- **FR-032**: A guest's readings from inside (guest agent: addresses, filesystems, users, OS) MUST be
  kept per source and guest key, rewritten each health cycle, and forgotten with their guest.

**Storage, saving and undo**

- **FR-033**: `services.yaml` MUST be the saved copy and the database the live copy: at start the
  registry tables MUST be overwritten from the file, and runtime, history and sign-in tables MUST
  NOT be touched.
- **FR-034**: Loading MUST refuse a file with unresolved references (unknown node, policy, parent,
  dependency or cleanup policy; a sub-service with a guest or a policy; parent or dependency
  cycles; too deep a tree; invalid controller, recovery, deploy or dump blocks; invalid entry points
  or certificate resolver), naming every problem at once.
- **FR-035**: With autosave on, every registry change MUST be written to `services.yaml` after a
  quiet period, keeping the previous file in a bounded history; a failed write MUST show as pending
  with a Retry, and nothing MUST be retried on its own.
- **FR-036**: A reset MUST reload the registry from the file, dropping live edits; removing a
  service from the file MUST delete it and its checks but keep its backup history.
- **FR-037**: Deleting a service (with its sub-services), a proxy host or a backup policy MUST park a
  snapshot in the archive for the retention period; restoring MUST rebuild it as a load would, and
  MUST refuse what cannot be restored (a host without its service, a taken name) without changing
  anything.
- **FR-038**: The archive and the not-found page MUST need a signed-in admin before they say what
  existed.

**Switch and linked state**

- **FR-039**: The linked state of a service (proxy hosts, stack or container, and for a root its
  guest) MUST be read from the systems each time and reported as on, off, mixed (naming what
  differs) or none; a change made outside MUST be reported, once, and never reverted.
- **FR-040**: Switching off MUST go outermost first (proxy hosts, then stack or container, then the
  guest only when asked, children before parents); switching on MUST go innermost first and wait
  for the stack before serving the hosts.
- **FR-041**: A switch MUST be refused while a backup of the root runs or another switch of it runs;
  a sub-service MUST NOT come on under a parent that is off; children keep their own intent unless
  `restore_children` is asked.

### Key Entities *(include if feature involves data)*

- **Node**: name, address, power target, always on, wake-on-hit rail, owning source. Runtime: power
  state, holds.
- **Service**: slug, name, description, group, enabled, flags, manual IP, node (root) or parent
  (sub-service), guest (root only), policy and prerequisites (root only), `depends_on`, and four
  untyped settings blocks (`controller`, `recovery`, `deploy`, `dump`), `backup_gate`. Runtime:
  verdict, check results, discovered address.
- **Check**: belongs to a service; kind, config, flags.
- **Proxy host**: belongs to a service (or none) and to a proxy source; hostname, upstream, routing
  options, switches.
- **Backup policy / cleanup policy**: schedule, mode, retention, prerequisites, wake and power
  behaviour; a backup policy may run a cleanup policy before or after.
- **Guest** (implicit): node + VMID on a root service; boot settings and inside readings stored
  apart, keyed differently (`node, vmid` and `source_id, guest_key`).
- **Stack** (implicit): a sub-service with `controller: {type: portainer, endpoint, stack}`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A save followed by a reset gives back the same registry (round trip without loss).
- **SC-002**: A deleted service, with its sub-services, comes back unchanged from the archive.
- **SC-003**: Every registry file the orchestrator writes loads again without problems.

## Assumptions

- The registry holds a few dozen services; the whole tree is read into memory for each walk.
- One Proxmox cluster is the default; other clusters show on their own source page, but wake,
  backup and health use the default cluster (OR-90).
- `services.yaml` is edited by hand only rarely; the dashboard, CLI and MCP are the normal routes.

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_registry_api.py::test_node_create_update_delete`, `::test_node_duplicate_name_is_rejected`, `::test_node_wake_on_hit_enabled_defaults_true_and_is_editable` | test |
| FR-002 | `test_connectors.py::test_unowned_rows_go_to_the_default_source_and_owned_ones_stay` | test |
| FR-003 | `test_registry_api.py::test_node_in_use_cannot_be_deleted`, `test_registry_loader.py::test_removing_a_node_still_referenced_by_a_kept_service_is_rejected` | test |
| FR-004 | `test_registry_api.py::test_service_create_get_update_delete`, `::test_service_duplicate_slug_is_rejected`, `::test_service_group_create_update_and_default` | test |
| FR-005 | `test_registry_api.py::test_service_create_validation`, `test_service_tree.py::test_validate_references_rejects_bad_trees` | test |
| FR-006 | `test_service_tree.py::test_api_creates_a_sub_service_on_the_roots_node`, `::test_moving_a_root_to_another_node_moves_its_children`, `::test_reparenting_clears_the_guest_and_detaching_makes_a_root` | test |
| FR-007 | `test_service_tree.py::test_validate_references_rejects_bad_trees`, `::test_update_rules_for_children_and_loops` | test |
| FR-008 | `test_service_tree.py::test_deleting_a_parent_needs_cascade` | test |
| FR-009 | `test_service_tree.py::test_tree_index_walks_and_inherits` | test |
| FR-010 | `test_service_tree.py::test_disabling_a_sub_service_parks_its_hosts_but_not_their_own_switch`, `::test_a_disabled_root_is_not_scanned_and_blocks_wakes` | test |
| FR-011 | `test_registry_api.py::test_service_update_rejects_unknown_node_and_cycles`, `test_guest_gate.py::test_dependency_down_makes_dependant_unknown` | test |
| FR-012 | GAP: no test that a group changes nothing; `test_registry_loader.py::test_group_round_trips_through_yaml` covers storage only. Review of `db/models.py` (`Service.group`) | review |
| FR-013 | `test_service_ip_api.py::test_validator_accepts_ipv4_ipv6_and_blank`, `::test_yaml_round_trip_and_discovery_never_dirties`, `::test_yaml_with_a_bad_ip_is_refused` | test |
| FR-014 | `test_controllers.py::test_build_controller_picks_the_right_thing`, `::test_guest_controller_drives_the_guest` | test |
| FR-015 | `test_controllers.py::test_validate_controller_rejects`, `::test_validate_controller_accepts_and_normalises`, `::test_api_rejects_a_bad_controller` | test |
| FR-016 | `test_stacks.py::test_adopt_creates_the_services_links_the_host_and_adds_probes`, `::test_a_stack_without_git_gets_no_deploy_method` | test |
| FR-017 | `test_stacks.py::test_adopt_checks_everything_before_changing_anything`, `::test_a_failure_part_way_undoes_what_was_made`, `::test_adopting_twice_is_refused` | test |
| FR-018 | `test_stack_fold.py::test_folding_turns_container_children_into_checks_on_the_stack`, `::test_a_child_that_is_something_else_stays`, `::test_a_containers_dump_moves_to_the_stack_and_one_with_recovery_stays` | test |
| FR-019 | `test_controllers.py::test_an_active_stack_with_a_stopped_container_is_not_running`, `::test_waking_a_stack_starts_only_the_needed_stopped_container`, `::test_a_stopped_stack_is_started_as_a_whole` | test |
| FR-020 | `test_stacks.py::test_preview_masks_every_secret`, `::test_create_needs_the_confirmation`, `::test_create_goes_through_portainer_and_keeps_no_secret`, `::test_delete_asks_for_the_name`, `::test_delete_refuses_while_something_linked_is_on` | test |
| FR-021 | `test_recovery.py::test_policy_defaults_and_validation`, `::test_the_service_api_normalises_and_rejects_a_recovery_block` | test |
| FR-022 | `test_deploy_config.py::test_a_deploy_needs_a_portainer_stack`, `::test_the_file_is_checked_when_loaded`, `::test_the_api_refuses_a_deploy_without_a_stack`, `::test_dropping_the_stack_link_while_a_deploy_exists_is_refused` | test |
| FR-023 | `test_dumps.py::test_a_dump_needs_a_container_to_run_in`, `::test_the_command_uses_the_containers_own_credentials`, `::test_the_mongo_dump_is_handed_the_credentials_themselves` | test |
| FR-024 | `test_service_tree.py::test_a_required_sub_service_that_is_not_healthy_refuses_the_backup`, `::test_a_required_sub_service_that_is_healthy_lets_the_backup_run`, `test_stack_fold.py::test_a_backup_waits_only_for_the_checks_marked_so` | test |
| FR-025 | `test_service_tree.py::test_a_sub_service_cannot_be_backed_up_on_its_own` | test |
| FR-026 | `test_backup_excluded_guard.py::test_a_policy_cannot_select_a_never_backed_up_service`, `::test_a_policy_never_resolves_it_even_if_the_file_still_names_it`, `::test_a_file_that_contradicts_loads_but_the_editor_refuses_to_save_it` | test |
| FR-027 | `test_registry_api.py::test_probe_create_update_delete`, `::test_probe_create_validation`, `::test_probe_duplicate_name_and_kind_switch_are_checked` | test |
| FR-028 | `test_proxy_entrypoints_registry.py` (entry points and resolver), `test_connectors.py::test_unowned_rows_go_to_the_default_source_and_owned_ones_stay` (owner) | test |
| FR-029 | `test_wake_on_hit_edges.py::test_the_node_switch_only_matters_while_the_node_is_off`, `::test_the_service_switch_and_the_registry_always_count`, `test_power_check_and_wake_gate.py::test_button_service_shows_the_button_and_starts_nothing_on_a_plain_hit` | test |
| FR-030 | GAP: no test of several roots on one guest was found by name. Review of `registry/tree.py` and `notify/engine.py` (guest alerts keyed by `node/vmid`) | review |
| FR-031 | `test_boot_order.py::test_the_sequence_follows_proxmox_order_and_delays`, `::test_startup_strings_round_trip` | test |
| FR-032 | `test_guest_agent.py::test_a_reading_survives_storage_unchanged`, `::test_readings_are_kept_and_forgotten_with_their_guest` | test |
| FR-033 | `test_registry_loader.py::test_reconcile_loads_all_entities`, `::test_reset_discards_live_edits` | test |
| FR-034 | `test_service_tree.py::test_validate_references_rejects_bad_trees`, `test_registry_api.py::test_service_update_rejects_unknown_node_and_cycles`, `test_service_ip_api.py::test_yaml_with_a_bad_ip_is_refused` | test |
| FR-035 | `test_ui_overhaul.py::test_a_change_is_written_to_services_yaml_by_itself`, `::test_run_once_writes_the_yaml_and_keeps_the_previous_one`, `::test_history_keeps_only_the_newest`, `::test_pending_says_what_is_not_written_when_autosave_is_off` | test |
| FR-036 | `test_registry_loader.py::test_reset_discards_live_edits`, `::test_removing_service_from_yaml_deletes_it_but_preserves_backup_history` | test |
| FR-037 | `test_archive.py::test_delete_archives_and_restore_brings_it_all_back`, `::test_restore_refuses_what_cannot_work_and_changes_nothing`, `::test_entries_are_purged_after_their_retention`, `::test_a_deleted_backup_policy_comes_back_with_its_services` | test |
| FR-038 | `test_archive.py::test_archive_page_needs_login`, `::test_not_found_page_does_not_tell_strangers_what_existed` | test |
| FR-039 | `test_linked_switch.py::test_state_reads_proxy_stack_and_says_they_agree`, `::test_a_change_made_in_portainer_shows_as_mixed_never_fixed`, `::test_an_outside_change_is_reported_once_and_cleared_when_it_agrees_again` | test |
| FR-040 | `test_linked_switch.py::test_switching_off_unserves_the_proxy_then_stops_the_stack`, `::test_switching_a_parent_off_takes_the_children_down_first`, `::test_switching_on_starts_the_stack_waits_then_serves`, `::test_the_guest_is_only_stopped_when_asked` | test |
| FR-041 | `test_linked_switch.py::test_nothing_is_switched_off_while_a_backup_runs`, `::test_a_second_switch_while_one_runs_is_refused`, `::test_a_sub_service_cannot_come_on_under_a_switched_off_parent`, `::test_children_are_only_watched_unless_asked_to_come_back` | test |
| SC-001 | `test_registry_api.py::test_crud_edits_round_trip_through_save_and_reset`, `test_service_tree.py::test_yaml_round_trip_keeps_the_tree_and_the_node` | test |
| SC-002 | `test_archive.py::test_delete_archives_and_restore_brings_it_all_back` | test |
| SC-003 | GAP: round trips are tested per field, not for every file the saver writes. Review of `registry/loader.py` (`save_registry_to_yaml`) | review |

## Security & Data *(mandatory, dev-standard preset)*

- **User input** entering the model: the dashboard, the API, the CLI, MCP tools and a hand-edited
  `services.yaml`. Each goes through the same validation: the YAML schema (unknown keys refused),
  `validate_references`, and the per-block validators (controller, recovery, deploy, dump, IP,
  entry points, certificate resolver). The registry path is checked before it is read
  (`test_registry_path_validation.py`).
- **Dangerous operations** reached by that input: commands of `command`, `docker` and `systemd`
  controllers run through a transport as argument lists, never a shell string; dump commands run
  inside the container with names restricted to a safe alphabet; stack create and delete go to
  Portainer after a confirmation; a switch can stop a guest only when asked.
- **Secrets and personal data** touched: none are stored in the registry. Stack environment values
  and Git passwords pass to Portainer without being stored, logged or audited; dumps use the
  container's own credentials.
- **New dependencies**: none (an as-built spec).

## Open questions for the domain model redesign (OR-117)

These are recorded, not answered; OR-117 decides them. The gaps and these questions are tracked in OR-145.

1. **Kinds as data.** The kind of a service follows from `controller.type` and from which settings
   blocks are filled in. Does a service get an explicit kind (root guest service, stack, container,
   add-on, unit, game server, external), with a typed schema per kind instead of four JSON blocks?
2. **Guest as an entity.** Guest data sits in three places with three keys (`service.node_id +
   guest_id`, `guest_boot_setting (node, vmid)`, `guest_facts (source_id, guest_key)`), none of
   which names the cluster. Does Guest become an entity keyed by source, node and id, which root
   services and grants (OR-139) point at?
3. **Stack as an entity.** A stack is known only through a sub-service's controller. Does a Stack
   (source, endpoint, name) become an entity, so it can exist, be granted to a customer and be
   watched before or without a service on it?
4. **Pterodactyl servers and other hosted things.** Customers get a Proxmox guest, a Pterodactyl
   server or a Docker stack (OR-119). Is each of those a kind of service, or an entity of its own
   source that a service may point at?
5. **Ownership by source.** Nodes and proxy hosts carry a `source_id`; services, guests and stacks
   do not. Should every entity that comes from a source carry it, so a second Proxmox cluster or
   Portainer works in every pipeline (OR-90)?
6. **One source of truth.** `services.yaml` and the database both hold the registry, kept in step by
   the loader, autosave and reset. Which one is the truth after the redesign (OR-124)?
7. **A root without a guest.** Every root must name a node, even with `guest_kind: none`. Is a
   service with no node (an external API, a cloud service) part of the model?
8. **Recovery per service.** The owner wants automation set per service (OR-119): the `recovery`
   block does this for restarts and restore proposals. Does it also cover which actions need a
   person, per service and per role?
9. **Grants.** Permissions in OR-139 attach to nodes, services, sub-services, guests, stacks and game
   servers. Which of these are entities the grant can point at, and does a grant on a parent cover
   its sub-services?
10. **Names.** "Service" also means a Traefik service in the proxy code. Does the redesign rename
    one of them?
