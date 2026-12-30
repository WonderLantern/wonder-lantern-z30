# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate the production equivalents of injection headers."""

import os
from pathlib import Path
import struct
import sys
import numpy as np
import export_body
import export_p2
import export_rank
import flow_train


HYBRID = {
    # symbol, file, number of operations, input bytes, output bytes
    'tracking': ('eye', 22, 1024, 64),
    'screen': ('scout', 10, 4480, 1120),
    'tiny': ('tiny', 22, 2304, 144),
    'correct': ('pupil', 19, 576, 144),
    'confirm': ('scene', 22, 1024, 64),
    'subpixel': ('residual', 22, 1024, 64),
    'frontal': ('front', 21, 2304, 288),
    'peak': ('peak', 27, 2304, 1152),
    'pair': ('pair', 27, 1024, 512),
    'stereo': ('stereo', 27, 2304, 1152),
}


def tracking_header(blob, path, *, name):
    """Embed the optional verifiers as aligned QNN words."""
    _, ops, inputs, outputs = HYBRID[name]
    if len(blob) < 64 + ops * 36 or len(blob) % 4:
        raise ValueError(f'Invalid {name} model length')
    header = struct.unpack_from('<16I', blob)
    if (
        header[:3] != (0x314E4E51, len(blob), ops)
        or header[3] > 25280
        or header[4] + inputs > header[3]
        or header[11] != outputs
        or header[9] + outputs > header[3]
    ):
        raise ValueError(f'Unexpected hybrid {name} model')
    words = [f'{w}u' for (w,) in struct.iter_unpack('<I', blob)]
    rows = [','.join(words[i : i + 12]) + ',' for i in range(0, len(words), 12)]
    flag = f'#define BIRD_{name.upper()} 1\n' if name in ('frontal', 'pair', 'stereo') else ''
    path.write_text(flag + f'static const uint32_t {name}_net[] = {{\n' + '\n'.join(rows) + '\n};\n')


def hint_header(path, root, name='hint'):
    if name not in ('hint', 'shortlist', 'stem'):
        raise ValueError('Unknown bird region classifier')
    with np.load(root / (name + '.npz'), allow_pickle=False) as data:
        w, b, v = (data[k].astype('i8') for k in ('w', 'b', 'v'))
        base, limit = int(data['base']), int(data['limit'])
    width = 360 if name == 'stem' else 416
    if w.shape != (16, width) or b.shape != (16,) or v.shape != (16,):
        raise ValueError('Incorrect pose hint dimensions')
    bound = 255 * np.abs(w).sum(1) + np.abs(b)
    if (
        np.abs(w).max() > 32767
        or np.abs(v).max() > 32767
        or bound.max() >= 2**31
        or (bound // 1024) @ np.abs(v) + abs(base) >= 2**31
        or abs(limit) >= 2**31
    ):
        raise ValueError('Invalid pose hint weights')
    symbol = name.upper()
    lines = [f'#define BIRD_PEAK_{symbol} 1', f'#define {symbol}_BASE ({base})', f'#define {symbol}_LIMIT ({limit})']
    for k, val, kind in [('w', w, 'int16_t'), ('b', b, 'int32_t'), ('v', v, 'int16_t')]:
        lines.append(f'static const {kind} {name}_{k}[{val.size}] = {{')
        lines.extend(','.join(map(str, row)) + ',' for row in val.reshape(-1, 16))
        lines.append('};')
    with path.open('a') as stream:
        stream.write('\n'.join(lines) + '\n')


def peak_header(path, folder):
    """Include the optional double-scale verifier only for an explicit experiment."""
    if not folder:
        path.write_text('/* No peak verifier. */\n')
        return
    root = Path(folder)
    with np.load(root / 'route.npz', allow_pickle=False) as data:
        w = data['w'].astype('i8')
        bias = int(data['b'])
    if w.shape != (720,) or w.min() < -32767 or w.max() > 32767 or abs(bias) + 1020 * int(np.abs(w).sum()) >= 2**31:
        raise ValueError('Invalid bird pose weights')
    tracking_header((root / 'peak.qnn').read_bytes(), path, name='peak')
    lines = ['#define BIRD_PEAK 1', f'#define ROUTE_BIAS ({bias})', 'static const int16_t route_weights[720] = {']
    lines.extend(','.join(map(str, row)) + ',' for row in w.reshape(-1, 16))
    with path.open('a') as stream:
        stream.write('\n'.join(lines + ['};', '']))
    if os.environ.get('WL_BIRD_HINT') == '1':
        hint_header(path, root)
        if shortlist := os.environ.get('WL_BIRD_SHORTLIST'):
            hint_header(path, Path(shortlist), 'shortlist')
    if stem := os.environ.get('WL_BIRD_STEM'):
        hint_header(path, Path(stem), 'stem')
    if os.environ.get('WL_BIRD_REUSE') == '1':
        with path.open('a') as stream:
            stream.write('#define BIRD_REUSE 1\n')
            for name in (
                'PREDICT',
                'DELTA',
                'ALIGN',
                'DENOISE',
                'REJECT',
                'GLIDE',
                'MEMO',
                'STRIPE',
                'HALO',
                'BINO',
                'ZOOM',
            ):
                if os.environ.get('WL_BIRD_' + name) == '1':
                    stream.write(f'#define BIRD_{name} 1\n')


def write(out, *, hybrid=False, prepare_residual=False, hybrid_dir=None):
    root = Path(__file__).resolve().parent / 'runs_v2'
    export_body.header(root / 'body01', out / 'sparse_weights.h')
    export_p2.header(out / 'p2_weights.h')
    export_rank.header(
        out / 'rank_weights.h',
        root / 'kd01/peak4.qnn',
        root / 'kd01/guard/tail.qnn',
        root / 'field01/qat.qnn',
        root / 'wide01/wide.qnn',
    )
    flow_train.header(out / 'flow_weights.h')
    if hybrid:
        weights = hybrid_dir or root / 'hybrid01'
        for name, (file, *_) in HYBRID.items():
            if name == 'peak':
                peak_header(out / 'peak_weights.h', None if prepare_residual else os.environ.get('WL_BIRD_PEAK'))
                continue
            if name in ('pair', 'stereo'):
                path = out / f'{name}_weights.h'
                folder = os.environ.get('WL_BIRD_' + name.upper())
                if (
                    folder
                    and not prepare_residual
                    and os.environ.get('WL_BIRD_PAIR')
                    and os.environ.get('WL_BIRD_PEAK')
                    and os.environ.get('WL_BIRD_REUSE') == '1'
                ):
                    tracking_header((Path(folder) / f'{file}.qnn').read_bytes(), path, name=name)
                else:
                    path.write_text('/* No ordered pupil verifier. */\n')
                continue
            if name == 'subpixel' and prepare_residual:
                continue
            model = weights / f'{file}.qnn'
            if name == 'frontal' and (prepare_residual or os.environ.get('WL_BIRD_FRONTAL') != '1'):
                # The frontal experiment has not cleared the background regression gate.
                (out / 'frontal_weights.h').write_text('/* No frontal verifier. */\n')
                continue
            if not model.is_file():
                script = {'tracking': 'eye', 'screen': 'screen', 'subpixel': 'residual', 'frontal': 'front'}.get(
                    name, 'tiny'
                )
                raise FileNotFoundError(f'Run train_hybrid_{script}.py to generate {model.name}')
            tracking_header(model.read_bytes(), out / f'{name}_weights.h', name=name)


if __name__ == '__main__':
    write(Path(sys.argv[1]), hybrid='--hybrid' in sys.argv[2:])
