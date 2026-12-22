# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Independent reverse-restore check (Phase 5).

One rule, applied to every layer that changes the firmware:

  1. each declared edit expects exactly the bytes the layer below holds there,
  2. every byte that differs from the layer below lies inside a declared edit
     (nothing is written that was not declared), and
  3. writing every declared edit's expected bytes back gives the layer below
     byte for byte.

Layers:
  resident  stock EG (Z_30_0120.bin)          -> EG209020.BIN (the loader, flashed once)
  card      the resident EG's code and RAM    -> after loading WL.PATCH and Z30/MODS/*.PAT

The card layer is applied here with card.load (the reference loader, the same
checks the camera makes); tests also run it with the real resident loader under
Unicorn and pass the memory it leaves to check_layer(). Nothing here trusts a
build report: the edits come from the .PAT files and the resident report, the
differences from the images themselves.
"""
import hashlib
import struct
from dataclasses import dataclass, field

from . import card
from .platform import profile as camera_profile


@dataclass
class Range:
    start: int                      # address (or offset) in the layer's space
    expected: bytes                 # what the layer below must hold there
    owner: str = ''


@dataclass
class Result:
    layer: str
    ranges: int = 0
    changed: int = 0                # bytes that differ from the layer below
    problems: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.problems

    def describe(self):
        state = 'OK' if self.ok else f'{len(self.problems)} problem(s)'
        return f'{self.layer}: {self.ranges} declared edits, {self.changed} bytes changed: {state}'


def check_layer(layer, original, modified, ranges, start=0, limit=20):
    """ORIGINAL / MODIFIED: equal-length byte strings covering [START, START + len).
    RANGES: Range list inside that window. Returns a Result."""
    result = Result(layer, ranges=len(ranges))
    if len(original) != len(modified):
        result.problems.append(f'{layer}: sizes differ ({len(original)} / {len(modified)})')
        return result
    covered = bytearray(len(original))
    restored = bytearray(modified)
    end = start + len(original)
    for r in sorted(ranges, key=lambda r: r.start):
        lo, hi = r.start - start, r.start - start + len(r.expected)
        if r.start < start or r.start + len(r.expected) > end:
            result.problems.append(f'{r.owner} edit at {r.start:#x} is outside the checked window')
            continue
        if any(covered[lo:hi]):
            result.problems.append(f'{r.owner} edit at {r.start:#x} overlaps another declared edit')
        if original[lo:hi] != r.expected:
            result.problems.append(f'{r.owner} edit at {r.start:#x} expects bytes the layer below does not hold')
        covered[lo:hi] = b'\1' * (hi - lo)
        restored[lo:hi] = r.expected
    undeclared = 0
    for i, (a, b) in enumerate(zip(original, modified)):
        if a != b:
            result.changed += 1
            if not covered[i]:
                if undeclared < limit:
                    result.problems.append(f'undeclared write at {start + i:#x}: {a:#04x} -> {b:#04x}')
                undeclared += 1
    if undeclared > limit:
        result.problems.append(f'... {undeclared - limit} more undeclared bytes')
    if bytes(restored) != bytes(original):
        bad = next(i for i, (a, b) in enumerate(zip(restored, original)) if a != b)
        result.problems.append(f'restoring the declared edits does not give the layer below (first at {start + bad:#x})')
    return result


# --- resident layer ----------------------------------------------------------------

def resident_ranges(report, stock):
    """Declared ranges of the resident EG (offsets in the decoded EG), from its report.
    Writes whose report only keeps a hash (reclaimed space) and zeroed ranges take
    their expected bytes from STOCK after the hash is checked."""
    ranges = [Range(int(e['offset'], 16), bytes.fromhex(e['expected_hex']), f"resident {e['name']}")
              for e in report.get('edits', [])]
    problems = []
    for e in report.get('reclaimed_writes', []):
        offset, size = int(e['offset'], 16), e['size']
        expected = stock[offset:offset + size]
        if hashlib.sha256(expected).hexdigest() != e['expected_sha256']:
            problems.append(f"resident {e['name']}: stock bytes at {offset:#x} do not match the recorded hash")
        ranges.append(Range(offset, expected, f"resident {e['name']}"))
    for z in report.get('zeroed_ranges', []):
        offset, size = int(z['offset'], 16), z['size']
        ranges.append(Range(offset, stock[offset:offset + size], f"resident {z['name']} (zeroed)"))
    return ranges, problems


def check_resident(stock, resident_image, report):
    """Stock EG -> resident EG: the part both share (the resident appends its loader after it)."""
    ranges, problems = resident_ranges(report, stock)
    size = len(stock) - 2                   # the trailing CRC-16 is recomputed
    result = check_layer('resident', stock[:size], resident_image[:size], ranges)
    result.problems[:0] = problems
    return result


# --- card layer --------------------------------------------------------------------

class Memory:
    """The resident EG as the loader sees it: code through its DRAM alias, scatter RAM,
    and free space for card tails. Reads/writes outside are refused."""

    def __init__(self, resident_image, tail_bases=(), profile=None):
        profile = profile or camera_profile.get()
        self.code_lo = profile.base + profile.alias
        self.code = bytearray(resident_image[:profile.code[1] - profile.base])
        source, destination, length, _ = profile.scatter
        self.ram_lo = destination
        self.ram = bytearray(resident_image[source - profile.base:source - profile.base + length])
        self.tails = {base: bytearray() for base in tail_bases}

    def _where(self, address, size):
        if self.code_lo <= address and address + size <= self.code_lo + len(self.code):
            return self.code, address - self.code_lo
        if self.ram_lo <= address and address + size <= self.ram_lo + len(self.ram):
            return self.ram, address - self.ram_lo
        raise ValueError(f'{address:#x}+{size}: outside the modelled memory')

    def read(self, address, size):
        buf, at = self._where(address, size)
        return bytes(buf[at:at + size])

    def write(self, address, data):
        if address in self.tails:
            self.tails[address][:] = data
            return
        buf, at = self._where(address, len(data))
        buf[at:at + len(data)] = data


def card_ranges(named_patches, profile=None):
    """[(owner, CardPatch)] -> Ranges at the addresses the loader writes (code via its alias).
    A mod's named sites (Core API v5) count as its edits, resolved with PROFILE."""
    profile = profile or camera_profile.get()
    ranges = []
    for owner, patch in named_patches:
        for e in list(patch.edits) + card.site_edits(patch, profile):
            target = card.target_address(e.address, len(e.expected))
            if target is None:
                raise ValueError(f'{owner} {e.name or hex(e.address)}: not memory the loader writes')
            ranges.append(Range(target, e.expected, f'{owner} {e.name}'.strip()))
    return ranges


def mod_undo_problems(owner, patch):
    """A mod's TAIL carries the records wl_entry uses to undo its edits when it is refused:
    they must write back exactly the expected bytes of every edit."""
    magic = struct.pack('<2I', 0x4E554C57, 0x31304F44)
    if not patch.edits:
        return []
    at = patch.tail.find(magic)
    if at < 0:
        return [f'{owner}: no undo descriptor although it has edits']
    offset, count = struct.unpack_from('<2I', patch.tail, at + 8)
    have = []
    try:
        for _ in range(count):          # u32 address, u16 size, u16 relocs, size unused, size stock, pad
            address, size, nrel = struct.unpack_from('<IHH', patch.tail, offset)
            stock = patch.tail[offset + 8 + size:offset + 8 + 2 * size]
            if nrel or len(stock) != size:
                raise struct.error
            have.append((address, bytes(stock)))
            offset += 8 + 2 * size + (-2 * size) % 4
    except struct.error:
        return [f'{owner}: its undo records are damaged']
    want = sorted((e.address, e.expected) for e in patch.edits)
    have.sort()
    return [] if want == have else [f'{owner}: its undo records do not restore its edits']


def apply_card(resident_image, named_patches, resident_id, bases=None, profile=None):
    """Load the patches with the reference loader (and write each mod's named sites as its
    SDK entry stub does). Returns the Memory afterwards."""
    bases = bases or [card.CHECK_BASES[0] + i * 0x100000 for i in range(len(named_patches))]
    memory = Memory(resident_image, bases)
    for (owner, patch), base in zip(named_patches, bases):
        try:
            card.load(patch, memory, base, resident_id)
            for e in card.site_edits(patch, profile or camera_profile.get(), base):   # the SDK entry stub
                if memory.read(card.target_address(e.address, len(e.expected)), len(e.expected)) != e.expected:
                    raise ValueError(f'site {e.name} does not hold its stock bytes')
                memory.write(card.target_address(e.address, len(e.expected)), e.replacement)
        except ValueError as error:
            raise ValueError(f'{owner}: {error}') from None
    return memory


def check_card(resident_image, named_patches, resident_id, memory=None):
    """Resident memory -> after WL.PATCH and the mods. MEMORY: a Memory the patches were
    loaded into (default: the reference loader here). Returns [code Result, RAM Result]."""
    ranges = card_ranges(named_patches)
    undo = [p for owner, patch in named_patches for p in mod_undo_problems(owner, patch) if owner != 'WL.PATCH']
    if memory is None:
        memory = apply_card(resident_image, named_patches, resident_id)
    before = Memory(resident_image)
    results = []
    for layer, lo, original, modified in (
            ('card code', before.code_lo, before.code, memory.code),
            ('card RAM', before.ram_lo, before.ram, memory.ram)):
        mine = [r for r in ranges if lo <= r.start < lo + len(original)]
        results.append(check_layer(layer, bytes(original), bytes(modified), mine, start=lo))
    results[0].problems[:0] = undo
    return results


def check_kit(stock, resident_image, resident_report, resident_id, patch_blob, mod_blobs=()):
    """Every layer of a kit. MOD_BLOBS: [(file name, .PAT bytes)]. Returns a Result list."""
    named = [('WL.PATCH', card.parse(patch_blob))] + [(name, card.parse(blob)) for name, blob in mod_blobs]
    return [check_resident(stock, resident_image, resident_report)] + check_card(resident_image, named, resident_id)


def kit_mods(folder, every=False):
    """[(file name, bytes)] of the mods a kit folder loads: the active MODS.LST lines
    (EVERY: each .PAT in Z30/MODS, parked or not)."""
    from pathlib import Path
    mods_dir = Path(folder) / 'Z30' / 'MODS'
    if not mods_dir.is_dir():
        return []
    if every:
        names = sorted(p.name.upper() for p in mods_dir.iterdir() if p.suffix.upper() == '.PAT')
    else:
        listing = mods_dir / 'MODS.LST'
        lines = listing.read_text(encoding='ascii', errors='replace').splitlines() if listing.is_file() else []
        names = [line.strip().upper() for line in lines if line.strip() and line.strip()[0] not in '#;']
    found = {p.name.upper(): p for p in mods_dir.iterdir()}
    missing = [n for n in names if n not in found]
    if missing:
        raise ValueError(f'MODS.LST names files that are not in {mods_dir}: {", ".join(missing)}')
    return [(n, found[n].read_bytes()) for n in names]


def check_folder(folder, stock, every=False):
    """check_kit for a kit folder (EG209020.BIN + .json + Z30/WL.PATCH + Z30/MODS)."""
    from pathlib import Path
    folder = Path(folder)
    resident = card.load_resident(folder / card.RESIDENT_NAME, folder / card.REPORT_NAME)
    return check_kit(stock, resident.image, resident.report, resident.identity,
                     (folder / card.PATCH_PATH).read_bytes(), kit_mods(folder, every))
