"""Room settings (getAreaSetting) model. The fixture has the exact shape of a captured S8
areaSetting (key set, types, per-room variations such as a missing roomType or an "active" key),
with generic names and tiny outlines."""
import base64
import json
import unittest

import s8_rooms as sr

SQ = [[0, 0], [1000, 0], [1000, 1000], [0, 1000]]


def room(i, **kw):
    r = {'cleanTimes': 1, 'id': i, 'material': 0, 'name': base64.b64encode(f'Room {i}'.encode()).decode(),
         'radius': 0, 'relativeRoom': -1, 'roomType': '', 'vertexs': [[x + 2000 * i, y] for x, y in SQ],
         'waterPump': 1, 'windMode': 'auto'}
    r.update(kw)
    return r


# Captured shape (S8, mapId 9): top-level keys + rooms; room 2 'hallway', room 3 has "active",
# room 4 'kitchen' + "active", room 5 has no roomType at all.
CLOUD = {'activeIds': [0], 'areaCleanActiveId': [], 'autoOrder': True, 'cleanTimes': 1, 'isAttrOn': 1, 'mapId': 9,
         'value': [room(0), room(1), room(2, roomType='hallway'), room(3, active='normal'),
                   room(4, active='normal', roomType='kitchen'),
                   {k: v for k, v in room(5).items() if k != 'roomType'}]}
# The robot's 20002 smartArea carries the same rooms (ids, names, outlines).
MAP = {'mapId': 9, 'cleanId': 'SN1-100', 'smartArea': {'value': json.loads(json.dumps(CLOUD['value']))}}


class RoomSettingsTests(unittest.TestCase):
    def test_shape_round_trips_unchanged(self):
        self.assertEqual(sr.build(MAP, CLOUD), CLOUD)
        self.assertEqual(sr.build(None, CLOUD), CLOUD)            # cloud copy only
        self.assertEqual(sr.build(MAP)['value'], CLOUD['value'])  # map push only
        self.assertEqual(sorted(sr.build(MAP)), sorted(CLOUD))
        self.assertNotIn('roomType', sr.build(MAP, CLOUD)['value'][5])  # never invent fields

    def test_envelope_is_the_cloud_response(self):
        env = sr.envelope(CLOUD)
        self.assertEqual(sorted(env), ['data', 'errmsg', 'errno'])
        self.assertEqual((env['errno'], env['errmsg'], list(env['data'])), (0, 'success', ['areaSetting']))
        self.assertIsInstance(env['data']['areaSetting'], str)
        self.assertEqual(json.loads(env['data']['areaSetting']), CLOUD)
        self.assertEqual(sr.parse_envelope(json.dumps(env)), CLOUD)
        with self.assertRaises(ValueError): sr.parse_envelope({'errno': 1, 'errmsg': 'x'})

    def test_overrides(self):
        ov = sr.apply_change({}, CLOUD, 1, name='Büro', suction='max', water=3, passes=2)
        s = sr.build(MAP, CLOUD, ov)
        r1 = s['value'][1]
        self.assertEqual(base64.b64decode(r1['name']).decode(), 'Büro')
        self.assertEqual((r1['windMode'], r1['waterPump'], r1['cleanTimes']), ('max', 3, 2))
        self.assertEqual(s['value'][0], CLOUD['value'][0])  # other rooms untouched
        self.assertEqual(sr.apply_change({}, CLOUD, 0, suction='standard')['rooms']['0'], {'windMode': 'auto'})
        for bad in ({'water': 4}, {'passes': 3}, {'suction': 'turbo'}, {'name': ' '}, {'name': 'x' * 25}, {}):
            with self.assertRaises(ValueError, msg=bad): sr.apply_change({}, CLOUD, 0, **bad)
        with self.assertRaisesRegex(ValueError, 'no room'): sr.apply_change({}, CLOUD, 42, water=1)
        self.assertTrue(sr.has_override(ov))
        self.assertFalse(sr.has_override({}))

    def test_room_selection_expires(self):
        ov = sr.select_rooms({}, CLOUD, [4, 2, 4], now=1000)
        self.assertEqual(ov['activeIds'], [4, 2])
        self.assertEqual(sr.build(MAP, CLOUD, ov, now=1001)['activeIds'], [4, 2])
        self.assertTrue(sr.has_override(ov, now=1001))
        later = 1000 + sr.SELECTION_TTL + 1  # after the clean: the app's selection applies again
        self.assertEqual(sr.build(MAP, CLOUD, ov, now=later)['activeIds'], [0])
        self.assertFalse(sr.has_override(ov, now=later))
        for bad in ([], [9], ['1'], None):
            with self.assertRaises(ValueError): sr.select_rooms({}, CLOUD, bad)

    def test_map_changes_drop_unknown_rooms(self):
        small = {'mapId': 9, 'smartArea': {'value': CLOUD['value'][:2]}}
        ov = sr.apply_change({}, CLOUD, 4, water=0)
        ov = sr.select_rooms(ov, CLOUD, [1, 4])
        s = sr.build(small, CLOUD, ov)
        self.assertEqual([r['id'] for r in s['value']], [0, 1])
        self.assertEqual(s['activeIds'], [1])

    def test_validate_rejects_garbage(self):
        for mutate in (lambda s: s['value'][0].update(windMode='turbo'),
                       lambda s: s['value'][0].update(waterPump=7),
                       lambda s: s['value'][0].update(vertexs=[[0, 0]]),
                       lambda s: s['value'][0].update(name='not base64!'),
                       lambda s: s['value'].append(dict(s['value'][0])),
                       lambda s: s.update(activeIds=[99]),
                       lambda s: s.update(mapId='9')):
            s = json.loads(json.dumps(CLOUD)); mutate(s)
            with self.assertRaises(ValueError): sr.validate(s)

    def test_app_edit_wins_over_older_bridge_override(self):
        ov = sr.apply_change({}, CLOUD, 0, water=3, suction='quiet')
        ov = sr.select_rooms(ov, CLOUD, [1])
        new = json.loads(json.dumps(CLOUD))
        new['value'][0]['waterPump'] = 0  # app changed water for room 0 after our edit
        kept, dropped = sr.reconcile(ov, CLOUD, new)
        self.assertEqual(kept['rooms'], {'0': {'windMode': 'quiet'}})
        self.assertEqual(dropped, ['room 0 waterPump'])
        self.assertEqual(kept['activeIds'], [1])
        new['activeIds'] = [3]  # app saved its own selection
        kept, dropped = sr.reconcile(ov, CLOUD, new)
        self.assertNotIn('activeIds', kept)
        self.assertEqual(sr.reconcile(ov, None, new), (ov, []))  # nothing to compare against yet

    def test_26100_payloads_match_the_cloud(self):
        self.assertEqual(sr.modify_command('SN1-100', 9),
                         {'cleanid': 'SN1-100', 'cmd': 'areaModify', 'mapId': 9, 'mapUrl': ''})
        self.assertEqual(sr.start_command('SN1-100'),
                         {'cleanid': 'SN1-100', 'cmd': 'start', 'mapId': 0, 'mapUrl': ''})
        self.assertTrue(sr.ack_ok({'code': 0}))
        self.assertFalse(sr.ack_ok({'code': 1}))


if __name__ == '__main__':
    unittest.main()
