"""Cleaning-path tracker: paging, reset on new run, downsampling (synthetic data, no robot)."""
import unittest

from s8_path import PathTracker, downsample


def robot(path_id, points, page=1024):
    """Fake 21011 responder over a path that can grow between calls. Records startPos asked."""
    asked = []

    def request(start):
        asked.append(start)
        chunk = points[start:start + page]
        return {'userId': '0', 'mask': 0, 'pathID': path_id[0], 'startPos': start,
                'pointCounts': len(chunk), 'totalPoints': len(points), 'posArray': [list(p) for p in chunk]}
    return request, asked


def pts(n, off=0):
    return [[off + i, -i] for i in range(n)]


class PathTests(unittest.TestCase):
    def test_pages_incrementally(self):
        path = pts(2500); pid = [66001]
        req, asked = robot(pid, path)
        t = PathTracker()
        t.poll(req)
        self.assertEqual(asked, [0, 1024, 2048])
        self.assertEqual(t.points, path)
        # Path grows: only the partial last page (from 2048) is re-read, never earlier pages.
        path += pts(700, 10000); asked.clear()
        t.poll(req)
        self.assertEqual(asked, [2048, 3072])
        self.assertEqual(t.points, path)
        self.assertEqual(t.next_start(), 3072)
        # Nothing new: one request, no change.
        asked.clear(); t.poll(req)
        self.assertEqual(asked, [3072]); self.assertEqual(len(t.points), 3200)

    def test_exact_page_boundary(self):
        path = pts(1024); pid = [5]
        req, asked = robot(pid, path)
        t = PathTracker(); t.poll(req)
        self.assertEqual(t.next_start(), 1024)
        asked.clear(); t.poll(req)
        self.assertEqual(asked, [1024]); self.assertEqual(len(t.points), 1024)

    def test_new_path_id_resets_and_returns_finished_run(self):
        path = pts(1500); pid = [7]
        req, _ = robot(pid, path)
        t = PathTracker(); t.poll(req, story_id='S-1')
        # New run: robot starts a fresh path. Our next request (startPos 1024) gets a new pathID.
        pid[0] = 8; path[:] = pts(300, 50000)
        finished = t.poll(req, story_id='S-1')
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]['path_id'], 7); self.assertEqual(len(finished[0]['points']), 1500)
        self.assertEqual(t.path_id, 8)
        self.assertEqual(t.points, pts(300, 50000))  # refetched from 0 after the reset

    def test_gap_and_shrink(self):
        t = PathTracker()
        t.merge({'pathID': 1, 'startPos': 0, 'totalPoints': 10, 'posArray': pts(10)})
        # A page beyond what we hold (e.g. answering someone else's request) is ignored.
        t.merge({'pathID': 1, 'startPos': 2048, 'totalPoints': 3000, 'posArray': pts(5)})
        self.assertEqual(len(t.points), 10)
        t.merge({'pathID': 1, 'startPos': 0, 'totalPoints': 4, 'posArray': pts(4)})
        self.assertEqual(len(t.points), 4)
        # Junk entries dropped.
        t.merge({'pathID': 1, 'startPos': 4, 'totalPoints': 6, 'posArray': [[1, 2], 'x', [3]]})
        self.assertEqual(t.points[-1], [1, 2]); self.assertEqual(len(t.points), 5)
        with self.assertRaises(ValueError): t.merge({'nope': 1})

    def test_finish_and_view(self):
        t = PathTracker()
        self.assertIsNone(t.view()); self.assertIsNone(t.finish())
        t.merge({'pathID': 3, 'startPos': 0, 'totalPoints': 100, 'posArray': pts(100)})
        v = t.view(10)
        self.assertEqual(len(v['points']), 10); self.assertEqual(v['held'], 100)
        run = t.finish()
        self.assertEqual(run['path_id'], 3); self.assertIsNone(t.path_id)

    def test_downsample(self):
        p = pts(12000)
        d = downsample(p, 5000)
        self.assertEqual(len(d), 5000)
        self.assertEqual(d[0], p[0]); self.assertEqual(d[-1], p[-1])
        self.assertEqual(downsample(p[:10], 5000), p[:10])
        self.assertEqual(downsample(p, 1), [p[-1]]); self.assertEqual(downsample(p, 0), [])
        idx = [q[0] for q in d]
        self.assertEqual(idx, sorted(set(idx)))  # order kept, no duplicates


if __name__ == '__main__':
    unittest.main()
