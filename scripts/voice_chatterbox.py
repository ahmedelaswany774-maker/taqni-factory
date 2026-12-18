#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""صوت تقني — Chatterbox (NAMAA Egyptian) + العينة ١ كمرجع.

بيشتغل على رَنر GitHub (ذاكرة كافية)، مش على الصندوق المحلى (١ جيجا).
يدعم ملف مشاهد مستقل عبر --spec لتوليد كل مقاطع التعليق الصوتي دفعة واحدة.

  python scripts/voice_chatterbox.py --spec scripts/powerbank_scenes.json --out voice_out
""" 
import argparse
import json
import os
import time

import torch
import torchaudio

from assemble_voice_master import selection

REPO = "NAMAA-Space/NAMAA-Egyptian-TTS"
CKPT = "t3_mtl23ls_v2.safetensors"


def load():
    from huggingface_hub import snapshot_download
    from safetensors.torch import load_file
    from chatterbox import mtl_tts

    t0 = time.time()
    ck = snapshot_download(repo_id=REPO)
    m = mtl_tts.ChatterboxMultilingualTTS.from_pretrained(device="cpu")
    m.t3.load_state_dict(load_file(os.path.join(ck, CKPT), device="cpu"))
    m.t3.to("cpu").eval()
    print("engine loaded in %.1fs" % (time.time() - t0), flush=True)
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", default="", help="أرقام المشاهد مفصولة بمسافة (فاضى = الكل)")
    ap.add_argument("--spec", default="scripts/router_scenes.json")
    ap.add_argument("--ref", default="assets/voice_sample_1.mp3")
    ap.add_argument("--out", default="voice_out")
    args = ap.parse_args()

    scenes = json.load(open(args.spec, encoding="utf-8"))["scenes"]
    try:
        want = selection(scenes, args.scenes)
    except ValueError as exc:
        ap.error(str(exc))
    os.makedirs(args.out, exist_ok=True)
    model = load()
    report = []
    for i in want:
        text = scenes[i]["narration"]
        t0 = time.time()
        torch.manual_seed(1000 + i)
        wav = model.generate(text, language_id="ar", audio_prompt_path=args.ref,
                             exaggeration=0.5, cfg_weight=0.5)
        path = os.path.join(args.out, "a%d.wav" % i)
        torchaudio.save(path, wav.detach().cpu(), model.sr)
        dur = wav.shape[-1] / model.sr
        secs = time.time() - t0
        report.append({"scene": i, "seconds": round(dur, 2), "cpu_seconds": round(secs, 1),
                       "realtime_factor": round(secs / dur, 1)})
        print("scene %d: %.1fs audio in %.0fs CPU (%.1fx)" % (i, dur, secs, secs / dur), flush=True)
    json.dump(report, open(os.path.join(args.out, "voice_report.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
