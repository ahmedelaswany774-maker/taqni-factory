#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""رندر شورت من صور رسمية — ES-029 / تامر.

المسار التانى: بدل مقاطع الستوك، كل مشهد بيبقى **صورة حقيقية** (سكرين شوت رسمى
أو صورة منتج من press kit). الصورة بتتحط كاملة جوّه الكادر (مش مقصوصة)، والخلفية
حولها نسخة مموّهة منها — عشان مفيش حواف سودة ولا صورة مقطوعة.

القواعد من نفس قالب النص (caption_template): الكارت ٣٣٩، الكابشن فوق شريط الإفصاح،
والشريط ١٣٤٤–١٥٣٦. أى خرق = CaptionError، مفيش فيديو.

الاستخدام:
  python3 build_from_images.py scenes.json [--out out/short.mp4]

scenes.json:
  {"title": "...", "scenes": [{"narration": "...", "image": "/path/pic.png", "on_screen": "الراوتر"},
                              {"narration": "...", "image": "/path/2.png"}]}
كل مشهد: صوت من edge-tts (نفس إعدادات tech_bot) + الصورة + الكابشن.
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys

import edge_tts
from PIL import Image, ImageDraw, ImageFilter

import caption_template as CT

W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "ar-EG-ShakirNeural")
RATE = os.getenv("TTS_RATE", "+5%")
CARD_TOP = 330
CAPTION_TOP = 1120
FONT_PATH = CT.FONT_PATH


def dur(path):
    o = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", path])
    return float(o.strip())


async def tts(text, path):
    com = edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary")
    words = []
    with open(path, "wb") as f:
        async for chunk in com.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                s = chunk["offset"] / 1e7
                words.append((chunk["text"], s, s + chunk["duration"] / 1e7))
    return words



# ---------------------------------------------------------------- silence normalisation
HEAD_PAD = 0.15      # أول كلمة تبدأ فى أول ٠٫١٥ ثانية
TAIL_PAD = 0.15      # المسافة الكلية بين الكروت = HEAD_PAD + TAIL_PAD = ٠٫٣٠ ثانية
MAX_INTERNAL_GAP = 0.30  # أطول وقفة جوه المشهد — edge-tts بيسيب ٠٫٥ ثانية بين الجمل
SIL_DB = "-45dB"
SIL_MIN = 0.05


def _silences(path):
    """يرجّع [(start, end)] لكل صمت أطول من SIL_MIN — من silencedetect نفسه."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af",
                        f"silencedetect=noise={SIL_DB}:d={SIL_MIN}", "-f", "null", "-"],
                       capture_output=True, text=True)
    out, cur = [], None
    for ln in p.stderr.splitlines():
        m = re.search(r"silence_start: (-?[0-9.]+)", ln)
        if m:
            cur = float(m.group(1)); continue
        m = re.search(r"silence_end: ([0-9.]+)", ln)
        if m and cur is not None:
            out.append((cur, float(m.group(1)))); cur = None
    if cur is not None:
        out.append((cur, dur(path)))
    return out


def normalize_audio(src, dst):
    """يقصّ صمت edge-tts الزايد ويضغط الوقفات الداخلية لـMAX_INTERNAL_GAP بالظبط.

    القص بالـatrim + concat عشان الناتج محسوب. يرجّع (dst, lead, internal).
    """
    total = dur(src)
    sil = _silences(src)
    lead = sil[0][1] if sil and sil[0][0] <= 0.02 else 0.0
    tail = total - sil[-1][0] if sil and sil[-1][1] >= total - 0.02 else 0.0
    internal = [(a, b, (b - a) - MAX_INTERNAL_GAP) for a, b in sil
                if a > 0.02 and b < total - 0.02 and (b - a) > MAX_INTERNAL_GAP]
    segs, t = [], lead
    for a, b, _c in internal:
        segs.append((t, a + MAX_INTERNAL_GAP))
        t = b
    segs.append((t, max(t + 0.05, total - tail)))
    n = len(segs)
    fc = ["[0:a]asplit=%d%s" % (n, "".join("[s%d]" % k for k in range(n)))]
    for k, (a, b) in enumerate(segs):
        fc.append("[s%d]atrim=start=%.3f:end=%.3f,asetpts=PTS-STARTPTS[a%d]" % (k, a, b, k))
    fc.append("".join("[a%d]" % k for k in range(n)) + "concat=n=%d:v=0:a=1[cat]" % n)
    fc.append("[cat]aresample=44100,adelay=%d,apad=pad_dur=%.2f[out]" % (int(HEAD_PAD * 1000), TAIL_PAD))
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex", ";".join(fc),
                           "-map", "[out]", "-ac", "1", "-ar", "44100", dst])
    return dst, lead, internal


def shift_words(words, lead, internal):
    out = []
    for w, s0, e0 in words:
        def nt(t):
            v = t - lead
            for a, b, cut in internal:
                if t >= b:
                    v -= cut
                elif a < t < b:
                    v -= max(0.0, t - a - MAX_INTERNAL_GAP)
            return max(0.0, v + HEAD_PAD)
        out.append((w, nt(s0), nt(e0)))
    return out


def fit_image(path, out, blur=26):
    """الصورة كاملة جوّه الكادر + خلفية مموّهة منها. مفيش قص ومفيش تشويه."""
    src = Image.open(path).convert("RGB")
    bg = src.resize((W, H)).filter(ImageFilter.GaussianBlur(blur))
    bg = Image.eval(bg, lambda v: int(v * 0.62))          # غامق شوية عشان النص يبان
    scale = min(W / src.width, H / src.height)
    fg = src.resize((max(1, int(src.width * scale)), max(1, int(src.height * scale))), Image.LANCZOS)
    canvas = bg.copy()
    canvas.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    canvas.save(out)
    return {"src": (src.width, src.height), "drawn": (fg.width, fg.height)}


CAPTION_SIDE = 190       # ١٠٨٠ - 2×190 = ٧٠٠ بكسل عرض للكابشن (قرار الأب: مايتجاوزهاش)
CAPTION_MAX_LINES = 2    # أكتر من سطرين = الكابشن يقرب من شريط الإفصاح


def card_png(text, path, top, size_max, size_min, fill, side_margin=CT.SIDE_MARGIN, max_lines=99):
    ensure_font()
    size, font, spacing, lines, y = CT.fit(text, top=top, bottom_max=CT.BAR_TOP - 14,
                                           side_margin=side_margin,
                                           size_max=size_max, size_min=size_min)
    if len(lines) > max_lines:
        raise CT.CaptionError("النص لف %d سطر (الحد %d) — قصّره: %r"
                              % (len(lines), max_lines, text[:50]))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=fill + (255,), anchor="ma",
               stroke_width=CT.STROKE_W, stroke_fill=(0, 0, 0, 255))
        y += spacing
    img.save(path)
    flat = Image.new("RGB", (W, H), (0, 0, 0))
    flat.paste(img, (0, 0), img)
    CT.check(flat, top=top, bottom_max=CT.BAR_TOP - 14, side_margin=side_margin, fill=fill)
    return {"size": size, "lines": len(lines)}


def ensure_font():
    if not os.path.exists(FONT_PATH):
        raise SystemExit("الخط مش موجود: %s — القالب بيقيس عليه، ممنوع تغييره" % FONT_PATH)


def disclosure_png(path, alpha=190, size=48):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, CT.BAR_TOP, W, CT.BAR_BOT], fill=(8, 8, 12, alpha))
    font = CT._font(size)
    lines = CT.wrap(CT.DISCLOSURE, font, W - 2 * CT.SIDE_MARGIN)
    spacing = int(round(size * 1.2))
    block_h = spacing * len(lines)
    y = CT.BAR_TOP + (CT.BAR_BOT - CT.BAR_TOP - block_h) // 2
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=(255, 255, 255, 255), anchor="ma")
        y += spacing
    img.save(path)


def render(scenes, outdir):
    os.makedirs(outdir, exist_ok=True)
    parts, meta = [], []
    for i, sc in enumerate(scenes):
        img = os.path.join(outdir, f"img{i}.png")
        info = fit_image(sc["image"], img)
        raw = os.path.join(outdir, f"a{i}.mp3")
        words = asyncio.run(tts(sc["narration"], raw))
        audio, lead, internal = normalize_audio(raw, os.path.join(outdir, f"a{i}.wav"))
        words = shift_words(words, lead, internal)
        d = dur(audio)
        layers = []
        if sc.get("on_screen"):
            p = os.path.join(outdir, f"card{i}.png")
            card_png(sc["on_screen"], p, CARD_TOP, 120, 64, CT.WHITE)
            layers.append(p)
        # كابشن: chunks من ٣ كلمات
        chunks, cur = [], []
        for w in words:
            cur.append(w)
            if len(cur) >= 3 or w[0][-1:] in ("،", ".", "؟", "!"):
                chunks.append(cur)
                cur = []
        if cur:
            chunks.append(cur)
        for k, ch in enumerate(chunks):
            p = os.path.join(outdir, f"cap{i}_{k}.png")
            card_png(" ".join(w[0] for w in ch), p, CAPTION_TOP, 104, 54, CT.FILL,
                     side_margin=CAPTION_SIDE, max_lines=CAPTION_MAX_LINES)
            layers.append((p, ch[0][1], (chunks[k + 1][0][1] if k + 1 < len(chunks) else d)))
        dp = os.path.join(outdir, f"disc{i}.png")
        disclosure_png(dp)
        cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", img]
        static = [p for p in layers if isinstance(p, str)]
        timed = [p for p in layers if isinstance(p, tuple)]
        for p in static + [t[0] for t in timed] + [dp]:
            cmd += ["-i", p]
        cmd += ["-i", audio]
        fc, last, n = ["[0:v]setsar=1[bg]"], "bg", 1
        for p in static:
            fc.append(f"[{n}:v]format=rgba[ov{n}]")
            fc.append(f"[{last}][ov{n}]overlay=0:0:format=auto[s{n}]")
            last, n = f"s{n}", n + 1
        for t in timed:
            fc.append(f"[{n}:v]format=rgba[ov{n}]")
            fc.append(f"[{last}][ov{n}]overlay=0:0:format=auto:enable='between(t,{t[1]:.2f},{t[2]:.2f})'[o{n}]")
            last, n = f"o{n}", n + 1
        fc.append(f"[{n}:v]format=rgba[ov{n}]")
        fc.append(f"[{last}][ov{n}]overlay=0:0:format=auto[fin]")
        n += 1
        out = os.path.join(outdir, f"scene{i}.mp4")
        cmd += ["-filter_complex", ";".join(fc), "-map", "[fin]", "-map", f"{n}:a",
                "-t", f"{d:.2f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", out]
        subprocess.check_call(cmd)
        parts.append(out)
        meta.append({"scene": i, "narration": sc["narration"], "image": sc["image"],
                     "image_size": info, "seconds": round(d, 2), "words": len(words)})
        print(f"scene {i}: {d:.1f}s")
    lst = os.path.join(outdir, "list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
    master = os.path.join(outdir, "short.mp4")
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
                           "-c", "copy", master])
    return master, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scenes")
    ap.add_argument("--outdir", default=None)
    args = ap.parse_args()
    spec = json.load(open(args.scenes, encoding="utf-8"))
    outdir = args.outdir or os.path.join(os.path.dirname(os.path.abspath(args.scenes)), "render")
    master, meta = render(spec["scenes"], outdir)
    json.dump({"title": spec.get("title"), "master": os.path.basename(master),
               "seconds": round(dur(master), 2), "voice_engine": f"edge-tts {VOICE} rate={RATE}",
               "scenes": meta}, open(os.path.join(outdir, "short.manifest.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("master:", master, round(dur(master), 1), "s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
