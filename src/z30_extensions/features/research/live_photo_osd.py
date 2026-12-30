# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo live-view icon while Live Photo is on: a ring with a dot in it, in the line
width of the cloud icon beside it. Finer detail is lost on the camera's small screen.

Drawn by precapture_osd.py, in the same place: a build has one of the two features.
"""
from functools import lru_cache

from ..card import ready_banner_image as art
from . import precapture_osd as osd

X, Y, W, H = osd.X, osd.Y, osd.W, osd.H
EDGE, RING, GAP, CORE = 14.5, 13, 10, 5      # radii: dark edge, white ring, dark inside, white dot


@lru_cache(maxsize=1)
def pixels():
    """W x H RGBA. Alpha is 0 or 255 only, so painting the icon again does not darken its edges."""
    buf = [0.] * (W * H * 4)
    x, y = W / 2, H / 2
    for r, colour in ((EDGE, osd.DARK), (RING, osd.WHITE), (GAP, osd.DARK), (CORE, osd.WHITE)):
        art._over(buf, art._cover(art._edges([art.rounded_rect(x - r, y - r, x + r, y + r, r)]), W, H), colour)
    out = bytearray()
    for i in range(0, len(buf), 4):
        alpha = buf[i + 3]
        if alpha < 0.5:
            out.extend(bytes(4))
        else:
            out.extend(min(255, round(ch / alpha)) for ch in buf[i:i + 3])
            out.append(255)
    return bytes(out)


def add(plan, state, icon):
    """Before ready_banner.add. icon(state) returns 1 to show the icon, 0 for nothing."""
    osd.add(plan, state, icon, plan.alloc(bytes(8)), images=(pixels(),), name='live_photo_osd')
