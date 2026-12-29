#!/usr/bin/env python3
"""Optional Leica SL3 rawpy self-decode validation against Capture One JPGs.

This is NOT the embedded preview path.  It requires the optional rawpy package
(requirements.txt) and reads the DNG through LibRaw: linear 16-bit sRGB with
camera WB/no auto brightness -> SL3 +1.00 EV / contrast 0.33 pre-map LUT ->
default shoulder/saturation 1.10/sRGB/contrast 1.08 -> 8-bit JPEG.

The samples are read-only; outputs go to --out (default .tmp/sl3-raw-output).
Prints per-file MAE/RGB deltas/Y50 exactly like raw-learning compare_dir.py.
Exit code 1 if mean/worst MAE >= 5.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

PROJ = Path(__file__).resolve().parents[1]
if str(PROJ) not in sys.path:
    sys.path.insert(0, str(PROJ))
import preview


def dedupe_stem(stem):
    return re.sub(r"\(\d+\)$", "", stem)


def unique_dngs(folder):
    groups = {}
    for p in Path(folder).rglob("*"):
        if p.is_file() and p.suffix.lower() == ".dng":
            groups.setdefault(dedupe_stem(p.stem), []).append(p)
    return [sorted(v, key=lambda p: (p.stem != k, p.name))[0] for k, v in sorted(groups.items())]


def luma(a):
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def compare_one(ref_path, ours_path):
    ref = Image.open(ref_path).convert("RGB")
    scale = 512.0 / max(ref.size)
    size = (round(ref.width * scale), round(ref.height * scale))
    A = np.asarray(ref.resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
    B = np.asarray(Image.open(ours_path).convert("RGB").resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
    return (float(np.mean(np.abs(A - B))),
            B.mean(axis=(0, 1)) - A.mean(axis=(0, 1)),
            float(np.median(luma(A))), float(np.median(luma(B))))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--samples", default=r"D:\Desktop\test\SL3\1")
    ap.add_argument("--out", default=str(PROJ / ".tmp" / "sl3-raw-output"))
    ap.add_argument("--max-side", type=int, default=2048)
    ap.add_argument("--quality", type=int, default=95)
    ap.add_argument("--only", default=None, help="one DNG stem for a quick negative-control run")
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    if not preview.raw_decode_available():
        print("rawpy is not installed; run: pip install -r requirements.txt", file=sys.stderr)
        return 2
    samples = Path(args.samples)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    files = unique_dngs(samples)
    if args.only:
        files = [p for p in files if p.stem == args.only]
    if not files:
        print("no DNG files found", file=sys.stderr)
        return 2

    preview.set_preview_mode("raw")
    rows = []
    for p in files:
        t0 = time.perf_counter()
        data = preview.render(str(p), args.max_side, args.quality)
        elapsed = time.perf_counter() - t0
        out_jpg = out / (p.stem + ".jpg")
        out_jpg.write_bytes(data)
        with Image.open(io.BytesIO(data)) as im:
            out_size = list(im.size)
            out_icc = len(im.info.get("icc_profile") or b"")
        ref = samples / (p.stem + ".jpg")
        if not ref.exists():
            print("missing C1 reference for", p.name, file=sys.stderr)
            return 1
        mae, d, ry, oy = compare_one(ref, out_jpg)
        row = {"file": p.name, "seconds": round(elapsed, 2), "out_size": out_size,
               "icc_len": out_icc, "mae": round(mae, 3),
               "dR": round(float(d[0]), 2), "dG": round(float(d[1]), 2),
               "dB": round(float(d[2]), 2), "refY50": round(ry, 1),
               "ourY50": round(oy, 1)}
        rows.append(row)
        print("%-24s MAE=%5.2f dR=%+5.1f dG=%+5.1f dB=%+5.1f refY50=%5.1f ourY50=%5.1f  %.1fs" % (
            p.name, mae, d[0], d[1], d[2], ry, oy, elapsed), flush=True)

    mean_mae = sum(r["mae"] for r in rows) / len(rows)
    worst = max(rows, key=lambda r: r["mae"])
    print("mean MAE=%.2f worst=%s %.2f (n=%d)  auto EV=+0.0000 fixed 0EV" % (
        mean_mae, worst["file"], worst["mae"], len(rows)))
    ok = len(rows) == 9 and mean_mae < 5.0 and worst["mae"] < 5.0
    if args.report:
        Path(args.report).write_text(json.dumps({"rows": rows, "mean_mae": mean_mae,
                                                 "worst": worst, "ok": ok},
                                                ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS" if ok else "FAIL/partial: expected 9 full frames, mean<5, worst<5")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
