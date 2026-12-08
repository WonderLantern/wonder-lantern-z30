# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""CameraProfile: what the card loader, Core and the build tools need to know about one
camera firmware (Phase 5; docs/mod-framework-architecture.md section 5).

Only Nikon Z30 C 1.20 is ported. Zfc and Z50 are listed so tools can say what is
missing instead of failing somewhere deep inside a build: a port fills a profile from
its own firmware (memory map, natives, hook sites with their stock bytes) and must pass
CameraProfile.verify() against that firmware before anything is built for it.
"""
import binascii
import hashlib
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Anchor:
    name: str
    address: int            # runtime code address
    stock: bytes            # what the unmodified firmware holds there


@dataclass(frozen=True)
class CameraProfile:
    key: str
    model: str
    firmware: str
    container_sha256: str   # the firmware file users download (Z_30_0120.bin)
    stock_sha256: str       # its decoded EG module
    stock_size: int
    base: int               # load address of the EG module
    scatter: tuple          # the initialized-data copy: (source, destination, length, next word)
    scatter_table: int      # where the EG holds that tuple
    code: tuple             # (lo, hi): EG code the camera runs from a writable DRAM copy
    alias: int              # add to a code address for its writable alias
    ram: tuple              # (lo, hi): main cacheable RAM
    card_dir: str           # A:\<card_dir>\WL.PATCH, A:\<card_dir>\MODS
    resident_name: str      # the EG file the camera flashes
    natives: dict = field(default_factory=dict)     # name -> stock function address
    anchors: tuple = ()     # hook sites whose stock bytes the build relies on

    def runtime(self, offset):
        """Runtime address of decoded-EG offset OFFSET (scatter data at its RAM copy)."""
        address = self.base + offset
        source, destination, length, _ = self.scatter
        return destination + address - source if source <= address < source + length else address

    def offset(self, address):
        """Decoded-EG offset of code ADDRESS."""
        if not self.code[0] <= address < self.base + self.stock_size:
            raise ValueError(f'{address:#x} is not in the {self.model} EG module')
        return address - self.base

    def verify(self, stock):
        """Problems found checking this profile against the decoded stock EG (empty: it fits)."""
        problems = []
        if len(stock) != self.stock_size or hashlib.sha256(stock).hexdigest() != self.stock_sha256:
            return [f'not the stock {self.model} {self.firmware} EG module']
        if binascii.crc_hqx(stock, 0):
            problems.append('the module CRC-16 does not check')
        at = self.offset(self.scatter_table)
        if tuple(int.from_bytes(stock[at + 4 * i:at + 4 * i + 4], 'little') for i in range(4)) != self.scatter:
            problems.append('the initialized-data mapping differs')
        for anchor in self.anchors:
            at = self.offset(anchor.address)
            if stock[at:at + len(anchor.stock)] != anchor.stock:
                problems.append(f'{anchor.name} at {anchor.address:#x} does not hold its stock bytes')
        for name, address in self.natives.items():
            if not self.code[0] <= address & ~1 < self.code[1]:
                problems.append(f'native {name} at {address:#x} is outside the code range')
        return problems


def z30_c120():
    from ..container import CONTAINER_SHA256
    from ..features.card import core_api, loader
    from ..features.modules import imu_hook
    from . import z30_120
    return CameraProfile(
        key='z30-c1.20', model='Nikon Z30', firmware='C 1.20',
        container_sha256=CONTAINER_SHA256, stock_sha256=z30_120.STOCK_SHA256, stock_size=z30_120.STOCK_SIZE,
        base=z30_120.BASE, scatter=z30_120.SCATTER, scatter_table=z30_120.BASE + 0x14000,
        code=(loader.CODE_LO, loader.CODE_HI), alias=loader.ALIAS, ram=(loader.RAM_LO, loader.RAM_HI),
        card_dir='Z30', resident_name='EG209020.BIN',
        natives=dict(memset=loader.MEMSET, memcpy=loader.MEMCPY, set_path=loader.SET_PATH, open=loader.OPEN,
                     read=loader.READ, close=loader.CLOSE, fd_close=loader.FD_CLOSE, fd_write=loader.FD_WRITE,
                     pool_alloc=loader.POOL_ALLOC, pool_free=loader.POOL_FREE, ipi_lock=loader.IPI_LOCK,
                     ipi_unlock=loader.IPI_UNLOCK, ipi_call=loader.IPI_CALL, ipi_wait_done=loader.IPI_WAIT_DONE,
                     accel_read=imu_hook.ACCEL_READ, cache_clean=core_api.CACHE_CLEAN,
                     cache_clean_invalidate=core_api.CACHE_CLEAN_INVALIDATE),
        anchors=(Anchor('imu tick site', imu_hook.SITE, imu_hook.STOCK),
                 Anchor('image pool empty gate', core_api.POOL_IS_EMPTY, core_api.POOL_IS_EMPTY_EXPECTED),
                 Anchor('image pool teardown gate', core_api.POOL_TEARDOWN, core_api.POOL_TEARDOWN_EXPECTED)),
    )


# key -> profile factory; None: a body the framework is designed for but that is not ported yet.
PROFILES = {'z30-c1.20': z30_c120, 'zfc': None, 'z50': None}
DEFAULT = 'z30-c1.20'
NOT_PORTED = {'zfc': 'Nikon Zfc', 'z50': 'Nikon Z50'}


def get(key=DEFAULT):
    if key not in PROFILES:
        raise ValueError(f'Unknown camera profile {key!r} (known: {", ".join(PROFILES)})')
    if PROFILES[key] is None:
        raise ValueError(f'{NOT_PORTED[key]} is not ported yet: it needs a CameraProfile filled from its own '
                         'firmware (docs/mod-framework-architecture.md section 5)')
    return PROFILES[key]()


def detect(container):
    """The profile of a downloaded firmware file, by its SHA-256."""
    digest = hashlib.sha256(container).hexdigest()
    for key, factory in PROFILES.items():
        if factory and factory().container_sha256 == digest:
            return factory()
    raise ValueError('Firmware not supported: only Nikon Z30 C 1.20 (Z_30_0120.bin) is ported')
