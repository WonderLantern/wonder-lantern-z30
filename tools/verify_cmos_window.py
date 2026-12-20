"""Execute the 4K readout-window rewrite offline over real drive data; never a camera.

The stock selector, sequence writer and serial writer run in Unicorn (SIO and
GPIO stubbed). At 0x1019D870, after the displaced prologue, the bytes the stock
writer will send are compared with a stock-image run for every command and
drive type, for each preset.

Usage:
  python tools/verify_cmos_window.py --dump-dir build/research/cmos-ab --output build/research/cmos-window-verify.json
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from z30_extensions.container import extract_eg
from z30_extensions.features.research import cmos_window as cw
from z30_extensions.features.menu.layout import STATE_ANCHOR, MAGIC as SOUND_MAGIC
from build_cmos_dump import build
from decode_cmos_modes import COMMANDS, TYPES
from verify_cmos_spi import Machine
from verify_cmos_dump import Fixture as MenuFixture, STATE

SOUND_STATE = 0x54000000


def verify_preview(reference, patched, state, cases):
    """Run the native constructors, Graph 6 copy and LCD submit up to the queue."""
    from native_runtime import STACK
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP

    work, graph, settings = 0x57300000, 0x57301000, 0x57302000
    isp, body, slots = work + 0x400, work + 0x500, work + 0x800
    queued = []

    def queue(u, address, size, machine):
        image = u.reg_read(UC_ARM_REG_R1)
        rect = u.reg_read(UC_ARM_REG_R2)
        assert u.reg_read(UC_ARM_REG_R3) == settings + 0x1744
        assert struct.unpack('<I', u.mem_read(u.reg_read(UC_ARM_REG_SP), 4))[0] == 0x10098F61
        assert u.mem_read(image + 4, 0x1c) == u.mem_read(body + 0x18, 0x1c)
        queued.append(struct.unpack('<4H', u.mem_read(rect, 8)))
        machine.stub(u)

    hooks = []
    for machine in (reference, patched):
        machine.cx.map(work, 0x6000)
        machine.cx.map(0xc2345a08, 0x200)
        for site, callback in [(0x10199bb0, machine.stub), (0x10199baa, machine.stub), (0x1023a5fa, queue)]:
            hooks.append((machine.u, machine.u.hook_add(UC_HOOK_CODE, callback, machine, begin=site, end=site)))

    def frame(machine, standby=1, rate=2, quality=2, mode=1, lcd=1, top=38,
              isp_bytes=0x1105800, body_bytes=0x1c4000, kind=0x1b, rec=2, secondary=False, flag=1):
        u = machine.u
        cfg = bytearray(0x3000)
        cfg[0], cfg[4], cfg[0xac] = mode, standby, lcd
        cfg[0x46c] = flag
        cfg[0x4d4:0x4d8] = bytes((rate, quality, 6 if standby else rec, 6))
        struct.pack_into('<3H', cfg, 0xb4, 2, 720, 480)
        struct.pack_into('<4H', cfg, 0xcc, 0, top, 720, top + 404)
        struct.pack_into('<4H', cfg, 0xec, 0, 0, 1920, 1080)
        u.mem_write(settings, bytes(cfg))
        u.mem_write(work, bytes(0x1000))
        machine.put(work + 0x94, isp)
        machine.put(work + 0x9c, body)
        machine.put(work + 0x144, settings)
        u.mem_write(slots, struct.pack('<4I', 0xf3470400, isp_bytes, 0xf1c5ac00, body_bytes))
        machine.put(isp + 4, slots)
        machine.put(body + 4, slots + 8)
        machine.cx.call(cw.GEOMETRY, (isp, settings, kind))
        machine.cx.call(cw.PREVIEW_BODY, (body, settings))
        machine.put(work + 0xa8, settings if standby else 0)
        machine.cx.call(0x1009f554, (work, graph))
        assert machine.word(graph + 0x734) == (settings if standby else 0)
        for src, offset in ((isp, 0x14), (body, 0x254)):
            assert u.mem_read(graph + offset, 0x68) == u.mem_read(src, 0x68)
        queued.clear()
        machine.put(STACK + 0xf0000, 0)
        machine.cx.call(0x1009e3c8, (2 if secondary else standby, settings,
                                     settings + (0xd4 if secondary else 0xb4), body))
        assert len(queued) == 1 and u.mem_read(settings, len(cfg)) == cfg
        return bytes(u.mem_read(isp, 0x68)), bytes(u.mem_read(body, 0x68)), queued[0]

    stats = state + cw.PREVIEW_STATS
    patched.u.mem_write(stats, bytes(20))
    stock = frame(reference)
    assert stock[2] == (0, 38, 720, 442)
    full_isp, full_body = bytearray(stock[0]), bytearray(stock[1])
    for offset in (0x20, 0x24, 0x3e):
        struct.pack_into('<H', full_isp, offset, 918)
    struct.pack_into('<H', full_isp, 0x46, 1268)
    struct.pack_into('<I', full_isp, 0x30, 0xf3470400 + 1392 * 918)
    struct.pack_into('<H', full_body, 0x20, 512)
    struct.pack_into('<H', full_body, 0x24, 476)
    full = (full_isp, full_body, (0, 2, 720, 478))
    for preset in (0, 1, 2, 99, 3):
        patched.put(state + cw.WINDOW_PRESET, preset)
        assert frame(patched) == (full if preset == 3 else stock)
    cases.append(dict(name='preview_standby_graph_and_lcd', passed=True))
    rec_isp, rec_body, rect = frame(patched, standby=0)
    assert struct.unpack_from('<2H', rec_isp, 0x3c) == (3976, 2624)
    assert (rec_body, rect) == full[1:]
    assert frame(patched) == full
    assert struct.unpack('<5I', patched.u.mem_read(stats, 20)) == (2, 2, 2, 1, 1)
    patched.put(state + cw.WINDOW_PRESET, 0)
    assert frame(patched, standby=0) == frame(reference, standby=0)
    assert frame(patched) == stock
    cases.append(dict(name='preview_record_stop_and_stock', passed=True))
    patched.put(state + cw.WINDOW_PRESET, 3)
    for options in (dict(mode=0), dict(quality=0), dict(rate=3),
                    dict(standby=0, rec=1)):
        assert frame(patched, **options) == frame(reference, **options), options
    assert struct.unpack('<5I', patched.u.mem_read(stats, 20)) == (2, 2, 2, 1, 1)
    assert frame(patched, isp_bytes=0x100000)[0] == stock[0]
    assert frame(patched, body_bytes=0x151800)[1:] == stock[1:]
    assert frame(patched, kind=0x20)[0] == frame(reference, kind=0x20)[0]
    assert frame(patched, secondary=True)[2] == (0, 0, 1920, 1080)
    cases.append(dict(name='preview_mode_slot_and_output_guards', passed=True))
    # The drive can already be in 4K before the internal display has its
    # final rectangle. Keep Y/UV placement independent of panel readiness.
    index = state + cw.cs.ct.LOG_INDEX
    saved_index = patched.word(index)
    patched.put(index, 13)
    entry = state + cw.GRAPH_STATS + 13 * 32
    for options in (dict(lcd=3), dict(top=40), dict(lcd=5, isp_bytes=0xb7c600)):
        assert frame(patched, **options) == (full_isp, *frame(reference, **options)[1:]), options
    assert frame(patched, isp_bytes=0xb7c600) == full
    def graph_stats():
        return struct.unpack('<8I', patched.u.mem_read(entry, 32))
    expected = (13, 4, 918, 1392 * 918, 476, 0x12d400, 0, 0)
    assert graph_stats() == expected, graph_stats()
    patched.put(index, 13 + cw.GRAPH_SLOTS)
    assert frame(patched, isp_bytes=0x100000)[0] == stock[0]
    assert graph_stats() == (29, 1, 782, 1392 * 782, 476, 0x12d400, 1, 0), graph_stats()
    patched.put(isp + 0x30, 0)
    patched.cx.call(0x1009f554, (work, graph))
    assert graph_stats()[-2:] == (2, 1)
    patched.put(work + 0x94, 0)
    patched.cx.call(0x1009f554, (work, graph))
    assert graph_stats()[1] == 2
    patched.put(index, saved_index)
    cases.append(dict(name='preview_switch_pool_panel_and_graph_history', passed=True))
    # The retained non-standby template on the Z30 has mode bytes 02 02 06 06.
    patched.u.mem_write(state + cw.PREVIEW_PROBES, bytes(64))
    for lcd in (1, 5):
        assert frame(patched, standby=0, rec=6, lcd=lcd) == (rec_isp, full_body, full[2])
    for i, (height, detail) in enumerate(((404, 0x1c4000), (476, 0))):
        log = patched.u.mem_read(state + cw.PREVIEW_PROBES + 32 * i, 32)
        assert struct.unpack('<I2H6I', log) == (
            2, 720, height, detail, 0x06060202, 5, 38 << 16, 720 | (442 << 16), 1)
    for rec in (4, 5):   # 30p (measured on DSC_1213) and 25p
        assert frame(patched, standby=0, rec=rec) == (rec_isp, full_body, full[2])
    for options in (dict(rec=6, lcd=5, flag=0), dict(rec=6, lcd=3), dict(rec=6, rate=1), dict(rec=1), dict(rec=3), dict(rec=7)):
        assert frame(patched, standby=0, **options)[1:] == stock[1:]
    cases.append(dict(name='preview_record_mode_6_and_diagnostics', passed=True))
    for u, hook in hooks:
        u.hook_del(hook)


def verify_movie_aspect(reference, patched, state, cases):
    from video_rot_fixture import CONFIGURE, VIDEO_CONSTRUCTOR, object_bytes, parameters

    obj, param = 0x50020000, 0x50030000
    def construct(machine, width, height, scale, container):
        cfg = bytearray(parameters())
        struct.pack_into('<4I', cfg, 0, width, height, 1001, scale)
        machine.u.mem_write(param, bytes(cfg))
        machine.u.mem_write(obj, bytes(0x2000))
        machine.u.mem_write(obj, object_bytes(obj))
        machine.u.mem_write(obj, bytes([container]))
        assert machine.cx.call(CONFIGURE, (obj, param)) == 0
        assert machine.cx.call(VIDEO_CONSTRUCTOR, (obj,)) == 0
        return bytes(machine.u.mem_read(obj, 0x2000))

    patched.u.mem_write(state + cw.TKHD_STATS, bytes(16))
    rates = (24000, 25000, 30000)
    for args in [(3840, 2160, 24000, 0), (3840, 2160, 24000, 1), (3840, 2160, 60000, 0), (3840, 2160, 25000, 0),
                 (1920, 1080, 24000, 0), (1920, 2160, 24000, 0), (3840, 1080, 24000, 0), (3840, 2160, 30000, 0)]:
        original = construct(reference, *args)
        assert original[0xdd:0xe1] == b'tkhd'
        assert original[0x12d:0x135] == struct.pack('>2I', args[0] << 16, args[1] << 16)
        for preset in (0, 1, 2, 99, 3):
            patched.put(state + cw.WINDOW_PRESET, preset)
            expected = bytearray(original)
            if preset == 3 and args[:2] == (3840, 2160) and args[2] in rates and args[3] == 0:
                struct.pack_into('>H', expected, 0x131, 2532)
            assert construct(patched, *args) == expected, (args, preset)
    assert struct.unpack('<4I', patched.u.mem_read(state + cw.TKHD_STATS, 16)) == (5, 0, 30000, 3)
    assert patched.cx.call(VIDEO_CONSTRUCTOR, (0,)) == 3
    cases.append(dict(name='movie_tkhd_full_only_two_bytes_24_25_30p', passed=True))


def verify_decoder(reference, patched, state, cases):
    """Replay the separate demux callback, both class selections and decoder size branch."""
    from native_runtime import STACK
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R5, UC_ARM_REG_R6

    src, cfg = 0x50058000, STACK + 0xf0000 + 0xa4
    stats = state + cw.DECODER_STATS
    hooks = []
    for m in (reference, patched):
        m.cx.map(cw.DECODER_INFO, 0x100)
        for site in (0x10199e04, 0x1053f6e8):  # OS event and error notification
            hooks.append((m.u, m.u.hook_add(UC_HOOK_CODE, m.stub, begin=site, end=site)))

    def event(m, w, h, error=0):
        data = bytearray(range(0x5c))
        struct.pack_into('<2I', data, 4, w, h)
        struct.pack_into('<I', data, 0x58, error)
        m.u.mem_write(src, bytes(data))
        m.cx.call(cw.DECODER_EVENT, (0x43060010, src))
        assert m.u.mem_read(src, len(data)) == data
        return m.u.mem_read(cw.DECODER_INFO, len(data))

    def decoder(m):
        results = []
        for start, end in ((0x10540b8a, 0x10540bb4), (0x10541092, 0x105410e4)):
            m.u.reg_write(UC_ARM_REG_R5, cw.DECODER_INFO)
            m.u.reg_write(UC_ARM_REG_R6, 0)
            m.u.mem_write(cfg, bytes([255]))
            m.cx.block(start, end)
            m.u.reg_write(UC_ARM_REG_R5, cfg)
            m.cx.block(0x1055ed8e, 0x1055eda0)
            results.append((m.u.mem_read(cfg, 1)[0], m.u.reg_read(UC_ARM_REG_R0), m.u.reg_read(UC_ARM_REG_R1)))
        return results

    patched.u.mem_write(stats, bytes(16))
    event(reference, 3840, 2532)
    assert decoder(reference) == [(1, 0x1fe000, 1080)] * 2
    normal = event(reference, 3840, 2160)
    assert decoder(reference) == [(0, 0x7e9000, 2160)] * 2
    for preset in (0, 3, 99, None):
        if preset is None:
            patched.put(STATE_ANCHOR + 16, 0)
        else:
            patched.put(state + cw.WINDOW_PRESET, preset)
        assert event(patched, 3840, 2532) == normal
        assert decoder(patched) == decoder(reference)
    patched.put(STATE_ANCHOR + 16, SOUND_STATE)
    assert struct.unpack('<4I', patched.u.mem_read(stats, 16)) == (3, 3840, 2532, 3)
    cases.append(dict(name='decoder_open_gate_start_and_restart_4k', passed=True))
    for args in ((3840, 2160), (1920, 1080), (1280, 720), (4096, 2532), (3840, 2533),
                 (3840, 2531), (1920, 2532), (3840, 2532, 1)):
        assert event(patched, *args) == event(reference, *args)
    assert patched.word(stats + 12) == 3
    cases.append(dict(name='decoder_other_sizes_and_error_unchanged', passed=True))

    # Exercise the original scale job through UV derivation and the LCD
    # queue arguments. Only the frame allocator and OS calls are stubbed.
    from unicorn.arm_const import UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R8
    sp, job, queue = STACK + 0xf0000, 0x50058000 + 0x200, 0x50058400
    y = 0xf716a400
    def allocate(u, address, size, m):
        m.put(u.reg_read(UC_ARM_REG_R2), y)
        m.stub(u)
    for m in (reference, patched):
        hooks.append((m.u, m.u.hook_add(UC_HOOK_CODE, allocate, m, begin=0x10542b20, end=0x10542b20)))
        m.cx.map(cw.MOVIE_OUTPUT, 0x100)
        m.put(cw.MOVIE_OUTPUT, 1)

    def render(m, top=40, output=1, view=0, delta=None):
        rect = (0, top, 720, top + 400)
        panel = struct.pack('<I6H', 1, 720, 400, *rect)
        m.u.mem_write(cw.MOVIE_LCD, panel)
        m.u.mem_write(sp + 0x58, struct.pack('<I2HI16x', 1, 720, 400, output))
        m.put(job + 0x30, 0xa3398000)
        m.u.reg_write(UC_ARM_REG_R4, 0)
        m.u.reg_write(UC_ARM_REG_R5, job + 0xc)
        m.u.reg_write(UC_ARM_REG_R6, job)
        m.cx.block(cw.MOVIE_SCALE, 0x10542c64)
        pixels = struct.unpack('<12I', m.u.mem_read(sp + 0x20, 48))
        assert pixels[:8] == (0xa3398000, 0xa3b81000, 3840, 2160, 0, 0, 0, 0), pixels
        assert pixels[8] == y and pixels[10] == 720
        m.put(queue + 0x20, y)
        m.put(queue + 0x24, pixels[9] if delta is None else y + delta)
        m.put(cw.MOVIE_OUTPUT - 0x1c + 0x28 + 12 * view, cw.MOVIE_LCD)
        m.u.reg_write(UC_ARM_REG_R4, queue)
        m.u.reg_write(UC_ARM_REG_R5, view)
        m.u.reg_write(UC_ARM_REG_R8, job)
        m.cx.block(0x1050181a, 0x1050183c)
        assert m.u.reg_read(UC_ARM_REG_R1) == queue
        assert m.u.reg_read(UC_ARM_REG_R2) == queue + 0x6c
        assert m.u.reg_read(UC_ARM_REG_R3) == queue + 0x64 and m.word(sp) == 0x10501605
        assert m.u.mem_read(cw.MOVIE_LCD, len(panel)) == panel
        return pixels[11], pixels[9] - y, struct.unpack('<4H', m.u.mem_read(queue + 0x6c, 8))

    event(reference, 3840, 2160)
    ordinary = render(reference)
    assert ordinary == (400, 720 * 400, (0, 40, 720, 440))
    # Exercise the public image lookup with the opposite shooting preset.
    # No dependence on the simulated menu page or a previous clip.
    from z30_extensions.features.menu.images import RESOURCES, IMAGE_TABLE, IMAGE_LOOKUP
    patched.cx.map(RESOURCES, 0x40)
    patched.put(RESOURCES + 0x18, 0xffff)
    patched.put(RESOURCES + 0x28, IMAGE_TABLE)
    hooks.append((patched.u, patched.u.hook_add(UC_HOOK_CODE, patched.stub,
                                                begin=0x1046109a, end=0x1046109a)))
    def check_icons(full):
        for ident in cw.MOVIE_ICONS:
            patched.put(job, ident)
            patched.cx.call(IMAGE_LOOKUP, (job, queue))
            orig = IMAGE_TABLE + 20 * ident
            assert patched.u.mem_read(queue, 2) == patched.u.mem_read(orig, 2)
            assert (patched.word(queue + 16) != patched.word(orig + 16)) == full
            assert patched.word(job) == ident
    for preset in (0, 3):
        patched.put(state + cw.WINDOW_PRESET, preset)
        event(patched, 3840, 2532)
        check_icons(True)
        assert render(patched) == (480, 720 * 480, (0, 0, 720, 480))
        assert render(patched, view=1)[2] == ordinary[2]
        assert render(patched, delta=720 * 400)[2] == ordinary[2]
        for change in (dict(top=38), dict(output=2)):
            assert render(patched, **change) == render(reference, **change)
        event(patched, 3840, 2160)
        check_icons(False)
        assert render(patched) == ordinary
    patched.put(cw.MOVIE_OUTPUT, 0)
    check_icons(True)
    patched.put(state + cw.WINDOW_PRESET, 0)
    check_icons(False)
    cases.append(dict(name='movie_icon_lookup_tracks_clip_then_resumes_preset', passed=True))
    for u, hook in hooks:
        u.hook_del(hook)
    cases.append(dict(name='movie_full_scale_planes_and_panel_then_ordinary', passed=True))


def verify_playback(reference, patched, state, cases):
    """Inject media metadata, then execute stock classification, pool query and UV address math."""
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_LR, UC_ARM_REG_PC

    media, cache, pool = 0x50050000, 0xC29024B8, 0x50051000
    info, base = 0xC29039D0, 0x82000000
    def service(u, address, size, unused):
        if address != 0x10461E40:  # identity handle lookup, synthetic file type, no I/O or release
            u.reg_write(UC_ARM_REG_R0, 5 if address == 0x1046112C else 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def play(m, w, h):
        # 0x10462264 -> 0x102B9DEC returns handle + 0x48.
        header = bytearray(0x80)
        struct.pack_into('<2H', header, 0x54, w, h)
        m.u.mem_write(media, bytes(header))
        m.u.mem_write(cache, bytes(0x9c))
        assert m.cx.call(0x104E5884, (media, cache)) == 1
        assert m.u.mem_read(media, len(header)) == header
        meta = bytes(m.u.mem_read(cache, 0x9c))
        m.put(0xC29023AC, 1)
        m.put(0xC2902700 + 0xd5c, base)
        m.cx.block(0x103E5C16, 0x103E5C6E)
        selector = m.u.mem_read(0xC18C9CA9 + meta[6], 1)[0]
        m.cx.call(0x104ED978, (0xb, selector, pool))
        return meta, m.word(info + 0x18) - base, m.u.mem_read(pool, 1)[0], m.word(pool + 0x54)

    hooks = []
    for m in (reference, patched):
        m.cx.map(0xC2902000, 0x2000)
        m.cx.map(0xC1F5BAF4, 0x1000)
        for site in (0x10461E40, 0x1046112C, 0x103A2128, 0x10461B20):
            hooks.append((m.u, m.u.hook_add(UC_HOOK_CODE, service, begin=site, end=site)))
    stats = state + cw.PLAYBACK_STATS
    patched.u.mem_write(stats, bytes(12))
    stock = play(reference, 3840, 2160)
    og = play(reference, 3840, 2532)
    assert stock[0][6] == 0 and stock[1:] == (0x7e9000, 7, 0xbdd800)
    assert og[0][6] == 5 and og[1] == 0x951000
    for preset in (0, 3, 99):
        patched.put(state + cw.WINDOW_PRESET, preset)
        assert play(patched, 3840, 2532) == stock
    assert struct.unpack('<I2HI', patched.u.mem_read(stats, 12)) == (3, 3840, 2532, 3)
    patched.put(STATE_ANCHOR + 16, 0)
    assert play(patched, 3840, 2532) == stock
    patched.put(STATE_ANCHOR + 16, SOUND_STATE)
    cases.append(dict(name='playback_full_metadata_class_pool_and_uv', passed=True,
                      original_uv=og[1], corrected_uv=stock[1], original_pool=list(og[2:])))
    for dims in ((3840, 2160), (1920, 1080), (1280, 720), (1920, 2532), (4096, 2532),
                 (3840, 2531), (3840, 2533)):
        assert play(patched, *dims) == play(reference, *dims), dims
    assert patched.word(stats + 8) == 3
    for u, hook in hooks:
        u.hook_del(hook)
    cases.append(dict(name='playback_other_dimensions_unchanged', passed=True))


def verify_frame_rows(stock, image, patched, state, rows, cases, report_images):
    """Open gate rows in the stock frame size list: tables, OK handlers, init focus."""
    from z30_extensions.platform.z30_120 import StockImage
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_PC, UC_ARM_REG_LR
    before, after = StockImage(stock), StockImage(stock)
    after.data = bytes(image)   # same layout; only the bytes differ
    source = int(rows['source'], 16)
    header, got = before.words(source, 7), after.words(source, 7)
    count = len(cw.OG_LABELS)
    assert got[5] == (header[5] & 0xFFFF0000) | (cw.FRAME_ROWS + count)
    assert got[0:3] == header[0:3] and got[6] == header[6]
    table = after.read(got[3], (cw.FRAME_ROWS + count) * 28)
    # The stock 4K rows keep everything but their icon, which becomes an
    # unremapped copy of the stock 2160 icon (served after the movie icons).
    stock_rows = bytearray(before.read(header[3], cw.FRAME_ROWS * 28))
    first = int(rows['icons'][0], 16)
    for i, row in enumerate(cw.OG_SOURCE_ROWS):
        assert struct.unpack_from('<I', stock_rows, row * 28 + 20)[0] == cw.FRAME_ICONS[i]
        struct.pack_into('<I', stock_rows, row * 28 + 20, first + len(cw.MOVIE_ICONS) + i)
    assert table[:cw.FRAME_ROWS * 28] == stock_rows
    ids = [int(i, 16) for i in rows['ids']]
    for i, row in enumerate(cw.OG_SOURCE_ROWS):
        w = struct.unpack_from('<7I', table, (cw.FRAME_ROWS + i) * 28)
        stock_w = struct.unpack_from('<7I', table, row * 28)
        assert w == (cw.OG_SLOT + i, *stock_w[1:4], 0x1201, int(rows['icons'][i], 16), ids[i]), w
    # The icons are served from our image table: the stock rate half, our OG frame half.
    from z30_extensions.features.menu.images import FIRST_IMAGE
    from z30_extensions.features.research.cmos_window import open_gate_icons, _grey_png
    table = int(report_images['table'], 16)
    for i, data in enumerate(open_gate_icons(before)):
        entry = after.read(table + (int(rows['icons'][i], 16) - FIRST_IMAGE) * 20, 20)
        assert entry[:4] == bytes.fromhex('00010000')
        size, pointer = struct.unpack_from('<I', entry, 4)[0], struct.unpack_from('<I', entry, 16)[0]
        assert after.read(pointer, size) == data
        got_rows = _grey_png(data)[2]
        stock_rows = _grey_png(before.read(struct.unpack_from('<I', before.read(0x10E41BFC + cw.FRAME_ICONS[i] * 20, 20), 16)[0],
                                           struct.unpack_from('<I', before.read(0x10E41BFC + cw.FRAME_ICONS[i] * 20, 20), 4)[0]))[2]
        assert all(g[44:] == s_[44:] for g, s_ in zip(got_rows, stock_rows))      # rate half unchanged
        assert any(g[:44] != s_[:44] for g, s_ in zip(got_rows, stock_rows))           # the frame half is ours
    def events(address):
        out = []
        for k in range(64):
            out.append(tuple(after.words(address + 16 * k, 4)) if after is not None else None)
            if out[-1][0] == 0x31E:
                return out
        raise AssertionError('no terminator')
    def stock_events(address):
        out = []
        for k in range(64):
            out.append(tuple(before.words(address + 16 * k, 4)))
            if out[-1][0] == 0x31E:
                return out
    old_tables, new_tables = before.words(header[4], cw.FRAME_ROWS), after.words(got[4], cw.FRAME_ROWS + count)
    targets = [int(a, 16) for a in rows['wraps']] + [int(a, 16) for a in rows['og_rows']]
    sources = list(range(cw.FRAME_ROWS)) + list(cw.OG_SOURCE_ROWS)
    for k, (row, target) in enumerate(zip(sources, targets)):
        want = [(e, target if e in cw.OK_EVENTS and fn == cw.FRAME_HANDLERS[row] else fn, p, d)
                for e, fn, p, d in stock_events(old_tables[row])]
        assert events(new_tables[k]) == want, k
        assert sum(1 for e in want if e[1] == target) >= 1
    cases.append(dict(name='frame_size_list_tables_rows_icons_and_ok_events', passed=True))

    hits = []
    def handler(u, address, size, machine):
        hits.append((address, tuple(u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))))
        machine.stub(u)
    hooks = [patched.u.hook_add(UC_HOOK_CODE, handler, patched, begin=h & ~1, end=h & ~1) for h in cw.FRAME_HANDLERS]
    args = (0x11, 0x22, 0x33, 0x44)
    for i, row in enumerate(cw.OG_SOURCE_ROWS):
        for start in (0, 1, cw.FULL_PRESET):
            patched.put(state + cw.WINDOW_PRESET, start); hits.clear()
            patched.cx.call(int(rows['og_rows'][i], 16), args)
            assert hits == [(cw.FRAME_HANDLERS[row] & ~1, args)], hits
            assert struct.unpack('<I', patched.u.mem_read(state + cw.WINDOW_PRESET, 4))[0] == cw.FULL_PRESET
    for row in range(cw.FRAME_ROWS):
        for start in (0, 2, cw.FULL_PRESET):
            patched.put(state + cw.WINDOW_PRESET, start); hits.clear()
            patched.cx.call(int(rows['wraps'][row], 16), args)
            assert hits == [(cw.FRAME_HANDLERS[row] & ~1, args)], hits
            assert struct.unpack('<I', patched.u.mem_read(state + cw.WINDOW_PRESET, 4))[0] == 0
    for hook in hooks:
        patched.u.hook_del(hook)
    cases.append(dict(name='frame_size_ok_handlers_set_or_clear_preset_then_run_stock', passed=True))

    calls = []
    def record(u, address, size, machine):
        calls.append((address, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)))
        u.reg_write(UC_ARM_REG_R0, touch[0]); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    hooks = [patched.u.hook_add(UC_HOOK_CODE, record, patched, begin=a, end=a) for a in (0x10460B34, 0x1045D54C, 0x1045F7C8)]
    page = 0x50040000
    patched.cx.map(page, 0x1000)
    touch = [0]
    for preset in range(len(cw.PRESETS)):
        for cursor, top in ((0, 0), (1, 0), (2, 0), (1, 1), (3, 0), (5, 3), (13, 8)):
            for touch[0] in (0, 1):
                patched.put(state + cw.WINDOW_PRESET, preset)
                patched.u.mem_write(page + 22, struct.pack('<2H', cursor - top, top))
                calls.clear()
                patched.cx.call(int(rows['og_focus'], 16), (page,))
                if preset == cw.FULL_PRESET and cursor <= 2:
                    want = [(0x10460B34,)] + ([] if touch[0] == 1 else [(0x1045D54C, page, ids[cursor])]) + [(0x1045F7C8, page, ids[cursor], 1)]
                    assert [c[:len(w)] for c, w in zip(calls, want)] == want and len(calls) == len(want), calls
                else:
                    assert calls == [], calls
    for hook in hooks:
        patched.u.hook_del(hook)
    cases.append(dict(name='frame_size_init_focuses_open_gate_row_only_under_full', passed=True))

    # Image remap: the stock 4K icons become the Open gate icons under Full, except on the list.
    remap = rows['icon_remap']['remap']
    showing = [0]
    def active_page(u, address, size, machine):
        u.reg_write(UC_ARM_REG_R0, showing[0]); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    hook = patched.u.hook_add(UC_HOOK_CODE, active_page, patched, begin=0x1046109A, end=0x1046109A)
    log = state + remap['log_offset']
    mapping = {int(k, 16): int(v, 16) for k, v in remap['mapping'].items()}
    assert set(mapping) == set(cw.MOVIE_ICONS) and len(set(mapping.values())) == 18
    for ident, target in mapping.items():
        src = before.read(0x10E41BFC + ident * 20, 20)
        dst = after.read(table + (target - FIRST_IMAGE) * 20, 20)
        assert src[:4] == dst[:4]
        def pixels(im, entry):
            size, ptr = struct.unpack_from('<I8xI', entry, 4)
            return cw._icon_pixels(im.read(ptr, size), entry[1] == 0)
        w, h, orig = pixels(before, src)
        ww, hh, changed = pixels(after, dst)
        split = {72: 44, 64: 38, 68: 42}[w]
        assert (w, h) == (ww, hh) and orig != changed
        assert all(a[split:] == b[split:] for a, b in zip(orig, changed))
    cases.append(dict(name='og_icon_formats_canvases_and_rate_badges', passed=True))
    for preset in range(len(cw.PRESETS)):
        for showing[0] in (0, cw.FRAME_PAGE, 0xC1834FDC):
            patched.put(state + cw.WINDOW_PRESET, preset)
            for ident in (0, 0xB04, *cw.MOVIE_ICONS, 0xB0B, 0xCEE, 0xCFB, 0x27B, 0xe7f, mapping[0xb05]):
                start = struct.unpack('<I', patched.u.mem_read(log, 4))[0]
                got = patched.cx.call(int(remap['function'], 16), (ident,))
                want = ident
                # Under Full every stock 4K request is remapped, on any page; the
                # list's own 4K rows ask for unremapped copies instead.
                if preset == cw.FULL_PRESET:
                    want = mapping.get(ident, ident)
                assert got == want, (preset, hex(showing[0]), hex(ident), hex(got))
                if ident not in mapping:
                    assert patched.word(log) == start
                    continue
                assert struct.unpack('<I', patched.u.mem_read(log, 4))[0] == start + 1
                slot = start % remap['entries']
                assert struct.unpack('<H', patched.u.mem_read(log + 4 + 2 * slot, 2))[0] == want
    patched.u.hook_del(hook)
    cases.append(dict(name='image_remap_open_gate_icons_outside_the_list_and_logs_ids', passed=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--source', type=Path, default=Path('Z_30_0120.bin'))
    parser.add_argument('--dump-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    stock = extract_eg(args.source.read_bytes())
    image, report = build(stock, window=True)
    feature = report['features']['cmos_window']
    header = json.loads((args.dump_dir / 'header.json').read_text(encoding='utf-8'))
    blob = (args.dump_dir / 'drive-data.bin').read_bytes()
    context = (args.dump_dir / 'context.bin').read_bytes()
    pointer = int(header['pointer'], 16)
    reference = Machine(stock, stock, blob, context, pointer)
    patched = Machine(stock, image, blob, context, pointer)
    state = SOUND_STATE + feature['state_offset']
    size = feature['state_offset'] + cw.STATE_BYTES + 64
    patched.cx.map(SOUND_STATE, size); patched.u.mem_write(SOUND_STATE, bytes(size))
    patched.put(SOUND_STATE + 56, SOUND_MAGIC); patched.put(STATE_ANCHOR + 16, SOUND_STATE)
    run = lambda machine: {(cmd, t): machine.select(cmd, t) for cmd in COMMANDS for t in TYPES}
    expected = run(reference)
    four_k = expected[(4, 6)][1][0]
    assert four_k[:5] == bytes(cw.SIGNATURE) and four_k[13:17] == struct.pack('<2H', cw.STOCK_START, cw.STOCK_LINES)
    cases = []
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        got = run(patched)
        changed = [(key, i) for key in expected for i, (a, b) in enumerate(zip(expected[key][1], got[key][1])) if a != b]
        assert all(got[key][0] == expected[key][0] and len(got[key][1]) == len(expected[key][1]) for key in expected)
        if value is None:
            assert not changed, changed
        else:
            # Only the first packet of command 4 for drive type 6 (4K) differs, exactly in bytes 13..16.
            assert changed == [((4, 6), 0)], changed
            sent = got[(4, 6)][1][0]
            want = four_k[:13] + struct.pack('<2H', *value[:2]) + four_k[17:]
            assert sent == want, sent.hex()
        assert bytes(patched.u.mem_read(pointer, len(blob))) == blob, 'drive data changed'
        cases.append(dict(name=f'preset_{preset}_{label}', passed=True, changed_packets=len(changed),
                          sent=got[(4, 6)][1][0].hex()))
    # 1080p (types 7/8) uses the same rows at another density; it must never be rewritten.
    patched.put(state + cw.WINDOW_PRESET, 1)
    for t in (7, 8, 9):
        assert patched.select(4, t) == expected[(4, t)]
    cases.append(dict(name='other_drive_types_untouched_under_3x2_preset', passed=True))
    patched.put(state + cw.WINDOW_PRESET, len(cw.PRESETS) + 3)
    assert run(patched) == expected
    cases.append(dict(name='out_of_range_preset_is_ignored', passed=True))

    # Raw-size getter: only 5600x3174 (codes 4 and 8) follows the preset; offsets and other sizes unchanged.
    REQ, OUT, OFF = 0x57100000, 0x57100100, 0x57100200
    for machine in (reference, patched):
        machine.cx.map(REQ, 0x1000)
    def sizes(machine):
        out = {}
        for code in range(16):
            for flag in (0, 1):
                request = bytearray(16); request[0] = code; request[2] = flag
                machine.u.mem_write(REQ, bytes(request)); machine.u.mem_write(OUT, bytes([0xEE]) * 8); machine.u.mem_write(OFF, bytes([0xEE]) * 8)
                machine.cx.call(cw.RAW_SIZE, (REQ, OUT, OFF))
                out[(code, flag)] = (bytes(machine.u.mem_read(OUT, 4)), bytes(machine.u.mem_read(OFF, 4)))
        return out
    stock_sizes = sizes(reference)
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        got = sizes(patched)
        for key, (size, offset) in stock_sizes.items():
            want = size
            if value and size == struct.pack('<2H', cw.RAW_WIDTH, cw.STOCK_LINES):
                want = struct.pack('<2H', cw.RAW_WIDTH, cw.down_lines(value))
            assert got[key] == (want, offset), (preset, key, got[key], want)
        changed = sorted(k[0] for k in got if got[k][0] != stock_sizes[k][0])
        assert changed == ([] if value is None or cw.down_lines(value) == cw.STOCK_LINES else [4, 4, 8, 8]), changed
        cases.append(dict(name=f'raw_size_preset_{preset}', passed=True, changed_codes=sorted(set(changed))))

    # Capture-record lookups: Stock returns the ROM pointers; a preset serves the 4K records
    # (codes 4 and 8) as RAM copies that differ only in the height halfword.
    XY = 0x57100300
    def records(machine):
        out = {}
        for code in range(18):
            for variant in range(4):
                for key, spec in cw.LOOKUPS.items():
                    ptr = machine.cx.call(spec['site'], (code, variant)) & 0xFFFFFFFF
                    out[(key, code, variant)] = (ptr, bytes(machine.u.mem_read(ptr, spec['size'])) if ptr else b'')
                machine.u.mem_write(XY, bytes([0xEE]) * 4)
                ok = machine.cx.call(cw.LOOKUP_XY, (code, variant, XY)) & 0xFFFFFFFF
                out[('xy', code, variant)] = (ok, bytes(machine.u.mem_read(XY, 4)))
        return out
    stock_records = records(reference)
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        got = records(patched)
        moved = []
        for key, (ptr, data) in stock_records.items():
            gptr, gdata = got[key]
            if key[0] == 'xy' or value is None or ptr not in cw.LOOKUPS[key[0]]['records']:
                assert (gptr, gdata) == (ptr, data), (preset, key)
                continue
            spec = cw.LOOKUPS[key[0]]
            want = bytearray(data); struct.pack_into('<H', want, spec['height'], cw.down_lines(value))
            if ptr == cw.LV_RECORD:
                assert struct.unpack_from('<H', data, spec['lv_output'])[0] == 794
                struct.pack_into('<H', want, spec['lv_output'], cw.lv_lines(cw.down_lines(value)))
            if ptr == cw.REC_RECORD:
                assert struct.unpack_from('<H', data, spec['lv_output'])[0] == cw.REC_STOCK
                if cw.rec_lines(value):
                    struct.pack_into('<H', want, spec['lv_output'], cw.rec_lines(value))
            assert gptr != ptr and gdata == bytes(want), (preset, key)
            assert struct.unpack_from('<H', data, spec['height'])[0] == cw.STOCK_LINES
            moved.append(key)
        assert (value is None) == (not moved), moved
        cases.append(dict(name=f'capture_records_preset_{preset}', passed=True,
                          served_copies=sorted({(k[0], k[1]) for k in moved})))

    # Crop window: the writer must receive the firmware struct for Stock or any non-4K size,
    # and a copy differing only in the height for 5600x3174 under a preset.
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR, UC_ARM_REG_PC
    REC = 0x57100400
    seen_writer = []
    def at_writer(uc, address, size, _):
        r1 = uc.reg_read(UC_ARM_REG_R1)
        seen_writer.append((uc.reg_read(UC_ARM_REG_R0), r1, bytes(uc.mem_read(r1, cw.CROP_BYTES))))
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    for machine in (reference, patched):
        machine.u.hook_add(UC_HOOK_CODE, at_writer, begin=cw.CROP_WRITER, end=cw.CROP_WRITER)
    def crop(machine, width, height):
        rec = bytearray(range(cw.CROP_BYTES)); struct.pack_into('<2H', rec, 0x22, width, height)
        machine.u.mem_write(REC, bytes(rec)); seen_writer.clear()
        machine.cx.call(cw.CROP_WRAPPER, (REC,))
        assert len(seen_writer) == 1 and bytes(machine.u.mem_read(REC, cw.CROP_BYTES)) == bytes(rec), 'struct changed'
        return seen_writer[0], bytes(rec)
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        for width, height in ((5600, 3174), (5600, 1058), (5600, 3396), (1864, 1242)):
            (ctx, ptr, got), rec = crop(patched, width, height)
            (sctx, sptr, sgot), _ = crop(reference, width, height)
            assert ctx == sctx, (hex(ctx), hex(sctx))
            if value and (width, height) == (5600, cw.STOCK_LINES):
                want = bytearray(rec); struct.pack_into('<H', want, 0x24, cw.down_lines(value))
                assert ptr != REC and got == bytes(want), (preset, got.hex())
            else:
                assert ptr == REC and got == rec, (preset, width, height)
        cases.append(dict(name=f'crop_window_preset_{preset}', passed=True))

    # The shared photo aspect getter must remain stock even with Full selected.
    def lv(machine):
        out = []
        for aspect in range(3):
            ptr = machine.cx.call(cw.LV_SIZE_GETTER, (aspect,)) & 0xFFFFFFFF
            out.append((ptr, struct.unpack('<2H', machine.u.mem_read(ptr, 4))))
        return out
    stock_lv = lv(reference)
    assert [v for _, v in stock_lv] == [(1400, 932), (0, 0), (1400, 794)], stock_lv
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        got = lv(patched)
        assert got == stock_lv
        cases.append(dict(name=f'live_view_size_preset_{preset}', passed=True, size=list(got[2][1])))

    # Buffer planner: only a planned 1400x794 (4K live view) follows the preset.
    PLAN, SET = 0x57110000, 0x57120000
    for machine in (reference, patched):
        machine.cx.map(PLAN, 0x1000); machine.cx.map(SET, 0x4000)
    def planned(machine, mode, movie, flags, aspect=0, use_aspect=0):
        settings = bytearray(0x3000); settings[0] = mode; struct.pack_into('<I', settings, 4, movie)
        settings[0x10], settings[0x4d4] = use_aspect, aspect
        settings[0x4d5], settings[0x4d6] = flags
        machine.u.mem_write(SET, bytes(settings)); machine.u.mem_write(PLAN, bytes(16))
        machine.cx.call(cw.PLANNER, (PLAN, SET))
        return struct.unpack('<8H', machine.u.mem_read(PLAN, 16))
    variants = [(m, mv, fl) for m in (0, 1, 2) for mv in (0, 1) for fl in ((0, 0), (2, 0), (2, 2), (1, 1))]
    stock_plans = {v: planned(reference, *v) for v in variants}
    stock_bytes = {}
    for v in variants:
        planned(reference, *v)
        stock_bytes[v] = reference.cx.call(cw.FRAME_BYTES, (SET,))
    assert any(p[2:4] == (1400, 794) for p in stock_plans.values()), stock_plans
    assert any(p[2:4] == (4000, cw.REC_STOCK) for p in stock_plans.values()), stock_plans
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        for v, want in stock_plans.items():
            got = planned(patched, *v)
            active = value and v[0] == 1 and v[2][0] == 2
            if active and want[2:4] == (4000, cw.REC_STOCK) and cw.rec_lines(value):
                h = cw.rec_lines(value)
                exp = list(want); exp[3] = h
                if want[5] == cw.REC_STOCK: exp[5] = h
                assert got == tuple(exp), (v, got)
            elif active and want[2:4] == (1400, 794):
                h = cw.lv_lines(cw.down_lines(value))
                exp = list(want); exp[3] = h
                if want[5] == 794: exp[5] = h
                assert got == tuple(exp), (v, got)
            else:
                assert got == want, (preset, v, got, want)
            requested = patched.cx.call(cw.FRAME_BYTES, (SET,))
            if got == want:
                assert requested == stock_bytes[v], (preset, v)
            else:
                assert requested == (got[1] * got[3] + 511) & ~511, (preset, v, requested)
        cases.append(dict(name=f'planner_preset_{preset}', passed=True))

    patched.put(state + cw.WINDOW_PRESET, cw.FULL_PRESET)
    patched.u.mem_write(state + cw.SWITCH_STATS, bytes(20))
    for aspect in (0, 2, 0, 2):
        assert patched.select(4, 9) == expected[(4, 9)]
        photo = (0, 1, (2, 6), aspect, 1)
        assert planned(patched, *photo) == planned(reference, *photo)
        assert patched.cx.call(cw.FRAME_BYTES, (SET,)) == reference.cx.call(cw.FRAME_BYTES, (SET,))
        assert patched.select(4, 6)[1][0][13:17] == struct.pack('<2H', 116, 3726)
        assert planned(patched, 1, 1, (2, 6), 2)[1:6] == (2112, 1400, 930, 1400, 930)
        assert patched.cx.call(cw.FRAME_BYTES, (SET,)) == 0x1dfa00
        assert planned(patched, 1, 0, (2, 6), 2)[1:6] == (6000, 4000, 2656, 4000, 2656)
        assert patched.cx.call(cw.FRAME_BYTES, (SET,)) == 0xf32a00
    assert struct.unpack('<5I', patched.u.mem_read(state + cw.SWITCH_STATS, 20)) == (4, 4, 0x60202, 2112, 930)
    cases.append(dict(name='photo_32_and_169_to_full_4k_spi_plan_and_bytes', passed=True))

    # Resize geometry: only the 4K movie path (3980x2240 in, 3976x2236 out) follows a recording preset.
    OBJ, BASE = PLAN + 0x400, PLAN + 0x800
    buf = 0x5A000000
    patched.cx.map(buf, (2 * cw.SNAP_SLOT + 0xFFFF) & ~0xFFFF)
    from unicorn import UC_HOOK_CODE as _HC
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR, UC_ARM_REG_PC
    allocs = []
    def _alloc(u, addr, size, data):
        allocs.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
        u.reg_write(UC_ARM_REG_R0, buf); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    patched.u.hook_add(_HC, _alloc, begin=cw.SNAP_ALLOC, end=cw.SNAP_ALLOC)
    def geometry(machine, f0, f4, f4d5, f4d6, idx, kind):
        settings = bytearray(0x3000); settings[0] = f0; struct.pack_into('<I', settings, 4, f4)
        settings[0x4d5], settings[0x4d6], settings[0x4d4] = f4d5, f4d6, idx
        machine.u.mem_write(SET, bytes(settings)); machine.u.mem_write(OBJ, bytes(0x100))
        machine.u.mem_write(BASE, struct.pack('<I', 0x40000000)); machine.u.mem_write(OBJ + 4, struct.pack('<I', BASE))
        machine.cx.call(cw.GEOMETRY, (OBJ, SET, kind))
        return bytes(machine.u.mem_read(OBJ, 0x100))
    gv = [(a, b, c, d, i, k) for a in (0, 1, 2) for b in (0, 1) for c in (0, 2) for d in (0, 1, 2, 6)
          for i in range(5) for k in (0, 0x20)]
    stock_geo = {v: geometry(reference, *v) for v in gv}
    hw = lambda blob, off: struct.unpack_from('<H', blob, off)[0]
    movie = [v for v, g in stock_geo.items() if (hw(g, 0x1e), hw(g, 0x20), hw(g, 0x3c), hw(g, 0x3e)) == (3980, 2240, 3976, 2236)]
    assert movie and all(v[0] == 1 and v[2] == 2 and v[3] in (2, 6) for v in movie), movie
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        d = cw.rec_lines(value) - cw.REC_STOCK if value and cw.rec_lines(value) else 0
        diffs = set()
        for v, want in stock_geo.items():
            got = geometry(patched, *v)
            if v in movie and d:
                assert (hw(got, 0x1e), hw(got, 0x20), hw(got, 0x22), hw(got, 0x24)) == (3980, 2240 + d, 3980, 2240 + d)
                assert (hw(got, 0x26), hw(got, 0x28), hw(got, 0x3c), hw(got, 0x3e)) == (10, 14, 3976, 2236 + d)
                assert 14 + 2240 + d <= cw.rec_lines(value)
                diffs |= {o for o in range(0, 0x100, 2) if hw(got, o) != hw(want, o)}
            else:
                assert got == want, (preset, v)
        cases.append(dict(name=f'resize_geometry_preset_{preset}', passed=True, delta=d,
                          changed_fields=sorted(hex(o) for o in diffs)))

    # Sensor size 0x10132128(mode, size, offset): only codes 4 / 8 follow the preset readout height.
    def sensor(machine, code, flag):
        machine.u.mem_write(SET, bytes([code, 0, flag, 0])); machine.u.mem_write(PLAN, bytes([0xEE]) * 8)
        machine.cx.call(cw.SENSOR_SIZE | 1, (SET, PLAN, PLAN + 4))
        return struct.unpack('<4H', machine.u.mem_read(PLAN, 8))
    stock_sensor = {(k, fl): sensor(reference, k, fl) for k in range(16) for fl in (0, 1)}
    assert stock_sensor[(4, 0)][:2] == (5600, 3174) and stock_sensor[(8, 1)][:2] == (5600, 3174)
    for preset, (label, value) in enumerate(cw.PRESETS):
        patched.put(state + cw.WINDOW_PRESET, preset)
        for (k, fl), want in stock_sensor.items():
            got = sensor(patched, k, fl)
            if k in (4, 8) and value:
                assert got == (5600, cw.down_lines(value)) + want[2:], (preset, k, got)
            else:
                assert got == want, (preset, k, fl, got, want)
        cases.append(dict(name=f'sensor_size_preset_{preset}', passed=True,
                          height=cw.down_lines(value) if value else cw.SENSOR_STOCK))

    # Exercise both real descriptor builders, including all five rate indices.
    # Check every output byte, including the stock plane addresses and pitches.
    def auxiliary(machine, mode, special, lv, quality, kind, rate):
        settings = bytearray(0x1500)
        settings[0:2] = bytes((mode, special))
        struct.pack_into('<I', settings, 4, lv)
        settings[0x4d4:0x4d7] = bytes((rate, quality, kind))
        machine.u.mem_write(SET, bytes(settings))
        machine.u.mem_write(PLAN, bytes(0x40))
        machine.u.mem_write(OBJ, bytes(0x80))
        machine.put(BASE, 0x8884A400)
        machine.put(OBJ + 4, BASE)
        machine.cx.call(cw.AUX_SINGLE, (PLAN, SET))
        machine.cx.call(cw.AUX_PAIR, (OBJ, SET))
        return bytes(machine.u.mem_read(PLAN, 0x40)), bytes(machine.u.mem_read(OBJ, 0x80))

    modes = [(m, sp, lv, q, k, i) for m in (0, 1) for sp in (0, 1) for lv in (0, 1)
             for q in (0, 2) for k in (0, 1, 2) for i in range(5)]
    originals = {args0: auxiliary(reference, *args0) for args0 in modes}
    standby_want = list(cw.AUX_STANDBY_HEIGHTS) + [cw.AUX_STANDBY_HEIGHTS[0]]
    assert standby_want[3] == (233, 117)
    for preset, heights_want in enumerate([(567, 284), (600, 300), (618, 309), (664, 332), (567, 284)]):
        patched.put(state + cw.WINDOW_PRESET, preset)
        patched.u.mem_write(state + cw.AUX_STATS, bytes(16))
        patched.u.mem_write(state + cw.AUX_STANDBY_STATS, bytes(16))
        stand = standby_want[preset]
        for key, orig in originals.items():
            want1, want2 = map(bytearray, orig)
            if key[:5] == (1, 0, 0, 2, 2):
                assert struct.unpack_from('<3H', want1, 2) == (1000, 567, 4512)
                assert struct.unpack_from('<3H', want2, 0x1e) == (1000, 567, 4512)
                assert struct.unpack_from('<3H', want2, 0x32) == (500, 284, 1504)
                assert struct.unpack_from('<I', want2, 0x40)[0] == 0x8884A400 + 0x5B3200
                for target, offsets, h in [(want1, (4, 10), heights_want[0]), (want2, (0x20, 0x26), heights_want[0]),
                                           (want2, (0x34, 0x3a), heights_want[1])]:
                    for offset in offsets:
                        struct.pack_into('<H', target, offset, h)
            if key[:5] in ((1, 0, 1, 2, 0), (1, 0, 1, 2, 1), (1, 0, 1, 2, 2)):
                assert struct.unpack_from('<3H', want1, 2) == (350, 199, 1584)
                assert struct.unpack_from('<3H', want2, 0x1e) == (350, 199, 1584)
                assert struct.unpack_from('<3H', want2, 0x32) == (175, 100, 528)
                assert struct.unpack_from('<I', want2, 0x40)[0] == 0x8884A400 + 0x5B3200
                for target, offsets, h in [(want1, (4, 10), stand[0]), (want2, (0x20, 0x26), stand[0]),
                                           (want2, (0x34, 0x3a), stand[1])]:
                    for offset in offsets:
                        struct.pack_into('<H', target, offset, h)
            assert auxiliary(patched, *key) == (want1, want2), (preset, key)
        packed = heights_want[0] | heights_want[1] << 16
        stats = struct.unpack('<4I', patched.u.mem_read(state + cw.AUX_STATS, 16))
        assert stats == ((5, packed, 5, packed) if preset < len(cw.PRESETS) else (0, 0, 0, 0)), stats
        packed = stand[0] | stand[1] << 16
        stats = struct.unpack('<4I', patched.u.mem_read(state + cw.AUX_STANDBY_STATS, 16))
        assert stats == ((15, packed, 15, packed) if preset < len(cw.PRESETS) else (0, 0, 0, 0)), stats
        cases.append(dict(name=f'auxiliary_descriptors_preset_{preset}', passed=True, modes=len(modes), heights=heights_want,
                          standby=stand))

    # Emulate the observed window27 live-view dimensions before the 4K front end is ready.
    from cmos_rec_snap import decode_slot
    base = state
    for b, size in cw.SNAP_WINDOWS:
        try:
            patched.cx.map(b, size)
        except Exception:
            pass
        patched.u.mem_write(b, bytes((i * 7 + (b >> 12)) & 0xFF for i in range(size)))
    allocs.clear()
    patched.u.mem_write(base + cw.SNAP_BUF, bytes(4))
    tick = int(str(feature['functions']['snap_tick']), 0) | 1
    def read_state(offset):
        return struct.unpack('<I', patched.u.mem_read(base + offset, 4))[0]

    for preset, trigger in ((0, 'aux'), (3, 'isp0'), (1, 'isp1'), (2, 'fallback')):
        patched.put(state + cw.WINDOW_PRESET, preset)
        auxiliary(patched, 1, 0, 0, 2, 2, 0)
        geometry(patched, *movie[0])
        assert read_state(cw.SNAP_COUNT) == cw.SNAP_LIMIT
        assert read_state(cw.SNAP_OBJ) == OBJ
        seq0 = read_state(cw.SNAP_SEQ)
        lines = [2268, 2400, 2472, 2656][preset]
        patched.put(0x20069208, 1400)
        patched.put(0x2006920C, cw.LV_LINES[preset])
        patched.put(0x20380048, (1400 << 16) | cw.LV_LINES[preset])
        patched.put(0x203C0048, 0)
        for bank in range(4):
            patched.put(0x20203280 + bank * 0x400, 350 | (199 << 16))
        after = cw.SNAP_FALLBACK if trigger == 'fallback' else cw.SNAP_DELAY + 4
        for i in range(1, after + 1):
            assert read_state(cw.SNAP_SEQ) == seq0
            if i == cw.SNAP_DELAY + 1:
                patched.put(0x20069208, 4000)
            if i == cw.SNAP_DELAY + 2:
                patched.put(0x2006920C, lines)
            if i == after and trigger == 'aux':
                patched.put(0x20203E80, 1000 | ((lines // 4) << 16))
            if i == after and trigger.startswith('isp'):
                patched.put(0x20380048 if trigger == 'isp0' else 0x203C0048, (4000 << 16) | lines)
            patched.cx.call(tick, (base,))
        seq = struct.unpack('<I', patched.u.mem_read(base + cw.SNAP_SEQ, 4))[0]
        assert seq == seq0 + 1
        assert struct.unpack('<I', patched.u.mem_read(base + cw.SNAP_BUF, 4))[0] == buf
        slot = buf + (seq & 1) * cw.SNAP_SLOT
        head = struct.unpack('<4I', patched.u.mem_read(slot, 16))
        assert head == (seq, preset, OBJ, after), head
        raw_slot = bytes(patched.u.mem_read(slot, cw.SNAP_SLOT))
        decoded = decode_slot(raw_slot, seq & 1, seq, feature)
        assert decoded['capture'] == [4000, lines] and decoded['mode'] == 'recording-front-end'
        assert decoded['auxiliary']['pair']['heights'] == [lines // 4, (lines + 7) // 8]
        for wrong_slot, latest in [(seq & 1, seq + 2), (1 - (seq & 1), seq)]:
            try:
                decode_slot(raw_slot, wrong_slot, latest, feature)
            except ValueError:
                pass
            else:
                raise AssertionError('stale or misdirected slot accepted')
        assert patched.u.mem_read(slot + 16, 16) == patched.u.mem_read(base + cw.AUX_STATS, 16)
        off = slot + cw.SNAP_HEADER
        for b, size in cw.SNAP_WINDOWS:
            assert bytes(patched.u.mem_read(off, size)) == bytes(patched.u.mem_read(b, size)), hex(b)
            off += size
        patched.cx.call(tick, (base,))
        assert struct.unpack('<I', patched.u.mem_read(base + cw.SNAP_SEQ, 4))[0] == seq
    assert allocs == [(2 * cw.SNAP_SLOT, 0)], allocs
    cases.append(dict(name='recording_snapshot_arms_and_fills_slots', passed=True, slot_bytes=cw.SNAP_SLOT))
    # An entire live-view interval must expire without publishing or overwriting either slot.
    before = patched.u.mem_read(buf, 2 * cw.SNAP_SLOT)
    geometry(patched, *movie[0])
    patched.put(0x20069208, 1400)
    patched.put(0x2006920C, 930)
    for _ in range(cw.SNAP_LIMIT + 1):
        patched.cx.call(tick, (base,))
    assert read_state(cw.SNAP_COUNT) == 0 and read_state(cw.SNAP_SEQ) == seq
    assert before == patched.u.mem_read(buf, 2 * cw.SNAP_SLOT)
    cases.append(dict(name='recording_snapshot_rejects_live_view_until_timeout', passed=True))

    # Synthetic single-input SFLT context. Both stock planners call 0x100979EC.
    # Execute their descriptor arithmetic only, without dispatching a hardware job.
    ctx = 0x57200000
    src, tmp, out, cfg = (ctx + i * 0x1000 for i in range(1, 5))
    patched.cx.map(ctx, 0x5000)
    for preset, lines in enumerate((2268, 2400, 2472, 2656)):
        patched.put(state + cw.WINDOW_PRESET, preset)
        patched.u.mem_write(ctx, bytes(0x5000))
        patched.u.mem_write(SET, bytes(0x3000))
        patched.put(SET, 1)
        patched.put(SET + 0x4d4, 0x020200)
        patched.put(src + 4, tmp)
        patched.put(tmp, 0x87AB1400)
        patched.put(ctx + 0x2c, tmp + 8)
        patched.put(tmp + 8, 0x8884A400)
        patched.cx.call(0x10145276, (src, SET))
        patched.cx.call(cw.AUX_PAIR, (ctx + 0x28, SET))
        w, h = struct.unpack('<2H', patched.u.mem_read(src + 0x1a, 4))
        assert (w, h) == (1000, lines // 4)
        count = patched.cx.call(0x10098350, (w, h, 1))
        assert count == 12
        patched.put(ctx + 4, 1)
        patched.put(ctx + 0x18, src)
        patched.put(ctx + 0x138, out)
        patched.put(ctx + 0x140, 0x100 | count)  # +0x141 selects the auxiliary source
        patched.put(ctx + 0x144, tmp + 16)
        patched.put(tmp + 20, tmp + 24)
        patched.put(tmp + 24, 0x90000000)
        levels = [1 << min(i, count - i) for i in range(count)]
        expected_sizes = [((w + k - 1) // k, (h + k - 1) // k) for k in levels]
        for func in (0x10097F54, 0x1009803C):
            patched.u.mem_write(out, bytes(0x2000))
            patched.cx.call(func, (ctx, cfg))
            sizes = [struct.unpack('<2H', patched.u.mem_read(out + 0x78 + 0x68 * i, 4)) for i in range(count)]
            assert sizes == expected_sizes, (preset, hex(func), sizes)
        cases.append(dict(name=f'sflt_auxiliary_plans_preset_{preset}', passed=True, dimensions=expected_sizes))

    menu = MenuFixture(stock, image, dict(functions=dict(cmos_export=feature['functions']['window_cycle'])))
    from verify_cmos_dump import BLOB
    from z30_extensions.features.research import cmos_dump as cdump
    menu.reset(); menu.u.mem_write(STATE, bytes(cw.STATE_BYTES))
    heights = [BLOB + off for off in cw.HEIGHT_OFFSETS]
    # Every rewritten offset must hold the stock 4K height in the real drive data (0xD38 did not).
    assert [struct.unpack_from('<H', blob, off)[0] for off in cw.HEIGHT_OFFSETS] == [cw.STOCK_LINES] * 3
    cases.append(dict(name='height_offsets_hold_stock_height_in_drive_data', passed=True,
                      offsets=[hex(off) for off in cw.HEIGHT_OFFSETS]))
    for h in heights:
        menu.u.mem_write(h, struct.pack('<H', cw.STOCK_LINES))
    sif = BLOB + cw.SIF_PDAF[0]
    menu.u.mem_write(sif, struct.pack('<5H', 7, 12, 12, 12, 7))
    sif_around = bytes(menu.u.mem_read(sif - 16, 42))
    sif_seen = []
    neighbours = [bytes(menu.u.mem_read(h - 6, 16)) for h in heights]
    seen = []
    display_seen = []
    stock_display = [struct.unpack('<I', menu.u.mem_read(a, 4))[0] for a, _ in cw.DISPLAY_FIELDS]
    assert stock_display == [v[0] for _, v in cw.DISPLAY_FIELDS], stock_display
    order = tuple(range(1, len(cw.PRESETS))) + (0,)
    for _ in order:
        status = menu.run()
        display_seen.append([struct.unpack('<I', menu.u.mem_read(a, 4))[0] for a, _ in cw.DISPLAY_FIELDS])
        got = bytes(menu.u.mem_read(sif - 16, 42))
        # 0xCF8 (sif - 8) is the SIF height, rewritten on purpose.
        assert got[:8] == sif_around[:8] and got[10:16] == sif_around[10:16] and got[26:] == sif_around[26:], \
            'SIF neighbours changed'
        sif_seen.append(struct.unpack_from('<5H', got, 16))
        values = tuple(struct.unpack('<H', menu.u.mem_read(h, 2))[0] for h in heights)
        seen.append((struct.unpack('<I', menu.u.mem_read(STATE + cw.WINDOW_PRESET, 4))[0], status, values))
        for h, before in zip(heights, neighbours):
            around = bytes(menu.u.mem_read(h - 6, 16))
            # Mask the SIF focus-pixel first-row fields, which window_set rewrites on purpose.
            masked = lambda b: bytes(0 if any(h - 6 + i - off in (0, 1) for off in (BLOB + o for o in cw.SIF_PDAF)) else x
                                     for i, x in enumerate(b))
            assert masked(around)[:6] == masked(before)[:6] and masked(around)[8:] == masked(before)[8:], \
                'neighbouring bytes changed'
    three = lambda v: (v, v, v)
    want = [(p, cw.WINDOW_STATUS + p, three(cw.down_lines(cw.PRESETS[p][1]) if p else cw.STOCK_LINES)) for p in order]
    assert seen == want, seen
    cases.append(dict(name='menu_cycles_presets_and_three_4k_heights', passed=True, sequence=seen))
    assert sif_seen == [(cw.SIF_PDAF_FIRST[p], 12, 12, 12, cw.SIF_PDAF_FIRST[p]) for p in order], sif_seen
    cases.append(dict(name='menu_cycles_sif_focus_pixel_first_row', passed=True, sequence=sif_seen))
    assert display_seen == [[v[p] for _, v in cw.DISPLAY_FIELDS] for p in order], display_seen
    cases.append(dict(name='menu_cycles_display_crop_table', passed=True, sequence=display_seen))
    menu.u.mem_write(heights[1], struct.pack('<H', 1234))
    menu.run()
    assert struct.unpack('<H', menu.u.mem_read(heights[1], 2))[0] == 1234
    assert struct.unpack('<H', menu.u.mem_read(heights[0], 2))[0] == cw.down_lines(cw.PRESETS[1][1])
    menu.word(cdump.CTX + cdump.BLOB_FIELD, 0)
    menu.run()
    cases.append(dict(name='geometry_untouched_for_unknown_value_or_missing_data', passed=True))

    # Picker: row 2 opens the shared choice picker on the current preset; its callback applies the row.
    from unicorn.arm_const import UC_ARM_REG_R2
    fn = lambda name: int(feature['functions'][name], 16) & ~1
    picker_show = int(report['features']['choice_picker']['functions']['picker_show'], 16) & ~1
    shown = []
    def to_state(uc, *_):
        uc.reg_write(UC_ARM_REG_R0, STATE); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    def at_show(uc, *_):
        shown.append(tuple(uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2)))
        uc.reg_write(UC_ARM_REG_R0, 0); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
    menu.u.hook_add(UC_HOOK_CODE, to_state, begin=fn('bitrate_get'), end=fn('bitrate_get'))
    menu.u.hook_add(UC_HOOK_CODE, at_show, begin=picker_show, end=picker_show)
    menu.reset(); menu.u.mem_write(STATE, bytes(cw.STATE_BYTES))
    for h in heights:
        menu.u.mem_write(h, struct.pack('<H', cw.STOCK_LINES))
    PAGE = STATE + cw.STATE_BYTES + 0x100
    last = len(cw.PRESETS) - 1
    for row in (last, 1, 0, last):
        picked = menu.context.call(fn('window_pick') | 1, (row, PAGE), limit=60_000_000) & 0xFFFFFFFF
        preset = struct.unpack('<I', menu.u.mem_read(STATE + cw.WINDOW_PRESET, 4))[0]
        status = menu.read_word(STATE + cdump.STATUS_OFF)
        values = tuple(struct.unpack('<H', menu.u.mem_read(h, 2))[0] for h in heights)
        display = [struct.unpack('<I', menu.u.mem_read(a, 4))[0] for a, _ in cw.DISPLAY_FIELDS]
        lines = cw.down_lines(cw.PRESETS[row][1]) if row else cw.STOCK_LINES
        assert (picked, preset, status, values) == (1, row, cw.WINDOW_STATUS + row, (lines,) * 3), (row, picked, preset, status, values)
        assert display == [v[row] for _, v in cw.DISPLAY_FIELDS], (row, display)
        page = bytearray(0x40); struct.pack_into('<2H', page, 22, 2, 0)
        menu.u.mem_write(PAGE, bytes(page)); shown.clear()
        menu.context.call(fn('bitrate_action') | 1, (PAGE,), limit=60_000_000)
        assert len(shown) == 1 and shown[0][1:] == (row, PAGE), shown
        count, _, options, callback = struct.unpack('<4I', menu.u.mem_read(shown[0][0], 16))
        assert (count, callback) == (len(cw.PRESETS), fn('window_pick') | 1), (count, hex(callback))
    cases.append(dict(name='picker_opens_on_current_preset_and_callback_applies_row', passed=True))

    verify_preview(reference, patched, state, cases)
    verify_movie_aspect(reference, patched, state, cases)
    verify_playback(reference, patched, state, cases)
    verify_decoder(reference, patched, state, cases)
    verify_frame_rows(stock, image, patched, state, feature['frame_size_rows'], cases, report['features']['images'])
    result = dict(image_sha256=hashlib.sha256(image).hexdigest(), feature=feature['window'], cases=cases, passed=True,
                  limitations=['SIO and GPIO are stubbed. Sensor behaviour requires a camera test.',
                               'Preview settings are synthetic. LCD queue and locks are stubbed.',
                               'Playback metadata is injected, not parsed from disk. No hardware decoder or mode switch.',
                               'SFLT context and MMIO inputs are synthetic. No hardware processing or DMA is executed.'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(f'{len(cases)} cases passed')


if __name__ == '__main__':
    main()
