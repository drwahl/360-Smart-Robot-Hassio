"""S8 local bridge: readonly status/map/history API and local consumable baselines.

Run with S8_BIND=127.0.0.1 by default. For LAN access set S8_BIND to the
bridge host's LAN address and supply S8_TOKEN_FILE. Never
expose the endpoint directly to the Internet. All robot commands are disabled.
"""
import json
import logging
import os
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs

from s8_local import Store, map_metadata, render_map

STATE = Store(os.environ.get('S8_STATE', str(Path(__file__).with_name('state.sqlite3'))))
LOCK = threading.RLock()
TOKEN_PATH = os.environ.get('S8_TOKEN_FILE')
TOKEN = Path(TOKEN_PATH).read_text().strip() if TOKEN_PATH else None
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('s8')


def ingest(msg):
    with LOCK:
        return _ingest_locked(msg)


def _ingest_locked(msg):
    data = msg.get('data') or msg.get('cache') or {}
    if not isinstance(data, dict): return
    info = data.get('infoType')
    if info == 20001 and isinstance(data.get('data'),dict):
        STATE.update_status(data['data'])
    elif info == 20002 and isinstance(data.get('data'),dict):
        try:
            STATE.put_map(data['data'])
            STATE.set_state('map_id', {'map_id': data['data']['mapId']})
        except (KeyError, ValueError) as e:
            log.warning('Ignoring invalid map: %s', e)
    if isinstance(data.get('materialStatus'),dict):
        STATE.update_material(data['materialStatus'])
    STATE.current['link'] = {key:msg.get(key) for key in ('robot_connected','cloud_connected')}


def socket_reader():
    """Reconnect to the proxy. Never transmit a command to the robot."""
    while True:
        try:
            with socket.create_connection((os.environ.get('S8_PROXY','127.0.0.1'),4468),5) as sock:
                sock.settimeout(30); log.info('proxy control stream connected')
                buffer = b''
                while True:
                    chunk = sock.recv(65536)
                    if not chunk: break
                    buffer += chunk
                    while len(buffer)>=4:
                        if buffer[:2]!=b'\x16\x16': raise ValueError('invalid control frame')
                        n = struct.unpack('>H',buffer[2:4])[0]
                        if len(buffer)<n+4: break
                        ingest(json.loads(buffer[4:4+n])); buffer=buffer[4+n:]
        except (OSError, ValueError, json.JSONDecodeError) as e:
            log.warning('proxy stream lost: %s', e)
            STATE.current['link'] = {'robot_connected':False,'cloud_connected':False}
        time.sleep(5)


class API(BaseHTTPRequestHandler):
    def auth(self):
        # If bound to loopback without token, only local processes may call.
        if TOKEN is None: return self.client_address[0] in ('127.0.0.1','::1')
        import hmac
        return hmac.compare_digest(self.headers.get('Authorization',''), 'Bearer '+TOKEN)

    def reply(self, status, body, content_type='application/json'):
        if not isinstance(body,bytes): body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        with LOCK:
            return self._get_locked()

    def _get_locked(self):
        if not self.auth(): return self.reply(401,{'error':'unauthorized'})
        path = urlsplit(self.path).path
        try:
            if path == '/api/status':
                return self.reply(200,{'status':STATE.get_state('status'),
                                       'link':STATE.current.get('link',{'robot_connected':False}),
                                       'active_map':STATE.get_state('map_id').get('map_id')})
            if path == '/api/maps': return self.reply(200,STATE.maps())
            if path == '/api/materials': return self.reply(200,STATE.materials())
            if path == '/api/history':
                limit=parse_qs(urlsplit(self.path).query).get('limit',['50'])[0]
                return self.reply(200,STATE.history(limit))
            if path.startswith('/api/maps/') and path.endswith('/revisions'):
                part=path[len('/api/maps/'):-len('/revisions')].strip('/')
                if not part.isdigit(): return self.reply(404,{'error':'not found'})
                return self.reply(200,STATE.revisions(int(part)))
            if path.startswith('/api/revisions/'):
                part=path[len('/api/revisions/'):]
                if not part.endswith(('.json','.png')): return self.reply(404,{'error':'not found'})
                rid,ext=part.rsplit('.',1)
                if not rid.isdigit(): return self.reply(404,{'error':'not found'})
                snapshot=STATE.get_revision(int(rid))
                if not snapshot: return self.reply(404,{'error':'revision not found'})
                if ext=='png': return self.reply(200,render_map(snapshot),'image/png')
                return self.reply(200,snapshot)
            if path.startswith('/api/maps/'):
                part=path[len('/api/maps/'):]
                suffix='.png' if part.endswith('.png') else '.json'
                if part not in ('current'+suffix,) and (not part.endswith(suffix) or not part[:-len(suffix)].isdigit()):
                    return self.reply(404,{'error':'not found'})
                mid = None if part.startswith('current') else int(part[:-len(suffix)])
                m=STATE.get_map(mid)
                if not m: return self.reply(404,{'error':'map not found'})
                if suffix=='.png': return self.reply(200,render_map(m),'image/png')
                return self.reply(200,map_metadata(m))
            return self.reply(404,{'error':'not found'})
        except (KeyError,ValueError) as e:
            return self.reply(400,{'error':str(e)})

    def do_POST(self):
        with LOCK:
            return self._post_locked()

    def _post_locked(self):
        if not self.auth(): return self.reply(401,{'error':'unauthorized'})
        path=urlsplit(self.path).path
        if path.startswith('/api/materials/') and path.endswith('/reset'):
            name=path.split('/')[3]
            try: STATE.reset_material(name)
            except ValueError as e: return self.reply(400,{'error':str(e)})
            return self.reply(200,{'material':name,'local_only':True,'value':STATE.materials().get(name)})
        return self.reply(405,{'error':'robot commands not enabled'})

    def log_message(self,fmt,*args): log.info('%s %s',self.client_address[0],fmt % args)


def main():
    bind=os.environ.get('S8_BIND','127.0.0.1')
    if bind not in ('127.0.0.1','::1') and not TOKEN:
        raise SystemExit('S8_TOKEN_FILE required for non-loopback binding')
    threading.Thread(target=socket_reader,daemon=True).start()
    server=ThreadingHTTPServer((bind,int(os.environ.get('S8_PORT','8787'))),API)
    log.info('HTTP listening on %s:%s',bind,server.server_address[1])
    server.serve_forever()

if __name__=='__main__': main()
