# -*- coding: utf-8 -*-
"""Process and output utilities for the Mininet experiment runners."""
import atexit
import json
import os
import subprocess
import sys
import platform
import time
import urllib.request, urllib.error, urllib.parse

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT = os.path.join(os.path.dirname(CODE), 'results', 'runs')
CONTROLLER_CMD = [sys.executable, '-u',
                  os.path.join(CODE, 'controller', 'start_controller.py'),
                  '--observe-links', '--ofp-listen-host', '127.0.0.1',
                  '--ofp-tcp-listen-port', '6653']


def output_dir(path):
    if not os.path.isdir(path):
        os.makedirs(path)
    if os.listdir(path):
        raise RuntimeError('Use an empty output directory: %s' % path)
    revision = os.environ.get('SDEFIX_SOURCE_REVISION')
    if revision is None:
        try:
            root = os.path.dirname(CODE)
            commit = subprocess.check_output(['git', '-C', root, 'rev-parse', 'HEAD'],
                                             stderr=subprocess.STDOUT)
            status = subprocess.check_output(['git', '-C', root, 'status', '--porcelain'],
                                             stderr=subprocess.STDOUT)
            revision = commit.decode('ascii').strip()
            if status:
                revision += ' (working tree changes)'
        except (OSError, subprocess.CalledProcessError):
            pass
    with open(os.path.join(path, 'run.json'), 'w') as stream:
        json.dump({'revision': revision, 'argv': sys.argv,
                   'platform': platform.platform(), 'python': sys.version},
                  stream, indent=2)
    return path


def mark_complete(outdir):
    with open(os.path.join(outdir, 'complete'), 'w') as stream:
        stream.write('Completed successfully\n')


def stop_process(proc):
    if proc.poll() is None:
        proc.terminate()
    proc.wait()


def process(command, log):
    with open(log, 'w') as output:
        proc = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
    atexit.register(stop_process, proc)
    return proc


def start_controller(outdir):
    proc = process(CONTROLLER_CMD, os.path.join(outdir, 'controller.log'))
    url = 'http://127.0.0.1:8080/v1.0/topology/switches'
    for _ in range(30):
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(url, timeout=1).close()
            return proc
        except (IOError, urllib.error.URLError):
            time.sleep(1)
    raise RuntimeError('OS-Ken API unavailable; see controller.log')


def start_collector(outdir, batch_size=1):
    collector = process([sys.executable, '-u',
                         os.path.join(CODE, 'sdefix', 'collector.py'),
                         '--batch-size', str(batch_size)],
                        os.path.join(outdir, 'collector.log'))
    time.sleep(1)
    if collector.poll() is not None:
        raise RuntimeError('sFlow collector exited; see collector.log')
    return collector


def host_attachment(host):
    peer = host.defaultIntf().link
    port = peer.intf2 if peer.intf1.node is host else peer.intf1
    return int(port.node.dpid, 16), port.node.ports[port]


def host_flow(src, dst):
    return {'srcIP': src.IP(), 'dstIP': dst.IP(),
            'srcMAC': src.MAC(), 'dstMAC': dst.MAC()}


def observed_paths(db, pairs):
    from sdefix.identifier import forwarding_path

    links = list(db.link.find())
    tables = list(db.flowtable.find())
    paths = {}
    for src, dst in pairs:
        flow = host_flow(src, dst)
        path = forwarding_path(links, tables, host_attachment(src),
                               host_attachment(dst), flow)
        if not path:
            raise RuntimeError('Incomplete forwarding path: %s -> %s' %
                               (src.IP(), dst.IP()))
        paths[(src.IP(), dst.IP())] = path
    return paths
