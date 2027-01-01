# 声音触发预拍摄的离线验证

目标是半按并进入预拍摄后，用一次突响确定照片保留边界。这里的输入全部由程序合成或从指定的本地文件读入。没有连接机身麦克风，没有改卡包和相机菜单。算法检测短促的声音，不识别口令。

## 快速复现

在仓库根目录运行，回放、批量测试和电平检查只需要 Python 3.10 以上版本和标准库。导出目录须为新目录，避免覆盖已有素材。

```sh
python -m tools.mic_lab demo --save build/mic-demo
python -m tools.mic_lab wav build/mic-demo/clap.wav
python -m tools.mic_lab wav build/mic-demo/distant.wav --quiet-room
python -m tools.mic_lab inspect build/mic-demo/clap.csv
python -m tools.mic_lab bench --trials 320 --seed 71000 --jobs 5 --save build/mic-eval
```

- `demo` 导出每个场景的 WAV、时间戳电平 CSV、逐例结果和汇总。信号模型见 [virtual_mic.py](../research/precapture/virtual_mic.py)。样本包含高电平突响，回放命令只做计算，不播放声音。
- `wav` 按每 10 ms 正好收到一块重放。WAV 没有数据包到达时间，故确认时刻可能与带延迟的仿真不同。保留边界为 `trigger_ms`，收到足够证据的时刻为 `decision_ms`。两者均相对本轮起点。未命中时为 `null`。
- `inspect` 检查[电平文件](audio-trigger-lab.md#回放一轮)的节拍和到达时间。每个文件单独从零开始。报告列出缺块、乱序、延迟及电平是否恒定。时序不合格时退出码为 1。全零数据也可能有规律地到达，`timing_ok` 只描述时序。
- `bench` 为每个场景生成指定次数的不同样本，改变采样率、声道、背景噪声、增益、衰减、频率、回声、滤波和交付延迟。`results.csv` 保留每次输入参数与结果。重复同一批次并加 `--quiet-room` 可以对比安静环境档。
- 目标命中要求边界与合成起音相差不超过 10 ms。汇总的 `all_targets` 包括远处轻拍，`all_disturbances` 包括按键、宽频开关声和突然出现的持续噪声。`local_noise` 单独列出操作通知不同延迟下的误触。通知时间来自模拟器，未在机身测量。

## 从输入到照片

[输入适配器](../research/precapture/mic_stream.h)只接收交错有符号 PCM16。音频包长度可以变化，位置用本轮的 10 ms 块编号和块内采样帧偏移表示。每个采样帧包含所有声道。每轮只使用一种采样率和声道数，调用者须串行交付，使用与预拍摄相同的毫秒时钟。

1. 队列进入有效预拍摄后，用本轮标识和起始时刻调用 `mic_begin`。只在确有输入时调用 `mic_push`。旧轮次、提前到达、重复和倒序的数据不会参与决策。断流时丢弃残块，重新累计安静时间。
2. [检测器](../research/precapture/mic_stream.c)逐声道计算短时差分能量，检查起音、双向变化、频率分布和衰减。起音跨块时会检查后半块。保留边界取起音位置，不能用最后收到数据的时刻代替。超时放弃，避免在队列丢弃旧帧后追认。
3. 如果有已知的机内操作，`mic_inhibit` 可以取消尚未确认的信号并屏蔽指定时间。释放半按或切换模式时调用 `mic_stop`。这些通知需要来自机身，模拟器不能证明它们实际可得。
4. 每轮最多向 [pc_edge](../research/precapture/jpeg_queue.c) 提交一次。已受理的手动全按或取消优先。关闭麦克风输入后，已有预拍摄控制器仍自行处理停止、存储及设置恢复。

只有电平时可运行[固定电平规则](audio-trigger-lab.md)。电平无法复原 PCM 中的频率和波形信息。近距离机械撞击可能很像拍手，远处轻拍也可能低于噪声底，合成集的命中率不能当作实拍准确率。

## 验证 ARM 实现

```sh
python -m unittest tests.test_trigger_rule tests.test_audio_trigger tests.test_virtual_mic tests.test_mic_lab
python -m unittest -v tests.test_precapture_queue.QueueTests -k audio
python -m tools.verify_mic_qemu
python -m tools.verify_mic_qemu --gcc
```

后面三项需要[本地开发环境](../CONTRIBUTING.md#开发环境)。Unicorn 运行预拍摄队列及相应原厂代码，检查保留和回退的帧、设置恢复及用户抢先操作。请检查跳过项。

QEMU 命令在 Linux 或 WSL 运行。默认使用同级 `z30-qemu` 编译好的模拟器及本地 C1.20 MAIN，可用 `--qemu` 和 `--firmware` 指定。测试程序把合成包载入模拟 RAM，运行 ARM 检测器和预拍摄队列入口，通过虚拟串口返回触发次数、边界、确认时刻，逐项与 [Python 参考实现](../research/precapture/impact.py) 比较。它不模拟物理麦克风电路、传感器或实际任务延迟。固件和生成的二进制仅留本机。

## 第一次真机接入

先在照片取景、半按预拍和释放后三个阶段观察输入是否可用。优先保留时间戳与电平，分别用 `inspect` 检查，比较安静和突响时电平是否变化。若只有视频模式可读、时钟无法对齐或预拍摄期间断流，保持输入关闭。确认数据来源后再测按键通知、误拍、对焦、帧率和耗电。当前没有可安装的声音触发包。
