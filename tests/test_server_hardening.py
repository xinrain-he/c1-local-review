import os
import tempfile
import unittest
from unittest import mock

import server


class PathBoundaryTests(unittest.TestCase):
    def test_accepts_file_inside_root(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "capture", "photo.raw")
            os.makedirs(os.path.dirname(path))
            with open(path, "wb") as f:
                f.write(b"x")
            self.assertTrue(server._is_path_within(path, root))

    def test_rejects_sibling_with_shared_prefix(self):
        with tempfile.TemporaryDirectory() as parent:
            root = os.path.join(parent, "photos")
            sibling = os.path.join(parent, "photos-evil")
            os.makedirs(root)
            os.makedirs(sibling)
            path = os.path.join(sibling, "secret.raw")
            with open(path, "wb") as f:
                f.write(b"secret")
            self.assertFalse(server._is_path_within(path, root))

    def test_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as parent:
            root = os.path.join(parent, "root")
            outside = os.path.join(parent, "outside")
            os.makedirs(root)
            os.makedirs(outside)
            target = os.path.join(outside, "secret")
            with open(target, "wb") as f:
                f.write(b"secret")
            link = os.path.join(root, "escape")
            try:
                os.symlink(target, link)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks unavailable")
            self.assertFalse(server._is_path_within(link, root))


class MemoryCacheTests(unittest.TestCase):
    def setUp(self):
        server.clear_memory_cache()

    def tearDown(self):
        server.clear_memory_cache()

    def test_byte_budget_evicts_least_recently_used(self):
        with mock.patch.object(server, "MEM_IMAGE_BYTES_MAX", 5):
            a = ("a", 1, 1, "thumb", 0, 1, 90, "embedded")
            b = ("b", 1, 1, "thumb", 0, 1, 90, "embedded")
            server._remember_image(a, b"1234")
            server._remember_image(b, b"5678")
            self.assertNotIn(a, server.image_cache)
            self.assertEqual(server.image_cache[b], b"5678")
            self.assertEqual(server._image_cache_bytes[0], 4)

    def test_replacing_entry_updates_byte_accounting(self):
        key = ("a", 1, 1, "thumb", 0, 1, 90, "embedded")
        server._remember_image(key, b"123")
        server._remember_image(key, b"12345")
        self.assertEqual(server._image_cache_bytes[0], 5)
        self.assertEqual(server.image_cache[key], b"12345")

    def test_clear_resets_byte_accounting(self):
        key = ("a", 1, 1, "thumb", 0, 1, 90, "embedded")
        server._remember_image(key, b"123")
        server.clear_memory_cache()
        self.assertEqual(server._image_cache_bytes[0], 0)
        self.assertFalse(server.image_cache)


if __name__ == "__main__":
    unittest.main()
