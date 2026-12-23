#!/usr/bin/env bash
# Samples a container's memory every 10 s as the summed PSS and RSS of the processes in its
# cgroup (the Pi boots with cgroup_disable=memory, so docker stats reports 0 B).
# Guards: stops the sampled container when MemAvailable < 500 MB or the orchestrator's
# /healthz fails. Usage: sample.sh <container> <out.tsv> [interval]
set -u
c=$1 out=$2 iv=${3:-10}
id=$(docker inspect -f '{{.Id}}' "$c") || exit 1
cg=/sys/fs/cgroup/system.slice/docker-$id.scope/cgroup.procs
printf 'time\tpss_mib\trss_mib\tmemavail_mib\thealthz\n' >"$out"
while docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null | grep -q true; do
  read -r pss rss < <(sudo sh -c "for p in \$(cat $cg); do cat /proc/\$p/smaps_rollup 2>/dev/null; done" \
    | awk '/^Pss:/{p+=$2} /^Rss:/{r+=$2} END{printf "%.1f %.1f\n", p/1024, r/1024}')
  avail=$(awk '/MemAvailable/{printf "%d", $2/1024}' /proc/meminfo)
  hz=$(curl -fsS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8080/healthz || echo FAIL)
  printf '%s\t%s\t%s\t%s\t%s\n' "$(date +%T)" "$pss" "$rss" "$avail" "$hz" >>"$out"
  if [ "$avail" -lt 500 ] || [ "$hz" != 200 ]; then
    echo "GUARD TRIPPED: memavail=$avail healthz=$hz; stopping $c" | tee -a "$out"
    docker stop "$c" >/dev/null; exit 2
  fi
  sleep "$iv"
done
