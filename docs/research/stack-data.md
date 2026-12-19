# Stack research: data and configuration store

- **Concern**: C-? (data and configuration; drivers: one source of truth, backup and restore, several users, the Pi; the concern list of OR-120 is not written yet)
- **Issue**: OR-124
- **Date**: 2026-12-19
- **Question**: Where do the registry, the settings, the secrets and the runtime state live, which copy is the truth, and how is it versioned and backed up?
- **Time-box**: 1 day (2026-12-19 to 2026-12-20)
- **Status**: open
- **Sources**: this repository at `dev` 5fbf9fb, read 2026-12-19: `src/orchestrator/registry/loader.py` and `autosave.py` (docstrings), `src/orchestrator/db/session.py`, `src/orchestrator/db/models.py`, `src/orchestrator/config.py`, `src/orchestrator/vault.py`, `docs/system.md` (Backups, Restoring), `docs/connections.md`, `specs/001-domain-model/spec.md`, `specs/002-sources/spec.md`; PyPI through `scripts/verify-package`, 2026-12-19; <https://github.com/benbjohnson/litestream> (README, licence, tags), read 2026-12-19
- **Verified**: `scripts/verify-package pypi`, 2026-12-19 — sqlmodel 0.0.51 (MIT, released 2026-12-16; the lock file pins 0.0.48); sqlalchemy 2.1.10 (MIT, 2026-12-04; locked 2.1.6); alembic 1.20.1 (MIT, 2026-10-22; locked 1.20.1); ruamel.yaml 0.19.1 (MIT, 2026-01-02; locked 0.19.1); pydantic-settings 2.16.4 (MIT, 2026-12-03); aiosqlite 0.22.1 (MIT, 2025-12-23); psycopg 3.3.10 (LGPL-3.0-only, 2026-12-08). Litestream from its repository: last commit 2026-12-18, latest tag v0.5.21, Apache-2.0
- **Re-check by**: 2027-03-19

## Question

**Where this stands:** the evidence is gathered and the weights are proposed; they wait for the
owner, then the scores.

The domain-model spec (OR-131, question 6) and its review (OR-145) ask which copy of the registry
is the truth. The owner's principles (`docs/product/vision.md`) say the orchestrator is not the
source of truth for any *system*; the registry (which services exist, how they link, their checks
and policies) is the orchestrator's own data, so it needs a truth of its own. Several users and
assistants editing at once (OR-139), new entities (OR-117) and a backup that brings everything
back (OR-75) all depend on the answer.

## Previous version (remakes)

Where each kind of state lives on `dev`, read 2026-12-19:

| State | Where | Notes |
|---|---|---|
| Registry: nodes, services, checks, proxy hosts, policies | `config/services.yaml` **and** the SQLite database | The file is the saved truth; at start the database's registry tables are overwritten from it; dashboard edits go to the database; autosave writes the file back after a quiet period and keeps the previous ones in `STATE_DIR/registry-history`; Reset reloads the file (`loader.py`, `autosave.py`) |
| Settings | `.env`, read into `Settings` (175 fields in `config.py`) | Edited by hand on the host or by the setup wizard; OR-71 and OR-72 plan a settings store |
| Connections and their secrets | `config/connections.yaml`, secret fields encrypted (`enc:v1:…`), last five copies kept | Watched for edits outside the dashboard; exported for another site (`docs/connections.md`) |
| Other secrets | database (`DB_SECRETS`: webhook keys, the push key), encrypted | `vault.py` |
| Master key | a key file, a Docker secret, or `STATE_DIR/keys/master.key` | Kept outside the data it protects |
| Runtime state: verdicts, runs, backups, audit, approvals, sessions, samples | SQLite database, 33 tables, 38 migrations, WAL mode, `busy_timeout` 5000 | `db/session.py`, `db/models.py`, `alembic/versions/` |
| The orchestrator's own backup | `STATE_DIR/backups/*.tar.gz`: the database (online backup), `services.yaml`, a manifest | Not included: `.env`, `connections.yaml`, the master key (`docs/system.md`; OR-75) |

What worked: the file is readable and diffable, and a bad edit can be undone from the history.
What did not: two copies kept in step by a 935-line loader, a "changes" badge, a reset that drops
live edits, and a start-up fold (`stack_fold.py`) that rewrites the file; anything the dashboard can
edit must also have a YAML shape, or a round trip loses it (`schema.py` docstring); synchronous
database calls on the event loop stalled checks (OR-106).

## Options

**Registry truth**

| Option | What it is | Notes |
|---|---|---|
| R1. File saved, database live (today) | `services.yaml` is the truth; the database is overwritten from it at start | Two copies; the loader and autosave keep them in step |
| R2. Database is the truth | The registry lives in the database; `services.yaml` becomes an export (written on every change, kept in a history) and an import | One copy; the file stays readable and diffable as a record |
| R3. File in Git is the truth | Every edit writes the file (and commits it); the database is a cache rebuilt from it | Configuration as code; every user or assistant edit becomes a file write |

**Store engine**

| Option | What it is | Notes |
|---|---|---|
| E1. SQLite (today) | One file on the Pi | No server; WAL mode |
| E2. PostgreSQL | A database server | One more process to run and keep on the Pi or elsewhere; psycopg is LGPL-3.0 |

Either engine can be reached off the event loop (a thread pool, or an async driver such as
aiosqlite for SQLite) — the fix OR-106 points at.

**Settings**

| Option | What it is |
|---|---|
| S1. `.env` (today) | 175 fields read at start; edited on the host |
| S2. A settings store in the database, `.env` for bootstrap only | Edited on a Settings page, applied without a restart (OR-71, OR-72) |
| S3. One configuration file | A YAML file next to `services.yaml` |

**Connections**

| Option | What it is |
|---|---|
| C1. `connections.yaml` with encrypted secrets (today) | Hand-editable, watched, exported for another site |
| C2. Connections in the database, encrypted, with an export | One store with the registry; the export keeps sharing between sites |

**Backup** (any option): the orchestrator's own backup gets every piece needed to come back —
database, the exports, connections, settings — encrypted (OR-75); continuous replication of the
SQLite file is possible with Litestream (Apache-2.0), to a file or remote storage.

## Criteria and weights (agreed with the owner before scoring)

Proposed; **not agreed yet**.

| Key | Criterion | Proposed weight | Source |
|---|---|---|---|
| One | One source of truth: no copies to keep in step, no drift | 3 | OR-131 question 6 |
| Model | Fits the target domain model and per-user grants (typed entities, Guest, Stack, grants) | 3 | OR-117, OR-139 |
| Back | A backup and restore brings everything back, encrypted | 3 | OR-75, security first |
| Read | Configuration stays readable and diffable, with a history | 2 | what worked in the prototype |
| Pi | Runs on the Pi with no extra server | 2 | vision: constraints |
| Many | Safe with several users and assistants editing at once | 2 | OR-139 |
| Move | Effort to move from today | 2 | one maintainer |

## Scores

Pending the agreed weights.

## Toolability (dev-standard gates)

Every option stays inside the Python profile: SQLModel, SQLAlchemy and Alembic are in use and
verified above; migrations stay additive Alembic files (`AGENTS.md` section 7). PostgreSQL would add
a service to the test setup (ASSUMPTION: tests would need a database container or keep SQLite).

## Evidence

- At start the database's registry tables are overwritten from `services.yaml`; runtime, history
  and sign-in tables are not touched — `loader.py` docstring, 2026-12-19 (high).
- Every registry change publishes an event; after a quiet period autosave writes the file, keeps the
  previous one, and pushes proxy changes; a failure shows as pending with a Retry — `autosave.py`
  docstring, 2026-12-19 (high).
- Anything the dashboard can edit must be representable in the file, otherwise a save loses it —
  `schema.py` docstring, 2026-12-19 (high).
- The database runs in WAL mode with a 5 s busy timeout, and all access is synchronous; a write lock
  held through a send stalled checks for about 10 s (OR-106) — `db/session.py`, OR-106, 2026-12-19
  (high).
- The orchestrator's backup holds the database and `services.yaml`, not `.env`, `connections.yaml`
  or the master key — `docs/system.md`, 2026-12-19 (high).
- Litestream replicates SQLite's write-ahead log incrementally to a local file or remote storage, and
  is maintained (last commit 2026-12-18, v0.5.21) — its README and repository, 2026-12-19 (high).
- SQLAlchemy 2.x supports asyncio with aiosqlite as a driver — ASSUMPTION, to check in its
  documentation before relying on it; aiosqlite's latest release is a year old (registry,
  2026-12-19).
- A Git-backed registry (R3) makes every dashboard and assistant edit a commit; with several users
  that needs conflict handling the prototype does not have — ASSUMPTION (reasoning, not measured).

## Evidence against the leading option

Pending the scores. The strongest case against R2 (database as the truth), the option the evidence
points to: the readable file is not what the orchestrator runs from, so a hand edit of
`services.yaml` changes nothing until it is imported; a corrupt or lost database loses
the registry unless the exports and backups are kept; and an export written on every change can
fall behind if writing it fails (it shows as pending today; it would need to keep doing so).

## Spike needed?

No. The decisive questions are about design and the owner's working habits, not about what code
can do. The move (an import of `services.yaml`, then exports instead of loads) is ordinary work
once decided.

## Recommendation (confidence: low)

Not yet: the scores wait for the weights. The evidence points to **R2 + E1 + S2**: the database
(SQLite) as the truth for the registry and settings, `services.yaml` kept as an export with history
and as an import, `.env` for bootstrap only, database calls off the event loop, and an encrypted
backup with everything (OR-75). C1 or C2 is the open choice.

## Open questions

1. Agree the weights above, or change them; then the scores are filled in.
2. Do hand edits of `services.yaml` matter to the owner's way of working, or is the dashboard (and
   an import) enough?
3. Connections: keep `connections.yaml` (C1) for hand editing and sharing, or move them into the
   database with an export (C2)?
4. Continuous replication with Litestream, or the scheduled backups alone?
