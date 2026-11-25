# Reproduction runbook

Use a dedicated Debian 8 x86-64 Linux guest with Python 2.7, Mininet, and access to a working Open vSwitch kernel datapath. The reconstruction ran in a Proxmox LXC guest using the host's `openvswitch` module. The papers describe three VirtualBox VMs. Run the pilots serially within the guest because they use the same service ports and E1.b/E1.c restart its OVS service between sampling rates.

## 1. Prepare the guest and dependencies

On an Internet-connected machine, run `bash scripts/fetch_dependencies.sh`. The script verifies the pinned release archives and packages sflowtool from its pinned Git commit. On Proxmox, run `bash scripts/create-lxc.sh VMID` with an unused container ID to create a Debian 8 guest. The script defaults to DHCP on `vmbr0`. Set `SDEFIX_BRIDGE` to select another bridge or pass a hostname and Proxmox network options after the container ID. The script prints the template hash. Set `SDEFIX_TEMPLATE_SHA256` when reusing a template with a known hash.

Copy the project and all of `scripts/deps-era/` to the guest. The following example installs them under `/opt/sdefix-repro`. If transporting a macOS tarball to Jessie, create it with `COPYFILE_DISABLE=1 tar --no-xattrs`.

```sh
mkdir -p /opt/sdefix-repro
# Unpack or check out the repo into /opt/sdefix-repro first.
cd /opt/sdefix-repro
mkdir -p packages
cp scripts/deps-era/*.tar.gz scripts/deps-era/*.tgz \
  scripts/deps-era/SHA256SUMS scripts/deps-era/sflowtool.sha256 packages/
bash scripts/provision-stack.sh
```

The guest uses the Jessie package archive. If you provide your own guest, configure its APT sources to use `http://archive.debian.org/debian` for Jessie and refresh the package index before provisioning. The Proxmox helper does this during creation. `provision-stack.sh` verifies the transferred files before extracting them. See [implementation decisions](DECISIONS.md) for package versions.

## 2. Start the lab services

Use a fresh MongoDB data directory for a pilot suite. The runners clear collections in the local `sdefix` database, and the identification and resource runners can also change sample indexes. The loopback port 27017 should be free before starting the pilot instance. E1.c reads the active MongoDB PID from that instance.

```sh
export LC_ALL=C PATH=/usr/local/bin:$PATH
mkdir -p /data
pilot_db=$(mktemp -d /data/sdefix-pilot.XXXXXX)
mongod --bind_ip 127.0.0.1 --dbpath "$pilot_db" \
  --logpath "$pilot_db/mongod.log" --fork
/usr/share/openvswitch/scripts/ovs-ctl --system-id=random start
```

Use root inside the guest for Mininet. The runners start their own Ryu controller. Use a separate empty output directory for each run. From a source archive, set `SDEFIX_SOURCE_REVISION` to its source revision to record it in the run metadata.

## 3. Run the pilots

```sh
cd /opt/sdefix-repro
python run/run_smoke_cycle.py
python run/run_smoke_bap.py

python run/run_e1a.py --variant all --reps 5
python run/run_e1b.py --reps 5 --window 15
python run/run_e1c.py
python run/run_e2a.py --reps 100
python run/run_e2b.py
```

| Experiment | Outputs and settings |
| --- | --- |
| E1.a | Per-repetition timing, query plans, fixed sample count, and summary series. `--inflate` is an explicit synthetic-collection option. |
| E1.b | Candidates, complete 2-step paths, and complete sFlow paths per repetition. The runner checks Ryu's links before traffic and after each window. It restarts Ryu once if initial discovery fails. Use `--rates` for a targeted rerun and `--reps` and `--window` to set its duration. |
| E1.c | Per-rate PCAPs and UDP payload volume. Also records CPU of one core, summed process RSS, Mongo logical data size, and collected document count. |
| E2.a | Fixed synthetic snapshot, three measured phases, and REST calls per repetition. Rule submission is the measured third phase. |
| E2.b | Raw switch counter deltas and before/after paths. The pilot uses the ISCC diagram and same seeded workload in both rounds. iperf receiver logs record delivery. |

The mitigation examples apply recommendations in the dedicated fixture. For a preview of a stored snapshot, use `python code/sdefix/recommend.py --dry-run`. In the ISCC workflow an operator can review the recommendations before applying them.

## 4. Retrieve generated results

From the workstation, pass the SSH host, guest ID and the full guest run path. The destination must be a new directory.

```sh
bash scripts/fetch_results.sh PROXMOX_SSH CT_ID /opt/sdefix-repro/results/runs/e1a results/runs/e1a
```

Use the output directory for the experiment you ran. The script copies the generated configuration, measurements, and logs from a completed run.

## 5. Follow-up measurements

The paired E1.a benchmark alternates the two methods on each frozen collection. It uses the known UDP traffic pairs and the destination-IP index with both methods. Sampling rate, rule count, method order, elapsed times and complete path counts are saved together.

```sh
python run/run_e1a_methods.py --reps 30 --traffic-secs 35
python run/run_e1b.py --reps 5 --window 15 --outdir results/runs/e1b-guarded
python run/run_e1c.py --rates 128,4096 --hosts-per-edge 16 --window 60 \
  --query-secs 20 --resource-reps 3 --outdir results/runs/e1c-crossed
```

The distributed E1.b fixture uses the eight-edge tree derived from the NOMS diagram. Half the hosts per edge generate traffic, with one elephant and nine mice per sender. The fixture uses 10 Mbps elephants and 0.5–1 Mbps mice. The expected path comes from the physical tree. The per-window JSON records the sampled switches, the reconstructed path, and the expected path for each known flow. A window fails if the collector socket drops datagrams or the flow tables fail to verify the expected paths.

```sh
python run/run_e1b.py --distributed --hosts-per-edge 8 --rates 128,4096 \
  --reps 2 --window 15 --traffic-margin 20 --stagger 0.03 \
  --outdir results/runs/e1b-distributed-32
python run/run_e1b.py --distributed --hosts-per-edge 32 --reps 3 \
  --window 15 --traffic-margin 95 --stagger 0 --outdir results/runs/e1b-distributed-128
```

E2.a can read back rules from switch stats. The 128-flow fixture includes a live trial that also checks packet counts, forwarding paths and receiver logs. The run records the time through REST submission and separately through switch confirmation. E2.b's distributed fixture sends the paper's flow count with an explicit traffic matrix. Each seed keeps the same offered workload through both rounds.

```sh
python run/run_e2a.py --reps 100 --paper-scale --hosts-per-edge 48 \
  --outdir results/runs/e2a-paper-scale
for seed in 1 2 3; do
  python run/run_e2b.py --distributed --hosts-per-edge 6 --traffic-secs 45 \
    --seed "$seed" --outdir "results/runs/e2b-176-$seed"
done
```

## 6. View a snapshot

After a successful E2.b run or BAP smoke test, export the topology and the latest saved snapshot while the guest's MongoDB is still running.

```sh
python code/export_ui.py ui/data
```

Copy the `ui/` directory with its generated `data/` folder to your workstation. From the directory containing `ui/`, start a local server and open `http://127.0.0.1:8000/`.

```sh
python3 -m http.server 8000 --bind 127.0.0.1 --directory ui
```
