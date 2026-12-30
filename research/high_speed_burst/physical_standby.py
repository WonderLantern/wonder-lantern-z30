# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Supervise a loaded C30 R04/R05 in single release or R06/R07 in single or H+ release.

Run from the repository root with a local output directory. STOP ends monitoring.
OFF also cancels an unused, idle ticket. The supervisor never sends a shutter
command, changes camera properties, loads patches, resets errors or writes card files.
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import time
import traceback
from pathlib import Path

if __package__:
    from . import telemetry
else:
    import telemetry

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / 'build/research/burst-r04-usb'  # Retained for R04 diagnostic scripts.
DEFAULT_BUILD = ROOT / 'build/research/burst-r07-usb'
# R08 through R10 are retained for offline analysis only.
SUPPORTED = (telemetry.R04, telemetry.R05, telemetry.R06, telemetry.R07)
BACKUP = ROOT / 'build/research/c30-guard-20261229/backup/WL.PATCH'
RESIDENT = 0x6926A9DF
CORE, READY = 0x4808, 0xF7C0
USB_SIZE, GUARDED_SIZE = 0x1416C, 0x1426C
RELEASE_SITE, RELEASE_CODE = 0x10063F90, 0xC0
DRIVE, SILENT = 0xC2525574, 0xC2525DBC
SINGLE, H_PLUS = 1, 0x8019
LOG, STATE_BYTES = 115564, 151472
PHYSICAL, TICKET, HINT = 112752, 108428, 151460
NEW_PHOTO = PHYSICAL + 0x670
OK = 0x2001
BUSY = (2, 10, 16, 17, 23, 24, 28, 31, 32)
# ST_FLUSHING and post-capture waits. ST_PIPELINING (23) can overlap acquisition.
DRAINING = (24, 31, 32, 3)


def require(valid, reason):
    if not valid:
        raise RuntimeError(str(reason))


def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + '.new')
    tmp.write_text(text, encoding='utf-8')
    for _ in range(12):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            time.sleep(0.015)
    tmp.replace(path)


def local_files(directory, backup, parse):
    report = json.loads((directory / 'report.json').read_text(encoding='utf-8'))
    info = report['profiles']['C30']
    require(int(report['resident_id'], 16) == RESIDENT, 'Unexpected resident')
    build = int(info['build'], 16)
    require(build in SUPPORTED, 'Expected C30 R04 through R07')
    require(info['lines'] == 4898 and info['ceiling'] == telemetry.C30_LIMITS[build], 'Wrong C30 profile')
    blob = (directory / 'C30/Z30/WL.PATCH').read_bytes()
    require(hashlib.sha256(blob).hexdigest() == info['sha256'], 'Build digest mismatch')
    pkg = parse(blob)
    size = GUARDED_SIZE if build in telemetry.GUARDED else USB_SIZE
    require(pkg.resident_id == RESIDENT and len(pkg.tail) == size, 'Expected USB package')
    core = pkg.tail[CORE:READY]
    require(struct.pack('<I', build) in core, 'Core build differs from report')
    original = (backup / 'WL.PATCH' if backup.is_dir() else backup).read_bytes()
    require(original and original != blob, 'Expected the original card backup')
    if build in telemetry.GUARDED:
        return core, original, build, pkg
    return core, original, build


class Monitor:
    def __init__(self, session, folder):
        self.session = session
        self.folder = folder
        self.build = None
        self.release = None
        self.busy_since = self.code = None
        self.last = self.mode = self.slot = self.st = None
        self.last_time = self.armed = 0
        self.seen = set()

    def stopping(self):
        return any((self.folder / name).exists() for name in ('STOP', 'OFF'))

    def poll_delay(self):
        if self.mode != 'busy':
            self.busy_since = None
            return 0 if self.mode == 'saved' else 0.55
        now = time.monotonic()
        if self.busy_since is None:
            self.busy_since = now
        if now - self.busy_since >= 1.5 and self.code in DRAINING:
            return 0.32
        return 1.1

    def publish(self, mode, detail=None):
        now = time.time()
        if mode == self.mode and detail is None and now - self.last_time < 1.5:
            return
        event = dict(
            mode=mode, ts=int(now * 1000), pid=os.getpid(), readyCount=self.armed, next=self.slot, last=self.last
        )
        if self.build in telemetry.GUARDED and self.release is not None:
            event['releaseMode'] = 'H+' if self.release == H_PLUS else 'S'
        if detail is not None:
            event['detail'] = detail
        text = json.dumps(event)
        if mode != self.mode or detail is not None:
            print(text, flush=True)
            with (self.folder / 'events.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(text + '\n')
        write_atomic(self.folder / 'status.json', text)
        write_atomic(self.folder / 'status.js', 'window.c30status=' + text + ';')
        self.mode, self.last_time = mode, now

    def read(self, op, *args):
        require(op in (0x1004, 0x1005, 0x1015, 0x9FFB), 'Unsupported operation')
        rc, data = self.client.read_data(op, args)
        require(rc == OK, (hex(op), hex(rc)))
        return data

    def ext(self, k):
        # 4(1) only queries blockers. Never issue 4(0) or the test hold command.
        require(k in (0, 1, 3, 4, 5, 11), 'Unsupported standby command')
        return struct.unpack('<8I', self.read(0x9FFB, k, int(k == 4), 0))

    def words(self, offset, n):
        return struct.unpack(f'<{n}I', self.session.read_mem(self.st + offset, 4 * n))

    def verify_release_hook(self, pkg, base):
        from z30_extensions import card

        require(pkg is not None and len(pkg.tail) == GUARDED_SIZE, 'Missing guarded USB package')
        edits = [edit for edit in pkg.edits if edit.address == RELEASE_SITE]
        require(len(edits) == 1 and edits[0].relocs, 'Missing release hook')
        edit = edits[0]
        delta = base - pkg.link_base
        branch = card.relocate(edit.replacement, edit.relocs, delta)
        expected_branch = bytes.fromhex('dff800f0') + struct.pack('<I', (base + USB_SIZE) | 1)
        require(branch == expected_branch, 'Hook does not branch to the release guard')
        require(self.session.read_mem(RELEASE_SITE, len(branch)) == branch, 'Release hook mismatch')
        # Relocations in the appended code use offsets relative to the original
        # tail. Its final 64 bytes are mutable diagnostics, never identity data.
        image = card.relocate(pkg.tail, pkg.relocs, delta)
        expected = image[USB_SIZE : USB_SIZE + RELEASE_CODE]
        require(self.session.read_mem(base + USB_SIZE, RELEASE_CODE) == expected, 'Release code mismatch')

    def identify(self, core, backup, build=telemetry.R04, pkg=None):
        require(build in SUPPORTED, 'Expected C30 R04 through R07')
        s = self.session
        s._check_remote_abi_unlocked()
        self.client = s._ensure_client_unlocked()
        log = s.read_wl_log()
        base, ram = struct.unpack('<2I', s.read_mem(0xC1832D30, 8))
        base &= 0xFFFF0000
        size = GUARDED_SIZE if build in telemetry.GUARDED else USB_SIZE
        tokens = {'S=01', 'V=0205', 'R=6926A9DF', f'T={size:08X}', 'F=00000000', f'B={base:08X}'}
        require(tokens.issubset(log.split()), 'Unexpected loader status')
        require(s.read_mem(base + CORE, READY - CORE) == core, f'Resident C30 {build:#x} core mismatch')
        if build in telemetry.GUARDED:
            self.verify_release_hook(pkg, base)
        require(s.pull_card_file('wl-patch') == backup, 'Original card patch mismatch')
        require(self.ext(5)[0] == ram + 0x450, 'Unexpected state pointer')
        self.build = build
        self.st = ram + 0x450
        (self.folder / 'loader.txt').write_text(log, encoding='utf-8')

    def check_release(self, release):
        drive, speed = struct.unpack('<2I', self.session.read_mem(DRIVE, 8))
        (silent,) = struct.unpack('<I', self.session.read_mem(SILENT, 4))
        # S may retain a previous continuous-speed selection.
        matches = (release == SINGLE and drive == 0) or (release == H_PLUS and (drive, speed) == (1, 2))
        require(matches and silent == 1, ('Inconsistent release or silent mode', release, drive, speed, silent))

    def settings(self):
        ids = (0x5001, 0xD1A6, 0xD1AD, 0x5007, 0x500D, 0x500E, 0x500F, 0x5013, 0x5004)
        rows = [self.read(0x1015, p) for p in ids]
        require(all(len(r) in (1, 2, 4) for r in rows), 'Invalid camera property')
        vals = [int.from_bytes(row, 'little') for row in rows]
        modes = (SINGLE, H_PLUS) if self.build in telemetry.GUARDED else (SINGLE,)
        require(
            10 < vals[0] <= 100 and vals[1:3] == [0, 1] and vals[5] == 1 and vals[7] in modes and vals[8] == 2,
            ('Expected photo, silent, M, supported release and JPEG', vals),
        )
        if self.build in telemetry.GUARDED:
            self.check_release(vals[7])
        require(self.read(0x1004) == struct.pack('<II', 1, 0x10001), 'Check card')
        free = struct.unpack_from('<Q', self.read(0x1005, 0x10001), 14)[0]
        reserve = telemetry.C30_LIMITS[self.build] * 6711180 + 16 * 1024**2
        require(reserve < free < 2**63, ('Insufficient card space', free))
        require(self.words(PHYSICAL, 3) == (0, 0, 0), 'Unexpected physical shutter settings')
        return vals

    def arm(self):
        settings = self.settings()
        require(self.ext(11)[4] == 0 and self.ext(5)[1] == 0, 'Still active or quarantined')
        guard = self.ext(4)
        expected = (3, 3) if self.last else (0, 0)
        require(guard[1:3] == expected, ('Changed state', guard))
        if guard[0] == 1:
            self.publish('release')
            return
        require(guard[0] == 0, ('Not idle', guard))
        if self.stopping():
            return
        require(self.ext(3) == (0,) * 8 and self.words(PHYSICAL, 3) == (0, 0, 0), 'Physical mode')
        if self.build in telemetry.GUARDED:
            self.check_release(settings[7])
        require(self.ext(4) == guard, 'State changed before arming')
        if self.stopping():
            return
        self.release = settings[7]
        result = self.ext(0)
        require(result[:4] == (1, 1, self.st, 1), ('Arm failed', result))
        hint, found, slot = self.words(HINT, 3)
        if not (found == 1 and slot < 100 and slot not in self.seen and hint == slot + 1):
            self.cancel_unused()
            raise RuntimeError(('No unused batch slot', hint, found, slot))
        self.slot = slot
        self.armed += 1
        stat = self.ext(5)
        self.code = stat[2]
        require(stat[0] == self.st and not stat[3] and stat[2] in (1, 3, *BUSY), ('Arm error', stat))
        if stat[:6] == (self.st, self.st, 1, 0, 1, 0) and self.words(TICKET, 1) == (1,):
            self.publish('ready', dict(state=stat, slot=slot, physical=True, settings=settings))
        else:
            self.publish('busy', stat)

    def cancel_unused(self):
        if (
            self.ext(5)[:6] == (self.st, self.st, 1, 0, 1, 0)
            and self.words(TICKET, 1) == (1,)
            and self.ext(4)[0] == 256
        ):
            require(self.ext(1)[:3] == (0, 0, 0), 'Cancellation failed')

    def saved(self):
        done = self.ext(11)
        n, batch = done[0], done[7]
        cap = telemetry.C30_LIMITS[self.build]
        require(2 <= n <= cap and done[:7] == (n, n, n, n, 0, 1, 1), ('Incomplete batch', done))
        previous = self.slot is None and self.last is None
        targets = (cap,)
        if previous:
            # A guarded trial can finish early on button release or RAW pressure.
            targets = (6, 40, 44, 46) if self.build == telemetry.R07 else (6, 40)
            if self.build not in telemetry.GUARDED:
                require(n in targets, ('Incomplete previous trial', done))
                targets = (n,)
        else:
            require(batch == self.slot and batch not in self.seen, ('Unexpected batch', batch, self.slot))
        raw = self.session.read_mem(self.st, STATE_BYTES)
        require(len(raw) == STATE_BYTES, 'Short state read')
        log = raw[LOG : LOG + telemetry.LENGTH]
        stats = telemetry.summarize(log)
        require(
            stats['build'] == hex(self.build)
            and stats['target'] in targets
            and (stats['frames'], stats['batch']) == (n, batch),
            'C3B mismatch',
        )
        require(self.ext(11) == done and self.ext(4)[:3] == (0, 3, 3), 'Capture state changed')
        for name, data in (
            (f'state-{batch:03}.bin', raw),
            (f'C3B{batch:03}.BIN', log),
            (f'report-{batch:03}.json', json.dumps(stats, indent=2).encode()),
        ):
            with (self.folder / name).open('xb') as stream:
                stream.write(data)
        if self.build in telemetry.GUARDED:
            require(not stats['new_photo'] and not struct.unpack_from('<I', raw, NEW_PHOTO)[0], 'Unexpected new photo')
            require(stats['evf_recfg_done'] is True, ('Finder reconfiguration not confirmed', batch))
        self.seen.add(batch)
        self.last = dict(n=n, b=batch, fps=round(stats['fps'], 3))
        if self.build == telemetry.R07:
            self.last.update(target=stats['target'], stop_reason=stats['stop_reason'])
        if self.build in telemetry.FINDER:
            self.last.update(evf_recfg_done=stats['evf_recfg_done'], evf_recfg_wait_ms=stats['evf_recfg_wait_ms'])
        self.slot = None
        self.publish('saved', done)

    def step(self):
        stat = self.ext(5)
        ptr, active, code, err, phase, wake, evf, _ = stat
        self.code = code
        require(ptr == self.st and active in (0, ptr) and not err, ('Camera error', stat))
        if not wake and (phase, code, active) == (3, 3, 0) and evf >= 2 and (self.slot is not None or not self.last):
            guard = self.ext(4)
            require(guard[1:3] == (3, 3), ('Changed state', guard))
            if guard[0] == 1:
                self.publish('release')
            else:
                require(guard[:3] == (0, 3, 3), ('Blocked after capture', guard))
                self.saved()
        elif self.slot is None:
            expected = (3, 3) if self.last else (0, 0)
            require(not active and not wake and (phase, code) == expected, ('Not idle', stat))
            self.arm()
        elif stat[:6] == (ptr, ptr, 1, 0, 1, 0):
            (ticket,) = self.words(TICKET, 1)
            require(ticket in (1, 2), ('Unexpected ticket', ticket))
            self.publish('ready' if ticket == 1 else 'busy')
        elif (code in BUSY and (wake or active)) or (wake and code in (1, 3)):
            self.publish('busy')
        else:
            raise RuntimeError(('Preserving unexpected state', stat))

    def watch(self, files):
        self.publish('checking')
        try:
            if not self.stopping():
                self.identify(*files)
            while not self.stopping():
                self.step()
                delay = self.poll_delay()
                if delay:
                    time.sleep(delay)
            if self.st and self.slot is not None and (self.folder / 'OFF').exists():
                self.cancel_unused()
            self.publish('stopped')
        except Exception as error:
            self.publish('error', str(error))
            if self.st:
                try:
                    raw = self.session.read_mem(self.st, STATE_BYTES)
                    (self.folder / f'failed-{time.time_ns()}.bin').write_bytes(raw)
                except Exception:
                    traceback.print_exc()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--build-dir', type=Path, default=DEFAULT_BUILD, help='C30 USB build directory (default R07)')
    parser.add_argument('--backup', type=Path, default=BACKUP)
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT / 'build/remote-diagnostics' / p) for p in ('tools', 'src')]
    from ptp_remote_client import RemoteSession
    from z30_extensions import card

    files = local_files(args.build_dir, args.backup, card.parse)
    args.folder.mkdir(parents=True, exist_ok=True)
    lock = args.folder / 'instance.lock'
    with lock.open('x') as stream:
        stream.write(str(os.getpid()))
    try:
        session = RemoteSession(
            source=ROOT / 'Z_30_0120.bin', resident_id=RESIDENT, prepared_test_pat=True, card_files=True
        )
        try:
            Monitor(session, args.folder).watch(files)
        finally:
            session.close()
    finally:
        lock.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
