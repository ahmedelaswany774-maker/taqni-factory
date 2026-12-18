"""Offline regression tests: no TTS model, auth, API, or publication."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from assemble_voice_master import duration, selection, video_packets  # noqa: E402


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg unavailable')
class AssembleVoiceMaster(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.master = self.root / 'master.mp4'
        self.output = self.root / 'final.mp4'
        self.audio = self.root / 'audio'
        self.audio.mkdir()
        self.spec = self.root / 'scenes.json'
        self.spec.write_text(json.dumps({
            'render_target': str(self.master), 'scenes': [{'narration': 'test'}] * 2,
        }), encoding='utf-8')
        self.report([0, 1])
        self.ff('-f', 'lavfi', '-i', 'testsrc2=size=64x64:rate=30:duration=2',
                '-c:v', 'libx264', str(self.master))

    def ff(self, *args):
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *args], check=True, timeout=20)

    def scene(self, i, seconds):
        self.ff('-f', 'lavfi', '-i', f'sine=f=440:r=24000:d={seconds}',
                '-c:a', 'pcm_s16le', str(self.audio / f'a{i}.wav'))

    def report(self, ids):
        (self.audio / 'voice_report.json').write_text(json.dumps([{'scene': i} for i in ids]),
                                                     encoding='utf-8')

    def run_command(self):
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'assemble_voice_master.py'),
                               '--spec', str(self.spec), '--voice-dir', str(self.audio),
                               '--output', str(self.output)],
                              capture_output=True, text=True, timeout=30)

    def test_preserves_the_approved_video_frames(self):
        self.report([1, 0])  # assembler follows the spec, not report order
        self.scene(0, 0.92)
        self.scene(1, 0.94)
        r = self.run_command()
        self.assertEqual(r.returncode, 0, r.stderr)
        result = json.loads(r.stdout)
        self.assertEqual(result['scenes'], 2)
        self.assertEqual(video_packets(self.output), video_packets(self.master))
        self.assertAlmostEqual(duration(self.output, 'a:0'), 2, delta=0.05)

    def test_partial_report_never_publishes_even_with_stale_wavs(self):
        self.scene(0, 1)
        self.scene(1, 1)
        self.report([0])
        r = self.run_command()
        self.assertIn('partial previews', r.stderr)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.output.exists())

    def test_excessive_timing_difference_does_not_produce_a_master(self):
        self.scene(0, 0.4)
        self.scene(1, 0.4)
        r = self.run_command()
        self.assertIn('outside ±10%', r.stderr)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.output.exists())

    def test_missing_scene_rejects_even_when_report_says_complete(self):
        self.scene(0, 1)
        r = self.run_command()
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.output.exists())

    def test_duplicates_and_negative_indexes_are_invalid(self):
        for raw in ('0 0', '0 -1', '2'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                selection([{}, {}], raw)


if __name__ == '__main__':
    unittest.main()
