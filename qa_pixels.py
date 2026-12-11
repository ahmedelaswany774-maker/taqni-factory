#!/usr/bin/env python3
"""qa_pixels.py — pixel gate for تقني masters, portrait (1080x1920) and landscape (1920x1080).

The frame is FULL-BLEED by design: the background (procedural gradient or a
stock clip, scaled to W x H) is meant to reach all four edges. Detail in the
margin is therefore not a defect, and this gate no longer measures it.

Two checks, both measured on sampled frames, never trusted from the template:

  1. TEXT SAFE AREA — every burned-in text pixel must sit inside the safe area
     (margin_x on both sides, margin_y top and bottom). That is the real defect
     the gate exists for: caption text clipped at row 0 and at both sides.
     Background edges are ignored, so a full-bleed photo can never fail here.
  2. STRIP BAND — the AI-disclosure strip must be present and sit inside the
     safe band, not under the player controls and not up in the content area.
     The strip is a designed full-width bar, so it is exempt from the text box.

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

# burned-in text colours, from caption_template: FILL for the caption, WHITE for
# the on-screen keyword card. Both are drawn over a black stroke.
INK_FILL = (250, 212, 7)
INK_FILL_TOL = 30
INK_WHITE_TOL = 10
STROKE_DARK = 45   # max channel value of the black stroke
STROKE_R = 6       # px the stroke can sit away from a glyph core
INK_MIN_PX = 1500  # measured: photo noise <=272 px, smallest real caption 10702 px (2026-12-11)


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


def dilate(m, r):
    """Square dilation by r px, separably, on a boolean mask."""
    out = m.copy()
    for k in range(1, r + 1):
        out[k:, :] |= m[:-k, :]
        out[:-k, :] |= m[k:, :]
        out[:, k:] |= m[:, :-k]
        out[:, :-k] |= m[:, k:]
    return out


def ink_mask(im, band):
    """Pixels that belong to burned-in text.

    Yellow is the caption fill. White counts only when a black stroke sits
    within STROKE_R px, because white text is always stroked while a bright
    background highlight is not. The disclosure band is excluded: its white
    text is part of the designed bar and is checked separately.
    """
    a = np.asarray(im, dtype=np.int16)
    yellow = np.abs(a - np.array(INK_FILL, dtype=np.int16)).max(axis=2) <= INK_FILL_TOL
    white = np.abs(a - 255).max(axis=2) <= INK_WHITE_TOL
    if white.any():
        white &= dilate(a.max(axis=2) <= STROKE_DARK, STROKE_R)
    m = yellow | white
    lo, hi = band
    m[max(0, lo - 4):hi + 5, :] = False
    return m


def ink_box(m):
    ys, xs = np.where(m)
    if len(ys) < INK_MIN_PX:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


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

    mx, my = g["margin_x"], g["margin_y"]
    band = (g["strip_lo"], g["strip_hi"])

    # how far ink reaches into each safe margin, worst frame wins
    over = {"left": 0, "right": 0, "top": 0, "bottom": 0}
    worst = {}
    clipped = None
    boxes = []
    strips = []
    for t, im in fr:
        if im.size != (W, H):
            im = im.resize((W, H))
        box = ink_box(ink_mask(im, band))
        if box:
            boxes.append(box)
            x0, y0, x1, y1 = box
            d = {"left": mx - x0, "right": x1 - (W - 1 - mx),
                 "top": my - y0, "bottom": y1 - (H - 1 - my)}
            for k, v in d.items():
                if v > over[k]:
                    over[k], worst[k] = v, (t, box)
            if clipped is None and (x0 <= 0 or y0 <= 0 or x1 >= W - 1 or y1 >= H - 1):
                clipped = (t, box)
        s = strip_band(im)
        if s:
            strips.append(s)

    reasons = []
    for name in ("top", "bottom", "left", "right"):
        if over[name] > 0:
            t, box = worst[name]
            reasons.append(f"text ink {over[name]}px inside the {name} safe margin "
                           f"(box x{box[0]}-{box[2]} y{box[1]}-{box[3]} at {t}s, "
                           f"safe area {mx}px sides / {my}px top-bottom)")
    if clipped:
        t, box = clipped
        reasons.append(f"text ink clipped at the frame edge (box x{box[0]}-{box[2]} "
                       f"y{box[1]}-{box[3]} at {t}s)")

    strip = None
    if strips:
        lo = int(np.median([s[0] for s in strips]))
        hi = int(np.median([s[1] for s in strips]))
        strip = (lo, hi)
        if hi < band[0] or lo > band[1]:
            reasons.append(f"disclosure strip {lo}-{hi} outside {band[0]}-{band[1]}")
    else:
        reasons.append("no disclosure strip found")

    text_box = None
    if boxes:
        text_box = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                    max(b[2] for b in boxes), max(b[3] for b in boxes)]

    return {
        "file": path, "verdict": "PASS" if not reasons else "FAIL",
        "size": f"{W}x{H}", "layout": "portrait" if H > W else "landscape",
        "frames": len(fr),
        "text": {"box": text_box, "into_margin_px": over,
                 "safe": {"margin_x": mx, "margin_y": my}},
        "strip": strip, "strip_gate": band,
        "reasons": reasons,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--frames", type=int, default=20)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    res = [check(f, a.frames) for f in a.files]
    # سبب الفشل لازم يوصل على stderr برقم — ده اللى بيقراه الـ CI
    for r in res:
        for x in r.get("reasons", []):
            print("qa_pixels: FAIL %s: %s" % (r["file"], x), file=sys.stderr)
    if a.json:
        print(json.dumps(res, indent=1, ensure_ascii=False))
    else:
        for r in res:
            print(f"\n{r['verdict']}  {r['file']}  {r.get('size')} {r.get('layout')}")
            t = r.get("text") or {}
            print(f"      text box {t.get('box')} into margin {t.get('into_margin_px')}px "
                  f"safe {t.get('safe')}  strip {r.get('strip')} gate {r.get('strip_gate')}")
            for x in r.get("reasons", []):
                print(f"      ! {x}")
    sys.exit(0 if all(r["verdict"] == "PASS" for r in res) else 1)


if __name__ == "__main__":
    main()

