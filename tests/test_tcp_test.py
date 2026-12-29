# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The TCP connection trial (modules/tcp_test) in a card build, under Unicorn.

The menu page, the payload and the stock socket wrappers run as built. Modelled: the Wi-Fi calls,
the task calls, the SD card and the network core's side of the wrappers, which here is a real
socket to tools/tcp_test_server.py on this computer.
"""

import contextlib
import io
import secrets
import select
import shutil
import socket
import struct
import sys
import tempfile
import threading
import unittest
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools')]
sys.path[:0] = [str(ROOT / 'tests')]
import native_runtime
import read_ble_dump
import tcp_test_server as server
from z30_extensions.features.menu.slots import SHARED_POOLS
from z30_extensions.features.menu.text import LANGUAGE_KEY, SIMPLIFIED, TRADITIONAL
from z30_extensions.features.card import debug_ptp as px
from z30_extensions.features.research import ptp_read_name, tcp_test, tcp_test_ui as ui

try:
    import test_quickshare_send as sender
except unittest.SkipTest:  # pragma: no cover
    sender = None
SOURCE = ROOT / 'Z_30_0120.bin'
TAIL = 0x20000000
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB
    from unicorn.arm_const import (
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_PC,
        UC_ARM_REG_R3,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_SP,
        UC_ARM_REG_LR,
    )
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

IPC, WAIT = 0x10476C7C, 0x1048323E
BOOT, POWER, INIT, DEINIT, COUNTRY = 0x103C7D04, 0x103C7D22, 0x10482CA4, 0x10482CC4, 0x10482DA6
JOIN, LEAVE, NETIF, AP_START, AP_STOP = 0x10482E08, 0x10482E28, 0x10482E40, 0x10482CDC, 0x10482CFC
SLEEP, EVENT_CREATE, EVENT_POST, TASK_BUILD, TASK_START = 0x1021994A, 0x10199D78, 0x10199CDC, 0x10219876, 0x10199CD6
ADDRESS_FILE, WIFI_FILE, LOG_FILE = 'A:\\Z30\\TCPTEST.TXT', 'A:\\Z30\\LINUX\\WIFI.CONF', 'A:\\Z30\\L1DUMP.BIN'
RADIO_ON, RADIO_OFF, RADIO_START, RADIO_STOP, RADIO = 0x103C7986, 0x103C79A6, 0x103C79C6, 0x103C79D0, 0xC1811A30
LE = {
    0x2002: 0x104828BC,
    0x2003: 0x104828DC,
    0x2007: 0x10482952,
    0x2008: 0x10482974,
    0x2009: 0x10482996,
    0x200A: 0x104829B6,
    0x200B: 0x104829CE,
    0x1002: 0x104822AC,
}
LE_STARTED = 0xC1D80B5C
SPP_READ, SPP_WRITE = 0x104826B8, 0x104826DE
SPP_OPEN, SPP_CLOSE, BT_EVENTS, PHONE_FILE = 0x10482654, 0x10482698, 0xC1D80AD8, 'A:\\Z30\\PHONE.TXT'
RAW_OPEN, RAW_READ, RAW_SEEK = 0x102C89C4, 0x102C8A3A, 0x102C8AC6
PHOTO_FOLDER, PHOTO_STEP, PHOTO_RECORD, PHOTO_PATH, PHOTO_RELEASE = (
    0x10362E10,
    0x104623F6,
    0x10461E40,
    0x104621C8,
    0x10461B20,
)
PHOTO_EXISTS, SHOWN_KEY, AWAKE_HOLD, AWAKE_RELEASE = 0x1046229A, 0x3D10, 0x10357622, 0x1035764E
FOUND, NONE = 0x04370080, 0x04370084
# The card: the newest folder holds no JPG (a film), the one before it two photos.
OLDER, NEWEST, FILM = (100 << 19 | 2217 << 5), (100 << 19 | 2218 << 5), (101 << 19 | 2219 << 5)
PHOTO_FILE, OLDER_FILE = 'A:\\DCIM\\100NZ_30\\DSC_2218.JPG', 'A:\\DCIM\\100NZ_30\\DSC_2217.JPG'
PHOTOS = {OLDER: OLDER_FILE, NEWEST: PHOTO_FILE}
CORE_QUERY, CORE_QUERY_SIZE, CORE_PORT = 0xC1031194, 0xC1030F7A, 0xC136F4B4
CORE_CONNECT, CORE_CONNECT_END = 0xC1093490, bytes.fromhex('a86804216a46a047')
REFUSED = 61
ROW_BUILD, EVENT_ENTRY = (
    0x1045E33C,
    0x1045C898,
)  # the stock row constructor (r0 page, r1 row), an event's place in a row's table
CLOCK = 0xC18EB098
EVENTS = 0xC1D80BBC  # the stock Wi-Fi event callbacks, 0x9000..0x900E


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs Unicorn and Z_30_0120.bin')
class TcpFixture(unittest.TestCase):
    requires_compiler = True

    @staticmethod
    def module():
        return tcp_test.compile_code(ROOT)

    @classmethod
    def setUpClass(cls):
        if cls.requires_compiler and not shutil.which('arm-none-eabi-gcc'):
            raise unittest.SkipTest('needs the ARM compiler')
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg

        cls.stock = bytes(extract_eg(SOURCE.read_bytes()))
        code = cls.module()

        def make(presets=('shutter-sound', 'bitrate-slowmo-uncap'), **options):
            return build(
                cls.stock,
                list(presets),
                tail_base=TAIL,
                resident=dict(cjk_font_table=0x10001000),
                tcp_test=lambda plan: tcp_test.add(plan, code),
                **{'card': True, 'menu_tab': True, **options},
            )

        cls.make = staticmethod(make)
        cls.plan, cls.report = make()
        cls.trial = cls.report['features']['tcp_test']
        cls.state = int(cls.trial['state'], 16)
        cls.control = cls.report['features']['tcp_test_control']
        cls.menu = cls.report['features']['menu_framework']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for edit in cls.plan.edits:
            image[edit.offset : edit.offset + len(edit.replacement)] = edit.replacement
        cls.image = bytes(image)

    def camera(self, files, fail=None, chunk=1000, flip=False, events=(), *, wifi_mode=0):
        from verify_sound_settings import Fixture

        settings = {}
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties=settings)
        fx.settings = settings
        u = fx.u
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        fx.map(EVENTS, 60)
        u.mem_write(EVENTS, struct.pack('<15I', *range(100, 115)))
        fx.sent, fx.phone = [], []
        fx.log, fx.posted, fx.sock, fx.results, fx.slots, fx.wifi = [], [], None, {}, {}, None
        fx.listener, fx.listening, fx.patience, fx.selecting = None, threading.Event(), 0.01, False
        self.addCleanup(lambda: fx.sock and fx.sock.close())
        regs = lambda: [u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)]

        def hook(address, action):
            def run(*_):
                value = action(*regs())
                if address == IPC and fx.phone and fx.selecting:
                    fx.selecting = False
                    return deliver(fx.phone)
                fx.ret((0 if value is None else value) & 0xFFFFFFFF)

            u.hook_add(UC_HOOK_CODE, run, begin=address, end=address)

        wifi_event, fx.joins = int(self.trial['functions']['wifi'], 16), 0

        def raw_open(path, flags, mode, _):
            path = bytes(u.mem_read(path, 64)).split(b'\0')[0].decode()
            self.assertEqual((path in PHOTOS.values(), flags, mode), (True, 0, 0))
            if path not in files:
                return -1
            fx.opened[90] = path, 0
            return 90

        def raw_read(fd, buffer, size, count):
            path, at = fx.opened[fd]
            data = fx.files[path][at : at + (size if at < 65536 else min(size, 20000))]
            u.mem_write(buffer, data)
            u.mem_write(count, struct.pack('<I', len(data)))
            fx.opened[fd] = path, at + len(data)
            return 0

        def raw_seek(fd, _, low, high):
            whence, pointer = struct.unpack('<2I', u.mem_read(u.reg_read(UC_ARM_REG_SP), 8))
            self.assertEqual((low, high), (0, 0))
            path, _ = fx.opened[fd]
            fx.opened[fd] = path, {0: 0, 2: len(fx.files[path])}[whence]
            u.mem_write(pointer, struct.pack('<Q', fx.opened[fd][1]))
            return 1

        fx.records, fx.held = set(), []

        def photo_folder(card, folder, before, _):
            (now,) = struct.unpack('<H', u.mem_read(folder, 2))
            self.assertEqual((card, before), (0, 1))
            found = [n for n in (100, 101) if n < now]
            if not found:
                return NONE
            u.mem_write(folder, struct.pack('<H', found[-1]))
            return FOUND

        def photo_step(wanted, before, pointer, _):
            card, folder, name, kinds, state, zero, every = struct.unpack('<BxH8sI3Bx', u.mem_read(wanted, 20))
            (now,) = struct.unpack('<I', u.mem_read(pointer, 4))
            self.assertEqual((card, name, kinds, state, zero, every, before), (0, bytes(8), 1, 7, 0, 1, 1))
            found = [n for n in sorted(PHOTOS) if PHOTOS[n] in files and n >> 19 == folder and (not now or n < now)]
            if not found:
                return NONE
            u.mem_write(pointer, struct.pack('<I', found[-1]))
            return FOUND

        def photo_record(photo, *_):
            if PHOTOS.get(photo) not in files:
                return 0
            fx.records.add(photo)
            u.mem_write(names, PHOTOS[photo].encode() + b'\0')
            return names - 64

        names = 0xC5100040
        fx.map(0xC5100000, 256)
        hook(PHOTO_FOLDER, photo_folder)
        hook(PHOTO_STEP, photo_step)
        hook(PHOTO_RECORD, photo_record)
        hook(PHOTO_PATH, lambda record, *_: record + 64)
        hook(PHOTO_RELEASE, lambda *_: fx.records.clear())
        hook(PHOTO_EXISTS, lambda pointer, *_: int(PHOTOS.get(struct.unpack('<I', u.mem_read(pointer, 4))[0]) in files))
        hook(AWAKE_HOLD, lambda number, *_: fx.held.append(number))
        hook(AWAKE_RELEASE, lambda number, *_: fx.held.append(-number))
        hook(RAW_OPEN, raw_open)
        hook(RAW_READ, raw_read)
        hook(RAW_SEEK, raw_seek)

        def wifi(name, address):
            def action(*args):
                fx.log.append(name)
                if name == 'join':
                    fx.wifi = bytes(u.mem_read(args[0], 108))
                    if args[1] == wifi_event:  # the Quick Share trial: a result, then the end of the join
                        fx.joins += 1
                        fx.sent += [(0x700D, int(fail == 'join result'))]
                        if fail not in ('join result', 'no join'):
                            fx.sent += [
                                (0x900E, 0 if fail != 'join' and (fail != 'join twice' or fx.joins > 1) else 0xFFFFFFF5)
                            ]
                        return 2
                if name == 'netif' and args[1] == wifi_event:
                    self.assertEqual(bytes(u.mem_read(args[0], 12)), bytes(8) + b'\1' + bytes(3))
                    fx.sent += [(0x700F, 0), (0x900D if fail == 'no address' else 0x900B, 0)]
                    return 2
                if name == 'leave' and args[0] == wifi_event:
                    fx.sent.append((0x700E, 0))
                    return 2
                if name == 'ap':
                    fx.ap = bytes(u.mem_read(args[0], 128))
                    fx.sent.append((0x7002, int(fail == 'air')))
                    fx.phone = [(event, 0) for event in events]
                    table = struct.unpack('<15I', u.mem_read(EVENTS, 60))
                    self.assertEqual(set(table), {int(self.trial['functions']['wifi'], 16)})
                if name == 'init':
                    fx.mode = args[0]
                    if fail != 'silent':
                        fx.sent.append((0x7000, 3 if fail == 'init_result' else 0))
                return 1 if name == fail else 2

            hook(address, action)

        for name, address in dict(
            boot=BOOT,
            power=POWER,
            init=INIT,
            deinit=DEINIT,
            country=COUNTRY,
            join=JOIN,
            leave=LEAVE,
            netif=NETIF,
            ap=AP_START,
            ap_stop=AP_STOP,
        ).items():
            wifi(name, address)
        # The wireless manager and the LE requests: what they were given, and their answers.
        fx.map(RADIO, 8)
        u.mem_write(RADIO, struct.pack('<II', int(fail == 'in use'), 0x1234))
        fx.le, fx.sent_le = {}, []
        fx.map(LE_STARTED, 8)
        u.mem_write(LE_STARTED, struct.pack('<2I', 0x5678, 0x9ABC))
        for address, size in read_ble_dump.REGIONS:
            fx.map(address, size)
        fx.map(0xC13721C0, 64)  # the core's advertising command: 48, 96, kind 0, own address type
        u.mem_write(0xC13721C4, struct.pack('<2H2B', 48, 96, 0, int(fail == 'random')))
        fx.shown = set()
        if fail == 'off air':  # the network core stopped at its parameters
            for address, value in {
                0xC1367460 + 0x58: 1,
                0xC1367460 + 0x78: 1,
                0xC136FADC + 0x3C: 0xABC04010,
                0xC1372340 + 8: 0xE03,
                0xC1372340 + 0x14: 0x12,
            }.items():
                fx.map(address & ~63, 128)
                u.mem_write(address, struct.pack('<I', value))
            for offset in (4, 0x10, 0x34, 0x7C):
                fx.map(0xC1367460 + offset, 4)

        # The service lookup of the core's client port; its Bluetooth start reads both places.
        fx.opened_to, fx.lookup, fx.arp = [], None, {}
        for address, data in (
            (CORE_QUERY, struct.pack('<I', 0xC10D5BCC)),
            (CORE_QUERY_SIZE, b'\x12\x21'),
            (CORE_PORT, bytes(8)),
            (CORE_CONNECT, CORE_CONNECT_END if fail != 'other connect' else bytes(8)),
            (BT_EVENTS, struct.pack('<21I', *range(200, 221))),
        ):
            fx.map(address & ~63, 128)
            u.mem_write(address, data)
        if fail == 'other program':
            u.mem_write(CORE_QUERY, bytes(4))

        def spp_open(port, address, callback, _):
            self.assertEqual((port, callback, address % 64), (0, wifi_event, 0))
            self.assertEqual(struct.unpack('<21I', u.mem_read(BT_EVENTS, 84)), (wifi_event,) * 21)
            fx.log.append('open')
            fx.opened_to.append(bytes(u.mem_read(address, 6)))
            answers = {'refused': [], 'no end': [], 'no link': [(0x1100, 2)], 'open error': [(0x1100, 0x16)]}.get(
                fail,
                [
                    (0x1100, 2),
                    (0x400A, 0),
                    (0x4100, 0xFF000D if fail == 'no service' or fail == 'swapped' and len(fx.opened_to) < 2 else 0),
                ],
            )
            fx.sent += answers
            return 1 if fail == 'refused' else 2

        hook(SPP_OPEN, spp_open)

        def spp_close(port, callback, *_):
            self.assertEqual((port, callback), (0, int(self.trial['functions']['wifi'], 16)))
            fx.log.append('close')
            fx.sent.append((0x1102, 0))
            return 2

        hook(SPP_CLOSE, spp_close)

        # The serial port: a phone (test_quickshare_send.py) at the other end of a socket. Both calls take
        # a part at most, as the core's buffers do; it also reports arriving data and the end by events.
        fx.air, fx.answers, fx.idle = None, 0, 0

        def spp_data(request):
            def action(port, buffer, size, callback):
                self.assertEqual((port, callback), (0, int(self.trial['functions']['wifi'], 16)))
                self.assertFalse(any(event == request for event, _ in fx.sent))
                fx.answers += 1
                if fail == 'data stuck' and fx.answers > 9:
                    return 2
                if request == 0x1104:
                    if fail == 'write':
                        fx.sent.append((request, 0xFFFFFFEF))
                        return 2
                    done = 0 if fx.answers % 5 == 0 else min(size, 100)  # now and then its buffer is full
                    try:
                        fx.air.sendall(bytes(u.mem_read(buffer, done)))
                    except OSError:
                        done = -17
                    fx.sent.append((request, done & 0xFFFFFFFF))
                    return 2
                self.assertEqual(buffer % 64, 0)
                data, ended = b'', False
                if select.select([fx.air], [], [], 0.002)[0]:
                    try:
                        data = fx.air.recv(min(size, 330))
                    except OSError:
                        pass
                    ended = not data
                u.mem_write(buffer, data)
                fx.sent += [(0x4102, 1)] * bool(data) + [(0x4101, 0)] * ended + [(request, len(data))]
                return 2

            return action

        hook(SPP_READ, spp_data(0x1103))
        hook(SPP_WRITE, spp_data(0x1104))

        def radio(request, address):
            def action(*args):
                fx.log.append(request)
                self.assertEqual(
                    struct.unpack('<I', u.mem_read(RADIO + 4, 4))[0], int(self.trial['functions']['wifi'], 16)
                )
                (running,) = struct.unpack('<I', u.mem_read(RADIO, 4))
                if request in (2, 3) and fail != request:
                    u.mem_write(RADIO, struct.pack('<I', running | args[0] if request == 2 else running & ~args[0]))
                if request == 2 and args[0] == 2:  # Wi-Fi joins the running Bluetooth
                    mode, country, revision = struct.unpack('<3I', u.mem_read(args[1], 12))
                    self.assertEqual(
                        (running, mode, bytes(u.mem_read(country, 3)), revision), (1, wifi_mode, b'US\0', 0xFFFFFFFF)
                    )
                    fx.sent.append((2, int(fail != 'wifi')))
                    fx.log[-1] = 'wifi'
                    if fail == 'wifi':
                        u.mem_write(RADIO, struct.pack('<I', running))
                    return
                if request == 2:
                    self.assertEqual((args[0], bytes(u.mem_read(args[1], 12))), (1, bytes(12)))
                    kind, name, flag = struct.unpack('<3I', u.mem_read(args[2], 12))
                    self.assertEqual((kind, flag, bytes(u.mem_read(name, 8))), (0x80620, 0, b'Z30-BLE\0'))
                    (pointer,) = struct.unpack('<I', u.mem_read(CORE_QUERY, 4))
                    (size,) = struct.unpack('<H', u.mem_read(CORE_QUERY_SIZE, 2))
                    if pointer != 0xC10D5BCC:
                        self.assertEqual(size >> 8, 0x21)  # still movs r1, #size
                        fx.lookup = bytes(u.mem_read(pointer, size & 255))
                if request == 3:
                    self.assertEqual(args[0], running | 1)
                fx.sent.append((request, int(fail != request)))

            hook(address, action)

        for request, address in enumerate((RADIO_ON, RADIO_OFF, RADIO_START, RADIO_STOP)):
            radio(request, address)

        if fail in ('pairing', 'classic'):  # the stock pairing screen, with or without LE
            u.mem_write(RADIO, struct.pack('<I', 1))
            u.mem_write(0xC1367468, bytes.fromhex('665544332211'))
            u.mem_write(0xC13674DC, struct.pack('<I', int(fail == 'pairing')))

        def low_energy(request, address):
            def action(*args):
                fx.log.append(request)
                size = {0x2007: args[1], 0x2008: args[1], 0x2009: 28}.get(request)
                if size:
                    fx.le[request] = bytes(u.mem_read(args[0], size))
                    fx.sent_le.append((request, fx.le[request]))
                callback = args[0 if request >= 0x200A else 2 if request in (0x2007, 0x2008) else 1]
                self.assertEqual(callback, int(self.trial['functions']['wifi'], 16))
                if request == 0x1002:
                    u.mem_write(args[0], bytes.fromhex('665544332211'))
                if fail == ('refuse', request):
                    return 1
                if request == 0x200B and fail in ('pending stop', 'stop timeout'):
                    fx.sent.append((request, 2))
                    if fail == 'pending stop':
                        fx.sent.append((0x5002, 0))
                    return 2
                fx.sent.append((request, 7 if fail == request else 2 if request == 0x200A else 0))
                if request == 0x200A and fail not in (request, 'off air', 'pairing'):
                    self.assertEqual(
                        struct.unpack('<2I', u.mem_read(LE_STARTED, 8)), (int(self.trial['functions']['wifi'], 16),) * 2
                    )
                    fx.sent += [(0x5001, 0)] + [(0x5002, 0)] * (fail == 'stopped')
                return 2

            hook(address, action)

        for request, address in LE.items():
            low_energy(request, address)

        def pass_time(ms):
            fx.shown.add(self.status(fx))
            (now,) = struct.unpack('<I', u.mem_read(CLOCK, 4))
            u.mem_write(CLOCK, struct.pack('<I', (now + ms) & 0xFFFFFFFF))

        u.mem_write(CLOCK, struct.pack('<I', 0xFFFFFF00))  # it wraps during the trial

        # Results arrive while the task sleeps, phone events while it waits in select: the callback
        # runs in place of the stock call, which returns nothing that is used.
        def deliver(queue):
            if not queue:
                return False
            event, result = queue.pop(0)
            for register, value in ((UC_ARM_REG_R0, event), (UC_ARM_REG_R1, result)):
                u.reg_write(register, value)
            u.reg_write(UC_ARM_REG_PC, int(self.trial['functions']['wifi'], 16))
            return True

        u.hook_add(
            UC_HOOK_CODE,
            lambda *_: (pass_time(u.reg_read(UC_ARM_REG_R0)), deliver(fx.sent) or fx.ret(0)),
            begin=SLEEP,
            end=SLEEP,
        )
        hook(EVENT_CREATE, lambda event, *_: u.mem_write(event, struct.pack('<I', 5)))

        def build_task(task, entry, config, _):
            fx.task = task, entry, bytes(u.mem_read(config, 28))
            if fail == 'task':
                return 1
            u.mem_write(task, struct.pack('<I', 7))

        hook(TASK_BUILD, build_task)
        hook(TASK_START, lambda *_: 0)
        hook(EVENT_POST, lambda task, bits, *_: fx.posted.append((task, bits)))

        def ipc(group, command, pointer, wait):
            """The network core: socket numbers and errors as its handlers return them."""
            self.assertEqual(group, 6)
            args = struct.unpack('<4I', u.mem_read(pointer, 16))
            self.assertEqual(wait, 0 if command in (3, 5, 7, 15) else 1, command)
            fx.log.append(command)
            if command == 0:
                self.assertEqual(args[:3], (2, 1, 0))
                fx.sock = socket.socket()
                fx.sock.settimeout(5)
                return 3
            if command == 0x14:
                return REFUSED
            if command == 0xB:
                return 0
            if command == 15:  # select: (count, sets, time, number of the call)
                read, write, other = struct.unpack('<3I', u.mem_read(args[1], 12))
                self.assertEqual((args[0], write, other), (3, 0, 0))
                self.assertEqual(bytes(u.mem_read(read, 4)), struct.pack('<I', 1 << (3 - 1)))  # bit number - 1
                limit = struct.unpack('<4I', u.mem_read(args[2], 16))
                if fx.air:  # waits 1 ms on the phone's network
                    self.assertEqual(limit, (0, 0, 1000, 0))
                    fx.results[5] = int(bool(select.select([fx.sock], [], [], 0.001)[0]))
                    pass_time(1)
                    return 0
                self.assertEqual(limit, (5, 0, 0, 0))
                ready = bool(select.select([fx.sock], [], [], fx.patience)[0])
                fx.selecting = True
                fx.results[5] = -1 if fail == 'select' else int(ready)
                if not ready:
                    pass_time(100 if fail == 'early' else 5000)
                return 0
            if command == 3:
                self.assertEqual(bytes(u.mem_read(args[2], 4)), struct.pack('<I', 16))
                fx.listener, (fx.sock, _) = fx.sock, fx.sock.accept()
                self.addCleanup(fx.listener.close)
                fx.sock.settimeout(1)
                fx.results[0] = 4
                return 0
            if command == 9 and args[0] == 4:
                fx.sock.close()
                fx.sock = fx.listener
                return 0
            self.assertEqual(args[0], 3 if fx.listener in (None, fx.sock) else 4)
            if command == 1:
                raw = bytes(u.mem_read(args[1], 16))
                self.assertEqual(raw, bytes((16, 2)) + (5055).to_bytes(2, 'big') + bytes(12))
                if fail == 'bind':
                    return -1
                fx.sock.bind(('127.0.0.1', 0))
                return 0
            if command == 2:
                fx.sock.listen(args[1])
                fx.listening.set()
                return 0
            if command == 4:
                raw = bytes(u.mem_read(args[1], 16))
                self.assertEqual((args[2], raw[0], raw[1], raw[8:]), (16, 16, 2, bytes(8)))
                if fx.air:  # each network has a new hardware address; an old one is called until it is forgotten
                    if bytes(u.mem_read(CORE_CONNECT, 4)) == bytes.fromhex('00490847'):
                        fx.arp.pop(raw[4:8], None)  # what our code there does: test_core_forgets_an_address
                    if fx.arp.setdefault(raw[4:8], fx.joins) != fx.joins:
                        return -1
                try:
                    fx.sock.connect((socket.inet_ntoa(raw[4:8]), int.from_bytes(raw[2:4], 'big')))
                except OSError:
                    return -1
                return 0
            if command == 5:
                data = bytearray(u.mem_read(args[1], min(args[2], chunk)))  # the core may take a part
                data[0] ^= flip
                fx.results[1] = fx.sock.send(data)
                return 0
            if command == 7:
                self.assertEqual(args[1] % 64, 0)
                try:
                    data = fx.sock.recv(min(args[2], 5 if fx.listener is None and not fx.air else 4096))
                except OSError:
                    fx.results[3] = -1
                    return 0
                u.mem_write(args[1], data)
                fx.results[3] = len(data)
                return 0
            if command == 9:
                fx.sock.close()
                return 0
            self.fail(f'socket command {command}')

        hook(IPC, ipc)
        hook(WAIT, lambda kind, fd, *_: fx.results.pop(kind))
        return fx

    def status(self, fx):
        return bytes(fx.u.mem_read(self.state + tcp_test.STATUS_OFFSET, 32)).split(b'\0')[0].decode('ascii')

    def run_trial(self, fx, start='start'):
        """OK on the first row, then the task's event."""
        fx.call(int(self.trial['functions'][start], 16))
        self.assertEqual(fx.posted, [(fx.task[0], 1)])
        self.assertEqual(self.status(fx), 'Starting')
        fx.call(int(self.trial['functions']['start'], 16))  # a second OK while it runs
        self.assertEqual(len(fx.posted), 1)
        return self.run_task(fx, 0 if start in ('start_connect', 'start_airdrop') else 3000000)

    def run_task(self, fx, limit=0):
        event = int.from_bytes(fx.u.mem_read(fx.task[0] + 44, 4), 'little')
        fx.call(event & ~1, (1,), limit)
        self.assertEqual(int.from_bytes(fx.u.mem_read(self.state + 12, 4), 'little'), 0)
        return self.status(fx)

    @contextlib.contextmanager
    def pc(self, serve=server.serve_one):
        with socket.create_server(('127.0.0.1', 0)) as listener:
            said = []

            def work():
                connection, _ = listener.accept()
                with connection:
                    said.append(serve(connection))

            thread = threading.Thread(target=work, daemon=True)
            thread.start()
            yield listener.getsockname()[1], said
            thread.join(10)
            self.assertFalse(thread.is_alive())

    @staticmethod
    def files(port, wifi=b'Home net\r\nsecret pass\r\n'):
        return {ADDRESS_FILE: f'127.0.0.1:{port}\r\n'.encode(), WIFI_FILE: wifi}

    def choose(self, fx, shown, event=0x25B, row=ui.PLAYBACK_ROWS):
        """An event on a row of the playback i menu while playback shows that photo; True if the menu closed."""
        u, closed = fx.u, []
        fx.settings[SHOWN_KEY] = shown
        (header,) = struct.unpack('<I', u.mem_read(ui.PLAYBACK_MENU + 40, 4))
        (events,) = struct.unpack('<I', u.mem_read(struct.unpack('<I', u.mem_read(header + 16, 4))[0] + 4 * row, 4))
        entry = fx.call(EVENT_ENTRY, (events, event))
        handler, predicate = struct.unpack('<2I', u.mem_read(events + 16 * entry + 4, 8))
        self.assertEqual(predicate, 0)
        back = u.hook_add(
            UC_HOOK_CODE, lambda *_: (closed.append(1), fx.ret(0)), begin=ui.PLAYBACK_BACK, end=ui.PLAYBACK_BACK
        )
        fx.call(handler & ~1)
        u.hook_del(back)
        return closed == [1]


class TcpTrialTests(TcpFixture):
    def test_whole_exchange_with_the_pc_program(self):
        with self.pc() as (port, said):
            fx = self.camera(self.files(port))
            self.assertEqual(self.run_trial(fx), 'OK: 4096 bytes')
        self.assertEqual(said, ['OK: all 4096 bytes are right, answer sent'])
        self.assertEqual(
            (fx.wifi[:36].rstrip(b'\0'), fx.wifi[36:40], fx.wifi[40:].rstrip(b'\0')),
            (b'Home net', struct.pack('<I', 1), b'secret pass'),
        )
        self.assertEqual(fx.log[-4:], [9, 'leave', 'deinit', 'power'])
        self.assertEqual(struct.unpack('<4I8sI', fx.task[2]), (1, 32, 16384, 0, b'WL-TCP\0\0', 0))
        self.assertFalse(fx.opened)

    def test_changed_data_is_noticed_on_both_sides(self):
        with self.pc() as (port, said):
            self.assertEqual(self.run_trial(self.camera(self.files(port), flip=True)), 'Fail: data')
        self.assertIn('differ from byte 0', said[0])

    def test_pc_that_closes_or_answers_wrongly(self):
        def close(connection):
            connection.recv(8192)

        def wrong(connection):
            got = 0
            while got < 4096:
                got += len(connection.recv(8192))
            connection.sendall(b'something else')
            with contextlib.suppress(OSError):
                connection.recv(1)

        with self.pc(wrong) as (port, _):
            self.assertEqual(self.run_trial(self.camera(self.files(port))), 'Fail: answer')
        with self.pc(close) as (port, _):
            fx = self.camera(self.files(port), chunk=4096)
            self.assertRegex(self.run_trial(fx), 'Fail: (receive|send)')
            self.assertEqual(fx.log[-4:], [9, 'leave', 'deinit', 'power'])

    def test_nobody_listens(self):
        with socket.create_server(('127.0.0.1', 0)) as listener:
            port = listener.getsockname()[1]
        fx = self.camera(self.files(port))
        self.assertEqual(self.run_trial(fx), f'Fail: connect {REFUSED}')
        self.assertEqual(fx.log[-4:], [9, 'leave', 'deinit', 'power'])

    def test_wifi_failures_switch_it_off_again(self):
        for step, text in (
            ('country', 'Fail: country 1'),
            ('init', 'Fail: init 1'),
            ('join', 'Fail: join 1'),
            ('netif', 'Fail: address 1'),
        ):
            with self.subTest(step=step):
                fx = self.camera(self.files(1), fail=step)
                self.assertEqual(self.run_trial(fx), text)
                self.assertEqual(fx.log[-3:], ['leave', 'deinit', 'power'])
                self.assertNotIn(0, fx.log)

    def test_bad_files_never_touch_the_network(self):
        good = self.files(5055)
        for change, text in (
            ({ADDRESS_FILE: None}, 'TCPTEST'),
            ({ADDRESS_FILE: b'192.168.1.300:5055'}, 'TCPTEST'),
            ({ADDRESS_FILE: b'192.168.1.3'}, 'TCPTEST'),
            ({ADDRESS_FILE: b'1.2.3.4:0'}, 'TCPTEST'),
            ({WIFI_FILE: None}, 'WIFI'),
            ({WIFI_FILE: b'\r\npass'}, 'WIFI'),
            ({WIFI_FILE: b'x' * 40}, 'WIFI'),
        ):
            with self.subTest(change=change):
                fx = self.camera({k: v for k, v in {**good, **change}.items() if v is not None})
                self.assertEqual((self.run_trial(fx), fx.log), (f'Fail: {text}', []))

    def test_open_network(self):
        with self.pc() as (port, _):
            fx = self.camera(self.files(port, b'Cafe\n'))
            self.assertEqual(self.run_trial(fx), 'OK: 4096 bytes')
        self.assertEqual(fx.wifi[36:40], bytes(4))

    def test_hotspot_answers_a_browser(self):
        fx = self.camera({})
        fx.patience, got = 5, []

        def phone():
            fx.listening.wait(10)
            address = fx.sock.getsockname()
            socket.create_connection(address).close()  # browsers open spare connections
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                'http://%s:%d/' % address, timeout=10
            ) as page:
                got.append((page.status, page.read()))

        thread = threading.Thread(target=phone, daemon=True)
        thread.start()
        self.assertEqual(self.run_trial(fx, 'start_ap'), 'OK: page sent')
        thread.join(10)
        self.assertEqual(got, [(200, b'<h1>Z30 hotspot works</h1><p>This page is from the camera.\n')])
        self.assertEqual(fx.mode, 1)
        ap = fx.ap
        self.assertEqual(
            (ap[0], ap[4:8], ap[8:44].rstrip(b'\0'), ap[44:112].rstrip(b'\0')),
            (6, struct.pack('<I', 1), b'Z30-TEST', b'z30camera'),
        )
        self.assertEqual(
            (ap[112:116], ap[116:120], ap[120:124], ap[124:]),
            (bytes((192, 168, 49, 1)), bytes((255, 255, 255, 0)), bytes((192, 168, 49, 2)), bytes((1, 0, 0, 0))),
        )
        self.assertEqual(fx.log[-4:], [9, 'ap_stop', 'deinit', 'power'])

    def test_hotspot_failures_close_it_again(self):
        for step, text, last in (
            (None, 'No page, no phone', [9, 'ap_stop', 'deinit', 'power']),
            ('bind', f'Fail: bind {REFUSED}', [9, 'ap_stop', 'deinit', 'power']),
            ('select', 'Fail: select -1', [9, 'ap_stop', 'deinit', 'power']),
            ('ap', 'Fail: hotspot 1', ['ap', 'deinit', 'power']),
            ('air', 'Fail: air result 1', ['ap', 'deinit', 'power']),
            ('init_result', 'Fail: init result 3', ['init', 'deinit', 'power']),
            ('silent', 'Fail: init result -1', ['init', 'deinit', 'power']),
            ('init', 'Fail: init 1', ['init', 'deinit', 'power']),
        ):
            with self.subTest(step=step):
                fx = self.camera({}, fail=step)
                self.assertEqual(self.run_trial(fx, 'start_ap'), text)
                self.assertEqual(fx.log[-len(last) :], last)
                self.assertEqual(struct.unpack('<15I', fx.u.mem_read(EVENTS, 60)), tuple(range(100, 115)))

    def test_waits_two_minutes_even_if_select_returns_early(self):
        for fail in (None, 'early'):
            with self.subTest(fail=fail):
                fx = self.camera({}, fail=fail)
                fx.patience = 0
                self.assertEqual(self.run_trial(fx, 'start_ap'), 'No page, no phone')
                passed = (int.from_bytes(fx.u.mem_read(CLOCK, 4), 'little') - 0xFFFFFF00) & 0xFFFFFFFF
                self.assertTrue(120000 <= passed < 135000, passed)

    def test_says_how_far_the_phone_got(self):
        for events, text in (
            ((0x9002, 0x9003), 'seen'),
            ((0x9003, 0x9008), 'password'),
            ((0x9003, 0x9007, 0x9009), 'joined'),
        ):
            with self.subTest(events=events):
                self.assertEqual(self.run_trial(self.camera({}, events=events), 'start_ap'), f'No page, {text}')

    def test_bluetooth_advert(self):
        fx = self.camera({})
        self.assertEqual(self.run_trial(fx, 'start_ble'), 'OK: advert sent')
        self.assertEqual(
            fx.log, [0, 2, 0x2002, 0x2003, 0x2008, 0x2007, 0x2009, 0x200A, 0x1002, 0x2007, 0x2008, 0x200A, 0x200B, 3, 1]
        )
        name = lambda text: b'\x08\x09' + text
        self.assertEqual(
            fx.sent_le[:2],
            [
                (0x2008, name(b'Z30-BLE').ljust(30, b'\0')),
                (0x2007, b'\x02\x01\x06' + name(b'Z30-BLE').ljust(27, b'\0')),
            ],
        )
        self.assertIn('On 120 112233445566', fx.shown)
        self.assertTrue(any(text.startswith('QS 59 1122') for text in fx.shown), fx.shown)
        saved = read_ble_dump.copies(fx.files[LOG_FILE])
        self.assertEqual(
            (sorted(saved), saved[2][1], saved[3][0] - saved[2][0] & 0xFFFFFFFF > 60000), ([2, 3], 1, True)
        )
        self.assertEqual(saved[2][2][0xC13721C4], 48)
        scan, advert = fx.le[0x2007], fx.le[0x2008]
        self.assertEqual((len(advert), len(scan)), (30, 30))
        self.assertEqual((advert[0], advert[1:4], advert[28:]), (27, b'\x16\x2c\xfe', bytes(2)))
        self.assertEqual(
            advert[4:28], bytes((252, 18, 142, 1, 66, *bytes(9), 191, 45, 91, 160, 225, 216, 117, 36, 202, 0))
        )
        self.assertEqual(scan, b'\x02\x01\x06\x08\x09Z30-QSH'.ljust(30, b'\0'))
        self.assertEqual(
            struct.unpack('<4B2HI2HI2I', fx.le[0x2009]), (0, 2, 0, 7, 48, 96, 30000, 160, 240, 0xFFFFFFFF, 0, 0)
        )
        passed = (int.from_bytes(fx.u.mem_read(CLOCK, 4), 'little') - 0xFFFFFF00) & 0xFFFFFFFF
        self.assertTrue(120000 <= passed < 125000, passed)
        self.assertEqual(struct.unpack('<II', fx.u.mem_read(RADIO, 8)), (0, 0x1234))
        self.assertEqual(struct.unpack('<2I', fx.u.mem_read(LE_STARTED, 8)), (0x5678, 0x9ABC))
        fx = self.camera({}, fail='random')
        self.assertEqual(self.run_trial(fx, 'start_ble'), 'OK: advert sent')
        self.assertNotIn(0x1002, fx.log)
        self.assertIn('On 120 C35A30017EC3', fx.shown)
        fx = self.camera({}, fail='stopped')
        self.assertRegex(self.run_trial(fx, 'start_ble'), r'^Stopped after \d$')

    def test_bluetooth_failures_switch_it_off_again(self):
        for fail, text, log in (
            ('in use', 'Fail: radio in use', []),
            (0, 'Fail: radio on 0', [0, 1]),
            (2, 'Fail: bluetooth 0', [0, 2, 3, 1]),
            (0x2007, 'Fail: data 7', [0, 2, 0x2002, 0x2003, 0x2008, 0x2007, 3, 1]),
            (('refuse', 0x2002), 'Fail: address -2', [0, 2, 0x2002, 3, 1]),
            ('off air', 'Off 18 4010 0E03 12', [0, 2, 0x2002, 0x2003, 0x2008, 0x2007, 0x2009, 0x200A, 3, 1]),
            (0x200A, 'Fail: start 7', [0, 2, 0x2002, 0x2003, 0x2008, 0x2007, 0x2009, 0x200A, 3, 1]),
        ):
            with self.subTest(fail=fail):
                fx = self.camera({}, fail=fail)
                self.assertEqual((self.run_trial(fx, 'start_ble'), fx.log), (text, log))
                self.assertEqual(struct.unpack('<I', fx.u.mem_read(RADIO + 4, 4)), (0x1234,))

    def phone(self, fx, status=1, kind=None, **options):
        ours, theirs = socket.socketpair()
        theirs.settimeout(10)
        fx.air = ours
        phone = (kind or sender.Phone)(theirs, status=status)
        for name, value in options.items():
            setattr(phone, name, value)
        self.addCleanup(ours.close)
        phone.start()
        return phone

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_asks_the_phone(self):
        photo = b'\xff\xd8' + bytes(70000)
        address, start = bytes.fromhex('112233445566'), [0, 2, 0x2002, 0x2003, 0x2008, 0x2007, 0x2009, 0x200A]
        end = [0x200B, 3, 1]

        class Gone(sender.Phone):
            def serve(self):
                self.link.need()
                self.link.need()  # both messages of the camera, then it leaves

        for fail, answer, text, tries, log in (
            (None, 1, 'OK: photo sent', 1, [*start, 'open', 'close', *end]),
            (None, 2, 'OK: declined', 1, [*start, 'open', 'close', *end]),
            (None, 5, 'Phone: not possible', 1, [*start, 'open', 'close', *end]),
            ('swapped', 2, 'OK: declined', 2, [*start, 'open', 'open', 'close', *end]),
            ('gone', None, 'Phone closed 0', 1, [*start, 'open', 'close', *end]),
            ('write', 1, 'Fail: send 0', 1, [*start, 'open', 'close', *end]),
            ('data stuck', 1, 'No answer, power off', 1, [*start, 'open']),
            ('no service', None, 'Fail: phone 00FF000D', 6, [*start, *['open'] * 6, *end]),
            ('open error', None, 'Fail: phone 00000016', 6, [*start, *['open'] * 6, *end]),
            ('no link', None, 'Fail: phone 00000002', 6, [*start, *['open'] * 6, *end]),
            ('refused', None, 'Fail: phone EE000001', 6, [*start, *['open'] * 6, *end]),
            ('no end', None, 'No answer, power off', 1, [*start, 'open']),
        ):
            with self.subTest(fail=fail, answer=answer):
                fx = self.camera({PHONE_FILE: b'11:22:33:44:55:66\r\n', PHOTO_FILE: photo}, fail=fail)
                phone = self.phone(fx, answer, Gone if fail == 'gone' else None) if answer or fail == 'gone' else None
                self.assertEqual(self.run_trial(fx, 'start_connect'), text)
                self.assertEqual(fx.log, log)
                self.assertEqual(fx.opened_to, [address, address[::-1]] * (tries // 2) + [address] * (tries % 2))
                # The lookup the core got: Quick Share's service, and the channel attribute.
                self.assertEqual(
                    fx.lookup,
                    b'\x35\x11\x1c'
                    + uuid.UUID('a82efa21-ae5c-3dde-9bbc-f16da7b16c5a').bytes
                    + bytes.fromhex('0064 3503 0900 04'),
                )
                self.assertEqual(struct.unpack('<I', fx.u.mem_read(CORE_QUERY, 4)), (0xC10D5BCC,))
                self.assertEqual(bytes(fx.u.mem_read(CORE_QUERY_SIZE, 2)), b'\x12\x21')
                if text != 'No answer, power off':
                    self.assertEqual(struct.unpack('<21I', fx.u.mem_read(BT_EVENTS, 84)), tuple(range(200, 221)))
                    self.assertEqual(struct.unpack('<I', fx.u.mem_read(RADIO + 4, 4)), (0x1234,))
                saved, query = read_ble_dump.events(fx.files[LOG_FILE])
                self.assertEqual(sum(event == 0xF001 for _, event, _, _ in saved), tries)
                self.assertTrue(query)
                with contextlib.redirect_stdout(io.StringIO()) as out, tempfile.TemporaryDirectory() as tmp:
                    (Path(tmp) / 'log').write_bytes(fx.files[LOG_FILE])
                    self.assertEqual(read_ble_dump.main(Path(tmp) / 'log'), 0)
                self.assertIn('F001 open: try', out.getvalue())
                self.assertNotIn('?', out.getvalue())
                if text.startswith(('OK', 'Phone: ')):
                    phone.join(10)
                    self.assertIsNone(phone.error)
                    self.assertEqual((phone.meta[1], phone.meta[4]), (b'DSC_2218.JPG', len(photo)))
                    self.assertTrue(phone.file == (photo if answer == 1 else None))
                    self.assertTrue(any(shown.startswith('See phone, PIN ') for shown in fx.shown), fx.shown)
                    self.assertIn('F105 the phone', out.getvalue())
                    for secret in (*phone.link.receive_keys, *phone.link.send_keys):  # nor in the memory
                        self.assertNotIn(secret[:8], fx.files[LOG_FILE])
                        self.assertNotIn(secret[:8], bytes(fx.u.mem_read(self.state, tcp_test.STATE_BYTES)))

    def over_wifi(self, *cases):
        photo = b'\xff\xd8' + secrets.token_bytes(1_000_000)
        for fail, plain, network in cases:
            with self.subTest(fail=fail, plain=plain):
                fx = self.camera({PHONE_FILE: b'11:22:33:44:55:66\r\n', PHOTO_FILE: photo}, fail=fail, chunk=50000)
                phone = self.phone(fx, hosts=1, plain=plain)
                self.assertEqual(self.run_trial(fx, 'start_connect'), 'OK: photo sent')
                phone.join(10)
                self.assertIsNone(phone.error)
                self.assertTrue(phone.file == photo)
                moved = phone.moved
                self.assertEqual(moved, fail in (None, 'join twice'))
                calls = [name for name in fx.log if isinstance(name, str)]
                self.assertEqual([name for name in calls if name in ('wifi', 'join', 'netif')], network)
                if fail != 'wifi':
                    self.assertIn('leave', calls)
                if moved:
                    self.assertEqual(
                        fx.wifi, b'DIRECT-ab'.ljust(36, b'\0') + struct.pack('<I', 1) + b'secret-pw'.ljust(68, b'\0')
                    )
                self.assertEqual(struct.unpack('<I', fx.u.mem_read(RADIO, 4)), (0,))
                self.assertEqual(struct.unpack('<15I', fx.u.mem_read(EVENTS, 60)), tuple(range(100, 115)))
                self.assertNotIn(90, fx.opened)
                self.assertEqual((fx.held, fx.records), ([5, -5], set()))
                for memory in (fx.files[LOG_FILE], bytes(fx.u.mem_read(self.state, tcp_test.STATE_BYTES))):
                    self.assertNotIn(b'secret-pw', memory)
                self.assertFalse(any('secret' in shown for shown in fx.shown))
                with contextlib.redirect_stdout(io.StringIO()) as out, tempfile.TemporaryDirectory() as tmp:
                    (Path(tmp) / 'log').write_bytes(fx.files[LOG_FILE])
                    read_ble_dump.main(Path(tmp) / 'log')
                self.assertNotIn('?', out.getvalue())
                joined = [line for line in out.getvalue().splitlines() if 'network: joined' in line]
                self.assertEqual(
                    [line.split()[-1] == '00000001' for line in joined],
                    [] if fail == 'wifi' else [fail in (None, 'join twice', 'no address')],
                )

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_photo_goes_over_the_phones_wifi(self):
        self.over_wifi((None, True, ['wifi', 'join', 'netif']), ('join twice', True, ['wifi', 'join', 'join', 'netif']))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_second_photo_goes_over_the_phones_new_wifi(self):
        photo = b'\xff\xd8' + secrets.token_bytes(1_000_000)
        for fail, second in ((None, True), ('other connect', False)):  # without the change: Bluetooth, as on the camera
            fx = self.camera({PHONE_FILE: b'11:22:33:44:55:66\r\n', PHOTO_FILE: photo}, fail=fail, chunk=50000)
            for moved in (True, second, second):
                phone = self.phone(fx, hosts=1, plain=True)
                fx.posted.clear()
                self.assertEqual(self.run_trial(fx, 'start_connect'), 'OK: photo sent')
                phone.join(10)
                self.assertIsNone(phone.error)
                self.assertTrue(phone.file == photo)
                self.assertEqual(phone.moved, moved, fail)

    def test_core_forgets_an_address(self):
        """Our code in the network core's connect, with the core's own program and an address table."""
        fx = self.camera({PHONE_FILE: b'11:22:33:44:55:66\r\n', PHOTO_FILE: b'\xff\xd8\xff'}, fail='refused')
        self.run_trial(fx, 'start_connect')
        patched = bytes(fx.u.mem_read(CORE_CONNECT, 8))
        self.assertEqual(patched[:4], bytes.fromhex('00490847'))
        code = struct.unpack('<I', patched[4:])[0] & ~1
        self.assertTrue(self.state < code < self.state + tcp_test.STATE_BYTES and code % 64 == 0)
        table, entry, stack, socket_, protocol = 0xC1201580, 0xC1300000, 0xC1408000, 0xC1410000, 0xC1420000
        for known, wanted, left, result in (
            ((192, 168, 49, 1), (192, 168, 49, 1), 0, 0),
            ((10, 0, 0, 1), (192, 168, 49, 1), entry, 0xFFFFFFFF),
        ):
            u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
            u.mem_map(0xC1000000, 0x500000)
            u.mem_write(0xC1000000, self.stock[0x11C9E69C - 0x10020000 :][:0x204A00])
            self.assertEqual(bytes(u.mem_read(CORE_CONNECT, 8)), CORE_CONNECT_END)
            u.mem_write(CORE_CONNECT, patched)
            u.mem_map(code & ~0xFFF, 0x1000)
            u.mem_write(code, bytes(fx.u.mem_read(code, 128)))
            u.mem_write(table, struct.pack('<4I', 0x800, entry, entry, 0))
            u.mem_write(entry + 0x1C, struct.pack('<HBB4B', 0x800, 4, 0, *known))
            u.mem_write(entry + 0x40, bytes.fromhex('010006d6ea07d58f8d'))
            u.mem_write(entry + 0x58, bytes((1, 1, 0xE1, 0x2E)))
            u.mem_write(stack + 0x14, struct.pack('<HBB4B', 0x800, 4, 0, *wanted))
            u.mem_write(socket_ + 8, struct.pack('<I', 0x77))
            calls = []

            def step(_, address, *__):
                reg = lambda r: u.reg_read(r)
                if address in (
                    0xC107A12A,
                    0xC107A210,
                    0xC1084B14,
                    0xC10875A8,
                    0xC1079A0E,
                    0xC1079A28,
                ):  # locks, error number, free
                    u.reg_write(UC_ARM_REG_R0, 0)
                    u.reg_write(UC_ARM_REG_PC, reg(UC_ARM_REG_LR))
                elif address == protocol:
                    calls.append(
                        (
                            reg(UC_ARM_REG_R0),
                            reg(UC_ARM_REG_R1),
                            reg(UC_ARM_REG_R2),
                            reg(UC_ARM_REG_R3),
                            reg(UC_ARM_REG_SP),
                        )
                    )
                    u.reg_write(UC_ARM_REG_R0, 5)
                    u.reg_write(UC_ARM_REG_PC, reg(UC_ARM_REG_LR))
                elif address == CORE_CONNECT + 8:
                    calls.append((reg(UC_ARM_REG_R0), reg(UC_ARM_REG_SP)))
                    u.emu_stop()

            u.hook_add(UC_HOOK_CODE, step)
            for register, value in (
                (UC_ARM_REG_SP, stack),
                (UC_ARM_REG_R3, 0x1234),
                (UC_ARM_REG_R4, protocol | 1),
                (UC_ARM_REG_R5, socket_),
            ):
                u.reg_write(register, value)
            u.emu_start(CORE_CONNECT | 1, 0, count=100000)
            self.assertEqual(calls, [(0x77, 4, stack, 0x1234, stack), (5, stack)])
            self.assertEqual(struct.unpack('<I', u.mem_read(table + 4, 4))[0], left)
            self.assertEqual(struct.unpack('<2I', u.mem_read(code + 64, 8)), (1, result))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_photo_stays_encrypted_if_the_phone_wants_it(self):
        self.over_wifi((None, False, ['wifi', 'join', 'netif']))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_photo_goes_over_bluetooth_when_the_network_fails(self):
        self.over_wifi(('join', True, ['wifi', *['join'] * 4]), ('wifi', True, ['wifi']))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_photo_goes_over_bluetooth_when_joining_never_ends(self):
        self.over_wifi(('no join', True, ['wifi', *['join'] * 4]), ('no address', True, ['wifi', 'join', 'netif']))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_photo_goes_over_bluetooth_when_joining_is_refused(self):
        self.over_wifi(('join result', True, ['wifi', *['join'] * 4]))

    def test_connection_trial_needs_a_photo(self):
        for photo, text in (
            (None, 'Fail: no photo'),
            (b'', 'Fail: photo file'),
            (b'\xff\xd8', 'Fail: photo file'),
            (b'GIF89a', 'Fail: photo file'),
        ):
            with self.subTest(photo=photo):
                fx = self.camera({PHONE_FILE: b'11:22:33:44:55:66', **({} if photo is None else {PHOTO_FILE: photo})})
                self.assertEqual((self.run_trial(fx, 'start_connect'), fx.held), (text, [5, -5]))
                self.assertEqual(fx.log, [])
                self.assertNotIn(90, fx.opened)

    def test_playback_menu_row(self):
        fx = self.camera({PHOTO_FILE: b'\xff\xd8\xff'})
        u, row = fx.u, self.report['features']['tcp_test_playback']
        (header,) = struct.unpack('<I', u.mem_read(ui.PLAYBACK_MENU + 40, 4))
        meta = struct.unpack('<7I', u.mem_read(header, 28))
        old = fx.stock.words(fx.stock.rom(header), 7)
        self.assertEqual((meta[:3], meta[5], old[5]), (old[:3], 0x7000E, 0x7000D))
        # The 13 stock rows and their events stay as they are, in both tables.
        count = ui.PLAYBACK_ROWS
        self.assertEqual(bytes(u.mem_read(meta[4], count * 4)), fx.stock.read(old[4], count * 4))
        # The stock row constructor, once per language: it gets our row with that font's flags and the label in its slot.
        labels = []
        hooks = [
            u.hook_add(
                UC_HOOK_CODE, lambda *_: (labels.append(1), fx.ret(0)), begin=self.fn['labels'], end=self.fn['labels']
            )
        ]
        for language, flags in (
            (2, ui.TEXT_ROW),
            (SIMPLIFIED, ui.UTF16_ROW),
            (TRADITIONAL, ui.UTF16_ROW),
            (2, ui.TEXT_ROW),
        ):
            fx.settings[LANGUAGE_KEY] = language
            (table,) = struct.unpack('<I', u.mem_read(header + 12, 4))
            self.assertEqual(bytes(u.mem_read(table, count * 28)), fx.stock.read(old[3], count * 28))
            for number in (0, count):
                labels.clear()
                seen = []
                stop = u.hook_add(
                    UC_HOOK_CODE,
                    lambda *_: (
                        seen.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2))),
                        u.emu_stop(),
                    ),
                    begin=ROW_BUILD + 8,
                    end=ROW_BUILD + 8,
                )
                for register, value in (
                    (UC_ARM_REG_SP, native_runtime.STACK + 0xF0000),
                    (UC_ARM_REG_R0, ui.PLAYBACK_MENU),
                    (UC_ARM_REG_R1, table + 28 * number),
                    (UC_ARM_REG_R2, 0x1234),
                    (UC_ARM_REG_R3, number),
                ):
                    u.reg_write(register, value)
                u.emu_start(ROW_BUILD | 1, 0, count=100000)
                u.hook_del(stop)
                (now,) = struct.unpack('<I', u.mem_read(header + 12, 4))
                self.assertEqual(
                    (len(seen), seen[0][1], seen[0][2], len(labels)),
                    (1, now + 28 * number, 0x1234, int(number == count)),
                )
            self.assertEqual(
                struct.unpack('<7I', u.mem_read(now + 28 * count, 28)),
                (row['label_slot'], 0xFFFF, 0xFFFF, 3, flags, 0xFFFF, row['control_id']),
            )
        for used in hooks:
            u.hook_del(used)
        self.assertEqual(row['label_slot'], self.control['text_slots']['root'])

    def test_playback_menu_choice(self):
        fx = self.camera({PHOTO_FILE: b'\xff\xd8\xff'})
        # Back closes the menu and sends nothing.
        for event in (0x24F, 0x251, 0x255):
            self.assertTrue(self.choose(fx, NEWEST, event))
        self.assertEqual((fx.posted, self.status(fx)), ([], 'Not run'))
        # Nothing to send: a film, a photo only as NEF, nothing shown. The menu closes all the same.
        for shown in (FILM | 6, OLDER | 1, 0):
            self.assertTrue(self.choose(fx, shown))
            self.assertEqual((fx.posted, self.status(fx)), ([], f'No JPG {shown:08X}'))
        # The NEF of a pair, with each of the OK keys; choosing it again while it is sent changes nothing.
        for event in sorted(ui.PLAYBACK_OK):
            self.assertTrue(self.choose(fx, NEWEST | 1, event))
            self.assertEqual((len(fx.posted), self.status(fx)), (1, 'Starting'))

    @unittest.skipUnless(sender, 'needs the cryptography package')
    def test_playback_sends_the_shown_photo(self):
        fx = self.camera(
            {PHONE_FILE: b'11:22:33:44:55:66\r\n', PHOTO_FILE: b'\xff\xd8' + bytes(70000), OLDER_FILE: b'\xff\xd8older'}
        )
        for shown, name, start in (
            (OLDER, b'DSC_2217.JPG', 'playback'),
            (0, b'DSC_2218.JPG', 'menu'),
        ):  # then the menu: the newest again
            phone = self.phone(fx)
            fx.posted.clear()
            if start == 'playback':
                self.assertTrue(self.choose(fx, shown))
                text = self.run_task(fx)
            else:
                text = self.run_trial(fx, 'start_connect')
            phone.join(10)
            self.assertIsNone(phone.error)
            self.assertEqual((text, phone.meta[1]), ('OK: photo sent', name))
            saved, _ = read_ble_dump.events(fx.files[LOG_FILE])
            self.assertEqual([a for _, event, a, _ in saved if event == 0xF002], [shown])

    def test_sends_to_the_chosen_phone(self):
        names = b'\xef\xbb\xbf11:22:33:44:55:66 First\r\n\r\nA1-B2-C3-D4-E5-F6  \xe6\x89\x8b\xe6\x9c\xba 2\r\n112233445577\r\n'
        fx = self.camera({PHONE_FILE: names, PHOTO_FILE: b'\xff\xd8\xff'}, fail='refused')
        f = {k: int(v, 16) for k, v in self.trial['functions'].items()}
        rows = lambda: [
            bytes(fx.u.mem_read(self.state + tcp_test.PHONE_LIST + i * 24, 24)).split(b'\0')[0] for i in range(7)
        ]
        fx.call(f['start_phones'])
        self.assertEqual(fx.call(f['pick_phone'], (1,)), 0)  # the list is not there yet
        self.run_task(fx, 3000000)
        self.assertEqual(rows(), [b'First', b'?? 2', b'112233445577', *[b''] * 4])
        self.assertEqual([fx.call(f['pick_phone'], (row,)) for row in (3, 7, 1)], [0, 0, 1])
        self.assertEqual(bytes(fx.u.mem_read(self.state + tcp_test.PHONE_TEXT, 5)), b'?? 2\0')
        fx.posted.clear()
        self.assertEqual(self.run_trial(fx, 'start_connect'), 'Fail: phone EE000001')
        self.assertEqual(fx.opened_to[0], bytes.fromhex('a1b2c3d4e5f6'))
        fx.files[PHONE_FILE] = b'nonsense'
        fx.call(f['start_phones'])
        self.run_task(fx, 3000000)
        self.assertEqual((rows()[0], fx.call(f['pick_phone'], (0,))), (b'Check PHONE.TXT', 0))

    def test_connection_trial_touches_nothing_when_something_is_wrong(self):
        for files, fail, text, log in (
            ({}, None, 'Fail: PHONE.TXT', []),
            ({PHONE_FILE: b'11:22:33:44:55'}, None, 'Fail: PHONE.TXT', []),
            ({PHONE_FILE: b'11:22:33:44:55:66:77'}, None, 'Fail: PHONE.TXT', []),
            ({PHONE_FILE: b'112233445566'}, 'other program', 'Fail: core program', [0, 1]),
            ({PHONE_FILE: b'112233445566'}, 0, 'Fail: radio on 0', [0, 1]),
            ({PHONE_FILE: b'112233445566'}, 2, 'Fail: bluetooth 0', [0, 2, 3, 1]),
        ):
            with self.subTest(files=files, fail=fail):
                fx = self.camera({PHOTO_FILE: b'\xff\xd8\xff', **files}, fail=fail)
                before = bytes(fx.u.mem_read(CORE_QUERY, 4)) + bytes(fx.u.mem_read(CORE_QUERY_SIZE, 2))
                self.assertEqual((self.run_trial(fx, 'start_connect'), fx.log), (text, log))
                self.assertEqual(bytes(fx.u.mem_read(CORE_QUERY, 4)) + bytes(fx.u.mem_read(CORE_QUERY_SIZE, 2)), before)
                self.assertEqual(struct.unpack('<21I', fx.u.mem_read(BT_EVENTS, 84)), tuple(range(200, 221)))

    def test_renames_the_stock_advert(self):
        for fail, text, log in (
            ('pairing', 'Renamed 112233445566', [0x2007, 0x2008, 0x200A]),
            ('classic', 'Stock sent no LE', []),
            (None, 'Stock BT stayed off', []),
        ):
            with self.subTest(fail=fail):
                fx = self.camera({}, fail=fail)
                self.assertEqual((self.run_trial(fx, 'start_name'), fx.log), (text, log))
                self.assertIn('Open pairing screen', fx.shown)
                self.assertEqual(struct.unpack('<I', fx.u.mem_read(RADIO + 4, 4)), (0x1234,))
                if log:
                    self.assertEqual(sorted(read_ble_dump.copies(fx.files[LOG_FILE])), [0, 1])
                    self.assertEqual(fx.le[0x2008], b'\x08\x09Z30-BLE'.ljust(30, b'\0'))
                    self.assertEqual(fx.le[0x2007], b'\x02\x01\x06\x08\x09Z30-BLE'.ljust(30, b'\0'))

    def test_task_failure(self):
        fx = self.camera({}, fail='task')
        for _ in range(2):
            fx.call(int(self.trial['functions']['start'], 16))
            self.assertEqual((self.status(fx), fx.posted), ('Fail: task', []))

    def test_menu_page(self):
        fx = self.camera({})
        u, redraws = fx.u, []

        def slot(ascii):
            def run(*_):
                pointer, number = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
                if not ascii:
                    (pointer,) = struct.unpack('<I', u.mem_read(pointer, 4))
                fx.slots[number] = bytes(u.mem_read(pointer, 32)).split(b'\0')[0].decode('ascii', 'replace')
                fx.ret(0)

            return run

        for address, action in (
            (self.fn['text'], slot(False)),
            (self.fn['text_ascii'], slot(True)),
            (0x1045F732, lambda *_: fx.ret(0)),
            (0x1045D54C, lambda *_: fx.ret(0)),
            (0x10453FAC, lambda *_: (redraws.append(1), fx.ret(0))),
        ):
            u.hook_add(UC_HOOK_CODE, action, begin=address, end=address)
        state = fx.call(self.fn['ensure'])
        page, phones = state + self.control['page_offset'], self.report['features']['tcp_test_phones']
        functions = {k: int(v, 16) & ~1 for part in (self.control, phones) for k, v in part['functions'].items()}
        fx.call(functions['tcptst_open'])
        slots = self.control['text_slots']
        shown = lambda: ([fx.slots[s] for s in slots['labels'][:7]], [fx.slots[s] for s in slots['marks'][:7]])
        self.assertEqual(
            (fx.slots[slots['title']], *shown()),
            (
                'Quick Share',
                [
                    'Phone',
                    'Send newest',
                    'Result',
                    'Start TCP test',
                    'Start hotspot',
                    'Start BLE advert',
                    'Rename stock advert',
                ],
                ['First saved', '', 'Not run', '', '', '', ''],
            ),
        )
        for row, posts in ((2, 0), (1, 1)):
            u.mem_write(page + 22, struct.pack('<2H', row, 0))
            fx.call(functions['tcptst_action'], (page,))  # what the framework's route calls for OK
            self.assertEqual((len(fx.posted), len(redraws)), (posts, posts + 1))
        self.assertEqual(shown()[1], ['First saved', '', 'Starting', '', '', '', ''])
        # The list of phones: opened from the first row, which shows the choice afterwards.
        fx.call(int(self.trial['functions']['event'], 16) & ~1)  # that trial: no PHONE.TXT
        fx.files[PHONE_FILE] = b'11:22:33:44:55:66 First\n11:22:33:44:55:67 Second\n'
        self.assertEqual(self.status(fx), 'Fail: PHONE.TXT')
        waited = u.hook_add(
            UC_HOOK_CODE,
            lambda *_: u.reg_write(UC_ARM_REG_PC, int(self.trial['functions']['event'], 16)),
            begin=EVENT_POST,
            end=EVENT_POST,
        )
        u.mem_write(page + 22, struct.pack('<2H', 0, 0))
        fx.call(functions['tcptst_action'], (page,))
        u.hook_del(waited)
        self.assertEqual([fx.slots[s] for s in phones['text_slots']['labels']], list('1234567'))
        self.assertEqual([fx.slots[s] for s in phones['text_slots']['marks']], ['First', 'Second', *[''] * 5])
        self.assertFalse(
            set(phones['text_slots']['labels'] + phones['text_slots']['marks']) & set(slots['labels'] + slots['marks'])
        )
        phone_page, returned = state + phones['page_offset'], []
        u.hook_add(
            UC_HOOK_CODE,
            lambda *_: (returned.append(1), fx.ret(0)),
            begin=self.fn['page_return'],
            end=self.fn['page_return'],
        )
        for row, back in ((2, 0), (1, 1)):  # an empty row does nothing
            u.mem_write(phone_page + 22, struct.pack('<2H', row, 0))
            fx.call(functions['tcpph_action'], (phone_page,))
            self.assertEqual(len(returned), back)
        fx.call(functions['tcptst_page_labels'])
        self.assertEqual(shown()[1][0], 'Second')
        fx.slots.clear()
        fx.call(self.fn['labels'])
        self.assertFalse(set(fx.slots) & {s for pool in SHARED_POOLS.values() for s in pool['slots']})
        self.assertEqual(fx.slots[slots['root']], 'Quick Share')

    def test_reads_any_file_of_the_folder_over_usb(self):
        data = bytes(range(256)) * 5
        fx = self.camera({LOG_FILE: data, WIFI_FILE: b'secret'})
        u, sent, answers = fx.u, [], []
        f = {k: int(v, 16) for k, v in self.plan.features['ptp_read_name']['functions'].items()}
        for address, action in (
            (px.DATA_BUFFER, lambda: 0xC5000000),
            (px.DATA_CAPACITY, lambda: 1000),
            (
                px.SEND_DATA,
                lambda: sent.append(bytes(u.mem_read(u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)))) or 1,
            ),
            (px.RESPOND, lambda: answers.append(u.reg_read(UC_ARM_REG_R1)) or 0),
        ):
            u.hook_add(UC_HOOK_CODE, lambda *_, action=action: fx.ret(action()), begin=address, end=address)
        fx.map(0xC5000000, 0x2000)
        fx.map(px.DEBUG_STATE_CELL, 4)
        for made in (0, 0xC5001800):  # without and with the resident's own state block
            u.mem_write(px.DEBUG_STATE_CELL, struct.pack('<I', made))
            self.assertEqual(fx.call(f['install']), 1)  # card loader init success, both state paths
            (state,) = struct.unpack('<I', u.mem_read(px.DEBUG_STATE_CELL, 4))
            self.assertEqual(state == made, bool(made))
            self.assertEqual(struct.unpack('<I', u.mem_read(state + px.S_EXT_HANDLER, 4))[0], f['handler'])
        self.assertEqual(fx.call(f['handler'], (0x9FFA,)), 0)
        record = struct.unpack('<7I', u.mem_read(fx.call(f['handler'], (ptp_read_name.OP_READ_NAMED,)), 28))
        self.assertEqual(record[:5], (ptp_read_name.OP_READ_NAMED, 1, 0, 0, f['read']))

        def read(name, *rest):
            sent.clear()
            answers.clear()
            u.mem_write(
                0xC5001000,
                struct.pack('<IHHI', 24 + 4 * len(rest), 1, record[0], 1)
                + name.ljust(12, b'\0')
                + struct.pack(f'<{len(rest)}I', *rest),
            )
            fx.call(record[4], (0, 0xC5001000))
            return b''.join(sent), answers[0]

        name = LOG_FILE.rsplit('\\', 1)[1].encode()
        self.assertEqual(read(name, 0, 4096), (data[:1000], px.OK))
        self.assertEqual(read(name, 1000, 4096), (data[1000:], px.OK))
        self.assertEqual(read(name, 1280, 4096), (b'', px.OK))
        self.assertEqual(read(b'NONE.LOG', 0, 100), (b'', px.GENERAL_ERROR))
        for bad in (b'', b'LINUX\\A', b'../A', b'A:B', b'A B', b'\xffA'):
            self.assertEqual(read(bad, 0, 100), (b'', px.INVALID_PARAMETER), bad)
        self.assertEqual(read(name, 0), (b'', px.INVALID_PARAMETER))

    def test_buffers_start_on_a_cache_line(self):
        self.assertEqual(self.state % 64, 0)

    def test_refused_builds(self):
        for options in (dict(menu_tab=False), dict(presets=('shutter-sound', 'subject-shield'))):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'TCP trial needs'):
                self.make(**options)


if __name__ == '__main__':
    unittest.main()
