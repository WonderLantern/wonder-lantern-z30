# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Download WIDER FACE (train and validation images, boxes; 1.8 GB) from CUHK's Hugging Face page.

  python research/detect/face/download.py

The dataset has its own terms, meant for research: http://shuoyang1213.me/WIDERFACE/. Files are
checked against their published SHA-256 and unpacked under research/detect/face/data (not in git).
"""
import hashlib
import subprocess
import zipfile
from pathlib import Path

DATA = Path(__file__).resolve().parent / 'data'
URL = 'https://huggingface.co/datasets/CUHK-CSE/wider_face/resolve/main/data/'
FILES = {'wider_face_split.zip': 'c7561e4f5e7a118c249e0a5c5c902b0de90bbf120d7da9fa28d99041f68a8a5c',
         'WIDER_val.zip': 'f9efbd09f28c5d2d884be8c0eaef3967158c866a593fc36ab0413e4b2a58a17a',
         'WIDER_train.zip': 'e23b76129c825cafae8be944f65310b2e1ba1c76885afe732f179c41e5ed6d59'}


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    for name, want in FILES.items():
        path = DATA / name
        subprocess.run(['curl', '-fL', '-sS', '--retry', '5', '-C', '-', '-o', str(path), URL + name], check=True)
        with path.open('rb') as f:
            got = hashlib.file_digest(f, 'sha256').hexdigest()
        if got != want:
            raise SystemExit(f'{name}: SHA-256 {got}, expected {want}; delete it and try again')
        with zipfile.ZipFile(path) as z:
            root = DATA.resolve()
            for info in z.infolist():
                if not (root / info.filename).resolve().is_relative_to(root):
                    raise SystemExit(f'{name}: unexpected path {info.filename}')
            z.extractall(DATA)
        print(f'{name}: SHA-256 OK, unpacked', flush=True)


if __name__ == '__main__':
    main()
