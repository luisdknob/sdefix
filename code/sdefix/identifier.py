#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# identifier.py — SDEFIX Elephant Flow Identifier (reimplementation).
#
# Identification steps:
#   1) load identification rules (`rules`) and thresholds (`threshold`);
#   2) aggregate `samples` per rule: $match on rule fields + $group by
#      {srcIP, dstIP, inputPort, outputPort} with count;
#   3) estimate throughput: bw ~= count * sampling * pkt * 8 / window;
#   4) validate against `flowtable` (2-step): switches whose match covers the
#      flow form the path, ordered along the topology.
import argparse
import datetime
import xml.etree.ElementTree as etree

from pymongo import MongoClient



def load_rules(db):
    return [dict((k, v) for k, v in r.items() if not k.startswith('_'))
            for r in db.rules.find()]


def sample_filter(rule, start, end):
    match = dict(rule)
    match['ts'] = {'$gte': start, '$lt': end}
    return match


def sample_pipeline(rule, start, end):
    return [
        {'$match': sample_filter(rule, start, end)},
        {'$group': {'_id': {'srcIP': '$srcIP', 'dstIP': '$dstIP',
                            'inputPort': '$inputPort',
                            'outputPort': '$outputPort'},
                    'count': {'$sum': 1}}}]


def flow_details(db, rule, sid, start, end):
    """Look up details in the same rule, flow and window as the count."""
    query = sample_filter(rule, start, end)
    query.update(srcIP=sid['srcIP'], dstIP=sid['dstIP'])
    first = list(db.samples.find(query).sort('ts', 1).limit(1))
    last = list(db.samples.find(query).sort('ts', -1).limit(1))
    if not first:
        return '', '', None, None
    doc = first[0]
    return doc.get('srcMAC', ''), doc.get('dstMAC', ''), doc['ts'], last[0]['ts']


def estimate_mbps(count, window_s, sampling=128, pkt=1500):
    """Estimate throughput from samples in the query window."""
    return count * sampling * pkt * 8.0 / (window_s * 1e6)


def _mac(s):
    """Normalize MAC for comparisons (sflowtool prints without colons,
    Ryu REST returns with colons)."""
    return (s or '').replace(':', '').lower()


def switches_for_flow(flowtable, sid):
    """Return the DPIDs whose flow tables contain an entry covering the flow."""
    exact, loose = set(), set()
    for ft in flowtable:
        m = normalized_match(ft)
        dl_type = str(m.get('dl_type', ''))
        if dl_type and dl_type.lower() not in ('0x0800', '2048'):
            continue  # LLDP/ARP-special entries excluded
        if not m.get('dl_dst') or not ft.get('packet_count'):
            continue
        if _mac(m['dl_dst']) != _mac(sid.get('dstMAC', '')):
            continue
        if m.get('dl_src'):
            if _mac(m['dl_src']) == _mac(sid.get('srcMAC', '')):
                exact.add(ft['dpid'])
        else:
            loose.add(ft['dpid'])
    return exact if exact else loose


def order_path(db, dpids):
    """Return a simple candidate path, or an empty list if ambiguous.

    Without host attachments flow-table membership alone cannot establish
    direction. The experiment runners use forwarding_path when it matters.
    """
    nodes = set(int(d) for d in dpids)
    neighbors = dict((d, set()) for d in nodes)
    for lk in db.link.find():
        a, b = int(lk['src']['dpid'], 16), int(lk['dst']['dpid'], 16)
        if a in nodes and b in nodes:
            neighbors[a].add(b)
            neighbors[b].add(a)
    if len(nodes) <= 1:
        return sorted(nodes)
    ends = sorted(n for n in nodes if len(neighbors[n]) == 1)
    if len(ends) != 2 or any(len(ports) > 2 for ports in list(neighbors.values())):
        return []
    path = [ends[0]]
    while True:
        next_hops = neighbors[path[-1]].difference(path)
        if not next_hops:
            break
        path.append(next_hops.pop())
    return path if set(path) == nodes else []


def forwarding_path(links, flowtable, source, destination, flow):
    """Follow installed OF1.0 OUTPUT rules from known (DPID, ofport) pairs."""
    ports = {}
    for link in links:
        left, right = link['src'], link['dst']
        a = (int(left['dpid'], 16), topology_port(left['port_no']))
        b = (int(right['dpid'], 16), topology_port(right['port_no']))
        ports[a], ports[b] = b, a
    packet = {'dl_src': _mac(flow['srcMAC']), 'dl_dst': _mac(flow['dstMAC']),
              'dl_type': 2048, 'nw_src': flow['srcIP'], 'nw_dst': flow['dstIP'],
              'nw_proto': 17, 'nw_tos': 0, 'dl_vlan': 65535,
              'dl_vlan_pcp': 0, 'tp_dst': 5001}
    current = source
    path = []
    while current and current[0] not in path:
        dpid, ingress = current
        path.append(dpid)
        packet['in_port'] = ingress
        candidates = []
        for rule in flowtable:
            if int(rule['dpid']) != dpid:
                continue
            match = normalized_match(rule)
            if any(not packet_matches(key, value, packet)
                   for key, value in list(match.items())):
                continue
            candidates.append(rule)
        if not candidates:
            break
        priority = max(rule['priority'] for rule in candidates)
        actions = set(tuple(rule['actions']) for rule in candidates
                      if rule['priority'] == priority)
        if len(actions) != 1:
            break
        action = actions.pop()
        if len(action) != 1 or not action[0].startswith('OUTPUT:'):
            break
        try:
            output = (dpid, number(action[0].split(':', 1)[1]))
        except ValueError:
            break
        if output == destination:
            return path
        current = ports.get(output)
    return []


def normalized_match(rule):
    """Drop wildcard placeholders emitted by era Ryu OF1.0 REST stats.

    The pilot installs untagged IPv4 rules. Fields with zero or all-zero
    addresses are unused in the recovered learning rules and BAP template.
    """
    wildcard = (0, '0', '0.0.0.0', '0.0.0.0/0', '00:00:00:00:00:00')
    return {key: value for key, value in list((rule.get('match') or {}).items())
            if value not in wildcard}


def topology_port(value):
    return int(value, 16) if isinstance(value, str) else int(value)


def number(value):
    text = str(value)
    return int(text, 16 if text.lower().startswith('0x') else 10)


def packet_matches(key, value, packet):
    if key in ('dl_src', 'dl_dst'):
        value = _mac(value)
    elif key in ('dl_type', 'nw_proto', 'in_port', 'tp_src', 'tp_dst', 'dl_vlan', 'dl_vlan_pcp', 'nw_tos'):
        try:
            value = number(value)
        except ValueError:
            return False
    elif key in ('nw_src', 'nw_dst') and value.endswith('/32'):
        value = value[:-3]
    return packet.get(key) == value


def merge_flows(rows):
    """Combine coverage across switches, retaining one count for bandwidth."""
    merged = {}
    for row in rows:
        sid = row['_id']
        key = (sid['srcIP'], sid['dstIP'])
        if key not in merged:
            merged[key] = {'srcIP': sid['srcIP'], 'dstIP': sid['dstIP'],
                           'inputPort': sid['inputPort'],
                           'outputPort': sid['outputPort'],
                           'count': row['count'], 'path_sample_count': row['count']}
        else:
            merged[key]['count'] += row['count']
            merged[key]['path_sample_count'] = max(merged[key]['path_sample_count'],
                                                   row['count'])
    return list(merged.values())


def identify(db, args):
    end = getattr(args, 'end', None) or datetime.datetime.utcnow()
    start = getattr(args, 'start', None) or end - datetime.timedelta(seconds=args.window)
    window_s = (end - start).total_seconds()
    if window_s <= 0:
        raise ValueError('sample window must have positive duration')
    # flowtable loaded once per identify() call (small tables, era cost model)
    flowtable = list(db.flowtable.find())
    out = []
    for rule in load_rules(db):
        matches = []
        rows = list(db.samples.aggregate(sample_pipeline(rule, start, end)))
        for row in merge_flows(rows):
            sid = {'srcIP': row['srcIP'], 'dstIP': row['dstIP'],
                   'inputPort': row['inputPort'], 'outputPort': row['outputPort']}
            src_mac, dst_mac, first_ts, last_ts = flow_details(db, rule, sid, start, end)
            bw = estimate_mbps(row['path_sample_count'], window_s, args.sampling)
            dur = (last_ts - first_ts).total_seconds() \
                if first_ts and last_ts else 0.0
            if row['count'] == 0 or bw < args.bw or dur < args.dur:
                continue
            fsid = dict(sid)
            fsid['srcMAC'] = src_mac
            fsid['dstMAC'] = dst_mac
            dpids = switches_for_flow(flowtable, fsid)
            matches.append({
                'srcIP': sid['srcIP'], 'dstIP': sid['dstIP'],
                'srcMAC': src_mac, 'dstMAC': dst_mac,
                'count': row['count'], 'est_bw_mbps': round(bw, 2),
                'dur_s': round(dur, 1), 'dpids': sorted(dpids),
                'path': order_path(db, dpids)})
        if matches:
            out.append({'rule': rule, 'match': matches})
    return out


def to_xml(result):
    """Emit the fields shown in the June 2015 API example."""
    root = etree.Element('elephantflows')
    for result_rule in result:
        rule = etree.SubElement(root, 'rule')
        for key, value in sorted(result_rule['rule'].items()):
            if key != 'sampleType':
                etree.SubElement(rule, key).text = str(value)
        for flow in result_rule['match']:
            match = etree.SubElement(rule, 'match')
            for key in ('srcIP', 'dstIP', 'srcMAC', 'dstMAC'):
                etree.SubElement(match, key).text = flow[key]
            path = etree.SubElement(match, 'path')
            for dpid in flow['path']:
                etree.SubElement(path, 'switch').text = '%016x' % int(dpid)
    return etree.tostring(root, encoding='utf-8')


def save_snapshot(db, result):
    """Store identified elephant flows for the recommendation system."""
    snap = {'ts': datetime.datetime.utcnow(),
            'flows': []}
    for r in result:
        for m in r['match']:
            snap['flows'].append({
                'rule': r['rule'], 'srcIP': m['srcIP'], 'dstIP': m['dstIP'],
                'srcMAC': m['srcMAC'], 'dstMAC': m['dstMAC'],
                'inputPort': m.get('inputPort', ''),
                'count': m['count'],
                'path': [int(d) for d in m['path']]})
    db.snapshot.insert_one(snap)
    return snap


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--bw', type=float, default=1.0, help='bandwidth threshold (Mbps)')
    p.add_argument('--dur', type=float, default=10.0, help='duration threshold (s)')
    p.add_argument('--window', type=int, default=30, help='sample window (s)')
    p.add_argument('--sampling', type=int, default=128)
    p.add_argument('--xml', action='store_true')
    args = p.parse_args()

    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    result = identify(db, args)
    if args.xml:
        print(to_xml(result))
    else:
        import json
        print(json.dumps(result, indent=2, default=str))


if __name__ == '__main__':
    main()
