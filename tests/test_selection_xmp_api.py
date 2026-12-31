"""V4 selection API regressions: local save, validation and opt-in XMP queue."""
import json
import os
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from unittest import mock

import server


class SelectionApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "photos")
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(self.folder)
        self.photo = os.path.join(self.folder, "photo.CR3")
        with open(self.photo, "wb") as f:
            f.write(b"raw")
        self._items = server.items
        self._cfg = dict(server.cfg.__dict__)
        server.items = {"i1": {"id": "i1", "name": "photo.CR3", "rel": "photo.CR3",
                               "size": 3, "mtime": 1.0, "rating": 0, "color": 0,
                               "rotate": 0, "xmp_status": "local"}}
        server.cfg.folder = self.folder
        server.cfg.data = self.data
        server.cfg.quality = 90
        server.cfg.preview_source = "embedded"
        server.cfg.write_xmp = False
        server._rating_write_pending.clear()
        server._rating_write_event.clear()
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        server._rating_write_pending.clear()
        server._rating_write_event.clear()
        server.items = self._items
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._cfg)
        self.tmp.cleanup()

    def post(self, payload):
        body = json.dumps(payload).encode("utf-8")
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/meta", body=body,
                     headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        raw = r.read()
        conn.close()
        return r.status, json.loads(raw.decode("utf-8"))

    def test_rating_color_saved_locally_without_xmp_by_default(self):
        status, body = self.post({"id": "i1", "rating": 4, "color": 2})
        self.assertEqual(status, 200)
        self.assertEqual(body["item"]["rating"], 4)
        self.assertEqual(body["item"]["color"], 2)
        self.assertEqual(body["item"]["xmp_status"], "local")
        with open(server.ratings_path(), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertEqual((saved["i1"]["rating"], saved["i1"]["color"]), (4, 2))
        self.assertFalse(os.path.exists(os.path.join(self.folder, "photo.xmp")))

    def test_only_rating_and_color_are_accepted(self):
        for payload in ({"id": "i1"}, {"id": "i1", "rotate": 90},
                        {"id": "i1", "rating": 6}, {"id": "i1", "color": -1},
                        {"id": "i1", "rating": "bad"}):
            status, body = self.post(payload)
            self.assertEqual(status, 400, (payload, body))

    def test_write_xmp_enqueues_only_when_enabled(self):
        server.cfg.write_xmp = True
        with mock.patch.object(server, "enqueue_xmp_write") as enqueue:
            status, body = self.post({"id": "i1", "rating": 5, "color": 3})
        self.assertEqual(status, 200)
        self.assertEqual(body["item"]["xmp_status"], "pending")
        enqueue.assert_called_once_with("i1", self.photo, 5, 3)


class XmpWorkerRaceTests(unittest.TestCase):
    def test_stale_write_does_not_report_written_after_newer_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "photo.CR3")
            with open(path, "wb") as f:
                f.write(b"raw")
            old_items = server.items
            old_cfg = dict(server.cfg.__dict__)
            server.items = {"i1": {"id": "i1", "rel": "photo.CR3", "name": "photo.CR3",
                                   "rating": 4, "color": 3, "xmp_status": "pending"}}
            server.cfg.folder = folder
            server.cfg.write_xmp = True
            server._rating_write_pending.clear()
            server._rating_write_event.clear()
            started = threading.Event()
            release = threading.Event()
            calls = []

            def slow_write(_path, rating, color):
                calls.append((rating, color))
                if rating == 4:
                    started.set()
                    release.wait(5)
                return True

            try:
                with mock.patch.object(server, "write_sidecar", side_effect=slow_write):
                    threading.Thread(target=server.xmp_writer_loop, daemon=True).start()
                    server.enqueue_xmp_write("i1", path, 4, 3)
                    self.assertTrue(started.wait(5))
                    with server.state_lock:
                        server.items["i1"].update(rating=5, color=5, xmp_status="pending")
                    server.enqueue_xmp_write("i1", path, 5, 5)
                    release.set()
                    deadline = time.time() + 5
                    while time.time() < deadline and server.items["i1"].get("xmp_status") != "written":
                        time.sleep(0.02)
                self.assertEqual(calls[-1], (5, 5))
                self.assertEqual(server.items["i1"]["xmp_status"], "written")
            finally:
                release.set()
                server._rating_write_pending.clear()
                server._rating_write_event.clear()
                server.items = old_items
                server.cfg.__dict__.clear()
                server.cfg.__dict__.update(old_cfg)


if __name__ == "__main__":
    unittest.main()
