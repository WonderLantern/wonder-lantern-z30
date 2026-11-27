# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Bidirectional EG <-> ExMCU SPI0 packet sniffer (docs/exmcu-protocol.md).

Hooks the two master chokepoints (both in writable EG DRAM < 0x10700000):
  - TX: 0x100594A8(channel_id, encoded_desc)  [all 17 channels, encoded payload]
  - RX: 0x100593F6(channel_id, queue_idx, total_len)  [all 17 channels, reassembled]

Records each frame into a 64 KiB RAM ring buffer (16-byte header + 1020 x 64-byte
records) and ALWAYS bundles `ptp_xfer` (0x9FF2..0x9FF6 + 0x9FF7 ReadTrace) so the
buffer can be read live over USB/Wi-Fi and future patches pushed without removing
the SD card.

Ring buffer format (little-endian):
  0x0000  Header (16 bytes): magic ('WLMX'), capacity (1020), write_seq, reserved
  0x0010  1020 x 64-byte records:
            +0x00 seq (u32, 1-based; 0 = empty)
            +0x04 ms_clock (u32 from 0xC18EB098)
            +0x08 meta (u32: bit16 = dir [1=TX, 0=RX], bits[15:8] = queue, bits[7:0] = channel)
            +0x0C total_len (u32)
            +0x10 payload[48] (first min(total_len, 48) bytes)
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ... import card
from . import ptp_xfer

MAGIC = 0x584D4C57  # 'WLMX'
HEADER_BYTES = 16
REC_BYTES = 64
PAYLOAD_CAP = 48
CAPACITY = 1020
RING_BYTES = HEADER_BYTES + CAPACITY * REC_BYTES  # 65296 bytes (~64 KiB)

MS_CLOCK = 0xC18EB098
GET_RX_BUF = 0x10066C18

TX_SITE = 0x100594A8
TX_STOCK = bytes.fromhex('2de9f0474b68f022')  # push.w {r4-r10,lr}; ldr r3,[r1,#4]; movs r2,#0xf0
TX_RESUME = 0x100594B0

RX_SITE = 0x100593F6
RX_STOCK = bytes.fromhex('2de9f843002490460746')  # push.w {r3-r9,lr}; movs r4,#0; mov r8,r2; mov r7,r0
RX_RESUME = 0x10059400

SIZES = dict(record=192, tx_hook=96, rx_hook=96)

CHANNEL_NAMES = {
    0x01: 'McuMg(HB/Sys)',
    0x02: 'TouchPanel',
    0x03: 'CH03',
    0x04: 'Battery/Pwr',
    0x05: 'GPS/ExtAcc',
    0x06: 'CH06',
    0x07: 'CH07',
    0x08: 'CH08',
    0x09: 'CH09',
    0x0A: 'BodyVR_A',
    0x0B: 'CH0B',
    0x0D: 'ExMcuEvt_D',
    0x0E: 'ExMcuEvt_E',
    0x0F: 'BodyVR_F',
    0x10: 'CH10',
    0x11: 'Wireless/RTC',
}


def add(plan):
    """Install ExMCU TX/RX sniffer + ptp_xfer (0x9FF2..0x9FF7) into a card-build Plan."""
    init_hdr = struct.pack('<4I', MAGIC, CAPACITY, 0, 0)
    ring = plan.alloc(init_hdr + bytes(CAPACITY * REC_BYTES))
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    call = lambda name: n(f[name])

    codes = {}
    # record(r0 = meta [dir<<16 | q<<8 | ch], r1 = total_len, r2 = payload_ptr)
    codes['record'] = f'''
        push {{r4-r9,lr}};
        mov r4,r0; mov r5,r1; mov r6,r2;
        {c('r7', ring)}

        // Atomically claim next sequence number (1-based)
        mrs r9,cpsr; cpsid i;
        ldr r8,[r7,#8];
        adds r8,#1;
        str r8,[r7,#8];
        msr cpsr_c,r9;

        // slot = (seq - 1) % CAPACITY
        subs r0,r8,#1;
        movw r1,#{CAPACITY};
        udiv r2,r0,r1;
        mls r0,r2,r1,r0;
        add r7,r7,#{HEADER_BYTES};
        add r7,r7,r0,lsl #6;            // * 64

        // Write 16-byte record header
        str r8,[r7,#0];
        {c('r0', MS_CLOCK)} ldr r0,[r0]; str r0,[r7,#4];
        str r4,[r7,#8];
        str r5,[r7,#12];

        // Copy min(total_len, 48) bytes if ptr != 0
        cmp r6,#0; beq done;
        mov r2,r5; cmp r2,#{PAYLOAD_CAP}; it hi; movhi r2,#{PAYLOAD_CAP};
        cmp r2,#0; beq done;
        add r0,r7,#16;
    cp:
        ldrb r3,[r6],#1; strb r3,[r0],#1; subs r2,#1; bne cp;
    done:
        pop {{r4-r9,pc}};
    '''

    # TX hook at 0x100594A8(ch, desc): desc[0]=ptr, desc[4]=len, desc[8]=q
    codes['tx_hook'] = f'''
        push {{r0-r3,r4,lr}};
        ldrb r3,[r1,#8];
        orr r0,r0,r3,lsl #8;
        orr r0,r0,#0x10000;             // dir = 1 (TX)
        ldr r2,[r1,#0];                 // ptr
        ldr r1,[r1,#4];                 // len
        {call('record')}
        pop {{r0-r3,r4,lr}};
        push.w {{r4-r10,lr}};
        ldr r3,[r1,#4];
        movs r2,#0xf0;
        {c('r12', TX_RESUME | 1)} bx r12;
    '''

    # RX hook at 0x100593F6(ch, q, total_len)
    codes['rx_hook'] = f'''
        push {{r0-r3,r4,lr}};
        mov r4,r0;                      // ch
        mov r0,r1;                      // q
        {n(GET_RX_BUF)}                 // r0 = rx buffer ptr
        mov r3,r0;                      // ptr
        ldr r1,[sp,#4];                 // q
        ldr r2,[sp,#8];                 // total_len
        orr r0,r4,r1,lsl #8;            // dir = 0 (RX)
        mov r1,r2;                      // total_len
        mov r2,r3;                      // ptr
        {call('record')}
        pop {{r0-r3,r4,lr}};
        push.w {{r3-r9,lr}};
        movs r4,#0;
        mov r8,r2;
        mov r7,r0;
        {c('r12', RX_RESUME | 1)} bx r12;
    '''

    for name, src in codes.items():
        clean = '\n'.join(line.split('//', 1)[0].strip() for line in src.splitlines() if line.split('//', 1)[0].strip())
        plan.put(f[name], assemble(clean, f[name], SIZES[name]))

    if plan.image.read(TX_SITE, len(TX_STOCK)) != TX_STOCK:
        raise ValueError('Unexpected stock bytes at ExMCU TX site 0x100594A8')
    if plan.image.read(RX_SITE, len(RX_STOCK)) != RX_STOCK:
        raise ValueError('Unexpected stock bytes at ExMCU RX site 0x100593F6')

    plan.edit(TX_SITE, jump(TX_SITE, f['tx_hook'], len(TX_STOCK)), 'ExMCU TX sniffer', TX_STOCK)
    plan.edit(RX_SITE, jump(RX_SITE, f['rx_hook'], len(RX_STOCK)), 'ExMCU RX sniffer', RX_STOCK)

    # Always bundle ptp_xfer with 0x9FF7 ReadTrace pointing at our ring buffer!
    ptp_xfer.add(plan, trace=(ring, RING_BYTES))

    plan.features['exmcu_trace'] = dict(
        ring=hex(ring), ring_bytes=RING_BYTES, capacity=CAPACITY,
        tx_site=hex(TX_SITE), rx_site=hex(RX_SITE),
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    return plan.features['exmcu_trace']


def build_patch(source, resident):
    """Build a standalone WL.PATCH containing exmcu_trace + ptp_xfer (3 edits)."""
    from ...plan import Plan
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        p = Plan(source, tail_base=base, card=True)
        add(p)
        links[base] = p
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    tail_relocs = card.find_relocs(first.tail, second.tail, delta, 'exmcu_trace')
    edits = []
    for e1, e2 in zip(first.edits, second.edits):
        relocs = card.find_relocs(e1.replacement, e2.replacement, delta, e1.name)
        edits.append(card.CardEdit(card.runtime_address(e1.offset, len(e1.expected)),
                                   e1.expected, e1.replacement, relocs, e1.name))
    if card.relocate(first.tail, tail_relocs, moved) != bytes(third.tail):
        raise ValueError('exmcu_trace tail relocations do not reproduce the third link')
    for edit, e3 in zip(edits, third.edits):
        if card.relocate(edit.replacement, edit.relocs, moved) != e3.replacement:
            raise ValueError(f'{edit.name}: relocations do not reproduce the third link')
    return card.CardPatch(resident.identity, bytes(first.tail), tail_relocs, edits, [])


def parse_ring(blob):
    """Parse a 64 KiB WLMX ring buffer into (header_dict, sorted_records_list)."""
    magic, cap, write_seq, _ = struct.unpack_from('<4I', blob, 0)
    if magic != MAGIC:
        raise ValueError(f'Bad WLMX ring magic: {magic:#010x}')
    recs = []
    for i in range(cap):
        off = HEADER_BYTES + i * REC_BYTES
        if off + REC_BYTES > len(blob):
            break
        seq, ms, meta, length = struct.unpack_from('<4I', blob, off)
        if seq == 0:
            continue
        payload = blob[off + 16:off + 16 + min(length, PAYLOAD_CAP)]
        recs.append(dict(
            seq=seq, ms=ms,
            dir='TX' if (meta >> 16) & 1 else 'RX',
            queue=(meta >> 8) & 0xFF,
            ch=meta & 0xFF,
            ch_name=CHANNEL_NAMES.get(meta & 0xFF, f'CH{meta & 0xFF:02X}'),
            length=length,
            payload=payload,
        ))
    recs.sort(key=lambda r: r['seq'])
    return dict(magic=magic, capacity=cap, write_seq=write_seq), recs
