# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Versioned SD sound preferences; corrupt/missing settings leave sound OFF.

Native file operations run in task context, never in an interrupt. The WLS1
payload in WL.CFG contains full-press enable, file and volume, then the
half-press choice and volume packed into one word. The legacy 16-byte file
contains WLS1, enabled, file index, and the complement of their XOR.
Saving uses the native create/truncate mode, checks short writes and close,
and reports failure without disabling the working in-memory sound.
"""
from ..menu.layout import CONFIG_MAGIC, ENABLED, HALF_BUFFER, SELECTED, RESULT, SUCCESS, SETTINGS_FD, VOLUME
from ...assembly import constant, invoke


def settings_code(f, path, *, state_get='get', close='settings_close',
                  magic=CONFIG_MAGIC, enabled_offset=ENABLED, selected_offset=SELECTED,
                  fd_offset=SETTINGS_FD, enabled_max=1, selected_max=4,
                  load_sound=True, restore_enabled=False, flag_offset=None,
                  extra_offset=None, extra_max=0, legacy_magic=None):
    """Emit a checked SD record; optional layout supports independent video state.

    legacy_magic: original tag of a separate 16-byte file when the unified
    tag has changed. Never look up this tag in the shared WL.CFG.

    flag_offset: a 0/1 state word kept in bit 8 of the record's enabled word.
    Records without the bit (written before it existed) restore it as 0; a
    module without flag_offset rejects a record that has it set.

    extra_offset: a state word (0..extra_max) kept in the third payload word of the
    unified WL.CFG record, which older builds write as 0 and never read. A missing or
    out-of-range value restores as 0, before the sound loads; the legacy 16-byte
    record has no room for it and leaves the word as it is.
    """
    CONFIG_MAGIC, ENABLED, SELECTED, SETTINGS_FD = magic, enabled_offset, selected_offset, fd_offset
    c = constant
    call = lambda name: invoke(f[state_get if name == 'get' else close if name == 'settings_close' else name])
    n = invoke
    report_success = (f'movs r0,#0;str r0,[r4,#{RESULT}];' if state_get == 'get' else
                      f"{invoke(f['get'])}movs r1,#0;str r1,[r0,#{RESULT}];")
    report_failure = (f'movs r0,#8;str r0,[r4,#{RESULT}];' if state_get == 'get' else
                      f"{invoke(f['get'])}movs r1,#8;str r1,[r0,#{RESULT}];")
    restore = (f'''str r6,[r4,#{SELECTED}];cmp r5,#0;beq done;
        mov r0,r6;{call('load')}cmp r0,#1;bne done;str r5,[r4,#{ENABLED}];b done;'''
        if load_sound else (f'str r5,[r4,#{ENABLED}];' if restore_enabled else '') + f'str r6,[r4,#{SELECTED}];b done;')
    if flag_offset is None:
        save_enabled = f'ldr r1,[r4,#{ENABLED}];'
        check_enabled = f'cmp r5,#{enabled_max};bhi done;'
    else:
        if load_sound or enabled_max > 255:
            raise ValueError('A flag bit needs an enabled value below 256 without sound loading')
        save_enabled = (f'ldr r1,[r4,#{ENABLED}];ldr r2,[r4,#{flag_offset}];cmp r2,#0;beq flag_clear;'
                        'orr r1,r1,#256;flag_clear:')
        check_enabled = f'bic r1,r5,#256;cmp r1,#{enabled_max};bhi done;'
        restore = (f'ubfx r1,r5,#8,#1;str r1,[r4,#{flag_offset}];and r5,r5,#255;' + restore)
    initialize = f"""
        mov r0,sp;movs r1,#48;{n(0x10199c40)}
        mvn r0,#0;str r0,[sp,#8];mov r0,sp;{c('r1',path)}{n(0x1033829e)}
    """
    if extra_offset is None:
        save_extra, restore_extra = 'movs r1,#0;str r1,[sp,#8];', ''
    else:
        save_extra = f'ldr r1,[r4,#{extra_offset}];str r1,[sp,#8];'
        restore_extra = (f'ldr r1,[sp,#56];cmp r1,#{extra_max};bls extra_ok;movs r1,#0;'
                         f'extra_ok:str r1,[r4,#{extra_offset}];')
    use_unified = 'cfg_write' in f and 'cfg_read' in f
    # Native wrapper 10338414 converts raw zero-success to SUCCESS.
    # Raw write 102c8a6a is operation 9, with the same count-out convention.
    save_last, restore_last = 'movs r1,#0;', ''
    if load_sound and 'half_restore' in f:
        # Older builds always wrote zero here. Restore before the independent
        # full-press path, which can exit early when OFF or missing its WAV.
        save_last = f"""ldr r1,[r4,#{HALF_BUFFER}];cbz r1,no_half;
            ldr r2,[r1,#{VOLUME}];ldr r1,[r1,#{ENABLED}];orr r1,r1,r2,lsl #8;no_half:"""
        restore_last = f"ldr r0,[sp,#60];mov r1,r4;{call('half_restore')}"
    if use_unified:
        save_body = f"""
            push {{r4-r6,lr}};sub sp,#24;{call('get')}mov r4,r0;cmp r4,#0;beq failed;
            {save_enabled}str r1,[sp];ldr r1,[r4,#{SELECTED}];str r1,[sp,#4];
            {save_extra}{save_last}str r1,[sp,#12];
            {c('r0',CONFIG_MAGIC)}mov r1,sp;{invoke(f['cfg_write'])}cmp r0,#1;bne failed;
            {report_success}movs r0,#1;b done;
            failed:cmp r4,#0;beq no_state;
            {report_failure}
            no_state:movs r0,#0;done:add sp,#24;pop {{r4-r6,pc}};
        """
        restore_body = f"""
            push {{r4-r8,lr}};sub sp,#72;{call('get')}mov r4,r0;cmp r4,#0;beq done;
            {c('r0',CONFIG_MAGIC)}add r1,sp,#48;{invoke(f['cfg_read'])}cmp r0,#1;bne legacy;
            ldr r5,[sp,#48];{check_enabled}ldr r6,[sp,#52];cmp r6,#{selected_max};bhi done;
            {restore_extra}{restore_last}{restore}
            legacy:
            {initialize}
            mov r0,r4;{call('settings_close')}cmp r0,#1;bne done;
            mov r0,sp;movs r1,#0;movs r2,#0;{n(0x103382a2)}
            ldr r1,[sp,#8];str r1,[r4,#{SETTINGS_FD}];
            {c('r1',SUCCESS)}cmp r0,r1;bne cleanup;
            ldr r0,[sp,#8];str r0,[r4,#{SETTINGS_FD}];
            mov r0,sp;add r1,sp,#48;movs r2,#17;add r3,sp,#40;{n(0x10338414)}mov r5,r0;
            mov r0,sp;{n(0x1033832e)}{c('r1',SUCCESS)}cmp r0,r1;bne cleanup;
            mvn r0,#0;str r0,[r4,#{SETTINGS_FD}];
            cmp r5,r1;bne done;ldr r0,[sp,#40];cmp r0,#16;bne done;
            ldr r0,[sp,#48];{c('r1',magic if legacy_magic is None else legacy_magic)}cmp r0,r1;bne done;
            ldr r5,[sp,#52];{check_enabled}ldr r6,[sp,#56];cmp r6,#{selected_max};bhi done;
            eor r0,r0,r5;eor r0,r0,r6;mvn r0,r0;ldr r1,[sp,#60];cmp r0,r1;bne done;
            {restore}
            cleanup:mov r0,r4;{call('settings_close')}
            done:movs r0,#0;add sp,#72;pop {{r4-r8,pc}};
        """
    else:
        save_body = f"""
            push {{r4-r8,lr}};sub sp,#64;{call('get')}mov r4,r0;cmp r4,#0;beq failed;
            {initialize}
            mov r0,r4;{call('settings_close')}cmp r0,#1;bne failed;
            mov r0,sp;{c('r1',0x301)}movs r2,#0;{n(0x103382a2)}
            ldr r1,[sp,#8];str r1,[r4,#{SETTINGS_FD}];
            {c('r1',SUCCESS)}cmp r0,r1;bne failed;
            ldr r0,[sp,#8];str r0,[r4,#{SETTINGS_FD}];
            {c('r0',CONFIG_MAGIC)}str r0,[sp,#48];{save_enabled}str r1,[sp,#52];
            eor r0,r0,r1;ldr r1,[r4,#{SELECTED}];str r1,[sp,#56];eor r0,r0,r1;mvn r0,r0;str r0,[sp,#60];
            movs r0,#0;str r0,[sp,#40];ldr r0,[sp,#8];add r1,sp,#48;movs r2,#16;add r3,sp,#40;
            {n(0x102c8a6a)}mov r5,r0;ldr r6,[sp,#40];mov r0,sp;{n(0x1033832e)}
            {c('r1',SUCCESS)}cmp r0,r1;bne failed;
            mvn r0,#0;str r0,[r4,#{SETTINGS_FD}];cmp r5,#0;bne failed;cmp r6,#16;bne failed;
            {report_success}movs r0,#1;b done;
            failed:cmp r4,#0;beq no_state;
            mov r0,r4;{call('settings_close')}
            report:{report_failure}
            no_state:movs r0,#0;done:add sp,#64;pop {{r4-r8,pc}};
        """
        restore_body = f"""
            push {{r4-r8,lr}};sub sp,#72;{call('get')}mov r4,r0;cmp r4,#0;beq done;
            {initialize}
            mov r0,r4;{call('settings_close')}cmp r0,#1;bne done;
            mov r0,sp;movs r1,#0;movs r2,#0;{n(0x103382a2)}
            ldr r1,[sp,#8];str r1,[r4,#{SETTINGS_FD}];
            {c('r1',SUCCESS)}cmp r0,r1;bne cleanup;
            ldr r0,[sp,#8];str r0,[r4,#{SETTINGS_FD}];
            mov r0,sp;add r1,sp,#48;movs r2,#17;add r3,sp,#40;{n(0x10338414)}mov r5,r0;
            mov r0,sp;{n(0x1033832e)}{c('r1',SUCCESS)}cmp r0,r1;bne cleanup;
            mvn r0,#0;str r0,[r4,#{SETTINGS_FD}];
            cmp r5,r1;bne done;ldr r0,[sp,#40];cmp r0,#16;bne done;
            ldr r0,[sp,#48];{c('r1',CONFIG_MAGIC)}cmp r0,r1;bne done;
            ldr r5,[sp,#52];{check_enabled}ldr r6,[sp,#56];cmp r6,#{selected_max};bhi done;
            eor r0,r0,r5;eor r0,r0,r6;mvn r0,r0;ldr r1,[sp,#60];cmp r0,r1;bne done;
            {restore}
            cleanup:mov r0,r4;{call('settings_close')}
            done:movs r0,#0;add sp,#72;pop {{r4-r8,pc}};
        """
    return {
        'settings_close': f"""
            push {{r4,lr}};mov r4,r0;ldr r0,[r4,#{SETTINGS_FD}];cmp r0,#0;blt good;
            {n(0x102c89ee)}cmp r0,#0;bne bad;
            good:mvn r0,#0;str r0,[r4,#{SETTINGS_FD}];movs r0,#1;pop {{r4,pc}};
            bad:movs r0,#0;pop {{r4,pc}};
        """,
        'save_settings': save_body,
        'restore_settings': restore_body,
    }
