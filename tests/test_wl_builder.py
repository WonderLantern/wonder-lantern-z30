# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import errno
import io
import json
import os
import re
import ssl
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from wl_builder import PROTOCOL, app, macos, repo, worker
from z30_extensions import gui

SHA_A = 'a' * 40
SHA_B = 'b' * 40
SHA_C = 'c' * 40
SHA_T = 'd' * 40


def pkt(line):
    data = line.encode()
    return f'{len(data) + 4:04x}'.encode() + data


def advertisement():
    return b''.join([
        pkt('# service=git-upload-pack\n'), b'0000',
        pkt(f'{SHA_A} HEAD\0multi_ack side-band-64k symref=HEAD:refs/heads/main\n'),
        pkt(f'{SHA_A} refs/heads/main\n'),
        pkt(f'{SHA_B} refs/heads/experimental\n'),
        pkt(f'{SHA_T} refs/tags/v0.7.0\n'),          # annotated: the tag object ...
        pkt(f'{SHA_C} refs/tags/v0.7.0^{{}}\n'),     # ... peeled to its commit
        pkt(f'{SHA_B} refs/tags/v0.10.0\n'),
        pkt(f'{SHA_A} refs/tags/v0.6\n'),
        pkt(f'{SHA_B} refs/tags/nightly-1\n'),
        pkt(f'{SHA_A} refs/tags/builder-v9.9.9\n'),     # the builder's own line, not firmware code
        pkt(f'{SHA_B} refs/pull/3/head\n'),
        b'0000',
    ])


def archive(sha, files, top=None, comment=None):
    buf = io.BytesIO()
    top = top or f'wonder-lantern-z30-{sha}/'
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr(top, '')
        for name, data in files.items():
            z.writestr(top + name, data)
        z.comment = (comment if comment is not None else sha).encode()
    return buf.getvalue()


GOOD_FILES = {'src/z30_extensions/__init__.py': '', 'src/z30_extensions/gui.py': 'X = 1\n',
              'docs/big.md': 'not extracted', 'LICENSE': 'MIT'}


class FakeResp(io.BytesIO):
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RepoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(repo, 'user_data_dir', return_value=Path(self.tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_parse_refs_peels_tags_and_sorts_releases(self):
        refs = repo.parse_refs(advertisement())
        self.assertEqual(refs['refs/tags/v0.7.0'], SHA_C)
        info = repo.summarize_refs(refs)
        self.assertEqual([r['name'] for r in info['releases']], ['v0.10.0', 'v0.7.0', 'v0.6'])
        self.assertEqual([r['name'] for r in info['tags']], ['nightly-1'])
        self.assertEqual([b['name'] for b in info['branches']], ['main', 'experimental'])
        self.assertIsNone(repo.release_key('v1.2.3-rc1'))
        self.assertIsNone(repo.release_key('builder-v1.0.0'))
        self.assertEqual(repo.builder_key('builder-v1.2.3'), (1, 2, 3))
        self.assertEqual(repo.builder_key('1.2.3'), (1, 2, 3))
        for not_builder in ('v1.2.3', 'builder-v1.2', 'builder-v1.2.3-rc1', '1.0.0+94a8521', 'dev'):
            self.assertIsNone(repo.builder_key(not_builder), not_builder)

    def test_mirror_candidates(self):
        ids = lambda c: [m for m, _ in c]  # noqa: E731
        expected_cn = [m['id'] for m in repo.MIRRORS if m['cn']] + ['direct']
        self.assertEqual(ids(repo.candidates('auto', chinese=True)), expected_cn)
        self.assertGreaterEqual(len(expected_cn), 8)
        self.assertEqual(ids(repo.candidates('auto', chinese=False))[0], 'direct')
        speeds = {'direct': 0.9, 'ghproxy': 0.4, 'ghproxyorg': None}
        ranked = ids(repo.candidates('auto', chinese=True, speeds=speeds))
        self.assertEqual((ranked[:2], ranked[-1]), (['ghproxy', 'direct'], 'ghproxyorg'))
        self.assertEqual(sorted(ranked), sorted(expected_cn))
        self.assertEqual(ids(repo.candidates('auto', chinese=True, speeds=dict.fromkeys(expected_cn))), expected_cn)
        self.assertEqual(ids(repo.candidates('direct'))[0], 'direct')
        self.assertEqual(repo.candidates('custom', 'https://m.example/gh'), [('custom', 'https://m.example/gh/'), ('direct', '')])
        self.assertEqual(repo.candidates('custom', 'ftp://x'), [('direct', '')])

    def test_speed_test_measures_one_at_a_time_and_ranks_by_download_time(self):
        import threading
        import time
        # first byte, rate: tvv answers first but is slow, gh-proxy.org wins on a whole download.
        found = {'https://tvv.tw/': (0.1, 0.5e6), 'https://gh-proxy.org/': (0.5, 5e6), '': (0.3, 2e6),
                 'https://gh-proxy.com/': (0.9, 9e6)}
        lock, active, overlaps, measured = threading.Lock(), [0], [], []

        def fake_sample(prefix, max_bytes, max_seconds=repo.PROBE_TIMEOUT):
            if max_bytes == repo.SPEED_BYTES:
                with lock:
                    active[0] += 1
                    overlaps.append(active[0])
                    measured.append(prefix)
                time.sleep(0.01)
                with lock:
                    active[0] -= 1
            return found.get(prefix)
        with patch.object(repo, 'sample', side_effect=fake_sample) as sample:
            test = repo.SpeedTest()
            self.assertIsNotNone(max(c or 0 for c in test.costs(measured=False).values()))
            ids = [m for m, _ in repo.candidates('auto', speeds=test.costs())]
            # Only the three quickest to answer are measured at start; the fourth comes after them.
            self.assertEqual(measured, ['https://tvv.tw/', '', 'https://gh-proxy.org/'])
            self.assertEqual(ids[:4], ['ghproxyorg', 'direct', 'tvv', 'ghproxy'])
            self.assertEqual((test.state()['best'], test.state()['rows']['ghfast']['state']), ('ghproxyorg', 'down'))
            calls = sample.call_count
            test.costs()
            self.assertEqual(sample.call_count, calls)          # recent: not tested again
            self.assertFalse(test.state()['everything'])
            test.start(everything=True)                         # the button: all of them, again
            self.assertTrue(test.state()['everything'])
            test.costs()
            self.assertEqual(test.state()['best'], 'ghproxy')
            self.assertEqual(set(overlaps), {1})
        with patch.object(repo, 'sample', return_value=None) as sample:
            test = repo.SpeedTest()
            self.assertEqual(set(test.costs().values()), {None})
            self.assertEqual((test.state()['running'], test.state()['best']), (False, ''))
            test.costs()
            self.assertEqual(sample.call_count, 4 * len(repo.MIRRORS))      # nothing worked: tested again

    def test_speed_test_passes_over_slow_sources(self):
        import threading
        import time
        release = threading.Event()
        self.addCleanup(release.set)

        def fake_sample(prefix, max_bytes, max_seconds=repo.PROBE_TIMEOUT):
            measuring = max_bytes == repo.SPEED_BYTES
            if prefix == 'https://ghproxy.net/' or prefix == 'https://tvv.tw/' and measuring:
                release.wait(10)                    # no answer / stalls once measured
            return (0.01, 9e6) if prefix == 'https://tvv.tw/' else (0.05, 2e6) if prefix in ('', 'https://ghproxy.net/') else None
        with patch.object(repo, 'sample', side_effect=fake_sample), patch.object(repo, 'CHECK_WAIT', 0.3), \
                patch.object(repo, 'SPEED_WAIT', 0.3):
            test = repo.SpeedTest()
            begin = time.monotonic()
            test.start(everything=True)
            ids = [m for m, _ in repo.candidates('auto', speeds=test.costs())]
            self.assertLess(time.monotonic() - begin, 3)
            rows = test.state()['rows']
            self.assertEqual((rows['tvv']['state'], rows['ghproxynet']['state'], rows['direct']['state']),
                             ('slow', 'slow', 'ok'))
            self.assertEqual(ids[:3], ['direct', 'tvv', 'ghproxynet'])      # slow ones stay ahead of dead ones
            release.set()                                                   # a late result still counts
            deadline = time.monotonic() + 5
            while test.state()['best'] != 'tvv' and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(test.state()['best'], 'tvv')

    def test_speed_test_asks_twice_when_a_request_hangs(self):
        import threading
        import time
        release, lock, calls = threading.Event(), threading.Lock(), {}
        self.addCleanup(release.set)

        def fake_sample(prefix, max_bytes, max_seconds=repo.PROBE_TIMEOUT):
            if prefix not in ('', 'https://tvv.tw/'):
                return None
            with lock:
                n = calls[prefix, max_bytes] = calls.get((prefix, max_bytes), 0) + 1
            # tvv.tw: the first check and the first measurement hang; GitHub's first measurement fails.
            if n == 1 and prefix:
                release.wait(10)
            return None if n == 1 and max_bytes == repo.SPEED_BYTES else (0.1, 5e6 if prefix else 2e6)
        with patch.object(repo, 'sample', side_effect=fake_sample), patch.object(repo, 'CHECK_RETRY', 0.1), \
                patch.object(repo, 'SPEED_WAIT', 0.3):
            test = repo.SpeedTest()
            begin = time.monotonic()
            test.start(everything=True)
            test.costs()
            self.assertLess(time.monotonic() - begin, 4)
            state = test.state()
            self.assertEqual((state['best'], state['rows']['tvv']['state'], state['rows']['direct']['state']),
                             ('tvv', 'ok', 'ok'))
            self.assertEqual(state['rows']['ghfast']['state'], 'down')

    def test_speed_test_has_a_time_limit(self):
        import time

        def fake_sample(prefix, max_bytes, max_seconds=repo.PROBE_TIMEOUT):
            if max_bytes == repo.SPEED_BYTES:
                time.sleep(0.2)
            return 0.05, 2e6
        with patch.object(repo, 'sample', side_effect=fake_sample), patch.object(repo, 'TEST_SECONDS', 0.3):
            test = repo.SpeedTest()
            test.start(everything=True)
            test.costs()
            states = [r['state'] for r in test.state()['rows'].values()]
            self.assertFalse(test.state()['running'])
            self.assertIn('ok', states)
            self.assertIn('wait', states)           # answered, not measured: shown as available

    def test_sample_wants_an_archive(self):
        for body, good in ((b'PK' + bytes(300000), True), (b'PK\x03\x04', True), (b'<html>', False), (b'', False)):
            with patch.object(repo, '_open', return_value=FakeResp(body)):
                self.assertEqual(repo.sample('https://m/', 1 << 17) is not None, good, body[:8])
        with patch.object(repo, '_open', side_effect=OSError('down')):
            self.assertIsNone(repo.sample('https://m/', 1))

    def test_fetch_falls_through_mirrors(self):
        calls = []

        def fake_open(url, timeout):
            calls.append(url)
            if 'gh-proxy.org' in url and 'hk.' not in url:
                raise OSError('down')
            return FakeResp(b'ok')
        with patch.object(repo, '_open', side_effect=fake_open):
            data, used = repo.fetch('https://github.com/x', repo.candidates('auto'))
        self.assertEqual((data, used), (b'ok', 'ghproxyhk'))
        self.assertEqual(calls, ['https://gh-proxy.org/https://github.com/x',
                                 'https://hk.gh-proxy.org/https://github.com/x'])

    def test_fetch_rejects_invalid_payload_and_falls_through(self):
        calls = []

        def fake_open(url, timeout):
            calls.append(url)
            if 'gh-proxy.org' in url and 'hk.' not in url:
                return FakeResp(b'<html>200 error page</html>')
            return FakeResp(advertisement())
        with patch.object(repo, '_open', side_effect=fake_open):
            refs, used = repo.list_refs(repo.candidates('auto'))
        self.assertEqual(used, 'ghproxyhk')
        self.assertEqual(refs['releases'][0]['name'], 'v0.10.0')
        self.assertEqual(len(calls), 2)

    def test_refs_cache_roundtrip(self):
        self.assertIsNone(repo.load_refs_cache())
        refs = repo.summarize_refs(repo.parse_refs(advertisement()))
        repo.save_refs_cache(refs, 'ghproxyorg')
        loaded = repo.load_refs_cache()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded['mirror'], 'ghproxyorg')
        self.assertEqual(loaded['refs']['releases'][0]['name'], 'v0.10.0')

    def test_download_extracts_src_and_stamps_version(self):
        zipped = archive(SHA_A, GOOD_FILES)
        with patch.object(repo, '_open', return_value=FakeResp(zipped)):
            src, used = repo.download(SHA_A, 'v0.7.0', [('direct', '')])
        self.assertEqual(used, 'direct')
        self.assertEqual(src, repo.cached(SHA_A))
        self.assertEqual((src / 'z30_extensions' / repo.VERSION_FILE).read_text().strip(), 'v0.7.0')
        self.assertFalse((src.parent / 'docs').exists())
        self.assertTrue((src.parent / 'LICENSE').is_file())
        self.assertEqual([m['sha'] for m in repo.list_cached()], [SHA_A])
        self.assertEqual(repo.download(SHA_A, 'v0.7.0', [])[1], 'cache')

    def test_download_rejects_bad_archives(self):
        cases = [
            archive(SHA_A, GOOD_FILES, comment=SHA_B),                                       # wrong commit
            archive(SHA_A, {'src/z30_extensions/__init__.py': ''}),                          # no gui.py
            archive(SHA_A, dict(GOOD_FILES, **{'src/../../evil.py': 'x'})),                  # path escape
        ]
        for zipped in cases:
            with patch.object(repo, '_open', return_value=FakeResp(zipped)):
                with self.assertRaises(OSError):
                    repo.download(SHA_A, 'x', [('direct', '')])
            self.assertIsNone(repo.cached(SHA_A))
        self.assertFalse((Path(self.tmp.name) / 'evil.py').exists())
        with self.assertRaises(ValueError):
            repo.download('main', 'x', [])
        self.assertEqual([p.name for p in repo.sources_dir().iterdir()], [])   # no temp folders left

    def test_prune_keeps_recent_and_requested(self):
        for i, sha in enumerate((SHA_A, SHA_B, SHA_C)):
            with patch.object(repo, '_open', return_value=FakeResp(archive(sha, GOOD_FILES))), \
                 patch.object(repo.time, 'time', return_value=1000 + i):
                repo.download(sha, sha[:7], [('direct', '')])
        repo.prune(keep_shas=[SHA_A], keep=1)
        self.assertEqual({m['sha'] for m in repo.list_cached()}, {SHA_A, SHA_C})


class ApiRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for target in (patch.object(repo, 'user_data_dir', return_value=Path(self.tmp.name)),
                       patch.object(repo, 'sample', return_value=None),     # no network
                       patch.object(app, 'app_folder', return_value=Path(self.tmp.name))):
            target.start()
            self.addCleanup(target.stop)
        self.api = app.Api()

    def test_empty_card_readers_are_not_offered(self):
        class Worker:
            def alive(self):
                return True

            def call(self, method, args):
                drives = [dict(path='F:\\'), dict(path='G:\\')]
                return drives if method == 'list_drives' else dict(drives=drives)
        self.api._worker, self.api._cards = Worker(), None
        with patch.object(app, 'has_media', side_effect=lambda root: root == 'G:\\'):
            self.assertEqual(self.api.call('list_drives'), [dict(path='G:\\')])
            self.assertEqual(self.api.call('initial')['drives'], [dict(path='G:\\')])

    @unittest.skipUnless(sys.platform == 'win32', 'drive letters')
    def test_has_media(self):
        import os
        free = next(c for c in 'ZYXWVUTSRQPONMLKJ' if not os.path.exists(c + ':\\'))
        self.assertTrue(app.has_media(os.environ['SystemDrive'] + '\\'))
        self.assertFalse(app.has_media(free + ':\\'))

    def test_only_the_latest_release_without_advanced_mode(self):
        with patch.object(repo, 'list_refs', return_value=(repo.summarize_refs(repo.parse_refs(advertisement())), 'ghfast')):
            v = self.api.versions(True)
        self.assertEqual(v['latest']['name'], 'v0.10.0')
        allowed = self.api._allowed
        self.assertIsNone(allowed(dict(kind='release', sha=SHA_B)))
        self.assertEqual(allowed(dict(kind='release', sha=SHA_C)), 'only_latest')
        self.assertEqual(allowed(dict(kind='branch', sha=SHA_A)), 'only_latest')
        self.assertEqual(allowed(dict(kind='builtin')), 'only_latest')
        self.assertEqual(self.api.select_version(dict(kind='commit', sha=SHA_A))['key'], 'only_latest')
        self.api.save_settings(dict(advanced=True))
        for kind in ('release', 'tag', 'branch', 'commit', 'builtin', 'local'):
            self.assertIsNone(allowed(dict(kind=kind, sha=SHA_C)))
        self.assertEqual(allowed(dict(kind='other')), 'bad_version')

    def test_offline_allows_newest_download_or_builtin(self):
        with patch.object(repo, 'list_refs', side_effect=OSError('offline')):
            v = self.api.versions(True)
        self.assertFalse(v['online'])
        with patch.object(repo, 'list_cached', return_value=[dict(sha=SHA_A, label='v0.6.0'), dict(sha=SHA_B, label='v0.7.0'),
                                                            dict(sha=SHA_C, label='abc1234')]):
            self.assertIsNone(self.api._allowed(dict(kind='release', sha=SHA_B)))
            self.assertEqual(self.api._allowed(dict(kind='release', sha=SHA_A)), 'only_latest')
        self.assertIsNone(self.api._allowed(dict(kind='builtin')))

    def test_settings_are_validated(self):
        s = self.api.save_settings(dict(mirror='nope', custom_prefix='https://m.example', advanced=1))
        self.assertEqual((s['mirror'], s['custom_prefix'], s['advanced']), ('auto', 'https://m.example/', True))
        self.assertEqual(self.api.save_settings(dict(mirror='ghproxy'))['mirror'], 'ghproxy')
        self.assertFalse(self.api.open_url('javascript:alert(1)'))
        self.assertEqual(self.api.call('build', [])['key'], 'no_version')

    def test_file_dialog_filters_are_valid_for_pywebview(self):
        try:
            from webview.util import parse_file_type
        except ImportError:
            self.skipTest('pywebview not installed')
        captured = []

        class FakeWindow:
            def create_file_dialog(self, kind, directory='', file_types=()):
                captured.extend(file_types)
                return None

        self.api._window = FakeWindow()
        self.api.choose_source()
        self.api.choose_cube()
        self.assertTrue(captured)
        for ft in captured:
            desc, exts = parse_file_type(ft)
            self.assertTrue(desc and exts)

    @staticmethod
    def _feed(*tags):
        entries = ''.join(
            f'<entry><id>tag:github.com,2008:Repository/1/{t}</id><title>{t}</title></entry>' for t in tags)
        return f'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'.encode()

    def test_release_feed_lists_published_releases(self):
        self.assertEqual(repo.parse_release_feed(self._feed('v0.9.0', 'builder-v1.0.0')), ['v0.9.0', 'builder-v1.0.0'])
        with self.assertRaises(ValueError):
            repo.parse_release_feed(b'<html xmlns="http://www.w3.org/1999/xhtml"></html>')

    def test_builder_update_check_reads_builder_releases_only(self):
        mirrors = repo.candidates('auto')
        # Firmware releases and newer firmware tags never ask for a new builder.
        feed = self._feed('v0.10.0', 'builder-v1.1.0', 'v0.9.0', 'builder-v1.0.0', 'builder-v2.0.0-rc1')
        with patch.object(repo, 'fetch', return_value=(feed, 'ghproxy')) as fetch:
            r = app.check_builder_update(mirrors, '1.0.0')
            self.assertEqual(fetch.call_args[0][0], f'{repo.GITHUB}/releases.atom')
        self.assertTrue(r['ok'] and r['newer'])
        self.assertEqual(r['latest'], 'builder-v1.1.0')
        asset = app._platform_asset_name()
        self.assertEqual(r['url'], f'{repo.GITHUB}/releases/download/builder-v1.1.0/{asset}')
        self.assertEqual(r['mirror_url'], 'https://gh-proxy.com/' + r['url'])
        with patch.object(repo, 'fetch', return_value=(feed, 'ghproxy')):
            self.assertFalse(app.check_builder_update(mirrors, '1.1.0')['newer'])
            self.assertFalse(app.check_builder_update(mirrors, 'dev')['newer'])
            self.assertTrue(app.check_builder_update(mirrors, '1.1.0+94a8521')['newer'])   # a local build
        # Only firmware releases so far: nothing to offer, whatever the firmware version.
        api = json.dumps([{'tag_name': 'v0.10.0', 'draft': False, 'prerelease': False}]).encode()
        with patch.object(repo, 'fetch', side_effect=[(self._feed('v0.10.0', 'v0.9.0'), 'ghproxy'), (api, 'ghproxy')]):
            r = app.check_builder_update(mirrors, '1.0.0')
        self.assertTrue(r['ok'])
        self.assertFalse(r['newer'])
        self.assertEqual(r['latest'], '')

    def test_builder_release_falls_back_to_the_api_past_the_feed(self):
        mirrors = repo.candidates('auto')
        feed = self._feed(*[f'v0.{n}.0' for n in range(20, 10, -1)])     # 10 firmware releases, no builder
        api = json.dumps([
            {'tag_name': 'builder-v1.3.0', 'draft': True, 'prerelease': False},
            {'tag_name': 'builder-v1.2.1', 'draft': False, 'prerelease': True},
            {'tag_name': 'v0.20.0', 'draft': False, 'prerelease': False},
            {'tag_name': 'builder-v1.2.0', 'draft': False, 'prerelease': False},
            {'tag_name': 'builder-v1.10.0', 'draft': False, 'prerelease': False},
        ]).encode()
        with patch.object(repo, 'fetch', side_effect=[(feed, 'ghproxy'), (api, 'direct')]) as fetch:
            self.assertEqual(repo.latest_builder_release(mirrors), ('builder-v1.10.0', 'direct'))
        self.assertEqual(fetch.call_args[0][0], f'{repo.API}/releases?per_page=100')

    def test_builder_and_bundled_code_versions_are_separate(self):
        with patch.object(app, 'frozen', return_value=True), \
                patch.object(app, '_stamp', side_effect=lambda name: {
                    app.BUILDER_VERSION_FILE: '1.0.0', app.CODE_VERSION_FILE: 'v0.9.0'}[name]):
            self.assertEqual(app.builder_version(), '1.0.0')
            self.assertEqual(app.bundled_code_version(), 'v0.9.0')
            boot = self.api.boot()
            self.assertEqual((boot['builder'], boot['code']), ('1.0.0', 'v0.9.0'))
            with patch.object(repo, 'list_refs', return_value=(repo.summarize_refs(repo.parse_refs(advertisement())), 'ghproxyorg')):
                v = self.api.versions(True)
            self.assertEqual(v['builtin']['label'], 'v0.9.0')
            self.assertFalse(v['builtin']['is_latest'])                  # v0.10.0 is out
            self.assertEqual(self.api._allowed(dict(kind='builtin')), 'only_latest')
        with patch.object(app, '_stamp', return_value=''):
            self.assertEqual(app.builder_version(), 'dev')
            self.assertEqual(app.bundled_code_version(), '')

    def test_versions_no_refresh_uses_cache_without_network(self):
        refs = repo.summarize_refs(repo.parse_refs(advertisement()))
        with patch.object(repo, 'list_refs', return_value=(refs, 'ghproxyorg')):
            v1 = self.api.versions(True)
        self.assertTrue(v1['online'])
        self.assertEqual(v1['latest']['name'], 'v0.10.0')
        # A fresh Api loads cached refs immediately without touching the network
        api2 = app.Api()
        with patch.object(repo, 'list_refs', side_effect=AssertionError('should not hit network')):
            v2 = api2.versions(False)
        self.assertFalse(v2['online'])
        self.assertEqual(v2['latest']['name'], 'v0.10.0')
        self.assertFalse(v2['stale'])
        # Builtin is allowed during non-blocking startup before online refresh
        self.assertIsNone(api2._allowed(dict(kind='builtin')))

    def test_builtin_allowed_when_matching_latest_release(self):
        refs = repo.summarize_refs(repo.parse_refs(advertisement()))
        with patch.object(repo, 'list_refs', return_value=(refs, 'ghproxyorg')), \
             patch.object(app, 'bundled_code_version', return_value='v0.10.0'), \
             patch.object(app, 'builder_version', return_value='1.0.0'), \
             patch.object(app, 'frozen', return_value=True):
            v = self.api.versions(True)
            self.assertTrue(v['builtin']['is_latest'])
            self.assertIsNone(self.api._allowed(dict(kind='builtin')))

    def test_sync_fat32_pat_safety_net(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            z30 = root / 'Z30'
            z30.mkdir()
            (z30 / 'WL.PATCH').write_bytes(b'PATCH_DATA_V2')
            res = dict(ok=True, kind='patch', folder=str(root), files=[str(z30 / 'WL.PATCH')])
            # Non-FAT32 and no existing WL.PAT -> does not create WL.PAT
            with patch.object(app, '_volume_filesystem', return_value='EXFAT'):
                app._sync_fat32_pat(str(root), dict(res))
            self.assertFalse((z30 / 'WL.PAT').exists())
            # FAT32 -> automatically creates identical WL.PAT
            res_fat = dict(res, files=list(res['files']))
            with patch.object(app, '_volume_filesystem', return_value='FAT32'):
                app._sync_fat32_pat(str(root), res_fat)
            self.assertTrue(res_fat['fat32_compat'])
            self.assertEqual((z30 / 'WL.PAT').read_bytes(), b'PATCH_DATA_V2')
            self.assertIn(str(z30 / 'WL.PAT'), res_fat['files'])
            # Existing stale WL.PAT on any FS -> automatically synced on update
            (z30 / 'WL.PATCH').write_bytes(b'PATCH_DATA_V3')
            res_sync = dict(res, files=list(res['files']))
            with patch.object(app, '_volume_filesystem', return_value='NTFS'):
                app._sync_fat32_pat(str(root), res_sync)
            self.assertEqual((z30 / 'WL.PAT').read_bytes(), b'PATCH_DATA_V3')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows NTFS Zone.Identifier only')
    def test_unblock_windows_dlls(self):
        with tempfile.TemporaryDirectory() as tmp:
            dll = Path(tmp) / 'pythonnet' / 'runtime' / 'Python.Runtime.dll'
            dll.parent.mkdir(parents=True)
            dll.write_bytes(b'MZ')
            ads = f'{dll}:Zone.Identifier'
            try:
                with open(ads, 'w', encoding='ascii') as f:
                    f.write('[ZoneTransfer]\r\nZoneId=3\r\n')
            except OSError:
                self.skipTest('Filesystem does not support NTFS alternate data streams')
            app._unblock_windows_dlls(base=tmp)
            self.assertFalse(os.path.exists(ads))


class MacCardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.card = root / 'NIKON Z 30 '
        self.card.mkdir()
        self.path = str(self.card)
        self.mount = Mock(return_value=42)
        self.panel = Mock(return_value=self.card)
        for target in (patch.object(macos, 'VOLUMES', root),
                       patch.object(macos, 'mount_id', self.mount),
                       patch.object(macos, 'choose_directory', self.panel),
                       patch.object(repo, 'user_data_dir', return_value=root),
                       patch.object(app, 'app_folder', return_value=root)):
            target.start()
            self.addCleanup(target.stop)
        with patch.object(sys, 'platform', 'darwin'):
            self.api = app.Api()
        self.worker = self.api._worker = Mock()
        self.worker.call.side_effect = lambda m, args: None if m == '__check_folder__' else dict(ok=True)

    def test_automatic_detection_waits_for_consent_then_preserves_path_for_old_workers(self):
        r = self.api.call('inspect_card', [self.path])
        self.assertEqual(r['key'], 'card_access')
        self.panel.assert_not_called()
        self.worker.call.assert_not_called()
        self.assertTrue(self.api.call('inspect_card', [self.path], True)['ok'])
        for method, args, index in (
                ('folder_state', [self.path], 0),
                ('inspect_card', [self.path, 'src', False], 0),
                ('build', ['loader', 'src', {}, self.path], 3),
                ('build', ['patch', 'src', {}, self.path, True, True], 3),
                ('convert_lut', ['a.cube', self.path, 1], 1),
                ('convert_builtin_lut', ['id', self.path, 2], 1),
                ('save_sound', [self.path, 'root', 'AAA='], 0)):
            self.assertTrue(self.api.call(method, args)['ok'])
            forwarded = self.worker.call.call_args.args[1]
            self.assertEqual(Path(forwarded[index].strip()), self.card)
            self.assertEqual(forwarded[:index] + forwarded[index + 1:], args[:index] + args[index + 1:])
        self.panel.assert_called_once()

    def test_cloud_color_slots_use_the_same_card_access(self):
        r = self.api.call('inspect_np3_slots', [self.path])
        self.assertEqual((r['status'], r['key'], r['np3_slots']), ('access', 'card_access', []))
        self.panel.assert_not_called()
        self.worker.call.assert_not_called()
        self.panel.return_value = None
        r = self.api.call('convert_cloud_np3', ['a.np3', self.path, 1])
        self.assertEqual((r['key'], r['np3_slots']), ('card_cancelled', []))
        self.worker.call.assert_not_called()
        self.panel.return_value = self.card
        for method, args, index in (
                ('convert_cloud_np3', ['a.np3', self.path, 1, 'T', 'auto', '', True, ''], 1),
                ('inspect_np3_slots', [self.path], 0),
                ('delete_cloud_np3_slot', [self.path, 3], 0)):
            self.assertTrue(self.api.call(method, args)['ok'])
            forwarded = self.worker.call.call_args.args[1]
            self.assertEqual(Path(forwarded[index].strip()), self.card)
            self.assertEqual(forwarded[:index] + forwarded[index + 1:], args[:index] + args[index + 1:])
        self.assertEqual(self.panel.call_count, 2)

    def test_cancel_wrong_card_and_disconnection_never_write(self):
        for picked, key in ((None, 'card_cancelled'), (self.card.parent, 'card_wrong')):
            self.panel.return_value = picked
            r = self.api.call('convert_lut', ['a.cube', self.path, 1])
            self.assertEqual((r['status'], r['key']), ('access', key))
        self.panel.return_value = self.card
        self.mount.side_effect = [42, 43, FileNotFoundError()]
        for _ in range(2):
            self.assertEqual(self.api.call('save_sound', [self.path])['key'], 'card_missing')
        self.worker.call.assert_not_called()

    def test_remember_selection_until_unmounted_and_recheck_worker_permissions(self):
        self.api._cards.remember(self.path)
        self.assertTrue(self.api.call('inspect_card', [self.path])['ok'])
        self.api._cards.forget_missing([])
        self.assertEqual(self.api.call('inspect_card', [self.path])['key'], 'card_access')
        self.panel.assert_not_called()
        self.worker.call.reset_mock()
        self.worker.call.side_effect = [errno.EPERM, None, dict(ok=False, detail=f'[Errno {errno.EROFS}] read-only')]
        self.assertEqual(self.api.call('save_sound', [self.path])['key'], 'card_denied')
        self.worker.call.assert_called_once_with('__check_folder__', [self.path, True])
        self.assertEqual(self.api.call('save_sound', [self.path])['key'], 'card_readonly')
        self.assertEqual(self.panel.call_count, 2)

    def test_eject_during_browse_and_read_only_before_build(self):
        self.mount.side_effect = [FileNotFoundError(), FileNotFoundError(), 43, 43]
        self.api._cards.remember(self.path)
        self.assertEqual(self.api.call('inspect_card', [self.path])['key'], 'card_missing')
        self.worker.call.side_effect = [errno.EROFS]
        r = self.api.call('build', ['loader', 'src', {}, self.path])
        self.assertEqual(r['key'], 'card_readonly')
        self.worker.call.assert_called_once_with('__check_folder__', [self.path, True])

    def test_local_paths_and_other_platforms_do_not_prompt(self):
        args = ['patch', 'src', {}, 'output/card']
        self.api.call('build', args)
        self.worker.call.assert_called_once_with('build', args)
        with patch.object(sys, 'platform', 'linux'):
            api = app.Api()
            api._worker = self.worker
            api.call('save_sound', [self.path])
            self.worker.call.assert_called_with('save_sound', [self.path])
        self.panel.assert_not_called()


class AppFolderTests(unittest.TestCase):
    """A packaged program whose own folder cannot be written uses ~/WonderLanternZ30;
    the worker process is started there, so that folder has to exist."""

    def app_folder(self, tmp, writable):
        root = Path(tmp).resolve()             # /var is a link to /private/var on macOS
        executable = root / 'Downloads' / 'WonderLanternZ30' / 'WonderLanternZ30.app' / 'Contents' / 'MacOS' / 'WonderLanternZ30'
        with patch.object(app, 'frozen', return_value=True), \
                patch.object(app.sys, 'platform', 'darwin'), \
                patch.object(app.sys, 'executable', str(executable)), \
                patch.object(Path, 'home', return_value=root), \
                patch.object(app, '_writable', return_value=writable):
            return app.app_folder()

    def test_fallback_folder_is_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self.app_folder(tmp, writable=False)
            self.assertEqual(folder, Path(tmp).resolve() / 'WonderLanternZ30')
            self.assertTrue(folder.is_dir())

    def test_writable_app_folder_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folder = self.app_folder(tmp, writable=True)
            self.assertEqual(folder, root / 'Downloads' / 'WonderLanternZ30')
            self.assertFalse((root / 'WonderLanternZ30').exists())

    def test_home_when_the_fallback_cannot_be_created(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(Path, 'mkdir', side_effect=OSError('read-only')):
            self.assertEqual(self.app_folder(tmp, writable=False), Path(tmp).resolve())


class CaBundleTests(unittest.TestCase):
    """The OpenSSL bundled with the program finds no root certificate on the user's
    computer, so every HTTPS request fails; the system trust store is used instead."""

    def ensure(self, tmp, roots):
        bundle = Path(tmp) / 'cert.pem'
        bundle.write_text('')
        with patch.dict(os.environ) as env, \
                patch.object(app, 'SYSTEM_CA_BUNDLE', str(bundle)), \
                patch.object(app.ssl, 'create_default_context') as context:
            context.return_value.cert_store_stats.return_value = dict(x509=roots, crl=0, x509_ca=roots)
            env.pop('SSL_CERT_FILE', None)
            app._ensure_ca_bundle()
            return os.environ.get('SSL_CERT_FILE')

    def test_system_bundle_when_no_root_is_trusted(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.ensure(tmp, 0), str(Path(tmp) / 'cert.pem'))

    def test_interpreter_certificates_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self.ensure(tmp, 123))

    def test_setting_of_the_user_is_kept(self):
        with patch.dict(os.environ, {'SSL_CERT_FILE': '/custom/ca.pem'}), \
                patch.object(app.ssl, 'create_default_context') as context:
            app._ensure_ca_bundle()
            self.assertEqual(os.environ['SSL_CERT_FILE'], '/custom/ca.pem')
            context.assert_not_called()

    def test_nothing_set_without_a_system_bundle(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ) as env, \
                patch.object(app, 'SYSTEM_CA_BUNDLE', str(Path(tmp) / 'missing.pem')), \
                patch.object(app.ssl, 'create_default_context') as context:
            context.return_value.cert_store_stats.return_value = dict(x509=0, crl=0, x509_ca=0)
            env.pop('SSL_CERT_FILE', None)
            app._ensure_ca_bundle()
            self.assertIsNone(os.environ.get('SSL_CERT_FILE'))

    @unittest.skipUnless(sys.platform == 'darwin' and Path(app.SYSTEM_CA_BUNDLE).is_file(),
                         'needs the macOS system trust store')
    def test_the_setting_takes_effect_after_startup(self):
        """The bundled OpenSSL must honour SSL_CERT_FILE set from inside the program, not only before it starts."""
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ) as env:
            empty = Path(tmp) / 'empty.pem'
            empty.write_text('')
            env['SSL_CERT_FILE'] = str(empty)
            self.assertEqual(ssl.create_default_context().cert_store_stats()['x509_ca'], 0)
            env['SSL_CERT_FILE'] = app.SYSTEM_CA_BUNDLE
            self.assertGreater(ssl.create_default_context().cert_store_stats()['x509_ca'], 0)


class WorkerTests(unittest.TestCase):
    def test_fit_args_drops_what_older_versions_do_not_take(self):
        def build(mode, source, states, output):
            return mode
        self.assertEqual(worker.fit_args(build, [1, 2, 3, 4, 5, 6]), [1, 2, 3, 4])
        self.assertEqual(worker.fit_args(lambda *a: a, [1, 2]), [1, 2])
        self.assertTrue(set(worker.METHODS) <= {n for n in dir(gui.Api) if not n.startswith('_')})
        self.assertLessEqual(gui.MIN_BUILDER, PROTOCOL)

    def test_worker_process_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(repo, 'user_data_dir', return_value=Path(tmp)):
            w = app.Worker(app.bundled_src(), 'v9.9.9', Path(tmp))
            try:
                self.assertEqual(set(w.info['methods']), set(worker.METHODS))
                self.assertEqual(Path(w.info['package']), Path(app.bundled_src()) / 'z30_extensions')
                r = w.call('resolve', [{'full': True}])
                self.assertTrue(r['ok'] and r['features'])
                self.assertEqual(w.call('initial')['version'], 'v9.9.9')
                self.assertIsNone(w.call('__check_folder__', [tmp, sys.platform == 'darwin']))
                self.assertEqual(w.call('__check_folder__', [str(Path(tmp) / 'absent'), False]), errno.ENOENT)
                self.assertEqual(w.call('build', ['patch', 'missing.bin', {'full': True}, tmp, False, False, [], 'x'])['key'],
                                 'need_source')
                with self.assertRaises(app.WorkerError):
                    w.call('open_url', ['https://example.com'])
            finally:
                w.close()
            self.assertFalse(w.alive())


class PageTests(unittest.TestCase):
    def test_every_text_key_exists_in_both_languages(self):
        page = (Path(app.__file__).with_name('page.html')).read_text(encoding='utf-8')
        def keys(block):
            return set(re.findall(r"(\w+): ['\[]", block))
        zh = keys(page.split('  zh: {')[1].split('\n  en: {')[0])
        en = keys(page.split('\n  en: {')[1].split('\n};')[0])
        self.assertGreater(len(zh), 100)
        self.assertEqual(zh, en)
        used = {k for k in re.findall(r"""\btl?\('(\w+)'""", page) if not k.endswith('_')}
        used |= set(re.findall(r'data-t="(\w+)"', page))
        self.assertEqual(sorted(used - zh), [])
        for key in set(re.findall(r"key: '(\w+)'", page)) | {'need_source', 'kit_exists', 'loader_mismatch', 'lut_failed',
                                                              'sound_exists', 'busy', 'half_resident', 'need_preset'}:
            self.assertIn(key, zh)

    def test_cloud_color_tab_keeps_volume_names_and_asks_for_access(self):
        page = (Path(app.__file__).with_name('page.html')).read_text(encoding='utf-8')
        self.assertNotIn("$('np3Out').value.trim()", page)
        self.assertIn('<div id="np3Access"></div>', page)
        self.assertIn("callApi('inspect_np3_slots', [folder], requestAccess)", page)
        self.assertIn('go.disabled = np3Busy || !!np3Access', page)

    def test_fake_data_only_on_request(self):
        """A slow WebView2 start must not drop the real window onto the canned preview data."""
        page = (Path(app.__file__).with_name('page.html')).read_text(encoding='utf-8')
        boot = page.split("window.addEventListener('pywebviewready'")[1].split('function mockApi')[0]
        self.assertIn('start(mockApi())', boot)
        self.assertNotIn('setTimeout', boot)
        self.assertIn('/mock/.test(location.hash', boot)


class EffectPreviewTests(unittest.TestCase):
    def test_builtin_cube_and_np3_grids(self):
        import base64
        import numpy as np
        from tests.test_cloud_np3_builder import make_np3
        from z30_extensions.host import builtin_luts, photo_lut
        backend = gui.Api()
        text = builtin_luts.read_preset_cube_text('fuji-nc')
        size, rows = photo_lut.parse_cube_text(text)
        want = np.clip(np.asarray(rows), 0, 1).reshape(-1) * 255
        with tempfile.TemporaryDirectory() as folder:
            cube, recipe, bad = (Path(folder) / n for n in ('a.cube', 'a.NP3', 'b.NP3'))
            cube.write_text(text, encoding='utf-8')
            recipe.write_bytes(make_np3())
            bad.write_bytes(make_np3(base_id=0x01))
            for args in (('builtin', 'fuji-nc'), ('file', str(cube))):
                r = backend.preview_lut(*args)
                self.assertTrue(r['ok'], r)
                grid = np.frombuffer(base64.b64decode(r['grid_b64']), np.uint8)
                self.assertEqual((r['size'], grid.size), (size, size ** 3 * 3))
                self.assertLessEqual(np.abs(grid - want).max(), 0.51)
            r = backend.preview_lut('file', str(recipe))
            self.assertTrue(r['ok'], r)
            grid = np.frombuffer(base64.b64decode(r['grid_b64']), np.uint8).reshape(33, 33, 33, 3)
            # Red fastest: the red end of the first axis row is redder than its blue.
            self.assertGreater(int(grid[0, 0, 32, 0]), int(grid[0, 0, 32, 2]) + 50)
            self.assertGreater(int(grid[32, 0, 0, 2]), int(grid[32, 0, 0, 0]) + 50)
            self.assertFalse(backend.preview_lut('file', str(bad))['ok'])
        self.assertFalse(backend.preview_lut('builtin', 'nope')['ok'])
        self.assertFalse(backend.preview_lut('file', '')['ok'])

    def test_sample_photos_are_bundled(self):
        found = app.Api.sample_images(None)
        self.assertEqual([s['id'] for s in found], list(app.SAMPLES))
        self.assertTrue(all(s['url'].startswith('data:image/jpeg;base64,/9j/') for s in found))


class Issue81LutMultiSlotTests(unittest.TestCase):
    """Regression tests for Issue #81: multi-LUT writes start at the first free slot."""

    def _extract_js_function(self, page, name):
        start = page.index('function ' + name + '(')
        brace = page.index('{', start)
        depth = 0
        for i in range(brace, len(page)):
            if page[i] == '{':
                depth += 1
            elif page[i] == '}':
                depth -= 1
                if depth == 0:
                    return page[start:i + 1]
        self.fail('unbalanced braces in function ' + name)

    def test_lut_multi_slot_starts_from_selected_or_next_free(self):
        import shutil
        import subprocess

        page = (Path(app.__file__).with_name('page.html')).read_text(encoding='utf-8')
        for needed in ('firstFreeLutSlot', 'lutSlotAuto', 'lut_slot_range', 'lut_will_overwrite'):
            self.assertIn(needed, page)
        for buggy in ('multi ? i + 1 : lutSlot', 'multi ? 1 : lutSlot', 'lutItems().length <= 1'):
            self.assertNotIn(buggy, page)
        self.assertIn('const it = items[i], slot = lutSlot + i;', page)
        self.assertIn('lutSlot + items.length - 1 > LUT_SLOTS', page)
        self.assertIn('go.disabled = lutBusy || !!lutAccess || !items.length || !out || overflow;', page)

        zh = page.split('  zh: {')[1].split('\n  en: {')[0]
        en = page.split('\n  en: {')[1].split('\n};')[0]
        for block in (zh, en):
            self.assertIn("lut_slot_range:", block)
            self.assertIn("lut_will_overwrite:", block)
        self.assertIn('从 {slot} 起依次写入', zh)
        self.assertIn('writing from {slot}', en)

        script_match = re.search(r'<script>(.*)</script>', page, re.S)
        self.assertIsNotNone(script_match)
        script = script_match.group(1)
        self.assertEqual(script.count('{'), script.count('}'))
        for name in ('firstFreeLutSlot', 'renderLut', 'runLut'):
            fn = self._extract_js_function(page, name)
            self.assertEqual(fn.count('{'), fn.count('}'))

        node = shutil.which('node')
        if not node:
            return

        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / 'page_script.js'
            js_path.write_text(script, encoding='utf-8')
            chk = subprocess.run([node, '--check', str(js_path)], capture_output=True, text=True, timeout=30)
            self.assertEqual(chk.returncode, 0, chk.stderr)

            harness_path = Path(tmp) / 'lut_harness.js'
            harness_path.write_text(r'''
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const page = fs.readFileSync(process.argv[2], 'utf8');
function extractFunction(name) {
  let start = page.indexOf('function ' + name + '(');
  if (start < 0) throw new Error('missing function ' + name);
  if (page.slice(start - 6, start) === 'async ') start -= 6;
  const brace = page.indexOf('{', start);
  let depth = 0;
  for (let i = brace; i < page.length; i++) {
    if (page[i] === '{') depth++;
    else if (page[i] === '}') { depth--; if (depth === 0) return page.slice(start, i + 1); }
  }
  throw new Error('unbalanced function ' + name);
}

const ctx = {
  LUT_SLOTS: 16,
  lutSlot: 1,
  lutSlotAuto: true,
  lutSlotsInfo: [],
  lutBusy: false,
  lutCancel: false,
  lutProg: null,
  lutResult: null,
  lutPicked: [],
  builtinLuts: [],
  lutMode: 'builtin',
  cubeInfo: null,
  $: () => ({ value: 'E:\\WL' }),
  pad2: n => String(n).padStart(2, '0'),
  t: (k, v) => k === 'lut_slot_range' ? 'lut_slot_range' : k,
  msg: r => (r && r.error) || 'error',
  lutName: p => p.name || p.id || 'lut',
  renderLut: () => {},
  lutItems: () => [],
  call: async () => ({ ok: false }),
  console,
  S: { info: {} },
  lutAccess: null,
  outputPath: v => v.trim(),
};
vm.createContext(ctx);
vm.runInContext(
  extractFunction('firstFreeLutSlot') + '\n' + extractFunction('runLut') +
  '\nthis.firstFreeLutSlot = firstFreeLutSlot; this.runLut = runLut;',
  ctx
);

(async () => {
  const occupied = [1, 2, 3, 4].map(slot => ({ slot, exists: true }));
  assert.strictEqual(ctx.firstFreeLutSlot(occupied), 5);
  assert.strictEqual(ctx.firstFreeLutSlot(null), 1);

  let converted = [];
  ctx.$ = id => id === 'lutOut' ? { value: 'E:\\WL' } : { value: '' };
  ctx.lutItems = () => [{ id: 'a', title: 'A' }, { id: 'b', title: 'B' }, { id: 'c', title: 'C' }];
  ctx.call = async (method, id, folder, slot, title) => {
    converted.push(slot);
    const next = ctx.lutSlotsInfo.filter(x => x.slot !== slot)
      .concat([{ slot, exists: true, title: title || 'YF4' }])
      .sort((a, b) => a.slot - b.slot);
    return { ok: true, title: title || 'YF4', lut_slots: next };
  };

  ctx.lutSlotsInfo = occupied.map(x => ({ ...x }));
  ctx.lutSlot = ctx.firstFreeLutSlot(ctx.lutSlotsInfo);
  ctx.lutSlotAuto = true;
  ctx.lutBusy = false;
  ctx.lutResult = null;
  converted = [];
  await ctx.runLut();
  assert.deepStrictEqual(converted, [5, 6, 7]);
  assert.strictEqual(ctx.lutSlot, 8);
  assert.strictEqual(ctx.lutSlotAuto, true);

  ctx.lutSlotsInfo = occupied.map(x => ({ ...x }));
  ctx.lutSlot = 3;
  ctx.lutSlotAuto = false;
  ctx.lutBusy = false;
  ctx.lutResult = null;
  converted = [];
  await ctx.runLut();
  assert.deepStrictEqual(converted, [3, 4, 5]);

  ctx.lutSlotsInfo = occupied.map(x => ({ ...x }));
  ctx.lutSlot = 15;
  ctx.lutSlotAuto = false;
  ctx.lutBusy = false;
  ctx.lutResult = null;
  converted = [];
  await ctx.runLut();
  assert.deepStrictEqual(converted, []);
  assert.ok(ctx.lutResult && ctx.lutResult.errors.includes('lut_slot_range'));

  ctx.lutSlotsInfo = occupied.map(x => ({ ...x }));
  ctx.lutSlot = 14;
  ctx.lutBusy = false;
  ctx.lutResult = null;
  converted = [];
  await ctx.runLut();
  assert.deepStrictEqual(converted, [14, 15, 16]);
})().catch(e => { console.error(e); process.exit(1); });
''', encoding='utf-8')
            run = subprocess.run([node, str(harness_path), str(Path(app.__file__).with_name('page.html'))],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == '__main__':
    unittest.main()
