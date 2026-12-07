"""Compile a Wonder Lantern Z30 C Mod into a relocatable universal .PAT file.

Usage:
    python tools/build_mod.py mods/demo/demo.c --out output/mods/DEMO.PAT
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import card  # noqa: E402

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
        meta_bytes = None
        for base in bases:
            elf = tmp_dir / f'mod_{base:08x}.elf'
            flat = tmp_dir / f'mod_{base:08x}.bin'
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
            _run([objcopy, '-O', 'binary', str(elf), str(flat)])
            raw = flat.read_bytes()
            if len(raw) % 4:
                raw += bytes((-len(raw)) % 4)
            bins[base] = raw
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

    patch = card.CardPatch(
        resident_id=resident_id,
        tail=first,
        relocs=relocs,
        edits=[],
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
        tail_bytes=len(first),
        relocs=len(relocs),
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
