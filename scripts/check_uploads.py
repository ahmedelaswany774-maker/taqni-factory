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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=48)
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()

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
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
