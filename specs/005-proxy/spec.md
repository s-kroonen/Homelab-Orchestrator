# Feature Specification: Proxy and routing as built (proxy hosts, Traefik, route checks, maintenance, traffic)

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-135  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of proxy and routing: what the orchestrator reads, writes and owns in each
provider, as the starting point for OR-113; every requirement with its proof or a gap."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Editing routers and middlewares in general is specified separately in OR-113.

## Overview

| Part | What it is |
|---|---|
| **Proxy host** | The orchestrator's record of one hostname: service, upstream, provider, entry points, certificate resolver, route options, config file, `wake_on_hit`, its own `enabled` switch, and the signature of what was last pushed |
| **Traefik Manager** (`proxy` source) | Where proxy hosts are written: routes in its config files, one file per service by default |
| **Traefik API** (`traefik_api` source) | Read only: routers, services, middlewares, health of backends, metrics |
| **Route checks** | `traefik:<host>` (inside, through the proxy) and `public:<host>` (from outside, public DNS) checks created per host |
| **Maintenance page** | Traefik's `errors` middleware sends 502 to 504 for a host to the orchestrator, which shows a page and wakes the service |
| **Traffic** | Per-router counts from Traefik metrics and the access log, with GeoIP by country |

What the orchestrator **owns** in Traefik Manager: routes it created (and their redirect
companions), the shared maintenance middleware, and the enabled state of routes it links. What it
only **reads**: hand-written files and routes made by others (shape tells who made a route, not its
name). What it **may change** on a route it does not own: the backends of a failover, weighted or
mirror service (with a preview and a read-back), and the enabled state.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Route a hostname to a service (Priority: P1)

The owner adds a proxy host for a service; it is validated, saved, pushed to Traefik Manager in the
standard shape, and verified, with a check created for it.

**Why this priority**: routing is how every service is reached, and the main cause of incidents
(OR-113).

**Independent Test**: create a proxy host against the dry-run Traefik Manager, push it, and read
the sync state and the route.

**Acceptance Scenarios**:

1. **Given** a valid host, **When** it is saved, **Then** it is pending create, then in sync after a
   push, and a route check exists.
2. **Given** a create Traefik Manager refuses, **When** the push runs, **Then** it is rolled back and
   the other hosts still push.

---

### User Story 2 - See every route, owned or not (Priority: P1)

The proxy page lists every router, middleware and backend of every provider, says who made each
one, and reviews what is wrong.

**Why this priority**: most routes are not made by the orchestrator.

**Independent Test**: read a dry-run inventory with owned, hand-written and broken routes.

**Acceptance Scenarios**:

1. **Given** a hand-written route, **When** the inventory is read, **Then** it is listed as
   hand-written and never edited by a push.

---

### User Story 3 - A sleeping service wakes on a visit (Priority: P1)

A visit to a host whose service is down shows a maintenance page and wakes the service, within the
wake-on-hit rails; a button service waits for its Start button.

**Why this priority**: nodes sleep; visits must bring them back.

**Independent Test**: hit the maintenance page for a dry-run service that is down.

**Acceptance Scenarios**:

1. **Given** a `call` service that is down, **When** its host is visited, **Then** a wake starts once
   and the page shows its progress.

---

### User Story 4 - See the traffic (Priority: P2)

Requests per host, their status classes, durations and countries are counted from Traefik and its
access log.

**Why this priority**: traffic shows use and drives wake on hit.

**Independent Test**: feed dry-run metrics and log lines and read the samples and roll-ups.

### Edge Cases

- Traefik Manager cannot list its routes (a file that does not parse): the route list is unknown,
  hosts read "not compared" with the file named, never "removed".
- A route differs because of an edit in Traefik Manager directly: the host shows as detached; a
  push repairs it.
- A host was deleted and created again: it takes its old route over.
- A route another route replaced: treated as external, not re-created; it can be adopted.
- A move between config files that leaves a copy: reported, not trusted.

## Requirements *(mandatory)*

### Functional Requirements

**Proxy host records**

- **FR-001**: A proxy host MUST be validated at edit time, all fields reported at once: hostname
  (lowercased, wildcards allowed, unique), upstream (`http` or `https` with port), provider, entry
  points (named, not internal, not empty), certificate resolver (checked against the known list when
  known); a local-only host MUST skip the upstream and entry point checks.
- **FR-002**: Create, read, update and delete MUST need a signed-in admin, MUST reject an unknown
  service, and the audit MUST record only the changed fields.
- **FR-003**: The default entry point MUST be the configured one when valid, else `websecure`, else
  the first non-internal one.

**Pushing to Traefik Manager**

- **FR-004**: Each host MUST have a sync state (pending create, update, delete, in sync, detached,
  external) worked out from its signature and what Traefik Manager has; a change made in Traefik
  Manager MUST show as detached, and a push MUST repair it.
- **FR-005**: A push MUST apply per host in a safe order (enable, update, then disable), MUST roll back
  a refused create, MUST NOT let one host stop the others, and MUST record a signature only after
  success; an unreachable Traefik Manager MUST be reported, not guessed.
- **FR-006**: External (not owned) routes MUST only get their enabled state pushed; adopted routes
  MUST never be deleted when their host is; local-only hosts MUST NOT be pushed.
- **FR-007**: A route MUST be written to its config file (a per-service template by default, a per
  host override, or the manager's default); its redirect companion MUST go into the same file; a file
  the manager cannot write MUST be refused before anything is written.
- **FR-008**: A move between files MUST verify the result, take the redirect companion first, and
  report a copy left behind.
- **FR-009**: Enabling and disabling MUST be stored at once and toggled in Traefik Manager on the next
  push, taking the redirect companion along and undoing the first toggle when the second fails.
- **FR-010**: Saving the registry MUST write the YAML and then push, and the YAML MUST be saved even
  when the push fails.

**Reading Traefik**

- **FR-011**: The inventory MUST list routers (provider, file, maker, host), middlewares and backends
  (with what uses them), and say who made a route from its shape; parts that cannot be read MUST be
  named.
- **FR-012**: The review MUST report errors, what is not read yet, hand-written routes with the form
  version, clean-up candidates and redundant redirect routers.
- **FR-013**: An unreadable or unparsable config file MUST make the route list unknown and name the
  file; a good read MUST clear it.
- **FR-014**: The live status of a host MUST be matched, missing or unknown from the Traefik API's
  routers (hosts parsed from rules, case-insensitive); any failure of that read MUST give unknown,
  never an error.
- **FR-015**: A failover, weighted or mirror host MUST list its backends with versions; swaps, URL and
  health-check edits, weights and mirrors MUST be previewed, refused with a reason when bad, applied
  until a refusal, and verified by reading Traefik back; a single-backend host MUST NOT be edited
  there.
- **FR-016**: A route another route replaced MUST be external and offered for adoption; adopting MUST
  link without writing to Traefik Manager.

**Formatting routes**

- **FR-017**: Format MUST plan per host (already standard, can be recreated, refused because it would
  lose something), recreate a route in the standard shape, leave the old one when the new one is
  refused, put things back when deleting the old one fails, skip a route that changed since the plan
  and hosts that are off, and stop at the first failure unless told to go on.
- **FR-018**: HSTS MUST be off by default and added only when asked, creating its middleware when
  Traefik lacks it.

**Route checks and the maintenance page**

- **FR-019**: Every proxy host MUST get an inside check and an outside check that needs the internet
  and uses public DNS; a disabled host's check MUST be skipped and come back unchanged.
- **FR-020**: The maintenance rule MUST catch only 502 to 504, be attached to owned routes only (never
  hand-written ones), be written and read back, and be reported when missing or dangling.
- **FR-021**: The maintenance page MUST show an info page for an unknown service, "not managed" for a
  disabled one, the progress of a wake on the first hit without a second wake, a distinct page for a
  node without power management, and a failed page after a failed wake; it MUST never answer 5xx.

**Wake on hit and traffic**

- **FR-022**: Wake on hit MUST need all three rails (the host, the service, and the node while it is
  off), MUST NOT fire for a healthy service, a button service, or without new traffic, and MUST NOT
  repeat on repeated hits.
- **FR-023**: Router metrics MUST be parsed into samples per router matched to a proxy host, and
  pruned past their retention.
- **FR-024**: The access log collector MUST attribute lines to hosts (by request host or router), roll
  up status classes and durations per minute, never count a line twice across polls, keep its cursor,
  and warn when nothing parses or matches.
- **FR-025**: GeoIP MUST bucket local and reserved addresses as local, resolve public ones to a country
  (and city when the database has it), and read unknown without crashing.

### Key Entities *(include if feature involves data)*

- **Proxy host** (`proxy_host`): see the Overview; owned by one proxy source (OR-132).
- **Traffic sample**, **traffic roll-up**, **geo traffic sample**: per router or host, per minute.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A push never deletes or rewrites a route the orchestrator does not own.
- **SC-002**: A failed write leaves the previous route in place.

## Assumptions

- Traefik Manager is the only writer the orchestrator uses; Pangolin and NPM are read as
  providers only.
- One default proxy; several proxies each own their hosts (OR-132).

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_proxy_validation.py::test_hostname_rejects_with_a_reason`, `::test_upstream_rejects_with_a_friendly_reason`, `::test_internal_traefik_entry_point_is_refused`, `::test_validate_proxy_host_reports_every_field_at_once`, `::test_local_only_hosts_skip_upstream_and_entry_point_checks`, `test_proxy_hosts.py::test_wildcard_hostname_is_accepted`, `::test_duplicate_hostname_conflicts` | test |
| FR-002 | `test_proxy_hosts.py::test_create_list_get_update_delete`, `::test_router_401s_without_a_session`, `::test_unknown_service_id_is_rejected`, `::test_update_audit_records_only_changed_fields` | test |
| FR-003 | `test_proxy_validation.py::test_default_prefers_the_configured_setting_when_valid`, `::test_default_is_websecure_when_present`, `::test_default_is_the_first_non_traefik_entry_point_otherwise` | test |
| FR-004 | `test_proxy_push.py::test_a_new_host_is_pending_create_then_in_sync_after_a_push`, `::test_an_edit_is_pending_update_with_a_note_and_nothing_is_written`, `::test_a_change_made_in_traefik_manager_is_detached_and_push_repairs_it` | test |
| FR-005 | `test_proxy_push.py::test_apply_order_is_enable_then_update_and_disable_last`, `::test_a_rejected_create_is_rolled_back_and_does_not_stop_the_other_hosts`, `::test_signature_is_recorded_only_after_a_successful_push`, `::test_unreachable_traefik_manager_is_reported_not_guessed` | test |
| FR-006 | `test_proxy_push.py::test_external_routes_only_get_their_enabled_state_pushed`, `::test_adopted_routes_are_never_deleted_when_the_host_is_deleted`, `::test_local_hosts_are_not_pushed` | test |
| FR-007 | `test_proxy_config_files.py::test_default_template_is_one_file_per_service`, `::test_create_posts_the_per_host_override_over_the_template`, `::test_the_redirect_companion_goes_into_the_same_file_as_its_main_route`, `::test_template_file_the_manager_does_not_have_fails_the_push_and_writes_nothing` | test |
| FR-008 | `test_proxy_config_files.py::test_move_resaves_into_the_resolved_file_with_the_move_request_shape_and_verifies`, `::test_move_takes_the_redirect_companion_along_first`, `::test_move_that_leaves_a_copy_behind_is_reported_not_trusted` | test |
| FR-009 | `test_proxy_host_enabled.py::test_disable_is_db_only_then_toggles_traefik_manager_on_push`, `::test_toggle_takes_the_redirect_companion_along_in_a_safe_order`, `::test_a_failed_second_toggle_undoes_the_first` | test |
| FR-010 | `test_proxy_push.py::test_save_to_yaml_writes_the_yaml_then_pushes_and_reports`, `::test_yaml_is_saved_even_when_the_push_fails`, `::test_a_crashing_pusher_never_fails_save_to_yaml` | test |
| FR-011 | `test_proxy_inventory.py::test_routers_carry_provider_file_maker_and_host`, `::test_backends_used_by_and_managed`, `::test_middlewares_used_by_and_entrypoint`, `::test_router_shape_decides_who_made_it`, `::test_a_part_that_could_not_be_read_is_named` | test |
| FR-012 | `test_proxy_inventory.py::test_review_errors_and_what_is_not_read_yet`, `::test_review_hand_written_says_the_form_version_or_stays`, `::test_review_clean_up`, `::test_redirect_routers_when_the_entry_point_already_redirects` | test |
| FR-013 | `test_proxy_read_errors.py::test_an_unreadable_file_is_named`, `::test_a_file_that_does_not_parse_makes_the_list_unknown`, `::test_a_good_read_clears_the_error` | test |
| FR-014 | `test_traefik_status.py::test_matched_when_hostname_present`, `::test_missing_when_hostname_absent_but_poll_succeeded`, `::test_connection_failure_returns_none_not_raise`, `test_proxy_hosts.py::test_live_status_unknown_when_traefik_unreachable` | test |
| FR-015 | `test_backend_edit.py::test_a_failover_host_lists_its_services_with_versions`, `::test_a_single_backend_host_is_not_edited_here`, `::test_bad_edits_are_refused_with_the_reason`, `::test_apply_adopts_composites_and_stops_at_a_refusal`, `::test_verify_waits_for_traefik_to_show_the_change` | test |
| FR-016 | `test_replaced_route.py::test_a_replaced_route_is_external_not_re_created`, `::test_adopt_links_an_unlinked_record_without_writing_to_traefik_manager` | test |
| FR-017 | `test_route_format.py::test_analysis_accepts_a_plain_route_and_refuses_anything_it_would_lose`, `::test_apply_recreates_the_route_in_the_standard_shape`, `::test_a_route_the_runtime_refuses_is_removed_and_the_old_one_stays`, `::test_a_failed_delete_of_the_old_route_puts_things_back`, `::test_a_route_that_changed_since_the_plan_is_not_touched`, `::test_hosts_that_are_off_are_left_exactly_alone`, `::test_the_run_stops_at_the_first_failure_unless_told_to_go_on` | test |
| FR-018 | `test_route_format.py::test_hsts_is_off_by_default_and_never_changes_an_old_fingerprint`, `::test_hsts_that_traefik_does_not_have_is_created_by_the_format` | test |
| FR-019 | `test_detection.py::test_every_proxy_host_gets_an_outside_check_that_needs_the_internet`, `::test_the_outside_check_uses_public_dns_and_the_real_hostname`, `test_probe_enabled.py::test_disabling_a_host_skips_its_probe_and_enabling_brings_it_back_unchanged` | test |
| FR-020 | `test_maintenance_live_check.py::test_the_rule_catches_only_502_to_504`, `::test_a_hand_written_route_is_left_alone`, `::test_attaching_the_rule_writes_and_reads_it_back`, `::test_attached_but_dangling_rule_counts_as_missing` | test |
| FR-021 | `test_maintenance_page.py::test_unknown_service_shows_an_info_page`, `::test_disabled_service_shows_not_managed`, `::test_first_hit_triggers_a_wake_and_shows_progress`, `::test_a_second_hit_does_not_duplicate_the_wake`, `::test_node_with_no_power_management_shows_the_distinct_unsupported_page`, `::test_a_failed_wake_renders_the_failed_page`, `::test_a_wake_that_cannot_start_renders_a_page_not_a_5xx`, `::test_a_template_that_fails_to_render_falls_back_to_a_static_page`, `::test_a_failed_query_renders_the_static_page_not_a_5xx` (OR-149). Limit: an unreachable database fails in the session dependency before the handler runs, as for `/readyz` | test |
| FR-022 | `test_traffic_metrics.py::test_wake_on_hit_three_way_gate`, `::test_wake_on_hit_skips_when_service_already_healthy`, `::test_wake_on_hit_skips_when_traffic_has_not_increased`, `::test_wake_on_hit_does_not_spam_repeated_hits`, `::test_wake_on_hit_never_fires_for_a_start_button_service` | test |
| FR-023 | `test_traffic_metrics.py::test_parse_router_metrics_sums_codes_and_duration`, `::test_collector_inserts_sample_for_matched_router`, `::test_collector_prunes_samples_older_than_retention` | test |
| FR-024 | `test_access_log_collector.py::test_request_host_attribution_needs_no_router_lookup`, `::test_rollup_counts_status_classes_and_durations`, `::test_repolling_the_same_tail_does_not_double_count`, `::test_cursor_is_persisted_in_the_setting_table`, `::test_warns_when_nothing_parses` | test |
| FR-025 | `test_geoip.py::test_local_and_reserved_ips_bucket_as_local_even_without_a_reader`, `::test_known_public_ip_resolves_to_its_country`, `::test_city_capable_database_also_returns_city`, `::test_public_ip_not_in_database_is_unknown_not_a_crash` | test |
| SC-001 | `test_proxy_push.py::test_external_routes_only_get_their_enabled_state_pushed`, `::test_adopted_routes_are_never_deleted_when_the_host_is_deleted`, `test_maintenance_live_check.py::test_a_hand_written_route_is_left_alone` | test |
| SC-002 | `test_proxy_push.py::test_a_rejected_create_is_rolled_back_and_does_not_stop_the_other_hosts`, `test_route_format.py::test_a_route_the_runtime_refuses_is_removed_and_the_old_one_stays` | test |

## Security & Data *(mandatory, dev-standard preset)*

- **User input**: proxy host forms (validated per field before storing), config file names (plain
  file names only), Traefik Manager and Traefik answers (data), access log lines (parsed, never
  executed), visitors of the public maintenance page.
- **Dangerous operations**: writing live routes in Traefik Manager (owned routes only, verified,
  rolled back on refusal); backend edits on routes the orchestrator does not own (previewed,
  verified); the maintenance page lets the public trigger wakes, limited by the three rails and the
  button mode.
- **Secrets and personal data**: the Traefik Manager API key and Traefik API password (encrypted,
  OR-132). The access log and GeoIP samples hold visitors' addresses and countries: personal data
  (retention question in OR-140).
- **New dependencies**: none (an as-built spec).

## Findings for the review (OR-149)

1. **Size**: `adapters/proxy/traefik_manager.py` (2,312 lines), `registry/proxy_push.py` (1,290),
   `registry/proxy_inventory.py` (1,160), `web/routers/proxy_hosts.py` (1,493), and
   `docs/proxy_hosts.md` (over 1,500 lines). Proxy logic sits in `registry/`, not in a proxy package.
2. **Hand-written routes in Traefik Manager's files**: nothing guarantees a save by Traefik Manager
   keeps routers written by hand into a file it writes (OR-113 comment).
3. **Rate limits on the public paths** (maintenance page, hooks): OR-13, not built.
4. **Known issues**: OR-38 (a host dropped before it was saved leaves its pushed route), OR-60 and
   OR-93 (why a backend is DOWN).

## Open questions for the redesign

1. **OR-113 scope**: routers and middlewares editing builds on this push model. Does it extend the
   proxy host record, or replace it with a router model per provider?
2. **Deploy an app in one place** (OR-119): users and assistants may change proxy routes within their
   rights. Which route fields may a non-admin change?
3. **Traffic and privacy**: how long visitor addresses and countries are kept (OR-140).
