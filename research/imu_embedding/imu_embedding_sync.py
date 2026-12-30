# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compare a camera clip with its imu-embedding .gcsv: time offset, axes, signs, bias.

Usage:
  imu_embedding_sync.py CLIP.MOV CLIP.GCSV [--focal-mm 12] [--sensor-mm 23.5]
                         [--write-fixed OUT.gcsv]

Needs numpy, opencv-python and ffmpeg / ffprobe on PATH (not project
dependencies). Record the clip with lens VR and e-VR off, start still for a few
seconds, then turn the camera about one axis at a time (yaw, pitch, roll).

From the video: per-frame global image motion (OpenCV features + RANSAC
similarity), converted to deg/s (horizontal and vertical motion with the focal
length in pixels, rotation directly). From the gcsv: the rates minus the mean of
its stillest second (the clip's own bias). Each image motion is matched against
every gyro axis over a range of time offsets; the best match gives the axis, the
sign and the offset. A positive offset means the gyro rows are late: video time =
t - offset.

--write-fixed writes a copy of the gcsv with that bias removed and t shifted by
the measured offset (rows before the first frame dropped), for checking in
Gyroflow; --orientation replaces its orientation line (files from builds before
2026-11-22 say yXZ, Gyroflow needs XYZ). Only a research aid: the firmware is not
changed by it.
"""
import argparse
import subprocess
import numpy as np


def video_motion(path, width=640):
    import cv2
    info = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                           'stream=width,height', '-of', 'csv=p=0', path], capture_output=True, text=True,
                          check=True).stdout.split(',')
    w0, h0 = int(info[0]), int(info[1])
    height = int(round(width * h0 / w0 / 2)) * 2
    pts = np.array(subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                                   'frame=pts_time', '-of', 'csv=p=0', path], capture_output=True, text=True,
                                  check=True).stdout.split(), float)
    proc = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', path, '-vf', f'scale={width}:{height}',
                             '-pix_fmt', 'gray', '-f', 'rawvideo', '-'], stdout=subprocess.PIPE)
    prev, out = None, []
    while True:
        buf = proc.stdout.read(width * height)
        if len(buf) < width * height:
            break
        frame = np.frombuffer(buf, np.uint8).reshape(height, width)
        if prev is not None:
            dx = dy = rot = np.nan
            a = cv2.goodFeaturesToTrack(prev, 400, 0.01, 8)
            if a is not None:
                b, st, _ = cv2.calcOpticalFlowPyrLK(prev, frame, a, None)
                ok = st[:, 0] == 1
                if ok.sum() >= 12:
                    m, _ = cv2.estimateAffinePartial2D(a[ok], b[ok], method=cv2.RANSAC, ransacReprojThreshold=2.0)
                    if m is not None:
                        c = np.array([width / 2, height / 2])
                        dx, dy = m[:, :2] @ c + m[:, 2] - c
                        rot = np.arctan2(m[1, 0], m[0, 0])
            out.append((dx, dy, rot))
        prev = frame
    proc.wait()
    return np.array(out), pts[:len(out) + 1], width


def read_gcsv(path):
    head, rows = [], []
    for line in open(path, encoding='ascii'):
        (rows if line[:1].isdigit() else head).append(line.rstrip('\n'))
    data = np.array([r.split(',') for r in rows], float)
    return head, data


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('video'); p.add_argument('gcsv')
    p.add_argument('--focal-mm', type=float, default=12.0)
    p.add_argument('--sensor-mm', type=float, default=23.5, help='sensor width used by the video (DX: 23.5)')
    p.add_argument('--write-fixed')
    p.add_argument('--orientation', help='orientation line for --write-fixed, e.g. XYZ')
    a = p.parse_args()
    head, data = read_gcsv(a.gcsv)
    t, g = data[:, 0] / 1000.0, data[:, 1:4] / 1000.0
    # the clip's own bias: the stillest 1 s window
    best = None
    for s in np.arange(t[0] + 0.1, t[-1] - 1.0, 0.25):
        m = (t >= s) & (t < s + 1.0)
        if m.sum() > 20:
            spread = g[m].std(0).max()
            if best is None or spread < best[0]:
                best = (spread, s, g[m].mean(0))
    spread, s0, bias = best
    print('rows %d, t %.3f .. %.3f s; stillest second at %.2f s: spread %.2f deg/s, bias %s deg/s'
          % (len(t), t[0], t[-1], s0, spread, np.round(bias, 3)))
    g = g - bias
    flow, pts, width = video_motion(a.video)
    fpx = a.focal_mm / a.sensor_mm * width
    dt = np.diff(pts)
    vid = np.column_stack([np.degrees(flow[:, 0] / fpx) / dt, np.degrees(flow[:, 1] / fpx) / dt,
                           np.degrees(flow[:, 2]) / dt])
    ok = np.isfinite(vid).all(1)
    cum = np.vstack([np.zeros(3), np.cumsum(g[:-1] * np.diff(t)[:, None], 0)])

    def gyro_on_frames(off):
        lo, hi = pts[:-1] + off, pts[1:] + off
        return np.column_stack([(np.interp(hi, t, cum[:, k]) - np.interp(lo, t, cum[:, k])) / dt for k in range(3)])

    offsets = np.arange(-1.0, 1.0, 0.001)
    found = []
    for k, name in enumerate(('image horizontal (yaw)', 'image vertical (pitch)', 'image rotation (roll)')):
        best = None
        for o in offsets:
            gf = gyro_on_frames(o)[ok]
            for j in range(3):
                c = np.corrcoef(vid[ok, k], gf[:, j])[0, 1]
                if best is None or abs(c) > abs(best[0]):
                    best = (c, j, o)
        c, j, o = best
        gf = gyro_on_frames(o)[ok, j]
        gain = np.dot(vid[ok, k], gf) / np.dot(gf, gf)
        found.append(o)
        print('%-24s <-> sensor %s  corr %+.3f  offset %+.1f ms (%+.2f frames)  image/gyro gain %+.2f'
              % (name, 'XYZ'[j], c, o * 1000, o / np.median(dt), gain))
    offset = float(np.median(found))
    print('offset (median of the three axes): %+.1f ms; video time = t - offset' % (offset * 1000))
    if a.write_fixed:
        keep = t - offset >= 0
        with open(a.write_fixed, 'w', encoding='ascii', newline='\n') as f:
            for line in head:
                if a.orientation and line.startswith('orientation,'):
                    line = 'orientation,' + a.orientation
                if line.startswith('note,'):
                    line += '; fixed by imu_embedding_sync.py: bias %.0f %.0f %.0f mdps removed, t %+.1f ms' % (
                        *(bias * 1000), -offset * 1000)
                f.write(line + '\n')
            for (tt, row) in zip(t[keep] - offset, g[keep]):
                f.write('%.3f,%d,%d,%d\n' % (tt * 1000, *np.round(row * 1000)))
        print('wrote', a.write_fixed)


if __name__ == '__main__':
    main()
