# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The builder window (pywebview page in page.html).

Never connects to a camera; writes only the folder or SD card the user picks.
Builds run in a worker process on the version of the firmware code chosen on
the page (normally the newest release tag, downloaded from GitHub or a China
Mainland mirror); see repo.py and worker.py."""
import base64
import json
import locale
import os
import platform
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from importlib.resources import files
from pathlib import Path

from . import PROTOCOL, macos, repo

PAGE = 'page.html'
SAMPLES_FILE = 'manifest.json'    # samples/manifest.json lists samples/NAME.jpg in display order (first = the default preview photo); credits in THIRD_PARTY_NOTICES.md
SOURCE_NAME = 'Z_30_0120.bin'
BUILDER_VERSION_FILE = 'builder_version.txt'    # the builder's own version (wl_builder.VERSION, builder-vX.Y.Z)
CODE_VERSION_FILE = 'code_version.txt'          # the firmware code bundled with it (vX.Y.Z or a commit)
WORKER_FLAG = '--wl-worker'
WORKER_START_TIMEOUT = 120
FAT_FILESYSTEMS = frozenset({'FAT', 'FAT12', 'FAT16', 'FAT32', 'VFAT', 'MSDOS'})
SYSTEM_CA_BUNDLE = '/etc/ssl/cert.pem'   # the system trust store on macOS


def sample_ids():
    """The ids of the bundled preview photos in display order (samples/manifest.json; the first one is the default)."""
    try:
        entries = json.loads(files('wl_builder').joinpath('samples', SAMPLES_FILE).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [e['id'] for e in entries if isinstance(e, dict) and isinstance(e.get('id'), str)]


# ---------------------------------------------------------------- settings

def settings_file():
    return repo.user_data_dir() / 'settings.json'


def read_settings():
    try:
        data = json.loads(settings_file().read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_settings(**updates):
    path = settings_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = read_settings()
        data.update(updates)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    except OSError:
        pass


def _stamp(name):
    try:
        return files('wl_builder').joinpath(name).read_text(encoding='utf-8').strip()
    except OSError:
        return ''


def builder_version():
    """The builder program's own version (X.Y.Z, released as builder-vX.Y.Z); 'dev' from source."""
    return _stamp(BUILDER_VERSION_FILE) or 'dev'


def bundled_code_version():
    """Version of the z30_extensions packed into this program ('' from source).

    It is unrelated to builder_version(): one builder builds every firmware release."""
    return _stamp(CODE_VERSION_FILE)


def frozen():
    return bool(getattr(sys, 'frozen', False))


def _system_language():
    if sys.platform == 'win32':
        import ctypes
        return 'zh' if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x04 else 'en'
    if sys.platform == 'darwin':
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


def _writable(folder):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / '.write-test'
        probe.write_bytes(b'')
        probe.unlink()
        return True
    except OSError:
        return False


def app_folder():
    """Where the stock firmware is looked for and output/ is written (as z30_extensions.gui.app_folder)."""
    if not frozen():
        return Path.cwd()
    folder = Path(sys.executable).resolve().parent
    if sys.platform == 'darwin':
        bundle = next((p for p in folder.parents if p.suffix == '.app'), None)
        if bundle:
            folder = bundle.parent
    if _writable(folder / 'output'):
        return folder
    # The worker process starts with this folder as its working directory, so it has to exist.
    fallback = Path.home() / 'WonderLanternZ30'
    try:
        fallback.mkdir(parents=True, exist_ok=True)
    except OSError:
        return Path.home()
    return fallback


def bundled_src():
    """src/ of the z30_extensions this program carries: '' (frozen, in the program) or the checkout's src/."""
    return '' if frozen() else str(Path(__file__).resolve().parents[1])


# ---------------------------------------------------------------- worker client

def worker_command():
    if frozen():
        return [sys.executable, WORKER_FLAG]
    return [sys.executable, str(Path(__file__).with_name('worker.py'))]


class WorkerError(RuntimeError):
    pass


def _worker_log():
    """Workers overlap during version changes. Give each its own optional diagnostic file."""
    try:
        return tempfile.NamedTemporaryFile(prefix='wl-worker-', suffix='.log', delete=False)
    except OSError:
        return None


class Worker:
    """One worker process running one version's z30_extensions."""

    def __init__(self, src, version, cwd):
        from multiprocessing.connection import Listener
        key = os.urandom(16)
        self._listener = Listener(('127.0.0.1', 0), authkey=key)
        host, port = self._listener.address
        env = dict(os.environ, WL_WORKER_SRC=str(src or ''), WL_WORKER_VERSION=version or '',
                   WL_WORKER_ADDR=f'{host}:{port}', WL_WORKER_KEY=key.hex())
        env.pop('PYTHONPATH', None)
        self._log = _worker_log()
        env['WL_WORKER_LOG'] = self._log.name if self._log else os.devnull
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
        self._proc = None
        self._conn = None
        self._send_lock = threading.Lock()
        self._pending = {}
        self._next = 1
        self._closed = False
        try:
            self._proc = subprocess.Popen(worker_command(), env=env, cwd=str(cwd), stdin=subprocess.DEVNULL,
                                          stdout=self._log or subprocess.DEVNULL, stderr=subprocess.STDOUT,
                                          creationflags=flags)
            self.info = self._connect()
            threading.Thread(target=self._reader, daemon=True).start()
        except BaseException:
            self.close()
            raise

    def _log_tail(self):
        if not self._log:
            return ''
        try:
            return Path(self._log.name).read_text(encoding='utf-8', errors='replace').strip().splitlines()[-1][:300]
        except (OSError, IndexError):
            return ''

    def _connect(self):
        box = {}

        def accept():
            try:
                box['conn'] = self._listener.accept()
            except Exception as error:  # noqa: BLE001
                box['error'] = error

        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        deadline = time.monotonic() + WORKER_START_TIMEOUT
        while thread.is_alive() and time.monotonic() < deadline:
            thread.join(0.2)
            if self._proc.poll() is not None and thread.is_alive():
                break
        if 'conn' not in box:
            raise WorkerError(self._log_tail() or 'The build process did not start')
        self._conn = box['conn']
        first = self._conn.recv()
        if not first.get('ok'):
            raise WorkerError(first.get('error') or 'The build process failed to start')
        return first['result']

    def _reader(self):
        while True:
            try:
                msg = self._conn.recv()
            except (EOFError, OSError):
                break
            slot = self._pending.pop(msg.get('id'), None)
            if slot:
                slot['msg'] = msg
                slot['event'].set()
        self._closed = True
        for slot in list(self._pending.values()):
            slot['msg'] = dict(ok=False, error=self._log_tail() or 'The build process stopped')
            slot['event'].set()
        self._pending.clear()

    def alive(self):
        return not self._closed and self._proc.poll() is None

    def call(self, method, args=(), timeout=None):
        if not self.alive():
            raise WorkerError('The build process stopped')
        slot = dict(event=threading.Event(), msg=None)
        with self._send_lock:
            rid = self._next
            self._next += 1
            self._pending[rid] = slot
            self._conn.send(dict(id=rid, method=method, args=list(args)))
        if not slot['event'].wait(timeout):
            self._pending.pop(rid, None)
            raise WorkerError(f'{method} timed out')
        msg = slot['msg']
        if not msg.get('ok'):
            raise WorkerError(msg.get('error') or 'failed')
        return msg['result']

    def close(self):
        self._closed = True
        try:
            if self._conn:
                with self._send_lock:
                    self._conn.send(dict(method='__exit__'))
        except (OSError, ValueError):
            pass
        if self._proc is not None:
            try:
                self._proc.wait(3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
        for item in (self._conn, self._listener, self._log):
            try:
                if item:
                    item.close()
            except OSError:
                pass
        if self._log:
            try:
                Path(self._log.name).unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------- FAT32 helper (also covers older workers)

def _volume_filesystem(path):
    """Normalized uppercase filesystem name for PATH (e.g. 'FAT32', 'EXFAT', 'NTFS'), or ''."""
    try:
        target = Path(path).resolve()
        while not target.exists() and target != target.parent:
            target = target.parent
    except OSError:
        return ''
    if sys.platform == 'win32':
        import ctypes
        k32 = ctypes.windll.kernel32
        root_buf = ctypes.create_unicode_buffer(261)
        root = root_buf.value if k32.GetVolumePathNameW(str(target), root_buf, len(root_buf)) else target.anchor
        if not root:
            return ''
        fs_buf = ctypes.create_unicode_buffer(64)
        if k32.GetVolumeInformationW(root, None, 0, None, None, None, fs_buf, len(fs_buf)):
            return fs_buf.value.strip().upper()
        return ''
    if sys.platform == 'darwin':
        try:
            out = subprocess.run(['/sbin/mount'], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return ''
        target_str = str(target)
        best_len, best_fs = -1, ''
        for line in out.splitlines():
            if ' on ' not in line or ' (' not in line:
                continue
            rest = line.split(' on ', 1)[1]
            mp, _, tail = rest.rpartition(' (')
            fstype = tail.split(',', 1)[0].rstrip(')').strip().upper()
            if (target_str == mp or target_str.startswith(mp.rstrip('/') + '/')) and len(mp) > best_len:
                best_len, best_fs = len(mp), fstype
        return best_fs
    try:
        mounts = Path('/proc/mounts').read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    target_str = str(target)
    best_len, best_fs = -1, ''
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mp = parts[1].replace('\\040', ' ')
        fstype = parts[2].strip().upper()
        if (target_str == mp or target_str.startswith(mp.rstrip('/') + '/')) and len(mp) > best_len:
            best_len, best_fs = len(mp), fstype
    return best_fs


def _sync_fat32_pat(folder, result):
    """Ensure Z30/WL.PAT is written/updated on FAT32 volumes (or if it already exists),
    even when the build ran in an older downloaded z30_extensions worker (issue #78)."""
    if not folder:
        return result
    root = Path(folder)
    patch_file = root / 'Z30' / 'WL.PATCH'
    pat_file = root / 'Z30' / 'WL.PAT'
    if not patch_file.is_file():
        return result
    fs = _volume_filesystem(root)
    need_pat = (fs in FAT_FILESYSTEMS) or pat_file.is_file()
    if not need_pat:
        return result
    try:
        data = patch_file.read_bytes()
        if not pat_file.is_file() or pat_file.stat().st_size != len(data) or pat_file.read_bytes() != data:
            pat_file.write_bytes(data)
    except OSError:
        return result
    files_list = list(result.get('files') or [])
    pat_str = str(pat_file)
    if pat_str not in files_list:
        files_list.append(pat_str)
    result['files'] = files_list
    result['pat'] = pat_str
    result['fat32_compat'] = True
    if fs and not result.get('filesystem'):
        result['filesystem'] = fs
    return result


# ---------------------------------------------------------------- builder self-update

def _platform_token():
    return 'windows' if sys.platform == 'win32' else 'macos' if sys.platform == 'darwin' else 'linux'


def _platform_asset_name():
    tok = _platform_token()
    arch = {'amd64': 'x64', 'x86_64': 'x64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(
        platform.machine().lower(), 'x64')
    if tok == 'windows':
        return f'WonderLanternZ30-windows-{arch}.zip'
    if tok == 'macos':
        return f'WonderLanternZ30-macos-{arch}.zip'
    return f'WonderLanternZ30-linux-{arch}.tar.gz'


def _builder_update_result(tag, url, current, mirrors, used):
    latest, mine = repo.builder_key(tag), repo.builder_key(current)
    if not latest or current == 'dev':
        newer = False                       # no builder release yet, or running from source
    elif mine is None:
        newer = True                        # a local build (X.Y.Z+commit): any release is worth a look
    else:
        newer = mine < latest
    prefix = next((p for m, p in mirrors if m == used), '')
    if not prefix:
        prefix = next((p for _, p in mirrors if p), '')
    return dict(ok=True, latest=tag, current=current, newer=newer, url=url,
                mirror_url=(prefix + url) if prefix and url.startswith('https://github.com/') else url)


def check_builder_update(mirrors, current):
    """Whether a newer builder has been released.

    Only published GitHub Releases of the builder (builder-vX.Y.Z) count: firmware releases
    (vX.Y.Z) and bare tags never ask for a new builder. A firmware version that needs a newer
    builder says so itself (z30_extensions.gui.MIN_BUILDER > PROTOCOL: 'need_new_builder')."""
    tag, used = repo.latest_builder_release(mirrors)
    if not tag:
        return dict(ok=True, latest='', current=current, newer=False, url='', mirror_url='')
    url = f'{repo.GITHUB}/releases/download/{tag}/{_platform_asset_name()}'
    return _builder_update_result(tag, url, current, mirrors, used)


# ---------------------------------------------------------------- page API

def has_media(root):
    """Whether the drive ROOT holds a card. Windows keeps a card reader's letter while it is empty;
    firmware versions up to v0.8.3 list those letters too, so the window checks them itself."""
    if sys.platform != 'win32':
        return True
    import ctypes
    k32 = ctypes.windll.kernel32
    old = ctypes.c_uint()
    k32.SetThreadErrorMode(1, ctypes.byref(old))        # no "insert a disk" message box
    try:
        return bool(k32.GetVolumeInformationW(str(root), None, 0, None, None, None, None, 0))
    finally:
        k32.SetThreadErrorMode(old, None)


def _with_media(drives):
    return [d for d in drives if has_media(d['path'])]


class Api:
    """Methods the page calls through window.pywebview.api; each runs on its own thread."""

    def __init__(self):
        self._base = app_folder()
        self._window = None
        stored_language = read_settings().get('language')
        self._lang = stored_language if stored_language in ('zh', 'en') else ui_language()
        self._cards = macos.CardAccess() if sys.platform == 'darwin' else None
        self._lock = threading.Lock()
        self._worker = None
        cached = repo.load_refs_cache()
        self._refs = cached['refs'] if cached else None
        self._refs_fetched = cached['fetched'] if cached else 0.0
        self._refs_mirror = cached['mirror'] if cached else ''
        self._online = False
        self._job = 0
        self._status = dict(state='idle')
        self._cancel = False
        self._speed = repo.SpeedTest()

    # -- settings and mirrors
    LANGUAGE_IDS = ('auto', 'zh', 'en')
    THEME_IDS = ('auto', 'light', 'dark')

    def _settings(self):
        s = read_settings()
        mirror = s.get('mirror') if s.get('mirror') in repo.MIRROR_IDS else 'auto'
        language = s.get('language') if s.get('language') in self.LANGUAGE_IDS else 'auto'
        theme = s.get('theme') if s.get('theme') in self.THEME_IDS else 'auto'
        return dict(mirror=mirror, custom_prefix=s.get('custom_prefix', ''), advanced=bool(s.get('advanced')),
                    language=language, theme=theme, confirm_delete=s.get('confirm_delete') is not False)

    def _mirrors(self, large=False):
        """The sources to try, best first. 'auto' waits for the speed test: for LARGE downloads until
        it is done, for small requests only until a source answered."""
        s = self._settings()
        speeds = self._speed.costs(measured=large) if s['mirror'] == 'auto' else None
        return repo.candidates(s['mirror'], s['custom_prefix'], self._lang == 'zh', speeds)

    def speed_state(self):
        return self._speed.state()

    def speed_test(self):
        """Measure every source now (the button in the settings); poll speed_state()."""
        self._speed.start(everything=True)
        return self._speed.state()

    def boot(self):
        s = self._settings()
        if s['mirror'] == 'auto':
            self._speed.start()
        return dict(language=self._lang, builder=builder_version(), code=bundled_code_version(),
                    settings=s, frozen=frozen(),
                    mirrors=[dict(id=m['id'], name=m['name']) for m in repo.MIRRORS],
                    selection=read_settings().get('selection'))

    def save_settings(self, updates):
        updates = dict(updates or {})
        clean = {}
        if updates.get('mirror') in repo.MIRROR_IDS:
            clean['mirror'] = updates['mirror']
        if 'custom_prefix' in updates:
            clean['custom_prefix'] = repo.normalize_prefix(updates['custom_prefix'])
        if 'advanced' in updates:
            clean['advanced'] = bool(updates['advanced'])
        if isinstance(updates.get('confirm_delete'), bool):
            clean['confirm_delete'] = updates['confirm_delete']
        if updates.get('language') in self.LANGUAGE_IDS:
            clean['language'] = updates['language']
        if updates.get('theme') in self.THEME_IDS:
            clean['theme'] = updates['theme']
        if clean.get('language') in ('zh', 'en'):
            self._lang = clean['language']
        elif clean.get('language') == 'auto':
            self._lang = ui_language()
        write_settings(**clean)
        if clean.get('mirror') == 'auto':
            self._speed.start()
        return self._settings()

    # -- versions
    def versions(self, refresh=True):
        """Releases, tags and branches of the repository plus downloaded and bundled versions.

        When REFRESH is False, returns immediately using cached refs and local/downloaded
        versions with zero network traffic so startup never blocks."""
        error, used = '', self._refs_mirror
        if refresh:
            try:
                self._refs, used = repo.list_refs(self._mirrors())
                self._refs_fetched = time.time()
                self._refs_mirror = used
                self._online = True
                repo.save_refs_cache(self._refs, used)
            except OSError as exc:
                self._online = False
                error = str(exc)
        refs = self._refs or dict(releases=[], tags=[], branches=[])
        have = {m['sha']: m for m in repo.list_cached()}
        for group in refs.values():
            for item in group:
                item['cached'] = item['sha'] in have
        stale = (not self._refs_fetched) or ((time.time() - self._refs_fetched) > repo.REFS_CACHE_TTL)
        builtin_label = (bundled_code_version() or builder_version()) if frozen() else 'local'
        latest = refs['releases'][0] if refs['releases'] else None
        builtin_key = repo.release_key(bundled_code_version()) if frozen() else None
        latest_key = repo.release_key(latest['name']) if latest else None
        return dict(online=self._online, error=error, mirror=used,
                    checked_at=self._refs_fetched, stale=stale,
                    latest=latest,
                    releases=refs['releases'], tags=refs['tags'], branches=refs['branches'],
                    downloaded=list(have.values()),
                    builtin=dict(label=builtin_label, is_latest=bool(builtin_key and latest_key and builtin_key >= latest_key)))

    def commits(self, branch='main'):
        try:
            found, used = repo.recent_commits(self._mirrors(), branch)
            have = {m['sha'] for m in repo.list_cached()}
            for c in found:
                c['cached'] = c['sha'] in have
            return dict(ok=True, commits=found, mirror=used)
        except (OSError, ValueError) as exc:
            return dict(ok=False, error=str(exc), commits=[])

    def _allowed(self, sel):
        """None when SEL may be built in the current mode, else a message key."""
        kind = sel.get('kind')
        if self._settings()['advanced']:
            return None if kind in ('release', 'tag', 'branch', 'commit', 'builtin', 'local') else 'bad_version'
        releases = (self._refs or {}).get('releases') or []
        if self._online and releases:
            latest = releases[0]
            if kind == 'release' and sel.get('sha') == latest['sha']:
                return None
            # The bundled code is allowed when it is already up to date with the latest release.
            mine_key = repo.release_key(bundled_code_version())
            latest_key = repo.release_key(latest['name'])
            if kind == 'builtin' and mine_key is not None and latest_key is not None and mine_key >= latest_key:
                return None
            return 'only_latest'
        # Offline or instant local startup: the newest downloaded release, or the version inside this program.
        if kind == 'builtin':
            return None
        cached = sorted((m for m in repo.list_cached() if repo.release_key(m.get('label', ''))),
                        key=lambda m: repo.release_key(m['label']), reverse=True)
        return None if kind == 'release' and cached and cached[0]['sha'] == sel.get('sha') else 'only_latest'

    def select_version(self, sel):
        """Start downloading (when needed) and loading version SEL; poll version_status()."""
        sel = dict(sel or {})
        problem = self._allowed(sel)
        if problem:
            return dict(ok=False, key=problem)
        with self._lock:
            self._job += 1
            job = self._job
            self._cancel = False
            self._status = dict(state='starting', sel=sel, done=0, total=0)
        threading.Thread(target=self._load, args=(job, sel), daemon=True).start()
        return dict(ok=True)

    def cancel_download(self):
        self._cancel = True
        return True

    def _set_status(self, job, **status):
        with self._lock:
            if job == self._job:
                self._status = status

    def _load(self, job, sel):
        kind = sel.get('kind')
        label = sel.get('name') or ''
        try:
            if kind == 'builtin':
                src, label = bundled_src(), (bundled_code_version() if frozen() else '')
            elif kind == 'local':
                src = self._local_src(sel.get('path', ''))
                label = ''
            else:
                sha = sel.get('sha', '')
                if kind in ('branch', 'commit'):
                    label = sha[:7]
                src = repo.cached(sha)
                if not src:
                    self._set_status(job, state='downloading', sel=sel, done=0, total=0, mirror='')

                    def progress(done, total, mid):
                        self._set_status(job, state='downloading', sel=sel, done=done, total=total, mirror=mid)
                    src, _ = repo.download(sha, label, self._mirrors(large=True), progress=progress,
                                              cancelled=lambda: self._cancel or job != self._job)
            self._set_status(job, state='starting', sel=sel)
            worker = Worker(src, label, self._base)
            if worker.info.get('min_builder', 1) > PROTOCOL:
                worker.close()
                raise WorkerError('need_new_builder')
            with self._lock:
                if job != self._job:
                    worker.close()
                    return
                old, self._worker = self._worker, worker
                self._status = dict(state='ready', sel=sel, methods=worker.info.get('methods', []),
                                    label=label or sel.get('name') or '')
            if old:
                old.close()
            if kind in ('release', 'tag', 'branch', 'commit'):
                repo.prune(keep_shas=[sel.get('sha')])
            write_settings(selection=sel)
        except InterruptedError:
            self._set_status(job, state='idle', sel=sel)
        except (OSError, ValueError, WorkerError) as exc:
            msg = str(exc)
            key = 'need_new_builder' if msg == 'need_new_builder' else 'load_failed'
            self._set_status(job, state='error', sel=sel, key=key, error=msg)

    @staticmethod
    def _local_src(path):
        p = Path((path or '').strip())
        for cand in (p, p / 'src'):
            if (cand / 'z30_extensions' / 'gui.py').is_file():
                return str(cand)
        raise ValueError('No src/z30_extensions/gui.py in this folder')

    def version_status(self):
        with self._lock:
            return dict(self._status)

    def call(self, method, args=None, request_access=False):
        """Forward METHOD of z30_extensions.gui.Api to the loaded version."""
        if method.startswith('_'):
            return dict(ok=False, key='failed', _error=True)
        worker = self._worker
        if not worker or not worker.alive():
            return dict(ok=False, key='no_version', _error=True)
        args = list(args or [])
        index = macos.FOLDERS.get(method) if self._cards else None
        path = macos.volume_path(args[index]) if index is not None and index < len(args) else None
        try:
            if path:
                problem = self._cards.prepare(path, worker, self._lang, writing=method in macos.OUTPUTS,
                                              request_access=request_access)
                if problem:
                    return problem
                # Older downloaded backends strip whitespace. Protect a trailing
                # space in a volume label (e.g. "NIKON Z 30 ") with a separator.
                args[index] = str(path) + '/'
            res = worker.call(method, args)
        except WorkerError as exc:
            res = dict(ok=False, key='failed', detail=str(exc), _error=True)
        if path:
            res = self._cards.check_result(path, res)
        if method == 'list_drives' and isinstance(res, list):
            res = _with_media(res)
        elif method == 'initial' and isinstance(res, dict) and isinstance(res.get('drives'), list):
            res['drives'] = _with_media(res['drives'])
        if self._cards and method == 'list_drives' and isinstance(res, list):
            self._cards.forget_missing(res)
        if method == 'build' and isinstance(res, dict) and res.get('ok') and res.get('kind') == 'patch':
            folder = res.get('folder') or (args[3] if len(args) > 3 else '')
            _sync_fat32_pat(folder, res)
        return res

    def sample_images(self):
        """The bundled photos of the effect preview, as data URLs (the page has no base URL to load from)."""
        found = []
        for name in sample_ids():
            try:
                data = files('wl_builder').joinpath('samples', f'{name}.jpg').read_bytes()
            except OSError:
                continue
            found.append(dict(id=name, url='data:image/jpeg;base64,' + base64.b64encode(data).decode('ascii')))
        return found

    # -- dialogs and the desktop
    def choose_source(self):
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.OPEN, directory=str(self._base),
                                                 file_types=('Firmware (*.bin;*.BIN)', 'All files (*.*)'))
        return picked[0] if picked else None

    def choose_folder(self, current=''):
        import webview
        start = Path(current) if current else self._base
        while not start.is_dir() and start != start.parent:
            start = start.parent
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER,
                                                 directory=str(start if start.is_dir() else self._base))
        if picked and self._cards:
            self._cards.remember(picked[0])
        return picked[0] if picked else None

    def choose_cube(self):
        import webview
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(self._base),
            file_types=('3D LUT (*.cube;*.CUBE)', 'All files (*.*)'),
        )
        return picked[0] if picked else None

    def choose_np3(self):
        import webview
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(self._base), allow_multiple=True,
            file_types=('Nikon NP3 (*.np3;*.NP3)', 'All files (*.*)'),
        )
        return list(picked) if picked else []

    def open_folder(self, folder):
        if not folder:
            return False
        if sys.platform == 'win32':
            os.startfile(folder)
        else:
            subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', folder], check=False)
        return True

    def open_url(self, url):
        url = (url or '').strip()
        if url.startswith(('https://', 'http://')):
            webbrowser.open(url)
            return True
        return False

    def builder_update(self):
        try:
            return check_builder_update(self._mirrors(), builder_version())
        except (OSError, ValueError) as exc:
            return dict(ok=False, error=str(exc), current=builder_version())

    def shutdown(self):
        worker, self._worker = self._worker, None
        if worker:
            worker.close()


def _ensure_ca_bundle():
    """Make HTTPS work when the packaged program trusts no root certificate.

    The OpenSSL bundled with the program looks for root certificates in the Python it
    was built with (.../Python.framework/Versions/x/etc/openssl/cert.pem), a folder that
    does not exist on the user's computer; the program package carries no certificate
    file either. Every HTTPS request then fails with CERTIFICATE_VERIFY_FAILED, the
    version list stays empty and the builder only offers the code built into it.
    OpenSSL reads SSL_CERT_FILE when a connection context is created, so pointing it at
    the system bundle before the first request is enough. A setting made by the user is
    kept, and an interpreter that already has certificates is left alone."""
    if os.environ.get('SSL_CERT_FILE'):
        return
    try:
        if ssl.create_default_context().cert_store_stats()['x509_ca']:
            return
    except (OSError, ssl.SSLError):
        pass
    if Path(SYSTEM_CA_BUNDLE).is_file():
        os.environ['SSL_CERT_FILE'] = SYSTEM_CA_BUNDLE


def _unblock_windows_dlls(base=None):
    """Remove the Mark of the Web from bundled DLLs so pythonnet (WebView2 host) can load them."""
    if sys.platform != 'win32':
        return
    if base is None:
        if not frozen():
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
    """Release check of the packaged program, no window: z30_extensions.gui.selftest's
    builds, then the bundled code once more through a worker process, as the window runs it."""
    from z30_extensions.gui import selftest as package_selftest
    status = package_selftest(source, folder)
    report = Path(folder) / 'selftest.json'
    data = json.loads(report.read_text(encoding='utf-8'))
    try:
        worker = Worker(bundled_src(), '', Path(folder))
        try:
            resolved = worker.call('resolve', [{'full': True}], timeout=120)
            check = dict(methods=worker.info.get('methods'), features=len(resolved.get('features') or []))
        finally:
            worker.close()
        if not check['features']:
            raise WorkerError('no features')
    except Exception as error:  # noqa: BLE001 - reported to the file, the program has no console
        check, status = {'error': repr(error)}, 1
    data = {**data, 'worker': check} if isinstance(data, dict) else data + [{'worker': check}]
    report.write_text(json.dumps(data, indent=2), encoding='utf-8')
    return status


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    _ensure_ca_bundle()
    if argv[:1] == [WORKER_FLAG]:
        from . import worker
        return worker.main()
    if len(argv) == 3 and argv[0] == '--selftest':
        return selftest(argv[1], argv[2])
    _unblock_windows_dlls()
    import webview
    api = Api()
    page = files('wl_builder').joinpath(PAGE).read_text(encoding='utf-8')
    title = 'Wonder Lantern Z30'
    api._window = webview.create_window(title, html=page, js_api=api, width=1100, height=800, min_size=(820, 600))
    frozen_linux = frozen() and sys.platform.startswith('linux')
    try:
        webview.start(gui='qt' if frozen_linux else None)
    finally:
        api.shutdown()
    return 0
