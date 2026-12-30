# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The build backend of one version of this code, driven by the builder window.

The window (src/wl_builder) runs this module's Api in a worker process of the
version the user picked, so the window and this module evolve separately:
keep Api's method names and arguments compatible, and raise MIN_BUILDER when
a change needs a newer window. Never connects to a camera; writes only the
folder or SD card the user picks."""
import base64
import binascii
import errno
import hashlib
import locale
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import card, sound_wav
from .build import FULL_FEATURES, PRESETS, resolve_presets
from .cli import PRESET_LABELS
from .container import CONTAINER_SHA256, CONTAINER_SIZE
from .host import builtin_luts, builtin_np3

SOURCE_NAME = 'Z_30_0120.bin'
KIT_STEM = 'card'
MODES = ('loader', 'patch')
MIN_BUILDER = 1          # wl_builder.PROTOCOL this version needs
# Selectable next to full instead of being implied by it.
OPT_IN_PRESETS = tuple(name for name in PRESETS if name != 'full' and name not in FULL_FEATURES)

PRESET_LABELS_EN = {
    'full': 'All thirty features, including pre-capture, Live Photo, Open gate, video Tone mode (SDR / HLG / N-Log), starlight view, Custom DISP (per-page histogram, level with Type A, detailed / simple info), aspect profiles with native black bars, photo zebra (+ Fn key toggle), i-menu page 2, photo LUT, the film-style date stamp, film grain, the portrait layout, the NEF compression menu, gyro e-VR, 3D tracking, the AF frame colours, Enhanced AF-C, the focus limit, the ISO double press for Auto ISO and the focal length',
    'liveview-dual': 'Histogram and level together on a new full-info DISP page; replaced by custom-disp, not in full, cannot be combined with custom-disp',
    'custom-disp': 'Custom DISP: Focus & display -> Custom DISP sets the level (OFF / Stock / Type A), the histogram and detailed / simple info for each of DISP 0-3; DISP 4 stays Monitor off; OFF is exactly stock; saved in Z30/WL.CFG; included in full, replaces liveview-dual and level-type-a',
    'shutter-sound': 'Custom electronic shutter sound and an experimental half-press focus cue (off by default)',
    'starlight': 'Starlight view: photo live view exposed for 1/15, 1/8 or 1/4 s so dark scenes are easier to see; stock again on a half press, while shooting and while recording, photos unchanged; Fn toggle; off at every power-on; included in full',
    'pre-capture': 'Pre-capture: a half press in focus keeps buffering, and the full press saves the 3 or 5 electronic-shutter photos before it plus one mechanical shot; Photo -> Pre-capture, off by default; not together with Live Photo; 1/60 s or faster; card files only, included in full',
    'live-photo': 'Live Photo: buffers from about 0.3 s into a half press and saves an extra JPEG with about 3 s of video from before the shot; Photo -> Live Photo, off by default; not together with pre-capture; card files only, included in full',
    'open-gate': 'Open gate: three 3:2 full-sensor 4K rows (24p / 25p / 30p) at the end of the movie Frame size/frame rate list; card files only, included in full',
    'oversampled-1080p': 'Oversampled 1080p: three 1080p HQ rows (24p / 25p / 30p) at the end of the movie Frame size/frame rate list, scaled down from the 4K readout, with much less moire; needs open-gate; card files only, included in full',
    'red-night': 'Astro Red Night Mode (Focus & display -> Red night mode): hardware LCD output matrix switches the entire display (live view, menus, playback) to pure red (OFF / Red light / Dim red / Ultra-dim) with zero CPU cost and no effect on photos, videos, or HDMI; included in full',
    'm900': '900-second exposure in M mode',
    'mtp-fast': 'Faster MTP property list queries',
    'video-rot': 'Automatic video orientation, locked when recording starts',
    'bitrate-slowmo-uncap': 'In-camera bitrate profiles; longer slow-motion recording',
    'tone-mode': 'Video Tone mode (SDR / HLG / N-Log), shown in both the stock Movie Shooting Menu and Extensions -> Video; enables stock BT.2020 HLG and N-Log curves (SDR by default, saved in Z30/WL.CFG); currently 8-bit 4:2:0 encoding, and after power-on non-SDR modes need one Photo -> Movie switch to latch',
    'mode-look-memory': 'Per-mode look memory: remembers and restores Photo LUT (with strength), Cloud Color, Film grain (with Write to NEF) and Soft focus for P/S/A/M/U1/U2/U3 when the mode dial turns (skips AUTO); Extensions -> Image effects, off by default, saved in Z30/WL.CFG',
    'aspect-profiles': 'Custom photo aspect ratios; the camera crops live view natively and draws its own black bars (as for stock 1:1 / 16:9), keeps stock grid',
    'photo-zebra': 'Zebra pattern in photo live view, with its own switch, pattern and threshold, and a Highlight display entry in custom setting f2 (Fn1 / Fn2) to toggle it directly',
    'wifi-5ghz': 'Wi-Fi 5 GHz region unlock; all valid profiles request US/-1, included in full',
    'portrait-ui': 'Portrait layout for photo live-view info when held upright, redrawn after each turn, off by default; included in full',
    'nef-uncompressed': 'Experimental: NEF fixed to uncompressed (confirmed on the camera as Packed 14-bit); not in full, replaces the nef-menu inside full',
    'nef-compressed': 'Experimental: NEF fixed to compressed (lossy), confirmed on the camera as Lossy type 2; not in full, replaces the nef-menu inside full',
    'focal-length': 'Show the focal length for every CPU lens in photo live view (stock: power zoom only); always on; included in full',
    'film-grain': 'Film grain on JPEGs (FUJI400 / HP5, strength 1-6, ported from Wonder Lantern Z5), off by default in the camera menu; included in full',
    'soft-focus': 'In-camera Soft Focus (White Mist / Black Mist, Low / Mid / Strong, ported from Wonder Lantern Z5), applied on JPEG luma before 3D LUT and grain, off by default in Photo -> Soft focus; included in full',
    'skin-soften': 'In-camera Portrait Skin Softening (OFF / Low / Mid / Strong, F5 edge-preserving face smoothing ported from Wonder Lantern Z5), uses detected human face boxes, off by default in Photo -> Skin softening; included in full',
    'net-priority': 'Network priority menu: Default (stock) / High (26-30) / Aggressive (25-29) for the Wi-Fi / remote (PTP-IP) tasks, set at run time, still below live view, AF, detection, recording; flashed EG only',
    'battery-percent': 'Experimental: battery icon with the charge in percent in photo live view (red at 20% and below); always on; not in full',
    'photo-lut': 'Direct-capture 3D LUT (DLTP v5 .YF4, 64 MiB in memory) applied before JPEG encoding with MIPU live-view preview, 16 card slots (Z30/LUT/LUT01..16.YF4, custom names, Fn+dial switch); included in full',
    'color-five-ui': 'Five-tile Cloud Color and Photo LUT picker with flower previews on the SD card (auto-included in GUI patch builds with photo-lut; opt-in on CLI)',
    'imenu-page2': 'A second page of 12 cells for the photo i menu (24 in all); up on the top row or down on the bottom row flips the page, in the i menu and in custom setting f1, saved in Z30/WL.CFG; without the card the i menu is stock; included in full',
    'nef-menu': 'Experimental: choose NEF compression (lossless/compressed/uncompressed) in the extension menu, saved to WL-NEF.CFG; included in full, all three choices confirmed on the camera',
    'date-stamp': 'Film-style date stamp on JPEGs, six formats including YYYY-MM-DD, four colors and an optional glow, turned for portrait, off by default; included in full',
    'gyro-evr': 'Gyro e-VR & Gyroflow data: in-body gyro stabilization in movie mode (yaw/pitch/roll, cooperates with lens VR) plus an independent Gyroflow metadata track switch (200 Hz gyro/accel/focal/exposure appended after recording, off by default); Extensions menu Standard/Enhanced/Native crop/OFF + Gyroflow data; included in full',
    '3d-tracking': '3D tracking: with photo AF-C and auto-area AF the start box comes up by itself, a half-press tracks what is in it and the box returns on release; with Auto-area AF (people) or (animals) it hands over to the eye / face and goes on tracking the object when detection loses it; a lost object is tracked again from its last place, and the box stays put while something covers it; photo shooting menu Disable/Enable, OFF by default; included in full',
    'af-tracker': 'AF-C tracking: in photo auto-area AF-C a half-press locks the region the camera first focused on in the live-view image and moves the focus point and green zones with it; scenes it cannot track are left to stock AF; when it is lost the camera picks again and the old region is followed again when it comes back; menu OFF / ON (zone group always 3x3, ON by default); included in full',
    'af-priority': 'Experimental: continuous-AF tasks CONTAF / AF_AREA from priority 24 / 18 to 15 (above the subject detection workers, below the live-view pipeline) so the AF-C cycle waits less; flashed EG only, not in full',
    'subject-shield': 'Experimental: with a person or animal detected in auto-area AF, a half-press stays on the phase points that are still on the subject when a branch, a hand or the background covers part of its box; Extensions menu -> Subject shield OFF / ON, OFF by default; not yet tested on the camera, not in full',
    'track-recover': 'Experimental: with 3D, touch or enhanced AF-C tracking, the box stays where the subject was last seen while something covers it, and does not jump to something else; Extensions menu -> Track recovery OFF / ON, OFF by default; not together with network priority; not yet tested on the camera, not in full',
    'af-jump-confirm': 'In AF-C, a measurement that suddenly jumps far away moves the lens only when the next one agrees, so one wrong measurement does not pull the focus off; when the lens is waiting, three measurements that agree end the wait; Extensions menu -> AF jump confirm OFF / ON / Compare (every other time), OFF by default; tested on a camera indoors in auto-area AF',
    'focus-lock': 'Focus limit and distance scale: turning the focus ring shows an EXPEED 7-style distance scale with x.x m on the photo live view; the Focus limit menu sets the current distance as this lens\'s near / far limit and AF stays inside; kept per lens (serial number) in WL-FOCUS.CFG; lenses that report no distance (third-party) are not supported; included in full',
    'level-type-a': 'Type A virtual horizon: Focus & display -> Level type -> Type A replaces the stock level of the photo LCD live view with the EXPEED 7 (Z8) style (a roll line across the screen, moving pitch marks, green when level); Stock by default; needs focus-lock; not in card builds; not in full (custom-disp offers Type A per page), cannot be combined with custom-disp',
    'iso-double-click': 'Double press of the ISO button on the shooting screen toggles Auto ISO: ISO sensitivity auto control in photo mode, auto ISO in M in movie mode; holding ISO and turning a dial works as before; Photo -> ISO x2: Auto Enable / Disable (Enable by default); not in card builds; included in full',
    'af-frame-colour': 'AF frame colours in the style of Nikon EXPEED 7 cameras (Z9, Z8, Z6III and others): the tracking and person / animal boxes are white, green when a half-press focuses and red when it does not, in AF-S and AF-C alike; the movie-mode person / animal box is white; plain auto-area AF-C frames turn green in focus; other frames unchanged; photo shooting menu Enable / Disable (Enable by default); included in full',
    'face-v2': 'Experimental: built-in FaceNetV2 (v2_9m + second-pass chooser) + EyeNet (eye_e16) face/eye enhancement, filling in only when stock detection misses without overriding stock results; Extensions -> Photo -> AI face & eye toggle (ON by default, saved in Z30/WL.CFG); every=4, eye refinement on primary face only; card files only',
    'bird-v1': 'Experimental: built-in BirdNet (b7m) + BirdEyeNet (be24) bird/bird-eye AF with independent mode switch (Photo Shooting Menu / Extensions -> Focus & display -> AI bird AF: OFF / Animal+Bird / Bird only, saved in Z30/WL.CFG); shares memory and background task with face-v2; card files only',
}

# Short titles for the feature cards; PRESET_LABELS / PRESET_LABELS_EN hold the details.
PRESET_TITLES = {
    'zh': {
        'full': '全部功能', 'liveview-dual': '直方图＋水平仪同屏', 'custom-disp': '自定义 DISP', 'red-night': '星空红光模式', 'shutter-sound': '自定义快门声音',
        'm900': 'M 档 900 秒曝光', 'mtp-fast': 'MTP 加速', 'video-rot': '视频自动方向',
        'bitrate-slowmo-uncap': '高码率与慢动作扩展', 'aspect-profiles': '多画幅', 'tone-mode': '视频色调模式', 'mode-look-memory': '按模式记忆风格',
        'photo-zebra': '照片斑马纹', 'wifi-5ghz': 'Wi-Fi 5 GHz', 'date-stamp': '日期水印',
        'portrait-ui': '竖拍显示', 'gyro-evr': '陀螺仪电子防抖', '3d-tracking': '3D 跟踪',
        'af-frame-colour': '对焦框颜色', 'af-tracker': 'AF-C 跟踪', 'subject-shield': '主体防遮挡（实验）', 'track-recover': '跟踪找回（实验）', 'af-jump-confirm': '对焦跳动确认', 'focus-lock': '对焦范围锁', 'level-type-a': 'Type A 水平仪', 'iso-double-click': '双击 ISO 自动 ISO', 'af-priority': 'AF 优先级（实验）', 'focal-length': '焦距显示', 'nef-menu': 'NEF 压缩菜单',
        'nef-uncompressed': 'NEF 固定未压缩', 'nef-compressed': 'NEF 固定压缩',
        'color-five-ui': '云创和 LUT 五图预览（实验）',
        'starlight': '星光视图', 'pre-capture': '预拍摄', 'live-photo': '实况照片', 'open-gate': 'Open Gate 3:2 录像', 'oversampled-1080p': '1080p 超采样', 'battery-percent': '电量百分比', 'net-priority': '网络优先级', 'film-grain': '胶片颗粒', 'soft-focus': '柔焦', 'skin-soften': '美颜磨皮', 'photo-lut': '照片 LUT', 'imenu-page2': 'i 菜单第 2 页',
        'face-v2': 'AI 人脸眼部（实验）', 'bird-v1': 'AI 鸟类对焦（实验）',
    },
    'en': {
        'full': 'Everything', 'liveview-dual': 'Histogram + level', 'custom-disp': 'Custom DISP', 'red-night': 'Red night mode', 'shutter-sound': 'Custom shutter sound',
        'm900': '900 s in M mode', 'mtp-fast': 'Faster MTP', 'video-rot': 'Video orientation',
        'bitrate-slowmo-uncap': 'Bitrate & slow motion', 'aspect-profiles': 'Aspect profiles', 'tone-mode': 'Tone mode', 'mode-look-memory': 'Mode look memory',
        'photo-zebra': 'Photo zebra', 'wifi-5ghz': 'Wi-Fi 5 GHz', 'date-stamp': 'Date stamp',
        'portrait-ui': 'Portrait layout', 'gyro-evr': 'Gyro e-VR', '3d-tracking': '3D tracking',
        'af-frame-colour': 'AF frame colours', 'af-tracker': 'Enhanced AF-C', 'subject-shield': 'Subject shield (experimental)', 'track-recover': 'Track recovery (experimental)', 'af-jump-confirm': 'AF jump confirm', 'focus-lock': 'Focus limit', 'level-type-a': 'Type A level', 'iso-double-click': 'ISO double press', 'af-priority': 'AF priority (experimental)', 'focal-length': 'Focal length', 'nef-menu': 'NEF compression menu',
        'nef-uncompressed': 'NEF fixed uncompressed', 'nef-compressed': 'NEF fixed compressed',
        'color-five-ui': 'Five-tile color picker (experimental)',
        'starlight': 'Starlight view', 'pre-capture': 'Pre-capture', 'live-photo': 'Live Photo', 'open-gate': 'Open gate 3:2 video', 'oversampled-1080p': 'Oversampled 1080p', 'battery-percent': 'Battery percent', 'net-priority': 'Network priority', 'film-grain': 'Film grain', 'soft-focus': 'Soft focus', 'skin-soften': 'Skin softening', 'photo-lut': 'Photo LUT', 'imenu-page2': 'i menu page 2',
        'face-v2': 'AI face & eye (experimental)', 'bird-v1': 'AI bird AF (experimental)',
    },
}


_SOURCE_CHECK_CACHE = {}


def check_source(path):
    """Return 'ok', 'missing' or 'bad' without reading a wrong-sized file."""
    path = Path(path)
    if not path.is_file():
        return 'missing'
    stat = path.stat()
    if stat.st_size != CONTAINER_SIZE:
        return 'bad'
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, CONTAINER_SHA256)
    cached = _SOURCE_CHECK_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    result = 'ok' if digest == CONTAINER_SHA256 else 'bad'
    _SOURCE_CHECK_CACHE.clear()
    _SOURCE_CHECK_CACHE[key] = result
    return result


def next_free_kit(folder):
    """Pick the first kit folder that does not exist yet."""
    folder = Path(folder)
    index = 1
    while True:
        candidate = folder / (KIT_STEM if index == 1 else f'{KIT_STEM}-{index}')
        if not candidate.exists():
            return candidate
        index += 1


def latest_kit(folder):
    """The newest folder under FOLDER that holds a resident loader EG, or None."""
    folder = Path(folder)
    if not folder.is_dir():
        return None
    kits = [p for p in folder.iterdir()
            if (p / card.RESIDENT_NAME).is_file() and (p / card.REPORT_NAME).is_file()]
    return max(kits, key=lambda p: (p / card.RESIDENT_NAME).stat().st_mtime, default=None)


def selected_presets(states):
    """Map preset name to checkbox state; full stands for every preset it contains."""
    if states.get('full'):
        return ['full'] + [name for name in OPT_IN_PRESETS if states.get(name)]
    return [name for name in PRESETS if states.get(name)]


def gui_states(states):
    """The page offers only full and what it contains; opt-in presets stay on the command line."""
    return {name: on for name, on in states.items() if name not in OPT_IN_PRESETS}


def _writable(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / '.write-test'
        probe.write_bytes(b'')
        probe.unlink()
        return True
    except OSError:
        return False


def user_config_file():
    """Per-user config file that survives replacing/upgrading the packaged executable."""
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or (Path.home() / '.config'))
    return base / 'WonderLanternZ30' / 'settings.json'


def load_saved_source():
    """Return the remembered stock firmware path if it still exists and verifies, else ''."""
    import json
    cfg = user_config_file()
    try:
        data = json.loads(cfg.read_text(encoding='utf-8'))
        path = (data.get('source') or '').strip()
    except (OSError, ValueError, TypeError):
        return ''
    return path if path and check_source(path) == 'ok' else ''


def save_source_path(path):
    """Remember a verified stock firmware path across exe upgrades."""
    _update_user_config(source=str(Path(path).resolve()))


def _read_user_config():
    import json
    cfg = user_config_file()
    try:
        data = json.loads(cfg.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _update_user_config(**updates):
    import json
    cfg = user_config_file()
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        data = _read_user_config()
        data.update(updates)
        cfg.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    except OSError:
        pass


def app_folder():
    """Where the program looks for the firmware and writes output/.

    From source: the working directory. Packaged: the folder beside the program
    (on macOS beside WonderLanternZ30.app, not inside it). When that folder cannot
    be written (a macOS app run from a quarantined download, a read-only
    install), ~/WonderLanternZ30 instead."""
    if not getattr(sys, 'frozen', False):
        return Path.cwd()
    folder = Path(sys.executable).resolve().parent
    if sys.platform == 'darwin':
        bundle = next((p for p in folder.parents if p.suffix == '.app'), None)
        if bundle:
            folder = bundle.parent
    return folder if _writable(folder / 'output') else Path.home() / 'WonderLanternZ30'


def _system_language():
    """The desktop's UI language when locale has none: 'zh'/'en' on Windows, else a code like zh-Hans."""
    if sys.platform == 'win32':
        import ctypes
        return 'zh' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else 'en'
    if sys.platform == 'darwin':
        # An app started from Finder gets no LANG; the language list is in the user defaults.
        try:
            out = subprocess.run(['defaults', 'read', '-g', 'AppleLanguages'],
                                 capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return ''
        return out.replace('(', '').replace('"', '').strip().split(',')[0].strip()
    return os.environ.get('LANGUAGE', '').split(':')[0]


def ui_language():
    name = locale.getlocale()[0] or ''
    if not name or name in ('C', 'POSIX'):
        name = _system_language() or ''
    return 'zh' if name.lower().startswith(('zh', 'chinese')) else 'en'


def has_resident(folder):
    """'both', 'none' or 'partial': whether FOLDER holds a loader EG and its report."""
    present = [(Path(folder) / n).is_file() for n in (card.RESIDENT_NAME, card.REPORT_NAME)]
    return 'both' if all(present) else 'partial' if any(present) else 'none'


def output_problem(mode, output):
    """None when the folder OUTPUT can take this build, else (message key, detail).

    A card file needs no loader EG in OUTPUT: without one it is built for the
    loader EG this program builds (the same bytes every time)."""
    existing = [str(p) for p in card.kit_outputs(output, mode == 'patch', mode == 'loader') if p.exists()]
    if existing:
        return 'kit_exists', ', '.join(existing)
    if mode == 'patch' and has_resident(output) == 'partial':
        return 'half_resident', ''
    return None


def _output_folder(value):
    # Camera volume labels can end in a space, including on exFAT.
    value = value or ''
    return value if sys.platform == 'darwin' and value.startswith('/Volumes/') else value.strip()


def _unlink_slot_file(root, names):
    """Delete the first file among NAMES that exists under ROOT (the one the page displays) and
    return; nothing to delete is not an error. OSError propagates."""
    for name in names:
        path = root / name
        if path.is_file():
            with card.refresh_slot_previews(root, names):
                path.unlink()
            return


def _is_denied(error):
    """True for PermissionError or errno EACCES / EPERM / EROFS (write-protected, read-only,
    file in use): the OS refused, so the page shows its own wording, not str(ERROR)."""
    denied_codes = (errno.EACCES, errno.EPERM, errno.EROFS)
    return isinstance(error, PermissionError) or getattr(error, 'errno', None) in denied_codes


def _delete_error(error):
    """The reply of a failed slot deletion. PermissionError or errno EACCES / EPERM / EROFS
    (write-protected, read-only, file in use) is 'delete_denied' without the OS message; any
    other OSError, or a bad slot number, is 'delete_failed' with str(ERROR) as the detail."""
    if _is_denied(error):
        return dict(ok=False, key='delete_denied', detail='')
    return dict(ok=False, key='delete_failed', detail=str(error))


def _move_error(error):
    """The reply of a failed slot move. An unrecoverable swap (card.MoveStuck) is 'move_stuck'
    with the temporary file's path; permission / read-only refusals are 'move_denied' without
    the OS message; any other OSError, or a bad slot number, is 'move_failed' with str(ERROR)."""
    if isinstance(error, card.MoveStuck):
        return dict(ok=False, key='move_stuck', detail=str(error))
    if _is_denied(error):
        return dict(ok=False, key='move_denied', detail='')
    return dict(ok=False, key='move_failed', detail=str(error))


def _drive_flags(p):
    has_dcim = (p / 'DCIM').is_dir()
    has_z30 = (p / 'Z30').is_dir()
    has_loader_info = (
        (p / card.LOG_PATH).is_file()
        or (p / card.LOADER_INFO_PATH).is_file()
        or (p / card.REPORT_NAME).is_file()
    )
    has_pat = (p / card.PAT_PATH).is_file()
    has_patch = (p / card.PATCH_PATH).is_file() or has_pat
    fs = card.volume_filesystem(p)
    return dict(has_dcim=has_dcim, has_z30=has_z30,
                has_loader_info=has_loader_info, has_patch=has_patch,
                has_pat=has_pat, filesystem=fs, is_fat32=fs in card.FAT_FILESYSTEMS)


def list_drives():
    """Return removable/mounted card drives as [{path, name, label, has_dcim, has_z30, has_loader_info, has_patch}]."""
    drives = []
    if sys.platform == 'win32':
        import ctypes
        k32 = ctypes.windll.kernel32
        buf = ctypes.create_unicode_buffer(512)
        n = k32.GetLogicalDriveStringsW(len(buf), buf)
        raw = buf.value if n <= 0 else buf[:n]
        for root_str in raw.split('\0'):
            if not root_str:
                continue
            if k32.GetDriveTypeW(root_str) != 2:  # DRIVE_REMOVABLE
                continue
            vol = ctypes.create_unicode_buffer(261)
            if not k32.GetVolumeInformationW(root_str, vol, len(vol), None, None, None, None, 0):
                continue                            # a card reader's letter without a (readable) card
            label = vol.value.strip()
            p = Path(root_str)
            try:
                flags = _drive_flags(p)
            except OSError:
                continue
            letter = root_str.rstrip('\\')
            display = f'{letter} ({label})' if label else letter
            drives.append(dict(path=root_str, name=display, label=label, **flags))
    elif sys.platform == 'darwin':
        vols = Path('/Volumes')
        if vols.is_dir():
            for p in sorted(vols.iterdir()):
                if not p.is_mount() or p.is_symlink():
                    continue
                try:
                    flags = _drive_flags(p)
                except PermissionError:
                    # The user needs to see the card in order to grant access.
                    flags = dict(has_loader_info=False, has_z30=False, has_dcim=False, has_patch=False)
                except OSError:
                    continue
                drives.append(dict(path=str(p), name=p.name, label=p.name, **flags))
    else:
        user = os.environ.get('USER', '')
        roots = [Path('/media') / user, Path('/run/media') / user, Path('/mnt')]
        seen = set()
        for base in roots:
            if not base.is_dir():
                continue
            for p in sorted(base.iterdir()):
                if not p.is_mount() or str(p) in seen:      # a plain folder is not a card
                    continue
                seen.add(str(p))
                try:
                    flags = _drive_flags(p)
                except OSError:
                    continue
                drives.append(dict(path=str(p), name=p.name, label=p.name, **flags))
    drives.sort(key=lambda d: (not d['has_loader_info'], not d['has_z30'], not d['has_dcim'], d['path']))
    return drives


_RESIDENT_CACHE = {}
_RESIDENT_CACHE_LOCK = threading.Lock()
_PREWARMING_KEYS = set()


def _source_cache_key(source):
    path = Path(source)
    stat = path.stat()
    return (str(path.resolve()), stat.st_size, stat.st_mtime_ns)


def cached_resident_for(source):
    """Return the cached Resident for SOURCE without blocking, or None if not ready yet."""
    try:
        key = _source_cache_key(source)
    except OSError:
        return None
    with _RESIDENT_CACHE_LOCK:
        return _RESIDENT_CACHE.get(key)


def expected_resident_for(source):
    """Cached Resident built by this program for stock firmware SOURCE."""
    path = Path(source)
    key = _source_cache_key(path)
    with _RESIDENT_CACHE_LOCK:
        cached = _RESIDENT_CACHE.get(key)
        if cached is not None:
            return cached
    from .container import extract_eg
    stock = extract_eg(path.read_bytes())
    built = card.build_resident(stock)
    with _RESIDENT_CACHE_LOCK:
        _RESIDENT_CACHE.clear()
        _RESIDENT_CACHE[key] = built
    return built


_REAL_EXPECTED_RESIDENT_FOR = expected_resident_for


def prewarm_resident(source):
    """Warm _RESIDENT_CACHE on a background daemon thread so drive checks stay instant."""
    clean = (source or '').strip()
    if not clean:
        return
    try:
        key = _source_cache_key(clean)
    except OSError:
        return
    with _RESIDENT_CACHE_LOCK:
        if key in _RESIDENT_CACHE or key in _PREWARMING_KEYS:
            return
        _PREWARMING_KEYS.add(key)

    def _worker():
        try:
            if check_source(clean) == 'ok':
                expected_resident_for(clean)
        except (ValueError, OSError):
            pass
        finally:
            with _RESIDENT_CACHE_LOCK:
                _PREWARMING_KEYS.discard(key)

    threading.Thread(target=_worker, daemon=True).start()


def has_mod_toolchain():
    from . import mod_set
    try:
        mod_set._build_mod().find_toolchain()
        return True
    except (ValueError, FileNotFoundError, OSError):
        return False


MODS_ENV = 'WL_MODS'     # the card mod framework is frozen (2026-12-08): the picker only with WL_MODS=1


def available_mods(base):
    """Mods the page offers (Phase 5): prebuilt BASE/mods/*.PAT (no toolchain needed) and,
    where arm-none-eabi-gcc is installed, this repository's mods/ catalog. Empty: no picker.
    The mod framework is frozen, so the page offers none unless WL_MODS=1 is set."""
    from . import mod_set
    if os.environ.get(MODS_ENV) != '1':
        return []
    found = []
    folder = Path(base) / 'mods'
    if folder.is_dir():
        for path in sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == '.pat'):
            try:
                mod = mod_set.load(str(path))
            except (ValueError, OSError):
                continue
            found.append(dict(id=str(path), file=mod.name, title=mod.meta.name or mod.meta.mod_id))
    catalog = mod_set.catalog()
    if catalog and has_mod_toolchain():
        found += [dict(id=name, file=mod_set.short_name(name), title=mod_set.source_title(path) or name)
                  for name, path in catalog.items()]
    return found


def _gui_patch_presets(presets):
    """GUI card patches with photo-lut (including full) automatically include color-five-ui."""
    chosen = [presets] if isinstance(presets, str) else list(presets)
    if not chosen:
        return chosen
    _, features = resolve_presets(chosen)
    if 'photo-lut' in features and 'color-five-ui' not in chosen:
        chosen.append('color-five-ui')
    return chosen


def _write_slot_with_preview(target_yf4: Path, write_temp_yf4):
    """Commit the recipe last. Until then the original YF4 stays at its live path."""
    from shutil import copyfile, rmtree
    from tempfile import mkdtemp
    from .host import color_previews

    target_yf4.parent.mkdir(parents=True, exist_ok=True)
    target_png = target_yf4.with_suffix('.PNG')
    staging = Path(mkdtemp(dir=target_yf4.parent, prefix='.slot_'))
    recipe = staging / target_yf4.name
    previous = staging / target_png.name
    keep_backup = False
    try:
        res = write_temp_yf4(recipe)
        data = color_previews.render(recipe)
        had_png = target_png.is_file()
        if had_png:
            copyfile(target_png, previous)
        color_previews.write_png(target_png, data)
        try:
            recipe.replace(target_yf4)
        except OSError:
            if had_png:
                try:
                    previous.replace(target_png)
                except OSError as error:
                    keep_backup = True
                    raise OSError(f'Could not restore preview. Original saved at {previous}') from error
            else:
                target_png.unlink(missing_ok=True)
            raise
        return res
    finally:
        if not keep_backup:
            rmtree(staging, ignore_errors=True)


def run_build(mode, source, presets, output, overwrite=False, mods=()):
    """Build and describe the result for the page; raises ValueError/OSError on failure."""
    from .host import color_previews

    # GUI kits always put the extension menu in the eighth menu tab (with its status page).
    build_presets = _gui_patch_presets(presets) if mode == 'patch' else presets
    kwargs = dict(patch_only=mode == 'patch', loader_only=mode == 'loader',
                  menu_tab=True, rebuild_resident=mode == 'patch')
    if overwrite:
        kwargs['overwrite'] = True
    if mods and mode != 'loader':
        kwargs['mods'] = list(mods)
    kit = card.write_kit(source, build_presets, output, **kwargs)
    written = list(kit['written'])
    if mode == 'patch' and 'color-five-ui' in resolve_presets(build_presets)[1]:
        z30_dir = Path(output) / 'Z30'
        for rel in color_previews.backfill_missing(z30_dir):
            written.append(z30_dir / rel)
    return dict(kind=mode, folder=str(output), files=[str(p) for p in written],
                resident_from=kit['resident_from'],
                sha256=kit['resident_sha256'], resident_id=f'{kit["resident"].identity:#010x}',
                patch=str(output / card.PATCH_PATH), patch_bytes=kit['patch_bytes'],
                pat=str(output / card.PAT_PATH) if kit.get('fat32_compat') else '',
                fat32_compat=bool(kit.get('fat32_compat')),
                filesystem=kit.get('filesystem', ''),
                mods=[m['file'] for m in kit.get('mods', [])], restore=kit.get('restore', []))


class Api:
    """Methods the builder window calls (through wl_builder.worker); each may run on its own thread."""

    def __init__(self):
        self._base = app_folder()
        self._window = None
        self._busy = threading.Lock()

    def initial(self):
        source = self._base / SOURCE_NAME
        resolved_source = str(source) if source.is_file() else load_saved_source()
        if resolved_source:
            prewarm_resident(resolved_source)
        return dict(
            language=ui_language(), presets=[n for n in PRESETS if n not in OPT_IN_PRESETS],
            full=sorted(FULL_FEATURES),
            titles=PRESET_TITLES,
            labels={'zh': PRESET_LABELS, 'en': PRESET_LABELS_EN},
            source=resolved_source,
            outputs={'loader': str(next_free_kit(self._base / 'output')),
                     'patch': str(self.patch_folder()),
                     'sound': str(self._base / 'output' / 'sound'),
                     'lut': str(self._base / 'output' / 'lut'),
                     'np3': str(self._base / 'output' / 'np3')},
            drives=list_drives(),
            builtin_luts=builtin_luts.list_presets(),
            builtin_np3=builtin_np3.list_presets(),
            lut_precise=True,
            half_sound_path=sound_wav.SOUND_SLOTS['half'].as_posix(),
            version=current_app_version(),
            mods=available_mods(self._base))

    def patch_folder(self):
        """The newest loader folder that has no card file yet, else a fresh folder."""
        output = self._base / 'output'
        kit = latest_kit(output)
        if kit and not (kit / card.PATCH_PATH).exists():
            return kit
        return next_free_kit(output)

    def check_source(self, path):
        try:
            clean = path.strip()
            if not clean:
                return 'empty'
            status = check_source(clean)
            if status == 'ok':
                save_source_path(clean)
                prewarm_resident(clean)
            return status
        except OSError:
            return 'missing'

    def resolve(self, states):
        chosen = selected_presets(gui_states(states))
        if not chosen:
            return dict(ok=True, presets=[], features=[])
        try:
            effective = _gui_patch_presets(chosen)
            return dict(ok=True, presets=effective, features=resolve_presets(effective)[1])
        except ValueError as error:
            return dict(ok=False, error=str(error))

    def next_kit(self, folder):
        return str(next_free_kit(Path(folder).parent))

    def folder_state(self, folder):
        """What a card file built into FOLDER is made for: 'both' (its loader EG), 'none', 'partial'."""
        folder = _output_folder(folder)
        return has_resident(folder) if folder else 'none'

    def list_drives(self):
        return list_drives()

    def inspect_card(self, folder, source='', include_luts=True):
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, status='missing', lut_slots=[])
        expected = None
        clean_src = (source or '').strip()
        if clean_src:
            expected = cached_resident_for(clean_src)
            if expected is None:
                if expected_resident_for is not _REAL_EXPECTED_RESIDENT_FOR:
                    if check_source(clean_src) == 'ok':
                        try:
                            expected = expected_resident_for(clean_src)
                        except (ValueError, OSError):
                            expected = None
                else:
                    prewarm_resident(clean_src)
        return dict(ok=True, **card.inspect_card_loader(Path(folder), expected, include_luts=bool(include_luts)))

    def build(self, mode, source, states, output, overwrite=False, check_loader=False, mods=None):
        """MODE 'loader' writes the loader EG to OUTPUT; 'patch' writes OUTPUT/Z30/WL.PATCH for it
        (and MODS, ids from initial()['mods'], to OUTPUT/Z30/MODS)."""
        output = _output_folder(output)
        if mode not in MODES or not output:
            return dict(ok=False, key='need_folder')
        mods = list(mods or [])
        if mods:
            offered = {m['id'] for m in available_mods(self._base)}
            if any(m not in offered for m in mods):
                return dict(ok=False, key='failed', detail='Unknown mod: ' + ', '.join(m for m in mods if m not in offered))
        if check_source(source) != 'ok':
            return dict(ok=False, key='need_source')
        presets = selected_presets(gui_states(states))
        if not presets and mode == 'patch':
            return dict(ok=False, key='need_preset')
        output = Path(output)
        if not overwrite:
            problem = output_problem(mode, output)
            if problem:
                return dict(ok=False, key=problem[0], detail=problem[1])
        elif mode == 'patch' and has_resident(output) == 'partial':
            return dict(ok=False, key='half_resident', detail='')
        if mode == 'patch' and check_loader and has_resident(output) == 'none':
            try:
                expected = expected_resident_for(source)
                info = card.inspect_card_loader(output, expected)
            except (ValueError, OSError) as error:
                return dict(ok=False, key='failed', detail=str(error))
            if info['status'] == 'mismatch':
                detail = (f"v{info['card_version'] or '?'} ({info['card_resident_id'] or '?'}) "
                          f"!= v{info['expected_version']} ({info['expected_resident_id']})")
                return dict(ok=False, key='loader_mismatch', detail=detail)
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='busy')
        try:
            return dict(ok=True, **run_build(mode, Path(source), presets, output, overwrite=bool(overwrite),
                                             mods=mods))
        except (ValueError, OSError) as error:
            return dict(ok=False, key='failed', detail=str(error))
        finally:
            self._busy.release()

    def inspect_cube(self, path):
        from .host import photo_lut
        path = (path or '').strip()
        if not path:
            return dict(ok=False, error='empty')
        p = Path(path)
        if p.suffix.lower() == '.np3':          # recipes belong to the Cloud Color tab
            return dict(ok=False, key='lut_np3', error='.NP3 recipes are imported as Cloud Color')
        try:
            size, _ = photo_lut.read_cube(path)
        except (OSError, ValueError) as error:
            return dict(ok=False, error=str(error))
        return dict(ok=True, kind='cube', path=str(p), name=p.name, stem=p.stem[:32], size=size)

    def inspect_np3_file(self, path):
        """Validate an .NP3 file and return its UI summary."""
        from .host import np3
        path = (path or '').strip()
        if not path:
            return dict(ok=False, error='empty')
        p = Path(path)
        if not p.is_file():
            return dict(ok=False, error=f'File not found: {p}')
        try:
            info = np3.inspect_np3(p)
        except (OSError, ValueError) as error:
            return dict(ok=False, error=str(error))
        if info['unsupported']:
            return dict(ok=False, key='np3_unsupported', error=info['unsupported'], detail=info['unsupported'])
        return dict(
            ok=True, path=str(p), name=p.name, stem=(info['name'] or p.stem)[:31],
            version=info['version'], base_name=info['base_name'],
            monochrome=info['monochrome'], has_curve=info['has_curve'],
        )

    def inspect_np3_slots(self, folder):
        """Return status of the 16 Z30/NP3 slots inside FOLDER."""
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, np3_slots=[])
        return dict(ok=True, folder=str(Path(folder)), np3_slots=card.inspect_np3_slots(Path(folder)))

    def convert_cloud_np3(self, np3_path, folder, slot, title='', engine='', hald_nef_path='', overwrite=True,
                          nx_dir=''):
        """Convert NP3_PATH (or a built-in recipe, 'builtin:<id>') into <FOLDER>/Z30/NP3/B<slot>.YF4.

        ENGINE, HALD_NEF_PATH and NX_DIR are ignored: older builder pages still pass them."""
        from .host.cloud_np3 import service
        np3_path = (np3_path or '').strip()
        folder = _output_folder(folder)
        if not np3_path:
            return dict(ok=False, key='np3_need_file')
        if not folder:
            return dict(ok=False, key='need_folder')
        try:
            idx = int(slot)
            if not 1 <= idx <= 16:
                raise ValueError(f'Invalid NP3 slot: {slot}')
        except (TypeError, ValueError) as error:
            return dict(ok=False, key='np3_failed', detail=str(error))
        target = Path(folder) / card.NP3_DIR / card.np3_slot_filename(idx)
        if target.exists() and not overwrite:
            return dict(ok=False, key='np3_exists', detail=str(target))
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='busy')
        try:
            resolved_np3 = builtin_np3.resolve(np3_path)
            res = _write_slot_with_preview(
                target,
                lambda tmp: service.convert_np3_to_yf4(resolved_np3, tmp, title=(title or '').strip()),
            )
        except Exception as error:
            return dict(ok=False, key='np3_failed', detail=str(error))
        finally:
            self._busy.release()
        return dict(
            ok=True,
            folder=str(Path(folder)),
            file=str(target),
            rel=(card.NP3_DIR / card.np3_slot_filename(idx)).as_posix(),
            slot=idx,
            title=res['title'],
            bytes=res['bytes'],
            elapsed_s=res['elapsed_s'],
            np3_slots=card.inspect_np3_slots(Path(folder)),
        )

    def delete_cloud_np3_slot(self, folder, slot):
        """Delete the currently displayed file for SLOT under <FOLDER>/Z30/NP3 and refresh. Takes the
        write lock without blocking ('delete_busy' leaves the card alone: a concurrent move's rename
        steps must not interleave with the unlink)."""
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, key='need_folder', np3_slots=[])
        try:
            idx = int(slot)
            if not 1 <= idx <= 16:
                raise ValueError(f'Invalid NP3 slot: {slot}')
        except (TypeError, ValueError) as error:
            return _delete_error(error)
        names = [card.np3_slot_filename(idx)]
        if idx <= 9:
            names += [f'B{idx}.YF4', f'C{idx}.YF4']
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='delete_busy', detail='')
        try:
            _unlink_slot_file(Path(folder) / card.NP3_DIR, names)
        except OSError as error:
            return _delete_error(error)
        finally:
            self._busy.release()
        return dict(ok=True, np3_slots=card.inspect_np3_slots(Path(folder)))

    def delete_lut_slot(self, folder, slot):
        """Delete the currently displayed file for SLOT under <FOLDER>/Z30/LUT and refresh. Takes the
        write lock without blocking ('delete_busy' leaves the card alone: a concurrent move's rename
        steps must not interleave with the unlink)."""
        from .host import photo_lut
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, key='need_folder', lut_slots=[])
        try:
            idx = int(slot)
            if not 1 <= idx <= photo_lut.LUT_SLOTS:
                raise ValueError(f'Invalid LUT slot: {slot}')
        except (TypeError, ValueError) as error:
            return _delete_error(error)
        names = [photo_lut.slot_filename(idx)]
        legacy = photo_lut.legacy_slot_filename(idx)
        if legacy:
            names.append(legacy)
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='delete_busy', detail='')
        try:
            _unlink_slot_file(Path(folder) / card.LUT_DIR, names)
        except OSError as error:
            return _delete_error(error)
        finally:
            self._busy.release()
        return dict(ok=True, lut_slots=card.inspect_lut_slots(Path(folder)))

    def _move_slot(self, folder, src, dst, rel_dir, candidates, slots_key, inspect, count):
        """Move or swap slot SRC's file to DST under <FOLDER>/REL_DIR (card.move_slot_file does the
        renames) and refresh. Validates the folder and the two slot numbers, takes the write lock
        without blocking ('move_busy' leaves the card alone), and maps every failure through
        _move_error; the lock is always released."""
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, key='need_folder', **{slots_key: []})
        try:
            src_i, dst_i = int(src), int(dst)
            if not 1 <= src_i <= count or not 1 <= dst_i <= count or src_i == dst_i:
                raise ValueError(f'Invalid slot move: {src} -> {dst}')
        except (TypeError, ValueError) as error:
            return _move_error(error)
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='move_busy', detail='')
        try:
            swapped = card.move_slot_file(Path(folder) / rel_dir, candidates, src_i, dst_i)
        except (card.MoveStuck, ValueError, OSError) as error:
            return _move_error(error)
        finally:
            self._busy.release()
        return dict(ok=True, swapped=bool(swapped), **{slots_key: inspect(Path(folder))})

    def move_lut_slot(self, folder, src, dst):
        """Move or swap the photo-LUT file of slot SRC with DST under <FOLDER>/Z30/LUT and refresh."""
        from .host import photo_lut
        return self._move_slot(folder, src, dst, card.LUT_DIR, card.lut_candidates, 'lut_slots',
                               card.inspect_lut_slots, photo_lut.LUT_SLOTS)

    def move_cloud_np3_slot(self, folder, src, dst):
        """Move or swap the Cloud Color file of slot SRC with DST under <FOLDER>/Z30/NP3 and refresh."""
        return self._move_slot(folder, src, dst, card.NP3_DIR, card.np3_candidates, 'np3_slots',
                               card.inspect_np3_slots, 16)

    def preview_lut(self, kind, ref):
        """The colours of a LUT for the page's preview: KIND 'builtin' (REF a preset id) or
        'file' (REF a .cube / .NP3 path or 'builtin:<id>' of a built-in recipe). GRID_B64 is SIZE^3 RGB bytes, red fastest."""
        from .host import lut_preview
        ref = (ref or '').strip()
        try:
            if kind == 'builtin':
                size, grid = lut_preview.cube_grid(builtin_luts.read_preset_cube_text(ref))
            elif kind == 'file' and ref:
                size, grid = lut_preview.file_grid(builtin_np3.resolve(ref))
            else:
                raise ValueError(f'Nothing to preview: {kind!r}')
        except (ImportError, ValueError, OSError) as error:
            return dict(ok=False, error=str(error))
        return dict(ok=True, size=size, grid_b64=base64.b64encode(grid).decode('ascii'))

    def convert_lut(self, cube_path, folder, slot, title='', overwrite=True, precise=False):
        """Convert CUBE_PATH into <FOLDER>/Z30/LUT/LUT<slot>.YF4 (the camera's DLTP table). No .NP3: see convert_cloud_np3."""
        from .host import photo_lut
        cube_path = (cube_path or '').strip()
        folder = _output_folder(folder)
        if not cube_path:
            return dict(ok=False, key='lut_need_cube')
        if Path(cube_path).suffix.lower() == '.np3':
            return dict(ok=False, key='lut_np3')
        if not folder:
            return dict(ok=False, key='need_folder')
        try:
            idx = int(slot)
            if not 1 <= idx <= photo_lut.LUT_SLOTS:
                raise ValueError(f'Invalid LUT slot: {slot}')
        except (TypeError, ValueError) as error:
            return dict(ok=False, key='lut_failed', detail=str(error))
        target = Path(folder) / card.LUT_DIR / photo_lut.slot_filename(idx)
        if target.exists() and not overwrite:
            return dict(ok=False, key='lut_exists', detail=str(target))
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='busy')
        try:
            res = _write_slot_with_preview(
                target,
                lambda tmp: photo_lut.build_yf4_file(
                    cube_path, tmp, title=(title or '').strip() or None, precise=precise,
                ),
            )
        except (ImportError, ValueError, OSError) as error:
            return dict(ok=False, key='lut_failed', detail=str(error))
        finally:
            self._busy.release()
        return dict(
            ok=True,
            folder=str(Path(folder)),
            file=str(target),
            rel=(card.LUT_DIR / photo_lut.slot_filename(idx)).as_posix(),
            slot=idx,
            source_size=res['source_size'],
            bytes=res['bytes'],
            isp_only=bool(res.get('isp_only')),
            sha256=res['payload_sha256'],
            is_bw=bool(res['mipu']['flags'] & photo_lut.MIPU_FLAG_BW),
            lut_slots=card.inspect_lut_slots(Path(folder)),
        )

    def convert_builtin_lut(self, preset_id, folder, slot, title='', overwrite=True, precise=False):
        """Convert a bundled LUT preset into <FOLDER>/Z30/LUT/LUT<slot>.YF4 (the camera's DLTP table)."""
        from .host import photo_lut
        folder = _output_folder(folder)
        if not folder:
            return dict(ok=False, key='need_folder')
        try:
            preset = builtin_luts.get_preset(preset_id)
            idx = int(slot)
            if not 1 <= idx <= photo_lut.LUT_SLOTS:
                raise ValueError(f'Invalid LUT slot: {slot}')
        except (TypeError, ValueError) as error:
            return dict(ok=False, key='lut_failed', detail=str(error))
        target = Path(folder) / card.LUT_DIR / photo_lut.slot_filename(idx)
        if target.exists() and not overwrite:
            return dict(ok=False, key='lut_exists', detail=str(target))
        if not self._busy.acquire(blocking=False):
            return dict(ok=False, key='busy')
        try:
            cube_text = builtin_luts.read_preset_cube_text(preset['id'])
            final_title = (title or '').strip() or preset['title']
            res = _write_slot_with_preview(
                target,
                lambda tmp: photo_lut.build_dltp_from_cube_text(
                    cube_text, tmp, title=final_title, source=f'builtin:{preset["id"]}', precise=precise,
                ),
            )
        except (ImportError, ValueError, OSError) as error:
            return dict(ok=False, key='lut_failed', detail=str(error))
        finally:
            self._busy.release()
        return dict(
            ok=True,
            preset_id=preset['id'],
            title=final_title,
            folder=str(Path(folder)),
            file=str(target),
            rel=(card.LUT_DIR / photo_lut.slot_filename(idx)).as_posix(),
            slot=idx,
            source_size=res['source_size'],
            bytes=res['bytes'],
            sha256=res['payload_sha256'],
            is_bw=bool(res['mipu']['flags'] & photo_lut.MIPU_FLAG_BW),
            lut_slots=card.inspect_lut_slots(Path(folder)),
        )

    def example_sound(self, slot):
        """Return one of the four synthesized example shutter WAVs as base64."""
        try:
            idx = int(slot)
            wav = sound_wav.example_wav(idx)
        except (TypeError, ValueError) as error:
            return dict(ok=False, key='sound_failed', detail=str(error))
        return dict(ok=True, name=f'example-{idx}.wav', data_b64=base64.b64encode(wav).decode('ascii'))

    def save_sound(self, folder, slot, pcm_b64, overwrite=False):
        """Encode and save 8 kHz mono 16-bit PCM bytes to the chosen camera WAV slot."""
        folder = _output_folder(folder)
        if not folder:
            return dict(ok=False, key='need_folder')
        try:
            pcm = base64.b64decode(pcm_b64 or '', validate=True)
            wav = sound_wav.encode_canonical_wav(pcm)
            written = sound_wav.save_canonical_wav(Path(folder), str(slot), wav, overwrite=bool(overwrite))
        except FileExistsError:
            target = sound_wav.slot_path(Path(folder), str(slot))
            return dict(ok=False, key='sound_exists', detail=str(target))
        except (binascii.Error, ValueError, OSError) as error:
            return dict(ok=False, key='sound_failed', detail=str(error))
        samples = len(pcm) // sound_wav.SAMPLE_WIDTH
        return dict(
            ok=True,
            folder=str(Path(folder)),
            file=str(written),
            rel=sound_wav.SOUND_SLOTS[str(slot)].as_posix(),
            bytes=len(wav),
            samples=samples,
            duration_ms=round(samples * 1000 / sound_wav.SAMPLE_RATE),
        )

    def inspect_sound_slots(self, folder):
        """Return existence and duration of the supported shutter-sound slots inside FOLDER."""
        folder = _output_folder(folder)
        if not folder or not Path(folder).is_dir():
            return dict(ok=False, sound_slots=[])
        slots = []
        for slot in sound_wav.SOUND_SLOTS:
            try:
                _, duration_ms = sound_wav.read_slot(folder, slot)
            except FileNotFoundError:
                slots.append(dict(slot=slot, exists=False))
                continue
            except (OSError, ValueError):
                # Deliberate guess, not a fact: an unreadable file is most likely still
                # there (permissions, odd directory, over-limit...), so report it as
                # present without a duration rather than pretend the slot is empty.
                slots.append(dict(slot=slot, exists=True))
                continue
            entry = dict(slot=slot, exists=True)
            if duration_ms is not None:
                entry['duration_ms'] = duration_ms
            slots.append(entry)
        return dict(ok=True, folder=str(Path(folder)), sound_slots=slots)

    def read_sound(self, folder, slot):
        """Return a stored shutter sound as base64 for previewing it as it is on the card."""
        folder = _output_folder(folder)
        if not folder:
            return dict(ok=False, key='need_folder')
        try:
            wav, duration_ms = sound_wav.read_slot(Path(folder), str(slot))
        except FileNotFoundError:
            return dict(ok=False, key='sound_missing')
        except (OSError, ValueError) as error:
            return dict(ok=False, key='sound_failed', detail=str(error))
        return dict(
            ok=True,
            folder=str(Path(folder)),
            rel=sound_wav.SOUND_SLOTS[str(slot)].as_posix(),
            duration_ms=duration_ms,
            data_b64=base64.b64encode(wav).decode('ascii'),
        )

def selftest(source, folder):
    """Maintainer check of a packaged program, no window: loader EG then a full card
    file for it, then a full card file in a folder without a loader EG, which must
    be the same bytes (the loader EG rebuilt in memory is the one written)."""
    import json
    folder = Path(folder)
    try:
        from .host import photo_lut
        grid = photo_lut.resample_to_65_u16(2, [(0.0, 0.0, 0.0)] * 8)
        if grid.shape != (65, 65, 65, 3):
            raise ValueError(f'Unexpected LUT grid shape: {grid.shape}')
        result = [run_build(mode, Path(source), ['full'], folder) for mode in MODES]
        result.append(run_build('patch', Path(source), ['full'], folder / 'patch-only'))
        if Path(result[1]['patch']).read_bytes() != Path(result[2]['patch']).read_bytes():
            raise ValueError('The card file built without a loader folder differs')
    except Exception as error:  # noqa: BLE001 - reported to the file, the exe has no console
        import traceback
        result = {'error': repr(error), 'traceback': traceback.format_exc().splitlines()[-40:]}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'selftest.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0 if isinstance(result, list) else 1


def current_app_version():
    if getattr(sys, 'frozen', False):
        return card.packaged_version() or 'app'
    return card.source_version() or 'dev'


def main(argv=None):
    """The builder window (wl_builder); kept so older launchers keep working."""
    from wl_builder.app import main as window_main
    return window_main(argv)
