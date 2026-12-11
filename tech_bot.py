"""Taqni (تقني): Arabic tech shorts factory.
Gemini writes a hook-first script -> edge-tts voice (word timings) -> animated tech visuals
-> big word-by-word captions -> 9:16 mp4 -> optional YouTube upload.
Free tooling only. Env: GEMINI_API_KEY (required), PEXELS_API_KEY (optional), YT_TOKEN_JSON (upload),
DRY_RUN=1 (default for manual runs), PRIVACY_STATUS, TTS_VOICE, TTS_RATE, TOPIC (override)."""
import asyncio, hashlib, json, os, random, re, shutil, subprocess, sys, time
import requests
import edge_tts
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
import caption_template as CT   # قواعد النص المقاسة بالبكسل (قالب بيشوي) — بترفض الرندر لو خرجت عن الحدود

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out"); os.makedirs(OUT, exist_ok=True)
HISTORY = os.path.join(HERE, "history.json")
W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "ar-EG-ShakirNeural")
RATE = os.getenv("TTS_RATE", "+5%")
MODELS = [m.strip() for m in os.getenv("GEMINI_MODEL", "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-flash-latest").split(",") if m.strip()]
FONT = os.path.join(HERE, "fonts", "NotoSansArabic-Black.ttf")
FONT_URL = "https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/NotoSansArabic/hinted/ttf/NotoSansArabic-Black.ttf"

PILLARS = {
    "explain": "ليه موبايلك بيعمل كده: بطارية، سخونة، بطء",
    "tricks": "إعدادات وحيل مخفية في الأندرويد والواتساب",
    "save": "توفير شحن ونت وتخزين",
    "gear": "أكسسوارات تستاهل (شواحن، اكسسوارات عربية) = فيديو عمولة",
    "news": "أخبار وتقنيات جديدة ببساطة، من غير تعقيد",
}
import datetime
WEEK_PLAN = {5: "tricks", 6: "gear", 0: "explain", 1: "save", 2: "tricks", 3: "explain", 4: "news"}
CAIRO = datetime.timezone(datetime.timedelta(hours=2))


def pick_pillar():
    day = int(os.getenv("FORCE_DAY", datetime.datetime.now(CAIRO).weekday()))
    return WEEK_PLAN[day]


AFF = os.getenv("AFFILIATE_LINKS", "")  # JForce links, comma separated, from the catalog file
SERIES = ["خرافة تقنية", "ثانية ثانية AI", "إعداد لازم تقفله", "قصة شركة في دقيقة", "نصبة اتكشفت"]


def ensure_font():
    for p in (FONT, "/usr/share/fonts/truetype/noto/NotoSansArabic-Black.ttf"):
        if os.path.exists(p):
            return p
    os.makedirs(os.path.dirname(FONT), exist_ok=True)
    r = requests.get(FONT_URL, timeout=60); r.raise_for_status()
    open(FONT, "wb").write(r.content)
    return FONT


TFONT_URL = ("https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/"
             "NotoSansArabic/hinted/ttf/NotoSansArabic-CondensedBlack.ttf")


def ensure_template_font():
    """القالب بيقيس على Noto Sans Arabic Condensed Black — نفس الملف بالظبط، ممنوع تغيير الخط."""
    if os.path.exists(CT.FONT_PATH):
        return CT.FONT_PATH
    local = os.path.join(HERE, "fonts", "NotoSansArabic-CondensedBlack.ttf")
    if not os.path.exists(local):
        os.makedirs(os.path.dirname(local), exist_ok=True)
        r = requests.get(TFONT_URL, timeout=60); r.raise_for_status()
        open(local, "wb").write(r.content)
    CT.FONT_PATH = local
    print("template font:", local)
    return local


def ar(s):
    s = re.sub(r'[\u064B-\u0652\u0670]', '', s)
    return get_display(arabic_reshaper.reshape(s))


def load_hist():
    try:
        return json.load(open(HISTORY, encoding="utf-8"))
    except Exception:
        return []


def save_hist(h):
    json.dump(h[-300:], open(HISTORY, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- script
def gemini(prompt):
    key = os.environ["GEMINI_API_KEY"]
    last = None
    for model in MODELS:
        for t in range(3):
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  params={"key": key}, timeout=90,
                                  json={"contents": [{"parts": [{"text": prompt}]}],
                                        "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"}})
                if r.status_code in (400, 404, 429):
                    print(f"[gemini:{model}] HTTP {r.status_code}, skipping model"); break
                r.raise_for_status()
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(re.sub(r"^```json|```$", "", txt.strip()).strip())
            except Exception as e:
                code = getattr(getattr(e, "response", None), "status_code", "")
                last = e; print(f"[gemini:{model}] {type(e).__name__} {code}".rstrip()); time.sleep(8 * (t + 1))
    raise RuntimeError(f"gemini failed: {last}")


def load_package(path):
    """اقرا باكدج معتمد واستخدم كلامه بالحرف.

    البايبلاين ممنوع يخترع عنوان أو وصف أو تاجز لحلقة ليها باكدج معتمد: العنوان المتولّد
    وعد تانى غير اللي القناة اعتمدته. فلو الباكدج ناقص حاجة بنرفض، مش بنولّدها.
    """
    p = path if os.path.isabs(path) else os.path.join(HERE, path)
    if not os.path.exists(p):
        raise SystemExit(f"REFUSED: PACKAGE '{path}' مش موجود. "
                         f"Fix: مرّر مسار ملف الباكدج من جوه الريبو، مثال scripts/tq002.json")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise SystemExit(f"REFUSED: PACKAGE '{path}' مش JSON صالح ({e}).")
    if not isinstance(data, dict):
        raise SystemExit(f"REFUSED: PACKAGE '{path}' لازم يكون object JSON.")
    has_master = bool(str(data.get("master") or "").strip())
    required = ("title", "description", "tags") if has_master else ("title", "description", "tags", "scenes")
    missing = [k for k in required if not data.get(k)]
    if missing:
        raise SystemExit(f"REFUSED: الباكدج '{path}' ناقصه: {', '.join(missing)}. "
                         f"ممنوع نولّدهم من عندنا — الباكدج لازم يجيبهم بالحرف.")
    title = str(data["title"]).strip()
    if len(title) > 100:
        raise SystemExit(f"REFUSED: عنوان الباكدج {len(title)} حرف — حد يوتيوب ١٠٠. "
                         f"قصّه فى الباكدج نفسه، مش فى الكود.")
    if not isinstance(data["tags"], list) or not all(isinstance(t, str) for t in data["tags"]):
        raise SystemExit(f"REFUSED: tags فى الباكدج لازم تكون ليستة كلمات.")
    if len(data["tags"]) > 15:
        raise SystemExit(f"REFUSED: الباكدج فيه {len(data['tags'])} تاج — يوتيوب بياخد ١٥.")
    if not isinstance(data["description"], str) or not data["description"].strip():
        raise SystemExit(f"REFUSED: وصف الباكدج لازم يكون نص.")
    if not has_master:
        scenes = [s for s in data["scenes"] if str(s.get("narration", "")).strip()]
        if len(scenes) < 4:
            raise SystemExit(f"REFUSED: الباكدج فيه {len(scenes)} مشهد منطوق — الحد الأدنى ٤.")
        data["scenes"] = scenes
    data["_source"] = "package"          # العلامة اللي بتمنع أى إضافة أو توليد بعد كده
    data["_package"] = path
    data.setdefault("_pillar", data.get("pillar") or "package")
    return data


def package_master(data):
    """مسار الماستر المعتمد لو الباكدج بيسميه، وإلا None.

    الحلقة اللي صاحبها رندر ماستر معتمد مش المفروض البايبلاين يعيد رندرها: الماستر
    بيتنشر زي ما هو بالعنوان والوصف والتاجز بتوع الباكدج. لو الباكدج سمّى ملف مش موجود
    بنرفض، مش بنرندر نسخة تانية بصمت.
    """
    m = str(data.get("master") or "").strip()
    if not m:
        return None
    path = m if os.path.isabs(m) else os.path.join(HERE, m)
    if not os.path.exists(path):
        raise SystemExit(f"REFUSED: الباكدج بيسمّى ماستر '{m}' ومش موجود. "
                         f"Fix: حط الملف فى الريبو بنفس المسار، أو شيل حقل master لو عايز رندر جديد.")
    want = str(data.get("md5") or "").strip().lower()
    if want:
        got = _md5(path).strip().lower()
        if got != want:
            raise SystemExit(f"REFUSED: الماستر '{m}' بصمة md5 مختلفة عن اللي فى الباكدج. "
                             f"الباكدج {want} — الملف {got}. مفيش رفع لماستر مش هو المعتمد.")
        print(f"[master] md5 مطابق للباكدج: {want}")
    return path


def make_script():
    hist = load_hist()
    used = [h["title"] for h in hist[-60:]]
    counts = {}
    for h in hist[-20:]:
        counts[h.get("pillar")] = counts.get(h.get("pillar"), 0) + 1
    pillar = pick_pillar()
    topic = os.getenv("TOPIC", "")
    series = random.choice(SERIES)
    prompt = f"""أنت كاتب محتوى تقني مصري لقناة شورتس اسمها "تقني". اكتب سكريبت فيديو عمودي مدته 40 إلى 55 ثانية بالعامية المصرية البسيطة (مفهومة لأي حد، من غير مصطلحات معقدة).
المحور: {PILLARS[pillar]}. السلسلة (اختياري تستخدمها): {series}. {('الموضوع المطلوب: ' + topic) if topic else 'اختار موضوع محدد وجذاب وغير مكرر.'}
قواعد صارمة:
- المعلومة لازم تكون صحيحة ومؤكدة ومعروفة. ممنوع تأليف أرقام أو أسعار أو أخبار أو أسماء. لو مش متأكد من رقم، متكتبوش. ممنوع ذكر أسعار أو إصدارات متغيرة.
- المشهد الأول هوك صادم أو سؤال فضول في أقل من 12 كلمة، يتكلم عن فايدة أو خطر يخص المشاهد نفسه. بدون "أهلا" وبدون مقدمات.
- بعدها 4 إلى 6 مشاهد: كل مشهد جملة أو جملتين قصار (10 إلى 22 كلمة)، فيها معلومة واحدة واضحة وخطوة عملية لو ينفع.
- المشهد الأخير: خلاصة + دعوة للمتابعة قصيرة، وآخر جملة ترجع للهوك عشان الفيديو يتعاد (لوب).
- ممنوع كلام سياسي أو ديني أو طبي، وممنوع تعليم نصب أو اختراق (الأمان للدفاع بس).
- لا تكرر هذه العناوين: {used}
رجّع JSON فقط بالمفاتيح:
title (عنوان يوتيوب أقل من 60 حرف، فجوة فضول + فايدة، بالمصري),
description (سطرين + كلمة هاشتاج #Shorts #تقني),
tags (8 كلمات),
hook_text (2 إلى 4 كلمات كبيرة تظهر على الشاشة في أول ثانيتين),
scenes (قائمة، كل عنصر: narration بالمصري بدون رموز وبالتشكيل الخفيف لو لازم, on_screen (كلمة إلى 3 كلمات كبار تظهر مع المشهد), keyword (لازم تختار واحدة بالظبط من القائمة دي حسب معنى الجملة: {', '.join(lib_topics()) or 'smartphone'}))."""
    data = gemini(prompt)
    scenes = [s for s in data["scenes"] if s.get("narration", "").strip()]
    if len(scenes) < 4:
        raise ValueError("too few scenes")
    data["scenes"] = scenes
    data["_pillar"] = pillar
    return data


# ---------------------------------------------------------------- voice
# ---------------------------------------------------------------- voice
# A wobble in the speech service must not kill a publish run. edge-tts is retried with exponential
# backoff and jitter; if it keeps failing, Piper (MIT, offline, CPU) takes over so the episode still
# ships. Only an answer that retrying cannot fix (auth, quota) stops the run, and it stops at once.
TTS_ATTEMPTS = 6
TTS_BACKOFF = [float(x) for x in os.getenv("TTS_BACKOFF_SECONDS", "2,4,8,16,32").split(",") if x.strip()]
TTS_ATTEMPT_TIMEOUT = float(os.getenv("TTS_ATTEMPT_TIMEOUT", "60"))
TTS_JITTER = 0.25                       # +/-25% on each wait so parallel runs do not retry in lockstep
PIPER_BIN = os.getenv("PIPER_BIN", "piper")
PIPER_MODEL = os.getenv("PIPER_MODEL", os.path.join(HERE, "tmp", "piper", "ar_JO-kareem-medium.onnx"))
TTS_CACHE = os.path.join(HERE, "tmp", "tts_cache")
# Which narration engine this run must use. chatterbox is the licensed voice; edge and piper
# stay for old episodes and for renders that only need cached audio.
ENGINE = os.getenv("TTS_ENGINE", "edge").strip().lower()
# Egyptian Arabic chatterbox voice, pinned so a run never changes under our feet.
CHATTERBOX_MODEL = os.getenv("CHATTERBOX_MODEL", "NAMAA-Space/NAMAA-Egyptian-TTS").strip()
CHATTERBOX_REVISION = os.getenv("CHATTERBOX_REVISION", "bee585b6bc3a3180e257f57d5fd84fa14c31db83").strip()
CHATTERBOX_DEVICE = os.getenv("CHATTERBOX_DEVICE", "cpu").strip()
# The reference clip is the voice itself. A wrong or missing clip publishes a different voice.
CHATTERBOX_REF = os.getenv("TTS_REF", os.path.join(HERE, "voices", "ref12.flac")).strip()
UPLOAD_TIMEOUT = 300          # seconds per YouTube request
PACKAGE = os.getenv("PACKAGE", "").strip()   # ملف باكدج معتمد: عنوانه ووصفه وتاجزه بيتستخدموا بالحرف
PUBLISH_AT = os.getenv("PUBLISH_AT", "").strip()   # RFC3339: schedule the release instead of publishing now
MIN_AUDIO_SECONDS = 0.5
MIN_PEAK_DBFS = -50.0


def tts_cache_key(text):
    """Cache identity of one line: same text, voice and rate reuse the same audio."""
    return hashlib.sha256(f"{text}|{VOICE}|{RATE}|{ENGINE}".encode()).hexdigest()[:32]


def probe_audio(path):
    """Duration and peak level of an audio file. A file that fails either bound is unusable."""
    try:
        d = dur(path)
    except Exception:
        return 0.0, None
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+) dB", p.stderr)
    return d, (float(m.group(1)) if m else None)


def assert_audio(path, label=""):
    """Nothing silent, nothing truncated: every audio file is checked before it is used."""
    d, peak = probe_audio(path)
    if d < MIN_AUDIO_SECONDS:
        raise RuntimeError(f"audio too short ({d:.2f}s) {label}")
    if peak is None or peak < MIN_PEAK_DBFS:
        raise RuntimeError(f"audio silent (peak {peak} dBFS) {label}")
    return d, peak


def tts_error_kind(e):
    """'fatal' when retrying cannot help (auth, quota); 'transient' when it can."""
    status = getattr(e, "status", None) or getattr(e, "status_code", None)
    text = f"{type(e).__name__} {e}"
    if status in (401, 403) or "401" in text or "403" in text or "Unauthorized" in text:
        return "fatal", f"edge-tts rejected the request ({status or 'auth'})"
    if status == 429 or "429" in text:
        return "fatal", "edge-tts quota or rate limit reached"
    return "transient", f"{type(e).__name__}: {e}"


async def _tts_edge_once(text, path):
    """One edge-tts attempt: stream the audio and keep the word boundaries for the captions."""
    com = edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary")
    words = []
    with open(path, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append((ch["text"], ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
    return words


def even_words(text, duration):
    """Piper gives no word boundaries, so spread the words over the audio by their length."""
    toks = text.split()
    if not toks or duration <= 0:
        return []
    total = sum(len(t) for t in toks) or 1
    out, t = [], 0.0
    for w in toks:
        span = duration * len(w) / total
        out.append((w, round(t, 3), round(t + span, 3)))
        t += span
    return out


def piper_command():
    """The piper entry point: the binary when it is on PATH, else the piper-tts module."""
    exe = shutil.which(PIPER_BIN)
    if exe:
        return [exe]
    try:
        import piper  # noqa: F401  (piper-tts ships both a console script and a module)
        return [sys.executable, "-m", "piper"]
    except Exception:
        return None


def _tts_piper_once(text, path):
    """Offline fallback: Piper on CPU, MIT licensed, no network."""
    if not PIPER_MODEL or not os.path.exists(PIPER_MODEL):
        raise RuntimeError(f"piper not configured (no voice model at {PIPER_MODEL or 'PIPER_MODEL'})")
    cmd = piper_command()
    if not cmd:
        raise RuntimeError(f"piper not installed ({PIPER_BIN} not on PATH and piper-tts not importable)")
    wav = path + ".piper.wav"
    p = subprocess.run(cmd + ["--model", PIPER_MODEL, "--output_file", wav],
                       input=text.encode(), capture_output=True, timeout=180)
    if p.returncode != 0 or not os.path.exists(wav):
        raise RuntimeError("piper failed: " + p.stderr.decode(errors="ignore")[-200:])
    try:
        # -f mp3 because the destination is a .part file while it is being written
        # -3 dB headroom: piper normalises to 0 dBFS, which clips once it is mixed with music
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", wav, "-af", "volume=-3dB",
                        "-c:a", "libmp3lame", "-q:a", "4", "-f", "mp3", path], check=True)
    finally:
        os.remove(wav)
    return even_words(text, dur(path))


def _tts_cache_store(src, key, words, engine=""):
    os.makedirs(TTS_CACHE, exist_ok=True)
    shutil.copyfile(src, os.path.join(TTS_CACHE, key + ".mp3"))
    with open(os.path.join(TTS_CACHE, key + ".words.json"), "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False)
    if engine:
        with open(os.path.join(TTS_CACHE, key + ".engine"), "w", encoding="utf-8") as f:
            f.write(engine)


async def _tts(text, path):
    """Narration for one scene, written to `path` atomically, with a fallback provider.

    Returns [(word, start, end)] for the caption track. Raises RuntimeError when no provider
    produced usable audio, so the caller never builds or uploads a half-silent episode.
    """
    key = tts_cache_key(text)
    cached = os.path.join(TTS_CACHE, key + ".mp3")
    cached_wav = os.path.join(TTS_CACHE, key + ".wav")
    if os.path.exists(cached_wav):
        cached = cached_wav
    cached_words = os.path.join(TTS_CACHE, key + ".words.json")
    if os.path.exists(cached) and os.path.exists(cached_words):
        shutil.copyfile(cached, path)
        ep = os.path.join(TTS_CACHE, key + ".engine")
        VOICE_ENGINES.append(open(ep, encoding="utf-8").read().strip() if os.path.exists(ep)
                             else "cached — المحرك مش مسجل")
        print(f"[tts cache hit {key}]")
        with open(cached_words, encoding="utf-8") as f:
            return json.load(f)

    if ENGINE == "chatterbox":
        # chatterbox is pre-filled once for the whole episode before the scene loop runs.
        # A miss here means prefill did not cover this line, and falling back to another
        # engine would silently publish the wrong voice. Stop instead.
        raise RuntimeError(
            f"chatterbox cache miss for {key}: prefill_chatterbox() did not cover this line"
        )

    part = path + ".part"
    last = None
    for attempt in range(1, TTS_ATTEMPTS + 1):
        try:
            words = await asyncio.wait_for(_tts_edge_once(text, part), timeout=TTS_ATTEMPT_TIMEOUT)
            d, peak = assert_audio(part, "edge-tts")
            os.replace(part, path)
            print(f"[tts edge ok attempt={attempt}/{TTS_ATTEMPTS} {d:.2f}s peak={peak}dB]")
            VOICE_ENGINES.append(f"edge-tts {VOICE} rate={RATE}")
            _tts_cache_store(path, key, words, f"edge-tts {VOICE} rate={RATE}")
            return words
        except Exception as e:                       # one attempt failed, decide whether to retry
            kind, why = tts_error_kind(e)
            if os.path.exists(part):
                os.remove(part)                      # never leave a half file behind
            if kind == "fatal":
                raise RuntimeError(f"tts stopped, not retryable: {why}") from e
            last = why
            print(f"[tts retry {attempt}/{TTS_ATTEMPTS}] {why}")
            if attempt < TTS_ATTEMPTS:
                wait = TTS_BACKOFF[min(attempt - 1, len(TTS_BACKOFF) - 1)]
                await asyncio.sleep(wait * random.uniform(1 - TTS_JITTER, 1 + TTS_JITTER))

    print(f"[tts fallback piper] edge-tts failed {TTS_ATTEMPTS} times, last: {last}")
    try:
        words = _tts_piper_once(text, part)
        d, peak = assert_audio(part, "piper")
        os.replace(part, path)
        print(f"[tts piper ok {d:.2f}s peak={peak}dB words={len(words)}]")
        VOICE_ENGINES.append(f"piper {os.path.basename(PIPER_MODEL)}")
        _tts_cache_store(path, key, words, f"piper {os.path.basename(PIPER_MODEL)}")
        return words
    except Exception as e:
        if os.path.exists(part):
            os.remove(part)
        raise RuntimeError(f"tts failed: edge-tts {TTS_ATTEMPTS} attempts ({last}); piper: {e}") from e


def dur(path):
    o = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(o.strip())


# ---------------------------------------------------------------- visuals
PALETTES = [((8, 12, 40), (0, 120, 255)), ((20, 8, 40), (170, 60, 255)), ((6, 30, 30), (0, 220, 170)),
            ((35, 10, 20), (255, 70, 90)), ((10, 20, 45), (255, 180, 0))]


def bg_image(i, path):
    top, acc = PALETTES[i % len(PALETTES)]
    img = Image.new("RGB", (W, H), top)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(top[k] * (1 - t * .6) + acc[k] * t * .35) for k in range(3)))
    rnd = random.Random(i * 7 + 3)
    for gx in range(0, W + 1, 90):
        d.line([(gx, 0), (gx, H)], fill=tuple(min(255, c + 18) for c in top), width=2)
    for gy in range(0, H + 1, 90):
        d.line([(0, gy), (W, gy)], fill=tuple(min(255, c + 18) for c in top), width=2)
    for _ in range(26):  # circuit nodes
        x, y = rnd.randrange(60, W - 60, 90), rnd.randrange(60, H - 60, 90)
        d.ellipse([x - 9, y - 9, x + 9, y + 9], fill=acc)
        d.line([(x, y), (x + rnd.choice([-1, 1]) * 90 * rnd.randint(1, 3), y)], fill=acc, width=4)
    img.save(path)


CLIPDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clips")


def lib():
    p = os.path.join(CLIPDIR, "manifest.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def lib_topics():
    return list(lib().keys())


def footage_bg(keyword, d, path, tmp, i):
    """Fast-cut real-footage background of length d from the stock library. Returns True on success."""
    m = lib()
    if not m:
        return False
    kw = (keyword or "").lower().strip()
    topic = kw if kw in m else next((t for t in m if kw and (kw in t or t in kw)), random.choice(list(m)))
    pool = list(m[topic])
    others = [f for t, fs in m.items() if t != topic for f in fs]
    random.shuffle(pool); random.shuffle(others)
    pool += others[:3]
    segs, t, k = [], 0.0, 0
    while t < d - 0.05:
        L = min(random.uniform(1.4, 2.3), d - t)
        if d - t - L < 0.7:
            L = d - t
        f = os.path.join(CLIPDIR, pool[k % len(pool)])
        k += 1
        total = max(dur(f), L + 0.1)
        ss = random.uniform(0, max(0, total - L - 0.05))
        sp = os.path.join(tmp, f"seg{i}_{k}.mp4")
        zoom = random.choice(["1.0", "1.08"])
        vf = (f"scale={W*1.12:.0f}:{H*1.12:.0f}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"eq=brightness=-0.05:contrast=1.08:saturation=1.15,setsar=1,fps=30")
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", f"{ss:.2f}", "-t", f"{L:.2f}", "-i", f,
                               "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                               "-pix_fmt", "yuv420p", sp])
        segs.append(sp)
        USED_CLIPS.append({"file": os.path.basename(f), "md5": _md5(f), "used_seconds": round(L, 2)})
        t += L
    lst = os.path.join(tmp, f"segs{i}.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in segs))
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", path])
    return True


SAFE_TOP = 115          # ٦٪ من ١٩٢٠ — الكارت والكابشن مبيعدّوش فوق منها
SAFE_SIDE = 65          # ٦٪ من ١٠٨٠ لكل ناحية
SAFE_BOTTOM = 58        # ٣٪ من تحت — مساحة شريط الإفصاح


VOICE_ENGINES = []      # أنهى محرك صوت عمل الفيديو — بيتكتب فى الـmanifest عشان إعادة الرندر بعدين
CAPTION_TEMPLATE_VERSION = "caption_template v2 (2026-12-10, بيشوي): top 115 / bottom 1845 / side 65 / bar 1344-1536 / size_min 64"

USED_CLIPS = []          # كل مقطع دخل الرندر: اسمه + md5 + المدة المستخدمة


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def assert_bottom_clear(png_path, y_limit=int(H * 0.97)):
    """فحص هندسى دقيق: مفيش أى بكسل مرسوم تحت خط الـ٣٪ فى طبقة نص/شريط. بيرمى لو فيه."""
    a = Image.open(png_path).convert("RGBA")
    alpha = a.split()[-1].load()
    w, h = a.size
    for y in range(y_limit, h):
        for x in range(0, w, 2):
            if alpha[x, y]:
                raise SystemExit("REFUSED: طبقة %s فيها رسم تحت %dpx (y=%d) — برّه القالب"
                                 % (png_path, y_limit, y))
    return True


def check_bottom_strip(video_path, samples=10, ratio_max=0.005, bright=150):
    """بوابة آخر ٣٪ — ترفض أى علامة أو نص فاتح محروق فى الشريط السفلى.

    المقطع بيقص ٣٪ من تحت عند التركيب، فالمفروض الشريط يبقى خلفية. بناخد
    samples فريم موزّعة على الفيديو ونقيس نسبة البكسلات الفاتحة فى الشريط.
    """
    D = dur(video_path)
    bad = []
    for n in range(samples):
        t = D * (n + 0.5) / samples
        frame = os.path.join(os.path.dirname(video_path) or ".", ".strip.png")
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", "%.2f" % t, "-i", video_path,
                               "-frames:v", "1", frame])
        im = Image.open(frame).convert("L")
        w, h = im.size
        strip = im.crop((0, int(h * 0.97), w, h))
        px = list(strip.getdata())
        share = sum(1 for v in px if v > bright) / len(px)
        os.remove(frame)
        if share > ratio_max:
            bad.append((round(t, 1), round(share * 100, 2)))
    if bad:
        raise SystemExit("REFUSED: الشريط السفلى (آخر ٣٪) فيه عنصر فاتح محروق — فريمات: %s" % bad[:5])
    return True


def text_png(text, path, top=CT.TOP_MIN, size_max=120, size_min=64, fill=CT.WHITE, stroke=CT.STROKE_W,
             bottom_max=CT.BOTTOM_MAX):
    """يرسم النص بقواعد caption_template: لف + تصغير لحد ما يدخل، وإلا CaptionError (مفيش ملف يتطلع).

    top = مكان أول بكسل نص (مش مركز البلوك). fill = لون النص المرسوم، و`check` بيقيس نفس اللون.
    """
    ensure_template_font()
    size, font, spacing, lines, y = CT.fit(text, top=top, bottom_max=bottom_max,
                                          size_max=size_max, size_min=size_min, stroke=stroke)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for ln in lines:
Gemini writes a hook-first script -> edge-tts voice (word timings) -> animated tech visuals
-> big word-by-word captions -> 9:16 mp4 -> optional YouTube upload.
Free tooling only. Env: GEMINI_API_KEY (required), PEXELS_API_KEY (optional), YT_TOKEN_JSON (upload),
DRY_RUN=1 (default for manual runs), PRIVACY_STATUS, TTS_VOICE, TTS_RATE, TOPIC (override)."""
import asyncio, hashlib, json, os, random, re, shutil, subprocess, sys, time
import requests
import edge_tts
import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont
import caption_template as CT   # قواعد النص المقاسة بالبكسل (قالب بيشوي) — بترفض الرندر لو خرجت عن الحدود

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out"); os.makedirs(OUT, exist_ok=True)
HISTORY = os.path.join(HERE, "history.json")
W, H = 1080, 1920
VOICE = os.getenv("TTS_VOICE", "ar-EG-ShakirNeural")
RATE = os.getenv("TTS_RATE", "+5%")
MODELS = [m.strip() for m in os.getenv("GEMINI_MODEL", "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-flash-latest").split(",") if m.strip()]
FONT = os.path.join(HERE, "fonts", "NotoSansArabic-Black.ttf")
FONT_URL = "https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/NotoSansArabic/hinted/ttf/NotoSansArabic-Black.ttf"

PILLARS = {
    "explain": "ليه موبايلك بيعمل كده: بطارية، سخونة، بطء",
    "tricks": "إعدادات وحيل مخفية في الأندرويد والواتساب",
    "save": "توفير شحن ونت وتخزين",
    "gear": "أكسسوارات تستاهل (شواحن، اكسسوارات عربية) = فيديو عمولة",
    "news": "أخبار وتقنيات جديدة ببساطة، من غير تعقيد",
}
import datetime
WEEK_PLAN = {5: "tricks", 6: "gear", 0: "explain", 1: "save", 2: "tricks", 3: "explain", 4: "news"}
CAIRO = datetime.timezone(datetime.timedelta(hours=2))


def pick_pillar():
    day = int(os.getenv("FORCE_DAY", datetime.datetime.now(CAIRO).weekday()))
    return WEEK_PLAN[day]


AFF = os.getenv("AFFILIATE_LINKS", "")  # JForce links, comma separated, from the catalog file
SERIES = ["خرافة تقنية", "ثانية ثانية AI", "إعداد لازم تقفله", "قصة شركة في دقيقة", "نصبة اتكشفت"]


def ensure_font():
    for p in (FONT, "/usr/share/fonts/truetype/noto/NotoSansArabic-Black.ttf"):
        if os.path.exists(p):
            return p
    os.makedirs(os.path.dirname(FONT), exist_ok=True)
    r = requests.get(FONT_URL, timeout=60); r.raise_for_status()
    open(FONT, "wb").write(r.content)
    return FONT


TFONT_URL = ("https://raw.githubusercontent.com/notofonts/notofonts.github.io/main/fonts/"
             "NotoSansArabic/hinted/ttf/NotoSansArabic-CondensedBlack.ttf")


def ensure_template_font():
    """القالب بيقيس على Noto Sans Arabic Condensed Black — نفس الملف بالظبط، ممنوع تغيير الخط."""
    if os.path.exists(CT.FONT_PATH):
        return CT.FONT_PATH
    local = os.path.join(HERE, "fonts", "NotoSansArabic-CondensedBlack.ttf")
    if not os.path.exists(local):
        os.makedirs(os.path.dirname(local), exist_ok=True)
        r = requests.get(TFONT_URL, timeout=60); r.raise_for_status()
        open(local, "wb").write(r.content)
    CT.FONT_PATH = local
    print("template font:", local)
    return local


def ar(s):
    s = re.sub(r'[\u064B-\u0652\u0670]', '', s)
    return get_display(arabic_reshaper.reshape(s))


def load_hist():
    try:
        return json.load(open(HISTORY, encoding="utf-8"))
    except Exception:
        return []


def save_hist(h):
    json.dump(h[-300:], open(HISTORY, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- script
def gemini(prompt):
    key = os.environ["GEMINI_API_KEY"]
    last = None
    for model in MODELS:
        for t in range(3):
            try:
                r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                  params={"key": key}, timeout=90,
                                  json={"contents": [{"parts": [{"text": prompt}]}],
                                        "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"}})
                if r.status_code in (400, 404, 429):
                    print(f"[gemini:{model}] HTTP {r.status_code}, skipping model"); break
                r.raise_for_status()
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(re.sub(r"^```json|```$", "", txt.strip()).strip())
            except Exception as e:
                code = getattr(getattr(e, "response", None), "status_code", "")
                last = e; print(f"[gemini:{model}] {type(e).__name__} {code}".rstrip()); time.sleep(8 * (t + 1))
    raise RuntimeError(f"gemini failed: {last}")


def load_package(path):
    """اقرا باكدج معتمد واستخدم كلامه بالحرف.

    البايبلاين ممنوع يخترع عنوان أو وصف أو تاجز لحلقة ليها باكدج معتمد: العنوان المتولّد
    وعد تانى غير اللي القناة اعتمدته. فلو الباكدج ناقص حاجة بنرفض، مش بنولّدها.
    """
    p = path if os.path.isabs(path) else os.path.join(HERE, path)
    if not os.path.exists(p):
        raise SystemExit(f"REFUSED: PACKAGE '{path}' مش موجود. "
                         f"Fix: مرّر مسار ملف الباكدج من جوه الريبو، مثال scripts/tq002.json")
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise SystemExit(f"REFUSED: PACKAGE '{path}' مش JSON صالح ({e}).")
    if not isinstance(data, dict):
        raise SystemExit(f"REFUSED: PACKAGE '{path}' لازم يكون object JSON.")
    has_master = bool(str(data.get("master") or "").strip())
    required = ("title", "description", "tags") if has_master else ("title", "description", "tags", "scenes")
    missing = [k for k in required if not data.get(k)]
    if missing:
        raise SystemExit(f"REFUSED: الباكدج '{path}' ناقصه: {', '.join(missing)}. "
                         f"ممنوع نولّدهم من عندنا — الباكدج لازم يجيبهم بالحرف.")
    title = str(data["title"]).strip()
    if len(title) > 100:
        raise SystemExit(f"REFUSED: عنوان الباكدج {len(title)} حرف — حد يوتيوب ١٠٠. "
                         f"قصّه فى الباكدج نفسه، مش فى الكود.")
    if not isinstance(data["tags"], list) or not all(isinstance(t, str) for t in data["tags"]):
        raise SystemExit(f"REFUSED: tags فى الباكدج لازم تكون ليستة كلمات.")
    if len(data["tags"]) > 15:
        raise SystemExit(f"REFUSED: الباكدج فيه {len(data['tags'])} تاج — يوتيوب بياخد ١٥.")
    if not isinstance(data["description"], str) or not data["description"].strip():
        raise SystemExit(f"REFUSED: وصف الباكدج لازم يكون نص.")
    if not has_master:
        scenes = [s for s in data["scenes"] if str(s.get("narration", "")).strip()]
        if len(scenes) < 4:
            raise SystemExit(f"REFUSED: الباكدج فيه {len(scenes)} مشهد منطوق — الحد الأدنى ٤.")
        data["scenes"] = scenes
    data["_source"] = "package"          # العلامة اللي بتمنع أى إضافة أو توليد بعد كده
    data["_package"] = path
    data.setdefault("_pillar", data.get("pillar") or "package")
    return data


def package_master(data):
    """مسار الماستر المعتمد لو الباكدج بيسميه، وإلا None.

    الحلقة اللي صاحبها رندر ماستر معتمد مش المفروض البايبلاين يعيد رندرها: الماستر
    بيتنشر زي ما هو بالعنوان والوصف والتاجز بتوع الباكدج. لو الباكدج سمّى ملف مش موجود
    بنرفض، مش بنرندر نسخة تانية بصمت.
    """
    m = str(data.get("master") or "").strip()
    if not m:
        return None
    path = m if os.path.isabs(m) else os.path.join(HERE, m)
    if not os.path.exists(path):
        raise SystemExit(f"REFUSED: الباكدج بيسمّى ماستر '{m}' ومش موجود. "
                         f"Fix: حط الملف فى الريبو بنفس المسار، أو شيل حقل master لو عايز رندر جديد.")
    want = str(data.get("md5") or "").strip().lower()
    if want:
        got = _md5(path).strip().lower()
        if got != want:
            raise SystemExit(f"REFUSED: الماستر '{m}' بصمة md5 مختلفة عن اللي فى الباكدج. "
                             f"الباكدج {want} — الملف {got}. مفيش رفع لماستر مش هو المعتمد.")
        print(f"[master] md5 مطابق للباكدج: {want}")
    return path


def make_script():
    hist = load_hist()
    used = [h["title"] for h in hist[-60:]]
    counts = {}
    for h in hist[-20:]:
        counts[h.get("pillar")] = counts.get(h.get("pillar"), 0) + 1
    pillar = pick_pillar()
    topic = os.getenv("TOPIC", "")
    series = random.choice(SERIES)
    prompt = f"""أنت كاتب محتوى تقني مصري لقناة شورتس اسمها "تقني". اكتب سكريبت فيديو عمودي مدته 40 إلى 55 ثانية بالعامية المصرية البسيطة (مفهومة لأي حد، من غير مصطلحات معقدة).
المحور: {PILLARS[pillar]}. السلسلة (اختياري تستخدمها): {series}. {('الموضوع المطلوب: ' + topic) if topic else 'اختار موضوع محدد وجذاب وغير مكرر.'}
قواعد صارمة:
- المعلومة لازم تكون صحيحة ومؤكدة ومعروفة. ممنوع تأليف أرقام أو أسعار أو أخبار أو أسماء. لو مش متأكد من رقم، متكتبوش. ممنوع ذكر أسعار أو إصدارات متغيرة.
- المشهد الأول هوك صادم أو سؤال فضول في أقل من 12 كلمة، يتكلم عن فايدة أو خطر يخص المشاهد نفسه. بدون "أهلا" وبدون مقدمات.
- بعدها 4 إلى 6 مشاهد: كل مشهد جملة أو جملتين قصار (10 إلى 22 كلمة)، فيها معلومة واحدة واضحة وخطوة عملية لو ينفع.
- المشهد الأخير: خلاصة + دعوة للمتابعة قصيرة، وآخر جملة ترجع للهوك عشان الفيديو يتعاد (لوب).
- ممنوع كلام سياسي أو ديني أو طبي، وممنوع تعليم نصب أو اختراق (الأمان للدفاع بس).
- لا تكرر هذه العناوين: {used}
رجّع JSON فقط بالمفاتيح:
title (عنوان يوتيوب أقل من 60 حرف، فجوة فضول + فايدة، بالمصري),
description (سطرين + كلمة هاشتاج #Shorts #تقني),
tags (8 كلمات),
hook_text (2 إلى 4 كلمات كبيرة تظهر على الشاشة في أول ثانيتين),
scenes (قائمة، كل عنصر: narration بالمصري بدون رموز وبالتشكيل الخفيف لو لازم, on_screen (كلمة إلى 3 كلمات كبار تظهر مع المشهد), keyword (لازم تختار واحدة بالظبط من القائمة دي حسب معنى الجملة: {', '.join(lib_topics()) or 'smartphone'}))."""
    data = gemini(prompt)
    scenes = [s for s in data["scenes"] if s.get("narration", "").strip()]
    if len(scenes) < 4:
        raise ValueError("too few scenes")
    data["scenes"] = scenes
    data["_pillar"] = pillar
    return data


# ---------------------------------------------------------------- voice
# ---------------------------------------------------------------- voice
# A wobble in the speech service must not kill a publish run. edge-tts is retried with exponential
# backoff and jitter; if it keeps failing, Piper (MIT, offline, CPU) takes over so the episode still
# ships. Only an answer that retrying cannot fix (auth, quota) stops the run, and it stops at once.
TTS_ATTEMPTS = 6
TTS_BACKOFF = [float(x) for x in os.getenv("TTS_BACKOFF_SECONDS", "2,4,8,16,32").split(",") if x.strip()]
TTS_ATTEMPT_TIMEOUT = float(os.getenv("TTS_ATTEMPT_TIMEOUT", "60"))
TTS_JITTER = 0.25                       # +/-25% on each wait so parallel runs do not retry in lockstep
PIPER_BIN = os.getenv("PIPER_BIN", "piper")
PIPER_MODEL = os.getenv("PIPER_MODEL", os.path.join(HERE, "tmp", "piper", "ar_JO-kareem-medium.onnx"))
TTS_CACHE = os.path.join(HERE, "tmp", "tts_cache")
# Which narration engine this run must use. chatterbox is the licensed voice; edge and piper
# stay for old episodes and for renders that only need cached audio.
ENGINE = os.getenv("TTS_ENGINE", "edge").strip().lower()
# Egyptian Arabic chatterbox voice, pinned so a run never changes under our feet.
CHATTERBOX_MODEL = os.getenv("CHATTERBOX_MODEL", "NAMAA-Space/NAMAA-Egyptian-TTS").strip()
CHATTERBOX_REVISION = os.getenv("CHATTERBOX_REVISION", "bee585b6bc3a3180e257f57d5fd84fa14c31db83").strip()
CHATTERBOX_DEVICE = os.getenv("CHATTERBOX_DEVICE", "cpu").strip()
# The reference clip is the voice itself. A wrong or missing clip publishes a different voice.
CHATTERBOX_REF = os.getenv("TTS_REF", os.path.join(HERE, "voices", "ref12.flac")).strip()
UPLOAD_TIMEOUT = 300          # seconds per YouTube request
PACKAGE = os.getenv("PACKAGE", "").strip()   # ملف باكدج معتمد: عنوانه ووصفه وتاجزه بيتستخدموا بالحرف
PUBLISH_AT = os.getenv("PUBLISH_AT", "").strip()   # RFC3339: schedule the release instead of publishing now
MIN_AUDIO_SECONDS = 0.5
MIN_PEAK_DBFS = -50.0


def tts_cache_key(text):
    """Cache identity of one line: same text, voice and rate reuse the same audio."""
    return hashlib.sha256(f"{text}|{VOICE}|{RATE}|{ENGINE}".encode()).hexdigest()[:32]


def probe_audio(path):
    """Duration and peak level of an audio file. A file that fails either bound is unusable."""
    try:
        d = dur(path)
    except Exception:
        return 0.0, None
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+) dB", p.stderr)
    return d, (float(m.group(1)) if m else None)


def assert_audio(path, label=""):
    """Nothing silent, nothing truncated: every audio file is checked before it is used."""
    d, peak = probe_audio(path)
    if d < MIN_AUDIO_SECONDS:
        raise RuntimeError(f"audio too short ({d:.2f}s) {label}")
    if peak is None or peak < MIN_PEAK_DBFS:
        raise RuntimeError(f"audio silent (peak {peak} dBFS) {label}")
    return d, peak


def tts_error_kind(e):
    """'fatal' when retrying cannot help (auth, quota); 'transient' when it can."""
    status = getattr(e, "status", None) or getattr(e, "status_code", None)
    text = f"{type(e).__name__} {e}"
    if status in (401, 403) or "401" in text or "403" in text or "Unauthorized" in text:
        return "fatal", f"edge-tts rejected the request ({status or 'auth'})"
    if status == 429 or "429" in text:
        return "fatal", "edge-tts quota or rate limit reached"
    return "transient", f"{type(e).__name__}: {e}"


async def _tts_edge_once(text, path):
    """One edge-tts attempt: stream the audio and keep the word boundaries for the captions."""
    com = edge_tts.Communicate(text, VOICE, rate=RATE, boundary="WordBoundary")
    words = []
    with open(path, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                words.append((ch["text"], ch["offset"] / 1e7, (ch["offset"] + ch["duration"]) / 1e7))
    return words


def even_words(text, duration):
    """Piper gives no word boundaries, so spread the words over the audio by their length."""
    toks = text.split()
    if not toks or duration <= 0:
        return []
    total = sum(len(t) for t in toks) or 1
    out, t = [], 0.0
    for w in toks:
        span = duration * len(w) / total
        out.append((w, round(t, 3), round(t + span, 3)))
        t += span
    return out


def piper_command():
    """The piper entry point: the binary when it is on PATH, else the piper-tts module."""
    exe = shutil.which(PIPER_BIN)
    if exe:
        return [exe]
    try:
        import piper  # noqa: F401  (piper-tts ships both a console script and a module)
        return [sys.executable, "-m", "piper"]
    except Exception:
        return None


def _tts_piper_once(text, path):
    """Offline fallback: Piper on CPU, MIT licensed, no network."""
    if not PIPER_MODEL or not os.path.exists(PIPER_MODEL):
        raise RuntimeError(f"piper not configured (no voice model at {PIPER_MODEL or 'PIPER_MODEL'})")
    cmd = piper_command()
    if not cmd:
        raise RuntimeError(f"piper not installed ({PIPER_BIN} not on PATH and piper-tts not importable)")
    wav = path + ".piper.wav"
    p = subprocess.run(cmd + ["--model", PIPER_MODEL, "--output_file", wav],
                       input=text.encode(), capture_output=True, timeout=180)
    if p.returncode != 0 or not os.path.exists(wav):
        raise RuntimeError("piper failed: " + p.stderr.decode(errors="ignore")[-200:])
    try:
        # -f mp3 because the destination is a .part file while it is being written
        # -3 dB headroom: piper normalises to 0 dBFS, which clips once it is mixed with music
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", wav, "-af", "volume=-3dB",
                        "-c:a", "libmp3lame", "-q:a", "4", "-f", "mp3", path], check=True)
    finally:
        os.remove(wav)
    return even_words(text, dur(path))


def _tts_cache_store(src, key, words, engine=""):
    os.makedirs(TTS_CACHE, exist_ok=True)
    shutil.copyfile(src, os.path.join(TTS_CACHE, key + ".mp3"))
    with open(os.path.join(TTS_CACHE, key + ".words.json"), "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False)
    if engine:
        with open(os.path.join(TTS_CACHE, key + ".engine"), "w", encoding="utf-8") as f:
            f.write(engine)


async def _tts(text, path):
    """Narration for one scene, written to `path` atomically, with a fallback provider.

    Returns [(word, start, end)] for the caption track. Raises RuntimeError when no provider
    produced usable audio, so the caller never builds or uploads a half-silent episode.
    """
    key = tts_cache_key(text)
    cached = os.path.join(TTS_CACHE, key + ".mp3")
    cached_wav = os.path.join(TTS_CACHE, key + ".wav")
    if os.path.exists(cached_wav):
        cached = cached_wav
    cached_words = os.path.join(TTS_CACHE, key + ".words.json")
    if os.path.exists(cached) and os.path.exists(cached_words):
        shutil.copyfile(cached, path)
        ep = os.path.join(TTS_CACHE, key + ".engine")
        VOICE_ENGINES.append(open(ep, encoding="utf-8").read().strip() if os.path.exists(ep)
                             else "cached — المحرك مش مسجل")
        print(f"[tts cache hit {key}]")
        with open(cached_words, encoding="utf-8") as f:
            return json.load(f)

    if ENGINE == "chatterbox":
        # chatterbox is pre-filled once for the whole episode before the scene loop runs.
        # A miss here means prefill did not cover this line, and falling back to another
        # engine would silently publish the wrong voice. Stop instead.
        raise RuntimeError(
            f"chatterbox cache miss for {key}: prefill_chatterbox() did not cover this line"
        )

    part = path + ".part"
    last = None
    for attempt in range(1, TTS_ATTEMPTS + 1):
        try:
            words = await asyncio.wait_for(_tts_edge_once(text, part), timeout=TTS_ATTEMPT_TIMEOUT)
            d, peak = assert_audio(part, "edge-tts")
            os.replace(part, path)
            print(f"[tts edge ok attempt={attempt}/{TTS_ATTEMPTS} {d:.2f}s peak={peak}dB]")
            VOICE_ENGINES.append(f"edge-tts {VOICE} rate={RATE}")
            _tts_cache_store(path, key, words, f"edge-tts {VOICE} rate={RATE}")
            return words
        except Exception as e:                       # one attempt failed, decide whether to retry
            kind, why = tts_error_kind(e)
            if os.path.exists(part):
                os.remove(part)                      # never leave a half file behind
            if kind == "fatal":
                raise RuntimeError(f"tts stopped, not retryable: {why}") from e
            last = why
            print(f"[tts retry {attempt}/{TTS_ATTEMPTS}] {why}")
            if attempt < TTS_ATTEMPTS:
                wait = TTS_BACKOFF[min(attempt - 1, len(TTS_BACKOFF) - 1)]
                await asyncio.sleep(wait * random.uniform(1 - TTS_JITTER, 1 + TTS_JITTER))

    print(f"[tts fallback piper] edge-tts failed {TTS_ATTEMPTS} times, last: {last}")
    try:
        words = _tts_piper_once(text, part)
        d, peak = assert_audio(part, "piper")
        os.replace(part, path)
        print(f"[tts piper ok {d:.2f}s peak={peak}dB words={len(words)}]")
        VOICE_ENGINES.append(f"piper {os.path.basename(PIPER_MODEL)}")
        _tts_cache_store(path, key, words, f"piper {os.path.basename(PIPER_MODEL)}")
        return words
    except Exception as e:
        if os.path.exists(part):
            os.remove(part)
        raise RuntimeError(f"tts failed: edge-tts {TTS_ATTEMPTS} attempts ({last}); piper: {e}") from e


def dur(path):
    o = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    return float(o.strip())


# ---------------------------------------------------------------- visuals
PALETTES = [((8, 12, 40), (0, 120, 255)), ((20, 8, 40), (170, 60, 255)), ((6, 30, 30), (0, 220, 170)),
            ((35, 10, 20), (255, 70, 90)), ((10, 20, 45), (255, 180, 0))]


def bg_image(i, path):
    top, acc = PALETTES[i % len(PALETTES)]
    img = Image.new("RGB", (W, H), top)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(top[k] * (1 - t * .6) + acc[k] * t * .35) for k in range(3)))
    rnd = random.Random(i * 7 + 3)
    for gx in range(0, W + 1, 90):
        d.line([(gx, 0), (gx, H)], fill=tuple(min(255, c + 18) for c in top), width=2)
    for gy in range(0, H + 1, 90):
        d.line([(0, gy), (W, gy)], fill=tuple(min(255, c + 18) for c in top), width=2)
    for _ in range(26):  # circuit nodes
        x, y = rnd.randrange(60, W - 60, 90), rnd.randrange(60, H - 60, 90)
        d.ellipse([x - 9, y - 9, x + 9, y + 9], fill=acc)
        d.line([(x, y), (x + rnd.choice([-1, 1]) * 90 * rnd.randint(1, 3), y)], fill=acc, width=4)
    img.save(path)


CLIPDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clips")


def lib():
    p = os.path.join(CLIPDIR, "manifest.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def lib_topics():
    return list(lib().keys())


def footage_bg(keyword, d, path, tmp, i):
    """Fast-cut real-footage background of length d from the stock library. Returns True on success."""
    m = lib()
    if not m:
        return False
    kw = (keyword or "").lower().strip()
    topic = kw if kw in m else next((t for t in m if kw and (kw in t or t in kw)), random.choice(list(m)))
    pool = list(m[topic])
    others = [f for t, fs in m.items() if t != topic for f in fs]
    random.shuffle(pool); random.shuffle(others)
    pool += others[:3]
    segs, t, k = [], 0.0, 0
    while t < d - 0.05:
        L = min(random.uniform(1.4, 2.3), d - t)
        if d - t - L < 0.7:
            L = d - t
        f = os.path.join(CLIPDIR, pool[k % len(pool)])
        k += 1
        total = max(dur(f), L + 0.1)
        ss = random.uniform(0, max(0, total - L - 0.05))
        sp = os.path.join(tmp, f"seg{i}_{k}.mp4")
        zoom = random.choice(["1.0", "1.08"])
        vf = (f"scale={W*1.12:.0f}:{H*1.12:.0f}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"eq=brightness=-0.05:contrast=1.08:saturation=1.15,setsar=1,fps=30")
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", f"{ss:.2f}", "-t", f"{L:.2f}", "-i", f,
                               "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                               "-pix_fmt", "yuv420p", sp])
        segs.append(sp)
        USED_CLIPS.append({"file": os.path.basename(f), "md5": _md5(f), "used_seconds": round(L, 2)})
        t += L
    lst = os.path.join(tmp, f"segs{i}.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in segs))
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", path])
    return True


SAFE_TOP = 115          # ٦٪ من ١٩٢٠ — الكارت والكابشن مبيعدّوش فوق منها
SAFE_SIDE = 65          # ٦٪ من ١٠٨٠ لكل ناحية
SAFE_BOTTOM = 58        # ٣٪ من تحت — مساحة شريط الإفصاح


VOICE_ENGINES = []      # أنهى محرك صوت عمل الفيديو — بيتكتب فى الـmanifest عشان إعادة الرندر بعدين
CAPTION_TEMPLATE_VERSION = "caption_template v2 (2026-12-10, بيشوي): top 115 / bottom 1845 / side 65 / bar 1344-1536 / size_min 64"

USED_CLIPS = []          # كل مقطع دخل الرندر: اسمه + md5 + المدة المستخدمة


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def assert_bottom_clear(png_path, y_limit=int(H * 0.97)):
    """فحص هندسى دقيق: مفيش أى بكسل مرسوم تحت خط الـ٣٪ فى طبقة نص/شريط. بيرمى لو فيه."""
    a = Image.open(png_path).convert("RGBA")
    alpha = a.split()[-1].load()
    w, h = a.size
    for y in range(y_limit, h):
        for x in range(0, w, 2):
            if alpha[x, y]:
                raise SystemExit("REFUSED: طبقة %s فيها رسم تحت %dpx (y=%d) — برّه القالب"
                                 % (png_path, y_limit, y))
    return True


def check_bottom_strip(video_path, samples=10, ratio_max=0.005, bright=150):
    """بوابة آخر ٣٪ — ترفض أى علامة أو نص فاتح محروق فى الشريط السفلى.

    المقطع بيقص ٣٪ من تحت عند التركيب، فالمفروض الشريط يبقى خلفية. بناخد
    samples فريم موزّعة على الفيديو ونقيس نسبة البكسلات الفاتحة فى الشريط.
    """
    D = dur(video_path)
    bad = []
    for n in range(samples):
        t = D * (n + 0.5) / samples
        frame = os.path.join(os.path.dirname(video_path) or ".", ".strip.png")
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", "%.2f" % t, "-i", video_path,
                               "-frames:v", "1", frame])
        im = Image.open(frame).convert("L")
        w, h = im.size
        strip = im.crop((0, int(h * 0.97), w, h))
        px = list(strip.getdata())
        share = sum(1 for v in px if v > bright) / len(px)
        os.remove(frame)
        if share > ratio_max:
            bad.append((round(t, 1), round(share * 100, 2)))
    if bad:
        raise SystemExit("REFUSED: الشريط السفلى (آخر ٣٪) فيه عنصر فاتح محروق — فريمات: %s" % bad[:5])
    return True


def text_png(text, path, top=CT.TOP_MIN, size_max=120, size_min=64, fill=CT.WHITE, stroke=CT.STROKE_W,
             bottom_max=CT.BOTTOM_MAX):
    """يرسم النص بقواعد caption_template: لف + تصغير لحد ما يدخل، وإلا CaptionError (مفيش ملف يتطلع).

    top = مكان أول بكسل نص (مش مركز البلوك). fill = لون النص المرسوم، و`check` بيقيس نفس اللون.
    """
    ensure_template_font()
    size, font, spacing, lines, y = CT.fit(text, top=top, bottom_max=bottom_max,
                                          size_max=size_max, size_min=size_min, stroke=stroke)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=fill + (255,), anchor="ma",
               stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
        y += spacing
    img.save(path)
    assert_bottom_clear(path)
    flat = Image.new("RGB", (W, H), (0, 0, 0))
    flat.paste(img, (0, 0), img)
    box = CT.check(flat, top=top, bottom_max=bottom_max, fill=fill)   # يقيس بعد الرسم ويرفع لو خرجت عن الحدود
    TEXT_LAYERS.append({"png": path, "box": box, "top": top, "bottom_max": bottom_max, "fill": fill})
    return {"size": size, "lines": len(lines), "ink": box}


def disclosure_png(path, alpha=190, size=48):
    """شريط الإفصاح 1344–1536 كطبقة شفافة — ستارة مش بلوك أسود على اللقطات الفاتحة."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([0, CT.BAR_TOP, W, CT.BAR_BOT], fill=(8, 8, 12, alpha))
    font = CT._font(size)
    lines = CT.wrap(CT.DISCLOSURE, font, W - 2 * CT.SIDE_MARGIN)
    spacing = int(round(size * 1.2))
    block_h = spacing * len(lines)
    if CT.BAR_TOP + block_h > CT.BAR_BOT:
        raise CT.CaptionError("disclosure text %d px taller than its band" % block_h)
    y = CT.BAR_TOP + (CT.BAR_BOT - CT.BAR_TOP - block_h) // 2
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=(255, 255, 255, 255), anchor="ma")
        y += spacing
    img.save(path)
    assert_bottom_clear(path)
    return {"bar": (CT.BAR_TOP, CT.BAR_BOT), "lines": len(lines), "alpha": alpha}


CAPTION_TOP = 1120       # أول بكسل كابشن — الكابشن بيقعد فوق شريط الإفصاح (1344) ومايعدّيش 1845


TEXT_LAYERS = []          # كل طبقة نص اترسمت — البوابة الحاكمة بتقيسها قبل الرفع


def assert_text_layers():
    """البوابة الحاكمة: طبقة النص نفسها، مش الفيديو النهائى."""
    if not TEXT_LAYERS:
        raise SystemExit("REFUSED: مفيش طبقة نص اتسجلت — البوابة مش قادرة تحكم، فمفيش رفع")
    bad = []
    for lay in TEXT_LAYERS:
        img = Image.open(lay["png"]).convert("RGBA")
        try:
            CT.check(img, top=lay["top"], bottom_max=lay["bottom_max"], fill=lay["fill"])
        except CT.CaptionError as e:
            bad.append((lay["png"], str(e), lay["box"]))
    if bad:
        for png, msg, box in bad[:8]:
            print(f"[text gate] FAIL {os.path.basename(png)}: {msg} | bbox={box}")
        raise SystemExit(f"REFUSED: {len(bad)} طبقة نص خارج الحد الآمن — مفيش رفع")
    tops=[l["box"]["top"] for l in TEXT_LAYERS if l["box"]]
    bots=[l["box"]["bottom"] for l in TEXT_LAYERS if l["box"]]
    print(f"[text gate] PASS | {len(TEXT_LAYERS)} طبقة | أول بكسل {min(tops)} (الحد {CT.TOP_MIN}) · "
          f"آخر بكسل {max(bots)} (الحد {CT.BOTTOM_MAX})")



def measure_text_bands(path, samples=8):
    """يقيس أعلى وأوطى صف فيه بكسل نص فى الماستر نفسه — بديل سجل الرندر لما الماستر ييجى جاهز.

    بيرجع (top, bottom) أو None لو مقدرش يشوف نص خالص (ساعتها البوابة مش هتعدّى على العميان).
    """
    tmpd = os.path.join(HERE, "tmp", "textmeas")
    os.makedirs(tmpd, exist_ok=True)
    d = dur(path)
    tops, bots = [], []
    for k in range(samples):
        t = d * (k + 0.5) / samples
        png = os.path.join(tmpd, f"f{k}.png")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", path,
                        "-frames:v", "1", png], check=True)
        img = Image.open(png).convert("L")
        small = img.resize((270, img.height))
        rows = []
        for y in range(small.height):
            hist = small.crop((0, y, 270, y + 1)).histogram()
            if sum(hist[235:]) >= 3:          # بكسل قريب من الأبيض = نص
                rows.append(y)
        if rows:
            tops.append(min(rows)); bots.append(max(rows))
    if not tops:
        return None
    return min(tops), max(bots)


QA_TEXT_FIELD = "qa_text"          # تذكرة صلاح للنص: {"by":..., "at":..., "says":"..."}
QA_TEXT_NEEDLE = "الكروت والإفصاح"  # لازم التذكرة تقول صريح إنهم اتأكدوا على البكسل


def text_gate_for_master(path, data):
    """بوابة النص لما الماستر جاهز: قياس بكسل على الماستر، أو تذكرة QA نص صريحة. مش الاتنين = رفض."""
    m = measure_text_bands(path)
    if m and CT.TOP_MIN <= m[0] and m[1] <= CT.BOTTOM_MAX:
        print(f"[text gate] PASS (قياس على الماستر) | أول بكسل {m[0]} (الحد {CT.TOP_MIN}) · "
              f"آخر بكسل {m[1]} (الحد {CT.BOTTOM_MAX})")
        return
    why = "مفيش نص اتشاف فى الماستر" if not m else f"القياس طلع {m[0]}–{m[1]} وده برّه الحد"
    qa = data.get(QA_TEXT_FIELD) or {}
    says = str(qa.get("says") or "")
    if says and QA_TEXT_NEEDLE in says and str(qa.get("by") or "").strip():
        print(f"[text gate] PASS (بتذكرة QA من {qa.get('by')}) | القياس المباشر: {why}")
        return
    raise SystemExit(
        f"REFUSED: {why}، ومفيش تذكرة QA نص صريحة. المطلوب: قياس بكسل نضيف على الماستر، "
        f"أو حقل {QA_TEXT_FIELD} فى الباكدج فيه by + says بيقول إن «{QA_TEXT_NEEDLE}» اتأكدوا على البكسل. "
        f"مفيش رفع من غير واحد منهم.")


def render_scene(i, sc, words, audio_path, d, tmp):
    """Returns path of scene mp4 (video+audio), length d seconds."""
    base = os.path.join(tmp, f"bg{i}")
    clip = base + ".mp4"
    vf_in = []
    if footage_bg(sc.get("keyword", ""), d, clip, tmp, i):
        vf_in = ["-i", clip]
        # قص ٣٪ من تحت عند التركيب — علامة pollinations.ai بتتحرق جوه مقطع الستوك نفسه
        bgf = "[0:v]crop=iw:ih*0.97:0:0,scale=%d:%d,setsar=1[bg]" % (W, H)
    else:
        bg_image(i, base + ".png")
        vf_in = ["-loop", "1", "-i", base + ".png"]
        z = "zoompan=z='1+0.0009*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=30" % (W, H)
        bgf = f"[0:v]{z},setsar=1[bg]"
    inputs = vf_in
    # on-screen keyword card (top) and caption chunks (center-low)
    overlays = []
    if sc.get("on_screen"):
        p = os.path.join(tmp, f"os{i}.png")
        text_png(sc["on_screen"], p, top=330, size_max=120, size_min=64, fill=CT.WHITE)
        overlays.append((p, 0.0, d))
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= 3 or w[0].endswith(("،", ".", "؟", "!")):
            chunks.append(cur); cur = []
    if cur:
        chunks.append(cur)
    for k, ch in enumerate(chunks):
        start = ch[0][1]
        end = chunks[k + 1][0][1] if k + 1 < len(chunks) else d
        p = os.path.join(tmp, f"cap{i}_{k}.png")
        text_png(" ".join(w[0] for w in ch), p, top=CAPTION_TOP, bottom_max=CT.BAR_TOP - 14,
                 size_max=104, size_min=54, fill=CT.FILL)
        overlays.append((p, start, end))
    dp = os.path.join(tmp, f"disc{i}.png")
    disclosure_png(dp)
    overlays.append((dp, 0.0, d))
    cmd = ["ffmpeg", "-y", "-v", "error"] + inputs
    for p, _, _ in overlays:
        cmd += ["-i", p]
    cmd += ["-i", audio_path]
    fc = [bgf]
    last = "bg"
    for n, (p, s, e) in enumerate(overlays):
        fc.append(f"[{last}][{n + 1}:v]overlay=0:0:enable='between(t,{s:.2f},{e:.2f})'[o{n}]")
        last = f"o{n}"
    out = os.path.join(tmp, f"scene{i}.mp4")
    cmd += ["-filter_complex", ";".join(fc), "-map", f"[{last}]", "-map", f"{len(overlays) + 1}:a",
            "-t", f"{d:.2f}", "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", out]
    subprocess.check_call(cmd)
    return out



# ---------------------------------------------------------------- dead air (ES-029)
# كل مشهد كان بياخد dur(audio) + 0.25 وبيتحقن صمت edge-tts من الأول والآخر:
# ١٫٣ ثانية صمت عند كل تحوّل بين كروت، والكارت بيتقلب فى نصه.
HEAD_PAD = 0.15      # أول كلمة تبدأ فى أول ٠٫١٥ ثانية
TAIL_PAD = 0.15      # المسافة الكلية بين الكروت = HEAD_PAD + TAIL_PAD = ٠٫٣٠ ثانية
MAX_INTERNAL_GAP = 0.30  # أطول وقفة جوه المشهد — edge-tts بيسيب ٠٫٥ ثانية بين الجمل
DEAD_AIR_LIMIT = 0.50  # أطول صمت مسموح فى الماستر — فوق كده مفيش نشر


def _silences(path, db="-45dB", mn=0.05):
    pr = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-vn", "-af",
                         f"silencedetect=noise={db}:d={mn}", "-f", "null", "-"],
                        capture_output=True, text=True)
    out, cur = [], None
    for ln in pr.stderr.splitlines():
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

    القص بالـatrim + concat (مش silenceremove) عشان الناتج محسوب مش تقريبى.
    يرجّع (dst, lead, internal) — internal = [(a, b, cut)] لزحزحة توقيتات الكلمات.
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
    """يحوّل توقيتات الكلمات من زمن الصوت الخام لزمن الصوت المعالَج."""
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


def assert_no_dead_air(path, limit=None):
    """بوابة ما قبل الرفع: صمت أطول من limit فى الماستر = مفيش نشر."""
    limit = DEAD_AIR_LIMIT if limit is None else limit
    sil = _silences(path, mn=0.10)
    longest = max((b - a for a, b in sil), default=0.0)
    if longest > limit:
        raise SystemExit("صمت %.2fs فى الماستر (الحد %.2fs) — الكارت بيتقلب فى نص الصمت"
                         % (longest, limit))
    print(f"[dead air] أطول صمت {longest:.2f}s — تمام (الحد {limit:.2f}s)")


def _spoken(text):
    """Digits spoken as words. chatterbox reads a bare number as a number, not as narration."""
    ones = ["صفر", "واحد", "اتنين", "تلاتة", "أربعة", "خمسة", "ستة", "سبعة", "تمانية", "تسعة"]
    teens = ["عشرة", "حداشر", "اتناشر", "تلتاشر", "أربعتاشر", "خمستاشر", "ستاشر",
             "سبعتاشر", "تمنتاشر", "تسعتاشر"]
    tens = ["", "", "عشرين", "تلاتين", "أربعين", "خمسين", "ستين", "سبعين", "تمنين", "تسعين"]
    hund = ["", "مية", "ميتين", "تلتمية", "أربعمية", "خمسمية", "ستمية", "سبعمية", "تمنممية", "تسعمية"]

    def below100(n):
        if n < 10:
            return ones[n]
        if n < 20:
            return teens[n - 10]
        t, o = divmod(n, 10)
        return tens[t] + (" و" + ones[o] if o else "")

    def under1000(n):
        parts = []
        q, n = divmod(n, 100)
        if q:
            parts.append(hund[q])
        if n:
            parts.append(below100(n))
        return " و".join(parts) if parts else ones[0]

    def words(n):
        if n == 0:
            return ones[0]
        parts = []
        # الملايين: من غيرها 3,000,000 كانت بتفشل وبتفضل أرقام على الشاشة
        if n >= 1000000:
            q, n = divmod(n, 1000000)
            parts.append("مليون" if q == 1 else under1000(q) + " مليون")
        if n >= 1000:
            q, n = divmod(n, 1000)
            parts.append("ألف" if q == 1 else under1000(q) + " آلاف")
        if n:
            parts.append(under1000(n))
        return " و".join(parts)

    def _part(part):
        part = part.replace(",", "")
        if not part:
            return ""
        return words(int(part))

    def swap(m):
        raw = m.group(0)
        try:
            if "." not in raw:
                return _part(raw)
            # الكسر العشرى بيتقرا زى ما هو منطوق: «اتنين فاصلة خمسة» مش ٢٥.
            # أكتر من فاصلة واحدة (1.2.3): الجزء الأول والجزء الأخير بس.
            bits = raw.split(".")
            first, last = bits[0], bits[-1]
            a, b = _part(first), _part(last)
            if not a:
                return b or raw
            if not b:
                return a
            return a + " فاصلة " + b
        except Exception:
            return raw

    out = re.sub(r"\d[\d,\.]*", swap, text)
    if re.search(r"\d", out):
        print(f"[chatterbox] رقم فضل فى السطر: {text[:60]}")
    return out


def _load_chatterbox():
    """Base chatterbox weights, then the Egyptian NAMAA weights on top.

    ES-042's working code: the base model is loaded by from_pretrained, and NAMAA is
    loaded with load_state_dict - never by passing the repo id to from_pretrained.
    """
    from huggingface_hub import snapshot_download
    from safetensors.torch import load_file
    from chatterbox import mtl_tts

    ck = snapshot_download(repo_id=CHATTERBOX_MODEL, revision=CHATTERBOX_REVISION)
    model = mtl_tts.ChatterboxMultilingualTTS.from_pretrained(device=CHATTERBOX_DEVICE)
    model.t3.load_state_dict(load_file(ck + "/t3_mtl23ls_v2.safetensors", device=CHATTERBOX_DEVICE))
    model.t3.to(CHATTERBOX_DEVICE).eval()
    print(f"[chatterbox] {CHATTERBOX_MODEL}@{CHATTERBOX_REVISION[:8]} on {CHATTERBOX_DEVICE} ref={CHATTERBOX_REF}")
    return model


def _chatterbox_post(raw_path, out_path):
    """Trim silence at -45 dB, 5 ms fades, ceiling -1.5 dBFS with gain down only.

    No limiter and no loudnorm: the reference voice is already levelled, and a limiter
    colours it. Gain only ever goes down, so nothing clips.
    """
    trimmed = raw_path + ".trim.wav"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", raw_path, "-af",
         "silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB:detection=peak,"
         "areverse,"
         "silenceremove=start_periods=1:start_duration=0:start_threshold=-45dB:detection=peak,"
         "areverse",
         "-ar", "48000", "-ac", "1", trimmed],
        check=True,
    )
    d = dur(trimmed)
    if d <= MIN_AUDIO_SECONDS:
        raise RuntimeError(f"chatterbox line came back silent after trim ({d:.2f}s)")
    _, peak = assert_audio(trimmed, "chatterbox")
    fade_out = max(d - 0.005, 0.0)
    af = f"afade=t=in:st=0:d=0.005,afade=t=out:st={fade_out:.3f}:d=0.005"
    if peak > -1.5:
        af += f",volume={(-1.5 - peak):.2f}dB"
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", trimmed, "-af", af,
         "-ar", "48000", "-ac", "1", out_path],
        check=True,
    )
    os.remove(trimmed)
    return out_path


def _chatterbox_synth(model, text, out_path):
    """One line through chatterbox, post-processed, written to out_path as 48k wav.

    model.sr is 24000. Skipping the resample makes every line slow and low, so it is not optional.
    """
    import soundfile as sf
    import torchaudio

    if not os.path.exists(CHATTERBOX_REF):
        raise RuntimeError(f"chatterbox reference clip missing: {CHATTERBOX_REF}")

    wav = model.generate(
        _spoken(text),
        language_id="ar",
        exaggeration=0.5,
        cfg_weight=0.5,
        audio_prompt_path=CHATTERBOX_REF,
    )
    a = wav.detach().cpu().float()
    if a.dim() == 2:
        a = a.squeeze(0)
    x = torchaudio.functional.resample(a, model.sr, 48000).numpy()
    raw = out_path + ".raw.wav"
    sf.write(raw, x, 48000, subtype="PCM_24")
    _chatterbox_post(raw, out_path)
    os.remove(raw)
    return out_path


def prefill_chatterbox(scenes, tmp):
    """Load chatterbox once and render every scene line into the cache before the scene loop.

    Doing it here keeps render_scene, the manifest and the resume logic untouched: by the
    time build() reaches _tts, every line is already a cache hit.
    """
    os.makedirs(TTS_CACHE, exist_ok=True)
    model = _load_chatterbox()
    missing = []
    for i, sc in enumerate(scenes):
        text = sc["narration"].strip()
        key = tts_cache_key(text)
        wav_path = os.path.join(TTS_CACHE, key + ".wav")
        words_path = os.path.join(TTS_CACHE, key + ".words.json")
        if os.path.exists(wav_path) and os.path.exists(words_path):
            continue
        try:
            _chatterbox_synth(model, text, wav_path)
            d, peak = assert_audio(wav_path, "chatterbox")
            toks = text.split()
            total = sum(len(t) for t in toks) or 1
            words, at = [], 0.0
            for t in toks:
                span = d * len(t) / total
                words.append((t, round(at, 3), round(at + span, 3)))
                at += span
            with open(words_path, "w", encoding="utf-8") as f:
                json.dump(words, f, ensure_ascii=False)
            with open(os.path.join(TTS_CACHE, key + ".engine"), "w", encoding="utf-8") as f:
                f.write(f"chatterbox {CHATTERBOX_MODEL}@{CHATTERBOX_REVISION[:8]}")
            print(f"[chatterbox {i}] {d:.2f}s peak={peak}dB")
        except Exception as e:
            missing.append((i, str(e)[:200]))
    del model
    if missing:
        raise RuntimeError(f"chatterbox prefill failed for {len(missing)} line(s): {missing[:3]}")


def build(data, tmp):
    os.makedirs(tmp, exist_ok=True)
    scenes = data["scenes"][:int(os.getenv("MAXSCENES", "99"))]
    if ENGINE == "chatterbox":
        prefill_chatterbox(scenes, tmp)
    parts = []
    for i, sc in enumerate(scenes):
        if os.getenv('RESUME') and os.path.exists(os.path.join(tmp, f'scene{i}.mp4')):
            parts.append(os.path.join(tmp, f'scene{i}.mp4')); continue
        raw = os.path.join(tmp, f"a{i}.mp3")
        words = asyncio.run(_tts(sc["narration"], raw))
        ap, lead, internal = normalize_audio(raw, os.path.join(tmp, f"a{i}.wav"))
        words = shift_words(words, lead, internal)
        d = dur(ap)
        parts.append(render_scene(i, sc, words, ap, d, tmp))
    # Every scene's narration is checked once more here: a resumed scene may already carry its audio,
    # and a scene that came back silent must stop the run before anything is assembled or uploaded.
    audios = [os.path.join(tmp, f"a{i}.mp3") for i in range(len(scenes))]
    checked = [ap for ap in audios if os.path.exists(ap)]
    for i, ap in enumerate(checked):
        assert_audio(ap, f"scene {i}")
    print(f"[audio check] {len(checked)}/{len(audios)} scene audio files verified")
    lst = os.path.join(tmp, "list.txt")
    open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
    out = os.path.join(OUT, "short.mp4")
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out])
    return out


# ---------------------------------------------------------------- upload
def build_description(data):
    d = data.get("description", "").strip()
    if data.get("_source") == "package":
        return d                      # كلام الباكدج بالحرف: مفيش هاشتاج ولا سطر بنضيفه من عندنا
    if AFF:
        d += "\n\nالروابط في أول تعليق (لينك أفلييت)."
    return d + "\n\n#Shorts #تقني"


def parse_publish_at(value, now=None):
    """Validate PUBLISH_AT before the expensive part of the run starts.

    An unparseable, timezone-less or past time is knowable here, so it must never become a
    finished video that fails at the last step.
    """
    from datetime import datetime, timezone, timedelta
    raw = (value or "").strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise SystemExit(f"REFUSED: PUBLISH_AT '{raw}' is not an RFC3339 time. "
                         "Fix: set it like 2026-12-11T10:00:00Z, or unset it to publish now.")
    if dt.tzinfo is None:
        raise SystemExit(f"REFUSED: PUBLISH_AT '{raw}' has no timezone, so it means nothing. "
                         "Fix: add Z or an offset, e.g. 2026-12-11T10:00:00Z.")
    now = now or datetime.now(timezone.utc)
    if dt <= now + timedelta(seconds=60):
        raise SystemExit(f"REFUSED: PUBLISH_AT '{raw}' is not in the future "
                         f"(it is {now.strftime('%Y-%m-%dT%H:%M:%SZ')} now). "
                         "Fix: pick a later time, or unset it to publish now.")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def verify_schedule(yt, vid, expected):
    """A scheduled upload counts as a success only if YouTube kept the publish time.

    A private video with no publishAt is indistinguishable from a scheduled one in the
    uploader's own output, so the field has to be read back from the API. The failure text
    names the next step so a 2am reader does not have to open a ticket.
    """
    got = yt.videos().list(part="status", id=vid).execute()["items"][0]["status"]
    actual_at, privacy = got.get("publishAt"), got.get("privacyStatus")
    if actual_at == expected and privacy == "private":
        print(f"schedule verified: {vid} publishAt={actual_at} privacy={privacy}")
        return got
    if not actual_at:
        raise SystemExit(f"FAILED: video {vid} uploaded private but YouTube reports publishAt=<null>. "
                         "It will never go live. Fix: set publishAt in Studio, or delete and re-upload with PUBLISH_AT set.")
    if actual_at != expected:
        raise SystemExit(f"FAILED: video {vid} reports publishAt={actual_at} but {expected} was requested. "
                         "It will go live at the wrong time. Fix: correct the publish time in Studio, "
                         "or delete and re-upload with PUBLISH_AT set.")
    raise SystemExit(f"FAILED: video {vid} has publishAt={actual_at} but privacy={privacy}, so the schedule does not hold. "
                     "Fix: set privacyStatus back to private in Studio, or delete and re-upload.")


def upload(path, data):
    # الجيت جوه دالة الرفع نفسها مش فى الـCLI: أى مسار بيوصل لـupload() بيعدّى من هنا
    assert_pixels(path)
    import httplib2
    from google.oauth2.credentials import Credentials
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build as gbuild
    from googleapiclient.http import MediaFileUpload
    creds = Credentials.from_authorized_user_info(json.loads(os.environ["YT_TOKEN_JSON"]))
    # every YouTube call gets a hard timeout: a stalled upload must fail the run, not hang it
    yt = gbuild("youtube", "v3", http=AuthorizedHttp(creds, http=httplib2.Http(timeout=UPLOAD_TIMEOUT)))
    raw_title = str(data.get("title", "")).strip()
    # الباكدج محسوب بالحرف: بنرفض بدل ما نقص منه
    title = raw_title if data.get("_source") == "package" else raw_title[:95]
    desc = build_description(data)
    status = {"privacyStatus": os.getenv("PRIVACY_STATUS", "public"), "selfDeclaredMadeForKids": False}
    if PUBLISH_AT:                       # a scheduled release must be private until its publish time
        status["privacyStatus"] = "private"
        status["publishAt"] = PUBLISH_AT
    body = {"snippet": {"title": title, "description": desc, "tags": data.get("tags", [])[:15], "categoryId": "28",
                        "defaultLanguage": "ar", "defaultAudioLanguage": "ar"},
            "status": status}
    req = yt.videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(path, chunksize=-1, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk(num_retries=3)   # resumable: a dropped chunk resumes, it never duplicates
    print("uploaded", resp["id"])
    vid = resp["id"]
    if PUBLISH_AT:
        verify_schedule(yt, vid, PUBLISH_AT)
    if AFF:
        try:
            links = "\n".join(x.strip() for x in AFF.split(",") if x.strip())
            yt.commentThreads().insert(part="snippet", body={"snippet": {"videoId": vid,
                "topLevelComment": {"snippet": {"textOriginal": links + "\nلينك أفلييت"}}}}).execute()
        except Exception as e:  # needs youtube.force-ssl scope; pin by hand in Studio (API cannot pin)
            print("first comment failed:", e)
    return vid


# ---------------------------------------------------------------- pixel gate (ES-029)
def assert_pixels(path):
    """بوابة البكسل الحاكمة — أى FAIL من qa_pixels يمنع الرفع، بما فيه نزيف الحواف.

    الشريط برّه مكانه = رفض، ونص/رسم بيتقص عند أى حافة = رفض برضه. البوابة كانت
    بتطبع النزيف وتكمّل، وده اللي عدّى PkL63h6wOTQ بحواف مقطوعة.
    """
    import qa_pixels
    r = qa_pixels.check(path)
    b = r.get("bleed") or {}
    print(f"[qa_pixels] verify | bleed top {b.get('top')}% · bottom {b.get('bottom')}% · "
          f"left {b.get('left')}% · right {b.get('right')}% | strip {r.get('strip')} "
          f"(المسموح {r.get('strip_gate')})")
    if r.get("verdict") != "PASS":
        reasons = r.get("reasons") or ["فشل من غير سبب مفسّر"]
        for reason in reasons:
            print(f"[qa_pixels] سبب: {reason}")
        raise SystemExit("REFUSED: الماستر ما عدّاش بوابة البكسل (%s) — مفيش رفع" % "; ".join(reasons))
    print("[qa_pixels] PASS — الشريط فى مكانه ومفيش نزيف فى الهامش")

def main():
    global PUBLISH_AT
    t0 = time.time()
    if PUBLISH_AT:
        PUBLISH_AT = parse_publish_at(PUBLISH_AT)
        requested = os.getenv("PRIVACY_STATUS", "").strip()
        if requested and requested != "private":
            raise SystemExit(f"REFUSED: PUBLISH_AT schedules a private release, but PRIVACY_STATUS is "
                             f"'{requested}'. Fix: unset one of them.")
        print(f"schedule: release set for {PUBLISH_AT}")
    tmp = os.path.join(HERE, "tmp")
    os.makedirs(tmp, exist_ok=True)
    cache = os.path.join(tmp, "data.json")
    if PACKAGE:
        data = load_package(PACKAGE)
        print(f"[package] {PACKAGE} — العنوان والوصف والتاجز من الباكدج بالحرف (مفيش توليد)")
        json.dump(data, open(cache, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    elif os.getenv("RESUME") and os.path.exists(cache):
        data = json.load(open(cache, encoding="utf-8"))
    else:
        data = make_script()
        json.dump(data, open(cache, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(data, ensure_ascii=False, indent=1))
    master = package_master(data) if data.get("_source") == "package" else None
    if master:
        path = master
        print(f"[master] الماستر المعتمد من الباكدج: {os.path.basename(path)} — مفيش رندر، الماستر بيتنشر زى ما هو")
        text_gate_for_master(path, data)     # بوابة النص بتقيس الماستر نفسه بدل سجل الرندر
    else:
        path = build(data, tmp)
    print("video:", path, round(dur(path), 1), "s")
    man = os.path.join(os.path.dirname(path) or ".", "short.manifest.json")
    json.dump({"master": os.path.basename(path), "master_md5": _md5(path), "clips": USED_CLIPS,
               "caption_template_version": CAPTION_TEMPLATE_VERSION,
               "voice_engine": " + ".join(sorted(set(VOICE_ENGINES))) or "غير مسجل"},
              open(man, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("manifest:", man, "| clips:", len(USED_CLIPS))
    # Both pre-upload gates run in dry mode too: a dry run that skips the gates tests the wrong thing.
    if not master:
        assert_text_layers()              # البوابة الحاكمة: طبقة النص قبل أى حاجة تانية
                                          # (مع ماستر جاهز البوابة اتحققت منه فوق بالقياس أو بتذكرة QA)
    assert_audio(path, "master")          # no upload without a real audio track in the master
    check_bottom_strip(path)              # بوابة آخر ٣٪ قبل الرفع — أى علامة أو نص برّه القالب = مفيش رفع
    assert_no_dead_air(path)              # صمت > ٠٫٥s بين الكروت = الفيديو بيحرق احتفاظه، مفيش رفع
    assert_pixels(path)                   # بوابة البكسل — نص بيتقص من الحواف = مفيش رفع
    if os.getenv("DRY_RUN", "1").strip().lower() in ("1", "true"):
        print(f"[dry run] would upload: 1 video | title: {data['title']} | "
              f"master: {os.path.basename(path)} {dur(path):.1f}s | build: {time.time() - t0:.1f}s | "
              f"gates: audio OK, bottom-3% OK, pixels OK | no upload")
        return
    today = datetime.datetime.now(CAIRO).date().isoformat()
    if any(h.get("date") == today and h.get("id") for h in load_hist()):
        sys.exit("فيديو النهاردة اترفع بالفعل — قاعدة فيديو واحد في اليوم")
    vid = upload(path, data)
    h = load_hist(); h.append({"date": today, "title": data["title"], "pillar": data.get("_pillar"), "id": vid}); save_hist(h)


if __name__ == "__main__":
    main()
