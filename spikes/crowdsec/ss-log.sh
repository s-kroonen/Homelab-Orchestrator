#!/usr/bin/env bash
# Logs the established TCP/UDP sockets of a container's network namespace every 10 s.
c=$1 out=$2
P=$(docker inspect -f '{{.State.Pid}}' "$c") || exit 1
while docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null | grep -q true; do
  sudo nsenter -t "$P" -n ss -tunH state established | awk -v t="$(date +%T)" '{print t, $1, $(NF-1), $NF}' >>"$out"
  sleep 10
done
