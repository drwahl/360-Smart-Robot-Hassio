"""Map lifecycle: per-run revisions, pinned home maps, hiding throwaway maps (no robot)."""
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path

import s8_local
from s8_local import Store, revision_key, revisions_to_keep
from test_s8_local import sample_map

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'custom_components' / 's8_local'))
import story_list  # noqa: E402  (HA-free helpers used by select.py / services)

HOME, UP = 'SN1-1600000100', 'SN1-1600000200'
DAY = 86400


def story_map(cid, **kw):
    m = copy.deepcopy(sample_map()); m['mapId'] = 9; m['cleanId'] = cid; m.update(kw); return m


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.s = Store(Path(self.d.name) / 'state.db')

    def tearDown(self): self.d.cleanup()

    def test_revision_key_ignores_per_push_noise(self):
        m = story_map(HOME)
        m['area'] = [{'id': 1, 'active': 'forbid', 'forbidType': 'all', 'name': 'rect1', 'tag': 't',
                      'vertexs': [[0, 0], [5, 0], [5, 5], [0, 5]]},
                     {'id': 2, 'active': 'line', 'name': 'rect2', 'vertexs': [[1, 1], [9, 9], [0, 0], [0, 0]]}]
        noisy = copy.deepcopy(m)
        noisy.update(path=[[1, 2]], timestamp=123, cleanTime=99)  # per-run fields
        noisy['area'] = list(reversed(noisy['area']))              # order varies
        noisy['area'][0]['cleanTimes'] = 3; noisy['area'][1]['mapId'] = 9
        noisy['area'][0]['vertexs'] = [[1, 1], [9, 9]]           # [0,0] padding dropped
        noisy['smartArea']['value'][0]['cleanTimes'] = 2           # per-room counters/settings
        noisy['smartArea']['value'][0]['suction'] = 'max'
        self.assertEqual(revision_key(m), revision_key(noisy))
        for change in ({'map': story_map(HOME, x_min=1.0)['map'], 'x_min': 1.0},):
            self.assertNotEqual(revision_key(m), revision_key(dict(m, **change)))
        moved = copy.deepcopy(m); moved['area'][0]['vertexs'][1] = [6, 0]
        self.assertNotEqual(revision_key(m), revision_key(moved))
        renamed = copy.deepcopy(m); renamed['smartArea']['value'][0]['name'] = 'eA=='
        self.assertNotEqual(revision_key(m), revision_key(renamed))
        # same geometry on two different maps are two stories' revisions, not one
        self.assertNotEqual(revision_key(m), revision_key(dict(m, cleanId=UP)))

    def test_same_map_after_every_run_is_one_revision(self):
        m = story_map(HOME)
        for i in range(5):
            self.s.put_map(dict(copy.deepcopy(m), path=[[i, i]], timestamp=i), now=1_000_000 + i)
        self.assertEqual(len(self.s.story_revisions(HOME)), 1)
        changed = copy.deepcopy(m); changed['smartArea']['value'][0]['vertexs'][0] = [40, 50]
        self.s.put_map(changed, now=1_000_100)
        revs = self.s.story_revisions(HOME)
        self.assertEqual(len(revs), 2)
        self.assertEqual(revs[0]['rooms'], 1)
        rev = self.s.get_revision(revs[0]['revision_id']); assert rev is not None
        self.assertEqual(rev['smartArea']['value'][0]['vertexs'][0], [40, 50])
        self.assertEqual(self.s.story_revisions(UP), [])

    def test_retention_policy(self):
        now = 100 * DAY
        rows = [(1000 - i, now - i * 3600 * 6) for i in range(300)]  # 4 per day for 75 days, newest first
        keep = revisions_to_keep(rows, now)
        self.assertTrue({r for r, _ in rows[:20]} <= keep)           # last 20
        self.assertIn(rows[-1][0], keep)                              # very first revision
        old = [r for r, at in rows[20:-1] if at < now - 30 * DAY]
        self.assertFalse(set(old) & keep)                             # >30 days: dropped
        recent_days = {time.strftime('%Y-%m-%d', time.localtime(at)) for _, at in rows if at >= now - 30 * DAY}
        self.assertLessEqual(len(keep), 20 + len(recent_days) + 1)
        kept_days = {time.strftime('%Y-%m-%d', time.localtime(at)) for r, at in rows if r in keep and at >= now - 30 * DAY}
        self.assertEqual(kept_days, recent_days)                      # one per day for 30 days

    def test_put_map_prunes_per_story(self):
        base = 200 * DAY
        for i in range(60):  # 60 distinct revisions, 1 hour apart (all on ~3 days)
            m = story_map(HOME); m['smartArea']['value'][0]['vertexs'][0] = [i, 50]
            self.s.put_map(m, now=base + i * 3600)
        self.s.put_map(story_map(UP), now=base)
        revs = self.s.story_revisions(HOME)
        self.assertLessEqual(len(revs), 20 + 4 + 1)
        self.assertGreaterEqual(len(revs), 21)
        self.assertEqual(len(self.s.story_revisions(UP)), 1)          # other story untouched

    def test_legacy_revisions_attributed_on_upgrade(self):
        self.s.put_map(story_map(HOME), now=1000)
        self.s.db.execute('UPDATE map_revisions SET clean_id=NULL'); self.s.db.commit()
        self.assertEqual(self.s.story_revisions(HOME), [])
        s2 = Store(Path(self.d.name) / 'state.db')                    # restart = migration
        self.assertEqual(len(s2.story_revisions(HOME)), 1)


class StoryLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory(); self.s = Store(Path(self.d.name) / 'state.db')
        self.now = int(time.time())

    def tearDown(self): self.d.cleanup()

    def put(self, cid, seen_after):
        """A story created at its cleanId time and last pushed seen_after seconds later."""
        self.s.put_map(story_map(cid), now=s8_local.created_from_clean_id(cid) + seen_after)

    def by_id(self, **kw): return {x['story_id']: x for x in self.s.stories(**kw)}

    def test_throwaway_maps_hidden_by_default(self):
        t = self.now - 2 * DAY
        junk = [f'SN1-{t + o}' for o in (0, 7140, 8220)]    # three maps built in one afternoon
        for cid in junk: self.put(cid, 300)
        old_unsaved = f'SN1-{t - 400 * DAY}'; self.put(old_unsaved, 200 * DAY)
        self.put(HOME, 3 * DAY); self.put(UP, 3 * DAY)
        named = f'SN1-{t + 9000}'; self.put(named, 60); self.s.rename_story(named, 'Garage')
        current = f'SN1-{t + 9900}'; self.put(current, 60)
        self.s.update_status({'mode': 'fullcharge', 'cleanId': current})
        files = {HOME: 'a' * 32, UP: 'b' * 32}
        st = self.by_id(extra_files=files)
        for cid in junk:
            self.assertEqual((st[cid]['visible'], st[cid]['hidden_reason']), (False, 'abandoned'), cid)
        self.assertEqual(st[old_unsaved]['hidden_reason'], 'unrestorable')
        for cid in (HOME, UP, named, current):
            self.assertTrue(st[cid]['visible'], cid)
        self.assertTrue(st[HOME]['restorable'] and st[named]['user_named'])
        # A captured file makes a map restorable -> visible (file only, never pushed)
        only_file = f'SN1-{t - 10 * DAY}'
        st = self.by_id(extra_files=dict(files, **{only_file: 'c' * 32}))
        self.assertTrue(st[only_file]['visible'] and st[only_file]['last_seen'] is None)

    def test_pin_hide_unhide_forget(self):
        self.put(HOME, 3 * DAY); self.put(UP, 3 * DAY)
        junk = f'SN1-{self.now - DAY}'; self.put(junk, 100)
        files = {HOME: 'a' * 32}
        self.s.pin_story(HOME, extra_files=files)
        st = self.by_id(extra_files=files)
        self.assertTrue(st[HOME]['pinned'] and st[HOME]['visible'])
        with self.assertRaisesRegex(ValueError, 'pinned'): self.s.hide_story(HOME)
        with self.assertRaisesRegex(ValueError, 'unknown story'): self.s.pin_story('SN1-5')
        with self.assertRaisesRegex(ValueError, 'invalid'): self.s.hide_story('../x-1')
        # user hide / unhide overrides the automatic classification both ways
        self.s.hide_story(UP)
        self.assertEqual(self.by_id()[UP]['hidden_reason'], 'user')
        self.s.unhide_story(UP); self.s.unhide_story(junk)
        st = self.by_id()
        self.assertTrue(st[UP]['visible'] and st[junk]['visible'])
        # the map in use is always shown, even if hidden
        self.s.hide_story(UP); self.s.update_status({'mode': 'fullcharge', 'cleanId': UP})
        self.assertTrue(self.by_id()[UP]['visible'])
        self.s.update_status({'mode': 'fullcharge', 'cleanId': HOME})
        # unpin -> hideable; pin -> un-hides
        self.s.unpin_story(HOME); self.s.hide_story(HOME)
        self.assertTrue(self.by_id(extra_files=files)[HOME]['visible'])  # hidden but in use -> shown
        self.s.update_status({'mode': 'fullcharge', 'cleanId': UP})
        self.assertEqual(self.by_id(extra_files=files)[HOME]['hidden_reason'], 'user')
        self.s.update_status({'mode': 'fullcharge', 'cleanId': HOME})
        self.s.pin_story(UP)
        self.assertTrue(self.by_id()[UP]['visible'])
        # forget: bridge copies go, captured files stay (story still listed as restorable)
        self.s.put_story_file(junk, b'\x1f\x8b' + b'x' * 10)
        self.s.set_zone_label(junk, [[0, 0], [10, 10]], 'x')
        with self.assertRaisesRegex(ValueError, 'pinned'): self.s.forget_story(UP)
        self.s.update_status({'mode': 'fullcharge', 'cleanId': junk})
        with self.assertRaisesRegex(ValueError, 'in use'): self.s.forget_story(junk)
        self.s.update_status({'mode': 'fullcharge', 'cleanId': HOME})
        self.s.forget_story(junk)
        self.assertIsNone(self.s.get_story(junk))
        self.assertEqual(self.s.story_revisions(junk), [])
        self.assertEqual(self.s.zone_labels(junk), {})
        self.assertIsNotNone(self.s.get_story_file(junk))            # never deleted
        st = self.by_id()
        self.assertEqual((st[junk]['visible'], st[junk]['hidden_reason'], st[junk]['restorable']),
                         (False, 'forgotten', True))
        self.s.unhide_story(junk)
        self.assertTrue(self.by_id()[junk]['visible'])

    def test_pinned_restore_target(self):
        self.put(HOME, DAY); self.put(UP, DAY)
        self.assertIsNone(self.s.pinned_restore_target({HOME, UP}))
        self.s.pin_story(HOME); self.s.pin_story(UP)
        self.assertIsNone(self.s.pinned_restore_target(set()))       # needs a captured file
        self.assertEqual(self.s.pinned_restore_target({HOME}), HOME)
        self.s.note_map_left(UP, now=100); self.s.note_map_left(HOME, now=50)
        self.assertEqual(self.s.pinned_restore_target({HOME, UP}), UP)        # most recently used floor
        self.assertEqual(self.s.pinned_restore_target({HOME, UP}, from_id=HOME), HOME)  # the one just lost
        # check_map_change records which map the robot left
        self.s.check_map_change({'cleanId': HOME})
        self.s.check_map_change({'cleanId': f'SN1-{self.now - 30}'})
        self.assertEqual(self.s.pinned_restore_target({HOME, UP}), HOME)


class SelectHelperTests(unittest.TestCase):
    def test_select_shows_pinned_first_and_filters(self):
        stories = [
            {'story_id': 'SN1-1', 'name': 'Map A', 'created_at': 1, 'restorable': True, 'active': False, 'visible': True},
            {'story_id': 'SN1-2', 'name': 'Home', 'created_at': 2, 'restorable': True, 'active': False,
             'visible': True, 'pinned': True},
            {'story_id': 'SN1-3', 'name': 'Junk', 'created_at': 3, 'restorable': False, 'active': False, 'visible': False},
            {'story_id': 'SN1-4', 'name': 'Named', 'created_at': 4, 'restorable': False, 'active': False, 'visible': True},
            {'story_id': 'SN1-5', 'name': 'Map A', 'created_at': 5, 'restorable': False, 'active': True, 'visible': True},
        ]
        sel = story_list.selectable(stories)
        self.assertEqual([s['story_id'] for s in sel], ['SN1-2', 'SN1-1', 'SN1-5'])
        labels = [story_list.label(s, sel) for s in sel]
        self.assertEqual(labels, ['📌 Home', 'Map A (SN1-1)', 'Map A (SN1-5)'])
        self.assertEqual(len(set(labels)), len(labels))
        # services: match by id, name, or the select label; empty = in use
        self.assertEqual([s['story_id'] for s in story_list.find_map(stories, '📌 Home')], ['SN1-2'])
        self.assertEqual([s['story_id'] for s in story_list.find_map(stories, 'SN1-3')], ['SN1-3'])
        self.assertEqual(len(story_list.find_map(stories, 'Map A')), 2)   # ambiguous -> caller errors
        self.assertEqual([s['story_id'] for s in story_list.find_map(stories, None)], ['SN1-5'])
        # old bridge without classification fields: behaves like before
        legacy = [{'story_id': 'SN1-1', 'name': 'X', 'restorable': True, 'active': False}]
        self.assertEqual(story_list.selectable(legacy), legacy)


if __name__ == '__main__':
    unittest.main()
