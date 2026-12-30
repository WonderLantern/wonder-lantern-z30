# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Use remote-diagnostics for a short post-training check, without persisting camera images."""

import io
import json
from pathlib import Path
import sys
import time
import numpy as np
from PIL import Image
import torch
import net_bird as nb
import v2_candidates as cand

HERE = Path(__file__).resolve().parent
REMOTE = HERE.parents[2] / 'build/remote-diagnostics'
OUT = HERE / 'runs_v2/local01/full'


def acquire():
    sys.path[:0] = [str(REMOTE / 'tools'), str(REMOTE / 'src')]
    import ptp_remote_client as rc

    s = rc.RemoteSession(match='Z 30')
    frames = []
    started = False
    try:
        log = s.read_wl_log()
        if rc.parse_resident_id_from_log(log) != 0x6926A9DF or 'V=0205' not in log:
            raise RuntimeError('Unexpected resident version')
        for _ in range(30):
            jpeg = s.capture_liveview_jpeg()
            if not jpeg and not started and not frames:
                s.start_liveview()
                started = True
            if jpeg:
                im = Image.open(io.BytesIO(jpeg)).convert('L')
                im.thumbnail((320, 228), Image.Resampling.BILINEAR)
                canvas = Image.new('L', (320, 224), 110)
                canvas.paste(im, ((320 - im.width) // 2, (228 - im.height) // 2 - 2))
                arr = np.asarray(canvas)
                if not frames or not np.array_equal(frames[-1], arr):
                    frames.append(arr)
            if len(frames) >= 12:
                break
            time.sleep(0.15)
    finally:
        try:
            if started:
                s.stop_liveview()
        finally:
            s.close()
    if not frames:
        raise RuntimeError('No Live View frames')
    return np.stack(frames)


def model(name, folder=None):
    ck = torch.load((folder or OUT) / name / 'qat.pt', weights_only=True, map_location='cpu')
    if ck.get('dual'):
        raise ValueError('dual gate requires separate calibration')
    m = nb.BirdNet('b7m', size=(320, 224)) if name == 'b7m_320' else nb.BirdEyeNet(name)
    m.eval().fuse()
    m.load_state_dict(ck['state'])
    return m.eval()


def analyze(frames, report):
    heads = nb.int_forward_bird(model('b7m_320'), frames)
    vals = torch.cat([h.flatten(2) for h in heads], 2).transpose(1, 2).numpy()
    candidates = [(i, c) for i, v in enumerate(vals) for c in cand.decode(v)[:2]]
    result = {
        'source': 'USB JPEG / host integer replay',
        'frames': len(frames),
        'possibly_stale': len(frames) == 1,
        'gray_percentiles': np.percentile(frames, [5, 50, 95]).tolist(),
        'proposals': len(candidates),
    }
    for name in ['be24', 'be16']:
        cal = report[name]['calibration']
        if 's1' not in cal:
            result[name] = cal
            continue
        chosen = [(i, c) for i, c in candidates if c[0] >= cal['s1']]
        accepted = []
        if chosen:
            crops = np.stack([cand.crop(frames[i], *c[5:8]) for i, c in chosen])
            for (i, c), p in zip(chosen, nb.int_forward_bird_eye(model(name), crops)):
                gate = round((float(p[6]) + 8) * 255 / 16)
                if gate >= cal['s2']:
                    accepted.append(dict(frame=i, s1=c[0], gate=gate, eye=bool(p[2] >= 0)))
        result[name] = dict(calibration=cal, accepted=accepted)
    return result


def main():
    torch.set_num_threads(2)
    report = json.loads((OUT / 'report.json').read_text())
    try:
        frames = acquire()
    except Exception as exc:
        result = {'status': 'USB unavailable', 'reason': str(exc)}
    else:
        result = analyze(frames, report)
    (OUT / 'usb_check.json').write_text(json.dumps(result, indent=2))
    print(result, flush=True)


if __name__ == '__main__':
    main()
