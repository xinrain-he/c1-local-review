#!/usr/bin/env python3
"""Evaluate SL3 raw/embedded fidelity without changing the calibrated baseline.

Scans an SL3 sample tree, keeps only unique DNGs whose metadata model is exactly
LEICA SL3, renders both the default camera-JPEG path and the optional rawpy
self-decode path, then reports:

  * raw vs C1 JPG, when a same-stem .jpg is present (the current calibration);
  * raw vs camera embedded JPEG for every file;
  * embedded vs C1 JPG when both exist.

The samples are read-only.  This tool only measures; it does not fit or edit
any look/LUT/baseline.  Baseline-off experiments remain explicit env overrides
in preview.py (`CLREVIEW_SL3_RAW_EV` / `CLREVIEW_SL3_RAW_CONTRAST`).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image

PROJ = Path(__file__).resolve().parents[1]
if str(PROJ) not in sys.path:
    sys.path.insert(0, str(PROJ))
import preview


def dedupe_stem(stem: str) -> str:
    return re.sub(r"\(\d+\)$", "", stem)


def unique_dngs(root: Path):
    groups = defaultdict(list)
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() == ".dng":
            groups[(p.parent, dedupe_stem(p.stem))].append(p)
    # Prefer a name without an added "(1)" suffix.
    out = []
    for (parent, key), arr in sorted(groups.items(), key=lambda kv: str(kv[0])):
        arr.sort(key=lambda p: (p.stem != key, p.name))
        out.append(arr[0])
    return out, len(groups)


def luma(a):
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def compare_imgs(a, b):
    """Compare two PIL RGB images at the same 512-long-edge metric as compare_dir.py."""
    scale = 512.0 / max(a.size)
    size = (round(a.width * scale), round(a.height * scale))
    A = np.asarray(a.resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
    B = np.asarray(b.resize(size, Image.Resampling.LANCZOS), dtype=np.float32)
    d = B.mean(axis=(0, 1)) - A.mean(axis=(0, 1))
    return {"mae": float(np.mean(np.abs(A - B))),
            "dR": float(d[0]), "dG": float(d[1]), "dB": float(d[2]),
            "refY50": float(np.median(luma(A))),
            "ourY50": float(np.median(luma(B))),
            "ref_size": list(a.size), "our_size": list(b.size)}


def aggregate(rows, key):
    vals = [r[key] for r in rows]
    return {"n": len(vals), "mean": float(np.mean(vals)), "std": float(np.std(vals)),
            "min": float(np.min(vals)), "max": float(np.max(vals))}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--samples", default=r"D:\Desktop\test\SL3")
    ap.add_argument("--out", default=str(PROJ / ".tmp" / "sl3-stability-output"))
    ap.add_argument("--report", default=str(PROJ / ".tmp" / "sl3_stability_metrics.json"))
    ap.add_argument("--max-side", type=int, default=2048)
    ap.add_argument("--quality", type=int, default=95)
    args = ap.parse_args()
    if not preview.raw_decode_available():
        print("rawpy is not installed; run: pip install -r requirements.txt", file=sys.stderr)
        return 2
    root = Path(args.samples)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    dngs, unique_groups = unique_dngs(root)
    sl3, skipped = [], []
    for p in dngs:
        meta = preview.raw_metadata(str(p))
        if (meta.get("model") or "").strip() == "LEICA SL3":
            sl3.append((p, meta))
        else:
            skipped.append({"file": p.name, "model": meta.get("model") or "",
                            "make": meta.get("make") or ""})
    print("DNG unique=%d (groups=%d) SL3=%d skipped=%d" % (
        len(dngs), unique_groups, len(sl3), len(skipped)), flush=True)
    if skipped:
        print("skipped: " + ", ".join("%s[%s]" % (r["file"], r["model"] or "unknown") for r in skipped))

    rows = []
    for p, meta in sl3:
        t0 = time.perf_counter()
        preview.set_preview_mode("raw")
        raw_bytes = preview.render(str(p), args.max_side, args.quality)
        raw_sec = time.perf_counter() - t0
        preview.set_preview_mode("embedded")
        t0 = time.perf_counter()
        emb_bytes = preview.render(str(p), args.max_side, args.quality)
        emb_sec = time.perf_counter() - t0
        raw_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        emb_img = Image.open(io.BytesIO(emb_bytes)).convert("RGB")
        row = {"file": p.name, "dir": p.parent.name, "meta": meta,
               "orientation": preview.orientation_for(str(p)),
               "raw_seconds": round(raw_sec, 2), "embedded_seconds": round(emb_sec, 2),
               "raw_size": list(raw_img.size), "embedded_size": list(emb_img.size),
               "raw_vs_embedded": compare_imgs(emb_img, raw_img)}
        jpg = p.parent / (p.stem + ".jpg")
        if jpg.exists():
            c1 = Image.open(jpg).convert("RGB")
            row["reference"] = "c1_jpg"
            row["raw_vs_c1"] = compare_imgs(c1, raw_img)
            row["embedded_vs_c1"] = compare_imgs(c1, emb_img)
        else:
            row["reference"] = "embedded"
        rows.append(row)
        v = row["raw_vs_embedded"]
        line = "%-18s %-3s ori=%-2s raw=%s emb=%s | raw-vs-emb MAE=%.2f dRGB=%+.1f/%+.1f/%+.1f Y=%0.1f/%0.1f" % (
            p.name, p.parent.name, row["orientation"], raw_img.size, emb_img.size,
            v["mae"], v["dR"], v["dG"], v["dB"], v["refY50"], v["ourY50"])
        if "raw_vs_c1" in row:
            c = row["raw_vs_c1"]
            line += " | raw-vs-C1 MAE=%.2f Y=%0.1f/%0.1f" % (c["mae"], c["refY50"], c["ourY50"])
        print(line, flush=True)

    old = [r for r in rows if "raw_vs_c1" in r]
    new = [r for r in rows if "raw_vs_c1" not in r]
    summary = {
        "unique_groups": unique_groups,
        "dng_unique": len(dngs), "sl3": len(sl3), "skipped_non_sl3": skipped,
        "with_c1": len(old), "embedded_only": len(new),
        "old_raw_vs_c1": {k: aggregate([r["raw_vs_c1"] for r in old], k)
                           for k in ("mae", "dR", "dG", "dB")} if old else None,
        "old_embedded_vs_c1": {k: aggregate([r["embedded_vs_c1"] for r in old], k)
                                for k in ("mae", "dR", "dG", "dB")} if old else None,
        "old_raw_vs_embedded": {k: aggregate([r["raw_vs_embedded"] for r in old], k)
                                for k in ("mae", "dR", "dG", "dB")} if old else None,
        "new_raw_vs_embedded": {k: aggregate([r["raw_vs_embedded"] for r in new], k)
                                for k in ("mae", "dR", "dG", "dB")} if new else None,
        "all_raw_vs_embedded": {k: aggregate([r["raw_vs_embedded"] for r in rows], k)
                                for k in ("mae", "dR", "dG", "dB")},
        "rows": rows,
        "baseline_changed": False,
    }
    if old:
        print("\nOLD  raw vs C1        : mean MAE %.2f, worst %.2f, RGB mean bias %.2f/%.2f/%.2f" % (
            summary["old_raw_vs_c1"]["mae"]["mean"], summary["old_raw_vs_c1"]["mae"]["max"],
            summary["old_raw_vs_c1"]["dR"]["mean"], summary["old_raw_vs_c1"]["dG"]["mean"],
            summary["old_raw_vs_c1"]["dB"]["mean"]))
        print("OLD  embedded vs C1   : mean MAE %.2f" % summary["old_embedded_vs_c1"]["mae"]["mean"])
        print("OLD  raw vs embedded  : mean MAE %.2f" % summary["old_raw_vs_embedded"]["mae"]["mean"])
    if new:
        print("NEW  raw vs embedded  : mean MAE %.2f, worst %.2f" % (
            summary["new_raw_vs_embedded"]["mae"]["mean"], summary["new_raw_vs_embedded"]["mae"]["max"]))
        print("NEW  raw-vs-embedded Y50 delta range: %.1f .. %.1f" % (
            min(r["raw_vs_embedded"]["ourY50"] - r["raw_vs_embedded"]["refY50"] for r in new),
            max(r["raw_vs_embedded"]["ourY50"] - r["raw_vs_embedded"]["refY50"] for r in new)))
    Path(args.report).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("report:", Path(args.report).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
