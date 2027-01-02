# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the AF-log research kit: an EG with the SD module host and the IMU-task hook,
plus Z30/CORE.ZMOD from research/af/modules/af_log, research/af/modules/af_scan (--module scan) or
research/af/modules/af_handover (--module handover) or research/af/modules/af_retarget (--module retarget);
the ZMOD needs arm-none-eabi-gcc. log and scan share one EG; handover and
retarget each need their own.

For log / log9 / scan the EG is `full` without gyro-evr (gyro-evr owns the IMU hook)
plus module-host and imu-hook; for handover it is `full` without nef-menu (gyro-evr
included; the extension root holds 8 rows) plus module-host and the detection-result hook (face_hook); for
retarget, scan-box, snap, snap-shown, snap-focus, log5..log8 and touchflag (one EG) it is `full` without gyro-evr plus module-host,
imu-hook and face_hook. Read only: the module copies the record at 0xC237F578 on every
stock IMU tick; see docs/af-tracking-research.md.

Usage: build_af_log.py --source Z_30_0120.bin --output OUTDIR
Writes OUTDIR/EG209020.BIN, OUTDIR/EG209020.json and OUTDIR/Z30/CORE.ZMOD.
"""
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--no-zmod', action='store_true', help='EG only (no C compiler needed)')
    p.add_argument('--af-priority', action='store_true', help='also the experimental af-priority task table change')
    p.add_argument('--module', choices=('log', 'log9', 'log10', 'log11', 'log12', 'log5', 'log6', 'log7', 'log8', 'touchflag', 'snap-shown', 'snap-focus', 'snap-area', 'scan-afbox', 'autotrack', 'autotrack-zones', 'autotrack-hide', 'autotrack-ui', 'cseq', 'sel', 'tune', 'tune-log', 'hyst', 'anchor', 'anchor-diag', 'winprobe', 'track', 'lvgrab', 'imtrack', 'find', 'find-points', 'lens', 'lens-drive', 'trk', 'scan', 'scan-box', 'snap', 'handover', 'retarget'), default='log',
                   help='log: sample the AF / detection records; scan: find the words that change only while tracking; '
                        'handover: press OK when a subject appears while tracking; '
                        'retarget: move the tracker onto the subject (method B, no key press); '
                        'scan-box: find the words that change only while the tracking box is shown and moved (screen 1); '
                        'snap: snapshot RAM 300 ms after each tracking start (touch vs button start); '
                        'log5: af_log with the touch / half-press windows (retarget EG); '
                        'log6: af_log with the AF mode chooser windows (retarget EG); '
                        'touchflag: mark OK / half-press tracking as touch-started (retarget EG); '
                        'log7: af_log for the subject-lost timeout and the AF in-focus result (retarget EG); '
                        'snap-shown: snapshots on entering / leaving the tracking mode (screen 1, retarget EG); '
                        'log8: af_log for the OK key code and the UI AF frame lists (retarget EG); '
                        'snap-area: snapshots when auto-area AF comes into focus (AF-S vs AF-C points, tracker; log EG); '
                        'scan-afbox: scan-box over the AF service (chooser 0xC18C0000, AF state 0xC2580000..; log EG); '
                        'autotrack: AF-C auto area in focus without a subject starts the stock touch tracking (log EG); autotrack-zones: the same, the screen zone list rewritten around the AF window centre while it tracks; autotrack-ui: autotrack-zones + the screen told to draw the zone list instead of the tracking box (log EG + trkui_hook); '
                        'cseq: AF-C auto-area zone groups + AF state copy every tick of a half-press (log EG); '
                        'sel: the AF point selection block 0xC21A23C0 every tick of an auto-area half-press (log EG); '
                        'tune: auto-area AF-C search window / zone group size presets, RAM only (log EG); '
                        'tune-log: tune + selection block log per preset (log EG); '
                        'hyst: AF-C main-point hysteresis + default zone preset (hyst EG: log EG + afsel_hook); '
                        'anchor: AF-C window anchored on the first in-focus region, following it slowly (anchor EG: log EG + afanchor_hook); '
                        'anchor-diag: anchor + log of every hook call and of the selection block per tick (anchor EG); '
                        'track: AF-C background tracker: main-point pick, zone group centre and size, connected zone list (hyst EG + afwin_hook + afzone_hook); '
                        'imtrack: AF-C image tracker on the live view, steering the zone group (track EG); '
                        'lvgrab: live-view frames from the LCD controller, read only (track EG); '
                        'winprobe: every caller of the AF window builder 0x101D8F54, read only (probe EG: log EG + afwin_hook); '
                        'find: search 0xC2000000..0xC3FFFFFF for the displayed zone rectangles (log EG); '
                        'find-points: search it for the AF point list {count, zone indices} (log EG); '
                        'lens: lens log for the per-lens focus range lock: lens name hits, focus / AF words (log EG); '
                        'trk: the product AF-C tracker as a module + live-view / state recording (track EG); '
                        'lens-drive: lens + every AF drive command (0x48 / 0x49) with its parameters (log EG + lensdrv_hook)')
    a = p.parse_args()
    from z30_extensions.container import extract_eg, CONTAINER_SHA256
    from z30_extensions.build import build, resolve_presets
    _, features = resolve_presets(['full', 'af-priority'] if a.af_priority else 'full')
    if a.module == 'handover':
        # the extension root fits 8 rows: full has 8 pages, the module host would be the 9th
        research = [f for f in features if f not in ('nef-menu', '3d-tracking', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, face_hook=True)
    elif a.module in ('retarget', 'scan-box', 'snap', 'log5', 'log6', 'touchflag', 'log7', 'snap-shown', 'log8'):
        research = [f for f in features if f not in ('gyro-evr', '3d-tracking', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True, face_hook=True)
    elif a.module in ('anchor', 'anchor-diag'):
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True, anchor_hook=True)
    elif a.module == 'winprobe':
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True, win_hook=True)
    elif a.module in ('track', 'lvgrab', 'imtrack', 'trk'):
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True,
                              afsel_hook=True, win_hook=True, zone_hook=True)
    elif a.module == 'hyst':
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True, afsel_hook=True)
    elif a.module == 'autotrack-ui':
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True, trkui_hook=True)
    elif a.module == 'lens-drive':
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker', 'focus-lock', 'level-type-a')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True,
                              lensdrv_hook=True)
    else:
        research = [f for f in features if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        image, report = build(extract_eg(a.source.read_bytes()), research, module_host=True, imu_hook=True)
    report['container_sha256'] = CONTAINER_SHA256
    report['research'] = 'af-log: read-only AF record sampling (research/af/modules/af_log)'
    a.output.mkdir(parents=True, exist_ok=True)
    eg, meta = a.output / 'EG209020.BIN', a.output / 'EG209020.json'
    if eg.exists() or meta.exists():
        sys.exit(f'{eg} or {meta} exists; refusing to overwrite')
    meta.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    eg.write_bytes(image)
    print(f'Built {eg}: {report["sha256"]}')
    if a.no_zmod:
        return
    with tempfile.TemporaryDirectory() as tmp:
        name = {'log': 'af_log', 'scan': 'af_scan', 'scan-box': 'af_scan', 'scan-afbox': 'af_scan', 'autotrack': 'af_autotrack', 'autotrack-zones': 'af_autotrack', 'autotrack-hide': 'af_autotrack', 'autotrack-ui': 'af_autotrack', 'cseq': 'af_cseq', 'sel': 'af_cseq', 'tune': 'af_tune', 'tune-log': 'af_tune', 'hyst': 'af_hyst', 'anchor': 'af_anchor', 'anchor-diag': 'af_anchor', 'winprobe': 'af_winprobe', 'track': 'af_track', 'lvgrab': 'af_lvgrab', 'imtrack': 'af_imtrack', 'find': 'af_find', 'find-points': 'af_find', 'lens': 'lens_log', 'lens-drive': 'lens_log', 'trk': 'af_tracker_zmod', 'snap': 'af_snap', 'snap-shown': 'af_snap', 'snap-focus': 'af_snap', 'snap-area': 'af_snap', 'log5': 'af_log', 'log6': 'af_log', 'log7': 'af_log', 'log8': 'af_log', 'log9': 'af_log', 'log10': 'af_log', 'log11': 'af_log', 'log12': 'af_log', 'touchflag': 'af_touchflag', 'handover': 'af_handover', 'retarget': 'af_retarget'}[a.module]
        raw = Path(tmp) / f'{name}.bin'
        extra = {'scan-box': ['-DSCAN_BOX'], 'scan-afbox': ['-DSCAN_AFBOX'], 'log5': ['-DLOG5'], 'log6': ['-DLOG6'], 'log7': ['-DLOG7'], 'snap-shown': ['-DSNAP_SHOWN'], 'snap-focus': ['-DSNAP_FOCUS'], 'snap-area': ['-DSNAP_AREA'], 'find-points': ['-DFIND_POINTS'], 'sel': ['-DSEL'], 'tune-log': ['-DLOG'], 'anchor-diag': ['-DDIAG'], 'log8': ['-DLOG8'], 'log9': ['-DLOG9'], 'log10': ['-DLOG10'], 'log12': ['-DLOG12'], 'lens-drive': ['-DDRIVE'], 'autotrack-zones': ['-DSHOW_ZONES'], 'autotrack-hide': ['-DSHOW_ZONES', '-DHIDE_TRACKING'], 'autotrack-ui': ['-DSHOW_ZONES', '-DUI_ZONES']}.get(a.module, [])
        if a.module == 'log11':
            extra = ['-DLOG11', '-DTRK3D_GET=' + report['features']['tracking3d_control']['functions']['trk3d_get'] + 'u']
        subprocess.run(['sh', str(ROOT / 'research' / 'af' / 'modules' / name / 'build.sh'), str(raw), *extra], check=True)
        (a.output / 'Z30').mkdir(exist_ok=True)
        subprocess.run([sys.executable, str(ROOT / 'tools' / 'prepare_module.py'), '--code', str(raw),
                        '--output', str(a.output / 'Z30' / 'CORE.ZMOD')], check=True)


if __name__ == '__main__':
    main()
