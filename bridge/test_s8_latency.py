"""s8_latency: send -> ack / first status change timing, and bridge wiring (no robot)."""
import json
import os
import tempfile
import unittest

os.environ.setdefault('S8_STATE', os.path.join(tempfile.mkdtemp(), 'state.db'))
import s8_latency as L  # noqa: E402


class Log:
    def __init__(self): self.rows = []
    def __call__(self, kind, summary, source=None, detail=None, at=None): self.rows.append((kind, summary, detail))
    def stages(self): return [(d['stage'], d.get('latency_ms')) for k, _, d in self.rows if k == 'latency']


class LatencyTests(unittest.TestCase):
    def setUp(self): L.reset()

    def test_start_ack_and_status(self):
        log = Log()
        L.sent(log, 'start', '21005', ('charge', None), now=100.0)
        self.assertEqual(L.ack(log, 21005, now=100.25), 250)
        self.assertIsNone(L.ack(log, 21005, now=101))           # only the first ack
        self.assertEqual(L.status(log, 'charge', None, now=110), [])
        self.assertEqual(L.status(log, 'sweep', 'totalClean', now=142.5), [42500])
        self.assertEqual(log.stages(), [('sent', None), ('ack', 250), ('status', 42500)])
        self.assertEqual(L._pending, {})

    def test_untracked_ignored(self):
        log = Log()
        L.sent(log, 'pause', '21017', ('sweep', None), now=1)
        self.assertIsNone(L.ack(log, '21017', now=2))
        self.assertEqual(log.rows, [])

    def test_no_baseline_uses_first_status(self):
        log = Log()
        L.sent(log, 'dock', '21012', None, now=0)
        L.status(log, 'sweep', None, now=1)
        self.assertEqual(L.status(log, 'goCharge', None, now=30), [30000])

    def test_timeout(self):
        log = Log()
        L.sent(log, 'dock', '21012', ('sweep', None), now=0)
        L.status(log, 'sweep', None, now=L.TIMEOUT_S + 1)
        d = log.rows[-1][2]
        self.assertEqual((d['stage'], d['missing']), ('timeout', ['ack', 'status']))
        self.assertEqual(L._pending, {})


class BridgeWiringTests(unittest.TestCase):
    def test_ack_and_status_via_ingest(self):
        import s8_bridge as b
        import time
        L.reset(); t0 = time.time()
        b.STATE.update_status({'mode': 'charge', 'subMode': None})
        L.sent(b.STATE.log_event, 'start', '21005', ('charge', None))
        b.ingest({'data': {'cmd_response': {'infoType': '21005', 'result': {}}}})
        b.ingest({'data': {'infoType': 20001, 'data': {'mode': 'sweep', 'subMode': 'totalClean'}}})
        ev = [json.loads(e['detail']) if isinstance(e['detail'], str) else e['detail']
              for e in b.STATE.events(since=t0, kind='latency')]
        self.assertEqual(sorted(e['stage'] for e in ev), ['ack', 'sent', 'status'])
        self.assertTrue(all('latency_ms' in e for e in ev if e['stage'] != 'sent'))


if __name__ == '__main__':
    unittest.main()
