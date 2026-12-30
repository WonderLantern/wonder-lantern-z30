# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""User-selected access to mounted volumes in the macOS builder."""
import errno
import os
import threading
from pathlib import Path

VOLUMES = Path('/Volumes')
OUTPUTS = {'build': 3, 'convert_lut': 1, 'convert_builtin_lut': 1, 'delete_lut_slot': 0,
           'move_lut_slot': 0, 'save_sound': 0, 'convert_cloud_np3': 1, 'delete_cloud_np3_slot': 0,
           'move_cloud_np3_slot': 0}
FOLDERS = {**OUTPUTS, 'inspect_card': 0, 'folder_state': 0, 'inspect_np3_slots': 0,
           'inspect_sound_slots': 0, 'read_sound': 0}


def choose_directory(folder, lang):
    """pywebview calls us on a background thread. Run AppKit on the UI thread."""
    from concurrent.futures import Future
    from PyObjCTools import AppHelper

    result = Future()

    def show():
        try:
            from AppKit import NSOpenPanel, NSModalResponseOK
            from Foundation import NSURL
            panel = NSOpenPanel.openPanel()
            panel.setCanChooseFiles_(False)
            panel.setCanChooseDirectories_(True)
            panel.setAllowsMultipleSelection_(False)
            panel.setCanCreateDirectories_(False)
            panel.setDirectoryURL_(NSURL.fileURLWithPath_isDirectory_(str(folder), True))
            panel.setPrompt_('允许访问' if lang == 'zh' else 'Allow Access')
            panel.setMessage_(
                f'请确认“{folder.name}”，以便检查加载器并将所选文件写入此处。' if lang == 'zh' else
                f'Confirm “{folder.name}” to check the loader and write selected files here.')
            result.set_result(Path(panel.URL().path()) if panel.runModal() == NSModalResponseOK else None)
        except Exception as exc:
            result.set_exception(exc)

    AppHelper.callAfter(show)
    return result.result()


def volume_path(value):
    if not value:
        return None
    path = Path(os.path.normpath(value))
    return path if VOLUMES in path.parents else None


def mount_id(path):
    root = VOLUMES / path.relative_to(VOLUMES).parts[0]
    if not root.is_mount():
        raise FileNotFoundError(root)
    return root.stat().st_dev


def problem(key, detail=''):
    return dict(ok=False, status='access', key=key, detail=detail, lut_slots=[], np3_slots=[])


class CardAccess:
    """Keep confirmations only for this window and this mount."""

    def __init__(self):
        self._confirmed = {}
        self._lock = threading.Lock()

    def remember(self, folder):
        path = volume_path(folder)
        if path:
            with self._lock:
                try:
                    self._confirmed[path] = mount_id(path)
                except OSError:
                    # The card may have been ejected while the panel was open.
                    # prepare() reports it when the caller inspects the selection.
                    self._confirmed.pop(path, None)

    def forget_missing(self, drives):
        roots = {Path(d['path']) for d in drives}
        with self._lock:
            for path in list(self._confirmed):
                if not any(path.is_relative_to(root) for root in roots):
                    del self._confirmed[path]

    def prepare(self, path, worker, lang, *, writing, request_access):
        """Never open a panel during drive polling or automatic card inspection."""
        try:
            with self._lock:
                device = mount_id(path)
                folder = path
                while not folder.is_dir() and folder.parent != VOLUMES:
                    folder = folder.parent
                if self._confirmed.get(folder) != device:
                    if not (request_access or writing):
                        return problem('card_access')
                    picked = choose_directory(folder, lang)
                    if not picked:
                        return problem('card_cancelled')
                    if mount_id(path) != device:
                        return problem('card_missing')
                    if not folder.samefile(picked):
                        return problem('card_wrong', str(folder))
                # The worker is already running when the window gets the grant.
                # Check access in the process that actually reads and writes.
                error = worker.call('__check_folder__', [str(folder), writing])
                if error == errno.EROFS:
                    return problem('card_readonly')
                if error:
                    self._confirmed.pop(folder, None)
                    return problem('card_denied' if error in (errno.EACCES, errno.EPERM) else 'card_missing')
                self._confirmed[folder] = device
        except PermissionError:
            return problem('card_denied')
        except OSError:
            return problem('card_missing')

    def check_result(self, path, result):
        # Older downloadable versions return OS errors as text in 'detail'.
        if not isinstance(result, dict) or result.get('ok'):
            return result
        detail = result.get('detail') or ''
        if f'[Errno {errno.EROFS}]' in detail:
            return problem('card_readonly')
        if any(f'[Errno {code}]' in detail for code in (errno.EACCES, errno.EPERM)):
            with self._lock:
                self._confirmed.pop(path, None)
            return problem('card_denied')
        return result
