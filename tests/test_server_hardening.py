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


class XmpSelectionTests(unittest.TestCase):
    def test_write_sidecar_sets_rating_and_color_label(self):
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as root:
            photo = os.path.join(root, "IMG_0001.CR3")
            with open(photo, "wb") as f:
                f.write(b"raw")
            self.assertTrue(server.write_sidecar(photo, 5, 3))
            sidecar = os.path.join(root, "IMG_0001.xmp")
            tree = ET.parse(sidecar)
            ns = {"xmp": server.XMP_NS["xmp"]}
            desc = tree.find(".//rdf:Description", server.XMP_NS)
            self.assertEqual(desc.get("{%s}Rating" % server.XMP_NS["xmp"]), "5")
            self.assertEqual(desc.get("{%s}Label" % server.XMP_NS["xmp"]), "Green")

    def test_write_sidecar_preserves_existing_xmp_properties(self):
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as root:
            photo = os.path.join(root, "IMG_0002.CR3")
            sidecar = os.path.join(root, "IMG_0002.xmp")
            with open(photo, "wb") as f: f.write(b"raw")
            with open(sidecar, "w", encoding="utf-8") as f:
                f.write("""<x:xmpmeta xmlns:x="adobe:ns:meta/" xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns:xmp="http://ns.adobe.com/xap/1.0/"><rdf:RDF><rdf:Description rdf:about="" xmp:CreatorTool="ExistingTool"/></rdf:RDF></x:xmpmeta>""")
            self.assertTrue(server.write_sidecar(photo, 4, 0))
            desc = ET.parse(sidecar).find(".//rdf:Description", server.XMP_NS)
            self.assertEqual(desc.get("{%s}CreatorTool" % server.XMP_NS["xmp"]), "ExistingTool")
            self.assertEqual(desc.get("{%s}Rating" % server.XMP_NS["xmp"]), "4")


if __name__ == "__main__":
    unittest.main()
