# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""MSVC x64 integer replay on existing injection sets, using frozen calibration and local exports."""

import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import struct
import subprocess

import numpy as np

import flow_seq
import kd_replay
import verify_kd


def checked(path, report, arena):
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != report['sha256']:
        raise ValueError(f'Export hash mismatch for {path}')
    _, size, _, need = struct.unpack_from('<4I', blob)
    if size != len(blob) or need > arena:
        raise ValueError(f'Unexpected QNN size for {path}')
    return blob


def compile_replay(folder, eye, s1, s2):
    if s1 not in range(96, 201, 4) or s2 not in range(80, 241, 4):
        raise ValueError('Invalid development calibration')
    code = kd_replay.host_source()
    for key, value, default in [
        ('NEW_THR', s1, 132),
        ('HOLD_THR', s1, 132),
        ('GATE_NEW', s2, 100),
        ('GATE_HOLD', s2, 100),
    ]:
        line = f'#define BIRD_{key} {default}u'
        if code.count(line) != 1:
            raise ValueError(f'Check compact decoder definition for {key}')
        code = code.replace(line, f'#define BIRD_{key} {value}u')
    folder.mkdir(exist_ok=True)
    stem = f'compact_{eye}_{s1}_{s2}'
    (folder / f'{stem}.c').write_text(code, encoding='utf-8')
    subprocess.run(
        [
            'cl.exe',
            '/nologo',
            '/O2',
            '/openmp',
            '/std:c11',
            '/LD',
            '/utf-8',
            '/DBIRD_INJECT',
            '/DBIRD_320',
            f'{stem}.c',
            f'/Fe:{stem}.dll',
        ],
        cwd=folder,
        check=True,
    )
    fn = ctypes.CDLL(str((folder / f'{stem}.dll').resolve())).replay
    fn.argtypes = [ctypes.c_int] + [ctypes.c_void_p] * 5
    fn.restype = None
    return fn


def metrics(group, truth, raw):
    result = verify_kd.count(truth, raw)
    result['hits'] = np.sum(result['bins'], axis=0).tolist()
    if group not in ('bird', 'wild'):
        # Score all in-box eyes, even if the first in-box candidate missed the eye.
        result['eye10'] = flow_seq.stats(raw, truth)['eyes'][1]
    return result


def evaluate(folder, eye):
    reference = kd_replay.BASE
    frozen = json.loads((reference / 'report.json').read_text())
    info = json.loads((folder / 'report.json').read_text())
    main = checked(folder / 'bird.qnn', info['export'], 180000)
    if eye == 'swift':
        aux = json.loads((folder / eye / 'report.json').read_text())
        stage = aux['calibration']
        verifier = checked(folder / eye / 'bird_eye.qnn', aux, 30000)
    else:
        stage = info[eye]
        verifier = checked(reference / eye / 'bird_eye.qnn', frozen[eye], 30000)
    s1, s2 = stage['s1'], stage['s2']
    out = folder / 'replay'
    replay = compile_replay(out, eye, s1, s2)
    report = dict(s1=s1, s2=s2, model=info['export']['sha256'], eye=hashlib.sha256(verifier).hexdigest(), sets={})
    for group, _, root, pattern in verify_kd.GROUPS:
        truth = json.loads((root / 'truth.json').read_text())
        frames = np.load(root / 'pictures.npy')[:, 16:240, 32:352]
        n = len(truth)
        if frames.shape != (n, 224, 320) or frames.dtype != np.uint8:
            raise ValueError(f'Invalid pictures in {root}')
        packed = np.ascontiguousarray(frames.reshape(n, 56, 4, 80, 4).transpose(0, 1, 3, 2, 4))
        raw = np.zeros((n, 128), '<u4')
        replay(n, main, verifier, packed.ctypes.data, None, raw.ctypes.data)
        old = verify_kd.read(pattern.format('flow'))
        if raw[:, 30].max() > 2 or len(old) != n:
            raise ValueError(f'Invalid candidate count or reference length in {group}')
        row = dict(flow=metrics(group, truth, old), compact=metrics(group, truth, raw))
        report['sets'][group] = row
        np.save(out / f'{eye}_{group}.npy', raw)
        print(group, row['compact'], flush=True)
    (out / f'{eye}.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='Folder containing bird.qnn and report.json')
    parser.add_argument('eye', choices=('be16', 'be24', 'swift'), nargs='+')
    args = parser.parse_args()
    for choice in args.eye:
        evaluate(args.folder, choice)
