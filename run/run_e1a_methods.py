#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure sFlow-only and 2-step on the same captured samples and rules."""
import argparse
import atexit
import datetime
import json
import os
import time

import run_e1a
from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel
from pymongo import MongoClient
from run_e1b import coverage_fixture, discover_topology, missing_path_links, port_to_dpid_map
from sdefix import identifier, lab
from sdefix.retriever import tick
from topology import IXPTopo, restart_sampling
from trafficgen import run, wait


def measure(db, start, end, ports, flows, two_step):
    begin = time.time()
    sampled = {}
    for rule in identifier.load_rules(db):
        rows = list(db.samples.aggregate(identifier.sample_pipeline(rule, start, end)))
        for row in rows:
            fields = row['_id']
            pair = fields['srcIP'], fields['dstIP']
            dpid = ports.get(str(fields['inputPort']))
            if pair in flows and dpid is not None:
                sampled.setdefault(pair, set()).add(dpid)
    if not two_step:
        return time.time() - begin, sampled

    links, tables = list(db.link.find()), list(db.flowtable.find())
    paths = {}
    for pair in sampled:
        source, destination, flow = flows[pair]
        paths[pair] = identifier.forwarding_path(links, tables, source, destination, flow)
    return time.time() - begin, paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reps', type=int, default=30)
    parser.add_argument('--rates', default='128,256,512,1024,2048,4096')
    parser.add_argument('--hosts-per-edge', type=int, default=8)
    parser.add_argument('--traffic-secs', type=int, default=45)
    parser.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e1a-methods'))
    args = parser.parse_args()
    rates = [int(rate) for rate in args.rates.split(',')]
    if min(rates + [args.reps, args.hosts_per_edge, args.traffic_secs]) < 1:
        parser.error('expected positive settings')

    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    ryu = lab.start_controller(outdir)
    net = Mininet(topo=IXPTopo('small-ixp', args.hosts_per_edge, triangle=False),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    time.sleep(12)
    pairs, expected, required = coverage_fixture(net, False)
    flows = {(src.IP(), dst.IP()): (lab.host_attachment(src), lab.host_attachment(dst),
                                    lab.host_flow(src, dst)) for src, dst in pairs}
    destinations = [dst.IP() for _, dst in pairs]
    destinations.extend('10.99.0.%d' % i for i in range(len(destinations), 128))
    rules = [dict(dstIP=ip, sampleType='FLOWSAMPLE', UDPDstPort='5001')
             for ip in destinations]
    windows = []
    with open(os.path.join(outdir, 'e1a-methods-repetitions.csv'), 'w') as raw:
        raw.write('rate;rules;rep;first_method;sflow_seconds;two_step_seconds;'
                  'sflow_complete;two_step_complete;candidates\n')
        for index, rate in enumerate(rates, 1):
            restart_sampling(net, rate)
            time.sleep(12)
            recovery = os.path.join(outdir, 'ryu-recovery-%d' % index)
            ryu = discover_topology(db, ryu, required, rate, recovery, 12)
            for name in ('samples', 'sflowpackets'):
                db[name].delete_many({})
            capture = os.path.join(outdir, 'sampling-%d' % rate)
            os.mkdir(capture)
            collector = lab.start_collector(capture)
            traffic = run(net, pairs, duration=args.traffic_secs + 15,
                          n_mice=9, outdir=capture)
            time.sleep(3)
            start = datetime.datetime.utcnow()
            time.sleep(args.traffic_secs)
            end = datetime.datetime.utcnow()
            if not traffic.running() or collector.poll() is not None:
                raise RuntimeError('Traffic or collector ended during 1/%d capture' % rate)
            tick(db, strict=True)
            wait(traffic)
            lab.stop_process(collector)
            ports = port_to_dpid_map(net)
            missing = missing_path_links(db.link.find(), required)
            if missing:
                raise RuntimeError('1/%d: topology changed during capture' % rate)
            count = db.samples.count_documents({'ts': {'$gte': start, '$lt': end}})
            if not count:
                raise RuntimeError('1/%d: no samples in measurement window' % rate)
            windows.append(dict(rate=rate, start=start, end=end, samples=count))
            db.samples.drop_indexes()
            db.samples.create_index([('dstIP', 1), ('UDPDstPort', 1)])
            sizes = (1, 2, 4, 8, 16, 32, 64, 128) if rate == 128 else (128,)
            for size in sizes:
                db.rules.delete_many({})
                db.rules.insert_many([dict(rule) for rule in rules[:size]])
                for rep in range(1, args.reps + 1):
                    order = ('sflow', 'two_step') if rep % 2 else ('two_step', 'sflow')
                    times, records = {}, {}
                    for method in order:
                        times[method], records[method] = measure(
                            db, start, end, ports, flows, method == 'two_step')
                    sampled, paths = records['sflow'], records['two_step']
                    if set(sampled) != set(paths):
                        raise RuntimeError('Candidate sets differed on a fixed snapshot')
                    sflow = sum(set(expected[pair]).issubset(switches)
                                for pair, switches in list(sampled.items()))
                    two_step = sum(expected[pair] == path for pair, path in list(paths.items()))
                    raw.write('%d;%d;%d;%s;%.9f;%.9f;%d;%d;%d\n' %
                              (rate, size, rep, order[0], times['sflow'], times['two_step'],
                               sflow, two_step, len(sampled)))
                raw.flush()
            print('1/%d: %d fixed samples, %d rule counts' % (rate, count, len(sizes)))

    with open(os.path.join(outdir, 'e1a-methods-config.json'), 'w') as stream:
        json.dump(dict(vars(args), windows=windows, index=['dstIP', 'UDPDstPort'],
                       classification='known UDP port 5001 traffic pairs'),
                  stream, indent=2, default=str)
    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
