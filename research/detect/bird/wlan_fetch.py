# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Direct HTTPS over a Windows physical adapter, including redirects."""

import http.client
import json
import socket
import subprocess
import urllib.parse
import functools
import concurrent.futures

IP = subprocess.check_output(
    [
        'powershell.exe',
        '-NoProfile',
        '-Command',
        '(Get-NetIPAddress -InterfaceAlias WLAN -AddressFamily IPv4 | Select-Object -First 1).IPAddress',
    ],
    text=True,
).strip()
socket.inet_aton(IP)


class Direct(http.client.HTTPSConnection):
    def connect(self):
        addr = '223.5.5.5' if self.host == 'dns.alidns.com' else resolve(self.host)
        sock = socket.create_connection((addr, 443), self.timeout, (IP, 0))
        if sock.getsockname()[0] != IP or addr.startswith(('198.18.', '198.19.')):
            sock.close()
            raise ValueError('unexpected route')
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


@functools.lru_cache(64)
def resolve(host):
    c = Direct('dns.alidns.com', timeout=10)
    c.request('GET', '/resolve?name=' + host + '&type=A')
    a = json.loads(c.getresponse().read())
    c.close()
    return next(r['data'] for r in a['Answer'] if r['type'] == 1)


def get(url, start, end, total):
    for i in range(7):
        u = urllib.parse.urlsplit(url)
        if u.scheme != 'https':
            raise ValueError('HTTPS required')
        c = Direct(u.hostname, timeout=25)
        try:
            c.request(
                'GET',
                u.path + ('?' + u.query if u.query else ''),
                headers={'Range': f'bytes={start}-{end}', 'User-Agent': 'curl/8.14.1'},
            )
            r = c.getresponse()
            if r.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, r.getheader('Location'))
                continue
            if r.status != 206 or r.getheader('Content-Range') != f'bytes {start}-{end}/{total}':
                raise ValueError((u.hostname, r.status, r.getheader('Content-Range')))
            buf = r.read()
            if len(buf) != end - start + 1:
                raise ValueError('short')
            return buf
        finally:
            c.close()
    raise ValueError('redirect loop')


MIRRORS = {
    'nabirds.tgz': 'https://hf-mirror.com/datasets/XiN0919/FGVC/resolve/main/nabirds.tar.gz',
    'train2017.zip': 'https://hf-mirror.com/datasets/pcuenq/coco-2017-mirror/resolve/main/train2017.zip',
}
if __name__ == '__main__':
    import time
    from local_v2 import SIZES

    def check(pair):
        name, url = pair
        t = time.time()
        try:
            b = get(url, 0, 1048575, SIZES[name])
            print(name, url.split('/')[2], len(b), round(time.time() - t, 2), flush=True)
        except Exception as e:
            print(name, url.split('/')[2], e, flush=True)

    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        list(
            pool.map(
                check,
                [
                    *MIRRORS.items(),
                    ('nabirds.tgz', MIRRORS['nabirds.tgz'].replace('hf-mirror.com', 'huggingface.co')),
                    ('train2017.zip', 'https://s3.amazonaws.com/images.cocodataset.org/zips/train2017.zip'),
                    (
                        'annotations_trainval2017.zip',
                        'https://s3.amazonaws.com/images.cocodataset.org/annotations/annotations_trainval2017.zip',
                    ),
                ],
            )
        )
