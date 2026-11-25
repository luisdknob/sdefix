#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare complete paths from sFlow and 2-step on a fixed pilot topology."""
import argparse
import atexit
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
import networkx as nx
from pymongo import MongoClient
from run_e1a import stats
from sdefix import identifier, lab
from sdefix.collector import SFLOW_PORT
from sdefix.retriever import tick
from topology import IXPTopo, restart_sampling
from trafficgen import run, wait

EXPECTED = [int(d, 16) for d in ('101', '201', '202', '104')]


def port_to_dpid_map(net):
    """Map Linux ifIndex from sFlow inputPort to switch DPID."""
    names = {port.name: int(sw.dpid, 16)
             for sw in net.switches for port in sw.intfList()}
    ports = {}
    ip_links = subprocess.check_output(['ip', '-o', 'link']).decode('ascii')
    for line in ip_links.splitlines():
        index, name, _ = line.split(':', 2)
        dpid = names.get(name.strip().split('@')[0])
        if dpid:
            ports[index] = dpid
    return ports


def inter_switch_links(net):
    for link in net.links:
        left, right = link.intf1, link.intf2
        if left.node in net.switches and right.node in net.switches:
            a, b = int(left.node.dpid, 16), int(right.node.dpid, 16)
            yield ((a, left.node.ports[left]), (b, right.node.ports[right]))


def coverage_fixture(net, distributed):
    groups = {}
    for host in sorted(net.hosts, key=lambda h: h.name):
        groups.setdefault(lab.host_attachment(host)[0], []).append(host)
    if distributed:
        edges = sorted(groups)
        half = len(groups[edges[0]]) // 2
        pairs = [pair for index, edge in enumerate(edges)
                 for pair in zip(groups[edge][:half],
                                 groups[edges[(index + 3) % len(edges)]][half:])]
    else:
        pairs = list(zip(groups[0x101], groups[0x104]))
    graph = nx.Graph()
    physical = list(inter_switch_links(net))
    graph.add_edges_from((a[0], b[0]) for a, b in physical)
    if not pairs or graph.number_of_edges() != graph.number_of_nodes() - 1 or \
            not nx.is_connected(graph):
        raise RuntimeError('Coverage requires hosts on a single-path topology')
    expected = {(src.IP(), dst.IP()):
                nx.shortest_path(graph, lab.host_attachment(src)[0],
                                 lab.host_attachment(dst)[0])
                for src, dst in pairs}
    hops = {frozenset(pair) for path in list(expected.values())
            for pair in zip(path, path[1:])}
    required = {frozenset((a, b)) for a, b in physical
                if frozenset((a[0], b[0])) in hops}
    return pairs, expected, required


def missing_path_links(links, required):
    observed = {frozenset((int(port['dpid'], 16),
                           identifier.topology_port(port['port_no']))
                          for port in (link['src'], link['dst']))
                for link in links}
    missing = sorted(sorted(hop) for hop in required - observed)
    return ['%x:%d <-> %x:%d' % (a + b) for a, b in missing]


def discover_topology(db, ryu, required, rate, recovery, settling_secs):
    tick(db, strict=True)
    missing = missing_path_links(db.link.find(), required)
    if not missing:
        return ryu
    print('1/%d: restarting Ryu because it did not discover %s' % (rate, ', '.join(missing)))
    lab.stop_process(ryu)
    os.mkdir(recovery)
    ryu = lab.start_controller(recovery)
    time.sleep(settling_secs)
    tick(db, strict=True)
    missing = missing_path_links(db.link.find(), required)
    if missing:
        raise RuntimeError('1/%d: Ryu failed to discover %s' % (rate, ', '.join(missing)))
    return ryu


def warm_paths(net, pairs, expected, db):
    for src, dst in pairs:
        src.setARP(dst.IP(), dst.MAC())
        dst.setARP(src.IP(), src.MAC())
        if net.ping([src, dst], timeout='2') != 0:
            if net.ping([src, dst], timeout='2') != 0:
                raise RuntimeError('Warm-up connectivity failed: %s -> %s' % (src.IP(), dst.IP()))
    tick(db, strict=True)
    if lab.observed_paths(db, pairs) != expected:
        raise RuntimeError('Learned warm-up paths differ from the physical tree')


def dropped_datagrams():
    local_port = ':%04X' % SFLOW_PORT
    for path in ('/proc/net/udp', '/proc/net/udp6'):
        with open(path) as stream:
            for line in stream:
                fields = line.split()
                if len(fields) >= 13 and fields[1].endswith(local_port):
                    return int(fields[-1])
    raise RuntimeError('sFlow receiver socket not found')


def count_window(db, pairs, start, end, port_map, links, expected, details):
    tables = list(db.flowtable.find())
    flows = {(src.IP(), dst.IP()): (src, dst) for src, dst in pairs}
    query = identifier.sample_filter({'sampleType': 'FLOWSAMPLE',
                                      'UDPDstPort': '5001'}, start, end)
    observed = {}
    sample_rates = set()
    for sample in db.samples.find(query):
        sample_rates.add(int(sample['meanSkipCount']))
        pair = sample.get('srcIP'), sample.get('dstIP')
        dpid = port_map.get(str(sample.get('inputPort')))
        if pair in flows and dpid:
            observed.setdefault(pair, set()).add(dpid)
    two_step, sflow = 0, 0
    for pair, (src, dst) in sorted(flows.items()):
        switches = observed.get(pair, set())
        path = []
        if switches:
            path = identifier.forwarding_path(links, tables, lab.host_attachment(src),
                                              lab.host_attachment(dst), lab.host_flow(src, dst))
        two_step += path == expected[pair]
        sflow += set(expected[pair]).issubset(switches)
        details.append(dict(source=pair[0], destination=pair[1],
                            expected=expected[pair], sampled=sorted(switches), two_step=path))
    return two_step, sflow, len(observed), sample_rates


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rates', default='128,256,512,1024,2048,4096')
    p.add_argument('--reps', type=int, default=5)
    p.add_argument('--window', type=int, default=15)
    p.add_argument('--hosts-per-edge', type=int, default=8)
    p.add_argument('--distributed', action='store_true',
                   help='use the eight-edge tree with half the hosts per edge as senders')
    p.add_argument('--elephant-mbps', type=float, default=10)
    p.add_argument('--stagger', type=float, default=0.2)
    p.add_argument('--traffic-margin', type=int, default=15)
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e1b'))
    args = p.parse_args()
    rates = [int(x) for x in args.rates.split(',')]
    if min(rates + [args.reps, args.window, args.hosts_per_edge]) < 1:
        p.error('expected positive settings')
    if args.distributed and args.hosts_per_edge % 2:
        p.error('distributed workload needs an even number of hosts per edge')
    if args.elephant_mbps <= 0 or args.stagger < 0 or args.traffic_margin < 5:
        p.error('expected positive throughput, non-negative stagger and at least 5 s margin')
    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    for collection in ('samples', 'sflowpackets', 'flowtable', 'switch', 'link'):
        db[collection].delete_many({})

    ryu = lab.start_controller(outdir)
    # A single physical source-to-destination path is independent ground truth.
    preset = 'noms-tree' if args.distributed else 'small-ixp'
    settling_secs = 30 if args.distributed else 12
    topo = IXPTopo(preset, args.hosts_per_edge, triangle=False)
    net = Mininet(topo=topo, switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    if args.distributed:
        # This fixture sends IPv4 only. Keep IPv6 discovery out of the
        # controller while the virtual hosts start.
        for host in net.hosts:
            _, error, status = host.pexec(
                ['sysctl', '-qw', 'net.ipv6.conf.all.disable_ipv6=1'])
            if status:
                raise RuntimeError('Could not disable IPv6 on %s: %s' %
                                   (host.name, error.strip()))
    net.start()
    pairs, expected, required_links = coverage_fixture(net, args.distributed)
    expected_switches = {dpid for path in list(expected.values()) for dpid in path}
    time.sleep(settling_secs)
    collector_batch = 100 if args.distributed else 1
    collector = lab.start_collector(outdir, batch_size=collector_batch)
    with open(os.path.join(outdir, 'e1b-config.json'), 'w') as stream:
        json.dump(dict(vars(args), preset=preset, flows=len(pairs),
                       collector_batch=collector_batch,
                       expected_path=None if args.distributed else EXPECTED),
                  stream, indent=2)
    with open(os.path.join(outdir, 'e1b-repetitions.csv'), 'w') as raw, \
         open(os.path.join(outdir, 'e1b-sampling-rate.csv'), 'w') as summary, \
         open(os.path.join(outdir, 'e1b-paths.jsonl'), 'w') as paths:
        raw.write('rate;rep;start_utc;end_utc;candidates;2-step;sFlow\n')
        summary.write('#;2-step mean;2-step CI;sFlow mean;sFlow CI\n')
        for rate_index, rate in enumerate(rates, 1):
            if args.distributed:
                for collection in ('samples', 'sflowpackets'):
                    db[collection].delete_many({})
            restart_sampling(net, rate)
            time.sleep(settling_secs)
            port_map = port_to_dpid_map(net)
            if not expected_switches.issubset(set(port_map.values())):
                raise RuntimeError('Missing ifIndex on the pilot path')
            recovery = os.path.join(outdir, 'ryu-recovery-%d' % rate_index)
            ryu = discover_topology(db, ryu, required_links, rate, recovery, settling_secs)
            warm_paths(net, pairs, expected, db)
            print('1/%d: warm-up confirmed %d paths before UDP traffic' % (rate, len(pairs)))
            two, sflow = [], []
            for rep in range(1, args.reps + 1):
                traffic = run(net, pairs, duration=args.window + args.traffic_margin,
                              elephant_mbps=args.elephant_mbps, stagger=args.stagger,
                              n_mice=9, outdir=outdir, seed=rep)
                time.sleep(3)
                dropped_before = dropped_datagrams()
                start = datetime.datetime.utcnow()
                time.sleep(args.window)
                end = datetime.datetime.utcnow()
                if not traffic.running() or collector.poll() is not None:
                    raise RuntimeError('Traffic or collector ended during the measurement')
                dropped = dropped_datagrams() - dropped_before
                if dropped:
                    raise RuntimeError('1/%d rep %d: sFlow socket dropped %d datagrams' %
                                       (rate, rep, dropped))
                tick(db, strict=True)
                links = list(db.link.find())
                missing = missing_path_links(links, required_links)
                if missing:
                    raise RuntimeError('1/%d rep %d: Ryu lost %s during measurement' %
                                       (rate, rep, ', '.join(missing)))
                wait(traffic)
                if args.distributed and lab.observed_paths(db, pairs) != expected:
                    raise RuntimeError('1/%d rep %d: flow tables did not verify all paths' %
                                       (rate, rep))
                details = []
                a, b, candidates, sample_rates = count_window(
                    db, pairs, start, end, port_map, links, expected, details)
                if sample_rates and sample_rates != {rate}:
                    raise RuntimeError('Expected 1/%d samples, observed mean skip counts %s' %
                                       (rate, sorted(sample_rates)))
                paths.write(json.dumps(dict(rate=rate, repetition=rep, flows=details,
                                            sample_rates=sorted(sample_rates))) + '\n')
                paths.flush()
                two.append(a)
                sflow.append(b)
                raw.write('%d;%d;%s;%s;%d;%d;%d\n' %
                          (rate, rep, start.isoformat(), end.isoformat(), candidates, a, b))
                raw.flush()
            summary.write('1/%d Samples;%.2f;%.3f;%.2f;%.3f\n' %
                          ((rate,) + stats(two) + stats(sflow)))

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
