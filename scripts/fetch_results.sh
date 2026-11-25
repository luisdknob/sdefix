#!/usr/bin/env bash
# Pull a completed run directory, including logs and raw measurements.
set -euo pipefail
if [ "$#" -ne 4 ]; then
  echo "usage: $0 PROXMOX_SSH CT_ID CT_RUN_DIRECTORY EMPTY_LOCAL_DIRECTORY" >&2
  exit 2
fi
host=$1 vmid=$2 remote=$3 out=$4
case "$vmid" in ''|*[!0-9]*) exit 2;; esac
case "$remote" in ''|*[!a-zA-Z0-9_./-]*) exit 2;; esac
if [ -e "$out" ]; then
  echo "Choose a new result directory: $out" >&2
  exit 1
fi
parent=$(dirname "$out")
mkdir -p "$parent"
stage=$(mktemp -d "$parent/.sdefix-fetch.XXXXXX")
trap 'rm -rf "$stage"' EXIT
ssh -o BatchMode=yes -- "$host" "pct exec $vmid -- tar -C '$remote' -czf - ." |
  tar -xzf - -C "$stage"
test -f "$stage/complete" || { echo "Remote run has not completed" >&2; exit 1; }
mv "$stage" "$out"
