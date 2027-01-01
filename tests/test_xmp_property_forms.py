"""XMP property-form compatibility: Capture One element style vs attribute style."""
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET

import server

ELEMENT_XMP = """<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 5.5.0">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/">
   <xmp:Rating>5</xmp:Rating>
   <xmp:Label>Green</xmp:Label>
   <dc:description><rdf:Alt><rdf:li xml:lang="x-default">keep me</rdf:li></rdf:Alt></dc:description>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>"""


class XmpPropertyFormTests(unittest.TestCase):
    def run_write(self, text, rating, color):
        with tempfile.TemporaryDirectory() as d:
            photo = os.path.join(d, "a.ARW")
            sidecar = os.path.join(d, "a.xmp")
            open(photo, "wb").write(b"raw")
            open(sidecar, "w", encoding="utf-8").write(text)
            self.assertTrue(server.write_sidecar(photo, rating, color))
            return open(sidecar, encoding="utf-8").read(), sidecar

    def test_element_style_updates_without_duplicate_attribute(self):
        out, _ = self.run_write(ELEMENT_XMP, 3, 0)
        root = ET.fromstring(out)
        xmp = server.XMP_NS["xmp"]
        rdf = server.XMP_NS["rdf"]
        desc = root.find(".//{%s}Description" % rdf)
        # No attribute form should be introduced while an element form exists.
        self.assertNotIn("{%s}Rating" % xmp, desc.attrib)
        self.assertNotIn("{%s}Label" % xmp, desc.attrib)
        ratings = root.findall(".//{%s}Rating" % xmp)
        self.assertEqual(len(ratings), 1)
        self.assertEqual(ratings[0].text, "3")
        self.assertEqual(root.findall(".//{%s}Label" % xmp), [])
        self.assertIn("keep me", out)

    def test_attribute_style_still_works(self):
        out, _ = self.run_write(ELEMENT_XMP, 4, 3)
        root = ET.fromstring(out)
        xmp = server.XMP_NS["xmp"]
        self.assertEqual(len(root.findall(".//{%s}Rating" % xmp)), 1)
        self.assertEqual(root.findall(".//{%s}Rating" % xmp)[0].text, "4")
        # Existing element label updated to the new colour value.
        self.assertEqual(root.findall(".//{%s}Label" % xmp)[0].text, "Green")


if __name__ == "__main__":
    unittest.main()
