#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify capture, classification, forwarding and historical XML fields."""
import argparse
import atexit
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'code'))
os.environ['LC_ALL'] = 'C'

from mininet.net import Mininet
from mininet.node import OVSSwitch, RemoteController
from pymongo import MongoClient
from run_e1b import EXPECTED
from sdefix import identifier, lab
from sdefix.retriever import tick
from topology import IXPTopo, configure_sflow
from trafficgen import run, wait


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--outdir', default=os.path.join(lab.OUTPUT, 'smoke-cycle'))
    args = p.parse_args()
    outdir = lab.output_dir(args.outdir)
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    for collection in ('samples', 'sflowpackets', 'rules'):
        db[collection].delete_many({})
    lab.start_controller(outdir)
    net = Mininet(topo=IXPTopo('small-ixp', 1, triangle=False),
                  switch=OVSSwitch, controller=RemoteController)
    atexit.register(net.stop)
    net.start()
    configure_sflow(net, sampling=128)
    time.sleep(12)
    src, dst = net.get('h1011', 'h1041')
    pairs = [(src, dst)]
    if net.ping([src, dst]) != 0:
        raise RuntimeError('Baseline connectivity failed')
    db.rules.insert_one({'dstIP': dst.IP(), 'sampleType': 'FLOWSAMPLE',
                     'UDPDstPort': '5001'})
    collector = lab.start_collector(outdir)
    wait(run(net, pairs, duration=20, n_mice=2, outdir=outdir))
    if collector.poll() is not None:
        raise RuntimeError('sFlow collector failed')
    tick(db, strict=True)
    args.window, args.sampling, args.bw, args.dur = 60, 128, 1.0, 2.0
    result = identifier.identify(db, args)
    identified = [(m['srcIP'], m['dstIP']) for r in result for m in r['match']]
    pair = src.IP(), dst.IP()
    actual = lab.observed_paths(db, pairs)
    if identified != [pair] or actual[pair] != EXPECTED:
        raise RuntimeError('Unexpected identification or path')
    result[0]['match'][0]['path'] = actual[pair]
    xml = identifier.to_xml(result)
    with open(os.path.join(outdir, 'flows.xml'), 'wb') as stream:
        stream.write(xml)
    print(xml)

    lab.mark_complete(outdir)


if __name__ == '__main__':
    main()
