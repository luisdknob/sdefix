"""Loopback HTTP interface for the SDEFIX experiment runners."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

from os_ken.app.ofctl import api as ofctl_api
from os_ken.base.app_manager import OSKenApp
from os_ken.lib import ofctl_v1_0
from os_ken.ofproto import ofproto_v1_0
from os_ken.topology import api as topology


class ExperimentAPI(OSKenApp):
    OFP_VERSIONS = [ofproto_v1_0.OFP_VERSION]

    def start(self):
        controller = self

        class Handler(BaseHTTPRequestHandler):
            def respond(self, operate):
                try:
                    data = operate()
                    status = 200
                except (KeyError, ValueError) as error:
                    status, data = 400, {'error': str(error)}
                except LookupError as error:
                    status, data = 404, {'error': str(error)}
                except Exception as error:
                    controller.logger.exception('Experiment API request failed')
                    status, data = 500, {'error': str(error)}
                payload = json.dumps(data).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self.respond(lambda: controller.read(self.path))

            def do_POST(self):
                if self.path != '/stats/flowentry/add':
                    self.send_error(404)
                    return
                self.respond(lambda: controller.install(
                    json.loads(self.rfile.read(int(self.headers['Content-Length'])))))

            def log_message(self, format, *args):
                pass

        task = super().start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 8080), Handler)
        self.http_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.http_thread.start()
        return task

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.http_thread.join()
        super().close()

    def datapath(self, dpid):
        datapath = ofctl_api.get_datapath(self, int(dpid))
        if datapath is None:
            raise LookupError('Switch %s is disconnected' % dpid)
        return datapath

    def read(self, path):
        if path == '/v1.0/topology/switches':
            return [switch.to_dict() for switch in topology.get_switch(self)]
        if path == '/v1.0/topology/links':
            return [link.to_dict() for link in topology.get_link(self)]
        prefix, _, dpid = path.rpartition('/')
        if prefix not in ('/stats/flow', '/stats/port'):
            raise LookupError('Unknown endpoint')
        dp = self.datapath(dpid)
        parser = dp.ofproto_parser
        if prefix == '/stats/port':
            request = parser.OFPPortStatsRequest(dp, 0, dp.ofproto.OFPP_NONE)
            replies = ofctl_api.send_msg(self, request, parser.OFPPortStatsReply, True)
            return {dpid: [{'port_no': entry.port_no, 'rx_bytes': entry.rx_bytes,
                            'tx_bytes': entry.tx_bytes}
                           for reply in replies for entry in reply.body]}

        match = ofctl_v1_0.to_match(dp, {})
        request = parser.OFPFlowStatsRequest(dp, 0, match, 0xff, dp.ofproto.OFPP_NONE)
        replies = ofctl_api.send_msg(self, request, parser.OFPFlowStatsReply, True)
        return {dpid: [{'match': ofctl_v1_0.match_to_str(entry.match),
                        'actions': ofctl_v1_0.actions_to_str(entry.actions),
                        'priority': entry.priority, 'cookie': entry.cookie,
                        'packet_count': entry.packet_count}
                       for reply in replies for entry in reply.body]}

    def install(self, rule):
        dp = self.datapath(rule['dpid'])
        ofctl_v1_0.mod_flow_entry(dp, rule, dp.ofproto.OFPFC_ADD)
        return {'status': 'submitted'}
