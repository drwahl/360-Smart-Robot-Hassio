"""Bridge-level tests for multi-story listing and the restore guard rails (no robot)."""
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ['S8_STATE'] = os.path.join(TMP, 'state.db')
os.environ['S8_STORY_DIR'] = os.path.join(TMP, 'stories')
os.environ['S8_ENABLE_MAP_RESTORE'] = 'true'
os.makedirs(os.environ['S8_STORY_DIR'])
import s8_bridge as b  # noqa: E402

OLD, NEW = 'SN1-1600000100', 'SN1-1600000200'


def write_story(cid, md5='0'*32):
    Path(b.STORY_DIR, cid + '.json').write_text(json.dumps(
        {'clean_id': cid, 'md5': md5, 'size': 1, 'host': 'usw-clean-smartiot.oss-us-west-1.aliyuncs.com'}))


class FakeProxy:
    """Captures what the bridge would send to the proxy's local control port."""
    def __init__(self):
        self.sock = socket.socket(); self.sock.bind(('127.0.0.1', 0)); self.sock.listen(1)
        self.port = self.sock.getsockname()[1]; self.received = b''
        threading.Thread(target=self._run, daemon=True).start()
    def _run(self):
        conn, _ = self.sock.accept()
        with conn:
            while chunk := conn.recv(4096): self.received += chunk


class BridgeTests(unittest.TestCase):
    def setUp(self):
        b.RESTORE.clear(); b.RESTORE['state'] = 'idle'
        for f in Path(b.STORY_DIR).iterdir(): f.unlink()

    def test_listing_merges_captured_files(self):
        write_story(OLD); write_story(NEW)
        Path(b.STORY_DIR, '..evil.json').write_text(json.dumps({'clean_id': '../x-1', 'md5': '0'*32}))
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW})
        stories = b.list_stories()
        self.assertEqual([s['story_id'] for s in stories], [OLD, NEW])
        self.assertTrue(all(s['restorable'] for s in stories))
        self.assertEqual([s['active'] for s in stories], [False, True])

    def test_restore_refuses_unsafe_states(self):
        write_story(OLD)
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': OLD})
        with self.assertRaisesRegex(ValueError, 'already in use'): b.restore_story(OLD)
        b.STATE.update_status({'mode': 'totalClean', 'cleanId': NEW})
        with self.assertRaisesRegex(ValueError, 'docked'): b.restore_story(OLD)
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW})
        with self.assertRaisesRegex(ValueError, 'no captured'): b.restore_story('SN1-5')

    def test_restore_sends_local_change_map_and_tracks_progress(self):
        write_story(OLD, md5='a'*32)
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW})
        proxy = FakeProxy(); os.environ['S8_PROXY'] = '127.0.0.1'
        orig = socket.create_connection
        socket.create_connection = lambda addr, timeout=None: orig(('127.0.0.1', proxy.port), timeout)
        try: state = b.restore_story(OLD)
        finally: socket.create_connection = orig
        self.assertEqual(state['state'], 'sent')
        for _ in range(50):
            if proxy.received: break
            threading.Event().wait(0.02)
        cmd = json.loads(proxy.received)
        self.assertEqual(cmd['infoType'], '21025')
        self.assertEqual(cmd['data'], {'cmd': 'changeMap', 'cleanId': OLD, 'md5': 'a'*32,
            'downUrl': f'https://usw-clean-smartiot.oss-us-west-1.aliyuncs.com/{OLD}?s8local=1'})
        with self.assertRaisesRegex(ValueError, 'in progress'): b.restore_story(OLD)
        self.assertEqual(b.restore_progress()['state'], 'sent')
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': OLD})
        self.assertEqual(b.restore_progress()['state'], 'done')

    def _with_fake_proxy(self, fn):
        proxy = FakeProxy()
        orig = socket.create_connection
        socket.create_connection = lambda addr, timeout=None: orig(('127.0.0.1', proxy.port), timeout)
        try: result = fn()
        finally: socket.create_connection = orig
        for _ in range(50):
            if proxy.received: break
            threading.Event().wait(0.02)
        return result, proxy.received

    def test_command_gates(self):
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED = False, False
        with self.assertRaisesRegex(PermissionError, 'disabled'): b.send_command('action', 'start', {})
        b.ENABLE_COMMANDS = True
        with self.assertRaisesRegex(PermissionError, 'not been verified'): b.send_command('action', 'edge', {})
        with self.assertRaisesRegex(PermissionError, 'not been verified'): b.send_command('setting', 'suction', {'value': 'max'})
        with self.assertRaisesRegex(ValueError, 'unknown action'): b.send_command('action', 'selfdestruct', {})
        with self.assertRaisesRegex(ValueError, 'missing value'): b.send_command('setting', 'led', {})
        b.STATE.current['link'] = {'robot_connected': False}
        with self.assertRaisesRegex(ValueError, 'not connected'): b.send_command('action', 'start', {})
        b.STATE.current['link'] = {'robot_connected': True}
        sent, raw = self._with_fake_proxy(lambda: b.send_command('action', 'pause', {}))
        self.assertEqual(json.loads(raw), {'infoType': '21017', 'data': {'cmd': 'pause'}})
        self.assertTrue(sent['verified'])
        b.ENABLE_UNVERIFIED = True
        _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'rooms', {'rooms': [2, 5]}))
        self.assertEqual(json.loads(raw), {'infoType': '21005', 'data': {'mode': 'areaClean', 'areaId': [2, 5]}})
        b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED = False, False

    def test_asleep_fails_fast(self):
        import time as _t
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW})
        t0 = _t.monotonic()
        # Settings and schedule writes fail fast without auto-wake
        with self.assertRaisesRegex(b.RobotAsleep, 'asleep'): b.send_command('setting', 'auto_boost', {'value': False})
        with self.assertRaisesRegex(b.RobotAsleep, 'asleep'): b.robot_request('21001', {})
        write_story(OLD)
        with self.assertRaisesRegex(ValueError, 'asleep'): b.restore_story(OLD)
        self.assertLess(_t.monotonic() - t0, 1)  # no 45 s timeouts
        # start/dock wake the robot themselves; pause is harmless: all pass through
        for action, info in (('start', '21005'), ('dock', '21012'), ('pause', '21017')):
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', action, {}))
            self.assertEqual(json.loads(raw)['infoType'], info)
        # Sleep notice is informational, not a problem alert.
        import s8_local
        s8_local.load_code_table(Path(__file__).with_name('error_codes.json'))
        self.assertEqual(s8_local.describe_code('notice', 6203)[0], 'sleep')
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW})
        self.assertFalse(b.robot_asleep())
        b.ENABLE_COMMANDS = False

    def test_auto_wake_sequence(self):
        """auto_wake: start, wait for wake, pause, then the real command."""
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW})
        sent = []
        orig = b._raw_send

        def fake_send(info, data):
            sent.append(info)
            if info == '21005':  # robot wakes ~a moment after start
                threading.Timer(0.3, lambda: b.STATE.update_status({'mode': 'sweep', 'cleanId': NEW})).start()
            if info == '21017':
                threading.Timer(0.2, lambda: b.STATE.update_status({'mode': 'pause', 'cleanId': NEW})).start()
        b._raw_send = fake_send
        try:
            r = b.send_command('setting', 'auto_boost', {'value': False, 'auto_wake': True})
        finally:
            b._raw_send = orig
        self.assertEqual(sent, ['21005', '21017', '21024'])
        self.assertGreater(r['woke_robot_s'], 0)
        # failed wake -> clear error, real command never sent
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW})
        sent.clear(); b._raw_send = lambda i, d: sent.append(i)
        old_timeout = b.WAKE_TIMEOUT; b.WAKE_TIMEOUT = 1
        try:
            with self.assertRaisesRegex(b.RobotAsleep, 'auto-wake failed'):
                b.send_command('setting', 'auto_boost', {'value': False, 'auto_wake': True})
        finally:
            b._raw_send = orig; b.WAKE_TIMEOUT = old_timeout
        self.assertEqual(sent, ['21005'])
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW})
        b.ENABLE_COMMANDS = False

    def test_zone_write_snapshot_and_restore(self):
        import base64, s8_zones as sz
        grid = bytes([127] * 16); blob = bytes([0xf0, 1]) + grid
        story = 'SN1-1600000300'
        m = {'mapId': 9, 'cleanId': story, 'width': 4, 'height': 4, 'resolution': 0.05, 'x_min': 0.0,
             'y_min': 0.0, 'lz4_len': len(blob), 'map': base64.b64encode(blob).decode(),
             'smartArea': {'value': []},
             'area': [{'mapId': 9, 'name': 'rect1', 'id': 1, 'tag': 'tag1', 'active': 'forbid',
                       'forbidType': 'all', 'mode': 'default',
                       'vertexs': [[-8332, 6241], [-11271, 6241], [-11271, 6586], [-8332, 6586]]}]}
        b.STATE.put_map(m)
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': story})
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        sent = []
        orig = b.robot_request

        def fake_request(info, data, timeout=45, auto_wake=False):
            sent.append((info, data))
            return {'cmds': [{'message': 'ok', 'infoType': 21003, 'data': {}},
                             {'message': 'ok', 'infoType': 21023, 'data': {}}], 'fastCmds': [21003, 21023]}
        b.robot_request = fake_request
        try:
            r = b.change_zones('add', kind='no_mop', rect=[0, 0, 2000, 2000])
            self.assertEqual([z['type'] for z in r['zones']], ['no_go', 'no_mop'])
            info, cmd = sent[-1]
            self.assertEqual(info, '30000')
            self.assertEqual(cmd['cmds'][1]['data']['cleanId'], [-1, 1, 2])
            snap = r['snapshot']
            self.assertEqual(b.list_zones()['snapshots'][0]['id'], snap)
            # Undo: restore writes back the pre-change list exactly
            b.change_zones('restore', restore=snap)
            self.assertEqual([z['id'] for z in sent[-1][1]['cmds'][0]['data']['value']], [1])
            with self.assertRaisesRegex(ValueError, 'no zone'): b.change_zones('delete', zone_id=42)
            # Labels: set at add time, attached to the zone, follow its geometry, clearable.
            r = b.change_zones('add', kind='wall', points=[[100, 100], [900, 100]], label='Dog bowl')
            self.assertEqual([z['label'] for z in r['zones']], [None, 'Dog bowl'])
            b.STATE.put_map(dict(m, area=m['area'] + [{'id': 2, 'active': 'line', 'forbidType': 'all',
                                                       'name': 'rect2', 'vertexs': [[101, 99], [900, 100], [0, 0], [0, 0]]}]))
            self.assertEqual(b.list_zones()['zones'][1]['label'], 'Dog bowl')  # ~1 mm robot jitter tolerated
            b.label_zone(1, 'Stairs')
            self.assertEqual(b.list_zones()['zones'][0]['label'], 'Stairs')
            b.label_zone(1, '')
            self.assertIsNone(b.list_zones()['zones'][0]['label'])
            with self.assertRaisesRegex(ValueError, 'no zone'): b.label_zone(99, 'x')
        finally:
            b.robot_request = orig
            b.ENABLE_COMMANDS = False
        # robot says no -> error, not silent success
        b.ENABLE_COMMANDS = True
        b.robot_request = lambda *a, **k: {'cmds': [{'message': 'fail', 'infoType': 21003}]}
        try:
            with self.assertRaisesRegex(ValueError, 'rejected'): b.change_zones('clear')
        finally:
            b.robot_request = orig; b.ENABLE_COMMANDS = False

    def test_alert_long_poll(self):
        seq0, _ = b.wait_alerts(10**9, 0)  # resync path
        t = threading.Timer(0.2, lambda: b.ingest({'data': {'infoType': 20003,
                            'data': {'msg': {'code': 6126, 'message': 'nouse'}}}}))
        t.start()
        seq, alerts = b.wait_alerts(seq0, 5)
        self.assertEqual(seq, seq0 + 1)
        self.assertEqual([(a['source'], a['code']) for a in alerts], [('notice', 6126)])
        _, none = b.wait_alerts(seq, 0.1)
        self.assertEqual(none, [])


if __name__ == '__main__':
    unittest.main()
