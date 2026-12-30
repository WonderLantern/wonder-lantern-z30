# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Z30 Thumb code against an in-memory B31M radio and an independent TLS receiver.

No socket, network interface, captured traffic or attached camera. Only the
receiver and hardware are modelled. The menu, worker, sender and TLS are ARM.
"""

import gzip
import ipaddress
import plistlib
import ssl
import struct
import sys
import unittest
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_airdrop_lan as lan
import test_awdl_frame as frame
import test_awdl_mdns as dns
from test_awdl_worker import ARM926Worker
import test_tcp_test as trial
from unicorn import UC_HOOK_MEM_READ

CONFIG = r'A:\Z30\LINUX\AWDL.BIN'
MBOX = 0xC1210400
BLE = bytes.fromhex('02 01 06 17 ff 4c 00 05 12') + bytes(8) + b'\x01' + bytes(12)
GROUP = ipaddress.IPv6Address('ff02::fb').packed
SERVER_PORT = 55031
MASK = 0xFFFFFFFF
CAM = bytes.fromhex('025a33300101')
CAM_IP = ipaddress.IPv6Address('fe80::5a:33ff:fe30:101').packed
PHOTO = (trial.ROOT / 'src/wl_builder/samples/3.jpg').read_bytes()


def checksum(src, dst, proto, payload):
    b = src + dst + struct.pack('!II', len(payload), proto) + payload + bytes(len(payload) & 1)
    n = sum(struct.unpack(f'!{len(b) // 2}H', b))
    while n >> 16:
        n = (n & 0xFFFF) + (n >> 16)
    return (~n) & 0xFFFF


class Receiver:
    def __init__(self, test, mode):
        self.t, self.mode = test, mode
        self.rx = deque([frame.peer_action()])
        if mode == 'windows':
            # Off channel for slots 0..9. First legal multicast is slot 10.
            self.rx[0] = self.rx[0].replace(bytes([149, 128]) * 16, bytes([6, 81]) * 10 + bytes([149, 128]) * 6)
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = test.context.wrap_bio(self.incoming, self.outgoing, server_side=True)
        self.plain = b''
        self.seq, self.ack = 0xFFFFFFFD, 0
        self.frames = self.syns = self.loss = self.retries = self.ns = self.queries = 0
        self.actions, self.paths = [], []
        self.fin = self.secure = self.closed = False

    def packet(self, proto, payload, dst=CAM_IP, bad=False, mac=frame.REMOTE):
        self.frames += 1
        word = {6: 16, 17: 6, 58: 2}[proto]
        check = checksum(dns.IP, dst, proto, payload) or 0xFFFF
        payload = payload[:word] + struct.pack('!H', check ^ bad) + payload[word + 2 :]
        ip = struct.pack('!IHBB', 6 << 28, len(payload), proto, 255) + dns.IP + dst + payload
        target = b'\x33\x33' + dst[-4:] if dst[0] == 255 else CAM
        raw = b'\x88' + bytes(3) + target + mac + frame.BSSID
        raw += struct.pack('<HH', (self.frames & 0xFFF) << 4, 0) + frame.QOS[26:36]
        self.rx.append(raw + struct.pack('<H', self.frames & 0xFFFF) + b'\0\0\x86\xdd' + ip)

    def mdns(self):
        self.queries += 1
        answer = dns.response(dns.ptr(), dns.srv(port=SERVER_PORT), dns.aaaa())
        udp = struct.pack('!4H', 5353, 5353, len(answer) + 8, 0) + answer
        if self.mode == 'noise':
            self.packet(17, udp, GROUP, bad=True)
            self.packet(17, udp, GROUP, mac=bytes.fromhex('aabbccddee04'))
            return
        ns = b'\x87' + bytes(7) + CAM_IP + b'\1\1' + frame.REMOTE
        self.packet(58, ns, bytes.fromhex('ff0200000000000000000001ff') + CAM_IP[-3:])
        self.packet(17, udp, GROUP)

    def reply(self, data=b'', syn=False):
        options = struct.pack('!BBH', 2, 4, 357) if syn else b''
        flags = 0x12 if syn else 0x18 if data else 0x10
        h = struct.pack(
            '!HHIIBBHHH', SERVER_PORT, self.port, self.seq, self.ack, (20 + len(options)) << 2, flags, 4096, 0, 0
        )
        self.packet(6, h + options + data)
        self.seq = (self.seq + len(data) + syn) & MASK

    def send(self, raw):
        t = self.t
        t.assertEqual(raw[10:22], CAM + frame.BSSID)
        if raw[0] == 0xD0:
            self.actions.append(raw[30])
            return
        t.assertEqual(raw[0], 0x88)
        t.assertEqual(raw[26:36], frame.QOS[26:36])
        t.assertEqual(raw[38:42], bytes.fromhex('000086dd'))
        ip, data = raw[42:], raw[82:]
        proto, src, dst = ip[6], ip[8:24], ip[24:40]
        t.assertEqual(src, CAM_IP)
        t.assertEqual(len(data), int.from_bytes(ip[4:6], 'big'))
        t.assertEqual(checksum(src, dst, proto, data), 0)
        if proto == 17:
            if self.mode == 'windows':
                self.t.assertGreaterEqual(len(self.actions), 10)
            t.assertEqual(dst, GROUP)
            t.assertEqual(raw[4:10], b'\x33\x33' + GROUP[-4:])
            t.assertEqual(struct.unpack('!HHH', data[:6]), (5353, 5353, len(data)))
            t.assertIn(dns.SERVICE, data)
            self.mdns()
            return
        t.assertEqual((raw[4:10], dst), (frame.REMOTE, dns.IP))
        if proto == 58:
            t.assertEqual((data[:2], data[4:]), (b'\x88\0', b'\x60\0\0\0' + CAM_IP + b'\x02\x01' + CAM))
            self.ns += 1
            return
        t.assertEqual(proto, 6)
        port, server, seq, ack, head, flags = struct.unpack('!HHIIBB', data[:14])
        t.assertEqual(server, SERVER_PORT)
        if flags & 2:
            self.syns += 1
            self.port = port
            self.ack = (seq + 1) & MASK
            t.assertEqual(data[20:24], struct.pack('!BBH', 2, 4, 384))
            if self.mode != 'loss' or self.syns > 1:
                self.reply(syn=True)
            return
        t.assertEqual(self.port, port)
        self.fin |= bool(flags & 1)
        body = data[(head >> 4) * 4 :]
        if not body:
            return
        t.assertLessEqual(len(body), 357)
        if self.mode == 'loss' and len(self.paths) == 2 and not self.loss:
            self.loss = seq
            return
        if seq != self.ack:
            self.reply()
            return
        if seq == self.loss:
            self.retries += 1
        self.ack = (self.ack + len(body)) & MASK
        self.reply()
        self.incoming.write(body)
        try:
            if not self.secure:
                self.tls.do_handshake()
                self.secure = True
                t.assertEqual(self.tls.getpeercert(binary_form=True), t.cert)
            while True:
                part = self.tls.read()
                if not part:
                    self.closed = True
                    break
                self.plain += part
                self.http()
        except ssl.SSLWantReadError:
            pass
        except ssl.SSLError:
            if self.mode != 'pin':
                raise
        while self.outgoing.pending:
            self.reply(self.outgoing.read(319))

    def http(self):
        raw, sep, body = self.plain.partition(b'\r\n\r\n')
        if not sep:
            return
        t = self.t
        request, *lines = raw.split(b'\r\n')
        fields = dict(l.split(b': ', 1) for l in lines)
        if len(body) < int(fields[b'Content-Length']):
            return
        t.assertEqual(len(body), int(fields[b'Content-Length']))
        host = f'[{ipaddress.IPv6Address(dns.IP).exploded}]:{SERVER_PORT}'
        t.assertEqual(fields[b'Host'], host.encode())
        which = [b'Discover', b'Ask', b'Upload'][len(self.paths)]
        self.paths.append(which)
        self.plain = b''
        t.assertEqual(request, b'POST /' + which + b' HTTP/1.1')
        response, status = b'', b'200 OK'
        if which == b'Discover':
            t.assertEqual(plistlib.loads(body), {})
            response = plistlib.dumps({'ReceiverComputerName': 'Offline peer'}, fmt=plistlib.FMT_BINARY)
        elif which == b'Ask':
            t.assertEqual(plistlib.loads(body)['Files'][0]['FileBomPath'], './DSC_2217.JPG')
            if self.mode == 'reject':
                status = b'403 Forbidden'
        else:
            t.assertEqual(fields[b'Content-Type'], b'application/x-cpio')
            archive = gzip.decompress(body)
            start = 76 + int(archive[59:65], 8)
            t.assertEqual(archive[76:start], b'./DSC_2217.JPG\0')
            t.assertTrue(archive[start:-87] == PHOTO)
            t.assertEqual(archive[-11:], b'TRAILER!!!\0')
        self.tls.write(b'HTTP/1.1 %s\r\nContent-Length: %d\r\n\r\n' % (status, len(response)) + response)


@unittest.skipUnless(lan.BEAR.is_file(), 'needs bearssl-0.6.tar.gz')
class AwdlSessionTests(trial.TcpFixture):
    setUp = lan.AirDropLanTests.setUp

    @staticmethod
    def module():
        return lan.build_airdrop.compile_code(lan.BEAR, awdl=True)[0]

    def exchange(self, mode):
        radio = Receiver(self, mode)
        peer = self.peer if mode != 'pin' else lan.ad.identity()[1]
        conf = lan.ad.make_native_config(peer, self.key, self.cert)
        fx = self.camera({CONFIG: conf, trial.OLDER_FILE: PHOTO, trial.PHOTO_FILE: b'\xff\xd8other'})
        u = fx.u
        fx.map(MBOX, 640)
        header = struct.pack('<8I', 0x4D313342, 0x30000 if mode == 'v3' else 0x10000, 1, 42, 0, 0, MASK, MASK)
        u.mem_write(MBOX, header)
        seen = []
        core = ARM926Worker(lambda: radio.rx.popleft() if radio.rx else None, radio.send)

        def worker(*_):
            _, _, _, beat, cmd, n, req, done = struct.unpack('<8I', u.mem_read(MBOX, 32))
            if mode in ('stale', 'v3'):
                return
            if req != done and mode == 'timeout':
                return
            u.mem_write(MBOX, core.poll(u.mem_read(MBOX, 640)))
            if req == done:
                return
            seen.append(req)
            self.assertEqual(req, len(seen))
            self.assertIn(cmd, (1, 2))
            self.assertLessEqual(n, 504)
            if mode == 'badlen':
                u.mem_write(MBOX + 32, struct.pack('<I', 505))

        u.hook_add(UC_HOOK_MEM_READ, worker, begin=MBOX, end=MBOX)
        row = self.report['features']['airdrop_playback']['row']
        self.assertTrue(self.choose(fx, trial.OLDER | 1, row=row))
        self.assertTrue(self.choose(fx, trial.NEWEST))
        self.assertEqual(len(fx.posted), 1)
        status = self.run_task(fx)
        self.assertEqual(fx.le[0x2007], BLE)
        self.assertEqual(fx.le[0x2008], bytes(30))
        self.assertEqual(fx.log[-3:], [0x200B, 3, 1])
        self.assertFalse(fx.opened_to or fx.joins or fx.opened or fx.sock)
        self.assertEqual(fx.held, [5, -5])
        self.assertEqual(struct.unpack('<2I', u.mem_read(trial.LE_STARTED, 8)), (0x5678, 0x9ABC))
        memory = bytes(u.mem_read(self.state, trial.tcp_test.STATE_BYTES))
        for secret in (conf[14:46], conf[46:78]):
            self.assertNotIn(secret, memory)
        if mode in ('stale', 'v3'):
            self.assertEqual(bytes(u.mem_read(MBOX, 32)), header)
        if mode == 'timeout':
            self.assertEqual(int.from_bytes(u.mem_read(MBOX + 24, 4), 'little'), 1)
        return status, radio

    def test_real_jpeg_with_syn_and_upload_loss(self):
        status, radio = self.exchange('loss')
        self.assertEqual(status, 'OK: AirDrop HTTP 200')
        self.assertEqual((radio.syns, radio.ns, radio.retries), (2, 1, 1))
        self.assertEqual(radio.paths, [b'Discover', b'Ask', b'Upload'])
        self.assertEqual(radio.actions[:2], [0, 3])
        self.assertTrue(radio.fin and radio.secure and radio.closed)

    def test_rejection(self):
        status, radio = self.exchange('reject')
        self.assertEqual(status, 'Ask HTTP 403')
        self.assertEqual(radio.paths, [b'Discover', b'Ask'])

    def test_waits_for_peer_multicast_window(self):
        status, radio = self.exchange('windows')
        self.assertEqual(status, 'OK: AirDrop HTTP 200')
        self.assertEqual(radio.queries, 1)

    def test_pin_mismatch(self):
        status, radio = self.exchange('pin')
        self.assertTrue(status.startswith('AirDrop TLS err'), status)
        self.assertFalse(radio.paths)

    def test_bad_checksum_and_other_sender_ignored(self):
        status, radio = self.exchange('noise')
        self.assertEqual(status, 'No AirDrop peer')
        self.assertGreater(radio.queries, 0)
        self.assertEqual(radio.syns, 0)

    def test_absent_driver_bad_version_and_fault(self):
        for mode in ('v3', 'stale', 'timeout', 'badlen'):
            with self.subTest(mode=mode):
                status, radio = self.exchange(mode)
                self.assertEqual(status, 'No AWDL driver' if mode in ('v3', 'stale') else 'AWDL radio error')
                self.assertFalse(radio.paths or radio.syns)

    def test_config_and_radio_in_use(self):
        conf = lan.ad.make_native_config(self.peer, self.key, self.cert)
        for wrong in (b'', conf[:-1], b'WAD1' + conf[4:], conf[:4] + b'\x7f' + conf[5:]):
            fx = self.camera({trial.PHOTO_FILE: PHOTO, CONFIG: wrong})
            self.assertEqual(self.run_trial(fx, 'start_airdrop'), 'Check AWDL.BIN')
            self.assertFalse(fx.log or fx.opened)
        fx = self.camera({trial.PHOTO_FILE: PHOTO, CONFIG: conf}, fail='in use')
        self.assertEqual(self.run_trial(fx, 'start_airdrop'), 'Fail: radio in use')
        self.assertFalse(fx.log or fx.opened)

    def test_ble_only(self):
        for fail, result in (
            (None, 'BLE wake sent'),
            ('stopped', 'BLE stopped'),
            ('pending stop', 'BLE wake sent'),
            ('stop timeout', 'BLE stop timeout'),
            (0x200B, 'Fail: BLE stop 7'),
        ):
            fx = self.camera({}, fail=fail)
            self.assertEqual(self.run_trial(fx, 'start_ble'), result)
            self.assertEqual(fx.le[0x2007], BLE)
            self.assertEqual(fx.held, [5, -5])
            self.assertFalse(fx.opened or fx.sock)
            self.assertEqual(fx.log[-2:], [3, 1])


if __name__ == '__main__':
    unittest.main()
