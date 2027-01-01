# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""AF-C tracking (OFF / ON), a row in the photo shooting menu, saved to WL-AFTRK.CFG;
read by the built-in tracker (features/photo/af_tracker.py).

v59 (2026-11-28, the user): only on / off, the zone group always 3 x 3 (v54..v58 had
OFF / 3x3 / 5x3 / 7x5). The saved value is the row flipped, value = row ^ 1, so a fresh
state (value 0) is ON. aftrk_choice returns the row: 0 OFF, 1 ON, which the tracker
reads as its size 1 (3 x 3). A v58 file (values 2, 3) reads as ON.
A direct row in the stock photo shooting menu and a row of the focus category
(menu/framework.py).
"""
from ...assembly import invoke as n
from ..menu.page import ListPage, Option, Save
from ..tracking3d.ui import enable_photo_tracking

PAGE_INDEX = 978   # 976 photo LUT / Free Wi-Fi, 977 Fn zebra (upstream), 979 focus limit, 980 network priority
OFF, ON = range(2)
LABELS = ('OFF', 'ON')
DEFAULT = ON
MAGIC = 0x31544157  # WAT1
PAGE = ListPage('aftrk', PAGE_INDEX, 'Enhanced AF-C',   # v95: was 'AF-C tracking' (the user)
                map(Option, LABELS), xor=1, choice='ensure', slots=(257, 262),   # of the block aftrk (menu/slots.py)
                save=Save(MAGIC, 'WL-AFTRK.CFG'))


def prepare(plan, f, resources, allocation_size):
    # The tracker asks for the row from the IMU task.
    # OFF while 3D tracking is on: that mode starts the stock tracker itself (tracking3d/tracking.py).
    trk3d = f"{n(f['trk3d_choice'])}movs r4,#{OFF};cmp r0,#1;beq done;" if 'trk3d_choice' in f else ''
    # Show the effective choice, including the temporary override by 3D.
    # Enabling Enhanced explicitly transfers control back from 3D.
    load = write = ''
    sizes = PAGE.reserve(plan, f)
    if trk3d:
        load = f"""movs r4,#0;{n(f['trk3d_get'])}cbz r0,own;
            ldr r1,[r0];cbnz r1,loaded;
            own:{n(f['aftrk_get'])}cbz r0,loaded;ldr r4,[r0];cmp r4,#1;
            ite eq;moveq r4,#0;movne r4,#1;loaded:"""
        # r5 is the stored value (0 = ON). If the second save fails,
        # restore the previous Enhanced preference as well.
        write = f"""{n(f['aftrk_save'])}cmp r0,#1;bne written;cmp r5,#0;bne written;
            {n(f['trk3d_get'])}cbz r0,written;mov r8,r0;ldr r0,[r8];cbz r0,success;
            movs r0,#0;str r0,[r8];dmb ish;{n(f['trk3d_save'])}cmp r0,#1;beq success;
            movs r0,#1;str r0,[r8];str r7,[r6];dmb ish;{n(f['aftrk_save'])}movs r0,#0;b written;
            success:movs r0,#1;written:"""
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, choice_first=trk3d,
                        load=load, write=write, rollback=True,
                        saved=f"cmp r5,#0;bne applied;{enable_photo_tracking(plan)}")
    plan.aftrk_choice = f['aftrk_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['af_tracker_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='ON', settings_file='WL-AFTRK.CFG',
        selections={'0': 'OFF (stock)', '1': 'ON (3x3 group)'},
        stored_value='row ^ 1, so a fresh state is ON',
        restore_policy='Restored on first use from any task (aftrk_choice runs ensure); ON without state')
