# Layer research: power, cluster quorum and one place that decides power

- **Issue**: OR-165
- **Date**: 2027-01-01
- **Question**: How does the cluster keep quorum while two of its three nodes sleep, how are node-a and the Pi powered on without the Pi, and which one system decides when a server is switched on or off?
- **Time-box**: 1 day (2027-01-01)
- **Status**: open
- **Sources**: Proxmox VE documentation, `pvecm.adoc` at <https://github.com/proxmox/pve-docs> a253d3b (sections Quorum, QDevice Technical Overview, Supported Setups), read 2027-01-01; corosync `man/votequorum.5` at <https://github.com/corosync/corosync> fdfc5d5, read 2027-01-01; <https://github.com/jetkvm/kvm> d2d243f (licence, `ui/src/components/extensions/ATXPowerControl.tsx`, `DCPowerControl.tsx`), read 2027-01-01; <https://github.com/pikvm/pikvm> bbcf24c (licence, README), read 2027-01-01; <https://github.com/sablierapp/sablier> 3dacc1c (licence, README), read 2027-01-01; this repository at `claude/tender-cori-zzcny2` 0a81cbc: `src/orchestrator/adapters/power/mqtt.py` and `base.py`; the orchestrator's read of the homelab on 2026-12-26 and 2026-12-28 (OR-155, OR-157); the owner's description (OR-155, OR-160)
- **Verified**: this note adds no package. The projects were checked in their own repositories on 2027-01-01: JetKVM (GPL-2.0, last commit 2026-12-28), PiKVM (GPL-3.0, last commit 2026-12-24), Sablier (AGPL-3.0, last commit 2026-12-27), corosync (last commit 2026-12-03), pve-docs (last commit 2026-12-03)
- **Re-check by**: 2027-04-01

## Question

**Where this stands:** the weights are agreed (2027-01-01) and the options scored. Three facts need the
owner before the recommendation is final (Open points).

The baseline of layers 3 and 8 (`docs/product/homelab-stack.md`) shows three gaps:

- the cluster has one vote of three while node-b and node-c sleep, so a reboot of node-a alone
  leaves its guests waiting for quorum;
- node-a and the Pi have no remote power control, and with the Pi down the other nodes take IPMI
  by hand;
- Home Assistant (energy price, house load) and the orchestrator (wakes, backups) both switch the
  servers, and neither knows why the other did.

## Findings

- Proxmox gives each node one vote; a cluster that loses quorum switches to read-only: "state
  changes requires that a majority of nodes are online" — `pvecm.adoc`, Quorum (high).
- `pvecm expected 1` is documented only as a workaround while removing a node — `pvecm.adoc`,
  Remove a Cluster Node (high).
- A quorum device (QDevice) in a cluster with an odd node count gets N−1 votes, here 2. Proxmox
  "currently discourages" it there: if the QDevice daemon fails, no node may fail, and a mass
  recovery can overload the one node left — `pvecm.adoc`, Supported Setups (high). In this
  homelab, node-a plus a QDevice would hold 3 of 5 votes.
- A QDevice daemon runs on an outside host over TCP/IP, needs only network access and the
  `corosync-qnetd` package, and its traffic must be encrypted — `pvecm.adoc`, QDevice sections
  (high).
- corosync lets one node carry more votes (`quorum_votes` in the node list), and the value can
  change at runtime — `votequorum.5`, Various notes (high). The Proxmox documentation does not
  describe changing a node's votes (medium: absent from `pvecm.adoc`, read in full).
- Last Man Standing recalculates quorum while nodes leave a running cluster, needs Auto Tie Breaker
  to go down to one node, needs every node at one vote, and disables a quorum device
  — `votequorum.5` (high). It does not apply at a cold start, where expected votes come from the
  configuration again (high, same source).
- The power controller takes every action for a node as one payload on one shared command topic
  (`on`, `soft`, `off`, `reset`, `cycle`). A command carries no source or reason, and the
  controller has no hold: the orchestrator's `hold()` is a local no-op for it — `mqtt.py`
  docstring and `hold()` (high).
- The orchestrator's power interface already defines `hold(node, reason, ttl_s)` and
  `release(handle)`, with a time limit "so a crashed orchestrator can't pin a node forever"
  — `base.py` (high).
- The MQTT broker the power controller uses runs in Home Assistant, a VM on node-a. On 2026-12-28
  the backup run stopped because the controller could not reach the broker — the orchestrator's run
  record (OR-157) (high).
- JetKVM has ATX and DC power control extensions in its code; PiKVM controls a server's power
  through its ATX header, IPMI, Redfish or Wake-on-LAN — their repositories (high). Whether node-a's
  board has an ATX header is ASSUMPTION (node-a's hardware is not described).
- Sablier starts and stops Docker, Podman, Kubernetes, Proxmox LXC, systemd and other workloads on
  demand through proxy plugins (Traefik among them); it does not power nodes or VMs — its README
  (high).
- Wake-on-LAN from the ISP router, and PoE on the managed switch, are ASSUMPTION until the owner
  confirms the network cards and the switch (Open points).

## Criteria and weights (agreed with the owner before scoring)

Agreed with the owner on 2027-01-01.

| Key | Criterion | Weight | Source |
|---|---|---|---|
| Safe | No data loss, no split-brain, no node switched off during a backup or a wake | 3 | the faults that cost data |
| Indep | Keeps working with the Pi, the orchestrator or Home Assistant down | 3 | the principle (OR-152) |
| Trace | Every power action has a recorded source and reason | 2 | owner's pain point (OR-160) |
| Simple | Few moving parts, little to maintain | 2 | one maintainer |
| Move | Effort to get there from today | 2 | one maintainer |
| Cost | Hardware money and power use | 1 | homelab budget |

## Scores

1 (poor) to 5 (good) per criterion; the weighted total is out of 65. A score marked `*` rests on an
`ASSUMPTION`. Trace scores 3 where an option does not change how actions are recorded.

**A1. Quorum with two nodes asleep**

| Option | Safe | Indep | Trace | Simple | Move | Cost | Total | Reason |
|---|---|---|---|---|---|---|---|---|
| (a) Extra votes for node-a (3 of 5) | 4 | 5 | 3 | 5 | 5 | 5 | **58** | node-a alone has quorum and only its side ever can, so no split-brain; node-b and node-c cannot change anything without node-a |
| (e) Three standalone hosts | 4 | 5 | 3 | 3 | 1 | 5 | 46 | no quorum at all; gives up the one cluster view and migration, and the move is a rebuild |
| (d) `pvecm expected 1` by hand | 2 | 4 | 2 | 4 | 5 | 5 | 45 | documented as a workaround only; a person must remember it, and a node waking later meets an overridden quorum |
| (c) Last Man Standing | 2 | 4 | 3 | 3 | 4 | 5 | 43 | shrinks quorum in a running cluster, not after node-a reboots alone |
| (b) QDevice on the Pi (2 votes) | 4 | 2 | 3 | 3 | 3 | 5 | 41 | works, but makes quorum depend on the Pi, and Proxmox discourages it for odd clusters |

**A2. Power control for node-a and the Pi**

| Option | Safe | Indep | Trace | Simple | Move | Cost | Total | Reason |
|---|---|---|---|---|---|---|---|---|
| (a) Smart plug with "power on after power loss", switched from outside node-a | 3 | 5 | 3 | 4 | 4 | 4 | **50** | power-on and a hard cycle, no graceful shutdown; independent when the plug is switched from the ISP router or its own app, not from Home Assistant |
| (b) KVM-over-IP with ATX control (JetKVM, PiKVM) | 5 | 4 | 3 | 3 | 3* | 2* | 47 | the power button, a console and the BIOS from anywhere; one more device to secure, and node-a's board must have an ATX header |
| (c) The Pi on PoE from the managed switch | 3 | 4 | 3 | 4 | 3* | 3* | 44 | covers the Pi only, and only if the switch has PoE |

**A3. Powering a node on with the Pi down**

| Option | Safe | Indep | Trace | Simple | Move | Cost | Total | Reason |
|---|---|---|---|---|---|---|---|---|
| (b) Wake-on-LAN from the ISP router | 4 | 5 | 3 | 5 | 4* | 5 | **56** | power-on only, from the router's own app, with no Pi, node-a or VPN; needs network cards that wake |
| (a) IPMI by hand (today) | 4 | 4 | 2 | 4 | 5 | 5 | 51 | works, with more steps and the VPN first |
| (c) The second orchestrator over the VPN | 4 | 4 | 4 | 2 | 2 | 5 | 45 | the second orchestrator does not exist yet (research H) |

**A4. One place that decides power**

| Option | Safe | Indep | Trace | Simple | Move | Cost | Total | Reason |
|---|---|---|---|---|---|---|---|---|
| (c) The power controller decides: holds and a source on every command | 5 | 3 | 5 | 4 | 3 | 5 | **53** | one place refuses "off" while a backup or a wake holds the node, and logs who asked and why; the orchestrator's holds start to count |
| (a) The orchestrator decides; Home Assistant asks it | 4 | 2 | 4 | 3 | 3 | 5 | 43 | the energy switching stops whenever the orchestrator is down |
| (b) Home Assistant decides; the orchestrator asks it | 3 | 1 | 3 | 3 | 3 | 5 | 35 | Home Assistant runs on node-a, so it cannot decide node-a's power and is gone when node-a is |

A4(c) scores Indep 3 because the controller still needs the MQTT broker in Home Assistant on node-a;
with the broker moved to the Pi, next to the controller, Indep is 4 and the total 56.

**A5. Niche check for wake on demand.** Sablier covers waking containers and LXC guests through a
Traefik plugin, not node power, VMs or a wake before a backup. The orchestrator's wake stays its own
(the finding of OR-121). Not scored: no option replaces it.

## Toolability (dev-standard gates)

No option adds code or a package to this repository. A4(c) changes the owner's power controller and
the orchestrator's MQTT adapter (its `hold()` and `release()` start sending); that work gets its own
issue with tests under the dry-run rule of `AGENTS.md` section 7.

## Evidence against the leading options

- **Extra votes for node-a (A1a):** node-b and node-c can never act without node-a, even when both
  are awake; Proxmox's documentation does not describe this setup, so its tools (`pvecm status`,
  HA) are used with a less common corosync configuration. If node-a is lost for good, quorum needs
  `pvecm expected` by hand before anything else.
- **A smart plug (A2a):** a hard cut is an unclean shutdown; the plug is for power-on and for a
  node that does not answer, not for a normal shutdown. A plug switched from Home Assistant would
  reintroduce the node-a dependency.
- **Wake-on-LAN (A3b):** only wakes; it cannot switch off or reset, and servers from around 2010
  may not wake from every power state.
- **The power controller decides (A4c):** it becomes the one place every power action passes, so a
  fault in it stops both the energy switching and the wakes; holds need a time limit so a crashed
  caller cannot keep a node on.

## Spike needed?

No. Each leading option is a documented configuration or an owner-side change; the facts still
open (Open points) are questions about the hardware, not about what the software can do.

## Recommendation (confidence: medium)

1. **Quorum:** give node-a extra votes (3 of 5), so node-a alone has quorum after any reboot and
   only its side ever can (A1a, 58).
2. **Move the MQTT broker to the Pi,** next to the power controller, so power control of node-b and
   node-c does not depend on Home Assistant and node-a.
3. **One place decides power:** the power controller takes a source and a reason with every
   command, keeps holds with a time limit, and refuses "off" while a hold is active; Home Assistant
   and the orchestrator both ask it, and its log answers "where did this action come from" (A4c,
   53; 56 with the broker on the Pi).
4. **Power-on without the Pi:** Wake-on-LAN from the ISP router where the network cards allow it,
   IPMI by hand otherwise (A3b, 56*).
5. **node-a and the Pi:** a smart plug with "power on after power loss", switched from the ISP
   router or the plug's own app (A2a, 50); a KVM-over-IP device on node-a later, if a console from
   outside is worth the extra device.

Confidence is medium because A2 and A3 rest on hardware facts the owner confirms first.

## Open points

1. Do the nodes' network cards wake on LAN, and can the ISP router send it (A3b)?
2. Does the managed switch have PoE for the Pi (A2c), and what hardware is node-a (an ATX header,
   for A2b)?
3. Should the smart plugs be ones the ISP router switches itself (A2a)?
