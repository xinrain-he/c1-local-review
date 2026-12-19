"""Find the folder Capture One is currently shooting into.

Three cases, in priority order:

1. A file appeared very recently -> that folder is where the shoot is happening.
   This covers Catalogs with a custom capture location, where no database tells
   us anything useful.
2. A Session (`*.cosessiondb`) -> its `Capture` subfolder.
3. A Catalog (`*.cocatalogdb`) with the default tethered location, which puts
   files in a `Capture` folder inside the catalog package.

No plugin and no Capture One API is involved.
"""
import os
import time

SKIP_DIRS = {".git", "node_modules", "$RECYCLE.BIN", "System Volume Information",
             "Cache", "Adjustments", "Proxies", "Previews"}

SHELL_FOLDERS = ("My Pictures", "Personal", "Desktop")

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp",
    ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".raf", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".fff", ".iiq", ".mos",
    ".mrw", ".x3f", ".erf", ".mef", ".rwl", ".raw", ".kdc", ".dcr",
}

# "Currently shooting" must not be triggered by screenshots or exported PNGs.
CAMERA_EXTS = {
    ".jpg", ".jpeg", ".tif", ".tiff",
    ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".dng",
    ".raf", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".fff", ".iiq", ".mos",
    ".mrw", ".x3f", ".erf", ".mef", ".rwl", ".raw", ".kdc", ".dcr",
}

SESSION_EXT = ".cosessiondb"
CATALOG_EXT = ".cocatalogdb"

LIVE_WINDOW = 15 * 60          # a file this fresh means "shooting right now"
ACTIVITY_WINDOW = 30 * 86400   # otherwise look back this far
MAX_DIRS = 6000
MAX_SCAN_SECONDS = 4.0


def _shell_folders():
    """Real Pictures/Documents/Desktop paths, which may be redirected to D:\\."""
    found = []
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        )
        for name in SHELL_FOLDERS:
            try:
                value, _ = winreg.QueryValueEx(key, name)
                value = os.path.expandvars(value)
                if os.path.isdir(value) and value not in found:
                    found.append(value)
            except OSError:
                continue
        winreg.CloseKey(key)
    except Exception:
        pass
    return found


def default_roots():
    roots = _shell_folders()
    home = os.path.expanduser("~")
    for path in (os.path.join(home, "Pictures"), os.path.join(home, "Documents"),
                 os.path.join(home, "Desktop")):
        if os.path.isdir(path) and path not in roots:
            roots.append(path)
    return roots


def _iter_dirs(root, max_depth=3, deadline=None, exclude=()):
    ignore = tuple(os.path.normcase(os.path.abspath(e)) for e in exclude)
    stack = [(os.path.abspath(root), 0)]
    seen = 0
    while stack:
        if deadline and time.monotonic() > deadline:
            return
        path, depth = stack.pop()
        if ignore and os.path.normcase(path).startswith(ignore):
            continue
        yield path, depth
        seen += 1
        if seen > MAX_DIRS or depth >= max_depth:
            continue
        try:
            with os.scandir(path) as it:
                for entry in it:
                    try:
                        if entry.is_dir() and entry.name not in SKIP_DIRS \
                                and not entry.name.startswith("."):
                            stack.append((entry.path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue


def _newest_image(path):
    newest = 0.0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file() and \
                            not entry.name.startswith(".") and \
                            os.path.splitext(entry.name)[1].lower() in CAMERA_EXTS:
                        mtime = entry.stat().st_mtime
                        if mtime > newest:
                            newest = mtime
                except OSError:
                    continue
    except OSError:
        pass
    return newest


def newest_activity(roots, max_depth=3, timeout=MAX_SCAN_SECONDS, exclude=()):
    """Folder whose most recent image is the newest one under the roots.

    Returns (folder, mtime) or None. Cheap enough for a 2.5 s polling loop:
    only directories are visited and each one is scanned once.
    """
    deadline = time.monotonic() + timeout
    best = None
    for root in roots:
        if not os.path.isdir(root):
            continue
        for path, _depth in _iter_dirs(root, max_depth, deadline, exclude):
            mtime = _newest_image(path)
            if mtime and (best is None or mtime > best[1]):
                best = (path, mtime)
    return best


def iter_documents(roots, max_depth=2, timeout=MAX_SCAN_SECONDS, exclude=()):
    """Yield (kind, package_dir, db_path, mtime) for every Session/Catalog."""
    deadline = time.monotonic() + timeout
    for root in roots:
        if not os.path.isdir(root):
            continue
        for path, _depth in _iter_dirs(root, max_depth, deadline, exclude):
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        try:
                            if not entry.is_file():
                                continue
                            low = entry.name.lower()
                            if low.endswith(SESSION_EXT):
                                kind = "session"
                            elif low.endswith(CATALOG_EXT):
                                kind = "catalog"
                            else:
                                continue
                            yield kind, path, entry.path, entry.stat().st_mtime
                        except OSError:
                            continue
            except OSError:
                continue


def newest_document(roots, max_depth=2, timeout=MAX_SCAN_SECONDS, exclude=()):
    """Newest Session or Catalog database under the roots."""
    best = None
    for doc in iter_documents(roots, max_depth, timeout, exclude):
        if best is None or doc[3] > best[3]:
            best = doc
    return best


def _newest_image_time(folder, max_depth=6, timeout=1.5):
    """Newest camera file anywhere under folder (recursive, bounded)."""
    deadline = time.monotonic() + timeout
    best = 0.0
    for path, _depth in _iter_dirs(folder, max_depth, deadline):
        newest = _newest_image(path)
        if newest > best:
            best = newest
        if time.monotonic() > deadline:
            break
    return best


def active_documents(roots, window=2 * 3600, exclude=()):
    """Documents Capture One touched recently, most recently active first.

    Ranked by database mtime (Capture One rewrites it while you work), with the
    newest image as a tie-break. Image *count* is deliberately not used: an old
    5000-image catalog would otherwise beat the session you just opened.
    """
    now = time.time()
    found = []
    for kind, package_dir, db_path, mtime in iter_documents(roots, exclude=exclude):
        if now - mtime > window:
            continue
        folder = capture_folder_for(kind, package_dir)
        if folder:
            found.append((kind, package_dir, db_path, mtime, folder))
    scored = []
    for kind, package_dir, db_path, mtime, folder in found:
        scored.append((kind, package_dir, db_path, mtime, folder,
                       _newest_image_time(folder)))
    scored.sort(key=lambda d: (now - d[3] <= 300, d[3], d[5]), reverse=True)
    return scored


def _has_image(folder, max_depth=6, limit=400):
    """True as soon as one image file is found under folder."""
    if not os.path.isdir(folder):
        return False
    stack = [(folder, 0)]
    seen = 0
    while stack:
        path, depth = stack.pop()
        try:
            with os.scandir(path) as it:
                for entry in it:
                    seen += 1
                    if seen > limit:
                        return False
                    try:
                        if entry.is_file():
                            if not entry.name.startswith(".") and \
                                    os.path.splitext(entry.name)[1].lower() in IMAGE_EXTS:
                                return True
                        elif entry.is_dir() and depth < max_depth \
                                and not entry.name.startswith(".") \
                                and entry.name.lower() not in SKIP_DIRS:
                            stack.append((entry.path, depth + 1))
                    except OSError:
                        continue
        except OSError:
            continue
    return False


def _folder_activity(path):
    """How recently Capture One touched this folder (proxy/settings writes)."""
    try:
        best = os.path.getmtime(path)
    except OSError:
        return 0.0
    marker = os.path.join(path, "CaptureOne")
    if os.path.isdir(marker):
        try:
            best = max(best, os.path.getmtime(marker))
        except OSError:
            pass
        for sub in ("Cache", "Cache/Proxies"):
            extra = os.path.join(marker, *sub.split("/"))
            if os.path.isdir(extra):
                try:
                    best = max(best, os.path.getmtime(extra))
                except OSError:
                    pass
    return best


def session_capture_folder(session_dir):
    """Read the session database for its configured capture destination.

    Capture One does not always write a changed capture folder back to
    ZCAPTUREDESTINATIONLOCATION immediately (it keeps it in memory until a
    capture or a save). The database does record every folder you picked, so
    when the stored destination looks older than another recorded folder that
    Capture One has touched more recently, that newer one wins.
    """
    fallback = os.path.join(session_dir, "Capture")
    try:
        import sqlite3

        dbs = [f for f in os.listdir(session_dir) if f.lower().endswith(SESSION_EXT)]
        if not dbs:
            return fallback if os.path.isdir(fallback) else session_dir
        db = os.path.join(session_dir, dbs[0])
        con = sqlite3.connect("file:%s?mode=ro" % db.replace("'", "''"), uri=True)
        try:
            rows = list(con.execute(
                "select p.ZWINROOT, p.ZMACROOT, p.ZRELATIVEPATH, p.ZISRELATIVE "
                "from ZCOLLECTION c join ZPATHLOCATION p "
                "on c.ZCAPTUREDESTINATIONLOCATION = p.Z_PK "
                "where c.ZCAPTUREDESTINATIONLOCATION is not null "
                "order by (c.ZCAPTURECOLLECTION is not null) desc limit 4"))
            recent = list(con.execute(
                "select ZWINROOT, ZMACROOT, ZRELATIVEPATH, ZISRELATIVE "
                "from ZPATHLOCATION order by Z_PK desc limit 200"))
        finally:
            con.close()

        def resolve(winroot, macroot, rel, is_rel):
            rel = rel or ""
            if is_rel:
                path = os.path.join(session_dir, rel)
            else:
                path = os.path.join(winroot or macroot or "", rel)
            return os.path.normpath(path)

        chosen = None
        for winroot, macroot, rel, is_rel in rows:
            path = resolve(winroot, macroot, rel, is_rel)
            if os.path.isdir(path):
                chosen = path
                break

        # The stored destination is what the photographer picked in Capture
        # One, so it wins whenever it actually holds pictures. Only fall back
        # to "which folder did Capture One touch last" when it does not.
        if chosen and _has_image(chosen):
            return chosen

        candidates = []
        deadline = time.monotonic() + 0.8
        for winroot, macroot, rel, is_rel in recent[:80]:
            if time.monotonic() > deadline:
                break
            path = resolve(winroot, macroot, rel, is_rel)
            if path.startswith("\\\\") or path.startswith("//"):
                continue  # network shares can block for seconds
            if time.monotonic() > deadline:
                break
            if os.path.isdir(path) and path not in candidates:
                candidates.append(path)
        if chosen and chosen not in candidates:
            candidates.append(chosen)

        with_files = [p for p in candidates if _has_image(p)]
        if with_files:
            return max(with_files, key=_folder_activity)
        if chosen:
            return chosen
    except Exception:
        pass
    return fallback if os.path.isdir(fallback) else session_dir


def capture_folder_for(kind, package_dir):
    """Where that document keeps captured/imported files, or None if unknown.

    Catalogs are watched as a whole package: managed imports land in
    `Originals/`, tethered captures in `Capture/`, and users sometimes drop
    files straight into the package root. The server scans recursively and
    skips Cache/Adjustments itself.
    """
    if kind == "session":
        return session_capture_folder(package_dir)

    if _has_image(package_dir):
        return package_dir
    return None


def recent_c1_folder(roots, window=6 * 3600, exclude=(), timeout=2.0):
    """Folder Capture One most recently rendered proxies for.

    Referenced folders have no .cosessiondb/.cocatalogdb of their own, so the
    database mtime cannot identify them. The .cop proxy next to the images can:
    Capture One rewrites it whenever you actually work on those pictures.
    """
    deadline = time.monotonic() + timeout
    best = None
    for root in roots:
        if not os.path.isdir(root):
            continue
        # Own traversal: _iter_dirs skips Cache/Proxies on purpose, and that is
        # exactly what we need to look inside here.
        stack = [(os.path.abspath(root), 0)]
        while stack:
            if time.monotonic() > deadline:
                break
            path, depth = stack.pop()
            if os.path.normcase(path).startswith(tuple(
                    os.path.normcase(os.path.abspath(e)) for e in exclude)):
                continue
            if os.path.basename(path) == "Proxies" \
                    and os.path.basename(os.path.dirname(path)) == "Cache" \
                    and os.path.basename(os.path.dirname(os.path.dirname(path))) == "CaptureOne":
                shoot = os.path.dirname(os.path.dirname(os.path.dirname(path)))
                newest = 0.0
                try:
                    with os.scandir(path) as it:
                        for entry in it:
                            try:
                                if entry.is_file() and entry.name.endswith(".cop"):
                                    mtime = entry.stat().st_mtime
                                    if mtime > newest:
                                        newest = mtime
                            except OSError:
                                continue
                except OSError:
                    newest = 0.0
                if newest and (best is None or newest > best[1]):
                    best = (shoot, newest)
                continue
            if depth >= 4:
                continue
            try:
                with os.scandir(path) as it:
                    for entry in it:
                        try:
                            if entry.is_dir() and not entry.name.startswith("."):
                                stack.append((entry.path, depth + 1))
                        except OSError:
                            continue
            except OSError:
                continue
    if not best:
        return None
    if time.time() - best[1] > window:
        return None
    return best


def detect_ex(roots=None, now=None, exclude=()):
    """Like detect(), but also says why that folder was chosen."""
    roots = roots or default_roots()
    now = now or time.time()

    activity = newest_activity(roots, exclude=exclude)
    if activity and now - activity[1] <= LIVE_WINDOW:
        return activity[0], "最近落盘"

    recent = recent_c1_folder(roots, exclude=exclude)
    if recent:
        return recent[0], "C1 最近使用"

    documents = active_documents(roots, exclude=exclude)
    if documents:
        kind, _pkg, _db, _mtime, folder, _newest = documents[0]
        label = "会话" if kind == "session" else "目录"
        if len(documents) > 1:
            label += "（%d 个活跃文档）" % len(documents)
        return folder, label

    document = newest_document(roots, exclude=exclude)
    if document:
        folder = capture_folder_for(document[0], document[1])
        if folder:
            return folder, "最新文档"

    if activity and now - activity[1] <= ACTIVITY_WINDOW:
        return activity[0], "最近图片"
    return None, "未找到"


def detect(roots=None, now=None, exclude=()):
    """Best guess for the folder to watch, or None."""
    return detect_ex(roots, now, exclude)[0]
