"""Fast preview extraction.

Strategy: never ask Capture One to render. Pull the JPEG the camera already
embedded in the RAW file (as-shot look), or decode the file directly when it is
already a normal image. This is what makes the client feel instant.
"""
import io
import math
import os
import re
import struct
import threading
import time
from datetime import datetime

from PIL import Image, ImageOps

try:  # optional self-decode path (Leica SL3 calibrated); embedded/cache never need it
    import numpy as _np
    import rawpy as _rawpy

    HAS_RAWPY = True
except Exception:
    _np = None
    _rawpy = None
    HAS_RAWPY = False

try:  # registers the JPEG XL plugin used by Capture One's .cop proxies
    import pillow_jxl  # noqa: F401

    HAS_JXL = True
except Exception:
    HAS_JXL = False

try:  # HEVC/HDR previews in some newer Canon CR3 files
    import pillow_heif

    HAS_HEIF = True
except Exception:
    HAS_HEIF = False

JPEG_SOI = b"\xff\xd8\xff"
JPEG_EOI = b"\xff\xd9"

# Formats Pillow can open without help.
DIRECT_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}
RAW_EXTS = {
    ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".raf", ".orf", ".ori", ".rw2", ".pef", ".srw", ".3fr", ".fff", ".iiq", ".mos",
    ".mrw", ".x3f", ".erf", ".mef", ".rwl", ".raw", ".kdc", ".dcr",
}
IMAGE_EXTS = DIRECT_EXTS | RAW_EXTS


def _scan_jpegs(data):
    """Return (start, end) spans of every complete JPEG datastream.

    RAW sensor data can contain a false SOI (FF D8 FF) followed by an EOI
    much later (or no EOI at all). The first real preview JPEG may start
    after such an SOI; a false SOI is skipped when another SOI occurs before
    its "EOI" instead of swallowing the nested real preview.
    """
    spans = []
    i = 0
    n = len(data)
    while i < n:
        s = data.find(JPEG_SOI, i)
        if s < 0:
            break
        e = data.find(JPEG_EOI, s + 3)
        if e < 0:
            break
        nxt = data.find(JPEG_SOI, s + 3, e)
        if nxt >= 0:
            i = nxt        # false start; retry at the nested/real SOI
            continue
        spans.append((s, e + 2))
        i = e + 2
    return spans


_blob_cache = {}
_blob_lock = threading.Lock()


def _tiff_preview_spans(data):
    """Byte ranges of JPEG previews declared by TIFF/DNG metadata tables.

    Large previews can contain FF D9 inside header segments, so byte-scanning
    for the next EOI is unreliable. TIFF tags give exact offsets/lengths:
    JPEGInterchangeFormat/Length (0x0201/0x0202), and DNG/JPEG-compressed
    strips or tiles (compression=7). Handles chains/SubIFDs (Sony ARW, DNG).
    """
    if data[:2] not in (b"II", b"MM"):
        return []
    bo = "<" if data[:2] == b"II" else ">"
    spans = []
    seen = set()
    pending = []
    try:
        pending.append(struct.unpack_from(bo + "I", data, 4)[0])
    except Exception:
        return []
    while pending and len(seen) < 64:
        off = pending.pop()
        if off in seen or off < 8 or off + 2 > len(data):
            continue
        seen.add(off)
        try:
            n = struct.unpack_from(bo + "H", data, off)[0]
        except Exception:
            continue
        if not (0 < n <= 512) or off + 2 + n * 12 > len(data):
            continue
        tags = {}
        for i in range(n):
            e = off + 2 + i * 12
            tag, typ, count = struct.unpack_from(bo + "HHI", data, e)
            if tag not in (0x0103, 0x0106, 0x0111, 0x0117, 0x0144, 0x0145,
                           0x014a, 0x0201, 0x0202, 0x8769):
                continue
            raw = data[e + 8:e + 12]
            if tag in (0x0103, 0x0106, 0x0201, 0x0202):
                if typ == 3:
                    tags[tag] = struct.unpack_from(bo + "H", raw, 0)[0]
                elif typ == 4:
                    tags[tag] = struct.unpack_from(bo + "I", raw, 0)[0]
                continue
            if typ != 4 or not (0 < count <= 1024):
                continue
            if count == 1:
                arr = [struct.unpack_from(bo + "I", raw, 0)[0]]
            else:
                vo = struct.unpack_from(bo + "I", raw, 0)[0]
                if vo + 4 * count > len(data):
                    continue
                arr = list(struct.unpack_from(bo + "%dI" % count, data, vo))
            tags[tag] = arr
        if tags.get(0x0201) and tags.get(0x0202):
            o, ln = tags[0x0201], tags[0x0202]
            if 0 < o < len(data) and 0 < ln <= len(data) - o:
                spans.append((o, o + ln))
        if tags.get(0x0103) == 7:
            for ot, lt in ((0x0111, 0x0117), (0x0144, 0x0145)):
                offs, lens = tags.get(ot), tags.get(lt)
                if offs and lens and len(offs) == len(lens) and len(offs) <= 8:
                    for o, ln in zip(offs, lens):
                        if 0 < o < len(data) and 0 < ln <= len(data) - o:
                            spans.append((o, o + ln))
        for key in (0x014a, 0x8769):
            pending.extend(tags.get(key) or [])
        nxt_pos = off + 2 + n * 12
        if nxt_pos + 4 <= len(data):
            nxt = struct.unpack_from(bo + "I", data, nxt_pos)[0]
            if nxt:
                pending.append(nxt)
    return spans


_BLOB_CACHE_MAX = 32

RAF_MAGIC = b"FUJIFILMCCD-RAW"
# A JPEG preview larger than this is almost certainly a false positive inside
# compressed sensor data, not a real preview.
MAX_SPAN = 64 * 1024 * 1024


def _valid_jpeg(blob, min_w=160, min_h=120):
    if not blob or len(blob) < 2048:
        return False
    try:
        with Image.open(io.BytesIO(blob)) as im:
            width, height = im.size
    except Exception:
        return False
    return width >= min_w and height >= min_h


# Bump whenever the rendering pipeline changes. It is part of every image URL,
# so browsers cannot keep serving an image rendered by an older version.
RENDER_REV = "10"

# "cache"  -> prefer Capture One's proxy (adjusted, supports Nikon HE)
# "embedded" -> always use the JPEG the camera wrote into the RAW
# This is the module-level default for direct callers only. The CL server entry
# points set it explicitly: CLI --preview defaults to "embedded" and the GUI
# always passes "embedded"; --preview cache / set_preview_mode("cache") opt into .cop.
PREVIEW_MODE = "cache"


def set_preview_mode(mode):
    global PREVIEW_MODE
    mode = str(mode).lower()
    PREVIEW_MODE = mode if mode in ("cache", "embedded", "raw") else "cache"
    _COP_CACHE.clear()


# --------------------------------------------------------------- C1 previews
# Capture One writes a JPEG XL proxy next to the shoot (session) or inside the
# catalog. It is already demosaiced and carries the current adjustments, and it
# exists even for formats no open-source decoder supports (Nikon HE).
_COP_CACHE = {}
_COP_INDEX = {}
_COP_INDEX_TTL = 600


def _index_lookup(previews_root, name):
    entry = _COP_INDEX.get(previews_root)
    if entry and time.time() - entry[0] < _COP_INDEX_TTL:
        return entry[1].get(name)
    index = {}
    deadline = time.monotonic() + 3.0
    for dirpath, _dirs, files in os.walk(previews_root):
        if time.monotonic() > deadline:
            break
        for fname in files:
            if fname.endswith(".cop"):
                index.setdefault(fname, os.path.join(dirpath, fname))
    _COP_INDEX[previews_root] = (time.time(), index)
    return index.get(name)


def find_cop(path):
    """Locate Capture One's proxy for a RAW file, or None.

    Two layouts exist:
      session: <session>/CaptureOne/Cache/Proxies/<name>.cop
      catalog: <catalog>/Cache/Previews/<path under Originals>/<name>.cop
    """
    if path in _COP_CACHE:
        return _COP_CACHE[path] or None

    name = os.path.basename(path) + ".cop"
    folder = os.path.dirname(path)
    result = None
    for _ in range(7):
        candidates = [
            os.path.join(folder, "CaptureOne", "Cache", "Proxies", name),
            os.path.join(folder, "Cache", "Proxies", name),
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                result = cand
                break
        if result:
            break

        originals = os.path.join(folder, "Originals")
        try:
            rel = os.path.relpath(path, originals)
            if not rel.startswith(".."):
                cand = os.path.join(folder, "Cache", "Previews", rel + ".cop")
                if os.path.isfile(cand):
                    result = cand
                    break
        except ValueError:
            pass

        previews = os.path.join(folder, "Cache", "Previews")
        if os.path.isdir(previews):
            hit = _index_lookup(previews, name)
            if hit:
                result = hit
                break

        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent

    _COP_CACHE[path] = result or ""
    return result


def _raf_preview(path):
    """Fuji RAF stores the preview offset/length in its header.

    Scanning 100+ MB of compressed sensor data for JPEG markers finds bogus
    candidates and is slow; the header is exact and lets us read only the
    preview (a few MB).
    """
    try:
        with open(path, "rb") as f:
            head = f.read(0x60)
            if not head.startswith(RAF_MAGIC):
                return None
            size = os.path.getsize(path)
            offset, length = struct.unpack(">II", head[0x54:0x5C])
            if not (0 < offset < size) or not (2048 < length <= size - offset):
                return None
            f.seek(offset)
            return f.read(length)
    except Exception:
        return None


def _bmff_box(typ, payload):
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def _bmff_fullbox(typ, payload, version=0, flags=0):
    return _bmff_box(typ, bytes([version]) + flags.to_bytes(3, "big") + payload)


def _cr3_hevc_jpeg(data):
    """Decode the HEVC/HDR preview some newer Canon CR3 bodies store in PRVW.

    Canon's preview uuid contains PRVW -> CISZ, hvcC, colr, pixi, IMGD (four
    length-prefixed HEVC slices). Wrap hvcC + the NALs in a minimal HEIF and
    let pillow-heif decode it. PRVW advertises the visible 1620x1080 area
    while HEVC codes a padded 1664x1088 frame, so crop back to the visible
    size. Returns JPEG bytes, or None when this is not that layout or
    pillow-heif is unavailable.
    """
    try:
        if not HAS_HEIF:
            return None
        guid = bytes.fromhex("eaf42b5e1c984b88b9fbb7dc406e4d16")
        u = data.find(guid)
        if u < 0:
            return None
        p = data.find(b"PRVW", u, u + 4096)
        if p < 8:
            return None
        box_start = p - 4
        size = struct.unpack(">I", data[box_start:box_start + 4])[0]
        if size < 32 or box_start + size > len(data):
            return None
        payload = data[p + 4:box_start + size]
        if len(payload) < 16:
            return None
        w, h = struct.unpack(">HH", payload[6:10])
        if not (0 < w <= 16384 and 0 < h <= 16384):
            return None
        hvcC = colr = pixi = sample = None
        pos = 16
        while pos + 8 <= len(payload):
            sz = struct.unpack(">I", payload[pos:pos + 4])[0]
            typ = payload[pos + 4:pos + 8]
            if sz < 8 or pos + sz > len(payload):
                break
            if typ == b"hvcC":
                hvcC = payload[pos + 8:pos + sz]
            elif typ == b"colr":
                colr = payload[pos + 8:pos + sz]
            elif typ == b"pixi":
                pixi = payload[pos + 8:pos + sz]
            elif typ == b"IMGD":
                body = payload[pos + 8:pos + sz]
                if len(body) >= 8:
                    sample = body[4:]   # skip IMGD's inner length
            pos += sz
        if not (hvcC and sample and len(hvcC) >= 23):
            return None
        if (hvcC[21] & 3) != 3:       # need 4-byte NAL length prefixes
            return None

        def make_heic(coded_w, coded_h):
            ftyp = _bmff_box(b"ftyp", b"heic" + struct.pack(">I", 0) + b"mif1heic")
            hdlr = _bmff_fullbox(b"hdlr", struct.pack(">I", 0) + b"pict"
                                 + b"\0" * 12 + b"\0")
            pitm = _bmff_fullbox(b"pitm", struct.pack(">H", 1))
            infe = _bmff_fullbox(b"infe", struct.pack(">HH", 1, 0) + b"hvc1"
                                 + b"preview\0", version=2)
            iinf = _bmff_fullbox(b"iinf", struct.pack(">H", 1) + infe)
            props = [_bmff_box(b"hvcC", hvcC),
                     _bmff_fullbox(b"ispe", struct.pack(">II", coded_w, coded_h))]
            if colr:
                props.append(_bmff_box(b"colr", colr))
            if pixi:
                props.append(_bmff_box(b"pixi", pixi))
            ipco = _bmff_box(b"ipco", b"".join(props))
            assoc = bytes([0x81] + list(range(2, len(props) + 1)))
            ipma = _bmff_fullbox(b"ipma", struct.pack(">I", 1)
                                 + struct.pack(">H", 1)
                                 + bytes([len(assoc)]) + assoc)
            iprp = _bmff_box(b"iprp", ipco + ipma)

            def build(offset):
                iloc_payload = (struct.pack(">BBH", 0x44, 0, 1)
                                + struct.pack(">HHH", 1, 0, 0)
                                + struct.pack(">H", 1)
                                + struct.pack(">II", offset, len(sample)))
                iloc = _bmff_fullbox(b"iloc", iloc_payload, version=1)
                meta = _bmff_fullbox(b"meta", hdlr + pitm + iinf + iloc + iprp)
                return ftyp + meta + _bmff_box(b"mdat", sample)
            out0 = build(0)
            mdat_payload = out0.find(b"mdat") + 4
            return build(mdat_payload)

        # Codec frame is padded to CTU alignment; try the usual 64px (then
        # 32/16px) alignment and finally the visible size itself.
        candidates = []
        for align in (64, 32, 16, 1):
            cw = (w + align - 1) // align * align
            ch = (h + align - 1) // align * align
            if (cw, ch) not in candidates:
                candidates.append((cw, ch))
        for cw, ch in candidates:
            try:
                heif = pillow_heif.open_heif(io.BytesIO(make_heic(cw, ch)),
                                             convert_hdr_to_8bit=True)
                im = heif.to_pillow()
                im.load()
            except Exception:
                continue
            if im.width < w or im.height < h:
                continue
            if im.size != (w, h):
                im = im.crop((0, 0, w, h))
            out = io.BytesIO()
            im.convert("RGB").save(out, "JPEG", quality=95, optimize=True,
                                   progressive=True, subsampling=0)
            return out.getvalue()
    except Exception:
        pass
    return None


def embedded_jpeg(path):
    """Return the best embedded JPEG as bytes, or None.

    Cached by (path, mtime, size): one RAW is usually asked for three sizes
    (thumb/grid/full) and must not be read from disk three times.
    """
    key = None
    try:
        st = os.stat(path)
        key = (path, st.st_mtime, st.st_size)
        with _blob_lock:
            if key in _blob_cache:
                return _blob_cache[key]
    except OSError:
        return None

    blob = None
    if os.path.splitext(path)[1].lower() == ".raf":
        candidate = _raf_preview(path)
        if _valid_jpeg(candidate):
            blob = candidate

    if blob is None:
        with open(path, "rb") as f:
            data = f.read()

        # RAW data can contain byte sequences that look like a JPEG start.
        # Picking the biggest span alone can land on a bogus one, so walk
        # candidates from largest to smallest and keep the first that decodes.
        # TIFF/DNG tag-declared previews are added too: a JPEG header can
        # contain FF D9, defeating a plain EOI byte search (e.g. Leica SL).
        spans = _scan_jpegs(data)
        if data[:2] in (b"II", b"MM"):
            spans = list(set(spans) | set(_tiff_preview_spans(data)))
        spans = sorted(spans, key=lambda s: s[1] - s[0], reverse=True)
        for start, end in spans[:24]:
            candidate = data[start:end]
            if len(candidate) > MAX_SPAN:
                continue
            if _valid_jpeg(candidate):
                blob = candidate
                break
        # Newer Canon bodies may store the preview as HEVC (PRVW with hvcC
        # and IMGD) instead of a JPEG stream.
        if blob is None and os.path.splitext(path)[1].lower() == ".cr3":
            blob = _cr3_hevc_jpeg(data)

    if key is not None:
        with _blob_lock:
            if len(_blob_cache) >= _BLOB_CACHE_MAX:
                _blob_cache.pop(next(iter(_blob_cache)))
            _blob_cache[key] = blob
    return blob


def _linear_lut():
    """256-entry lookup table: linear light -> sRGB transfer."""
    table = []
    for i in range(256):
        x = i / 255.0
        y = 12.92 * x if x <= 0.0031308 else 1.055 * (x ** (1 / 2.4)) - 0.055
        table.append(max(0, min(255, int(round(y * 255)))))
    return table


_LIN_LUT = _linear_lut()


def _is_linear_profile(im):
    """Capture One proxies carry a linear-light ICC profile."""
    icc = im.info.get("icc_profile")
    if not icc:
        return False
    try:
        from PIL import ImageCms

        desc = ImageCms.getProfileDescription(
            ImageCms.ImageCmsProfile(io.BytesIO(icc)))
        return "lin" in desc.lower()
    except Exception:
        return b"Lin" in icc


def _apply_linear(im):
    """Map linear samples to sRGB so the browser shows correct tonality."""
    return im.point(_LIN_LUT * 3)


ORIENTATION_OPS = {
    2: Image.FLIP_LEFT_RIGHT,
    3: Image.ROTATE_180,
    4: Image.FLIP_TOP_BOTTOM,
    5: Image.TRANSPOSE,
    6: Image.ROTATE_270,
    7: Image.TRANSVERSE,
    8: Image.ROTATE_90,
}


def raw_orientation(path):
    """EXIF orientation from a RAW file's metadata.

    TIFF-based RAWs store tag 0x0112 in the IFD at the start of the file.
    Canon CR3 is ISO-BMFF: orientation lives in the TIFF header inside the
    CMT1 sub-box of the Canon metadata uuid (moov/uuid/CMT1).
    """
    try:
        if path.lower().endswith(".cr3"):
            try:
                with open(path, "rb") as f:
                    size = os.fstat(f.fileno()).st_size
                    value = _cr3_orientation(f, size)
                if value != 1:
                    return value
            except Exception:
                pass
        with open(path, "rb") as f:
            head = f.read(512 * 1024)
        return _tiff_orientation(head, 0)
    except Exception:
        return 1


# Canon CR3 CMT uuid (moov -> uuid -> CMT1/CMT2/CMT3/CMT4/THMB).
CR3_CMT_GUID = bytes.fromhex("85c0b687820f11e08111f4ce462b6a48")


def _tiff_orientation(data, start=0):
    """Read tag 0x0112 from IFD0 of a TIFF header at data[start:]."""
    if len(data) < start + 10 or data[start:start + 2] not in (b"II", b"MM"):
        return 1
    bo = "<" if data[start:start + 2] == b"II" else ">"
    offset = struct.unpack(bo + "I", data[start + 4:start + 8])[0]
    pos = start + offset
    if pos + 2 > len(data):
        return 1
    count = struct.unpack(bo + "H", data[pos:pos + 2])[0]
    for i in range(min(count, 512)):
        entry = pos + 2 + i * 12
        if entry + 12 > len(data):
            break
        tag = struct.unpack(bo + "H", data[entry:entry + 2])[0]
        if tag == 0x0112:
            value = struct.unpack(bo + "H", data[entry + 8:entry + 10])[0]
            return value if 1 <= value <= 8 else 1
    return 1


def _parse_cr3_moov(data, start):
    """Find the Canon metadata uuid inside a moov box and read CMT1."""
    i, end = start, len(data)
    while i + 8 <= end:
        size = struct.unpack(">I", data[i:i + 4])[0]
        typ = data[i + 4:i + 8]
        hdr = 8
        if size == 1:
            if i + 16 > end:
                break
            size = struct.unpack(">Q", data[i + 8:i + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - i
        if size < hdr or i + size > end:
            break
        if typ == b"uuid" and i + hdr + 16 <= end \
                and data[i + hdr:i + hdr + 16] == CR3_CMT_GUID:
            j = i + hdr + 16
            uend = i + size
            while j + 8 <= uend:
                csize = struct.unpack(">I", data[j:j + 4])[0]
                ctype = data[j + 4:j + 8]
                if csize < 8 or j + csize > uend:
                    break
                if ctype == b"CMT1":
                    return _tiff_orientation(data, j + 8)
                j += csize
        i += size
    return 1


def _cr3_orientation(f, file_size):
    """Walk top-level ISO-BMFF boxes, then inspect moov for CMT1."""
    pos = 0
    while pos + 8 <= file_size:
        f.seek(pos)
        hdr = f.read(16)
        if len(hdr) < 8:
            break
        size = struct.unpack(">I", hdr[:4])[0]
        typ = hdr[4:8]
        hdrlen = 8
        if size == 1:
            if len(hdr) < 16:
                break
            size = struct.unpack(">Q", hdr[8:16])[0]
            hdrlen = 16
        elif size == 0:
            size = file_size - pos
        if size < hdrlen or pos + size > file_size:
            break
        if typ == b"moov":
            f.seek(pos)
            return _parse_cr3_moov(f.read(min(size, 64 * 1024 * 1024)), hdrlen)
        pos += size
    return 1


_TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1,
                   8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
_META_TAGS = {
    0x010f: "make", 0x0110: "model", 0x0112: "orientation",
    0x0132: "datetime", 0x8769: "exif_ifd",
    0x829a: "exposure_time", 0x829d: "fnumber", 0x8827: "iso",
    0x9003: "taken", 0x9004: "digitized", 0x920a: "focal_mm",
    0x9201: "shutter_apex", 0x9202: "aperture_apex",
    0x9204: "exposure_bias", 0xa405: "focal_35mm", 0xa434: "lens",
    # Panasonic RW2 private IFD0 ISO fields (used only for IIU files below).
    0x0017: "pana_iso17", 0x0037: "pana_iso37",
}


def _clean_meta_text(value):
    if isinstance(value, (bytes, bytearray)):
        value = value.split(b"\0", 1)[0].decode("utf-8", "replace")
    if not isinstance(value, str):
        return ""
    return value.replace("\x00", "").strip()


def _first_num(value):
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _decode_tiff_value(data, bo, base, typ, count, raw4):
    """Decode one TIFF entry value; only small scalar/string metadata tags."""
    size = _TIFF_TYPE_SIZE.get(typ, 1) * count
    if size < 0 or size > 1024 * 1024:
        return None
    if count > 4096 and typ != 7:
        return None
    if size <= 4:
        buf = raw4[:size]
    else:
        off = struct.unpack_from(bo + "I", raw4, 0)[0]
        pos = base + off
        if off <= 0 or pos + size > len(data):
            return None
        buf = data[pos:pos + size]
    try:
        if typ == 2:
            return buf.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
        if typ == 3:
            return list(struct.unpack_from(bo + "%dH" % count, buf)) if count else []
        if typ in (4, 13):
            return list(struct.unpack_from(bo + "%dI" % count, buf)) if count else []
        if typ == 8:
            return list(struct.unpack_from(bo + "%dh" % count, buf)) if count else []
        if typ == 9:
            return list(struct.unpack_from(bo + "%di" % count, buf)) if count else []
        if typ in (5, 10):
            vals = []
            code = "I" if typ == 5 else "i"
            for i in range(count):
                num, den = struct.unpack_from(bo + code + code, buf, i * 8)
                vals.append(float(num) / float(den) if den else None)
            return vals
        return list(buf)
    except Exception:
        return None


def _read_tiff_ifd(data, base, bo, ifd_off):
    """Read the metadata tags we expose from one TIFF IFD (IFD0 or ExifIFD)."""
    if ifd_off <= 0 or base + ifd_off + 2 > len(data):
        return {}, None
    n = struct.unpack_from(bo + "H", data, base + ifd_off)[0]
    if n <= 0 or n > 512:
        return {}, None
    out = {}
    exif_ptr = None
    for i in range(n):
        e = base + ifd_off + 2 + i * 12
        if e + 12 > len(data):
            break
        tag, typ, count = struct.unpack_from(bo + "HHI", data, e)
        name = _META_TAGS.get(tag)
        if name is None:
            continue
        val = _decode_tiff_value(data, bo, base, typ, count, data[e + 8:e + 12])
        if val is None:
            continue
        if name == "exif_ifd":
            exif_ptr = _first_num(val)
            continue
        out[name] = val
    return out, exif_ptr


def _tiff_metadata(data, start=0, follow_exif=True):
    """Make/Model + common shooting EXIF from a TIFF header at data[start:]."""
    try:
        if len(data) < start + 8 or data[start:start + 2] not in (b"II", b"MM"):
            return {}
        bo = "<" if data[start:start + 2] == b"II" else ">"
        ifd_off = struct.unpack_from(bo + "I", data, start + 4)[0]
        out, exif_ptr = _read_tiff_ifd(data, start, bo, ifd_off)
        if follow_exif and exif_ptr:
            sub, _ = _read_tiff_ifd(data, start, bo, int(exif_ptr))
            for key, val in sub.items():
                if key not in ("make", "model"):
                    out[key] = val
        return out
    except Exception:
        return {}


_PIL_EXIF_NAMES = {
    271: "make", 272: "model", 274: "orientation", 306: "datetime",
    33434: "exposure_time", 33437: "fnumber", 34855: "iso",
    36867: "taken", 37386: "focal_mm", 42036: "lens",
}


def _pillow_exif_metadata(blob):
    out = {}
    try:
        with Image.open(io.BytesIO(blob)) as im:
            ex = im.getexif()
            sub = ex.get_ifd(0x8769) if ex else {}
            for tag, name in _PIL_EXIF_NAMES.items():
                val = ex.get(tag)
                if val is None:
                    val = sub.get(tag) if sub else None
                if val is not None:
                    out[name] = val
    except Exception:
        pass
    return out


def _cr3_metadata(head):
    """CMT1 carries Make/Model/Orientation; CMT2 is the Exif IFD (Tv/Av/ISO/lens)."""
    out = {}
    u = head.find(bytes.fromhex("85c0b687820f11e08111f4ce462b6a48"))
    if u < 0:
        return out
    q = u + 16
    while q + 8 <= len(head):
        sz = struct.unpack_from(">I", head, q)[0]
        typ = head[q + 4:q + 8]
        if sz < 8 or q + sz > len(head):
            break
        if typ == b"CMT1":
            out.update(_tiff_metadata(head, q + 8))
        elif typ == b"CMT2":
            exif = _tiff_metadata(head, q + 8, follow_exif=False)
            for key, val in exif.items():
                if key not in ("make", "model"):
                    out[key] = val
        q += sz
    return out


def _normalize_taken_at(value):
    text = _clean_meta_text(value)
    if not text:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text[:19], fmt).strftime("%Y-%m-%dT%H:%M:%S")
        except ValueError:
            pass
    return None


def raw_metadata(path):
    """Best-effort camera/exposure metadata from a RAW container.

    Returns a JSON-ready dict:
      make, model (strings, "" unknown); iso (int|None); shutter_s (seconds);
      aperture (f-number); focal_mm; lens; taken_at (camera-local ISO time,
      no timezone); orientation (1..8).

    TIFF-based RAWs (ARW/NEF/CR2/ORF/ORI/RW2/DNG/SRW/3FR/FFF) come from
    IFD0 + ExifIFD. Canon CR3 reads CMT1 (Make/Model/Orientation) and CMT2
    (Exif tags). Fujifilm RAF reads EXIF from its embedded JPEG. X3F is
    recognized as SIGMA but its metadata tables are not parsed (all None).
    """
    out = {"make": "", "model": "", "iso": None, "shutter_s": None,
           "aperture": None, "focal_mm": None, "lens": None,
           "taken_at": None, "orientation": None}
    try:
        with open(path, "rb") as f:
            head = f.read(4 * 1024 * 1024)
    except OSError:
        return out
    raw = {}
    default_make = ""
    default_model = ""
    try:
        if head[:16] == b"FUJIFILMCCD-RAW ":
            default_make = "FUJIFILM"
            m = re.search(rb"FUJIFILMCCD-RAW [0-9A-Fa-f]{4}[0-9A-Fa-f]{8}([^\x00]+)",
                          head[:64])
            if m:
                default_model = m.group(1).decode("ascii", "replace").strip()
            blob = embedded_jpeg(path)
            if blob:
                raw = _pillow_exif_metadata(blob)
        elif head[:4] == b"FOVb":
            default_make = "SIGMA"
        elif head[4:8] == b"ftyp" and head[8:12] == b"crx ":
            default_make = "Canon"
            raw = _cr3_metadata(head)
        elif head[:2] in (b"II", b"MM"):
            raw = _tiff_metadata(head, 0)
    except Exception:
        raw = {}

    out["make"] = _clean_meta_text(raw.get("make")) or default_make
    out["model"] = _clean_meta_text(raw.get("model")) or default_model
    # Panasonic RW2 stores ISO in private IFD0 tags 0x0017 / 0x0037 instead of
    # the standard Exif 0x8827 tag. Verified against LibRaw truth for 34/34
    # RW2 samples (older bodies use 0x0017, several newer ones only 0x0037).
    if not _first_num(raw.get("iso")) and (
            head[:4] == b"IIU\x00" or out["make"].lower() == "panasonic"):
        for key in ("pana_iso17", "pana_iso37"):
            iso_private = _first_num(raw.get(key))
            if iso_private and iso_private > 0:
                raw["iso"] = iso_private
                break
    iso = _first_num(raw.get("iso"))
    if iso is not None and 0 < iso < 65535:
        out["iso"] = int(round(iso))
    shutter = _first_num(raw.get("exposure_time"))
    if not shutter or shutter <= 0:
        apex = _first_num(raw.get("shutter_apex"))
        if apex is not None and abs(apex) < 64:
            shutter = 2.0 ** (-apex)
    if shutter and shutter > 0:
        out["shutter_s"] = round(shutter, 8)
    aperture = _first_num(raw.get("fnumber"))
    if not aperture or aperture <= 0:
        apex = _first_num(raw.get("aperture_apex"))
        if apex is not None and 0 <= apex < 64:
            aperture = 2.0 ** (apex / 2.0)
    if aperture and aperture > 0:
        out["aperture"] = round(aperture, 2)
    focal = _first_num(raw.get("focal_mm"))
    if focal and focal > 0:
        out["focal_mm"] = round(focal, 2)
    lens = _clean_meta_text(raw.get("lens"))
    if lens and lens.strip("- ") and lens.lower() not in ("n/a", "unknown"):
        out["lens"] = lens
    out["taken_at"] = _normalize_taken_at(raw.get("taken") or raw.get("datetime"))
    orient = _first_num(raw.get("orientation"))
    if orient is not None and 1 <= orient <= 8:
        out["orientation"] = int(orient)
    return out


def camera_info(path):
    """Backward-compatible (make, model) wrapper around raw_metadata()."""
    meta = raw_metadata(path)
    return meta.get("make") or "", meta.get("model") or ""


def _find_cot(path):
    """Capture One's rendered thumbnail for a RAW, used as a tone reference."""
    name = os.path.basename(path)
    folder = os.path.dirname(path)
    for _ in range(7):
        for sub in (("CaptureOne", "Cache", "Thumbnails"), ("Cache", "Thumbnails")):
            root = os.path.join(folder, *sub)
            if not os.path.isdir(root):
                continue
            lower = name.lower()
            try:
                for fname in os.listdir(root):
                    if fname.lower().startswith(lower + ".") and fname.lower().endswith(".cot"):
                        return os.path.join(root, fname)
            except OSError:
                pass
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


def _solve(matrix, vector):
    """Gaussian elimination for a small dense system."""
    n = len(matrix)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-9:
            return None
        a[col], a[pivot] = a[pivot], a[col]
        pv = a[col][col]
        for r in range(n):
            if r == col:
                continue
            f = a[r][col] / pv
            if f:
                for c in range(col, n + 1):
                    a[r][c] -= f * a[col][c]
    return [a[i][n] / a[i][i] for i in range(n)]


def _colour_matrix(src, ref, size=80):
    """Least-squares 4x3 matrix mapping src pixels onto ref pixels."""
    small_s = src.convert("RGB").resize((size, size))
    small_r = ref.convert("RGB").resize((size, size))
    xs = list(small_s.getdata())
    ys = list(small_r.getdata())
    # normal equations for each output channel: (X^T X) w = X^T y
    ata = [[0.0] * 4 for _ in range(4)]
    atb = [[0.0] * 4 for _ in range(3)]
    for (r, g, b), (rr, rg, rb) in zip(xs, ys):
        row = (r / 255.0, g / 255.0, b / 255.0, 1.0)
        for i in range(4):
            for j in range(4):
                ata[i][j] += row[i] * row[j]
            atb[0][i] += row[i] * (rr / 255.0)
            atb[1][i] += row[i] * (rg / 255.0)
            atb[2][i] += row[i] * (rb / 255.0)
    flat = []
    for c in range(3):
        w = _solve(ata, atb[c])
        if not w:
            return None
        # Pillow's colour matrix takes the offset in 0..255 units.
        flat.extend([w[0], w[1], w[2], w[3] * 255.0])
    return tuple(flat)


def _match_tone(im, reference_path):
    """Match the proxy's colour to Capture One's own rendering of the image.

    Capture One stores the proxy in linear light in the camera's colour space,
    while its ICC tag claims linear sRGB. Feeding that to a browser leaves a
    green cast that no per-channel curve can remove. The .cot thumbnail is
    already rendered by Capture One, so a least-squares 3x4 colour matrix
    regressed from our image onto it restores the intended look.
    """
    try:
        with Image.open(reference_path) as ref:
            ref = ref.convert("RGB")
        if ref.size != im.size:
            ref = ref.resize(im.size)
        matrix = _colour_matrix(im, ref)
        if not matrix:
            return im
        return im.convert("RGB", matrix)
    except Exception:
        return im


# -------------------------------------------------------- optional RAW self-decode
# Calibrated against Capture One renderings, NOT against the camera embedded JPEG.
# Only the Leica SL3 corpus was fitted (9 frames): +1.00 EV and contrast 0.33.
# The final per-channel chain mirrors x3f-hdr-core 0.10.0: tone premap LUT ->
# shoulder -> saturation 1.10 -> sRGB encode LUT -> default contrast 1.08.
_RAW_SRGB_LUT = None
_RAW_DEV_LUTS = {}
_RAW_LUT_N = 4096
_RAW_LUT_MAX = 8.0


def raw_decode_available():
    """Whether the optional rawpy/LibRaw self-decode path can be used."""
    return bool(HAS_RAWPY)


def _raw_lut(contrast):
    """Pre-mapped linear scene LUT matching x3f-hdr-core TonePremapLut.

    Returned values are already passed through the default shoulder, so a
    per-pixel exp/pow is not needed.  Table is sampled quadratically
    (x = 8*(i/N)^2), which avoids shadow banding.
    """
    global _RAW_SRGB_LUT
    ratio = (1.0 + max(-1.0, min(1.0, float(contrast)))) / 1.08
    key = round(ratio, 6)
    dev = _RAW_DEV_LUTS.get(key)
    if dev is None:
        i = _np.arange(_RAW_LUT_N + 1, dtype=_np.float64)
        u = i / _RAW_LUT_N
        x = _RAW_LUT_MAX * u * u
        shoulder = 1.0 - _np.exp(-x)
        enc = _np.where(shoulder <= 0.0031308, 12.92 * shoulder,
                        _np.power(shoulder, 1.0 / 2.4) * 1.055 - 0.055)
        target = _np.clip(0.5 + (enc - 0.5) * ratio, 0.0, 1.0)
        dec = _np.where(target <= 0.04045, target / 12.92,
                        _np.power((target + 0.055) / 1.055, 2.4))
        dec = _np.minimum(dec, 0.999999)
        dev = (1.0 - _np.exp(-(-_np.log(1.0 - dec)))).astype(_np.float32)
        _RAW_DEV_LUTS[key] = dev
    if _RAW_SRGB_LUT is None:
        xs = _np.arange(4097, dtype=_np.float64) / 4096.0
        vs = _np.where(xs <= 0.0031308, xs * 12.92,
                       _np.power(xs, 1.0 / 2.4) * 1.055 - 0.055)
        _RAW_SRGB_LUT = _np.clip(vs, 0.0, 1.0).astype(_np.float32)
    return dev, _RAW_SRGB_LUT


def _raw_develop_params(path):
    """SL3 corpus baseline only; other cameras stay on the generic render."""
    meta = raw_metadata(path)
    make = (meta.get("make") or "").strip().upper()
    model = (meta.get("model") or "").strip().upper()
    if "LEICA" in make and model == "LEICA SL3":
        try:
            ev = float(os.environ.get("CLREVIEW_SL3_RAW_EV", "1.0"))
            contrast = float(os.environ.get("CLREVIEW_SL3_RAW_CONTRAST", "0.33"))
        except (TypeError, ValueError):
            ev, contrast = 1.0, 0.33
        return ev, contrast
    return 0.0, 0.08


def _raw_develop_rgb16(rgb16, ev, contrast):
    """Apply the X3F HDR 0.10.0 SL3 look + default render chain to 16-bit linear."""
    np = _np
    h, w = rgb16.shape[:2]
    out = np.empty((h, w, 3), dtype=np.uint8)
    dev_lut, srgb_lut = _raw_lut(contrast)
    gain = np.float32(2.0 ** float(ev))
    rows = 256
    for y0 in range(0, h, rows):
        x = rgb16[y0:y0 + rows, :, :3].astype(np.float32)
        x *= np.float32(gain / 65535.0)
        t = np.sqrt(np.clip(x * np.float32(1.0 / _RAW_LUT_MAX), 0.0, 1.0))
        t *= np.float32(_RAW_LUT_N)
        idx = t.astype(np.int32)
        np.minimum(idx, _RAW_LUT_N - 1, out=idx)
        frac = t - idx.astype(np.float32)
        dev = dev_lut[idx] + (dev_lut[idx + 1] - dev_lut[idx]) * frac
        ylin = (np.float32(0.2126) * dev[..., 0] +
                np.float32(0.7152) * dev[..., 1] +
                np.float32(0.0722) * dev[..., 2])
        dev = ylin[..., None] + (dev - ylin[..., None]) * np.float32(1.10)
        np.clip(dev, 0.0, 1.0, out=dev)
        s_idx = (dev * np.float32(4096.0)).astype(np.int32)
        np.minimum(s_idx, 4096, out=s_idx)
        enc = srgb_lut[s_idx]
        v = np.clip((enc - np.float32(0.5)) * np.float32(1.08) + np.float32(0.5), 0.0, 1.0)
        out[y0:y0 + rows] = np.floor(v * np.float32(255.0) + np.float32(0.5)).astype(np.uint8)
    return out


def _decode_raw_self(path, target=None):
    """Optional LibRaw/rawpy self-decode with the validated SL3 look."""
    if not HAS_RAWPY:
        raise RuntimeError("preview mode 'raw' requires rawpy (pip install rawpy)")
    # Grid thumbnails (<=1200px) use LibRaw half-size (long edge 4762) which is
    # ~4x faster. Full-size/large render requests (>1200px, including the
    # 2048px SL3 calibration comparison) use the full LibRaw decode.
    half = target is not None and target <= 1200
    with _rawpy.imread(path) as raw:
        wb = getattr(raw, "camera_whitebalance", None)
        wb_ok = wb is not None and len(wb) >= 3 and all(float(x) > 1e-6 for x in wb[:3])
        rgb16 = raw.postprocess(use_camera_wb=wb_ok, use_auto_wb=False,
                               no_auto_bright=True, output_bps=16,
                               gamma=(1.0, 1.0), output_color=_rawpy.ColorSpace.sRGB,
                               user_flip=0, half_size=half)
    if rgb16.ndim != 3 or rgb16.shape[2] < 3:
        raise RuntimeError("rawpy returned an unexpected image layout")
    ev, contrast = _raw_develop_params(path)
    rgb = _raw_develop_rgb16(rgb16[..., :3], ev, contrast)
    return apply_orientation(Image.fromarray(rgb, "RGB"), orientation_for(path))


def orientation_for(path):
    """Orientation to apply to any preview of this file.

    Camera JPEGs carry EXIF orientation (Fuji writes it even when the RAW
    header says 1), while some bodies only set the TIFF tag (Nikon/Panasonic).
    Prefer the embedded JPEG's EXIF and fall back to the RAW header, so both
    preview modes rotate the same way.
    """
    try:
        blob = embedded_jpeg(path)
        if blob:
            with Image.open(io.BytesIO(blob)) as im:
                value = im.getexif().get(274)
            if value:
                return value
    except Exception:
        pass
    return raw_orientation(path)


def apply_orientation(im, value):
    op = ORIENTATION_OPS.get(value)
    return im.transpose(op) if op is not None else im


def open_image(path, target=None):
    """Open the best available source for path, returns a PIL.Image (RGB).

    target: longest side that will be requested. For JPEG sources this lets
    Pillow decode at 1/2, 1/4 or 1/8 scale (DCT scaling), which is several
    times faster than a full decode followed by a resize.

    In "cache" mode Capture One's proxy wins when present: it is already
    demosaiced, carries the current adjustments, and exists for formats no
    open-source decoder can unpack (Nikon HE).
    """
    if PREVIEW_MODE == "cache" and HAS_JXL:
        cop = find_cop(path)
        if cop:
            try:
                im = Image.open(cop)
                im.load()
                im = im.convert("RGB")
                if _is_linear_profile(im):
                    im = _apply_linear(im)
                im = apply_orientation(im, orientation_for(path))
                cot = _find_cot(path)
                if cot:
                    im = _match_tone(im, cot)
                    return im
                # No Capture One thumbnail to correct against: the proxy is in
                # the camera's colour space and looks green, so prefer the
                # camera JPEG whenever it carries enough resolution.
                blob = embedded_jpeg(path)
                if blob:
                    with Image.open(io.BytesIO(blob)) as emb:
                        if min(emb.size) >= 1200:
                            emb = apply_orientation(emb, orientation_for(path))
                            return emb.convert("RGB")
                return im
            except Exception:
                pass

    if PREVIEW_MODE == "raw" and os.path.splitext(path)[1].lower() in RAW_EXTS:
        return _decode_raw_self(path, target)

    ext = os.path.splitext(path)[1].lower()
    if ext in DIRECT_EXTS:
        im = Image.open(path)
        if target and im.format == "JPEG":
            im.draft("RGB", (target * 2, target * 2))
        im = ImageOps.exif_transpose(im)
        return im.convert("RGB")

    blob = embedded_jpeg(path)
    if blob:
        im = Image.open(io.BytesIO(blob))
    else:
        # Last resort: let Pillow try (works for some DNG/TIFF based RAW).
        im = Image.open(path)

    if target and im.format == "JPEG":
        im.draft("RGB", (target * 2, target * 2))
    im = apply_orientation(im, orientation_for(path))
    return im.convert("RGB")


def render(path, max_side=1200, quality=82, rotate=0):
    """Return resized JPEG bytes whose longest side is max_side."""
    im = open_image(path, target=max_side)
    if rotate:
        im = im.rotate(-int(rotate), expand=True)
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    out = io.BytesIO()
    save_args = {"quality": quality, "optimize": True, "progressive": True,
                 "subsampling": 0}  # 4:4:4: avoid a second chroma-loss pass on resize/re-encode
    # Keep the embedded preview's RGB ICC (e.g. Adobe RGB / Display P3)
    # byte-for-byte on the resized/re-encoded JPEG. Dropping it would make a
    # browser read those pixels as sRGB and visibly shift saturation/colors.
    # Inputs without an ICC profile stay untagged and are treated as sRGB.
    icc = getattr(im, "info", {}).get("icc_profile")
    if icc:
        save_args["icc_profile"] = icc
    im.save(out, "JPEG", **save_args)
    return out.getvalue()


def dimensions(path):
    """Best-effort pixel size without decoding the full image."""
    try:
        if PREVIEW_MODE == "cache" and HAS_JXL:
            cop = find_cop(path)
            if cop:
                with Image.open(cop) as im:
                    return im.size
        ext = os.path.splitext(path)[1].lower()
        if ext in DIRECT_EXTS:
            with Image.open(path) as im:
                return im.size
        blob = embedded_jpeg(path)
        if blob:
            with Image.open(io.BytesIO(blob)) as im:
                return im.size
    except Exception:
        pass
    return (0, 0)
