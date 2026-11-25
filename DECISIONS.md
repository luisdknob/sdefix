# Implementation decisions

## Environment and controller

The reproduction uses Debian 8 x86-64, Python 2.7, Ryu 3.26 with OpenFlow 1.0, Open vSwitch 2.3, Mininet 2.2.1, MongoDB 2.6, sflowtool and iperf 2. Install the pinned dependencies using the [runbook](RUNBOOK.md).

The controller learns MAC addresses and floods traffic along a spanning tree. The recovered source is preserved in the [controller archive](archive/recovered-controller.zip). The runtime copy initializes the spanning tree before the first topology event so early packets cannot stop the controller's event loop.

## Topology and workloads

| Preset | Topology |
| --- | --- |
| `small-ixp` | Three core switches and two edge switches. The coverage tests disable the extra core link to give each host pair one possible path. |
| `noms` | Three core switches and eight edge switches. Four edges connect to two core switches. |
| `noms-tree` | The NOMS switch count with a single uplink per edge for distributed path validation. |
| `iscc` | Three core switches and six edge switches, following the published topology diagram. |

The workloads use seeded UDP traffic. The distributed NOMS fixture sends one elephant and nine mice per sender. Its rate is 10 Mbps per elephant and 0.5–1 Mbps per mouse. Independent receiver logs verify delivery before comparing flow identification or rerouting.

## Collection and identification

The collector parses sflowtool output into MongoDB. The retriever queries Ryu for discovered links and per-switch flow tables. The Open vSwitch service is restarted between sampling configurations to apply the new sFlow rate on the pinned version.

The identifier groups samples by source and destination address and switch ports. The reported byte rate uses a representative packet size and the largest single-port sample group to avoid counting the same traffic repeatedly along its path. E1.a compares indexes on a fixed collection and query window. E1.b counts complete paths using the physical tree as a reference. The sFlow-only method requires samples from every switch on the path. The 2-step method starts with a sample and follows matching forwarding rules.

The E1.b runner verifies discovery before traffic and after the measurement window. It restarts Ryu once if initial discovery fails. The distributed fixture uses IPv4 hosts, batches sample writes and rejects windows with collector socket drops or incomplete forwarding tables.

## BAP mitigation

BAP recomputes a shortest path after adding penalties of five to links on the original path and ten to links excluded by the operator. It applies a fresh set of penalties for each flow. The runner installs directional UDP rules with priority 32769 so they take precedence over the controller's learning rules at 32768. The preview option computes recommendations without sending rules.

E2.a records snapshot loading, BAP calculation and REST submission separately. The larger fixture also reads the rules back from the switches and checks forwarding and receiver logs in a live trial. E2.b uses the same seeded traffic matrix before and after BAP and records switch peaks, paths and delivery.

## Snapshot viewer

The static viewer draws an exported topology and highlights flows from the latest exported snapshot. The [runbook](RUNBOOK.md#6-view-a-snapshot) shows how to generate and open an export.
