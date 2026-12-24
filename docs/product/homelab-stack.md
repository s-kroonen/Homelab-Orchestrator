# Homelab stack: layers, baseline and target

The whole homelab stack, layer by layer: what runs today (the baseline), what the target is, and
what the orchestrator does in each layer. Epic OR-152; one story per layer. The repository is
public, so this file uses example names only (`node-a`, `*.example.lan`, `10.0.x.x`); the real
details are in the Jira stories.

## Principle: the orchestrator is not essential

When the orchestrator is down, every server and service stays reachable and protected; only the
overview, backups, wake and actions pause. It is never in the traffic path: protection runs on the
gateway, and security alerts reach a person without it. The orchestrator collects, correlates,
alerts and acts: the common ground across the systems, not a part any of them depends on.

Each layer is checked against this: whatever a layer needs to keep running or protected lives in
that layer. Where another system can do a job the orchestrator does today (wake, backups), the
orchestrator stops doing it and reads the result instead.

## Method per layer

1. **Baseline:** what runs, where, who manages it, and what costs more work than it gives.
2. **Industry practice:** how small companies run the layer, and with which tools.
3. **Niche check:** what the homelab needs beyond common practice; the orchestrator keeps only what
   no other system covers.
4. **Target:** keep, adopt, replace or remove, with a research note in `docs/research/` (weights
   agreed before scoring) where options compete.
5. **The orchestrator's role:** collect, act, or nothing.

## Layers

| Layer | Covers | Story | Baseline | Target | Orchestrator |
|---|---|---|---|---|---|
| 1. Network and edge | ISP router, pfSense firewalls, WAN, VLANs, DNS, DHCP, VPN, IDS/IPS on the firewall | OR-153 | in part | open | open |
| 2. Ingress | Traefik on node-a, Traefik Manager, routes, certificates, the maintenance middleware | OR-154 | open | open | open |
| 3. Compute and power | Proxmox nodes and guests, node power, wake on demand | OR-155 | open | open | open |
| 4. Containers and deployments | Docker hosts, Portainer, stacks, Git, registries, image updates and scans | OR-156 | open | open | open |
| 5. Storage and backup | PBS, datastores, dumps, retention, off-site copies, restore tests | OR-157 | open | open | open |
| 6. Security | detection and blocking, vulnerabilities, updates, identity, secrets | OR-158 | open | open | open |
| 7. Observability | health, metrics, logs, uptime, alert channels, a watcher for the orchestrator | OR-159 | open | open | open |
| 8. Automation and access | recovery, Home Assistant, MQTT, users and assistants | OR-160 | open | open | open |
| 9. Management plane | the orchestrator, its host, its backup and its watcher | OR-161 | open | open | open |

## Decided so far

- **Intrusion detection** (layer 6): the CrowdSec engine runs on node-a next to Traefik and reads
  Traefik's access log there; its Traefik bouncer blocks, keeps a local cache of decisions, and
  does not depend on the Pi. Signal sharing with CrowdSec's Central API is off. The orchestrator
  reads alerts and decisions over the Local API (OR-121, OR-137; spike `spike/OR-121-crowdsec`).
- **The orchestrator's data** (layer 9): one SQLite store, no local configuration files, an
  encrypted backup with everything and the master key kept apart (OR-124).

## Baseline per layer

Filled in from the owner's description, with example names.

### 1. Network and edge

Described by the owner on 2026-12-24 (OR-153); open points at the end.

- **Edge:** one ISP router (a FRITZ!Box) is the only device on the public address. It forwards
  HTTP, HTTPS and a few other ports to one of the pfSense firewalls: the setup is double NAT.
- **Firewalls:** three pfSense firewalls, one on each Proxmox node (node-a, node-b, node-c), in a
  high-availability group. Each has a WAN VLAN, a LAN VLAN and a sync VLAN through one managed
  switch. All guest traffic passes a pfSense; when a node goes down, traffic moves to another
  pfSense in the group.
- **The weak spot:** the ISP router's port forwards reach one pfSense only, so inbound traffic
  does not fail over with the rest.
- **Two networks:**
  - The home LAN behind the ISP router: home devices, Home Assistant, the Proxmox nodes and the
    pfSense LAN addresses. The ISP router gives out the addresses and answers DNS.
  - The guest network behind pfSense: the VMs and LXC guests. pfSense gives out the addresses and
    answers DNS.
- **Ways in:** Traefik is the main way to reach services. Exceptions: Home Assistant sits on the
  home LAN outside pfSense, and a game server (Minecraft) has more ports forwarded.

### 2. Ingress

open

### 3. Compute and power

open

### 4. Containers and deployments

open

### 5. Storage and backup

open

### 6. Security

open

### 7. Observability

open

### 8. Automation and access

open

### 9. Management plane

open
