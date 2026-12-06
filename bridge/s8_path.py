"""Live cleaning path (infoType 21011) tracking. No I/O: the caller supplies the request function.

21011 request: {"startPos": N, "userId": "0", "mask": 0}
21011 reply:   {"pathID", "startPos", "pointCounts", "totalPoints", "posArray": [[x_mm, y_mm], ...]}
Pages hold up to 1024 points. pathID changes with every cleaning run. Points are mm in the
same frame as rooms/zones.
"""
import threading
import time

PAGE = 1024


def downsample(points, n):
    """At most n points, evenly spaced by index, always keeping the first and last."""
    points = list(points)
    if n <= 0: return []
    if len(points) <= n: return points
    if n == 1: return [points[-1]]
    step = (len(points) - 1) / (n - 1)
    return [points[round(i * step)] for i in range(n)]


def _valid_points(arr):
    out = []
    for p in arr if isinstance(arr, list) else []:
        if isinstance(p, (list, tuple)) and len(p) >= 2 and all(isinstance(v, (int, float)) for v in p[:2]):
            out.append([int(p[0]), int(p[1])])
    return out


class PathTracker:
    """Holds the current run's path and fetches only new pages.

    The next request starts at the page boundary at or below the points already held, so a
    partially filled last page is re-read (it may have grown) and full pages are never re-read.
    A different pathID means a new run: the old one is returned as finished and the path resets.
    """

    def __init__(self, page=PAGE):
        self.page = page
        self.lock = threading.Lock()
        self._reset(None)

    def _reset(self, path_id, story_id=None):
        self.path_id = path_id; self.points = []; self.total = 0
        self.story_id = story_id; self.started_at = time.time() if path_id is not None else None
        self.updated_at = None

    def next_start(self):
        with self.lock:
            return (len(self.points) // self.page) * self.page

    def _snapshot(self):
        return {'path_id': self.path_id, 'story_id': self.story_id, 'started_at': self.started_at,
                'ended_at': time.time(), 'total': len(self.points), 'points': list(self.points)}

    def merge(self, reply, story_id=None):
        """Merge one 21011 reply. Returns the finished previous run (dict) if pathID changed."""
        if not isinstance(reply, dict) or reply.get('pathID') is None: raise ValueError('unexpected 21011 reply')
        pid = int(reply['pathID'])
        start = int(reply.get('startPos') or 0)
        total = int(reply.get('totalPoints') or 0)
        arr = _valid_points(reply.get('posArray'))
        finished = None
        with self.lock:
            if pid != self.path_id:
                if self.points: finished = self._snapshot()
                self._reset(pid, story_id)
            elif total < len(self.points):
                self.points = self.points[:total]  # robot trimmed its path: trust it
            if start <= len(self.points):  # else a gap (e.g. a reply to someone else's request): skip
                self.points[start:start + len(arr)] = arr
            self.total = max(total, len(self.points))
            if story_id and not self.story_id: self.story_id = story_id
            self.updated_at = time.time()
        return finished

    def poll(self, request, story_id=None, max_pages=8):
        """Fetch new pages until caught up. request(start_pos) -> 21011 reply data.
        Returns a list of finished runs (normally empty)."""
        finished = []
        for _ in range(max_pages):
            with self.lock: pid_before, n_before = self.path_id, len(self.points)
            f = self.merge(request(self.next_start()), story_id)
            if f: finished.append(f)
            with self.lock:
                if self.path_id != pid_before: continue
                if len(self.points) >= self.total or len(self.points) == n_before: break
        return finished

    def finish(self):
        """End the current run (robot stopped cleaning). Returns it, or None if empty."""
        with self.lock:
            run = self._snapshot() if self.points else None
            self._reset(None)
        return run

    def view(self, max_points=None):
        with self.lock:
            if self.path_id is None: return None
            pts = self.points if max_points is None else downsample(self.points, max_points)
            return {'path_id': self.path_id, 'story_id': self.story_id, 'started_at': self.started_at,
                    'updated_at': self.updated_at, 'total': self.total, 'held': len(self.points),
                    'points': list(pts)}
