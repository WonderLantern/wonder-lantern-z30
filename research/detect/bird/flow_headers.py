# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate the production equivalents of injection headers."""

from pathlib import Path
import sys
import export_body
import export_p2
import export_rank
import flow_train


def write(out):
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


if __name__ == '__main__':
    write(Path(sys.argv[1]))
