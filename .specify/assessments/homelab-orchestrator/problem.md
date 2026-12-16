# Problem Definition: one place to watch and steady a changing homelab

- **Slug**: homelab-orchestrator
- **Created**: 2026-12-16
- **Inputs used**: intake.md, the running prototype (as evidence of the baseline)

## Problem Statement

A homelab built from many systems (Proxmox nodes, a backup server, Docker hosts, a reverse proxy,
firewalls, game panels, storage) spreads its state over as many interfaces. Faults, security
events and slow decay (full disks, expiring certificates, unpatched software with known CVEs,
unknown sessions) go unnoticed until something breaks, and the systems change too often for a
fixed set of checks to keep up.

## Affected Users & Stakeholders

- **Users**:
  - **Owner** — runs the homelab, answers for all of it, and needs the whole picture and the
    corrective actions.
  - **Maintainers** — help run parts of it and need the picture for what they maintain.
    [NEEDS CLARIFICATION: which parts, and which actions]
  - **Server customers** — use servers hosted in the homelab and need to see their state.
    [NEEDS CLARIFICATION: what they see and may do]
  - **AI assistants** — act on behalf of one user and within that user's rights; a main way of
    working with the system, not an extra.
- **Stakeholders**:
  - **Owner** — decides scope, accepts risk, and owns every release.

## Goals

- Every system in the homelab is visible in one place, with its state and how it relates to the
  rest (what runs where, what depends on what, what is backed up where).
- Faults and security events are noticed across all systems before a user reports them:
  services down, failed backups, full disks, expiring certificates, pending updates, known CVEs in
  running software, unknown or unusual sessions, connections and requests.
- Common faults are resolved with a few safe actions, or by themselves where the owner allows it.
- A new kind of system joins without reworking what is there.
- Each user, and each assistant acting for a user, sees and does only what that user may.
- The watcher stays up and keeps alerting when the systems it watches are down.

## Non-Goals

- Being the source of truth for any system's data or configuration. Each system keeps its own; the
  orchestrator reads it.
- Editing infrastructure: no Proxmox configuration edits, no Proxmox terminals, no firewall rule
  edits, and the same for future infrastructure.
- Replacing a system's own interface for adding or changing things in it. Edits beyond the basic
  proxy and Docker edits go through that system's interface.
- Detecting threats itself where an existing tool does it; such a tool is read as a source (OR-137).

## Success Metrics

- Time from a fault or security event to an alert. (baseline: about 20 minutes for a service fault,
  from a 10-minute health cycle and two confirming scans; unknown for security events, which are
  not watched today) [NEEDS CLARIFICATION: target]
- Share of the homelab's systems connected as a source. (baseline: Proxmox, PBS, Portainer, Traefik,
  power, Home Assistant; not pfSense, TrueNAS, Pterodactyl) [NEEDS CLARIFICATION: target list]
- Alerts that need no action (noise). (baseline: unknown; OR-106 showed repeated false DOWN alerts)
  [NEEDS CLARIFICATION: target]
- Infrastructure edits made by the orchestrator: zero. (baseline: the prototype writes Proxmox boot
  settings and restores guests; see open questions)
- A new kind of source added without changes outside its own module and tests. (qualitative until
  the connector standard is specified in OR-132)
- Every state-changing request authenticated, authorised for the user and audited. (baseline: true
  for one admin role; not defined for several roles)

## Cost of Inaction

The prototype keeps working for one admin, but security events, CVEs, certificates and updates stay
unwatched; customers and maintainers cannot be given access without sharing the admin's; assistants
act with the admin's full power; and each new system adds to a codebase whose design was never
specified.

## Open Questions

- [NEEDS CLARIFICATION: what a server customer sees and may do, and on which systems their servers
  run]
- [NEEDS CLARIFICATION: how a maintainer's rights differ from the owner's]
- [NEEDS CLARIFICATION: the prototype's state-changing actions against the philosophy: guest
  boot-order edits in Proxmox, guest restore from PBS, node and guest power, PBS prune, garbage
  collection and snapshot delete, Portainer stack create, delete and environment edits, Traefik
  route writes. Which are "simple actions to resolve errors" or basic proxy and Docker edits, and
  which go]
- [NEEDS CLARIFICATION: retention of session, connection and request data about other people]
- [NEEDS CLARIFICATION: how users sign in once there are several, and whether the dashboard stays
  reachable from the internet]
- [NEEDS CLARIFICATION: which actions may run on their own (automatic recovery) and which always
  need a person]
