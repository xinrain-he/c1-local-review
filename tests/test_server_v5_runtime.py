"""V5 runtime regressions: state revision, resumable SSE, file settling, disk quota."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock

import server


class RevisionTests(unittest.TestCase):
    def setUp(self):
        self._rev = server.STATE_REV[0]
        server.event_log.clear()
        server.STATE_REV[0] = 0

    def tearDown(self):
        server.STATE_REV[0] = self._rev
        server.event_log.clear()

    def test_broadcast_assigns_monotonic_srev_and_logs(self):
        server.broadcast({"type": "updated", "item": {"id": "a"}})
        server.broadcast({"type": "removed", "id": "a"})
        self.assertEqual(server.STATE_REV[0], 2)
        revs = [r for r, _ in server.event_log]
        self.assertEqual(revs, [1, 2])
        self.assertEqual(server.event_log[-1][1]["srev"], 2)


class SseResumeTests(unittest.TestCase):
    def setUp(self):
        self._items = server.items
        self._cfg = dict(server.cfg.__dict__)
        server.items = {"i1": {"id": "i1", "name": "a.CR3", "rel": "a.CR3",
                               "size": 1, "mtime": 1.0, "rating": 0, "color": 0}}
        server.cfg.folder = tempfile.gettempdir()
        server.cfg.port = 0
        server.STATE_REV[0] = 0
        server.event_log.clear()
        server.clients.clear()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.items = self._items
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._cfg)
        server.STATE_REV[0] = 0
        server.event_log.clear()
        server.clients.clear()

    def read_stream(self, path, seconds=1.2):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            s.sendall(("GET %s HTTP/1.1\r\nHost: x\r\nAccept: text/event-stream\r\n"
                       "Connection: close\r\n\r\n" % path).encode("ascii"))
            s.settimeout(0.25)
            data = b""
            end = time.time() + seconds
            while time.time() < end:
                try:
                    chunk = s.recv(8192)
                except socket.timeout:
                    continue
                if not chunk:
                    break
                data += chunk
            return data
        finally:
            s.close()

    def test_snapshot_includes_state_revision(self):
        data = self.read_stream("/events", 0.8).decode("utf-8", "replace")
        self.assertIn('"srev": 0', data)

    def test_since_replays_missed_events_with_ids(self):
        server.broadcast({"type": "added", "item": {"id": "i2", "name": "b.CR3"}})
        server.broadcast({"type": "updated", "item": {"id": "i2", "name": "b.CR3",
                                                    "rating": 5}})
        data = self.read_stream("/events?since=0", 1.0).decode("utf-8", "replace")
        self.assertIn("id: 1", data)
        self.assertIn("id: 2", data)
        self.assertIn('"rating": 5', data)
        self.assertNotIn('"type": "snapshot"', data)

    def test_stale_since_asks_for_resync(self):
        for i in range(5):
            server.broadcast({"type": "updated", "item": {"id": "i%d" % i}})
        # Pretend the retained backlog starts later than the client knows.
        server.event_log.clear()
        server.event_log.append((9, {"type": "updated", "srev": 9, "item": {"id": "z"}}))
        data = self.read_stream("/events?since=1", 1.0).decode("utf-8", "replace")
        self.assertIn('"type": "resync"', data)


class SettleTests(unittest.TestCase):
    def setUp(self):
        self._items = dict(server.items)
        self._mtimes = dict(server._item_mtime_ns)
        self._pending = dict(server._pending_add)
        self._cfg = dict(server.cfg.__dict__)
        server.items.clear()
        server._item_mtime_ns.clear()
        server._pending_add.clear()

    def tearDown(self):
        server.items.clear()
        server.items.update(self._items)
        server._item_mtime_ns.clear()
        server._item_mtime_ns.update(self._mtimes)
        server._pending_add.clear()
        server._pending_add.update(self._pending)
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._cfg)

    def test_fresh_file_is_held_then_published(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new.CR3")
            with open(path, "wb") as f:
                f.write(b"raw")
            server.cfg.folder = folder
            server.cfg.depth = 1
            server.cfg.exts = {".cr3"}
            server.cfg.stable_secs = 0.6
            with mock.patch.object(server.preview, "raw_metadata", return_value={}):
                server.scan_once()
                self.assertEqual(len(server.items), 0)   # too fresh: held back
                self.assertEqual(len(server._pending_add), 1)
                old = time.time() - 5
                os.utime(path, (old, old))
                server.scan_once()
                self.assertEqual(len(server.items), 1)
                self.assertEqual(server._pending_add, {})


class DiskQuotaTests(unittest.TestCase):
    def setUp(self):
        self._cfg = dict(server.cfg.__dict__)
        self.tmp = tempfile.TemporaryDirectory()
        server.cfg.data = self.tmp.name
        server.cfg.folder = os.path.join(self.tmp.name, "photos")
        os.makedirs(server.cfg.folder)

    def tearDown(self):
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._cfg)
        self.tmp.cleanup()

    def test_gc_removes_oldest_until_under_quota(self):
        root = server.image_cache_dir()
        os.makedirs(root, exist_ok=True)
        now = time.time()
        for i in range(5):
            p = os.path.join(root, "%d.jpg" % i)
            with open(p, "wb") as f:
                f.write(b"x" * 1000)
            os.utime(p, (now - 100 + i, now - 100 + i))
        server._disk_gc_state["last"] = 0
        before = server.disk_cache_bytes()
        self.assertEqual(before, 5000)
        removed = server.gc_disk_cache(max_bytes=2500, force=True)
        self.assertGreaterEqual(removed, 3)
        self.assertLessEqual(server.disk_cache_bytes(), 2500)
        self.assertFalse(os.path.exists(os.path.join(root, "0.jpg")))
        self.assertTrue(os.path.exists(os.path.join(root, "4.jpg")))


class WritableDataDirTests(unittest.TestCase):
    def test_falls_back_when_home_profile_denies_writes(self):
        with tempfile.TemporaryDirectory() as base:
            requested = os.path.join(base, "home", ".c1-local-review")
            tmp = os.path.join(base, "tmp")
            fallback = os.path.join(tmp, "C1LocalReview", "data")
            with mock.patch.object(server, "writable_dir",
                                   side_effect=lambda p: os.path.abspath(p) == os.path.abspath(fallback)), \
                    mock.patch.object(server.tempfile, "gettempdir", return_value=tmp), \
                    mock.patch.dict(os.environ, {"LOCALAPPDATA": ""}):
                self.assertEqual(os.path.abspath(server.resolve_data_dir(requested)),
                                 os.path.abspath(fallback))


if __name__ == "__main__":
    unittest.main()
