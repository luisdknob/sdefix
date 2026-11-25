#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure sFlow UDP payload and process resources in isolated pilot trials."""
import argparse
import atexit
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
from sdefix import identifier, lab
from sdefix.retriever import tick
from topology import IXPTopo, restart_sampling
from trafficgen import run, wait


def process_totals(pids):
    ticks, pages = 0, 0
    for pid in pids:
        with open('/proc/%d/stat' % pid) as stream:
            fields = stream.read().rsplit(')', 1)[-1].split()
        ticks += int(fields[11]) + int(fields[12])
        pages += int(fields[21])
    return (ticks / float(os.sysconf('SC_CLK_TCK')),
            pages * os.sysconf('SC_PAGE_SIZE') / 1e6)


def payload_bytes(pcap, start, end):
    count, size = 0, 0
    decoded = subprocess.check_output(['tcpdump', '-r', pcap, '-tt', '-nn', '-q'])
    for line in decoded.decode('ascii').splitlines():
        if 'UDP, length ' in line and start <= float(line.split()[0]) < end:
            count += 1
            size += int(line.rsplit('UDP, length ', 1)[1])
    if not count:
        raise RuntimeError('No sFlow datagrams within the measurement window')
    return count, size


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rates', default='128,256,512,1024,2048,4096')
    p.add_argument('--window', type=int, default=60)
    p.add_argument('--hosts-per-edge', type=int, default=8)
    p.add_argument('--query-secs', type=int, default=30)
    p.add_argument('--resource-reps', type=int, default=1)
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'e1c'))
    args = p.parse_args()
    rates = [int(x) for x in args.rates.split(',')]
    if min(rates + [args.window, args.query_secs, args.hosts_per_edge,
                    args.resource_reps]) < 1:
        p.error('expected positive settings')
    outdir = lab.output_dir(args.outdir)
    setLogLevel('error')
    mongo = MongoClient('mongodb://127.0.0.1:27017')
    db = mongo.sdefix
    mongod = int(mongo.admin.command('serverStatus')['pid'])
    if 'samples' in db.list_collection_names():
        db.samples.drop_indexes()

    lab.start_controller(outdir)
    net = Mininet(topo=IXPTopo('small-ixp', args.hosts_per_edge),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    time.sleep(12)
    sources = sorted((h for h in net.hosts if h.name.startswith('h101')), key=lambda h: h.name)
    receivers = sorted((h for h in net.hosts if h.name.startswith('h104')), key=lambda h: h.name)
    pairs = list(zip(sources, receivers))
    rules = [{'dstIP': h.IP(), 'sampleType': 'FLOWSAMPLE', 'UDPDstPort': '5001'}
             for h in receivers]
    for i in range(len(rules), 128):
        rules.append({'dstIP': '10.99.0.%d' % i, 'sampleType': 'FLOWSAMPLE',
                      'UDPDstPort': '5001'})
    with open(os.path.join(outdir, 'e1c-config.json'), 'w') as stream:
        json.dump(dict(vars(args), resource_processes=['mongod', 'collector',
                       'sflowtool', 'identifier runner']), stream, indent=2)
    collector = lab.start_collector(outdir)

    with open(os.path.join(outdir, 'e1c-sampling-traffic.csv'), 'w') as volume:
        volume.write('sampling rate;seconds;sFlow UDP payload MB;datagrams\n')
        for rate in rates:
            restart_sampling(net, rate)
            time.sleep(12)
            tick(db, strict=True)
            pcap = os.path.join(outdir, 'sflow-%d.pcap' % rate)
            capture = lab.process(['tcpdump', '-U', '-i', 'lo', '-w', pcap,
                                   'udp', 'port', '6343'], pcap + '.log')
            try:
                time.sleep(1)
                if capture.poll() is not None:
                    raise RuntimeError('tcpdump startup failed')
                traffic = run(net, pairs, duration=args.window + 15,
                              n_mice=9, outdir=outdir)
                time.sleep(3)
                start = time.time()
                time.sleep(args.window)
                end = time.time()
                if not traffic.running() or capture.poll() is not None:
                    raise RuntimeError('Capture or traffic ended early')
            finally:
                lab.stop_process(capture)
            wait(traffic)
            count, size = payload_bytes(pcap, start, end)
            volume.write('1/%d;%.6f;%.6f;%d\n' %
                         (rate, end - start, size / 1e6, count))

    with open(os.path.join(outdir, 'e1c-resources.csv'), 'w') as output, \
         open(os.path.join(outdir, 'e1c-resource-samples.csv'), 'w') as raw:
        output.write('rules;rate;CPU peak % of one core;peak RSS MB;Mongo logical MB;'
                     'documents;repetition;query calls\n')
        raw.write('rules;rate;timestamp;elapsed;CPU % of one core;RSS MB;repetition\n')
        conditions = [(rep, size, rate) for rep in range(1, args.resource_reps + 1)
                      for size in (1, 128) for rate in (128, 4096)]
        for rep, size, rate in conditions:
            restart_sampling(net, rate)
            time.sleep(12)
            tick(db, strict=True)
            # Each trial starts with empty sample collections.
            for collection in ('samples', 'sflowpackets', 'rules'):
                db[collection].delete_many({})
            db.rules.insert_many([dict(rule) for rule in rules[:size]])
            traffic = run(net, pairs, duration=args.query_secs + 20,
                          n_mice=9, outdir=outdir)
            time.sleep(3)
            args.bw, args.dur, args.sampling = 0.5, 0.0, rate
            sflowtool, = list(map(int, subprocess.check_output(
                ['pgrep', '-P', str(collector.pid), '-x', 'sflowtool']).split()))
            pids = [mongod, collector.pid, sflowtool, os.getpid()]
            cpu, rss = process_totals(pids)
            previous, peak_cpu, peak_rss = time.time(), 0.0, rss
            end = previous + args.query_secs
            queries = 0
            while time.time() < end:
                identifier.identify(db, args)
                queries += 1
                elapsed_since_sample = time.time() - previous
                if elapsed_since_sample < 1:
                    time.sleep(1 - elapsed_since_sample)
                next_cpu, rss = process_totals(pids)
                now = time.time()
                cpu_pct = 100.0 * (next_cpu - cpu) / (now - previous)
                raw.write('%d;1/%d;%.6f;%.6f;%.4f;%.6f;%d\n' %
                          (size, rate, now, now - previous, cpu_pct, rss, rep))
                peak_cpu, peak_rss = max(peak_cpu, cpu_pct), max(peak_rss, rss)
                previous, cpu = now, next_cpu
            if not traffic.running():
                raise RuntimeError('Traffic ended during resource measurements')
            count = db.samples.count_documents({})
            dbmb = db.command('dbstats')['dataSize'] / 1e6
            wait(traffic)
            if not count:
                raise RuntimeError('No samples collected in resource trial')
            output.write('%d;1/%d;%.4f;%.6f;%.6f;%d;%d;%d\n' %
                         (size, rate, peak_cpu, peak_rss, dbmb, count, rep, queries))
            output.flush()

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
