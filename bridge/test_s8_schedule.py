"""Schedule model tests, using the exact entry shapes captured from the S8 / 360 app."""
import copy
import json
import time
import unittest

import s8_schedule as ss

REPEAT = {"startTime": 32400, "endTime": 82800, "active": True, "unlock": True, "workNoisy": "auto",
          "priority": 0, "period": [0, 1, 2, 3, 4, 5, 6], "mapId": 0, "cleanAreas": [], "smartAreaIds": [],
          "cleanMode": 0, "cleanTimes": 1, "cleanWater": 2, "isAttrOn": 0, "activeIdAttr": None,
          "orderClean": False, "closeSrc": "null"}
DISABLED = dict(REPEAT, startTime=63900, unlock=False)
DND = dict(REPEAT, startTime=72000, endTime=28800, active=False, period=[], cleanWater=0)
CURRENT = {"timeZone": -7.0, "value": [REPEAT, DISABLED, DND]}


class ScheduleTests(unittest.TestCase):
    def cur(self): return copy.deepcopy(CURRENT)

    def test_describe_matches_app(self):
        v = [ss.describe(i, e) for i, e in enumerate(CURRENT['value'])]
        self.assertEqual((v[0]['type'], v[0]['time'], v[0]['enabled'], len(v[0]['days'])), ('repeat', '09:00', True, 7))
        self.assertEqual((v[1]['time'], v[1]['enabled']), ('17:45', False))  # user: 17:45 is a disabled schedule
        self.assertEqual((v[2]['type'], v[2]['start'], v[2]['end']), ('do_not_disturb', '20:00', '08:00'))

    def test_toggle_is_only_unlock(self):
        # App toggle-off changed only `unlock` (captured).
        new = ss.apply(self.cur(), 'update', 0, {'enabled': False})
        diff = {k for k in REPEAT if new[0][k] != REPEAT[k]}
        self.assertEqual(diff, {'unlock'})
        self.assertEqual(new[1:], CURRENT['value'][1:])

    def test_add_one_off_inserted_before_dnd(self):
        at = int(time.time()) + 3600
        new = ss.apply(self.cur(), 'add', body={'at': at})
        self.assertEqual(len(new), 4)
        self.assertTrue(ss.is_dnd(new[-1]))
        self.assertEqual((new[2]['startTime'], new[2]['endTime'], new[2]['period'], new[2]['unlock']), (at, 0, [], True))
        # Same keys as app-created entries
        self.assertTrue(set(REPEAT) <= set(new[2]))

    def test_add_repeating_and_edit(self):
        new = ss.apply(self.cur(), 'add', body={'time': '03:00', 'days': ['mon', 'wed'], 'rooms': [4, 2],
                                                 'suction': 'max', 'passes': 2})
        e = new[2]
        self.assertEqual((e['startTime'], e['period'], e['smartAreaIds'], e['workNoisy'], e['cleanTimes']),
                         (10800, [1, 3], [2, 4], 'max', 2))
        cur = {"timeZone": -7.0, "value": new}
        edited = ss.apply(cur, 'update', 2, {'time': '03:05'})  # app edit changed startTime by 300 s
        self.assertEqual(edited[2]['startTime'] - e['startTime'], 300)
        self.assertEqual({k for k in e if edited[2][k] != e[k]}, {'startTime'})

    def test_delete_and_dnd_protection(self):
        new = ss.apply(self.cur(), 'delete', 1)
        self.assertEqual([x['startTime'] for x in new], [32400, 72000])
        with self.assertRaisesRegex(ValueError, 'do-not-disturb'): ss.apply(self.cur(), 'delete', 2)
        with self.assertRaisesRegex(ValueError, 'do-not-disturb'): ss.apply(self.cur(), 'update', 2, {'enabled': False})
        with self.assertRaisesRegex(ValueError, 'no such'): ss.apply(self.cur(), 'delete', 7)

    def test_set_dnd(self):
        new = ss.apply(self.cur(), 'set_dnd', body={'start': '21:30', 'end': '07:00', 'enabled': False})
        self.assertEqual((new[2]['startTime'], new[2]['endTime'], new[2]['unlock'], new[2]['active']),
                         (77400, 25200, False, False))

    def test_validation(self):
        bad = [{'time': '25:00', 'days': ['mon']}, {'time': '03:00', 'days': []}, {'time': '03:00', 'days': ['funday']},
               {'at': int(time.time()) - 10}, {'time': '03:00', 'days': ['mon'], 'passes': 3},
               {'time': '03:00', 'days': ['mon'], 'suction': 'turbo'}, {'time': '03:00', 'days': ['mon'], 'rooms': ['x']},
               {}]
        for b in bad:
            with self.assertRaises(ValueError, msg=json.dumps(b)): ss.apply(self.cur(), 'add', body=b)

    def test_write_payload_shape(self):
        p = ss.write_payload(CURRENT, CURRENT['value'])
        self.assertEqual(set(p), {'timeZone', 'value', 'appendMode'})  # captured app payload keys
        self.assertIs(p['appendMode'], False)


def rep(t, days=(0, 1, 2, 3, 4, 5, 6), on=True):
    return dict(REPEAT, startTime=t, period=list(days), unlock=on)


class ScheduleIdentityTests(unittest.TestCase):
    """assign_ids keeps every robot entry on the same id across edits."""

    def ids(self, value, prev=None):
        return ss.assign_ids(prev, value)

    def test_first_seen_ids_are_unique_and_deterministic(self):
        value = [rep(32400), rep(32400), rep(63900, on=False), DND]  # two identical entries
        ids, recs = self.ids(value)
        self.assertEqual(ids[-1], 'dnd')
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(self.ids(value)[0], ids)  # same content -> same ids, even with no memory
        self.assertEqual([r['id'] for r in recs], ids[:3])

    def test_delete_earlier_keeps_later_ids(self):
        a, b, c = rep(32400), rep(63900), rep(3600, days=[1])
        ids, recs = self.ids([a, b, c, DND])
        new_ids, _ = self.ids([b, c, DND], recs)  # deleted the first
        self.assertEqual(new_ids, [ids[1], ids[2], 'dnd'])
        new_ids, _ = self.ids([a, c, DND], recs)  # deleted the middle
        self.assertEqual(new_ids, [ids[0], ids[2], 'dnd'])

    def test_delete_first_with_same_days_does_not_steal(self):
        # The remaining entry shares days with the deleted one and now sits at its position.
        a, b = rep(32400), rep(63900)
        ids, recs = self.ids([a, b])
        self.assertEqual(self.ids([b], recs)[0], [ids[1]])

    def test_toggle_and_option_edits_keep_id(self):
        a, b = rep(32400), rep(63900)
        ids, recs = self.ids([a, b, DND])
        toggled = dict(a, unlock=False, cleanTimes=2, workNoisy='max', smartAreaIds=[3])
        self.assertEqual(self.ids([toggled, b, DND], recs)[0], ids)

    def test_time_edit_in_place_keeps_id(self):
        a, b = rep(32400), rep(63900)
        ids, recs = self.ids([a, b])
        new_ids, recs2 = self.ids([rep(32700), b], recs)
        self.assertEqual(new_ids, ids)
        # and the id survives a second edit (records follow the new content)
        self.assertEqual(self.ids([rep(33000), b], recs2)[0], ids)

    def test_days_edit_in_place_keeps_id(self):
        a, b = rep(32400), rep(63900)
        ids, recs = self.ids([a, b])
        self.assertEqual(self.ids([rep(32400, days=[1, 3]), b], recs)[0], ids)

    def test_add_gets_new_id_others_keep(self):
        a, b = rep(32400), rep(63900)
        ids, recs = self.ids([a, b, DND])
        at = int(time.time()) + 3600
        once = dict(REPEAT, startTime=at, endTime=0, period=[])
        new_ids, _ = self.ids([a, b, once, DND], recs)
        self.assertEqual(new_ids[:2], ids[:2])
        self.assertNotIn(new_ids[2], ids)
        self.assertEqual(new_ids[3], 'dnd')

    def test_type_change_is_a_new_schedule(self):
        a = rep(32400)
        ids, recs = self.ids([a])
        once = dict(REPEAT, startTime=int(time.time()) + 3600, endTime=0, period=[])
        self.assertNotEqual(self.ids([once], recs)[0], ids)

    def test_garbage_previous_is_ignored(self):
        ids, _ = self.ids([rep(32400)], [None, {'nope': 1}, 'x'])
        self.assertEqual(len(ids), 1)


if __name__ == '__main__':
    unittest.main()
