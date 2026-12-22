# 惯性传感器元数据（imu-embedding）

可选预设，不在 `full` 里。录像时把机身陀螺仪、加速度计和逐帧焦距记下来，录完后作为一条 [Gyroflow](https://gyroflow.xyz) 元数据轨道写进视频文件本身，供后期增稳。机内画面不做任何改动，也没有菜单项。

**与 `gyro-evr` 互斥**：两者要用同一个 IMU、同一个 IMU 任务钩子和同一个内置模块（上限 32 KB，只放得下一个），使用上也没有必要同时出现。和 `full` 一起选时替换 `full` 里的 `gyro-evr`（与 `nef-uncompressed` 替换 `nef-menu` 的做法相同）；与 `gyro-evr` 同时点名则拒绝构建。

**状态**：v1。当前构建 SHA-256 `51371cf7f26e804e424b9fbc13645a454b93f842f1c1894c4f3c79d1e6d5cc8a`（载荷 27396 字节，SHA-256 `d526c31e…`），2026-11-28 起每帧写曝光时间、帧时间是读出时刻（见[曝光时间](#曝光时间)）。只在作者的一台 Z30（固件 C 1.20）上，用 NIKKOR Z DX 12-28mm f/3.5-5.6 PZ VR 和 NIKKOR Z 24-120mm f/4 S 两支镜头实测过；这份构建已上机（2026-12-02，DSC_8306–8310，见[验证](#验证)里的相机记录）。它与之前上机的 `6b6859b03c3cfbc6ac71719f24fc282e9b93c3fc68145eea9c5974d505dfc7ea`（载荷 26788 字节，2026-11-28，DSC_8240、8241）只差三处：嵌入写到一半失败时的处理（见[嵌入](#嵌入)）、陀螺仪配置或恢复的写入失败时重写、盒子长度检查不会溢出。刷入修改过的固件有损坏相机的风险，使用前请先读[验证](#验证)里"没有验证的"。

## 它做什么

- **始终开启，没有菜单项。** 只要有片段在录就记录。
- **采样**：陀螺仪（ICM-42605）和加速度计，200 Hz；每帧一个样本，样本里有这一帧的读出时刻、曝光时间、焦距和这一帧时段内的全部 IMU 读数。
- **录制期间**：原始读数（每条 20 字节，约 4 KB/秒）和焦距、曝光时间的变化写进同一文件夹的临时文件 `DSC_nnnn.~GY`（录制中的视频文件归原厂写入任务管，不去碰它）。
- **录完以后**：原厂收尾、把 `.~OV` 改名为 `.MOV` 之后，IMU 任务按视频轨道的帧数生成每帧的样本，追加到 MOV 末尾，成功后删掉临时文件。失败时临时文件留在卡上，原厂部分一个字节都不改：开始写之前就失败（文件不对、临时文件读不回等）时 MOV 保持原样；写到一半失败（例如卡满）时，已经写进去的部分变成文件末尾的一个 `free` 盒子，MOV 仍是完整合法的文件，相机照常回放（见[嵌入](#嵌入)）。原因写在这一段的诊断文件里（需要先开启诊断文件，否则只能从 `.~GY` 还在、视频没有轨道看出失败）。
- **原厂文件一个字节都不改**：轨道放在原厂文件后面（见[文件里写了什么](#文件里写了什么)）。相机可照常回放、删除这段视频。
- **体积**：24/25/30p 每帧 640 字节（30p 约 19 KB/秒），50/60p 512 字节，100/120p 和慢动作 384 字节（120p 约 46 KB/秒）。
- **嵌入耗时**：1 分 23 秒的 4K 片段 0.82 秒，5 分钟 4.7 GB 的 4K 片段 3.6 秒。嵌入期间如果相机开始录下一段，嵌入在下一帧停下，让 IMU 任务先去记新片段，等它录完再接着做。
- **分段**：FAT32 卡上超过 4 GB 原厂会分段，每段各有自己的轨道（第一段要等停止录像、改名之后才写入）。exFAT 卡不分段，单个片段超过 4 GB 照样嵌入。
- **诊断文件默认关闭**：卡根目录放一个名为 `WL-GLOG.ON` 的文件（内容随意，空文件即可）就开启，删掉就关闭，不用重刷固件，见[诊断文件](#诊断文件)。开启后每段一份 `WL-GLOG-DSC_nnnn.TXT`，不覆盖。

## 预设组合

| 选择 | 结果 | 改动的原厂位置 |
| --- | --- | --- |
| `imu-embedding` | 独立载荷：只记录，不稳像；不需要扩展菜单框架 | IMU 任务钩子 `0x1021C360`、逐帧钩子 `0x1015E6E4` |
| `full imu-embedding` | `full` 去掉 `gyro-evr`，加上 `imu-embedding` | 同上，加上 `full` 其余功能的位置 |
| `gyro-evr imu-embedding`（或再加 `full`） | 拒绝构建："imu-embedding and gyro-evr exclude each other" | — |
| `gyro-evr` | 与以前完全相同（载荷 SHA-256 `f64d2d15…`） | e-VR 两处 + IMU 任务钩子 |

## 怎么用

1. 构建（输出目录要先建好，构建器不覆盖已有文件）：

   ```powershell
   python patch.py imu-embedding --source path/to/Z_30_0120.bin --output output/<新目录>/EG209020.BIN
   # full 的其余功能加上 imu-embedding（不含 gyro-evr）：
   python patch.py full imu-embedding --source path/to/Z_30_0120.bin --output output/<新目录>/EG209020.BIN
   ```

2. 拍摄时**关闭电子减震（e-VR）和镜头 VR**。Gyroflow 用陀螺仪数据推算机身转动，否则画面里已经被稳过的部分会被重复修正。
3. **开拍后先拿稳约 0.6 秒**（三脚架或手持不动都行）。零飘取自这段（开启诊断文件时 `bias_source` 为 3）。开头就在动时，用卡上 `WL-GYROZ.CFG` 的零飘（与 `gyro-evr` 共用，静止校准过才会写入），再没有就取开头 3 个窗口里最稳的一个，误差可能有 1 度/秒左右。
4. **停止录像后稍等再拔卡**：轨道是在原厂改名之后才写进去的，长片段要多拷一会儿（开启诊断文件时 `embed` 行记了耗时）。关机和电池用尽后的处理跟原厂一致（见[掉电](#掉电)）。
5. 用 Gyroflow 打开相机拷出的 MOV，不用改文件。telemetry-parser 从 `0c14d5e`（2026-12-02，"Move protobuf check first in the list"）起先试 GyroflowProtobuf 解析器（见 [Gyroflow 的行为](#gyroflow-的行为)），带这个改动的 Gyroflow 直接读出轨道：读出时间自动生效，**不需要同步**，慢动作（拍摄帧率 / 文件帧率）由文件给出；**不选镜头配置时**逐帧焦距也由文件给出（见下面的镜头配置）。片段里的 Nikon 标签照常可读。

   ```sh
   python research/imu_embedding/imu_embedding_track.py DSC_0001.MOV                       # 检查轨道
   python research/imu_embedding/imu_embedding_track.py DSC_0001.MOV --gcsv DSC_0001.gcsv   # 导出 gcsv
   python research/imu_embedding/imu_embedding_track.py DSC_0001.MOV --hide-nctg DSC_0001_gf.MOV   # 已弃用
   ```

   - 第一条命令报告帧数、每帧的 IMU 样本数、缺口、焦距范围，并核对样本数等于视频帧数。
   - `--gcsv` 导出 gcsv，用法见[附：gcsv 导出](#附gcsv-导出)。
   - `--hide-nctg`（**已弃用**）另存一份把 `NCTG` 改名为 `XCTG` 的副本，只给 Gyroflow 1.7.1 及更早的版本用：它们的 telemetry-parser（0.4）先用 Nikon 解析器，读不到原样片段里的轨道。副本只用于测试，里面的 Nikon 标签读不到了。用这个选项时工具会提示它已弃用；以后的版本可能去掉。
   - **镜头配置：一般不要选。** 不选时 Gyroflow 逐帧按文件里的焦距算像素焦距（焦距 × 画面宽 / 传感器宽），变焦也跟得上；**选了任何镜头配置，它就整段按配置的焦距算，文件里的焦距不再起作用**（见[Gyroflow 的行为](#gyroflow-的行为)）。配置的焦距和实际差多少倍，增稳量就差多少倍：120 mm 的片段配 12 mm 的配置，只补偿了约十分之一，增稳后和原片差不多。只有整段都在同一焦距、又有这个焦距的配置时才值得选；12-28mm 在 12 mm、4K 时可选 "Nikon Z30 · Z DX 12-28mm f/3.5-5.6 PZ VR · 4K 29.97"（焦距 1945 像素，与 12 mm / 23.5 mm × 3840 = 1961 吻合；它的畸变系数接近理想的无畸变直线镜头，说明机内已经做过畸变校正）。
   - **快门**：增稳后拖影会跟着晃。1/30、1/50 秒的片段，静止画面里也能看到拖影在抖；建议 1/120 秒或更快（必要时加 ND），长焦更要快：120 mm、1/50 秒手持，每帧拖影中位数约 7.5 像素（4K），1/250 秒约 1.5 像素。现在每帧写了曝光时间，快门怎么设陀螺仪都对得上。
6. 内部测试构建录的片段可以修复：`imu_embedding_track.py 片段.MOV --repair 新文件.MOV`。副本是上面的布局，相机能放；选项 `--rebase`（时间改成从第一帧起算）、`--focal-mm F`（焦距为 0 时填入，没有时从片段的焦距标签补）、`--drop-first N`、`--chunk-starts`（早期构建的帧偏移和缓存问题）。

## 文件里写了什么

原厂写好的文件原样不动，后面追加两个顶层盒子：

```text
ftyp | moov（原厂）| free | mdat（原厂）| mdat（样本，64 位头）| moov（原厂的轨道 + 我们的 trak）
```

第二个 `moov` 是完整的：先是原厂 `moov` 里 `udta` 之前的全部盒子（`mvhd` 和相机的各条 `trak`，块偏移是绝对位置，照抄仍然有效；副本里的 `next_track_ID` 加 1），最后是我们的 `trak`，轨道号取原厂的 `next_track_ID`。原厂 `moov` 不改。

2026-12-22 之前的第二个 `moov` 只有我们的 `trak`。PotPlayer 采用文件里最后一个 `moov`，看不到视频轨道就报"在开始播放时发生了问题"（DSC_2115 实测；补上原厂轨道后正常播放）。已经录好的片段用 `imu_embedding_track.py 片段.MOV --full-moov 输出.MOV` 转换。

| 读取方 | 怎么对待这两个盒子 |
| --- | --- |
| 机内回放 | 读到原厂 `moov` 和 `mdat` 就停，后面的读不到（原因见[相机播放器的读取规则](#相机播放器的读取规则)） |
| ffmpeg | 跳过第二个 `moov`（"Found duplicated MOOV Atom. Skipped it"），看到的就是原厂文件 |
| AVFoundation（`avconvert`） | 读第一个 `moov`，转码正常 |
| PotPlayer | 采用最后一个 `moov`；它是完整的才能播放 |
| telemetry-parser / Gyroflow | 用的 mp4parse 分支明确支持合并多个 `moov`，第二个 `moov` 里的 `trak` 加进轨道列表，`meta` 处理器照常找到 |

### 轨道格式

Gyroflow 给厂商用的通用格式（telemetry-parser `src/gyroflow/gyroflow.proto`，[文档](https://docs.gyroflow.xyz/app/technical-details/gyroflow-protobuf)）：一条 `meta` 处理器的轨道，样本描述 `gpmd`，名字 `GyroflowTelemetry`，每个视频帧一个样本，是一条 `Main` 消息（proto3 编码），大小固定，末尾用字段 100（bytes，全 0）补齐，读取方当作未知字段跳过。嵌套消息的长度一律写成 2 字节 varint（小于 128 时是非最简编码，protobuf 允许，telemetry-parser 读取正常）。参考实现是 telemetry-parser 的 `bin/gyroflow_proto_inject`。

| 字段 | 内容 |
| --- | --- |
| `magic_string`、`protocol_version` | `GyroflowProtobuf`、1 |
| `header`（只在第一个样本） | `CameraMetadata`：`Nikon`、`Z 30`、固件 `C1.20 Wonder Lantern`、像素间距 4196 nm、传感器 5600 × 3728 像素、裁切系数 1.53、`imu_orientation` `XYZ`。`ClipMetadata`：宽、高（取自视频轨道的 `tkhd`）；`duration_us` = 帧数 × 拍摄帧周期（真实时长）；`record_frame_rate`、`sensor_frame_rate` 拍摄帧率；`file_frame_rate` = 视频轨道 timescale / 帧长；`imu_sample_rate`；`frame_readout_time_us`（4K 21000、1080p 9000，Gyroflow 的 Z30 数据） |
| `frame` | `start_timestamp_us` / `end_timestamp_us`：第一行、最后一行的读出时刻 = k × T + D ∓ 读出时间/2（从片段第一帧的原厂帧时间起算的 µs，T 是拍摄帧周期，D 见[读出时刻](#读出时刻)）；`frame_number` 从 1 起；`exposure_time_us` 这一帧的曝光时间（上一帧元数据的 +0x2B00，见[曝光时间](#曝光时间)；读不到时用片段的曝光时间标签，都没有时不写）；裁切区 `0, 289, 5600, 3150`（传感器上的 16:9 视频区，telemetry-parser 用它和像素间距、画面宽度算像素焦距）；`lens.focal_length_mm` 逐帧焦距（见[焦距](#焦距)；都没有时不写这个字段，Gyroflow 用镜头配置）；`imu`：这一帧区间 [中心 − T/2, 中心 + T/2) 里的样本，每个有 `sample_timestamp_us`（与帧同一时间轴）、陀螺仪 度/秒（已减本段零飘）、加速度 m/s² |

- Gyroflow 把每一行的拍摄时刻算成它的读出时刻 − 曝光时间/2（`gyroflow.proto` 的约定），所以快门怎么变都对得上（见[曝光时间](#曝光时间)）。2026-11-28 之前的构建不写曝光时间，帧时间里含着标定时的半个曝光时间（用的是下面的旧常数）。
- 一帧装不下的 IMU 样本会截掉（诊断文件的 `cut`）；200 Hz 下每帧最多约 7 个，640 / 512 / 384 字节分别能装 13 / 10 / 7 个。
- `trak`（382 字节）：`tkhd`（轨道号 = 原厂 `mvhd` 的 `next_track_ID`，时长 = 影片时长）、`mdhd`（timescale、帧长取自视频轨道）、`hdlr` `meta` "GyroflowTelemetry"、`nmhd`、`dinf/dref/url `、`stsd` 一项 `gpmd`、`stts` 一项（帧数 × 帧长）、`stsc` 一项（全部样本一个块）、`stsz` 统一大小、`co64` 指向追加的 `mdat`（64 位头）的数据开头。

## 研究成果

下面按主题记录这个功能背后查清楚的东西。"实测"是在相机上看到的；"推断"是只有代码依据。地址都是 C 1.20 的。

### 传感器与原厂的用法

- 机身有一颗 ICM-42605（I2C 地址 0x68）。原厂 IMU 任务每 50 ms 只读加速度计（`ACCEL_DATA` 0x1F 起 6 字节，`ACCEL_CONFIG0` = `0x6B`，±2 g，12.5 Hz），用来判断相机方向（水平仪、竖拍）。**陀螺仪是关着的**（`PWR_MGMT0` 的陀螺仪位要我们自己打开）。静止时加速度模长 1.00 g，重力在传感器 X 轴上。
- 电子减震靠画面光流（`gyro-evr` 才把它换成陀螺仪），镜头 VR 用镜头里自己的传感器。所以没有可以照抄的原厂陀螺仪数据通路，我们读 FIFO 的方式就是唯一的来源。
- 我们的配置：`GYRO_CONFIG0` = `0x47`（±500 度/秒、200 Hz），65.5 LSB/(度/秒)；FIFO 流模式，8 字节包（包头 `0x20`–`0x23`），2048 字节的 FIFO 可放 255 个包，200 Hz 下能缓冲 1.275 秒，超过就丢掉最旧的。记录时 IMU 任务周期缩到 10 ms，不记录时恢复原厂寄存器和周期。
- **加速度**不另读 I2C，用的是原厂 IMU 任务在我们钩子之前刚做的那次读取（原样存在 `[IMU_ROOT+4] + 0x22`，字节序按 `INTF_CONFIG0` 第 4 位）。每个 IMU 周期（10 ms）更新一次，这一周期的陀螺仪样本都用这一组值；Gyroflow 只用它判断重力方向，足够。
- 原厂 IMU 任务循环（`0x1021C27C`）：睡 `cfg->period` → 读加速度 → 我们的钩子 → 加速度环形缓冲 → 方向判断（`0x1021B5F6`，变化时调 `IMU_ROOT+0x24` 上登记的回调）→ 周期回调（`0x1021B5A8`：`0xC1D412A8` 起 3 个 {函数, 间隔, 计数} 槽）。`0x1022FCD6` 把大事件分发函数 `0x1022C4B8` 同时登记成方向回调和 200 ms 的周期回调。原厂读加速度一旦失败，任务进入每 1000 ms 睡一次的循环（`0x1021C576`），我们遇到失败时只让出这一个周期。
- 陀螺仪零飘、启动瞬态见[零飘](#零飘)。

### 录像起止怎么判断

不挂原厂代码，而是在 IMU 任务里**轮询原厂影片写入任务（MOVFS）自己维护的状态**（早期挂录像钩子的尝试在实机上检测不到录像结束）。完整的录像文件调用链记在[视频方向](video-rotation.md#录像文件写入的上层调用链)里，这里只列轮询用到的部分。

| 原厂位置 | 静态分析结论 |
| --- | --- |
| `0x102CAFD8` | MOVFS 初始化：`*(0xC1810EE4) = S`（`S` 在静态区 `0xC1F4A178` = 事件对象 `0xC1F4A138 + 0x40`），清零 `0x9C8` 字节 |
| `0x102CAA26` / `0x102CA3B2` | 开始 / 续写下一个文件：`S[0]`（打开的文件数）加 1，`S[1]` = 新文件序号；把路径 `strncpy` 进 `ctx(id)+0x64`，再 `0x102EB8B6(ctx+0x64, ctx)` 打开文件 |
| `0x102CB48E` | `ctx(id) = S + id*0x88 + 0x3F0`（`id <= S[2]`，`S[2]` 最大 10） |
| `0x102CA21A` | 按请求里的序号收尾（写 moov、关闭），最后 `S[0]` 减 1 |
| `0x11679AB0`、`0x102B9E24`、`0x10461692` | 扩展名表 `JPG NEF TIF NDF AVI MOV MP4 WAV ~OV ~P4 TMP`；录制中文件名是 `DSC_nnnn.~OV` / `.~P4`，停止后由 `0x10461692` 改名为 `.MOV` / `.MP4` |

每个 IMU 周期读 `S = *(0xC1810EE4)`；`1 <= S[0] <= 10` 且 `ctx(S[1])+0x64` 是合法的片段路径（32 字节内结束、含文件夹、扩展名 `~OV`/`~P4`/`MOV`/`MP4`）时视为在录。

- **开始**：同一条最新路径**连续两个周期**都看到才开始。原厂先把计数加 1、几条指令后才复制路径；`ctx(1)` 会被下一段复用，这几微秒里里面还是上一段的路径。读两次排除这个窗口。
- **结束**：`S[0]` 变 0，或者最新文件换了（分段）。分段时第一段的收尾只把 `S[0]` 从 2 减到 1，`S[1]` 仍指向第二段，第二段的记录不受影响。
- **机内编辑另存**（`0x102EA4CC` 一路）不经过 `S`，不会被记录。
- 不挂钩的原因：页 0 菜单记录 `0xC1832D24` 里能放 RAM 标志字的空位已经用完（分配表见[陀螺仪电子防抖](gyro-evr.md#内部接口)），EG 映射又是只读的；轮询只读内存，不改原厂代码。构建时 `imu_embedding.check_stock()` 核对轮询依赖的原厂字面量和指令字节，不符就拒绝构建。

### 帧和时间

**逐帧例程。** 原厂每帧处理流程 `0x1015DF9E` 对帧元数据首字节为 1 的帧调用 `0x102872F8`（经跳板 `0x104762A8`；`gyro-evr` 挂钩的 e-VR 也在这条流程上，帧上下文 +0x144 是同一块元数据）：

- 每帧把时间码写进帧元数据（+0x482..+0x485 时、分、秒、帧，+0x488 帧数）。
- 状态字节为 1、上下文 +0x30 不为 0 时（`0x102874E8`），已录帧计数 `REC_COUNT`（`0xC18C9D70 + 0x10`）加 1。**这才是"这一帧进了文件"的判据**。元数据 +0x480 不是录制标志：25p 下它从不为 1，片段前后、两段之间还会有几帧甚至几百帧为 1。
- 计数变成 1 的那一帧是本段第一帧：读元数据 +0x1758 的 64 位时间戳（微秒，与陀螺仪样本同一个时钟 `0x101D8300`）交给 `0x101E72B2`；时间码开着时把起始时间码交给录像任务（`0x102AD980` 事件 0x40 → MOVFS `0x102CB458`：`S + 0x3E4` = 起始帧数，`S + 0x3E0` = 时间码模式，再调封装器 `0x102ECC38` 填 `tmcd` 字段）；并把这一帧 0x2D48 字节的元数据复制到 `0xC2908B40`（"首帧副本"），非第一帧不复制。所以 `0xC2908B40 + 0x1758` 就是这一段第一帧的时间，相当于 Sony 的 `FirstFrameTimestamp`；这个流程不依赖时间码设置。
- 实测（Z30）：`REC_COUNT` 数的是视频帧（120p 下每次看到它涨约 4），文件最后一帧之后还会多数约 19–29 帧。

**取帧的做法。** 逐帧钩子的桩代码（`0x1015E6E4` 处原来是 `mov r0, r4; bl 0x104762A8; b 0x1015E6F6`）先调用原厂例程，再调用模块的 `imu_frame_hook()`：计数和上一帧不同才算这一段的帧，把计数、+0x1758 的时间、屏幕显示的焦距和 +0x2B00 的曝光时间放进 1024 项的无锁环，IMU 任务每个周期开头和末尾取出，只记下本段第一个和最后一个计数帧（计数和时间）以及焦距、曝光时间的变化；计数不增或时间倒退的是别的录像的，丢掉。模块没启动时桩只多几条比较。

**第一帧时间 t1**（诊断文件的 `first_time`）：`frame1`（计数 1 那一帧的时间，模块在片段开始前就在运行）、`first_frame_copy`（模块启动得晚，用首帧副本的时间）、`extrapolated`（首帧副本也没有，从看到的第一个计数帧按周期往回推）、`split_part`（4 GB 分段的后一段，从它自己的第一个计数帧起）。

**每个视频帧的时间。** 嵌入时视频帧数取自视频轨道，`ratio = round(视频帧数 / 计数帧数)`（限制在 1–8），拍摄帧周期 T = 计数帧的平均周期 ÷ ratio（计数帧不到 2 个时用文件帧率）。第 k 帧首行 = k·T + C − R/2，IMU 样本 = 样本时刻 − t1，都是从片段第一帧起算的微秒。相机上 `ratio` 总是 1；这套算法对"每个计数帧对应 2 / 4 个视频帧"的情形也成立（模拟器里验证过）。慢动作的文件帧率与拍摄帧率不同，`record_frame_rate` = 1/T，`file_frame_rate` 取自视频轨道。

**读出时刻。** <a id="读出时刻"></a>D = 从原厂帧时间到这一帧中间一行读出的时间，等于一个拍摄帧周期加上一个按分辨率的固定延迟 K，与快门、播放帧率无关，慢动作与同拍摄帧率的普通模式一致：

| 分辨率 | K | D（例） | 读出时间 R | 样本大小 |
| --- | --- | --- | --- | --- |
| 4K | 18.6 ms | 29.97p 52.0 ms，25p 58.6 ms | 21 ms | 640 B |
| Open Gate 3072×2048 | 18.6 ms（沿用 4K，未实测） | 同 4K | 23.9 ms（按 4K 行时间推算，未实测） | 640 B |
| 1080p | 11 ms | 29.97p 44.4 ms，59.94p 27.7 ms，119.88p 与慢动作 19.3 ms | 9 ms | 24–30p 640 B，50/60p 512 B，100/120p 与慢动作 384 B |

K 由以前按模式标定的中心常数 C（按 Gyroflow 自己的同步结果，4K 走动片段按 C = 37 / 42 / 47 / 52 ms 分别渲染，42 ms 的残余抖动最小）换算而来：C = T + K − 标定时的曝光/2。旧常数（`--repair` 换算旧片段时用）：4K 42 ms；1080p 24–30p 35 ms、50/60p 22 ms、100/120p 与慢动作 17 ms。

**曝光时间。** <a id="曝光时间"></a>

- **为什么有关。** 原厂帧时间戳和传感器的读出锁在一起，与快门无关；电子快门靠推迟每一行的开始曝光来缩短曝光，曝光在读出那一刻结束。所以每一行画面的有效时刻是它的读出时刻减去半个曝光时间：快门越快，画面越靠后。以前的轨道只写了固定的 C，快门从标定时的 E₀ 变成 E，画面就比轨道认为的晚 (E₀ − E) / 2。
- **固件里能看到的。**
  - 时间戳是 ARM 通用定时器（`0x101D8300`：CNTPCT ÷ 48，µs）。帧元数据的 +0x1758 由 `0x10073084` / `0x101634D8` 从两个时间结构（`0xC18C72A8 + 0x20`、`0xC18A6A90 + 0x10`）拷进来，这两个结构是图像处理一侧通过消息填的，主 CPU 代码里没有直接写它们的地方。帧元数据里没有别的时间戳（+0x1758 前后 300 ms 内找不到第二个），原厂也没有按曝光修正这个时间。
  - **每帧元数据里有曝光时间**：+0x2B00（u16）= 192 × log2(1/曝光秒数)，即 1/192 档为单位（WL-META 转储：1/25 → 891、1/50 → 1083、1/100 → 1275、1/200 → 1472，1/200 实为 1/203.2，即尼康 1/3 档的真实值）；+0x2B40、+0x2BD8、+0x2C0C 是同样的值。测过的片段快门都固定，自动曝光时哪一份是当帧实际用的，还没有验证。
- **实测。** 用画面光流对 39 段片段逐段量陀螺仪与画面的时间差（`D` = 画面中部的读出时刻在原厂帧时间之后多少；工具相对 Gyroflow 的最优点约有 +2.5 ms 的系统偏差，比较的是差值）：
  - 4K 29.97p，21 段，快门 1/250 到 1/30：不计曝光时，时间差随曝光时间的斜率是 −0.47（95% 区间 −0.60 到 −0.35），理论值 −0.5；减去 E/2 后各段的离散从 4.1 ms 降到 1.7 ms。
  - 1080p，10 段，24 到 120 fps（含慢动作），快门 1/200 到 1/25：`D − T` = 13.0 ± 1.4 ms，各帧率一样。
  - 旧常数 C 都能写成 C = T + K − E₀/2：1080p 的 K 为 10.3–11.6 ms（30p、1/50：35 + 10 − 33.4；60p、1/100：22 + 5 − 16.7；120p、1/200：17 + 2.5 − 8.3），4K 的 K 为 18.6 ms（42 + 10 − 33.4）。也就是说，按帧率分档的 C 只是"一个帧周期 + 一个按分辨率的固定延迟 − 标定时的半个曝光"。
- **Gyroflow 这边**：`gyroflow.proto` 规定 `start_timestamp_us` 是第一行的**读出**时刻，并写 `exposure_time_us`（字段 5），由读取方减去半个曝光时间得到曝光中点（Gyroflow 的 `gyroflow_proto_time_offset`：首帧时间 − 曝光/2 + 读出/2）。Gyroflow 1.7.1 实测会用它：给 DSC_8216 的副本写一个 20 ms 的曝光时间，其他不变，增稳结果与把陀螺仪挪 10 ms 一样（每帧残余 2.08 / 1.94 与 2.11 / 1.95 像素）。
- **结论：不需要按快门分档标定。** 现在按协议写：每帧首行读出时刻 = 原厂帧时间 + T + K − R/2（[读出时刻](#读出时刻)），再写这一帧的曝光时间（帧钩子每帧读 +0x2B00，与焦距一起记进临时文件，嵌入时焦距从它那一帧、曝光从下一帧起生效；第一帧的值与片段的曝光时间标签相差超过 1/16 或读不到时，整段用标签）。
- **用真实片段核对**（`--repair` 按同样的规则改写以前录的片段，Gyroflow 1.7.1 不选镜头配置渲染）：DSC_8216（120 mm、1/50 秒）与旧轨道一样（每帧残余 1.22 / 1.03 像素，旧 1.19 / 1.03）；DSC_8217（120 mm、1/500 秒，校准板）垂直残余从 3.6 降到 1.5 像素，比手动把陀螺仪挪 −9 ms 的 2.2 还好。
- **相机上（DSC_8238）**：4K 29.97p、24 mm、M 模式，录像中把快门从 1/30 逐级改到 1/512（12 次，约每 2 秒一次），手持大幅晃动。轨道逐帧记下了全部 12 次变化（诊断文件 `exposure,…,live_changes,12,…,used,live`）。按快门分 13 段量陀螺仪与画面的时间差（光流相关系数都约 1.00）：按读出时刻 − 曝光/2，各段在 +0.5～+2.5 ms（标准差 0.6 ms，随曝光的斜率 0.00）；不计曝光时从 −15.8 ms 变到 +0.3 ms，斜率 −0.51。即快门怎么变都不需要同步。
- **帧元数据里的曝光是下一帧的**（DSC_8239：4K 29.97p、24 mm、M 模式、**关掉自动 ISO**，同样从 1/30 逐级改到 1/512）：12 次改快门，画面每次都整帧变暗 8.7–15.4 个灰度级（相邻帧之间的起伏 0.1–0.8），**每次都在轨道变化帧的后一帧**（那时的构建让曝光从元数据变化的那一帧起生效），画面上、中、下三条一起变，没有半帧新半帧旧。波轮的咔哒声（音轨里比底噪高 100–850 倍）在轨道变化前 0.5–2.2 帧。即 +0x2B00 是相机这一帧发出、下一帧才用上的快门；现在的固件让曝光变化晚一个拍摄周期生效。DSC_8238（开着自动 ISO）只有第一次改快门看得出亮度台阶，也是后一帧。
- **60p、120p 上核对**（现在的固件，1080p、24 mm、M 模式、关掉自动 ISO）：DSC_8240（119.88p，1/120 → 1/512，6 次）、DSC_8241（59.94p，1/60 → 1/512，9 次）。帧钩子在这两个模式下每 4 / 2 个视频帧才跑一次，但 15 次改快门里，画面变暗的帧**全部与轨道曝光变化的帧重合**（差 0 帧），即"晚一个拍摄周期"在高帧率下也对。分段同步（只用光流可靠的帧）：按读出时刻 − 曝光/2，DSC_8240 各段平均 +0.1 ms、标准差 0.7 ms，DSC_8241 平均 +1.2 ms、标准差 1.6 ms；不计曝光时分别跨 4.3、5.8 ms（这两个模式的曝光最长只有 8.3 / 16.7 ms，差别本来就小）。1080p 的 K = 11 ms 在 60p、120p 上也对。慢动作没有测。
- **两段的同步**（只用光流可靠的帧，有效特征点 ≥ 300；画面一糊、特征点只剩几十个时，光流量出的时间差会偏到 −5～−10 ms，那是测量问题）：按读出时刻 − 曝光/2，DSC_8238 各段平均 +0.0 ms、标准差 1.3 ms，DSC_8239 平均 +0.7 ms、标准差 1.3 ms，随曝光的斜率都是 +0.09；不计曝光时两段的斜率都是 −0.41，跨度 12–13 ms。
- 4K 25p / 23.976p 只各有一段（DSC_8180、8181），两段的 D 相差约 12 ms，K 要用这两个模式重测。

模式按帧宽和拍摄周期判断。**帧宽取自视频轨道的 `tkhd`**：录像器的帧宽字段（`0xC1F696D4 + 0x15C`）在片段结束时已经变回 1920，4K 片段读它会用 1080p 的 C 和读出时间（偏差 +11～+16 ms）。

**偏差的测量。** `imu_embedding_sync.py` 用画面本身核对：OpenCV 逐帧估计画面平移和旋转，与扣掉零飘的陀螺仪做互相关，报告每个运动对应的传感器轴、符号和时间偏差（`gyro 时间 = 画面时间 + 偏差`）。这个工具给出的偏差与 Gyroflow 同步结果的关系约为 Gyroflow ≈ 5.5 ms − 工具偏差，所以工具偏差在 +5 ms 附近就是 Gyroflow 偏移为 0。

**时间码**开关对首帧时间没有影响（首帧时间戳与画面实测偏差的差值，开关两种状态相差 1.2 ms）。

### 零飘

- 这台机身静止时三轴恒为约 15.5 / 29.6 / −19.6 度/秒（每 0.5 秒窗口的抖动只有 0.0–0.1 度/秒），开机后头 4 个样本（约 20 ms）是启动瞬态。不扣零飘，Gyroflow 里方向指示器会一直转。
- Gyroflow 的 gcsv 文件头不能写零飘，protobuf 里也没有这个字段，所以只能在机内扣掉，整段用同一个零飘。
- **选法**：每段开头的样本先存在内存里，选定零飘后再生成轨道。跳过开头 50 ms，之后每 0.5 秒一个窗口：
  1. 窗口内三轴抖动都 ≤ 2 度/秒，而且有可信零飘时与它相差不超过 3 度/秒，就用这个窗口的均值（第二个条件是为了排除开拍就匀速摇镜头：匀速转动的抖动也是 0）；
  2. 否则用可信零飘：卡上的 `WL-GYROZ.CFG`，或本次开机里一次静止校准；
  3. 都没有，就取前 3 个窗口里最稳的一个的均值。
- 实测各段零飘相差不到 0.5 度/秒。

### 轴向和刻度

- `imu_orientation` 写 `XYZ`：传感器三轴不用换，直接就是 Gyroflow 要的轴。对照视频得到的物理含义：传感器 X = 偏航（正 = 机身向左转），Y = 俯仰（正 = 镜头向下点），Z = 横滚（正 = 从机身背后看逆时针）。
- 一开始按 Gyroflow 源码推出的 `yXZ`（偏航和俯仰对调）是错的，Gyroflow 里的实际结果为准：它的规则是"第 i 个字母 = Gyroflow 第 i 轴取传感器的哪一轴，小写取反"（telemetry-parser `Vector3::orient`），文档没有说明相机坐标，源码里对第 1 轴的叫法前后也不一致。
- 刻度：横滚的画面/陀螺仪增益 0.98–1.00（与焦距无关），说明量程和换算正确。偏航增益约 1.3–1.4 来自广角畸变，不影响判断。

### FIFO 和 I2C 的停顿

- **原厂 I2C 单段传输**（`0x1007F650`）启动后等完成事件，超时正好 1000 ms，超时就中止，`0x1007F6DC` 再重试（最多 3 次），重试成功仍报成功。控制器每次装 16 字节（`0x100BF040` 的阈值是 min(长度, 16)），更长的读要靠续传中断。
- 原厂每次只读 6 字节加速度，从来没停过；早期我们读 FIFO 每次最多 128 字节，实机上约每 4 秒就有一次 1–2 秒的停顿，停顿后补读又碰上超时，造成缺口（最多 3.2 秒）、时间挤压和错位。**现在 FIFO 数据每次只读 16 字节（2 个包）**，停顿降到约一分钟一次、不丢数据；每次慢于 100 ms 的传输都记进诊断文件。
- 记录期间 I2C 读失败只等下一个周期（20 ms）；读数据中途失败时，已读到的是 FIFO 里最旧的包，接在上一批后面排时间；FIFO 满时读出全部，保留最新的 1.275 秒，从读取时刻往回排时间；每 0.5 秒以及连续 50 ms 没有包时核对陀螺仪的电源、`GYRO_CONFIG0`、两个 FIFO 配置寄存器，被改了就记下并重新配置。
- 写卡（每 24 KB 一次，约每 6 秒）期间 IMU 任务停着，FIFO 缓冲得住。
- **数据连续性比什么都重要**：Gyroflow 自动同步在数据缺口或静止段会算出几秒的错误偏移，同步点之间插值，缺口前后整段错位。早期一个有 600 ms 缺口的片段，自动同步给出 +3434 ms 的离群点，前 33 秒残余抖动 11–24 像素（原片 4–13）。现在 4K 5 分钟的片段只有 6–12 处、共 124–247 ms 的缺口。

### 卡和文件系统

模块的所有卡操作都走原厂文件服务（`0x102C88D0` 的请求）：打开 `0x102C89C4`（标志 0 只读、2 读写、`0x301` 建立并截断）、读 `0x102C8A3A`、写 `0x102C8A6A`、64 位定位 `0x102C8AC6`、关闭 `0x102C89EE`、删除 `0x102C8B4A`。实测都能用，包括读写方式打开刚改名的 MOV、64 位定位到 4 GB 之后。

- **读卡是 DMA，原厂文件服务不做缓存维护。** CPU 之前写在缓冲里的行还在缓存中，之后的清理把它们写回，盖掉刚读进来的数据（早期构建里每个 32 KB 拷贝块的第一个样本因此被旧数据覆盖）。做法：读只读进我们自己的池内存（短的读进 64 字节对齐的缓冲再拷出），读之前清理、读之后无效化（`0x10035AAC`，op 1 清理、op 2 无效化，原厂流式读取 `0x1058401A` 的用法）；CPU 绝不改读进来的数据。写之前也做清理。
- **文件的新长度只在关闭时记到卡上。** 直接拔电池，卡上没有文件，剩余空间也不变（4K 录 4 分钟也一样）。嵌入因此只在文件末尾追加，最后关闭一次；关闭之前断电，留下的就是原厂片段。关闭后以只读方式重新打开，核对长度。
- **改写已有文件时相机不更新修改时间**：所以诊断文件先删同名旧文件再建新的。
- **exFAT 不分段**：单个片段可以超过 4 GB（实测 4.6 GB、4.7 GB）。FAT32 才有 4 GB 限制。模块分不清卡的格式，只在"文件本来不到 4 GB、加上轨道会越过 4 GB"时拒绝（`over_4GB`）：在 FAT32 上这正是原厂快要分段的时候。64 位 `mdat` 头和 `co64` 本来就能指到 4 GB 之后。
- 嵌入把顶层看成 `ftyp` 开头、恰有一个 `moov`、盒子都不超出文件末尾；否则（例如已经有第二个 `moov`）不动文件，报 `not_ftyp_moov_mdat`。

### 相机播放器的读取规则

最初把 `trak` 放进原厂 `moov`（占用 `moov` 后面 `free` 的空间），电脑上一切正常，但**相机自己回放时显示"无法显示此文件。"**。用 `imu_embedding_playtest.py` 从一段相机写的片段做了 7 个只含嵌入的一部分的测试文件，在相机上逐个回放：

| 文件 | 内容 | 相机 | 模拟的原厂读取函数 |
| --- | --- | --- | --- |
| 1 | 原样 | 能放 | 0 |
| 2 | 文件末尾多一个 `mdat` | 能放 | 0 |
| 3 | `moov` 末尾多一个 `free` 子盒 | 无法显示此文件 | 6 |
| 4 | 2 + `moov` 末尾一个装着 `trak` 内容的 `free`、`next_track_ID` + 1 | 无法显示此文件 | 6 |
| 5 | 完整嵌入（`trak` 在 `moov` 末尾） | 无法显示此文件 | 6 |
| 6 | 完整嵌入，`trak` 在 `udta` 前面 | 无法显示此文件 | 6 |
| 7 | 完整嵌入，处理器 / 样本描述 `tmcd` | 无法显示此文件 | 6 |

**原因是原厂的 MOV 读取函数。** 播放一侧（`0x102EA16E`、`0x102EAC76`）调用 `0x10301510`；`imu_embedding_camreader.py` 在 Unicorn 里原样运行它（只把读文件 `0x102FF294` 和定位 `0x102FF37A` 换成读片段），对上面 7 个文件的结果与相机完全一致（0 = 接受，6 = 拒绝）：

- 顶层（`0x10301510`）：依次看最多 16 个顶层盒子，`ftyp`、`moov`、`mdat` 各自处理，其他的跳过；`moov` 和 `mdat` 都找到以后就停（`0x1030161A`）。所以原厂 `mdat` 之后的东西它根本不读。
- `moov`（`0x10301156`、`0x103010BC`）：读进缓冲的是 `moov` 去掉 `udta` 内容的部分，长度按"`udta` 是最后一个子盒"来算。
- 盒子遍历（`0x10300F64`）：缓冲里的每个盒子按类型和当前轨道种类分类（`0x10300C28`），不认识的跳过；**`udta` 必须一直延伸到 `moov` 的末尾**（`0x10301034`：剩余长度大于 `udta` 的大小就报错 6）。
- `trak` 的种类（`0x10300B78`）：在 `trak` 和它的 `mdia` 里找第一个 `hdlr`，**处理器类型只认 `vide`、`soun`、`tmcd`**，其他一律报错 6。
- 检查（`0x103006AC`）：每一类盒子只记最后一个，然后核对视频、音频（有的话）、时间码（有的话）的表都在。

要留在原厂 `moov` 里，`trak` 只能放在 `udta` 前面，而且得让相机把它当成视频、音频或时间码轨道。试过在 `trak` 里先放一个假 `hdlr`，都不能用：假 `vide`，ffmpeg 也读这个 `hdlr`，把它当成第 0 个视频流，Gyroflow 渲染时把我们的样本送进 H.264 解码器（"Invalid NAL unit size"），渲染失败；假 `tmcd` 或 `soun`，在没有时间码或音频的片段上，原厂读时间码样本的函数（`0x102FF966`）会把这一块里所有样本读进按 4 字节准备的缓冲，可能写坏内存。所以改成现在的做法：**原厂文件逐字节不动，轨道放在后面**。实测相机照常回放。

模拟器对每一段嵌入后的片段都跑一遍这个读取函数；`tests/test_imu_embedding.py` 的 `test_camera_reader_rules` 核对上面这些规则。

### 焦距

- **帧元数据里没有焦距。** 在 13 段 12 mm 片段、变焦片段和 14.5 mm 片段的帧元数据（0x2D48 字节）之间比较，没有哪个字段以 mm、0.1 mm 或 0.01 mm 记焦距；有 17 个字段随焦距和光圈变化，看起来是镜头校正系数。片段的焦距标签（`NCTG` 的 `0x0110920A`，分数，`0x102D53F6` 从另一个结构的 +0x2484 / +0x2488 读出）是第一帧的快照，不跟着变焦；帧元数据里的 +0x2484 / +0x2488 和 +0x258A 在相机上一直是 0。
- **屏幕显示的焦距是实时的。** 原厂在屏幕上显示焦距的函数 `0x1032AC3E`（格式串 `"%d.%dmm"` / `"%dmm"`）读 `[0xC2016A68 + 0x37C]` = `0xC2016DE4`，单位 0.1 mm。没有直接写这个字段的指令（整块拷贝进来）。实测：变焦片段里逐帧 12 → 28 → 12 mm（63 次变化），定焦片段是定值，与片段的焦距标签一致。名字虽是"显示"用的，它不依赖屏幕上有没有显示（见下一条）。
- **非电动变焦镜头也一样**：NIKKOR Z 24-120mm f/4 S 手拧变焦时，屏幕上不显示焦距，但这个值照样跟着变：一段手持走动、中间几次拧动变焦的 4K 片段，轨道里逐帧 24 → 110 mm、73 次变化，起点与片段的焦距标签（24.0 mm）一致。变焦过程中每 2–3 帧更新一次，数值多为整毫米。手持走动时画面量出的倍数只能粗略核对：特征点够多的三次变焦，轨道 ×1.17 / ×0.22 / ×2.88，画面 ×1.19 / ×0.28 / ×2.70；按变焦速率做互相关，轨道比画面晚约 5 帧（相关系数 0.81）。
- **与镜头刻度对照**（同一支 24-120mm，从 24 mm 起依次停在镜头上标的 28、35、50、70、85、120 mm，每处约 2 秒，再匀速拉回 24 mm）：

  | 刻度 | 24 | 28 | 35 | 50 | 70 | 85 | 120 |
  | --- | --- | --- | --- | --- | --- | --- | --- |
  | 读数（mm） | 24.0 | 28.0 | 34.0 | 51.0 | 71.0 | 85.0 | 120.0 |

  相差不超过 1 mm（停在刻度上靠手对，读数是镜头报的值，两者谁偏了分不出来）。拉回 24 mm 的 2.8 秒里，读数每 2–4 帧变一次，从 120 mm 平滑地降到 24 mm，中间没有跳变；这一段的分辨率有 0.5 mm（34.5、33.5、26.5 mm 等）。
- 轨道里的焦距与画面估计的焦距（12-28mm PZ 固定机位变焦，逐帧相似变换的缩放累乘 × 12 mm）相差约 0.5 mm（均方根）；这个值比镜头实际晚约 4 帧（约 133 ms）：往后挪 4 帧最吻合（均方根 0.38 mm），手持走动的片段按变焦速率做互相关也是 4 帧。停下后没有误差。
- **嵌入的取法**：钩子每帧读 `0xC2016DE4`（合理范围 1–2000 mm 之外记 0），变化时记一条，嵌入时从它自己那一帧起生效。嵌入时另外读片段自己的焦距标签：第一帧的实时值存在且与标签相差不超过 0.2 mm，就逐帧用实时值；否则整段用标签值；两个都没有就不写焦距。诊断文件的 `focal` 行记下用了哪个。

### Gyroflow 的行为

- **gcsv**：第一行就是视频第一帧，不看 t 的绝对值（实测：在同一个文件前面补一行 t = 0，同步结果正好变了这一行的时间差）；所以导出的 gcsv 第一行总是 t = 0。gcsv 文件头不能写零飘；telemetry-parser 只在文件前 500 字节里找 `frame_readout_*` 等字段，短的键值行必须在前、长的 `note` 在最后。以 gcsv 载入时读出时间不会自动应用。
- **protobuf**：每帧的时间偏移是 `start_timestamp_us − PTS`（`src/core/gyro_source/mod.rs` 的 `gyroflow_proto_time_offset`），IMU 样本的时间原样使用。所以**样本时间必须从片段第一帧起算**：写相机时钟的话增稳是对的（偏移把两者对上了），但 IMU 数据落在视频时间轴之外几十秒，陀螺仪曲线不显示。Gyroflow 1.7.1 对这种文件**自动应用读出时间，也不做自动同步**（时间戳被当作准确的），和 Sony 文件一样。
- **解析器顺序（上游已解决）。** telemetry-parser 按固定顺序试各解析器（`src/lib.rs` 的 `impl_formats!`），第一个认领的就是最终解析器。0.4 版（Gyroflow 1.7.1）的顺序是 GoPro、Sony、Canon、Nikon、…、GyroflowGcsv、GyroflowProtobuf、…、Camm；Nikon 的判定（`src/nikon/mod.rs`）只看文件头尾 5 MB 里有没有 `Nikon` 和 `NCTG`，每个 Z30 MOV 的 `moov/udta/NCDT` 里都有，所以 Z30 的 MOV 一律交给 Nikon 解析器，它只读片段里的标签（焦距、曝光等），不读任何 IMU 轨道；Gyroflow 也从不自动去找同名的 gcsv（只有什么都没认出来时才找旁车文件）。向 Gyroflow 作者反映后，2026-12-02 的 `0c14d5e`（"Move protobuf check first in the list"）把 GyroflowProtobuf 移到列表最前：文件里有 `GyroflowProtobuf` 就由它读，没有轨道的原厂片段照旧交给 Nikon 解析器。在相机里改掉 `NCTG` 会让其他软件和相机自己的回放读不到 Nikon 元数据，从来不考虑；旧版本只能用隐藏 `NCTG` 的副本（`--hide-nctg`，已弃用）。带轨道的片段由 GyroflowProtobuf 读时，机型是轨道头里写的 `Z 30`，Nikon 解析器读原厂片段时是 `NIKON Z 30`。
- **Sony A7C 的对照**（`rtmd`，telemetry-parser 解析）：陀螺仪和加速度 2000 Hz，每帧有 `TimeOffset`、`FirstFrameTimestamp`、`FrameReadoutTime`（17.2 ms，Gyroflow 自动应用）、曝光时间、镜头畸变和网格校正，Gyroflow 导出的工程里同步点为空，不需要同步。我们对应的是：时间关系（逐帧时间）、读出时间、焦距、曝光时间。没有镜头畸变；Z30 没有机身防抖。
- **镜头配置与文件里的焦距**（Gyroflow 1.7.1 命令行实测，DSC_8216：24-120mm 在 120 mm 手持，4K 1/50 秒；画面残余运动用光流量，1920 宽的像素）：

  | 镜头配置 | 每帧运动（水平 / 垂直） | 1 秒内偏离（水平 / 垂直） |
  | --- | --- | --- |
  | 原片 | 4.88 / 4.30 | 9.6 / 11.6 |
  | 12-28mm 的 4K 配置（1945 像素） | 4.48 / 3.95 | 8.8 / 10.6 |
  | 同上，配置里写上焦距 12 mm | 4.48 / 3.95（完全相同） | 8.8 / 10.6 |
  | 不选 | 1.27 / 1.09 | 2.6 / 1.6 |
  | 按 120 mm 算的配置（19609 像素，无畸变） | 1.28 / 1.09 | 2.6 / 1.6 |

  不选时用的是逐帧焦距：把副本后半段的焦距改写成 60 mm，只有后半段的增稳变差（每帧 0.56 → 2.26 像素），前半段不变。选了配置时，配置里有没有写焦距都一样，文件里的焦距不参与。
- **陀螺仪本身在长焦下够用**（同一段）：逐帧画面运动和陀螺仪预测的相关系数 0.98（偏航、俯仰），刻度差 3–5%；陀螺仪时间整体挪 ±5 ms 增稳都变差（每帧 1.27 → 1.83 / 1.41 像素），说明 1/50 秒下时间是对的；单个样本的噪声约 0.05 度/秒，折成每帧角度误差远小于 1 像素。开头没拿稳时零飘会差约 0.5 度/秒（这一段俯仰差 0.48），扣掉后重新渲染结果一样：恒定的零飘误差被平滑吸收了。200 Hz 对手抖（这一段能量在 3–10 Hz）够用，残余在各频段都只占运动的几个百分点。
- **加速度计帮不上**：它用原厂配置（12.5 Hz），实际每秒只更新约 11 次，看不到 3–10 Hz 的手抖；残余运动与它的相关系数不超过 0.16。Gyroflow 只用加速度做地平线 / 重力，不用它做平移补偿；平移造成的画面位移还取决于被摄距离（3.5 m 处每毫米平移约 5.6 像素（4K），远景可以忽略）。旋转中心不在机身上不影响陀螺仪：它测的是机身的角速度，与绕哪个点转无关，多出来的只是平移。

### 掉电

- 录制中拨电源开关关机：原厂先收尾（写完 `moov`、改名）再关机（实测）。**嵌入也在关机前完成了**（4K 录 9 秒和 2 分钟各一段，嵌入 105 ms 和 782 ms），卡上没有留下 `.~GY`。
- 直接拔电池：原厂这一段本来就整个没有了（卡上没有文件，剩余空间不变），临时文件也一样。
- 所以没有为掉电做额外处理，跟原厂一致。嵌入的写入顺序只为一件事：相机在嵌入中途断电，原厂的片段仍然完好（嵌入只追加、只在最后关闭一次，模拟器在每次写入前断电核对过）。

### 其他机型的调研

查过 WonderLantern 组织下的 Z5、Z6、Z6III（`z63-qemu`）、Z7、Z8、Z9、Z f、ZR 和 Fenestra 仓库（只搜索，没有运行），以及网上公开资料（2026-11-25）。**没有任何人公开过镜头 VR 或机身 IBIS 数据的读取方法。** 间接线索都来自 Z6III 的逆向：

- **机身 IMU**：Z6III 的姿态传感器同样是 ICM-426xx 系列，I2C 地址 0x68，原厂只开加速度计（补丁说明原话"stock firmware never powers the gyroscope or touches the FIFO"），与 Z30 一致。它只用来判断横竖拍，不是 IBIS 的陀螺仪。Z f 的模拟器直接复用了这份 IMU 代码。
- **Z6III 的 IBIS 是独立的硬件单元**：固件里有任务 `BVRPRO`（注释"body VR unit"），通过串口实例 7 用 DMA 收发；固件包里还有独立模块 `vr2010_010000.bi`，文件头有 `NikonBVR` 标记。他们只把 DMA 通道建模到能跑通，没有协议、寄存器或数据格式的分析。
- **镜头链路**：Z6III 的镜头通信经机身 MCU（STM32F469）和 EXPEED 两侧，文档恢复了连接握手、镜头 ID 和名称、焦距（状态项 0x2C01）、对焦距离（0x2C00）和一张 160 条命令的字典；VR 在他们的计划里是待办，文档里没有已恢复的 VR 命令，并写明镜头部分"未经机身验证"。
- Gyroflow 的 telemetry-parser 没有 Nikon 机身的 IMU 解析。网上的 [Nikon Z 镜头校正逆向](https://discuss.pixls.us/t/reverse-engineering-nikon-z-series-lens-correction/36733)讲的是 RAW 里的畸变和暗角数据，与防抖无关。

对 Z30：它没有 IBIS，只有镜头 VR，Z6III 的 `BVRPRO` 这条线不能直接搬过来。镜头一侧理论上说得通（协同防抖要求镜头把状态告诉机身，镜头命令字典里命令很多），但没有人证明里面有镜头陀螺仪数据或"VR 补偿量"。可行的方向是在 Z30 固件里找镜头命令表，看有没有查询 VR 状态的命令。

## 实现

| 文件 | 内容 |
| --- | --- |
| `modules/imu_embedding/imu_embedding.c` | C 源码：陀螺仪后端、轮询、逐帧钩子与帧环、零飘选择、原始读数写卡、嵌入、诊断文件 |
| `modules/imu_embedding/imu_embedding.sh` | 编译脚本（链接脚本和头文件用 `modules/gyro_evr/` 的），检查无重定位、入口在偏移 0、位置无关；另输出 `imu_frame_hook` 的偏移 |
| `tools/build_imu_embedding.py` | 生成 / 核对载荷和 `FRAME_HOOK`（`--check`） |
| `src/z30_extensions/features/gyro/imu_embedding.py` | 固件特性：`add(plan)`、IMU 钩子、逐帧钩子桩（`frame_source()`：先调用原厂例程再调用模块）、原厂指纹检查 |
| `src/z30_extensions/features/gyro/imu_embedding_payload.py` | 预编译载荷：27396 字节（含静态区），SHA-256 `d526c31e…`；`FRAME_HOOK` = `imu_frame_hook` 的偏移（`0x4DFC`） |
| `research/imu_embedding/imu_embedding_movfs.py` | 原厂 MOVFS 状态的 Unicorn 检查 |
| `research/imu_embedding/imu_embedding_emulate.py` | 内置模块的 Unicorn 检查（见[验证](#验证)） |
| `research/imu_embedding/imu_embedding_camreader.py` | 在 Unicorn 里运行原厂的 MOV 读取函数 `0x10301510`，看相机会不会接受一个文件 |
| `research/imu_embedding/imu_embedding_track.py` | 检查片段里的轨道；导出 gcsv；`--repair` 重写轨道；另存隐藏 `NCTG` 的副本（`--hide-nctg`，已弃用，只给 Gyroflow 1.7.1 及更早的版本） |
| `research/imu_embedding/imu_embedding_playtest.py` | 从相机写的片段做回放测试文件（用来定位相机为什么放不了嵌入后的片段） |
| `research/imu_embedding/imu_embedding_sync.py` | 用视频本身核对时间偏差、轴向、符号和零飘（对 gcsv） |
| `research/imu_embedding/imu_embedding_proto.py` | 早期原型：把 gcsv 注入片段副本（离线） |
| `tests/test_imu_embedding.py` | 单元测试 |

### 后端

`imu_embedding.c` 自带一套精简的陀螺仪后端，照 `gyro_evr.c` 写，名字相同（`G`、`P`、`imu_read`、`imu_write`、`imu_setup`、`period_ctl`、`integrate`、`gz_keep` 等）：I2C 读写、`imu_setup(0)` 配成 200 Hz FIFO 流 / `imu_setup(2)` 恢复原厂寄存器、IMU 任务周期（记录时 10 ms，否则原值）、零飘校准（0.5 秒窗口、抖动 < 2 度/秒或 3 个窗口取最稳，之后静止时约 3 秒的 EMA）、`WL-GYROZ.CFG` 读写（同一格式，与 `gyro-evr` 共用）。`arm()` 只装 IMU 钩子，开机后陀螺仪保持原厂设置，直到有片段打开。入口是它自己的 `module_init`。`gyro_evr.c` 一行没改（早期曾把它原样编进一个合并载荷，改为互斥后删除；这种不改 `gyro_evr.c` 的包法仍记在[陀螺仪电子防抖](gyro-evr.md#内部接口)）。

### 每个 IMU 周期

1. `log_poll()`：读 MOVFS 状态，按上文规则开始 / 结束记录。没有片段在录、又有片段在等嵌入时，接着做嵌入（`embed_run()`）；都做完了写诊断文件。
2. 在录：`log_tick()`，即 `gyro_evr.c` 的 FIFO 读取、包头检查（`0x20`–`0x23`，错位就清空重来）、样本时钟，但去掉了稳像的空闲判断，所以电子减震关闭时陀螺仪也照样运行。每个样本照常 `integrate()`（校准零飘），同时交给 `log_sample()`：开头的样本用来选零飘，原始读数放进写卡缓冲。周期开头和末尾都 `frames_take()`，缓冲超过 24 KB 写临时文件。
3. 不在录：片段刚结束时保存零飘（每段一次），恢复原厂寄存器和周期，之后只做第 1 步。配置和恢复的每一次 I2C 写入都成功才算完成：哪一次失败（偶发的 I2C 错误），100 ms 后整组重写，直到写进去为止，所以陀螺仪不会停在记录时的配置上等下一段（诊断文件的 `gyro_setup_write_fails`）。

### 自动启动

内置模块用 `evr_builtin` 的自动启动（在 IMU 任务里复制代码、分配内存、调用入口和运行回调两次）。`gyro-evr` 只在"录像取景 + 电子减震开"时由 e-VR 钩子请求启动；`imu-embedding` 的 IMU 钩子（`imu_hook` 的同一位置 `0x1021C360`、同样的原厂调用和分支，代码在 `imu_embedding.imu_source()`）多一个条件：模块未启动（IMU 标志字为 0）、`AUTO_CELL` 为 0、MOVFS 有 1–10 个文件打开时，把 `AUTO_CELL` 置为请求并调用自动启动。照片模式开机从不打开影片文件，所以"设定菜单 → 固件版本"这条逃生通道不变。

### 写卡

原始读数先进一个 32 KB 的池内存缓冲（第一次录像时与帧环、诊断事件一起分配，64 字节对齐），攒到 24 KB 时在 IMU 周期末尾写进临时文件，约每 6 秒一次。临时文件以 `0x301`（建立、截断）打开；写失败就关闭临时文件，之后的帧在嵌入时补成不带 IMU 的样本。写卡期间 IMU 任务停着，FIFO 缓冲得住 1.275 秒。

### 嵌入

片段结束（`S[0]` 归 0，或换了文件）后，每个 IMU 周期以读写方式打开改名后的 `DSC_nnnn.MOV`，最多等 20 秒（原厂先写 `moov`、关闭，再改名，所以能用新名字打开时原厂已经不再写它）。最多两个片段同时等嵌入（分段时第一段要等停止后改名），较早的先做；第三段结束时最早的那段立即做最后一次尝试。分两步：

1. `embed_start()`：检查顶层结构；读 `mvhd`（版本 0，`next_track_ID` 在 +104）；从视频轨道取帧数、timescale、帧长和 `tkhd` 的宽高；算出拍摄帧周期、D、样本大小；读片段的焦距和曝光时间标签（`NCDT/NCTG` 里 `0x0110920A`、`0x0110829A`）；确认临时文件能打开；写 64 位头的 `mdat` 头。
2. `embed_frames()`：顺序读临时文件，第 k 帧拿 [t1 + D + (k − ½)T, t1 + D + (k + ½)T) 里的样本，扣零飘，每攒够 24 KB 写进 MOV 末尾；焦距和曝光时间的变化先排队（16 条），焦距到了它的帧、曝光到了下一帧才用上（两个出队位置）；最后写带原厂轨道和这条 `trak` 的第二个 `moov`，关闭，以只读方式重开核对长度。每写完一帧看相机有没有开始录新片段（MOVFS 的 `S[0]`），有就把攒下的样本写出去、记下读到哪里（临时文件的位置、预读的一条记录、焦距和曝光队列），**不关闭片段**，把 IMU 任务交还给新片段；相机不录像时再接着做（最后一帧之前不会停）。停下的那段自己的报告里 `embed` 是 `pending`，最终结果在下一段报告的 `previous` 行。卡写入本身停不下：正在进行的一次写入（最多 24 KB）卡住时，新片段开头仍会缺数据。

**写到一半失败**（卡满、卡出错）：文件的新长度要到关闭时才记下，失败后照样要关闭；直接关闭会记下一个截断的 `mdat`，它的头写的长度超出文件末尾，后面也没有第二个 `moov`。所以关闭之前 `embed_abandon()` 把原厂部分后面已经写进去的字节整个改成一个 `free` 盒子：长度取这个句柄自己的文件末尾（seek 到末尾），取不到时用每次写入报告的字节数；只改写这个盒子 8 字节的头，落在文件里已有的字节上，不需要新的簇，卡满时也写得进去。改完后顶层的盒子正好到文件末尾，相机的播放器、ffmpeg 和 mp4parse 都按原厂片段读。少于 8 字节（卡在头 8 个字节之内满了，放不下盒子头）时原样留下：相机的播放器在原厂 `mdat` 之后就不再读，ffmpeg 和 mp4parse 遇到放不下的盒子就停。**做不到的**：卡对之后的每一次写入都拒绝（连这 8 字节也写不进）时，追加的 `mdat` 头留在文件末尾。诊断文件 `embed` 行的 `left_free`、`left_raw` 记下这两种情况各留下多少字节（模拟器第 8g 项）。

成功后删除临时文件。读写都放在池内存缓冲里，缓冲的使用：前 24 KB 攒每帧的样本、读 `mvhd`、拼 `trak`；后 8 KB 是读临时文件的缓冲（7680 字节）和一帧的样本窗口（24 个样本，有编译期检查）。模块在 IMU 任务栈上最多用 688 字节（模拟器里涂栈测得，含嵌入和写诊断文件），IMU 任务栈的大小本身不知道。

### 构建载荷

改了 C 源码后：

```sh
python3 tools/build_imu_embedding.py          # 需要 arm-none-eabi-gcc 13.2.1
python3 tools/build_imu_embedding.py --check
```

编译器版本和 gyro-evr 相同（见 [gyro-evr.md](gyro-evr.md)"源码和构建"）。在 macOS arm64 上用 Arm GNU Toolchain 13.2.Rel1（`13.2.1 20231009`，官方 SHA-256 已核对），它能逐字节复现已提交的 gyro-evr 载荷。

### 接入 build.py

新功能必须登记成预设，所以 `build.py`、`cli.py`、`gui.py` 各有几行接线：`imu-embedding` 加进 `PRESETS` / `FEATURE_ORDER`（排在 `gyro-evr` 后面），排除在 `FULL_FEATURES` 外；`resolve_presets()` 里与 `gyro-evr` 互斥（同时点名报错；和 `full` 一起选时去掉 `full` 带来的 `gyro-evr`）；构建时有 `imu-embedding` 就调用 `imu_embedding.add(plan)`，否则才是 `gyro_evr.add`。研究用的 `evr_hook` / `imu_hook` 选项和 `imu-embedding` 互斥（同一个 IMU 钩子位置）。

## 诊断文件

**默认不写。** 开启方法：在卡的根目录建一个名为 `WL-GLOG.ON` 的文件（Windows 里新建空文本文件再改名，内容随意），之后每段都写；删掉这个文件就关闭。模块在**每段片段打开时**检查一次这个文件，所以改动从下一段起生效；关闭时不影响轨道本身，只是不写这些文件。

开启后，一段的嵌入做完写出 `A:\WL-GLOG-DSC_nnnn.TXT`（下一段开始时还没嵌完，就先写，`embed` 为 `pending`）。每段一份，按片段命名，不覆盖；同名文件（文件夹编号重新开始后）先删再建。第一行 `WL-GLOG 3` 是日志格式的版本号。前半是汇总，后半是事件（最多 120 条）。事件时间 `t_ms` 以"发现文件打开 + 286 ms"为 0，负数表示在那之前；`gap` 记在缺口后第一个样本的时间上，所以可能排在检测到它的事件后面。写卡前先做共享缓存清理。事件行是 `t_ms,事件,名,值,名,值,…`，每种事件 0–4 个值。

下面是模拟器里的结果（开启时的 `A:\WL-GLOG-DSC_0043.TXT`）：1080p 59.94p，原厂一侧让 IMU 任务停 1.1 秒（这期间第 80 个视频帧起屏幕显示的焦距变为 16 mm），之后一次 FIFO 数据传输碰上 1000 ms 的完成超时：

```text
WL-GLOG 3
clip,A:\DCIM\100NZ30\DSC_0043.MOV
embed,ok,tries,30,ms,0,video_frames,300,per_counted,2,slot_bytes,512,trak_bytes,382,clip_kb,89,imu_rows,1000,cut,0,suspends,0,left_free,0,left_raw,0
frames,counted,150,first_n,1,last_n,150,counted_us,33366,capture_us,16683,c_us,27683,width,1920,first_time,frame1,hook_drops,0
focal,live_first_mm,12.0,live_min_mm,12.0,live_max_mm,16.0,live_changes,1,tag_mm,12.0,used,live
exposure,live_first_us,20045,live_min_us,20045,live_max_us,20045,live_changes,0,tag_us,20000,used,live
imu,rate_hz,200,raw_drops,0,bias_mdps,15496 29603 -19603,bias_source,3
temp,bytes,24000,write_fails,0
imu_ticks,370
max_tick_ms,1110,at_ms,2379
card_writes,1
max_write_ms,0,at_ms,5741
stock_read_fail,0
count_read_fail,0
data_read_fail,0
fifo_overflow,0
fifo_desync,0
gyro_setup_changed,0
gyro_setup_write_fails,0
gaps,0,total_ms,0
first_frame,seen,1,copy_minus_first_us,0,copy_minus_estimate_us,-11200
i2c_slow,1,max_ms,1000,reg,0x30,len,16
stalls,2
overlaps,0
accel,1,accel_config0,0x46
events,5
t_ms,event,name,value,...
2379,stall,tick_ms,1110,outside_ms,1110
2379,after_stall,fifo_bytes,1776,valid,222,clock_err_us,1555
2924,i2c_slow,reg,48,len,16,ms,1000,ok,1
3934,stall,tick_ms,1010,outside_ms,10
3934,after_stall,fifo_bytes,1616,valid,202,clock_err_us,1222
```

（模拟器里卡操作不花时间，所以 `ms` 是 0；`tries` 30 是收尾到改名之间的 300 ms。模拟器的逐帧例程每 2 个视频帧计一次数，所以 `per_counted` 是 2；相机上计数数的是视频帧，总是 1。）

| 行 | 含义 |
| --- | --- |
| `clip` | 改名后的视频文件 |
| `embed` | 结果：`ok`；`pending`（还在等，或让路给下一段）；`clip_not_found`（20 秒内没能以读写方式打开改名后的文件）；`not_ftyp_moov_mdat`（顶层不是 `ftyp` 开头、某个盒子超出文件末尾，或者已经有第二个 `moov`）、`no_video_track`、`over_4GB`（文件本来不到 4 GB、加上样本会越过 4 GB）、`write_failed`；`no_frames`（一个计数帧也没收到）；`temp_file`（临时文件建不了或读不回）。`tries` 文件还没出现时的重试次数，`ms` 嵌入耗时，`video_frames` 视频帧数，`per_counted` 每个计数帧的视频帧数，`slot_bytes`、`trak_bytes`（第二个 `moov` 是它加 8 字节），`clip_kb` 嵌入前的文件大小（KB），`imu_rows` 写进轨道的 IMU 样本数，`cut` 一帧装不下截掉的样本数，`suspends` 因为相机开始录下一段而停下的次数，`left_free`、`left_raw`（正常都是 0）：嵌入写到一半失败时，原厂部分后面留下的字节数，前者改成了一个 `free` 盒子，后者没能放进盒子、原样留下（见[嵌入](#嵌入)） |
| `previous` | 上一段的文件名和嵌入结果（有上一段时才有） |
| `frames` | `counted` 本段的计数帧数；`first_n`、`last_n` 第一个、最后一个计数；`counted_us` 计数帧的平均周期；`capture_us` 拍摄帧周期（= `counted_us` ÷ `per_counted`）；`c_us` 中间一行的读出在原厂帧时间之后多少 µs（[读出时刻](#读出时刻)的 D；2026-11-28 之前的构建是旧常数 C）；`width`（视频轨道 `tkhd` 的宽）；`first_time` t1 从哪来（`frame1`、`first_frame_copy`、`extrapolated`、`split_part`）；`hook_drops` 帧环溢出 |
| `focal` | `live_first_mm`、`live_min_mm`、`live_max_mm` 屏幕显示的焦距（`0xC2016DE4`）在第一个计数帧的值、最小、最大（0 = 读不到）；`live_changes` 变化次数；`tag_mm` 片段的焦距标签（嵌入时读；还没嵌入时是 0）；`used` 轨道用了哪个（`live` / `tag` / `none`） |
| `exposure` | `live_first_us`、`live_min_us`、`live_max_us` 帧元数据 +0x2B00 的曝光时间在第一个计数帧的值、最短、最长（µs，0 = 读不到）；`live_changes` 变化次数；`tag_us` 片段的曝光时间标签（`0x0110829A`）；`used` 轨道用了哪个（`live` / `tag` / `none`） |
| `imu` | `rate_hz`；`raw_drops` 写卡缓冲满了丢掉的原始读数；`bias_mdps`；`bias_source`（0 没有、1 本次开机的静止校准、2 `WL-GYROZ.CFG`、3 本段开头静止、4 开头 3 个窗口最稳的） |
| `temp` | 写进临时文件的字节数、写失败次数（建不了临时文件也记 1） |
| `imu_ticks`、`max_tick_ms`、`card_writes`、`max_write_ms` | IMU 周期数；最长的一次周期及其时间；写卡次数；最长的一次写卡及其时间 |
| `stock_read_fail`、`count_read_fail`、`data_read_fail`、`fifo_overflow`、`fifo_desync`、`gyro_setup_changed` | 各类故障的次数 |
| `gyro_setup_write_fails` | 开机以来陀螺仪配置或恢复原厂寄存器时有写入失败、要重写的次数（不只是这一段的） |
| `gaps` | 样本时钟的缺口（超过 20 ms）次数和总毫秒数 |
| `first_frame` | `seen` 原厂首帧副本在本段更新过；`copy_minus_first_us` 首帧副本减第一个计数帧的时间（模块从第一帧起就在时为 0）；`copy_minus_estimate_us` 首帧副本相对估计值 |
| `i2c_slow` | 慢于 100 ms 的 I2C 读次数；最慢一次的耗时、寄存器、长度 |
| `stalls`、`overlaps` | 停顿次数；样本比经过的时间多、被排到上一个样本后 1 µs 的次数 |
| `accel` | 是否有加速度（原厂配置里加速度计开着），`ACCEL_CONFIG0` 的值 |

| 事件 | 值 |
| --- | --- |
| `card_write` | 这次写临时文件的耗时（ms，超过 50 ms 才记） |
| `stall` | `tick_ms` 两次 IMU 周期的间隔（超过 100 ms 才记）；`outside_ms` 其中不在我们钩子里的部分（我们上一周期的 I2C 和写卡 = `tick_ms − outside_ms`） |
| `after_stall` | 停顿后第一次读 FIFO：`fifo_bytes` 待读字节数，`valid` 有效包数，`clock_err_us` "现在减包数"与样本时钟的差（正 = 包比时间少，负 = 包比时间多） |
| `overlap` | 样本比经过的时间多：`us` 挤掉的微秒数、`valid`、`fifo_bytes`、`after_stall`（此前的停顿次数） |
| `i2c_slow` | 一次慢于 100 ms 的 I2C 读：`reg` 寄存器（十进制，48 = FIFO 数据 `0x30`）、`len` 字节数、`ms` 耗时、`ok` 是否成功。约 1000 ms 一次就是原厂驱动的完成超时加重试 |
| `fifo_overflow` | 读到的 FIFO 字节数（≥ 2000 即满） |
| `fifo_desync` | 错位包的偏移、包头字节 |
| `count_read_fail` / `data_read_fail` | — / 已读到的字节数、应读的字节数 |
| `stock_read_fail` | 原厂加速度读取失败，每次连续失败记一条 |
| `gyro_setup_changed` | 读回的电源、`GYRO_CONFIG0`、`FIFO_CONFIG`、`FIFO_CONFIG1`（每个一字节）、期望值（电源只比陀螺仪位 `0x0C`） |
| `gap` | 样本时钟的缺口（ms，超过 20 ms 才记）、缺口后这一批的样本数 |

怎么读停顿：`outside_ms` ≈ `tick_ms` 说明时间耗在原厂那边；`outside_ms` 很小则是我们自己的 I2C 或写卡：同一时刻有 `card_write` 是写卡，有 `i2c_slow` 是 I2C 超时。

## 验证

### 离线

- **单元测试** `tests/test_imu_embedding.py`（16 项）：载荷完整、`--check` 与源码一致；预设：单选、`full imu-embedding` 替换 `gyro-evr`、与 `gyro-evr` 同时点名被拒（`resolve_presets` 和 `build` 两处）；只改 IMU 钩子和逐帧钩子两处、e-VR 位置保持原厂字节；逐帧钩子处的原厂字节和跳板；轮询依赖的原厂代码字节未变；报告里的轨道和逐帧钩子字段；`gyro-evr` 的构建和载荷不变；原厂读取函数的规则（`test_camera_reader_rules`）；Unicorn 两个脚本；SD 卡补丁（`card=True`，单选和 `full imu-embedding`）：按加载基址装入后与直接链接逐字节一致，常驻加载器在 Unicorn 里（从它在 IMU 任务里的触发点运行）装入的结果与 Python 参考加载器相同，包括与加载器触发点同一位置的 IMU 任务钩子。全部单元测试 394 项通过（其中 21 项因环境条件跳过：20 项与本功能无关，1 项是载荷 `--check`，需要 arm-none-eabi-gcc，在有编译器的环境另行核对一致）。
- **Unicorn 模拟器** `imu_embedding_emulate.py 构建出的EG`，真实构建的 EG，影片写入任务只用它的 RAM 状态模拟。相机模型：
  - 影片写入任务收尾时把文件写成 Z30 的样子（`ftyp`、带三条轨道和 `NCTG`（含曝光时间、焦距标签）的 `moov`、`free`、`mdat`），300 ms 后改名；
  - 帧经过打了补丁的 `0x1015E6E4`，原厂已录帧计数 `REC_COUNT` 只对进文件的帧加 1，片段前后的帧不计数，第一帧做首帧副本，屏幕显示的焦距在 `0xC2016DE4`，帧元数据的 +0x2484 / +0x2488 是 0，曝光时间在 +0x2B00（与相机一样另有三份）；录像器的帧宽字段在片段结束时是 1920；录像之间还有不录制的取景帧；
  - 卡是原厂文件服务那几个调用背后的字典，文件长度只在关闭时记下；
  - 池内存上有写回式数据缓存的模型（不淘汰行）：卡写取 RAM，卡读只进 RAM，CPU 在无效化之前一直看到自己的行，之后写的行在下次清理时写回去，读进还有脏行的缓冲记为违规。没有用 Unicorn 的内存钩子：装上以后 Thumb IT 块里的指令会被跳过，先误以为是固件的问题；
  - IMU 模型用实测的零飘和启动瞬态（15.5 / 29.6 / −19.6 度/秒，启动 4 个异常样本）。

  每段嵌入后逐字节核对：原厂文件原样在前；后面是 `mdat` 和装着原厂各条轨道与这条 `trak` 的 `moov`；新 `trak` 的每个盒子；每个样本按 `gyroflow.proto` 解码，帧号、首末行读出时刻（帧 k 的 D − R/2 + k·T，与相机的帧时刻相差不超过 0.3 ms）、曝光时间（这一帧的，或片段的标签）、裁切、焦距、IMU 样本落在本帧区间内且时间递增、陀螺仪与注入的角速度一致、加速度 = 原厂读数 × 量程；原厂读取函数接受原片段和嵌入后的片段；没有读进脏缓存行；每段有自己的诊断文件（开启时）。交付的文件跑出来：

```text
1. no clip: 100 IMU ticks, never started, no I2C, period 50 ms; 150 live-view frames through the patched site reach the stock call only; a published block with no run handler (and FAILED / REQUESTED) is not called
2. DSC_0001 (1080p 29.97): 56 frames -> 56 samples of 640 B (trak 382 B), first row at 39.9 ms (times from the first frame), step 5.0 ms; bias [15496, 29603, -19603] mdps from its still start (true [15496, 29603, -19603]); still 0.0000/0.0000/0.0000 deg/s, yaw 8 deg/s -> 8.000, onset 769.7 ms (injected 764.9); centre row read 44.4 ms after the stock frame time (period + 11 ms), readout 9 ms, exposure 20045 us (1/50 s) every frame, 12 mm; accel (0.156, -9.804, 0.491) m/s2; 6..7 IMU samples per frame; embedded once renamed (0 ms), ~GY removed; gyro idle, bias kept in WL-GYROZ.CFG
2b. module started 0.3 s into DSC_0011: 9 frames before its frame ring, timed from the stock first-frame copy (55 samples for 55 frames, the first 8 without IMU data)
3. DSC_0002 (4K 25p, the recorder's width field 1920 at the end): 46 samples, width 3840 from tkhd, centre row read 58.6 ms after the stock frame time (period + 18.6 ms), readout 21 ms; live focal 12 mm x20 then 28 mm per frame; exposure 40090 us x31 then 10022 us per frame (1/25 -> 1/100 s in the metadata of frame 30, the picture from frame 31); roll -5 deg/s -> 0.000/0.000/-4.992
3c. focal from the clip's FocalLength tag: live none -> tag 18 mm; live 20.0 -> tag 12 mm, every frame
3e. exposure from the clip's ExposureTime tag: live none, tag 1/50 s -> 20000 us every frame; live 10022, tag 1/50 s -> 20000 us every frame; live none, tag none -> no field
3d. no A:\WL-GLOG.ON: no report file, the track is the same; with it: DSC_0017 has its report
3b. hand-held start: no saved bias -> stillest of 3 windows, 120 mdps off; with WL-GYROZ.CFG -> the card bias
4. DSC_0003 59.94 fps: 2 video frames per counted frame, centre row read 27.7 ms after, slot 512 B, 3.33 IMU samples per frame, duration 1.401 s (file length); DSC_0004 119.88 fps: 4 video frames per counted frame, centre row read 19.3 ms after, slot 384 B, 1.67 IMU samples per frame, duration 1.401 s (file length); DSC_0005 119.88 fps in a 29.97 fps file: 4 video frames per counted frame, centre row read 19.3 ms after, slot 384 B, 1.67 IMU samples per frame, duration 1.401 s (real time; file 5.606 s)
5. DSC_0007 opened while the embed of DSC_0006 was blocked 1.5 s in a card write: 31 of its frames came before the IMU task was free, all kept (sample k is frame k); the first 30 frames have no IMU samples (gyro not running yet); embed of DSC_0006 took 1500 ms
5b. DSC_0015 started at the 2nd card write of the embed of DSC_0014 (180 frames): the embed stopped (24336 bytes appended, uncommitted), DSC_0015 has IMU data in all 57 frames, then DSC_0014 was finished; both tracks complete
6. split: DSC_0008 (30 samples) finalised during DSC_0009, both renamed at the stop: DSC_0008 waited, both embedded; DSC_0009 (31 samples) starts at its own first frame
7. stale DSC_0008 path for one tick: nothing opened; DSC_0010 embedded
8. temp file refused -> temp_file, clip untouched; a temp write failing after the first -> 176 of 274 samples with IMU data, the rest empty at their frame times; never renamed -> clip_not_found after 20 s, temp kept; a small free box / moov at the end -> embedded; a second moov / a box past the end -> not_ftyp_moov_mdat, clip untouched, temp kept
8g. a write to the clip failing part way, the card full 0 / 5 / 12 / 16 / 3016 / 15116 bytes past the stock file: write_failed, the stock part untouched, what went in behind it one free box to the end of the file (12, 16, 3016, 15116 bytes; the 5 bytes of the second case stay as they are, no room for a box header); the camera's reader takes every one; temp kept. A card that refuses every write after the mdat header (that box's header too): left_raw 16
11. power cut before each of the 3 writes of the embed: the clip left behind is the stock one every time; uncut: the whole track
8f. e-VR sites stock; DSC_0040.~P4 -> DSC_0040.MP4 (4K, centre row 52.0 ms after, readout 21 ms), 39 samples
9a. temp write stalls 0.6 s: no gap; 1.6 s: FIFO overflow, newest 1.275 s kept, one 336 ms gap; report: writes [600, 1600] ms, overflow 1, gaps 1
9b. failed FIFO data read, 2 failed count reads, 200 ms of failed stock reads: no gap; report: data 1, count 2, stock 20, max tick 14,at_ms,2121 ms
9c. gyro switched off, FIFO set to bypass, ODR changed: 3 noticed and redone, gaps [38.8, 37.3, 22.1] ms
9f. a failed gyro set-up write at the clip's start: set up on a later tick, the clip embedded (39 samples); a failed write of the restore at its end: written again, every stock register and the 50 ms period back, then idle
9d. stock side holds the IMU task 1.1 s: stall 1110 ms, outside our hook 1110 ms; FIFO 1776 bytes, no gap; accel follows the portrait turn; 59.94p zoomed in the pause: 16 mm from video frame 100 (zoom at 100)
9e. a FIFO data transfer waits 1000 ms: i2c_slow reg 0x30, 16 bytes, 1000 ms; the stall is inside our hook (outside 10 ms); no gap; FIFO transfers <= 16 bytes; zoomed in the stall: 16 mm from frame 50 (zoom at 50)
IMU-task stack used by the module (hook + embed + report): 688 bytes
imu-embedding OK
```

- **真实片段**（`--real-clip`，固件的嵌入代码处理相机写的文件，每段原厂字节全部保留，原厂读取函数接受）：1080p 29.97p（423 帧）、1080p 119.88p（1641 帧）、慢动作（拍摄 119.88 fps、文件 29.97p，1716 帧）、4K 29.97p（390 帧）。ffprobe 只看到原厂的视频、音频流，ffmpeg 解码视频无错误；隐藏 `NCTG` 后 telemetry-parser 0.4.0 读出 `Nikon Z 30`、全部 IMU 样本、逐帧焦距；Gyroflow 1.7.1 命令行渲染 1080p 和慢动作成功（慢动作按真实时间处理）；`avconvert` 转码正常。
- **telemetry-parser `0c14d5e`**（2026-12-02，直接调用 Rust 库读文件）：相机片段 DSC_8306–8310（4K 29.97p、1080p 59.94 / 100 / 119.88p，两段变焦）原样（带 `NCTG`）交给 GyroflowProtobuf 解析器，IMU 样本数与 `imu_embedding_track.py` 报告的一致，读出时间 21 / 9 ms、逐帧焦距都读出；截掉轨道的副本（即原厂片段）仍由 Nikon 解析器读，没有 IMU。
- **QEMU**（[z30-qemu](https://github.com/WonderLantern/z30-qemu)）：`verify_firmware_update_qemu.py --expect-page 0xc1839680` 在简体、繁体、英文下都打开了与原厂相同的固件版本页，输出在 `build/qemu/` 下。这个构建没有菜单页，不需要菜单检查。QEMU 不挂载 SD 卡，升级动作本身和录像只能在相机上验证。

### 相机上（Z30 C 1.20，12-28mm，镜头 VR 和电子减震关）

| 项目 | 结果 |
| --- | --- |
| 录像、回放、嵌入 | 24 / 25 / 29.97p、50 / 59.94p、100 / 119.88p、慢动作（30p×4、25p×4、24p×5）、4K 24 / 25 / 29.97p 都嵌入成功，相机回放正常；4K 5 分钟、4.7 GB 的片段嵌入 3.6 秒 |
| 与画面比对的偏差（目标约 +5 ms） | 1080p 29.97 / 25 / 23.976p：+4 / +5 / +6 ms；50 / 59.94p：+7 / +5 ms；100 / 119.88p：+6 / +5 ms；4K 29.97p：+7 ms（偏航 +10、俯仰 +7、横滚 +6）。4K 25p、23.976p 在帧宽取错的构建里是 +16 / +11 ms，扣掉那个构建多出的 7 ms 约为 +9 / +4 ms，没有用最终构建重测 |
| 慢动作 | 拍摄周期 8341 / 10000 / 8341 µs，与拍摄帧率一致 |
| 数据连续性 | 200 Hz；1080p 每段 0–2 处缺口、共不超过 54 ms；4K 5 分钟 6–12 处、共 124–247 ms；偶有 1 秒级的 I2C 超时，不丢数据 |
| 焦距 | 变焦片段逐帧 12 → 28 → 12 mm（63 次变化）；18 mm 定焦片段 18 mm，与标签一致；比实际晚约 4 帧，变焦过程中约 0.5 mm 的误差 |
| 相机播放 | 嵌入后的片段回放、删除正常；原厂 MOV 读取函数的规则见上 |
| 掉电 | 录制中拨电源开关关机，嵌入在关机前完成 |
| 连续录制 | 4K 1 分 23 秒（嵌入 0.82 秒）、4K 4 分 48 秒 4.3 GB（嵌入 2.2 秒）停止后马上再录，第二段 IMU 数据完整、从第一帧起就有 |
| 陀螺仪曲线 | 隐藏 `NCTG` 的副本在 Gyroflow 1.7.1 里增稳正常，陀螺仪曲线显示在片段的时间轴上 |
| 曝光时间 | 4K 29.97p 快门 1/30 → 1/512 改 12 次（DSC_8238、8239）、1080p 59.94p 改 9 次（DSC_8241）、119.88p 改 6 次（DSC_8240）：轨道逐帧记下，各段时间差不随快门变；画面变化的帧与轨道重合（60p、120p 15/15；30p 在曝光晚一帧生效之前的构建上是 12/12 晚一帧）；放了 `WL-GLOG.ON` 时写出诊断文件 |
| `WL-GLOG` 日期 | 先删后建，修改时间是当次的 |
| 当前构建（`51371cf7…`，2026-12-02，DSC_8306–8310，开着诊断文件，卡几乎写满） | 4K 29.97p、1080p 59.94p（两段变焦，一段 104 次焦距变化）、100p、119.88p 都 `embed,ok`，`left_free`、`left_raw`、`gyro_setup_write_fails` 都是 0，每段从第一帧起有 IMU 数据，ffprobe 正常；卡几乎满时相机自己停止录像并留有余量，这几段的轨道（0.15–0.6 MB）都写得下，写到一半失败没有发生。卡写入很慢：临时文件一次写入最长 1.3 秒，超过 FIFO 的 1.275 秒，DSC_8310 丢了 66 ms（FIFO 溢出，丢最旧的）。与画面的时间差（光流，比较去掉 150 ms 滑动平均后的抖动）：1080p 三种帧率 +2.6～+4.8 ms（两轴一致，这个方法一向偏正几毫秒），4K 1/50 的一段 −3.8 ms（−8.0～+0.8 ms 都接近最佳；片段短、摇镜快、拖影重，测不准）；这份构建没有改动时间计算 |

### 没有验证的

- **诊断文件的开关**：放了 `WL-GLOG.ON` 时相机上会写诊断文件（DSC_8238–8241）；拿掉之后不写，这一点只在模拟器里验证过（第 3d 项）。
- **嵌入让路**（相机在嵌入过程中开始录下一段）在相机上还没走到：长片段停止后马上再录试过两次，嵌入都在下一段开始之前做完了（4 分 48 秒、4.3 GB 的片段：停止约 4 秒后嵌入完成，约 5 秒后下一段开始，原厂收尾大文件本身就要几秒）。要试的话，录约 5 分钟的 4K，停止后 1 秒内再录；前一段的诊断文件应为 `pending`、`suspends,1`，后一段应从头就有 IMU 数据。模拟器里验证过（嵌入停下、新片段每帧都有数据、录完后上一段接着做完、两条轨道完整）。
- 4K 25p / 23.976p 的 K（两段相差约 12 ms，见[曝光时间](#曝光时间)）。
- 焦距比实际晚约 4 帧（133 ms）：可以让嵌入把焦距变化提前 133 ms 生效，目前只在 30p 上测过，没有改。
- FAT32 卡上 4 GB 分段：第一段最后、第二段开头的几帧归哪段取决于原厂何时切换文件，模拟器里按 IMU 任务看到切换的时刻划分，没有在相机上验证。
- 其他固件版本；镜头只测了 12-28mm PZ（电动变焦）和 24-120mm f/4 S（手动变焦），转接环（FTZ）上的 F 卡口镜头没有试。
- **嵌入写到一半失败**只在模拟器里验证过（第 8g 项）。相机上用几乎写满的卡试过（DSC_8306–8310），但相机自己在卡满之前就停止录像并留有余量，短片段的轨道都写得下，没有走到这条路；要走到，得让轨道比相机留下的余量大（长片段：30p 每秒约 19 KB，120p 约 46 KB）。原厂文件服务在卡满时写进放得下的部分并报告写了多少、改写文件里已有的字节照常成功、seek 到末尾给出这个句柄自己的长度，这些是推断，模拟器按这样建模。
- **SD 卡补丁**（`patch.py imu-embedding --card`）：只有上面的单元测试（参考加载器和 Unicorn 里的常驻加载器），相机上没有用卡补丁试过；相机上的结果都来自直接刷入的 EG。
- **曝光晚一帧生效**在 60p、120p 上实测与画面重合（DSC_8240、8241）；30p 是用之前的构建测出晚一帧后改的，改后的构建还没在 30p 上录过；慢动作没有测。自动曝光（P、A 模式）下 +0x2B00 是否逐帧变化没有试。
- 不选镜头配置时 Gyroflow 用什么畸变模型、广角端（12 mm）不选配置是否和选 12-28mm 的配置一样好，没有试。
- 电脑上的剪辑软件对多一个 `moov` 的 MOV 是否正常：ffmpeg、AVFoundation 正常，Premiere、DaVinci Resolve 等没有试。
- Gyroflow 应用直接打开原样的片段：只核对了 telemetry-parser `0c14d5e` 本身，还没有用带这个改动的 Gyroflow 构建试过；本机的 Gyroflow 1.7.1 还是旧的解析器顺序。
- 嵌入时 IMU 任务停着，原厂的方向检测也跟着停；IMU 任务栈的大小不知道，模块用了 688 字节。

### 自己上机验证

1. 保留原厂固件；相机在 C1.20。第一项永远是：能进入"设定菜单 → 固件版本"并正常升级。
2. 刷入后关闭电子减震和镜头 VR。想看诊断文件，先在卡根目录放一个 `WL-GLOG.ON`；每段的诊断文件在卡根目录，全部录完再一起拷出来；卡上出现 `.~GY` 时也一起拷出来。
3. 1080p 29.97p 录一段三轴转动（开头静止 1 秒），停止后等 2 秒：卡上只有 `DSC_nnnn.MOV`；相机能回放；诊断文件 `embed,ok`、`video_frames` 等于视频帧数、`first_time,frame1`、`hook_drops`、`cut` 为 0；电脑上 `imu_embedding_track.py` 报告布局为原厂文件原样、轨道在后面，没有解不开或不在本帧区间的样本，每帧 6–7 个 IMU 样本；片段在 Gyroflow 里（1.7.1 及更早用 `--hide-nctg` 的副本）陀螺仪曲线在时间轴上，不做同步直接看增稳。
4. 各模式各录一段（4K、1080p 的各帧率、慢动作）：每段都能回放，`video_frames` 等于视频帧数，`width` 与实际一致。
5. 变焦录一段：诊断文件的 `focal` 行 `live_min_mm` / `live_max_mm` 跟着变，`used` 是 `live`。
6. M 模式、ISO 固定（关自动 ISO），录像中逐级改快门（例如 1/50 → 1/100 → 1/200 → 1/500，每级停几秒），画面里放些有纹理的东西并手持轻晃：诊断文件的 `exposure` 行 `live_changes` 等于改的次数、`used` 是 `live`；轨道里曝光时间变化的帧与画面亮度跳变的帧对得上（`imu_embedding_track.py` 报告曝光范围）；各段快门下增稳都不需要同步。
7. 结果记到本文，注明日期、构建 SHA-256 和现象。

## 附：gcsv 导出

`imu_embedding_track.py --gcsv` 把轨道导出成 gcsv，供读不到轨道的场合手动载入 Gyroflow（Gyroflow 打开 Z30 视频后手动选这个 gcsv，读出时间手动填：4K 21 ms、1080p 9 ms）。约定：

```text
GYROFLOW IMU LOG
version,1.3
id,Nikon_Z30
orientation,XYZ
fwversion,C1.20 Wonder Lantern
vendor,Nikon
videofilename,DSC_0043.MOV
frame_readout_time,21
frame_readout_direction,0
tscale,0.001
gscale,0.0000174532925199433
ascale,0.0001220703125
note,...
t,gx,gy,gz,ax,ay,az
0.000,0,0,0,130,-8190,410
```

- `t`：毫秒，3 位小数（`tscale,0.001`），**第一行总是 t = 0.000**，对应视频第 0 帧的中心（中间一行的读出 − 曝光/2；gcsv 没有曝光字段，所以按曝光中点算）；慢动作片段的 t 是真实时间，在 Gyroflow 里要按慢动作处理。
- `gx,gy,gz`：传感器原始三轴，单位毫度/秒（`gscale` = π/180/1000，换成 rad/s），已减去本段零飘。`ax,ay,az`：加速度计原始值，`ascale` = 1/每 g 的 LSB，按 `ACCEL_CONFIG0` 的量程算（0：±16 g … 3：±2 g）。
- 短的键值行在前、长的 `note` 在最后（telemetry-parser 只在文件前 500 字节里找 `frame_readout_*` 等字段）。第一行 `GYROFLOW IMU LOG`，列按位置解析，至少 4 列。`id` 会被当作机型名（下划线换成空格），`note`、`fwversion`、`videofilename` 只作为附加信息保留。
