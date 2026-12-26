# Stack research: build versus adopt

- **Concern**: C-? (build versus adopt; drivers: hardware, security, maintenance; the concern list of OR-120 is not written yet)
- **Issue**: OR-121
- **Date**: 2026-12-18
- **Question**: Which parts of the orchestrator do maintained open-source tools already do well, which of them should the orchestrator read as a source, and which parts stay its own?
- **Time-box**: 1 day (2026-12-18 to 2026-12-19)
- **Status**: open
- **Sources**: each project's own repository, read 2026-12-18 with a shallow git fetch (last commit, licence file, tags, README, docs): <https://github.com/crowdsecurity/crowdsec>, <https://github.com/wazuh/wazuh>, <https://github.com/wazuh/wazuh-documentation> (`source/quickstart.rst`), <https://github.com/OISF/suricata>, <https://github.com/fail2ban/fail2ban>, <https://github.com/aquasecurity/trivy>, <https://github.com/anchore/grype>, <https://github.com/google/osv-scanner>, <https://github.com/DependencyTrack/dependency-track>, <https://github.com/louislam/uptime-kuma>, <https://github.com/TwiN/gatus>, <https://github.com/prometheus/blackbox_exporter>, <https://github.com/crazy-max/diun>, <https://github.com/getwud/wud>, <https://github.com/gethomepage/homepage>, <https://github.com/homarr-labs/homarr>, <https://github.com/moghtech/komodo>, <https://github.com/louislam/dockge>, <https://github.com/n8n-io/n8n>, <https://github.com/node-red/node-red>, <https://github.com/netbox-community/netbox>, <https://github.com/netdata/netdata>, <https://github.com/henrygd/beszel>, <https://github.com/sablierapp/sablier>, <https://github.com/prometheus/prometheus>, <https://github.com/grafana/grafana>, <https://github.com/grafana/loki>, <https://github.com/ntop/ntopng>
- **Verified**: 2026-12-18. These tools are applications shipped as containers or binaries, not packages, so the primary check is the project's repository (table below). `scripts/verify-package` was run for the three also published to a registry: `npm n8n` exists, latest 2.50.16, licence "SEE LICENSE IN LICENSE.md", released 2026-12-18, 4 maintainers; `npm node-red` exists, latest 5.0.12, Apache-2.0, released 2026-12-18, 2 maintainers; `npm uptime-kuma` exists, latest 2.0.0-dev.0, MIT, released 2023-08-11 (the npm package is stale; the project ships as a container and its git tags reach 2.5.13)
- **Re-check by**: 2027-03-18

## Question

**Where this stands:** the weights are agreed and the options scored (2026-12-18). The owner
answered questions 1, 2, 3 and 5 on 2026-12-23, and moved CrowdSec from the Pi to the gateway VM on
2026-12-24 (the orchestrator is not essential, OR-152). The spike ran in part; the note stays open
until the layer research of OR-158 settles the rest.

The product goal (`docs/product/vision.md`) is to collect the state of a changing homelab, watch it
for faults and security events, and offer a few safe actions. The owner decided (OR-119) that threat
detection comes from an existing tool read as a source, and that the orchestrator is a collector,
not a source of truth. This note checks, capability by capability, whether a maintained tool does it
well enough to adopt or read, and what the orchestrator keeps doing itself.

## Previous version (remakes)

The prototype already follows "adopt and read": it reads Proxmox, PBS, Portainer, Traefik and
Traefik Manager, and a power manager over MQTT (see `specs/002-sources/spec.md`), and builds only
what links them: the service tree, health verdicts, wake on demand with backup-wake, the backup
queue, proxy hosts, alerts and the assistant with approvals. It has no security monitoring: no
intrusion detection, no CVE scanning, no certificate expiry, no update monitoring (OR-140).

## Options

Facts from each repository on 2026-12-18. "Arm" is whether the README mentions arm64, aarch64,
armv7 or Raspberry Pi; 0 means the README does not say, not that there are no arm builds.

| Tool | Capability | Licence (from its licence file) | Last commit | Latest release tag | Arm in README | Notes |
|---|---|---|---|---|---|---|
| CrowdSec | intrusion detection and prevention from logs, WAF | MIT | 2026-12-15 | v1.8.3 | 0 | Local API (`pkg/apiserver`); log sources include file, docker, journalctl, syslog, http, loki |
| Wazuh | SIEM and XDR with agents, vulnerability detection | dual: engine AGPL-3.0, shared libraries dual-licensed | 2026-12-17 | v5.0.0 | 0 | Quickstart: 4 vCPU, 8 GB RAM, 120 GB for 1 to 25 agents; x86_64 or ARM64 |
| Suricata | network IDS and IPS | GPL | 2026-12-17 | suricata-8.0.9 | 0 | Runs on the firewall, not the Pi (ASSUMPTION: available as a pfSense package; to verify in OR-138) |
| fail2ban | log-based banning | GPL | 2026-12-17 | 1.1.1 | 0 | One host at a time; no central API (ASSUMPTION) |
| Trivy | CVE scan of images, file systems, SBOM, misconfig | Apache-2.0 | 2026-12-18 | v0.77.0 | 0 | Has a server and client mode (`pkg/rpc`); already pinned in this repository's tools (`.tools/bin`) |
| Grype | CVE scan of images and SBOMs | Apache-2.0 | 2026-12-18 | v0.124.0 | 0 | Alternative to Trivy |
| OSV-Scanner | CVE scan of dependencies against OSV | Apache-2.0 | 2026-12-18 | v2.8.0 | 0 | Already pinned in this repository's tools |
| Dependency-Track | SBOM inventory and CVE tracking platform | Apache-2.0 | 2026-12-17 | 5.2.3 | 0 | A platform with its own server and database (ASSUMPTION: heavy for the Pi) |
| Uptime Kuma | uptime checks, certificate info, notifications | MIT | 2026-12-18 | 2.5.13 | 0 | Overlaps the orchestrator's health engine |
| Gatus | health checks incl. certificate expiry, alerting | Apache-2.0 | 2026-12-12 | v5.38.0 | 0 | Overlaps the health engine |
| Blackbox exporter | probe endpoints for Prometheus | Apache-2.0 | 2026-12-17 | v0.30.0 | 1 | Needs Prometheus |
| Diun | image update notifications | MIT | 2026-12-13 | v4.34.0 | 0 | Notifies only (webhook, ntfy, MQTT, mail and others); no read API found |
| What's Up Docker (WUD) | image update detection | MIT | 2026-12-18 | 9.10.1 | 0 | REST API with an OpenAPI file (`app/api/openapi.yaml`) |
| Homepage | dashboard of links and widgets | GPL | 2026-12-17 | v2.10.0 | 1 | Overlaps the dashboard |
| Homarr | dashboard of links and widgets | Apache-2.0 | 2026-12-18 | v2.16.0 | 0 | Overlaps the dashboard |
| Komodo | container and stack management | GPL | 2026-12-11 | v2.4.0 | 0 | Overlaps Portainer, already adopted |
| Dockge | compose stack management | MIT | 2026-10-23 | 1.5.0 | 1 | Overlaps Portainer |
| n8n | workflow automation | Sustainable Use License (fair-code, not OSI), `.ee.` files enterprise-only | 2026-12-18 | 2.50.16 (npm) | 0 | Not open source by the OSI definition |
| Node-RED | flow automation | Apache-2.0 | 2026-12-18 | 5.0.12 | 0 | Overlaps recovery and Home Assistant automations |
| NetBox | network source of truth, inventory | Apache-2.0 | 2026-12-18 | v4.7.7 | 0 | A source of truth by design, against the collector principle |
| Netdata | real-time metrics and alerts | GPL | 2026-12-18 | v2.13.1 | 0 | Possible metrics source |
| Beszel | lightweight server and Docker monitoring with agents | MIT | 2026-12-18 | v0.21.2 | 0 | "API access" per its README; possible metrics source |
| Sablier | start workloads on demand from a reverse proxy | AGPL-3.0 | 2026-12-10 | v1.22.1 | 2 | Providers: Docker, Swarm, Kubernetes, Podman, Proxmox LXC (by tag), systemd, Nomad, ECS. No Proxmox VMs, no node power |
| Prometheus, Grafana, Loki | metrics, dashboards, logs | Apache-2.0; AGPL-3.0; AGPL-3.0 | 2026-12-18 | v3.17.0; 13.4.0; v3.7.11 | 0 | A full observability stack; heavy for the Pi (ASSUMPTION) |
| ntopng | network traffic analysis | GPL | 2026-12-18 | 7.0 | 1 | Possible traffic source next to pfSense |

## Criteria and weights (agreed with the owner before scoring)

Agreed with the owner on 2026-12-18. OR-120 has not written the quality attributes yet, so the
sources are the vision and the owner's decisions.

| Key | Criterion | Weight | Source |
|---|---|---|---|
| Pi | Runs on the 4 GB Pi, or beside the stack, without taking the Pi's room | 3 | vision: constraints (hardware) |
| API | Has an API or event output the orchestrator can read | 3 | OR-119: tools are read as sources |
| Gap | Covers a capability the orchestrator lacks, instead of duplicating one it has | 3 | vision: collector principle |
| Mnt | Maintained (recent commits and releases) | 2 | standard: verify maintenance |
| Lic | Licence is open source and allows self-hosting | 2 | standard: licence check |
| Sec | Small attack surface and no data sent out by default | 2 | vision: security first |
| Eff | Effort to connect (a connector of moderate size) | 1 | maintenance: one maintainer |

## Scores

1 (poor) to 5 (good) per criterion; the weighted total is out of 80. Options are compared within one
capability, not across capabilities. A score that rests on an `ASSUMPTION` above is marked `*`;
those are the ones the spike or a later check can move. "Build" options score Mnt 3 (maintained by
one person, the owner).

**Intrusion detection**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| CrowdSec | 4* | 5 | 5 | 5 | 5 | 3* | 4 | **72** | Light engine with a Local API and the right log sources; data sharing and footprint unverified |
| fail2ban | 5 | 1* | 3 | 5 | 4 | 5 | 3 | 58 | Light, but per host and no central API to read |
| Wazuh | 1 | 3* | 5 | 5 | 4 | 3 | 2 | 53 | Needs 8 GB RAM for 1 to 25 agents; agents on every host |
| Suricata | 2* | 2* | 4 | 5 | 4 | 4 | 2 | 52 | Network IDS on the firewall, not on the Pi; logs rather than a query API |

**CVE scanning**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| Trivy | 4* | 4 | 5 | 5 | 5 | 4 | 5 | **72** | Images, OS packages and dependencies; JSON output and a server mode; already pinned here |
| Grype | 4* | 4 | 5 | 5 | 5 | 4 | 4 | 71 | Same scope; not yet used here |
| OSV-Scanner | 5 | 3 | 3* | 5 | 5 | 5 | 4 | 67 | Dependencies first; image scans less central (to verify) |
| Dependency-Track | 2* | 5 | 4 | 5 | 5 | 4 | 2 | 63 | A platform with its own server and database |

**Image updates**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| WUD | 4 | 5 | 5 | 5 | 5 | 4* | 4 | **74** | REST API with an OpenAPI file; needs access to the Docker hosts (to verify how) |
| Build on registry digests | 5 | 5 | 5 | 3 | 5 | 5 | 2 | 73 | No new process; the Portainer source knows every image; more code to write |
| Diun | 5 | 2 | 5 | 5 | 5 | 4* | 4 | 68 | Notifies only; the orchestrator would receive webhooks, not ask |

**Certificate expiry**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| Build a check kind | 5 | 5 | 5 | 3 | 5 | 5 | 4 | **75** | The health engine already makes a TLS connection to every route |
| Blackbox exporter | 4 | 3 | 3 | 5 | 5 | 5 | 2 | 62 | Needs Prometheus to be read |
| Gatus | 4 | 4* | 2 | 5 | 5 | 4 | 3 | 61 | Duplicates the health engine |
| Uptime Kuma | 4 | 2* | 2 | 5 | 5 | 4 | 2 | 54 | Duplicates the health engine; no documented REST API found |

**Wake on demand**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| Keep building | 5 | 5 | 5 | 3 | 5 | 5 | 5 | **76** | Covers VMs, node power and backup-wake, and exists |
| Sablier | 4 | 3 | 2 | 5 | 3 | 4 | 2 | 53 | Containers and Proxmox LXC only; AGPL |

**Metrics (later)**

| Option | Pi | API | Gap | Mnt | Lic | Sec | Eff | Total | Reason |
|---|---|---|---|---|---|---|---|---|---|
| Beszel | 5* | 4 | 4 | 5 | 5 | 4 | 3 | **70** | Lightweight, agents per host, API per its README |
| Netdata | 3* | 4* | 4 | 5 | 4 | 3* | 3 | 60 | Heavier; cloud features to check |
| Prometheus, Grafana, Loki | 2* | 5 | 4 | 5 | 4 | 4 | 1 | 60 | A full stack to run and keep |

Not scored: dashboards (Homepage, Homarr), inventory (NetBox), container management (Komodo,
Dockge) and automation (n8n, Node-RED). Each duplicates what the orchestrator is or already reads
(Gap 1), and NetBox is a source of truth by design.

## Toolability (dev-standard gates)

Not a language choice: the adopted tools run as their own processes and are reached over their
APIs. The connector for each is code in the orchestrator's own language and gets the usual gates.
Trivy and OSV-Scanner are already part of this repository's checks (`scripts/check`), so they are
known and pinned.

## Evidence

- CrowdSec reads log sources including files, Docker and journald, and has a Local API —
  repository `pkg/acquisition/modules`, `pkg/apiserver`, README, 2026-12-18 (high).
- Wazuh needs 4 vCPU, 8 GB RAM and 120 GB for 1 to 25 agents — `wazuh-documentation`
  `source/quickstart.rst`, 2026-12-18 (high). That is twice the Pi's RAM.
- Trivy scans container images, OS packages and dependencies for CVEs and has a client and server
  mode — README and `pkg/rpc`, 2026-12-18 (high).
- WUD exposes a REST API described in `app/api/openapi.yaml`; Diun only sends notifications —
  repositories, 2026-12-18 (high).
- Sablier wakes Docker, Podman, Proxmox LXC and others from a reverse proxy, and does not cover
  Proxmox VMs or powering on a node — README and `pkg/provider/`, 2026-12-18 (high).
- Gatus and Uptime Kuma check endpoints and certificate expiry with alerts — READMEs, 2026-12-18
  (high); the orchestrator's health engine already checks the same endpoints
  (`specs/003-health/spec.md`).
- n8n uses the Sustainable Use License with enterprise-only `.ee.` files — `LICENSE.md`, 2026-12-18
  (high).
- NetBox is a network source of truth — ASSUMPTION from its known purpose; its README was not quoted.
- CrowdSec pushes signals to its Central API and receives bad IPs from it by default: the shipped
  `config/config.yaml` sets `api.server.online_client` "to push signals and receive bad IPs".
  Without that block, or with `DISABLE_ONLINE_API=true` in its container, the engine logs
  "Communication with CrowdSec Central API disabled" and runs standalone — `config/config.yaml`,
  `cmd/crowdsec/serve.go`, `build/docker/docker_start.sh` at 78d381b, read 2026-12-23 (high).
- Proxmox reports pending OS updates of a node through its API — ASSUMPTION; the Proxmox
  documentation host is not reachable from this session, to check in OR-140.

## Evidence against the leading option

The leading option for threat detection is CrowdSec, read through its Local API. Against it:

- It detects from logs; what it sees depends on which logs reach it (Traefik's access log, SSH
  journals). Without its bouncers at Traefik or pfSense it reports, and blocks nothing.
- Its community blocklist needs signal sharing with the vendor's Central API, which is on by
  default; with sharing off (the owner's choice) the blocklist is lost and detection rests on the
  homelab's own logs.
- It is one more always-on process; on the Pi it competes with the orchestrator for memory
  (ASSUMPTION about its footprint; no measurement yet).
- Its Local API is built for its own bouncers and CLI; reading alerts and decisions from a third
  party needs a machine or bouncer credential (ASSUMPTION, to verify in its API documentation).

## Spike needed?

Yes, a small one, before the decision: run CrowdSec on the Pi beside the orchestrator with the
Central API off, feed it Traefik's access log shipped from the node that runs Traefik, and read its
alerts and decisions over the Local API. Measure its memory and that of a Trivy scan on the Pi, and
check that nothing leaves the Pi. Branch `spike/OR-121-crowdsec`, time-box half a day.

Results (partial, `spikes/crowdsec/FINDINGS.md` on the spike branch, 2026-12-23): CrowdSec v1.8.3
idles at 58 to 108 MiB PSS with the Traefik collection loaded; a Trivy 0.76.1 image scan peaks at
about 114 MiB, and its vulnerability database takes 1.8 GB of disk with a daily download of about
150 MiB. Alerts and decisions are readable over the Local API with a machine sign-in (a one-hour
token) and a bouncer key. With the Central API off, the only outbound connections are the hub
downloads and a version check at start. The default whitelist drops private addresses, so LAN
clients raise no alert. Memory limits do nothing on the Pi: Raspberry Pi OS boots without the memory
cgroup. Not measured: a parse of real Traefik log, because no log route to the Pi exists; with
CrowdSec on the gateway VM it reads the log locally.

## Recommendation (confidence: medium)

The scores back each pick below; the leader of every scored capability is the proposal. Two are
close and say so: image updates (WUD 74, building on registry digests 73) and CVE scanning (Trivy
72, Grype 71, decided by Trivy being pinned here already). Confidence is medium because CrowdSec's
lead rests on two unverified scores (Pi and Sec).

| Capability | Proposal | Why |
|---|---|---|
| Intrusion detection from logs | **Read CrowdSec as a source** (OR-137): on the gateway VM next to Traefik, Central API off, a bouncer at Traefik blocks | Lightweight engine with a Local API and the log sources the homelab has; Wazuh needs 8 GB RAM. The orchestrator reads alerts and decisions; the block lives in Traefik |
| Network IDS | **Read from pfSense** later (OR-138), e.g. Suricata there | Runs where the traffic is; to verify |
| CVE scanning | **Adopt Trivy** as the scanner, where it runs open (OR-156), results shown per service | Already pinned and trusted in this repository; scans images the Portainer source lists |
| Image updates | **Build on registry digests** (owner, 2026-12-23) | The orchestrator lists images through Portainer already; no extra container. WUD scored 74, digests 73 |
| OS updates on nodes | **Read from Proxmox** (existing source) | No new tool if the API has it (ASSUMPTION) |
| Certificate expiry | **Build** as a check kind | The health engine already connects to every route; a separate tool would duplicate it |
| Uptime and endpoint checks | **Keep building** | Core of the orchestrator; Gatus and Uptime Kuma duplicate it |
| Dashboards, inventory | **Keep building** | The orchestrator is the dashboard; NetBox is a source of truth by design |
| Container and backup management | **Keep reading** Portainer and PBS | Already adopted |
| Automation | **Keep building** recovery and approvals | n8n is not OSI open source; Node-RED duplicates recovery |
| Metrics | **Later**, Beszel or Netdata as a source | Not needed for the first security work |
| Wake on demand | **Keep building** | Sablier covers containers and LXC by tag, not VMs, node power or backup-wake |

What stays unique to the orchestrator: wake on demand across node power, guests and containers with
backup-wake and the shared queue; the service tree linking Proxmox, Portainer and Traefik; one place
for alerts across sources; the assistant with approvals; fine-grained grants (OR-139). No prototype
code is replaced by adopting; adopting avoids building intrusion detection, CVE databases and image
update tracking.

## Open questions

1. Data sent out: yes by default, and it can be switched off (Evidence). The owner's choice: off,
   no community blocklist (2026-12-23).
2. Where they run: CrowdSec on the gateway VM next to Traefik, reading its log locally, so protection
   does not depend on the orchestrator's Pi (owner, 2026-12-24; replaces "on the Pi" of
   2026-12-23). Trivy: open, with layer 4 (OR-156); scanning at build or pull time keeps its 1.8 GB
   database off the Pi.
3. Blocking: a CrowdSec bouncer at Traefik blocks; the orchestrator shows the decisions and alerts
   (owner, 2026-12-23). pfSense comes with OR-138.
4. The spike: run in part (Spike needed?). Open from it: the private-range whitelist, so LAN
   clients can raise alerts (OR-158).
5. Image updates: the orchestrator compares registry digests itself (owner, 2026-12-23).
