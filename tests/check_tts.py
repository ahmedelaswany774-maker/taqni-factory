#!/usr/bin/env python3
"""Checks for the narration path in tech_bot.py: retries, fallback provider, and the hard stops.

Run with the standard library only:  python3 tests/check_tts.py
Each case simulates a failure the speech service can produce in production, so the behaviour is
proven without waiting on the network.
"""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TTS_BACKOFF_SECONDS", "0,0,0,0,0")   # no real waiting in tests
import tech_bot  # noqa: E402


def make_mp3(path, seconds=1.2, silent=False):
    """A real, probe-able mp3 so validation runs against actual audio, not a stub."""
    src = "anullsrc=r=24000:cl=mono" if silent else "sine=frequency=440:sample_rate=24000"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src,
                    "-t", str(seconds), "-c:a", "libmp3lame", "-q:a", "6", "-f", "mp3", path],
                   check=True)
    return path


class TTSFailures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        tech_bot.TTS_CACHE = os.path.join(self.tmp, "cache")
        self.out = os.path.join(self.tmp, "a0.mp3")
        self._edge = tech_bot._tts_edge_once
        self._piper = tech_bot._tts_piper_once

    def tearDown(self):
        tech_bot._tts_edge_once = self._edge
        tech_bot._tts_piper_once = self._piper
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tts(self, text="اختبار الصوت"):
        return asyncio.run(tech_bot._tts(text, self.out))

    # (أ) the service stumbles and recovers: attempts 1-4 fail, 5 succeeds
    def test_retry_then_success(self):
        calls = {"n": 0}

        async def flaky(text, path):
            calls["n"] += 1
            if calls["n"] < 5:
                raise tech_bot.edge_tts.exceptions.ConnectionClosedBeforeAudio("closed")
            make_mp3(path)
            return [("اختبار", 0.0, 0.6), ("الصوت", 0.6, 1.2)]

        tech_bot._tts_edge_once = flaky
        words = self.run_tts()
        self.assertEqual(calls["n"], 5, "expected exactly 5 attempts")
        self.assertTrue(os.path.exists(self.out), "audio was not written")
        self.assertFalse(os.path.exists(self.out + ".part"), "a .part file was left behind")
        self.assertEqual(len(words), 2)
        d, peak = tech_bot.probe_audio(self.out)
        self.assertGreater(d, 0.5)
        self.assertGreater(peak, -50)

    # (ب) edge-tts never recovers -> Piper produces the audio and captions still get timings
    def test_piper_fallback(self):
        async def dead(text, path):
            raise tech_bot.edge_tts.exceptions.ConnectionClosedBeforeAudio("closed")

        calls = {"n": 0}

        def piper(text, path):
            calls["n"] += 1
            make_mp3(path)
            return tech_bot.even_words(text, 1.2)

        tech_bot._tts_edge_once = dead
        tech_bot._tts_piper_once = piper
        words = self.run_tts("عشان تحافظ على جهازك تابع قناة تقني")
        self.assertTrue(os.path.exists(self.out))
        self.assertGreaterEqual(len(words), 5, "piper path must still yield word timings")
        self.assertAlmostEqual(words[-1][2], 1.2, places=2)
        self.assertFalse(os.path.exists(self.out + ".part"))
        self.assertNotEqual(
            tech_bot.tts_cache_key("عشان تحافظ على جهازك تابع قناة تقني"),
            tech_bot.tts_cache_key("عشان تحافظ على جهازك تابع قناة تقني", engine="piper"),
            "fallback audio must not be cached under the primary Edge identity",
        )
        self.run_tts("عشان تحافظ على جهازك تابع قناة تقني")
        self.assertEqual(calls["n"], 1, "the Piper fallback cache should be reused")

    # (ج) both providers fail -> a clear error, no output, no leftovers
    def test_both_fail_is_clean(self):
        async def dead(text, path):
            raise tech_bot.edge_tts.exceptions.ConnectionClosedBeforeAudio("closed")

        def piper_dead(text, path):
            raise RuntimeError("piper not configured")

        tech_bot._tts_edge_once = dead
        tech_bot._tts_piper_once = piper_dead
        with self.assertRaises(RuntimeError) as ctx:
            self.run_tts()
        msg = str(ctx.exception)
        self.assertIn("edge-tts 6 attempts", msg)
        self.assertIn("piper", msg)
        self.assertFalse(os.path.exists(self.out), "a failed narration must not leave audio")
        self.assertFalse(os.path.exists(self.out + ".part"), "a failed narration must not leave a .part")

    # auth/quota answers are not retried at all
    def test_fatal_stops_immediately(self):
        calls = {"n": 0}

        async def denied(text, path):
            calls["n"] += 1
            raise RuntimeError("401 Unauthorized")

        tech_bot._tts_edge_once = denied
        with self.assertRaises(RuntimeError) as ctx:
            self.run_tts()
        self.assertEqual(calls["n"], 1, "a fatal error must not be retried")
        self.assertIn("not retryable", str(ctx.exception))

    # a silent file is not audio: it is rejected and the run does not publish it
    def test_silent_audio_rejected(self):
        async def silent(text, path):
            make_mp3(path, silent=True)
            return [("x", 0.0, 1.0)]

        def piper_dead(text, path):
            raise RuntimeError("piper not configured")

        tech_bot._tts_edge_once = silent
        tech_bot._tts_piper_once = piper_dead
        with self.assertRaises(RuntimeError):
            self.run_tts()
        self.assertFalse(os.path.exists(self.out))

    # the same line is not paid for twice
    def test_cache_reuse(self):
        calls = {"n": 0}

        async def once(text, path):
            calls["n"] += 1
            make_mp3(path)
            return [("اختبار", 0.0, 0.6)]

        tech_bot._tts_edge_once = once
        self.run_tts("نفس النص بالظبط")
        os.remove(self.out)
        self.run_tts("نفس النص بالظبط")
        self.assertEqual(calls["n"], 1, "a cached line must not call the provider again")
        self.assertTrue(os.path.exists(self.out))


class ChatterboxIdentity(unittest.TestCase):
    def setUp(self):
        self.original = {
            name: getattr(tech_bot, name)
            for name in (
                "ENGINE", "CHATTERBOX_REF", "CHATTERBOX_MODEL", "CHATTERBOX_REVISION",
                "CHATTERBOX_DEVICE", "CHATTERBOX_EXAGGERATION", "CHATTERBOX_CFG_WEIGHT",
            )
        }
        self.tmp = tempfile.mkdtemp()
        tech_bot.ENGINE = "chatterbox"
        tech_bot.CHATTERBOX_REF = os.path.join(self.tmp, "ref.flac")
        tech_bot.CHATTERBOX_MODEL = "NAMAA-Space/NAMAA-Egyptian-TTS"
        tech_bot.CHATTERBOX_REVISION = "revision-a"
        tech_bot.CHATTERBOX_DEVICE = "cpu"
        tech_bot.CHATTERBOX_EXAGGERATION = 0.5
        tech_bot.CHATTERBOX_CFG_WEIGHT = 0.5

    def tearDown(self):
        for name, value in self.original.items():
            setattr(tech_bot, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cache_key_tracks_reference_model_and_synthesis_settings(self):
        with open(tech_bot.CHATTERBOX_REF, "wb") as f:
            f.write(b"reference-a")
        first = tech_bot.tts_cache_key("نص الاختبار")

        with open(tech_bot.CHATTERBOX_REF, "wb") as f:
            f.write(b"reference-b")
        second = tech_bot.tts_cache_key("نص الاختبار")
        self.assertNotEqual(first, second, "changing the reference audio must invalidate cache")

        tech_bot.CHATTERBOX_REVISION = "revision-b"
        third = tech_bot.tts_cache_key("نص الاختبار")
        self.assertNotEqual(second, third, "changing the model revision must invalidate cache")

        tech_bot.CHATTERBOX_EXAGGERATION = 0.7
        fourth = tech_bot.tts_cache_key("نص الاختبار")
        self.assertNotEqual(third, fourth, "changing synthesis settings must invalidate cache")

    def test_chatterbox_generator_uses_configured_parameters(self):
        class FakeModel:
            def generate(self, text, **kwargs):
                self.text = text
                self.kwargs = kwargs
                return "generated"

        model = FakeModel()
        tech_bot.CHATTERBOX_EXAGGERATION = 0.73
        tech_bot.CHATTERBOX_CFG_WEIGHT = 0.28
        result = tech_bot._chatterbox_generate(model, "نص عربي")
        self.assertEqual(result, "generated")
        self.assertEqual(model.text, "نص عربي")
        self.assertEqual(model.kwargs["language_id"], "ar")
        self.assertEqual(model.kwargs["exaggeration"], 0.73)
        self.assertEqual(model.kwargs["cfg_weight"], 0.28)
        self.assertEqual(model.kwargs["audio_prompt_path"], tech_bot.CHATTERBOX_REF)

    def test_voice_profile_records_reference_fingerprint(self):
        with open(tech_bot.CHATTERBOX_REF, "wb") as f:
            f.write(b"reference-profile")
        profile = tech_bot.tts_voice_profile()
        self.assertEqual(profile["engine"], "chatterbox")
        self.assertEqual(profile["model"], tech_bot.CHATTERBOX_MODEL)
        self.assertEqual(profile["revision"], tech_bot.CHATTERBOX_REVISION)
        self.assertEqual(profile["reference_sha256"], tech_bot._file_sha256(tech_bot.CHATTERBOX_REF))
        self.assertEqual(profile["exaggeration"], tech_bot.CHATTERBOX_EXAGGERATION)
        self.assertEqual(profile["cfg_weight"], tech_bot.CHATTERBOX_CFG_WEIGHT)


@unittest.skipUnless(os.path.exists(tech_bot.PIPER_MODEL), "no Piper voice model on this machine")
class RealPiper(unittest.TestCase):
    """The fallback provider itself, unmocked: real model, real Arabic text, real audio."""

    def test_real_piper_makes_arabic_audio(self):
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "a0.mp3")
            words = tech_bot._tts_piper_once("ليه موبايلك بيسخن في الصيف", path)
            self.assertTrue(os.path.exists(path), "piper produced no audio")
            dur, peak = tech_bot.probe_audio(path)
            self.assertGreater(dur, tech_bot.MIN_AUDIO_SECONDS, "piper audio is too short")
            self.assertGreater(peak, tech_bot.MIN_PEAK_DBFS, "piper audio is silent")
            self.assertLess(peak, -1.0, "piper audio has no headroom left for the music bed")
            self.assertGreaterEqual(len(words), 4, "piper path must still yield word timings")
            self.assertFalse(os.path.exists(path + ".piper.wav"), "the piper wav was not cleaned up")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
