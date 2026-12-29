# Homelab stack: layers, baseline and target

The whole homelab stack, layer by layer: what runs today (the baseline), what the target is, and
what the orchestrator does in each layer. Epic OR-152; one story per layer. The repository is
public, so this file uses example names only (`node-a`, `*.example.lan`, `10.0.x.x`); the real
details are in the Jira stories. Security findings (what is exposed, which protection is missing)
are recorded only in Jira, because a list of weaknesses in a public repository is an attack map.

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
| 1. Network and edge | ISP router, pfSense firewalls, WAN, VLANs, DNS, DHCP, VPN, IDS/IPS on the firewall | OR-153 | described | open | open |
| 2. Ingress | Traefik on the gateway VM, Traefik Manager, routes, certificates, the maintenance middleware | OR-154 | in part | open | open |
| 3. Compute and power | Proxmox nodes and guests, node power, wake on demand | OR-155 | in part | open | open |
| 4. Containers and deployments | Docker hosts, Portainer, stacks, Git, registries, image updates and scans | OR-156 | in part | open | open |
| 5. Storage and backup | PBS, datastores, dumps, retention, off-site copies, restore tests | OR-157 | in part | open | open |
| 6. Security | detection and blocking, vulnerabilities, updates, identity, secrets | OR-158 | in part | open | open |
| 7. Observability | health, metrics, logs, uptime, alert channels, a watcher for the orchestrator | OR-159 | described | open | open |
| 8. Automation and access | recovery, Home Assistant, MQTT, users and assistants | OR-160 | described | open | open |
| 9. Management plane | the orchestrator, its host, its backup and its watcher | OR-161 | described | open | open |

## Decided so far

- **Intrusion detection** (layer 6): the CrowdSec engine runs on the gateway VM next to Traefik
  and reads Traefik's access log there; its Traefik bouncer blocks, keeps a local cache of decisions, and
  does not depend on the Pi. Signal sharing with CrowdSec's Central API is off. The orchestrator
  reads alerts and decisions over the Local API (OR-121, OR-137; spike `spike/OR-121-crowdsec`).
- **A sign-in in front of the admin interfaces** (layers 2 and 8, owner 2026-12-27): a small
  forward-auth service on the gateway VM next to Traefik, for requests from the internet only, with
  passkeys and a second factor. Which product is a research note with agreed weights, scored
  against the requirements of layer 8 (OR-160).
- **The orchestrator's data** (layer 9): one SQLite store, no local configuration files, an
  encrypted backup with everything and the master key kept apart (OR-124).

## Research plan

Every layer has a baseline (2026-12-29). The research points of the layers group into eight topics,
each one a research note in `docs/research/` with its weights agreed with the owner before scoring,
then a synthesis. Fixes that need no research are tracked in OR-164 (Jira only, because several of
them are security findings).

| Order | Topic | Question in short | Layers | Story |
|---|---|---|---|---|
| 1 | A. Power and quorum | Quorum with sleeping nodes, power control for node-a and the Pi, one place that decides power (Home Assistant and the orchestrator) | 3, 8 | OR-165 |
| 2 | B. Backup and off-site | TrueNAS off-site as a whole, a copy the home side cannot delete, the Pi's backup, what PBS does itself, restore tests | 5, 9 | OR-166 |
| 3 | C. Edge access | The sign-in product, the split by client address, CrowdSec and its bouncer, one place for routes | 2, 6, 8 | OR-167 |
| 4 | D. Build, scan, update, deploy | Images built in CI, scans of every running image, updates a person approves, stop on a critical finding, one deploy path | 4, 6 | OR-168 |
| 5 | E. Observability | Errors real users hit, logs and metrics with history, an outside alert channel, one event timeline with sources | 7, 8 | OR-169 |
| 6 | F. Network | Inbound failover, a management network, a view of what reaches what, firewall configuration backup | 1 | OR-170 |
| 7 | G. Isolation and secrets | Isolation per project, an inventory of keys, the management host | 6, 9 | OR-171 |
| 8 | H. Second site | The second orchestrator (a Home Assistant app or a VM), watching each other, packaging | 9 | OR-172 |
| 9 | Synthesis | What the orchestrator keeps per layer: the input for OR-120, OR-122, OR-117 and OR-126 | all | OR-173 |

**Why this order:**

- **A and B first:** they cover the faults that cost data or availability today. A backup run
  failed in the power chain, a reboot of node-a alone leaves its guests waiting for quorum, and the
  backups share a node with what they back up.
- **C next:** the sign-in is decided and its product is the open step; CrowdSec (OR-121) waits on
  the same routes.
- **D and E** answer the owner's largest time costs: builds and deploys, and finding faults.
- **F and G** change the network and the hosts, so they follow once the services on them are
  settled.
- **H** depends on the packaging question that OR-122 shares.
- **The synthesis comes last:** the orchestrator's remaining duties follow from A to H, and the
  backend research (OR-122) starts after it.

Each note keeps the method of OR-121 to OR-124: options, criteria with weights agreed first,
scores, evidence from the projects themselves (verified, dated), the case against the leader, and a
recommendation the owner decides on.

## Baseline per layer

Filled in from the owner's description, with example names.

### 1. Network and edge

Described by the owner on 2026-12-24 and 2026-12-26 (OR-153).

**Edge and firewalls**

- **ISP router:** one FRITZ!Box is the only device on the public address, a fixed IPv4 address. It
  forwards HTTP, HTTPS and the game ports to one pfSense firewall; the setup is double NAT.
- **pfSense:** three firewalls, one on each Proxmox node (node-a, node-b, node-c), in a
  high-availability group. Each has a WAN VLAN, a LAN VLAN and a sync VLAN through one managed
  switch. The sync carries both state (pfsync) and configuration (XMLRPC).
- **Failover:** the guest side has a CARP virtual address, so guest traffic moves to another pfSense
  when a node goes down. The WAN side has none: the FRITZ!Box caches ARP entries, so a moving
  virtual address breaks its forwards. Every port forward points at one pfSense, and **inbound
  traffic does not fail over**.
- **Installed:** a bare pfSense install, with the HA setup and the virtual address as the only
  changes; no packages yet (installing them is acceptable).

**Networks**

- **Home LAN** behind the FRITZ!Box: home devices, Home Assistant, the Proxmox nodes, the pfSense
  LAN addresses and the orchestrator's Pi. The FRITZ!Box gives out the addresses and answers DNS.
- **Guest network** behind pfSense: one network for every VM and LXC guest. pfSense gives out the
  addresses and answers DNS. A customer's guests get a VLAN of their own once they exist.
- **Between them:** the home LAN reaches nothing behind pfSense by default. A few hosts with static
  addresses (the orchestrator's Pi, Home Assistant, the Proxmox nodes) have static routes to the
  pfSense gateways, and pfSense allows only those addresses. The Proxmox interfaces and Home
  Assistant are reachable from the whole home LAN, behind their passwords.
- **IPv6:** on and used. The FRITZ!Box delegates a prefix to pfSense; some guests have no IPv6, or
  turn it off in older configurations.

**Ways in**

- **HTTPS** goes through Traefik on the gateway VM, the main way in for every service, Home
  Assistant and Portainer included. No other service is published on a port of its own.
- **Game server:** Minecraft (Java on 25565, Bedrock, voice chat ports over TCP and UDP) passes the
  FRITZ!Box and pfSense to a Velocity proxy.
- **VPN:** WireGuard on the FRITZ!Box and wg-easy on the gateway VM, for the owner only. Users reach
  services through Traefik, or a game port.
- **SSH:** on a non-standard port, opened only when needed, or over the VPN. The gateway VM holds the
  SSH hops.
- **Public DNS:** Cloudflare hosts the domain. Traefik gets Let's Encrypt certificates. There is no
  dynamic DNS: the address is fixed.

**Running it**

- **Updates:** pfSense is updated by hand in its web interface; nothing is automated.
- **Backup:** the orchestrator backs up the pfSense VMs to PBS as whole VMs, not yet on every node.
  There is no separate backup of the pfSense configuration.

**Points for the research**

1. **Inbound failover.** The forwards follow one pfSense because the FRITZ!Box caches ARP. Ways to
   look at: the ISP router as a modem only (bridge mode) with pfSense holding the public address,
   if the ISP allows it with a fixed address; a routed transfer network instead of a shared WAN
   segment; or accepting the gap and making it visible.
2. **Management on the home LAN.** The Proxmox and Home Assistant interfaces are open to every home
   device, behind a password only. Common practice is a management network of its own, or at least
   a second factor.
3. **The pfSense configuration backup.** A VM backup restores a whole firewall; a configuration
   backup (pfSense's own, or an export) restores the rules on a fresh install, and shows what
   changed between versions.
4. **pfSense updates** have no schedule and no watcher. The orchestrator can report a pending
   update (read only, within the "no infrastructure edits" principle).
5. **Dynamic DNS:** the owner wants it on the list; with a fixed address it matters only when the
   ISP changes the address.
6. **IPv6:** guests without IPv6 or with old configurations: decide whether IPv6 stays on everywhere
   or off where it adds nothing.
7. **The gateway VM** carries Traefik, the VPN and the SSH hops: one VM on one node. Its failover
   belongs to layers 2 and 3.
8. **Firewall failover and sleeping nodes.** node-a is the only node that is always on; node-b and
   node-c are off until woken, so failover between the firewalls depends on which nodes are awake.
9. **Old network entries.** The gateway VM sits in the home LAN and the guest network, with
   addresses left from a wider setup. No Kubernetes (k3s) cluster runs any more, but its entries
   remain (addresses, routes, a switched-off proxy route): a clean-up item.

### 2. Ingress

Read from the orchestrator's proxy inventory and described by the owner on 2026-12-26 (OR-154).

**What runs**

- **Traefik** on the gateway VM (node-a), with the file provider only: 98 routers, 33 middlewares,
  one configuration file per service. Some files mix routes the Traefik Manager writes with routes
  written by hand.
- **The Traefik Manager** runs as a container next to Traefik and writes file routes. The
  orchestrator reads and edits proxy hosts through it, and reads Traefik's access log through it.
- **Domains:** two own domains on Cloudflare (DNS only, no Cloudflare proxy) and one free dynamic
  DNS name (for Home Assistant). Every route has an HTTP router that redirects to HTTPS.
- **Certificates:** Let's Encrypt through the DNS challenge at Cloudflare, so Traefik holds a
  Cloudflare API token.
- **Failover backends:** a few routes fail over between a local backend and the second site, written
  by hand because the Traefik Manager's form gives every backend the same Host header.
- **The second site** is a soft backup: one bare-metal Debian host with a few small services, its own
  Portainer and a Pterodactyl Wings node. A second host there does that site's routing (Nginx Proxy
  Manager) and runs a Home Assistant; it is not part of the hosting.
- **The game proxy:** Velocity runs as a Pterodactyl server on the main Wings node in the guest
  network; pfSense forwards the game ports to that node.
- **Switched off:** routes for the removed Kubernetes cluster, a single sign-on service the owner
  tried and dropped, and a few test apps.

**Middlewares**

- **HSTS** headers, written once per service rather than shared.
- **Maintenance pages** (the orchestrator's `errors` middleware on 502 to 504) on nearly every
  route, one per service.

**Points for the research**

1. **Access to management interfaces:** which interfaces are reachable from where, and what stands
   in front of them. The findings are in OR-154 and OR-158 (private), not here.
2. **One place for routes.** Hand-written and Traefik Manager files live side by side, and the
   orchestrator also edits routes through the Traefik Manager: three ways to change one proxy.
3. **Shared middlewares.** One HSTS and security-headers middleware for all routes, instead of
   one copy per service.
4. **The maintenance middleware puts the orchestrator in the error path.** It only answers when a
   backend already fails (502 to 504), so a healthy route never depends on it; when the
   orchestrator is down, a visitor sees Traefik's own error instead of the maintenance page. This
   fits the principle, and the research confirms it.
5. **Uptime Kuma already runs.** It belongs to layer 7, next to the orchestrator's own checks.
6. **The gateway VM** is one VM on the one always-on node; its disk and failover belong to layer 3.
7. **Single sign-on:** tried and dropped as not needed; worth opening again with the users and
   roles of OR-139 and the access question of point 1.
8. **Game server failover:** the game ports reach one Wings node; a second node in the same network
   could host the same servers.
9. **The second site** runs its own proxy (Nginx Proxy Manager) next to Traefik here: two proxy
   products, and the orchestrator reads only one of them.

### 3. Compute and power

Read from the orchestrator on 2026-12-26 and described by the owner on 2026-12-27 (OR-155).

- **Nodes:** one Proxmox VE cluster of three nodes. node-a is always on (4 cores, Proxmox VE 8.4,
  its memory about 92 % used); node-b and node-c (12 cores and about 90 GB each, server hardware
  from around 2010) sleep to save power and are woken on demand. A migration that gives node-a more
  storage and memory is planned, not soon.
- **Power:** the owner's own power controller runs on the Pi next to the orchestrator and switches
  node-b and node-c over their management controllers (IPMI). With the Pi down, the IPMI
  interfaces are used by hand. node-a and the Pi have no remote power control at all.
- **Updates:** an Ansible playbook on a cron job on the Pi.
- **node-a, always on:** the core: a pfSense, the gateway VM (Traefik, VPN, SSH hops), the Docker
  host with Portainer, Home Assistant and a network controller VM.
- **node-c, woken on demand:** storage (TrueNAS), a second pfSense, the game servers (Pterodactyl
  Wings with Velocity), Nextcloud, mail, Jellyfin and a DNS filter.
- **node-b, woken on demand:** the third pfSense and about fifteen guests of a Kubernetes (k3s)
  test cluster, still present and not used.
- **Boot order** is set per guest, the firewall first; the orchestrator shows it read-only.
- **Wake on demand:** the orchestrator wakes a node and its guests when a visitor hits a sleeping
  service (the maintenance middleware) or a backup needs it.

**Points for the research**

1. **Power depends on the Pi.** The power controller and the orchestrator share the Pi, so with
   the Pi down no node can be powered on or off remotely. A way to power on without the Pi (the
   IPMI interface itself, Wake-on-LAN from the ISP router) keeps that path open.
2. **Wake on demand: keep, or let another tool do it.** The niche check of OR-152: which part of
   waking (node power, guests, containers) another tool or Proxmox itself can take over.
3. **Services on a sleeping node.** Mail and storage live on node-c, which sleeps: a sender's mail
   server retries while the node wakes, and a share is gone while it sleeps. Which services belong
   on the always-on node is a placement question.
4. **node-a's memory is nearly full;** placement and node sizing go together.
5. **No failover between nodes for the core:** the gateway VM, the Docker host and Home Assistant
   run only on node-a.
6. **Quorum with sleeping nodes.** A three-node cluster with two nodes asleep has one vote of three,
   and no extra votes are set (owner, 2026-12-28). Without quorum, Proxmox keeps running guests
   but does not start one or change settings: after a reboot or power cut of node-a alone, its
   guests (the firewall, the gateway) wait for another node. Options to research: extra votes for
   node-a, a quorum device (for example on the Pi), or another cluster layout.
7. **Remote recovery.** When a node is unreachable or down, getting it back needs the VPN; the VPN
   on the ISP router stays up when node-a is down, the one on the gateway VM does not.
8. **Power control gaps:** node-a and the Pi cannot be powered on remotely, and with the Pi down
   the other nodes take more steps by hand. Common options: a smart plug or switched power strip
   with "power on after power loss" set in the BIOS, or a remote console device.
9. **Updates run from the Pi.** The playbook's results are not visible anywhere; the orchestrator
   can read and show them, or a pending update (read only).
10. **The unused k3s test guests on node-b:** a clean-up item, with the old network entries of
    layer 1.
11. **Old hardware:** node-b and node-c are around 2010; their power use and age feed the planned
    migration.

The owner's pain points (2026-12-27): getting a node back when it is unreachable (VPN first),
the Proxmox interfaces on the home LAN, and power control when the Pi is down.

### 4. Containers and deployments

Read from the orchestrator's Portainer source on 2026-12-27 and described by the owner on 2026-12-28 (OR-156).

- **Portainer** runs on the Docker host VM on node-a and manages four environments: that Docker
  host, the gateway VM (through an agent), a media VM and an LLM VM; the last two show as down
  while their node sleeps. The second site has a Portainer of its own.
- **Stacks on the Docker host:** 19, of which 9 run (the personal site, the bingo apps in a main
  and a dev version, a project site, a database with its admin page, Uptime Kuma, a speed test).
  10 are stopped: old projects and proofs of concept.
- **From Git:** most stacks deploy from the owner's GitHub repositories (and a team's), one branch
  per stack, some on a feature branch. A few redeploy themselves on a push (Portainer's webhook and
  automatic update).
- **Built on the host:** most stacks build their image on the Docker host from source; there is no
  own registry and no build pipeline that produces images. The orchestrator's own image comes from
  GitHub's registry.
- **On the gateway VM:** Traefik with the Traefik Manager and a certificate exporter, the password
  manager and the VPN run as compose projects Portainer only sees, not manages. An old Nginx Proxy
  Manager stack sits there, stopped.
- **Health checks:** some containers declare one, most do not.
- **Settings and secrets** of a stack live in Portainer, as its environment variables.
- **Updates:** the gateway VM's containers (Traefik, the password manager, the VPN) are updated by
  hand; the Ansible playbook on the Pi updates some images, started by hand on purpose, so no
  version goes in before it is known to be stable. Portainer's stacks get no image updates.
- **Game servers:** the Pterodactyl panel and a Wings node run on the game VM; a remote Wings node
  (not yet read by the orchestrator) runs elsewhere.
- **The LLM VM** on node-b has a GPU and runs Open WebUI and tests; nothing in production.
- **Stopped stacks stay:** they hold old projects that are not backed up or hosted anywhere else.
- **Deploys:** Portainer (by hand, webhook or automatic update) and the orchestrator's deploy
  pipeline both deploy stacks.

**The owner's direction** (2026-12-28):

- Images are built outside the host; building every image in Portainer from GitHub source is what
  old projects do, and the projects change to the new way later.
- Image updates come to every stack, with a person choosing when a version goes in.
- The shared database stack and Uptime Kuma go; each project keeps its own database in its stack,
  which isolates them better but runs more databases.

**The owner's pain points:** waiting for builds and deploys, deploying a new service, and fixing an
old one.

**Points for the research**

1. **Two ways to run containers:** Portainer-managed stacks from Git on the Docker host, and
   hand-made compose projects on the gateway VM that nothing deploys.
2. **Images built on the production host:** the common pattern builds and scans an image in CI
   (GitHub Actions to a registry such as GitHub's), so the host only pulls. This is where image
   scanning with Trivy fits (OR-121) and where image updates by registry digest come from.
3. **Two deploy paths:** Portainer's own triggers and the orchestrator's pipeline; the niche check
   decides which one stays and what the other only reads.
4. **Ten stopped stacks** hold old projects with no other copy: they need a backup (layer 5) before
   they can ever be removed.
5. **Health checks** in every container that serves something, so Portainer, Docker and the
   orchestrator see a hung container (the pain point of layer 7).
6. **Where secrets live** is part of layer 6.
7. **Image updates with a person deciding:** the orchestrator shows a new image (by registry digest,
   OR-121) and its changes, and a person starts the update; the same for the gateway VM's
   containers, which today only Ansible touches.
8. **The remote Wings node** is a source the orchestrator does not read yet (Pterodactyl, OR-88).

### 5. Storage and backup

Read from the orchestrator and described by the owner on 2026-12-28 (OR-157).

- **PBS** runs as a guest in the guest network; its datastore lives on the TrueNAS VM on node-c,
  a node that sleeps.
- **Nightly backups** by the orchestrator, from about 02:00 to 04:00 UTC: the Docker host, the
  gateway VM, Home Assistant, the pfSense on node-a, the game VM, mail and a game server node. Each
  run wakes node-c's storage first; every recent snapshot verified.
- **Cleanup:** a prune policy runs before the daily backups, with garbage collection about every
  20 hours.
- **Dumps:** one service has a database dump set up (no schedule, last in November); the other
  databases are covered only by the whole-VM backup of their host. One project runs its own backup
  container next to its database.
- **Old projects:** the stopped stacks of layer 4 sit on the Docker host, so its nightly VM backup
  holds them.
- **TrueNAS** holds a backup of the Nextcloud data, the Jellyfin media and personal SMB and NFS
  shares (personal backups and content). Its disks are in RAID and survive one failed drive; TrueNAS
  itself has no backup yet.
- **Left out on purpose:** guests whose data lives on TrueNAS are not backed up as a whole, so the
  data does not take space twice. The orchestrator has no backup record for the Nextcloud VM,
  whose two disks the owner expects in its guest backup: to check whether a Proxmox job outside
  the orchestrator backs it up.
- **Restores** with PBS work (the owner's experience).

**The owner's target** (2026-12-28): every backup lands on TrueNAS, and TrueNAS goes off-site as a
whole, to the remote backup at the second site.

**The owner's pain point:** managing the TrueNAS stores, and sharing data without giving more
access than needed.

**Points for the research**

1. **Backups sit next to what they back up.** The datastore is on node-c, which also runs guests
   that are backed up to it; a fault on node-c or its disks takes both. RAID covers a failed
   drive, not a deletion, ransomware or a lost node. The owner's target (TrueNAS off-site as a whole)
   answers it; how is open: ZFS replication to the second site, a PBS sync job to a PBS there, or
   both. Common practice is a copy the home side cannot delete (pulled from the far side, or
   immutable snapshots).
2. **A backup depends on a chain of systems:** the Pi's power controller, the MQTT broker on Home
   Assistant, node-c and its storage VM, then PBS. On 2026-12-28 the run stopped because the power
   controller could not reach the broker: no backup that night, the last good ones untouched.
3. **What PBS can do itself:** schedules, verification, pruning and garbage collection are PBS
   features; the niche check of OR-152 decides what the orchestrator keeps (wake for a backup, the
   health gate before it) and what it only reads.
4. **Not in a backup:** several guests have no backup policy (storage, cloud, media, the DNS
   filter, the network controller, the LLM VM, the other pfSense firewalls), and the orchestrator's
   own data on the Pi (OR-75).
5. **Restore tests:** verification checks a snapshot's integrity, not that it boots and works;
   restores by hand work, and a scheduled test restore is the common next step.
6. **Shares and access:** who reaches which TrueNAS share, and with which rights, is the owner's
   chore; it belongs with users and roles (OR-139) and the sign-in of layer 8.

### 6. Security

Described by the owner on 2026-12-28 (OR-158). Findings about exposure and protection are in
OR-158 only (see the rule at the top of this file).

- **Secrets are spread on purpose:** personal keys and passwords are on the owner's machines or in
  the password manager; admin and API keys are not stored, only held by the service that uses
  them, and a lost one is replaced; the Ansible secrets sit on the Pi in secure storage. Keys and
  API keys are split per use.
- **The Cloudflare token** is limited to one domain.
- **Updates:** guest operating systems update through the Ansible playbook, with a manual flag.
- **Decided:** CrowdSec on the gateway VM (OR-121, OR-137) and a sign-in in front of the admin
  interfaces (OR-160).

**The owner's requirements** (2026-12-28):

1. **Insight into requests:** who asks for what, and what gets blocked; blocking itself is not in
   place yet (CrowdSec covers it).
2. **Which systems can reach each other:** a view of the paths between networks, hosts and
   services, read from pfSense and the hosts (OR-138), without editing firewall rules.
3. **An inventory of keys and API keys:** what each one is, where it is used, who issued it and
   when; names and places, never values.
4. **How isolated the setup is:** when one project is compromised, what else it reaches (shared
   Docker host, shared networks, shared databases).
5. **Active vulnerability monitoring of every service,** custom projects on Portainer included:
   a scan of every running image and its dependencies, a notification on a finding, and per
   service a policy that can stop it until it is patched.

**Points for the research**

1. **Scanning running images and custom code:** Trivy on every image the Docker hosts run, an SBOM
   per custom project, and dependency alerts in the GitHub repositories; the orchestrator shows the
   findings per service.
2. **Stop on a critical finding** is an automatic action under the per-service automation of
   OR-119: notify only, or stop the stack until a person starts it again.
3. **A secrets inventory:** the password manager, a dedicated secrets tool, or the orchestrator's
   own list of the credentials it knows.
4. **Isolation per project:** one Docker network per stack, no shared database, and which projects
   share a host.
5. **Two-factor sign-in** on each admin interface: which have it today is to confirm.

### 7. Observability

**The owner's pain points** (2026-12-26, OR-159): these cost the most time, so they set the target
of this layer.

- **Finding faults:** working out why a service is down or a page freezes. A page that hangs
  rather than fails passes a plain up/down check, so checks need response times and timeouts.
- **Usage and traffic per user:** the access log shows addresses, not people.

**Baseline** (owner, 2026-12-29):

- **Alerts** reach the owner through Home Assistant and the orchestrator's dashboard. Mail alerts
  are set up, but the mail server is a guest on a sleeping node, so they do not go out.
- **Logs** stay per container and are read only once a bug shows.
- **Metrics** exist only in Proxmox and Portainer, with little history and no way to compare.
- **Uptime:** the orchestrator's health checks, and Uptime Kuma (to be dropped, layer 4).
- **The orchestrator's watcher:** Home Assistant notifies when the Pi stops. Planned: a second
  orchestrator on the off-site server, each one watching the other.
- **Fault hunting** is easier with the orchestrator, but its history is not clear.

**The owner's requirement:** see the faults real users hit, not only the ones a check finds: a
500 error, a database that is gone, a page or a button that does not work.

**Points for the research**

1. **Errors from real traffic:** Traefik's access log, which the orchestrator already reads, holds
   the status of every request; counting 5xx per service and alerting on a rise needs no new
   system.
2. **Errors inside the apps:** a broken button often answers 200 and fails in the browser or the
   backend. Error tracking in the custom projects (a self-hosted, Sentry-compatible service such as
   GlitchTip, to research) catches those, and the orchestrator links them to the service.
3. **Alert channels that do not depend on the homelab:** mail goes through a guest that sleeps, and
   Home Assistant carries both alerts and the power controller's MQTT broker. Common practice is one
   channel outside the homelab (a push service or an outside mail relay) and an outside heartbeat
   that warns when the watcher itself goes quiet.
4. **Logs with history:** central logs (Loki, VictoriaLogs or similar, to research) on a node that is
   always on, kept for days, searchable from the orchestrator per service.
5. **Metrics with history:** a light collector (Beszel, Netdata, Prometheus-style, to research)
   for CPU, memory, disk and response times, so "slower than last week" shows.
6. **Fault history in the orchestrator:** its health history per service as a timeline, next to the
   wakes, deploys and backups that happened at the same time.
7. **Two orchestrators watching each other** (home and off-site): each reads the other's status,
   and neither is needed for the other's services to run.

### 8. Automation and access

**The owner's pain points** (2026-12-26, OR-160):

- **Debugging over SSH** takes two hops and keys; acceptable for the most part.
- **Who reaches what:** user apps stay public so friends and family need no VPN. Admin interfaces
  are used by the owner only; how they are reached is decided with OR-158.

**Requirements for a sign-in in front of the admin interfaces** (owner, 2026-12-27):

- It runs next to Traefik on the gateway VM, not in the orchestrator, so it works when the
  orchestrator is down.
- It applies to requests from the internet only; at home and over the VPN each interface keeps its
  own login.
- A site to sign in to, preferred over the VPN, with passkeys and a second factor.
- No lock-out when a device is lost: several passkeys, a code app as backup, recovery codes.
- Sign-in from a friend's computer without leaving anything on it (a passkey on the phone through
  a QR code, or a code).
- Access for a friend to one project, given and taken back in the sign-in service, without sharing
  an app's admin password.
- Candidates to research: Authelia, Authentik and others; whether the orchestrator's users of
  OR-139 sign in through the same service.

Decided (2026-12-27): a small service on the gateway VM; the product follows from that research.

**Baseline** (owner, 2026-12-29):

- **Automatic recovery:** the orchestrator restarts only what a service's own setting allows, and
  today only as part of a wake or a backup.
- **Home Assistant** monitors, and switches the servers on and off for energy: by electricity price
  and by the house's load. That comes on top of the orchestrator's wakes.
- **Users:** family and friends use the media server and some game servers. The cloud storage may
  go to the family; the owner is not sure it stays. The projects are the owner's own.
- **Assistants** call the orchestrator without a block per call; the approval of a dangerous action
  waits in the orchestrator, on purpose.

**The owner's pain point:** seeing where an action came from: Home Assistant, the orchestrator, a
switch by hand or another trigger.

**Points for the research**

1. **Two systems switch power.** Home Assistant (price, load) and the orchestrator (wakes, backups)
   both turn servers on and off, and neither knows why the other did. Common practice is one
   place that decides, with the others asking it: Home Assistant asks the orchestrator, or the
   orchestrator reads Home Assistant's plan and holds a node on while a backup or a visitor needs
   it. The owner wants them integrated more.
2. **Where an action came from:** one timeline of power and service events with their source, read
   from the orchestrator's audit, Home Assistant's logbook, Proxmox's task log and the power
   controller, so a node that went off shows who turned it off and why (with layer 7, point 6).
3. **Accounts for family and friends:** few users and few apps today; the sign-in service of this
   layer and the roles of OR-139 decide whether they get one account for everything.

The rest of the baseline is open.

### 9. Management plane

Described by the owner on 2026-12-29 (OR-161).

- **The Pi** (4 GB) boots and stores its data on an SD card, on a plain power supply (no UPS). It is
  backed up by hand only.
- **It runs the management tools:** the orchestrator, the power controller, the Ansible playbooks
  and the SSH access to the gateway VM, plus a 3D-printer server (OctoPrint) for local use only.
- **Reach:** it sits on the home LAN; from outside, only the orchestrator's HTTPS answers.
- **Its data:** one SQLite store with an encrypted backup, the master key kept apart (OR-124).
- **The second orchestrator** is open: the off-site Pi runs Home Assistant OS, so an orchestrator
  packaged as a Home Assistant app could run there, or a VM on the off-site Debian host could.

**Points for the research**

1. **SD card and no UPS:** a power cut or a worn card can corrupt the store. An SSD to boot from
   and a small UPS for the Pi are the common answer, with the store's backup as the way back.
2. **The Pi's backup** goes to a TrueNAS store (owner's target), and with TrueNAS off-site. TrueNAS
   sleeps on node-c, so the backup has to wake it, as the PBS backups do.
3. **One host for every management role:** power control, updates, the orchestrator and SSH access
   share the Pi. Whether they stay together, and what else may run on that host, is part of the
   research; the details are in OR-158.
4. **The second orchestrator:** a Home Assistant app on the off-site Pi, or a VM on the off-site
   host. Either is one machine at that site, which is enough for a watcher: its job is to watch the
   home site and be watched by it, not to keep anything running (the principle of this file).
5. **The orchestrator's remaining duties** follow from the niche checks of layers 1 to 8: the
   input for the backend choice (OR-122) and the domain model (OR-117).
