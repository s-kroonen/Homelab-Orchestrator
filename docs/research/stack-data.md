# Stack research: data and configuration store

- **Concern**: C-? (data and configuration; drivers: one source of truth, backup and restore, several users, the Pi; the concern list of OR-120 is not written yet)
- **Issue**: OR-124
- **Date**: 2026-12-19
- **Question**: Where do the registry, the settings, the secrets and the runtime state live, which copy is the truth, and how is it versioned and backed up?
- **Time-box**: 1 day (2026-12-19 to 2026-12-20)
- **Status**: answered
- **Sources**: this repository at `dev` 5fbf9fb, read 2026-12-19: `src/orchestrator/registry/loader.py` and `autosave.py` (docstrings), `src/orchestrator/db/session.py`, `src/orchestrator/db/models.py`, `src/orchestrator/config.py`, `src/orchestrator/vault.py`, `docs/system.md` (Backups, Restoring), `docs/connections.md`, `specs/001-domain-model/spec.md`, `specs/002-sources/spec.md`; PyPI through `scripts/verify-package`, 2026-12-19; <https://github.com/benbjohnson/litestream> (README, licence, tags), read 2026-12-19
- **Verified**: `scripts/verify-package pypi`, 2026-12-19 — sqlmodel 0.0.51 (MIT, released 2026-12-16; the lock file pins 0.0.48); sqlalchemy 2.1.10 (MIT, 2026-12-04; locked 2.1.6); alembic 1.20.1 (MIT, 2026-10-22; locked 1.20.1); ruamel.yaml 0.19.1 (MIT, 2026-01-02; locked 0.19.1); pydantic-settings 2.16.4 (MIT, 2026-12-03); aiosqlite 0.22.1 (MIT, 2025-12-23); psycopg 3.3.10 (LGPL-3.0-only, 2026-12-08). Litestream from its repository: last commit 2026-12-18, latest tag v0.5.21, Apache-2.0
- **Re-check by**: 2027-03-19

## Question

**Where this stands:** the weights are agreed and the options scored (2026-12-20). The owner
answered questions 2 to 4: no local files kept in step, backup and restore is the way back, and
scheduled backups alone, without continuous replication. R2 + E1 + S2 + C2 is the recommendation.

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

Agreed with the owner on 2026-12-20, as proposed.

| Key | Criterion | Weight | Source |
|---|---|---|---|
| One | One source of truth: no copies to keep in step, no drift | 3 | OR-131 question 6 |
| Model | Fits the target domain model and per-user grants (typed entities, Guest, Stack, grants) | 3 | OR-117, OR-139 |
| Back | A backup and restore brings everything back, encrypted | 3 | OR-75, security first |
| Read | Configuration stays readable and diffable, with a history | 2 | what worked in the prototype |
| Pi | Runs on the Pi with no extra server | 2 | vision: constraints |
| Many | Safe with several users and assistants editing at once | 2 | OR-139 |
| Move | Effort to move from today | 2 | one maintainer |

## Scores

1 (poor) to 5 (good) per criterion; the weighted total is out of 85. Each decision is scored on its
own: the registry, the engine, the settings and the connections. A score marked `*` rests on an
`ASSUMPTION` (see Evidence), not on a measurement. Read scores the same for both engines: the
engine does not change what the exports look like.

**Registry truth**

| Option | One | Model | Back | Read | Pi | Many | Move | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| R2. Database is the truth | 5 | 5 | 4 | 4 | 5 | 5 | 3 | **76** | One copy with transactions; typed entities and grants live next to users; the file becomes an export |
| R3. File in Git is the truth | 4 | 3 | 4 | 5 | 4 | 2* | 2 | 59 | Readable history for free; every user and assistant edit becomes a commit that can conflict; grants and users do not belong in the file |
| R1. File saved, database live (today) | 1 | 2 | 3 | 5 | 5 | 2 | 5 | 52 | Two copies kept in step by the loader and autosave; everything editable must fit the file |

**Store engine**

| Option | One | Model | Back | Read | Pi | Many | Move | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| E1. SQLite (today) | 5 | 5 | 4 | 3 | 5 | 3* | 5 | **74** | One file, no server, one file to back up; one writer at a time, enough for a few users once calls are off the event loop |
| E2. PostgreSQL | 5 | 5 | 3 | 3 | 2 | 5 | 2 | 63 | Many writers; one more server to run, back up and keep in memory on the Pi |

**Settings**

| Option | One | Model | Back | Read | Pi | Many | Move | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| S2. Settings in the database, `.env` for bootstrap | 5 | 4 | 5 | 3 | 5 | 4 | 2 | **70** | In the backup and editable from a page without a restart; 175 fields to move |
| S3. One configuration file | 4 | 3 | 4 | 5 | 5 | 2 | 3 | 63 | Readable; a third file to keep in the backup and to write from the dashboard |
| S1. `.env` (today) | 2 | 2 | 1 | 4 | 5 | 1 | 5 | 45 | Edited on the host with a restart; not in the orchestrator's backup; partly overlaid by `connections.yaml` |

**Connections**

| Option | One | Model | Back | Read | Pi | Many | Move | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| C2. In the database, encrypted, with an export | 5 | 5 | 4 | 3 | 5 | 5 | 3 | **74** | One store with the services that use them, so grants and links refer to rows; the export keeps sharing between sites |
| C1. `connections.yaml` (today) | 3 | 3 | 2 | 4 | 5 | 3 | 5 | 58 | Hand-editable and shared as a file; a second store linked by id; not in the backup today |

For every option the vault master key stays outside the store it protects, so Back is at most 4:
the restore needs the key from its own backup (`orchestrator-cli secrets export-key`).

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

The strongest case against R2 (database as the truth), the option the evidence
points to: the readable file is not what the orchestrator runs from, so a hand edit of
`services.yaml` changes nothing until it is imported; a corrupt or lost database loses
the registry unless the exports and backups are kept; and an export written on every change can
fall behind if writing it fails (it shows as pending today; it would need to keep doing so).
Against E1: the Many score rests on an assumption; SQLite allows one writer at a time, and the
OR-106 stall shows what a long write does to timed checks. Against S2 and C2: a broken database
locks the admin out of the settings and connections needed to repair it, unless `.env` bootstrap
and an import from the exports stay working without the dashboard.

## Spike needed?

No. The decisive questions are about design and the owner's working habits, not about what code
can do. The move (an import of `services.yaml`, then exports instead of loads) is ordinary work
once decided.

## Recommendation (confidence: high)

**R2 + E1 + S2 + C2** (76, 74, 70, 74): SQLite as the one truth for the registry, the settings and
the connections, with database calls off the event loop. The owner's answer (2026-12-20) removes
the local files: no `services.yaml`, no `connections.yaml` and no `.env` kept in step, because the
encrypted backup and its restore (OR-75) bring everything back, and every extra file is overhead.
Exports stay only as actions on demand: the connections bundle for another site, and a registry
export for reading.

Two things cannot move into the database, because they are needed before it opens or protect it:

- **The vault master key.** It encrypts the secrets in the database and in the backup, so it lives
  outside both and is backed up on its own (`orchestrator-cli secrets export-key`); a restore asks
  for it.
- **The bootstrap values.** Where the database and the key are, and the listen address: a handful
  of environment variables of the container or service unit, not an `.env` file edited by hand.

## Open questions

1. Weights: agreed 2026-12-20.
2. Hand edits of `services.yaml`: not needed; the dashboard, the assistant and backup and restore
   are the ways in and back (owner, 2026-12-20).
3. Connections: in the database (C2); the bundle export stays for sharing between sites (owner,
   2026-12-20).
4. Continuous replication: no. The scheduled backups alone; a restore brings back the state of the
   last backup, and Litestream is not added (owner, 2026-12-23).
