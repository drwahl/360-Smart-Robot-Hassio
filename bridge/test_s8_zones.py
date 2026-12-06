"""Zone model tests using the exact payloads captured from the 360 app on the S8."""
import copy
import unittest

import s8_zones as sz

# 20002 map push `area` as seen on the robot (wall padded with [0,0]).
MAP_AREA = [
    {"mapId": 9, "name": "rect2", "id": 0, "tag": "tag0", "vertexs": [[4875, 3182], [5949, 3176], [0, 0], [0, 0]],
     "active": "line", "mode": "default", "forbidType": "all"},
    {"mapId": 9, "name": "rect1", "id": 1, "tag": "tag1",
     "vertexs": [[-8332, 6241], [-11271, 6241], [-11271, 6586], [-8332, 6586]],
     "active": "forbid", "mode": "default", "forbidType": "all"},
    {"mapId": 9, "name": "rect2", "id": 2, "tag": "tag2",
     "vertexs": [[8939, 4385], [1898, 4385], [1898, 10222], [8939, 10222]],
     "active": "forbid", "mode": "default", "forbidType": "all"}]

# App write #1 from the capture (added a no-go box, id 3).
APP_ADD_NO_GO = {"cmds": [{"data": {"autoOrder": False, "cleanTimes": 0, "isAttrOn": 0, "mapId": 9, "value": [
    {"active": "line", "cleanTimes": 0, "forbidType": "all", "id": 0, "material": 0, "mode": "default", "name": "rect2",
     "radius": 0, "relativeRoom": -1, "tag": "tag0", "vertexs": [[4875, 3181], [5949, 3176]], "waterPump": 0},
    {"active": "forbid", "cleanTimes": 0, "forbidType": "all", "id": 1, "material": 0, "mode": "default",
     "name": "rect1", "radius": 0, "relativeRoom": -1, "tag": "tag1",
     "vertexs": [[-8332, 6241], [-11271, 6241], [-11271, 6586], [-8332, 6586]], "waterPump": 0},
    {"active": "forbid", "cleanTimes": 0, "forbidType": "all", "id": 2, "material": 0, "mode": "default",
     "name": "rect2", "radius": 0, "relativeRoom": -1, "tag": "tag2",
     "vertexs": [[8939, 4385], [1898, 4385], [1898, 10222], [8939, 10222]], "waterPump": 0},
    {"active": "forbid", "cleanTimes": 0, "forbidType": "all", "id": 3, "material": 0, "name": "rect3",
     "radius": 0, "relativeRoom": -1, "vertexs": [[-2675, 3808], [-675, 3808], [-675, 5808], [-2675, 5808]],
     "waterPump": 0}]}, "infoType": "21003"},
    {"data": {"cleanId": [-1, 0, 1, 2, 3], "extraAreas": [], "mapId": 9}, "infoType": "21023"}],
    "mainCmds": ["21005"]}


class ZoneTests(unittest.TestCase):
    def test_from_map_strips_wall_padding(self):
        z = sz.from_map(MAP_AREA)
        self.assertEqual(z[0]['vertexs'], [[4875, 3182], [5949, 3176]])
        self.assertEqual([sz.kind_of(e) for e in z], ['wall', 'no_go', 'no_go'])

    def test_add_matches_app_payload(self):
        zones = sz.apply(sz.from_map(MAP_AREA), 'add', kind='no_go', rect=[-675, 5808, -2675, 3808])
        cmd = sz.write_command(9, zones)
        app = APP_ADD_NO_GO
        self.assertEqual(cmd['mainCmds'], app['mainCmds'])
        self.assertEqual([c['infoType'] for c in cmd['cmds']], ['21003', '21023'])
        self.assertEqual(cmd['cmds'][1]['data'], app['cmds'][1]['data'])
        new, ref = cmd['cmds'][0]['data']['value'][3], app['cmds'][0]['data']['value'][3]
        self.assertEqual(new, ref)  # identical entry to the one the app wrote
        top = {k: v for k, v in cmd['cmds'][0]['data'].items() if k != 'value'}
        self.assertEqual(top, {k: v for k, v in app['cmds'][0]['data'].items() if k != 'value'})

    def test_mop_zone_and_wall(self):
        zones = sz.apply(sz.from_map(MAP_AREA), 'add', kind='no_mop', rect=[-3025, 665, -1025, 2665])
        zones = sz.apply(zones, 'add', kind='wall', points=[[-5304, 2741], [-3304, 2741]])
        self.assertEqual((zones[3]['active'], zones[3]['forbidType'], zones[3]['id']), ('forbid', 'mop', 3))
        self.assertEqual((zones[4]['active'], zones[4]['vertexs'], zones[4]['id']), ('line', [[-5304, 2741], [-3304, 2741]], 4))
        self.assertEqual(sz.write_command(9, zones)['cmds'][1]['data']['cleanId'], [-1, 0, 1, 2, 3, 4])

    def test_delete_and_validation(self):
        zones = sz.from_map(MAP_AREA)
        self.assertEqual([z['id'] for z in sz.apply(zones, 'delete', 1)], [0, 2])
        with self.assertRaises(ValueError): sz.apply(zones, 'delete', 9)
        for bad in (dict(kind='lava', rect=[0, 0, 1, 1]), dict(kind='no_go', rect=[0, 0, 0, 5]),
                    dict(kind='wall', rect=[0, 0, 1, 1]), dict(kind='wall', points=[[0, 0]]),
                    dict(kind='no_go', rect=[0, 0, 10 ** 7, 1]), dict(kind='no_go', points=[[0, 0]] * 3),
                    dict(kind='no_go', rect=['a', 0, 1, 1])):
            with self.assertRaises(ValueError, msg=str(bad)): sz.apply(zones, 'add', **bad)
        self.assertEqual(sz.apply(zones, 'clear'), [])

    def test_clean_areas_matches_app_payload(self):
        app = {"cmds": [{"data": {"cleanId": [-2], "extraAreas": [
            {"active": "normal", "cacheType": "cacheTypeAdd", "cleanTimes": 0, "id": 3, "material": 0,
             "name": "rect3", "radius": 0, "relativeRoom": -1,
             "vertexs": [[-3482, -240], [-5482, -240], [-5482, 1759], [-3482, 1759]], "waterPump": 0}],
            "mapId": 9}, "infoType": "21023"},
            {"data": {"mode": "reAppointClean"}, "infoType": "21005"}], "mainCmds": ["21005"]}
        cmd = sz.clean_areas_command(9, [[-5482, -240, -3482, 1759]], first_id=3)
        self.assertEqual(cmd['mainCmds'], app['mainCmds'])
        self.assertEqual(cmd['cmds'][1], app['cmds'][1])
        ours, ref = cmd['cmds'][0]['data'], app['cmds'][0]['data']
        self.assertEqual({k: v for k, v in ours.items() if k != 'extraAreas'},
                         {k: v for k, v in ref.items() if k != 'extraAreas'})
        a, b = ours['extraAreas'][0], ref['extraAreas'][0]
        self.assertEqual({k: v for k, v in a.items() if k != 'vertexs'}, {k: v for k, v in b.items() if k != 'vertexs'})
        self.assertEqual(sorted(map(tuple, a['vertexs'])), sorted(map(tuple, b['vertexs'])))  # same box
        with self.assertRaises(ValueError): sz.clean_areas_command(9, [])
        with self.assertRaises(ValueError): sz.clean_areas_command(9, [[0, 0, 1, 1]] * 6)
        ok = {"cmds": [{"message": "ok", "infoType": 21023}, {"message": "ok", "infoType": 21005}]}
        self.assertTrue(sz.clean_ok(ok)); self.assertFalse(sz.clean_ok({"cmds": [{"message": "ok", "infoType": 21023}]}))

    def test_write_ok(self):
        reply = {"cmds": [{"message": "ok", "infoType": 21003, "data": {}},
                          {"message": "ok", "infoType": 21023, "data": {}}], "fastCmds": [21003, 21023]}
        self.assertTrue(sz.write_ok(reply))
        bad = copy.deepcopy(reply); bad['cmds'][0]['message'] = 'fail'
        self.assertFalse(sz.write_ok(bad))
        self.assertFalse(sz.write_ok({}))


if __name__ == '__main__':
    unittest.main()
