# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Signed INT8 weights with an activation scale of 32, shared with voice.c."""

from pathlib import Path

import numpy as np

from .data import LABELS, SHAPE

CHANNELS = (1, 12, 16, 24)
SCALE = 32


def shapes():
    for i, (inputs, outputs) in enumerate(zip(CHANNELS, CHANNELS[1:])):
        yield i, (outputs, inputs, 3, 3)
    yield 3, (len(LABELS), CHANNELS[-1] * (SHAPE[0] // 8) * (SHAPE[1] // 8))


def load(path: Path):
    layers = []
    with np.load(path, allow_pickle=False) as model:
        for i, shape in shapes():
            w, b, shift = (model[f'{k}{i}'] for k in ('w', 'b', 's'))
            if (
                w.shape != shape
                or w.dtype != np.int8
                or b.dtype != np.int32
                or b.shape != (shape[0],)
                or np.any(np.abs(b.astype(np.int64)) > 2**28)
                or shift.shape
                or shift.dtype != np.uint8
                or not 1 <= int(shift) <= 20
            ):
                raise ValueError(f'invalid layer {i}')
            layers.append((w, b, int(shift)))
    return layers


def scores(x, layers):
    if x.ndim != 3 or x.shape[1:] != SHAPE or x.dtype != np.uint8:
        raise ValueError('expected a batch of log spectra')
    a = x.astype(np.int32)[:, None, :, :]
    for w, b, shift in layers:
        if w.ndim == 4:
            windows = np.lib.stride_tricks.sliding_window_view(
                np.pad(a, ((0, 0), (0, 0), (1, 1), (1, 1))), (3, 3), axis=(2, 3)
            )
            cols = windows[:, :, ::2, ::2, :, :].transpose(0, 2, 3, 1, 4, 5)
            sums = cols.reshape(*cols.shape[:3], -1) @ w.reshape(len(w), -1).T
            rounded = (sums + b + (1 << (shift - 1))) >> shift
            a = np.clip(rounded, 0, 6 * SCALE).transpose(0, 3, 1, 2)
        else:
            logits = a.reshape(len(a), -1) @ w.T
            return (logits + b + (1 << (shift - 1))) >> shift
    raise ValueError('missing classifier')


def calibrate(logits, labels):
    """Require a one-logit lead and at most 2% false positives before the independent transcript check."""
    negative = labels == 0
    choices = logits.argmax(axis=1)
    top = np.sort(logits, axis=1)
    gaps = top[:, -1] - top[:, -2]
    false = np.sort(gaps[negative & (choices != 0)])[::-1]
    limit = int(negative.sum()) // 50
    confusion = (~negative) & (choices != labels) & (choices != 0)
    return max(SCALE, int(false[limit]) + 1 if limit < len(false) else 0, int(gaps[confusion].max(initial=0)) + 1)


def classify(logits, margin):
    order = np.sort(logits, axis=1)
    return np.where(order[:, -1] - order[:, -2] >= margin, logits.argmax(axis=1), 0)


def export_c(layers, path):
    lines = []
    for i, (w, b, shift) in enumerate(layers):
        for name, typ, values in [('w', 'int8_t', w), ('b', 'int32_t', b)]:
            numbers = ','.join(str(x) for x in values.ravel())
            lines.append(f'static const {typ} {name}{i}[] = {{' + numbers + '};')
        lines.append(f'#define SHIFT{i} {shift}')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')
