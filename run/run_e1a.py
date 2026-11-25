#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compare MongoDB indexes on one frozen sample collection and query window."""
import argparse
import atexit
import datetime
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'code'))
os.environ['LC_ALL'] = 'C'

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from mininet.log import setLogLevel
from pymongo import MongoClient
from sdefix import identifier, lab
from sdefix.retriever import tick
from topology import IXPTopo, configure_sflow
from trafficgen import run, wait

INDEX = [('srcIP', 1), ('dstIP', 1), ('inputPort', 1), ('outputPort', 1)]


def stats(values):
    mean = sum(values) / float(len(values))
    if len(values) == 1:
        return mean, 0.0
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return mean, 1.96 * math.sqrt(variance / len(values))


def inflate(db, target):
    count = db.samples.count_documents({})
    if target <= count:
        return
    base = list(db.samples.find().limit(2000))
    for offset in range(0, target - count, len(base)):
        batch = []
        for source in base[:target - count - offset]:
            sample = dict(source)
            sample.pop('_id')
            sample.update(dstIP='11.0.0.1', srcIP='12.0.0.1')
            batch.append(sample)
        db.samples.insert_many(batch)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rules', default='1,2,4,8,16,32,64,128')
    p.add_argument('--reps', type=int, default=5)
    p.add_argument('--traffic-secs', type=int, default=120)
    p.add_argument('--hosts-per-edge', type=int, default=8)
    p.add_argument('--sampling', type=int, default=128)
    p.add_argument('--inflate', type=int, default=0)
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e1a'))
    p.add_argument('--variant', default='both',
                   choices=['both', 'index', 'noindex', 'dstip', 'all'])
    args = p.parse_args()
    sizes = [int(n) for n in args.rules.split(',')]
    if min(sizes) < 1 or max(sizes) > 128 or min(args.reps, args.sampling,
            args.traffic_secs, args.hosts_per_edge) < 1:
        p.error('expected positive settings and 1 to 128 rules')
    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    for collection in ('samples', 'sflowpackets', 'rules', 'flowtable', 'switch', 'link'):
        db[collection].delete_many({})

    lab.start_controller(outdir)
    net = Mininet(topo=IXPTopo('small-ixp', args.hosts_per_edge),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    configure_sflow(net, sampling=args.sampling)
    time.sleep(12)
    src = sorted((h for h in net.hosts if h.name.startswith('h101')), key=lambda h: h.name)
    dst = sorted((h for h in net.hosts if h.name.startswith('h104')), key=lambda h: h.name)
    collector = lab.start_collector(outdir)
    args.start = datetime.datetime.utcnow()
    wait(run(net, list(zip(src, dst)), duration=args.traffic_secs,
             n_mice=9, outdir=outdir))
    time.sleep(2)
    if collector.poll() is not None:
        raise RuntimeError('sFlow collector exited during the workload')
    lab.stop_process(collector)
    args.end = datetime.datetime.utcnow()
    tick(db, strict=True)
    captured = db.samples.count_documents({})
    if not captured:
        raise RuntimeError('No sFlow samples captured')
    inflate(db, args.inflate)
    args.bw, args.dur = 0.5, 0.0
    rules = [{'dstIP': host.IP(), 'sampleType': 'FLOWSAMPLE', 'UDPDstPort': '5001'}
             for host in dst]
    for i in range(len(rules), max(sizes)):
        rules.append({'dstIP': '10.99.0.%d' % i, 'sampleType': 'FLOWSAMPLE',
                      'UDPDstPort': '5001'})
    with open(os.path.join(outdir, 'e1a-config.json'), 'w') as stream:
        json.dump(dict(vars(args), captured=captured, documents=db.samples.count_documents({})),
                  stream, indent=2, default=str)

    variants = {'index': [('with-index', INDEX)], 'noindex': [('no-index', [])],
                'dstip': [('dstip-index', [('dstIP', 1), ('UDPDstPort', 1)])]}
    series = variants['index'] + variants['noindex']
    if args.variant == 'all':
        series += variants['dstip']
    elif args.variant != 'both':
        series = variants[args.variant]
    reference = {}
    with open(os.path.join(outdir, 'e1a-repetitions.csv'), 'w') as raw:
        raw.write('variant;rules;repetition;seconds;matches\n')
        for name, keys in series:
            db.samples.drop_indexes()
            if keys:
                db.samples.create_index(keys)
            pipeline = identifier.sample_pipeline(rules[0], args.start, args.end)
            plan = db.command('explain', {'aggregate': 'samples', 'pipeline': pipeline,
                                          'cursor': {}})
            with open(os.path.join(outdir, 'e1a-%s-plan.json' % name), 'w') as stream:
                json.dump(plan, stream, indent=2, default=str)
            with open(os.path.join(outdir, 'e1a-%s.csv' % name), 'w') as summary:
                for size in sizes:
                    db.rules.delete_many({})
                    db.rules.insert_many([dict(rule) for rule in rules[:size]])
                    values = []
                    for rep in range(1, args.reps + 1):
                        start = time.time()
                        result = identifier.identify(db, args)
                        elapsed = time.time() - start
                        signature = sorted((r['rule']['dstIP'], m['srcIP'],
                                            m['count'], tuple(m['path']))
                                           for r in result for m in r['match'])
                        if not signature or signature != reference.setdefault(size, signature):
                            raise RuntimeError('Empty or changed results for %d rules' % size)
                        raw.write('%s;%d;%d;%.6f;%d\n' %
                                  (name, size, rep, elapsed, len(signature)))
                        values.append(elapsed)
                    mean, ci = stats(values)
                    summary.write('%d Rules;%.6f;%.6f\n' % (size, mean, ci))

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
