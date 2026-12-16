# Product vision — Homelab Orchestrator

> One place to watch and steady a homelab that keeps changing: it collects the state of every
> system, watches it for faults and security events, and offers a few safe actions to fix them.

The problem and the concept are written once, in the idea assessment
(`.specify/assessments/homelab-orchestrator/`: intake, problem). This page is the one-page summary
that links to it. Details stay in the assessment; copies here drift.

## Problem

A homelab built from many systems spreads its state over as many interfaces, so faults, security
events and slow decay go unnoticed until something breaks, and the systems change too often for a
fixed set of checks to keep up. See
[problem.md](../../.specify/assessments/homelab-orchestrator/problem.md).

## Principles

- **A collector, not a source of truth.** Each system keeps its own data and configuration; the
  orchestrator reads it and links it together.
- **Monitoring first, few actions.** Actions are the simple ones that resolve faults (start, stop,
  restart, wake, back up) plus basic edits of proxy routes and Docker stacks. Anything else is done
  in the system's own interface.
- **No infrastructure edits.** No Proxmox configuration edits or terminals, no firewall rule edits,
  and the same for future infrastructure.
- **Outside the stack.** It runs on its own machine, so it keeps watching and alerting when the
  rest is off.
- **Security first.** It holds power over the whole stack and knowledge of it: every action is
  authenticated, authorised per user, audited, and the dangerous ones need a person's approval.

## Users

| User | Goal | Context (device, place, skill) |
|---|---|---|
| Owner | See everything, be told about faults and security events, fix them fast | Laptop and phone, at home and away; expert |
| Maintainer | See and act on the parts they help run | Laptop or phone; technical. Rights to be defined |
| Server customer | See the state of the servers they use | Browser or phone; not technical. Rights to be defined |
| AI assistant | Answer questions and carry out actions for one user | Over MCP; bound to that user's rights; a main use case |

## Scope

- **In (first version, the prototype today):** sources for Proxmox, PBS, Portainer, Traefik, power
  and Home Assistant; health checks with a guest gate; wake on demand; backups with wake and
  cleanup; deploys of Docker stacks; proxy hosts; notifications; passkey sign-in for one admin;
  an MCP assistant with approvals for dangerous actions.
- **Next:**
  - Security monitoring across all sources: sessions, connections, unusual requests,
    certificates, disks, pending updates and known CVEs in running software. Threat detection
    comes from an existing tool read as a source (OR-137).
  - Several users with roles (owner, maintainer, server customer), with assistants bound to their
    user's rights.
  - A TypeScript dashboard (OR-127).
- **Later:** more sources (pfSense traffic and rules OR-138, TrueNAS, Pterodactyl OR-88); a small
  agent inside the network or on Docker hosts for data outside checks cannot reach; sources for
  simple APIs defined by configuration (endpoints and expected answers) instead of code.
- **Out:** being the source of truth for any system; Proxmox terminals and configuration edits;
  firewall rule edits; adding or changing things a system's own interface is for.

## Success

Measured against the baseline in [problem.md](../../.specify/assessments/homelab-orchestrator/problem.md#success-metrics):
time from an event to an alert, the share of systems connected as a source, alert noise, zero
infrastructure edits, a new source kind added inside its own module, and every state-changing
request authenticated, authorised and audited. Targets are set in `/stack-concerns` (OR-120).

## Constraints and risks

- **Hardware.** A Raspberry Pi with 4 GB of RAM, outside the Proxmox and network stack. A bigger
  machine is possible when measurements show the need.
- **Exposure.** Reachable from the internet behind passkeys today. Several users need a different
  sign-in and authorisation model; constitution VII applies.
- **Risk: concentrated power.** A compromise of the orchestrator exposes credentials and control of
  every connected system. Credentials stay encrypted at rest, actions stay narrow, and the
  dangerous ones need approval.
- **Risk: data about other people.** Sessions, connections and request logs of customers and
  maintainers are personal data; retention and access need rules.
- **Maintenance.** One maintainer working with AI agents.
