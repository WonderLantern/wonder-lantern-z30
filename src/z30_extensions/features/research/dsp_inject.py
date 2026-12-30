# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research WL.PATCH: put test pictures before the stock face detector and read what it finds.

Card builds only; nothing but this in the patch. The mailbox hooks and the load-time function are the
ones of dsp_log.py; the module is research/detect/modules/dsp_inject/dsp_inject.c. The pictures go into
its pool buffer over PTP 0x9FFA and the results come back over 0x9FF7 (research/detect/face/inject_test.py).
The camera writes only its own buffer, the hook cell and, while there are pictures, the grey frame in
the coprocessor's work area that the detector is about to read. On the host's request (probe.py) it also
changes parameters of the coprocessor's program in RAM, never its code, and puts them back afterwards.

With a model (face.qnn and fusion.bin of a training run) our own detector works beside the stock one
(research/detect/modules/face_fuse). It starts switched off unless
built with add=True; research/detect/face/fusion.py switches it, and in one
of its modes it appends faces to the stock list.
"""
import subprocess
import tempfile
from pathlib import Path

from . import dsp_log

MODULE = dsp_log.MODULE.parent / 'dsp_inject'


def blob(*flags):
    """card_start at offset 0; needs arm-none-eabi-gcc."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'dsp_inject.bin'
        subprocess.run(['sh', str(MODULE / 'build.sh'), str(out), *flags], check=True, stdout=subprocess.DEVNULL)
        return out.read_bytes()


def build_patch(source, resident, model=(), add=False, eye=None):
    """model: (face.qnn, fusion.bin), and chooser.bin for a second look at small faces, as bytes.
    eye: optional eye.qnn bytes (EyeNet 48x48 refiner). add: our detector adds faces from power-on."""
    if add and not model:
        raise ValueError('add needs a model')
    if eye is not None and not model:
        raise ValueError('eye needs a model')
    has_chooser = len(model) > 2
    data = tuple(model)
    if eye is not None:
        if not has_chooser:
            data = data + (bytes(4),)
        data = data + (eye,)
    flags = [*['-DFUSE'] * bool(model), *['-DFUSE_ADD'] * add, *['-DCHOOSE'] * has_chooser, *['-DEYE'] * (eye is not None)]
    code = blob(*flags)
    return dsp_log.link_patch(source, resident, lambda p: dsp_log.add(p, code, 'dsp_inject', store=True, data=data), 'dsp-inject')
