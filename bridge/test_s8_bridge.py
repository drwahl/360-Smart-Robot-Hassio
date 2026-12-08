"""Bridge-level tests for multi-story listing and the restore guard rails (no robot)."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

TMP = tempfile.mkdtemp()
os.environ['S8_STATE'] = os.path.join(TMP, 'state.db')
os.environ['S8_STORY_DIR'] = os.path.join(TMP, 'stories')
os.environ['S8_ENABLE_MAP_RESTORE'] = 'true'
os.makedirs(os.environ['S8_STORY_DIR'])
import s8_bridge as b  # noqa: E402

OLD, NEW = 'SN1-1600000100', 'SN1-1600000200'


def put_mapped_story(cid=NEW):
    """A saved map with one 4x4 m room around the origin, so the robot at pos [100, 100] is 'in a
    mapped room' (needed by the start / auto-wake safety guard)."""
    import base64
    blob = bytes([0xf0, 1]) + bytes([127] * 16)
    b.STATE.put_map({'mapId': 9, 'cleanId': cid, 'width': 4, 'height': 4, 'resolution': 0.05,
                     'x_min': 0.0, 'y_min': 0.0, 'lz4_len': len(blob), 'map': base64.b64encode(blob).decode(),
                     'smartArea': {'value': [{'id': 0, 'name': base64.b64encode(b'Room').decode(),
                                              'vertexs': [[-2000, -2000], [2000, -2000], [2000, 2000], [-2000, 2000]]}]},
                     'area': []})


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


class FakeProxyMixin:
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


def reset_bridge():
    b.RESTORE.clear(); b.RESTORE['state'] = 'idle'
    for f in Path(b.STORY_DIR).iterdir(): f.unlink()
    put_mapped_story(NEW)
    b.STATE.db.execute("DELETE FROM state WHERE key IN ('active_map_seen','map_switch_expected')"); b.STATE.db.commit()
    b.STATE.current.pop('active_map_seen', None); b.STATE.current.pop('map_switch_expected', None)


class PauseFallbackTests(unittest.TestCase):
    def setUp(self):
        b.PAUSE_PENDING[0] += 1
        for table in ('events', 'alerts'):
            b.STATE.db.execute(f'DELETE FROM {table}')
        b.STATE.db.commit()
        b.STATE.current.pop('active_map_seen', None)
        b.STATE.db.execute("DELETE FROM state WHERE key='active_map_seen'")
        b.STATE.db.commit()
        b.STATE.update_status({'mode': 'sweep', 'cleanId': NEW, 'pos': [100, 100], 'errorState': [0]})
        self.seq = b.ALERT_SEQ[0]

    def status(self, mode='pause', errors=None):
        b.ingest({'data': {'infoType': 20001, 'data': {'mode': mode, 'cleanId': NEW,
                  'pos': [100, 100], 'errorState': [0] if errors is None else errors}}})

    def alerts(self):
        return [a for seq, a in b.ALERT_LOG if seq > self.seq and a['source'] == 'inferred' and
                a['code'] == b.PAUSE_ALERT_CODE]

    def test_unexplained_pause_alerts_once_after_grace_and_repeated_pushes(self):
        with patch.object(b.threading, 'Timer') as timer:
            self.status()
            callback = timer.call_args.args[1]
            token, at = timer.call_args.kwargs['args']
            self.status()  # duplicate status does not invalidate pending inference
            self.assertFalse(self.alerts())
            callback(token, at)
            callback(token, at)
        alerts = self.alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual((alerts[0]['source'], alerts[0]['category']), ('inferred', 'stuck'))
        self.assertIn('Check whether it is stuck', alerts[0]['message'])
        self.assertEqual(b.STATE.active_alerts(), [])  # one-shot, not a permanent problem

    def test_expected_pause_commands_before_and_after_transition(self):
        cases = (('ha', 'action pause', None, False),
                 ('cloud', 'app/cloud sent 21017', {'cmd': 'pause'}, False),
                 ('ha', 'action pause', None, True),
                 ('cloud', 'app/cloud sent 21017', {'cmd': 'pause'}, True))
        for source, summary, detail, late in cases:
            with self.subTest(source=source, late=late):
                self.setUp()
                if not late:
                    b.STATE.log_event('command', summary, source=source, detail=detail)
                with patch.object(b.threading, 'Timer') as timer:
                    self.status()
                    if late:
                        b.STATE.log_event('command', summary, source=source, detail=detail)
                    callback = timer.call_args.args[1]
                    callback(*timer.call_args.kwargs['args'])
                self.assertFalse(self.alerts())

    def test_cloud_pause_ingest_and_previous_run_command(self):
        with patch.object(b.threading, 'Timer') as timer:
            b.ingest({'origin': 'server', 'data': {'infoType': 21017, 'data': {'cmd': 'pause'}}})
            self.status()
            callback = timer.call_args.args[1]
            callback(*timer.call_args.kwargs['args'])
            self.assertFalse(self.alerts())
            self.setUp()
            b.STATE.log_event('command', 'action pause', source='ha', at=time.time() - 10)
            b.STATE.log_event('mode', 'idle -> sweep', source='robot', at=time.time() - 5)
            self.status()
            callback(*timer.call_args.kwargs['args'])
            self.assertEqual(len(self.alerts()), 1)

    def test_delayed_legitimate_pause_since_cleaning_started(self):
        with patch.object(b.threading, 'Timer') as timer:
            b.STATE.log_event('mode', 'idle -> sweep', source='robot', at=time.time() - 1200)
            b.STATE.log_event('command', 'action pause', source='ha', at=time.time() - 900)
            self.status()
            timer.call_args.args[1](*timer.call_args.kwargs['args'])
            self.assertFalse(self.alerts())

    def test_delayed_command_and_unrelated_cloud_command(self):
        with patch.object(b.threading, 'Timer') as timer:
            b.STATE.log_event('command', 'action pause', source='ha',
                              at=time.time() - b.PAUSE_COMMAND_SECONDS - 2)
            b.ingest({'origin': 'server', 'data': {'infoType': 21017, 'data': {'cmd': 'resume'}}})
            self.status()
            timer.call_args.args[1](*timer.call_args.kwargs['args'])
            self.assertEqual(len(self.alerts()), 1)

    def test_fault_or_other_mode_does_not_create_fallback(self):
        with patch.object(b.threading, 'Timer') as timer:
            self.status(errors=[-2605])
            self.assertFalse(timer.called)
            self.status('sweep', errors=[-2605])
            self.status(errors=[0])  # fault just cleared; still no fallback
            self.assertFalse(timer.called)
            b.STATE.update_status({'mode': 'idle', 'errorState': [0]})
            self.status()
            self.assertFalse(timer.called)

    def test_late_fault_and_mode_change_cancel_pending(self):
        with patch.object(b.threading, 'Timer') as timer:
            self.status()
            callback = timer.call_args.args[1]
            args = timer.call_args.kwargs['args']
            self.status(errors=[-2605])
            callback(*args)
            self.assertFalse(self.alerts())
            self.status('sweep')
            self.status()
            args = timer.call_args.kwargs['args']
            self.status('idle')
            callback(*args)
            self.assertFalse(self.alerts())


class BridgeTests(FakeProxyMixin, unittest.TestCase):
    def setUp(self):
        reset_bridge()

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
        b.STATE.update_status({'mode': 'totalClean', 'cleanId': NEW, 'pos': [100, 100]})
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

    def test_command_gates(self):
        b.STATE.current['link'] = {'robot_connected': True}
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW, 'pos': [100, 100]})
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

    def test_find_and_reboot_gated_as_unverified(self):
        b.STATE.current['link'] = {'robot_connected': True}
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW, 'pos': [100, 100]})
        b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED = True, False
        try:
            for a in ('find', 'reboot'):
                with self.assertRaisesRegex(PermissionError, 'not been verified'): b.send_command('action', a, {})
            b.ENABLE_UNVERIFIED = True
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'find', {}))
            self.assertEqual(json.loads(raw), {'infoType': '21020', 'data': {'ctrlCode': 3010}})
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'reboot', {'delay_ms': 5000}))
            self.assertEqual(json.loads(raw), {'infoType': '21024', 'data': {'cmd': 'reboot', 'value': 5000}})
            with self.assertRaisesRegex(ValueError, '0-60000'): b.send_command('action', 'reboot', {'delay_ms': 99999})
            # asleep: neither wakes the robot, so both fail fast without auto-wake
            b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
            for a in ('find', 'reboot'):
                with self.assertRaisesRegex(b.RobotAsleep, 'asleep'): b.send_command('action', a, {})
        finally:
            b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED = False, False
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_asleep_fails_fast(self):
        import time as _t
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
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
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
        self.assertFalse(b.robot_asleep())
        b.ENABLE_COMMANDS = False

    def test_auto_wake_sequence(self):
        """auto_wake: start, wait for wake, pause, then the real command."""
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
        sent = []
        orig = b._raw_send

        def fake_send(info, data):
            sent.append(info)
            if info == '21005':  # robot wakes ~a moment after start
                threading.Timer(0.3, lambda: b.STATE.update_status({'mode': 'sweep', 'cleanId': NEW, 'pos': [100, 100]})).start()
            if info == '21017':
                threading.Timer(0.2, lambda: b.STATE.update_status({'mode': 'pause', 'cleanId': NEW, 'pos': [100, 100]})).start()
        b._raw_send = fake_send
        try:
            r = b.send_command('setting', 'auto_boost', {'value': False, 'auto_wake': True})
        finally:
            b._raw_send = orig
        self.assertEqual(sent, ['21005', '21017', '21024'])
        self.assertGreater(r['woke_robot_s'], 0)
        # failed wake -> clear error, real command never sent
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
        sent.clear(); b._raw_send = lambda i, d: sent.append(i)
        old_timeout = b.WAKE_TIMEOUT; b.WAKE_TIMEOUT = 1
        try:
            with self.assertRaisesRegex(b.RobotAsleep, 'auto-wake failed'):
                b.send_command('setting', 'auto_boost', {'value': False, 'auto_wake': True})
        finally:
            b._raw_send = orig; b.WAKE_TIMEOUT = old_timeout
        self.assertEqual(sent, ['21005', '21017'])  # stop sent anyway in case it wakes later
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
        b.ENABLE_COMMANDS = False

    def _fake_robot(self, ack_after=0.05, wake_after=0.4, honour_early_stop=True):
        """A dormant robot on the proxy stream: acks the wake command after `ack_after` s, reports
        itself awake after `wake_after` s, then cleans/docks unless a stop/pause arrived.
        honour_early_stop=False: a stop that arrives before it is awake is lost (worst case)."""
        import time as _t
        log, robot, timers = [], {'awake': False, 'stopped': False, 't0': _t.time()}, []
        acts = {'21005': 'sweep', '21012': 'goCharge'}
        wakers = {('21005', 'totalClean'), ('21012', 'start')}

        def later(s, fn):
            t = threading.Timer(s, fn); timers.append(t); t.start()

        def wake(info):
            robot['awake'] = True
            mode = ('pause' if info == '21005' else 'idle') if robot['stopped'] else acts[info]
            b.STATE.update_status({'mode': mode, 'cleanId': NEW, 'pos': [100, 100]})

        def send(info, data):
            log.append((round(_t.time() - robot['t0'], 2), info, data, b.STATE.get_state('status').get('mode')))
            if (info, data.get('mode') or data.get('cmd')) in wakers:
                later(ack_after, lambda: b._resolve_reply({'data': {'cmd_response': {
                    'infoType': info, 'result': {'message': 'ok'}}}}))
                later(wake_after, lambda: wake(info))
            elif data in ({'cmd': 'pause'}, {'cmd': 'stop'}):
                if robot['awake'] or honour_early_stop:
                    robot['stopped'] = True
                if robot['awake'] and robot['stopped']:
                    b.STATE.update_status({'mode': 'pause' if info == '21017' else 'idle', 'cleanId': NEW,
                                           'pos': [100, 100]})
        return log, send, timers

    def _run_wake(self, method, **robot):
        b.STATE.current['link'] = {'robot_connected': True}
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
        log, send, timers = self._fake_robot(**robot)
        orig, old_method, old_settle = b._raw_send, b.WAKE_METHOD, b.WAKE_SETTLE
        b._raw_send, b.WAKE_METHOD, b.WAKE_SETTLE = send, method, 3
        try:
            took = b.wake_robot()
        finally:
            b._raw_send, b.WAKE_METHOD, b.WAKE_SETTLE = orig, old_method, old_settle
            for t in timers: t.cancel()
        return took, log

    def test_wake_stops_on_ack_start_pause(self):
        took, log = self._run_wake('start_pause')
        self.assertEqual([(i, d) for _, i, d, _ in log], [('21005', {'mode': 'totalClean'}), ('21017', {'cmd': 'pause'})])
        self.assertLess(log[1][0], 0.35)            # pause went on the ack, before the robot woke (0.4 s)
        self.assertEqual(log[1][3], 'dormant')
        self.assertEqual(b.STATE.get_state('status')['mode'], 'pause')  # it never started cleaning
        self.assertLess(took, 2)
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_wake_stops_on_ack_dock_stop(self):
        took, log = self._run_wake('dock_stop')
        self.assertEqual([(i, d) for _, i, d, _ in log], [('21012', {'cmd': 'start'}), ('21012', {'cmd': 'stop'})])
        self.assertEqual(log[1][3], 'dormant')
        self.assertEqual(b.STATE.get_state('status')['mode'], 'idle')
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_wake_without_ack_stops_when_awake_and_retries_lost_stop(self):
        # no ack before waking (ack slower than wake), and the robot drops the early stop
        took, log = self._run_wake('start_pause', ack_after=2.0, wake_after=0.2, honour_early_stop=False)
        infos = [i for _, i, _, _ in log]
        self.assertEqual(infos[0], '21005')
        self.assertEqual(infos[1], '21017')        # sent as soon as the robot reported itself awake
        self.assertEqual(log[1][3], 'sweep')
        self.assertEqual(b.STATE.get_state('status')['mode'], 'pause')
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
        # robot acks first but ignores the early pause, then starts cleaning: pause is re-sent
        took, log = self._run_wake('start_pause', ack_after=0.05, wake_after=0.3, honour_early_stop=False)
        self.assertEqual([i for _, i, _, _ in log], ['21005', '21017', '21017'])
        self.assertEqual(log[2][3], 'sweep')
        self.assertEqual(b.STATE.get_state('status')['mode'], 'pause')
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_wake_method_env_validated(self):
        self.assertEqual(set(b.WAKE_METHODS), {'start_pause', 'dock_stop'})
        self.assertEqual(b.WAKE_METHOD, 'start_pause')  # default

    def test_zone_writes_gated_while_asleep(self):
        """Zone writes (30000) fail fast while dormant unless auto_wake; with it, the robot is woken
        first. Zone clean (ends in a start) goes straight through unless auto_wake asks to wake first."""
        import time as _t
        b.STATE.current['link'] = {'robot_connected': True}
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
        b.ENABLE_COMMANDS = True
        calls = []
        orig_wake, orig_conn = b.wake_robot, socket.create_connection

        def fake_wake():
            calls.append('wake'); b.STATE.update_status({'mode': 'pause', 'cleanId': NEW, 'pos': [100, 100]})
            return 1.0

        class Sock:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def sendall(self, raw):
                info = json.loads(raw)['infoType']; calls.append(info)
                res = {'cmds': [{'message': 'ok', 'infoType': 21003}, {'message': 'ok', 'infoType': 21023},
                                {'message': 'ok', 'infoType': 21005}]}
                threading.Timer(0.05, lambda: b._resolve_reply({'data': {'cmd_response': {
                    'infoType': info, 'result': {'message': 'ok', 'data': res}}}})).start()
        b.wake_robot = fake_wake
        socket.create_connection = lambda *a, **k: Sock()
        try:
            t0 = _t.monotonic()
            with self.assertRaisesRegex(b.RobotAsleep, 'asleep'):
                b.change_zones('add', kind='no_go', rect=[0, 0, 500, 500])
            self.assertLess(_t.monotonic() - t0, 1)
            self.assertEqual(calls, [])
            self.assertEqual(b.list_zones()['snapshots'], [])  # refused before snapshotting
            b.change_zones('add', kind='no_go', rect=[0, 0, 500, 500], auto_wake=True)
            self.assertEqual(calls, ['wake', '30000'])
            # zone clean while asleep: no auto_wake -> sent directly (its start wakes the robot)
            calls.clear(); b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
            b.clean_areas([[0, 0, 500, 500]])
            self.assertEqual(calls, ['30000'])
            calls.clear()
            b.clean_areas([[0, 0, 500, 500]], auto_wake=True)
            self.assertEqual(calls, ['wake', '30000'])
        finally:
            b.wake_robot, socket.create_connection = orig_wake, orig_conn
            b.ENABLE_COMMANDS = False
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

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

    def test_clean_areas(self):
        import base64
        grid = bytes([127] * 16); blob = bytes([0xf0, 1]) + grid
        m = {'mapId': 9, 'cleanId': 'SN1-77', 'width': 4, 'height': 4, 'resolution': 0.05, 'x_min': 0.0,
             'y_min': 0.0, 'lz4_len': len(blob), 'map': base64.b64encode(blob).decode(),
             'smartArea': {'value': [{'id': 0, 'name': base64.b64encode(b'R').decode(),
                                      'vertexs': [[-2000, -2000], [2000, -2000], [2000, 2000], [-2000, 2000]]}]},
             'area': [{'id': 0, 'active': 'line', 'forbidType': 'all', 'name': 'rect0', 'vertexs': [[0, 0], [9, 9]]},
                      {'id': 2, 'active': 'forbid', 'forbidType': 'all', 'name': 'rect2',
                       'vertexs': [[0, 0], [5, 0], [5, 5], [0, 5]]}]}
        b.STATE.put_map(m)
        # asleep in a mapped room: zone clean must still go
        b.STATE.update_status({'mode': 'dormant', 'cleanId': 'SN1-77', 'pos': [100, 100]})
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        sent = []; orig = b.robot_request
        def fake(info, data, timeout=45, auto_wake=False, wakes=False):
            sent.append((info, data, wakes))
            return {'cmds': [{'message': 'ok', 'infoType': 21023}, {'message': 'ok', 'infoType': 21005}]}
        b.robot_request = fake
        try:
            r = b.clean_areas([[-5482, -240, -3482, 1759]])
            info, cmd, wakes = sent[-1]
            self.assertEqual((info, wakes, r['started']), ('30000', True, True))
            area = cmd['cmds'][0]['data']['extraAreas'][0]
            self.assertEqual((area['id'], area['name']), (3, 'rect3'))  # next free id after existing zones
            self.assertEqual(cmd['cmds'][0]['data']['cleanId'], [-2])
            self.assertEqual(b.LAST_COMMAND['name'], 'clean_areas')
        finally:
            b.robot_request = orig; b.ENABLE_COMMANDS = False
            b.STATE.update_status({'mode': 'idle', 'cleanId': 'SN1-77'})
            b.STATE.db.execute("DELETE FROM stories WHERE clean_id='SN1-77'"); b.STATE.db.commit()

    def test_unsafe_start_and_wake_refused_off_map(self):
        """The 2026-12-04 incident: starting off the saved map made the robot build a new map."""
        b.STATE.current['link'] = {'robot_connected': True}
        b.ENABLE_COMMANDS = True
        try:
            # idle in the office: outside every room of its map
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [6930, 3194]})
            with self.assertRaisesRegex(b.UnsafeStart, 'outside the rooms'): b.send_command('action', 'start', {})
            with self.assertRaisesRegex(b.UnsafeStart, 'outside the rooms'): b.clean_areas([[0, 0, 500, 500]])
            # dock (21012) is still allowed, and force=true overrides the guard
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'dock', {}))
            self.assertEqual(json.loads(raw)['infoType'], '21012')
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'start', {'force': True}))
            self.assertEqual(json.loads(raw)['infoType'], '21005')
            # no map loaded / unknown position
            b.STATE.update_status({'mode': 'idle', 'cleanId': '', 'pos': [0, 0]})
            with self.assertRaisesRegex(b.UnsafeStart, 'no map'): b.send_command('action', 'start', {})
            # auto-wake refused while dormant off the map (it would send start)
            b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [6930, 3194]})
            with self.assertRaisesRegex(b.RobotAsleep, 'auto-wake refused'):
                b.send_command('setting', 'auto_boost', {'value': False, 'auto_wake': True})
            # docked: start always allowed
            b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW, 'pos': [6930, 3194]})
            _, raw = self._with_fake_proxy(lambda: b.send_command('action', 'start', {}))
            self.assertEqual(json.loads(raw)['infoType'], '21005')
            ev = [e['summary'] for e in b.STATE.events(limit=50)]
            self.assertTrue(any('refused' in s for s in ev))
        finally:
            b.ENABLE_COMMANDS = False
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_map_replacement_detected_and_alerted(self):
        seq0, _ = b.wait_alerts(10**9, 0)
        st = lambda cid, mode='sweep': b.ingest({'robot_connected': True, 'data': {'infoType': 20001,
                                                 'data': {'mode': mode, 'cleanId': cid, 'pos': [100, 100]}}})
        st(NEW)                                   # first observation: no alert
        import time as _t
        fresh = f'SN1-{int(_t.time()) - 60}'      # robot just started a brand-new map
        st(fresh)
        seq, alerts = b.wait_alerts(seq0, 1)
        self.assertTrue(any('NEW map' in a['message'] for a in alerts), alerts)
        st('', 'idle')                            # then dropped it entirely
        _, alerts = b.wait_alerts(seq, 1)
        self.assertTrue(any('lost its map' in a['message'] for a in alerts), alerts)
        # an app-initiated changeMap via the cloud is expected: logged, no alert
        b.ingest({'origin': 'server', 'data': {'infoType': '21025', 'data': json.dumps(
            {'cmd': 'changeMap', 'cleanId': OLD, 'downUrl': 'https://x/y?Signature=SECRET', 'md5': '0' * 32})}})
        seq2, _ = b.wait_alerts(10**9, 0)
        st(OLD, 'fullcharge')
        _, none = b.wait_alerts(seq2, 0.2)
        self.assertEqual(none, [])
        ev = b.STATE.events(limit=30)
        self.assertTrue(any(e['kind'] == 'map' and '[expected]' in e['summary'] for e in ev))
        cloud = [e for e in ev if e['source'] == 'cloud']
        self.assertTrue(cloud and 'SECRET' not in json.dumps(cloud))   # signed URLs never stored

    def test_status_reply_counts_as_status_and_learns_dock(self):
        # Reply to our own 20001 poll (what the proxy forwards as cmd_response)
        b.ingest({'robot_connected': True, 'data': {'cmd_response': {'taskid': 't', 'infoType': '20001', 'result': {
            'message': 'ok', 'infoType': 20001,
            'data': {'mode': 'fullcharge', 'pos': [-28, 27], 'phi': -3121, 'cleanId': 'SN1-DOCK'}}}}})
        self.assertEqual(b.STATE.get_state('status')['mode'], 'fullcharge')
        self.assertEqual(b.STATE.dock('SN1-DOCK')['pos'], [-28, 27])
        self.assertGreater(b.STATE.current.get('status_at', 0), 0)

    def test_schedule_ids_survive_deleting_an_earlier_entry(self):
        rep = lambda t: {'startTime': t, 'endTime': 82800, 'active': True, 'unlock': True, 'period': [0, 1, 2, 3, 4, 5, 6]}
        dnd = {'startTime': 72000, 'endTime': 28800, 'active': False, 'unlock': True, 'period': []}
        robot = {'timeZone': -7.0, 'value': [rep(32400), rep(63900), dnd]}
        orig = b.robot_request

        def fake(info, data, timeout=45, auto_wake=False, wakes=False):
            if info == '21002': return json.loads(json.dumps(robot))
            if info == '21001': robot['value'] = data['value']; return {}
        b.robot_request = fake; b.ENABLE_COMMANDS = True
        b.STATE.db.execute("DELETE FROM state WHERE key='schedule_ids'"); b.STATE.db.commit()
        b.STATE.current.pop('schedule_ids', None)
        try:
            b.read_schedule()
            before = [e['id'] for e in b.schedule_view()['entries']]
            self.assertEqual(before[-1], 'dnd')
            v = b.change_schedule('update', 1, {'time': '18:00', 'enabled': False})
            self.assertEqual([e['id'] for e in v['entries']], before)
            v = b.change_schedule('delete', 0)
            self.assertEqual([(e['id'], e['index']) for e in v['entries']], [(before[1], 0), ('dnd', 1)])
            # persisted: a fresh process (empty in-memory cache) keeps the ids
            b.STATE.current.pop('schedule_ids', None); b.SCHEDULE_CACHE.clear()
            b.read_schedule()
            self.assertEqual([e['id'] for e in b.schedule_view()['entries']], [before[1], 'dnd'])
        finally:
            b.robot_request = orig; b.ENABLE_COMMANDS = False

    def test_schedule_write_dormant_flag(self):
        """S8_SCHEDULE_WRITE_DORMANT: try 21001 without waking; fall back to the gated write."""
        rep = lambda t: {'startTime': t, 'endTime': 82800, 'active': True, 'unlock': True, 'period': [0, 1, 2, 3, 4, 5, 6]}
        robot = {'timeZone': -7.0, 'value': [rep(32400)]}
        ADD10 = {'time': '10:00', 'days': ['mon']}; ADD11 = {'time': '11:00', 'days': ['tue']}
        calls = []
        behaviour = {'dormant_write': 'ok'}  # ok | timeout | ignored
        orig = b.robot_request

        def fake(info, data, timeout=45, auto_wake=False, wakes=False):
            calls.append((info, 'nogate' if wakes else ('wake' if auto_wake else 'gate')))
            if info == '21002': return json.loads(json.dumps(robot))
            if info == '21001':
                if wakes:  # the dormant attempt
                    if behaviour['dormant_write'] == 'timeout': raise TimeoutError('no answer')
                    if behaviour['dormant_write'] == 'ignored': return {}
                elif b.robot_asleep() and not auto_wake:
                    raise b.RobotAsleep(b.ASLEEP_MESSAGE)
                robot['value'] = data['value']; return {}
        b.robot_request = fake; b.ENABLE_COMMANDS = True
        b.STATE.update_status({'mode': 'dormant', 'cleanId': NEW, 'pos': [100, 100]})
        old = b.SCHEDULE_WRITE_DORMANT
        try:
            # flag off (default): straight to the gated write -> fails fast without auto-wake
            b.SCHEDULE_WRITE_DORMANT = False
            self.assertFalse(old)
            with self.assertRaisesRegex(b.RobotAsleep, 'asleep'): b.change_schedule('add', body=ADD10)
            self.assertEqual([c for c in calls if c[0] == '21001'], [('21001', 'gate')])
            # flag on, robot accepts while dormant: no wake
            b.SCHEDULE_WRITE_DORMANT = True; calls.clear()
            v = b.change_schedule('add', body=ADD10)
            self.assertEqual(len(v['entries']), 2)
            self.assertEqual([c for c in calls if c[0] == '21001'], [('21001', 'nogate')])
            # flag on, robot times out: falls back to the auto-wake write
            behaviour['dormant_write'] = 'timeout'; calls.clear()
            v = b.change_schedule('add', body=ADD11, auto_wake=True)
            self.assertEqual(len(v['entries']), 3)
            self.assertEqual([c for c in calls if c[0] == '21001'], [('21001', 'nogate'), ('21001', 'wake')])
            # flag on, robot acks but ignores it, no auto-wake: falls back and fails fast
            behaviour['dormant_write'] = 'ignored'; calls.clear()
            with self.assertRaisesRegex(b.RobotAsleep, 'asleep'): b.change_schedule('delete', 0)
            self.assertEqual([c for c in calls if c[0] == '21001'], [('21001', 'nogate'), ('21001', 'gate')])
            # awake robot: the flag changes nothing
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]}); calls.clear()
            b.change_schedule('delete', 0)
            self.assertEqual([c for c in calls if c[0] == '21001'], [('21001', 'gate')])
        finally:
            b.robot_request = orig; b.ENABLE_COMMANDS = False; b.SCHEDULE_WRITE_DORMANT = old
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_path_poller_lifecycle_and_storage(self):
        """Poll while cleaning, persist the run (downsampled) when it ends, expose it to the card."""
        b.STATE.current['link'] = {'robot_connected': True}
        b.PATH.finish()
        robot_path = [[i, -i] for i in range(1500)]
        asked = []

        def fake(start):
            asked.append(start)
            chunk = robot_path[start:start + 1024]
            return {'pathID': 66001, 'startPos': start, 'pointCounts': len(chunk),
                    'totalPoints': len(robot_path), 'posArray': chunk}
        orig_max = b.STATE.PATH_MAX_POINTS; b.STATE.PATH_MAX_POINTS = 1000
        try:
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
            self.assertEqual(b.path_tick(fake), 'idle'); self.assertEqual(asked, [])
            b.STATE.update_status({'mode': 'sweep', 'cleanId': NEW, 'pos': [100, 100]})
            self.assertEqual(b.path_tick(fake), 'polled')
            self.assertEqual(asked, [0, 1024])
            v = b.path_view()
            self.assertTrue(v['active']); self.assertEqual(len(v['current']['points']), 1500)
            self.assertEqual(v['robot']['pos'], [100, 100])
            cp = b.card_path()
            self.assertTrue(cp['active']); self.assertLessEqual(len(cp['points']), b.CARD_PATH_POINTS)
            # disconnected: no requests
            b.STATE.current['link'] = {'robot_connected': False}; asked.clear()
            self.assertEqual(b.path_tick(fake), 'idle'); self.assertEqual(asked, [])
            b.STATE.current['link'] = {'robot_connected': True}
            # robot failing to answer doesn't break the tracker
            def boom(start): raise TimeoutError('no answer')
            self.assertEqual(b.path_tick(boom), 'polled')
            # run ends (docked): final fetch, then persisted downsampled, tracker reset
            robot_path += [[9000, 9000]]
            b.STATE.update_status({'mode': 'charge', 'cleanId': NEW, 'pos': [0, 5]})
            asked.clear()
            self.assertEqual(b.path_tick(fake), 'finished')
            self.assertEqual(asked, [1024])
            self.assertIsNone(b.PATH.path_id)
            last = b.STATE.last_path_run(NEW)
            self.assertEqual((last['path_id'], last['total'], len(last['points'])), (66001, 1501, 1000))
            self.assertEqual(last['points'][-1], [9000, 9000])
            self.assertEqual(b.path_tick(fake), 'idle')
            v = b.path_view(50)
            self.assertFalse(v['active']); self.assertIsNone(v['current'])
            self.assertEqual(len(v['last']['points']), 50)
            cp = b.card_path()
            self.assertFalse(cp['active']); self.assertEqual(cp['path_id'], 66001)
        finally:
            b.STATE.PATH_MAX_POINTS = orig_max
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})

    def test_path_runs_capped(self):
        orig = b.STATE.PATH_KEEP_RUNS; b.STATE.PATH_KEEP_RUNS = 3
        try:
            for i in range(5):
                b.STATE.save_path_run({'path_id': 100 + i, 'story_id': 'SN1-CAP', 'ended_at': 1000 + i,
                                       'points': [[i, i], [i + 1, i]]})
            n = b.STATE.db.execute('SELECT COUNT(*) FROM path_runs').fetchone()[0]
            self.assertEqual(n, 3)
            self.assertEqual(b.STATE.last_path_run('SN1-CAP')['path_id'], 104)
            b.STATE.save_path_run({'path_id': 1, 'points': []})  # empty runs are not stored
            self.assertIsNone(b.STATE.db.execute('SELECT 1 FROM path_runs WHERE path_id=1').fetchone())
        finally:
            b.STATE.PATH_KEEP_RUNS = orig
            b.STATE.db.execute('DELETE FROM path_runs'); b.STATE.db.commit()

    def test_rooms_local_flow(self):
        """Proxy sync, HA edit -> override + 26100 areaModify, robot fetch served locally, undo,
        room clean -> activeIds + 26100 start, gates and the map-safety guard."""
        import base64, s8_rooms as sr
        cid = 'SN1-1700000000'
        blob = bytes([0xf0, 1]) + bytes([127] * 16)
        rooms = [{'id': i, 'name': base64.b64encode(f'Room {i}'.encode()).decode(), 'cleanTimes': 1,
                  'material': 0, 'radius': 0, 'relativeRoom': -1, 'roomType': '', 'waterPump': 1,
                  'windMode': 'auto', 'vertexs': [[-2000 + 2000 * i, -2000], [2000 * i, -2000],
                                                 [2000 * i, 2000], [-2000 + 2000 * i, 2000]]} for i in range(2)]
        b.STATE.put_map({'mapId': 9, 'cleanId': cid, 'width': 4, 'height': 4, 'resolution': 0.05, 'x_min': 0.0,
                         'y_min': 0.0, 'lz4_len': len(blob), 'map': base64.b64encode(blob).decode(),
                         'smartArea': {'value': [{k: v for k, v in r.items() if k not in ('windMode', 'waterPump')}
                                                 for r in rooms]}, 'area': []})
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': cid, 'pos': [-1000, 0]})
        b.STATE.current['link'] = {'robot_connected': True}
        cloud = {'activeIds': [0], 'areaCleanActiveId': [], 'autoOrder': True, 'cleanTimes': 1, 'isAttrOn': 1,
                 'mapId': 9, 'value': rooms}
        sent = []; orig = b.robot_request

        def fake(info, data, timeout=45, auto_wake=False, wakes=False):
            sent.append((info, data, wakes))
            # robot acks, then fetches getAreaSetting through the proxy
            def fetch():  # what the proxy does: ask the bridge, else forward to 360 and record its answer
                with b.LOCK:
                    if b.proxy_area_setting(data['cleanid']) is None:
                        b.record_cloud_area_setting(data['cleanid'], json.dumps(sr.envelope(cloud)))
            threading.Timer(0.05, fetch).start()
            return {'code': 0}
        b.robot_request = fake
        try:
            # nothing known about per-room settings yet (map push lacks them): no proxy answer, no writes
            self.assertIsNone(b.proxy_area_setting(cid))
            b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED, b.ENABLE_ROOMS_LOCAL = True, True, True
            with self.assertRaisesRegex(ValueError, 'not seen'): b.change_room(0, water=2)
            # proxy records 360's answer (app edit) -> baseline known, still no local override
            r = b.record_cloud_area_setting(cid, json.dumps(sr.envelope(cloud)).encode())
            self.assertEqual((r['rooms'], r['override']), (2, None))
            self.assertIsNone(b.proxy_area_setting(cid))
            # gates
            b.ENABLE_ROOMS_LOCAL = False
            with self.assertRaisesRegex(PermissionError, 'S8_ROOMS_LOCAL'): b.change_room(0, water=2)
            b.ENABLE_ROOMS_LOCAL, b.ENABLE_UNVERIFIED = True, False
            with self.assertRaisesRegex(PermissionError, 'not been verified'): b.change_room(0, water=2)
            with self.assertRaisesRegex(PermissionError, 'not been verified'): b.clean_rooms([1])
            b.ENABLE_UNVERIFIED = True
            # HA rename + settings
            v = b.change_room(1, name='Office', suction='strong', water=3, passes=2)
            self.assertEqual(sent[-1][:2], ('26100', {'cleanid': cid, 'cmd': 'areaModify', 'mapId': 9, 'mapUrl': ''}))
            self.assertTrue(v['robot_fetched'])
            self.assertEqual(v['rooms'][1], {'id': 1, 'name': 'Office', 'suction': 'strong', 'water': 3,
                                             'passes': 2, 'room_type': None, 'selected': False})
            served = sr.parse_envelope(b.proxy_area_setting(cid))
            self.assertEqual(served['value'][0], rooms[0])  # untouched room keeps 360's settings
            self.assertEqual(base64.b64decode(served['value'][1]['name']).decode(), 'Office')
            self.assertEqual(served['activeIds'], [0])
            # undo -> back to no override -> proxy lets 360 answer again
            u = b.restore_rooms()
            self.assertEqual(sent[-1][1]['cmd'], 'areaModify')
            self.assertFalse(u['local_override'])
            self.assertIsNone(b.proxy_area_setting(cid))
            # room clean: activeIds then 26100 start
            r = b.clean_rooms([1])
            self.assertEqual(sent[-1], ('26100', {'cleanid': cid, 'cmd': 'start', 'mapId': 0, 'mapUrl': ''}, True))
            self.assertEqual((r['rooms'], r['robot_fetched']), ([1], True))
            self.assertEqual(json.loads(b.proxy_area_setting(cid)['data']['areaSetting'])['activeIds'], [1])
            self.assertEqual(b.LAST_COMMAND['name'], 'clean_rooms')
            with self.assertRaisesRegex(ValueError, 'no room'): b.clean_rooms([7])
            # off the map: refused like start / zone clean
            b.STATE.update_status({'mode': 'idle', 'cleanId': cid, 'pos': [6930, 3194]})
            n = len(sent)
            with self.assertRaisesRegex(b.UnsafeStart, 'outside the rooms'): b.clean_rooms([1])
            self.assertEqual(len(sent), n)
            # app edit after ours wins for that field
            b.STATE.update_status({'mode': 'fullcharge', 'cleanId': cid, 'pos': [-1000, 0]})
            b.change_room(0, water=3)
            newer = json.loads(json.dumps(cloud)); newer['value'][0]['waterPump'] = 0
            r = b.record_cloud_area_setting(cid, json.dumps(sr.envelope(newer)))
            self.assertIn('room 0 waterPump', r['dropped'])
            self.assertEqual(b.rooms_view()['rooms'][0]['water'], 0)
            ev = [e['summary'] for e in b.STATE.events(limit=40)]
            self.assertTrue(any('room 1 settings' in s for s in ev) and any('room clean [1]' in s for s in ev))
            with self.assertRaisesRegex(ValueError, 'invalid cleanId'): b.proxy_area_setting('../x')
        finally:
            b.robot_request = orig
            b.ENABLE_COMMANDS, b.ENABLE_UNVERIFIED, b.ENABLE_ROOMS_LOCAL = False, False, False
            b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
            b.STATE.db.execute('DELETE FROM stories WHERE clean_id=?', (cid,)); b.STATE.db.commit()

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


class MapLifecycleBridgeTests(FakeProxyMixin, unittest.TestCase):
    """Pinned home map, hidden stories and revisions through the bridge and its HTTP API."""
    @classmethod
    def setUpClass(cls):
        from http.server import ThreadingHTTPServer
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), b.API)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls): cls.server.shutdown(); cls.server.server_close()

    def setUp(self):
        reset_bridge()
        b.STATE.db.execute('DELETE FROM story_meta'); b.STATE.db.execute("DELETE FROM state WHERE key='last_map_loss'")
        b.STATE.db.commit(); b.STATE.current.pop('last_map_loss', None)
        b.PENDING_RESTORE.clear()

    def http(self, method, path, body=None):
        import urllib.request, urllib.error
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as r: return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e: return e.code, json.loads(e.read())

    def test_rename_map_path(self):
        """s8_local.rename_map: HA finds the map (id, name or select label) and POSTs
        /api/stories/<id>/name; the new name shows in /api/stories and is matched afterwards."""
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'custom_components' / 's8_local'))
        import story_list
        name_of = lambda: next(s['name'] for s in self.http('GET', '/api/stories?all=1')[1] if s['story_id'] == NEW)
        write_story(OLD)
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW})
        stories = self.http('GET', '/api/stories?all=1')[1]
        target = story_list.find_map(stories, None)  # no map given = the map in use
        self.assertEqual([s['story_id'] for s in target], [NEW])
        code, r = self.http('POST', f'/api/stories/{NEW}/name', {'name': '  Upstairs  '})
        self.assertEqual((code, r), (200, {'story_id': NEW, 'name': 'Upstairs'}))
        self.assertEqual(name_of(), 'Upstairs')
        stories = self.http('GET', '/api/stories?all=1')[1]
        self.assertEqual([s['story_id'] for s in story_list.find_map(stories, 'Upstairs')], [NEW])
        # rename again (a second service call, matched by the new name)
        self.assertEqual(self.http('POST', f'/api/stories/{NEW}/name', {'name': 'Main floor'})[0], 200)
        self.assertEqual(name_of(), 'Main floor')
        # invalid: empty, too long, missing, unknown map -> 400, nothing changed
        for body in ({'name': '   '}, {'name': 'x' * 65}, {}):
            self.assertEqual(self.http('POST', f'/api/stories/{NEW}/name', body)[0], 400, body)
        self.assertEqual(self.http('POST', '/api/stories/SN1-404/name', {'name': 'Nope'})[0], 400)
        self.assertEqual(name_of(), 'Main floor')

    def test_health_needs_no_token_and_reports_stream(self):
        b.STATE.current['proxy_stream'] = True
        tok, b.TOKEN = b.TOKEN, 'secret'
        try:
            status, body = self.http('GET', '/api/health')
            self.assertEqual((status, body['ok'], body['proxy_stream']), (200, True, True))
            self.assertEqual(self.http('GET', '/api/status')[0], 401)
        finally: b.TOKEN = tok; b.STATE.current.pop('proxy_stream', None)

    def test_pin_hide_endpoints_and_filtered_list(self):
        import time as _t
        write_story(OLD)
        junk = f'SN1-{int(_t.time()) - 3600}'; put_mapped_story(junk)  # unnamed, never restorable
        b.STATE.update_status({'mode': 'fullcharge', 'cleanId': NEW})
        ids = lambda q='': [s['story_id'] for s in self.http('GET', '/api/stories' + q)[1]]
        self.assertNotIn(junk, ids())
        self.assertIn(junk, ids('?all=1'))
        hidden = {s['story_id']: s['hidden_reason'] for s in self.http('GET', '/api/stories?all=1')[1]}
        self.assertEqual(hidden[junk], 'abandoned')
        code, s = self.http('POST', f'/api/stories/{OLD}/pin')     # file-only story can be pinned
        self.assertEqual((code, s['pinned']), (200, True))
        self.assertEqual(ids()[0], OLD)                              # pinned first
        self.assertEqual(self.http('GET', '/api/status')[1]['pinned_map'], OLD)
        self.assertEqual(self.http('POST', f'/api/stories/{OLD}/hide')[0], 400)  # pinned: unpin first
        self.assertEqual(self.http('POST', f'/api/stories/{OLD}/unpin')[0], 200)
        self.assertEqual(self.http('POST', f'/api/stories/{OLD}/hide')[0], 200)
        self.assertNotIn(OLD, ids())
        self.assertEqual(self.http('POST', f'/api/stories/{OLD}/unhide')[0], 200)
        self.assertIn(OLD, ids())
        self.assertEqual(self.http('POST', f'/api/stories/{junk}/unhide')[0], 200)
        self.assertIn(junk, ids())
        self.assertEqual(self.http('POST', '/api/stories/SN1-5/pin')[0], 404)
        self.assertEqual(self.http('POST', '/api/stories/..%2Fx-1/pin')[0], 400)
        # DELETE forgets bridge metadata only; captured files are kept
        self.assertEqual(self.http('DELETE', f'/api/stories/{NEW}')[0], 409)   # in use
        code, r = self.http('DELETE', f'/api/stories/{OLD}')
        self.assertEqual((code, r['forgotten']), (200, True))
        self.assertTrue(Path(b.STORY_DIR, OLD + '.json').exists())
        self.assertNotIn(OLD, ids())
        self.assertIn(OLD, ids('?all=1'))
        self.assertEqual(self.http('DELETE', '/api/stories/SN1-5')[0], 404)
        b.STATE.db.execute('DELETE FROM stories WHERE clean_id=?', (junk,)); b.STATE.db.commit()

    def test_story_revisions_endpoint(self):
        put_mapped_story(NEW); put_mapped_story(NEW)   # same map pushed after two runs
        code, revs = self.http('GET', f'/api/stories/{NEW}/revisions')
        self.assertEqual((code, len(revs)), (200, 1))
        self.assertEqual(self.http('GET', '/api/stories/bad/revisions')[0], 404)

    def _replace_map(self):
        """The robot (on NEW) builds a brand-new map: alert(s) published since seq0."""
        import time as _t
        seq0, _ = b.wait_alerts(10**9, 0)
        st = lambda cid, mode='sweep': b.ingest({'robot_connected': True, 'data': {'infoType': 20001,
                                                 'data': {'mode': mode, 'cleanId': cid, 'pos': [100, 100]}}})
        st(NEW); fresh = f'SN1-{int(_t.time()) - 60}'; st(fresh)
        _, alerts = b.wait_alerts(seq0, 1)
        return fresh, st, [a for a in alerts if a['code'] == -3]

    def test_alert_names_pinned_map_and_one_call_restore(self):
        write_story(NEW, md5='b' * 32)
        b.STATE.rename_story(NEW, 'Downstairs'); b.STATE.pin_story(NEW)
        fresh, st, alerts = self._replace_map()
        self.assertEqual(len(alerts), 1)
        self.assertIn('pinned map "Downstairs"', alerts[0]['message'])
        self.assertIn(NEW, alerts[0]['message'])
        self.assertEqual(alerts[0]['restore_target'], NEW)
        self.assertNotIn('Auto-restore', alerts[0]['message'])
        # not docked -> refused; docked -> the same changeMap as restore_story
        self.assertEqual(self.http('POST', '/api/stories/pinned/restore')[0], 409)
        st(fresh, 'fullcharge')
        self.assertEqual(b.PENDING_RESTORE, {})                      # flag off: nothing automatic
        state, raw = self._with_fake_proxy(lambda: b.restore_pinned())
        self.assertEqual(state['target'], NEW)
        self.assertEqual(json.loads(raw)['data']['cleanId'], NEW)
        b.RESTORE.clear(); b.RESTORE['state'] = 'idle'
        with self.assertRaisesRegex(ValueError, 'not pinned'): b.restore_pinned(OLD)
        b.ENABLE_RESTORE = False
        try:
            self.assertEqual(self.http('POST', '/api/stories/pinned/restore')[0], 403)
        finally: b.ENABLE_RESTORE = True
        b.STATE.unpin_story(NEW)
        code, r = self.http('POST', '/api/stories/pinned/restore')
        self.assertEqual(code, 409); self.assertIn('no pinned map', r['error'])

    def test_alert_without_pin_suggests_pinning(self):
        _, _, alerts = self._replace_map()
        self.assertIn('pin your home map', alerts[0]['message'])
        self.assertIsNone(alerts[0]['restore_target'])

    def test_auto_restore_pinned_flag(self):
        self.assertFalse(os.environ.get('S8_AUTO_RESTORE_PINNED'))
        self.assertFalse(b.AUTO_RESTORE_PINNED)                     # off by default
        write_story(NEW, md5='b' * 32); b.STATE.pin_story(NEW)
        b.AUTO_RESTORE_PINNED = True
        sent = []; orig = b.restore_story
        b.restore_story = lambda cid: sent.append(cid) or {'state': 'sent', 'target': cid}
        try:
            fresh, st, alerts = self._replace_map()
            self.assertIn('Auto-restore is on', alerts[0]['message'])
            self.assertEqual(b.PENDING_RESTORE['target'], NEW)
            st(fresh, 'sweep'); st(fresh, 'backcharge')
            self.assertEqual(sent, [])                               # only once docked
            st(fresh, 'charge')
            self.assertEqual(sent, [NEW]); self.assertEqual(b.PENDING_RESTORE, {})
            st(fresh, 'fullcharge')
            self.assertEqual(sent, [NEW])                            # one attempt per incident
            self.assertTrue(any('auto-restored' in e['summary'] for e in b.STATE.events(limit=20)))
        finally:
            b.restore_story = orig; b.AUTO_RESTORE_PINNED = False


if __name__ == '__main__':
    unittest.main()
