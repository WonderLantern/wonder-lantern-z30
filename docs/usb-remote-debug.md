# USB 菜单遥控与直连调试

## 1. 功能概述

本工具通过 USB（macOS ImageCaptureCore / Windows WPD）或 Wi-Fi PTP/IP 直连尼康 Z30，提供菜单画面实时查看（720×480 RGBA UI 图层）、`A:\Z30\WL.LOG` 读取、机身导航按键与拨轮遥控，以及经人工确认后的 `WL.PATCH` 卡补丁推送能力。

除人工交互调试外，本工具也适合用于 **AI 辅助自动开发与实机验证**：相机经 USB 接入电脑后，自动化脚本或 AI 开发助手可直接通过命令行（`--script` / `--screenshot` / `--key` / `--log`）操作相机菜单、抓取实时 UI 截图并核对运行日志，补齐从“改代码 → 离线测试”到“直连真机自动验证新功能”的闭环。

主要组成：
- `src/z30_extensions/features/research/ptp_remote.py`：相机端遥控模块（`0x9FFC RemoteInput`、`0x9FFE SetRemoteMode`、`0x9FFF RemoteTouch`、`0x9FF0 SoftReboot`，0 条 ROM 改动）。
- `src/z30_extensions/features/research/ptp_ui_frame.py`：通过原厂 memcpy 获取固定大小的 UI 画布（`0x9FFD`），与遥控共同构建。
- `tools/ptp_remote_client.py`：线程安全的 PTP 会话客户端、PNG 编码器与两阶段预校验批处理执行器。
- `tools/z30_remote_gui.py` + `tools/z30_remote_gui.html`：仅监听本机的 Web 调试台与命令行入口。
- `tools/build_ptp_remote.py`：`TEST.PAT` 独立构建脚本。

## 2. 支持的平台与依赖

- **macOS（USB）**：基于原生 ImageCaptureCore 桥接（`tools/ptp_icc.py` + `tools/ptp_icc_bridge.m`，首次运行需已安装 Xcode Command Line Tools 的 `clang`）。
- **Windows（USB）**：基于 Windows Portable Devices（`tools/z30_ptp_xfer.py` 中的 `WpdClient`）。
- **跨平台（Wi-Fi）**：通过尼康原厂 PTP/IP（TCP 15740 端口，`--ip <相机 IP>`）。
- **Python 依赖**：Web 调试台与 PNG 编码仅使用 Python 标准库；动态构建 `TEST.PAT` 复用项目现有的 `keystone` 依赖。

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
- **相机画面**：连接后自动持续刷新 720×480 UI 图层，右上角实时显示当前帧率（`FPS`）与「保存 PNG」按钮。高速模式每帧完成后等待 20 ms 再请求下一帧，按键后等待 60 ms 再抓图；基础模式使用原有读取方式，间隔 2.5 秒。
- **机身操控（仿 Z30 布局）**：机顶区提供原厂 PTP **拍照**（`0x9207`）、**录像**（`0x920A`/`0x920B`）、`ISO` 以及主/副拨轮；机背区提供 `DISP`、`AE-L`、`i / 返回`、方向键 + `OK`、缩放 `+`/`−`、`MENU`、`▶ 回放` 与 `🗑 删除`。拍照或录像停止后，右侧 **「最新成片」** 卡片自动拉取标准 PTP 缩略图（`0x100A GetThumb`）预览，需要完整原片时点击 **「下载原图」**（`/api/media/latest`）。支持键盘快捷键：方向键、`Enter`（OK）、`Esc`/`Backspace`（i / 返回）、`M`（MENU）、`D`（DISP）、`P`（回放）、`+`/`-`（缩放）、`[`/`]`（主拨轮）、`,`/`.`（副拨轮）。
- **更新补丁与软重启**：拖入或选择本地 `WL.PATCH` 文件，经容器完整性与当前连接相机加载器 ID 兼容性校验，并经弹窗二次确认后写入 `A:\Z30\WL.PATCH`。推送完成后可点击 **「软重启相机」**（带二次确认，默认 8 秒后经 ExMCU RTC 自动重新开机，约 19 秒恢复 USB 在线），也可手动开关机生效。
- **运行日志**：通过 `0x9FF6` 读取并显示 `A:\Z30\WL.LOG`。

## 6. 命令行与批处理自动化

单次快捷命令：

```sh
python tools/z30_remote_gui.py --screenshot /tmp/z30.png
python tools/z30_remote_gui.py --liveview-shot /tmp/z30_lv.jpg
python tools/z30_remote_gui.py --thumb-latest /tmp/z30_thumb.jpg
python tools/z30_remote_gui.py --log
python tools/z30_remote_gui.py --enable-remote
python tools/z30_remote_gui.py --key disp
python tools/z30_remote_gui.py --capture
python tools/z30_remote_gui.py --record 3
python tools/z30_remote_gui.py --pull-latest /tmp/z30-media
python tools/z30_remote_gui.py --reboot
```

`--screenshot` 和批处理的 `shot:` 先尝试高速截图（`0x9FFD`）。相机明确返回不支持时才回退到 `ReadMem`。截图不上传、不热加载、不发送按键。高速帧长度异常或通信失败时直接报错。高速模式的批处理结果中 `canvas_ptr` 为 `null`。

单会话批处理在执行前校验所有步骤的语法和参数，成功时输出 JSON。加载失败、按键投递不完整或序号重复时中止。中止前的按键可能已生效，先核对截图再决定是否重试。

```sh
python tools/z30_remote_gui.py --script \
  "enable,back,wait:300,shot:/tmp/01_imenu.png,right,wait:250,shot:/tmp/02_next.png,left,wait:250,back,log"
```

支持的步骤：`enable`、`up`、`down`、`left`、`right`、`ok`、`back`、`menu`、`main_left`、`main_right`、`sub_left`、`sub_right`、`disp`、`playback`、`delete`、`zoom_in`、`zoom_out`、`ae_l`、`iso`（或 `key:<动作>`）、`capture`、`af_capture`、`record:<秒>`、`lv:<文件路径>`、`thumb:<文件路径>`、`pull:<目录>`、`wait:<毫秒>`（`0..30000`）、`tap:x:y`（左上角为原点，x 为 0–719，y 为 0–479）、`reboot` / `reboot:<秒>`（`8..30`，默认 `8`，自动等待重连）、`shot:<文件路径>`、`log`。

## 7. 临时模块生命周期（`TEST.PAT`）

连接、重连及 CLI 的 `enable` 均不写卡。首先探测 `0x9FFD`，收到完整帧就复用。只有明确返回不支持才检查开发标记和卡上文件，加载之后再次探测。若相机通过标准 PTP 暴露 `Z30/TEST.PAT`，客户端会逐字节核对本地构建结果。文件不匹配时保留基础预览。

加载器 2.5 的 ReadFile 不支持读取 TEST.PAT，实测 Z30 还可能隐藏整个 Z30 目录。首次部署时使用 `tools/build_ptp_remote.py` 将联合包构建到空目录，再放到开发卡的空闲 `Z30/TEST.PAT` 位置。请保留其他实验使用的文件。

相机隐藏 Z30 目录时，确认开发卡上是本工具的联合包后，直接点击网页上的 **「连接相机」**：首次会弹出一次确认框，确认后本次服务会记住当前加载器 ID，后续相机重启只需再点「连接相机」即可直连高速画面与遥控。加载器 ID 无法识别换卡，换卡或换实验前请重启调试服务。若希望启动时即免弹窗确认，也可用以下命令启动（换卡或换实验前应停止该服务并去掉该选项）：

```sh
python tools/z30_remote_gui.py --prepared-test-pat
```

- `ptp_remote.py` 与 `ptp_ui_frame.py` 构建为独立的 `TEST.PAT`，包含 **0 条 ROM 改动**，加载时仅链式挂接到 `DEBUG_STATE_CELL (0xC1832D40) + 0x60`，与 Core API（`0x9FFA`）和 `ReadNamed`（`0x9FFB`）互不冲突。
- **相机重启后**，内存中的临时遥控模块会自动清空；SD 卡上的 `A:\Z30\TEST.PAT` 文件会保留直至被覆盖或手动删除，但开机时不会被加载器自动加载。

## 8. 安全限制

- **开发标记门控**：卡上缺少 `A:\Z30\WL.DEV` 时，`0x9FFC`、`0x9FFE`、`0x9FFF` 与 `0x9FF0` 均直接拒绝执行（返回 `0x2002`）。
- **导航白名单**：动作表仅包含上述 11 个菜单与拨轮动作，不包含快门、半按、录像、删除、格式化等按键。（注：在危险菜单项高亮时发送 `ok` 仍由调用方负责确认。）
- **连续重复序号去重**：客户端从随机非零 32 位序号开始递增，回绕时跳过零。相机端记住最近一次非零 `seq`，连续收到相同序号时跳过注入并返回 `result=2`，避免传输重试导致误连发 `ok`。
- **软重启零持久写入**：`0x9FF0 SoftReboot` 仅写入易失性 DDR RAM 结构体 `0xC23A51E8` 并调用原厂 `BSShutdown` 正常关机，不写 NVRAM/NOR 闪存、不触发看门狗；断电重启后内存自动清零且 `TEST.PAT` 不自动加载，不会形成反复重启循环。
- **Web 写入范围受限**：Web 接口 `/api/push` 仅允许写入 `wl-patch`，且强制校验 `WLCP` 容器合法性及补丁 `resident_id` 与当前连接相机 `WL.LOG` 中的实际加载器 ID 匹配（或通用 `0`）；其他写入目标（如 `eg-bin`、`zimage`）仅保留在独立 CLI 工具 `tools/z30_ptp_xfer.py`。
- **开发自动化与人工确认边界**：
  - **可直接执行**：通过离线单测与校验后，向 SD 卡推送 `TEST.PAT` / `WL.PATCH`（均为可拔卡恢复的存储卡文件）以及触发 `0x9FF0` 软重启，可在 AI 自动化调试流程中直接执行；网页端的推送与软重启按钮继续保留浏览器二次确认弹窗以防误触。
  - **AI 代理调用命令约定**：执行 `z30_ptp_xfer.py` 推送或 `z30_remote_gui.py` 遥控/软重启时，应保持**单条独立命令 + 字面量路径**，避免在同一条 shell 命令中使用变量赋值/展开（如 `OUT=...`、`"$OUT/..."`）、命令替换（`$(...)`）或 `&&` 链式拼接多条操作，也不要把离线构建/单测与 USB 真机操作拼在一起，以便终端审批机制按命令前缀复用授权。
  - **需人工明确确认**：推送代码到远端仓库（`git push`）、刷写常驻固件（`EG209020.BIN` / NOR 闪存）或修改常驻加载器，必须经人工确认后方可执行。

## 9. 测试与验证情况

离线单测命令（无需连接相机，若本地存在 `Z_30_0120.bin` 会一并运行 Unicorn 原厂解码器验证）：

```sh
python tools/run_tests.py test_ptp_icc test_ptp_remote test_ptp_remote_client test_z30_remote_gui test_license_headers
```

- **已离线验证**：Unicorn 下全部 11 项动作对照原厂 Z30 C 1.20 解码器 `0x102F0E38` 与 UI 唤醒（`0x1046283C` + `0x10462894`）；`WL.DEV` 门控、连续重复序号去重、回调链式挂接；加载失败阻断、按键不完整报错、预热超时后复用同一桥接、独立截图探测与回退、重复启用幂等、上传截断与 `RuntimeError` 中止清理、加载器 ID 不匹配拦截、截图 Token 校验及两阶段 `--script` 预校验。
- **已实机验证（Z30 C 1.20，常驻加载器 2.5，macOS USB）**：720×480 UI 画面抓取（`0x9FF1` / `0x9FFD`）、原厂实时取景（`0x9201` / `0x9203`）与 UI 双层叠加、`WL.LOG` 读取（`0x9FF6`）、`TEST.PAT` 上传与热加载（`0x9FF9`）、主菜单/设定菜单/i 菜单按键导航（`0x9FFC`）、网页单点触屏（`0x9FFF`）以及 8 秒 / 10 秒 / 15 秒软重启与 USB 自动重连（`0x9FF0`，8 秒延迟端到端约 19.2 秒恢复在线）。
- **尚未实机验证**：Windows WPD 与 Wi-Fi PTP/IP 下的 `z30_remote_gui.py`、Windows 下 `0x9FFE` 远程取景切换、多标签页并发压力测试。

## 10. 已知限制

- UI 画布（`0xC18200BC`）仅包含 720×480 菜单与叠加层；完整取景画面需配合原厂 `0x9201`/`0x9203` 实时取景图层叠加显示。
- 推送新的 `WL.PATCH` 后需重启相机生效（可通过 `0x9FF0` 软重启自动完成，约 19 秒恢复连接，或手动开关机）。
- 网页「保存 PNG」将当前实时取景和 UI 图层合成为 720×480 的 PNG；CLI 下 `--screenshot` / `shot:` 抓取 UI 图层，`--liveview-shot` / `lv:` 抓取实时取景器 JPEG，`--thumb-latest` / `thumb:` 抓取最新成片缩略图。触控支持单击，不支持滑动。触控坐标不受实体按键白名单限制，请先核对当前画面再点击。
