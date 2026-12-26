# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compose feature edits against one stock source and a shared aligned tail."""
from .patch import Edit, apply_patch
from .platform.z30_120 import BASE, CAPACITY, STOCK_SHA256, StockImage


class Plan:
    """Edits plus an owned tail.

    tail_base moves the tail away from the end of the stock image: card builds
    (card.py) assemble it at two far bases to derive relocations, and the
    card loader copies it into RAM. card=True also makes features keep their
    edits out of the EG range the camera cannot write (docs/card-loader-probe.md);
    resident names the addresses the resident firmware already provides.
    profile is the CameraProfile (platform/profile.py) whose addresses the card loader
    and Core build against; the default is the only ported body, Z30 C 1.20.
    """

    def __init__(self, source, *, tail_base=None, card=False, resident=None, profile=None):
        from .platform import profile as camera_profile
        self.profile = profile or camera_profile.get()
        self.image = StockImage(source)
        self.source = self.image.data
        self.stock_end = BASE + len(self.source) - 2
        self.tail_base = self.stock_end if tail_base is None else tail_base
        if self.tail_base % 4:
            raise ValueError('Tail base must be aligned to four bytes')
        self.card = card
        self.resident = dict(resident or {})
        self.tail = bytearray()
        self.pools = []          # ROM builds: reclaimed stock ranges reused before growing tail
        self.font_aliases = {}   # deduplicated font index -> canonical stock font index
        self.edits = []
        self.ram_edits = []      # card builds: (address, expected, replacement, name) in main RAM
        self.init_functions = []  # card builds: tail functions the loader calls once after loading
        self.overlay_pre_images = []  # callbacks: descriptor -> nonzero if already drawn
        self.features = {}

    def reclaim(self, start, end, name):
        """Register an unused stock ROM range [start, end) for reuse by alloc()."""
        if self.card or self.tail_base != self.stock_end:
            raise ValueError('Reclaimed ROM pools are only available in direct/resident EG builds')
        aligned_start = (start + 3) & ~3
        aligned_end = end & ~3
        if aligned_start < BASE or aligned_end > self.stock_end or aligned_start >= aligned_end:
            raise ValueError(f'Invalid reclaimed range {start:#x}..{end:#x}')
        for pool in self.pools:
            if not (aligned_end <= pool['start'] or aligned_start >= pool['end']):
                raise ValueError(f'Reclaimed range {name} overlaps {pool["name"]}')
        self.pools.append({'name': name, 'raw_start': start, 'raw_end': end,
                           'start': aligned_start, 'end': aligned_end, 'buf': bytearray()})

    def _active_pool(self, need):
        for pool in self.pools:
            if len(pool['buf']) + need <= pool['end'] - pool['start']:
                return pool
        return None

    @property
    def address(self):
        pool = self._active_pool(4096)
        if pool is not None:
            return pool['start'] + len(pool['buf'])
        return self.tail_base + len(self.tail)

    def alloc(self, data):
        padded = bytes(data) + bytes((-len(data)) % 4)
        pool = self._active_pool(len(padded))
        if pool is not None:
            address = pool['start'] + len(pool['buf'])
            pool['buf'].extend(padded)
            return address
        address = self.tail_base + len(self.tail)
        self.tail.extend(padded)
        return address

    def put(self, address, data):
        for pool in self.pools:
            offset = address - pool['start']
            if 0 <= offset and offset + len(data) <= len(pool['buf']):
                pool['buf'][offset:offset + len(data)] = data
                return
        offset = address - self.tail_base
        if offset < 0 or offset + len(data) > len(self.tail):
            raise ValueError('Write outside the owned code/data tail')
        self.tail[offset:offset + len(data)] = data

    def edit(self, address, replacement, name, expected=None):
        replacement = bytes(replacement)
        actual = self.image.read(address, len(replacement))
        if expected is not None and actual != expected:
            raise ValueError(f'Unexpected source instruction/data at {address:#x}')
        self.edits.append(Edit(self.image.rom(address, len(replacement)) - BASE,
                               actual, replacement, name))

    def ram_edit(self, address, replacement, expected, name):
        """Card builds only: replace bytes of main RAM (heap, bss, scatter) once loaded.

        `expected` is what the loader must find there at run time; nothing in
        the patch is written if it differs. Values only known at run time
        belong in an on_load function instead.
        """
        if not self.card:
            raise ValueError(f'{name}: RAM edits exist only in SD card builds')
        replacement, expected = bytes(replacement), bytes(expected)
        if not replacement or len(replacement) != len(expected):
            raise ValueError(f'{name}: RAM edit sizes differ')
        self.ram_edits.append((address, expected, replacement, name))

    def on_load(self, function):
        """Card builds only: call this Thumb tail function once after every edit is written.

        It runs in the stock IMU task as f(info, tail_base, tail_size) and
        returns 1 on success; info is the resident loader's service table
        (card_loader.INFO_FIELDS).
        """
        if not self.card:
            raise ValueError('Load-time functions exist only in SD card builds')
        self.init_functions.append(function)

    def on_load_first(self, function):
        """Like on_load, but run before every load-time function registered so far or later.

        Every edit (the menu hooks included) is live from the moment the loader writes
        them, while the load-time functions still run one after another for seconds (LUT
        slot scan, mods). Work the UI task must never do itself goes here.
        """
        self.on_load(function)
        self.init_functions.insert(0, self.init_functions.pop())

    def copy_table(self, address, size, patches=()):
        """Copy stock data into the tail with (offset, bytes, expected) patches applied."""
        data = bytearray(self.image.read(address, size))
        for offset, replacement, expected in patches:
            if expected is not None and data[offset:offset + len(replacement)] != expected:
                raise ValueError(f'Unexpected table data at {address + offset:#x}')
            data[offset:offset + len(replacement)] = replacement
        return self.alloc(bytes(data))

    def finish(self):
        if self.tail_base != self.stock_end:
            raise ValueError('A relocated tail cannot be written into the EG image')
        edits = list(self.edits)
        zero_ranges = []
        pool_summary = []
        for pool in self.pools:
            used = len(pool['buf'])
            if used:
                start = pool['start']
                edits.append(Edit(start - BASE, self.image.read(start, used),
                                  bytes(pool['buf']), f"reclaimed:{pool['name']}"))
            # Wipe any unaligned head/tail bytes and unused remainder of the reclaimed range.
            if pool['start'] > pool['raw_start']:
                zero_ranges.append((pool['raw_start'] - BASE, pool['start'] - pool['raw_start'],
                                    f"reclaimed-pad:{pool['name']}"))
            unused_start = pool['start'] + used
            if unused_start < pool['raw_end']:
                zero_ranges.append((unused_start - BASE, pool['raw_end'] - unused_start,
                                    f"reclaimed-unused:{pool['name']}"))
            pool_summary.append({
                'name': pool['name'],
                'start': hex(pool['raw_start']),
                'end': hex(pool['raw_end']),
                'capacity': pool['raw_end'] - pool['raw_start'],
                'used': used,
                'unused': (pool['raw_end'] - pool['raw_start']) - used,
            })
        output, report = apply_patch(self.source, edits, self.tail,
                                     expected_sha256=STOCK_SHA256, base=BASE, capacity=CAPACITY,
                                     zero_ranges=zero_ranges)
        if pool_summary:
            report['reclaimed'] = {
                'total_capacity': sum(p['capacity'] for p in pool_summary),
                'total_used': sum(p['used'] for p in pool_summary),
                'total_unused': sum(p['unused'] for p in pool_summary),
                'pools': pool_summary,
            }
        report.update(model='Nikon Z30', firmware='C 1.20', features=self.features,
                      camera_verified=False, status_page_included=False,
                      limitations=['This exact composed image has not been physically tested.',
                                   'CRC and offline instruction execution do not prove boot, display, audio or exposure.'])
        return output, report
