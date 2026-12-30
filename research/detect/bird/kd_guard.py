# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Keep legacy proposals byte exact and evaluate the distilled P3 tail sparsely."""

import struct
import torch
import numpy as np
from kd_teacher import OUT
import usb_v2_check as usb
import export_bird as ex

BASE = OUT.parent / 'local01/full'


def export():
    folder = OUT / 'guard'
    folder.mkdir(exist_ok=True)
    # Extend p3_dw lifetime past head8. The new slot starts after all live
    # tensors (including fpn3) and ends before the QNN padding scratch.
    net = bytearray((BASE / 'b7m_320/bird.qnn').read_bytes())
    header = struct.unpack_from('<16I', net)
    assert header[2:6] == (37, 165696, 0, 89600)
    offset = 67200
    for op, field in ((32, 24), (33, 16), (33, 20)):
        at = 64 + op * 36 + field
        assert struct.unpack_from('<I', net, at) == (13184,)
        struct.pack_into('<I', net, at, offset)
    assert offset + 1120 * 20 <= header[5]
    (folder / 'bird.qnn').write_bytes(net)

    student = usb.model('b7m_320', OUT / 'ep09')
    graph = ex.model_to_qnn_net(student)
    lut = {v['name']: v for v in graph['ops']}
    graph['ops'] = [lut['p3_pw'], lut['head8']]
    graph['ops'][0]['ins'] = ['input']
    graph['shape'] = (1, 4, 20)
    graph['outputs'] = ['head8']
    x = np.random.default_rng(2001).integers(256, size=graph['shape'])
    t = ex.qnn.run(graph, x)
    blob, info = ex.qnn.pack(graph, t)
    (folder / 'tail.qnn').write_bytes(blob)
    print('tail', sum(info['macs']), len(blob))


if __name__ == '__main__':
    torch.set_num_threads(3)
    export()
