# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Movie slow shutter P2: what the stock recorder wrote while the sensor ran slow (needs ffprobe/ffmpeg).

Prints the container's video and audio durations, the video frame count and the
distribution of frame intervals (stts), and how many decoded frames show
the same picture as the previous one (the recorder repeating a frame when the sensor
delivers fewer than the nominal rate). docs/movie-slow-shutter-research.md, P2.

Usage:
  python tools/analyze_slow_clip.py D:\\DCIM\\100NZ_30\\DSC_0001.MOV [--json out.json]
"""
import argparse
import collections
import json
import subprocess
import sys
from pathlib import Path


def ffprobe(path, *args):
    out = subprocess.run(['ffprobe', '-v', 'error', '-of', 'json', *args, str(path)],
                         check=True, capture_output=True).stdout
    return json.loads(out)


W, H = 96, 54
SAME = 0.6   # mean absolute difference (0..255) below which two thumbnails count as the same picture


def frame_diffs(path, limit):
    """Mean absolute difference of each decoded frame's 96x54 grey thumbnail from the previous one
    (lossy coding keeps a repeated picture from decoding to identical pixels)."""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:v:0', '-frames:v', str(limit),
                          '-vf', f'scale={W}:{H}', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'],
                         check=True, capture_output=True).stdout
    n = W * H
    frames = [raw[i:i + n] for i in range(0, len(raw) - n + 1, n)]
    return [sum(abs(x - y) for x, y in zip(a, b)) / n for a, b in zip(frames, frames[1:])], len(frames)


def analyze(path, limit=3000):
    info = ffprobe(path, '-show_streams', '-show_format')
    streams = {s['codec_type']: s for s in info['streams'] if s['codec_type'] in ('video', 'audio')}
    video = streams['video']
    packets = ffprobe(path, '-select_streams', 'v:0', '-show_entries', 'packet=pts_time,duration_time,flags')['packets']
    pts = sorted(float(p['pts_time']) for p in packets if p.get('pts_time') not in (None, 'N/A'))
    gaps = [round((b - a) * 1000, 2) for a, b in zip(pts, pts[1:])]
    diffs, decoded = frame_diffs(path, limit)
    repeats = sum(d < SAME for d in diffs)
    runs, run = collections.Counter(), 1
    for d in diffs:
        if d < SAME:
            run += 1
        else:
            runs[run] += 1
            run = 1
    runs[run] += 1
    return dict(
        file=str(path), size=Path(path).stat().st_size,
        format_duration=float(info['format'].get('duration', 0)),
        video=dict(codec=video.get('codec_name'), size=f"{video.get('width')}x{video.get('height')}",
                   r_frame_rate=video.get('r_frame_rate'), avg_frame_rate=video.get('avg_frame_rate'),
                   duration=float(video.get('duration', 0)), frames=len(pts),
                   bit_rate=video.get('bit_rate')),
        audio=dict(duration=float(streams['audio'].get('duration', 0))) if 'audio' in streams else None,
        interval_ms=dict(collections.Counter(gaps).most_common(8)),
        decoded_frames=decoded, repeated_frames=repeats,
        same_picture_runs=dict(sorted(runs.items())))


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('clip', type=Path)
    p.add_argument('--limit', type=int, default=3000, help='decode at most this many frames for the repeat check')
    p.add_argument('--json', type=Path)
    a = p.parse_args()
    result = analyze(a.clip, a.limit)
    print(json.dumps(result, indent=1))
    if a.json:
        a.json.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')


if __name__ == '__main__':
    sys.exit(main())
