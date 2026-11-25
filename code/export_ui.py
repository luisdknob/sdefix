#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# export_ui.py — dumps topology and the latest snapshot to JSON for the
# minimal UI (ui/index.html). Era system had a Django+D3 admin interface;
# this reproduction ships a minimal static viewer.
import json
import os
import sys

from pymongo import MongoClient


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    outdir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, 'ui', 'data')
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix

    nodes = []
    for sw in db.switch.find():
        dpid = sw['dpid']
        core = int(dpid, 16) >> 8 == 2
        nodes.append({'dpid': dpid,
                      'label': 'DPID %d' % int(dpid, 16),
                      'core': core})
    links = []
    for lk in db.link.find():
        links.append({'src': lk['src']['dpid'], 'dst': lk['dst']['dpid']})

    snap = db.snapshot.find().sort('ts', -1).limit(1)
    flows = []
    for s in snap:
        for f in s['flows']:
            flows.append({
                'srcIP': f['srcIP'], 'dstIP': f['dstIP'],
                'srcMAC': f.get('srcMAC', ''), 'dstMAC': f.get('dstMAC', ''),
                'count': f.get('count'),
                'path': ['%016x' % int(d) for d in f['path']]})

    if not os.path.exists(outdir):
        os.makedirs(outdir)
    with open(os.path.join(outdir, 'topology.json'), 'w') as f:
        json.dump({'nodes': nodes, 'links': links}, f, indent=1)
    with open(os.path.join(outdir, 'snapshot.json'), 'w') as f:
        json.dump({'flows': flows}, f, indent=1)
    print('exported %d nodes, %d links, %d elephant flows -> %s' % (
        len(nodes), len(links), len(flows), outdir))


if __name__ == '__main__':
    main()
