# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research WL.PATCH: log the subject-detection coprocessor's mailbox, read it over USB.

Card builds only. The patch carries
  - the two dormant mailbox hooks of features/modules/dsp_hook.py (send at
    0x1019E5AE, reply at 0x1019E6CC; both in the writable code range);
  - the logger research/detect/modules/dsp_log/dsp_log.c built with -DCARD
    (position independent, no relocations, placed 8-byte aligned in the tail);
  - a load-time function that calls card_start(window): it takes an 8 MiB
    buffer from the stock pool, starts logging at once and fills window =
    {pool, size};
  - ptp_xfer with its 0x9FF7 ReadTrace window read from `window` at run time.

tools/read_dsp_log.py reads the log over USB (or Wi-Fi PTP/IP) at any time and
writes the file that research/detect/parse_dsplog.py reads. Read only: the
logger writes nothing in the camera but its buffer and the hook cell. Without
the card the camera is stock; the resident EG is not touched.
"""
import subprocess
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c
from ... import card
from ..modules import dsp_hook
from . import ptp_xfer as px

ROOT = Path(__file__).resolve().parents[4]
MODULE = ROOT / 'research' / 'detect' / 'modules' / 'dsp_log'
LOAD_SIZE = 32


def logger_blob():
    """card_start at offset 0; needs arm-none-eabi-gcc."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'dsp_card.bin'
        subprocess.run(['sh', str(MODULE / 'build.sh'), str(out), '-DCARD', '-Wl,-e,card_start'], check=True,
                       stdout=subprocess.DEVNULL)
        return out.read_bytes()


def add(plan, blob):
    if not plan.card:
        raise ValueError('The DSP log patch exists only as an SD card build')
    dsp_hook.add(plan)
    plan.alloc(bytes((-plan.address) % 8))           # the blob's bss is 8-byte aligned relative to its start
    logger = plan.alloc(blob)
    window = plan.alloc(bytes(8))
    start = plan.alloc(bytes(LOAD_SIZE))
    plan.put(start, assemble(f'''
        push {{r4, lr}};
        {c('r0', window)}
        {c('r12', logger | 1)}
        blx r12;
        pop {{r4, pc}};
    ''', start, LOAD_SIZE))
    plan.on_load(start)
    info = px.add(plan, trace_window=window)
    plan.features['dsp_log'] = dict(logger=hex(logger), logger_bytes=len(blob), window=hex(window),
                                    on_load=hex(start), hooks=plan.features['dsp_hook'], ptp_xfer=info)
    return plan.features['dsp_log']


def build_patch(source, resident, blob=None):
    blob = blob or logger_blob()
    return link_patch(source, resident, lambda p: add(p, blob), 'dsp-log')


def link_patch(source, resident, add_features, name):
    """Link at the three card bases (card.link_standalone); add_features(plan) adds everything
    with exactly one load-time function. Returns (CardPatch, features)."""
    return card.link_standalone(source, resident, add_features, name, init_count=1)
