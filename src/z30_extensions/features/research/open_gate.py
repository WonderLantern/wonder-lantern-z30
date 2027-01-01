# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Open gate as a feature: 3:2 4K at 24 / 25 / 30p, three rows at the end of the stock
Frame size/frame rate list (docs/open-gate-32-readout.md). hq=True adds the three 1080p HQ rows after them
(docs/oversampled-1080p.md); they work through the same list, icons and i-menu lock.

The code is research/cmos_window.py without what only observes: the serial packet log, the
drive-mode log, the register snapshots and the page that starts them. That page takes the bitrate
page's names, number and text slots. Here the functions are named og_*, and the page registered in
the menu framework only holds the state: nothing opens it and it is in no category.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ..gyro import ui as vr
from ..menu.layout import EMPTY_SLOT
from . import cmos_window as cw

PAGE_INDEX = 996   # 995 Live Photo
ROWS = 1
TITLE_SLOT = ROOT_SLOT = LABEL_SLOT = MARK_SLOT = CURRENT_SLOT = EMPTY_SLOT
# Functions of the research page; nothing calls them here.
UNUSED = ('cmos_hook', 'cmos_write', 'cmos_close', 'cmos_export', 'cmos_log_export', 'spi_arm', 'spi_export',
          'window_cycle', 'window_pick', 'snap_tick', 'preview_graph')


class Names:
    """The framework's function table with cmos_window's bitrate_* entries kept as og_*."""

    def __init__(self, functions):
        self.functions = functions

    @staticmethod
    def own(name):
        return 'og_' + name[8:] if name.startswith('bitrate_') else name

    def __getitem__(self, name):
        return self.functions[self.own(name)]

    def __setitem__(self, name, address):
        self.functions[self.own(name)] = address

    def __contains__(self, name):
        return self.own(name) in self.functions


def _vr_guard(plan, f):
    """#162. The stock electronic crop cuts into the 3:2 readout at REC.

    Only the explicit frame-size selection turns it off. Never reconfigure
    the camera from a recording hook or the i-menu size strip.
    """
    def emit(source, size=96):
        address = plan.alloc(bytes(size))
        plan.put(address, assemble(source, address, size))
        return address

    f['og_active'] = emit(f'''push {{r4,lr}};{n(f['og_get'])}cbz r0,done;
        {c('r1', cw.WINDOW_PRESET)}ldr r1,[r0,r1];movs r0,#0;
        cmp r1,#{cw.FULL_PRESET};it eq;moveq r0,#1;done:pop {{r4,pc}};''')
    # Cover Nikon On itself, including standalone builds without Gyro.
    # Leave the shared property API, lens VR and the photo settings alone.
    on = emit(f'''push {{r4,lr}};{n(f['og_active'])}cbnz r0,refuse;
        movs r1,#1;movw r0,#{vr.EVR};{n(0x10465990)}pop {{r4,pc}};
        refuse:movs r0,#0;pop {{r4,pc}};''')
    plan.edit(vr.EVR_ON_FN, jump(vr.EVR_ON_FN, on, 10),
              'Open gate: inhibit electronic VR On while 3:2 is selected',
              bytes.fromhex('012140f62f40d9f7f5be'))


def prepare(plan, f, resources, allocation_size, hq=False):
    if any(name in f for name in ('og_get', 'cmos_export')):
        raise ValueError('Open gate is already in this build')
    names = Names(f)
    page = cw.prepare(plan, names, resources, allocation_size, native_og=True, observe=False, hq=hq)
    _vr_guard(plan, f)
    codes = page['codes']
    for name in UNUSED:
        del codes[name]
    codes['bitrate_open'] = codes['bitrate_action'] = 'movs r0,#0;bx lr;'
    codes['bitrate_labels'] = 'push {r4,lr};' + ''.join(
        f"{c('r0', text)}movw r1,#{slot};movs r2,#0;{n(f['text'])}"
        for slot, text in [*enumerate(page['og_strings'], cw.OG_SLOT),
                           *enumerate(page['hq']['strings'] if hq else (), cw.HQ_SLOT)]) + 'movs r0,#0;pop {r4,pc};'
    return page


def install_frame_rows(plan, f, page, menu):
    return cw.install_frame_rows(plan, Names(f), page, menu)


def finish(plan, f, page, identifiers):
    sizes = {**cw.SIZES, **(cw.HQ_SIZES if 'hq' in page else {})}
    for name, source in page['codes'].items():
        plan.put(Names(f)[name], assemble(source, Names(f)[name], sizes[name]))
    rows = page['frame_rows']
    hq = page.get('hq')
    plan.features['open_gate'] = dict(
        **(dict(hq_flag=hq['flag'], hq_ids=hq['ids']) if hq else {}),
        page_index=PAGE_INDEX, page_offset=page['page_offset'], state_offset=page['state_offset'],
        preset_offset=cw.WINDOW_PRESET, frame_size_rows=rows,
        **page['native_og'],
        functions={name: hex(f[Names.own(name)] | 1) for name in page['codes']})
