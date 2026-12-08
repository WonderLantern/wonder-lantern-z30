"""Local firmware build GUI (pywebview page in gui_page.html); never connects to a camera
or writes an SD card."""
import base64
import binascii
import hashlib
import locale
import os
import re
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from importlib.resources import files
from pathlib import Path

from . import card, sound_wav
from .build import FULL_FEATURES, PRESETS, resolve_presets
from .cli import PRESET_LABELS
from .container import CONTAINER_SHA256, CONTAINER_SIZE
from .host import builtin_luts

SOURCE_NAME = 'Z_30_0120.bin'
KIT_STEM = 'card'
MODES = ('loader', 'patch')
PAGE = 'gui_page.html'
GITHUB_REPO = 'WonderLantern/wonder-lantern-z30'
GITHUB_API_LATEST = f'https://api.github.com/repos/{GITHUB_REPO}/releases/latest'
GITHUB_RELEASE_URL = f'https://github.com/{GITHUB_REPO}/releases/latest'
CN_MIRRORS = (
    dict(id='ghfast', name='ghfast.top (大陆镜像)', prefix='https://ghfast.top/'),
    dict(id='ghproxy', name='gh-proxy.com (大陆镜像)', prefix='https://gh-proxy.com/'),
    dict(id='direct', name='GitHub 直连', prefix=''),
)
# Selectable next to full instead of being implied by it.
OPT_IN_PRESETS = tuple(name for name in PRESETS if name != 'full' and name not in FULL_FEATURES)

PRESET_LABELS_EN = {
    'full': 'All twenty-three features, including aspect profiles, photo zebra (+ Fn key toggle), i-menu page 2, photo LUT, the film-style date stamp, film grain, the portrait layout, the NEF compression menu, gyro e-VR, 3D tracking, the AF frame colours, Enhanced AF-C, the focus limit, the Type A level, the ISO double press for Auto ISO and the focal length',
    'liveview-dual': 'Histogram and level together on a new full-info DISP page',
    'shutter-sound': 'Custom electronic shutter sound',
    'm900': '900-second exposure in M mode',
    'mtp-fast': 'Faster MTP property list queries',
    'video-rot': 'Automatic video orientation, locked when recording starts',
    'bitrate-slowmo-uncap': 'In-camera bitrate profiles; longer slow-motion recording',
    'aspect-profiles': 'Custom photo aspect ratios with a translucent mask, keeps stock grid',
    'photo-zebra': 'Zebra pattern in photo live view, with its own switch and a Highlight display entry in custom setting f2 (Fn1 / Fn2) to toggle it directly',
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
    'photo-lut': 'Direct-capture 64 MiB pre-expanded 3D LUT (.YF4, ported from Z6-Testflight) applied before JPEG encoding with MIPU live-view preview, 16 card slots (Z30/LUT/LUT01..16.YF4, custom names, Fn+dial switch); included in full',
    'imenu-page2': 'A second page of 12 cells for the photo i menu (24 in all); up on the top row or down on the bottom row flips the page, in the i menu and in custom setting f1, saved in Z30/WL.CFG; without the card the i menu is stock; included in full',
    'nef-menu': 'Experimental: choose NEF compression (lossless/compressed/uncompressed) in the extension menu, saved to WL-NEF.CFG; included in full, all three choices confirmed on the camera',
    'date-stamp': 'Film-style date stamp on JPEGs, five formats, four colors and an optional glow, turned for portrait, off by default; included in full',
    'gyro-evr': 'Gyro e-VR & Gyroflow data: in-body gyro stabilization in movie mode (yaw/pitch/roll, cooperates with lens VR) plus an independent Gyroflow metadata track switch (200 Hz gyro/accel/focal/exposure appended after recording, off by default); Extensions menu Standard/Enhanced/Native crop/OFF + Gyroflow data; included in full',
    '3d-tracking': '3D tracking: tracking started with OK or a half-press hands over to a detected person or animal (the fine subject box) as touch tracking does, also during a half-press; photo shooting menu Disable/Enable, OFF by default; included in full',
    'af-tracker': 'AF-C tracking: in photo auto-area AF-C a half-press locks the region the camera first focused on in the live-view image and moves the focus point and green zones with it; scenes it cannot track are left to stock AF; when it is lost the camera picks again and the old region is followed again when it comes back; menu OFF / ON (zone group always 3x3, ON by default); included in full',
    'af-priority': 'Experimental: continuous-AF tasks CONTAF / AF_AREA from priority 24 / 18 to 15 (above the subject detection workers, below the live-view pipeline) so the AF-C cycle waits less; flashed EG only, not in full',
    'focus-lock': 'Focus limit and distance scale: turning the focus ring shows an EXPEED 7-style distance scale with x.x m on the photo live view; the Focus limit menu sets the current distance as this lens\'s near / far limit and AF stays inside; kept per lens (serial number) in WL-FOCUS.CFG; lenses that report no distance (third-party) are not supported; included in full',
    'level-type-a': 'Type A virtual horizon: Focus & display -> Level type -> Type A replaces the stock level of the photo LCD live view with the EXPEED 7 (Z8) style (a roll line across the screen, moving pitch marks, green when level); Stock by default; needs focus-lock; not in card builds; included in full',
    'iso-double-click': 'Double press of the ISO button on the shooting screen toggles Auto ISO: ISO sensitivity auto control in photo mode, auto ISO in M in movie mode; holding ISO and turning a dial works as before; Photo -> ISO x2: Auto Enable / Disable (Enable by default); not in card builds; included in full',
    'af-frame-colour': 'AF frame colours in the style of Nikon EXPEED 7 cameras (Z9, Z8, Z6III and others): the tracking and person / animal boxes are white, green when a half-press focuses and red when it does not, in AF-S and AF-C alike; the movie-mode person / animal box is white; plain auto-area AF-C frames turn green in focus; other frames unchanged; photo shooting menu Enable / Disable (Enable by default); included in full',
}

# Short titles for the feature cards; PRESET_LABELS / PRESET_LABELS_EN hold the details.
PRESET_TITLES = {
    'zh': {
        'full': '全部功能', 'liveview-dual': '直方图＋水平仪同屏', 'shutter-sound': '自定义快门声音',
        'm900': 'M 档 900 秒曝光', 'mtp-fast': 'MTP 加速', 'video-rot': '视频自动方向',
        'bitrate-slowmo-uncap': '高码率与慢动作扩展', 'aspect-profiles': '多画幅与遮幅',
        'photo-zebra': '照片斑马纹', 'wifi-5ghz': 'Wi-Fi 5 GHz', 'date-stamp': '日期水印',
        'portrait-ui': '竖拍显示', 'gyro-evr': '陀螺仪电子防抖', '3d-tracking': '3D 跟踪',
        'af-frame-colour': '对焦框颜色', 'af-tracker': 'AF-C 跟踪', 'focus-lock': '对焦范围锁', 'level-type-a': 'Type A 水平仪', 'iso-double-click': '双击 ISO 自动 ISO', 'af-priority': 'AF 优先级（实验）', 'focal-length': '焦距显示', 'nef-menu': 'NEF 压缩菜单',
        'nef-uncompressed': 'NEF 固定未压缩', 'nef-compressed': 'NEF 固定压缩',
        'battery-percent': '电量百分比', 'net-priority': '网络优先级', 'film-grain': '胶片颗粒', 'soft-focus': '柔焦', 'skin-soften': '美颜磨皮', 'photo-lut': '照片 LUT', 'imenu-page2': 'i 菜单第 2 页',
    },
    'en': {
        'full': 'Everything', 'liveview-dual': 'Histogram + level', 'shutter-sound': 'Custom shutter sound',
        'm900': '900 s in M mode', 'mtp-fast': 'Faster MTP', 'video-rot': 'Video orientation',
        'bitrate-slowmo-uncap': 'Bitrate & slow motion', 'aspect-profiles': 'Aspect profiles',
        'photo-zebra': 'Photo zebra', 'wifi-5ghz': 'Wi-Fi 5 GHz', 'date-stamp': 'Date stamp',
        'portrait-ui': 'Portrait layout', 'gyro-evr': 'Gyro e-VR', '3d-tracking': '3D tracking',
        'af-frame-colour': 'AF frame colours', 'af-tracker': 'Enhanced AF-C', 'focus-lock': 'Focus limit', 'level-type-a': 'Type A level', 'iso-double-click': 'ISO double press', 'af-priority': 'AF priority (experimental)', 'focal-length': 'Focal length', 'nef-menu': 'NEF compression menu',
        'nef-uncompressed': 'NEF fixed uncompressed', 'nef-compressed': 'NEF fixed compressed',
        'battery-percent': 'Battery percent', 'net-priority': 'Network priority', 'film-grain': 'Film grain', 'soft-focus': 'Soft focus', 'skin-soften': 'Skin softening', 'photo-lut': 'Photo LUT', 'imenu-page2': 'i menu page 2',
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


def parse_semver(tag):
    """Parse 'v1.2.3' or '1.2.3' -> (1, 2, 3), or None for non-semver git commit tags."""
    m = re.match(r'^v?(\d+)\.(\d+)(?:\.(\d+))?', (tag or '').strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def is_newer_version(current, latest):
    """True when LATEST release tag is strictly newer than CURRENT."""
    lat = parse_semver(latest)
    if lat is None:
        return False
    cur = parse_semver(current)
    if cur is None:
        # Dev/commit build: only notify if latest is a valid release tag and differs
        return bool(latest and latest.strip() != (current or '').strip())
    return lat > cur


def current_app_version():
    if getattr(sys, 'frozen', False):
        return card.packaged_version() or 'app'
    return card.source_version() or 'dev'


def mirror_url(url, mirror_id='ghfast'):
    """Wrap a GitHub URL with the selected China Mainland mirror prefix."""
    if not url:
        return ''
    prefix = next((m['prefix'] for m in CN_MIRRORS if m['id'] == mirror_id), '')
    return f'{prefix}{url}' if prefix and url.startswith('https://') else url


def _platform_asset_token():
    if sys.platform == 'win32':
        return 'windows'
    if sys.platform == 'darwin':
        return 'macos'
    return 'linux'


def fetch_latest_release(mirror_id='ghfast', timeout=5):
    """Query GitHub latest release JSON, falling back through China Mainland mirrors."""
    import json
    urls = []
    pref = next((m['prefix'] for m in CN_MIRRORS if m['id'] == mirror_id), '')
    if pref:
        urls.append((mirror_id, f'{pref}{GITHUB_API_LATEST}'))
    for m in CN_MIRRORS:
        if m['id'] != mirror_id:
            u = f"{m['prefix']}{GITHUB_API_LATEST}" if m['prefix'] else GITHUB_API_LATEST
            urls.append((m['id'], u))
    last_err = None
    headers = {'User-Agent': 'WonderLanternZ30-GUI', 'Accept': 'application/vnd.github+json'}
    for mid, url in urls:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode('utf-8'))
            if isinstance(data, dict) and data.get('tag_name'):
                return data, mid
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as err:
            last_err = err
    raise OSError(str(last_err or 'Unable to reach GitHub releases'))


def check_github_update(mirror_id=None, timeout=5):
    """Check GitHub Releases for a newer version and build direct + China mirror download URLs."""
    saved = _read_user_config()
    chosen_mirror = mirror_id or saved.get('mirror') or ('ghfast' if ui_language() == 'zh' else 'direct')
    if chosen_mirror not in {m['id'] for m in CN_MIRRORS}:
        chosen_mirror = 'ghfast'
    cur = current_app_version()
    data, used_mirror = fetch_latest_release(chosen_mirror, timeout=timeout)
    tag = (data.get('tag_name') or '').strip()
    html_url = data.get('html_url') or GITHUB_RELEASE_URL
    token = _platform_asset_token()
    assets = data.get('assets') or []
    asset = next((a for a in assets if token in (a.get('name') or '').lower()), None)
    dl_url = (asset or {}).get('browser_download_url') or html_url
    asset_name = (asset or {}).get('name') or ''
    notes = (data.get('body') or '').strip()
    if len(notes) > 400:
        notes = notes[:397] + '...'
    cn_mirror_id = chosen_mirror if chosen_mirror != 'direct' else 'ghfast'
    return dict(
        ok=True,
        has_update=is_newer_version(cur, tag),
        current_version=cur,
        latest_version=tag,
        release_name=(data.get('name') or tag).strip(),
        published_at=(data.get('published_at') or '')[:10],
        notes=notes,
        html_url=html_url,
        download_url=dl_url,
        mirror_download_url=mirror_url(dl_url, cn_mirror_id),
        asset_name=asset_name,
        mirror=chosen_mirror,
        mirror_used=used_mirror,
        mirrors=list(CN_MIRRORS),
    )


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


def _drive_flags(p):
    has_dcim = (p / 'DCIM').is_dir()
    has_z30 = (p / 'Z30').is_dir()
    has_loader_info = (
        (p / card.LOG_PATH).is_file()
        or (p / card.LOADER_INFO_PATH).is_file()
        or (p / card.REPORT_NAME).is_file()
    )
    has_patch = (p / card.PATCH_PATH).is_file()
    return dict(has_dcim=has_dcim, has_z30=has_z30,
                has_loader_info=has_loader_info, has_patch=has_patch)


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
            label = ''
            if k32.GetVolumeInformationW(root_str, vol, len(vol), None, None, None, None, 0):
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
                if not p.is_dir() or p.is_symlink():
                    continue
                try:
                    flags = _drive_flags(p)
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
                if not p.is_dir() or str(p) in seen:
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


def available_mods(base):
    """Mods the page offers (Phase 5): prebuilt BASE/mods/*.PAT (no toolchain needed) and,
    where arm-none-eabi-gcc is installed, this repository's mods/ catalog. Empty: no picker."""
    from . import mod_set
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


def run_build(mode, source, presets, output, overwrite=False, mods=()):
    """Build and describe the result for the page; raises ValueError/OSError on failure."""
    # GUI kits always put the extension menu in the eighth menu tab (with its status page).
    kwargs = dict(patch_only=mode == 'patch', loader_only=mode == 'loader',
                  menu_tab=True, rebuild_resident=mode == 'patch')
    if overwrite:
        kwargs['overwrite'] = True
    if mods and mode != 'loader':
        kwargs['mods'] = list(mods)
    kit = card.write_kit(source, presets, output, **kwargs)
    return dict(kind=mode, folder=str(output), files=[str(p) for p in kit['written']],
                resident_from=kit['resident_from'],
                sha256=kit['resident_sha256'], resident_id=f'{kit["resident"].identity:#010x}',
                patch=str(output / card.PATCH_PATH), patch_bytes=kit['patch_bytes'],
                mods=[m['file'] for m in kit.get('mods', [])], restore=kit.get('restore', []))


class Api:
    """Methods the page calls through window.pywebview.api; each runs on its own thread."""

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
                     'lut': str(self._base / 'output' / 'lut')},
            drives=list_drives(),
            builtin_luts=builtin_luts.list_presets(),
            version=current_app_version(),
            mirrors=list(CN_MIRRORS),
            mods=available_mods(self._base),
            mirror=_read_user_config().get('mirror') or ('ghfast' if ui_language() == 'zh' else 'direct'))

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
            return dict(ok=True, presets=chosen, features=resolve_presets(chosen)[1])
        except ValueError as error:
            return dict(ok=False, error=str(error))

    def choose_source(self):
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=str(self._base),
                                                file_types=('Firmware (*.bin;*.BIN)', 'All files (*.*)'))
        return picked[0] if picked else None

    def choose_folder(self, current):
        import webview
        current = Path(current) if current else self._base / 'output'
        start = current if current.is_dir() else current.parent
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER,
                                                directory=str(start if start.is_dir() else self._base))
        return picked[0] if picked else None

    def next_kit(self, folder):
        return str(next_free_kit(Path(folder).parent))

    def folder_state(self, folder):
        """What a card file built into FOLDER is made for: 'both' (its loader EG), 'none', 'partial'."""
        return has_resident(folder.strip()) if folder.strip() else 'none'

    def list_drives(self):
        return list_drives()

    def inspect_card(self, folder, source='', include_luts=True):
        folder = (folder or '').strip()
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
        if mode not in MODES or not output.strip():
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
        output = Path(output.strip())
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

    def choose_cube(self):
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=str(self._base),
                                                 file_types=('3D LUT (*.cube;*.CUBE)', 'All files (*.*)'))
        return picked[0] if picked else None

    def inspect_cube(self, path):
        from .host import photo_lut
        path = (path or '').strip()
        if not path:
            return dict(ok=False, error='empty')
        try:
            size, _ = photo_lut.read_cube(path)
        except (OSError, ValueError) as error:
            return dict(ok=False, error=str(error))
        p = Path(path)
        return dict(ok=True, path=str(p), name=p.name, stem=p.stem[:32], size=size)

    def convert_lut(self, cube_path, folder, slot, title='', overwrite=True):
        """Convert CUBE_PATH (.cube) into <FOLDER>/Z30/LUT/LUT<slot>.YF4."""
        from .host import photo_lut
        cube_path = (cube_path or '').strip()
        folder = (folder or '').strip()
        if not cube_path:
            return dict(ok=False, key='lut_need_cube')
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
            res = photo_lut.build_yf4_file(cube_path, target, title=(title or '').strip() or None)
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
            sha256=res['payload_sha256'],
            is_bw=bool(res['mipu']['flags'] & photo_lut.MIPU_FLAG_BW),
            lut_slots=card.inspect_lut_slots(Path(folder)),
        )

    def convert_builtin_lut(self, preset_id, folder, slot, title='', overwrite=True):
        """Convert a bundled LUT preset into <FOLDER>/Z30/LUT/LUT<slot>.YF4."""
        from .host import photo_lut
        folder = (folder or '').strip()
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
            res = photo_lut.build_yf4_from_cube_text(
                cube_text, target, title=final_title, source=f'builtin:{preset["id"]}',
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
        folder = (folder or '').strip()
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

    def open_folder(self, folder):
        if sys.platform == 'win32':
            os.startfile(folder)
        else:
            subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', folder], check=False)

    def check_update(self, mirror=None):
        if mirror:
            _update_user_config(mirror=mirror)
        try:
            return check_github_update(mirror_id=mirror)
        except OSError as error:
            return dict(ok=False, current_version=current_app_version(), error=str(error))

    def set_mirror(self, mirror):
        if mirror in {m['id'] for m in CN_MIRRORS}:
            _update_user_config(mirror=mirror)
            return dict(ok=True, mirror=mirror)
        return dict(ok=False, mirror=mirror)

    def open_url(self, url):
        url = (url or '').strip()
        if url.startswith(('https://', 'http://')):
            webbrowser.open(url)
            return True
        return False


def _unblock_windows_dlls(base=None):
    """Remove Windows Mark of the Web (Zone.Identifier) from bundled DLLs.

    Extracting a downloaded zip with Windows Explorer attaches a Zone.Identifier
    alternate data stream to every file. .NET Framework (used by pythonnet for
    pywebview's WinForms/WebView2 host) refuses to load managed assemblies with
    that tag, failing with 'Failed to resolve Python.Runtime.Loader.Initialize'.
    """
    if sys.platform != 'win32':
        return
    if base is None:
        if not getattr(sys, 'frozen', False):
            return
        base = getattr(sys, '_MEIPASS', None)
    if not base:
        return
    for dll in Path(base).rglob('*.dll'):
        try:
            os.unlink(f'{dll}:Zone.Identifier')
        except OSError:
            pass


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
        result = {'error': repr(error)}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'selftest.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    return 0 if isinstance(result, list) else 1


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) == 3 and argv[0] == '--selftest':
        return selftest(argv[1], argv[2])
    _unblock_windows_dlls()
    import webview
    api = Api()
    page = files('z30_extensions').joinpath(PAGE).read_text(encoding='utf-8')
    title = 'Z30 固件构建' if ui_language() == 'zh' else 'Z30 Firmware Builder'
    api._window = webview.create_window(title, html=page, js_api=api,
                                       width=1080, height=820, min_size=(860, 640))
    # The packaged Linux program carries Qt WebEngine (PySide6) and no GTK bindings.
    frozen_linux = getattr(sys, 'frozen', False) and sys.platform.startswith('linux')
    webview.start(gui='qt' if frozen_linux else None)
    return 0
