"""Tests for deploy/s8_health.py (no network beyond 127.0.0.1)."""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import s8_health as h

PROC = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:1174 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 1
   1: 00000000:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 2
   2: 3101A8C0:0050 0401A8C0:C350 01 00000000:00000000 00:00000000 00000000     0        0 3
"""


class Handler(BaseHTTPRequestHandler):
    body = {'ok': True, 'proxy_stream': False}
    def do_GET(self):
        data = json.dumps(Handler.body).encode() if self.path == '/api/health' else b''
        self.send_response(200 if data else 404); self.end_headers(); self.wfile.write(data)
    def log_message(self, format, *args): pass


class HealthTests(unittest.TestCase):
    def test_listening_ports_ignores_established(self):
        with tempfile.NamedTemporaryFile('w', delete=False) as f: f.write(PROC)
        try: self.assertEqual(h.listening_ports((f.name, '/nonexistent')), {4468, 8080})
        finally: os.unlink(f.name)

    def test_check_proxy(self):
        self.assertTrue(h.check_proxy([8080, 4468], {8080, 4468, 22})[0])
        ok, msg = h.check_proxy([8080, 80, 4468], {8080, 4468})
        self.assertFalse(ok); self.assertIn('80', msg)

    def test_check_bridge(self):
        srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f'http://127.0.0.1:{srv.server_address[1]}'
        try:
            self.assertTrue(h.check_bridge(url)[0])
            self.assertFalse(h.check_bridge(url, require_stream=True)[0])
            Handler.body = {'ok': True, 'proxy_stream': True}
            self.assertTrue(h.check_bridge(url, require_stream=True)[0])
        finally: srv.shutdown(); srv.server_close()
        self.assertFalse(h.check_bridge(url, timeout=0.5)[0])


if __name__ == '__main__':
    unittest.main()
