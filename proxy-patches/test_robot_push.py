"""Robot push frame observer; independent of the upstream proxy checkout."""
import importlib
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


class Packet:
    def __init__(self, raw, key):
        if key == 'bad':
            raise ValueError('bad key')
        n = int.from_bytes(raw[4:6], 'big')
        self.payload_json = json.loads(raw[10 + n + 16:].decode())


def frame(value):
    body = b'0' * 16 + json.dumps({'data': value}).encode()
    return b'\x00\x05\x00\x03\x00\x00' + len(body).to_bytes(4, 'big') + body


class ObserverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(sys.modules, {'PacketParser': types.SimpleNamespace(Server_Packet=Packet)}):
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            cls.module = importlib.import_module('RobotPush')

    def setUp(self):
        self.o = self.module.Observer()

    def test_split_coalesced_and_keepalive(self):
        status = frame({'infoType': 20001, 'data': {'mode': 'pause', 'errorState': [0]}})
        notice = frame({'infoType': '20003', 'data': {'msg': {'code': -2402}}})
        self.assertEqual(self.o.feed('robot', status[:13], 'key'), [])
        self.assertEqual(self.o.feed('robot', status[13:] + b'\x00\x05\x00\x01' + notice, 'key'),
                         [{'infoType': 20001, 'data': {'mode': 'pause', 'errorState': [0]}},
                          {'infoType': '20003', 'data': {'msg': {'code': -2402}}}])

    def test_separate_clients_and_cleanup(self):
        msg = frame({'infoType': '20003', 'data': {'code': -2302}})
        self.o.feed('one', msg[:12], 'key')
        self.assertEqual(self.o.feed('two', msg[12:], 'key'), [])
        self.o.forget('one')
        self.assertEqual(self.o.feed('one', msg, 'key')[0]['data']['code'], -2302)

    def test_notices_only_and_bad_crypto_do_not_block(self):
        msg = frame({'infoType': '21017', 'data': {'cmd': 'pause'}})
        self.assertEqual(self.o.feed('one', msg, 'key'), [])
        self.assertEqual(self.o.feed('one', frame({'infoType': 20003, 'data': {}}), 'bad'), [])
        self.assertEqual(len(self.o.feed('one', frame({'infoType': 20003, 'data': {}}), 'key')), 1)


if __name__ == '__main__':
    unittest.main()
