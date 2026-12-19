# Control surface security — Homelab Orchestrator

Requirements for every interface that can change state (REST, WebSocket, LAN discovery, desktop
bridge). From constitution principle "Secure control surface". Each requirement gets a test; specs
that touch the control surface link the IDs here in their **Security & Data** section.

| ID | Requirement | Test |
|---|---|---|
| CS-1 | Every state-changing endpoint and every WebSocket requires an authenticated session | `test_route_auth_sweep.py::test_no_state_changing_endpoint_answers_without_a_session` (every route; the public ones listed with their own guard), `test_auth.py::test_protected_endpoints_401_without_a_session`. The app has no WebSocket endpoint |
| CS-2 | New clients are paired explicitly (one-time code on the host, revocable list of paired clients) | `test_admin_recovery.py::test_nobody_registers_the_first_admin_without_the_setup_link`, `test_auth.py::test_invite_allows_a_second_admin_once_then_is_consumed`, `test_mcp.py::test_pkce_is_required`, `::test_revoking_stops_the_token_at_once` |
| CS-3 | The service binds to localhost by default; LAN exposure is an explicit setting, shown in the UI | None: the dashboard is public behind Traefik by the owner's choice (`docs/product/vision.md`) |
| CS-4 | Browser requests: `Origin` and `Host` are checked against an allow-list (no CSRF, no DNS rebinding); WebSocket upgrades too | `test_security_hardening.py::test_a_post_from_another_site_is_refused`, `::test_hosts_are_compared_without_default_ports`. No `Host` allow-list (OR-150) |
| CS-5 | Input is validated at the boundary (types, ranges, sizes); unknown fields are rejected | Per endpoint, in the proof tables of `specs/001-domain-model` to `specs/006-control-surfaces` |
| CS-6 | Rate limits on login / pairing | None: not built (OR-13) |
| CS-7 | No secrets in logs; tokens stored hashed | `test_mcp.py::test_tokens_are_stored_hashed`, `test_vault.py::test_connections_yaml_holds_no_plain_secret`, `test_connections_api.py::test_the_audit_names_the_fields_and_holds_no_values` |

Threats this covers (from the review of the previous version): unauthenticated control of fixtures
from the LAN, cross-site requests from a web page to a local server, WebSocket hijacking.
