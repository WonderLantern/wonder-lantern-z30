# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Resumable range downloads for the local Windows training run."""

import concurrent.futures
import time
from wlan_fetch import get, MIRRORS
import zipfile
import tarfile
import v2_data as data

SIZES = {
    'cub.tgz': 1150585339,
    'nabirds.tgz': 9884285075,
    'annotations_trainval2017.zip': 252907541,
    'train2017.zip': 19336861798,
}


def fetch(name, urls, kind):
    dest = data.ROOT / name
    if dest.exists():
        return dest
    temp = dest.with_suffix('.partial')
    total = SIZES[name]
    block = 4 * 1024**2
    url = MIRRORS.get(name, urls[0])
    print('WLAN', name, url, flush=True)
    if temp.exists() and temp.stat().st_size:
        n = temp.stat().st_size
        with temp.open('rb') as f:
            for at in (0, max(0, n - 65536)):
                f.seek(at)
                b = f.read(65536)
                if get(url, at, at + len(b) - 1, total) != b:
                    raise ValueError('resume mismatch')

    def read(start):
        end = min(total, start + block) - 1
        for i in range(12):
            try:
                return get(url, start, end, total)
            except Exception as exc:
                print(name, start, 'retry', i, str(exc)[:120], flush=True)
                if i == 11:
                    raise
                time.sleep(min(30, 2 + i * 3))

    with temp.open('ab+') as f, concurrent.futures.ThreadPoolExecutor(6) as pool:
        pos = f.tell()
        while pos < total:
            for buf in pool.map(read, range(pos, min(total, pos + 24 * block), block)):
                f.write(buf)
                pos += len(buf)
                print(name, pos, total, flush=True)
            f.flush()
    if not (zipfile.is_zipfile(temp) if kind == 'zip' else tarfile.is_tarfile(temp)):
        raise ValueError(name)
    temp.replace(dest)
    return dest


if __name__ == '__main__':
    import train_bird_v2

    data.fetch = fetch
    train_bird_v2.main()
    import usb_v2_check

    usb_v2_check.main()
