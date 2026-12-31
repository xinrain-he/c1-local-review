"""Extra Phase-0 regressions beyond the third-party hardening test.

These are deliberately small and framework-free; run with:
    python -m unittest discover -s tests -v
"""
import json
import os
import socket
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from unittest import mock

import server


class CacheKeyPhase0Tests(unittest.TestCase):
    def setUp(self):
        self._old_mtimes = dict(server._item_mtime_ns)
        self._old_cfg = dict(server.cfg.__dict__)
        server._item_mtime_ns.clear()
        server.cfg.quality = 90
        server.cfg.preview_source = "embedded"

    def tearDown(self):
        server._item_mtime_ns.clear()
        server._item_mtime_ns.update(self._old_mtimes)
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._old_cfg)

    def test_key_tracks_all_render_inputs(self):
        item = {"id": "phase0", "size": 100, "mtime": 1700000000.0}
        k0 = server._image_cache_key(item, "full", 0)
        self.assertEqual(len(k0), 8)
        server._item_mtime_ns["phase0"] = int(item["mtime"] * 1e9) + 1
        k1 = server._image_cache_key(item, "full", 0)
        self.assertNotEqual(k1, k0)
        item["size"] = 101
        k2 = server._image_cache_key(item, "full", 0)
        self.assertNotEqual(k2, k1)
        with mock.patch.object(server.cfg, "quality", 91):
            k3 = server._image_cache_key(item, "full", 0)
            self.assertNotEqual(k3, k2)
        with mock.patch.object(server.cfg, "preview_source", "raw"):
            self.assertNotEqual(server._image_cache_key(item, "full", 0), k2)
        with mock.patch.object(server.preview, "RENDER_REV", "phase0-test"):
            self.assertNotEqual(server._image_cache_key(item, "full", 0), k2)


class SubsecondScanPhase0Tests(unittest.TestCase):
    def setUp(self):
        self._items = dict(server.items)
        self._mtimes = dict(server._item_mtime_ns)
        self._latest = server.latest_id[0]
        self._cfg = dict(server.cfg.__dict__)
        server.items.clear()
        server._item_mtime_ns.clear()
        server.latest_id[0] = None

    def tearDown(self):
        server.items.clear()
        server.items.update(self._items)
        server._item_mtime_ns.clear()
        server._item_mtime_ns.update(self._mtimes)
        server.latest_id[0] = self._latest
        server.cfg.__dict__.clear()
        server.cfg.__dict__.update(self._cfg)

    def test_mtime_only_change_with_same_size_emits_updated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "one.jpg")
            with open(path, "wb") as f:
                f.write(b"1234")
            server.cfg.folder = folder
            server.cfg.depth = 1
            server.cfg.exts = {".jpg"}
            with mock.patch.object(server.preview, "raw_metadata", return_value={}):
                server.scan_once(first=True)
                iid = next(iter(server.items))
                ns0 = server._item_mtime_ns[iid]
                out = os.stat(path)
                os.utime(path, ns=(out.st_atime_ns, ns0 + 1_234_567))
                ns1 = os.stat(path).st_mtime_ns
                if ns1 == ns0:
                    self.skipTest("filesystem did not retain the subsecond mtime")
                events = []
                with mock.patch.object(server, "broadcast", side_effect=events.append):
                    server.scan_once()
                self.assertTrue(any(e.get("type") == "updated" and
                                    e.get("item", {}).get("id") == iid for e in events))
                self.assertEqual(server._item_mtime_ns[iid], ns1)


class PostLimitPhase0Tests(unittest.TestCase):
    def setUp(self):
        self._items = server.items
        server.items = {}
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)
        server.items = self._items

    def test_exactly_64k_json_is_read(self):
        base = json.dumps({"id": "phase0-missing", "rating": 3}).encode("utf-8")
        body = base + b" " * (server.MAX_POST_BYTES - len(base))
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("POST", "/api/meta", body=body,
                     headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        r.read()
        conn.close()
        self.assertEqual(r.status, 404)

    def test_over_64k_is_rejected_before_read(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        try:
            s.sendall((
                "POST /api/meta HTTP/1.1\r\n"
                "Host: localhost\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: %d\r\n"
                "Connection: close\r\n\r\n" % (server.MAX_POST_BYTES + 1)
            ).encode("ascii"))
            data = b""
            while True:
                part = s.recv(4096)
                if not part:
                    break
                data += part
        finally:
            s.close()
        self.assertIn(b" 413 ", data.split(b"\r\n", 1)[0])


if __name__ == "__main__":
    unittest.main()
