#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Paired iperf 2 UDP senders and receivers for the SDEFIX pilots."""
import atexit
import csv
import os
import random
import subprocess
import tempfile
import time


class Traffic(object):
    def __init__(self, outdir):
        self.directory = tempfile.mkdtemp(prefix='iperf-', dir=outdir)
        self.clients = []
        self.servers = []
        self.flows = []
        self.client_deadline = None
        atexit.register(self.close)

    def spawn(self, host, command, log):
        with open(log, 'w') as output:
            return host.popen(command, stdout=output, stderr=subprocess.STDOUT)

    def running(self):
        return bool(self.clients) and all(p.poll() is None for p in self.clients)

    def close(self):
        processes = self.clients + self.servers
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
        # Older iperf receivers can stall while joining their worker threads.
        deadline = time.time() + 3
        while time.time() < deadline and any(p.poll() is None for p in processes):
            time.sleep(0.05)
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait()

    def wait(self):
        try:
            while any(p.poll() is None for p in self.clients):
                if time.time() >= self.client_deadline:
                    raise RuntimeError('iperf clients did not finish; see %s' % self.directory)
                time.sleep(0.05)
            if any(p.returncode for p in self.clients):
                raise RuntimeError('iperf client failed; see %s' % self.directory)
            for src, dst, port, log in self.flows:
                if not received(log, src, dst, port):
                    raise RuntimeError('No UDP delivery %s -> %s:%d; see %s' %
                                       (src, dst, port, log))
        finally:
            self.close()

    def __iter__(self):
        return iter(self.clients)


def received(log, src, dst, port):
    port = str(port)
    with open(log) as stream:
        for row in csv.reader(stream):
            if len(row) < 9 or not row[7].isdigit() or int(row[7]) == 0:
                continue
            if row[1] == src and row[3:5] == [dst, port]:
                return True
            # iperf 2.0.5 reports the local receiver endpoint first.
            if row[1:3] == [dst, port] and row[3] == src:
                return True
    return False


def run(net, pairs, duration=60, elephant_mbps=10, mouse_lo=0.5,
        mouse_hi=1.0, n_mice=2, stagger=0.2, outdir=None, seed=0):
    traffic = Traffic(outdir)
    pending = []
    rng = random.Random(seed)
    try:
        for i, (src, dst) in enumerate(pairs):
            rates = [elephant_mbps] + [
                round(rng.uniform(mouse_lo, mouse_hi), 2) for _ in range(n_mice)]
            for port, rate in enumerate(rates, 5001):
                prefix = os.path.join(traffic.directory, '%d-%d' % (i, port))
                log = prefix + '-receiver.csv'
                traffic.servers.append(traffic.spawn(dst,
                    ['stdbuf', '-oL', 'iperf', '-s', '-u', '-p', str(port), '-y', 'C'], log))
                traffic.flows.append((src.IP(), dst.IP(), port, log))
                pending.append((src, dst.IP(), port, rate, prefix + '-sender.csv'))
        time.sleep(0.5)
        if not pending or any(p.poll() is not None for p in traffic.servers):
            raise RuntimeError('iperf receivers unavailable; see %s' % traffic.directory)
        for src, ip, port, rate, log in pending:
            traffic.clients.append(traffic.spawn(src,
                ['iperf', '-u', '-c', ip, '-p', str(port), '-b', str(round(rate * 1e6)),
                 '-t', str(duration), '-y', 'C'], log))
            if port == 5001 + n_mice:
                time.sleep(stagger)
        traffic.client_deadline = time.time() + duration + 12
    except BaseException:
        traffic.close()
        raise
    return traffic


def wait(traffic):
    return traffic.wait()
