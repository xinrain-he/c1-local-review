"""Fast preview extraction.

Strategy: never ask Capture One to render. Pull the JPEG the camera already
embedded in the RAW file (as-shot look), or decode the file directly when it is
already a normal image. This is what makes the client feel instant.
"""
import io
import os
import struct
import threading
import time

from PIL import Image, ImageOps

try:  # registers the JPEG XL plugin used by Capture One's .cop proxies
    import pillow_jxl  # noqa: F401

    HAS_JXL = True
except Exception:
    HAS_JXL = False

JPEG_SOI = b"\xff\xd8\xff"
JPEG_EOI = b"\xff\xd9"

# Formats Pillow can open without help.
DIRECT_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}
RAW_EXTS = {
    ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".raf", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".fff", ".iiq", ".mos",
    ".mrw", ".x3f", ".erf", ".mef", ".rwl", ".raw", ".kdc", ".dcr",
}
IMAGE_EXTS = DIRECT_EXTS | RAW_EXTS


def _scan_jpegs(data):
    """Return (start, end) spans of every JPEG datastream found in data."""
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
        spans.append((s, e + 2))
        i = e + 2
    return spans


_blob_cache = {}
_blob_lock = threading.Lock()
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
RENDER_REV = "8"

# "cache"  -> prefer Capture One's proxy (adjusted, supports Nikon HE)
# "embedded" -> always use the JPEG the camera wrote into the RAW
PREVIEW_MODE = "cache"


def set_preview_mode(mode):
    global PREVIEW_MODE
    PREVIEW_MODE = "embedded" if str(mode).lower() == "embedded" else "cache"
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
        spans = sorted(_scan_jpegs(data), key=lambda s: s[1] - s[0], reverse=True)
        for start, end in spans[:24]:
            candidate = data[start:end]
            if len(candidate) > MAX_SPAN:
                continue
            if _valid_jpeg(candidate):
                blob = candidate
                break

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
    im.save(out, "JPEG", quality=quality, optimize=True, progressive=True)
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
