# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Download and safely extract CUB-200-2011, NABirds, and optional clean negative sources.

  python research/detect/bird/download_data.py --cub-only
  python research/detect/bird/download_data.py --nabirds-only
  python research/detect/bird/download_data.py --with-negatives --delete-archive

Uses resumable curl (`-fL -C - --retry 5`) and verifies tar/zip extraction against path traversal.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DETECT = HERE.parent
DATA = HERE / 'data'

CUB_URLS = (
    'https://huggingface.co/datasets/XiN0919/FGVC/resolve/main/CUB_200_2011.tgz',
    'https://data.caltech.edu/records/65de6-vp158/files/CUB_200_2011.tgz',
    'https://www.vision.caltech.edu/visipedia-data/CUB-200-2011/CUB_200_2011.tgz',
)

NABIRDS_URLS = ('https://huggingface.co/datasets/XiN0919/FGVC/resolve/main/nabirds.tar.gz',)

WIDER_TRAIN_URL = 'https://huggingface.co/datasets/CUHK-CSE/wider_face/resolve/main/data/WIDER_train.zip'
WIDER_TRAIN_SHA256 = 'e23b76129c825cafae8be944f65310b2e1ba1c76885afe732f179c41e5ed6d59'

COCO_VAL_URL = 'http://images.cocodataset.org/zips/val2017.zip'
COCO_ANN_URL = 'http://images.cocodataset.org/annotations/annotations_trainval2017.zip'


def safe_extract_tar(archive: Path, dest: Path):
    dest_resolved = dest.resolve()
    print(f'Extracting {archive.name} -> {dest} ...', flush=True)
    with tarfile.open(archive, 'r:*') as tf:
        members = tf.getmembers()
        for m in members:
            target = (dest_resolved / m.name).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise RuntimeError(f'Unsafe path in archive {archive.name}: {m.name}')
            if m.issym() or m.islnk():
                link_target = (
                    (target.parent / m.linkname).resolve()
                    if not os.path.isabs(m.linkname)
                    else Path(m.linkname).resolve()
                )
                if not str(link_target).startswith(str(dest_resolved) + os.sep):
                    raise RuntimeError(f'Unsafe link in archive {archive.name}: {m.name} -> {m.linkname}')
        tf.extractall(dest_resolved, members=members)
    print(f'Extracted {archive.name} ({len(members)} entries).', flush=True)


def safe_extract_zip(archive: Path, dest: Path):
    dest_resolved = dest.resolve()
    dest_resolved.mkdir(parents=True, exist_ok=True)
    print(f'Extracting {archive.name} -> {dest} ...', flush=True)
    with zipfile.ZipFile(archive, 'r') as zf:
        infos = zf.infolist()
        for info in infos:
            target = (dest_resolved / info.filename).resolve()
            if not str(target).startswith(str(dest_resolved) + os.sep) and target != dest_resolved:
                raise RuntimeError(f'Unsafe path in archive {archive.name}: {info.filename}')
        zf.extractall(dest_resolved)
    print(f'Extracted {archive.name} ({len(infos)} entries).', flush=True)


def sha256_file(path: Path) -> str:
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def _curl_bin() -> str:
    return 'curl.exe' if os.name == 'nt' and shutil.which('curl.exe') else 'curl'


def download_with_fallback(urls, out_path: Path, min_bytes: int, expected_sha256: str = None):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size >= min_bytes:
        if expected_sha256 is None or sha256_file(out_path) == expected_sha256:
            print(f'Already downloaded: {out_path} ({out_path.stat().st_size / 1e6:.1f} MB)', flush=True)
            return
        print(f'Checksum mismatch on existing {out_path.name}; re-downloading.', flush=True)
        out_path.unlink()
    curl = _curl_bin()
    last_err = None
    for idx, url in enumerate(urls, 1):
        print(f'[{idx}/{len(urls)}] Downloading {url} -> {out_path.name}', flush=True)
        cmd = [
            curl,
            '-fL',
            '-C',
            '-',
            '--retry',
            '5',
            '--retry-delay',
            '3',
            '--connect-timeout',
            '20',
            '--progress-bar',
            '-o',
            str(out_path),
            url,
        ]
        try:
            res = subprocess.run(cmd, check=False)
            if res.returncode == 0 and out_path.exists() and out_path.stat().st_size >= min_bytes:
                if expected_sha256 is not None:
                    got = sha256_file(out_path)
                    if got != expected_sha256:
                        last_err = f'SHA-256 mismatch: {got} != {expected_sha256}'
                        print(f'  Attempt {idx} failed ({last_err}).', flush=True)
                        out_path.unlink(missing_ok=True)
                        continue
                print(f'Downloaded {out_path.name} ({out_path.stat().st_size / 1e6:.1f} MB)', flush=True)
                return
            last_err = f'exit {res.returncode}, size {out_path.stat().st_size if out_path.exists() else 0}'
            print(f'  Attempt {idx} failed ({last_err}).', flush=True)
            if out_path.exists() and out_path.stat().st_size < 1024 * 1024:
                out_path.unlink()
            elif res.returncode == 33:  # HTTP range not satisfiable / partial mismatch
                out_path.unlink(missing_ok=True)
        except FileNotFoundError:
            last_err = f'{curl} not found on PATH'
            break
    raise RuntimeError(f'All download URLs failed for {out_path.name}: {last_err}')


def fetch_cub(keep_archive=True):
    cub_dir = DATA / 'CUB_200_2011'
    marker = cub_dir / 'parts' / 'part_locs.txt'
    if marker.exists() and (cub_dir / 'bounding_boxes.txt').exists():
        print(f'CUB-200-2011 already extracted at {cub_dir}', flush=True)
        return
    archive = DATA / 'CUB_200_2011.tgz'
    download_with_fallback(CUB_URLS, archive, min_bytes=500 * 1024 * 1024)
    safe_extract_tar(archive, DATA)
    if not marker.exists():
        raise RuntimeError(f'CUB extraction completed but {marker} not found')
    if not keep_archive and archive.exists():
        archive.unlink()


def fetch_nabirds(keep_archive=True):
    nb_dir = DATA / 'nabirds'
    marker = nb_dir / 'parts' / 'part_locs.txt'
    if marker.exists() and (nb_dir / 'bounding_boxes.txt').exists():
        print(f'NABirds already extracted at {nb_dir}', flush=True)
        return
    archive = DATA / 'nabirds.tar.gz'
    download_with_fallback(NABIRDS_URLS, archive, min_bytes=2 * 1024 * 1024 * 1024)
    safe_extract_tar(archive, DATA)
    if not marker.exists():
        raise RuntimeError(f'NABirds extraction completed but {marker} not found')
    if not keep_archive and archive.exists():
        archive.unlink()


def fetch_negatives(keep_archive=True):
    # 1. WIDER_train -> research/detect/face/data/WIDER_train/images
    face_data = DETECT / 'face' / 'data'
    wider_marker = face_data / 'WIDER_train' / 'images'
    if wider_marker.is_dir() and any(wider_marker.iterdir()):
        print(f'WIDER_train already present at {wider_marker}', flush=True)
    else:
        archive = face_data / 'WIDER_train.zip'
        download_with_fallback(
            (WIDER_TRAIN_URL,), archive, min_bytes=500 * 1024 * 1024, expected_sha256=WIDER_TRAIN_SHA256
        )
        safe_extract_zip(archive, face_data)
        if not wider_marker.is_dir():
            raise RuntimeError(f'WIDER_train extraction completed but {wider_marker} not found')
        if not keep_archive and archive.exists():
            archive.unlink()

    # 2. COCO val2017 + annotations -> research/detect/car/data/
    car_data = DETECT / 'car' / 'data'
    coco_img_marker = car_data / 'val2017'
    coco_ann_marker = car_data / 'annotations' / 'instances_val2017.json'
    if coco_img_marker.is_dir() and any(coco_img_marker.iterdir()):
        print(f'COCO val2017 already present at {coco_img_marker}', flush=True)
    else:
        archive = car_data / 'val2017.zip'
        download_with_fallback((COCO_VAL_URL,), archive, min_bytes=500 * 1024 * 1024)
        safe_extract_zip(archive, car_data)
        if not coco_img_marker.is_dir():
            raise RuntimeError(f'COCO val2017 extraction completed but {coco_img_marker} not found')
        if not keep_archive and archive.exists():
            archive.unlink()

    if coco_ann_marker.exists():
        print(f'COCO annotations already present at {coco_ann_marker}', flush=True)
    else:
        archive = car_data / 'annotations_trainval2017.zip'
        download_with_fallback((COCO_ANN_URL,), archive, min_bytes=100 * 1024 * 1024)
        safe_extract_zip(archive, car_data)
        if not coco_ann_marker.exists():
            raise RuntimeError(f'COCO annotations extraction completed but {coco_ann_marker} not found')
        if not keep_archive and archive.exists():
            archive.unlink()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--cub-only', action='store_true')
    p.add_argument('--nabirds-only', action='store_true')
    p.add_argument(
        '--with-negatives',
        action='store_true',
        help='Also download WIDER_train and COCO val2017 (+annotations) if missing',
    )
    p.add_argument(
        '--delete-archive', action='store_true', help='Delete each downloaded archive right after successful extraction'
    )
    a = p.parse_args()

    DATA.mkdir(parents=True, exist_ok=True)
    do_cub = a.cub_only or not a.nabirds_only
    do_nb = a.nabirds_only or not a.cub_only

    if do_cub:
        fetch_cub(keep_archive=not a.delete_archive)
    if do_nb:
        fetch_nabirds(keep_archive=not a.delete_archive)
    if a.with_negatives:
        fetch_negatives(keep_archive=not a.delete_archive)
    print('Done.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr, flush=True)
        sys.exit(1)
