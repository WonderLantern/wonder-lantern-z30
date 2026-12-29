# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Worker process: loads one version's z30_extensions and answers the builder window.

Started by app.Worker with the environment:
  WL_WORKER_SRC      the version's src/ folder ('' = the z30_extensions bundled with this program)
  WL_WORKER_VERSION  label stamped on the card status page ('' = the tree's own)
  WL_WORKER_ADDR     host:port of the window's multiprocessing listener
  WL_WORKER_KEY      hex authkey for that listener

Requests are {'id', 'method', 'args'} for a method of that version's
z30_extensions.gui.Api (only those in METHODS); replies are {'id', 'ok', 'result'|'error'}.
Kept free of package-relative imports so it also runs as a plain script.
"""
import datetime
import errno
import importlib.util
import os
import sys
import threading
import traceback
from pathlib import Path

# Api methods the page may call; dialogs and URLs stay in the window process.
METHODS = ('initial', 'check_source', 'resolve', 'patch_folder', 'next_kit', 'folder_state', 'list_drives',
           'inspect_card', 'build', 'inspect_cube', 'preview_lut',
           'convert_lut', 'convert_builtin_lut', 'delete_lut_slot', 'move_lut_slot',
           'inspect_np3_file', 'inspect_np3_slots',
           'convert_cloud_np3', 'delete_cloud_np3_slot', 'move_cloud_np3_slot',
           'example_sound', 'save_sound', 'inspect_sound_slots', 'read_sound')


def _log_streams():
    """A windowed program has no stdout/stderr; send prints to a log file instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    folder = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'WonderLanternZ30'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        log = open(folder / 'worker.log', 'a', encoding='utf-8', buffering=1)
    except OSError:
        log = open(os.devnull, 'w', encoding='utf-8')
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


def load_package(src):
    """Import z30_extensions from SRC (a src/ folder), ahead of any bundled copy."""
    if src:
        package = Path(src) / 'z30_extensions'
        spec = importlib.util.spec_from_file_location(
            'z30_extensions', package / '__init__.py', submodule_search_locations=[str(package)])
        module = importlib.util.module_from_spec(spec)
        sys.modules['z30_extensions'] = module
        spec.loader.exec_module(module)
        sys.path.insert(0, str(Path(src)))
    import z30_extensions
    return z30_extensions


def stamp_version(version):
    """Make the version's card status page show VERSION (its own git/packaged lookups would not)."""
    if not version:
        return
    from z30_extensions import card
    card.packaged_version = lambda: version
    card.source_version = lambda: version
    if hasattr(card, 'default_build_tag'):
        card.default_build_tag = lambda: f'{datetime.date.today():%m-%d} {version}'


def fit_args(func, args):
    """Drop trailing arguments an older version's method does not take (e.g. v0.6 build())."""
    import inspect
    try:
        params = inspect.signature(func).parameters.values()
    except (TypeError, ValueError):
        return args
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return args
    return args[:sum(p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in params)]


def hello(api, gui):
    import z30_extensions
    return dict(methods=[m for m in METHODS if callable(getattr(api, m, None))],
                min_builder=int(getattr(gui, 'MIN_BUILDER', 1)),
                package=str(Path(z30_extensions.__file__).parent),
                python=sys.version.split()[0])


def serve(conn, api, gui):
    lock = threading.Lock()

    def reply(message):
        with lock:
            conn.send(message)

    def handle(req):
        rid, method, args = req.get('id'), req.get('method'), list(req.get('args') or [])
        try:
            if method == 'hello':
                result = hello(api, gui)
            elif method == '__check_folder__':
                try:
                    with os.scandir(args[0]) as entries:
                        next(entries, None)
                    result = (errno.EROFS if args[1] and os.statvfs(args[0]).f_flag & os.ST_RDONLY
                              else None)
                except OSError as error:
                    result = error.errno
            elif method in METHODS and callable(getattr(api, method, None)):
                func = getattr(api, method)
                result = func(*fit_args(func, args))
            else:
                raise ValueError(f'This version has no {method}')
            reply(dict(id=rid, ok=True, result=result))
        except Exception as error:  # noqa: BLE001 - reported to the page
            traceback.print_exc()
            reply(dict(id=rid, ok=False, error=f'{type(error).__name__}: {error}'))

    while True:
        try:
            req = conn.recv()
        except (EOFError, OSError):
            return
        if req.get('method') == '__exit__':
            return
        threading.Thread(target=handle, args=(req,), daemon=True).start()


def _inherit_local_deps():
    """Allow local source runs with .pydeps / external DLLs to propagate into the worker."""
    if getattr(sys, 'frozen', False):
        return
    pydeps = Path(__file__).resolve().parents[2] / '.pydeps'
    if pydeps.is_dir() and str(pydeps) not in sys.path:
        sys.path.insert(0, str(pydeps))
    for extra in os.environ.get('WL_EXTRA_SYS_PATH', '').split(os.pathsep):
        if extra and extra not in sys.path:
            sys.path.insert(0, extra)
    if sys.platform == 'win32' and hasattr(os, 'add_dll_directory'):
        for dll_dir in os.environ.get('WL_EXTRA_DLL_DIRS', '').split(os.pathsep):
            if dll_dir and Path(dll_dir).is_dir():
                os.add_dll_directory(dll_dir)


def main():
    _log_streams()
    _inherit_local_deps()
    from multiprocessing.connection import Client
    host, _, port = os.environ['WL_WORKER_ADDR'].rpartition(':')
    conn = Client((host, int(port)), authkey=bytes.fromhex(os.environ['WL_WORKER_KEY']))
    try:
        load_package(os.environ.get('WL_WORKER_SRC', ''))
        stamp_version(os.environ.get('WL_WORKER_VERSION', ''))
        from z30_extensions import gui
        api = gui.Api()
    except BaseException as error:  # noqa: BLE001 - e.g. a version needing a module this program lacks
        traceback.print_exc()
        conn.send(dict(id=0, ok=False, error=f'{type(error).__name__}: {error}'))
        return 1
    conn.send(dict(id=0, ok=True, result=hello(api, gui)))
    serve(conn, api, gui)
    return 0


if __name__ == '__main__':
    sys.exit(main())
