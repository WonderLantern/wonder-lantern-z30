# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pre-capture and Live Photo as features of a card build, alone or together.

Both start on a half press, watch the same photo-file callback (0x100A6E8C) and need the photo
image memory, which Live Photo's movie memory profile takes away. So only one of them is on at a
time: turning one on turns the other off (precapture_ui.py, live_photo_ui.py). With both in the
build the callback has one hook that calls both, and one renderer draws the icon of the one in use.
"""
from ...assembly import assemble, constant as c, invoke as n
from . import live_photo_osd, precapture_osd
from .precapture import MEDIA_OFFSET, STATE_SIZE, add_hooks


def add(plan, *, precapture, live_photo):
    """Sets plan.features['jpeg_controller'] / ['live_photo'], which the menu pages use."""
    live = None
    if live_photo:
        from . import live_photo as lp
        from .live_photo_payload import PAYLOAD
        lp.add(plan, PAYLOAD, alone=not precapture)
        live = plan.features['live_photo']
    if not precapture:
        return
    from .precapture_payload import PAYLOAD
    state = plan.alloc(bytes(STATE_SIZE))
    f = add_hooks(plan, PAYLOAD, state, trace=False,
                  live=(live['state'], live['functions']['lp_photo']) if live else None)
    plan.features['jpeg_controller'] = dict(state=state, media=state + MEDIA_OFFSET, functions=f,
                                            revision=PAYLOAD['revision'])
    if live:
        # Images 1 and 2 are pre-capture's, 3 is Live Photo's.
        icon = plan.alloc(bytes(48))
        plan.put(icon, assemble(f'''push {{r4,lr}};{n(f['pc_icon'])}cbnz r0,done;
            {c('r0', live['state'])}{n(live['functions']['lp_icon'])}cbz r0,done;movs r0,#3;
            done:pop {{r4,pc}};''', icon, 48))
        precapture_osd.add(plan, state, icon, state + 16384, name='capture_osd', images=(
            precapture_osd.pixels(False), precapture_osd.pixels(True), live_photo_osd.pixels()))
