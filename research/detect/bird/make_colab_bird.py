# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate colab_train_bird.ipynb and bird_colab_bundle.zip for Google Colab GPU training."""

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
        f'os.chdir(f"{{WORK}}/research/detect/bird")\n'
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


PARALLEL_CELL = """\
import os, shutil, subprocess, threading, time
from pathlib import Path

os.chdir(f"{WORK}/research/detect/bird")
JOBS = [
    ("b4m",  ["python", "-u", "train_bird.py", "--config", "b4m",  "--epochs", "160", "--qat-epochs", "20", "--batch", "64",  "--out", "runs/b4m",  "--resume", "--save-every", "10"]),
    ("b7m",  ["python", "-u", "train_bird.py", "--config", "b7m",  "--epochs", "160", "--qat-epochs", "20", "--batch", "64",  "--out", "runs/b7m",  "--resume", "--save-every", "10"]),
    ("be16", ["python", "-u", "train_bird_eye.py", "--config", "be16", "--epochs", "60", "--qat-epochs", "12", "--batch", "256", "--out", "runs/be16", "--resume", "--save-every", "10"]),
    ("be24", ["python", "-u", "train_bird_eye.py", "--config", "be24", "--epochs", "60", "--qat-epochs", "12", "--batch", "256", "--out", "runs/be24", "--resume", "--save-every", "10"]),
]

def sync_all():
    for name, _ in JOBS:
        local_d = Path("runs") / name
        drive_d = Path(DRIVE_OUT) / name
        drive_d.mkdir(parents=True, exist_ok=True)
        if local_d.is_dir():
            for f in local_d.iterdir():
                if f.is_file():
                    shutil.copy2(f, drive_d / f.name)

# Restore any previous checkpoints from Google Drive before launching
for name, _ in JOBS:
    local_d = Path("runs") / name
    drive_d = Path(DRIVE_OUT) / name
    drive_d.mkdir(parents=True, exist_ok=True)
    if not (local_d / "last.pt").exists() and (drive_d / "last.pt").exists():
        local_d.mkdir(parents=True, exist_ok=True)
        for f in drive_d.iterdir():
            if f.is_file():
                shutil.copy2(f, local_d / f.name)
        print(f"Restored {name} from Google Drive")

stop = threading.Event()
def _bg_sync():
    while not stop.wait(120):
        try:
            sync_all()
        except Exception as e:
            print("sync warn:", e)

sync_t = threading.Thread(target=_bg_sync, daemon=True)
sync_t.start()

procs = {}
logs = {}
try:
    for name, cmd in JOBS:
        log_path = Path("runs") / f"{name}.stdout.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        lf = log_path.open("a", encoding="utf-8")
        logs[name] = lf
        procs[name] = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT)
        print(f"Launched {name} (PID {procs[name].pid})")

    while True:
        alive = sum(1 for p in procs.values() if p.poll() is None)
        gpu = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True
        ).stdout.strip()
        print(f"\\n—— {time.strftime('%H:%M:%S')} | GPU: {gpu} | alive: {alive}/{len(JOBS)} ——")
        for name, p in procs.items():
            rc = p.poll()
            status = "RUNNING" if rc is None else f"EXIT({rc})"
            last_json = ""
            jp = Path("runs") / name / "log.jsonl"
            if jp.exists():
                lines = [ln.strip() for ln in jp.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
                if lines:
                    last_json = lines[-1]
            print(f"  [{name:4s} {status:8s}] {last_json}")
        if alive == 0:
            break
        time.sleep(30)
finally:
    stop.set()
    for lf in logs.values():
        try:
            lf.close()
        except Exception:
            pass
    sync_all()
    print("\\nAll jobs finished and synced to", DRIVE_OUT)
"""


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
                '# Nikon Z30 BirdNet + BirdEyeNet 云端训练 (Google Colab L4 GPU)\n\n'
                '两阶段纯整数 QNN (EXPEED 6 SMLAD @ 400 MHz, 无 NEON/VFP) 鸟类与鸟眼检测：\n'
                '- **`b4m`**（4.55M MACs，~27.0 ms SMLAD，全幅 384×256 Stride 8/16/32）\n'
                '- **`b7m`**（7.52M MACs，~41.0 ms SMLAD，精度对照版）\n'
                '- **`be16`**（0.79M MACs，~4.0 ms SMLAD，48×48 鸟头精修 + 鸟眼定位 + 鸟类验证）\n'
                '- **`be24`**（1.78M MACs，~8.5 ms SMLAD，高精对照版）\n\n'
                '> **推荐运行时**：L4 GPU（24 GB 显存），直接运行第 3 步**4 模型并行训练 Cell**。\n'
                '> **断点续训**：每 10 epoch 自动保存 `last.pt`，每 2 分钟同步到 Google Drive `MyDrive/z30_bird/runs`。\n'
                '> **数据**：CUB-200-2011 + NABirds + 严格去鸟负样本（WIDER_train + COCO val2017 剔除 `category_id=16`）。'
            ),
            code(
                'import os, torch\n'
                'print("CUDA:", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "NONE")\n'
                '!nvidia-smi --query-gpu=name,memory.total --format=csv,noheader\n'
                'from google.colab import drive\n'
                'drive.mount("/content/drive")\n'
                'WORK = "/content/work"\n'
                'DRIVE_OUT = "/content/drive/MyDrive/z30_bird/runs"\n'
                'os.makedirs(WORK, exist_ok=True)\n'
                'os.makedirs(DRIVE_OUT, exist_ok=True)\n'
                'print("WORK:", WORK, "DRIVE_OUT:", DRIVE_OUT)'
            ),
            md('## 1. 上传并解压代码包 `bird_colab_bundle.zip`'),
            code(
                'import os, zipfile\n'
                'from google.colab import files\n'
                'bundle_path = f"{WORK}/bird_colab_bundle.zip"\n'
                'if not os.path.exists(bundle_path):\n'
                '    uploaded = files.upload()\n'
                '    name = next(iter(uploaded))\n'
                '    with open(bundle_path, "wb") as f:\n'
                '        f.write(uploaded[name])\n'
                'with zipfile.ZipFile(bundle_path) as z:\n'
                '    z.extractall(WORK)\n'
                'os.chdir(f"{WORK}/research/detect/bird")\n'
                '!python net_bird.py'
            ),
            md(
                '## 2. 下载 CUB-200-2011 + NABirds + 干净负样本（WIDER_train / COCO val2017）并构建缓存\n'
                '若 Google Drive `MyDrive/z30_bird/cache` 已有预构建缓存会自动复用。'
            ),
            code(
                'import os, shutil\n'
                'from pathlib import Path\n'
                'os.chdir(f"{WORK}/research/detect/bird")\n'
                'drive_cache = Path("/content/drive/MyDrive/z30_bird/cache")\n'
                'local_cache = Path("data/cache")\n'
                'if drive_cache.exists() and not (local_cache / "pos_train.gray").exists():\n'
                '    local_cache.mkdir(parents=True, exist_ok=True)\n'
                '    for f in drive_cache.iterdir():\n'
                '        shutil.copy2(f, local_cache / f.name)\n'
                '    print("Copied prebuilt cache from Google Drive")\n'
                'if not (local_cache / "pos_train.gray").exists():\n'
                '    !python download_data.py --with-negatives --delete-archive\n'
                '    !python prepare_data.py --max-neg 20000 --longest 640\n'
                '!python train_bird.py --check-data'
            ),
            md(
                '## 3. 【推荐】L4 4 模型并行训练（`b4m` + `b7m` + `be16` + `be24`）\n'
                '每 30 秒打印 GPU 与各模型最新 JSONL 进度，每 120 秒同步到 Google Drive。'
            ),
            code(PARALLEL_CELL),
            md('## 4. （可选单跑）Stage-1 `BirdNet b4m`（4.55M MACs，160 float + 20 QAT）'),
            sync_cell(
                'b4m',
                'python train_bird.py --config b4m --epochs 160 --qat-epochs 20 --batch 64 --out runs/b4m --resume --save-every 10',
                'b4m',
            ),
            md('## 5. （可选单跑）Stage-1 `BirdNet b7m`（7.52M MACs，160 float + 20 QAT）'),
            sync_cell(
                'b7m',
                'python train_bird.py --config b7m --epochs 160 --qat-epochs 20 --batch 64 --out runs/b7m --resume --save-every 10',
                'b7m',
            ),
            md('## 6. （可选单跑）Stage-2 `BirdEyeNet be16`（0.79M MACs，60 float + 12 QAT）'),
            sync_cell(
                'be16',
                'python train_bird_eye.py --config be16 --epochs 60 --qat-epochs 12 --batch 256 --out runs/be16 --resume --save-every 10',
                'be16',
            ),
            md('## 7. （可选单跑）Stage-2 `BirdEyeNet be24`（1.78M MACs，60 float + 12 QAT）'),
            sync_cell(
                'be24',
                'python train_bird_eye.py --config be24 --epochs 60 --qat-epochs 12 --batch 256 --out runs/be24 --resume --save-every 10',
                'be24',
            ),
            md(
                '## 8. 评估并打包下载 `bird_trained_models.zip`\n'
                '解压到本地 `research/detect/bird/runs/` 后即可运行 `eval_bird.py`。'
            ),
            code(
                'import zipfile\n'
                'from pathlib import Path\n'
                'from google.colab import files\n'
                'os.chdir(f"{WORK}/research/detect/bird")\n'
                'if Path("runs/b4m/qat.pt").exists() and Path("runs/be16/qat.pt").exists():\n'
                '    !python eval_bird.py --bird runs/b4m --eye runs/be16\n'
                'if Path("runs/b7m/qat.pt").exists() and Path("runs/be24/qat.pt").exists():\n'
                '    !python eval_bird.py --bird runs/b7m --eye runs/be24\n'
                'out_zip = Path("/content/drive/MyDrive/z30_bird/bird_trained_models.zip")\n'
                'with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as z:\n'
                '    for run in ("b4m", "b7m", "be16", "be24"):\n'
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
    out = HERE / 'colab_train_bird.ipynb'
    out.write_text(json.dumps(nb, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    parsed = json.loads(out.read_text(encoding='utf-8'))
    assert parsed['nbformat'] == 4 and len(parsed['cells']) == 18, f'Unexpected cells: {len(parsed["cells"])}'
    # Also syntax-check the embedded parallel python cell
    compile(PARALLEL_CELL, '<parallel_cell>', 'exec')
    print(f'Wrote {out} ({out.stat().st_size / 1024:.1f} KB, {len(parsed["cells"])} cells)')


def build_bundle():
    files = [
        DETECT / 'qnn.py',
        DETECT / 'face' / 'net_v2.py',
        HERE / 'download_data.py',
        HERE / 'net_bird.py',
        HERE / 'prepare_data.py',
        HERE / 'train_bird.py',
        HERE / 'train_bird_eye.py',
        HERE / 'eval_bird.py',
    ]
    out = HERE / 'bird_colab_bundle.zip'
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for p in files:
            assert p.exists(), f'Missing {p}'
            rel = p.relative_to(REPO)
            z.write(p, rel.as_posix())
    with zipfile.ZipFile(out, 'r') as z:
        names = z.namelist()
    print(f'Wrote {out} ({out.stat().st_size / 1024:.1f} KB, {len(names)} files):')
    for n in names:
        print('  -', n)


if __name__ == '__main__':
    build_notebook()
    build_bundle()
