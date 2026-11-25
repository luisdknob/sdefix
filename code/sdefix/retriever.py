#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# retriever.py — SDEFIX Topology/Flow Table retrievers (reimplementation).
# This reconstruction uses separate Ryu topology and per-switch flow calls:
#   1) flow tables -> `flowtable` collection (one doc per entry, dpid as
#      decimal string)
#   2) topology    -> `switch` and `link` collections
import datetime
import json
import time
import urllib.request, urllib.error, urllib.parse

from pymongo import MongoClient

RYU = 'http://127.0.0.1:8080'
INTERVAL = 10


def get(path):
    resp = urllib.request.urlopen(RYU + path, timeout=5)
    return json.loads(resp.read())


def fetch_flowtables(db, switches):
    documents = []
    for sw in switches:
        dpid = str(int(sw['dpid'], 16))
        flows = get('/stats/flow/%s' % dpid)
        for entry in flows[dpid]:
            doc = {'dpid': dpid, 'ts': datetime.datetime.utcnow()}
            doc.update(entry)  # {match:{dl_src,...}, actions:[...], priority,...}
            documents.append(doc)
    db.flowtable.delete_many({})
    if documents:
        db.flowtable.insert_many(documents)


def tick(db, strict=False):
    try:
        switches = get('/v1.0/topology/switches')
        links = get('/v1.0/topology/links')
        fetch_flowtables(db, switches)
        for collection, documents in ((db.switch, switches), (db.link, links)):
            collection.delete_many({})
            if documents:
                collection.insert_many(documents)
        n_sw = db.switch.count_documents({})
        n_ft = db.flowtable.count_documents({})
        print('[retriever] t=%s switches=%d flowtable=%d' % (
            datetime.datetime.now().strftime('%H:%M:%S'), n_sw, n_ft))
    except Exception as e:
        if strict:
            raise
        print('[retriever] error: %s' % e)


def main():
    db = MongoClient('mongodb://127.0.0.1:27017').sdefix
    db.flowtable.create_index([('dpid', 1)])
    while True:
        tick(db)
        time.sleep(INTERVAL)


if __name__ == '__main__':
    main()
