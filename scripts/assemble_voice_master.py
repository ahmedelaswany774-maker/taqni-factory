#!/usr/bin/env python3
"""Assemble a complete narration pass without truncating the approved picture."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def ff(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=180).stdout


def duration(path, selector):
    raw = ff('ffprobe', '-v', 'error', '-select_streams', selector,
             '-show_entries', 'stream=duration', '-of', 'csv=p=0', str(path))
    result = float(raw.strip())
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f'missing duration: {path.name} ({selector})')
    return result


def video_packets(path):
    raw = ff('ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_packets',
             '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', str(path))
    packets = int(raw.strip())
    if packets <= 0:
        raise ValueError(f'no video packets: {path.name}')
    return packets


def selection(scenes, raw):
    if not isinstance(scenes, list) or not scenes:
        raise ValueError('spec must define at least one scene')
    chosen = [int(x) for x in raw.split()] if raw.strip() else list(range(len(scenes)))
    if len(chosen) != len(set(chosen)) or any(i < 0 or i >= len(scenes) for i in chosen):
        raise ValueError('scene indexes must be distinct and within the spec')
    return chosen


def assemble(spec, voice_dir, output):
    if output.suffix.lower() != '.mp4':
        raise ValueError('output must have an .mp4 extension')
    if output.exists():
        raise ValueError('output already exists; use a new path')
    data = json.loads(spec.read_text(encoding='utf-8'))
    expected = selection(data['scenes'], '')
    report = json.loads((voice_dir / 'voice_report.json').read_text(encoding='utf-8'))
    got = [row['scene'] for row in report]
    if (any(type(i) is not int for i in got) or len(got) != len(expected)
            or set(got) != set(expected)):
        raise ValueError('incomplete narration report: partial previews cannot produce a final MP4')
    master = Path(data['render_target'])
    if master.resolve() == output.resolve():
        raise ValueError('output must not overwrite the approved master')
    video_seconds = duration(master, 'v:0')
    expected_packets = video_packets(master)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.assemble-', dir=output.parent) as folder:
        temp = Path(folder)
        for i in expected:
            shutil.copyfile(voice_dir / f'a{i}.wav', temp / f'scene{i}.wav')
        concat = temp / 'scenes.txt'
        concat.write_text(''.join(f"file 'scene{i}.wav'\n" for i in expected), encoding='utf-8')
        narration = temp / 'narration.wav'
        ff('ffmpeg', '-v', 'error', '-nostdin', '-f', 'concat', '-safe', '1',
           '-i', str(concat), '-c:a', 'pcm_s16le', str(narration))
        audio_seconds = duration(narration, 'a:0')
        tempo = audio_seconds / video_seconds
        if not 0.90 <= tempo <= 1.10:
            raise ValueError(f'narration is {audio_seconds:.3f}s vs picture {video_seconds:.3f}s; '
                             'outside ±10% tempo, fix timing and render narration again')
        mux = temp / 'master.mp4'
        ff('ffmpeg', '-v', 'error', '-nostdin', '-i', str(master), '-i', str(narration),
           '-map', '0:v:0', '-map', '1:a:0', '-map_metadata', '0', '-c:v', 'copy',
           '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart',
           '-af', f'atempo={tempo:.8f},loudnorm=I=-14:TP=-1.5:LRA=11,apad,atrim=duration={video_seconds:.8f}',
           str(mux))
        final_video = duration(mux, 'v:0')
        final_audio = duration(mux, 'a:0')
        if video_packets(mux) != expected_packets:
            raise ValueError('the mux changed the number of video packets')
        if abs(final_video - video_seconds) > 0.001 or abs(final_audio - final_video) > 0.05:
            raise ValueError(f'assembled streams do not match: video {final_video:.3f}s, audio {final_audio:.3f}s')
        # Publish only a validated local file. Atomic no-replace on the same filesystem.
        os.link(mux, output)
    return {'video_seconds': round(video_seconds, 3), 'narration_seconds': round(audio_seconds, 3),
            'tempo': round(tempo, 6), 'scenes': len(expected), 'video_packets': expected_packets}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--spec', required=True, type=Path)
    parser.add_argument('--voice-dir', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    try:
        result = assemble(args.spec, args.voice_dir, args.output)
    except (ValueError, TypeError, OSError, KeyError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and exc.stderr:
            exc = exc.stderr.strip()
        parser.exit(1, f'Voice assembly failed: {exc}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
