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
  - **Maintainers** — help run parts of it: chosen nodes, services, sub-services and stacks, with
    more actions than a customer, but not all of the homelab.
  - **Server customers** — use what they were given: a service, a sub-service, a Proxmox guest, a
    Pterodactyl server or a Docker stack, sometimes only the right to wake it.
  - **AI assistants** — a user adds a connection, and it acts with that user's rights or fewer; a
    main way of working with the system, not an extra.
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
- Editing infrastructure: no Proxmox configuration edits (guest boot settings included), no Proxmox
  terminals, no firewall rule edits, and the same for future infrastructure.
- Replacing a system's own interface for adding or changing things in it. The exception is Docker
  stacks and proxy routes, so that an app is deployed in one place; creating and deleting a stack
  is for admins only.
- Detecting threats itself where an existing tool does it; such a tool is read as a source (OR-137).

## Success Metrics

- Time from a fault or security event to an alert. (baseline: about 20 minutes for a service fault,
  from a 10-minute health cycle and two confirming scans; unknown for security events, which are
  not watched today) [NEEDS CLARIFICATION: target]
- Share of the homelab's systems connected as a source. (baseline: Proxmox, PBS, Portainer, Traefik,
  power, Home Assistant; not pfSense, TrueNAS, Pterodactyl) [NEEDS CLARIFICATION: target list]
- Alerts that need no action (noise). (baseline: unknown; OR-106 showed repeated false DOWN alerts)
  [NEEDS CLARIFICATION: target]
- Infrastructure edits made by the orchestrator: zero. (baseline: the prototype writes Proxmox
  guest boot settings, OR-143)
- A new kind of source added without changes outside its own module and tests. (qualitative until
  the connector standard is specified in OR-132)
- Every state-changing request authenticated, authorised for the user and audited. (baseline: true
  for one admin role; not defined for several roles)

## Cost of Inaction

The prototype keeps working for one admin, but security events, CVEs, certificates and updates stay
unwatched; customers and maintainers cannot be given access without sharing the admin's; assistants
act with the admin's full power; and each new system adds to a codebase whose design was never
specified.

## Resolved (owner, 2026-12-16)

- **Customers** get fine-grained access to what they were given: a service, a sub-service, a
  Proxmox guest, a Pterodactyl server or a Docker stack, sometimes only wakes.
- **Maintainers** get chosen nodes, services, sub-services and stacks, with more actions than a
  customer, but not all of them. The admin gets everything.
- **Assistants** act with the rights of the user who added them, or fewer if that user chooses.
- **Existing actions:** guest boot settings become read-only (OR-143). Restore, node power and the
  backup actions (backup, prune, garbage collection, snapshot delete) stay. Docker stack create and
  delete stay, admin-only (OR-144). Changing Docker stacks and proxy routes stays open to users and
  assistants within their rights.
- **Exposure:** the dashboard stays reachable from the internet, and several users sign in to it
  (OR-139).
- **Automation:** how far automatic recovery goes is set per service.
- **Sign-in:** the most secure and private option that works on its own, without an outside
  identity provider: passkeys first; a second factor (one-time codes) as a backup or by the user's
  choice; a token by mail is an option to research when it is built (OR-139).
- **Sessions:** a session stays open while the user takes actions; before it times out, the
  dashboard warns and offers a refresh. An admin sets the timeout in the system settings.
- **Permissions on stacks, services and sub-services** are designed when users and roles are
  built (OR-139), not before.

## Open Questions

- [NEEDS CLARIFICATION: retention of the session, connection and request data the security
  monitoring keeps about other people (OR-140); distinct from the sign-in session timeout]
