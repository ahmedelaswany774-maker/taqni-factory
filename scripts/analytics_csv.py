#!/usr/bin/env python3
"""تصدير تحليلات قناة من YouTube Analytics API لملف CSV واحد.

    python3 scripts/analytics_csv.py --since 2026-12-10 --out /downloads/taqni-analytics.csv

ثلاث أقسام فى نفس الملف: `summary` (مشاهدات · متوسط المدة · نسبة الإكمال) ·
`traffic_source` (المشاهدات حسب المصدر — الشورتس بتظهر كـSHORTS) · `retention`
(منحنى الاحتفاظ لكل فيديو).

**قاعدة صارمة:** اليوم اللى التحليلات لسه مامعالجتهوش بيتكتب `not_processed_yet`،
مش صفر. الرقم الغايب مش رقم.
"""
import argparse, csv, json, os, sys, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timezone

CHANNELS = {"taqni": "UCn_cJbdVN5L9KDKT8_MxZ8A"}
VAULT = os.path.expanduser("~/.vault")
TOKEN_ENTRY = "youtube-taqni-refresh-token-ffe23e"
CLIENT_ENTRY = "oauth-client-malaf71-playground-2-file71-youtube-upload-79af1d"
AN = "https://youtubeanalytics.googleapis.com/v2/reports"
API = "https://www.googleapis.com/youtube/v3/"


def rd(p):
    return open(p).read().strip() if os.path.exists(p) else None


def access_token():
    body = urllib.parse.urlencode({
        "client_id": rd(os.path.join(VAULT, CLIENT_ENTRY, "username")),
        "client_secret": rd(os.path.join(VAULT, CLIENT_ENTRY, "password")),
        "refresh_token": rd(os.path.join(VAULT, TOKEN_ENTRY, "password")),
        "grant_type": "refresh_token"}).encode()
    r = urllib.request.urlopen("https://oauth2.googleapis.com/token", data=body, timeout=30)
    return json.load(r)["access_token"]


def call(url, tok):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
    return json.load(urllib.request.urlopen(req, timeout=30))


def analytics(tok, start, end, **kw):
    q = {"ids": "channel==MINE", "startDate": start, "endDate": end}
    q.update(kw)
    d = call(AN + "?" + urllib.parse.urlencode(q), tok)
    cols = [h["name"] for h in d.get("columnHeaders", [])]
    return cols, d.get("rows") or []


def uploads(tok, channel_id, limit=50):
    ch = call(API + "channels?" + urllib.parse.urlencode(
        {"part": "contentDetails", "id": channel_id}), tok)["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    items = call(API + "playlistItems?" + urllib.parse.urlencode(
        {"part": "snippet,contentDetails", "playlistId": pl, "maxResults": limit}), tok)["items"]
    out = []
    for it in items:
        out.append({"video_id": it["contentDetails"]["videoId"],
                    "title": it["snippet"]["title"],
                    "published_at": it["contentDetails"].get("videoPublishedAt") or it["snippet"]["publishedAt"]})
    ids = ",".join(x["video_id"] for x in out)
    if ids:
        det = call(API + "videos?" + urllib.parse.urlencode({"part": "contentDetails", "id": ids}), tok)
        dur = {v["id"]: v["contentDetails"]["duration"] for v in det.get("items", [])}
        for x in out:
            x["duration"] = dur.get(x["video_id"], "")
    return out


def load_previous(path):
    """قراءة سابقة: {video_id: views} من CSV تصدير قديم (عمود views)."""
    import csv as _csv
    out = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8-sig") as f:
        for row in _csv.DictReader(f):
            if row.get("section") != "summary":
                continue
            vid = row.get("video_id")
            try:
                out[vid] = int(float(row.get("views")))
            except (TypeError, ValueError):
                continue
    return out


def consistency(new_views, prev_views):
    """عدّاد مشاهدات الفيديو **تراكمى**: مستحيل ينزل.

    لو القراءة الجديدة أقل من القديمة، الرقم مش بيتكتب خالص — لأن كتابته معناها
    إننا بنصدّق رقم مستحيل. الحالة بتتكتب `mapping_inconsistent`، والسبب إن
    ربط الصف بالفيديو مختلف بين القراءتين (مش «المشاهدات نزلت»).
    """
    if prev_views is None:
        return "ok", ""
    try:
        n, p = int(new_views), int(prev_views)
    except (TypeError, ValueError):
        return "ok", ""
    if n < p:
        return "mapping_inconsistent", "قراءة سابقة %d > جديدة %d — عدّاد تراكمى ماينزلش" % (p, n)
    return "ok", ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", default=datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    ap.add_argument("--channel", default="taqni", choices=sorted(CHANNELS))
    ap.add_argument("--out", required=True)
    ap.add_argument("--previous", help="تصدير سابق (CSV) لفحص التناسق: المشاهدات التراكمية ما تنزلش")
    a = ap.parse_args()
    tok = access_token()
    prev = load_previous(a.previous)
    vids = [v for v in uploads(tok, CHANNELS[a.channel]) if v["published_at"][:10] >= a.since]

    # الأيام اللى التحليلات معالجتها فعلاً — من الاستعلام اليومى، مش من التقويم
    _, days = analytics(tok, a.since, a.until, metrics="views", dimensions="day")
    processed = {d[0]: d[1] for d in days}

    rows = []
    for v in vids:
        vid = v["video_id"]
        base = {"video_id": vid, "title": v["title"], "published_at": v["published_at"],
                "duration": v.get("duration", "")}
        cols, srows = analytics(tok, a.since, a.until, metrics="views,averageViewDuration,"
                                "averageViewPercentage,estimatedMinutesWatched",
                                filters="video==%s" % vid)
        s = dict(zip(cols, srows[0])) if srows else {}
        avail = any(p in processed for p in [v["published_at"][:10]])
        status = "ok" if (s.get("views") or 0) > 0 else (
            "not_processed_yet" if not processed.get(a.until) and
            v["published_at"][:10] >= max(processed or ["1970-01-01"]) else "zero_views")
        c_status, c_why = consistency(s.get("views", 0), prev.get(vid))
        if c_status != "ok":
            # الرقم المستحيل مايتكتبش: الخانات بتفضل فاضية والحالة بتقول ليه
            status = c_status
            rows.append(dict(base, section="summary", key="", value="", views="",
                             average_view_duration_s="", average_view_percentage="",
                             estimated_minutes_watched="", data_status=status, note=c_why))
        else:
            rows.append(dict(base, section="summary", key="", value="", **{
                "views": s.get("views", ""), "average_view_duration_s": s.get("averageViewDuration", ""),
                "average_view_percentage": s.get("averageViewPercentage", ""),
                "estimated_minutes_watched": s.get("estimatedMinutesWatched", ""),
                "data_status": status}))
        cols, trows = analytics(tok, a.since, a.until, metrics="views",
                                dimensions="insightTrafficSourceType", filters="video==%s" % vid)
        for r in trows:
            rows.append(dict(base, section="traffic_source", key=r[0], value="",
                             views=r[1], data_status="ok"))
        cols, rrows = analytics(tok, a.since, a.until, metrics="audienceWatchRatio",
                                dimensions="elapsedVideoTimeRatio", filters="video==%s" % vid)
        for r in rrows:
            rows.append(dict(base, section="retention", key=r[0], value=r[1], views="",
                             data_status="ok"))

    fields = ["section", "video_id", "title", "published_at", "duration", "key", "value",
              "views", "average_view_duration_s", "average_view_percentage",
              "estimated_minutes_watched", "data_status", "note"]
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)
    ch_rows = [{"section": "channel_day", "key": d, "views": n} for d, n in sorted(processed.items())]
    with open(a.out, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        for r in ch_rows:
            w.writerow(r)
    inconsistent = sum(1 for r in rows if r.get("data_status") == "mapping_inconsistent")
    summary = {"out": a.out, "videos": len(vids), "rows": len(rows) + len(ch_rows),
               "mapping_inconsistent": inconsistent,
               "days_processed": sorted(processed), "missing_days":
               [d for d in [a.since, a.until] if d not in processed]}
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
