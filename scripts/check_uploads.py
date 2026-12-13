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

CHANNELS = {
    "qesas": "UCfqsWjDgOICGKo3WJnzn16Q",
    "gedo": "UCkaHbGTrjmtCrmoyQaz2z5A",
    "taqni": "UCn_cJbdVN5L9KDKT8_MxZ8A",
    "f71": "UCjq7jtUdNOGSVWmflzZ-DNg",
    "ekhtebar": "UCFF3wt0qEKouJmeE84Av9kw",
}
CHANNEL = CHANNELS["taqni"]
VAULT = os.path.expanduser("~/.vault")
TOKEN_ENTRY = "youtube-taqni-refresh-token-ffe23e"
CLIENT_ENTRY = "oauth-client-malaf71-playground-2-file71-youtube-upload-79af1d"
_HERE = os.path.dirname(os.path.abspath(__file__))
CAIRO = timezone(timedelta(hours=2))
HISTORY = next((p for p in (os.path.join(_HERE, "history.json"),
                            os.path.join(os.path.dirname(_HERE), "history.json"))
                if os.path.exists(p)), os.path.join(_HERE, "history.json"))

# كل السجلات المعروفة. سجل واحد مش «المصدر» — ده واحد من المصادر (Rule 76).
# كل صف فى التقرير بيقول هو جه من أى سجل، والفيديو اللى فى أكتر من سجل = تطابق مش تكرار.
AIMAN_HOME = os.path.expanduser("~/yt-publish")
KNOWN_LEDGERS = [
    ("history.json (tech_bot)", HISTORY),
    ("REGISTRY (أيمن)", os.path.join(AIMAN_HOME, "masters", "REGISTRY.json")),
    ("REGISTRY (أيمن)", os.path.join(AIMAN_HOME, "masters", "REGISTRY.jsonl")),
    ("REGISTRY (أيمن)", os.path.join(AIMAN_HOME, "masters", "REGISTRY")),
    ("manifest (أيمن)", os.path.join(AIMAN_HOME, "masters", "archive", "manifest.jsonl")),
]


def ledger_paths(extra=None):
    """السجلات المطلوب قراءتها: المعروفة + أى مسار من TAQNI_LEDGERS أو --ledger."""
    out = []
    env = os.getenv("TAQNI_LEDGERS", "").strip()
    for item in ([x for x in env.split(",") if x.strip()] + list(extra or [])):
        if "=" in item:
            name, path = item.split("=", 1)
        else:
            name, path = os.path.basename(item), item
        out.append((name.strip(), path.strip()))
    return KNOWN_LEDGERS + out


def read_ledger(path):
    """يقرا سجل بصيغة JSON أو JSONL. بيرجع (rows, error)."""
    if not os.path.exists(path):
        return [], "missing"
    try:
        raw = open(path, encoding="utf-8").read().strip()
    except Exception as exc:
        return [], str(exc)[:120]
    if not raw:
        return [], "empty"
    try:
        d = json.loads(raw)
        if isinstance(d, list):
            return d, None
        if isinstance(d, dict):
            for k in ("rows", "uploads", "videos", "entries", "history"):
                if isinstance(d.get(k), list):
                    return d[k], None
            return [d], None
    except Exception:
        pass
    rows = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows, (None if rows else "unparsable")


def row_id(r):
    for k in ("video_id", "videoId", "id"):
        v = r.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def load_ledgers(extra=None):
    """يقرا كل السجلات ويرجّع (ledgers, missing, by_vid).

    by_vid: video_id -> [(اسم السجل, الصف)]. الفيديو فى أكتر من سجل = تطابق،
    وبيتعرض بمصادره كلها بدل ما يتحسب تكرار.
    """
    paths = ledger_paths(extra)
    ledgers, missing, by_vid = [], [], {}
    for name, path in paths:
        rows, err = read_ledger(path)
        if err == "missing":
            missing.append((name, path))
            continue
        ledgers.append((name, path, rows, err))
        for r in rows:
            if not isinstance(r, dict):
                continue
            vid = row_id(r)
            if vid:
                by_vid.setdefault(vid, []).append((name, r))
    return ledgers, missing, by_vid


def vault_read(entry, field):
    p = os.path.join(VAULT, entry, field)
    return open(p).read().strip() if os.path.exists(p) else None


def access_token(a=None):
    """Credentials for the channel being checked.

    The shared OAuth client is what broke this tool: it carried another project's
    quota and answered 403, so every number it printed was untrustworthy. Each
    channel has its own project, so each channel passes its own credentials.
    Order: explicit files, then YT_TOKEN_JSON, then the vault entry.
    """
    if a is not None and getattr(a, "token_file", None):
        rt = open(a.token_file).read().strip()
        cid = open(a.client_id_file).read().strip() if a.client_id_file else None
        csec = open(a.client_secret_file).read().strip() if a.client_secret_file else None
        body = urllib.parse.urlencode({
            "client_id": cid, "client_secret": csec,
            "refresh_token": rt, "grant_type": "refresh_token"}).encode()
        r = urllib.request.urlopen("https://oauth2.googleapis.com/token", data=body, timeout=30)
        return json.load(r)["access_token"]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=48)
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--conflict-hours", type=float, default=2.0)
    ap.add_argument("--no-conflicts", action="store_true")
    ap.add_argument("--channel", default="taqni", choices=sorted(CHANNELS),
                    help="which channel's uploads to reconcile (default: taqni)")
    ap.add_argument("--ledger", action="append", default=[],
                    help="سجل إضافى: name=path (يتقرا مع كل السجلات المعروفة)")
    ap.add_argument("--token-file", help="file holding the channel's refresh token")
    ap.add_argument("--client-id-file", help="file holding that project's OAuth client id")
    ap.add_argument("--client-secret-file", help="file holding that project's OAuth client secret")
    args = ap.parse_args()

    channel_id = CHANNELS[args.channel]
    tok = access_token(args)
    ch = api("channels", {"part": "contentDetails", "mine": "true"}, tok)["items"][0]
    if ch["id"] != channel_id:
        sys.exit(f"رفض: التوكن بتاع قناة {ch['id']} مش {args.channel} ({channel_id})")
    uploads = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = api("playlistItems", {"part": "snippet,contentDetails", "playlistId": uploads,
                                  "maxResults": args.limit}, tok)["items"]

    ledgers, missing, by_vid = load_ledgers(getattr(args, "ledger", None))
    known = set(by_vid)

    cutoff = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    print(f"# {args.channel} — مطابقة الرفع (آخر {args.hours} ساعة) — {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%MZ')}")
    if not known:
        print("# مفيش history.json — كل اللى تحت مش في سجل البايبلاين (البايبلاين ما اشتغلش ولا مرة)")
    # سجل ناقص ≠ فيديو مجهول. لازم نقول من إمتى السجل ناقص **قبل** ما نقول «مش في السجل»،
    # وإلا التقرير بيفضل يرمى كل رفع جديد فى خانة «مجهول» والسجل هو السبب.
    for name, path, rows, err in ledgers:
        print(f"# سجل: {name} · {len(rows)} صف · {path}" + (f" · تحذير: {err}" if err else ""))
    if missing:
        print("# ⚠ سجلات مش موجودة فى البيئة دى: " +
              " · ".join(f"{n} ({p})" for n, p in missing))
    ledger_gap_from = None
    if known:
        stamps = []
        for _n, _p, rows, _e in ledgers:
          for h in rows:
            for k in ("started_at", "date", "finished_at", "uploaded_at", "published_at", "ts"):
                v = h.get(k)
                if not v:
                    continue
                try:
                    t = datetime.fromisoformat(str(v))
                    stamps.append(t if t.tzinfo else t.replace(tzinfo=CAIRO))
                except Exception:
                    continue
        if stamps:
            last = max(stamps)
            if last < datetime.now(timezone.utc) - timedelta(hours=1):
                ledger_gap_from = last
                print(f"# ⚠ السجل نفسه ناقص من {last.astimezone(CAIRO).strftime('%Y-%m-%d %H:%M')} — "
                      f"أى رفع بعده هيطلع «مش في السجل» تلقائيًا، وده عيب السجل مش الفيديو")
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
        hits = by_vid.get(vid, [])
        rec = hits[0][1] if hits else None
        srcs = [n for n, _r in hits]
        if len(hits) > 1:
            state = "فى السجل — تطابق فى %d سجلات (%s)" % (len(hits), " · ".join(dict.fromkeys(srcs)))
        elif hits:
            state = "في السجل (%s)" % srcs[0]
        else:
            state = ("مش في أى سجل معروف (أحدث صف فى السجلات من %s)"
                     % ledger_gap_from.astimezone(CAIRO).strftime("%Y-%m-%d %H:%M")
                     if ledger_gap_from else "مش في أى سجل معروف")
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
