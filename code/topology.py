#!/usr/bin/python
# -*- coding: utf-8 -*-
# topology.py — simplified AMS-IX Mininet topologies for the SDEFIX
# reproduction. See DECISIONS.md for the topology presets.
# Usage: python topology.py <preset> [hosts_per_edge]
import sys
import re
import subprocess
from mininet.topo import Topo

_UUID_RE = re.compile(r'^[0-9a-f-]{36}$')


class IXPTopo(Topo):
    """IXP topology with fixed hex-16 DPIDs (as in the original artifacts)."""

    CORE = ['201', '202', '203']  # full core triangle

    def __init__(self, preset='small-ixp', hosts_per_edge=2, triangle=None):
        self.preset = preset
        self.hosts_per_edge = hosts_per_edge
        self.triangle = preset == 'small-ixp' if triangle is None else triangle
        Topo.__init__(self)

    def dpid(self, n):
        return '0000000000000' + n

    def build(self):
        cores = self.CORE
        for c in cores:
            self.addSwitch('s%s' % c, dpid=self.dpid(c))
        self.addLink('s201', 's202')
        if self.triangle:
            self.addLink('s201', 's203')
        self.addLink('s202', 's203')

        if self.preset == 'small-ixp':
            edges = [('101', ['s201']), ('104', ['s202'])]
        elif self.preset in ('noms', 'noms-tree'):
            edges = [('101', ['s201', 's202']), ('102', ['s201', 's202']),
                     ('103', ['s201', 's202']), ('104', ['s201', 's202']),
                     ('105', ['s203']), ('106', ['s203']),
                     ('107', ['s203']), ('108', ['s203'])]
        elif self.preset == 'iscc':
            edges = [('101', ['s201', 's202']), ('102', ['s201', 's202']),
                     ('103', ['s201', 's202']), ('104', ['s201', 's202']),
                     ('105', ['s203']), ('106', ['s203'])]
        else:
            raise ValueError('unknown preset: %s' % self.preset)

        if self.preset == 'noms-tree':
            # Keep all switches while giving every pair a unique physical path.
            edges = [(name, [uplinks[i % len(uplinks)]])
                     for i, (name, uplinks) in enumerate(edges)]
        for ename, cores_link in edges:
            self.addSwitch('s%s' % ename, dpid=self.dpid(ename))
            for c in cores_link:
                self.addLink('s%s' % ename, c)
            for i in range(1, self.hosts_per_edge + 1):
                h = self.addHost('h%s%s' % (ename, i))
                self.addLink(h, 's%s' % ename)


def configure_sflow(net, sampling=128, polling=10, target='127.0.0.1:6343'):
    """Attach an sFlow row to each bridge and return its UUID."""
    uuids = {}
    for sw in net.switches:
        cmd = ['ovs-vsctl', '--', '--id=@sf', 'create', 'sFlow',
               'agent=lo', 'target="%s"' % target, 'sampling=%d' % sampling,
               'polling=%d' % polling, '--', 'set', 'Bridge', sw.name,
               'sflow=@sf']
        out = subprocess.check_output(cmd).decode('ascii').strip()
        if not _UUID_RE.match(out):
            raise RuntimeError('sFlow configuration failed for %s: %s' % (sw.name, out))
        uuids[sw.name] = out
    return uuids


def restart_sampling(net, sampling):
    """Replace the bridge rows and restart OVS to apply the sampling rate."""
    configure_sflow(net, sampling)
    subprocess.check_call(['/usr/share/openvswitch/scripts/ovs-ctl',
                           '--system-id=random', 'restart'])


def main():
    preset = sys.argv[1] if len(sys.argv) > 1 else 'small-ixp'
    hpe = int(sys.argv[2]) if len(sys.argv) > 2 else 2
    topo = IXPTopo(preset, hpe)
    import json
    print json.dumps(topo.nodes(), indent=0)


if __name__ == '__main__':
    main()
