# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""C part of the card Core runtime (Phase 3), compiled with arm-none-eabi-gcc.

core_rt.c is compiled once per set of -D constants and linked at the exact tail
address Core allocates for it, separately for every card link base. Calls to the
stock firmware use absolute addresses (constants), calls inside the runtime are
PC-relative, and the tables shared with Core's assembly are linker symbols, so the
three card links differ only by ABS32/MOVT words that card.find_relocs() recovers.
"""
import glob
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / 'core_rt.c'
LINKER = HERE / 'core_rt.ld'
SDK_INCLUDE = Path(__file__).resolve().parents[5] / 'sdk' / 'include'

CFLAGS = (
    '-mthumb', '-mcpu=cortex-a7', '-Os', '-ffreestanding', '-fno-builtin', '-fno-common',
    '-fomit-frame-pointer', '-fno-tree-loop-distribute-patterns', '-fno-jump-tables',
    '-Wall', '-Wextra', '-Werror',
)
EXPORTS = (
    'core_register_tick', 'core_register_overlay', 'core_register_jpeg', 'core_ptp_register',
    'core_drop_owner', 'core_seal',
    'core_tick_dispatch', 'core_overlay_dispatch', 'core_ptp_dispatch',
    'core_ptp_mod_lookup', 'core_ptp_mod_file', 'core_ptp_mod_idle',
    'core_load_mods', 'core_init',
    'core_jpeg_dispatch', 'core_pool_event', 'core_get_service', 'core_hook_add', 'core_hook_dispatch', 'core_service_add',
    'core_lease_create', 'core_lease_acquire', 'core_lease_release', 'core_lease_free',
    'core_lease_drop_owner', 'core_mod_check',
)
# Present when the build has the Mods page (RT_HAS_MENU).
MENU_EXPORTS = ('core_menu_register', 'core_mods_open', 'core_mods_list_action',
                'core_mods_detail_action', 'core_mods_text', 'core_mods_step', 'core_mods_count')
ALIGN = 8

_objects = {}


def find_toolchain(toolchain_dir=None):
    """Return (gcc, objcopy, nm) paths for arm-none-eabi, or raise FileNotFoundError."""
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
        tools = [d / f'arm-none-eabi-{name}{suffix}' for name in ('gcc', 'objcopy', 'nm')]
        if all(t.is_file() for t in tools):
            return tuple(str(t) for t in tools)
    raise FileNotFoundError(
        'arm-none-eabi-gcc not found (needed for core_api builds). Install the Arm GNU '
        'Toolchain or set ARM_NONE_EABI_BIN.')


def _run(cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'Command failed: {" ".join(cmd)}\n{(proc.stderr or proc.stdout).strip()}')
    return proc.stdout


def _object(defines, tmp):
    gcc, _, _ = find_toolchain()
    flags = [f'-D{k}={v:#x}' if isinstance(v, int) else f'-D{k}={v}' for k, v in sorted(defines.items())]
    key = hashlib.sha256((SOURCE.read_bytes().hex() + ' '.join(flags)).encode()).hexdigest()
    if key not in _objects:
        obj = Path(tmp) / 'core_rt.o'
        _run([gcc, *CFLAGS, f'-I{SDK_INCLUDE}', *flags, '-c', str(SOURCE), '-o', str(obj)])
        _objects[key] = obj.read_bytes()
    path = Path(tmp) / f'{key[:16]}.o'
    path.write_bytes(_objects[key])
    return path


def link(address, defines, symbols):
    """Link the runtime at `address`. Returns (image bytes, {export: thumb address})."""
    gcc, objcopy, nm = find_toolchain()
    with tempfile.TemporaryDirectory(prefix='wl_core_rt_') as tmp:
        obj = _object(defines, tmp)
        elf, flat = Path(tmp) / 'core_rt.elf', Path(tmp) / 'core_rt.bin'
        # ld's Cortex-A8 erratum veneers (on by default for ARMv7-A) appear when a branch happens
        # to cross a 4 KiB page, so the size would depend on the address; the camera has Cortex-A7.
        _run([gcc, '-mthumb', '-mcpu=cortex-a7', '-nostdlib', '-Wl,--no-fix-cortex-a8', f'-T{LINKER}',
              f'-Wl,--defsym=_rt_base={address:#x}',
              *(f'-Wl,--defsym={name}={value:#x}' for name, value in sorted(symbols.items())),
              str(obj), '-lgcc', '-o', str(elf)])
        _run([objcopy, '-O', 'binary', str(elf), str(flat)])
        image = flat.read_bytes()
        table = {}
        for line in _run([nm, str(elf)]).splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2] in EXPORTS + MENU_EXPORTS and parts[1] in 'Tt':
                table[parts[2]] = int(parts[0], 16) | 1
    missing = set(EXPORTS + (MENU_EXPORTS if defines.get('RT_HAS_MENU') else ())) - set(table)
    if missing:
        raise ValueError(f'core_rt: missing exports {sorted(missing)}')
    return image + bytes((-len(image)) % 4), table


def add(plan, defines, symbols):
    """Allocate and link the runtime into the plan tail. Returns {export: thumb address}."""
    probe, _ = link(0x20000000, defines, {k: 0x20000000 for k in symbols})
    plan.alloc(bytes((-plan.address) % ALIGN))
    address = plan.alloc(bytes(len(probe)))
    image, table = link(address, defines, symbols)
    if len(image) != len(probe):
        raise ValueError('core_rt: image size depends on its address')
    plan.put(address, image)
    return address, len(image), table
