# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Shared Thumb-2 unified config store (A:\\Z30\\WL.CFG, fallback A:\\WL.CFG).

All extension settings share one compact binary file in Z30/WL.CFG instead of
scattering a dozen WL-*.CFG files across the card root. Each feature owns one
24-byte record keyed by its 4-byte tag (its existing MAGIC word) and protected
by a complemented XOR checksum.

Calling conventions (Thumb-2, task context only):
  cfg_read(r0=tag, r1=out4_ptr) -> r0 = 1 if found & checksum valid, else 0
  cfg_write(r0=tag, r1=in4_ptr) -> r0 = 1 after verified replacement, else 0
"""
from ...assembly import constant, invoke
from ...host.config import (
    BUF_BYTES,
    CFG_CAMERA_PATH,
    CFG_FALLBACK_PATH,
    HEADER_BYTES,
    MAGIC,
    MAX_BYTES,
    MAX_RECORDS,
    RECORD_BYTES,
)
from .layout import SUCCESS

MEMSET = 0x10199C40
SET_PATH = 0x1033829E
OPEN = 0x103382A2
READ = 0x10338414
CLOSE = 0x1033832E
FD_CLOSE = 0x102C89EE
FD_WRITE = 0x102C8A6A
CACHE_CLEAN = 0x10204B0C
CACHE_CLEAN_INVALIDATE = 0x10204B7C
CREATE = 0x301
DELETE = 0x10338460
RENAME = 0x103384F6

SIZES = dict(cfg_load_file=352, cfg_source=224, cfg_verify=320, cfg_commit=480,
             cfg_read=320, cfg_write=416)


def prepare(plan):
    """Three consecutive 8.3 paths per directory, at +0, +16, +32."""
    def paths(path):
        directory = path[:-len('WL.CFG')]
        names = [path, directory + 'WLCF.NEW', directory + 'WLCF.BAK']
        if any(len(name) >= 16 for name in names):
            raise ValueError('Config paths must fit in 16 bytes including NUL')
        return plan.alloc(b''.join(name.encode('ascii').ljust(16, b'\0') for name in names))
    return dict(primary=paths(CFG_CAMERA_PATH), fallback=paths(CFG_FALLBACK_PATH))


def code(f, paths, buf_offset, lock_offset=None):
    """Emit Thumb-2 assembly for cfg_load_file, cfg_read and cfg_write."""
    c = constant
    n = invoke
    call = lambda name: invoke(f[name])
    # The file object uses bytes 0..47 and the byte count uses 48..51.
    # Stage the dial snapshot under the same file lock, then publish it on success.
    sync = finish = ''
    if 'modelook_sync' in f:
        sync = f"""
            mov r0,r4;mov r1,r5;mov r2,r6;mov r3,r7;{call('modelook_sync')}
            str r0,[sp,#52];str r1,[sp,#56];str r2,[sp,#60];
        """
        finish = """
            ldr r1,[sp,#52];cbz r1,no_snapshot;cmp r0,#1;bne drop;
            ldr r2,[sp,#56];ldr r3,[sp,#60];str r3,[r2];
            drop:movs r2,#0;dmb ish;str r2,[r1];no_snapshot:
        """
    if lock_offset is None:
        lock_offset = buf_offset + BUF_BYTES
    return {
        # -1 means open failed. Once opened, a bad read/close or malformed
        # header returns -2. Never treat an unreadable table as an empty one.
        'cfg_load_file': f'''
            push {{r4-r8,lr}}; sub sp,#64; mov r4,r0; mov r5,r1;
            mov r0,sp; movs r1,#48; {n(MEMSET)}
            mvn r0,#0; str r0,[sp,#8]; mov r0,sp; mov r1,r4; {n(SET_PATH)}
            mov r0,sp; movs r1,#0; movs r2,#0; {n(OPEN)}
            {c('r1', SUCCESS)} cmp r0,r1; bne open_fail;
            mov r0,r5; {c('r1', BUF_BYTES)} {n(CACHE_CLEAN_INVALIDATE)}
            movs r6,#0;
            loop: {c('r2', MAX_BYTES + 1)} subs r2,r2,r6; beq read_done;
            movs r0,#0; str r0,[sp,#48];
            mov r0,sp; add r1,r5,r6; add r3,sp,#48; {n(READ)}
            {c('r1', SUCCESS)} cmp r0,r1; bne close_fail;
            ldr r0,[sp,#48]; cmp r0,#0; beq read_done;
            add r6,r6,r0; b loop;
            read_done: mov r0,sp; {n(CLOSE)} {c('r1', SUCCESS)} cmp r0,r1; bne fail;
            mov r0,r5; {c('r1', BUF_BYTES)} {n(CACHE_CLEAN_INVALIDATE)}
            cmp r6,#{HEADER_BYTES}; blo fail;
            ldr r0,[r5]; {c('r1', MAGIC)} cmp r0,r1; bne fail;
            ldr r7,[r5,#4]; cmp r7,#{MAX_RECORDS}; bhi fail;
            add r0,r7,r7,lsl #1; lsls r0,r0,#3; adds r0,#{HEADER_BYTES}; cmp r6,r0; bne fail;
            mov r0,r7; b out;
            close_fail: mov r0,sp; {n(CLOSE)} b fail;
            open_fail: ldr r0,[sp,#8]; cmp r0,#0; blt missing; {n(FD_CLOSE)}
            missing: mvn r0,#0; b out;
            fail: mvn r0,#1;
            out: add sp,#64; pop {{r4-r8,pc}};
        ''',
        # r0=buffer, r1=lock. +12 pins the directory, +16 records whether
        # CFG (1) or the backup after an interrupted rename (2) was loaded.
        # Only a genuinely new store may try the root if Z30 isn't writable.
        'cfg_source': f'''
            push {{r4-r8,lr}};mov r4,r0;mov r5,r1;ldr r6,[r5,#12];
            cbnz r6,probe;{c('r6', paths['primary'])}
            probe:movs r7,#1;mov r0,r6;mov r1,r4;{call('cfg_load_file')}
            cmn r0,#1;bne found;
            movs r7,#2;add r0,r6,#32;mov r1,r4;{call('cfg_load_file')}
            cmn r0,#1;bne found;
            ldr r1,[r5,#12];cbnz r1,error;
            {c('r1', paths['fallback'])}cmp r6,r1;beq done;mov r6,r1;b probe;
            found:cmp r0,#0;blt error;str r6,[r5,#12];str r7,[r5,#16];b done;
            error:mvn r0,#1;
            done:pop {{r4-r8,pc}};
        ''',
        # Compare the closed staging file byte for byte with RAM. The 128-byte
        # scratch area begins on a cache line outside the file object and stack saves.
        'cfg_verify': f'''
            push {{r4-r10,lr}};sub sp,#256;mov r4,r0;mov r5,r1;mov r6,r2;
            add r7,sp,#127;bic r7,r7,#63;movs r8,#0;
            mov r0,sp;movs r1,#48;{n(MEMSET)}
            mvn r0,#0;str r0,[sp,#8];mov r0,sp;mov r1,r4;{n(SET_PATH)}
            mov r0,sp;movs r1,#0;movs r2,#0;{n(OPEN)}
            {c('r9', SUCCESS)}cmp r0,r9;bne unopened;
            more:mov r0,r7;movs r1,#128;{n(CACHE_CLEAN_INVALIDATE)}
            movs r0,#0;str r0,[sp,#48];mov r0,sp;mov r1,r7;movs r2,#128;add r3,sp,#48;{n(READ)}
            cmp r0,r9;bne close;ldr r4,[sp,#48];cmp r4,r6;bhi close;cmp r4,#128;bhi close;
            cbz r4,eof;mov r0,r7;movs r1,#128;{n(CACHE_CLEAN_INVALIDATE)}
            subs r6,r6,r4;mov r1,r7;
            compare:ldrb r2,[r1],#1;ldrb r3,[r5],#1;cmp r2,r3;bne close;subs r4,#1;bne compare;b more;
            eof:cmp r6,#0;it eq;moveq r8,#1;
            close:mov r0,sp;{n(CLOSE)}cmp r0,r9;it ne;movne r8,#0;b done;
            unopened:ldr r0,[sp,#8];cmp r0,#0;blt done;{n(FD_CLOSE)}
            done:mov r0,r8;add sp,#256;pop {{r4-r10,pc}};
        ''',
        # r0=buffer, r1=bytes, r2=lock. Keep the original through write,
        # close and verification. A failed rollback leaves BAK readable.
        # If the main directory reappeared after loading the root fallback,
        # refuse to publish a shadowed save. A successful probe clobbers the
        # staging buffer only on that error path, which invalidates the cache.
        'cfg_commit': f'''
            push {{r4-r10,lr}};sub sp,#56;mov r4,r0;mov r5,r1;mov r6,r2;
            {c('r10', SUCCESS)}ldr r7,[r6,#12];cbnz r7,stage;{c('r7', paths['primary'])}
            stage:mov r0,sp;movs r1,#48;{n(MEMSET)}
            mvn r0,#0;str r0,[sp,#8];mov r0,sp;add r1,r7,#16;{n(SET_PATH)}
            mov r0,sp;{c('r1', CREATE)}movs r2,#0;{n(OPEN)}
            cmp r0,r10;beq opened;
            ldr r0,[sp,#8];cmp r0,#0;blt retry;{n(FD_CLOSE)}
            retry:ldr r0,[r6,#12];cmp r0,#0;bne fail;
            {c('r0', paths['fallback'])}cmp r7,r0;beq fail;mov r7,r0;b stage;
            opened:mov r0,r4;mov r1,r5;{n(CACHE_CLEAN)}
            movs r0,#0;str r0,[sp,#48];ldr r0,[sp,#8];mov r1,r4;mov r2,r5;add r3,sp,#48;
            {n(FD_WRITE)}mov r8,r0;mov r0,sp;{n(CLOSE)}
            cmp r0,r10;bne discard;cmp r8,#0;bne discard;ldr r0,[sp,#48];cmp r0,r5;bne discard;
            add r0,r7,#16;mov r1,r4;mov r2,r5;{call('cfg_verify')}cmp r0,#1;bne discard;
            {c('r9', paths['primary'])}cmp r7,r9;beq replace;
            mov r0,r9;mov r1,r4;{call('cfg_load_file')}cmn r0,#1;bne discard;
            add r0,r9,#32;mov r1,r4;{call('cfg_load_file')}cmn r0,#1;bne discard;
            replace:
            ldr r8,[r6,#16];cmp r8,#1;bne publish;
            add r0,r7,#32;{n(DELETE)}
            mov r0,r7;add r1,r7,#32;{n(RENAME)}cmp r0,r10;bne discard;
            publish:add r0,r7,#16;mov r1,r7;{n(RENAME)}cmp r0,r10;beq saved;
            cmp r8,#1;bne discard;add r0,r7,#32;mov r1,r7;{n(RENAME)}
            discard:add r0,r7,#16;{n(DELETE)}
            fail:movs r0,#0;b done;
            saved:cmp r8,#0;beq pin;add r0,r7,#32;{n(DELETE)}
            pin:movs r0,#1;str r7,[r6,#12];str r0,[r6,#16];
            done:add sp,#56;pop {{r4-r10,pc}};
        ''',
        # r0 = tag, r1 = out4_ptr -> r0 = 1 if found & valid, else 0.
        # Non-blocking CAS lock on [state+lock_offset+0] prevents concurrent SD DMA into cfg_buf.
        # Once WL.CFG is loaded from SD, [state+lock_offset+4]=1 and [state+lock_offset+8]=record_count
        # cache it in RAM so boot ensure() does 1 SD read instead of ~18-36 sequential opens.
        'cfg_read': f'''
            push {{r4-r10,lr}}; mov r4,r0; mov r5,r1;
            {call('get')} cmp r0,#0; beq not_found_unlocked;
            {c('r1', buf_offset)} add r6,r0,r1;
            {c('r1', lock_offset)} add r9,r0,r1;
            mov r0,r9; movs r1,#0; movs r2,#1; {call('cas')} cmp r0,#1; bne not_found_unlocked;
            ldr r0,[r9,#4]; cmp r0,#1; bne load_sd;
            ldr r0,[r9,#8]; b scan;
            load_sd:
            mov r0,r6;mov r1,r9;{call('cfg_source')}
            cmp r0,#0; blt not_found;
            movs r1,#1; str r0,[r9,#8]; str r1,[r9,#4];
            scan: mov r7,r0; add r8,r6,#{HEADER_BYTES};
            loop: cmp r7,#0; beq not_found;
            ldr r0,[r8]; cmp r0,r4; bne next;
            ldr r1,[r8,#4]; eor r0,r0,r1;
            ldr r2,[r8,#8]; eor r0,r0,r2;
            ldr r3,[r8,#12]; eor r0,r0,r3;
            ldr r12,[r8,#16]; eor r0,r0,r12;
            mvn r0,r0; ldr r6,[r8,#20]; cmp r0,r6; bne not_found;
            str r1,[r5]; str r2,[r5,#4]; str r3,[r5,#8]; str r12,[r5,#12];
            movs r0,#0; dmb ish; str r0,[r9];
            movs r0,#1; pop {{r4-r10,pc}};
            next: add r8,r8,#{RECORD_BYTES}; subs r7,#1; bne loop;
            not_found: movs r0,#0; dmb ish; str r0,[r9];
            not_found_unlocked: movs r0,#0; pop {{r4-r10,pc}};
        ''',
        # r0 = tag, r1 = in4_ptr -> r0 = 1 on success, else 0.
        'cfg_write': f'''
            push {{r4-r10,lr}}; sub sp,#64; mov r4,r0; mov r5,r1;
            {call('get')} cmp r0,#0; beq fail_unlocked;
            {c('r1', buf_offset)} add r6,r0,r1;
            {c('r1', lock_offset)} add r10,r0,r1;
            mov r0,r10; movs r1,#0; movs r2,#1; {call('cas')} cmp r0,#1; bne fail_unlocked;
            ldr r0,[r10,#4]; cmp r0,#1; bne w_load_sd;
            ldr r0,[r10,#8]; b loaded;
            w_load_sd:
            mov r0,r6;mov r1,r10;{call('cfg_source')}
            cmp r0,#0; bge loaded;
            cmn r0,#1;bne load_failed;
            {c('r0', MAGIC)} str r0,[r6]; movs r0,#0; str r0,[r6,#4];
            loaded: mov r7,r0; {sync} add r8,r6,#{HEADER_BYTES}; mov r9,r7;
            find: cmp r9,#0; beq append;
            ldr r0,[r8]; cmp r0,r4; beq write_rec;
            add r8,r8,#{RECORD_BYTES}; subs r9,r9,#1; bne find;
            append: cmp r7,#{MAX_RECORDS}; bhs fail_inval;
            adds r7,#1; str r7,[r6,#4];
            write_rec: str r4,[r8];
            ldr r0,[r5]; str r0,[r8,#4]; eor r9,r4,r0;
            ldr r1,[r5,#4]; str r1,[r8,#8]; eor r9,r9,r1;
            ldr r2,[r5,#8]; str r2,[r8,#12]; eor r9,r9,r2;
            ldr r3,[r5,#12]; str r3,[r8,#16]; eor r9,r9,r3;
            mvn r9,r9; str r9,[r8,#20];
            add r9,r7,r7,lsl #1; lsls r9,r9,#3; adds r9,#{HEADER_BYTES};
            mov r0,r6;mov r1,r9;mov r2,r10;{call('cfg_commit')}cmp r0,#1;bne fail_inval;
            movs r1,#1; str r7,[r10,#8]; str r1,[r10,#4];
            movs r0,#1; b unlock;
            load_failed:movs r0,#0;b release;
            fail_inval: movs r1,#0; str r1,[r10,#4];
            fail: movs r0,#0;
            unlock: {finish} release: movs r1,#0; dmb ish; str r1,[r10];
            out: add sp,#64; pop {{r4-r10,pc}};
            fail_unlocked: movs r0,#0; b out;
        ''',
    }
