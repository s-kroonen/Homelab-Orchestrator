# OR-121 spike findings: CrowdSec and Trivy on the Pi

Status: **partial**. Points 2, 4 (test decision and synthetic-log alert) and 5 are measured. Point 1
has idle numbers only; the parse run over about 30 minutes of real Traefik log, point 3 and the
alert from a real log line wait on the log route (see point 3).

Versions: `crowdsecurity/crowdsec:v1.8.3`, `aquasec/trivy:0.76.1` (the version `scripts/check`
pins). Everything runs as Docker Compose project `or121` from this folder, apart from the
production orchestrator stack. The Local API listens on `127.0.0.1:18080` only; a request to the
Pi's LAN address on that port gets no answer.

## Method notes

- **`docker stats` reports 0 B on this Pi.** The kernel boots with `cgroup_disable=memory` (the
  Raspberry Pi OS default), so there is no memory controller in `/sys/fs/cgroup/cgroup.controllers`.
  Turning it on needs a change to `cmdline.txt` and a reboot of the production Pi, which this spike
  does not do. Memory is measured instead as the summed PSS (and RSS) of every process in the
  container's cgroup, from `/proc/<pid>/smaps_rollup` (`sample.sh`).
- The same limit means **`mem_limit` / `deploy.resources.limits.memory` do nothing here**. A
  memory cap for CrowdSec or Trivy on this Pi needs the memory controller turned on first.
- Stop rule: `MemAvailable` below 500 MB (the owner's choice over `MemFree`, which drops as the page
  cache fills) or the orchestrator's `/healthz` failing. `sample.sh` checks both on every sample and
  stops the sampled container when either trips. It did not trip during the run.

Baseline before starting: MemAvailable 2070 MiB (MemFree 463 MiB, 3795 MiB total, swap unused);
orchestrator PSS 341 MiB; `/healthz` 200.

## 1. CrowdSec memory

```sh
docker compose up -d                    # DISABLE_ONLINE_API=true, COLLECTIONS=crowdsecurity/traefik
./sample.sh or121-crowdsec results/mem-idle.tsv   # every 10 s
```

| Phase | Samples | PSS min / avg / max | Lowest MemAvailable |
|---|---|---|---|
| Idle, `crowdsecurity/traefik` loaded (about 9 min) | 55 | 58 / 86 / 108 MiB | 1897 MiB |
| Parsing about 30 min of real Traefik log | open | open | open |

The collection pulls in `crowdsecurity/traefik-logs`, `base-http-scenarios`, `http-cve` and the
default `linux`, `sshd` and `whitelist-good-actors` collections.

Verdict (idle): fits easily, about 100 MiB next to an orchestrator of about 340 MiB.

## 2. Trivy image scan

Target: the orchestrator image (`homelab-orchestrator:dev`, 102 MB as a `docker save` tar), scanned
from the tar so Trivy needs no Docker socket. Empty cache, so the first run includes the
vulnerability database download.

```sh
docker save ghcr.io/s-kroonen/homelab-orchestrator:dev -o results/img/target.tar
docker volume create or121-trivy-cache
docker run -d --name or121-trivy -v or121-trivy-cache:/root/.cache -v "$PWD/results/img:/in:ro" \
  aquasec/trivy:0.76.1 image --input /in/target.tar --scanners vuln --format json \
  --output /root/.cache/report.json
./sample.sh or121-trivy results/mem-trivy.tsv 2   # every 2 s
```

| Run | Duration | Peak PSS | Notes |
|---|---|---|---|
| Cold (DB download + scan) | 197 s | 106 MiB | DB artefact 147.5 MiB from `mirror.gcr.io/aquasec/trivy-db:2`; download and unpack take about 163 s, the scan itself about 10 s |
| Warm (`--skip-db-update`) | 3.4 s | 114 MiB | sampled every 1 s |

The unpacked DB takes 1.8 GB of disk in the cache volume. Lowest MemAvailable during the cold run is
1894 MiB; `/healthz` stays 200. A 1 to 2 s sampling interval can miss a short peak, so the peaks are
a lower bound.

Verdict: fits. Memory is not the constraint; the 1.8 GB DB on the SD card and the daily DB refresh
(about 150 MiB download) are.

## 3. How the log reaches the Pi

Open. Traefik runs on node-a (the gateway). The orchestrator's existing Traefik API route returns
routers, services and middlewares, not access-log lines, so it cannot feed CrowdSec. Candidates:

| Method | Change on node-a | Behaviour when node-a is off |
|---|---|---|
| Pull: `ssh node-a tail -F access.log` into a file CrowdSec reads | access log on, a read-only key | the tail drops; it needs a supervisor to reconnect, and lines written while it is down are lost unless it resumes from an offset |
| Push: syslog from node-a (rsyslog `imfile` or a log shipper) to CrowdSec's own syslog data source on the Pi | access log on, a shipper | nothing to parse, so no alerts, and no error on the Pi; a queueing shipper resends after an outage |
| Agent on node-a, Local API on the Pi (CrowdSec's multi-server setup) | CrowdSec agent on node-a | node-a's alerts stop; the Local API and existing decisions stay up |

The third one departs from the owner's decision (log shipped to the Pi) and is listed for
completeness.

## 4. Local API, read the way the orchestrator would

```sh
docker exec or121-crowdsec cscli bouncers add or121-reader -o raw          # bouncer key
docker exec or121-crowdsec cscli machines add or121-reader --password "$PW" -f /dev/null
docker exec or121-crowdsec cscli decisions add --ip 10.0.99.99 --duration 1h --reason "OR-121 spike test"

curl -H "X-Api-Key: $KEY" http://127.0.0.1:18080/v1/decisions
curl -X POST http://127.0.0.1:18080/v1/watchers/login -H 'Content-Type: application/json' \
  -d '{"machine_id":"or121-reader","password":"'"$PW"'","scenarios":[]}'   # -> {"token","expire"}
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:18080/v1/alerts
```

Results:

- `GET /v1/decisions` with the bouncer key: 200 in 32 ms, a JSON list of
  `{id, origin, scenario, scope, type, value, duration}`. Example:
  `{"origin":"cscli","scenario":"OR-121 spike test","scope":"Ip","type":"ban","value":"10.0.99.99","duration":"59m59s"}`.
- `POST /v1/watchers/login`: returns a JWT valid for one hour (`expire`). The orchestrator must sign
  in again before it expires.
- `GET /v1/alerts` with the token: 200 in 5 ms. A decision made with `cscli` shows up as an alert as
  well (`kind`/origin `cscli`). Filters work as query parameters, e.g.
  `?scenario=crowdsecurity/http-probing`.
- The bouncer key does not read alerts (`GET /v1/alerts` with `X-Api-Key`: 401). Reading both needs
  both credentials: a bouncer key for decisions, a machine for alerts.
- Alert from a log line (synthetic log, example data): 40 lines in Traefik's common log format, 404s
  on 40 different paths from one address. All 40 parse (`crowdsecurity/traefik-logs`). From
  `10.0.50.5` all 40 are **whitelisted**: the default `crowdsecurity/whitelists` parser drops
  private ranges, so LAN clients never raise an alert. From `203.0.113.50` (RFC 5737 documentation
  range) `crowdsecurity/http-probing` fires after 11 events: one alert and a 4 h `ban` decision,
  both visible over the Local API within 10 s of writing the lines.
- Alert from a real log line: open.

Verdict: the Local API gives the orchestrator what it needs with two read credentials. The
private-range whitelist needs a decision: for traffic that reaches Traefik from the LAN, it has to
be narrowed or the orchestrator sees no LAN alerts.

## 5. Outbound connections

```sh
P=$(docker inspect -f '{{.State.Pid}}' or121-crowdsec)
sudo nsenter -t "$P" -n ss -tunH state established     # every 10 s: ss-log.sh
```

- **Steady state** (92 samples over 8 min, while running): no connection other than loopback.
- **Start-up** (fresh volumes, `ss` every 0.5 s for 40 s): TLS to two Cloudflare anycast addresses,
  the ones `hub-data.crowdsec.net` and `version.crowdsec.net` resolve to: the hub index and
  collection downloads, and the version check. No connection to the addresses of `api.crowdsec.net`
  (Central API).
- The log says `Communication with CrowdSec Central API disabled from configuration file`;
  `cscli capi status` reports no Central API configuration.

Verdict: as expected. Hub downloads (and a version check) at start-up only; no Central API.

## Clean-up

To do at the end of the spike: `docker compose down -v`, remove `or121-trivy-cache`,
`or121-probe-data`, `or121-probe-config`, the probe container, the pulled images, `results/`
(keys, the image tar, raw samples) and `logs/`.

## Follow-ups

- Turning on the memory cgroup on the Pi (`cgroup_enable=memory` in `cmdline.txt`, reboot) is
  needed before any container on it can have a memory limit.
- The Trivy DB (1.8 GB) on the Pi's SD card, or a node with more disk, is part of the where-to-run
  question (research doc, open question 2).
