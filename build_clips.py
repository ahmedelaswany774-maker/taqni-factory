#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بناء مكتبة مقاطع الستوك اللى `footage_bg()` فى tech_bot.py بيقراها — ES-029 / تامر.

المشكلة اللى بتحل: `footage_bg()` بيقرا `clips/manifest.json`، والريبو مفيهوش
الفولدر ده ولا خطوة بتبنيه، فكل رندر بيقع على الخلفية الهندسية المرسومة بالكود.

بيشتغل بـ Pexels Videos API (مجانى، ترخيص تجارى، من غير attribution إلزامى).
المفتاح من `PEXELS_API_KEY` (نفس السر اللى الـworkflow بيمرّره أصلاً).

الاستخدام:
  PEXELS_API_KEY=... python3 build_clips.py [--per-keyword 3] [--max-mb 12] [--dry-run]

بينزّل لكل كلمة مقطع أو أكتر عمودى (portrait) قدر الإمكان، ويحفظ:
  clips/<keyword>/<video_id>.mp4
  clips/manifest.json        {"<keyword>": ["<file>", ...], ...}

آمن يتشغل أكتر من مرة: بيتخطى الملفات الموجودة، ومش بيمسح مكتبة موجودة.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CLIPDIR = os.path.join(HERE, "clips")
MANIFEST = os.path.join(CLIPDIR, "manifest.json")
API = "https://api.pexels.com/videos/search"

# الكلمات دى هى اللى Gemini بيختار منها فى make_script().
# مكتوبة بنية استبعاد الوشوش من الأول: أجهزة/كابلات/شاشات/إيدين بتشتغل — مش ناس.
KEYWORDS = [
    "wifi router close up", "smartphone screen close up", "battery charger close up",
    "laptop keyboard close up", "computer code screen", "server room lights",
    "usb cable close up", "network cable switch", "circuit board macro",
    "power bank close up", "smart watch close up", "headphones close up",
    "hands typing keyboard", "hands fixing computer", "screen close up technology",
    "data center corridor", "router blinking lights", "phone charging cable",
    "wifi signal antenna", "motherboard macro",
]

# كلمات لو ظهرت فى صفحة المقطع = استبعاد (وش/بورتريه/ماركة)
BLOCK_WORDS = ("portrait", "face", "woman", "man ", "people", "person", "model", "girl", "boy",
               "apple", "samsung", "iphone", "google", "microsoft", "huawei", "xiaomi")


def api_get(url, key):
    req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "elaswany-studios/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def pick_file(video, max_bytes):
    """أفضل ملف: عمودى لو موجود، أقرب لدقة 1080، وتحت حد الحجم."""
    files = [f for f in video.get("video_files", []) if (f.get("height") or 0) >= 720]
    files = [f for f in files if (f.get("width") or 0) <= (f.get("height") or 0) * 1.2]  # مش عريض
    files = [f for f in files if (f.get("width") or 0) * (f.get("height") or 0) <= max_bytes]
    if not files:
        return None
    files.sort(key=lambda f: abs((f.get("height") or 0) - 1920))
    return files[0]


def download(url, path):
    tmp = path + ".part"
    with urllib.request.urlopen(url, timeout=180) as r, open(tmp, "wb") as out:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
    d = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", tmp]).decode().strip()
    if not d or float(d) < 2.0:
        os.remove(tmp)
        raise ValueError("مقطع أقصر من ثانيتين")
    os.replace(tmp, path)


def contact_sheet(manifest, outdir, cols=5, rows=4, thumb_w=300):
    """شيت مراجعة: شبكة أفيشات ٥×٤ مع اسم الملف تحت كل واحد. بيرجّع مسارات الصفحات."""
    from PIL import Image, ImageDraw
    entries = [(kw, e) for kw, lst in manifest.items() for e in lst if isinstance(e, dict)]
    per = cols * rows
    thumb_h = int(thumb_w * 16 / 9)
    pad, label_h = 10, 22
    cell_w, cell_h = thumb_w + pad * 2, thumb_h + label_h + pad * 2
    pages = []
    for page in range(0, max(1, (len(entries) + per - 1) // per)):
        chunk = entries[page * per:(page + 1) * per]
        img = Image.new("RGB", (cols * cell_w, rows * cell_h), (24, 24, 28))
        d = ImageDraw.Draw(img)
        for i, (kw, e) in enumerate(chunk):
            src = os.path.join(CLIPDIR, e["file"])
            if not os.path.exists(src):
                continue
            try:
                D = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                                   "-of", "csv=p=0", src]).strip())
                frame = os.path.join(outdir, ".thumb.png")
                subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", "%.2f" % (D * 0.3),
                                       "-i", src, "-frames:v", "1", "-vf",
                                       "scale=%d:%d:force_original_aspect_ratio=increase,crop=%d:%d"
                                       % (thumb_w, thumb_h, thumb_w, thumb_h), frame])
                th = Image.open(frame).convert("RGB")
            except Exception as ex:
                print("! thumb", e["file"], ex)
                continue
            cx, cy = (i % cols) * cell_w + pad, (i // cols) * cell_h + pad
            img.paste(th, (cx, cy))
            name = os.path.basename(e["file"])
            d.text((cx + 2, cy + thumb_h + 4), f"{name}  [{kw}]", fill=(235, 235, 235))
        path = os.path.join(outdir, f"clips_contact_sheet_{page + 1}.png")
        img.save(path)
        pages.append(path)
        print("sheet:", path, len(chunk), "مقطع")
    return pages


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-keyword", type=int, default=3)
    ap.add_argument("--max-mb", type=float, default=12.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sheet", metavar="OUTDIR", help="اعمل contact sheet للمراجعة فى الفولدر ده")
    args = ap.parse_args()

    key = os.getenv("PEXELS_API_KEY", "").strip()
    if not key:
        sys.exit("مفيش PEXELS_API_KEY — مش هينفع أبنى المكتبة من غيره.")
    max_bytes = int(args.max_mb * 1024 * 1024)

    os.makedirs(CLIPDIR, exist_ok=True)
    manifest = {}
    if os.path.exists(MANIFEST):
        manifest = json.load(open(MANIFEST, encoding="utf-8"))

    added = skipped = failed = 0
    for kw in KEYWORDS:
        folder = os.path.join(CLIPDIR, kw.replace(" ", "_"))
        os.makedirs(folder, exist_ok=True)
        have = [h for h in manifest.get(kw, []) if not isinstance(h, str) or h.endswith(".mp4")]
        need = args.per_keyword - len(have)
        if need <= 0:
            continue
        q = urllib.parse.urlencode({"query": kw, "orientation": "portrait", "per_page": 15, "size": "medium"})
        try:
            data = api_get(API + "?" + q, key)
        except Exception as e:
            print(f"! {kw}: فشل البحث ({e})")
            failed += 1
            continue
        for v in data.get("videos", []):
            if need <= 0:
                break
            name = f"pexels-{v['id']}.mp4"
            if any((h if isinstance(h, str) else h.get("file", "")).endswith(name) for h in have):
                continue
            page = (v.get("url") or "").lower()
            if any(b in page for b in BLOCK_WORDS):
                print(f"  - استبعاد (وش/ماركة): {v.get('url')}")
                continue
            f = pick_file(v, max_bytes)
            if not f:
                continue
            rel = os.path.join(kw.replace(" ", "_"), name)
            path = os.path.join(CLIPDIR, rel)
            if args.dry_run:
                print(f"  (dry) {kw} <- {v['id']} {f.get('width')}x{f.get('height')}")
                need -= 1
                skipped += 1
                continue
            try:
                download(f["link"], path)
            except Exception as e:
                print(f"! {kw}/{v['id']}: {e}")
                failed += 1
                continue
            have.append({"file": rel,
                         "source_url": v.get("url"),
                         "license": "Pexels License (https://www.pexels.com/license/)",
                         "author": (v.get("user") or {}).get("name"),
                         "downloaded_at": datetime.datetime.now(datetime.timezone.utc)
                                           .strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "pexels_id": v.get("id")})
            manifest[kw] = have
            added += 1
            need -= 1
            print(f"+ {kw} <- {rel} ({os.path.getsize(path)//1024} KB)")
        json.dump(manifest, open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    json.dump(manifest, open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if args.sheet:
        os.makedirs(args.sheet, exist_ok=True)
        contact_sheet(manifest, args.sheet)
    total = sum(len(v) for v in manifest.values())
    print(f"# مكتبة: {total} مقطع فى {len(manifest)} كلمة | مضاف {added} · متخطى {skipped} · فشل {failed}")
    return 0 if total else 1


if __name__ == "__main__":
    raise SystemExit(main())
