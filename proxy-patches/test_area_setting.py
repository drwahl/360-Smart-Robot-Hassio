"""AreaSetting.py (proxy addon) against the real bridge HTTP API, with mitmproxy stubbed.
Run: cd bridge && python3 -m unittest ../proxy-patches/test_area_setting.py  (or from proxy-patches
with PYTHONPATH=../bridge)."""
import base64
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'bridge')]
os.environ.setdefault('S8_STATE', os.path.join(tempfile.mkdtemp(), 'state.db'))


class _Headers(dict):
    def get(self, k, d=None): return super().get(k, d)


class Response:
    def __init__(self, status, content=b'', headers=None):
        self.status_code, self.content, self.headers = status, content, _Headers(headers or {})
    @classmethod
    def make(cls, status, content=b'', headers=None): return cls(status, content, headers)
    def set_text(self, t): self.content = t.encode()
    def get_content(self, strict=False): return self.content
    @property
    def raw_content(self): return self.content
    @property
    def text(self): return self.content.decode()


class Request:
    def __init__(self, body, method='POST', path='/clean/record/getAreaSetting'):
        self.method, self.path, self.body = method, path, body
    def get_text(self, strict=False): return self.body


class Flow:
    def __init__(self, body, **kw): self.request, self.response, self.error = Request(body, **kw), None, None


sys.modules['mitmproxy'] = types.ModuleType('mitmproxy')
sys.modules['mitmproxy.http'] = http = types.ModuleType('mitmproxy.http')
http.Response, http.HTTPFlow = Response, Flow
sys.modules['mitmproxy'].http = http

import s8_bridge as b  # noqa: E402
import s8_rooms as sr  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

CID = 'SN1-1700000001'
ROOMS = [{'cleanTimes': 1, 'id': i, 'material': 0, 'name': base64.b64encode(f'Room {i}'.encode()).decode(),
          'radius': 0, 'relativeRoom': -1, 'roomType': '', 'vertexs': [[0, 0], [9, 0], [9, 9]],
          'waterPump': 1, 'windMode': 'auto'} for i in range(2)]
CLOUD = {'activeIds': [0], 'areaCleanActiveId': [], 'autoOrder': True, 'cleanTimes': 1, 'isAttrOn': 1,
         'mapId': 9, 'value': ROOMS}
BODY = f'devType=3&sn=SN1&cleanId={CID}'


class AreaSettingAddonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), b.API)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        os.environ['S8_BRIDGE_URL'] = f'http://127.0.0.1:{cls.server.server_address[1]}'
        import importlib, AreaSetting
        cls.A = importlib.reload(AreaSetting)

    @classmethod
    def tearDownClass(cls): cls.server.shutdown()

    def cloud_reply(self, flow, setting=CLOUD):
        flow.response = Response(200, json.dumps(sr.envelope(setting)).encode())

    def test_flow(self):
        A = self.A
        self.assertFalse(A.request(Flow('devType=3&sn=SN1&cleanId=../etc')))
        self.assertFalse(A.request(Flow(BODY, path='/clean/other')))
        # no local settings: goes to 360, whose answer is recorded and passed through unchanged
        f = Flow(BODY)
        self.assertFalse(A.request(f))
        self.cloud_reply(f); orig = f.response.content
        A.response(f)
        self.assertEqual(f.response.content, orig)
        self.assertEqual(b.STATE.get_state(f'rooms_cloud:{CID}')['setting'], CLOUD)
        # HA override present: answered locally, never reaches 360
        b.STATE.set_state(f'rooms_override:{CID}', {'rooms': {'1': {'name': 'Office', 'waterPump': 3}}})
        f = Flow(BODY)
        self.assertTrue(A.request(f))
        self.assertEqual(f.response.headers['X-S8-Local'], '1')
        got = sr.parse_envelope(f.response.text)
        self.assertEqual((base64.b64decode(got['value'][1]['name']).decode(), got['value'][1]['waterPump']), ('Office', 3))
        A.response(f)  # our own answer is not recorded as 360's
        self.assertEqual(b.STATE.get_state(f'rooms_cloud:{CID}')['setting'], CLOUD)
        # merge mode: 360's answer is replaced by the merged copy; app edit wins for its field
        A.MODE = 'merge'
        try:
            f = Flow(BODY)
            self.assertFalse(A.request(f))
            newer = json.loads(json.dumps(CLOUD)); newer['value'][1]['waterPump'] = 0
            self.cloud_reply(f, newer); A.response(f)
            got = sr.parse_envelope(f.response.text)
            self.assertEqual((base64.b64decode(got['value'][1]['name']).decode(), got['value'][1]['waterPump']), ('Office', 0))
            # 360 unreachable: bridge answers
            f = Flow(BODY); A.error(f)
            self.assertEqual(sr.parse_envelope(f.response.text)['value'][1]['waterPump'], 0)
        finally:
            A.MODE = 'local'
        # bridge down: fail open
        A.BRIDGE = 'http://127.0.0.1:9'
        self.assertFalse(A.request(Flow(BODY)))


if __name__ == '__main__':
    unittest.main()
