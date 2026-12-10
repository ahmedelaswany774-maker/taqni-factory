#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوابة الصمت — ES-029 / تامر. أى ماستر شورتس يمرّ منها قبل النشر.

بيقيس أطول صمت فى مسار الصوت الفعلى للماستر (مش فى السكريبت) وبيقول PASS/FAIL.
الحد: ٠٫٥٠ ثانية. الهدف بعد الإصلاح: ≤ ٠٫٣٠ ثانية عند التحوّل بين الكروت.

  python3 qa_master.py master.mp4 [--limit 0.5]
"""
import json, re, subprocess, sys, argparse, os

DB = "-45dB"
MIN = 0.10


def dur(p):
    o = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", p]).decode().strip()
    return float(o)


def silences(path, db=DB, mn=MIN):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af",
                        f"silencedetect=noise={db}:d={mn}", "-f", "null", "-"],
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
    return [(a, b) for a, b in out if b - a >= mn]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("master")
    ap.add_argument("--limit", type=float, default=0.50)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    if not os.path.exists(a.master):
        sys.exit("مفيش ملف: " + a.master)
    s = silences(a.master)
    longest = max((b - a0 for a0, b in s), default=0.0)
    head = s[0][1] if s and s[0][0] <= 0.02 else 0.0
    res = {"master": os.path.basename(a.master), "duration": round(dur(a.master), 2),
           "longest_silence": round(longest, 3), "leading_silence": round(head, 3),
           "silences_over_0_3": [round(b - a0, 3) for a0, b in s if b - a0 > 0.30],
           "limit": a.limit, "verdict": "PASS" if longest <= a.limit else "FAIL"}
    print(json.dumps(res, ensure_ascii=False) if a.json else
          "%s  أطول صمت %.2fs · صمت البداية %.2fs · %d صمت فوق ٠٫٣٠ · الحد %.2f"
          % (res["verdict"], longest, head, len(res["silences_over_0_3"]), a.limit))
    return 0 if res["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
