# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Movie slow-shutter P0 probe: watch the sensor timing state over USB (ReadMem 0x9FF1).

Read-only. Needs the resident loader and `Z30/WL.DEV` on the card (developer
operations); no card patch or firmware change. See
docs/movie-slow-shutter-research.md for the addresses and the native logic.

What it reads, every poll:
  * the pending timing message 0xC239BBC0 (0x3C bytes) that the sensor task
    hands to the native handler 0x10117C30 on event bit 0x10;
  * the applied sensor request 0xC18E4EBC: drive type, Tv, frame-rate setting,
    policy, frame line count and line length;
and prints the measured frame period (the native 0x1013ED5E formula) next to
the period the native Tv->frame-rate logic 0x1013EE1E would choose.

Usage (Windows, camera on USB in MTP/PTP mode):
  python tools/slow_shutter_probe.py snap
  python tools/slow_shutter_probe.py follow --seconds 0 --out build/research/slow-p0.jsonl   # 0 = until Ctrl+C
  python tools/slow_shutter_probe.py selfcheck --source Z_30_0120.bin                         # offline anchor check

P1 (a WL.PATCH from tools/build_slow_preview.py on the card; the hook is off until set):
  python tools/slow_shutter_probe.py p1-status
  python tools/slow_shutter_probe.py p1-set 1/8          # off, 1/15, 1/8, 1/4 or a Tv in 1/192 EV
  python tools/slow_shutter_probe.py p1-set 1/8 --record on   # P2: keep it while recording, repeat frames
  python tools/slow_shutter_probe.py p1-log --out build/research/slow-p1-log.json
  python tools/slow_shutter_probe.py p2-count --out build/research/slow-p2-count.json   # frame upload counter
  python tools/slow_shutter_probe.py p2-samples --out build/research/slow-p2-samples.json   # per-upload queue samples
"""
import argparse
import json
import math
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

OPCODE = 0x9FF1
OK = 0x2001

MESSAGE = 0xC239BBC0          # 0xC239BBBC + 4, passed to 0x10117C30 by 0x100F0016
MESSAGE_BYTES = 0x3C
REQUEST = 0xC18E4EBC          # sensor request / state, argument of 0x1013F0E2, 0x1013ED5E
REQUEST_BYTES = 0xC0
EVENTS = 0xC239BDB0           # sensor task event object (registration 0x100F0AE0)

TYPE_NAMES = {6: '4K', 7: '1080p', 8: '1080p120', 9: 'photo LV', 12: 'long exposure'}
SETTING_NAMES = {0: '120p', 1: '100p', 2: '60p', 3: '50p', 4: '30p', 5: '25p', 6: '24p'}
# 0x1013EE1E, policy 0: Tv (192/EV) at or above this keeps the stock rate (1/frame rate).
THRESHOLDS = (0x52E, 0x4FB, 0x46E, 0x43B, 0x3AE, 0x37B, 0x370)
STOCK_MILLI_FPS = {6: {4: 29970, 5: 25000, 6: 24000},
                   7: {2: 59940, 3: 50000, 4: 29970, 5: 25000, 6: 24000}}
CLOCK = 72_000_000            # sensor clock (0x1013ED5E divides by 72 for microseconds)
SLOW_STEP_TICKS = 0x125430    # 0x1013EDE6 rounds the exposure up to 1/60 s of clock ticks
FIXED_TICKS = {7493: 0x92A180, 3746: 0x1254300}   # 0x1013FC30 / 0x1013F1F8 special cases


def decode_message(raw):
    unit, = struct.unpack_from('<H', raw, 8)
    tv, = struct.unpack_from('<i', raw, 0xC)
    return dict(tv_unit=unit, tv=tv, setting=raw[0x24], policy=raw[0x38])


def decode_request(raw):
    unit, = struct.unpack_from('<H', raw, 0x10)
    tv, = struct.unpack_from('<i', raw, 0x14)
    count, = struct.unpack_from('<I', raw, 0xA0)
    line, = struct.unpack_from('<H', raw, 0xA8)
    return dict(type=raw[0], tv_unit=unit, tv=tv, setting=raw[0x5F], policy=raw[0x60],
                line_count=count, line_length=line, period_us=measured_period_us(count, line))


def measured_period_us(count, line):
    """0x1013ED5E: 32-bit product of the line count and length, divided by 72."""
    return (count * line & 0xFFFFFFFF) // 72


def tv192(unit, tv):
    """Tv in 1/192 EV (what 0x101DC18C converts to); None when the pair is not valid."""
    if unit <= 0 or unit >= 0x8000:
        return None
    return tv * 192 // unit


def exposure_seconds(unit, tv):
    value = tv192(unit, tv)
    return None if value is None else 2.0 ** (-value / 192)


def native_milli_fps(drive_type, setting, policy, unit, tv):
    """Model of 0x1013EE1E for movie types 6/7; None where the model does not apply."""
    stock = STOCK_MILLI_FPS.get(drive_type, {}).get(setting)
    if not stock:
        return None
    if policy:
        return {2: 7493, 3: 3746}.get(policy, 14985)
    value = tv192(unit, tv)
    if value is None:
        return stock
    if value >= (THRESHOLDS[setting] if setting < len(THRESHOLDS) else 0):
        return stock
    if value >= 0x46E:
        return 59940
    if value >= 0x3AE:
        return 29970
    if value >= 0x2EE:
        return 14985
    if value > 0x22C:
        return 7493
    if value > 0x16C:
        return 3746
    ticks = math.ceil(exposure_seconds(unit, tv) * CLOCK / SLOW_STEP_TICKS) * SLOW_STEP_TICKS
    return CLOCK * 1000 // ticks


def native_period_us(milli_fps):
    if milli_fps is None:
        return None
    if milli_fps in FIXED_TICKS:
        return FIXED_TICKS[milli_fps] * 1_000_000 // CLOCK
    if milli_fps == 24000:
        return 41708   # the native code says 24000, the camera measures 23.976p (41704-41718 us)
    return 1_000_000_000 // milli_fps


def describe(state):
    message, request = state['message'], state['request']
    exposure = exposure_seconds(request['tv_unit'], request['tv'])
    shutter = f'1/{1 / exposure:.1f}' if exposure and exposure < 1 else (f'{exposure:.2f}s' if exposure else '?')
    predicted = state.get('predicted_period_us')
    return (f"type {request['type']}({TYPE_NAMES.get(request['type'], '?')}) "
            f"set {request['setting']}({SETTING_NAMES.get(request['setting'], '?')}) "
            f"policy {request['policy']}  Tv {request['tv']}/{request['tv_unit']} ({shutter})  "
            f"period {request['period_us']} us"
            + (f' (native model {predicted} us)' if predicted is not None else '')
            + f"  | msg Tv {message['tv']}/{message['tv_unit']} set {message['setting']} policy {message['policy']}")


class Probe:
    def __init__(self):
        from ptp_wpd import Camera
        self.camera = Camera()

    def read(self, address, length):
        code, data = self.camera.run(OPCODE, [address, length])
        if code != OK or data is None or len(data) != length:
            raise SystemExit(f'ReadMem({address:#x}, {length}) answered {code:#06x} '
                             '(is Z30/WL.DEV on the card?)')
        return data

    def state(self):
        message_raw = self.read(MESSAGE, MESSAGE_BYTES)
        request_raw = self.read(REQUEST, REQUEST_BYTES)
        request = decode_request(request_raw)
        milli = native_milli_fps(request['type'], request['setting'], request['policy'],
                                 request['tv_unit'], request['tv'])
        return dict(message=decode_message(message_raw), request=request,
                    predicted_period_us=native_period_us(milli),
                    message_raw=message_raw.hex(), request_raw=request_raw.hex())


POKE = 0x9FF8
POKE_READ = 0xFFFFFFFF


class P1:
    """The slow_preview state block, found from the jump the card patch wrote at the hook site."""
    def __init__(self, probe):
        from z30_extensions.features.research import slow_preview as sp
        self.sp, self.probe = sp, probe
        site = probe.read(sp.SITE, len(sp.STOCK))
        if site == sp.STOCK:
            raise SystemExit('The timing dispatch is stock: no slow_preview WL.PATCH loaded')
        if site[:6] != bytes.fromhex('dff804f000bf'):
            raise SystemExit(f'Unexpected bytes at {sp.SITE:#x}: {site.hex()}')
        code = struct.unpack_from('<I', site, 6)[0] & ~1
        self.state = code - sp.STATE_BYTES
        magic = struct.unpack('<I', probe.read(self.state, 4))[0]
        if magic != sp.MAGIC:
            raise SystemExit(f'No slow_preview state at {self.state:#x} (magic {magic:#x})')

    def words(self):
        return struct.unpack('<8I', self.probe.read(self.state, 32))

    def set_choice(self, tv, offset=None):
        offset = self.sp.CHOICE if offset is None else offset
        code, data = self.probe.camera.run(POKE, [self.state + offset, tv])
        if code != OK:
            raise SystemExit(f'Poke32 answered {code:#06x} (is Z30/WL.DEV on the card?)')
        return struct.unpack('<I', data)[0]

    def stop_latch(self, clear=False):
        """The first stop reason the timing hook saw since the last clear."""
        sp = self.sp
        word, ms = struct.unpack('<I', self.probe.read(self.state + sp.STOP, 4))[0], \
            struct.unpack('<I', self.probe.read(self.state + sp.STOP_MS, 4))[0]
        if clear:
            self.set_choice(0, sp.STOP)
        return dict(reason=word & 0xFF, reason_name=STOP_REASONS.get(word & 0xFF, '?'),
                    recorder_state=word >> 8 & 0xFF, encoded_frames=word >> 16, ms=ms, raw=f'{word:#x}')

    def log(self):
        sp = self.sp
        index = self.words()[4]
        raw = self.probe.read(self.state + sp.RING, sp.ENTRIES * sp.ENTRY)
        count = min(index, sp.ENTRIES)
        entries = []
        for n in range(index - count, index):
            ms, tv, unit, kind, rec, setting, policy, over, call = struct.unpack_from(
                '<IiHBBBBBB', raw, (n % sp.ENTRIES) * sp.ENTRY)
            entries.append(dict(ms=ms, tv=tv, tv_unit=unit, type=kind, recording=rec, setting=setting,
                                policy=policy, overridden=over, call=call))
        return entries


REC_CONTROL = 0xC18110C0       # +0 recorder state, +1 stop reason (record task 0x102AC7FE)
REC_BLOCK = 0xC1F68D90
STOP_REASONS = {0: 'none', 1: 'user stop (event 0x2)', 2: 'length limit (event 0x200)',
                3: 'video queue overflow (event 0x400)', 4: 'output queue overflow (event 0x800)',
                5: 'error / size mismatch (event 0x1000)'}


def rec_reason(probe):
    """The record task's stop reason and the counters next to it."""
    control = probe.read(REC_CONTROL, 0x10)
    block = probe.read(REC_BLOCK, 0x110)
    word = lambda at: struct.unpack_from('<I', block, at)[0]
    return dict(state=control[0], reason=control[1], reason_name=STOP_REASONS.get(control[1], '?'),
                repeated_flag=control[0xC], control=control.hex(),
                skip=word(4), submitted=word(8), sensor_frames=word(0xC), elapsed_ms=word(0x10),
                encoded_frames=word(0x6C), output_overflow=word(0x68), length_flag=word(0x70),
                split_state=block[0xFC])


APP_BITS = {0x20: 'STOP request (stop API 0x102872CE, UI)', 0x1000: 'STOP warning code 5 (movie control)',
            0x100: 'warning 1', 0x200: 'warning 2', 0x400: 'warning 3', 0x2000: 'warning 6'}


def app_trace(probe):
    """The movie app task's event sets while recording (newest last)."""
    from z30_extensions.features.research import slow_preview as sp
    site = probe.read(sp.APP_TASK, 8)
    if site == sp.APP_STOCK:
        raise SystemExit('The movie app task handler is stock: no app trace in this WL.PATCH')
    if site[:4] != bytes.fromhex('dff800f0'):
        raise SystemExit(f'Unexpected bytes at {sp.APP_TASK:#x}: {site.hex()}')
    state = (struct.unpack_from('<I', site, 4)[0] & ~1) - sp.APP_BYTES
    raw = probe.read(state, sp.APP_BYTES)
    magic, index = struct.unpack_from('<II', raw)
    if magic != sp.APP_MAGIC:
        raise SystemExit(f'No app trace state at {state:#x} (magic {magic:#x})')
    count = min(index, sp.APP_ENTRIES)
    entries = []
    for n in range(index - count, index):
        ms, bits, app, sub, rec_state, rec_reason = struct.unpack_from(
            '<IIIBBB', raw, sp.APP_RING + (n % sp.APP_ENTRIES) * sp.APP_ENTRY)
        names = [name for bit, name in APP_BITS.items() if bits & bit]
        entries.append(dict(n=n, ms=ms, bits=f'{bits:#x}', meaning=names, app_state=f'{app:#010x}',
                            recorder=app >> 8 & 0xFF, sub_reason=sub, record_task_state=rec_state,
                            record_task_reason=rec_reason))
    return state, index, entries


def upload_count(probe):
    """The P2 upload counter block (found from the jump at the frame upload 0x102ACCB2) as a dict."""
    from z30_extensions.features.research import slow_preview as sp
    site = probe.read(sp.UPLOAD, len(sp.UPLOAD_STOCK))
    if site == sp.UPLOAD_STOCK or site[:6] != bytes.fromhex('dff804f000bf'):
        raise SystemExit(f'No upload counter at {sp.UPLOAD:#x}: {site.hex()}')
    state = (struct.unpack_from('<I', site, 6)[0] & ~1) - sp.UP_BYTES
    raw = probe.read(state, sp.UP_BYTES)
    w = lambda off: struct.unpack_from('<I', raw, off)[0]
    if w(0) != sp.UP_MAGIC:
        raise SystemExit(f'No upload counter state at {state:#x}')
    desc = raw[sp.UP_DESC:sp.UP_DESC + 0x1C]
    return dict(state=hex(state), calls=w(sp.UP_CALLS),
                by_caller={f'{ret:#x}': w(sp.UP_SITES + 4 * i) for i, ret in enumerate(sp.SITES)},
                other=w(sp.UP_OTHER), last_caller=hex(w(sp.UP_LR)), recording_calls=w(sp.UP_REC_CALLS),
                last_count=w(sp.UP_COUNT), last_repeats=w(sp.UP_REPEATS), not_one_frame=w(sp.UP_ODD),
                queue_depth=w(sp.UP_DEPTH), max_queue_depth=w(sp.UP_MAX_DEPTH),
                gap_ms=dict(min=w(sp.UP_MIN_GAP) if w(sp.UP_MIN_GAP) != 0xFFFFFFFF else None, max=w(sp.UP_MAX_GAP)),
                repeats=dict(added=w(sp.UP_ADDED), frames_with_repeats=w(sp.UP_REP_FRAMES), clipped=w(sp.UP_CLIPPED),
                             last_set=w(sp.UP_LAST_SET), sensor_period_us=round(w(sp.UP_PERIOD) / 72),
                             credit_ticks=struct.unpack_from('<i', raw, sp.UP_CREDIT)[0],
                             max_skip_counter=w(sp.UP_SKIP)),
                descriptor=dict(halves=list(struct.unpack_from('<10H', desc)),
                                y=hex(struct.unpack_from('<I', desc, 20)[0]), uv=hex(struct.unpack_from('<I', desc, 24)[0]),
                                raw=desc.hex()))


def upload_samples(probe):
    """The P2 diagnostic ring: one sample per upload while recording, oldest first."""
    from z30_extensions.features.research import slow_preview as sp
    site = probe.read(sp.UPLOAD, len(sp.UPLOAD_STOCK))
    state = (struct.unpack_from('<I', site, 6)[0] & ~1) - sp.UP_BYTES
    ring = struct.unpack('<I', probe.read(state + sp.UP_RING, 4))[0]
    raw = probe.read(ring, sp.RING_BYTES)
    index = struct.unpack_from('<I', raw)[0]
    out = []
    for n in range(max(0, index - sp.SAMPLES), index):
        ms, l0, l1, repeats, skip, frames, other, h0, h1, f0, f1, mark, _, y = struct.unpack_from(
            '<IBBBBIIIIBBBBI', raw, 4 + (n % sp.SAMPLES) * sp.SAMPLE)
        out.append(dict(n=n, ms=ms, list0=l0, list1=l1, repeats=repeats, skip=skip, submitted=frames,
                        block_0c=other, head0_y=hex(h0), head0_rep=f0, head1_y=hex(h1), head1_rep=f1,
                        src_y=hex(y), ok=mark == 0x55))
    return index, out


def parse_choice(text):
    from z30_extensions.features.research.slow_preview import CHOICES
    return CHOICES[text] if text in CHOICES else int(text, 0)


JITTER = ('line_count', 'period_us')


def changed(state, last):
    """A new state, ignoring the native frame-length dither (29.97p alternates 33360/33374 us)."""
    if last is None:
        return True
    request, previous = state['request'], last['request']
    if state['message'] != last['message'] or any(
            request[k] != previous[k] for k in request if k not in JITTER):
        return True
    return abs(request['period_us'] - previous['period_us']) * 100 > previous['period_us']


def follow(probe, seconds, out, interval):
    out.parent.mkdir(parents=True, exist_ok=True)
    start, last, changes = time.time(), None, 0
    with out.open('w', encoding='utf-8') as sink:
        while seconds <= 0 or time.time() - start < seconds:
            now = round(time.time() - start, 3)
            state = probe.state()
            if changed(state, last):
                last = state
                changes += 1
                sink.write(json.dumps(dict(host_seconds=now, **state)) + '\n')
                sink.flush()
                print(f'{now:8.2f}s  {describe(state)}')
            time.sleep(interval)
    print(f'{changes} states -> {out}')


def selfcheck(source):
    """Confirm the static anchors this probe relies on in the user's stock image."""
    from z30_extensions.container import extract_eg
    from z30_extensions.platform.z30_120 import BASE
    image = extract_eg(Path(source).read_bytes())

    def half(address):
        return struct.unpack_from('<H', image, address - BASE)[0]

    def bl_target(address):
        first, second = half(address), half(address + 2)
        if first & 0xF800 != 0xF000 or second & 0xD000 != 0xD000:
            return None
        s = first >> 10 & 1
        offset = (s << 24 | (1 - ((second >> 13 & 1) ^ s)) << 23 | (1 - ((second >> 11 & 1) ^ s)) << 22
                  | (first & 0x3FF) << 12 | (second & 0x7FF) << 1)
        return address + 4 + offset - (s << 25)

    def literal(address):
        """Value of a Thumb `ldr rX, [pc, #imm8*4]` at address."""
        word = half(address)
        if word & 0xF800 != 0x4800:
            return None
        at = (address + 4 & ~3) + (word & 0xFF) * 4
        return struct.unpack_from('<I', image, at - BASE)[0]

    checks = [
        ('0x100F001A calls the timing handler 0x10117C30', bl_target(0x100F001A) == 0x10117C30),
        ('dispatcher base literal 0xC239BBBC (ldr.w r8 at 0x100EFFEA)',
         literal_wide(image, BASE, 0x100EFFEA) == MESSAGE - 4),
        ('0x100F0016: add.w r0, r8, #4 (message = base + 4)',
         image[0x100F0016 - BASE:0x100F001A - BASE].hex() == '08f10400'),
        ('handler loads request 0xC18E4EBC', literal(0x10117C36) == REQUEST),
        ('period getter 0x101186D6 loads request', literal(0x101186D6) == REQUEST),
        ('0x1013ED5E: ldrh [r0,#0xa8]; ldr [r0,#0xa0]; movs r0,#72',
         image[0x1013ED5E - BASE:0x1013ED68 - BASE].hex() == 'b0f8a810d0f8a0204820'),
        ('task record 0x100F0AE4 names event object 0xC239BDB0',
         struct.unpack_from('<I', image, 0x100F0AE4 - BASE)[0] == EVENTS),
        ('handler stores setting/policy at +0x5F/+0x60',
         image[0x10117C8A - BASE:0x10117C96 - BASE].hex() == '84f85f1095f8380084f86000'),
    ]
    failed = [name for name, passed in checks if not passed]
    for name, passed in checks:
        print(('ok    ' if passed else 'FAIL  ') + name)
    return not failed


def literal_wide(image, base, address):
    """Value of a Thumb-2 `ldr.w rX, [pc, #imm12]` at address."""
    first, second = struct.unpack_from('<2H', image, address - base)
    if first & 0xFF7F != 0xF85F:
        return None
    offset = second & 0xFFF
    at = (address + 4 & ~3) + (offset if first & 0x80 else -offset)
    return struct.unpack_from('<I', image, at - base)[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('snap', help='read once and print')
    run = commands.add_parser('follow', help='poll and log every change as JSON Lines')
    run.add_argument('--seconds', type=float, default=0, help='0 = until Ctrl+C')
    run.add_argument('--interval', type=float, default=0.1)
    run.add_argument('--out', type=Path, default=Path('build/research/slow-p0.jsonl'))
    check = commands.add_parser('selfcheck', help='check the static anchors in the stock image (offline)')
    check.add_argument('--source', type=Path, default=Path('Z_30_0120.bin'))
    commands.add_parser('p1-status', help='P1: the choice and counters')
    p1set = commands.add_parser('p1-set', help='P1: set the live-view Tv (off, 1/15, 1/8, 1/4, or 1/192 EV)')
    p1set.add_argument('choice')
    p1set.add_argument('--record', choices=('on', 'off'),
                       help='P2: keep the slow Tv while recording and repeat frames to the output rate (on), '
                            'or go stock (off, default)')
    p1set.add_argument('--no-repeat', action='store_true',
                       help='with --record on: no repeated frames (experiment 1: fast clip, early stop)')
    p1log = commands.add_parser('p1-log', help='P1: the last 64 changes of the timing messages the hook saw')
    p1log.add_argument('--out', type=Path)
    p2 = commands.add_parser('p2-count', help='P2: frame upload calls by caller, queue depth and gaps while recording')
    p2.add_argument('--out', type=Path)
    p2s = commands.add_parser('p2-samples', help='P2: per-upload samples of the queue lists while recording')
    p2s.add_argument('--out', type=Path)
    al = commands.add_parser('app-log', help="the movie app task's event sets while recording")
    al.add_argument('--out', type=Path)
    rr = commands.add_parser('rec-reason', help="the recorder's stop reason and counters (read after a stop)")
    rr.add_argument('--out', type=Path)
    rr.add_argument('--clear', action='store_true', help='clear the stop latch after reading it')
    rr.add_argument('--watch', type=float, default=0,
                    help='poll for this many seconds and print every change (the reason is cleared after the stop)')
    args = parser.parse_args()
    if args.command == 'selfcheck':
        sys.exit(0 if selfcheck(args.source) else 1)
    probe = Probe()
    print(f'Opened {probe.camera.name}')
    if args.command == 'app-log':
        state, index, entries = app_trace(probe)
        print(f'app trace at {state:#x}: {index} event sets while recording, showing {len(entries)}')
        for e in entries:
            print(json.dumps(e))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(entries, indent=1) + '\n', encoding='utf-8')
            print(f'wrote {args.out}')
    elif args.command == 'rec-reason' and args.watch:
        seen, log, start, last = None, [], time.monotonic(), None
        keys = ('state', 'reason', 'output_overflow', 'length_flag', 'split_state')
        while time.monotonic() - start < args.watch:
            result = rec_reason(probe)
            result['t'] = round(time.monotonic() - start, 2)
            key = tuple(result[k] for k in keys)
            if key != seen:
                if last is not None and last not in log:
                    log.append(last)      # the last sample before the change
                log.append(result)
                print(json.dumps(result))
                seen = key
            last = result
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(log, indent=1) + '\n', encoding='utf-8')
            print(f'wrote {args.out}')
    elif args.command == 'rec-reason':
        result = rec_reason(probe)
        try:
            result['latch'] = P1(probe).stop_latch(args.clear)
        except SystemExit as error:
            result['latch'] = str(error)
        print(json.dumps(result, indent=1))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
            print(f'wrote {args.out}')
    elif args.command == 'p2-samples':
        index, samples = upload_samples(probe)
        print(f'{index} samples taken, showing {len(samples)}')
        for e in samples:
            print(f"{e['n']:4d} {e['ms']:8d} ms  L0 {e['list0']:2d} L1 {e['list1']:2d} rep {e['repeats']:2d} "
                  f"skip {e['skip']} sub {e['submitted']:5d} blk0c {e['block_0c']:#x}  "
                  f"h0 {e['head0_y']}/{e['head0_rep']} h1 {e['head1_y']}/{e['head1_rep']} src {e['src_y']}")
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(samples, indent=1) + '\n', encoding='utf-8')
            print(f'wrote {args.out}')
    elif args.command == 'p2-count':
        result = upload_count(probe)
        print(json.dumps(result, indent=1))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(result, indent=1) + '\n', encoding='utf-8')
            print(f'wrote {args.out}')
    elif args.command.startswith('p1-'):
        p1 = P1(probe)
        if args.command == 'p1-set':
            print(f'choice -> {p1.set_choice(parse_choice(args.choice))}')
        if args.command == 'p1-set' and args.record is not None:
            keep = int(args.record == 'on') | (p1.sp.NO_REPEAT if args.no_repeat else 0)
            print(f'keep while recording -> {p1.set_choice(keep, p1.sp.KEEP_REC)}')
        magic, choice, calls, overrides, index, result, rec_calls, keep_rec = p1.words()
        print(f'state {p1.state:#x}: choice {choice} '
              f'({"1/%.0f s" % (1 / exposure_seconds(192, choice)) if choice else "off"}), '
              f'calls {calls} ({rec_calls} while recording), overrides {overrides}, '
              f'log entries {index}, last result {result:#x}, '
              f'while recording: '
              f'{"stock" if not keep_rec & 1 else "keep, no repeats" if keep_rec & 2 else "keep + repeat frames (P2)"}')
        if args.command == 'p1-log':
            entries = p1.log()
            for e in entries:
                print(json.dumps(e))
            if args.out:
                args.out.parent.mkdir(parents=True, exist_ok=True)
                args.out.write_text(json.dumps(entries, indent=1) + '\n', encoding='utf-8')
                print(f'wrote {args.out}')
    elif args.command == 'snap':
        state = probe.state()
        print(describe(state))
        print('message', state['message_raw'])
        print('request', state['request_raw'])
    else:
        try:
            follow(probe, args.seconds, args.out, args.interval)
        except KeyboardInterrupt:
            print('stopped')


if __name__ == '__main__':
    main()
