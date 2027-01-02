# USB 菜单遥控与直连调试

## USB 调试期间使用机身菜单

Z30 C1.20 的新版 `Z30/TEST.PAT` 随调试台「连接相机」或 `RemoteSession.enable_remote()` 一次加载。已经加载过旧包时，先重启机身。仅插线或后台预热不会加载。断开客户端后，菜单改动保留到机身重启。无需替换 `WL.PATCH`。

| 类别 | 只跳过 USB 条件的入口 |
| --- | --- |
| 播放、润饰 | 播放文件夹、照片查看、幻灯播放、评级、润饰共用条件（包括 RAW 处理、裁切） |
| 拍摄 | 存储文件夹、照片和视频各自的管理优化校准、多重曝光、间隔拍摄、延时视频、焦距变化拍摄 |
| 设定 | 显示屏色彩平衡 |

菜单仍检查镜头、拍摄模式、存储卡等条件。保持删除、格式化、固件更新和网络切换的原厂检查。上述范围仅指菜单入口，不能保证拍摄开始后 USB 会话仍能保持。不要让电脑文件传输和机身存储操作同时进行。进入选片界面后，取景 JPEG 可能保持在最后一帧，可用回放合成截图查看照片与控件。

## Agent 快速上手

从仓库根目录运行，先检查第 3 节的机身和开发卡要求。一次只用一个控制端。网页已连接时先点「断开连接」，再启动 CLI。不要在其他人拍摄或写卡期间接管相机。

**先观察。** 下列命令分别读取加载日志和当前菜单层，不上传补丁。示例使用相对路径，每轮测试请更换输出目录，避免覆盖上次证据。

```sh
python tools/z30_remote_gui.py --log
python tools/z30_remote_gui.py --script "shot:artifacts/run01/before.png"
```

**再导航。** 先检查截图，确认处于拍摄界面、没有待确认的操作，且开发卡上的 `TEST.PAT` 是本工具的版本。以下示例在同一个会话内启用遥控、打开菜单并截图。

```sh
python tools/z30_remote_gui.py --script "enable,menu,wait:400,shot:artifacts/run01/menu.png"
```

**验证结果。** 成功时 `--script` 向标准输出写入按执行顺序排列的 JSON 数组。按 `step` 找到截图，读取 `path` 指向的图像，核对页名和选中项。按键返回成功只说明输入已投递。页面没变时先单独补拍一帧。命令失败时保留错误信息与已有文件，避免重复执行整段脚本，尤其是拍摄、删除和重启。

| 要验证什么 | 使用哪种输出 | 可判断的内容 |
| --- | --- | --- |
| 菜单、选中项 | `--screenshot 路径.png` | 720×480 UI 层 |
| 弹窗或图形缺失 | `--layer graphics overlay.png` | 获取 GR0 与 GR1 的图形，不含取景或回放照片。见第 6 节 |
| 四格回放 | 已在回放时用 `--playback-shot 路径.png`，或在脚本中用 `playback,wait:400,shot:路径.png` | 尝试叠加照片和 UI，返回 PNG 不代表已读到照片 |
| 镜头取景 | `lv:路径.jpg` | 取景 JPEG，启动取景可能退出回放 |
| 取景加菜单 | 网页「保存 PNG」 | 当前可见的取景与 UI 合成图 |
| 最新成片 | `thumb:路径.jpg` 或 `pull:目录` | 最新文件的缩略图或原件，可能与回放选中项不同 |

拍摄、录音录像、清理文件、推送补丁和重启前核对任务授权。需要保留成片分析时不要加 `--test-cleanup`。完整步骤和示例见第 6 节，临时包核对流程见第 7 节。

## 1. 功能概述

本工具通过 USB（macOS ImageCaptureCore / Windows WPD）或 Wi-Fi PTP/IP 直连尼康 Z30，提供菜单画面实时查看（720×480 RGBA UI 图层）、`A:\Z30\WL.LOG` 读取、机身导航按键与拨轮遥控，以及经人工确认后的 `WL.PATCH` 卡补丁推送能力。

除人工交互调试外，本工具也适合用于 **AI 辅助自动开发与实机验证**：相机经 USB 接入电脑后，自动化脚本或 AI 开发助手可直接通过命令行（`--script` / `--screenshot` / `--key` / `--log`）操作相机菜单、抓取实时 UI 截图并核对运行日志，补齐从“改代码 → 离线测试”到“直连真机自动验证新功能”的闭环。

主要组成：
- `src/z30_extensions/features/research/ptp_remote.py`：相机端遥控模块（`0x9FFC RemoteInput`、`0x9FFE SetRemoteMode`、`0x9FFF RemoteTouch`、`0x9FF0 SoftReboot`）。
- `src/z30_extensions/features/research/ptp_ui_frame.py`：通过原厂 memcpy 获取 UI、回放或 LCD 图形区域（`0x9FFD`），与遥控共同构建。
- `tools/ptp_remote_client.py`：线程安全的 PTP 会话客户端、PNG 编码器与两阶段预校验批处理执行器。
- `tools/z30_remote_gui.py` + `tools/z30_remote_gui.html`：仅监听本机的 Web 调试台与命令行入口。
- `tools/build_ptp_remote.py`：`TEST.PAT` 独立构建脚本。

## 2. 支持的平台与依赖

- **macOS（USB）**：基于原生 ImageCaptureCore 桥接（`tools/ptp_icc.py` + `tools/ptp_icc_bridge.m`，首次运行需已安装 Xcode Command Line Tools 的 `clang`）。
- **Windows（USB）**：基于 Windows Portable Devices（`tools/z30_ptp_xfer.py` 中的 `WpdClient`，依赖 `comtypes`）。USB 网页请求在同一线程串行处理，以保持 COM 对象的线程归属。
- **跨平台（Wi-Fi）**：通过尼康原厂 PTP/IP（TCP 15740 端口，`--ip <相机 IP>`）。
- **Python 依赖**：基础截图与 PNG 编码仅使用 Python 标准库。回放照片及 GR 图层解码使用 Pillow（`python -m pip install Pillow`，项目 `verify` 依赖已包含），未安装时仅显示 UI。动态构建 `TEST.PAT` 复用项目现有的 `keystone` 依赖。

## 3. 相机与加载器要求

- **尼康 Z30 C 1.20**，已刷入 **Resident Loader 2.5+**（包含常驻 `debug_ptp` 指令 `0x9FF1..0x9FF9`）。
- SD 卡上存在开发标记文件 `A:\Z30\WL.DEV`（用于启用 `0x9FF1 ReadMem`、`0x9FF9 LoadPatch` 与 `0x9FFC RemoteInput`）。
- 本地具备原厂固件更新包 `Z_30_0120.bin`（默认查找仓库根目录，或通过 `--source` / 环境变量 `Z30_FIRMWARE` 指定），用于按需在内存中构建 `TEST.PAT`。

## 4. 启动方式

```sh
python tools/z30_remote_gui.py
```

默认仅监听 `127.0.0.1:8768`，且所有 `/api/*` 接口均强制校验每次启动随机生成的 `X-Z30-Token`。

常用启动参数：
- `--ip <地址>`：改用 Wi-Fi PTP/IP 连接。
- `--source <路径>`：指定原厂 `Z_30_0120.bin` 路径（默认查找 `<仓库根目录>/Z_30_0120.bin` 或 `Z30_FIRMWARE`）。
- `--resident-id <十六进制>`：要求连接的加载器 ID 与指定值一致（默认自动从 `WL.LOG` 的 `R=xxxxxxxx` 读取；不影响正式补丁上传时的实机校验）。
- `--http-port <端口>`：修改本地 Web 服务端口。
- `--no-browser`：启动服务但不自动打开浏览器。
- `--prepared-test-pat`：声明 SD 卡上已预装本工具构建的联合 `Z30/TEST.PAT`，网页端点击「连接相机」时跳过弹窗确认直接热加载（CLI 显式调用 `--enable-remote` / `--reboot` / `--script` 时默认自动允许加载被隐藏的 `Z30/TEST.PAT`）。
- `--chunk <字节>`：上传分块大小（必须为正整数，默认 256 KiB）。

## 5. 网页操作

- **连接与后台预热**：macOS USB 模式下，服务启动后会自动在后台探测相机并预热会话（状态灯依次显示「未连接」→「正在准备」→「相机就绪」），后台仅做只读探测，不会自动加载补丁或写卡。点击 **「连接相机」** 后一步完成高速画面与遥控连接。若预热等待超时，后台继续准备，前台不会另开 USB 会话。相机就绪后可再次连接。调试结束后可点击 **「断开连接」** 主动释放 USB 会话，避免长期占用相机。
- **实时取景与触屏**：网页连接后尝试启动原厂实时取景，在 JPEG 画面上叠加菜单。取景启动被拒绝时可通过新版调试包的 `0x9FFE` 切换远程模式后重试。点击画面可发送单点触控（`0x9FFF`）。旧版调试包可能仅支持截图和按键，需另行更新。
- **相机画面**：连接后优先读取原厂 GR0 和 GR1 的活动区域，回退时读取 720×480 UI 画布，右上角实时显示当前帧率（`FPS`）与「保存 PNG」按钮。高速模式每帧完成后等待 20 ms 再请求下一帧，按键后等待 60 ms 再抓图；基础模式使用原有读取方式，间隔 2.5 秒。
- **机身操控（仿 Z30 布局）**：机顶区提供原厂 PTP **拍照**（`0x9207`）、**录像**（`0x920A`/`0x920B`）、`ISO` 以及主/副拨轮；机背区提供 `DISP`、`AE-L`、`i / 返回`、方向键 + `OK`、缩放 `+`/`−`、`MENU`、`▶ 回放` 与 `🗑 删除`。支持键盘快捷键：方向键、`Enter`（OK）、`Esc`/`Backspace`（i / 返回）、`M`（MENU）、`D`（DISP）、`P`（回放）、`+`/`-`（缩放）、`[`/`]`（主拨轮）、`,`/`.`（副拨轮）。
- **最近成片**：取景器下方始终保留预览框，未连接时禁用刷新与下载。普通拍照或录像停止后自动请求最新缩略图（`0x100A GetThumb`），也可手动刷新。当前会话取得的缩略图按新到旧排成一行，重复刷新去重，宽度不足时移除最旧预览。断开连接清空网页预览，不改动卡上文件。「下载最新原图」读取请求时最新的媒体文件。
- **更新补丁与软重启**：拖入或选择本地 `WL.PATCH` 文件，经容器完整性与当前连接相机加载器 ID 兼容性校验，并经弹窗二次确认后写入 `A:\Z30\WL.PATCH`。推送完成后可点击 **「软重启相机」**（带二次确认，默认 8 秒后经 ExMCU RTC 自动重新开机，约 19 秒恢复 USB 在线），也可手动开关机生效。
- **运行日志**：网页底部保留最近三条操作，显示本地时间、动作、去重后的 PTP 指令号和请求状态。自动刷帧不计入。展开「机身日志」通过 `0x9FF6` 读取 `A:\Z30\WL.LOG`。

### 模式切换与测试清理

- 机身操控区可选「跟随机身」「照片」「视频」。切换时按需暂停取景，使用原厂 PTP 电脑控制模式（`0x90C2`）、应用模式（`0x9435`）和取景选择器（`0xD1A6`）。拍摄档临时覆盖期间机身 UI 可能变黑，取景 JPEG 仍可用。停止录像后恢复录制前的模式。使用菜单键或触屏前退回机身控制。
- 网页点「回放」后暂停实时取景，尝试合成原厂四格照片和 UI。「保存 PNG」保存当前可见的合成图。再次按回放恢复此前的取景状态。结束调试请点击「断开连接」或正常退出 CLI。关闭浏览器标签不会主动断开共享服务。拔线或断电时无法保证恢复。
- 普通拍摄保留文件。仅在独占相机、单张拍摄、无其他写卡任务时使用「测试后自动删除」（单次）或 CLI `--test-cleanup`（本次命令所有拍摄）。工具比较拍摄前后对象列表，只接受一个新媒体文件，读入内存校验长度和容器标记，再核对句柄与元数据，单文件删除并复查。超过 256 MiB、RAW+JPEG 多文件、身份不明或校验失败时不发删除命令。不要在测试中同时手动拍摄、换卡或让其他客户端写卡。文件检查不代替画质评估。需要保留样片分析时不启用清理。
- `POST /api/mode` 使用 `X-Z30-Mode: body|photo|video`。拍照或开始录像时发送 `X-Z30-Test: cleanup` 才启用该次清理。与机身删除键独立，不接受外部指定删除句柄。

## 6. 命令行与批处理自动化

单次快捷命令：

```sh
python tools/z30_remote_gui.py --screenshot /tmp/z30.png
python tools/z30_remote_gui.py --playback-shot /tmp/z30_index.png
python tools/z30_remote_gui.py --liveview-shot /tmp/z30_lv.jpg
python tools/z30_remote_gui.py --thumb-latest /tmp/z30_thumb.jpg
python tools/z30_remote_gui.py --log
python tools/z30_remote_gui.py --enable-remote
python tools/z30_remote_gui.py --key disp
python tools/z30_remote_gui.py --capture
python tools/z30_remote_gui.py --record 3
python tools/z30_remote_gui.py --mode video --liveview-shot /tmp/video.jpg
python tools/z30_remote_gui.py --script "photo,capture,wait:750,video,record:2,body" --test-cleanup
python tools/z30_remote_gui.py --script "enable,playback,wait:400,shot:/tmp/index.png,playback"
python tools/z30_remote_gui.py --pull-latest /tmp/z30-media
python tools/z30_remote_gui.py --reboot
```

`--screenshot` 和批处理的 `shot:` 先尝试高速截图（`0x9FFD`）。相机明确返回不支持时才回退到 `ReadMem`。截图不上传、不热加载、不发送按键。高速帧长度异常或通信失败时直接报错。高速模式的批处理结果中 `canvas_ptr` 为 `null`。

单会话批处理在执行前校验所有步骤的语法和参数，成功时输出 JSON。加载失败、按键投递不完整或序号重复时中止。中止前的按键可能已生效，先核对截图再决定是否重试。

```sh
python tools/z30_remote_gui.py --script \
  "enable,back,wait:300,shot:/tmp/01_imenu.png,right,wait:250,shot:/tmp/02_next.png,left,wait:250,back,log"
```

`--mode` 仅在本次进程中生效。清理模式不能与 `pull:` 或 `thumb:` 混用，以免误读旧文件。

支持的步骤：`body`、`photo`、`video`、`enable`、`up`、`down`、`left`、`right`、`ok`、`back`、`menu`、`main_left`、`main_right`、`sub_left`、`sub_right`、`disp`、`playback`、`delete`、`zoom_in`、`zoom_out`、`ae_l`、`iso`（或 `key:<动作>`）、`capture`、`af_capture`、`record:<秒>`、`lv:<文件路径>`、`thumb:<文件路径>`、`pull:<目录>`、`wait:<毫秒>`（`0..30000`）、`tap:x:y`（左上角为原点，x 为 0–719，y 为 0–479）、`reboot` / `reboot:<秒>`（`8..30`，默认 `8`，自动等待重连）、`shot:<文件路径>`、`log`。

### 按层采集（开发包实验功能）

从本分支重新构建并部署 `TEST.PAT` 后，在同一会话中使用 `enable` 或先加载该包。单独执行 `--layer` 不上传、不热加载。一次任务只读所需图层，避免抢占 USB。CLI 输出 JSON，Python 使用 `RemoteSession.capture_layer(name, out_path)`，省略输出路径时从返回值的 `data` 取图像字节。

| 名称 | 输出 | 使用场景 |
| --- | --- | --- |
| `liveview` | JPEG | 仅镜头画面。沿用原厂取景命令，可能启动取景并退出回放 |
| `playback` | PNG | 已处于支持的回放界面时，只取照片底图，不读取 UI |
| `ui` | PNG | UI 画布。即使在回放中也只取这一层 |
| `image` | PNG | UI 下方的 RGBA 表面。通过 ReadMem 分块读取，采集前后核对指针，适合静态诊断 |
| `gr0`、`gr1` | 透明 PNG | 各自的活动区域，保留屏幕坐标。未启用时对应掩码为 0，图像透明 |
| `graphics` | 透明 PNG | 一次请求两组图形区域，供检查弹窗、图标和选框，不含照片底图 |

```sh
python tools/z30_remote_gui.py --layer graphics artifacts/run01/overlay.png
python tools/z30_remote_gui.py --script "layer:ui:artifacts/run01/ui.png,layer:gr0:artifacts/run01/gr0.png,layer:gr1:artifacts/run01/gr1.png"
```

- 图形选择器为 `0x9FFD(3/4/5)`。返回的 `gr0_mask`、`gr1_mask` 仅描述本次请求采集的区域，`priority` 为原始优先级值。参数不能指定地址。支持 720×480、格式 `0x30016`、紧密排列的 YYUV422 + A8、区域宽度为 4 的倍数。按 [GR1 研究](gr1-display-worker.md) 和模拟器的有限范围模型解码。超出单次回复上限 1,382,400 字节时可分别请求两层。
- 网页 `/api/frame.png` 由服务端处理图形合成，响应头 `X-Z30-Overlay` 为 `graphics` 或 `ui`。普通取景另用原厂 JPEG 作底图，网页进入回放后由服务端合入可用的回放照片。旧包、未安装 Pillow 或不支持的布局回退到原 UI 路径。明确指定单层时不会用其他图层冒充。
- GR0 和 GR1 是 LCD 输入，尚未确认存在可直接读取的最终屏幕缓冲区。当前按 GR0 在下、GR1 在上、同层按区域编号递增合成。重叠顺序、颜色、缓冲切换及删除确认框的真实归属仍需实机验证。两次采集不保证同一帧。若提示框不可见，停止发送确认或删除键。请用测试媒体单独比对机身与各层截图。

### 回放截图的工作方式

- `--playback-shot` 只读当前画面，不发送按键、启动取景或加载补丁。网页和批处理按本会话的回放键跟踪状态，无法感知所有实体按键。用实体键进入回放后可单独使用该命令。拍摄界面下不要用它替代实时取景。
- 新版开发包保留 `0x9FFD()` 的 RGBA 接口，增加 `0x9FFD(2)`。仅在 LCD 当前显示槽满足格式 `0x300100`、720×480、两平面行距均为 720、Y 与交错色度连续且位于显示内存池时，复制 691200 字节。复制后复查显示槽和指针，变化时返回普通 UI。电脑按全范围 YCbCr 4:2:2 解码，再读取 UI 并按透明度叠加。
- 旧版 ABI 1 包会忽略选择参数，仍返回 UI。要看到照片需从本版源码重建开发卡的 `TEST.PAT` 并重启相机和服务，加载器和正式 `WL.PATCH` 无需更新。只有编号和选框时先检查开发包、Pillow 和显示格式，不能据此判定照片损坏。两层分时采集，快速翻页后应等画面稳定再比对。

## 7. 临时模块生命周期（`TEST.PAT`）

连接、重连及 CLI 的 `enable` 均不写卡。首次连接时先探测 `0x9FFD`。完整帧只证明支持截图。启用遥控还要通过 `0x9FFC(0, 0)` 只读查询，核对标识和遥控接口版本（ABI 1）。该查询不会发送按键或改变去重序号。旧包缺少查询或版本不符时保留基础预览，拒绝遥控，不重复加载。升级时请用同一版源码重建并更新开发卡上的 `TEST.PAT`，重启相机和服务。无需更新常驻加载器或 `WL.PATCH`。

只有截图探测明确返回不支持才检查开发标记和卡上文件，加载之后再次探测。若相机通过标准 PTP 暴露 `Z30/TEST.PAT`，客户端会逐字节核对本地构建结果。文件不匹配时保留基础预览。

加载器 2.5 的 ReadFile 不支持读取 TEST.PAT，实测 Z30 还可能隐藏整个 Z30 目录。首次部署时使用 `tools/build_ptp_remote.py` 将联合包构建到空目录，再放到开发卡的空闲 `Z30/TEST.PAT` 位置。请保留其他实验使用的文件。

相机隐藏 Z30 目录时，确认开发卡上是本工具的联合包后，直接点击网页上的 **「连接相机」**：首次会弹出一次确认框，确认后本次服务会记住当前加载器 ID，后续相机重启只需再点「连接相机」即可直连高速画面与遥控。加载器 ID 无法识别换卡，换卡或换实验前请重启调试服务。若希望启动时即免弹窗确认，也可用以下命令启动（换卡或换实验前应停止该服务并去掉该选项）：

```sh
python tools/z30_remote_gui.py --prepared-test-pat
```

- `TEST.PAT` 将遥控与画面操作链式挂接到 `DEBUG_STATE_CELL (0xC1832D40) + 0x60`。另由 `ptp_menu.py` 在 RAM 中的菜单分派点 `0x104BACE0` 安装一处 8 字节跳转。若其他实验已经占用该点，请重启后再连接。
- **相机重启后**，内存中的临时遥控模块会自动清空；SD 卡上的 `A:\Z30\TEST.PAT` 文件会保留直至被覆盖或手动删除，但开机时不会被加载器自动加载。

## 8. 安全限制

- **开发标记门控**：卡上缺少 `A:\Z30\WL.DEV` 时，`0x9FFC`、`0x9FFE`、`0x9FFF` 与 `0x9FF0` 均直接拒绝执行（返回 `0x2002`）。
- **导航白名单**：动作表包含第 6 节列出的 18 个机身动作，包括删除键。发送 `delete` 或 `ok` 前请核对当前画面，连续操作可能删除文件。拍照、录像使用独立的原厂 PTP 指令。
- **连续重复序号去重**：客户端从随机非零 32 位序号开始递增，回绕时跳过零。相机端记住最近一次非零 `seq`，连续收到相同序号时跳过注入并返回 `result=2`，避免传输重试导致误连发 `ok`。
- **软重启零持久写入**：`0x9FF0 SoftReboot` 仅写入易失性 DDR RAM 结构体 `0xC23A51E8` 并调用原厂 `BSShutdown` 正常关机，不写 NVRAM/NOR 闪存、不触发看门狗；断电重启后内存自动清零且 `TEST.PAT` 不自动加载，不会形成反复重启循环。
- **Web 写入范围受限**：Web 接口 `/api/push` 仅允许写入 `wl-patch`，且强制校验 `WLCP` 容器合法性及补丁 `resident_id` 与当前连接相机 `WL.LOG` 中的实际加载器 ID 匹配（或通用 `0`）；其他写入目标（如 `eg-bin`、`zimage`）仅保留在独立 CLI 工具 `tools/z30_ptp_xfer.py`。
- **开发自动化与人工确认边界**：
  - **已获任务授权的自动化操作**：通过离线单测与校验后，向 SD 卡推送 `TEST.PAT` / `WL.PATCH`（均为可拔卡恢复的存储卡文件）以及触发 `0x9FF0` 软重启，可在 AI 自动化调试流程中直接执行；网页端的推送与软重启按钮继续保留浏览器二次确认弹窗以防误触。
  - **AI 代理调用命令约定**：执行 `z30_ptp_xfer.py` 推送或 `z30_remote_gui.py` 遥控/软重启时，应保持**单条独立命令 + 字面量路径**，避免在同一条 shell 命令中使用变量赋值/展开（如 `OUT=...`、`"$OUT/..."`）、命令替换（`$(...)`）或 `&&` 链式拼接多条操作，也不要把离线构建/单测与 USB 真机操作拼在一起，以便终端审批机制按命令前缀复用授权。
  - **需人工明确确认**：推送代码到远端仓库（`git push`）、刷写常驻固件（`EG209020.BIN` / NOR 闪存）或修改常驻加载器，必须经人工确认后方可执行。

## 9. 测试与验证情况

离线单测命令（无需连接相机，若本地存在 `Z_30_0120.bin` 会一并运行 Unicorn 原厂解码器验证）：

```sh
python tools/run_tests.py test_ptp_icc test_ptp_remote test_ptp_remote_client test_z30_remote_gui test_license_headers
```

- **已离线验证**：Unicorn 下全部 18 项动作对照原厂 Z30 C 1.20 解码器 `0x102F0E38` 与 UI 唤醒（`0x1046283C` + `0x10462894`）；`WL.DEV` 门控、连续重复序号去重、回调链式挂接；加载失败阻断、按键不完整报错、预热超时后复用同一桥接、独立截图探测与回退、重复启用幂等、上传截断与 `RuntimeError` 中止清理、加载器 ID 不匹配拦截、截图 Token 校验及两阶段 `--script` 预校验。
- **已实机验证（Z30 C 1.20，常驻加载器 2.5，macOS USB）**：720×480 UI 画面抓取（`0x9FF1` / `0x9FFD`）、原厂实时取景（`0x9201` / `0x9203`）与 UI 双层叠加、`WL.LOG` 读取（`0x9FF6`）、`TEST.PAT` 上传与热加载（`0x9FF9`）、主菜单/设定菜单/i 菜单按键导航（`0x9FFC`）、网页单点触屏（`0x9FFF`）以及 8 秒 / 10 秒 / 15 秒软重启与 USB 自动重连（`0x9FF0`，8 秒延迟端到端约 19.2 秒恢复在线）。
- **新增实机验证（macOS USB，集成包 `91866b5`）**：ABI 1 握手（`0x9FFC(0, 0)`）、照片和视频模式切换、拍照/录像及恢复、缩略图（`0x100A`）与原片拉取（`0x101B`）、测试文件清理，以及 CLI `--script` 路径下的静态四格回放索引 `0x9FFD(2)` 照片平面读取与 UI 透明叠加合成（199 ms，520,340 字节 PNG）。
- **尚未实机验证**：单图全屏回放、回放放大、视频回放、连续快速翻页与不同色彩空间下的回放合成准确性；独立 `--playback-shot` 命令与 Web 调试台点击回放的实机路径；Windows WPD 与 Wi-Fi PTP/IP 下的 `z30_remote_gui.py`、Windows 下 `0x9FFE` 远程取景切换、多标签页并发压力测试。

## 10. 已知限制

- 回放照片平面合成（`0x9FFD(2)` + UI 透明叠加）已在 macOS USB 下对集成包 `91866b5` 的静态四格回放索引（CLI `--script` 路径）完成实机验证；单图、放大、视频回放、连续翻页、不同色彩空间以及独立 `--playback-shot` / Web 调试台回放点击尚未实机验证。视频档也可能因机身状态返回 `0xA004`。按键入队不代表相机已切换页面。

- UI 画布（`0xC18200BC`）仅包含 720×480 菜单与叠加层；完整取景画面需配合原厂 `0x9201`/`0x9203` 实时取景图层叠加显示。
- 推送新的 `WL.PATCH` 后需重启相机生效（可通过 `0x9FF0` 软重启自动完成，约 19 秒恢复连接，或手动开关机）。
- 网页「保存 PNG」将当前实时取景和 UI 图层合成为 720×480 的 PNG；CLI 下 `--screenshot` 抓取 UI 图层，`shot:` 在脚本进入回放后尝试合成照片，`--liveview-shot` / `lv:` 抓取实时取景器 JPEG，`--thumb-latest` / `thumb:` 抓取最新成片缩略图。触控支持单击，不支持滑动。触控坐标不受实体按键白名单限制，请先核对当前画面再点击。
