# Feature Specification: Health as built (checks, guest gate, verdicts, guest readings, addresses)

**Feature Branch**: `claude/tender-cori-zzcny2`

**Created**: 2026-12-16

**Status**: Draft  
**Issue**: OR-133  
**Work type**: chore (an as-built specification of existing behaviour; epic OR-115)  
**AI level for this work**: ai-assist (drafted by an agent from the code, the docs and the tests; the owner reviews)

**Input**: "As-built spec of health: each check kind with its inputs, transport and pass rule; the
verdict rules as a decision table; the guest gate, the scanner, guest readings and IP discovery;
every requirement with its proof or a gap."

This spec describes what the prototype does on 2026-12-16 (`dev` at 5fbf9fb), not a target
design. Alerts built on these verdicts (rules, debounce, channels) are in the control-surfaces spec
(OR-136); route checks of proxy hosts are in the proxy spec (OR-135).

## Overview

A health cycle runs every `HEALTH_SCAN_INTERVAL_S` (default 600 s). It starts with the
orchestrator's own network, then judges every enabled service in three stages, each of which can
stop the rest:

1. **Guest gate**: is the root's node online and its guest running?
2. **Dependencies**: is every `depends_on` service HEALTHY?
3. **Checks**: the required, enabled checks, aggregated into one verdict.

| Verdict | Meaning | Backup gate |
|---|---|---|
| HEALTHY | Node online, guest running, every required check passes | runs |
| FAILED | A definite negative: a unit failed, a container exited or is unhealthy, HTTP 5xx, an integrity check fails, an invalid certificate | refused; a restore candidate |
| DOWN | Not running or not reachable: node offline, guest stopped, or no required check got an answer while the orchestrator's own network is up | refused; not a restore candidate |
| UNKNOWN | Cannot be told: own network down, no required check, a check that could not run, a dependency not healthy | refused; alert only |

### Check kinds

| Kind | What it checks | Through | Passes when |
|---|---|---|---|
| `http` | An endpoint, with optional Host header and SNI | the orchestrator | a 2xx/3xx answer (or the configured status) and the body assertion holds; 5xx fails |
| `tcp` | A socket connect | the orchestrator | the port accepts |
| `ping` | ICMP echo; blank host means the service's address | a transport | a reply |
| `systemd` | `systemctl is-active` of a unit | a transport (SSH, host runner, local) | active |
| `mqtt` | A message on a topic within a window | the MQTT broker | a message arrives |
| `docker_project` | Every container of a compose project | a transport | all running and none unhealthy |
| `portainer` | A Portainer stack or container (`container:<name>`) | a Portainer connection | running, none unhealthy |
| `db_redis` | `BGSAVE` and `redis-check-rdb` on the dump | a transport | both pass |
| `db_mongo` | `mongodump` and a validate | a transport | both pass |
| `db_sqlite` | `PRAGMA integrity_check` on a copy | a transport | `ok` |
| `db_mariadb` | `mariadb-check` and a single-transaction dump | a transport | both pass |
| `custom_script` | A script the operator provides | a transport | exit 0 |
| `command` | An argument list (never a shell string) | a transport | exit 0 |
| `ansible_playbook` | A playbook on the allowlist | the host runner | the playbook succeeds |
| `ansible_ping` | An inventory host answers | the host runner | reachable |

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Know whether each service works (Priority: P1)

Every cycle gives each enabled service one verdict that says what is wrong and why, distinguishing
"broken" (FAILED) from "not running" (DOWN) and "cannot tell" (UNKNOWN).

**Why this priority**: alerts, backups, wakes and recovery all act on the verdict.

**Independent Test**: run the engine against dry-run checks with each outcome and read the verdict.

**Acceptance Scenarios**:

1. **Given** all required checks pass, **When** a cycle runs, **Then** the verdict is HEALTHY.
2. **Given** a stopped guest, **When** a cycle runs, **Then** the verdict is DOWN and no check runs.
3. **Given** the orchestrator's LAN router is down, **When** checks cannot connect, **Then** the
   verdict is UNKNOWN with the network as the cause.

---

### User Story 2 - One gateway problem is one problem (Priority: P1)

Services behind a gateway or a dependency are not judged when the dependency is not healthy; they
read UNKNOWN under it, and the dependency is probed once per cycle.

**Why this priority**: without it, one outage looks like every service breaking.

**Independent Test**: fail a gateway service and see the dependants UNKNOWN, unprobed, and the
gateway probed once.

**Acceptance Scenarios**:

1. **Given** a FAILED gateway, **When** a cycle runs, **Then** every dependant is UNKNOWN and its
   checks do not run.

---

### User Story 3 - See inside guests (Priority: P2)

The QEMU guest agent (or the container itself) gives addresses, filesystems, sign-ins and the OS of
each running guest, read with a locked-down list of read-only commands.

**Why this priority**: disks, sign-ins and addresses come from here (OR-2).

**Independent Test**: read a dry-run guest and see its readings stored, and a refused command
never sent.

**Acceptance Scenarios**:

1. **Given** an answering agent, **When** a guest is read, **Then** addresses, sign-ins, disks and
   OS are stored per guest.
2. **Given** a command outside the allowlist, **When** it is asked for, **Then** it is refused before
   anything is sent.

---

### User Story 4 - Know each service's address (Priority: P2)

Each service with a guest gets an address from the guest agent, then ARP, then DHCP leases by MAC;
a manual address always wins.

**Why this priority**: checks, the proxy form and the map use the address.

**Independent Test**: discover addresses for dry-run guests through each source in turn.

**Acceptance Scenarios**:

1. **Given** a manual address, **When** discovery runs, **Then** the manual address stays.

### Edge Cases

- The configured Proxmox host does not answer: the next node's API is asked; with no API at all, a
  node whose address does not answer is offline and its guests DOWN; with no address either, the
  node is UNKNOWN.
- A check that crashes: UNKNOWN for that service, and the rest of the cycle goes on.
- Every check disabled: the "no required check" rule applies (UNKNOWN).
- A disabled service that something depends on: still probed as a dependency, and recorded.
- A dependency cycle in the database: no endless recursion.
- A guest agent that keeps not answering: read less often.

## Requirements *(mandatory)*

### Functional Requirements

**Verdicts**

- **FR-001**: The verdict MUST be HEALTHY only when every required, enabled check passes; any
  required FAILED MUST make it FAILED, FAILED MUST win over UNKNOWN, and an indeterminate required
  check MUST make it UNKNOWN.
- **FR-002**: A service with no required check (none, or all disabled) MUST be UNKNOWN, never
  HEALTHY.
- **FR-003**: A failing check that is not required MUST be recorded and MUST NOT change the verdict.
- **FR-004**: A check that cannot run (missing transport config, a crash, an unreachable transport)
  MUST be UNKNOWN, not FAILED.
- **FR-005**: A disabled check MUST be recorded as skipped and MUST NOT count anywhere (verdict,
  backup gate, history, badge); a Test on demand MUST still run it.

**Own network and detection**

- **FR-006**: Each cycle MUST first check the LAN router, the internet and the proxy by TCP connect;
  a host that refuses still counts as answering.
- **FR-007**: With the own network up, a required check that gets no answer MUST make the service
  DOWN, or FAILED when its guest runs or another required check answers; with the own network down,
  it MUST be UNKNOWN with the network as the cause.
- **FR-008**: A check marked `needs_internet` MUST be skipped and not counted while the internet is
  down.
- **FR-009**: Checks through a proxy that does not answer MUST be DOWN under the proxy.

**Guest gate**

- **FR-010**: For a service with a guest, an offline node or a stopped guest MUST make the verdict
  DOWN with the reason, and no check MUST run; the gate MUST be recorded as the first result.
- **FR-011**: When the configured Proxmox host does not answer, the gate MUST ask another node; with
  no API, a node whose address does not answer MUST be offline; with neither, the gate MUST step
  aside and the reason MUST say the guest state is unknown.
- **FR-012**: The guest state MUST be read once per cycle and shared by every service in it.
- **FR-013**: A service without a guest MUST NOT be gated.

**Dependencies**

- **FR-014**: A dependency that is not HEALTHY MUST make the dependant UNKNOWN with the dependency as
  the cause, and the dependant's checks MUST NOT run.
- **FR-015**: A dependency MUST be probed once per cycle, and all its dependants MUST agree with its
  verdict; a missing dependency or a cycle MUST NOT crash the scan.

**Check kinds**

- **FR-016**: Every check kind MUST have an implementation, and its config MUST be validated per
  kind.
- **FR-017**: `http` MUST treat 5xx as FAILED, a refused connection as not answering, a body
  assertion failure as FAILED, and MUST send the configured Host header and SNI.
- **FR-018**: `docker_project` MUST be FAILED for an exited or unhealthy container and UNKNOWN when
  the query fails.
- **FR-019**: `ansible_playbook` MUST be UNKNOWN when the host is unreachable or the playbook is
  missing and FAILED when a task fails; playbooks MUST be on the host runner's allowlist and inside
  its playbook directory.
- **FR-020**: `command` and `ping` MUST take argument lists, never a shell string, and `ping` MUST
  refuse option injection.
- **FR-021**: The database kinds (`db_redis`, `db_mongo`, `db_sqlite`, `db_mariadb`), `mqtt`,
  `custom_script` and `ansible_ping` MUST pass and fail by the rules in the check-kind table.
- **FR-022**: Transports MUST default to local without a block, read an SSH block, and through the
  host runner MUST be refused for hosts outside its scope and for ad-hoc commands unless enabled.

**Scanner and history**

- **FR-023**: The scanner MUST run every interval when enabled, scan every enabled service, write
  one history sample per service judged (including a disabled dependency), and prune samples past
  the retention.
- **FR-024**: Each scan MUST persist the latest verdict and check results per service, overwriting
  the previous one.
- **FR-025**: The health history of a service MUST be served oldest first, and MUST answer 404 for
  an unknown service.

**Guest readings and disks**

- **FR-026**: Guest agent reads MUST use only read-only commands from an allowlist, refused before
  sending, in dry run too; the lock-down steps MUST block every dangerous command.
- **FR-027**: A reading MUST give addresses, sign-ins, disks and the OS, keep the other parts when
  one command fails, read a container without an agent, read a non-answering guest less often, and
  read the OS once a day.
- **FR-028**: An agent that stops answering MUST be announced, and its recovery too; sign-ins,
  sign-outs and address changes MUST be events between two readings.
- **FR-029**: Disk use MUST exclude read-only images and network filesystems (listed apart), warn
  then error as a disk fills, need room before it counts as fine again, and leave alone a guest
  that is off or cannot be measured.

**Addresses**

- **FR-030**: Discovery MUST take the guest agent's address first, then ARP, then DHCP leases by
  MAC, skip stopped guests and services without a guest, record its source, and keep the last
  address with the reason when nothing is found.
- **FR-031**: A manual address MUST win and never be overwritten; a change of the effective address
  MUST be audited once.

### Key Entities *(include if feature involves data)*

- **Verdict** (`service_state`): latest verdict, time, check results, discovered address and its
  source.
- **History sample** (`health_scan_sample`): per service per cycle, kept for the retention.
- **Guest reading** (`guest_facts`): per source and guest key.
- **Node state** (`node_state`): power state and holds.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A gateway behind N services is probed once per cycle.
- **SC-002**: Reading the guest state costs a fixed number of Proxmox calls per cycle, not one per
  service.
- **SC-003**: A crashing check does not stop the cycle.

## Assumptions

- A cycle every 10 minutes is frequent enough; a verdict can be one cycle old.
- One default Proxmox cluster is used by the gate (OR-90).

## Proof *(mandatory, dev-standard preset)*

Test names are `tests/<file>::<test>`. **GAP** marks a requirement with no automated test found;
the proof is then a code review of the named module, and the gap goes to the review (OR-116).

| ID | How it is proven | Kind (test / manual / review) |
|----|------------------|-------------------------------|
| FR-001 | `test_health_engine.py::test_all_required_healthy_is_healthy`, `::test_any_required_failed_is_failed`, `::test_failed_beats_unknown`, `::test_unknown_when_any_required_is_indeterminate` | test |
| FR-002 | `test_health_engine.py::test_no_required_probes_is_unknown_not_healthy`, `::test_empty_probe_list_is_unknown`, `test_probe_enabled.py::test_all_probes_disabled_falls_back_to_the_no_required_probe_rule` | test |
| FR-003 | `test_health_engine.py::test_non_required_failure_does_not_block` | test |
| FR-004 | `test_health_engine.py::test_missing_transport_config_is_unknown`, `::test_probe_crash_is_unknown_not_failed`, `::test_unreachable_transport_is_unknown_not_failed`, `test_detection.py::test_a_check_that_could_not_run_stays_unknown` | test |
| FR-005 | `test_probe_enabled.py::test_a_disabled_required_probe_is_skipped_and_does_not_count`, `::test_a_disabled_probe_does_not_reach_the_health_history`, `::test_probe_test_still_runs_a_disabled_probe_on_demand` | test |
| FR-006 | `test_detection.py::test_a_host_that_refuses_is_there_and_one_that_never_answers_is_not`, `::test_the_lan_router_decides_whether_our_own_network_is_up` | test |
| FR-007 | `test_detection.py::test_unreachable_with_our_network_up_is_down_and_an_outage`, `::test_unreachable_while_its_guest_runs_or_another_check_answers_is_failed`, `::test_with_our_own_network_down_nothing_can_be_concluded` | test |
| FR-008 | `test_detection.py::test_checks_that_need_the_internet_are_skipped_without_it` | test |
| FR-009 | `test_detection.py::test_checks_through_a_dead_proxy_are_down_under_the_proxy` | test |
| FR-010 | `test_guest_gate.py::test_stopped_guest_is_down_and_no_probe_runs`, `::test_offline_node_is_down_with_node_reason`, `::test_cli_scan_prints_guest_gate_first` | test |
| FR-011 | `test_detection.py::test_proxmox_falls_over_to_another_node`, `::test_with_no_proxmox_api_a_node_that_does_not_answer_is_offline`, `::test_with_no_cluster_view_and_no_address_a_node_is_unknown`, `test_guest_gate.py::test_unreachable_proxmox_runs_probes_and_says_unknown` | test |
| FR-012 | `test_guest_gate.py::test_scanner_reads_guest_state_once_per_cycle` | test |
| FR-013 | `test_guest_gate.py::test_service_without_guest_is_unaffected` | test |
| FR-014 | `test_health_engine.py::test_downstream_is_unknown_when_the_gateway_is_failed`, `::test_downstream_probes_do_not_run_when_blocked`, `::test_unknown_gateway_also_blocks`, `test_guest_gate.py::test_dependency_down_makes_dependant_unknown` | test |
| FR-015 | `test_health_engine.py::test_dependency_is_scanned_once_per_run`, `::test_missing_dependency_is_unknown_not_a_crash`, `::test_dependency_cycle_in_the_db_does_not_recurse_forever`, `test_health_scanner.py::test_shared_gateway_is_probed_once_per_cycle_and_verdicts_agree` | test |
| FR-016 | `test_health_engine.py::test_every_probe_kind_has_an_implementation`, `test_registry_api.py::test_probe_create_validation` | test |
| FR-017 | `test_health_engine.py::test_http_5xx_is_failed_but_refused_connection_is_unknown`, `::test_http_body_assertion_failure_is_failed`, `::test_http_sends_host_header_and_sni`, `::test_http_sni_can_differ_from_host_header` | test |
| FR-018 | `test_health_engine.py::test_docker_project_all_running_is_healthy`, `::test_docker_project_unhealthy_container_is_failed`, `::test_docker_project_exited_container_is_failed`, `::test_docker_query_failure_is_unknown` | test |
| FR-019 | `test_health_engine.py::test_ansible_unreachable_exit_4_is_unknown`, `::test_ansible_task_failure_exit_2_is_failed`, `::test_ansible_missing_playbook_is_unknown_with_mount_hint`, `test_host_agent_transport.py::test_runner_refuses_a_playbook_not_on_the_allowlist`, `::test_playbook_cannot_escape_the_playbook_dir` | test |
| FR-020 | `test_health_engine.py::test_command_probe_rejects_a_shell_string`, `test_service_ip_discovery.py::test_ping_refuses_option_injection` | test |
| FR-021 | `test_check_kinds.py::test_a_database_check_passes_on_a_clean_dump`, `::test_a_database_check_fails_when_the_dump_does_not_validate`, `::test_a_database_check_on_an_unreachable_host_is_unknown` (each for the four database kinds), `::test_custom_script_runs_the_executable_with_its_args`, `::test_custom_script_fails_on_a_nonzero_exit`, `::test_ansible_ping_passes_when_the_host_answers`, `::test_ansible_ping_fails_when_the_host_answers_badly`, `::test_mqtt_passes_when_a_heartbeat_arrives`, `::test_mqtt_fails_when_the_topic_stays_silent`, `::test_mqtt_with_an_unreachable_broker_is_unknown` (OR-147) | test |
| FR-022 | `test_health_engine.py::test_transport_spec_defaults_to_local_without_a_block`, `::test_transport_spec_reads_ssh_block`, `test_host_agent_transport.py::test_runner_refuses_a_host_outside_its_scope`, `::test_ad_hoc_commands_are_off_by_default` | test |
| FR-023 | `test_health_scanner.py::test_scanner_is_noop_when_disabled`, `::test_poll_once_writes_a_sample_per_enabled_service`, `::test_poll_once_includes_a_disabled_service_that_is_a_live_dependency`, `::test_prune_removes_samples_older_than_retention` | test |
| FR-024 | `test_health_engine.py::test_scan_persists_verdict_to_service_state`, `::test_rescan_overwrites_previous_verdict` | test |
| FR-025 | `test_health_scanner.py::test_health_history_endpoint_returns_oldest_first`, `::test_health_history_endpoint_unknown_service_is_404` | test |
| FR-026 | `test_guest_agent.py::test_only_read_commands_are_allowed`, `::test_the_live_adapter_refuses_before_sending`, `::test_the_dry_run_adapter_keeps_the_same_list`, `::test_the_lock_down_steps_block_every_dangerous_command` | test |
| FR-027 | `test_guest_agent.py::test_an_answering_vm_gives_addresses_sign_ins_disks_and_more`, `::test_one_failing_command_does_not_lose_the_others`, `::test_a_container_needs_no_agent`, `::test_a_guest_that_keeps_not_answering_is_read_less_often`, `::test_the_os_is_read_once_a_day` | test |
| FR-028 | `test_guest_agent.py::test_an_agent_that_stops_answering_is_announced_and_recovers`, `::test_sign_ins_and_sign_outs_are_moments_between_two_readings`, `::test_an_address_change_is_a_moment` | test |
| FR-029 | `test_guest_agent.py::test_read_only_images_and_network_filesystems_are_not_disk_space`, `test_disks.py::test_thresholds_and_room_before_it_counts_as_fine_again`, `::test_a_filling_disk_is_a_warning_then_an_error_then_recovers`, `::test_a_guest_that_cannot_be_measured_or_is_off_is_left_alone` | test |
| FR-030 | `test_service_ip_discovery.py::test_guest_agent_answer_wins_and_is_recorded`, `::test_arp_answers_when_the_agent_cannot_then_dhcp`, `::test_stopped_guest_is_not_asked`, `::test_service_without_guest_is_skipped`, `::test_nothing_found_keeps_the_last_ip_and_says_why` | test |
| FR-031 | `test_service_ip_discovery.py::test_manual_ip_wins_and_is_never_overwritten`, `::test_effective_ip_change_is_audited_once` | test |
| SC-001 | `test_health_scanner.py::test_shared_gateway_is_probed_once_per_cycle_and_verdicts_agree` | test |
| SC-002 | `test_guest_gate.py::test_scanner_reads_guest_state_once_per_cycle` | test |
| SC-003 | `test_health_scanner.py::test_crashing_probe_does_not_stop_the_rest_of_the_cycle` | test |

## Security & Data *(mandatory, dev-standard preset)*

- **User input**: check configs (host, port, path, command, playbook, topic) from the registry,
  validated per kind; answers from checked systems and guest agents, treated as data.
- **Dangerous operations**: commands on guests and hosts through SSH or the host runner, as argument
  lists only; the host runner enforces a playbook allowlist, a host scope, a timeout ceiling and has
  ad-hoc commands off by default; guest agent commands are an allowlist of read-only ones; `ping`
  refuses option injection.
- **Secrets and personal data**: SSH keys stay with the host runner, not the container. Guest
  readings hold user names and sign-in times of people on the guests: personal data (retention
  question in OR-140). Database checks run inside the guest with its own credentials.
- **New dependencies**: none (an as-built spec).

## Findings for the review (OR-147)

1. **Untested check kinds** (FR-021): covered by `tests/test_check_kinds.py`. The MQTT check reads
   a `host` and `port` of its own from its config, but the config schema forbids both, so such a
   check is always a config error and every MQTT check uses the broker from the MQTT connection.
   Either the schema allows them or the probe stops reading them.
2. **Known bugs in this area**: the guest agent picks the wrong address on multi-homed VMs and
   counts EFI partitions (OR-91); sign-ins miss VS Code sessions and other users (OR-94).
3. **Synchronous database work on the event loop** stalled checks for about 10 s per cycle
   (OR-106, fixed); the database access pattern stays a risk for every timed check.
4. **The gate uses the default Proxmox cluster only** (OR-90).

## Open questions for the redesign

1. **Security signals.** Sign-ins, sessions and addresses already come from guest readings. Do they
   feed the security monitoring of OR-140 as they are, or through a separate event model?
2. **Certificates, updates and CVEs** (OR-140) are not checks today. Are they new check kinds per
   service, or checks per source?
3. **The UNKNOWN state.** It hides outages unless announced; is the split between DOWN and UNKNOWN in
   the detection table the one to keep?
4. **Per-service automation** (OR-119): recovery acts on these verdicts. Which verdicts may trigger
   automatic actions per service?
