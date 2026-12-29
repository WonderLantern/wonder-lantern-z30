# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research WL.PATCH: run the CPU car detector on the camera, read the results over USB.

Card builds only. The patch carries
  - the dormant mailbox hooks of features/modules/dsp_hook.py;
  - research/detect/modules/cardet built in its card mode (cardet_card.c + the kernel: scalar
    soft-float by default, NEON with neon=True; position independent, no relocations, 8-byte
    aligned in the tail);
  - the CDT1 model (research/detect/cardet.py pack), 8-byte aligned in the tail;
  - a load-time function that calls card_start(window, model): it takes the work buffer and an
    8 MiB log from the stock pool and arms the hook cell;
  - ptp_xfer with its 0x9FF7 ReadTrace window read from `window` at run time.

The send hook records its CPU context (mode, SP, FPEXC, CPACR) for its first calls. From 30 s
after load, on one in 60 whole-frame detections (0x9100 / 0x92C0) it runs cardet on the frame
the stock detector is about to read, synchronously in the sender's context, and logs the
timing, the boxes and the 160 x 112 input image. tools/read_cardet.py reads the log. Read only apart
from its own buffers and the hook cell; without the card file the camera is stock.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c
from ..modules import dsp_hook
from . import dsp_log, ptp_xfer as px

ROOT = Path(__file__).resolve().parents[4]
MODULE = ROOT / 'research' / 'detect' / 'modules' / 'cardet'
DEFAULT_MODEL = ROOT / 'research' / 'detect' / 'car' / 'runs' / 'car_w100' / 'car_int8.bin'
LOAD_SIZE = 40


def card_blob(neon=False):
    """card_start at offset 0; needs arm-none-eabi-gcc."""
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['sh', str(MODULE / 'build.sh'), tmp, 'card' if neon else 'card-scalar'], check=True,
                       stdout=subprocess.DEVNULL)
        return (Path(tmp) / 'cardet.bin').read_bytes()


def pack_model(z30d=DEFAULT_MODEL):
    sys.path.insert(0, str(ROOT / 'research' / 'detect'))
    import cardet
    return cardet.pack(cardet.read_z30d(z30d))


def _align8(plan):
    plan.alloc(bytes((-plan.address) % 8))


def add(plan, blob, model):
    if not plan.card:
        raise ValueError('The car detector patch exists only as an SD card build')
    dsp_hook.add(plan)
    _align8(plan)
    code = plan.alloc(blob)
    _align8(plan)
    model_at = plan.alloc(model)
    window = plan.alloc(bytes(8))
    start = plan.alloc(bytes(LOAD_SIZE))
    plan.put(start, assemble(f'''
        push {{r4, lr}};
        {c('r0', window)}
        {c('r1', model_at)}
        {c('r12', code | 1)}
        blx r12;
        pop {{r4, pc}};
    ''', start, LOAD_SIZE))
    plan.on_load(start)
    info = px.add(plan, trace_window=window)
    plan.features['cardet'] = dict(code=hex(code), code_bytes=len(blob), model=hex(model_at),
                                   model_bytes=len(model), window=hex(window), on_load=hex(start),
                                   hooks=plan.features['dsp_hook'], ptp_xfer=info)
    return plan.features['cardet']


def build_patch(source, resident, blob=None, model=None, neon=False):
    blob = blob or card_blob(neon)
    model = model or pack_model()
    return dsp_log.link_patch(source, resident, lambda p: add(p, blob, model), 'cardet')
