# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
# Earlier MIT contributions retain their terms (licenses/Wonder-Lantern-Z30-MIT.txt).
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay built MF Thumb decisions through the project's C hold/stop logic on Windows."""

import ctypes
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests.test_mf_trap import Trap, card, trap


def write_model():
    source = (ROOT / 'research/precapture/jpeg_queue.c').read_text(encoding='utf8')

    def part(a, b):
        start = source.index(a)
        return source[start : source.index(b, start)]

    # A 32-bit address field preserves the target layout in this x64 host DLL.
    layout = part('enum phase {', '_Static_assert').replace('volatile u32 *media_source;', 'u32 media_source;')
    code = (
        """
typedef unsigned int u32;
typedef unsigned char u8;
#define MAX_JOBS 64u
#define SLOTS 5u
#define SENSOR_SEEN 24u
#define KEY_LAG 45u
#define CANCEL 0xffffffffu
#define LOAD(x) (x)
#define STORE(x,y) ((x)=(y))
"""
        + layout
        + """
static struct queue batch;
static u32 NOW, stops;
#define FW(a,t,...) stub_##a
#define CAP 0
#define BYTE(a) 2
#define WORD(a) ((a)==4?0x80000000u:(a)==SW2_STATE?0u:1u)
#define fault(q,v) (v)
#define owns_capture(cb) 1
#define seal(q,e,n,t) OK
#define pc_edge(q,e,t,f) ((q)->edge=CANCEL)
#define stub_0x101e389c() 0
#define stub_0x1020ab86(p) (++stops)
#define SW2_STATE 8
#define stub_0x10065334(p) ((void)0)
#define physical_edge(q,e,t) ((q)->edge=CANCEL)
#define stub_0x1021994a(p) return -1
"""
        + part('static int hold(', 'static u32 intercept(')
        + part('static void stop_burst(', 'static int rollback(')
        + """
#define EXPORT __declspec(dllexport)
EXPORT u32 offset(u32 i) {
    struct queue *q=&batch;
    u32 *field=i==0?&q->single:i==1?&q->mechanical:i==2?&q->limit:&q->ticks[0];
    return (u32)((u8 *)field-(u8 *)q);
}
EXPORT u32 replay(u32 *ticks,u32 n,u32 edge,u32 disable) {
    struct queue *q=&batch;
    q->watching=q->single=q->automatic=q->epoch=q->phase=1;
    q->stopping=stops=q->terminal=q->released=0;
    q->enabled=!disable;
    q->units=n;
    q->origin=ticks[0]-100;
    q->edge=edge ? edge-q->origin+1:CANCEL;
    q->window=500;
    q->limit=2;
    q->progress=NOW=ticks[n-1]+15;
    for(u32 i=0;i<n;i++) q->ticks[i]=q->jobs[i].tag.tick=ticks[i];
    u32 mask=0;
    for(u32 i=0;i<n;i++) if(hold(q,&q->jobs[i],i+1)) mask|=1u<<i;
    for(u32 i=0;i<10;i++) pc_poll(q,1);
    return (stops<<16)|mask;
}
"""
    )
    folder = ROOT / 'build/mf-queue-check'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'check.c').write_text(code, encoding='utf8')
    return folder


def compile_model():
    folder = write_model()
    cl = shutil.which('cl') or next(
        Path('C:/Program Files/Microsoft Visual Studio').glob('*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe')
    )
    subprocess.run(
        [str(cl), '/nologo', '/O1', '/GS-', '/LD', 'check.c', '/link', '/NOENTRY', '/NODEFAULTLIB'],
        cwd=folder,
        check=True,
    )
    return load_model(folder)


def load_model(folder):
    dll = ctypes.CDLL(str(folder / 'check.dll'))
    assert [dll.offset(i) for i in range(4)] == [trap.SINGLE, trap.MECHANICAL, trap.LIMIT, trap.TICKS]
    return dll


def run():
    model = compile_model()
    case = Trap()

    def replay(times, edge, disabled=0):
        return model.replay((ctypes.c_uint * len(times))(*times), len(times), edge, disabled)

    checked = 0
    # Z30 JPEG D1 and NEF D2: replay the actual poll decision through hold().
    for period in (86, 100, 110, 111, 138, 150):
        t, green = case.slow_burst(card.LINK_BASE, period, 3 if period <= 110 else 1)
        ticks = [green - 10 + period * i for i in range(-2, 4)]
        case.exposures(t, ticks[:3])
        assert t.edge == ticks[2] + 1
        assert replay(ticks[:3], t.edge) < 65536
        assert replay(ticks, t.edge) == 65536 + (7 << 1)
        checked += 1
    for period in (90, 110, 138, 170):
        for lag in (1, period // 3, period // 2, period - 1):
            t, green = case.buffered(card.LINK_BASE)
            ticks = [green - lag + period * i for i in range(-2, 4)]
            case.exposures(t, ticks[:4])
            middle = 2 if lag * 2 <= period else 3
            assert t.edge == ticks[middle] + 1
            # Before the post-frame, no stop. After it, only one stop even
            # across ten owner polls. Later exposures must be dropped.
            assert replay(ticks[: middle + 1], t.edge) < 65536
            assert replay(ticks[: middle + 1], t.edge, 1) >> 16 == 1
            assert replay(ticks, t.edge) == 65536 + (7 << (middle - 1))
            assert replay(ticks, 0) == 65536
            checked += 1
    # RAW startup with just one preceding frame, and polls delayed by a
    # second post-focus frame. Replay the actual boundary through hold().
    for offsets, observed, middle in [
        ([-10, 130, 270, 410], 2, 1),
        ([-90, 360, 490, 620], 2, 1),
        ([-300, -150, -10, 130, 270, 410], 5, 2),
        ([-120, 20, 160, 300], 3, 1),
    ]:
        t, green = case.buffered(card.LINK_BASE)
        ticks = [green + offset for offset in offsets]
        case.exposures(t, ticks[:observed])
        assert t.edge == ticks[middle] + 1
        assert replay(ticks, t.edge) == 65536 + (7 << (middle - 1))
        checked += 1
    print(f'{checked} timing scenarios passed, C queue offsets verified')


if __name__ == '__main__':
    run()
