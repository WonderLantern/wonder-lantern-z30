# 离线验证

> 当前：`aspect-profiles` 将自定义画幅与动态半透明遮幅合并为一个预设，`full` 默认包含。v42 本次回放问题已获用户机身正常反馈；其本地执行、QEMU 与实机范围见 [v42](research/aspect-lifecycle-v42.md)。以下逐版本条目保留当时状态。

> 最新状态：[v36](research/aspect-mask-menu-v36.md)补齐遮幅外缘、移除下层残留缺口，并按用途分类菜单。七档 LCD 遮幅、21 个控件前景、3736 个边缘像素及简/繁/英文原生菜单检查通过。本版机身效果待确认；以下保留历史记录。

> 最新反馈：v22 减细导致双线复现。新增 [v23](aspect-border-caps.md)，恢复长边参数 8、保留短端帽 2；实机效果未确认。以下为历史版本记录。

> 后续实机反馈：v21 单线已确认，但端部突出。较细笔画实验见 [v22 细线与端部调整](aspect-border-fine.md)，效果尚待真机确认。以下保留历史版本证据。

> 2026-10-18：用户屏幕照片确认 v20 黄色边框出现，同时暴露双线。v21 仅调整笔画宽度，原厂转换与驱动提交、资源保护检查通过，单线实机效果未验证。见 [v21](aspect-border-stroke.md)。

> 2026-10-17 最新复测更正：4:3、5:4 在 v8 下仍出现整幅横向压缩，且存在间歇性表现；撤回此前“v8 已修复”或“全部画幅实机通过”的结论。其余四种宽画幅据用户反馈正常。全尺寸 DX 横向裁切尚待真实拍摄管线验证，以下历史成功反馈不作为当前验收结论。


2026-10-17 状态更新：此前“全部八项功能实机检验通过”的结论已更正。多画幅中的 4:3、5:4 主图仍可能整幅横向压缩；独立 DX 4:3 实验输出为 4952×3712，但用户未观察到左右裁切。当前通过的本地下游配置与缩放参数检查不能替代实机像素验收。v10 诊断范围见[诊断说明](aspect-diagnostic.md)。其他功能的既有验证不因本次画幅失败而改写。

新增全信息 DISP 页的适配器差分、原厂控件回归和 QEMU 六页循环见[全信息 DISP 页](liveview-full-info.md)。

UI 标题、侧栏、返回按钮、双语文字、首次入口乱码，以及独立错误提示页和声音配置保存/恢复的回归见 [UI QEMU 验证](ui-qemu.md)。声音配置的文件服务测试使用明确模型，不能代替实机断电和 SD 写入验证。

机内码率档位通过 `tools/verify_bitrate_profiles.py` 检查三档 × 30 条原厂模式记录、完整记录字段、越界写入、首次读取恢复、配置损坏和写入失败；SD 服务为明确的指令测试模型。`tools/verify_bitrate_profiles_qemu.py` 在辅助 QEMU 中运行原厂模式索引、菜单和图形管线，SD 服务使用明确诊断覆盖。详细流程与实机缺口见[码率档位说明](bitrate-slowmo-uncap.md)。

## 只读区写入检查（v105，2026-12-06）

起因：上游 `9dab688` 之后的 full 构建刷机后，开机约 3 秒卡死、按 MENU 卡死，看门狗循环重启。照片 LUT 把运行时要写的缓冲区（扫描缓存、HUD 状态与像素、MIPU 缓冲等）用 `plan.alloc` 放在了 tail 里，而整个 EG 范围 `0x10000000..0x13FFFFFF` 在相机上是特权只读（[MMU 探测](card-loader-probe.md)）。第一次写入就是权限异常，出错的任务不再返回。card 构建由加载器把 tail 搬进 RAM，所以看不到这个问题；原先的单元测试用 Unicorn 把 tail 映射成可写，同样发现不了。

修复：flash 构建里，照片 LUT 的可写缓冲区放进扩展菜单状态块（`photo_lut_ui` 预留 `ram_layout()` 大小的 RAM 区）。代码先按标记地址写，再由 `photo_lut.ramify()` 改成运行时的“状态块基址 + 偏移”；13 个核心入口在状态块建立前直接返回各自的空值，开机 tick 仍在 3 秒后建立状态块。card 构建不变。

以后每次发布前跑这三项：

1. **静态**：`tools/check_rom_writes.py --source Z_30_0120.bin full`，对应单元测试 `tests/test_rom_writes.py`。构建时记录每个汇编出来的函数，用 Capstone 反汇编，跟踪 movw/movt、PC 相对常量、加减立即数，以及“常量基址 + 寄存器下标”这几种来源的地址，报出所有写到只读范围的存储指令。full 构建要求 0 条。tail 里的 C 载荷和数据表只做线性扫描、单独列出供人工复核：目前 4 条，都是菜单页元数据和原厂代码副本被当成指令解码的误报。同一函数里反复改写的基址寄存器跟踪不到，这一类由动态检查兜底。
2. **动态（QEMU 会按 MMU 权限报错）**：`tools/verify_runtime_qemu.py`。在菜单任务里依次直接调用：每个 IMU tick（状态块建立前的 1 s 和 3.5 s，以及建立后）、状态块的创建、照片 LUT 的全部入口（扫描、切换、名称、HUD、选择器、弹窗）、水平仪 / 连按 ISO 的函数和按键手势、每个功能页的标签，最后打开原厂菜单第 397 页和扩展根页。任何一个调用不返回即判失败。用 v103（未修复）验证过：第 3 个调用（照片 LUT 的 tick）就判失败。
3. **整机**：`verify_menu_categories_qemu.py`（4 个分类都能打开、进出每一页）、`verify_firmware_update_qemu.py`（设置 → 固件版本页能打开，保证始终能刷回原厂），以及开机进入实时取景。

v106 修复（用户实机：打开“水平仪类型”显示的是连按 ISO 的选项）：扩展菜单每次刷新都会调用所有功能页的 `*_labels`，“AF-C 增强”“水平仪类型”“连按 ISO”三页共用标题 / 选项 / 勾选槽，刷新时最后一个写入的 ISO 就盖掉了正在显示的页。现在全局刷新只写各页自己的名称和当前值，共用槽只在打开该页时由 `*_page_labels` 写。运行时检查增加第 6 步：依次执行每个共用页的写入函数和一次全局刷新，读回共用标题槽，必须仍是这一页的标题。v105 在这一步判失败（AF-C 增强页显示“连按ISO切换自动”），v106 三页都通过。v106 full（SHA-256 `4ae0ecd4…`）：运行时 61 个调用全部通过；菜单 4 个分类通过；固件版本页通过；单元测试 590 项通过。

v105 full（SHA-256 `e9f1aec6…`）：静态 0 条；动态 49 个调用全部通过；菜单 4 个分类通过；固件版本页显示 C 1.20；开机进入实时取景；单元测试 590 项通过（跳过 11 项）。以上都是 QEMU 证据，不能代替实机测试。

## 单元测试

在项目根目录执行，无需原厂固件：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python -m unittest discover -s tests -v
```

覆盖输入身份、CRC、补丁边界与重叠、原字节校验、追加对齐、容量、Thumb 指令生成和合成输入的解码掩码恢复。

SD 卡加载（[说明](card-loader.md)）：
- `tests/test_card.py`：重定位与卡文件格式，参考加载器结果与直接在该基址链接的结果逐字节相同，各种不一致都不写入；
- `tests/test_card_loader.py`：在 Unicorn 中执行真正的 Thumb 加载器，`full` 加载结果与参考加载器逐字节相同，并覆盖无文件、CRC、常驻 id、截断、多余数据、内存不足和预期不符；
- `tests/test_mmu_probe.py`：MMU 探测模块的指令流；
- `tests/test_fonts.py`：用 `common=True` 扩展的字体里约 7700 个新字形逐个取回一致。

2026-11-24 实机：`full` 卡文件加载正常（`WL.LOG` 为 `S=01`），拔卡恢复原厂，损坏文件被拒绝（`S=07`），固件升级不受影响。

`video-rot` 单元测试使用合成 EG（仅替换测试中的身份常量），执行真实 Plan、预设构建和 CRC 路径，核对四份大端矩阵、两处钩子、追加区、共享矩阵不变、expected 不匹配拒绝及报告。构建测试需要 Keystone，未安装时明确跳过。预设/CLI 测试核对显式接入、重复选择、菜单第 7 项和默认范围不变。

## 自动视频方向离线检查

准备哈希匹配的原版固件，在项目根目录执行：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python -m pip install '.[video,verify]'
python tools/verify_video_rot.py --source path/to/Z_30_0120.bin
# 安装 .[sound,verify] 后可检查组合与原厂 tkhd 指令：
python tools/verify_video_rot.py --source path/to/Z_30_0120.bin --combinations --emulate
```

也支持 `--extracted-eg`。基础检查使用 Keystone 构建：共享 0° 矩阵不变，原厂矩阵等值替换逐字节还原 stock；`video-rot` 只有两处 10 字节钩子及矩阵/函数追加区，CRC 残差为零。`--combinations` 检查与同屏、M900、声音、MTP、full、modular 和 module-host 组合：撤销两个视频钩子和新增尾部后逐字节等于去掉视频功能的基线，其他功能的尾部不变，顺序和重复选择不影响输出。full 已包含视频方向，额外选择 video-rot 必须与 full 单独构建逐字节一致。

`--emulate` 使用 `video_rot_fixture.py` 和 Unicorn 执行原厂视频配置、原厂姿态 getter、memcpy 和完整视频 `tkhd` 构造器，不替换这些函数。测试四种方向、未知值 4、异常值 255、不可用回退、空参数和配置校验失败、配置后改变姿态、重复构造以及多个录像对象隔离；除对象的视频矩阵外，构造出的头数据逐字节与原厂一致，并检查保存寄存器和栈。姿态 RAM、参数和封装对象是明确的合成输入，不证明传感器、文件写入或机身播放；报告保留 `camera_verified: false`。

### 现有 Z30 QEMU 的构造器检查

已构建的独立 `video-rot` EG 可用 `tools/verify_video_rot_qemu.py` 在 Linux/WSL 测试。WSL 的 Python 也需要 Keystone；例如两个项目位于同一目录时，在 WSL 的扩展项目根目录运行：

```sh
python3 -m pip install '.[video]'
python3 tools/verify_video_rot_qemu.py \
  --qemu-root ../z30-qemu \
  --stock-eg ../z30-qemu/.local/firmware/eg2090_0120a0.bi \
  --candidate build/video-rot-stage2/EG209020.BIN \
  --output-dir build/video-rot-stage2-qemu
```

候选必须逐字节匹配由原厂 EG 构建的独立 `video-rot`，且 CRC 为零；不接受任意修改固件或 `full video-rot`。QEMU 保留原厂 BIOS 哈希检查，显式 debugger 写入并读回两个钩子及追加区/CRC；初始化 scatter RAM，提供合成姿态、视频参数、封装对象和调用上下文。为从复位状态调用原厂函数，额外提供正常、不可缓存的恒等映射页表及 CP15 初始化；这些是诊断输入，不是原厂启动证据。分别运行原厂与补丁，执行四种方向、未知值 4 和异常值 255 的配置及完整视频 `tkhd` 构造、录制期间改变姿态的快照保留、重复构造、不可用回退、空参数、原厂配置校验失败和对象隔离；逐字节对照头数据，仅允许视频矩阵变化。不提供配置、姿态或 memcpy 桩。

输出 `verification.json` 及两份 QEMU 日志。此测试不是自然开机或完整录像测试；现有模型不支持完整视频录制。机器加载方式和合成上下文在报告中明确记录，默认模拟器流程不变。

第一阶段的固定矩阵构建已收到实机反馈：横拍和竖拍视频均变为竖向播放。第二阶段随后已收到横拍、两侧竖拍方向正确及录制中方向保持锁定的实机反馈；原始视频尚未在本仓库逐字节检查实际文件矩阵。


## 原厂指令执行检查

准备匹配的原版固件并安装可选依赖：

```powershell
python -m pip install '.[sound,verify]'
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python tools/verify_liveview_gates.py --source "Z_30_0120.bin" --preset full
python tools/verify_extended_features.py --source "Z_30_0120.bin"
python tools/verify_mtp_fast.py --source "Z_30_0120.bin"
```

工具使用 Unicorn 执行选定的 ARM Thumb 指令路径，输出 JSON 结果；`passed: true` 表示相应断言通过。

| 检查器 | 覆盖内容 | 限制 |
| --- | --- | --- |
| `verify_liveview_gates.py` | 两个原厂与补丁 DISP 判断窗口、256 种值、续接地址、栈及保存寄存器 | 使用合成 RAM，在原厂后续绘制服务前停止 |
| `verify_mtp_fast.py` | `mtp-fast` 包装函数：32 种 handle 类型、取值与仅计数两种模式、builder 失败、记录获取失败、栈及保存寄存器 | 句柄转换、记录获取/释放和 builder 主体为桩，不涉及文件系统、USB 或并发 |
| `verify_extended_features.py` | M 档长曝光标志、其他属性对照、模式与上限、速度枚举及请求解析、WAV 校验与 PCM 转换 | 属性、可用列表和缓冲区为明确输入，不执行完整相机 |

构建器还核对匹配固件、修改前字节、窗口重叠、容量、CRC 和视频快门原厂窗口。JSON 构建报告记录输入身份、补丁 offset 和输出摘要。

这些检查不验证完整启动、刷写、屏幕像素、触摸、扬声器或传感器真实曝光。相机表现需要独立验证，不能由离线结果推出。

## IMU 元数据（imu-embedding）检查

需要哈希匹配的原厂固件和 Unicorn；两个脚本都由 `tests/test_imu_embedding.py` 在有固件时自动运行，也可以单独执行：

```powershell
$env:PYTHONPATH = (Join-Path (Get-Location) 'src')
python -m pip install '.[sound,verify]'
# 原厂影片写入任务的状态
python research/imu_embedding/imu_embedding_movfs.py path/to/Z_30_0120.bin
# 先构建（输出目录要先建好），再用构建出的 EG 跑
python patch.py imu-embedding --source path/to/Z_30_0120.bin --output build/imu/EG209020.BIN
python research/imu_embedding/imu_embedding_emulate.py build/imu/EG209020.BIN
# --keep 目录：另存模拟器嵌好轨道的片段（给 telemetry-parser 看）
# --real-clip 相机片段.MOV：只做这一项，把相机片段当作原厂收尾后的文件来嵌入
python research/imu_embedding/imu_embedding_emulate.py build/imu/EG209020.BIN --real-clip DSC_8150.MOV --keep 目录
```

- `imu_embedding_movfs.py` 在 Unicorn 里执行原厂 `0x102CAA26`（开始）、`0x102CA3B2`（下一个文件）、`0x102CA21A`（收尾），输入是它们实际读取的请求块，文件系统、封装器和互斥锁换成桩。核对打开文件数、最新序号、`ctx(id)+0x64` 的路径，以及传给打开函数的路径指针正是 `ctx+0x64`；还核对第一段收尾不影响第二段、下一段复用 `ctx(1)`。只执行原厂代码，不证明真机的调用时机。
- `imu_embedding_emulate.py` 用构建出的整个 EG，模拟相机的影片写入任务、逐帧例程（原厂已录帧计数、首帧副本、屏幕显示的焦距）、卡（文件长度只在关闭时记下）、池内存上的写回式数据缓存和 IMU；每段嵌入后逐字节核对（原厂文件原样在前、`mdat` 和第二个 `moov` 在后、每个样本按 `gyroflow.proto` 解码、时间和 IMU 数据与注入的运动一致），并要求相机自己的 MOV 读取函数接受嵌入后的片段。场景和模型细节见[IMU 元数据](imu-embedding.md#验证)。
- 载荷与源码：`python tools/build_imu_embedding.py --check`（需要 arm-none-eabi-gcc 13.2.1）。
- 相机会不会接受一个文件：`python research/imu_embedding/imu_embedding_camreader.py Z_30_0120.bin 片段.MOV …` 在 Unicorn 里运行原厂的 MOV 读取函数 `0x10301510`（读文件和定位换成读片段），0 = 接受，6 = 拒绝；对相机上回放的 7 个测试文件（`imu_embedding_playtest.py` 生成）结果与相机一致。只读文件的盒子，GB 级片段也可以。
- 相机片段的轨道：`python research/imu_embedding/imu_embedding_track.py DSC_nnnn.MOV [--gcsv 导出.gcsv] [--repair 新文件.MOV] [--hide-nctg 副本.MOV]`：报告轨道的样本数（应等于视频帧数）、解不开或不在本帧区间的样本、每帧 IMU 样本数、缺口、焦距；导出 gcsv；另存隐藏 `NCTG` 的副本（`--hide-nctg`，已弃用：telemetry-parser 自 `0c14d5e` 起直接读原样的片段，副本只给 Gyroflow 1.7.1 及更早的版本）；`--repair` 重写轨道（副本是原厂文件在前、轨道在后的布局）。只读文件的盒子和轨道。
- 相机片段对画面：`python research/imu_embedding/imu_embedding_sync.py DSC_nnnn.MOV DSC_nnnn.GCSV [--focal-mm 焦距]`（gcsv 用上一条导出；需要 numpy、opencv-python 和 ffmpeg，不是项目依赖）。用 OpenCV 逐帧估计画面的平移和旋转，与扣掉零飘的陀螺仪做互相关，报告每个画面运动对应的传感器轴、符号、时间偏差和增益；`--write-fixed` 另存一份扣零飘、平移时间后的 gcsv，供在 Gyroflow 里对照。录的时候关镜头 VR 和电子减震，先静置几秒，再一次只绕一个轴转。
- 结果、QEMU 固件版本页检查和未验证范围见[IMU 元数据](imu-embedding.md#验证)。

## 真机验证

维护者确认已在 Nikon Z30 C 1.20 上完成以下实机验证：

- 独立 EG 模块可通过机身更新流程安装。
- `modular` 构建的 SD 宿主可加载并运行 ZMOD 模块。
- 第二阶段独立 `video-rot` 构建：横拍、两侧竖拍方向正确，录制中转动机身方向保持锁定。用户还确认连续录像切换方向、重启、所用 4K/慢动作模式以及声画、播放、照片基本回归正常。未单独记录倒置横拍结果或原始 MP4 字节检查；不将独立预设反馈扩大为所有组合的实机覆盖。
- `mtp-fast` 构建（SHA-256 `281ecaae…0dde`）在 47 JPG + 47 NEF 的卡上与原厂对照：590 条 GetObjectPropList 响应逐字节一致；文件夹属性列表约 2920 ms → 680 ms，全卡约 3220 ms → 980 ms，单对象均值约 44 ms → 19 ms。耗时随卡内文件变化；GetObjectInfo 和 GetThumb 未改动。

该确认覆盖上述安装及模块宿主流程；各常规功能（同屏显示、快门声音、M 档长曝光）的实机结果尚未在本页逐项记录。离线检查与真机验证是不同的证据来源。

### MTP 属性列表对照

`mtp-fast` 的返回内容需要在同一张卡、同一批文件上对照原厂固件。`tools/ptp_timing.py` 通过 Windows 自带 MTP 驱动发送只读操作，需要 `python -m pip install '.[timing]'`（comtypes，仅 Windows）：

```powershell
python tools/ptp_timing.py --dump stock.json      # 原厂固件
python tools/ptp_timing.py --dump patched.json    # 刷入 mtp-fast 后
python tools/ptp_timing.py --compare stock.json patched.json
```

转储覆盖每个对象的全部属性与单属性请求、文件夹 depth 1、全卡各 depth 与格式过滤，以及不存在的文件、无效 handle、不支持的属性和 group code 等失败响应；`--compare` 逐字节比较并以非零退出码报告差异。不带参数运行则测量耗时。查询期间拍摄、删除、拔卡或 USB 中断时的行为不在该对照范围内，尚未验证。

## v20 独立边框通道管理

v19 新增菜单数据中记录到 73 次通道未启用拦截、0 次生产器调用；该槽序号比文件头计数多 1，按异常菜单数据单独保留。v20 增加仅对空闲关闭通道的临时启用和恢复，见[实现、日志解释与验证](aspect-border-channel.md)，尚待实机确认。

## v19 独立边框定位

用户确认 v18 网格开启时也无黄色边框，关闭后亦无，因此物理目标未实现。v19 增加只读状态计数及格式 4 的事件 5 尾部扩展，详见[定位记录与采样步骤](aspect-border-diagnostic.md)。

## v18 独立边框试验（实机失败）

见[实现、边界与验证记录](aspect-independent-border.md)。显式启用，不改变默认 v17 构建；原先的启用通道夹具不足以证明机身显示，用户已复测失败。

## v17 框线与参考线验收

用户确认 v16 取景正常。v17 仅修改参考网格生成：36 项轴、120 项投影/样式、6 项无效输入保留原网格、36 项完整 updater/bank 参数和 36 项原厂驱动提交通过；驱动案例每次产生七项预期寄存器写入。648 项显示拟合与 84 项成片参数同 v16；另有主几何、预览、诊断与菜单回归。网格样式在成片范围内重排，不是独立 GPU 叠加层；屏外边界不伪装成屏内矩形。本地 viewport 仍有合成输入；2026-10-18 用户另就 4:3／5:4 左右边界与成片一致、3×3／4×4 内部线共存的机身复测结果均为正常，补充了限定范围的实机验收。详见[行为、映射与验证边界](aspect-frame-grid.md)。

## v16 实机查询证据与原厂显示拟合

两份格式 4 实机日志确认 `0x1018AE57` 的首次/重启初始化阶段和 WH 不同。v16 将该精确调用点加入 4:3/5:4 取景输出守卫。648 项完整原厂 `0x1018ADF0` 显示计算与 84 项 v15 成片参数对照通过，另有 162 项原取景算术路径和 72 项调用点守卫检查。没有硬写缓存为 720×480；之后用户确认 v16 取景正常。该反馈不证明所有 LCD/HDMI 模式；v17 框线的独立验收见上节。原始日志保留在本地忽略目录；详见[证据、参数夹具与限制](aspect-display-fit.md)。

## v15 取景诊断与已失败的修复假设

2026-10-18 用户确认 v14 与 v13 行为相同，首次启用仍挤压。下方 v14 合成验证不代表物理修复成功。v15 只扩展状态记录：格式 4、96 槽、15384 字节；保留高频查询的 first/latest 尺寸与定义明确的取景缓存字段，等待首次挤压/重启正常的实机对照日志。15 组调用点 ABI/尺寸与 v14 等价、first 槽保留、变化过滤、冻结、导出及旧格式解码通过；还核对了真实原厂窗口函数写入的缓存偏移。其余几何、成片参数、预览与菜单回归通过。详见[采样步骤、记录字段与验证限制](aspect-view-trace.md)。

## v11 成片与 v14 首次启用历史边界

用户确认 v11 拍摄画面正常。v13 首次设置仍取景挤压，重启后正常，随后切换 5:4 正常；这不同于 v12 的重启仍挤压。v14 将目标画幅发布提前到原厂区域 setter 前，失败时回退扩展选择字段，仅成功后保存。147 组重入通知切换、13 项失败/守卫、162 项取景矩形、54 项精确调用点守卫及 84 项成片参数等价检查通过；另通过 63 项主几何、1680 项预览选择器、36 项参考框、360 项完整预览构造、59 项单元测试和诊断导出。QEMU 正常菜单生命周期的 4:3/5:4/关闭三次切换、区域联动与日志导出通过。重入通知是明确夹具，真实首次启用、任务调度和 LCD 像素仍待实机验证；参考框范围与网格共存尚未解决，直方图确认正常。见[取景调查](aspect-liveview-investigation.md)。

## 预设整合更新

自定义画幅与半透明遮幅现在属于同一个 `aspect-profiles` 预设，`full` 默认包含。普通构建不带诊断记录；默认模块摘要、组合一致性与本次回归见 [预设整合](aspect-preset-integration.md)。旧版本待确认或未提交表述保留当时范围。
