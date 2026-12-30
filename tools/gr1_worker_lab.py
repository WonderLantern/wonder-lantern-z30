# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay Type A frames through the C1.20 GR1 worker. Unicorn only, no device I/O."""
import json
from pathlib import Path
import struct
import sys

import numpy as np

from gr1_level_lab import H, W, GR1, MASK, POOL, SLOT, level, scan_regions, tiles, yyuv
from gr1_native_contracts import CTX, ROOT, REGISTER, WORK, Driver, extract_eg, require

PENDING, SUBMITTED, CURRENT = 0xC1D572C4, 0xC1D572D8, 0xC1D572E4
EMPTY = CTX + 0x4000


def protected_tiles(alpha, focus, whole_rows):
    """Cut the actual rectangles, including transparent pixels and YYUV pairs."""
    x, y, right, bottom = focus
    left = max(0, (x-8)//16*16)
    right = min(W, (right+23)//16*16)
    top = max(0, (y-8)//8*8)
    bottom = min(H, (bottom+15)//8*8)
    if whole_rows:
        left, right = 0, W
    boxes = [(0,0,W,top), (0,bottom,W,H), (0,top,left,bottom), (right,top,W,bottom)]
    for x,y,r,b in boxes:
        rows, cols = np.nonzero(alpha[y:b,x:r])
        if len(rows):
            yield (x+int(cols.min())//16*16, y+int(rows.min())//8*8,
                   x+(int(cols.max())//16+1)*16, y+(int(rows.max())//8+1)*8)


def prepare(driver, frame, base, bad_alpha=False, *, regions=None):
    """Stage everything privately. Only validator scratch is visible to Unicorn."""
    if regions is None:
        regions = list(tiles(frame[..., 3]))
    require(len(regions) <= 4, 'too many strips')
    desc = bytearray(0x320)
    desc[0] = 17
    struct.pack_into('<II6B', desc, 0x300, len(regions), 1, 0, 1, 1, 0, 1, 1)
    struct.pack_into('<I4H', desc, 0x314, int(bool(regions)), 0, 0, W, H)
    data = bytearray()
    for i, (x, y, right, bottom) in enumerate(regions):
        w, h = right-x, bottom-y
        ca = base + len(data)
        aa = ca + 2*w*h
        if bad_alpha and i == 1:
            aa += 1
        scratch = CTX + 0x5000
        driver.u.mem_write(scratch, struct.pack('<HHIIHHHHI', w, h, ca, aa, 2*w, w, x, y, 1))
        driver.put(CTX+0xF000, H)
        valid = driver.call(0x1029D292, scratch, 1, 6, W)
        require(not driver.mmio, 'validator wrote registers')
        if bad_alpha and i == 1:
            require(valid != 1, 'stock validator accepted unaligned alpha')
        if valid != 1 or aa != ca + 2*w*h or aa+w*h > base+SLOT:
            raise ValueError(f'invalid region {i+1}')
        k = 76*i
        struct.pack_into('<5I4H', desc, k+8, i+1, 1, ca, aa, 1, w, h, w, h)
        struct.pack_into('<I8H', desc, k+0x24, 1, 0, 0, w, h, 0, 0, w, h)
        struct.pack_into('<I4H', desc, k+0x38, 1, x, y, right, bottom)
        tile = frame[y:bottom, x:right]
        data.extend(yyuv(tile).tobytes())
        data.extend(tile[..., 3].tobytes())
    return bytes(desc), bytes(data), len(regions)


class Frozen(RuntimeError):
    """Stop the host producer. Never infer DMA completion from a return."""


class Replay:
    def __init__(self, eg):
        d = self.driver = Driver(eg)
        d.u.mem_map(0xC1810000, 4096)
        d.u.mem_map(0xC1D87000, 0x2000)
        self.tick = d.setup_worker()
        d.put(WORK+2, 3, 1)  # Match assisted LV channel state, in simulated RAM only.
        d.u.mem_map(POOL, 3*SLOT)
        self.held = set()
        self.frozen = False
        self.previous = 0
        self.expected = self.state()

    def ownership(self):
        d = self.driver
        return (d.get(0xC1808170, 2), d.get(0xC181025D, 1), d.get(0xC1D87D88),
                d.get(0xC1D572F0), d.get(WORK+0x230), d.get(0xC1D5E17C),
                d.get(WORK+2, 1), d.get(WORK+0x4D9, 1),
                d.get(0xC1D5725C, 12), d.get(0x20145480))

    def state(self):
        d = self.driver
        return (self.ownership(), d.get(0xC1D572FC), d.get(0xC1D57308), d.get(GR1+0x200),
                d.get(PENDING), d.get(SUBMITTED), d.get(CURRENT), d.get(MASK),
                bytes(d.u.mem_read(GR1+0x400, 0x1C0)))

    def submit(self, frame, slot, *, bad_alpha=False, corrupt_after_check=False):
        d = self.driver
        if self.frozen or d.get(0xC1D572F0) or d.get(WORK+0x230) or self.state() != self.expected:
            self.frozen = True
            raise Frozen('display state changed or producer frozen')
        require(slot in (None, 0, 1, 2), 'unknown slot')
        item = CTX + (slot+1)*0x1000 if slot is not None else EMPTY
        base = POOL + (slot or 0)*SLOT
        require(not d.get(PENDING) and item not in self.held and
                item not in (d.get(SUBMITTED), d.get(CURRENT)), 'busy descriptor')
        desc, data, count = prepare(d, frame, base, bad_alpha)
        require(bool(data) == (slot is not None), 'unexpected empty frame')
        # Fail closed until the entire postcondition has been checked.
        self.frozen = True
        if data:
            d.u.mem_write(base, data)
            self.held.add(item)
        d.u.mem_write(item, desc)
        if corrupt_after_check:
            d.put(item+76+20, d.get(item+76+20)+1)
        if self.state() != self.expected:
            raise Frozen('display changed during preparation')
        events = self.tick(item, visible=False)
        self.events = events
        if self.ownership() != self.expected[0]:
            raise Frozen('ownership changed during worker call')
        if (d.get(PENDING) or d.get(SUBMITTED) != item or d.get(CURRENT) != self.previous or
                d.get(GR1+0x200) != 0x30016 or d.get(GR1+0x204) != (H << 16 | W) or
                d.get(MASK) != (2 << count)-2):
            raise Frozen('partial commit')
        for i in range(count):
            require(d.get(GR1+0x480+4*i) == d.get(item+76*i+16) and
                    d.get(GR1+0x4C4+4*i) == d.get(item+76*i+20), 'wrong active address')
        color, alpha = scan_regions(d.u, d.get)
        visible = alpha.reshape(H, W//2, 2).any(axis=2)
        require(np.array_equal(alpha, frame[..., 3]), 'alpha mismatch')
        require(np.array_equal(color[visible], yyuv(frame)[visible]), 'color mismatch')
        for event, addr, *_ in events:
            if event == 'return':
                require(addr not in (self.previous, item), 'premature return')
                self.held.remove(addr)
        self.previous = item
        self.expected = self.state()
        self.frozen = False
        return count, len(data)


def direct_owner(eg):
    """Replay the separate channel-2 path. No registration or pending pointer."""
    replay = Replay(eg)
    d = replay.driver
    d.put(WORK+0x230, 1)
    packet = CTX+0x6000
    desc = packet+4
    d.put(packet, 2)
    d.put(desc, 17, 1)
    d.put(desc+0x300, 1)
    d.put(desc+0x304, 1)
    d.u.mem_write(desc+0x308, bytes([0,1,1,0,1,1]))
    d.u.mem_write(desc+0x318, struct.pack('<4H', 0,0,W,H))
    masks = []
    merged = []
    frame = level(0)
    buf, data, count = prepare(d, frame, POOL)
    d.u.mem_write(POOL, data)
    for region in (0, 5):
        color = 0xD0C59600 if not region else 0xD13E3380
        d.u.mem_write(desc+8, struct.pack('<5I4H', region,1,color,color+4032,1,48,42,48,42))
        d.u.mem_write(desc+0x24, struct.pack('<I8H', 1,0,0,48,42,0,0,48,42))
        d.u.mem_write(desc+0x38, struct.pack('<I4H', 1,204,180,252,222))
        require(d.call(0x102823A0, packet, 0) == 1, 'direct call rejected')
        require(d.get(0xC1D572F0) == packet+0x324, 'direct reference')
        require(d.get(MASK) == 1 << region, 'direct mask')
        masks.append(d.get(MASK))
        require([v for a,v in d.mmio if a == 0x20145224] == [0,1], 'direct gate')
        require(not any(d.get(a) for a in (PENDING,SUBMITTED,CURRENT,0xC1D87D88))
                and not d.get(WORK+0x4D9,1), 'ordinary path unexpectedly active')
        # One immutable overlay, added to a private copy of the stock packet.
        # Neither the foreign descriptor nor its backing memory is modified.
        owner = bytes(d.u.mem_read(packet, 0x4B8))
        offsets = (0x400, 0x47C, 0x4C0, 0x500, 0x540, 0x580)
        def stock_registers():
            return [d.get(GR1+off+4*region) for off in offsets] + [d.get(GR1+0x440)]
        original = stock_registers()
        combined = CTX+0x7000
        d.u.mem_write(combined, owner)
        d.u.mem_write(combined+12+76, buf[8:8+count*76])
        d.put(combined+4+0x300, 1+count)
        require(d.call(0x102823A0, combined, 0) == 1, 'combined packet rejected')
        require(d.get(MASK) == (1 << region) | 0x1E and stock_registers() == original,
                'stock region changed')
        require([v for a,v in d.mmio if a == 0x20145224] == [0,1], 'combined gate')
        require(d.u.mem_read(packet, len(owner)) == owner, 'stock packet changed')
        merged.append(d.get(MASK))
        require(d.call(0x102823A0, packet, 0) == 1 and d.get(MASK) == 1 << region and
                stock_registers() == original, 'restore stock region')
    before = replay.state()
    replay.expected = before  # Even stable direct ownership blocks an independent submit.
    try:
        replay.submit(frame, 0)
    except Frozen:
        require(replay.state() == before, 'owner overwritten')
    else:
        raise RuntimeError('accepted direct owner')
    # Negative control only. Inject the old prototype into isolated Unicorn.
    d.u.mem_write(CTX+0x1000, buf)
    replay.tick(CTX+0x1000, visible=False)
    require(count == 4 and d.get(MASK) == 0x1E, 'collision changed')
    return dict(stock_masks=masks, combined_masks=merged, unsafe_override=d.get(MASK), blocked=True)


def focus_loss(eg, poses):
    """Compare conservative row exclusion with rectangle-only clipping offline."""
    d = Replay(eg).driver
    d.put(WORK+0x230,1,4)
    packet = CTX+0x6000
    results = {key:[] for key in ('rows','rectangle')}
    for pose in poses:
        frame = level(*pose)
        alpha = frame[...,3]
        for x,y in ((336,219),(204,180),(336,52)):
            focus = (x,y,x+48,y+42)
            for key,values in results.items():
                whole = key=='rows'
                regions = list(protected_tiles(alpha,focus,whole))
                desc,data,count = prepare(d,frame,POOL,regions=regions)
                owner = bytearray(0x4B8)
                owner[0] = 2
                owner[4:4+0x320] = desc
                owner[12+76:12+76*(count+1)] = desc[8:8+76*count]
                struct.pack_into('<5I4H',owner,12,0,1,0xD0C59600,0xD0C5A5C0,1,48,42,48,42)
                struct.pack_into('<I8H',owner,4+0x24,1,0,0,48,42,0,0,48,42)
                struct.pack_into('<I4H',owner,4+0x38,1,*focus)
                struct.pack_into('<I',owner,4+0x300,1+count)
                struct.pack_into('<I',owner,4+0x314,0)
                d.u.mem_write(packet,bytes(owner))
                if data:
                    d.u.mem_write(POOL,data)
                require(d.call(0x102823A0,packet,0)==1 and d.get(MASK)==(2<<count)-1,
                        'combined focus packet')
                for l,t,r,b in regions:
                    require(b<=y or t>=y+42 or (not whole and (r<=x or l>=x+48)), 'region collision')
                _,visible = scan_regions(d.u,d.get)
                require(not visible[y:y+42,x:x+48].any(), 'focus pixels overwritten')
                reference = alpha.copy()
                top,bottom = (y-8)//8*8,(y+42+15)//8*8
                left,right = (0,W) if whole else ((x-8)//16*16,(x+48+23)//16*16)
                reference[top:bottom,left:right] = 0
                require(np.array_equal(reference,visible), 'unexpected clipping')
                values.append(round(100*(1-np.count_nonzero(visible)/np.count_nonzero(alpha)),1))
    return {key:dict(cases=len(values),center_level_loss_pct=values[0],max_loss_pct=max(values))
            for key,values in results.items()}


def check(eg):
    replay = Replay(eg)
    d = replay.driver
    sizes = []
    counts = []
    poses = [(0, 0, 0), (10, 5, 0), (27, -5, 0), (42.5, 0, 0), (42.8, 0, 0),
             (43.1, 0, 0), (90, 0, 1), (-90, 0, 2), (180, 10, 0), (-165, 0, 0)]

    def frames():
        for pose in poses:
            yield level(*pose)
        # Exercise shrinking and growing masks with real raster strips.
        full = level(0)
        bounds = list(tiles(full[..., 3]))
        require(len(bounds) == 4, 'missing strips')
        for n in (3, 2, 1, 4, 0):
            frame = np.zeros_like(full)
            for x, y, r, b in bounds[:n]:
                frame[y:b, x:r] = full[y:b, x:r]
            yield frame

    for j, frame in enumerate(frames()):
        slot = j % 3 if frame[..., 3].any() else None
        if j == 1:
            def snapshot():
                return tuple(d.u.mem_read(a, n) for a, n in
                             ((POOL, 3*SLOT), (CTX+0x1000, 0x4000), (GR1, 4096), (PENDING, 80)))
            before = snapshot()
            try:
                replay.submit(frame, slot, bad_alpha=True)
            except ValueError as error:
                require(str(error) == 'invalid region 2' and snapshot() == before, 'partial write')
            else:
                raise RuntimeError('bad alpha accepted')
        count, size = replay.submit(frame, slot)
        sizes.append(size)
        counts.append(count)
    require(counts[-5:] == [3, 2, 1, 4, 0], f'mask transitions {counts}')
    events = replay.tick()
    require(len(replay.held) == 1 and ('return', next(iter(replay.held))) in events and
            d.get(CURRENT) == EMPTY and not d.get(MASK), 'failed retirement')
    replay.held.clear()
    replay.expected = replay.state()
    # Register an independent client without changing the mask or descriptor queue.
    scratch = CTX + 0x5000
    d.u.mem_write(scratch, struct.pack('<BBHHBxII', 0, 2, W, H, 17, 1, 0xD0400000))
    require(d.call(REGISTER, scratch) == 1 and d.get(WORK+0x4D9, 1) == 1 and
            not d.get(MASK), 'foreign registration failed')

    damaged = Replay(eg)
    frame = level(10, 5)
    damaged.submit(frame, 0)
    try:
        damaged.submit(frame, 1, corrupt_after_check=True)
    except Frozen:
        item = CTX+0x2000
        d = damaged.driver
        require(('return', item) in damaged.events and item in damaged.held and
                d.get(MASK) & 2 and d.get(GR1+0x480) == POOL+SLOT, 'missing partial write')
    else:
        raise RuntimeError('partial commit accepted')
    race = Replay(eg)
    tick = race.tick

    def concurrent_registration(*args, **kwargs):
        events = tick(*args, **kwargs)
        race.driver.put(0xC1D87D88, 1)
        return events

    race.tick = concurrent_registration
    try:
        race.submit(frame, 0)
    except Frozen:
        require(race.held == {CTX+0x1000}, 'race lost buffer')
    else:
        raise RuntimeError('concurrent owner accepted')
    upper_only = Replay(eg)
    upper_only.driver.put(0xC1D87D88, 1)
    for target in (damaged, replay, upper_only, race):
        before = target.state()
        try:
            target.submit(frame, 2)
        except Frozen:
            require(target.state() == before, 'frozen producer changed display')
        else:
            raise RuntimeError('unexpected submission after state change')
    return dict(direct=direct_owner(eg), clipping=focus_loss(eg,poses), poses=len(poses), regions=counts, peak_bytes=max(sizes),
                bad_alpha_blocked=True, partial_commit_frozen=True,
                foreign_registration_blocked_submission=True, concurrent_change_frozen=True,
                empty_retired=True)


if __name__ == '__main__':
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'Z_30_0120.bin'
    print(json.dumps(check(extract_eg(source.read_bytes())), indent=2))
