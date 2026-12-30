# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Create a self-contained notebook and reviewable source archive."""

import base64
import hashlib
import io
import json
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
OUT = REPO / 'build' / 'bird-v2-colab'
FILES = [
    'download_data.py',
    'prepare_data.py',
    'train_bird.py',
    'train_bird_eye.py',
    'eval_bird.py',
    'export_bird.py',
    'net_bird.py',
    'train_bird_v2.py',
    'v2_data.py',
    'v2_loss.py',
    'v2_candidates.py',
    'test_v2.py',
    'make_colab_v2.py',
]
TITLE = """# Wonder Lantern Z30 · Bird v2 / L4

**在 Colab 选择 L4 GPU，然后执行「代码执行程序 → 全部运行」。** 仅需这个 notebook，无需上传源码、固件、旧权重或数据。默认请求挂载 Google Drive 以便中断续训，按提示授权即可。

- 默认从零训练 b7m_320，然后用其整数输出挖掘候选，再依次训练 be24、be16。每个模型先浮点再 QAT。双门控属于独立实验，默认关闭。
- 默认下载 CUB、NABirds 和 COCO train2017 及标注，约 30.6 GB。建议本地临时盘预留 60 GB。图片和缓存留在运行时，Drive 只保存本次训练目录中的检查点、候选索引、指标和结果。请遵守各数据集使用条款。
- 中断后用相同配置重新全部运行。换运行时后会重新准备数据，训练从上一个保存的完整 epoch 恢复。更换超参或代码请改 RUN_NAME。完整训练可能跨多个会话。
- 仅检查环境时设置 QUICK_TEST=True，使用合成图，无需下载数据。该模式产物不可用于相机。
- 最终取回 full/bird_v2_results.zip。320×224 需要匹配的新固件，勿直接替换旧版模型。"""
SETUP = """#@title 1 · 训练配置
QUICK_TEST = False #@param {type:"boolean"}
USE_DRIVE = True #@param {type:"boolean"}
TRAIN_BE16 = True #@param {type:"boolean"}
DUAL_GATE = False #@param {type:"boolean"}
USE_NABIRDS = True #@param {type:"boolean"}
RUN_NAME = "bird-v2-l4-01" #@param {type:"string"}

import sys, shutil, subprocess, re, zipfile, io, base64, hashlib
from pathlib import Path
import torch, numpy, PIL
assert re.fullmatch('[a-zA-Z0-9_-]+', RUN_NAME)
assert torch.cuda.is_available(), '请先选择 GPU 运行时'
print(torch.cuda.get_device_name(), torch.__version__)
assert torch.cuda.is_bf16_supported(), '请选择 L4 或支持 BF16 的 GPU'
WORK = Path('/content/wl_bird_v2')
WORK.mkdir(parents=True,exist_ok=True)
OUTPUT = WORK/'results'/RUN_NAME
if USE_DRIVE and not QUICK_TEST:
    from google.colab import drive
    drive.mount('/content/drive')
    OUTPUT = Path('/content/drive/MyDrive/WonderLantern')/RUN_NAME
print('输出目录', OUTPUT, '临时盘剩余 GB', round(shutil.disk_usage(WORK).free/1e9,1))
"""
RUN = """#@title 3 · 单元测试与训练
import queue, threading, time

def run(*cmd):
    print('正在启动', *cmd, flush=True)
    messages = queue.Queue()
    started = time.monotonic()
    def read_output(pipe):
        try:
            for line in pipe:
                messages.put(line)
        finally:
            messages.put(None)
    with subprocess.Popen([sys.executable,'-u',*cmd], cwd=BIRD,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding='utf-8', errors='replace', bufsize=1) as proc:
        try:
            threading.Thread(target=read_output,args=(proc.stdout,),daemon=True).start()
            while True:
                try:
                    line = messages.get(timeout=30)
                except queue.Empty:
                    root = BIRD/'data_v2'
                    sizes = [f'{f.name} {f.stat().st_size/1e9:.2f} GB'
                             for f in [*root.glob('*.partial'),*root.glob('*/gray.bin')] if f.exists()]
                    print(f'已运行 {int(time.monotonic()-started)} 秒，等待下一条日志',
                          *sizes, flush=True)
                    continue
                if line is None:
                    break
                print(line,end='',flush=True)
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode,proc.args)
        except BaseException:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            raise
run('test_v2.py')
flags = []
if QUICK_TEST: flags.append('--smoke')
if TRAIN_BE16: flags.append('--light')
if DUAL_GATE: flags.append('--dual')
if not USE_NABIRDS: flags.append('--cub-only')
run('train_bird_v2.py','--out',str(OUTPUT),*flags)
"""
END = """#@title 4 · 查看结果并下载
folder = OUTPUT/('smoke' if QUICK_TEST else 'full')
result = folder/'bird_v2_results.zip'
print((folder/'report.json').read_text())
print('结果文件',result)
from google.colab import files
files.download(str(result))
"""
README = (
    TITLE
    + """

## 命令行

源码包保留 research/detect 的相对布局。使用 Python 3.11+、PyTorch 2.5+、NumPy、Pillow 和 curl。进入 research/detect/bird 后运行

    python test_v2.py
    python train_bird_v2.py --smoke --cpu --workers 0
    python train_bird_v2.py --light --out runs_v2

训练入口为 train_bird_v2.py。旧版文件只提供模型、预处理与导出函数，无需运行旧下载或训练入口。可通过 python make_colab_v2.py 重新生成 notebook。

## 训练内容

- 每轮默认 320 个 S1 batch，每批 64 张。100 轮浮点 + 16 轮 QAT。S2 每轮 160 个 batch，每批 128 张，70 轮浮点 + 16 轮 QAT。--steps 控制每轮等效样本数。使用 AdamW、预热、余弦衰减、EMA 和梯度裁剪。
- 将官方精标训练图及 COCO train2017 按灰度缩略图签名分组。约 65% 训练、10% 独立挖掘、5% 开发、5% 校准、15% 封存。官方精标测试图、COCO val2017 均不用于训练。相同签名不会跨分区，无法排除所有近重复和漏标。
- COCO 多实例仅监督鸟体，未知头眼不参与 BCE 或回归。S1 动态匹配，多鸟冲突重分配，crowd 和过小框忽略。S2 使用独立挖掘分区的真实预测裁片、精标抖动、无头身体和背景。默认通道 6 为可用鸟头。--dual 将通道 6/7 分为鸟体和头部，通道 7 的量化范围变为 [-8,8]，需要对应解码，校准仅统计通过两道门的结果。
- --cub-only 可跳过 NABirds。--light 额外训练 be16。检查点保存在 full/各模型目录，float_last.pt 和 qat_last.pt 包含优化器和 EMA。恢复仅使用自己生成的文件，修改配置必须使用新输出目录。
- 结果包含 float.pt、qat.pt、QNN、训练日志、配置、候选元数据与 report.json。开发指标用于选择权重，校准结果仅为静态新建阈值建议，按中心命中及可见眼误差统计，不能代替连续追踪、独立盲测和真机验证。未自动运行可选教师、蒸馏与真机步骤。
- 数据集使用原发布方条款，本包不含图片或预训练权重。"""
)


def cell(name, text, code=False):
    obj = dict(id=name, cell_type='code' if code else 'markdown', metadata={}, source=text.splitlines(keepends=True))
    if code:
        compile(text, name, 'exec')
        obj.update(outputs=[], execution_count=None)
    return obj


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in [HERE / name for name in FILES] + [
            HERE.parent / 'qnn.py',
            HERE.parent / 'face/net_v2.py',
            REPO / 'LICENSE',
        ]:
            z.write(f, f.relative_to(REPO))
        z.writestr('README.md', README)
    blob = buf.getvalue()
    payload = base64.b64encode(blob).decode()
    digest = hashlib.sha256(blob).hexdigest()
    unpack = f"""#@title 2 · 解压内嵌源码并核对 SHA-256
blob = base64.b64decode('{payload}')
assert hashlib.sha256(blob).hexdigest()=='{digest}'
with zipfile.ZipFile(io.BytesIO(blob)) as z:
    z.extractall(WORK)
BIRD = WORK/'research/detect/bird'
print('源码就绪',BIRD)
"""
    notebook = dict(
        nbformat=4,
        nbformat_minor=5,
        metadata=dict(
            accelerator='GPU',
            colab=dict(gpuType='L4'),
            kernelspec=dict(name='python3', display_name='Python 3', language='python'),
        ),
        cells=[
            cell('intro', TITLE),
            cell('config', SETUP, True),
            cell('unpack', unpack, True),
            cell('train', RUN, True),
            cell('download', END, True),
        ],
    )
    path = OUT / 'Z30_Bird_v2_L4.ipynb'
    path.write_text(json.dumps(notebook, ensure_ascii=False, indent=1), encoding='utf-8')
    with zipfile.ZipFile(OUT / 'Z30_Bird_v2_Colab.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        with zipfile.ZipFile(io.BytesIO(blob)) as src:
            for name in src.namelist():
                z.writestr(name, src.read(name))
        z.write(path, path.name)
    print(path, digest)


if __name__ == '__main__':
    main()
