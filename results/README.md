# Experiment data

The files in [`original/`](original/) contain the measurements recovered for NOMS 2016 and ISCC 2017. They are listed in the [checksum manifest](../MANIFEST.sha256).

## What the scripts can verify

| Experiment | Runner | What to check |
| --- | --- | --- |
| NOMS E1.a | [Index timing](../run/run_e1a.py) and [paired method timing](../run/run_e1a_methods.py) | Query times and plans on a fixed collection. The paired runner compares sFlow and 2-step under the same settings. |
| NOMS E1.b | [Path coverage](../run/run_e1b.py) | How many complete paths sFlow and 2-step identify at each sampling rate. The runner records the expected path and the paths identified in each window. |
| NOMS E1.c | [Resource use](../run/run_e1c.py) | How sampling rate affects sFlow traffic, CPU, memory, and MongoDB size. |
| ISCC E2.a | [Mitigation time](../run/run_e2a.py) | Time spent loading the snapshot, computing BAP, and submitting rules. The larger fixture also checks when rules appear in switch tables and whether traffic reaches the receivers. |
| ISCC E2.b | [Traffic redistribution](../run/run_e2b.py) | How BAP changes forwarding paths and switch peaks under the same offered load. Receiver logs verify UDP delivery. |

Use the [runbook](../RUNBOOK.md) for the environment, commands, and experiment settings. Runners write their configuration, measurements, and logs under `results/runs/` by default. Timing, resource use, and switch peaks can vary with hardware and workload.
