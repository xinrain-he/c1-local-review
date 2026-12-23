#!/usr/bin/env python3
"""Audit CL Review's RAW compatibility against a folder of real camera files.

Reads the optional ``_manifest.csv`` in the sample root (brand, target_model,
source, license, filename, relative_path, bytes...) and exercises the same
code the server uses:

* recursive ``server.iter_images`` scanning;
* ``preview.embedded_jpeg`` extraction (JPEG spans, TIFF/DND preview tags,
  Canon CR3 HEVC PRVW via pillow-heif);
* ``preview.orientation_for`` + ``preview.render`` for thumb (360px, q90) and
  full (2560px, q90), with Pillow direct-open as the server's fallback;
* ``preview.camera_info`` Make/Model recognition.

The sample files are never modified and nothing is copied. Only a CSV/JSON
report of file names, paths and test outcomes is written.

Example (PowerShell):
    python tools/audit_raw_samples.py --root "D:\\Desktop\\test\\sample" `
        --csv docs/raw-coverage-latest.csv
"""
import argparse
import csv
import io
import json
import os
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import preview  # noqa: E402
import server   # noqa: E402
from PIL import Image, ImageStat  # noqa: E402

FIELDS = [
    "brand", "target_model", "detected_make", "detected_model", "source",
    "license", "extension", "filename", "relative_path", "bytes",
    "status", "preview_method", "jpeg_size", "direct_format", "direct_size",
    "thumb_size", "full_size", "thumb_bytes", "full_bytes", "orientation",
    "raw_orientation", "exif_orientation", "thumb_stddev", "notes", "error",
    "iso", "shutter_s", "aperture", "focal_mm", "lens", "taken_at",
    "meta_orientation", "source_icc_bytes", "thumb_icc_bytes", "full_icc_bytes",
]


def load_manifest(root):
    path = os.path.join(root, "_manifest.csv")
    rows = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                rel = r["relative_path"].replace("\\", "/")
                rows[rel] = r
    return rows


def audit_one(root, rel, manifest_row):
    p = os.path.join(root, rel)
    rec = {k: "" for k in FIELDS}
    if manifest_row:
        for k in ("brand", "target_model", "source", "license", "filename", "bytes"):
            rec[k] = manifest_row.get(k, "")
    else:
        brand = rel.split("/")[0] if "/" in rel else ""
        name = os.path.basename(rel)
        rec.update(brand=brand, target_model=name.split(" - ")[1] if " - " in name else name,
                   filename=name, source="not in _manifest.csv",
                   license="unknown (not in manifest) — local study only",
                   bytes=os.path.getsize(p) if os.path.isfile(p) else 0)
    rec["relative_path"] = rel
    rec["extension"] = os.path.splitext(rel)[1].lower()
    rec["bytes"] = os.path.getsize(p) if os.path.isfile(p) else 0
    try:
        meta = preview.raw_metadata(p)
        rec["detected_make"] = meta.get("make") or ""
        rec["detected_model"] = meta.get("model") or ""
        for key in ("iso", "shutter_s", "aperture", "focal_mm", "lens",
                    "taken_at", "orientation"):
            rec["meta_orientation" if key == "orientation" else key] = meta.get(key)
        rec["raw_orientation"] = preview.raw_orientation(p)
        rec["orientation"] = preview.orientation_for(p)

        blob = preview.embedded_jpeg(p)
        if blob:
            rec["preview_method"] = "embedded_jpeg"
            with Image.open(io.BytesIO(blob)) as im:
                im.load()
                rec["jpeg_size"] = "%dx%d" % im.size
                rec["exif_orientation"] = im.getexif().get(274) or ""
                rec["source_icc_bytes"] = len(im.info.get("icc_profile") or b"")
        else:
            rec["preview_method"] = "pillow_direct_fallback"
            with Image.open(p) as im:
                im.load()
                rec["direct_format"] = im.format or ""
                rec["direct_size"] = "%dx%d" % im.size
                rec["source_icc_bytes"] = len(im.info.get("icc_profile") or b"")

        for kind, limit in (("thumb", 360), ("full", 2560)):
            t0 = time.perf_counter()
            data = preview.render(p, limit, 90)
            elapsed = (time.perf_counter() - t0) * 1000
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                rec[kind + "_size"] = "%dx%d" % im.size
                rec[kind + "_bytes"] = len(data)
                rec[kind + "_icc_bytes"] = len(im.info.get("icc_profile") or b"")
                if kind == "thumb":
                    rec["thumb_stddev"] = round(ImageStat.Stat(im.convert("L")).stddev[0], 1)
            rec["notes"] = ("; ".join(x for x in [rec["notes"], "%s %.1fms" % (kind, elapsed)] if x))
        if rec["preview_method"] == "pillow_direct_fallback":
            rec["notes"] = "no usable embedded JPEG; Pillow direct TIFF preview fallback; " + rec["notes"]
        if max(map(int, rec["full_size"].split("x"))) < 1000:
            rec["notes"] += "; low-resolution source preview"
        rec["status"] = "ok"
    except Exception as exc:  # noqa: BLE001 - report one bad file, keep auditing
        rec["status"] = "error"
        rec["error"] = "%s: %s" % (type(exc).__name__, exc)
        rec["trace"] = traceback.format_exc(limit=4)
    return rec


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True, help="sample library root (with optional _manifest.csv)")
    ap.add_argument("--csv", help="write per-file CSV here")
    ap.add_argument("--json", help="write full JSON result here")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--no-scan", action="store_true", help="skip recursive-scan coverage check")
    args = ap.parse_args()
    root = os.path.abspath(args.root)
    if not os.path.isdir(root):
        ap.error("root not found: %s" % root)
    manifest = load_manifest(root)
    server.cfg.exts = preview.RAW_EXTS
    scanned = sorted(os.path.relpath(e.path, root).replace("\\", "/")
                     for e in server.iter_images(root, 6))
    if not args.no_scan:
        missing = sorted(set(manifest) - set(scanned))
        print("recursive scan: %d files; manifest: %d; not scanned (manifest or _.part): %d"
              % (len(scanned), len(manifest), len(missing)))
        for rel in missing[:20]:
            print("  not scanned:", rel)
    if not scanned:
        ap.error("no RAW files found (is Pillow installed? check extensions)")
    t0 = time.time()
    results = [None] * len(scanned)
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futs = {pool.submit(audit_one, root, rel, manifest.get(rel)): i
                for i, rel in enumerate(scanned)}
        for done, fut in enumerate(as_completed(futs), 1):
            results[futs[fut]] = fut.result()
            if done % 40 == 0 or done == len(scanned):
                print("audited %d/%d  (%.1fs)" % (done, len(scanned), time.time() - t0), flush=True)
    ok = [r for r in results if r["status"] == "ok"]
    bad = [r for r in results if r["status"] != "ok"]
    methods = {}
    for r in ok:
        methods[r["preview_method"]] = methods.get(r["preview_method"], 0) + 1
    print("result: ok=%d error=%d; methods=%s; elapsed=%.1fs"
          % (len(ok), len(bad), methods, time.time() - t0))
    for r in bad:
        print("FAIL", r["relative_path"], "|", r["error"])
    if args.csv:
        with open(args.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(results)
        print("CSV:", os.path.abspath(args.csv))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
        print("JSON:", os.path.abspath(args.json))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
