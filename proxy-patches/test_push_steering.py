"""PushSteering.py (proxy /list/get rewrite). Run from proxy-patches: python3 -m unittest test_push_steering"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import PushSteering as P  # noqa: E402

TLS, PLAIN = '203.0.113.10:443', '198.51.100.20:80'


class SteerTests(unittest.TestCase):
    def test_drops_tls_keeps_two_lines(self):
        out = P.steer(f'{TLS}\n{PLAIN}', force=True)
        self.assertEqual(out, f'{PLAIN}\n{PLAIN}')

    def test_tls_second(self):
        self.assertEqual(P.steer(f'{PLAIN}\n{TLS}\n', force=True), f'{PLAIN}\n{PLAIN}')

    def test_only_tls_rewritten_to_80(self):
        self.assertEqual(P.steer(TLS, force=True), '203.0.113.10:80')
        self.assertEqual(P.steer(f'{TLS}\n203.0.113.11:443', force=True),
                         '203.0.113.10:80\n203.0.113.11:80')

    def test_plain_unchanged(self):
        body = f'{PLAIN}\n198.51.100.21:80'
        self.assertEqual(P.steer(body, force=True), body)

    def test_disabled(self):
        body = f'{TLS}\n{PLAIN}'
        self.assertEqual(P.steer(body, force=False), body)

    def test_garbage_unchanged(self):
        for body in ('', 'error', '{"errno":1}', '\n'):
            self.assertEqual(P.steer(body, force=True), body)

    def test_env_default_and_off(self):
        old = os.environ.pop('S8_FORCE_PLAIN_PUSH', None)
        try:
            self.assertTrue(P.enabled())
            self.assertEqual(P.steer(f'{TLS}\n{PLAIN}'), f'{PLAIN}\n{PLAIN}')
            for v in ('false', '0', 'OFF'):
                os.environ['S8_FORCE_PLAIN_PUSH'] = v
                self.assertFalse(P.enabled())
            os.environ['S8_FORCE_PLAIN_PUSH'] = 'true'
            self.assertTrue(P.enabled())
        finally:
            os.environ.pop('S8_FORCE_PLAIN_PUSH', None)
            if old is not None:
                os.environ['S8_FORCE_PLAIN_PUSH'] = old

    def test_logs(self):
        with self.assertLogs('PushSteering', 'WARNING') as cm:
            P.steer(f'{TLS}\n{PLAIN}', force=True)
        self.assertIn('dropping TLS', cm.output[0])

    def test_upstream_prefers_plain(self):
        # _handle_ip_response connects the proxy's own cloud socket to the first line.
        self.assertEqual(P.steer(f'{TLS}\n{PLAIN}', force=True).splitlines()[0], PLAIN)


class TlsPortDecisionTests(unittest.TestCase):
    PUSH = {'203.0.113.10'}
    HELLO = bytes([0x16, 0x03, 0x01, 0x02, 0x00, 0x01])
    PLAIN_FRAME = b'\x00\x05\x00\x01'

    def d(self, addr, data, force=True):
        return P.tls_port_decision(addr, data, self.PUSH, force=force)

    def test_tls_hello_passes(self):
        self.assertEqual(self.d(('203.0.113.10', 443), self.HELLO), 'pass')

    def test_plain_push_on_443_redirected(self):
        self.assertEqual(self.d(('203.0.113.10', 443), self.PLAIN_FRAME), 'redirect')

    def test_unknown_ip_or_port_or_disabled_pass(self):
        self.assertEqual(self.d(('192.0.2.5', 443), self.PLAIN_FRAME), 'pass')
        self.assertEqual(self.d(('203.0.113.10', 80), self.PLAIN_FRAME), 'pass')
        self.assertEqual(self.d(('203.0.113.10', 443), self.PLAIN_FRAME, force=False), 'pass')
        self.assertEqual(self.d(None, self.PLAIN_FRAME), 'pass')

    def test_short_data_passes(self):
        self.assertEqual(self.d(('203.0.113.10', 443), b'\x00\x05'), 'pass')


if __name__ == '__main__':
    unittest.main()
