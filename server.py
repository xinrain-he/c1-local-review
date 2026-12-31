#!/usr/bin/env python3
"""c1-local-review

A tiny LAN review server for Capture One shoots.

- Watches a folder (Capture One Session "Capture" folder, or any export folder).
- Serves the camera's embedded JPEG previews immediately (no Capture One render).
- Pushes new frames to any browser/PWA on the local network over SSE.
- Keeps star ratings and colour tags in a local JSON store.

No internet, no cloud, no Capture One scripting required.
"""
import argparse
import hashlib
import json
import mimetypes
from collections import OrderedDict

mimetypes.add_type("application/manifest+json", ".webmanifest")
import os
import queue
import shutil
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import preview
from version import __version__

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(ROOT, "static")

SIZES = {"thumb": 360, "grid": 1200, "full": 2560}
MAX_POST_BYTES = 64 * 1024

state_lock = threading.RLock()
items = {}          # id -> {"id","name","rel","size","mtime","rating","color"}
_item_mtime_ns = {} # internal high-resolution mtime; deliberately not exposed in API payloads
latest_id = [None]
clients = set()     # queues of dict events
_rating_write_lock = threading.Lock()
_ratings_file_lock = threading.Lock()
_rating_write_pending = {}  # id -> latest (path, rating, color)
_rating_write_event = threading.Event()
_xmp_worker_started = [False]
last_error = [None]
image_cache = OrderedDict()   # cache key -> bytes, least recently used first
_image_key_counts = {}        # image id -> number of cached variants
MEM_IMAGE_MAX = 100           # keep at most 100 distinct images in memory (LRU)
MEM_IMAGE_BYTES_MAX = 256 * 1024 * 1024  # hard cap for decoded JPEG bytes (256 MiB)
_image_cache_bytes = [0]

cfg = argparse.Namespace()

_log_target = [None]


def log(*parts):
    """Write a log line to the file given by --log, else to stdout.

    A windowed executable has no usable stdout, so the GUI always passes a
    log file and tails it.
    """
    msg = " ".join(str(p) for p in parts)
    if _log_target[0]:
        try:
            with open(_log_target[0], "a", encoding="utf-8") as f:
                f.write(msg + "\n")
            return
        except Exception:
            pass
    try:
        print(msg, flush=True)
    except Exception:
        pass


# ---------------------------------------------------------------- persistence
def ratings_path():
    tag = hashlib.sha1(os.path.abspath(cfg.folder).encode("utf-8")).hexdigest()[:10]
    return os.path.join(cfg.data, tag + ".json")


def load_ratings():
    try:
        with open(ratings_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_ratings():
    os.makedirs(cfg.data, exist_ok=True)
    with state_lock:
        data = {k: {"rating": v.get("rating", 0), "color": v.get("color", 0),
                    "rotate": v.get("rotate", 0), "seen": v.get("seen", 0)}
                for k, v in items.items()}
    with _ratings_file_lock:
        tmp = ratings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=0)
        os.replace(tmp, ratings_path())


# ---------------------------------------------------------------------- events
def broadcast(event):
    dead = []
    for q in clients:
        try:
            q.put_nowait(event)
        except queue.Full:
            dead.append(q)
    for q in dead:
        clients.discard(q)


def snapshot():
    with state_lock:
        return {
            "type": "snapshot",
            "folder": os.path.basename(os.path.abspath(cfg.folder)) or cfg.folder,
            "latest": latest_id[0],
            "rev": preview.RENDER_REV,
            "version": __version__,
            "items": [items[i] for i in sorted(items, key=lambda k: items[k]["name"].lower())],
        }


# --------------------------------------------------------------------- watcher
SKIP_DIRS = {"cache", "adjustments", "proxies", "previews", "trash", "$recycle.bin",
             "__macosx", "system volume information"}


def iter_images(root, max_depth=6):
    """Yield DirEntry for every image of the configured kind under root.

    Capture One puts managed catalog imports in
    `Originals/<year>/<month>/<day>/<batch>/`, so a single-directory scan is
    not enough. Cache and adjustment folders are skipped: they only hold
    proxies, not the user's photos.

    By default only camera RAW files are served: exported JPEG/TIFF next to a
    shoot would otherwise clutter the grid with duplicates.
    """
    exts = cfg.exts
    root = os.path.abspath(root)
    stack = [(root, 0)]
    while stack:
        path, depth = stack.pop()
        try:
            with os.scandir(path) as it:
                for entry in it:
                    try:
                        if entry.is_file():
                            # Hidden files: macOS AppleDouble resource forks on
                            # external drives (._DSC_0001.ARW), .DS_Store, etc.
                            # They share the photo extension but are not images.
                            if not entry.name.startswith(".") \
                                    and os.path.splitext(entry.name)[1].lower() in exts:
                                yield entry
                        elif entry.is_dir() and depth < max_depth \
                                and not entry.name.startswith(".") \
                                and entry.name.lower() not in SKIP_DIRS:
                            stack.append((entry.path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue


def scan_once(first=False):
    found = {}
    found_mtime_ns = {}
    try:
        with os.scandir(cfg.folder):
            pass
        last_error[0] = None
    except PermissionError as exc:
        last_error[0] = "无权读取文件夹：%s" % exc
        log("[watch] permission denied:", exc)
        return
    except OSError as exc:
        last_error[0] = "无法读取文件夹：%s" % exc
        log("[watch] cannot read folder:", exc)
        return
    for entry in iter_images(cfg.folder, cfg.depth):
        try:
            st = entry.stat()
        except OSError:
            continue
        rel = os.path.relpath(entry.path, cfg.folder)
        iid = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:16]
        found[iid] = {"id": iid, "name": entry.name, "rel": rel,
                      "size": st.st_size, "mtime": st.st_mtime}
        found_mtime_ns[iid] = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))

    added, changed, removed = [], [], []
    with state_lock:
        for iid, info in found.items():
            ns = found_mtime_ns[iid]
            cur = items.get(iid)
            if cur is None:
                info["rating"] = 0
                info["color"] = 0
                info["rotate"] = 0
                info["xmp_status"] = "local"
                try:
                    meta = preview.raw_metadata(
                        os.path.join(cfg.folder, info["rel"]))
                except Exception:
                    meta = {}
                info["make"] = meta.get("make") or ""
                info["model"] = meta.get("model") or ""
                for key in ("iso", "shutter_s", "aperture", "focal_mm",
                            "lens", "taken_at", "orientation"):
                    info[key] = meta.get(key)
                # "Latest" means newest arrival: a photo copied in from an old
                # card keeps its camera timestamp, so compare arrival time too.
                info["seen"] = info["mtime"] if first else time.time()
                items[iid] = info
                _item_mtime_ns[iid] = ns
                added.append(info)
            else:
                prev_ns = _item_mtime_ns.get(iid, int(cur["mtime"] * 1e9))
                if cur["size"] != info["size"] or prev_ns != ns:
                    try:
                        meta = preview.raw_metadata(
                            os.path.join(cfg.folder, info["rel"]))
                    except Exception:
                        meta = {}
                    cur.update(size=info["size"], mtime=info["mtime"],
                               make=meta.get("make") or "",
                               model=meta.get("model") or "")
                    for key in ("iso", "shutter_s", "aperture", "focal_mm",
                                "lens", "taken_at", "orientation"):
                        cur[key] = meta.get(key)
                    changed.append(cur)
                _item_mtime_ns[iid] = ns
        for iid in list(items):
            if iid not in found:
                removed.append(items.pop(iid))
                _item_mtime_ns.pop(iid, None)

        if items:
            latest_id[0] = max(
                items.values(),
                key=lambda it: max(it.get("seen") or 0, it["mtime"]))["id"]

    if first:
        return
    for info in added:
        broadcast({"type": "added", "item": info})
    for info in changed:
        broadcast({"type": "updated", "item": info})
    for info in removed:
        broadcast({"type": "removed", "id": info["id"]})
    if added:
        broadcast({"type": "latest", "id": latest_id[0]})
    if added or changed or removed:
        log("[watch] +%d ~%d -%d" % (len(added), len(changed), len(removed)))


_stop_event = threading.Event()
_watcher_generation = [0]


def watch_loop(generation):
    # A restart clears _stop_event, so the generation also has to match:
    # otherwise the previous watcher would come back to life and double-report.
    while not _stop_event.is_set() and generation == _watcher_generation[0]:
        try:
            scan_once()
        except Exception as exc:  # keep the watcher alive
            log("[watch] error:", exc)
        _stop_event.wait(cfg.interval)


# ---------------------------------------------------------------------- images
DISK_CACHE_KINDS = ("thumb", "grid", "full")
_render_events = {}   # cache key -> Event, so concurrent requests render once


def image_cache_dir():
    tag = hashlib.sha1(os.path.abspath(cfg.folder).encode("utf-8")).hexdigest()[:10]
    return os.path.join(cfg.data, "imgcache", tag)


def _image_cache_key(item, kind, rotate=0):
    """One key shape for memory/disk, including all inputs that change pixels."""
    mtime_ns = _item_mtime_ns.get(item["id"], int(float(item["mtime"]) * 1e9))
    return (item["id"], mtime_ns, item.get("size", 0), kind, rotate,
            preview.RENDER_REV, cfg.quality, cfg.preview_source)


def _disk_cache_path(item, kind, rotate):
    raw = "|".join(str(x) for x in _image_cache_key(item, kind, rotate))
    name = hashlib.sha1(raw.encode("utf-8")).hexdigest() + ".jpg"
    return os.path.join(image_cache_dir(), name)


def _remember_image(key, data):
    """Remember rendered bytes under both an image-count and byte budget.

    Large full-size previews can be several MiB each, so a count-only LRU
    allowed memory use to grow unpredictably. Evict least-recently-used
    variants until both limits are satisfied.
    """
    with state_lock:
        old = image_cache.pop(key, None)
        if old is not None:
            _image_cache_bytes[0] -= len(old)
            image_cache[key] = data
            _image_cache_bytes[0] += len(data)
        else:
            image_cache[key] = data
            iid = key[0]
            _image_key_counts[iid] = _image_key_counts.get(iid, 0) + 1
            _image_cache_bytes[0] += len(data)

        while image_cache and (
                len(_image_key_counts) > MEM_IMAGE_MAX or
                _image_cache_bytes[0] > MEM_IMAGE_BYTES_MAX):
            old_key, old_data = image_cache.popitem(last=False)
            _image_cache_bytes[0] -= len(old_data)
            old_id = old_key[0]
            left = _image_key_counts.get(old_id, 1) - 1
            if left <= 0:
                _image_key_counts.pop(old_id, None)
            else:
                _image_key_counts[old_id] = left


def _cache_data_root():
    return getattr(cfg, "data", None) or os.path.join(os.path.expanduser("~"),
                                                      ".c1-local-review")


def clear_memory_cache():
    """Clear only the in-memory image cache (disk cache stays)."""
    with state_lock:
        image_cache.clear()
        _image_key_counts.clear()
        _image_cache_bytes[0] = 0


def clear_disk_cache():
    """Remove this user's persistent rendered-image disk cache."""
    try:
        root = os.path.join(_cache_data_root(), "imgcache")
        if os.path.isdir(root):
            shutil.rmtree(root, ignore_errors=True)
    except Exception:
        pass


def _hide_cache_dir(path):
    """Best-effort: mark the cache/data folder hidden for its file browser."""
    try:
        if os.name == "nt":
            import ctypes
            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs != -1 and not (attrs & 0x2):
                ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x2)
        elif sys.platform == "darwin":
            import ctypes
            libc = ctypes.CDLL(None)
            st = os.stat(path)
            hidden = 0x8000  # UF_HIDDEN
            if not (getattr(st, "st_flags", 0) & hidden):
                libc.chflags(path, getattr(st, "st_flags", 0) | hidden)
    except Exception:
        pass


def clear_image_cache():
    """Clear both memory and disk image caches (manual clear)."""
    clear_memory_cache()
    clear_disk_cache()


def get_image(item, kind):
    # Follow the camera's EXIF orientation only. Legacy manual-rotation
    # metadata is ignored so the preview never gets a second rotation.
    rotate = 0
    key = _image_cache_key(item, kind, rotate)
    owner = None
    # Single-flight: if several clients ask for the same uncached image/size
    # at once, only the first renders it; the others wait for the result.
    while True:
        with state_lock:
            if key in image_cache:
                image_cache.move_to_end(key)   # LRU: keep recently used hot
                return image_cache[key]
            ev = _render_events.get(key)
            if ev is None:
                ev = threading.Event()
                _render_events[key] = ev
                owner = ev
                break
        ev.wait(120)
    try:
        # Rendered images persist on disk across runs (the user chooses on
        # exit whether to clear them; manual "清空缓存" also removes them).
        # The key includes mtime/size/rotate/RENDER_REV/quality, so a hit is
        # always the right pixels and skips RAW decode/encode.
        disk = _disk_cache_path(item, kind, rotate) if kind in DISK_CACHE_KINDS else None
        if disk:
            try:
                with open(disk, "rb") as f:
                    data = f.read()
                if data:
                    _remember_image(key, data)
                    return data
            except OSError:
                pass
        path = os.path.join(cfg.folder, item["rel"])
        if not _is_path_within(path, cfg.folder):
            raise FileNotFoundError("image path escapes the watched folder")
        data = preview.render(path, SIZES.get(kind, 1200), cfg.quality, rotate=rotate)
        if disk:
            try:
                os.makedirs(os.path.dirname(disk), exist_ok=True)
                _hide_cache_dir(os.path.dirname(disk))
                tmp = "%s.%d.tmp" % (disk, threading.get_ident())
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, disk)
            except OSError:
                pass
        _remember_image(key, data)
        return data
    finally:
        with state_lock:
            if _render_events.get(key) is owner:
                _render_events.pop(key, None)
        owner.set()


# ---------------------------------------------------------------------- server
def _is_path_within(path, root):
    """Return True only when the resolved path is inside the resolved root.

    commonpath avoids the prefix collision in checks such as
    '/photos-evil'. realpath also prevents symlinks escaping the share root.
    """
    try:
        resolved_path = os.path.realpath(path)
        resolved_root = os.path.realpath(root)
        return os.path.commonpath((resolved_path, resolved_root)) == resolved_root
    except (OSError, ValueError):
        return False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def do_GET(self):
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        qs = parse_qs(parsed.query)

        if path == "/api/state":
            return self._json(snapshot())
        if path == "/api/health":
            return self._json({"ok": last_error[0] is None, "items": len(items),
                               "version": __version__, "error": last_error[0],
                               "preview": cfg.preview_source,
                               # Identity for LAN discovery: clients must check
                               # this before listing a host as our server.
                               "app": "c1-local-review",
                               "port": cfg.port,
                               "folder": cfg.folder})
        if path == "/events":
            return self.stream_events()
        if path.startswith("/img/"):
            iid = path[len("/img/"):]
            with state_lock:
                item = items.get(iid)
            if not item:
                return self._send(404, b"not found")
            if not _is_path_within(os.path.join(cfg.folder, item["rel"]), cfg.folder):
                return self._send(404, b"not found")
            try:
                data = get_image(item, (qs.get("s") or ["grid"])[0])
            except Exception as exc:
                log("[img] error", item["name"], exc)
                return self._send(500, b"render failed")
            return self._send(200, data, "image/jpeg", {
                # View-only preview. Do not persist it in a client/browser
                # cache; the server's own hidden render cache still applies.
                "Cache-Control": "private, no-store",
                "ETag": '"%s-%s"' % (iid, int(item["mtime"])),
                "X-Content-Type-Options": "nosniff",
            })
        if path.startswith("/raw/"):
            # Original RAW download is a Pro-edition capability. Standard
            # web/APK previews must never be handed the full RAW through /img;
            # this separate endpoint requires the Pro APK's native header.
            if self.headers.get("X-CLReview-Pro") != "raw-v1":
                return self._send(403, b"raw download requires CL Review Pro APK")
            iid = path[len("/raw/"):]
            with state_lock:
                item = items.get(iid)
            if not item:
                return self._send(404, b"not found")
            try:
                folder = os.path.realpath(cfg.folder)
                full = os.path.realpath(os.path.join(cfg.folder, item["rel"]))
                if not _is_path_within(full, folder) or full == folder or not os.path.isfile(full):
                    return self._send(404, b"not found")
                return self.serve_raw(item, full)
            except OSError:
                return self._send(404, b"not found")
        if path == "/":
            path = "/index.html"
        return self.serve_static(path)

    def serve_raw(self, item, full):
        """Stream the original RAW (attachment) with single-range resume."""
        size = os.path.getsize(full)
        start, end = 0, size - 1
        status = 200
        rng = self.headers.get("Range", "").strip()
        if rng:
            try:
                if not rng.startswith("bytes=") or "," in rng:
                    raise ValueError
                first, last = rng[6:].split("-", 1)
                if first == "":
                    if last == "":
                        raise ValueError
                    start = max(0, size - int(last))
                    end = size - 1
                else:
                    start = int(first)
                    end = int(last) if last else size - 1
                if size == 0 or start < 0 or start > end or start >= size:
                    raise ValueError
                end = min(end, size - 1)
                status = 206
            except (ValueError, TypeError):
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1 if size else 0
        fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\'
                           else "_" for c in item["name"]) or "raw-file"
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Content-Disposition",
                         "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                         % (fallback, quote(item["name"], safe="")))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD" or size == 0:
            return
        try:
            with open(full, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_static(self, path):
        full = os.path.realpath(os.path.join(STATIC, path.lstrip("/")))
        if not _is_path_within(full, STATIC) or full == os.path.realpath(STATIC) or not os.path.isfile(full):
            return self._send(404, b"not found")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            body = f.read()
        if full.endswith(".html"):
            # Versioned asset URLs: a browser that cached an old app.js under
            # /app.js must fetch the new script on the next page load, even
            # when index.html was already refreshed. On-disk index.html stays
            # untouched so the APK bundler keeps finding its exact tags.
            ver = __version__.encode("ascii")
            body = body.replace(b'href="/style.css"',
                                b'href="/style.css?v=' + ver + b'"')
            body = body.replace(b'src="/app.js"',
                                b'src="/app.js?v=' + ver + b'"')
        if full.endswith((".html", ".js", ".css", ".webmanifest")):
            cache = "no-store"
        else:
            cache = "public, max-age=3600"
        self._send(200, body, ctype, {"Cache-Control": cache})

    def stream_events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = queue.Queue(maxsize=512)
        clients.add(q)
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.write(b"data: " + json.dumps(snapshot(), ensure_ascii=False).encode() + b"\n\n")
            self.wfile.flush()
            while True:
                try:
                    event = q.get(timeout=15)
                    payload = b"data: " + json.dumps(event, ensure_ascii=False).encode() + b"\n\n"
                except queue.Empty:
                    payload = b": ping\n\n"
                self.wfile.write(payload)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            clients.discard(q)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return self._json({"ok": False, "error": "bad json"}, 400)
        if length < 0:
            return self._json({"ok": False, "error": "bad json"}, 400)
        if length > MAX_POST_BYTES:
            self.close_connection = True
            return self._json({"ok": False, "error": "request too large"}, 413)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("JSON object required")
        except Exception:
            return self._json({"ok": False, "error": "bad json"}, 400)

        if parsed.path == "/api/meta":
            iid = body.get("id")
            allowed = {"rating", "color"}
            if not isinstance(iid, str) or not iid:
                return self._json({"ok": False, "error": "missing id"}, 400)
            patch = {k: body[k] for k in allowed if k in body}
            if not patch:
                return self._json({"ok": False, "error": "no supported metadata"}, 400)
            try:
                for key in ("rating", "color"):
                    if key in patch:
                        patch[key] = int(patch[key])
                        if not 0 <= patch[key] <= 5:
                            raise ValueError()
            except (TypeError, ValueError):
                return self._json({"ok": False, "error": "invalid metadata value"}, 400)
            with state_lock:
                item = items.get(iid)
                if item is None:
                    return self._json({"ok": False, "error": "unknown id"}, 404)
                photo_path = os.path.join(cfg.folder, item["rel"])
                if not _is_path_within(photo_path, cfg.folder):
                    return self._json({"ok": False, "error": "unknown id"}, 404)
                item.update(patch)
                if cfg.write_xmp:
                    item["xmp_status"] = "pending"
                elif "xmp_status" not in item:
                    item["xmp_status"] = "local"
                result = dict(item)
            save_ratings()
            if cfg.write_xmp:
                enqueue_xmp_write(iid, photo_path, result.get("rating", 0),
                                  result.get("color", 0))
            broadcast({"type": "updated", "item": result})
            return self._json({"ok": True, "item": result})

        return self._json({"ok": False, "error": "not found"}, 404)


def lan_ips():
    ips = []
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def enqueue_xmp_write(iid, path, rating, color):
    """Coalesce rapid edits: only the newest selection for a photo is written."""
    with _rating_write_lock:
        _rating_write_pending[iid] = (path, int(rating), int(color))
        _rating_write_event.set()


def xmp_writer_loop():
    while True:
        _rating_write_event.wait()
        while True:
            with _rating_write_lock:
                if not _rating_write_pending:
                    _rating_write_event.clear()
                    break
                iid, task = _rating_write_pending.popitem()
            path, rating, color = task
            ok = False
            for attempt in range(3):
                if write_sidecar(path, rating, color):
                    ok = True
                    break
                time.sleep(0.25 * (attempt + 1))
            # Keep the queue lock while recording the result: a new edit must
            # not slip in between the `newer` check and the state transition.
            with _rating_write_lock:
                with state_lock:
                    item = items.get(iid)
                    if item:
                        newer = iid in _rating_write_pending or (
                            item.get("rating", 0), item.get("color", 0)) != (rating, color)
                        if newer:
                            item["xmp_status"] = "pending"
                        else:
                            item["xmp_status"] = "written" if ok else "error"
                        updated = dict(item)
                    else:
                        newer = iid in _rating_write_pending
                        updated = None
            if updated and not newer:
                broadcast({"type": "updated", "item": updated})


XMP_NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
}
COLOR_LABELS = ["", "Red", "Yellow", "Green", "Blue", "Purple"]
_XMP_TEMPLATE = (
    '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
    '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
    '    <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/"/>\n'
    '  </rdf:RDF>\n'
    '</x:xmpmeta>\n'
    '<?xpacket end="w"?>\n'
)


def write_sidecar(path, rating, color):
    """Merge Rating/Label into the photo's XMP sidecar.

    Only those two properties are touched: Capture One stores its adjustments
    in the same sidecar, so replacing the file would destroy real work.
    """
    import xml.etree.ElementTree as ET

    sidecar = os.path.splitext(path)[0] + ".xmp"
    try:
        if os.path.isfile(sidecar):
            tree = ET.parse(sidecar)
            root = tree.getroot()
        else:
            root = ET.fromstring(_XMP_TEMPLATE)

        rdf = root.find(".//rdf:RDF", XMP_NS)
        if rdf is None:
            rdf = ET.SubElement(root, "{%s}RDF" % XMP_NS["rdf"])
        desc = rdf.find("rdf:Description", XMP_NS)
        if desc is None:
            desc = ET.SubElement(rdf, "{%s}Description" % XMP_NS["rdf"])
            desc.set("{%s}about" % XMP_NS["rdf"], "")

        desc.set("{%s}Rating" % XMP_NS["xmp"], str(int(rating)))
        label = COLOR_LABELS[color] if 0 <= color < len(COLOR_LABELS) else ""
        if label:
            desc.set("{%s}Label" % XMP_NS["xmp"], label)
        else:
            desc.attrib.pop("{%s}Label" % XMP_NS["xmp"], None)

        for prefix, uri in XMP_NS.items():
            ET.register_namespace(prefix, uri)
        tmp = sidecar + ".tmp"
        tree = ET.ElementTree(root) if not isinstance(root, ET.ElementTree) else root
        tree.write(tmp, encoding="utf-8", xml_declaration=True)
        os.replace(tmp, sidecar)
        log("[xmp] %s rating=%s label=%s" % (os.path.basename(sidecar), rating, label))
        return True
    except Exception as exc:
        log("[xmp] failed:", os.path.basename(sidecar), exc)
        return False


def _prepare(folder, port, host, interval, quality, depth, data, log_path,
             all_images=False, preview_source="cache", write_xmp=False):
    if not os.path.isdir(folder):
        raise FileNotFoundError(folder)
    cfg.folder = folder
    cfg.port = port
    cfg.host = host
    cfg.interval = interval
    cfg.quality = quality
    cfg.depth = depth
    cfg.data = data or os.path.join(os.path.expanduser("~"), ".c1-local-review")
    cfg.log = log_path
    cfg.exts = preview.IMAGE_EXTS if all_images else preview.RAW_EXTS
    cfg.write_xmp = bool(write_xmp)
    with _rating_write_lock:
        _rating_write_pending.clear()
        _rating_write_event.clear()
    requested = str(preview_source).lower()
    if requested not in ("cache", "embedded", "raw"):
        requested = "cache"
    if requested == "raw" and not preview.raw_decode_available():
        raise RuntimeError("preview mode 'raw' requires the optional rawpy package")
    cfg.preview_source = requested
    preview.set_preview_mode(cfg.preview_source)

    with state_lock:
        items.clear()
        _item_mtime_ns.clear()
        clients.clear()
        latest_id[0] = None
        last_error[0] = None
    # Only the in-memory cache is reset here. The persistent disk cache is
    # kept across runs and reused when the render key still matches.
    clear_memory_cache()

    if log_path:
        _log_target[0] = log_path
        try:
            os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
            open(log_path, "w", encoding="utf-8").close()
        except Exception:
            _log_target[0] = None
    else:
        _log_target[0] = None

    os.makedirs(cfg.data, exist_ok=True)
    _hide_cache_dir(cfg.data)
    scan_once(first=True)
    for iid, saved in load_ratings().items():
        if iid in items:
            items[iid]["rating"] = saved.get("rating", 0)
            items[iid]["color"] = saved.get("color", 0)
            if saved.get("seen"):
                items[iid]["seen"] = saved["seen"]
    if items:
        latest_id[0] = max(items.values(),
                           key=lambda it: max(it.get("seen") or 0, it["mtime"]))["id"]


def start_background(folder, port=6866, host="0.0.0.0", interval=0.5, quality=90,
                     depth=6, data=None, log_path=None, all_images=False,
                     preview_source="embedded", write_xmp=False):
    """Run the review server inside the caller's process.

    Returns the HTTP server so the caller can shut it down. Used by the GUI:
    spawning a second copy of the executable looks like malware to antivirus
    and needs no elevation this way.
    """
    _prepare(folder, port, host, interval, quality, depth, data, log_path,
             all_images, preview_source, write_xmp)
    if write_xmp and not _xmp_worker_started[0]:
        threading.Thread(target=xmp_writer_loop, daemon=True, name="xmp-writer").start()
        _xmp_worker_started[0] = True
    _watcher_generation[0] += 1
    _stop_event.clear()
    threading.Thread(target=watch_loop, args=(_watcher_generation[0],), daemon=True).start()

    httpd = ThreadingHTTPServer((cfg.host, cfg.port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    log("c1-local-review")
    log("  folder : %s (%d images)" % (cfg.folder, len(items)))
    for ip in lan_ips():
        log("  open   : http://%s:%d/" % (ip, cfg.port))
    log("  local  : http://127.0.0.1:%d/" % cfg.port)
    return httpd


def stop_background(httpd):
    _stop_event.set()
    if httpd is not None:
        try:
            httpd.shutdown()
            httpd.server_close()
        except Exception:
            pass
    clear_memory_cache()


def main():
    ap = argparse.ArgumentParser(description="Local review server for Capture One shoots")
    ap.add_argument("--folder", required=True, help="folder to watch (Capture One Capture folder)")
    ap.add_argument("--port", type=int, default=6866)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--interval", type=float, default=0.5, help="scan interval seconds")
    ap.add_argument("--depth", type=int, default=6, help="max subfolder depth to scan")
    ap.add_argument("--quality", type=int, default=90)
    ap.add_argument("--data", default=os.path.join(os.path.expanduser("~"), ".c1-local-review"))
    ap.add_argument("--log", default=None, help="write log lines to this file")
    ap.add_argument("--all-images", action="store_true",
                    help="also serve JPEG/TIFF/PNG, not just camera RAW")
    ap.add_argument("--preview", choices=("cache", "embedded", "raw"), default="embedded",
                    help="cache = Capture One proxy (adjusted, supports Nikon HE); "
                         "embedded = JPEG inside the RAW (unadjusted); "
                         "raw = experimental LibRaw self-decode (SL3 baseline calibrated, slower)")
    ap.add_argument("--write-xmp", action="store_true",
                    help="write rating/colour tag into a .xmp sidecar next to each photo")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()

    _prepare(args.folder, args.port, args.host, args.interval, args.quality,
             args.depth, args.data, args.log, args.all_images, args.preview,
             args.write_xmp)
    if args.write_xmp and not _xmp_worker_started[0]:
        threading.Thread(target=xmp_writer_loop, daemon=True, name="xmp-writer").start()
        _xmp_worker_started[0] = True
    _watcher_generation[0] += 1
    _stop_event.clear()
    threading.Thread(target=watch_loop, args=(_watcher_generation[0],), daemon=True).start()

    httpd = ThreadingHTTPServer((cfg.host, cfg.port), Handler)
    httpd.daemon_threads = True
    log("c1-local-review")
    log("  folder : %s (%d images)" % (cfg.folder, len(items)))
    for ip in lan_ips():
        log("  open   : http://%s:%d/" % (ip, cfg.port))
    log("  local  : http://127.0.0.1:%d/" % cfg.port)
    log("  ctrl-c to stop")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("bye")
    finally:
        _stop_event.set()
        try:
            httpd.server_close()
        except Exception:
            pass
        clear_memory_cache()


if __name__ == "__main__":
    main()
