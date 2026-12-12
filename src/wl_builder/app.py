"""The builder window (pywebview page in page.html).

Never connects to a camera; writes only the folder or SD card the user picks.
Builds run in a worker process on the version of the firmware code chosen on
the page (normally the newest release tag, downloaded from GitHub or a China
Mainland mirror); see repo.py and worker.py."""
import json
import locale
import os
import subprocess
import sys
import threading
import time
import webbrowser
from importlib.resources import files
from pathlib import Path

from . import PROTOCOL, repo

PAGE = 'page.html'
SOURCE_NAME = 'Z_30_0120.bin'
BUILDER_VERSION_FILE = 'builder_version.txt'
WORKER_FLAG = '--wl-worker'
WORKER_START_TIMEOUT = 120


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


def builder_version():
    try:
        return files('wl_builder').joinpath(BUILDER_VERSION_FILE).read_text(encoding='utf-8').strip() or 'dev'
    except OSError:
        return 'dev'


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
        log_path = repo.user_data_dir() / 'worker.log'
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_path = log_path
        self._log = open(log_path, 'w', encoding='utf-8')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
        self._proc = subprocess.Popen(worker_command(), env=env, cwd=str(cwd), stdin=subprocess.DEVNULL,
                                      stdout=self._log, stderr=self._log, creationflags=flags)
        self._conn = None
        self._send_lock = threading.Lock()
        self._pending = {}
        self._next = 1
        self._closed = False
        self.info = self._connect()
        threading.Thread(target=self._reader, daemon=True).start()

    def _log_tail(self):
        try:
            return self._log_path.read_text(encoding='utf-8', errors='replace').strip().splitlines()[-1][:300]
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
            self.close()
            raise WorkerError(self._log_tail() or 'The build process did not start')
        self._conn = box['conn']
        first = self._conn.recv()
        if not first.get('ok'):
            self.close()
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
        try:
            self._proc.wait(3)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        for item in (self._conn, self._listener, self._log):
            try:
                if item:
                    item.close()
            except OSError:
                pass


# ---------------------------------------------------------------- builder self-update

def _platform_token():
    return 'windows' if sys.platform == 'win32' else 'macos' if sys.platform == 'darwin' else 'linux'


def check_builder_update(mirrors, current):
    data, used = repo.fetch(f'{repo.API}/releases/latest', mirrors)
    rel = json.loads(data.decode('utf-8'))
    tag = (rel.get('tag_name') or '').strip()
    html_url = rel.get('html_url') or f'{repo.GITHUB}/releases/latest'
    asset = next((a for a in rel.get('assets') or [] if _platform_token() in (a.get('name') or '').lower()), None)
    url = (asset or {}).get('browser_download_url') or html_url
    latest, mine = repo.release_key(tag), repo.release_key(current)
    if not latest or current == 'dev':
        newer = False                       # running from source: git pull instead
    elif mine is None:
        newer = True                        # a commit build: any release is worth a look
    else:
        newer = mine < latest
    prefix = next((p for m, p in mirrors if m == used), '')
    return dict(ok=True, latest=tag, current=current, newer=newer, url=url,
                mirror_url=(prefix + url) if prefix and url.startswith('https://github.com/') else url)


# ---------------------------------------------------------------- page API

class Api:
    """Methods the page calls through window.pywebview.api; each runs on its own thread."""

    def __init__(self):
        self._base = app_folder()
        self._window = None
        self._lang = ui_language()
        self._lock = threading.Lock()
        self._worker = None
        self._refs = None             # last summarize_refs() result
        self._job = 0
        self._status = dict(state='idle')
        self._cancel = False

    # -- settings and mirrors
    def _settings(self):
        s = read_settings()
        mirror = s.get('mirror') if s.get('mirror') in repo.MIRROR_IDS else 'auto'
        return dict(mirror=mirror, custom_prefix=s.get('custom_prefix', ''), advanced=bool(s.get('advanced')),
                    last_mirror=s.get('last_mirror', ''))

    def _mirrors(self):
        s = self._settings()
        return repo.candidates(s['mirror'], s['custom_prefix'], self._lang == 'zh', s['last_mirror'] or None)

    def _note_mirror(self, mid):
        if mid and mid not in ('cache', 'custom'):
            write_settings(last_mirror=mid)

    def boot(self):
        s = self._settings()
        return dict(language=self._lang, builder=builder_version(), settings=s, frozen=frozen(),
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
        if 'language' in updates and updates['language'] in ('zh', 'en'):
            self._lang = updates['language']
        write_settings(**clean)
        return self._settings()

    # -- versions
    def versions(self, refresh=True):
        """Releases, tags and branches of the repository plus downloaded and bundled versions."""
        error, used = '', ''
        if refresh or self._refs is None:
            try:
                self._refs, used = repo.list_refs(self._mirrors())
                self._note_mirror(used)
            except OSError as exc:
                error = str(exc)
        refs = self._refs or dict(releases=[], tags=[], branches=[])
        have = {m['sha']: m for m in repo.list_cached()}
        for group in refs.values():
            for item in group:
                item['cached'] = item['sha'] in have
        return dict(online=self._refs is not None, error=error, mirror=used,
                    latest=refs['releases'][0] if refs['releases'] else None,
                    releases=refs['releases'], tags=refs['tags'], branches=refs['branches'],
                    downloaded=list(have.values()),
                    builtin=dict(label=builder_version() if frozen() else 'local'))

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
        if releases:
            latest = releases[0]
            ok = kind == 'release' and sel.get('sha') == latest['sha']
            return None if ok else 'only_latest'
        # Offline: the newest downloaded release, or the version inside this program.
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
                src, label = bundled_src(), ('' if not frozen() else builder_version())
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
                    src, used = repo.download(sha, label, self._mirrors(), progress=progress,
                                              cancelled=lambda: self._cancel or job != self._job)
                    self._note_mirror(used)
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

    def call(self, method, args=None):
        """Forward METHOD of z30_extensions.gui.Api to the loaded version."""
        worker = self._worker
        if not worker or not worker.alive():
            return dict(ok=False, key='no_version', _error=True)
        try:
            return worker.call(method, args or [])
        except WorkerError as exc:
            return dict(ok=False, key='failed', detail=str(exc), _error=True)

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
        return picked[0] if picked else None

    def choose_cube(self):
        import webview
        picked = self._window.create_file_dialog(
            webview.FileDialog.OPEN, directory=str(self._base),
            file_types=('LUT / Nikon NP3 (*.cube;*.CUBE;*.np3;*.NP3)',
                        'Nikon NP3 (*.np3;*.NP3)',
                        '3D LUT (*.cube;*.CUBE)',
                        'All files (*.*)'),
        )
        return picked[0] if picked else None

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
    if argv[:1] == [WORKER_FLAG]:
        from . import worker
        return worker.main()
    if len(argv) == 3 and argv[0] == '--selftest':
        return selftest(argv[1], argv[2])
    _unblock_windows_dlls()
    import webview
    api = Api()
    page = files('wl_builder').joinpath(PAGE).read_text(encoding='utf-8')
    title = 'Wonder Lantern Z30 构建器' if api._lang == 'zh' else 'Wonder Lantern Z30 Builder'
    api._window = webview.create_window(title, html=page, js_api=api, width=1000, height=760, min_size=(820, 600))
    frozen_linux = frozen() and sys.platform.startswith('linux')
    try:
        webview.start(gui='qt' if frozen_linux else None)
    finally:
        api.shutdown()
    return 0
