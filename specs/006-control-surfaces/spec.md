# Feature Specification: Control surfaces as built (sign-in, API, assistant, notifications, live updates)

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-136  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of the control surfaces: dashboard and API, sign-in and sessions, the MCP
assistant and its approvals, notifications, live updates, the CLI and the audit log; the control
surface rules of constitution VII traced to tests; every requirement with its proof or a gap."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Users and roles beyond one admin role are specified later (OR-139).

## Overview

| Surface | Who uses it | Authenticated by |
|---|---|---|
| Dashboard pages and their API (`/api/...`, `/api/views/...`) | admins | passkey session (signed cookie) |
| Live updates (`/api/events`, a server-sent stream) | admins | passkey session |
| MCP (`/mcp`) | AI assistants | OAuth 2.1 with PKCE, or a personal token |
| Deploy webhooks (`/hooks/...`) | Git hosts | a per-service key or signature (see OR-134) |
| Maintenance page (`/maintenance/{slug}`) | the public, through Traefik | none, on purpose (see OR-135) |
| `/healthz`, `/readyz` | monitors | none |
| Push notifications, ntfy, e-mail, webhook | admins' devices and channels | outbound only |
| `orchestrator-cli` | the owner on the host | access to the container |

One role exists: **admin**. Every admin can do everything.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Sign in safely from anywhere (Priority: P1)

The dashboard is reachable from the internet. Admins sign in with passkeys only; the first admin
needs a setup link printed on the host; more admins need an invite.

**Why this priority**: the orchestrator holds power over the whole homelab (OR-119).

**Independent Test**: register the first admin with the setup link, invite a second, sign in and
out, and see every protected endpoint refuse without a session.

**Acceptance Scenarios**:

1. **Given** no admin, **When** someone registers without the setup link, **Then** it is refused.
2. **Given** a removed passkey, **When** a session it signed in with is used, **Then** it is ended.

---

### User Story 2 - Let an assistant work, with a person in the loop (Priority: P1)

An assistant connects over MCP with scopes. Reading and safe actions run at once and are audited as
the connection; dangerous actions wait for a person to approve them.

**Why this priority**: assistants are a main way of working (OR-119).

**Independent Test**: connect a client through OAuth with PKCE, call read, act and dangerous tools,
and approve, deny and let expire a waiting request.

**Acceptance Scenarios**:

1. **Given** a tool outside the connection's scopes, **When** it is called, **Then** it is refused and
   logged.
2. **Given** a dangerous action, **When** it is called, **Then** it waits and runs only after a
   person approves it.

---

### User Story 3 - Be told what matters, once (Priority: P1)

State changes are announced after they are confirmed, folded under their root cause, damped when
they flap, and sent to the channels the rules pick, with a link to the right page.

**Why this priority**: alerts are how the owner learns about faults when away.

**Independent Test**: feed the engine a sequence of states and read what is sent and to which
channel.

**Acceptance Scenarios**:

1. **Given** a node that goes down with its services, **When** the scanner runs, **Then** one alert
   names the node and the services fold under it.

---

### User Story 4 - Pages stay live (Priority: P2)

Open pages update in place from a stream of committed changes.

**Why this priority**: the dashboard is the main interaction.

**Independent Test**: commit writes and read them from the stream.

### Edge Cases

- A rolled-back write: nothing is published.
- A slow reader of the live stream: loses its oldest events only.
- A dead notification channel: reported, never raised into the pipeline that announced.
- A push subscription the push service has forgotten: removed.
- A replayed refresh token: the whole connection is ended.

## Requirements *(mandatory)*

### Functional Requirements

**Sign-in, admins and sessions**

- **FR-001**: The first admin MUST register only with the setup link made at start (one link, reused
  until used, dead once an admin exists); further admins MUST register only with an invite, which is
  single-use, can expire and can be revoked.
- **FR-002**: Sign-in MUST be by passkey only; an unknown credential MUST be refused, and sign-out
  MUST clear the session.
- **FR-003**: A session MUST be valid only while the passkey it signed in with exists and belongs to
  that admin, and while the admin's session version is the one it signed in with; removing a
  passkey MUST end its sessions, disabling an admin MUST end theirs, and a reset MUST end all.
- **FR-004**: An admin MUST be able to add, rename and remove their own passkeys (never the last one)
  and MUST NOT reach another admin's; an admin MUST NOT disable or remove themselves, and at least one
  admin MUST stay active.
- **FR-005**: A break-glass reset from the CLI MUST end every session and invite and print a new setup
  link; invites from the CLI MAY add a passkey to an existing admin.
- **FR-006**: Every dashboard page and API MUST need a signed-in admin, except the maintenance page,
  `/healthz`, `/readyz`, the PWA manifest and service worker, and the token-authenticated paths;
  pages MUST redirect to sign-in keeping the query of an alert link.
- **FR-007**: Waking a service by its public wake path MUST need an admin; the API reference MUST be
  admin-only, and the framework's public docs MUST be off.

**Requests from browsers**

- **FR-008**: Every state-changing browser request MUST come from the dashboard itself (its `Origin`
  is the host or a configured address; without `Origin`, `Sec-Fetch-Site` is `same-origin`), else 403;
  non-browser clients and token-authenticated paths MUST be left to their own checks; hosts MUST be
  compared without default ports.

**The assistant (MCP)**

- **FR-009**: Unauthenticated MCP calls MUST answer 401 pointing at the metadata; the metadata MUST
  match what clients check; MCP switched off MUST answer 404.
- **FR-010**: OAuth MUST require PKCE, accept only safe redirect URIs (loopback on any port), refuse a
  foreign redirect without redirecting, use single-use codes bound to PKCE, rotate refresh tokens and
  end the connection on a replay, and let revoking stop a token at once; access tokens MUST expire.
- **FR-011**: Client metadata documents MUST be fetched only from trusted hosts.
- **FR-012**: Tools MUST follow the connection's scopes: listing and calling outside them MUST be
  refused and logged; bad arguments MUST be an error result.
- **FR-013**: An act tool MUST run at once and be audited as the connection; a dangerous action
  (restore, power off, delete a stack, an unguarded deploy, a check change, adopting a route,
  applying retention, a command dump, cleanup) MUST wait for a person's approval, and MUST NOT run
  when denied or expired; "ask before every change" MUST park even a safe action.
- **FR-014**: A connection MUST NOT read another's request; revoking a connection MUST cancel its
  waiting requests; call history MUST redact arguments.
- **FR-015**: Personal tokens MUST have their own role, work without OAuth, be stored hashed, and a
  role change MUST apply on the next call.

**Notifications**

- **FR-016**: A state MUST be announced only after it is confirmed by two scans; the first sight MUST
  be silent, a blip MUST never be announced, UNKNOWN MUST be announced like any change, and a
  recovery MUST be announced only for what was announced.
- **FR-017**: Effects MUST fold into their root cause without paging; flapping MUST alert once and
  then mute; a dead node MUST be announced once with its services folded under it.
- **FR-018**: Rules MUST pick level, scope, severity and channels; by default only the important
  events are announced; rules MUST be validated on create and edit.
- **FR-019**: Channels (ntfy, webhook, e-mail, push) MUST be isolated from each other; a dead channel
  MUST be reported, not raised; a test MUST report each channel.
- **FR-020**: Every alert MUST link to the page and the spot of the thing, an approval link winning
  over the page link, using the public address.
- **FR-021**: A failed scheduled job MUST be announced as a warning with the reason, the same failure
  once a day, and its recovery once.

**Push to devices (PWA)**

- **FR-022**: The manifest and service worker MUST be public and installable; the push API MUST need a
  login; the VAPID key MUST be made once; a subscription MUST be added, listed, renewed and removed;
  a device MUST get only what its settings allow; a forgotten device MUST be removed and a failing
  push service MUST keep the device and say why.

**Live updates and the activity feed**

- **FR-023**: A committed write MUST publish what changed (once per row per commit, nothing on a
  rollback); the stream MUST greet, send events and ping when idle, and MUST need a login.
- **FR-024**: The activity feed MUST merge runs and audit entries newest first, filter by service and
  group, respect its limit, and need a login.

**Audit**

- **FR-025**: Every state-changing action MUST write an audit entry with the actor (admin, assistant
  connection, CLI or a pipeline); secrets MUST never be in it.

### Key Entities *(include if feature involves data)*

- **Admin**, **WebAuthn credential**, **pending approval** (invites, MCP requests, restores, power
  off), **MCP client**, **MCP grant**, **MCP auth code**, **MCP call**, **notification rule**,
  **notification event**, **target state**, **push subscription**, **audit entry**.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: No state-changing endpoint answers without authentication.
- **SC-002**: No dangerous action runs from an assistant without a person's approval.

## Assumptions

- One role (admin); several roles come with OR-139.
- TLS ends at Traefik; the container serves plain HTTP behind it.

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_admin_recovery.py::test_nobody_registers_the_first_admin_without_the_setup_link`, `::test_the_start_makes_one_setup_link_and_reuses_it`, `::test_a_second_setup_link_dies_once_the_first_admin_exists`, `test_auth.py::test_second_admin_without_invite_is_rejected`, `::test_invite_allows_a_second_admin_once_then_is_consumed`, `::test_expired_invite_is_rejected`, `test_admin_management.py::test_a_revoked_invite_no_longer_registers` | test |
| FR-002 | `test_auth.py::test_login_with_valid_credential_sets_session`, `::test_login_with_unknown_credential_401s`, `::test_logout_clears_the_session` | test |
| FR-003 | `test_admin_management.py::test_a_removed_passkey_cannot_sign_in_and_its_sessions_end`, `::test_disabling_an_admin_ends_their_sessions_even_after_enabling`, `test_admin_recovery.py::test_reset_ends_every_session_and_invite_and_prints_a_setup_link`, `::test_removing_a_passkey_ends_the_sessions_it_signed_in` | test |
| FR-004 | `test_admin_management.py::test_a_passkey_can_be_renamed`, `::test_your_only_passkey_cannot_be_removed`, `::test_another_admins_passkey_is_out_of_reach`, `::test_you_cannot_disable_or_remove_yourself`, `::test_the_cli_disables_and_enables_and_keeps_one_admin_active` | test |
| FR-005 | `test_admin_recovery.py::test_reset_ends_every_session_and_invite_and_prints_a_setup_link`, `::test_invite_for_an_admin_adds_a_passkey_to_that_account` | test |
| FR-006 | `test_auth.py::test_protected_endpoints_401_without_a_session`, `::test_dashboard_page_redirects_when_not_logged_in`, `test_activity.py::test_login_redirect_keeps_the_query_of_an_alert_link`, `test_push_pwa.py::test_manifest_and_service_worker_are_public_and_installable`, `test_healthz.py::test_healthz_returns_ok` | test |
| FR-007 | `test_security_hardening.py::test_a_visitor_cannot_wake_anything`, `::test_an_admin_still_can`, `::test_the_api_map_is_not_public`, `::test_an_admin_gets_the_reference` | test |
| FR-008 | `test_security_hardening.py::test_a_post_from_another_site_is_refused`, `::test_the_dashboard_itself_and_non_browsers_pass`, `::test_the_configured_address_counts_as_the_dashboard`, `::test_token_authenticated_paths_are_left_to_their_token`, `::test_hosts_are_compared_without_default_ports` | test |
| FR-009 | `test_mcp.py::test_unauthenticated_is_a_401_pointing_at_the_metadata`, `::test_metadata_matches_what_claude_checks`, `::test_switched_off_is_404` | test |
| FR-010 | `test_mcp.py::test_pkce_is_required`, `::test_registration_rejects_unsafe_redirect_uris`, `::test_loopback_redirect_matches_on_any_port`, `::test_authorize_refuses_a_foreign_redirect_without_redirecting`, `::test_code_is_single_use_and_bound_to_pkce`, `::test_refresh_rotates_and_a_replayed_token_kills_the_connection`, `::test_revoking_stops_the_token_at_once`, `::test_access_token_expires` | test |
| FR-011 | `test_mcp.py::test_metadata_documents_are_only_fetched_from_trusted_hosts` | test |
| FR-012 | `test_mcp.py::test_initialize_and_list_follow_the_scopes`, `::test_a_tool_without_its_scope_is_refused_and_logged`, `::test_bad_arguments_are_an_error_result`, `::test_configure_tools_need_their_scope` | test |
| FR-013 | `test_mcp.py::test_an_act_tool_runs_at_once_and_is_audited_as_the_connection`, `::test_dangerous_without_propose_is_refused`, `::test_dangerous_waits_then_runs_only_after_approval`, `::test_a_denied_request_never_runs`, `::test_an_expired_request_cannot_be_approved`, `::test_unguarded_deploy_is_dangerous_and_a_guarded_one_is_not`, `::test_ask_before_every_change_parks_even_a_safe_action` | test |
| FR-014 | `test_mcp.py::test_one_connection_cannot_read_anothers_request`, `::test_revoking_the_connection_cancels_its_waiting_requests`, `::test_history_lists_calls_with_redacted_args` | test |
| FR-015 | `test_mcp.py::test_personal_token_has_its_own_role_and_works_without_oauth`, `::test_tokens_are_stored_hashed`, `::test_changing_a_role_takes_effect_on_the_next_call` | test |
| FR-016 | `test_notifications.py::test_first_sight_is_silent_and_a_change_needs_two_scans`, `::test_a_blip_never_announces`, `::test_unknown_is_announced_like_any_other_change`, `::test_recovery_is_announced_only_for_what_was_announced` | test |
| FR-017 | `test_notifications.py::test_effects_fold_into_the_root_cause_and_do_not_page`, `::test_flapping_alerts_once_then_mutes`, `::test_scanner_announces_a_dead_node_once_and_folds_the_services` | test |
| FR-018 | `test_notifications.py::test_rules_pick_levels_scope_severity_and_channels`, `::test_default_announces_the_important_ones_only`, `::test_rules_crud_and_validation` | test |
| FR-019 | `test_notifications.py::test_multi_notifier_isolates_channels`, `::test_a_dead_channel_is_reported_not_raised`, `::test_test_endpoint_reports_each_channel_and_feed_lists_it`, `::test_ntfy_sends_headers_and_encodes_non_ascii`, `::test_smtp_builds_the_message` | test |
| FR-020 | `test_notifications.py::test_links_name_the_page_and_the_spot`, `::test_an_approval_link_wins_over_the_page_link`, `::test_channels_get_the_link_to_the_thing`, `test_push_pwa.py::test_alert_links_use_the_public_address` | test |
| FR-021 | `test_job_alerts.py::test_a_failed_job_is_a_warning_with_the_error`, `::test_the_same_failure_is_sent_once_a_day`, `::test_working_again_is_announced_once` | test |
| FR-022 | `test_push_pwa.py::test_push_api_needs_a_login`, `::test_vapid_key_is_created_once_and_is_a_p256_point`, `::test_subscribe_list_resubscribe_and_remove`, `::test_a_device_gets_only_what_its_settings_allow`, `::test_a_device_the_push_service_has_forgotten_is_removed`, `::test_a_failing_push_service_keeps_the_device_and_says_why` | test |
| FR-023 | `test_live_events.py::test_a_committed_write_publishes_what_changed`, `::test_a_rolled_back_write_publishes_nothing`, `::test_the_same_row_written_twice_in_one_commit_is_one_event`, `::test_a_slow_reader_loses_its_oldest_events_only`, `::test_the_stream_says_hello_sends_events_and_pings_when_idle`, `::test_the_endpoint_needs_a_login` | test |
| FR-024 | `test_activity.py::test_feed_merges_runs_and_audits_newest_first`, `::test_feed_filters_by_service`, `::test_feed_filters_by_group`, `::test_feed_respects_limit`, `::test_activity_api_requires_login` | test |
| FR-025 | `test_registry_api.py::test_service_audit_records_the_admin`, `test_mcp.py::test_an_act_tool_runs_at_once_and_is_audited_as_the_connection`. GAP: no test sweeps every state-changing endpoint for an audit entry or checks that no secret lands in one; review of `audit/log.py` | test |
| SC-001 | `test_auth.py::test_protected_endpoints_401_without_a_session`, `test_route_auth_sweep.py::test_no_state_changing_endpoint_answers_without_a_session` (every route the app serves; the public ones listed with their reason), `::test_the_sweep_sees_every_route`, `::test_every_public_endpoint_still_exists` (OR-150) | test |
| SC-002 | `test_mcp.py::test_dangerous_waits_then_runs_only_after_approval`, `::test_a_denied_request_never_runs` | test |

## Security & Data *(mandatory, dev-standard preset)*

Constitution VII and `docs/security/control-surface.md` (CS-1 to CS-7), traced:

| Rule | State in the prototype | Proof |
|---|---|---|
| CS-1 every state change authenticated | yes, by session, token or key | FR-006, SC-001 |
| CS-2 explicit pairing | first admin by a setup link from the host; assistants by OAuth consent or a personal token | FR-001, FR-010 |
| CS-3 localhost by default | not checked here; the dashboard is public behind Traefik by the owner's choice | none |
| CS-4 origin and host checked | `Origin` / `Sec-Fetch-Site` checked; `Host` allow-list not found | FR-008 |
| CS-5 input validated at the boundary | per endpoint (see the other specs) | none here |
| CS-6 rate limits on login and pairing | not built (OR-13) | none |
| CS-7 no secrets in logs; tokens hashed | MCP tokens hashed; secrets encrypted (OR-132) | FR-015 |

- **User input**: every request of the surfaces above; client metadata documents from trusted hosts
  only.
- **Dangerous operations**: everything the admin role can do; for assistants, gated by scopes and
  approvals.
- **Secrets and personal data**: passkey public keys, session cookies (signed with a key derived from
  the master key), MCP tokens (hashed), push subscriptions, audit entries naming admins and
  connections.
- **New dependencies**: none (an as-built spec).

## Findings for the review (OR-150)

1. **`docs/security/control-surface.md`** names the tests per CS item (OR-150). CS-3 and CS-6 have
   none: the dashboard is public by choice, and rate limits are not built (OR-13).
2. **Sessions have no idle timeout and no lifetime set by the orchestrator**: the signed cookie lives
   as long as the framework's default, and it is not marked `Secure` because TLS ends at Traefik. The
   owner wants a session that stays open while the user acts, with a warning and a refresh before an
   admin-set timeout (OR-139).
3. **Open hardening items**: step-up passkey and revocable sessions (OR-7), user verification on
   passkeys (OR-10), rate limits on public paths (OR-13), security headers (OR-14), `/readyz` telling
   error text and version (OR-15), open OAuth client registration (OR-17), the setup wizard open while
   no admin exists (OR-59).
4. **Size**: `mcp/tools.py` (1,983 lines), `web/routers/dashboard.py` (1,656), `web/routers/views.py`
   (956), `cli.py` (1,216) and `cli_setup.py` (1,596).
5. **The API is not described for a frontend**: the dashboard uses an internal API without a
   published, typed description; the TypeScript UI (OR-127) needs one (OR-122).

## Open questions for the redesign

1. **Roles and grants** (OR-139): every rule above assumes one admin role. Which surfaces does a
   maintainer or a customer reach, and how is "an assistant acts with its user's rights or fewer"
   enforced in the scopes?
2. **Sessions** (OR-139): where the admin-set timeout lives, how the refresh works, and whether a
   dangerous action asks for the passkey again (OR-7).
3. **Second factor and mail token** (OR-139): passkeys first, one-time codes as a backup; how account
   recovery works without an outside identity provider.
4. **The API for the TypeScript UI** (OR-127): one versioned, typed API for the dashboard, the CLI and
   MCP, or the internal views API as it is?
