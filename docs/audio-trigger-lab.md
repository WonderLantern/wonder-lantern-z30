# 用声音确定预拍摄保留边界（离线实验）

研究问题见 [#172](https://github.com/WonderLantern/wonder-lantern-z30/issues/172)。假定用户已半按、合焦并进入预拍摄，试验一次突响能否替代全按来确定保留边界。工具只读取本地输入，不访问麦克风、相机或存储卡。默认卡包和机身菜单没有变化。

## 回放一轮

在仓库根目录用 Python 3.10 或更高版本运行。三种输入任选一种。

```sh
python tools/audio_trigger_lab.py --demo
python tools/audio_trigger_lab.py --wav clap.wav --low 1024 --high 8192
python tools/audio_trigger_lab.py --levels trace.csv
```

演示输出 `{"trigger_ms": 400}`。时间是首次命中块的起点，相对这轮输入开始计时。未命中时返回 `null`。每轮只取第一个决策。

- WAV 使用单声道或立体声 16 位 PCM，采样率 8–96 kHz，每 10 ms 须为整数个采样点。忽略不足一块的正常尾段。逐声道去直流后计算均方根，取较大值，避免左右反相时抵消。
- CSV 可只留电平，不留录音。首行是 `tick_ms,received_ms,level`。每行依次为块起点、收到完整块的时刻（均为相对本轮开始的整数毫秒）以及同一尺度的电平（0–32767）。例如 `400,417,12000`。每份文件只含一轮，按收到的顺序排列。
- 默认需连续 10 个块不高于低阈值，之后首次达到高阈值时触发。中间电平保留已就绪状态。输入断档后重新累计，忽略乱序、重复及到达时块龄不在 10–30 ms 的数据。阈值是实验参数，未在 Z30 上标定。持续响声开头、风声或操作声也可能越过阈值。

## 验证保留的照片

```sh
python -m unittest tests.test_trigger_rule tests.test_audio_trigger
python -m unittest -v tests.test_precapture_queue.QueueTests -k audio
```

第一条只需标准库。第二条需要[开发环境](../CONTRIBUTING.md#开发环境)、本地 C 1.20 原厂固件及 LLVM（含 LLD、llvm-objcopy、llvm-nm）或 GNU Arm Embedded。确认输出中各项均执行，缺依赖时队列测试会跳过。

Python 计算触发时刻。测试把轮次和时刻交给 Unicorn 中的 `pc_edge`，由现有 ARM 队列决定保存和丢弃。300 ms 测试窗口中，400 ms 的触发应排除 99 ms，保留 100、390 ms 和随后的 430 ms。另测自动静音单拍的停止、设置恢复，以及手动全按、取消和上一轮数据的优先级。这里的帧和时钟均为模拟输入。

## 还缺的机身证据

[尼康说明书](https://onlinemanual.nikonimglib.com/z30/zh-cn/07-03.html)描述了视频模式的麦克风电平。当前 SDK 的 [相机服务](../sdk/include/wl_services.h) 未提供照片模式输入电平，快门声播放也不能证明有采集能力。尚未验证照片取景和半按连拍时的音频输入。

实机第一步只观察电平，分别记录取景、半按和松开时的时间戳、采样间隔、缺块和延迟。先确认输入与预拍队列使用同一时钟、连续拍摄时仍更新，且不影响对焦和拍摄速度，再评估机内触发。收到事件后仍需检查当前轮次、半按状态和队列是否有效。

## Fork 的 ARM 对照实验

[虚拟麦克风与双工具链验证](virtual-mic.md)支持可变长度音频包、突响识别、故障回放和真机电平文件检查。

在开发分支运行 `python -m unittest -v tests.test_precapture_queue.QueueTests -k arm_audio`。需使用前述队列测试环境。实验把独立编译的 [C 代码](../research/precapture/audio_gate.c) 和模拟 PCM 放到同一台 Unicorn 虚拟机，命中时由 ARM 直接调用当前队列的 `pc_edge`。默认构建不链接这份代码。

每次传入一块 10 ms、8–96 kHz、单声道或交错双声道的 16 位有符号 PCM。每一轮都要新建状态，串行传入这一轮的数据。累计平方和使用 64 位，直接比较平方后的阈值。旧轮次、过早或过晚到达的块不触发。即使保存请求输给手动取消，这一轮也不会重试。

实验覆盖右声道突响触发自动静音单拍，以及无效输入、丢块和取消。对照测试用 480 组采样点数、声道、幅度和波形组合逐一比较 Python 与 ARM 版本的决策。仿真无法测量真实麦克风的延迟、机内调度开销或电量消耗。
