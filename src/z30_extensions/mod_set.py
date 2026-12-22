# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""A set of card mods for one kit: Z30/MODS/<NAME>.PAT files and Z30/MODS/MODS.LST (Phase 5).

A mod is named by
  - a catalog name: a folder of this repository's mods/ (mods/<name>/<name>.c, plus any
    other .c files in that folder),
  - a C source file (compiled with tools/build_mod.py, needs arm-none-eabi-gcc), or
  - a prebuilt .PAT file (universal, needs no toolchain).

Every mod is checked against the WL.PATCH it ships with before anything is written:
its META must ask for a Core API version and capabilities (required_caps) that build
has; a mod that would only be refused on the camera ("Old Core" / "No caps" on the
Mods page) fails the build here instead.
"""
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import card

ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = ROOT / 'mods'
MODS_DIR = Path('Z30') / 'MODS'
LIST_NAME = 'MODS.LST'
MAX_NAME = 8            # 8.3 names: the PTP ModFileOp and the registry both take short names


@dataclass
class ModFile:
    name: str           # 8.3 file name in Z30/MODS, e.g. MENU_EXA.PAT
    blob: bytes         # the packed .PAT
    meta: card.ModMeta
    source: str         # what it was built from

    def describe(self):
        m = self.meta
        return dict(file=self.name, mod_id=m.mod_id, name=m.name, version=f'{m.version >> 8}.{m.version & 0xFF}',
                    min_core_api=m.min_core_api, required_caps=m.required_caps, priority=m.priority,
                    bytes=len(self.blob), source=self.source)


def catalog():
    """{catalog name: C source} of the mods shipped in this repository (empty in a packaged app)."""
    if not CATALOG_DIR.is_dir():
        return {}
    found = {}
    for folder in sorted(p for p in CATALOG_DIR.iterdir() if p.is_dir()):
        source = folder / f'{folder.name}.c'
        if source.is_file():
            found[folder.name] = source
    return found


def catalog_sources(source):
    """Every C file of a catalog mod: its main source first, then the folder's other .c files."""
    source = Path(source)
    return [source] + sorted(p for p in source.parent.glob('*.c') if p.name != source.name)


def source_title(path):
    """The .name of a mod's WL_MOD_META in its C source ('' if not found), without compiling it."""
    try:
        match = re.search(r'\.name\s*=\s*"([^"]*)"', Path(path).read_text(encoding='utf-8', errors='replace'))
    except OSError:
        return ''
    return match.group(1) if match else ''


def short_name(text):
    """An 8.3 .PAT name from a catalog name or file stem: HEAVY_EX.PAT."""
    stem = re.sub(r'[^A-Z0-9_]', '_', Path(text).stem.upper()).strip('_') or 'MOD'
    return stem[:MAX_NAME] + '.PAT'


def _build_mod():
    tools = ROOT / 'tools'
    if not (tools / 'build_mod.py').is_file():
        raise ValueError('Building a mod from C needs this repository (tools/build_mod.py); use a .PAT file')
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import build_mod
    return build_mod


def load(spec, name=None):
    """A ModFile from a catalog name, a .c file or a .PAT file; NAME overrides the 8.3 file name."""
    known = catalog()
    path = Path(spec)
    if spec in known:
        _, blob, _ = _build_mod().compile_mod(catalog_sources(known[spec]))
        source, default = f'mods/{spec}', spec
    elif path.suffix.lower() == '.c' and path.is_file():
        _, blob, _ = _build_mod().compile_mod([path])
        source, default = str(path), path.stem
    elif path.suffix.lower() == '.pat' and path.is_file():
        blob, source, default = path.read_bytes(), str(path), path.stem
    else:
        raise ValueError(f'Unknown mod {spec!r}: not in mods/ ({", ".join(known) or "none"}), '
                         'nor a .c or .PAT file')
    patch = card.parse(blob)
    if patch.meta is None:
        raise ValueError(f'{source}: no META section (build it with tools/build_mod.py)')
    if patch.resident_id:
        raise ValueError(f'{source}: built for one resident loader ({patch.resident_id:#010x}); mods must be universal')
    file_name = name.upper() if name else short_name(default)
    if '.' not in file_name:
        file_name += '.PAT'
    if not re.fullmatch(r'[A-Z0-9_]{1,8}\.PAT', file_name):
        raise ValueError(f'{file_name!r}: mod file names are 1..8 of A-Z 0-9 _ plus .PAT')
    return ModFile(file_name, blob, patch.meta, source)


# Mods that carry a built-in's pixel code: with the built-in in WL.PATCH too, both would run.
BUILTIN_TWINS = {'wl.photo_fx': ('skin_soften', 'soft_focus', 'film_grain')}


def check(mods, core, patch_edits=()):
    """Refuse mods the Core of this build would reject. CORE: the core_api report of the card build;
    PATCH_EDITS: WL.PATCH's CardEdits (a mod editing the same bytes would fail to load)."""
    if core is None:
        raise ValueError('Mods need a WL.PATCH with the Core API (core_api)')
    names = [m.name for m in mods]
    if len(set(names)) != len(names):
        raise ValueError('Two mods share a file name: ' + ', '.join(sorted({n for n in names if names.count(n) > 1})))
    ids = [m.meta.mod_id for m in mods]
    if len(set(ids)) != len(ids):
        raise ValueError('The same mod is listed twice: ' + ', '.join(sorted({i for i in ids if ids.count(i) > 1})))
    if len(mods) > core.get('max_mods', 32):
        raise ValueError(f'At most {core.get("max_mods", 32)} mods fit MODS.LST')
    flags = core['flags']
    problems = []
    for m in mods:
        if m.meta.min_core_api > core['api_version']:
            problems.append(f'{m.name} needs Core API v{m.meta.min_core_api} (this build has v{core["api_version"]})')
        missing = m.meta.required_caps & ~flags
        if missing:
            problems.append(f'{m.name} needs capabilities {missing:#x} this build lacks (has {flags:#x})')
    builtins = {b['feature'] for b in core.get('jpeg_builtins', ())}
    for m in mods:
        both = [f for f in BUILTIN_TWINS.get(m.meta.mod_id, ()) if f in builtins]
        if both:
            problems.append(f'{m.name} replaces built-in {", ".join(both)}: leave them out of WL.PATCH')
    # Named sites (Core API v5) resolve against what this build's Core exports ("wl.stock").
    stock = {name: (int(address, 16), length) for name, (address, length) in (core.get('stock') or {}).items()}
    owners = [(e.address, e.address + len(e.expected), 'WL.PATCH', e.name) for e in patch_edits]
    for m in mods:
        patch = card.parse(m.blob)
        owners += [(e.address, e.address + len(e.expected), m.name, e.name) for e in patch.edits]
        links = card.link_problems(patch, stock)
        problems += [f'{m.name} {p}' for p in links]
        if not links:
            owners += [(stock[site.name][0], stock[site.name][0] + site.length, m.name, site.name)
                       for site in card.mod_links(patch)[0]]
    owners.sort(key=lambda o: (o[0], o[2] != 'WL.PATCH'))     # WL.PATCH loads first
    for (a0, a1, who_a, what_a), (b0, b1, who_b, what_b) in zip(owners, owners[1:]):
        if b0 < a1 and who_a != who_b:
            label = lambda who, what: f'{who} ({what})' if what else who
            problems.append(f'{label(who_b, what_b)} edits {b0:#x}, which {label(who_a, what_a)} already changes')
    if problems:
        raise ValueError('; '.join(problems))


def mods_list(mods):
    """MODS.LST text: mods in META priority order (lower first), then as given."""
    ordered = sorted(enumerate(mods), key=lambda item: (item[1].meta.priority, item[0]))
    lines = ['# Wonder Lantern card mods: one .PAT per line, "#" parks a line',
             '# (Extensions > Experimental > Mods toggles them; takes effect at the next start)']
    lines += [m.name for _, m in ordered]
    return ('\r\n'.join(lines) + '\r\n').encode('ascii')


def files(mods):
    """{relative path: bytes} to write into the kit folder."""
    out = {MODS_DIR / m.name: m.blob for m in mods}
    out[MODS_DIR / LIST_NAME] = mods_list(mods)
    return out
