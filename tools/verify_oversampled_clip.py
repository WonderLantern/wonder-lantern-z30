# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check a Z30 H.264 test clip against the SPS, decoded frames and packet timing."""
import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess


def sps_size(log):
    fields = {key: int(value) for key, value in
              re.findall(r'\]\s+\d+\s+(\w+)\s+[01]+\s+=\s+(\d+)', log)}
    if fields.get('chroma_format_idc', 1) != 1 or fields['frame_mbs_only_flag'] != 1:
        raise ValueError('Expected progressive H.264 4:2:0')
    width = 16 * (1 + fields['pic_width_in_mbs_minus1'])
    height = 16 * (1 + fields['pic_height_in_map_units_minus1'])
    left, right, top, bottom = (fields.get(f'frame_crop_{s}_offset', 0) * 2
                                for s in ('left', 'right', 'top', 'bottom'))
    return dict(coded=[width, height], visible=[width-left-right, height-top-bottom],
                level=fields['level_idc'])


def inspect(path):
    def probe(*args):
        return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-of', 'json',
                                                   *args, str(path)]))

    def run(level, *args):
        return subprocess.run(['ffmpeg', '-nostdin', '-v', level, '-xerror', '-i', str(path),
                               '-map', '0:v:0', *args, '-'], check=True, capture_output=True,
                              encoding='utf-8', errors='replace')

    streams = {s['codec_type']: s for s in probe('-show_streams')['streams']}
    video = streams['video']
    header = run('info', '-c:v', 'copy', '-frames:v', '1', '-bsf:v', 'trace_headers', '-f', 'null')
    sps = sps_size(header.stderr)
    packets = probe('-select_streams', 'v:0', '-show_entries', 'packet=pts')['packets']
    pictures = probe('-select_streams', 'v:0', '-show_entries', 'frame=pict_type')['frames']
    types = ''.join(p['pict_type'] for p in pictures)
    pts = sorted(int(p['pts']) for p in packets)
    intervals = Counter(b-a for a, b in zip(pts, pts[1:]))
    step = 1 / (Fraction(video['r_frame_rate']) * Fraction(video['time_base']))
    decoded = run('error', '-fps_mode', 'passthrough', '-f', 'framemd5').stdout
    hashes = [line.rsplit(',', 1)[-1].strip() for line in decoded.splitlines()
              if line and not line.startswith('#')]
    dims = re.search(r'#dimensions 0:\s+(\d+)x(\d+)', decoded)
    size = list(map(int, dims.groups()))
    result = dict(file=path.name, sps=sps, decoded_size=size,
                  picture_counts=dict(Counter(types)), first_24_display_order=types[:24],
                  dimensions_agree=size == sps['visible'] == [video['width'], video['height']],
                  fps=video['r_frame_rate'], bit_rate=video.get('bit_rate'),
                  video_seconds=float(video['duration']), packets=len(pts), decoded=len(hashes),
                  intervals_ticks=dict(intervals), nominal_ticks=str(step),
                  irregular_intervals=sum(n for gap, n in intervals.items() if abs(gap-step) >= 1),
                  identical_neighbors=sum(a == b for a, b in zip(hashes, hashes[1:])))
    if 'audio' in streams:
        audio = streams['audio']
        result['audio_seconds'] = float(audio['duration'])
        result['audio_minus_video_ms'] = round(1000*(result['audio_seconds']-result['video_seconds']), 3)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('clips', type=Path, nargs='+')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    text = json.dumps([inspect(path) for path in args.clips], indent=2)
    print(text)
    if args.out:
        args.out.write_text(text + '\n', encoding='utf-8')
