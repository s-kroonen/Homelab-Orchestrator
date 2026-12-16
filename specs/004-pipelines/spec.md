# Feature Specification: Pipelines as built (wake, backup, cleanup, dumps, deploys, recovery, restore)

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-134  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of the pipelines: each with its trigger, steps, guards, end states and
what it puts back; the queue's order and limits; every requirement with its proof or a gap."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Behaviour decided or fixed but not yet on `dev` is marked **(changing: OR-nnn)**.

## Overview

Every pipeline records a **run** (kind, status, steps, audit) and acts through adapters with
dry-run twins.

| Pipeline | Triggers | Main steps | End states |
|---|---|---|---|
| Wake | dashboard, CLI, API, MCP, the maintenance page, wake on hit, a backup | power the node on (if off), start the guest, start needed containers, wait until HEALTHY, hold the node | succeeded, failed (named step), refused |
| Backup | a policy's schedule, by hand (queued), MCP | plan, wake prerequisites and the target, free-space check, gate (health), dump (`vzdump` to PBS), verify, retention, put things back | succeeded, failed, skipped |
| Cleanup | a policy's schedule, before or after a backup policy, by hand | storage up and held, space before, prune, garbage collection (followed), space after, record sync, hand over or put back | succeeded, failed, cancelled |
| Dump | its schedule, by hand, before a deploy | node up, container running, dump command in the container, compress, verify, keep newest | succeeded, failed, refused |
| Deploy | webhook, deploy command, dashboard, CLI, MCP | pre-guards (health, backup, dump, images kept), redeploy in Portainer, wait healthy, on-failure action | succeeded, failed, blocked |
| Recovery | a FAILED verdict on a service with a policy | ladder: restart, restart parent, restart guest, propose restore | attempted, exhausted |
| Restore | an approved proposal | restore the guest from a verified backup | succeeded, failed |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Wake a service on demand (Priority: P1)

A request, a button or a backup wakes a service: its node powers on, the guest starts, and the
wake waits until the service is HEALTHY, holding the node while it is needed.

**Why this priority**: nodes are off most of the time; every other pipeline wakes first.

**Independent Test**: wake a dry-run service on a node that is off and follow the steps.

**Acceptance Scenarios**:

1. **Given** a node that is off, **When** a service on it is woken, **Then** the node powers on, the
   guest starts and the wake waits for HEALTHY.
2. **Given** a node that never comes online, **When** the timeout passes, **Then** the wake fails
   naming the step, and the hold is released.

---

### User Story 2 - Back up without overwriting good with bad (Priority: P1)

A policy backs up its services on schedule: it wakes what is needed, refuses a service that is not
HEALTHY, dumps and verifies, prunes only after success, and puts every node back as it was.

**Why this priority**: backups are the reason nodes are woken at night.

**Independent Test**: run a dry-run policy with a HEALTHY, a FAILED and an UNKNOWN service and read
the runs, records and power actions.

**Acceptance Scenarios**:

1. **Given** a HEALTHY service, **When** its policy runs, **Then** it is dumped, verified and
   recorded, and retention runs after.
2. **Given** a FAILED service, **When** its policy runs, **Then** nothing is dumped, the last good
   backup stays, and the node is put back.

---

### User Story 3 - Keep the datastore usable (Priority: P2)

Cleanup policies prune and garbage-collect the PBS datastore while the orchestrator holds its
storage up, in the same queue as backups.

**Why this priority**: PBS's own jobs fire while the datastore is off (OR-96).

**Independent Test**: run a cleanup policy against a dry-run PBS and follow prune and GC.

**Acceptance Scenarios**:

1. **Given** a cleanup policy, **When** it runs, **Then** it prunes by the backup policies' keep
   rules, runs GC within its rules, and puts the storage back.

---

### User Story 4 - Deploy with guards (Priority: P2)

A push or a button redeploys a stack only when its guards pass, and the run says what was done
and why.

**Why this priority**: deploys change live services (OR-3).

**Independent Test**: deploy a dry-run stack with passing and failing guards.

**Acceptance Scenarios**:

1. **Given** an unhealthy service, **When** a guarded deploy starts, **Then** it is blocked and
   nothing changes.

---

### User Story 5 - Recover from a fault within limits (Priority: P3)

A service with a recovery policy is restarted, then its parent, then its guest, within a cap per
window; a restore is only ever proposed, and a person approves it.

**Why this priority**: automation is opt-in per service (OR-119).

**Independent Test**: fail a dry-run service with a policy and follow the ladder to exhaustion.

**Acceptance Scenarios**:

1. **Given** a ladder that is used up, **When** the service still fails, **Then** recovery stops and
   escalates.

### Edge Cases

- A wake already running for a service: a second one joins it.
- The process restarts during runs: open runs are closed as interrupted at start, and holds the
  previous process left are cleared.
- A verify still running at its deadline: not a failed backup; it is followed up to a ceiling.
- A datastore too full to back up: the backup is refused before the dump; a policy with cleanup
  "after" cleans first.
- A second backup of the same service while one runs or is queued: refused with a link to the run.
- A deploy done in Portainer directly: noticed and checked.

## Requirements *(mandatory)*

### Functional Requirements

**Runs, holds and interruptions**

- **FR-001**: Every pipeline MUST record a run with its steps in order and audit what it did; a
  pipeline MUST never raise past its run, recording the failure instead.
- **FR-002**: A node MUST be held while a pipeline needs it, and the hold MUST be released on
  success, failure, refusal and crash; a hold MUST carry an expiry.
- **FR-003**: At start, every run the previous process left open MUST be closed as interrupted and
  its holds cleared; a wake running longer than any wake can MUST be closed so a new one can run.
  **(changing: OR-110, a watchdog closes runs nothing runs any more, without a restart)**

**Wake**

- **FR-004**: A wake MUST power the node on when it is off (skipping that when it is on), start the
  guest, start the containers its required container checks name, and wait until HEALTHY, each step
  within its timeout.
- **FR-005**: A wake MUST be refused for an unknown or disabled service, and MUST be "unsupported"
  for a node with no power target that is not always on.
- **FR-006**: A failing guest start MUST be a wake error that names a possible quorum cause; a
  transient unreachable while polling MUST be tolerated.
- **FR-007**: A second wake of the same service MUST join the one in flight.
- **FR-008**: The same wake failure MUST be announced once, again only when the error differs, after
  a wake worked, or a day later.

**Backup**

- **FR-009**: The backup plan MUST wake, in order, the policy's prerequisites, the service's own
  `backup_requires` and the target, without duplicates, and MUST flag a node with no power target as
  a blocker.
- **FR-010**: The wake mode MUST decide which switches are honoured: `follow` (the wake-on-hit rails;
  an always-on node never blocks), `always` (wake anyway) and `never` (wake nothing; back up what is
  up).
- **FR-011**: The gate MUST run before the dump and refuse a service that is not HEALTHY: FAILED is
  flagged a restore candidate, UNKNOWN fails closed and says it is not corruption, DOWN is not a
  restore candidate. A bypass MUST be explicit and marked.
  **(changing: OR-111, a refusal on FAILED fails the run instead of skipping it)**
- **FR-012**: A backup MUST be refused for an unknown, disabled or `backup_excluded` service (with the
  exclusion reason) and for a sub-service on its own.
- **FR-013**: A dump MUST be recorded only after the snapshot is found in PBS; a failed dump MUST say
  what Proxmox logged; a failed verify MUST fail the run; an unreachable PBS MUST be indeterminate.
- **FR-014**: Dump and verify deadlines MUST be learned per guest from its recent durations, within a
  floor and a ceiling; a verify past its deadline MUST NOT fail the backup and MUST be followed up to
  its ceiling.
- **FR-015**: One backup per service at a time: a second MUST be refused with its run; a backup by
  hand MUST go through the queue and share the wake of the job ahead.
- **FR-016**: A full datastore MUST refuse the backup before the dump (the check can be switched off).
- **FR-017**: Retention MUST run only after a successful backup: it MUST pin the latest verified
  snapshot, prune by the keep rules, and never prune after a failure; a preview MUST change nothing.
- **FR-018**: After the backups, every node a backup powered on MUST be powered off again, failed or
  not, unless something else holds it, it was on before, or the policy has `restore_power_state` off;
  a batch MUST power a node off once, after its last service.
- **FR-019**: A blocked policy run MUST be retried up to `max_attempts`; a definite failure MUST NOT be
  retried; a skip MUST count as skipped.
- **FR-020**: A policy's schedule MUST be a valid cron; invalid ones MUST be reported, and due jobs
  MUST fire.

**Cleanup**

- **FR-021**: A cleanup MUST prune by each backup policy's keep rules, prune groups no policy keeps
  only when asked, and treat a group PBS does not have as nothing to prune.
- **FR-022**: Garbage collection MUST run at most once per interval, or only above a fullness
  threshold, and MUST be followed until done; a GC past the policy's wait MUST be stopped in PBS, and
  a failed GC MUST fail the run with PBS's reason.
- **FR-023**: Jobs needing the same storage MUST run one after another in one wake; a waiting job
  MUST be cancellable, and the storage MUST be put back after the last one.
- **FR-024**: A cleanup MUST drop backup records whose snapshot is gone.
- **FR-025**: Running a cleanup over MCP MUST need a person's approval.

**Dumps**

- **FR-026**: A dump MUST run inside the container with the container's own credentials, be
  compressed and verified (corruption and tiny files caught), and a dump cut off half way MUST NOT be
  kept.
- **FR-027**: A dump MUST be refused when the node is off, the container is stopped, or Portainer is
  read-only.
- **FR-028**: Only the newest dumps MUST be kept by count and age, never the newest good one and
  never a protected one; a dump file MUST only be served from the dump directory.

**Deploys**

- **FR-029**: A guarded deploy MUST run its pre-guards (health, backup age or a new backup, a dump,
  the previous images kept), redeploy in Portainer, and wait until healthy; any failing guard MUST
  block it and change nothing.
- **FR-030**: An override MUST skip the pre-guards and be audited; a deploy that never gets healthy
  MUST follow `on_failure`: leave it, stop the service, or propose a restore.
- **FR-031**: One deploy per service at a time, and none during a backup; a stack not from Git MUST
  NOT be redeployed.
- **FR-032**: A deploy done in Portainer directly MUST be noticed and checked; the orchestrator's own
  deploy and a stop and start MUST NOT count as one.
- **FR-033**: A webhook MUST start a guarded deploy only with a valid token (bearer, GitLab token or a
  GitHub signature over the exact body), only for its branch, never for a switched-off service
  (423); the key MUST be shown once and be per service; the run status MUST show steps and reasons
  and nothing else.

**Power actions**

- **FR-034**: Node wake, power off (force passed through exactly) and restart, and guest start and
  stop MUST be admin-only, answer 404 for unknown targets and 502 when the adapter fails; a guest stop
  MUST be refused while a backup of it runs.

**Recovery and restore**

- **FR-035**: Recovery MUST climb its ladder, count failed actions, stop when the cap per window is
  used, reset when healthy, skip a step that cannot be done, and leave alone what is not its to fix;
  a backup in progress MUST block it, and a global switch MUST turn it off.
- **FR-036**: `propose_restore` MUST create an approval with a linked alert, only with a verified
  backup, and a new proposal MUST supersede the open one.
- **FR-037**: An approved restore MUST restore over the guest and report its progress; a denied or
  expired one MUST do nothing.

### Key Entities *(include if feature involves data)*

- **Run** (`pipeline_run`): kind, service, status, steps, error, times.
- **Backup record** (`backup_record`): snapshot, verified, durations, kept after the service goes.
- **Dump record** (`dump_record`), **pending approval** (`pending_approval`), **recovery state**.
- **Node hold** (`node_state.hold_count` and reasons, with expiry).
- **Backup and cleanup policies** (in the registry, see OR-131).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: No backup overwrites a good one with an unverified or unhealthy one.
- **SC-002**: Every node a pipeline powered on is off again after it, unless held.
- **SC-003**: A process restart leaves no run open and no hold behind.

## Assumptions

- One PBS datastore per storage node; the queue works per storage.
- Wakes and backups use the default Proxmox cluster (OR-90).

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_backup_pipeline.py::test_steps_are_recorded_in_order`, `::test_backup_writes_audit_entries`, `test_wake_pipeline.py::test_wake_writes_audit_entries`, `::test_execute_never_raises_even_on_failure` | test |
| FR-002 | `test_wake_pipeline.py::test_hold_is_asserted_and_released_even_on_failure`, `test_backup_wake.py::test_hold_is_released_even_when_the_gate_refuses`, `::test_hold_is_released_when_the_pipeline_crashes_unexpectedly`, `test_backup_or95.py::test_a_hold_taken_now_carries_its_expiry` | test |
| FR-003 | `test_interrupted_runs.py::test_start_up_closes_every_run_the_previous_process_left_open`, `::test_a_wake_running_longer_than_any_wake_can_is_closed_and_a_new_one_runs`, `test_backup_or95.py::test_holds_left_by_the_previous_process_are_cleared_at_start_up` | test |
| FR-004 | `test_wake_pipeline.py::test_successful_wake_powers_on_starts_the_guest_and_waits_for_health`, `::test_wake_skips_power_on_when_node_already_online`, `::test_wake_times_out_waiting_for_health`, `test_controllers.py::test_waking_a_sub_service_starts_its_container_after_the_guest` | test |
| FR-005 | `test_wake_pipeline.py::test_wake_refuses_an_unknown_slug`, `::test_wake_refuses_a_disabled_service`, `::test_node_with_no_power_mgr_target_and_not_always_on_is_unsupported` | test |
| FR-006 | `test_wake_pipeline.py::test_guest_start_failure_is_a_wake_error_naming_quorum`, `::test_wake_tolerates_a_transient_unreachable_while_polling` | test |
| FR-007 | `test_backup_wake.py::test_joins_a_wake_already_in_flight_instead_of_double_firing`, `test_interrupted_runs.py::test_a_recent_running_wake_is_still_joined_not_closed` | test |
| FR-008 | `test_wake_failed_repeats.py::test_the_same_failure_again_is_held_back`, `::test_a_different_error_is_sent`, `::test_a_day_later_it_is_sent_again` | test |
| FR-009 | `test_backup_wake.py::test_plan_orders_policy_then_service_requires_then_target`, `::test_plan_deduplicates_keeping_first_position`, `::test_plan_flags_a_node_with_no_power_target_as_a_blocker` | test |
| FR-010 | `test_backup_retry_restore.py::test_follow_mode_never_blocks_on_an_always_on_node`, `::test_follow_mode_blocks_when_the_node_is_switched_off`, `::test_always_mode_ignores_the_switches`, `::test_never_mode_plans_no_wake_at_all` | test |
| FR-011 | `test_backup_pipeline.py::test_gate_refuses_a_failed_service`, `::test_gate_refuses_an_unknown_service_failing_closed`, `::test_failed_refusal_flags_a_restore_candidate`, `::test_gate_can_be_bypassed_explicitly_and_is_marked`, `::test_gate_runs_before_the_dump_not_after` | test |
| FR-012 | `test_backup_pipeline.py::test_unknown_service_is_rejected`, `::test_disabled_service_is_rejected`, `::test_backup_excluded_service_is_refused`, `test_service_tree.py::test_a_sub_service_cannot_be_backed_up_on_its_own` | test |
| FR-013 | `test_backup_pipeline.py::test_missing_snapshot_after_dump_is_an_error`, `::test_failed_verify_fails_the_run`, `::test_unreachable_pbs_is_marked_indeterminate`, `test_backup_or95.py::test_a_failed_dump_says_what_proxmox_logged` | test |
| FR-014 | `test_backup_or98.py::test_history_scales_the_deadline_down_and_up`, `::test_the_deadline_stays_between_the_floor_and_the_ceiling`, `::test_a_verify_past_its_deadline_is_not_a_failed_backup`, `::test_a_verify_is_followed_no_longer_than_its_ceiling` | test |
| FR-015 | `test_backup_or98.py::test_a_second_backup_of_the_same_service_is_refused_while_one_runs`, `::test_a_backup_by_hand_queues_and_its_pending_verify_keeps_the_storage_up`, `::test_a_queued_backup_waits_for_the_job_ahead_and_shares_its_wake` | test |
| FR-016 | `test_backup_or95.py::test_a_full_datastore_refuses_the_backup_before_the_dump`, `::test_the_free_space_check_can_be_turned_off` | test |
| FR-017 | `test_scheduler.py::test_pins_latest_verified_not_latest_overall_then_prunes`, `::test_failed_backup_never_prunes`, `::test_preview_changes_nothing_and_asks_pbs_for_a_dry_run` | test |
| FR-018 | `test_backup_retry_restore.py::test_a_node_the_backup_powered_on_is_powered_off_again`, `::test_a_node_that_was_already_on_is_left_on`, `::test_restore_can_be_turned_off_per_policy`, `::test_a_failed_backup_still_puts_the_node_back`, `::test_a_batch_powers_the_node_off_once_after_the_last_service`, `test_backup_or95.py::test_a_failed_dump_powers_the_node_it_woke_off_again` | test |
| FR-019 | `test_backup_retry_restore.py::test_a_blocked_policy_run_is_tried_max_attempts_times_then_gives_up`, `::test_a_definitive_failure_is_not_retried`, `test_backup_wake.py::test_the_scheduler_counts_a_skip_as_skipped_and_does_not_retry_it` | test |
| FR-020 | `test_scheduler.py::test_next_fire_time_and_invalid_cron`, `::test_sync_jobs_registers_valid_crons_and_reports_bad_ones`, `::test_a_due_job_actually_fires_through_apscheduler` | test |
| FR-021 | `test_cleanup.py::test_a_cleanup_prunes_by_policy_then_waits_for_the_gc`, `::test_groups_no_policy_keeps_are_pruned_only_when_asked`, `test_or108_prune_missing_group.py` | test |
| FR-022 | `test_cleanup.py::test_gc_is_not_run_again_within_its_interval`, `::test_gc_above_runs_only_when_fuller_than_the_threshold`, `::test_a_gc_past_the_policy_s_wait_is_stopped_in_pbs`, `::test_a_failed_gc_fails_the_run_with_pbs_s_reason_and_is_announced` | test |
| FR-023 | `test_cleanup.py::test_jobs_queued_behind_each_other_share_one_wake`, `::test_a_waiting_job_can_be_cancelled`, `::test_a_cleanup_on_its_own_wakes_and_puts_the_storage_back` | test |
| FR-024 | `test_cleanup.py::test_backup_records_whose_snapshot_is_gone_are_dropped` | test |
| FR-025 | `test_cleanup.py::test_run_cleanup_over_mcp_needs_a_person` | test |
| FR-026 | `test_dumps.py::test_the_command_uses_the_containers_own_credentials`, `::test_a_dump_is_compressed_verified_and_recorded`, `::test_verify_catches_corruption_and_tiny_files`, `::test_a_dump_cut_off_half_way_is_not_a_backup` | test |
| FR-027 | `test_dumps.py::test_nothing_is_dumped_from_a_node_that_is_off`, `::test_a_stopped_container_is_refused_clearly`, `::test_read_only_portainer_dumps_nothing` | test |
| FR-028 | `test_dumps.py::test_only_the_newest_few_are_kept_but_protected_ones_stay`, `::test_old_dumps_go_by_age_but_the_newest_good_one_never_does`, `::test_a_path_outside_the_dump_directory_is_never_served` | test |
| FR-029 | `test_deploy_pipeline.py::test_a_guarded_deploy_runs_every_step_in_order`, `::test_unhealthy_before_the_deploy_blocks_it_and_changes_nothing`, `::test_a_failed_backup_blocks_the_deploy`, `::test_a_failed_dump_blocks_the_deploy` | test |
| FR-030 | `test_deploy_pipeline.py::test_the_override_skips_the_pre_guards_and_is_audited`, `::test_a_deploy_that_never_gets_healthy_fails_and_leaves_it_by_default`, `::test_on_failure_stop_switches_the_service_off`, `::test_on_failure_restore_backup_only_proposes_it` | test |
| FR-031 | `test_deploy_pipeline.py::test_only_one_deploy_at_a_time_and_not_during_a_backup`, `::test_a_stack_that_is_not_from_git_cannot_be_redeployed` | test |
| FR-032 | `test_deploy_pipeline.py::test_a_deploy_done_in_portainer_is_noticed_and_checked`, `::test_our_own_deploy_is_not_mistaken_for_an_outside_one`, `::test_stopping_and_starting_a_stack_is_not_a_deploy` | test |
| FR-033 | `test_deploy_webhook.py::test_a_wrong_or_missing_token_is_refused_and_starts_nothing`, `::test_github_signature_is_verified_over_the_exact_body`, `::test_the_branch_filter_ignores_other_branches`, `::test_a_switched_off_service_answers_423`, `::test_the_secret_is_shown_once_and_never_again`, `::test_run_status_shows_steps_and_reasons_but_nothing_else` | test |
| FR-034 | `test_node_power_api.py::test_power_action_requires_admin`, `::test_power_off_passes_force_through_exactly`, `::test_adapter_error_maps_to_502`, `test_guest_power_api.py::test_guest_power_requires_admin`, `::test_stop_refused_while_backup_running` | test |
| FR-035 | `test_recovery.py::test_ladder_confirms_attempts_exhausts_and_resets`, `::test_a_failed_action_still_counts_and_is_reported`, `::test_it_leaves_alone_what_is_not_its_to_fix`, `::test_a_step_that_cannot_be_done_is_skipped_and_a_backup_blocks`, `::test_global_kill_switch` | test |
| FR-036 | `test_recovery.py::test_propose_restore_creates_an_approval_and_a_linked_alert`, `::test_propose_restore_without_a_verified_backup_fails_clearly`, `::test_a_new_proposal_supersedes_the_open_one` | test |
| FR-037 | `test_recovery.py::test_approving_restores_over_the_guest_and_reports_progress`, `::test_deny_and_expiry` | test |
| SC-001 | `test_scheduler.py::test_failed_backup_never_prunes`, `test_backup_pipeline.py::test_gate_refuses_a_failed_service`, `::test_gate_refuses_an_unknown_service_failing_closed` | test |
| SC-002 | `test_backup_retry_restore.py::test_a_node_the_backup_powered_on_is_powered_off_again`, `test_backup_or95.py::test_a_batch_whose_every_dump_fails_powers_the_storage_node_off` | test |
| SC-003 | `test_interrupted_runs.py::test_start_up_closes_every_run_the_previous_process_left_open`, `test_backup_or95.py::test_holds_left_by_the_previous_process_are_cleared_at_start_up` | test |

## Security & Data *(mandatory, dev-standard preset)*

- **User input**: policies and per-service blocks from the registry (validated, see OR-131); webhook
  requests from Git hosts (token or signature checked over the exact body, branch filtered); API, CLI
  and MCP requests (admin or a scoped assistant).
- **Dangerous operations**: powering nodes and guests on and off, deleting snapshots through prune,
  stopping a GC in PBS, redeploying stacks, restoring a guest over itself. Each is audited; restores
  are only proposed and need a person; cleanup over MCP needs a person; a guest stop is refused
  during its backup.
- **Secrets and personal data**: dump files hold application data, possibly personal data, kept in
  the dump directory and served only from there (OR-11 covers their encryption). Webhook keys are
  encrypted at rest and shown once.
- **New dependencies**: none (an as-built spec).

## Findings for the review (OR-116)

1. **Not on `dev` yet**: a backup refused on a FAILED service fails instead of skipping (OR-111, PR
   #105 open); the stuck-run watchdog (OR-110) is not built.
2. **The gate and the wake use the default Proxmox cluster** (OR-90).
3. **Very large modules**: `pipelines/backup.py` (1,446 lines) and `pipelines/wake.py` (987 lines).
4. **Roll back of a deploy** is a proposal to restore a backup, not a redeploy of the previous images
  (OR-47; OR-90 notes the SourceStack wireframe change).

## Open questions for the redesign

1. **Per-service automation** (OR-119): recovery is one block per service. Which pipeline actions may
   run without a person per service (restart, guest restart, deploy on push, restore), and per role
   (OR-139)?
2. **Customers and wakes**: a customer may be given only "wake". Is a wake by a customer the same
   pipeline with a permission check, or a narrower one?
3. **The queue**: backups, cleanups and dumps share wakes per storage. Do deploys and wakes join the
   same queue?
