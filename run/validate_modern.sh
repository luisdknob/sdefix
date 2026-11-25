#!/usr/bin/env bash
# Run the port's checks serially in a dedicated Mininet guest.
set -euo pipefail
out=${1:?Usage: validate_modern.sh NEW_OUTPUT_DIRECTORY}
mkdir "$out"
out=$(cd "$out" && pwd)
cd "$(dirname "$0")/.."
mkdir "$out/db"

mongod --bind_ip 127.0.0.1 --dbpath "$out/db" --logpath "$out/mongo.log" \
  --pidfilepath "$out/mongo.pid" --fork
trap 'kill -TERM "$(cat "$out/mongo.pid")" 2>/dev/null || true' EXIT

failed=0
run() {
  local name=$1 script=$2 rc=0
  shift 2
  printf '%s\t%s\n' "$name" 'running' | tee -a "$out/status.tsv"
  python3 -u "run/$script" --outdir "$out/$name" "$@" >"$out/$name.log" 2>&1 || rc=$?
  if [[ $rc == 0 && ! -f "$out/$name/complete" ]]; then rc=1; fi
  printf '%s\t%s\n' "$name" "$rc" | tee -a "$out/status.tsv"
  if (( rc )); then
    failed=1
    tail -n 18 "$out/$name.log"
  fi
  [[ -z "$(ovs-vsctl list-br)" ]]
}

run smoke-cycle run_smoke_cycle.py
run smoke-bap run_smoke_bap.py
run e1a run_e1a.py --hosts-per-edge 2 --rules 1,2,8 --reps 3 --variant all --traffic-secs 15
run e1a-methods run_e1a_methods.py --hosts-per-edge 2 --rates 128,4096 --reps 3 --traffic-secs 15
run e2a run_e2a.py --hosts-per-edge 2 --reps 5 --confirm
run e2b run_e2b.py --distributed --hosts-per-edge 6 --traffic-secs 15 --seed 1
run e1b-100 run_e1b.py --hosts-per-edge 8 --elephant-mbps 100 \
  --rates 4096,65536 --reps 5 --window 15 --traffic-margin 10
run e1c run_e1c.py --hosts-per-edge 2 --rates 128,4096 --window 10 --query-secs 5
exit "$failed"
