# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Compile a Wonder Lantern Z30 C Mod into a relocatable universal .PAT file.

Sources: C files, .S files, and .py files whose mod_asm() returns {name: assembly}, so a
mod can reuse a built-in feature's assembly (see asm_functions()).

Usage:
    python tools/build_mod.py mods/demo/demo.c --out output/mods/DEMO.PAT
    python tools/build_mod.py --check mods/demo/demo.c            # META, edits, compatibility
    python tools/build_mod.py --check output/mods/DEMO.PAT --kit build/kit

--check prints the mod's META and the stock bytes it edits, and checks it against the
Core this program builds (API version, capabilities and which build options they need)
and, with --kit, against that kit: its Core (EG209020.json), the edits of its WL.PATCH and
of the mods its MODS.LST loads. Exit code 1 when a problem is found.
"""
import argparse
import glob
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import assembly, card  # noqa: E402

EDIT_SPEC = struct.Struct('<IBBHI16s')   # matches wl_edit_spec_t (28 bytes)
WL_EDIT_KIND_JUMP = 1
WL_EDIT_KIND_PTR32 = 2
UNDO_MAGIC = struct.pack('<2I', 0x4E554C57, 0x31304F44)   # wl_undo_desc_t magic0/magic1 ("WLUNDO01")

SDK_DIR = ROOT / 'sdk'
SDK_INCLUDE = SDK_DIR / 'include'
SDK_LINKER = SDK_DIR / 'linker' / 'wl_mod.ld'
SDK_ENTRY = SDK_DIR / 'runtime' / 'wl_entry.c'

CFLAGS = (
    '-mthumb',
    '-mcpu=cortex-a7',
    '-Os',
    '-ffreestanding',
    '-fno-builtin',
    '-fno-common',
    '-fomit-frame-pointer',
    '-ffunction-sections',
    '-fdata-sections',
    '-Wall',
    '-Wextra',
)


def find_toolchain(toolchain_dir=None):
    """Return (gcc_path, objcopy_path) for arm-none-eabi, or raise FileNotFoundError."""
    suffix = '.exe' if os.name == 'nt' else ''
    candidates = []
    if toolchain_dir:
        candidates.append(Path(toolchain_dir))
    env_dir = os.environ.get('ARM_NONE_EABI_BIN')
    if env_dir:
        candidates.append(Path(env_dir))
    which_gcc = shutil.which('arm-none-eabi-gcc')
    if which_gcc:
        candidates.append(Path(which_gcc).parent)
    if os.name == 'nt':
        home = Path.home()
        for pat in (
            str(home / 'tools' / 'arm-gnu-toolchain*' / 'bin'),
            r'C:\Program Files*\Arm GNU Toolchain*\*\bin',
            r'C:\Program Files*\GNU Arm Embedded Toolchain*\*\bin',
        ):
            candidates.extend(Path(p) for p in sorted(glob.glob(pat), reverse=True))
    for d in candidates:
        gcc = d / f'arm-none-eabi-gcc{suffix}'
        objcopy = d / f'arm-none-eabi-objcopy{suffix}'
        if gcc.is_file() and objcopy.is_file():
            return str(gcc), str(objcopy)
    raise FileNotFoundError(
        'arm-none-eabi-gcc not found. Install Arm GNU Toolchain or pass --toolchain <bin-dir>.'
    )


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or '').strip()
        raise RuntimeError(f'Command failed ({proc.returncode}): {" ".join(cmd)}\n{msg}')
    return proc


def check_meta_scan(tail, meta_bytes, where='mod'):
    """Core finds a loaded mod's META (Extensions > Mods) as the first 4-aligned "WLMD"
    word followed by meta_version 1 in its tail: make sure that is the real one."""
    for offset in range(0, len(tail) - 95, 4):
        if tail[offset:offset + 4] == b'WLMD' and tail[offset + 4:offset + 6] == bytes((1, 0)):
            if tail[offset:offset + 96] != meta_bytes[:96]:
                raise ValueError(f'{where}: a "WLMD" word ahead of WL_MOD_META would hide it from Core')
            return offset
    raise ValueError(f'{where}: WL_MOD_META is not in the tail')


def undo_records(edits):
    """Resident apply_edits() records that write each edit's expected stock bytes back.

    Record layout matches card.pack()/loader apply_edits: u32 address, u16 size,
    u16 reloc count (0), `size` bytes (unused "expected" slot), `size` replacement
    bytes (= stock), padding to a word.
    """
    out = bytearray()
    for edit in edits:
        size = len(edit.expected)
        out += struct.pack('<IHH', edit.address, size, 0)
        out += bytes(edit.replacement) + bytes(edit.expected) + bytes((-2 * size) % 4)
    return bytes(out)


def attach_undo(tail, edits, where='mod'):
    """Append the undo records to the tail and fill wl_entry's wl_undo_desc_t.

    Returns (new_tail, count). The descriptor holds tail-relative values only, so it
    needs no relocation; it must occur exactly once in the image.
    """
    at = tail.find(UNDO_MAGIC)
    if at < 0 or at % 4 or tail.find(UNDO_MAGIC, at + 1) >= 0:
        raise ValueError(f'{where}: wl_undo_desc_t not found exactly once (is wl_entry.c linked?)')
    if not edits:
        return tail, 0
    offset = len(tail)
    out = bytearray(tail) + undo_records(edits)
    struct.pack_into('<2I', out, at + 8, offset, len(edits))
    return bytes(out), len(edits)


HOOK_MAGIC = struct.pack('<I', 0x4B484C57)      # "WLHK" (wl_sdk.h WL_HOOK_MAGIC)
HOOK = struct.Struct('<4sIHH12s64s')             # wl_hook_t, 88 bytes


def fill_hooks(bins, where='mod'):
    """Write the replay of every WL_HOOK into each link's flat image (the same bytes in all:
    the replay only holds absolute stock addresses). [(site, length)] of the hooks."""
    from z30_extensions import thumb_reloc
    images = list(bins.values())
    first = images[0]
    found = []
    for at in range(0, len(first) - HOOK.size + 1, 4):
        if first[at:at + 4] != HOOK_MAGIC:
            continue
        _, site, length, replay_length, expected, _ = HOOK.unpack_from(first, at)
        if replay_length or not 8 <= length <= 12 or site & 1:
            continue
        try:
            replay = thumb_reloc.replay_bytes(site, expected[:length])
        except ValueError as error:
            raise ValueError(f'{where}: WL_HOOK at {site:#x}: {error}') from None
        found.append((at, site, length, replay))
    for base, image in bins.items():
        image = bytearray(image)
        for at, site, length, replay in found:
            if image[at:at + 12] != first[at:at + 12]:
                raise ValueError(f'{where}: WL_HOOK at {site:#x} differs between links')
            struct.pack_into('<H', image, at + 10, len(replay))
            image[at + 24:at + 24 + len(replay)] = replay
        bins[base] = bytes(image)
    return [(site, length) for _, site, length, _ in found]


ASM_FLAGS = ('-Wa,-mimplicit-it=thumb',)


def asm_functions(path):
    """{name: assembly} from a mod's .py source: its mod_asm() returns Thumb functions written
    with the z30_extensions.assembly helpers (the built-in features' cave_source() and the
    like). Mod symbols go in as names (constant('r0', 'g_state'), invoke('my_fn')): they become
    literal-pool loads the three links relocate; stock addresses stay numbers."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f'wl_mod_asm_{path.stem}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, 'mod_asm', None)):
        raise ValueError(f'{path.name}: a .py mod source needs mod_asm() -> {{name: assembly}}')
    functions = module.mod_asm()
    for name in functions:
        if not name.isidentifier():
            raise ValueError(f'{path.name}: {name!r} is not a symbol name')
    return functions


def asm_file(name, source):
    """One function per .S file, so local labels (out:, loop:) never collide."""
    return (f'.syntax unified\n.thumb\n.section .text.{name},"ax",%progbits\n.balign 4\n'
            f'.global {name}\n.type {name},%function\n.thumb_func\n{name}:\n'
            f'{source}\n.ltorg\n.size {name},.-{name}\n')


def compile_mod(sources, *, extra_includes=(), extra_cflags=(), resident_id=0, toolchain_dir=None):
    """Compile C source file(s) with the Z30 Mod SDK into (CardPatch, packed_bytes, report)."""
    gcc, objcopy = find_toolchain(toolchain_dir)
    src_paths = [Path(s).resolve() for s in sources]
    if not src_paths:
        raise ValueError('At least one C source file is required')
    for p in src_paths:
        if not p.is_file():
            raise FileNotFoundError(f'Source file not found: {p}')

    inc_flags = [f'-I{SDK_INCLUDE}'] + [f'-I{Path(i).resolve()}' for i in extra_includes]
    all_cflags = list(CFLAGS) + list(extra_cflags) + inc_flags

    with tempfile.TemporaryDirectory(prefix='wl_mod_') as tmp:
        tmp_dir = Path(tmp)
        objs, units = [], []
        for src in [SDK_ENTRY] + src_paths:
            if src.suffix.lower() == '.py':
                for name, source in asm_functions(src).items():
                    asm = tmp_dir / f'{src.stem}_{name}.S'
                    asm.write_text(asm_file(name, source), encoding='utf-8')
                    units.append((asm, ASM_FLAGS))
            else:
                units.append((src, ASM_FLAGS if src.suffix in ('.S', '.s') else ()))
        for idx, (src, flags) in enumerate(units):
            obj = tmp_dir / f'{idx:02d}_{src.stem}.o'
            _run([gcc, *all_cflags, *flags, '-c', str(src), '-o', str(obj)])
            objs.append(str(obj))

        bases = (card.LINK_BASE,) + card.CHECK_BASES
        bins = {}
        raw_edits = {}
        meta_bytes = None
        for base in bases:
            elf = tmp_dir / f'mod_{base:08x}.elf'
            flat = tmp_dir / f'mod_{base:08x}.bin'
            edits_file = tmp_dir / f'edits_{base:08x}.bin'
            _run([
                gcc,
                '-mthumb', '-mcpu=cortex-a7',
                '-nostdlib',
                f'-T{SDK_LINKER}',
                f'-Wl,--defsym=_wl_base={base:#x}',
                '-Wl,--gc-sections',
                '-Wl,-e,_wl_mod_entry',
                *objs,
                '-lgcc',
                '-o', str(elf),
            ])
            _run([objcopy, '-O', 'binary', '-R', '.wl_edits', str(elf), str(flat)])
            raw = flat.read_bytes()
            if len(raw) % 4:
                raw += bytes((-len(raw)) % 4)
            bins[base] = raw
            _run([objcopy, '-O', 'binary', '-j', '.wl_edits', str(elf), str(edits_file)])
            raw_edits[base] = edits_file.read_bytes()
            if meta_bytes is None:
                meta_file = tmp_dir / 'wl_meta.bin'
                _run([objcopy, '-O', 'binary', '-j', '.wl_meta', str(elf), str(meta_file)])
                meta_bytes = meta_file.read_bytes()

    if not meta_bytes:
        raise ValueError('Missing WL_MOD_META(...) declaration (.wl_meta section is empty)')
    meta = card.parse_meta(meta_bytes)

    hooks = fill_hooks(bins, where=meta.mod_id or 'mod')
    if hooks and meta.min_core_api < 7:
        raise ValueError(f'{meta.mod_id}: WL_HOOK needs .min_core_api = 7')
    first, second, third = (bins[b] for b in bases)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, where=meta.mod_id or 'mod')
    if card.relocate(first, relocs, moved) != third:
        raise ValueError(f'{meta.mod_id}: relocations do not reproduce the third link')

    edits = []
    e0, e1, e2 = (raw_edits[b] for b in bases)
    if not (len(e0) == len(e1) == len(e2)) or len(e0) % EDIT_SPEC.size:
        raise ValueError(f'{meta.mod_id}: malformed .wl_edits section')
    for idx in range(0, len(e0), EDIT_SPEC.size):
        addr0, kind0, length0, _, tgt0, exp0 = EDIT_SPEC.unpack_from(e0, idx)
        addr1, kind1, length1, _, tgt1, exp1 = EDIT_SPEC.unpack_from(e1, idx)
        addr2, kind2, length2, _, tgt2, exp2 = EDIT_SPEC.unpack_from(e2, idx)
        if (addr0, kind0, length0, exp0) != (addr1, kind1, length1, exp1) or (addr0, kind0, length0, exp0) != (addr2, kind2, length2, exp2):
            raise ValueError(f'{meta.mod_id}: edit spec differs between links')
        expected = exp0[:length0]
        if kind0 == WL_EDIT_KIND_JUMP:
            r0 = assembly.jump(addr0, tgt0 & ~1, length0)
            r1 = assembly.jump(addr1, tgt1 & ~1, length1)
            r2 = assembly.jump(addr2, tgt2 & ~1, length2)
        elif kind0 == WL_EDIT_KIND_PTR32:
            if length0 != 4:
                raise ValueError(f'{meta.mod_id}: PTR32 edit must be 4 bytes')
            r0, r1, r2 = struct.pack('<I', tgt0), struct.pack('<I', tgt1), struct.pack('<I', tgt2)
        else:
            raise ValueError(f'{meta.mod_id}: unknown edit kind {kind0}')
        edit_name = f'{meta.mod_id}@{addr0:#x}'
        e_relocs = card.find_relocs(r0, r1, delta, where=edit_name)
        if card.relocate(r0, e_relocs, moved) != r2:
            raise ValueError(f'{edit_name}: edit relocations do not reproduce the third link')
        edits.append(card.CardEdit(addr0, expected, r0, e_relocs, name=edit_name))

    tail, undo_count = attach_undo(first, edits, where=meta.mod_id or 'mod')
    check_meta_scan(tail, meta_bytes, where=meta.mod_id or 'mod')

    patch = card.CardPatch(
        resident_id=resident_id,
        tail=tail,
        relocs=relocs,
        edits=edits,
        init=[0],
        link_base=card.LINK_BASE,
        meta=meta,
    )
    sites, imports = card.mod_links(patch)
    if (sites or imports) and (meta.min_core_api < 5 or not meta.required_caps & (1 << 7)):
        raise ValueError(f'{meta.mod_id}: named sites / imports need .min_core_api = 5 and '
                         'WL_CORE_FLAG_SERVICES in .required_caps (the Core "wl.stock" service)')
    texts = menu_texts(tail)
    if texts and meta.min_core_api < 6:
        raise ValueError(f'{meta.mod_id}: WL_TEXT menu strings need .min_core_api = 6 '
                         f'(an older Core would show {texts[0][0]!r} with its separators)')
    missing = sorted({ch for _, hans, hant in texts for ch in hans + hant
                      if ord(ch) >= 0x80 and ch not in card_font_chars()})
    if missing:
        raise ValueError(f'{meta.mod_id}: WL_TEXT characters the card font lacks: {"".join(missing)}')
    blob = card.pack(patch)
    report = dict(
        mod_id=meta.mod_id,
        name=meta.name,
        author=meta.author,
        version=f'{(meta.version >> 8) & 0xFF}.{meta.version & 0xFF}',
        min_core_api=meta.min_core_api,
        priority=meta.priority,
        required_caps=meta.required_caps,
        tail_bytes=len(tail),
        relocs=len(relocs),
        edits=len(edits),
        undo_records=undo_count,
        sites=[dict(name=site.name, kind=site.kind, length=site.length) for site in sites],
        imports=[dict(name=imp.name, addend=imp.addend) for imp in imports],
        pat_bytes=len(blob),
        universal=(resident_id == 0),
        texts=[list(t) for t in texts],
        hooks=[dict(site=hex(site), length=length) for site, length in hooks],
    )
    return patch, blob, report


SEP = bytes([0x1F])                 # WL_TEXT separator (wl_menu.h)


def menu_texts(tail):
    """WL_TEXT strings in a tail: (English, Simplified, Traditional), the last two
    falling back like Core (Traditional to Simplified, either to English). Byte runs
    of code or data that only happen to hold two 0x1F bytes are not strings: the
    English part must be printable ASCII and the rest printable UTF-8."""
    found = []
    for raw in tail.split(bytes(1)):
        if raw.count(SEP) != 2:
            continue
        try:
            en, hans, hant = raw.decode('utf-8').split(SEP.decode())
        except UnicodeDecodeError:
            continue
        if not en or not all(0x20 <= ord(ch) < 0x7F for ch in en):
            continue
        if any(not ch.isprintable() for ch in hans + hant):
            continue
        hans = hans or en
        found.append((en, hans, hant or hans))
    return found


_FONT_CHARS = None


def card_font_chars():
    """Characters of the unified CJK font card resident builds carry (menu/cjk_fonts.py)."""
    global _FONT_CHARS
    if _FONT_CHARS is None:
        from z30_extensions.platform.fonts import extra_glyphs
        _FONT_CHARS = frozenset(extra_glyphs('unified'))
    return _FONT_CHARS


# Core capability bits (wl_sdk.h WL_CORE_FLAG_*) and what a card build needs to offer them.
CAPS = {
    1 << 0: ('CFG', 'the WL.CFG store of the menu framework (card builds with the Extensions menu)'),
    1 << 1: ('TICK_BUS', None), 1 << 3: ('PTP_EXT', None), 1 << 5: ('JPEG_PRE', None),
    1 << 6: ('LEASE', None), 1 << 7: ('SERVICES', None),
    1 << 2: ('OVERLAY', 'the ready banner (on unless the build turns it off)'),
    1 << 8: ('DRAW', 'the ready banner (on unless the build turns it off)'),
    1 << 9: ('MENU', 'the menu framework (Extensions > Mods)'),
}


def cap_names(bits):
    names = [CAPS[bit][0] for bit in sorted(CAPS) if bits & bit]
    unknown = bits & ~sum(CAPS)
    return names + ([f'unknown {unknown:#x}'] if unknown else [])


def load_any(sources, **options):
    """(CardPatch, blob, file name) from C sources or one .PAT file."""
    sources = [Path(s) for s in sources]
    if len(sources) == 1 and sources[0].suffix.lower() == '.pat':
        blob = sources[0].read_bytes()
        return card.parse(blob), blob, sources[0].name.upper()
    patch, blob, _ = compile_mod(sources, **options)
    from z30_extensions import mod_set
    return patch, blob, mod_set.short_name(sources[0].stem)


def check(patch, blob, file_name, kit=None):
    """(lines to print, problems) for one mod; KIT: a built kit folder to check it against."""
    from z30_extensions import mod_set, restore_check
    from z30_extensions.features.card import core_api
    meta, lines, problems = patch.meta, [], []
    if meta is None:
        return [f'{file_name}: no META'], [f'{file_name} has no WL_MOD_META (not built with tools/build_mod.py)']
    lines += [f'{file_name}: {meta.name or "(no name)"} v{meta.version >> 8}.{meta.version & 0xFF}',
              f'  mod_id        {meta.mod_id}',
              f'  author        {meta.author or "-"}',
              f'  min_core_api  {meta.min_core_api}',
              f'  priority      {meta.priority}',
              f'  required_caps {meta.required_caps:#x} ({", ".join(cap_names(meta.required_caps)) or "none"})',
              f'  size          {len(patch.tail)} B tail, {len(patch.relocs)} relocations, {len(blob)} B file',
              f'  edits         {len(patch.edits)}']
    for e in patch.edits:
        lines.append(f'    {e.address:#010x} {len(e.expected):2} B  stock {e.expected.hex()}  {e.name}'.rstrip())
    sites, imports = card.mod_links(patch)
    lines.append(f'  sites         {len(sites)}')
    lines += [f'    {site.name} {site.length:2} B  {site.kind}' for site in sites]
    lines.append(f'  imports       {len(imports)}')
    lines += [f'    {imp.name}' + (f' {imp.addend:+d}' if imp.addend else '') for imp in imports]
    texts = menu_texts(patch.tail)
    if texts:
        lines.append(f'  texts         {len(texts)} WL_TEXT (Chinese menu text, Core API v6)')
    if sites or imports:
        from z30_extensions.platform import profile as camera_profile
        body = camera_profile.get()
        exports = {name: (body.export(name)[0], len(body.export(name)[1])) for name in body.exports}
        problems += [f'{body.model} {body.firmware}: {p}' for p in card.link_problems(patch, exports)]
    if patch.resident_id:
        problems.append(f'built for one resident loader ({patch.resident_id:#010x}); mods must be universal')
    if meta.min_core_api > core_api.API_VERSION:
        problems.append(f'needs Core API v{meta.min_core_api}; this program builds v{core_api.API_VERSION}')
    unknown = meta.required_caps & ~sum(CAPS)
    if unknown:
        problems.append(f'requires capabilities no Core offers: {unknown:#x}')
    needs = sorted({CAPS[bit][1] for bit in CAPS if meta.required_caps & bit and CAPS[bit][1]})
    lines += [f'  needs a build with {need}' for need in needs]
    if kit is not None:
        kit = Path(kit)
        report = json.loads((kit / card.REPORT_NAME).read_text(encoding='utf-8'))
        core = report.get('card_patch', {}).get('core_api')
        if core is None:
            problems.append(f'{kit / card.REPORT_NAME} records no Core API: the kit has no Core, or was built '
                            'before Core was recorded there (rebuild it with --core-api or --mod)')
        else:
            lines.append(f'  kit           Core API v{core["api_version"]}, caps {core["flags"]:#x} '
                         f'({", ".join(cap_names(core["flags"]))})')
            this = mod_set.ModFile(file_name, blob, meta, 'checked')
            others = [mod_set.ModFile(name, data, card.parse(data).meta, 'kit')
                      for name, data in restore_check.kit_mods(kit) if name != file_name]
            edits = card.parse((kit / card.PATCH_PATH).read_bytes()).edits
            try:
                mod_set.check([this] + others, core, edits)
            except ValueError as error:
                problems += str(error).split('; ')
            lines.append(f'  checked with  WL.PATCH ({len(edits)} edits) and {len(others)} other mod(s) of MODS.LST')
    return lines, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('sources', nargs='+', type=Path,
                        help='C / .S source file(s) of the mod, and .py files whose mod_asm() returns '
                             'assembly functions (--check: or one .PAT)')
    parser.add_argument('-o', '--out', type=Path, help='Output .PAT file path (required unless --check)')
    parser.add_argument('-I', '--include', action='append', default=[], help='Extra include directory')
    parser.add_argument('--toolchain', type=Path, default=None, help='Path to arm-none-eabi bin directory')
    parser.add_argument('--resident-id', type=lambda s: int(s, 0), default=0,
                        help='Target resident ID (default 0 = universal v2.4+)')
    parser.add_argument('--check', action='store_true', help='show META and edits and check compatibility')
    parser.add_argument('--kit', type=Path, help='with --check: a built kit folder to check the mod against')
    args = parser.parse_args(argv)
    if not args.check and not args.out:
        parser.error('--out is required unless --check')
    if args.kit and not args.check:
        parser.error('--kit needs --check')
    options = dict(extra_includes=args.include, resident_id=args.resident_id, toolchain_dir=args.toolchain)
    try:
        if args.check:
            patch, blob, file_name = load_any(args.sources, **options)
            lines, problems = check(patch, blob, file_name, args.kit)
            print('\n'.join(lines))
            print('\n'.join(f'PROBLEM: {p}' for p in problems) if problems else 'OK')
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_bytes(blob)
            return 1 if problems else 0
        _, blob, report = compile_mod(args.sources, **options)
    except (ValueError, OSError, RuntimeError) as error:
        parser.exit(2, f'build_mod: {error}\n')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(blob)
    print(
        f"Built {args.out}: {report['mod_id']} v{report['version']} "
        f"(tail={report['tail_bytes']} B, relocs={report['relocs']}, pat={report['pat_bytes']} B)"
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
