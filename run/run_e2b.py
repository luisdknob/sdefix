#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure per-switch traffic peaks with verified UDP delivery and BAP paths."""
import argparse
import atexit
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'code'))
os.environ['LC_ALL'] = 'C'

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel
from pymongo import MongoClient
from sdefix import lab, recommend
from sdefix.retriever import get, tick
from topology import IXPTopo
from trafficgen import run, wait


ISCC_EDGE_PAIRS = [
    (0x101, 0x103), (0x101, 0x104), (0x102, 0x103), (0x102, 0x104),
    (0x103, 0x101), (0x103, 0x102), (0x104, 0x101), (0x104, 0x102),
    (0x101, 0x105), (0x102, 0x106), (0x105, 0x103), (0x106, 0x104),
    (0x105, 0x106), (0x106, 0x105), (0x103, 0x106), (0x104, 0x105),
]


def traffic_pairs(net, distributed):
    groups = {}
    for host in sorted(net.hosts, key=lambda h: h.name):
        groups.setdefault(lab.host_attachment(host)[0], []).append(host)
    if not distributed:
        return list(zip(groups[0x101] + groups[0x102], groups[0x103] + groups[0x104]))
    try:
        return [(groups[src].pop(0), groups[dst].pop(0)) for src, dst in ISCC_EDGE_PAIRS]
    except (IndexError, KeyError):
        raise RuntimeError('The distributed fixture needs six hosts on each ISCC edge')


def port_bytes(dpid):
    rows = get('/stats/port/%d' % dpid)[str(dpid)]
    # Physical and Mininet ports, excluding the switch-local OF1.0 port.
    return sum(row['rx_bytes'] + row['tx_bytes'] for row in rows
               if row['port_no'] != 65534)


def measure(dpids, duration, traffic, raw, label):
    previous, peaks = {}, dict.fromkeys(dpids, 0.0)
    end = time.time() + duration
    while time.time() < end:
        if not traffic.running():
            raise RuntimeError('Traffic ended during the measurement')
        for dpid in dpids:
            size = port_bytes(dpid)
            now = time.time()
            if dpid in previous:
                old_time, old_size = previous[dpid]
                if size < old_size:
                    raise RuntimeError('Port counters reset on switch %x' % dpid)
                mbps = (size - old_size) * 8.0 / (now - old_time) / 1e6
                peaks[dpid] = max(peaks[dpid], mbps)
                raw.write('%s;%x;%.6f;%d;%.6f\n' % (label, dpid, now, size, mbps))
            previous[dpid] = now, size
        time.sleep(1)
    return peaks


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--traffic-secs', type=int, default=45)
    p.add_argument('--hosts-per-edge', type=int, default=4)
    p.add_argument('--preset', choices=['iscc', 'noms'], default='iscc')
    p.add_argument('--distributed', action='store_true',
                   help='use 16 elephant flows distributed across the six ISCC edges')
    p.add_argument('--seed', type=int, default=0)
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e2b'))
    args = p.parse_args(argv)
    if args.traffic_secs < 3 or args.hosts_per_edge < 1:
        p.error('expected at least 3 seconds and one host per edge')
    if args.distributed and (args.preset != 'iscc' or args.hosts_per_edge < 6):
        p.error('distributed workload requires the ISCC preset and at least six hosts per edge')
    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix

    lab.start_controller(outdir)
    net = Mininet(topo=IXPTopo(args.preset, args.hosts_per_edge),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    time.sleep(12)
    pairs = traffic_pairs(net, args.distributed)
    for src, dst in pairs:
        if net.ping([src, dst]) != 0:
            raise RuntimeError('Baseline connectivity failed: %s -> %s' % (src, dst))
    dpids = sorted(int(sw.dpid, 16) for sw in net.switches)

    with open(os.path.join(outdir, 'e2b-port-counters.csv'), 'w') as raw:
        raw.write('phase;dpid;timestamp;bytes;Mbps\n')
        traffic = run(net, pairs, duration=args.traffic_secs + 15,
                      n_mice=10, mouse_lo=0.4, outdir=outdir, seed=args.seed)
        if args.distributed:
            time.sleep(3)
        tick(db, strict=True)
        old = lab.observed_paths(db, pairs)
        default_peak = measure(dpids, args.traffic_secs, traffic, raw, 'default')
        wait(traffic)

        flows = []
        for src, dst in pairs:
            flow = lab.host_flow(src, dst)
            flow['path'] = old[(src.IP(), dst.IP())]
            flows.append(flow)
        snapshot = db.snapshot.insert_one({'ts': datetime.datetime.utcnow(), 'flows': flows}).inserted_id
        plan = recommend.run_bap(db, snapshot_id=str(snapshot), dry_run=True)
        expected = {}
        for rec in plan['recommendations']:
            flow = rec['flow']
            expected[(flow['srcIP'], flow['dstIP'])] = rec['new_path']
        if expected == old:
            raise RuntimeError('BAP did not propose any alternative path')
        # The pilot applies the exact plan just generated for this fixture.
        for rec in plan['recommendations']:
            for rule in rec['rules']:
                recommend.install_rule(rule)
        traffic = run(net, pairs, duration=args.traffic_secs + 15,
                      n_mice=10, mouse_lo=0.4, outdir=outdir, seed=args.seed)
        if args.distributed:
            time.sleep(3)
        tick(db, strict=True)
        observed = lab.observed_paths(db, pairs)
        if observed != expected:
            raise RuntimeError('Installed routes differ from the BAP plan')
        bap_peak = measure(dpids, args.traffic_secs, traffic, raw, 'bap')
        tick(db, strict=True)
        if lab.observed_paths(db, pairs) != observed:
            raise RuntimeError('BAP forwarding changed during the run')
        wait(traffic)

    with open(os.path.join(outdir, 'e2b-paths.json'), 'w') as stream:
        json.dump(dict(vars(args), paths=[
            {'source': pair[0], 'destination': pair[1], 'default': old[pair],
             'bap': observed[pair]} for pair in sorted(old)]), stream, indent=2)
    with open(os.path.join(outdir, 'e2b-traffic-peak.csv'), 'w') as stream:
        for dpid in dpids:
            stream.write('DPID %d;%.3f;%.3f\n' %
                         (dpid, default_peak[dpid], bap_peak[dpid]))

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
