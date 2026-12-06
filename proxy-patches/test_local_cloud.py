"""LocalCloud.py (proxy addon) with mitmproxy stubbed. Placeholder values only.
Run: cd proxy-patches && python3 -m unittest test_local_cloud"""
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


class _Headers(dict):
    def get(self, k, d=None): return super().get(k, d)


class Response:
    def __init__(self, status, content=b'', headers=None):
        self.status_code, self.content, self.headers = status, content, _Headers(headers or {})
    @classmethod
    def make(cls, status, content=b'', headers=None): return cls(status, content, headers)
    def get_content(self, strict=False): return self.content
    @property
    def text(self): return self.content.decode()


class Request:
    def __init__(self, path, method='POST'): self.path, self.method = path, method


class Flow:
    def __init__(self, path, **kw): self.request, self.response, self.error = Request(path, **kw), None, 'err'


if 'mitmproxy' not in sys.modules:
    sys.modules['mitmproxy'] = types.ModuleType('mitmproxy')
    sys.modules['mitmproxy.http'] = types.ModuleType('mitmproxy.http')
    sys.modules['mitmproxy'].http = sys.modules['mitmproxy.http']
_http = sys.modules['mitmproxy.http']
_http.Response, _http.HTTPFlow = Response, Flow

IP = '10.0.0.2'  # placeholder


class LocalCloudTests(unittest.TestCase):
    def load(self, mode):
        os.environ.update(S8_CLOUD_MODE=mode, S8_CLOUD_STATE=self.state, S8_PROXY_IP=IP)
        import LocalCloud
        self.L = importlib.reload(LocalCloud)
        self.L.http.Response = Response  # in case another test stubbed mitmproxy first
        return self.L

    def setUp(self):
        self.state = os.path.join(tempfile.mkdtemp(), 'sub', 'cloud.json')

    def test_kinds(self):
        L = self.load('local')
        self.assertEqual(L.kind(Flow('/list/get?product=1', method='GET')), 'list')
        self.assertEqual(L.kind(Flow('/clean/dev/register')), 'register')
        self.assertEqual(L.kind(Flow('/clean/dev/sync?x=1')), 'sync')
        self.assertEqual(L.kind(Flow('/clean/commonconfig/get')), 'config')
        self.assertEqual(L.kind(Flow('/clean/modelalias/get')), 'config')
        self.assertIsNone(L.kind(Flow('/clean/dev/resetmaterial')))
        self.assertIsNone(L.kind(Flow('/clean/record/getAreaSetting')))

    def test_off_does_nothing(self):
        L = self.load('off')
        f = Flow('/clean/dev/register')
        self.assertFalse(L.request(f)); self.assertIsNone(f.response)
        self.assertFalse(L.error(f)); self.assertIsNone(f.response)
        f.response = Response(502, b'bad'); L.response(f)
        self.assertEqual(f.response.status_code, 502)
        self.assertFalse(os.path.exists(self.state))

    def test_local_answers_and_persists(self):
        L = self.load('local')
        f = Flow('/list/get?product=1', method='GET')
        self.assertTrue(L.request(f))
        self.assertEqual(f.response.text, f'{IP}:80\n{IP}:80')
        f = Flow('/clean/dev/register'); L.request(f)
        env = json.loads(f.response.text)
        self.assertEqual((env['errno'], env['errmsg'], env['data']['bindStatus']), (0, 'success', 1))
        key, sid = env['data']['pushKey'], env['data']['sid']
        self.assertEqual(len(key), 32)
        self.assertEqual(f.response.headers['X-S8-Local'], '1')
        L.response(f)  # own answer untouched
        self.assertEqual(json.loads(f.response.text)['data']['pushKey'], key)
        # survives a restart
        L = self.load('local')
        f = Flow('/clean/dev/register'); L.request(f)
        self.assertEqual(json.loads(f.response.text)['data'], {'bindStatus': 1, 'pushKey': key, 'sid': sid})
        self.assertEqual(oct(os.stat(self.state).st_mode & 0o777), '0o600')
        f = Flow('/clean/dev/sync'); L.request(f)
        data = json.loads(f.response.text)['data']
        self.assertEqual((data['bindStatus'], json.loads(data['setting'])['mapIntv']), (1, 5))
        f = Flow('/clean/commonconfig/get'); L.request(f)
        self.assertEqual(json.loads(f.response.text), {'errno': 0, 'errmsg': 'success', 'data': {}})
        self.assertFalse(L.request(Flow('/clean/dev/event')))

    def test_fallback(self):
        L = self.load('fallback')
        f = Flow('/clean/dev/register')
        self.assertFalse(L.request(f)); self.assertIsNone(f.response)
        # healthy 360 answer passes through and its credentials are recorded
        cloud = {'errno': 0, 'errmsg': 'success', 'data': {'bindStatus': 1, 'pushKey': 'K' * 32, 'sid': 'S1'}}
        f.response = Response(200, json.dumps(cloud).encode()); L.response(f)
        self.assertEqual(json.loads(f.response.text), cloud)
        self.assertEqual(L.load_state()['pushKey'], 'K' * 32)
        # upstream unreachable: local answer reuses 360's key
        f = Flow('/clean/dev/register')
        self.assertTrue(L.error(f)); self.assertIsNone(f.error)
        self.assertEqual(json.loads(f.response.text)['data']['pushKey'], 'K' * 32)
        # 5xx / garbage answers replaced
        f = Flow('/clean/dev/sync'); f.response = Response(503, b'down'); L.response(f)
        self.assertEqual(json.loads(f.response.text)['data']['bindStatus'], 1)
        f = Flow('/list/get', method='GET'); f.response = Response(200, b'<html>'); L.response(f)
        self.assertEqual(f.response.text, f'{IP}:80\n{IP}:80')
        f = Flow('/list/get', method='GET'); f.response = Response(200, b'1.2.3.4:80'); L.response(f)
        self.assertEqual(f.response.text, '1.2.3.4:80')
        # non-success register from 360 is not recorded
        self.assertFalse(L.record_cloud_register('{"errno":1,"data":{"pushKey":"x","sid":"y"}}'))
        # error on unrelated path ignored
        self.assertFalse(L.error(Flow('/clean/dev/event')))


if __name__ == '__main__':
    unittest.main()
