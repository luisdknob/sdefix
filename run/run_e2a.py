#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure snapshot loading, BAP computation and Ryu rule submission."""
import argparse
import atexit
from collections import Counter
import datetime
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'code'))
os.environ['LC_ALL'] = 'C'

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel
from pymongo import MongoClient
from run_e1a import stats
from sdefix import lab, recommend
from sdefix.retriever import get, tick
from topology import IXPTopo
from trafficgen import run, wait


def scaled_pairs(net):
    groups = {}
    for host in sorted(net.hosts, key=lambda h: h.name):
        groups.setdefault(lab.host_attachment(host)[0], []).append(host)
    edges = [0x101, 0x102, 0x103, 0x104]
    pairs = []
    for i, edge in enumerate(edges):
        receivers = groups[edges[(i + 1) % len(edges)]][32:48]
        upper = groups[0x105 + i // 2]
        offset = 16 * (i % 2)
        pairs.extend(list(zip(groups[edge][:32], receivers + upper[offset:offset + 16])))
    return pairs


def confirm_rules(recommendations, cookie):
    submitted = [rule for rec in recommendations for rule in rec['rules']]
    expected = Counter(rule['dpid'] for rule in submitted)
    expected_forward = sum('tp_dst' in rule['match'] for rule in submitted)
    hit_forward = 0
    for dpid, count in list(expected.items()):
        rules = get('/stats/flow/%d' % dpid)[str(dpid)]
        installed = [rule for rule in rules if int(rule['cookie']) == cookie]
        if len(installed) != count:
            raise RuntimeError('DPID %x: confirmed %d of %d rules with cookie %d' %
                               (dpid, len(installed), count, cookie))
        hit_forward += sum(str(rule['match'].get('tp_dst')) == '5001' and
                           rule['packet_count'] > 0 for rule in installed)
    return sum(expected.values()), hit_forward, expected_forward


def clear_rules(switches, recommendations, cookie):
    dpids = {rule['dpid'] for rec in recommendations for rule in rec['rules']}
    for dpid in sorted(dpids):
        subprocess.check_call(['ovs-ofctl', 'del-flows', switches[dpid],
                               'cookie=0x%x/-1' % cookie])
        stats = get('/stats/flow/%d' % dpid)[str(dpid)]
        if any(int(rule['cookie']) == cookie for rule in stats):
            raise RuntimeError('DPID %x still contains rules with cookie %d' % (dpid, cookie))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--reps', type=int, default=100)
    p.add_argument('--hosts-per-edge', type=int, default=8)
    p.add_argument('--paper-scale', action='store_true',
                   help='use 128 flows whose baseline paths are learned on the ISCC topology')
    p.add_argument('--confirm', action='store_true',
                   help='time and validate switch flow stats after REST submission')
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e2a'))
    args = p.parse_args()
    if min(args.reps, args.hosts_per_edge) < 1:
        p.error('expected positive settings')
    if args.paper_scale and args.hosts_per_edge < 48:
        p.error('the 128-flow fixture requires at least 48 hosts per edge')
    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix

    lab.start_controller(outdir)
    preset = 'iscc' if args.paper_scale else 'small-ixp'
    net = Mininet(topo=IXPTopo(preset, args.hosts_per_edge),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    time.sleep(30 if args.paper_scale else 12)
    if args.paper_scale:
        pairs = scaled_pairs(net)
        for src, dst in pairs:
            if net.ping([src, dst]) != 0:
                raise RuntimeError('Baseline connectivity failed for %s -> %s' %
                                   (src.name, dst.name))
        tick(db, strict=True)
        baseline = lab.observed_paths(db, pairs)
    else:
        tick(db, strict=True)
        srcs = sorted((h for h in net.hosts if h.name.startswith('h101')), key=lambda h: h.name)
        dsts = sorted((h for h in net.hosts if h.name.startswith('h104')), key=lambda h: h.name)
        pairs = list(zip(srcs, dsts))
        # Fixed synthetic snapshot for the timing microbenchmark.
        baseline = {(src.IP(), dst.IP()): [0x101, 0x201, 0x202, 0x104] for src, dst in pairs}
    flows = []
    for src, dst in pairs:
        flow = lab.host_flow(src, dst)
        flow['path'] = baseline[(src.IP(), dst.IP())]
        flows.append(flow)
    snapshot = db.snapshot.insert_one({'ts': datetime.datetime.utcnow(), 'flows': flows}).inserted_id
    phases = ('snapshot_load', 'template_execution', 'rules_installation')
    rows = []
    confirm = args.confirm or args.paper_scale
    switches = {int(sw.dpid, 16): sw.name for sw in net.switches}
    if args.paper_scale:
        traffic = run(net, pairs, duration=18, elephant_mbps=1,
                      n_mice=0, stagger=0, outdir=outdir)
        time.sleep(1)
    with open(os.path.join(outdir, 'e2a-repetitions.csv'), 'w') as raw:
        columns = 'rep;' + ';'.join(phases) + ';rules_submitted'
        if confirm:
            columns += ';switch_readback;total_confirmed;rules_confirmed'
        raw.write(columns + '\n')
        for rep in range(1, args.reps + 1):
            begin = time.time()
            result = recommend.run_bap(db, snapshot_id=str(snapshot),
                                       rule_cookie=rep if confirm else None)
            submitted_at = time.time()
            row = result['phases_s']
            if not row['rules_installed']:
                raise RuntimeError('No rules submitted')
            rows.append(row)
            line = '%d;%.9f;%.9f;%.9f;%d' % ((rep,) +
                   tuple(row[k] for k in phases) + (row['rules_installed'],))
            if confirm:
                confirmed, hits, expected_hits = confirm_rules(result['recommendations'], rep)
                verified_at = time.time()
                line += ';%.9f;%.9f;%d' % (verified_at - submitted_at,
                                          verified_at - begin, confirmed)
            raw.write(line + '\n')
            raw.flush()
            if args.paper_scale and rep == 1:
                until = time.time() + 5
                while hits < expected_hits and time.time() < until and traffic.running():
                    time.sleep(0.05)
                    _, hits, expected_hits = confirm_rules(result['recommendations'], rep)
                active_s = time.time() - begin
                if hits != expected_hits:
                    raise RuntimeError('Observed packet hits on %d of %d forward BAP rules' %
                                       (hits, expected_hits))
                expected = {(rec['flow']['srcIP'], rec['flow']['dstIP']): rec['new_path']
                            for rec in result['recommendations']}
                if expected == baseline:
                    raise RuntimeError('The BAP plan left all baseline routes unchanged')
                tick(db, strict=True)
                if lab.observed_paths(db, pairs) != expected:
                    raise RuntimeError('Confirmed rules did not produce the recommended paths')
                wait(traffic)
                with open(os.path.join(outdir, 'e2a-live-forwarding.json'), 'w') as stream:
                    json.dump(dict(seconds=active_s, forward_rules=hits, udp_flows=len(pairs),
                                   changed_paths=sum(expected[pair] != baseline[pair]
                                                     for pair in expected)), stream, indent=2)
            if confirm and rep < args.reps:
                clear_rules(switches, result['recommendations'], rep)
    with open(os.path.join(outdir, 'e2a-config.json'), 'w') as stream:
        json.dump(dict(vars(args), flows=flows), stream, indent=2)
    with open(os.path.join(outdir, 'e2a-phases.csv'), 'w') as stream:
        stream.write('#phase;mean;CI\n')
        for label, key in zip(('Snapshot Load', 'Template Execution', 'Rules Installation'),
                              phases):
            mean, ci = stats([row[key] for row in rows])
            stream.write('%s;%.9f;%.9f\n' % (label, mean, ci))

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
