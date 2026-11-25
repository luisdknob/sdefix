# Tutorial for the OS-Ken port

## 1. Prepare a dedicated Linux guest

Use Debian 13 x86-64 in a VM or an LXC guest with nesting enabled and access to the Open vSwitch kernel datapath. On Proxmox, load the `openvswitch` module on the host before provisioning the guest. The validated LXC used four vCPUs and 4 GiB of RAM. Run the commands below as root inside the guest, from a checkout of the `os-ken` branch or an extracted source archive.

```sh
bash run/provision_debian13.sh
export PATH="$PWD/.venv/bin:$PWD/.tools/bin:$PATH"
mkdir -p results/runs
ovs-vsctl --version
mn --version
mongod --version
```

The provisioning script installs Mininet, Open vSwitch, iperf 2 and tcpdump from Debian. It installs OS-Ken and the other pinned Python dependencies in `.venv/`, checks the MongoDB archive checksum, and builds sflowtool from a pinned commit. The last two programs are installed under `.tools/`.

The controller uses OpenFlow 1.0 with a loopback interface for topology discovery, statistics and rule submission. The runners start and stop OS-Ken and create their own Mininet topology. Keep the guest free of other Mininet bridges and processes using TCP ports 6653, 8080 or 27017, or UDP port 6343. Run the checks serially in the guest.

## 2. Run the validation suite

```sh
run_dir="results/runs/validation-$(date -u +%Y%m%dT%H%M%SZ)"
bash run/validate_modern.sh "$run_dir"
cat "$run_dir/status.tsv"
```

The suite starts a fresh MongoDB instance inside the run directory and stops it on exit. It runs the two smoke tests and exercises all five experiments. A final status of `0` and a `complete` file indicate that a runner finished. Each run records its arguments and writes its own measurements and logs. The [experiment index](results/README.md) describes the measurements.

## 3. Run individual experiments

For individual runs, start a dedicated loopback MongoDB instance from the same shell. The runners clear test collections in the `sdefix` database.

```sh
trial=$(mktemp -d "$PWD/results/runs/manual.XXXXXX")
mkdir "$trial/db"
mongod --bind_ip 127.0.0.1 --dbpath "$trial/db" \
  --logpath "$trial/mongo.log" --pidfilepath "$trial/mongo.pid" --fork
trap 'kill -TERM "$(cat "$trial/mongo.pid")" 2>/dev/null || true' EXIT

python3 run/run_smoke_cycle.py --outdir "$trial/smoke-cycle"
python3 run/run_smoke_bap.py --outdir "$trial/smoke-bap"
```

Run the commands you need below, using a fresh output directory for each invocation.

```sh
# NOMS E1.a: fixed-collection index benchmark and paired method timings
python3 run/run_e1a.py --hosts-per-edge 2 --rules 1,2,8 --reps 3 \
  --variant all --traffic-secs 15 --outdir "$trial/e1a"
python3 run/run_e1a_methods.py --hosts-per-edge 2 --rates 128,4096 \
  --reps 3 --traffic-secs 15 --outdir "$trial/e1a-methods"

# NOMS E1.b: eight target flows at 100 Mbps per flow
python3 run/run_e1b.py --hosts-per-edge 8 --elephant-mbps 100 \
  --rates 4096,65536 --reps 5 --window 15 --traffic-margin 10 \
  --outdir "$trial/e1b-100"

# NOMS E1.c: sFlow payload volume and process resources
python3 run/run_e1c.py --hosts-per-edge 2 --rates 128,4096 \
  --window 10 --query-secs 5 --outdir "$trial/e1c"

# ISCC E2.a: phase timing and switch readback
python3 run/run_e2a.py --hosts-per-edge 2 --reps 5 --confirm \
  --outdir "$trial/e2a"

# ISCC E2.b: paired baseline and BAP runs with 176 UDP flows
python3 run/run_e2b.py --distributed --hosts-per-edge 6 \
  --traffic-secs 15 --seed 1 --outdir "$trial/e2b"
```

For E1.b, each target flow traverses four switches. The runner verifies the configured sampling denominator against the sample records, checks for UDP drops at the collector socket, and logs the expected and reconstructed paths in `e1b-paths.jsonl`. Read `e1b-repetitions.csv` for the per-window counts. With sparse sampling, the result depends on how many packets arrive during the window and how many switches sample each flow.

For E2.a, switch readback is measured separately from rule submission in `e2a-repetitions.csv`. For E2.b, use `e2b-paths.json` to inspect route changes, `e2b-traffic-peak.csv` for switch peaks, and the iperf receiver logs to verify UDP delivery. Timings and peaks depend on the host and workload.

## 4. Open the snapshot viewer

After E2.b or the BAP smoke test, export the saved snapshot while the manually started MongoDB instance is still running.

```sh
python3 code/export_ui.py ui/data
```

Copy `ui/` with its generated `data/` directory to your workstation. From the parent of `ui/`, run:

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory ui
```

Open `http://127.0.0.1:8000/` and select a flow to highlight its path.

## 5. Keep a run

Copy the run directory out of the guest to retain the configuration, measurements, and logs. The `db/` directory is the temporary MongoDB store. If you only need the generated experiment files, exclude that directory when copying the run. Generated runs and viewer exports are ignored by Git.
