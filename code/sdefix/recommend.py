#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# recommend.py — SDEFIX recommendation system + BAP template (reimplementation).
#
# BAP recomputes the shortest path with link penalties and installs
# directional IPv4/UDP rules through Ryu REST.
import argparse
from bson.objectid import ObjectId
import json
import time
import urllib.request, urllib.error, urllib.parse

from pymongo import MongoClient

RYU = 'http://127.0.0.1:8080'
W_PATH = 5     # Penalty for links on the original path
W_EXCL = 10    # Penalty for operator-excluded links
RULE_PRIORITY = 10000
# BAP rules must outrank the learning rules at OFP_DEFAULT_PRIORITY (32768).
EFFECTIVE_PRIORITY = 32769
RULE_IDLE_TIMEOUT = 30

import networkx as nx


def build_graph(db):
    """Topology graph with weight 1 per link (retriever's `link` docs)."""
    g = nx.Graph()
    for lk in db.link.find():
        a = int(lk['src']['dpid'], 16)
        b = int(lk['dst']['dpid'], 16)
        g.add_edge(a, b, weight=1)
        # remember switch ports toward each neighbor
        g[a][b]['port_%d' % a] = port_number(lk['src']['port_no'])
        g[a][b]['port_%d' % b] = port_number(lk['dst']['port_no'])
    return g


def port_number(value):
    return int(value, 16) if isinstance(value, str) else int(value)


def bap_recommendation(g, flow, exclude=()):
    """Compute the alternate route with per-flow weights."""
    original = [int(d) for d in flow['path']]
    if len(original) < 2:
        raise ValueError('BAP needs a complete path between two switches')
    entry, exit_ = original[0], original[-1]
    g = g.copy()
    # +5 on the links of the original path (both directions)
    for a, b in zip(original, original[1:]):
        if g.has_edge(a, b):
            g[a][b]['weight'] += W_PATH
    # +10 on operator-excluded links
    for a, b in exclude:
        if g.has_edge(a, b):
            g[a][b]['weight'] += W_EXCL
    sp = nx.shortest_path(g, entry, exit_, weight='weight')
    revert = sp[::-1]
    return sp, revert


def mac_colon(m):
    """sflowtool prints MACs without colons; Ryu REST expects colon format."""
    m = (m or '').replace(':', '').lower()
    return ':'.join(m[i:i + 2] for i in range(0, 12, 2))


def path_rules(path, g, flow, reverse=False):
    """Install IP/UDP rules for the measured elephant, in each direction."""
    src, dst = ('dst', 'src') if reverse else ('src', 'dst')
    match = {'dl_src': mac_colon(flow[src + 'MAC']),
             'dl_dst': mac_colon(flow[dst + 'MAC']),
             'nw_src': flow[src + 'IP'], 'nw_dst': flow[dst + 'IP'],
             'dl_type': 2048, 'nw_proto': 17,
             ('tp_src' if reverse else 'tp_dst'): 5001}
    return [{
        'dpid': a, 'match': dict(match), 'priority': EFFECTIVE_PRIORITY,
        'idle_timeout': RULE_IDLE_TIMEOUT,
        'actions': [{'type': 'OUTPUT', 'port': g[a][b]['port_%d' % a]}],
    } for a, b in zip(path, path[1:])]


def install_rule(rule):
    body = json.dumps(rule).encode()
    req = urllib.request.Request(RYU + '/stats/flowentry/add', body,
                          {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=5) as response:
        result = json.load(response)
    if result.get('status') != 'submitted':
        raise RuntimeError('flowentry/add response: %s' % result)
    return result


def run_bap(db, snapshot_id=None, exclude=(), dry_run=False, rule_cookie=None):
    """Snapshot Load -> Template Execution -> Rules Installation (E2.a)."""
    t0 = time.time()
    q = {'_id': ObjectId(snapshot_id)} if snapshot_id else {}
    snaps = list(db.snapshot.find(q).sort('ts', -1).limit(1))
    if not snaps:
        raise SystemExit('no snapshots found')
    snap = snaps[0]
    t_load = time.time() - t0

    t1 = time.time()
    g = build_graph(db)
    recommendations = []
    for flow in snap['flows']:
        sp, rev = bap_recommendation(g, flow, exclude=exclude)
        rules = path_rules(sp, g, flow) + path_rules(rev, g, flow, reverse=True)
        recommendations.append({
            'flow': {'srcIP': flow['srcIP'], 'dstIP': flow['dstIP'],
                     'srcMAC': flow['srcMAC'], 'dstMAC': flow['dstMAC']},
            'new_path': sp, 'old_path': [int(d) for d in flow['path']],
            'rules': rules})
    t_exec = time.time() - t1

    t2 = time.time()
    n_ok = 0
    if not dry_run:
        for rec in recommendations:
            for rule in rec['rules']:
                if rule_cookie is not None:
                    rule['cookie'] = rule_cookie
                install_rule(rule)
                n_ok += 1
    t_install = time.time() - t2

    return {
        'phases_s': {'snapshot_load': t_load,
                     'template_execution': t_exec,
                     'rules_installation': t_install,
                     'rules_installed': n_ok},
        'recommendations': recommendations}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--snapshot')
    p.add_argument('--exclude', nargs='*', default=[],
                   help='penalized links as decimal or 0x-prefixed dpid pairs')
    p.add_argument('--dry-run', action='store_true')
    args = p.parse_args()

    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    try:
        exclude = [tuple(int(dpid, 0) for dpid in pair.split(','))
                   for pair in args.exclude]
        if any(len(pair) != 2 for pair in exclude):
            p.error('each --exclude value needs two DPIDs')
    except ValueError:
        p.error('invalid DPID in --exclude')
    res = run_bap(db, args.snapshot, exclude=exclude, dry_run=args.dry_run)
    print(json.dumps(res, indent=2, default=str))


if __name__ == '__main__':
    main()
