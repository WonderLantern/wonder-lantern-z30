# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate colab_train_v2.ipynb and v2_colab_bundle.zip for Google Colab GPU training."""

import json
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
DETECT = HERE.parent
REPO = DETECT.parents[1]


def md(text):
    return {
        'cell_type': 'markdown',
        'metadata': {},
        'source': [line + '\n' for line in text.splitlines()],
    }


def code(text):
    return {
        'cell_type': 'code',
        'execution_count': None,
        'metadata': {},
        'outputs': [],
        'source': [line + '\n' for line in text.splitlines()],
    }


def sync_cell(run_name, cmd, title):
    return code(
        f'import os, shutil, threading\n'
        f'os.chdir(f"{{WORK}}/research/detect/face")\n'
        f'local_out = "runs/{run_name}"\n'
        f'drive_out = f"{{DRIVE_OUT}}/{run_name}"\n'
        f'os.makedirs(drive_out, exist_ok=True)\n'
        f'if not os.path.exists(f"{{local_out}}/last.pt") and os.path.exists(f"{{drive_out}}/last.pt"):\n'
        f'    os.makedirs(local_out, exist_ok=True)\n'
        f'    for f in os.listdir(drive_out):\n'
        f'        shutil.copy2(f"{{drive_out}}/{{f}}", f"{{local_out}}/{{f}}")\n'
        f'    print("Restored {title} checkpoint from Google Drive")\n'
        f'stop = threading.Event()\n'
        f'def _sync():\n'
        f'    while not stop.wait(120):\n'
        f'        if os.path.isdir(local_out):\n'
        f'            for f in os.listdir(local_out):\n'
        f'                shutil.copy2(f"{{local_out}}/{{f}}", f"{{drive_out}}/{{f}}")\n'
        f't = threading.Thread(target=_sync, daemon=True)\n'
        f't.start()\n'
        f'try:\n'
        f'    !{cmd}\n'
        f'finally:\n'
        f'    stop.set()\n'
        f'    if os.path.isdir(local_out):\n'
        f'        for f in os.listdir(local_out):\n'
        f'            shutil.copy2(f"{{local_out}}/{{f}}", f"{{drive_out}}/{{f}}")\n'
        f'print("{title} synced to", drive_out)'
    )


def build_notebook():
    nb = {
        'nbformat': 4,
        'nbformat_minor': 5,
        'metadata': {
            'kernelspec': {'display_name': 'Python 3', 'language': 'python', 'name': 'python3'},
            'language_info': {'name': 'python', 'version': '3.10'},
            'accelerator': 'GPU',
        },
        'cells': [
            md(
                '# Nikon Z30 FaceNetV2 + EyeNet 云端训练 (Google Colab GPU)\n\n'
                '本 Notebook 用于训练：\n'
                '- **`v2_5m`**（5.26M MACs，Stride 8/16/32，带符号残差，RepDW，联合人脸+人眼）\n'
                '- **`v2_9m`**（8.40M MACs，Stride 8/16/32，带符号残差，RepDW，联合人脸+人眼）\n'
                '- **`v2_16m`**（16.33M MACs，面向 Cortex-A7 NEON / 精度上限对照）\n'
                '- **`eye_e16`**（0.79M MACs，48×48 独立人眼精修网络）\n'
                '- **`eye_e24`**（1.78M MACs，48×48 高精人眼对照版）\n\n'
                '> **使用方法**：点击菜单栏 **代码执行程序 → 更改运行时类型 → GPU（T4 / L4 / A100）**，按顺序执行。\n'
                '> 每 10 epoch 自动保存 `last.pt` 并每 2 分钟同步到 Google Drive，断连后重新运行对应 Cell 自动 `--resume` 续训。\n'
                '> **许可提醒**：WIDER FACE（CC BY-NC-ND 4.0）与 RetinaFace 五点人眼标注仅限**非商业研究**。'
            ),
            code(
                'import os, torch\n'
                'print("CUDA:", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "NONE")\n'
                '!nvidia-smi --query-gpu=name,memory.total --format=csv,noheader\n'
                'from google.colab import drive\n'
                'drive.mount("/content/drive")\n'
                'WORK = "/content/work"\n'
                'DRIVE_OUT = "/content/drive/MyDrive/z30_face_v2/runs"\n'
                'os.makedirs(WORK, exist_ok=True)\n'
                'os.makedirs(DRIVE_OUT, exist_ok=True)\n'
                'print("WORK:", WORK, "DRIVE_OUT:", DRIVE_OUT)'
            ),
            md('## 1. 上传并解压代码包 `v2_colab_bundle.zip`（约 250 KB）'),
            code(
                'import os, zipfile\n'
                'from google.colab import files\n'
                'bundle_path = f"{WORK}/v2_colab_bundle.zip"\n'
                'if not os.path.exists(bundle_path):\n'
                '    uploaded = files.upload()\n'
                '    name = next(iter(uploaded))\n'
                '    with open(bundle_path, "wb") as f:\n'
                '        f.write(uploaded[name])\n'
                'with zipfile.ZipFile(bundle_path) as z:\n'
                '    z.extractall(WORK)\n'
                'os.chdir(f"{WORK}/research/detect/face")\n'
                '!python net_v2.py'
            ),
            md('## 2. 在 Colab 高速下载 WIDER FACE + RetinaFace 人眼标注并构建本地 SSD 缓存（约 2 分钟）'),
            code(
                'import os\n'
                'from pathlib import Path\n'
                'os.chdir(f"{WORK}/research/detect/face")\n'
                'if not Path("data/cache/train.gray").exists() or not Path("data/cache/val.gray").exists():\n'
                '    !python download.py\n'
                '    !python data.py\n'
                'else:\n'
                '    print("WIDER cache already ready")\n'
                'ret_path = Path("data/retinaface/train.txt")\n'
                'if not ret_path.exists():\n'
                '    ret_path.parent.mkdir(parents=True, exist_ok=True)\n'
                '    !curl -fL -sS --retry 5 -o data/retinaface/train.txt '
                '"https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/3e238d4/data/widerface/labelv2/train/labelv2.txt"\n'
                'if not Path("data/cache/eyes-train.npz").exists():\n'
                '    !python eyes.py make\n'
                'else:\n'
                '    print("eyes-train.npz already ready")\n'
                '!python train_v2.py --check-data'
            ),
            md('## 3. 训练 `FaceNetV2 v2_5m`（5.26M MACs，250 float + 20 QAT）'),
            sync_cell(
                'v2_5m',
                'python train_v2.py --config v2_5m --epochs 250 --qat-epochs 20 --batch 64 --out runs/v2_5m --resume --save-every 10',
                'v2_5m',
            ),
            md('## 4. 训练 `FaceNetV2 v2_9m`（8.40M MACs，250 float + 20 QAT）'),
            sync_cell(
                'v2_9m',
                'python train_v2.py --config v2_9m --epochs 250 --qat-epochs 20 --batch 64 --out runs/v2_9m --resume --save-every 10',
                'v2_9m',
            ),
            md('## 5. 训练独立人眼精修网络 `EyeNet e16`（0.79M MACs，60 float + 10 QAT）'),
            sync_cell(
                'eye_e16',
                'python train_eye.py --config e16 --epochs 60 --qat-epochs 10 --batch 256 --out runs/eye_e16 --resume --save-every 10',
                'eye_e16',
            ),
            md(
                '## 6. 打包并下载训练好的权重\n'
                '将 `v2_trained_models.zip` 解压到本地 `research/detect/face/runs/` 下，然后运行：\n'
                '```bash\n'
                'python research/detect/face/eval_v2.py --face v2_5m v2_9m v2_16m --eye eye_e16 eye_e24\n'
                '```'
            ),
            code(
                'import zipfile\n'
                'from pathlib import Path\n'
                'from google.colab import files\n'
                'out_zip = Path("/content/drive/MyDrive/z30_face_v2/v2_trained_models.zip")\n'
                'with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:\n'
                '    for run in ("v2_5m", "v2_9m", "v2_16m", "eye_e16", "eye_e24"):\n'
                '        d = Path(DRIVE_OUT) / run\n'
                '        if not d.is_dir():\n'
                '            continue\n'
                '        for name in ("best.pt", "qat.pt", "result.json", "log.jsonl"):\n'
                '            p = d / name\n'
                '            if p.exists():\n'
                '                z.write(p, f"{run}/{name}")\n'
                'print("Saved:", out_zip, f"{out_zip.stat().st_size / 1e6:.2f} MB")\n'
                'files.download(str(out_zip))'
            ),
        ],
    }
    out = HERE / 'colab_train_v2.ipynb'
    out.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    # Validate JSON structure
    parsed = json.loads(out.read_text(encoding='utf-8'))
    assert parsed['nbformat'] == 4 and len(parsed['cells']) == 14
    print(f'Wrote {out} ({out.stat().st_size / 1024:.1f} KB, {len(parsed["cells"])} cells)')


def build_bundle():
    files = [
        DETECT / 'qnn.py',
        HERE / 'data.py',
        HERE / 'download.py',
        HERE / 'eyes.py',
        HERE / 'net.py',
        HERE / 'train.py',
        HERE / 'net_v2.py',
        HERE / 'yunet_teacher.py',
        HERE / 'train_v2.py',
        HERE / 'train_eye.py',
        HERE / 'data' / 'yunet' / 'face_detection_yunet_2023mar.onnx',
        HERE / 'data' / 'yunet' / 'LICENSE',
    ]
    out = HERE / 'v2_colab_bundle.zip'
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for p in files:
            assert p.exists(), f'Missing {p}'
            rel = p.relative_to(REPO)
            z.write(p, rel.as_posix())
    assert out.stat().st_size < 500 * 1024, f'Bundle too large: {out.stat().st_size}'
    print(f'Wrote {out} ({out.stat().st_size / 1024:.1f} KB, {len(files)} files)')


if __name__ == '__main__':
    build_notebook()
    build_bundle()
