#!/usr/bin/env python3
"""qa_pixels.py — pixel gate for تقني masters, portrait (1080x1920) and landscape (1920x1080).

Two checks, both measured on sampled frames, never trusted from the template:

  1. EDGE BLEED  — no sharp content inside the frame margin.
     The old defect: caption text clipped at row 0 and at both sides.
     A blurred background has almost no gradient at the border, so any
     gradient there is overlay content that ran off the frame.
  2. STRIP BAND  — the AI-disclosure strip must sit inside the safe band,
     not under the player controls and not up in the content area.

Usage:
    python3 qa_pixels.py file.mp4
    python3 qa_pixels.py --frames 30 --json file.mp4
"""
import argparse
import json
import subprocess
import sys

import numpy as np
from PIL import Image

# gate numbers per layout, measured on the frame
PORTRAIT = {
    "text_top_min": 115, "text_bottom_max": 1845,
    "strip_lo": 1344, "strip_hi": 1536,
    "margin_x": 58, "margin_y": 60,
}
LANDSCAPE = {
    # 16:9 YouTube player: controls occupy the bottom ~130px on hover,
    # title/avatar overlay the top ~90px. Keep overlay text clear of both.
    "text_top_min": 60, "text_bottom_max": 960,
    "strip_lo": 760, "strip_hi": 960,
    "margin_x": 58, "margin_y": 60,
}

GRAD = 40          # luma step that counts as a hard edge
BLEED_MAX = 0.004  # share of the margin band allowed to carry hard edges


def frames(path, n):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=width,height,codec_type",
                        "-of", "json", path], capture_output=True, text=True)
    info = json.loads(r.stdout)
    dur = float(info["format"]["duration"])
    vs = next(s for s in info["streams"] if s.get("codec_type") == "video")
    W, H = vs["width"], vs["height"]
    out = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path,
                            "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True)
        if p.stdout:
            out.append((round(t, 2), Image.open(__import__("io").BytesIO(p.stdout)).convert("RGB")))
    return W, H, out


def luma(im):
    a = np.asarray(im, dtype=np.float32)
    return 0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]


def edge_mask(y):
    gx = np.abs(np.diff(y, axis=1))
    gy = np.abs(np.diff(y, axis=0))
    m = np.zeros_like(y)
    m[:, :-1] = np.maximum(m[:, :-1], gx)
    m[:-1, :] = np.maximum(m[:-1, :], gy)
    return m > GRAD


def strip_band(im):
    """Find the disclosure bar: a solid full-width band whose colour differs
    from the frame background below it."""
    a = np.asarray(im, dtype=np.int16)
    H, W, _ = a.shape
    med = np.array([np.median(a[y], axis=0) for y in range(H)])   # H x 3
    uni = np.array([np.all(np.abs(a[y] - med[y]) <= 14, axis=1).mean()
                    for y in range(H)])
    trans = np.zeros(H, bool)
    for y in range(2, H):
        trans[y] = np.abs(med[y] - med[y - 2]).max() > 15
    y0 = int(H * 0.55)
    runs, cur = [], []
    for y in range(y0, H):
        if uni[y] >= 0.80 and not trans[y]:
            cur.append(y)
        elif cur:
            runs.append(cur); cur = []
    if cur:
        runs.append(cur)
    runs = [r for r in runs if len(r) >= 15]
    if not runs:
        return None
    back = np.median(med[H - 30:H], axis=0)
    best, bestd = None, 0.0
    for r in runs:
        c = np.median(med[r[0]:r[-1] + 1], axis=0)
        dist = float(np.linalg.norm(c - back))
        if dist > bestd:
            best, bestd = (r[0], r[-1]), dist
    return best if bestd >= 18 else None


def check(path, n=20):
    W, H, fr = frames(path, n)
    if not fr:
        return {"file": path, "verdict": "FAIL", "reasons": ["could not extract frames"]}
    g = dict(PORTRAIT if H > W else LANDSCAPE)
    # gate numbers are quoted for the delivery frame; scale if the master differs
    ref_h, ref_w = (1920, 1080) if H > W else (1080, 1920)
    ky, kx = H / ref_h, W / ref_w
    for key in ("text_top_min", "text_bottom_max", "strip_lo", "strip_hi", "margin_y"):
        g[key] = int(round(g[key] * ky))
    g["margin_x"] = int(round(g["margin_x"] * kx))

    top, bot = g["text_top_min"], g["text_bottom_max"]
    left, right = g["margin_x"], W - g["margin_x"]

    bleed_top = bleed_bottom = bleed_left = bleed_right = 0.0
    worst_frame = None
    strips = []
    for t, im in fr:
        if im.size != (W, H):
            im = im.resize((W, H))
        e = edge_mask(luma(im))
        top_band = e[:top, :].mean() if top > 0 else 0
        bot_band = e[bot:, :].mean() if bot < H else 0
        left_band = e[:, :left].mean() if left > 0 else 0
        right_band = e[:, right:].mean() if right < W else 0
        m = max(top_band, bot_band, left_band, right_band)
        if m > max(bleed_top, bleed_bottom, bleed_left, bleed_right):
            worst_frame = (t, top_band, bot_band, left_band, right_band)
        bleed_top = max(bleed_top, top_band)
        bleed_bottom = max(bleed_bottom, bot_band)
        bleed_left = max(bleed_left, left_band)
        bleed_right = max(bleed_right, right_band)
        s = strip_band(im)
        if s:
            strips.append(s)

    reasons = []
    for name, v in (("top", bleed_top), ("bottom", bleed_bottom),
                    ("left", bleed_left), ("right", bleed_right)):
        if v > BLEED_MAX:
            reasons.append(f"content bleeds into the {name} margin ({v*100:.2f}% hard edges)")

    strip = None
    if strips:
        lo = int(np.median([s[0] for s in strips]))
        hi = int(np.median([s[1] for s in strips]))
        strip = (lo, hi)
        if hi < g["strip_lo"] or lo > g["strip_hi"]:
            reasons.append(f"disclosure strip {lo}-{hi} outside {g['strip_lo']}-{g['strip_hi']}")
    else:
        reasons.append("no disclosure strip found")

    return {
        "file": path, "verdict": "PASS" if not reasons else "FAIL",
        "size": f"{W}x{H}", "layout": "portrait" if H > W else "landscape",
        "frames": len(fr),
        "bleed": {k: round(v * 100, 3) for k, v in
                  (("top", bleed_top), ("bottom", bleed_bottom),
                   ("left", bleed_left), ("right", bleed_right))},
        "worst_frame": worst_frame,
        "strip": strip, "strip_gate": (g["strip_lo"], g["strip_hi"]),
        "reasons": reasons,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = [check(f, a.frames) for f in a.files]
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False))
    else:
        for r in res:
            print(f"\n{r['verdict']}  {r['file']}  {r.get('size')} {r.get('layout')}")
            print(f"      bleed% {r.get('bleed')}  strip {r.get('strip')}  gate {r.get('strip_gate')}")
            for x in r.get("reasons", []):
                print(f"      ! {x}")
    sys.exit(0 if all(r["verdict"] == "PASS" for r in res) else 1)


if __name__ == "__main__":
    main()
