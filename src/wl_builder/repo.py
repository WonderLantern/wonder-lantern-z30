# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Versions of the firmware code in the GitHub repository, fetched without git.

Tags and branches come from git's smart-HTTP ref advertisement
(<repo>.git/info/refs?service=git-upload-pack), which every GitHub proxy in
MIRRORS passes through; a version's code is GitHub's archive zip of one commit.
Downloaded trees are kept under user_data_dir()/sources/<commit>/.
"""
import http.client
import json
import os
import re
import xml.etree.ElementTree as ET
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = 'WonderLantern/wonder-lantern-z30'
GITHUB = f'https://github.com/{REPO}'
API = f'https://api.github.com/repos/{REPO}'

# Prefixes put in front of a https://github.com/... URL. 'auto' uses the fastest one (SpeedTest);
# this order only decides between sources without a result.
MIRRORS = (
    dict(id='ghproxyorg', name='gh-proxy.org', prefix='https://gh-proxy.org/', cn=True),
    dict(id='ghproxyhk', name='hk.gh-proxy.org (香港)', prefix='https://hk.gh-proxy.org/', cn=True),
    dict(id='ghproxyeo', name='edgeone.gh-proxy.org (EdgeOne)', prefix='https://edgeone.gh-proxy.org/', cn=True),
    dict(id='ghproxycdn', name='cdn.gh-proxy.org (CDN)', prefix='https://cdn.gh-proxy.org/', cn=True),
    dict(id='ghfast', name='ghfast.top', prefix='https://ghfast.top/', cn=True),
    dict(id='ghproxy', name='gh-proxy.com', prefix='https://gh-proxy.com/', cn=True),
    dict(id='tvv', name='tvv.tw', prefix='https://tvv.tw/', cn=True),
    dict(id='ghproxynet', name='ghproxy.net', prefix='https://ghproxy.net/', cn=True),
    dict(id='direct', name='GitHub', prefix='', cn=False),
)
MIRROR_IDS = ('auto', 'custom') + tuple(m['id'] for m in MIRRORS)
USER_AGENT = 'WonderLanternZ30-Builder'
RELEASE_TAG = re.compile(r'^v(\d+)\.(\d+)(?:\.(\d+))?$')
# The builder has its own version line, released as builder-vX.Y.Z (wl_builder.VERSION);
# vX.Y.Z tags are the firmware code (WL.PATCH) only. A suffix (builder-v1.1.0-rc1) is a test.
BUILDER_TAG = re.compile(r'^(?:builder-v)?(\d+)\.(\d+)\.(\d+)$')
SHA = re.compile(r'^[0-9a-f]{40}$')
SOURCE_MARK = '.wl-source.json'
REFS_CACHE_FILE = 'refs_cache.json'
REFS_CACHE_TTL = 1800                   # seconds before background auto-refresh checks GitHub again
VERSION_FILE = 'build_version.txt'      # z30_extensions.card.VERSION_FILE
KEEP_SOURCES = 4


def user_data_dir():
    """Per-user folder shared with z30_extensions.gui.user_config_file()."""
    if sys.platform == 'win32':
        base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or (Path.home() / '.config'))
    return base / 'WonderLanternZ30'


def sources_dir():
    return user_data_dir() / 'sources'


# ---------------------------------------------------------------- mirrors

def normalize_prefix(prefix):
    """A custom mirror prefix ends with '/' and is http(s); '' when unusable."""
    prefix = (prefix or '').strip()
    if not prefix.startswith(('https://', 'http://')):
        return ''
    return prefix if prefix.endswith('/') else prefix + '/'


def candidates(mirror='auto', custom='', chinese=True, speeds=None):
    """[(mirror id, prefix)] to try, best first.

    SPEEDS ({mirror id: seconds, or None when it failed}, SpeedTest.results()) orders 'auto':
    fastest first, then the ones without a result yet, then the ones that failed."""
    by_id = {m['id']: m['prefix'] for m in MIRRORS}
    if mirror == 'custom':
        prefix = normalize_prefix(custom)
        order = [('custom', prefix)] if prefix else []
        return order + [('direct', '')]
    if mirror in by_id:
        order = [(mirror, by_id[mirror])]
        return order + [(m, p) for m, p in by_id.items() if m != mirror]
    ids = [m['id'] for m in MIRRORS if m['cn']] + ['direct']
    if not chinese:
        ids = ['direct'] + [i for i in ids if i != 'direct']
    if speeds:
        def rank(mid):
            seconds = speeds.get(mid, -1)
            return (2, 0) if seconds is None else (1, 0) if seconds < 0 else (0, seconds)
        ids.sort(key=rank)
    return [(i, by_id[i]) for i in ids]


def _open(url, timeout):
    req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def fetch(url, mirrors, timeout=8, validate=None):
    """GET URL (a https://github.com/... or api.github.com URL) through the first mirror that answers.

    When VALIDATE is given, validate(bytes) must return truthy (or not raise ValueError) for the
    response to be accepted; otherwise the next mirror is tried (guards against HTTP 200 HTML
    error/parking pages from broken proxies).
    Returns (bytes, mirror id); raises OSError listing every failure."""
    errors = []
    for mid, prefix in mirrors:
        try:
            with _open(prefix + url, timeout) as resp:
                data = resp.read()
            if validate is not None and not validate(data):
                raise ValueError('invalid response payload')
            return data, mid
        except (urllib.error.URLError, OSError, ValueError) as error:
            errors.append(f'{mid}: {getattr(error, "reason", error)}')
    raise OSError('; '.join(errors) or 'no mirror')


# ---------------------------------------------------------------- speed test

PROBE_URL = f'{GITHUB}/archive/refs/heads/main.zip'    # the same kind of file download() fetches
PROBE_BYTES = 256 * 1024
PROBE_TIMEOUT = 8                       # seconds; a slower source counts as failed
SPEED_TTL = 600                         # seconds a finished test is used before testing again


def probe(prefix):
    """Seconds to get the first PROBE_BYTES of a code archive through PREFIX, None if it fails."""
    start = time.monotonic()
    got = b''
    try:
        with _open(prefix + PROBE_URL, PROBE_TIMEOUT) as resp:
            while len(got) < PROBE_BYTES:
                chunk = resp.read(1 << 14)
                if not chunk:
                    break
                got += chunk
                if not got.startswith(b'PK'[:len(got)]) or time.monotonic() - start > PROBE_TIMEOUT:
                    return None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return time.monotonic() - start if got.startswith(b'PK') else None


class SpeedTest:
    """Probes every source at the same time.

    The first one to finish is the fastest, so results() returns then; the others keep
    filling in the order of the fallbacks."""

    def __init__(self):
        self._cond = threading.Condition()
        self._results = {}
        self._started = None
        self._run = 0

    def _done(self):
        return len(self._results) == len(MIRRORS)

    def start(self):
        """Begin a test unless one is running or its result is recent (and found a source)."""
        with self._cond:
            if self._started is not None:
                if not self._done():
                    return
                if any(s is not None for s in self._results.values()) and time.monotonic() - self._started < SPEED_TTL:
                    return
            self._results, self._started = {}, time.monotonic()
            self._run += 1
            for m in MIRRORS:
                threading.Thread(target=self._probe, args=(self._run, m['id'], m['prefix']), daemon=True).start()

    def _probe(self, run, mid, prefix):
        seconds = None
        try:
            seconds = probe(prefix)
        finally:
            with self._cond:
                if run == self._run:
                    self._results[mid] = seconds
                    self._cond.notify_all()

    def results(self, everything=False):
        """{mirror id: seconds or None}, once the fastest source (or EVERYTHING) is in."""
        self.start()
        with self._cond:
            self._cond.wait_for(lambda: self._done() or (
                not everything and any(s is not None for s in self._results.values())), PROBE_TIMEOUT * 2)
            return dict(self._results)


# ---------------------------------------------------------------- refs

def parse_refs(data):
    """{ref name: commit} from a git-upload-pack ref advertisement; tags are peeled."""
    refs, peeled, pos = {}, {}, 0
    while pos + 4 <= len(data):
        try:
            size = int(data[pos:pos + 4], 16)
        except ValueError:
            break
        if size == 0:
            pos += 4
            continue
        line = data[pos + 4:pos + size].split(b'\0')[0].decode('utf-8', 'replace').rstrip('\n')
        pos += size
        if line.startswith('#'):
            continue
        sha, _, name = line.partition(' ')
        if not SHA.match(sha) or not name:
            continue
        if name.endswith('^{}'):
            peeled[name[:-3]] = sha
        else:
            refs[name] = sha
    refs.update(peeled)            # an annotated tag points at the tag object; use its commit
    return refs


def release_key(tag):
    m = RELEASE_TAG.match(tag or '')
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def builder_key(version):
    """(X, Y, Z) of a builder release tag builder-vX.Y.Z or of a builder version X.Y.Z, else None."""
    m = BUILDER_TAG.match(version or '')
    return tuple(int(g) for g in m.groups()) if m else None


def is_builder_tag(tag):
    return bool(tag and tag.startswith('builder-v'))


def summarize_refs(refs):
    """Releases (vX.Y[.Z] tags, newest first), other tags and branches from parse_refs().

    Builder release tags (builder-v*) are not firmware code and are left out."""
    releases, tags, branches = [], [], []
    for name, sha in refs.items():
        if name.startswith('refs/tags/'):
            tag = name[len('refs/tags/'):]
            if is_builder_tag(tag):
                continue
            (releases if release_key(tag) else tags).append(dict(name=tag, sha=sha))
        elif name.startswith('refs/heads/'):
            branches.append(dict(name=name[len('refs/heads/'):], sha=sha))
    releases.sort(key=lambda r: release_key(r['name']), reverse=True)
    tags.sort(key=lambda r: r['name'], reverse=True)
    branches.sort(key=lambda r: (r['name'] != 'main', r['name']))
    return dict(releases=releases, tags=tags, branches=branches)


def _valid_refs_payload(data):
    return bool(data and parse_refs(data))


def list_refs(mirrors, timeout=6):
    data, used = fetch(f'{GITHUB}.git/info/refs?service=git-upload-pack', mirrors, timeout,
                       validate=_valid_refs_payload)
    return summarize_refs(parse_refs(data)), used


# ---------------------------------------------------------------- builder releases

ATOM = '{http://www.w3.org/2005/Atom}'


def parse_release_feed(data):
    """Tag names of the published releases in GitHub's releases.atom, newest first.

    The feed lists published releases only (no drafts, no bare tags); each entry's id ends
    in its tag name."""
    root = ET.fromstring(data)
    if root.tag != f'{ATOM}feed':
        raise ValueError('not an Atom feed')
    return [entry.findtext(f'{ATOM}id', '').rsplit('/', 1)[-1] for entry in root.iter(f'{ATOM}entry')]


def _valid_feed(data):
    try:
        parse_release_feed(data)
    except (ET.ParseError, ValueError):
        return False
    return True


def _valid_release_list(data):
    try:
        return isinstance(json.loads(data.decode('utf-8')), list)
    except ValueError:
        return False


def latest_builder_release(mirrors, timeout=8):
    """(tag, mirror id) of the newest published builder release (builder-vX.Y.Z), tag '' if none.

    Only GitHub Releases count, never a tag alone. The Atom feed comes through every mirror
    without an API rate limit but holds only the 10 newest releases; when it has no builder
    release, the Releases API (drafts and pre-releases skipped) is asked instead."""
    def newest(tags):
        found = [t for t in tags if is_builder_tag(t) and builder_key(t)]
        return max(found, key=builder_key) if found else ''

    errors = []
    try:
        data, used = fetch(f'{GITHUB}/releases.atom', mirrors, timeout, validate=_valid_feed)
        tag = newest(parse_release_feed(data))
        if tag:
            return tag, used
    except OSError as error:
        errors.append(str(error))
    try:
        data, used = fetch(f'{API}/releases?per_page=100', mirrors, timeout, validate=_valid_release_list)
    except OSError as error:
        if errors:
            raise OSError('; '.join(errors + [str(error)])) from error
        raise
    published = [r.get('tag_name') or '' for r in json.loads(data.decode('utf-8'))
                 if isinstance(r, dict) and not r.get('draft') and not r.get('prerelease')]
    return newest(published), used


def load_refs_cache():
    """Return {refs, mirror, fetched} from disk, or None when absent/invalid."""
    path = user_data_dir() / REFS_CACHE_FILE
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    refs = data.get('refs') if isinstance(data, dict) else None
    if not isinstance(refs, dict) or not all(isinstance(refs.get(k), list) for k in ('releases', 'tags', 'branches')):
        return None
    return dict(refs=refs, mirror=str(data.get('mirror') or ''), fetched=float(data.get('fetched') or 0))


def save_refs_cache(refs, mirror=''):
    """Persist the last successful summarize_refs() result so startups do not block on network."""
    path = user_data_dir() / REFS_CACHE_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(dict(refs=refs, mirror=mirror or '', fetched=time.time()), ensure_ascii=False)
        path.write_text(payload, encoding='utf-8')
    except OSError:
        pass


def _valid_json_list(data):
    parsed = json.loads(data.decode('utf-8'))
    return isinstance(parsed, list)


def recent_commits(mirrors, branch='main', count=30, timeout=8):
    """[{sha, title, date}] from the GitHub API (advanced mode only; may be rate limited)."""
    from urllib.parse import quote
    url = f'{API}/commits?sha={quote(branch, safe="")}&per_page={int(count)}'
    data, used = fetch(url, mirrors, timeout, validate=_valid_json_list)
    out = []
    for item in json.loads(data.decode('utf-8')):
        commit = item.get('commit') or {}
        out.append(dict(sha=item.get('sha', ''),
                        title=(commit.get('message') or '').split('\n')[0][:120],
                        date=((commit.get('committer') or {}).get('date') or '')[:10]))
    return [c for c in out if SHA.match(c['sha'])], used


# ---------------------------------------------------------------- cached sources

def source_root(sha):
    return sources_dir() / sha


def cached(sha):
    """The src/ folder of a downloaded commit, or None."""
    root = source_root(sha)
    if (root / SOURCE_MARK).is_file() and (root / 'src' / 'z30_extensions' / 'gui.py').is_file():
        return root / 'src'
    return None


def list_cached():
    """[{sha, label, ref, fetched}] of downloaded commits, newest download first."""
    out = []
    folder = sources_dir()
    if not folder.is_dir():
        return out
    for root in folder.iterdir():
        try:
            mark = json.loads((root / SOURCE_MARK).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if SHA.match(mark.get('sha', '')) and cached(mark['sha']):
            out.append(mark)
    out.sort(key=lambda m: m.get('fetched', 0), reverse=True)
    return out


def prune(keep_shas=(), keep=KEEP_SOURCES):
    """Delete all but the KEEP most recent downloads (always keeping KEEP_SHAS) and stray temp folders."""
    folder = sources_dir()
    if not folder.is_dir():
        return
    marks = list_cached()
    keep_set = set(keep_shas) | {m['sha'] for m in marks[:keep]}
    known = {m['sha'] for m in marks}
    for root in folder.iterdir():
        stale_tmp = root.name.startswith('.tmp-') and time.time() - root.stat().st_mtime > 3600
        if (root.name in known and root.name not in keep_set) or stale_tmp:
            shutil.rmtree(root, ignore_errors=True)


def _extract(zip_path, dest, sha):
    """Unpack src/ (and the licence files) of GitHub's archive zip into DEST, refusing odd paths."""
    with zipfile.ZipFile(zip_path) as archive:
        comment = archive.comment.decode('ascii', 'replace').strip()
        if comment and SHA.match(comment) and comment != sha:
            raise ValueError(f'Downloaded archive is commit {comment[:10]}, expected {sha[:10]}')
        names = archive.namelist()
        top = names[0].split('/')[0] + '/' if names else ''
        wanted = ('src/', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'licenses/', 'pyproject.toml')
        count = 0
        for info in archive.infolist():
            if not info.filename.startswith(top):
                continue
            rel = info.filename[len(top):]
            if not rel or not rel.startswith(wanted):
                continue
            parts = Path(rel).parts
            if '..' in parts or Path(rel).is_absolute() or ':' in rel:
                raise ValueError(f'Unsafe path in archive: {rel}')
            target = dest / rel
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, open(target, 'wb') as out:
                shutil.copyfileobj(src, out)
            count += 1
    if not (dest / 'src' / 'z30_extensions' / 'gui.py').is_file():
        raise ValueError('This commit has no builder code (src/z30_extensions/gui.py)')
    return count


def download(sha, label, mirrors, progress=None, cancelled=None, timeout=20):
    """Download and unpack commit SHA; returns (src folder, mirror id). LABEL is stamped
    on the card status page (e.g. v0.7.0 or a short commit)."""
    if not SHA.match(sha or ''):
        raise ValueError(f'Not a commit: {sha!r}')
    have = cached(sha)
    if have:
        return have, 'cache'
    folder = sources_dir()
    folder.mkdir(parents=True, exist_ok=True)
    url = f'{GITHUB}/archive/{sha}.zip'
    errors = []
    for mid, prefix in mirrors:
        tmp = Path(tempfile.mkdtemp(prefix='.tmp-', dir=folder))
        try:
            zip_path = tmp / 'source.zip'
            with _open(prefix + url, timeout) as resp, open(zip_path, 'wb') as out:
                total = int(resp.headers.get('Content-Length') or 0)
                done = 0
                while True:
                    if cancelled and cancelled():
                        raise InterruptedError('cancelled')
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total, mid)
            unpacked = tmp / 'tree'
            _extract(zip_path, unpacked, sha)
            stamp = re.sub(r'[^0-9A-Za-z.+_-]', '', label or sha[:7])[:16] or sha[:7]
            (unpacked / 'src' / 'z30_extensions' / VERSION_FILE).write_text(stamp + '\n', encoding='utf-8')
            (unpacked / SOURCE_MARK).write_text(json.dumps(dict(
                sha=sha, label=stamp, fetched=time.time(), mirror=mid)), encoding='utf-8')
            final = source_root(sha)
            if final.exists():
                shutil.rmtree(final, ignore_errors=True)
            os.replace(unpacked, final)
            return final / 'src', mid
        except InterruptedError:
            raise
        except (urllib.error.URLError, OSError, ValueError, zipfile.BadZipFile) as error:
            errors.append(f'{mid}: {getattr(error, "reason", error)}')
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    raise OSError('; '.join(errors) or 'no mirror')
