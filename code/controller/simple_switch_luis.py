# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# Recovered Ryu learning switch with the initialization guard below.
# The parent SDEFIX release preserves the recovered source.
# App Ryu dos experimentos NOMS/ISCC: learning switch OF 1.0 + flood restrito
# a arvore geradora minima (nx.minimum_spanning_tree) — o "default routing".
# Rodar com: os_ken-manager --observe-links simple_switch_luis.py
# The runtime copy initializes the spanning tree before topology discovery.
# ---------------------------------------------------------------------------
# Copyright (C) 2011 Nippon Telegraph and Telephone Corporation.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
# implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
An OpenFlow 1.0 L2 learning switch implementation.
"""


from os_ken.base import app_manager
from os_ken.controller import ofp_event
from os_ken.controller.handler import MAIN_DISPATCHER, CONFIG_DISPATCHER, HANDSHAKE_DISPATCHER
from os_ken.controller.handler import set_ev_cls
from os_ken.ofproto import ofproto_v1_0
from os_ken.lib.mac import haddr_to_bin
from os_ken.lib.packet import packet
from os_ken.lib.packet import ethernet, ipv4, arp
from os_ken.lib.packet import ether_types
from os_ken.topology import event, switches, api
import networkx as nx

class SimpleSwitch(app_manager.OSKenApp):
    OFP_VERSIONS = [ofproto_v1_0.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(SimpleSwitch, self).__init__(*args, **kwargs)
        self.topo = nx.Graph()
        self.mac_to_port = {}
        # RECONSTRUCTION PATCH: initialize self.T up front. The
        # original creates self.T only on the first EventLinkAdd, so any
        # packet_in arriving before the first link (e.g. the IPv6 RA/RS
        # noise modern kernels emit on veth creation) raises AttributeError
        # and permanently kills this app's event loop, turning the network
        # into a black hole. One line; no behavior change after links load.
        self.T = nx.Graph()

    def add_flow(self, datapath, in_port, dst, actions):
        ofproto = datapath.ofproto

        match = datapath.ofproto_parser.OFPMatch(
            in_port=in_port, dl_dst=haddr_to_bin(dst))
        #print(match)

        mod = datapath.ofproto_parser.OFPFlowMod(
            datapath=datapath, match=match, cookie=0,
            command=ofproto.OFPFC_ADD, idle_timeout=0, hard_timeout=0,
            priority=ofproto.OFP_DEFAULT_PRIORITY,
            flags=ofproto.OFPFF_SEND_FLOW_REM, actions=actions)
        datapath.send_msg(mod)

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def _packet_in_handler(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        ofproto = datapath.ofproto

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)

        if eth.ethertype == ether_types.ETH_TYPE_LLDP:
            # ignore lldp packet
            return
        dst = eth.dst
        src = eth.src

        dpid = datapath.id
        self.mac_to_port.setdefault(dpid, {})

        self.logger.info("packet in %s %s %s %s", dpid, src, dst, msg.in_port)

        # learn a mac address to avoid FLOOD next time.
        self.mac_to_port[dpid][src] = msg.in_port

        if dst in self.mac_to_port[dpid]:
            out_port = self.mac_to_port[dpid][dst]
            actions = [datapath.ofproto_parser.OFPActionOutput(out_port)]
        else:
            out_port = None

        # install a flow to avoid packet_in next time
        if out_port:
            self.add_flow(datapath, msg.in_port, dst, actions)

        self.flood(datapath, msg)

    def flood(self, datapath, msg):

        port_nos = []
        temp = []
        for relation in self.T.edges():
                con = None

                if datapath.id == relation[0]:
                        con = relation[1]
                elif datapath.id == relation[1]:
                        con = relation[0]

                if con:
                        for port in self.topo.nodes[datapath.id]['ports']:
                                if 'con' in list(port.keys()):
                                        if con == port['con']:
                                                if int(port['port_no'],16) != msg.in_port:
                                                        if not int(port['con']) in temp:
                                                                port_nos.append(int(port['port_no'],16))
                                                                temp.append(int(port['con']))
                                                                #print temp
                                                else:
                                                        temp.append(port['con'])
                                else:
                                        if int(port['port_no'],16) != msg.in_port:
                                                port_nos.append(int(port['port_no'],16))

        actions = []
        #print self.topo.nodes[datapath.id]['ports']
        if port_nos:
                #print "SERAO ACTIONS: {}".format(port_nos)
                for port_no in port_nos:
                        actions.append(datapath.ofproto_parser.OFPActionOutput(port_no))

        data = None
        if msg.buffer_id == datapath.ofproto.OFP_NO_BUFFER:
                data = msg.data

        if actions:
                out = datapath.ofproto_parser.OFPPacketOut(
                datapath=datapath, buffer_id=msg.buffer_id, in_port=msg.in_port,
                actions=actions, data=data)
                datapath.send_msg(out)

    @set_ev_cls(ofp_event.EventOFPPortStatus, MAIN_DISPATCHER)
    def _port_status_handler(self, ev):
        msg = ev.msg
        reason = msg.reason
        port_no = msg.desc.port_no

        ofproto = msg.datapath.ofproto
        if reason == ofproto.OFPPR_ADD:
            self.logger.info("port added %s", port_no)
        elif reason == ofproto.OFPPR_DELETE:
            self.logger.info("port deleted %s", port_no)
        elif reason == ofproto.OFPPR_MODIFY:
            self.logger.info("port modified %s", port_no)
        else:
            self.logger.info("Illeagal port state %s %s", port_no, reason)

    @set_ev_cls(event.EventSwitchEnter)
    def _topo_switch_enter(self, ev):
        switch = ev.switch.to_dict()
        self.topo.add_node(int(switch['dpid'],16), ports=[])
        for port in switch.get("ports"):
                self.topo.nodes[int(switch.get("dpid"),16)]['ports'].append({"hw_addr": port.get("hw_addr"), "port_no":port.get("port_no")})
        print(("Adicionado Switch {}".format(switch['dpid'])))

    @set_ev_cls(event.EventSwitchLeave)
    def _topo_switch_leave(self, ev):
        print(("Switch Removido: {}".format(ev.switch.dp.id)))

    @set_ev_cls(event.EventLinkAdd)
    def _topo_link_add(self, ev):
        link = ev.link.to_dict()

        src_pack = link.get("src")
        dst_pack = link.get("dst")

        self.topo.add_edge(int(src_pack.get("dpid"), 16),int(dst_pack.get("dpid"), 16), weight=1)

        src_index = next(index for (index, d) in enumerate(self.topo.nodes[int(src_pack.get("dpid"), 16)]['ports']) if d["port_no"] == src_pack.get("port_no"))

        self.topo.nodes[int(src_pack.get("dpid"), 16)]['ports'][src_index]["con"] = int(dst_pack.get("dpid"), 16)

        dst_index = next(index for (index, d) in enumerate(self.topo.nodes[int(dst_pack.get("dpid"), 16)]['ports']) if d["port_no"] == dst_pack.get("port_no"))

        self.topo.nodes[int(dst_pack.get("dpid"), 16)]['ports'][dst_index]["con"] = int(src_pack.get("dpid"), 16)

        print(("Link entre {} e {} adicionado".format(ev.link.src.name, ev.link.dst.name)))

        self.T = nx.minimum_spanning_tree(self.topo)

    @set_ev_cls(event.EventLinkDelete)
    def _topo_link_delete(self, ev):
        print(("Link entre {} e {} removido".format(ev.link.src.name, ev.link.dst.name)))
