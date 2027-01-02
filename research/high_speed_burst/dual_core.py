# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Opt-in C20/C30 build. The single-rate labs keep their exact v89 layout."""

from compile_core import PROFILES, check, replace

BUILDS = {'C20': 0x27010120, 'C30': 0x27010130}


def upgrade(text, name):
    text = replace(text, f'{PROFILES[name][2]:#x}u', f'{BUILDS[name]:#x}u')
    text = replace(text, '#include "finder.h"', '#define DUAL_BURST\n#include "dual.h"\n#include "finder.h"')
    text = replace(
        text,
        '    if (word(0xc2525dbcu, 0) != 1u) return;',
        """    if (word(0xc2525dbcu, 0) != 1u || word(0xc25018f0u, 0) ||
        word(0xc2501620u, 0) || (word(0xc2501708u, 0) & 255u) != 3u) return;""",
    )
    text = replace(
        text,
        'static void recover_evf_clean(struct state *s) {',
        'static void recover_evf_clean(struct state *s) {\n    if (!photo_view()) return;',
    )
    text = replace(text, '        *ADDR_SW_Q0 = 0u;', '        if (!photo_view()) return;\n        *ADDR_SW_Q0 = 0u;')
    text = replace(text, '    if (!cfg && ready) {', '    if (!cfg && ready && photo_view()) {')
    # A menu has no EVF receipts. Still require the OEM writer, all software
    # and hardware fences, and a known stationary UI before using Q1.
    text = replace(
        text,
        'LOAD(s->evf_valid)>=2u && software_idle();',
        '(LOAD(s->evf_valid)>=2u || menu_idle()) && software_idle();',
    )
    text = replace(text, 'if(stock_live(s) &&', 'if((stock_live(s) || (menu_idle() && stock_live_post(s))) &&')
    text = replace(
        text,
        'LOAD(s->evf_valid)>=2u && *ADDR_EVF_Q0) return ST_SAVED;',
        '((LOAD(s->evf_valid)>=2u && *ADDR_EVF_Q0) || (menu_idle() && software_idle()))) return ST_SAVED;',
    )
    i = text.index('static void fmt_stream_jpg(')
    j = text.index('static void fmt_batch_log(', i)
    text = text[:i] + text[j:]
    text = replace(text, 'char jpath[20];', 'char jpath[24];')
    text = replace(text, 'char jpgp[20];', 'char dir[12];')
    text = replace(
        text,
        '        if (exists_file(logp)) continue;',
        """        int32_t fd = OPEN(logp, 0u, 0u);
        if (fd >= 0) {
            if (CLOSE(fd)) return 0;
            continue;
        }
        if ((U)fd != FILE_MISSING) return 0;""",
    )
    # No progress files on the SD path. Keep the final CRC and log collision check.
    i = text.index('        unsigned i;\n        for (i=1u;i<=6u;i++)')
    j = text.index('        *out_idx = b;', i)
    text = (
        text[:i]
        + """        batch_dir(dir, b);
        if (((U (*)(const char *, U))0x102c8c27u)(dir, 0u)) continue;
"""
        + text[j:]
    )
    i = text.index('/* Independent 128-byte records.')
    j = text.index('static int export_c3b_log(', i)
    text = (
        text[:i]
        + """#define progress_record(s, b, p) 1
#define progress_evf(s, b, p) 1
#define progress_probe(s, b, p) 1

"""
        + text[j:]
    )
    text = replace(text, '    if (point) path[9] =', '    if (exists_file(path)) return 0;\n    if (point) path[9] =')
    # Reserve before publishing active_slot. Reuse only a cancelled, never
    # consumed reservation. The writer still refuses any existing file.
    i = text.index('                STORE(s->pre_batch_ok, 0u);')
    j = text.index('                view_arm(s,', i)
    check(text[i:j].count('find_free_batch_slot_from') == 1, 'Changed ARM block')
    text = text[:i] + text[j:]
    text = replace(
        text,
        '            s->active_ptr = active_slot;',
        """            if (!LOAD(s->pre_batch_ok)) {
                unsigned slot;
                if (!find_free_batch_slot_from(LOAD(s->batch_hint), &slot)) {
                    s->status = ST_IO;
                    unlock(&s->u_lock);
                    return;
                }
                STORE(s->pre_batch_idx, slot);
                STORE(s->batch_hint, slot + 1u);
                STORE(s->pre_batch_ok, 1u);
            }
            s->active_ptr = active_slot;""",
    )
    return text + '\n#include "dual_choice.h"\n'


def preview(text):
    text = replace(
        text,
        '    /* Read live LCD 720x480 NV12 bank table. */',
        """    if (menu_idle()) return 0u;
    /* Read live LCD 720x480 NV12 bank table. */""",
    )
    # A late latch must not make the IPU write into the displayed bank.
    i = text.index('    /* Track active-bank transitions')
    j = text.index('    U y  = ybank[next_slot];', i)
    text = (
        text[:i]
        + """    if (cur_act != cur_req || cur_act > 1u || (valid_mask & 3u) != 3u) {
        ++v->missed;
        return 0;
    }
    if (v->rendered && cur_act != v->on_screen) ++v->desc[22];
    v->on_screen = cur_act;
    U next_slot = cur_act ^ 1u;
    if (ybank[0] == ybank[1] || uvbank[0] == uvbank[1]) return 0;
    int can_flip = 1;
"""
        + text[j:]
    )
    text = replace(
        text,
        '    if (done == 1u && can_flip && preview_active(s)) {',
        """    if (done == 1u && can_flip && preview_active(s) &&
        !menu_idle() && lcd_owned(reg260_b, next_slot, y, uv)) {
        burst_meter(y, yp, LOAD(s->ctl.a), LOAD(s->ctl.r), LOAD(s->ctl.q.used), tag);
        if (!preview_active(s) || !lcd_owned(reg260_b, next_slot, y, uv)) return 0;
""",
    )
    return replace(text, 'static int preview_active(', '#include "dual_preview.h"\n\nstatic int preview_active(')
