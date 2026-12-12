# Security exceptions

One register for every accepted finding. Each scanner has its own ignore file; they all point
here, so the reason lives in one place. Review on the end date, or when the dependency changes.

| ID | Finding | Tool entries | Why it does not apply | Owner | Until |
|---|---|---|---|---|---|
| E-000 | Secret-like examples inside vendored rules (`.opengrep/rules/open/`) | `.gitleaks.toml` (path) | Rule files describe secret formats; they are not credentials | maintainer | — |
| E-001 | *(example)* `@grpc/grpc-js` CVE-2026-101916 / GHSA-m9gg-hp2v-232j | `.trivyignore.yaml`, `osv-scanner.toml` | Pulled in by firebase/firestore; the site never imports Firestore and grpc is absent from the bundle | <name> | 2027-02-01 |
| E-002 | *(example)* Firebase web API key in `lib/firebase_options.dart` | `.gitleaks.toml` (path + rule), `.semgrepignore` | Public client config by design; access is controlled by Firebase rules | <name> | — |
| E-003 | Open quality rules that misfire here: `string-concat-in-list` (long strings split over lines in call arguments), `is-function-without-parentheses` (fields and properties named `is_*`), `return-not-in-function` and `return-in-init` (lambdas), `arbitrary-sleep` (short waits in tests, the vault's retry backoff), `useless-inner-function` (called or decorator-registered), `no-strings-as-booleans`, `identical-is-comparison`, `tempfile-without-flush`, `pass-body-fn` | `project.config` (`OPENGREP_EXCLUDE_RULES`) | Quality rules, not security rules; each hit was reviewed in OR-101 and none is a defect | maintainer | 2027-06-30 |
| E-004 | `dangerous-asyncio-create-exec-audit` in `src/orchestrator/health/transports/local.py` | inline `nosemgrep` | The argv is a probe command an admin configured; it runs without a shell and no request input reaches it | maintainer | 2027-06-30 |
| E-005 | `dangerous-subprocess-use-audit` in `tests/test_deploy_webhook.py`, `tests/test_dumps.py`, `tools/mypy_baseline.py` | inline `nosemgrep` | Fixed commands: the repository's own workflow step, a dump command against a fake tool, mypy | maintainer | 2027-06-30 |
| E-006 | `avoid-sqlalchemy-text` in `tests/test_backup_wake_config.py`, `tests/test_probe_enabled.py`; `tainted-url-host` in `tests/test_proxy_entrypoints_api.py` | inline `nosemgrep` | Tests only: table names and form values come from the test itself | maintainer | 2027-06-30 |
| E-007 | `compose-docker-socket-mount` in `docker-compose.updater.yml` | inline `nosemgrep` | The opt-in updater drives the host's Docker by design (`docs/system.md`): no network, no ports, read-only filesystem, acts only on the orchestrator container | maintainer | 2027-06-30 |
| E-008 | `avoid-apt-get-upgrade` and `prefer-json-notation` in `Dockerfile` | inline `nosemgrep` | The upgrade takes the Debian security fixes the image scan requires; the health check needs a shell for `\|\| exit 1` | maintainer | 2027-06-30 |

Rules:

- Match by **path + rule** or by **advisory id**, never by commit fingerprint: those break when history
  or the clone changes.
- No exception without an end date, except public-by-design values (E-002 type).
- An exception is a guardrail change: a human adds it in a reviewed PR.
