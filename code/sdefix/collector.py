#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# collector.py — SDEFIX sFlow Collector (reimplementation).
# Runs sflowtool listening on 6343 and stores samples into MongoDB:
#   - `sflowpackets` collection: raw sflowtool sample
#   - `samples` collection: parsed sample fields
#     {srcIP, dstIP, srcMAC, dstMAC, inputPort, outputPort, ipProtocol,
#      UDPSrcPort/TCPSrcPort, UDPDstPort/TCPDstPort, sampledPacketSize,
#      sampleType, sourceId, ts}
import argparse
import subprocess
import datetime
import signal
import time

from pymongo import MongoClient

MONGO = 'mongodb://127.0.0.1:27017'
SFLOW_PORT = 6343
LISTEN_CMD = ['sflowtool', '-p', str(SFLOW_PORT)]


def parse_sample(block):
    """Parse one startSample..endSample block from sflowtool 3.36 text output.

    Actual format (verified against sflowtool 3.36): one `key value` pair per
    line (space-separated, no colons), with section markers such as
    'startSample ----' and 'endSample ----'.
    """
    fields = {}
    for line in block.splitlines():
        line = line.strip()
        if not line or line.startswith(('startSample', 'endSample',
                                       'startDatagram', 'endDatagram')):
            continue
        parts = line.split(None, 1)
        if len(parts) == 2:
            fields[parts[0]] = parts[1].strip()
    return fields


def to_sample(fields, raw):
    sample = {
        'sampleType': fields.get('sampleType', ''),
        'sourceId': fields.get('sourceId', ''),
        'agentSubId': fields.get('agentSubId', ''),
        'srcMAC': fields.get('srcMAC', ''),
        'dstMAC': fields.get('dstMAC', ''),
        'srcIP': fields.get('srcIP', ''),
        'dstIP': fields.get('dstIP', ''),
        'inputPort': fields.get('inputPort', ''),
        'outputPort': fields.get('outputPort', ''),
        'ipProtocol': fields.get('IPProtocol', ''),
        'sampledPacketSize': fields.get('sampledPacketSize', ''),
        'meanSkipCount': fields.get('meanSkipCount', ''),
        'ts': datetime.datetime.utcnow(),
        'raw': raw,
    }
    for k in ('UDPSrcPort', 'UDPDstPort', 'TCPSrcPort', 'TCPDstPort',
              'srcVlan', 'dstVlan'):
        if k in fields:
            sample[k] = fields[k]
    return sample


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch-size', type=int, default=1)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error('batch size must be positive')
    db = MongoClient(MONGO).sdefix
    db.samples.create_index(
        [('srcIP', 1), ('dstIP', 1), ('inputPort', 1), ('outputPort', 1)])
    print('collector: listening for sFlow on udp/%d...' % SFLOW_PORT)
    proc = subprocess.Popen(LISTEN_CMD, stdout=subprocess.PIPE, text=True)
    block = []
    dg_fields = {}   # datagram header fields (agentSubId, agent, ...)
    raw_batch, sample_batch = [], []
    last_write = time.time()

    def flush():
        if raw_batch:
            db.sflowpackets.insert_many(raw_batch)
            db.samples.insert_many(sample_batch)
            del raw_batch[:]
            del sample_batch[:]

    def stop(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    try:
        for line in iter(proc.stdout.readline, ''):
            if line.startswith('startDatagram'):
                dg_fields = {}
                block = []
            elif line.startswith('startSample'):
                block = [line]
            elif line.startswith('endSample'):
                block.append(line)
                raw = '\n'.join(block)
                fields = parse_sample(raw)
                # datagram-level fields (e.g. agentSubId) identify the
                # source bridge and are outside the sample block (sflowtool
                # 3.36 format) — merge them into the sample fields.
                for k, v in dg_fields.items():
                    fields.setdefault(k, v)
                if fields.get('sampleType') == 'FLOWSAMPLE':
                    raw_batch.append({'raw': raw, 'ts': datetime.datetime.utcnow()})
                    sample_batch.append(to_sample(fields, raw))
                    if len(raw_batch) >= args.batch_size or time.time() - last_write >= 0.1:
                        flush()
                        last_write = time.time()
                block = []
            elif not block:
                # header line of the current datagram, before any sample
                parts = line.strip().split(None, 1)
                if len(parts) == 2:
                    dg_fields[parts[0]] = parts[1].strip()
            else:
                block.append(line)
        raise RuntimeError('sflowtool stopped unexpectedly')
    except SystemExit:
        flush()
        raise
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait()


if __name__ == '__main__':
    main()
