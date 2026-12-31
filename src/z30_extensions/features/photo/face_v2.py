# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Built-in FaceNetV2 (v2_9m + chooser + eye_e16) & BirdNet (b7m + be24) detector for card WL.PATCH.

Both detectors share one private 4-byte hook cell, one 226 KB QNN arena, one eye arena,
and one low-priority WLFFUSE RTOS task. Zero 4-16 MiB USB pool and zero 2 MiB shots buffer.
Controlled independently by:
  - Extensions > Photo > AI face & eye (OFF / ON, default ON, Z30/WL.CFG tag WLF2)
  - Photo Shooting Menu / Extensions > Focus & display > AI bird AF (OFF / Animal+Bird / Bird only, WLB2)
"""

import glob
import os
import sys
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

from ...assembly import assemble, constant as c, jump
from ..modules import dsp_hook

ROOT = Path(__file__).resolve().parents[4]
MODULE = ROOT / 'research' / 'detect' / 'modules' / 'face_v2_builtin'
FACE_RUNS = ROOT / 'research' / 'detect' / 'face' / 'runs'
BIRD_RUNS = ROOT / 'research' / 'detect' / 'bird' / 'runs'
DEFAULT_MODELS = (
    FACE_RUNS / 'v2_9m' / 'face.qnn',
    FACE_RUNS / 'v2_9m' / 'fusion.bin',
    FACE_RUNS / 'v2_9m' / 'chooser.bin',
    FACE_RUNS / 'eye_e16' / 'eye.qnn',
)
DEFAULT_BIRD_MODELS = (
    BIRD_RUNS / 'b7m' / 'bird.qnn',
    BIRD_RUNS / 'be24' / 'bird_eye.qnn',
)
STUB_SIZE = 96
LOAD_SIZE = 32


def _find_tool_dirs():
    dirs = []
    if shutil.which('sh') is None and os.name == 'nt':
        git_bin = Path(r'C:\Program Files\Git\bin')
        if (git_bin / 'sh.exe').is_file():
            dirs.append(str(git_bin))
    if shutil.which('arm-none-eabi-gcc') is None:
        suffix = '.exe' if os.name == 'nt' else ''
        candidates = []
        env_dir = os.environ.get('ARM_NONE_EABI_BIN')
        if env_dir:
            candidates.append(Path(env_dir))
        if os.name == 'nt':
            home = Path.home()
            for pat in (
                str(home / 'tools' / 'arm-gnu-toolchain*' / 'bin'),
                r'C:\Program Files*\Arm GNU Toolchain*\*\bin',
                r'C:\Program Files*\GNU Arm Embedded Toolchain*\*\bin',
            ):
                candidates.extend(Path(p) for p in sorted(glob.glob(pat), reverse=True))
        for d in candidates:
            if (d / f'arm-none-eabi-gcc{suffix}').is_file():
                dirs.append(str(d))
                break
        else:
            raise FileNotFoundError('arm-none-eabi-gcc not found. Install Arm GNU Toolchain or set ARM_NONE_EABI_BIN.')
    return dirs


def _build_env():
    env = os.environ.copy()
    extra = _find_tool_dirs()
    if extra:
        env['PATH'] = os.pathsep.join(extra + [env.get('PATH', '')])
    for tool in ('sh', 'arm-none-eabi-readelf', 'arm-none-eabi-objcopy'):
        if not shutil.which(tool, path=env.get('PATH')):
            raise FileNotFoundError(f'{tool} not found. Install a POSIX shell and Arm GNU Toolchain.')
    return env


def _compact_models(flow):
    root = BIRD_RUNS.parent / 'runs_v2/local01/full'
    main = BIRD_RUNS.parent / 'runs_v2/kd01/guard/bird.qnn' if flow else root / 'b7m_320/bird.qnn'
    return main, root / 'be24/bird_eye.qnn'


def check_presets(presets):
    """These optional models and the build tools are not distributed with the normal kit."""
    selected = [presets] if isinstance(presets, str) else presets
    variant = os.environ.get('WL_BIRD_320')
    bird = _compact_models(variant == 'flow') if variant in ('1', 'targeted', 'flow') else DEFAULT_BIRD_MODELS
    for name, models in (('face-v2', DEFAULT_MODELS), ('bird-v1', bird)):
        if name not in selected:
            continue
        missing = [str(p.relative_to(ROOT)) for p in models if not p.is_file()]
        if missing:
            raise ValueError(
                f'{name} requires separately exported models ({", ".join(missing)}), '
                'a POSIX shell and Arm GNU Toolchain. Omit this preset for a standard build.'
            )
        try:
            _build_env()
        except FileNotFoundError as error:
            raise ValueError(f'{name}: {error}') from error


def build_blob(*flags):
    """Compile research/detect/modules/face_v2_builtin/build.sh into PIC flat bytes."""
    env = _build_env()
    sh_exe = shutil.which('sh', path=env.get('PATH'))
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / 'face_v2_builtin.bin'
        subprocess.run(
            [sh_exe, str(MODULE / 'build.sh'), str(out), *flags], check=True, env=env, stdout=subprocess.DEVNULL
        )
        return out.read_bytes()


def _load_cell(cell):
    return f'{c("r12", cell)} ldr.w r12, [r12];'


def _stub(plan, site, stock, source, name):
    if plan.image.read(site, len(stock)) != stock:
        raise ValueError(f'Unexpected stock bytes at the {name} site')
    code = plan.alloc(bytes(STUB_SIZE))
    raw = assemble(source, code, STUB_SIZE)
    plan.put(code, raw)
    plan.edit(site, jump(site, code, len(stock)), name, expected=stock)
    return code


def _install_hooks(plan, cell):
    if plan.image.words(((dsp_hook.EYES + 4 + 4) & ~3) + 0x304, 1) != (dsp_hook.EYES_LITERAL,):
        raise ValueError('Unexpected literal at the eye check')
    load = _load_cell(cell)
    send_src = f"""
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {load}
        cmp.w r12, #0; beq skip;
        movs r3, #0;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push {{r4, r5, r6, lr}};
        mov r5, r2;
        mov r6, r1;
        mov r4, r0;
        lsls r0, r0, #18;
        ldr.w pc, ={dsp_hook.SEND_RETURN | 1};
    """
    reply_src = f"""
        str r0, [r4, #0xC];
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {load}
        cmp.w r12, #0; beq skip;
        ldr r0, [r4, #4]; ldr r1, [r4, #8]; ldr r2, [r4, #0xC];
        movs r3, #1;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        movw r1, #{dsp_hook.ACK & 0xFFFF}; movt r1, #{dsp_hook.ACK >> 16};
        movs r0, #4;
        ldr.w pc, ={dsp_hook.REPLY_RETURN | 1};
    """
    publish_src = f"""
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {load}
        cmp.w r12, #0; beq skip;
        movs r1, #0;
        movs r2, #0;
        movs r3, #2;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push {{r4, lr}};
        ldr r1, [r0, #4];
        sub sp, #0x38;
        mov r4, r0;
        ldr.w pc, ={dsp_hook.PUBLISH_RETURN | 1};
    """
    eyes_src = f"""
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {load}
        cmp.w r12, #0; beq skip;
        movs r1, #0;
        movs r2, #0;
        movs r3, #3;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push.w {{r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11, lr}};
        movw r4, #{dsp_hook.EYES_LITERAL & 0xFFFF}; movt r4, #{dsp_hook.EYES_LITERAL >> 16};
        mov r7, r0;
        ldr.w r0, [r0, #0x18C];
        ldr.w pc, ={dsp_hook.EYES_RETURN | 1};
    """
    return dict(
        send_site=hex(dsp_hook.SEND),
        send_code=hex(_stub(plan, dsp_hook.SEND, dsp_hook.SEND_STOCK, send_src, 'face-v2-send-hook')),
        reply_site=hex(dsp_hook.REPLY),
        reply_code=hex(_stub(plan, dsp_hook.REPLY, dsp_hook.REPLY_STOCK, reply_src, 'face-v2-reply-hook')),
        publish_site=hex(dsp_hook.PUBLISH),
        publish_code=hex(_stub(plan, dsp_hook.PUBLISH, dsp_hook.PUBLISH_STOCK, publish_src, 'face-v2-publish-hook')),
        eyes_site=hex(dsp_hook.EYES),
        eyes_code=hex(_stub(plan, dsp_hook.EYES, dsp_hook.EYES_STOCK, eyes_src, 'face-v2-eyes-hook')),
        cell=hex(cell),
    )


def _read_blobs(paths, expected_len, label):
    out = []
    for p in paths:
        path = Path(p)
        if not path.is_file():
            raise FileNotFoundError(f'{label} model missing: {path}')
        out.append(path.read_bytes())
    if len(out) != expected_len:
        raise ValueError(f'{label} expects {expected_len} model blobs, got {len(out)}')
    return out


def add(
    plan,
    face=True,
    bird=False,
    models=DEFAULT_MODELS,
    bird_models=DEFAULT_BIRD_MODELS,
    blob=None,
    *,
    bird_every=4,
    bird_hybrid=False,
):
    """Add built-in FaceNetV2 and/or BirdNet+BirdEyeNet to a card WL.PATCH plan."""
    if not plan.card:
        raise ValueError('face-v2 / bird-v1 are only available in card builds')
    if not (face or bird):
        raise ValueError('At least one of face or bird must be enabled')
    if type(bird_every) is not int or bird_every not in (1, 2, 4):
        raise ValueError('bird_every must be 1, 2 or 4 detection cycles')
    if bird_every != 4 and (not bird or blob is not None):
        raise ValueError('A custom bird interval requires compiling the built-in bird module')
    if bird_hybrid and (face or not bird or bird_every != 1 or os.environ.get('WL_BIRD_320') != 'flow'):
        raise ValueError('Hybrid tracking requires bird-only Flow with a one-cycle interval')

    face_choice = getattr(plan, 'facev2_choice', None) if face else None
    if face and face_choice is None:
        raise ValueError('face-v2 requires the face_v2_ui menu page')
    bird_choice = getattr(plan, 'birdv1_choice', None) if bird else None
    if bird and bird_choice is None:
        raise ValueError('bird-v1 requires the bird_v1_ui menu page')

    external_blob = blob is not None
    face_bytes = _read_blobs(models, 4, 'face-v2') if face else None
    flow = bird and os.environ.get('WL_BIRD_320') == 'flow'
    compact = bird and os.environ.get('WL_BIRD_320') == '1'
    targeted = flow or (bird and os.environ.get('WL_BIRD_320') == 'targeted')
    compact = compact or targeted
    flags = ['-DBIRD_320'] if compact else []
    if bird_hybrid:
        flags.append('-DBIRD_HYBRID')
    if bird and bird_every != 4:
        flags.append(f'-DBIRD_EVERY_DEFAULT={bird_every}')
    if targeted:
        flags.append('-DBIRD_TARGETED')
    if compact:
        if blob is not None or bird_models != DEFAULT_BIRD_MODELS:
            raise ValueError('WL_BIRD_320 requires the matching local01 model pair and module')
        if flow:
            flags.extend(
                '-DBIRD_BODY -DBIRD_PROTECT_LARGE -DQNN_UNROLL -DBIRD_ONE -DBIRD_P2 '
                '-DBIRD_RANK -DQNN_FIRST_PAIR -DBIRD_KD -DBIRD_KD_GUARD -DBIRD_FIELD '
                '-DBIRD_WIDE -DBIRD_FLOW'.split()
            )
            with tempfile.TemporaryDirectory() as tmp:
                headers = [sys.executable, 'flow_headers.py', tmp]
                if bird_hybrid:
                    headers.append('--hybrid')
                subprocess.run(headers, cwd=BIRD_RUNS.parent, check=True)
                blob = build_blob(*flags, '-I' + Path(tmp).as_posix())
        bird_bytes = _read_blobs(_compact_models(flow), 2, 'bird-320')
    else:
        bird_bytes = _read_blobs(bird_models, 2, 'bird-v1') if bird else None
    code = blob if blob is not None else build_blob(*flags)

    plan.alloc(bytes((-plan.address) % 4))
    # Flow keeps the selected profile, completion count, AF, history and
    # candidate count in the five words after the existing function cell.
    # Hybrid builds replace AF and history with local and refresh counts.
    # Combined builds also expose face completion count and last main pass in us.
    cell = plan.alloc(bytes((32 if face else 24) if flow else 4))
    plan.features['qnn_profile'] = 'external' if external_blob else (os.environ.get('WL_QNN_PROFILE') or 'pipe')
    if flow and face:
        plan.features['face_monitor'] = hex(cell + 24)
    if flow:
        plan.features['bird_monitor'] = hex(cell + 4)
    hooks = _install_hooks(plan, cell)

    plan.alloc(bytes((-plan.address) % 8))
    code_addr = plan.alloc(code)

    face_addrs = [0, 0, 0, 0]
    if face_bytes is not None:
        for i, piece in enumerate(face_bytes):
            plan.alloc(bytes((-plan.address) % 32))
            face_addrs[i] = plan.alloc(piece)

    bird_addrs = [0, 0]
    if bird_bytes is not None:
        for i, piece in enumerate(bird_bytes):
            plan.alloc(bytes((-plan.address) % 32))
            bird_addrs[i] = plan.alloc(piece)

    plan.alloc(bytes((-plan.address) % 4))
    cfg = plan.alloc(
        struct.pack(
            '<9I',
            cell,
            (face_choice | 1) if face else 0,
            *face_addrs,
            (bird_choice | 1) if bird else 0,
            *bird_addrs,
        )
    )
    start = plan.alloc(bytes(LOAD_SIZE))
    plan.put(
        start,
        assemble(
            f"""
        push {{r4, lr}};
        {c('r0', cfg)}
        {c('r12', code_addr | 1)}
        blx r12;
        pop {{r4, pc}};
    """,
            start,
            LOAD_SIZE,
        ),
    )
    plan.on_load(start)

    if face:
        plan.features['face_v2'] = dict(
            model='v2_9m + chooser + eye_e16',
            every_default=4,
            eye_max=1,
            code=hex(code_addr),
            code_bytes=len(code),
            data_bytes=[len(b) for b in face_bytes],
            cfg=hex(cfg),
            on_load=hex(start),
            choice_fn=hex(face_choice | 1),
            hooks=hooks,
        )
    if bird:
        plan.features['bird_v1'] = dict(
            model='KD + contextual rank + AF/history + be24'
            if flow
            else 'b7m_320 + be24 (targeted)'
            if targeted
            else 'b7m_320 + be24'
            if compact
            else 'b7m + be24',
            every_default=bird_every,
            sure_default=2,
            code=hex(code_addr),
            code_bytes=len(code),
            data_bytes=[len(b) for b in bird_bytes],
            cfg=hex(cfg),
            on_load=hex(start),
            choice_fn=hex(bird_choice | 1),
            hooks=hooks,
        )
    if bird_hybrid:
        plan.features['bird_v1']['hybrid'] = dict(profile=2, refresh_steps=6, max_age=3)
    return hooks
