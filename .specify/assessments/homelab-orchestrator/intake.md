# Idea Intake: Homelab Orchestrator, restated after the prototype

- **Slug**: homelab-orchestrator
- **Created**: 2026-12-16
- **Source**: the owner's answers in the planning session of OR-119 (2026-12-15 and 2026-12-16), and
  the running prototype in this repository
- **Type**: improvement

## Idea (as captured)

The owner's answers, restated in the third person (the writing rule allows no first person):

- **Product goal.** Organise and orchestrate all the data of a homelab that keeps changing and is
  built from many kinds of systems. The system grows with the homelab and watches for threats and
  issues. The first approach was a simple external orchestrator on a Raspberry Pi; the Python
  prototype is a test of the idea, and its functional design is known.
- **Users.** The owner, server customers and maintainers. AI assistance is a main use case. An
  assistant acts for one user and can do only what that user can do.
- **Threats and issues.** Not only endpoint and service monitoring: also signed-in user sessions,
  connections and unusual requests, across all sources, not per service. Also certificates, disks,
  updates, CVEs in the software the services run, and other monitoring tasks.
- **New kinds of systems.** A new system (TrueNAS, Pterodactyl, others) gets new code and a new
  source. A configuration system for simple APIs (endpoints and expected answers) is a nice to have;
  the main path is code.
- **Where it runs.** On the Raspberry Pi (4 GB), because the Pi is outside the Proxmox stack and the
  network stack and keeps watching when everything else is off. A bigger machine is possible if
  needed. A small network or Docker agent can read what outside checks cannot reach (guest data and
  the like).
- **Exposure.** Reachable from the internet today, protected by passkeys. Several users need a
  different sign-in system.
- **Out of scope.** Proxmox terminals, Proxmox edits, firewall rule edits.
- **Philosophy.** The orchestrator collects data. It is not the source of any data; it exists for
  ease of use. It has basic edits for proxies and Docker only, none for infrastructure (Proxmox,
  pfSense and future infrastructure). It monitors, and has simple actions that try to resolve
  errors. Every other edit or addition goes through the source's own interface.
- **Security is a priority.** The orchestrator holds much power over the stack and much knowledge
  of it, so it needs tight checks.

## Restated

A control plane for a homelab that collects state from every system in it, watches that state for
faults and security events, and offers a small set of corrective actions, while each system stays
the owner of its own data and configuration.

## Origin & Context

- **Raised by**: the owner (s-kroonen).
- **Trigger**: the prototype was built before dev-standard was in use. The project gets
  as-built specs (OR-115), a stack decision (OR-114) and a domain model redesign (OR-117), and needs
  a written product definition to measure them against.

## First-Glance Unknowns

- [NEEDS CLARIFICATION: what a server customer sees and may do, and which systems "their servers"
  live on]
- [NEEDS CLARIFICATION: how a maintainer's rights differ from the owner's]
- [NEEDS CLARIFICATION: which existing actions of the prototype count as "infrastructure edits"
  under the philosophy, and are removed]
- [NEEDS CLARIFICATION: how long session, connection and request data of other users is kept]
