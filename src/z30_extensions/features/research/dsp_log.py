# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
RING = ('-DRING', '-DFRAME_EVERY=15')     # the newest frames, about two a second


def logger_blob(*flags):
    """card_start at offset 0; needs arm-none-eabi-gcc. FLAGS: RING keeps the newest frames."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'dsp_card.bin'
        subprocess.run(['sh', str(MODULE / 'build.sh'), str(out), '-DCARD', '-Wl,-e,card_start', *flags], check=True,
                       stdout=subprocess.DEVNULL)
        return out.read_bytes()


def add(plan, blob, name='dsp_log', store=False, data=(), remote=False):
    """data: up to four more pieces that card_start gets the addresses of, after the window."""
    if not plan.card:
        raise ValueError(f'The {name} patch exists only as an SD card build')
    if len(data) > 4:
        raise ValueError(f'At most 4 data pieces supported, got {len(data)}')
    if remote:
        from . import ptp_remote, ptp_ui_frame
        functions = ptp_remote.add(plan)['functions']
        ptp_ui_frame.add(plan, functions)
        plan.alloc(bytes(-plan.address % 8))
        window = plan.alloc(bytes(16))
        dsp_hook.add(plan, eyes=bool(data), cell=window + 8)
    else:
        dsp_hook.add(plan, eyes=bool(data))
    plan.alloc(bytes((-plan.address) % 8))           # the blob's bss is 8-byte aligned relative to its start
    logger = plan.alloc(blob)
    at = []
    for piece in data:
        plan.alloc(bytes(-plan.address % 32))
        at.append(plan.alloc(piece))
    plan.alloc(bytes(-plan.address % 8))
    if not remote:
        window = plan.alloc(bytes(8))
    if len(at) <= 3:
        size = LOAD_SIZE + 12 * len(at)
        body = f'''
            push {{r4, lr}};
            {c('r0', window)}
            {' '.join(c(f'r{i}', a) for i, a in enumerate(at, 1))}
            {c('r12', logger | 1)}
            blx r12;
            pop {{r4, pc}};
        '''
    else:
        # 5th argument (at[3]) passed on stack with 8-byte SP alignment
        size = LOAD_SIZE + 12 * len(at) + 20
        body = f'''
            push {{r4, lr}};
            sub sp, #8;
            {c('r0', window)}
            {c('r1', at[0])}
            {c('r2', at[1])}
            {c('r3', at[2])}
            {c('r12', at[3])}
            str r12, [sp];
            {c('r12', logger | 1)}
            blx r12;
            add sp, #8;
            pop {{r4, pc}};
        '''
    start = plan.alloc(bytes(size))
    plan.put(start, assemble(body, start, size))
    plan.on_load(start)
    info = px.add(plan, trace_window=window, store=store, extension=remote)
    plan.features[name] = dict(logger=hex(logger), logger_bytes=len(blob), window=hex(window),
                                    on_load=hex(start), hooks=plan.features['dsp_hook'], ptp_xfer=info)
    return plan.features[name]


def build_patch(source, resident, blob=None):
    blob = blob or logger_blob()
    return link_patch(source, resident, lambda p: add(p, blob), 'dsp-log')


def link_patch(source, resident, add_features, name):
    """Link at the three card bases (card.link_standalone); add_features(plan) adds everything
    with exactly one load-time function. Returns (CardPatch, features)."""
    return card.link_standalone(source, resident, add_features, name, init_count=1)
