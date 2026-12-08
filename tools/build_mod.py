"""Compile a Wonder Lantern Z30 C Mod into a relocatable universal .PAT file.

Usage:
    python tools/build_mod.py mods/demo/demo.c --out output/mods/DEMO.PAT
"""
import argparse
import glob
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
        objs = []
        for idx, src in enumerate([SDK_ENTRY] + src_paths):
            obj = tmp_dir / f'{idx:02d}_{src.stem}.o'
            _run([gcc, *all_cflags, '-c', str(src), '-o', str(obj)])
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
        pat_bytes=len(blob),
        universal=(resident_id == 0),
    )
    return patch, blob, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', nargs='+', type=Path, help='C source file(s) of the mod')
    parser.add_argument('-o', '--out', type=Path, required=True, help='Output .PAT file path')
    parser.add_argument('-I', '--include', action='append', default=[], help='Extra include directory')
    parser.add_argument('--toolchain', type=Path, default=None, help='Path to arm-none-eabi bin directory')
    parser.add_argument('--resident-id', type=lambda s: int(s, 0), default=0,
                        help='Target resident ID (default 0 = universal v2.4+)')
    args = parser.parse_args()

    _, blob, report = compile_mod(
        args.sources,
        extra_includes=args.include,
        resident_id=args.resident_id,
        toolchain_dir=args.toolchain,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(blob)
    print(
        f"Built {args.out}: {report['mod_id']} v{report['version']} "
        f"(tail={report['tail_bytes']} B, relocs={report['relocs']}, pat={report['pat_bytes']} B)"
    )


if __name__ == '__main__':
    main()
