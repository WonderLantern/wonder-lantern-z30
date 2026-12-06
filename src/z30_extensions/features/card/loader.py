"""Resident loader for Z30/WL.PATCH (see card.py for the file and its checks).

Runs from the stock IMU task: the accelerometer call at 0x1021C360 jumps to a
stub that makes the stock call, gives the loader one tick, then takes the stock
branch with the stock result (same contract as imu_hook). The loader waits
START ticks (0.5 s) after the task starts, tries to open the file every EVERY
ticks and gives up at LIMIT ticks, so a camera without the file stays stock.
A read failure before RETRY_UNTIL is retried like a missing file (the card may
still be settling); from there on it is reported, as before.

One attempt that finds the file (format 2, see card.py):
  read the header, check magic / format / resident id / sizes;
  allocate body + 64 KiB from the stock pool and read the body so that the
  first section's payload, the tail, starts on a 64 KiB boundary; require
  end of file, close;
  check CRC32, walk the sections (refuse an unknown REQUIRED one, skip other
  unknown ones), check relocation bounds, load-time function offsets and
  every edit's target range and expected bytes (code edits through the DRAM
  alias, edits in main RAM directly);
  relocate the tail, clean / invalidate it on both cores;
  only then relocate and write every edit, syncing each code range, and
  call every load-time function as f(INFO, tail_base, tail_size).
Any failure before the writes frees the block and changes nothing.

CELL (+0x0C of the unused page-0 menu record) holds the state:
  bits 0-11 tick count while trying; bit 15 done;
  bits 8-11 result code once done; bits 16-31 the tail base on success.
Z30/WL.LOG gets one line whenever the file was found, with the tick it was
found on (K=).
"""
import struct

from ...assembly import assemble, constant, invoke, jump
from ..modules.imu_hook import ACCEL_READ, FAILURE, SITE as IMU_SITE, STOCK as IMU_STOCK, SUCCESS as IMU_SUCCESS
from ..menu.layout import SUCCESS

CELL = 0xC1832D30
UI_SERVICE_PHASE = 0xC181F6FC       # u8: 0 during early cold boot, non-zero once UI service is up
PATH = b'A:\\Z30\\WL.PATCH\0'
PATH_SFN = b'A:\\Z30\\WL~1.PAT\0'   # FAT32 8.3 short alias generated for WL.PATCH
PATH_PAT = b'A:\\Z30\\WL.PAT\0'     # Pure 8.3 fallback filename on FAT32
LOG_PATH = b'A:\\Z30\\WL.LOG\0'
MAGIC = 0x50434C57          # 'WLCP'
FORMAT = 2
VERSION = '2.3'             # resident loader version (major = FORMAT, minor = loader revision)
VERSION_CODE = 0x0203       # logged as V=0203 in Z30/WL.LOG
SECTIONS = (1, 2, 3, 4)     # TAIL, RELOCS, EDITS, INIT
INIT_ABI = 1
INFO_FIELDS = ('abi', 'size', 'sync', 'cell', 'pool_alloc', 'pool_free')  # words of the INFO table
MAX_BODY = 0x00800000       # 8 MiB
START, EVERY, LIMIT = 10, 10, 600   # ticks of ~50 ms: first try after ~0.5 s, give up after ~30 s
RETRY_UNTIL = 60                    # read failures before this tick retry instead of giving up
DONE = 0x8000
CODE_LO, CODE_HI = 0x10020000, 0x10700000
ALIAS = 0xCC400000 - 0x10000000
RAM_LO, RAM_HI = 0xC1800000, 0xC7A00000     # main cacheable RAM: scatter data, bss, heap
MEMSET, MEMCPY = 0x10199C40, 0x10199BDC
SET_PATH, OPEN, READ, CLOSE = 0x1033829E, 0x103382A2, 0x10338414, 0x1033832E
FD_CLOSE, FD_WRITE = 0x102C89EE, 0x102C8A6A
POOL_ALLOC, POOL_FREE = 0x10211F4C, 0x10211F5E
SMP_REGISTRY, CPU_COUNT = 0xC2ABC8B8, 0xC18EB038
IPI_SLOT, IPI_HANDLER = 0xC2A1C7F0, 0x100527A8
IPI_LOCK, IPI_UNLOCK = 0x10051978, 0x100519A0       # ARM-mode stock SMP IPI spinlock + IRQ save/restore
IPI_CALL, IPI_WAIT_DONE = 0x100519B0, 0x10051A54    # ARM-mode stock cross-core IPI call / completion wait
CREATE = 0x301

RESULTS = {1: 'loaded', 2: 'no file', 3: 'read failed', 4: 'bad file', 5: 'other resident firmware',
           6: 'no memory', 7: 'CRC mismatch', 8: 'bad structure', 9: 'memory differs from the patch',
           10: 'close failed', 11: 'cache sync failed (nothing written)',
           12: 'cache sync failed after writing (reboot)', 13: 'needs a newer resident loader',
           14: 'a load-time function reported failure'}
SIZES = dict(stub=72, load=1024, read_all=96, crc32=64, check_relocs=64, target=96,
             validate=192, apply_relocs=192, peer_park=64, apply_edits=512, write_log=352, sync=160,
             sections=256, check_init=64, call_init=96)


def _n(address):
    return invoke(address)


def _crc_table():
    """The 256 words of the reflected CRC-32 table (poly 0xEDB88320), as the tail stores them."""
    table = []
    for index in range(256):
        value = index
        for _ in range(8):
            value = (value >> 1) ^ 0xEDB88320 if value & 1 else value >> 1
        table.append(value)
    return struct.pack('<256I', *table)


def sources(f, resident_id, strings, info, table):
    c, call = constant, lambda name: invoke(f[name])
    code = {}
    code['stub'] = f'''
        push {{r4,r5}}; ldr.w r12,={ACCEL_READ | 1}; blx r12; mov r4,r0;
        cmp r4,#1; bne stock;
        movw r3,#{CELL & 0xFFFF}; movt r3,#{CELL >> 16}; ldr r3,[r3]; tst r3,#{DONE}; bne stock;
        ldr.w r12,={f['load'] | 1}; blx r12;
        stock: mov r0,r4; pop {{r4,r5}}; cmp r0,#1; bne failed;
        ldr.w pc,={IMU_SUCCESS | 1};
        failed: ldr.w pc,={FAILURE | 1};
    '''
    # r0 obj, r1 buffer, r2 length -> 1 when exactly length bytes arrived.
    code['read_all'] = f'''
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r0; mov r5,r1; mov r6,r2;
        more: cmp r6,#0; beq good; movs r0,#0; str r0,[sp];
        mov r0,r4; mov r1,r5; mov r2,r6; mov r3,sp; {_n(READ)}
        {c('r1', SUCCESS)} cmp r0,r1; bne bad; ldr r0,[sp]; cmp r0,#0; beq bad;
        cmp r0,r6; bhi bad; add r5,r5,r0; sub r6,r6,r0; b more;
        good: movs r0,#1; b done;
        bad: movs r0,#0; done: add sp,#8; pop {{r4-r8,pc}};
    '''
    # r0 data, r1 length -> CRC-32 (reflected, poly 0xEDB88320), one table lookup per byte:
    # about a quarter of the instructions of the bitwise loop, which was the whole load tick.
    code['crc32'] = f'''
        push {{r4-r6,lr}}; mvn r2,#0; {c('r4', table)}
        byte: cmp r1,#0; beq done; ldrb r3,[r0],#1; eors r3,r3,r2; uxtb r3,r3;
        lsrs r2,r2,#8; ldr r3,[r4,r3,lsl #2]; eors r2,r2,r3; subs r1,#1; b byte;
        done: mvn r0,r2; pop {{r4-r6,pc}};
    '''
    # r0 relocs, r1 count, r2 limit -> 1 when every offset+4 <= limit, even, kind 0/1.
    code['check_relocs'] = '''
        push {r4,lr};
        loop: cmp r1,#0; beq good; ldr r3,[r0],#4; lsrs r4,r3,#28; cmp r4,#1; bhi bad;
        bic r3,r3,#0xF0000000; tst r3,#1; bne bad; adds r3,#4; cmp r3,r2; bhi bad;
        subs r1,#1; b loop;
        good: movs r0,#1; pop {r4,pc};
        bad: movs r0,#0; pop {r4,pc};
    '''
    # r0 address, r1 size -> writable alias / RAM address, or 0.
    code['target'] = f'''
        adds r2,r0,r1; bcs bad;
        {c('r3', CODE_LO)} cmp r0,r3; blo ram; {c('r3', CODE_HI)} cmp r2,r3; bhi ram;
        {c('r3', ALIAS)} add r0,r0,r3; bx lr;
        ram: {c('r3', RAM_LO)} cmp r0,r3; blo bad; {c('r3', RAM_HI)} cmp r2,r3; bhi bad; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 body, r1 body end, r2 out[8]: tail size, relocs, reloc count, edits, edit count,
    # edits end, init, init count -> 0, 8 (structure) or 13 (unknown required section).
    code['sections'] = '''
        push {r4-r10,lr}; mov r4,r0; mov r5,r1; mov r6,r2;
        movs r0,#0; movs r1,#8; mov r2,r6;
        clear: str r0,[r2],#4; subs r1,#1; bne clear;
        add r0,r4,#8; cmp r0,r5; bhi bad; ldrh r0,[r4]; cmp r0,#1; bne bad;
        ldr r1,[r4,#4]; tst r1,#3; bne bad; add r0,r4,#8; adds r0,r0,r1; bcs bad; cmp r0,r5; bhi bad;
        str r1,[r6]; mov r4,r0;
        loop: cmp r4,r5; beq good; add r0,r4,#8; cmp r0,r5; bhi bad;
        ldrh r7,[r4]; ldrh r8,[r4,#2]; ldr r9,[r4,#4]; tst r9,#3; bne bad;
        add r0,r4,#8; adds r10,r0,r9; bcs bad; cmp r10,r5; bhi bad;
        cmp r7,#2; bne not_relocs; str r0,[r6,#4]; lsrs r2,r9,#2; str r2,[r6,#8]; b next;
        not_relocs: cmp r7,#3; bne not_edits; cmp r9,#4; blo bad;
        ldr r2,[r0]; str r2,[r6,#16]; adds r2,r0,#4; str r2,[r6,#12]; str r10,[r6,#20]; b next;
        not_edits: cmp r7,#4; bne unknown; str r0,[r6,#24]; lsrs r2,r9,#2; str r2,[r6,#28]; b next;
        unknown: cmp r7,#1; beq bad; tst r8,#1; bne newer;
        next: mov r4,r10; b loop;
        good: movs r0,#0; pop {r4-r10,pc};
        bad: movs r0,#8; pop {r4-r10,pc};
        newer: movs r0,#13; pop {r4-r10,pc};
    '''
    # r0 offsets, r1 count, r2 tail size -> 1 when every offset is even and inside the tail.
    code['check_init'] = '''
        loop: cmp r1,#0; beq good; ldr r3,[r0],#4; tst r3,#1; bne bad; cmp r3,r2; bhs bad;
        subs r1,#1; b loop;
        good: movs r0,#1; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 offsets, r1 count, r2 tail base, r3 tail size -> 0, or 14 when a function did not return 1.
    code['call_init'] = f'''
        push {{r4-r10,lr}}; mov r4,r0; mov r5,r1; mov r6,r2; mov r7,r3; movs r8,#0;
        loop: cmp r5,#0; beq done; ldr r3,[r4],#4; add r3,r3,r6; orr r3,r3,#1;
        {c('r0', info)} mov r1,r6; mov r2,r7; blx r3; cmp r0,#1; beq next; mov r8,#14;
        next: subs r5,#1; b loop;
        done: mov r0,r8; pop {{r4-r10,pc}};
    '''
    code['validate'] = f'''
        push {{r4-r10,lr}}; mov r4,r0; mov r5,r1; mov r6,r2;
        loop: cmp r5,#0; beq good;
        add r0,r4,#8; cmp r0,r6; bhi bad; ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        cmp r8,#0; beq bad;
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        add r0,r10,r9,lsl #2; cmp r0,r6; bhi bad; cmp r0,r4; bls bad;
        mov r0,r10; mov r1,r9; mov r2,r8; {call('check_relocs')} cmp r0,#1; bne bad;
        mov r0,r7; mov r1,r8; {call('target')} cmp r0,#0; beq bad;
        add r1,r4,#8; mov r2,r8;
        compare: ldrb r3,[r0],#1; ldrb r12,[r1],#1; cmp r3,r12; bne differs; subs r2,#1; bne compare;
        add r4,r10,r9,lsl #2; subs r5,#1; b loop;
        good: movs r0,#0; pop {{r4-r10,pc}};
        bad: movs r0,#8; pop {{r4-r10,pc}};
        differs: movs r0,#9; pop {{r4-r10,pc}};
    '''
    # r0 data, r1 relocs, r2 count, r3 delta (multiple of 64 KiB). ABS32 and Thumb MOVT.
    code['apply_relocs'] = '''
        push {r4-r9,lr}; mov r4,r0; mov r5,r1; mov r6,r2; mov r7,r3;
        loop: cmp r6,#0; beq done; ldr r0,[r5],#4; lsrs r1,r0,#28; bic r0,r0,#0xF0000000; add r8,r4,r0;
        cmp r1,#0; bne movt;
        ldrh r0,[r8]; ldrh r1,[r8,#2]; orr r0,r0,r1,lsl #16; add r0,r0,r7;
        strh r0,[r8]; lsrs r0,r0,#16; strh r0,[r8,#2]; b next;
        movt: ldrh r0,[r8]; ldrh r1,[r8,#2];
        uxtb r2,r1; ubfx r3,r1,#12,#3; bfi r2,r3,#8,#3; ubfx r3,r0,#10,#1; bfi r2,r3,#11,#1;
        ubfx r3,r0,#0,#4; bfi r2,r3,#12,#4;
        add r2,r2,r7,lsr #16; uxth r2,r2;
        ubfx r3,r2,#12,#4; bfi r0,r3,#0,#4; ubfx r3,r2,#11,#1; bfi r0,r3,#10,#1;
        ubfx r3,r2,#8,#3; bfi r1,r3,#12,#3; bfi r1,r2,#0,#8;
        strh r0,[r8]; strh r1,[r8,#2];
        next: subs r6,#1; b loop;
        done: dsb sy; pop {r4-r9,pc};
    '''
    # r0 address, r1 length -> 1 when synced. Cleans D-cache to PoC (DCCMVAC) and broadcasts
    # I-cache + branch predictor invalidation to both Cortex-A7 cores (ICIALLUIS / BPIALLIS)
    # without needing a cross-core IPI or SVC #6.
    code['sync'] = f'''
        cmp r0,#0; beq bad; cmp r1,#0; beq bad;
        {c('r2', MAX_BODY)} cmp r1,r2; bhi bad;
        adds r2,r0,r1; bcs bad;
        bic r0,r0,#31;
        clean: mcr p15,#0,r0,c7,c10,#1; adds r0,#32; cmp r0,r2; blo clean;
        dsb sy; movs r0,#0;
        mcr p15,#0,r0,c7,c1,#0;
        mcr p15,#0,r0,c7,c1,#6;
        dsb sy; isb sy; movs r0,#1; bx lr;
        bad: movs r0,#0; bx lr;
    '''
    # r0 -> {entered, release}. Runs on the peer core via stock IPI (SVC mode, IRQs disabled).
    # Parks the peer in resident NOR/tail code while the loader writes every edit, then
    # invalidates the peer core's I-cache and branch predictor before returning.
    code['peer_park'] = '''
        movs r1,#1; str r1,[r0]; dsb sy;
        wait: ldr r1,[r0,#4]; cmp r1,#0; beq wait;
        dmb sy; movs r1,#0;
        mcr p15,#0,r1,c7,c5,#0;
        mcr p15,#0,r1,c7,c5,#6;
        dsb sy; isb sy; bx lr;
    '''
    # r0 first record, r1 count, r2 delta -> 0, or 11 when SMP preflight fails (nothing written).
    # Pass 1 relocates every edit payload in the RAM buffer with IRQs enabled.
    # Pass 2 parks the peer core via the stock SMP IPI (IRQs off on both cores), writes all
    # code and RAM edits atomically, cleans D-cache (DCCMVAC) for every code range, invalidates
    # I-cache + branch predictor on both cores, then releases the peer core.
    code['apply_edits'] = f'''
        push {{r4-r11,lr}}; sub sp,#20;
        str r0,[sp,#8]; str r1,[sp,#12];
        mov r4,r0; mov r5,r1; mov r6,r2;
        reloc_loop: cmp r5,#0; beq preflight;
        ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        add r0,r4,#8; add r0,r0,r8; mov r1,r10; mov r2,r9; mov r3,r6; {call('apply_relocs')}
        add r4,r10,r9,lsl #2; subs r5,#1; b reloc_loop;
        preflight: ldr r5,[sp,#12]; cmp r5,#0; beq ok;
        {c('r0', SMP_REGISTRY)} ldr r1,[r0]; cmp r1,#1; bne preflight_fail;
        ldr r1,[r0,#4]; cmp r1,#1; bne preflight_fail;
        ldr r1,[r0,#20]; cmp r1,#3; bne preflight_fail;
        {c('r0', CPU_COUNT)} ldr r1,[r0]; cmp r1,#2; bne preflight_fail;
        {c('r0', IPI_SLOT)} ldr r1,[r0]; {c('r2', IPI_HANDLER)} cmp r1,r2; bne preflight_fail;
        movs r0,#0; str r0,[sp]; str r0,[sp,#4]; dsb sy;
        {invoke(IPI_LOCK, thumb=False)}
        {c('r0', f['peer_park'] | 1)} mov r1,sp; movs r2,#0; movs r3,#0;
        {invoke(IPI_CALL, thumb=False)}
        wait_peer: ldr r0,[sp]; cmp r0,#0; beq wait_peer;
        dmb sy;
        ldr r4,[sp,#8]; ldr r5,[sp,#12];
        write_loop: cmp r5,#0; beq finish_sync;
        ldr r7,[r4]; ldrh r8,[r4,#4]; ldrh r9,[r4,#6];
        lsl r0,r8,#1; adds r0,#3; bic r0,r0,#3; adds r0,#8; add r10,r4,r0;
        mov r0,r7; mov r1,r8; {call('target')} mov r11,r0;
        add r1,r4,#8; add r1,r1,r8; mov r2,r8;
        orr r3,r0,r1; orr r3,r3,r2; tst r3,#1; bne bytes;
        halves: ldrh r3,[r1],#2; strh r3,[r0],#2; subs r2,#2; bne halves; b copied;
        bytes: ldrb r3,[r1],#1; strb r3,[r0],#1; subs r2,#1; bne bytes;
        copied:
        {c('r3', CODE_HI)} cmp r7,r3; bhs next_edit;
        bic r0,r11,#31; add r1,r11,r8;
        clean: mcr p15,#0,r0,c7,c10,#1; adds r0,#32; cmp r0,r1; blo clean;
        next_edit: add r4,r10,r9,lsl #2; subs r5,#1; b write_loop;
        finish_sync: dsb sy;
        movs r0,#0;
        mcr p15,#0,r0,c7,c5,#0;
        mcr p15,#0,r0,c7,c5,#6;
        dsb sy; isb sy;
        movs r0,#1; str r0,[sp,#4]; dsb sy;
        {invoke(IPI_WAIT_DONE, thumb=False)}
        {invoke(IPI_UNLOCK, thumb=False)}
        ok: movs r0,#0; add sp,#20; pop {{r4-r11,pc}};
        preflight_fail: movs r0,#11; add sp,#20; pop {{r4-r11,pc}};
    '''
    # r0 result, r1 base, r2 tail size, r3 edit count: one line in Z30/WL.LOG.
    code['write_log'] = f'''
        push {{r4-r8,lr}}; sub sp,#144; mov r4,r0; mov r5,r1; mov r6,r2; mov r7,r3;
        add r8,sp,#56; {c('r0', strings['log_text'])}
        copy: ldrb r1,[r0],#1; cbz r1,copied; strb r1,[r8],#1; b copy;
        copied: mov r0,r4; movs r2,#4; bl hex; movs r0,#66; bl label;
        mov r0,r5; movs r2,#28; bl hex; movs r0,#84; bl label;
        mov r0,r6; movs r2,#28; bl hex; movs r0,#69; bl label;
        mov r0,r7; movs r2,#28; bl hex; movs r0,#75; bl label;
        {c('r0', CELL)} ldr r0,[r0]; ubfx r0,r0,#0,#12; movs r2,#12; bl hex; movs r0,#86; bl label;
        movw r0,#{VERSION_CODE}; movs r2,#12; bl hex; movs r0,#82; bl label;
        {c('r0', resident_id)} movs r2,#28; bl hex;
        movs r1,#13; strb r1,[r8],#1; movs r1,#10; strb r1,[r8],#1;
        mov r0,sp; movs r1,#48; {_n(MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', strings['log'])} {_n(SET_PATH)}
        mov r0,sp; {c('r1', CREATE)} movs r2,#0; {_n(OPEN)} {c('r1', SUCCESS)} cmp r0,r1; bne closefd;
        movs r0,#0; str r0,[sp,#48]; ldr r0,[sp,#8]; add r1,sp,#56; sub r2,r8,r1; add r3,sp,#48; {_n(FD_WRITE)}
        mov r0,sp; {_n(CLOSE)} b done;
        closefd: ldr r0,[sp,#8]; cmp r0,#0; blt done; {_n(FD_CLOSE)}
        done: add sp,#144; pop {{r4-r8,pc}};
        label: movs r1,#32; strb r1,[r8],#1; strb r0,[r8],#1; movs r1,#61; strb r1,[r8],#1; bx lr;
        hex: lsr.w r1,r0,r2; and r1,r1,#15; cmp r1,#10; blo digit; adds r1,#7; digit: adds r1,#48;
        strb r1,[r8],#1; subs r2,#4; bpl hex; bx lr;
    '''
    # Frame: file object 0..47, header 48..71 (magic, format, id, link base, body size, crc),
    # count 72, allocation 76, tail base 80, scratch 84, sections table 88..119.
    code['load'] = f'''
        push {{r4-r11,lr}}; sub sp,#140;
        {c('r11', CELL)} ldr r0,[r11]; tst r0,#{DONE}; bne out;
        adds r0,#1; str r0,[r11]; ubfx r1,r0,#0,#12;
        cmp r1,#{START}; blo out; cmp r1,#{LIMIT}; bhs give_up;
        cmp r1,#{RETRY_UNTIL}; bhs cadence;
        {c('r2', UI_SERVICE_PHASE)} ldrb r2,[r2]; cmp r2,#0; beq out;
        cadence: sub r1,r1,#{START}; movs r2,#{EVERY}; udiv r3,r1,r2; mls r3,r3,r2,r1; cmp r3,#0; bne out;
        movs r0,#0; str r0,[sp,#76]; str r0,[sp,#108];
        movs r4,#0; {c('r5', strings['paths'])}
        try_open:
        mov r0,sp; movs r1,#48; {_n(MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; ldr r1,[r5,r4,lsl #2]; {_n(SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {_n(OPEN)} {c('r1', SUCCESS)} cmp r0,r1; beq opened;
        ldr r0,[sp,#8]; cmp r0,#0; blt next_path; {_n(FD_CLOSE)}
        next_path: adds r4,#1; cmp r4,#3; blo try_open; b out;
        opened:
        mov r10,#3; mov r0,sp; add r1,sp,#48; movs r2,#24; {call('read_all')} cmp r0,#1; bne close_fail;
        mov r10,#4; ldr r0,[sp,#48]; {c('r1', MAGIC)} cmp r0,r1; bne close_fail;
        ldr r0,[sp,#52]; cmp r0,#{FORMAT}; bne close_fail;
        mov r10,#5; ldr r0,[sp,#56]; {c('r1', resident_id)} cmp r0,r1; bne close_fail;
        mov r10,#4; ldr r5,[sp,#64]; cmp r5,#8; blo close_fail; {c('r1', MAX_BODY)} cmp r5,r1; bhi close_fail;
        tst r5,#3; bne close_fail; ldr r0,[sp,#60]; lsls r1,r0,#16; bne close_fail;
        mov r10,#6; {c('r0', 0x10008)} add r0,r0,r5; movs r1,#0; {_n(POOL_ALLOC)} cmp r0,#0; beq close_fail;
        str r0,[sp,#76]; movw r1,#7; movt r1,#1; add r4,r0,r1; bfc r4,#0,#16; str r4,[sp,#80];
        mov r10,#3; mov r0,sp; sub r1,r4,#8; mov r2,r5; {call('read_all')} cmp r0,#1; bne close_fail;
        movs r0,#0; str r0,[sp,#72]; mov r0,sp; add r1,sp,#84; movs r2,#1; add r3,sp,#72; {_n(READ)}
        {c('r1', SUCCESS)} cmp r0,r1; bne close_fail; mov r10,#4; ldr r0,[sp,#72]; cmp r0,#0; bne close_fail;
        mov r10,#10; mov r0,sp; {_n(CLOSE)} {c('r1', SUCCESS)} cmp r0,r1; bne fail;
        mov r10,#7; sub r0,r4,#8; mov r1,r5; {call('crc32')} ldr r1,[sp,#68]; cmp r0,r1; bne fail;
        sub r0,r4,#8; add r1,r0,r5; add r2,sp,#88; {call('sections')} mov r10,r0; cmp r0,#0; bne fail;
        mov r10,#8; ldr r6,[sp,#88]; ldr r7,[sp,#92]; ldr r8,[sp,#96];
        mov r0,r7; mov r1,r8; mov r2,r6; {call('check_relocs')} cmp r0,#1; bne fail;
        ldr r0,[sp,#112]; ldr r1,[sp,#116]; mov r2,r6; {call('check_init')} cmp r0,#1; bne fail;
        ldr r9,[sp,#100]; mov r0,r9; ldr r1,[sp,#104]; ldr r2,[sp,#108]; {call('validate')}
        mov r10,r0; cmp r0,#0; bne fail;
        ldr r3,[sp,#60]; sub r3,r4,r3; mov r0,r4; mov r1,r7; mov r2,r8; {call('apply_relocs')}
        mov r10,#11; mov r0,r4; mov r1,r6; {call('sync')} cmp r0,#1; bne fail;
        ldr r2,[sp,#60]; sub r2,r4,r2; mov r0,r9; ldr r1,[sp,#104]; {call('apply_edits')} mov r10,r0;
        cmp r10,#11; beq fail;
        ldr r0,[sp,#112]; ldr r1,[sp,#116]; mov r2,r4; mov r3,r6; {call('call_init')}
        cmp r10,#0; bne status; mov r10,r0; cmp r10,#0; bne status; mov r10,#1;
        status: mov r0,r10; mov r1,r4; mov r2,r6; ldr r3,[sp,#104]; {call('write_log')}
        orr r0,r4,#{DONE}; orr r0,r0,r10,lsl #8; str r0,[r11]; b out;
        close_fail: mov r0,sp; {_n(CLOSE)}
        fail: ldr r0,[sp,#76]; cmp r0,#0; beq failed; {_n(POOL_FREE)}
        failed: cmp r10,#3; bne stop;
        ldr r0,[r11]; ubfx r0,r0,#0,#12; cmp r0,#{RETRY_UNTIL}; bhs stop; b out;
        stop: mov r0,r10; movs r1,#0; movs r2,#0; movs r3,#0; {call('write_log')}
        mov r0,#{DONE}; orr r0,r0,r10,lsl #8; str r0,[r11]; b out;
        give_up: mov r0,#{DONE | (2 << 8)}; str r0,[r11];
        out: add sp,#140; pop {{r4-r11,pc}};
    '''
    return code


def add(plan, resident_id):
    """Install the loader into a resident plan (stock source, normal tail)."""
    if plan.image.read(IMU_SITE, len(IMU_STOCK)) != IMU_STOCK:
        raise ValueError('Unexpected stock bytes at the IMU hook site')
    if plan.image.words(CELL, 1) != (0,):
        raise ValueError('Card loader cell is not zero in stock data')
    strings = dict(path=plan.alloc(PATH), path_sfn=plan.alloc(PATH_SFN), path_pat=plan.alloc(PATH_PAT),
                   log=plan.alloc(LOG_PATH), log_text=plan.alloc(b'WL.PATCH S=\0'))
    strings['paths'] = plan.alloc(struct.pack('<3I', strings['path'], strings['path_sfn'], strings['path_pat']))
    table = plan.alloc(_crc_table())
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    info = plan.alloc(struct.pack(f'<{len(INFO_FIELDS)}I', INIT_ABI, 4 * len(INFO_FIELDS), f['sync'] | 1,
                                  CELL, POOL_ALLOC | 1, POOL_FREE | 1))
    for name, source in sources(f, resident_id, strings, info, table).items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.edit(IMU_SITE, jump(IMU_SITE, f['stub'], 8), 'card-loader IMU trigger', expected=IMU_STOCK)
    plan.features['card_loader'] = dict(site=hex(IMU_SITE), cell=hex(CELL), path=PATH[:-1].decode(),
                                        fallback_paths=[PATH_SFN[:-1].decode(), PATH_PAT[:-1].decode()],
                                        log=LOG_PATH[:-1].decode(), resident_id=hex(resident_id),
                                        format=FORMAT, version=VERSION, info=hex(info),
                                        info_fields=list(INFO_FIELDS),
                                        functions={k: hex(v) for k, v in f.items()})
    return f
