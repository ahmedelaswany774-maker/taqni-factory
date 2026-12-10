#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تقني — daily upload reconciliation (read-only).

Lists the channel's newest uploads and says which of them the pipeline itself
recorded in history.json. Anything not in the record is printed as UNKNOWN so a
human can look at it. This script only reads: it never uploads, edits or deletes.

Token: YT_TOKEN_JSON (env) if set, else the تقني refresh token in the vault.
Usage:  python3 check_uploads.py [--hours 48] [--limit 10]
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

CHANNEL = "UCn_cJbdVN5L9KDKT8_MxZ8A"  # تقني
VAULT = os.path.expanduser("~/.vault")
TOKEN_ENTRY = "youtube-taqni-refresh-token-ffe23e"
CLIENT_ENTRY = "oauth-client-malaf71-playground-2-file71-youtube-upload-79af1d"
HISTORY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "history.json")


def vault_read(entry, field):
    p = os.path.join(VAULT, entry, field)
    return open(p).read().strip() if os.path.exists(p) else None


def access_token():
    raw = os.getenv("YT_TOKEN_JSON")
    if raw:
        data = json.loads(raw)
        body = urllib.parse.urlencode({
            "client_id": data["client_id"], "client_secret": data["client_secret"],
            "refresh_token": data["refresh_token"], "grant_type": "refresh_token"}).encode()
    else:
        body = urllib.parse.urlencode({
            "client_id": vault_read(CLIENT_ENTRY, "username"),
            "client_secret": vault_read(CLIENT_ENTRY, "password"),
            "refresh_token": vault_read(TOKEN_ENTRY, "password"),
            "grant_type": "refresh_token"}).encode()
    r = urllib.request.urlopen("https://oauth2.googleapis.com/token", data=body, timeout=30)
    return json.load(r)["access_token"]


def api(path, params, tok):
    url = "https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
    return json.load(urllib.request.urlopen(req, timeout=30))


def check_conflicts(tok, uploads, min_gap_hours=2.0, days=8, scan=50):
    """Flag pairs of videos on the same channel whose publish times are closer
    than min_gap_hours. Uses publishAt for scheduled videos (private+publishAt),
    publishedAt otherwise, so a conflict is caught before it happens."""
    ids, nxt = [], None
    while len(ids) < scan:
        pr = {"part": "contentDetails", "playlistId": uploads, "maxResults": 50}
        if nxt:
            pr["pageToken"] = nxt
        r = api("playlistItems", pr, tok)
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]
        nxt = r.get("nextPageToken")
        if not nxt:
            break
    rows = []
    for i in range(0, len(ids), 50):
        for v in api("videos", {"part": "snippet,status", "id": ",".join(ids[i:i + 50])}, tok)["items"]:
            st = v["status"]
            eff = st.get("publishAt") or v["snippet"]["publishedAt"]
            rows.append((datetime.strptime(eff, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc),
                         v["id"], st.get("privacyStatus"), v["snippet"]["title"][:60]))
    rows.sort()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for a, b in zip(rows, rows[1:]):
        gap = (b[0] - a[0]).total_seconds() / 3600.0
        if gap < min_gap_hours and b[0] >= cutoff:
            out.append((gap, a, b))
    print(f"## تعارض جدولة (أقل من {min_gap_hours} ساعة) — آخر {days} يوم والمجدول")
    if not out:
        print("# مفيش تعارض")
    for gap, a, b in out:
        print(f"- ⚠ {gap:.2f} ساعة | {a[0]:%m-%d %H:%M}Z {a[1]} ({a[2]}) {a[3]}")
        print(f"      -> {b[0]:%m-%d %H:%M}Z {b[1]} ({b[2]}) {b[3]}")
    return len(out)


def bottom_strip_scan(path, samples=12, bright=150, edge=100, bright_max=0.005, edge_max=0.02):
    """فحص مستقل لآخر ٣٪ من الفيديو — مش نفس خوارزمية tech_bot.

    tech_bot بيقيس نسبة البكسلات الفاتحة بس. ده بيقيس حاجتين مع بعض:
    السطوع، والحدّة (حواف) — لأن النص المحروق/العلامة المائية عندها حواف حادة،
    والخلفية العادية (فوتاج أو تدرّج) حوافها أقل. لو أى فريم عدّى أى حد → فشل.

    بيرجّع (ok: bool, details: list[(t, bright%, edge%)]).
    """
    import subprocess
    import tempfile
    from PIL import Image, ImageFilter

    D = float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                       "-of", "csv=p=0", path]).strip())
    details, bad = [], []
    tmp = os.path.join(tempfile.gettempdir(), ".strip_scan.png")
    for n in range(samples):
        t = D * (n + 0.5) / samples
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", "%.2f" % t, "-i", path,
                               "-frames:v", "1", tmp])
        im = Image.open(tmp).convert("L")
        w, h = im.size
        strip = im.crop((0, int(h * 0.97), w, h))
        import numpy as np
        arr = np.array(strip)
        bright_pct = 100.0 * float((arr > bright).mean())
        ed = np.array(strip.filter(ImageFilter.FIND_EDGES))
        edge_pct = 100.0 * float((ed > edge).mean())
        details.append((round(t, 1), round(bright_pct, 2), round(edge_pct, 2)))
        if bright_pct > bright_max * 100 or edge_pct > edge_max * 100:
            bad.append(details[-1])
    try:
        os.remove(tmp)
    except OSError:
        pass
    return (not bad), details, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=48)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--conflict-hours", type=float, default=2.0)
    ap.add_argument("--no-conflicts", action="store_true")
    ap.add_argument("--video", help="فحص آخر ٣٪ لملف فيديو محلي (فحص مستقل عن tech_bot) واخرج")
    args = ap.parse_args()

    if args.video:
        ok, details, bad = bottom_strip_scan(args.video)
        print(f"# فحص آخر ٣٪ المستقل — {args.video}")
        for t, b, e in details:
            print(f"  {t:>6.1f}s  سطوع {b:>6.2f}%  حواف {e:>6.2f}%")
        if not ok:
            print(f"# REFUSED — فريمات خرجت عن الحد: {bad[:5]}")
            return 1
        print("# PASS")
        return 0

    tok = access_token()
    ch = api("channels", {"part": "contentDetails", "mine": "true"}, tok)["items"][0]
    if ch["id"] != CHANNEL:
        sys.exit(f"رفض: التوكن بتاع قناة {ch['id']} مش تقني ({CHANNEL})")
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = api("playlistItems", {"part": "snippet,contentDetails", "playlistId": uploads,
                                  "maxResults": args.limit}, tok)["items"]

    try:
        hist = json.load(open(HISTORY, encoding="utf-8"))
    except Exception:
        hist = []
    known = {h.get("id") for h in hist if h.get("id")}

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    print(f"# تقني — مطابقة الرفع (آخر {args.hours} ساعة) — {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}")
    if not known:
        print("# مفيش history.json — كل اللى تحت مش في سجل البايبلاين (البايبلاين ما اشتغلش ولا مرة)")
    unknown = 0
    for it in items:
        pub = it["contentDetails"].get("videoPublishedAt") or it["snippet"]["publishedAt"]
        when = datetime.strptime(pub, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if when < cutoff:
            continue
        vid = it["contentDetails"]["videoId"]
        d = api("videos", {"part": "snippet,contentDetails,fileDetails", "id": vid}, tok)
        v = d["items"][0] if d.get("items") else {}
        fn = (v.get("fileDetails") or {}).get("fileName") or "—"
        size = (v.get("fileDetails") or {}).get("fileSize") or "—"
        dur = (v.get("contentDetails") or {}).get("duration") or "—"
        rec = next((h for h in hist if h.get("id") == vid), None)
        state = "في السجل" if rec else "مش في السجل"
        who = ""
        if rec:
            who = rec.get("uploaded_by") or "—"
            if rec.get("run_url"):
                who += f" · {rec['run_url']}"
            elif rec.get("run_id"):
                who += f" · run {rec['run_id']}"
        if vid not in known:
            unknown += 1
        print(f"- {pub} | {state} | {vid} | {dur} | {size} بايت | {fn}")
        if who:
            print(f"  رافعه: {who}")
        print(f"  {it['snippet']['title'][:80]}")
    print(f"# مش في السجل: {unknown}")
    if not args.no_conflicts:
        n = check_conflicts(tok, uploads, min_gap_hours=args.conflict_hours)
        print(f"# تعارضات: {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
