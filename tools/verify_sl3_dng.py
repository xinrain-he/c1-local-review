#!/usr/bin/env python3
"""Read-only SL3 DNG regression for CLReview's embedded vs cache paths.

Reads a folder such as D:\\Desktop\\test\\SL3 (read-only; no files are changed
there), copies the 9 unique DNGs into a private folder with no CaptureOne/
proxy and no C1 JPG, then checks:

  * embedded_jpeg gets the 9520x6336 camera JPEG (7060 = 9,048,865 bytes);
  * raw orientation 8 is applied exactly once -> full-size 6336x9520;
  * render(1200) is 799x1200, ICC 0, and brightness is unchanged (no +1 EV);
  * metadata matches the SL3 reference values / the C1 JPG's projected EXIF;
  * the original folder in cache mode uses a .cop (ICC 536), whereas the
    isolated folder falls back to the same embedded JPEG path (ICC 0).

The sample files are not part of the repository. Pass --samples explicitly
or supply the default Desktop path. Exit code is non-zero on any mismatch.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageStat, ExifTags

PROJ = Path(__file__).resolve().parents[1]
if str(PROJ) not in sys.path:
    sys.path.insert(0, str(PROJ))
import preview

EXPECTED_7060 = {
    "make": "LEICA CAMERA AG",
    "model": "LEICA SL3",
    "iso": 200,
    "shutter_s": 0.008,
    "aperture": 5.6,
    "focal_mm": 78.0,
    "lens": "VARIO-ELMARIT-SL 1:2.8-4/24-90 ASPH.",
    "taken_at": "2026-12-27T12:04:18",
    "orientation": 8,
}


def dedupe_stem(stem: str) -> str:
    """202612077060(1) -> 202612077060; leave 202612077574-1 alone."""
    return re.sub(r"\(\d+\)$", "", stem)


def unique_dngs(folder: Path):
    groups = {}
    for p in folder.rglob("*"):
        if p.is_file() and p.suffix.lower() == ".dng":
            groups.setdefault(dedupe_stem(p.stem), []).append(p)
    chosen = []
    for key in sorted(groups):
        arr = sorted(groups[key], key=lambda p: (p.stem != key, p.name))
        chosen.append(arr[0])
    return chosen, {k: [p.name for p in v] for k, v in groups.items()}


def jpeg_info(blob: bytes):
    with Image.open(io.BytesIO(blob)) as im:
        return {
            "size": list(im.size),
            "mode": im.mode,
            "format": im.format,
            "icc_len": len(im.info.get("icc_profile") or b""),
            "exif_orientation": im.getexif().get(274),
        }


def c1_jpg_meta(path: Path):
    with Image.open(path) as im:
        ex = im.getexif()
        sub = ex.get_ifd(ExifTags.IFD.Exif)
        iso = sub.get(ExifTags.Base.ISOSpeedRatings)
        if isinstance(iso, (tuple, list)):
            iso = iso[0] if iso else None
        dt = sub.get(ExifTags.Base.DateTimeOriginal)
        return {
            "make": ex.get(ExifTags.Base.Make),
            "model": ex.get(ExifTags.Base.Model),
            "iso": int(iso) if iso else None,
            "shutter_s": float(sub.get(ExifTags.Base.ExposureTime))
            if sub.get(ExifTags.Base.ExposureTime) else None,
            "aperture": float(sub.get(ExifTags.Base.FNumber))
            if sub.get(ExifTags.Base.FNumber) else None,
            "focal_mm": float(sub.get(ExifTags.Base.FocalLength))
            if sub.get(ExifTags.Base.FocalLength) else None,
            "taken_at": dt.replace(":", "-", 2).replace(" ", "T") if dt else None,
            "lens_jpg": sub.get(ExifTags.Base.LensModel),
        }


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--samples", default=r"D:\Desktop\test\SL3",
                    help="read-only folder containing the SL3 DNGs and CaptureOne/C1 JPGs")
    ap.add_argument("--work-dir", default=None,
                    help="optional folder for the isolated DNG copies (default: a temp folder)")
    ap.add_argument("--report", default=None, help="write detailed JSON here")
    args = ap.parse_args()

    samples = Path(args.samples).resolve()
    if not samples.is_dir():
        ap.error("sample folder not found: %s" % samples)
    files, groups = unique_dngs(samples)
    if len(files) != 9:
        raise AssertionError("expected 9 unique DNGs, got %d: %s" % (len(files), [p.name for p in files]))

    if args.work_dir:
        work = Path(args.work_dir).resolve()
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True)
        tmp_ctx = None
    else:
        tmp_ctx = tempfile.TemporaryDirectory(prefix="clreview-sl3-")
        work = Path(tmp_ctx.name)
        (work / "dng").mkdir()
        work = work / "dng"

    try:
        for p in files:
            shutil.copy2(p, work / p.name)
        assert not any(work.rglob("*.jpg"))
        assert not (work / "CaptureOne").exists()
        print("sample dir : %s" % samples)
        dup_groups = [v for v in groups.values() if len(v) > 1]
        print("unique DNG : %d (duplicate groups: %d, identical-name copies: %d)" % (
            len(files), len(dup_groups), sum(len(v) - 1 for v in dup_groups)))
        print("isolated   : %s (no CaptureOne, no JPG)" % work)

        # Embedded path: camera JPEG, no exposure/ICC changes.
        preview.set_preview_mode("embedded")
        preview._blob_cache.clear()
        rows = []
        for p in sorted(work.glob("*.dng")):
            blob = preview.embedded_jpeg(str(p))
            assert blob, "embedded_jpeg returned None: %s" % p.name
            info = jpeg_info(blob)
            assert info["size"] == [9520, 6336], (p.name, info)
            assert info["mode"] == "RGB" and info["format"] == "JPEG", (p.name, info)
            assert info["icc_len"] == 0, (p.name, info)
            assert preview.embedded_jpeg(str(p)) == blob  # stable extraction
            assert preview.raw_orientation(str(p)) == 8, p.name
            assert preview.orientation_for(str(p)) == 8, p.name

            meta = preview.raw_metadata(str(p))
            assert meta["make"] == "LEICA CAMERA AG", (p.name, meta)
            assert meta["model"] == "LEICA SL3", (p.name, meta)
            assert meta["iso"] == 200, (p.name, meta)
            assert meta["shutter_s"] == 0.008, (p.name, meta)
            assert meta["aperture"] == 5.6, (p.name, meta)
            assert meta["focal_mm"] and 24 <= meta["focal_mm"] <= 90, (p.name, meta)
            assert meta["lens"] == EXPECTED_7060["lens"], (p.name, meta)
            assert meta["orientation"] == 8, (p.name, meta)
            assert meta["taken_at"] and "T" in meta["taken_at"], (p.name, meta)
            if p.stem == "202612077060":
                assert meta == EXPECTED_7060, (p.name, meta)
                assert len(blob) == 9_048_865, len(blob)

            # Full size is rotated once: 9520x6336 -> 6336x9520.
            with preview.open_image(str(p), target=None) as im:
                assert list(im.size) == [6336, 9520], (p.name, im.size)
                assert im.mode == "RGB" and not im.info.get("icc_profile"), p.name

            # The render uses a half-size JPEG draft (3168x4760), then orientation.
            rendered = preview.render(str(p), 1200)
            ri = jpeg_info(rendered)
            assert ri["size"] == [799, 1200], (p.name, ri)
            assert ri["icc_len"] == 0, (p.name, ri)

            # Guard against accidentally applying a self-decode +1 EV look.
            with preview.open_image(str(p), target=1200) as src:
                src_stat = src.copy()
                src_stat.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
                mean_src = ImageStat.Stat(src_stat.convert("L")).mean[0]
            with Image.open(io.BytesIO(rendered)) as rim:
                mean_out = ImageStat.Stat(rim.convert("L")).mean[0]
            assert abs(mean_src - mean_out) < 0.5, (p.name, mean_src, mean_out)

            jpg = samples / (p.stem + ".jpg")
            jm = c1_jpg_meta(jpg) if jpg.exists() else None
            if jm:
                for k in ("make", "model", "iso", "shutter_s", "aperture",
                          "focal_mm", "taken_at"):
                    assert meta[k] == jm[k], (p.name, k, meta[k], jm[k])

            row = {
                "file": p.name, "embedded_bytes": len(blob), "embedded": info,
                "orientation_raw": preview.raw_orientation(str(p)),
                "orientation_for": preview.orientation_for(str(p)),
                "full_oriented": [6336, 9520], "render1200": ri,
                "mean_src": round(mean_src, 4), "mean_out": round(mean_out, 4),
                "meta": meta, "c1_jpg": jm,
            }
            rows.append(row)
            print("OK %-24s emb=%-8d %s ori=8 full=6336x9520 render=799x1200 ICC0 f=%s t=%s mean=%.3f/%.3f" % (
                p.name, len(blob), "x".join(map(str, info["size"])), meta["focal_mm"],
                meta["taken_at"], mean_src, mean_out))

        # Original sample: cache must select the C1 proxy (ICC 536).
        preview.set_preview_mode("cache")
        preview._blob_cache.clear()
        cop_hits = []
        for p in files:
            cop = preview.find_cop(str(p))
            assert cop and cop.endswith(".dng.cop"), (p.name, cop)
            cop_hits.append(cop)
        p0 = sorted(work.glob("*.dng"))[0]
        orig0 = samples / p0.name
        cop0 = preview.find_cop(str(orig0))
        with Image.open(cop0) as cim:
            cop_size = list(cim.size)
            cop_icc = len(cim.info.get("icc_profile") or b"")
        cache_render = jpeg_info(preview.render(str(orig0), 1200))
        assert cache_render["size"] == [799, 1200], cache_render
        assert cache_render["icc_len"] == 536, cache_render
        assert cop_size == [2560, 1704] and cop_icc == 536, (cop_size, cop_icc)
        print("CACHE_ORIGINAL cop=%s proxy=%s ICC=%d render=%s ICC=%d" % (
            Path(cop0).name, "x".join(map(str, cop_size)), cop_icc,
            "x".join(map(str, cache_render["size"])), cache_render["icc_len"]))

        # Isolated folder: cache has no proxy and falls back byte-identically.
        preview.set_preview_mode("embedded")
        embedded_render = preview.render(str(p0), 1200)
        preview.set_preview_mode("cache")
        assert preview.find_cop(str(p0)) is None
        assert preview.render(str(p0), 1200) == embedded_render
        iso_cache = jpeg_info(embedded_render)
        print("CACHE_ISOLATED no .cop -> embedded render byte-identical, ICC=%d" % iso_cache["icc_len"])

        report = {"ok": True, "samples": str(samples), "isolated": str(work),
                  "unique_count": len(files), "rows": rows,
                  "cache_original": {"cop": cop0, "proxy_size": cop_size,
                                     "proxy_icc": cop_icc, "render": cache_render},
                  "cache_isolated": {"cop": None, "same_bytes_as_embedded": True,
                                     "render": iso_cache}}
        if args.report:
            Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
            print("report:", Path(args.report).resolve())
        print("PASS: 9/9 SL3 DNG embedded path correct; no +1 EV applied to embedded/C1 JPEG.")
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    main()
