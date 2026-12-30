# 普通话口令与预拍摄队列

[功能讨论 #175](https://github.com/WonderLantern/wonder-lantern-z30/issues/175) 关注半按预拍摄时如何用一句话确认保留或取消。实验读取本地 WAV，等整句识别完成再提交操作。它不访问相机、麦克风或存储卡。拍手等短促声音的实验见 [#173](https://github.com/WonderLantern/wonder-lantern-z30/pull/173)。

| 口令 | `consensus` | 模拟效果 |
| --- | --- | --- |
| 相机立即拍照 | `shoot` | 按决策时刻确定预拍边界 |
| 相机取消 | `cancel` | 取消当前轮次，丢弃缓存 |
| 其他内容或识别不一致 | `ignore` | 不提交操作，仍可手动控制快门 |

## 试一段语音

在 Linux 或 WSL 的仓库根目录用 Bash 运行。输入是单句、最长 4 秒的 16 kHz 单声道 PCM16 WAV。模型、运行库和语料的生成方式见下文。以下命令先看识别结果，再用同一句话验证 ARM 队列。

```sh
voice=(python -m tools.voice_lab --model build/voice --tinyasr build/tinyasr)
"${voice[@]}" wav build/speech/s065-00.wav
"${voice[@]}" wav build/speech/s065-00.wav --replay
```

`small` 是整数卷积模型的判断。`transcript` 来自带候选词的 [TinyASR](https://github.com/dkaraush/tinyasr) 中文转写。候选词也包括容易混淆的否定句和近音句。仅当整句匹配口令时，另开一个不提供候选词的会话，结果见 `unprompted`。两次转写使用相同的模型，错误可能相关。

`candidate` 用来排查小模型与带提示转写的一致性。`asr` 要求两次转写整句一致。只有 `consensus` 能进入模拟队列，它要求 `small` 和 `asr` 同意相同的动作。未加载 TinyASR 时仅供检查小模型，最终动作固定为 `ignore`。

`--replay` 需要[开发环境](../CONTRIBUTING.md#开发环境)、本地 C 1.20 原厂固件和 ARM 编译器。模拟窗口以**识别完成时刻**为零点。触发拍摄应保留 −300、−10 和 +60 ms 的帧，排除 −301 ms 的帧。取消和忽略都不保存帧。忽略时 `edge` 为 `false`，测试以松手结束。帧、时间和存储均由测试环境模拟。

## 准备运行环境

需要 C 编译器、Git、Cargo（支持 Rust 2024）、gzip 和 Python。以下示例使用 uv 和 Python 3.12。仓库已有虚拟环境时跳过创建步骤，直接激活。

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install -e '.[sound,verify,dev]' numpy sherpa-onnx
uv pip install torch --index-url https://download.pytorch.org/whl/cpu
mkdir -p build
bash research/voice/build_tinyasr.sh build/tinyasr
```

[构建脚本](../research/voice/build_tinyasr.sh)固定 TinyASR 源码版本，只取中文和语音活动检测模型及构建所需文件。安装后识别和合成都在本地完成。训练用 CPU 版 PyTorch，推理无需 PyTorch。各命令使用全新的输出目录。

## 生成训练和验收数据

从 [sherpa-onnx 的 VITS 模型列表](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html)获取 `vits-zh-hf-fanchen-C`。本分支不包含第三方模型、合成 WAV 或训练权重。

```sh
curl -fL https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-zh-hf-fanchen-C.tar.bz2 -o build/vits.tar.bz2
echo '523aae3e6cf1bef3c05e2b0105d1ee15d53987a3bb559f78ba84fb7c4f990bd6  build/vits.tar.bz2' | sha256sum -c -
tar -xjf build/vits.tar.bz2 -C build
tts=build/vits-zh-hf-fanchen-C
python -m research.voice.synthesize "$tts" build/speech
python -m research.voice.synthesize "$tts" build/challenge --challenge
python -m research.voice.train build/speech build/voice
```

可选的 Windows 语料来自本机已安装的简体中文语音，至少需要三种。把 [synthesize.ps1](../research/voice/synthesize.ps1) 和 [prompts.json](../research/voice/prompts.json) 放在同一个 Windows 本地目录，用 Windows PowerShell 5.1 运行 `.\synthesize.ps1 -OutputDirectory .\speech-win`。生成 `build/speech` 时追加 `--windows <speech-win 在 WSL 中的路径>` 即可一起训练。

语料清单 `clips.csv` 标明每条音频所属的音色和分组。训练只读取训练集和开发集的 WAV。开发集校准量化得分差，测试音色与两者隔离。额外验收集使用不同的说话人和干扰句。合成器版本和随机采样会影响波形，复核同一批结果时请保留原始清单和 WAV。

## 复核识别和帧选择

```sh
python -m unittest tests.test_voice_lab
for split in speech challenge; do
    "${voice[@]}" evaluate "build/$split" --save "build/$split-clean"
    for db in 15 7; do
        "${voice[@]}" evaluate "build/$split" --snr "$db" --save "build/$split-snr$db"
    done
done
python -m tools.verify_voice_arm --model build/voice --corpus build/speech --tinyasr build/tinyasr
python -m tools.verify_voice_arm --model build/voice --corpus build/speech --tinyasr build/tinyasr --gcc
python -m tools.verify_voice_arm --model build/voice --corpus build/challenge
python -m tools.verify_voice_arm --model build/voice --corpus build/challenge --gcc
```

`summary.json` 的矩阵以真实标签为行、识别结果为列。`decisions.jsonl` 保存逐条结果。加噪使用整段信号的均方根和固定种子的白噪声。三种条件复用同一组录音，不能当作独立样本相加。

ARM 校验需要 Unicorn、LLVM（包括 LLD、llvm-objcopy 和 llvm-nm）或 GNU Arm Embedded。默认优先使用 LLVM，`--gcc` 指定 GNU。它逐条比较三类整数得分和标签。指定 `--tinyasr` 时，还从开发集各选一条两路同意的样本验证 C 1.20 的 JPEG 队列，覆盖过期、跨轮次、松手、重复提交和手动快门优先。对于只有测试数据的 `build/challenge`，省略 `--tinyasr` 即可只验算分数。

## 独立合成验收

本次训练使用 3,808 段原始输入和 952 段开发数据，训练音色包括 64 种 VITS 和两种 Windows 语音。经过数据增强和补充非语音样本后，共 28,870 条训练输入。先用另一组 2,192 段音频排查提示词导致的误拍，再锁定规则。下表仅统计独立的 `--challenge`，含 24 种新音色、两句口令和 32 句新的非口令。每种噪声条件都包含同样的 960 段原始音频。

| 条件 | 拍摄命中 | 取消命中 | 非口令触发 | 方向相反的动作 |
| --- | ---: | ---: | ---: | ---: |
| 无额外噪声 | 32/96 | 60/96 | 0/768 | 0/192 |
| 信噪比 15 dB | 23/96 | 51/96 | 0/768 | 0/192 |
| 信噪比 7 dB | 13/96 | 48/96 | 0/768 | 0/192 |

无额外噪声时，仅看候选会命中 80 条拍摄和 78 条取消，同时让 4 条非口令触发拍摄。无提示复核阻止了这 4 次误拍，也拒绝了 66 条正确候选。请保留手动快门，勿依赖语音取消。零次误触只适用于这批输入。

## 机身验证边界

整数模型的权重、偏置和移位参数共 6,380 字节，未计入代码、PCM、工作区和栈。TinyASR 留在电脑端。尚未验证照片模式半按时的麦克风输入、机身资源余量、识别延迟或真人口音。不能从仿真结果推断 Z30 已能机内声控拍照。
