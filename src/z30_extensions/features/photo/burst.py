# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""SD-only C20/C30. Reuse the same hook routing for custom and full builds."""

from ... import card
from ...assembly import constant as c, invoke as n, jump
from ...platform.z30_120 import BASE
from ..gyro.native import emit, pack
from . import burst_guard as drive_guard, burst_menu as dual_menu, burst_modes
from .burst_guard import ACTIVE
from .burst_menu import check
import struct

SHARED = {0x100C93B6: 'LUT', 0x1009FC34: 'writer', 0x10096EE6: 'JPEG', 0x103BC43E: 'draw'}


def route(plan, edit, burst):
    """One owner for each entire displaced window. Preserve flags and all GPRs."""
    site = edit.address
    (normal,) = [e for e in plan.edits if e.offset == site - BASE]
    check(normal.expected == edit.expected, f'Window sizes differ at {site:#x}')

    def target(code):
        address = struct.unpack_from('<I', code, 4 if site % 4 == 0 else 6)[0]
        check(address & 1 and code == jump(site, address, len(code)), 'Non-jump hook')
        check(plan.tail_base <= address < plan.address, 'Unexpected branch destination')
        return address

    a, b = target(normal.replacement), target(burst)
    # Reserving a fast pre-capture ticket sets ACTIVE even in the finder.
    # Keep the shared icon renderer for WAIT_UP and READY only. Do not
    # change flags, other hooks or the high-speed preview during capture.
    standby = ''
    if SHARED[site] == 'draw' and 'jpeg_controller' in plan.features:
        standby = f"""{c('r1', plan.fast_pre[1])}ldr r1,[r1];
            sub.w r1,r1,#1;lsr.w r1,r1,#1;cbz r1,normal;"""
    handler = emit(
        plan,
        f"""
        push {{r0,r1}};{c('r0', plan.tail_base + ACTIVE)}ldr r0,[r0];cbz r0,normal;
        {standby}
        pop {{r0,r1}};ldr.w pc,=0x{b:x};
        normal:pop {{r0,r1}};ldr.w pc,=0x{a:x};.ltorg""",
        80 if standby else 56,
    )
    plan.edits.remove(normal)
    plan.edit(site, jump(site, handler, len(burst)), 'Burst dispatch ' + SHARED[site], edit.expected)
    return [site, a, b]


class Burst:
    def reserve(self, plan):
        from .burst_payload import load

        data, meta = load()
        base = plan.tail_base
        check(plan.address == base and not base & 65535, 'Burst requires an aligned first allocation')
        plan.alloc(card.relocate(data, meta['relocs'], base - card.LINK_BASE))
        self.layout = meta['layout']
        self.ctl = base + self.layout['control']
        self.fn = {key: base + offset for key, offset in meta['functions'].items()}
        self.abi, self.lab = meta['abi'], self.layout['lab']
        audio = None
        if hasattr(plan, 'burst_sound'):
            from ..sound.burst import reserve

            audio = reserve(plan, self.layout, meta['limits'])
            self.layout['sound'] = audio
        self.modes = burst_modes.Modes(plan, self.fn)
        self.page = dual_menu.selector(self.ctl, self.modes.ui, meta['limits'], audio)
        # Pre-capture is optional. Only the combined menu binds the
        # half-press task, so a burst-only card stays a full-press build.
        plan.fast_pre = (
            self.ctl,
            base + self.layout['state'] + self.layout['size'] - 344,
            self.fn['burst_preselect'],
            self.page,
        )
        self.edits = []
        for site, length, value, relocations in meta['hooks']:
            self.edits.append(card.CardEdit(site, plan.image.read(site, length), bytes.fromhex(value), relocations))
        for offset in meta['init']:
            plan.on_load(base + offset)
        plan.burst_active = base + ACTIVE
        plan.burst_select = self.fn['burst_select']

    def _guard_capture(self, plan, freeze=0):
        # All selectors enter through BurstChoice.action, including the rear
        # dial. A cancelled group must always be able to release its memory.
        controls = [
            plan.features[k]['state_offset'] for k in ('precapture_control', 'live_photo_control') if k in plan.features
        ]
        self.layout['peers'] = controls
        audio = self.layout.get('sound')
        if not controls and not freeze and not audio:
            return
        # Both saved rows use +12 = last applied row + 1, +16 = apply in flight.
        # A requested OFF isn't sufficient until the worker acknowledged OFF.
        checks = ''.join(
            f"""{c('r1', offset)}add r1,r0,r1;ldr r2,[r1,#16];cbnz r2,deny;
            ldr r2,[r1];cbnz r2,deny;ldr r2,[r1,#12];cmp r2,#1;bne deny;"""
            for offset in controls
        )
        original = plan.tail_base + 0x1018D
        if audio:
            original = (
                emit(
                    plan,
                    f"""push {{r4,lr}};mov r4,r1;{n(original)}
                cmp r4,#0;bne done;mov r4,r0;{n(audio['wake'])}mov r0,r4;
                done:pop {{r4,pc}};""",
                    48,
                )
                | 1
            )
        ensure = n(self.page.f['ensure']) + 'cbz r0,deny;' if controls else ''
        code = f"""cbnz r1,forward;push {{r0-r2,lr}};{ensure}
            {checks}{n(freeze) if freeze else ''}pop {{r0-r2,lr}};
            forward:{c('r12', original)}bx r12;
            deny:movs r0,#0;add sp,#12;pop {{pc}};"""
        arm = emit(plan, code, 160)
        plan.put(self.ctl + 16, pack(arm | 1))

    def install(self, plan):
        base = plan.tail_base
        routes = []
        for e in self.edits:
            data = card.relocate(e.replacement, e.relocs, base - card.LINK_BASE)
            if e.address in SHARED and any(normal.offset == e.address - BASE for normal in plan.edits):
                routes.append(route(plan, e, data))
            else:
                plan.edit(e.address, data, 'Burst capture', e.expected)
        # A custom build can omit any of the normal paths. A present path
        # has to pass the exact jump and window checks in route() above.
        self.layout['routes'] = routes
        freeze = 0
        if 'photo_lut' in plan.features:
            from . import burst_lut

            self.layout['fast_lut'] = burst_lut.install(plan, self.layout, self.page.f)
            freeze = self.layout['fast_lut']['freeze']
        self._guard_capture(plan, freeze)
        self.layout['auto_mode'] = self.modes.install(plan, self.ctl, self.page.f)
        self.layout['ui'] = dual_menu.install(plan, self.ctl, self.modes.ui, self.page)
        self.layout['peer_picks'] = [
            self.page.f[k] for k in ('precap_pick', 'precap_pick_standard', 'live_pick') if k in self.page.f
        ]
        self.layout['error'] = self.page.f['show_error']
        # The two native decisions run outside the sensor IRQ. Preserve
        # Nikon's behavior exactly when no burst owns the first frame.
        active = c('r0', base + ACTIVE) + 'ldr r0,[r0];'
        display = emit(
            plan,
            f"""mov r4,r0;cbnz r4,done;{active}cbz r0,done;
            {n(self.fn['hook_ui_is_cont'])}cbz r0,done;movs r4,#3;
            done:{c('r0', 0xC181B4B4)}ldrh r0,[r0];lsls r0,r0,#22;
            {c('r12', 0x1045A801)}bx r12;""",
        )
        plan.edit(0x1045A7F8, jump(0x1045A7F8, display), 'Burst S display', bytes.fromhex('0446624800888005'))
        drive = emit(
            plan,
            f"""push {{r4,lr}};mov r4,r1;{active}
            mov r1,r2;ldrb r2,[r4,#29];{n(self.fn['hook_cap_is_cont'])}pop {{r4,pc}};""",
        )
        plan.edit(
            0x10222508,
            jump(0x10222508, drive, 26),
            'Burst single group',
            bytes.fromhex('0bd0012a03d0022a01d0032a05d1497f052902d0062900d00120'),
        )
        guard = plan.alloc(drive_guard.guard(base, plan.address - base, shutter=self.abi[7], new_photo=self.lab[18]))
        plan.edit(drive_guard.SITE, jump(drive_guard.SITE, guard), 'Burst H+ limit', drive_guard.BEFORE)
        self.layout['guard'] = guard - base
        plan.features['high_speed_burst'] = self.layout
