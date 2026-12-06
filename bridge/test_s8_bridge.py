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


class BridgeTests(unittest.TestCase):
    def setUp(self):
        b.RESTORE.clear(); b.RESTORE['state'] = 'idle'
        for f in Path(b.STORY_DIR).iterdir(): f.unlink()
        put_mapped_story(NEW)
        b.STATE.db.execute("DELETE FROM state WHERE key IN ('active_map_seen','map_switch_expected')"); b.STATE.db.commit()
        b.STATE.current.pop('active_map_seen', None); b.STATE.current.pop('map_switch_expected', None)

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
        self.assertEqual(sent, ['21005'])
        b.STATE.update_status({'mode': 'idle', 'cleanId': NEW, 'pos': [100, 100]})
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


if __name__ == '__main__':
    unittest.main()
