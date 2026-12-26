# Nikon Z30 USB 直连调试与遥控工具（开发与 AI 自动化指南）

本工具用于在 **不反复拔插 SD 卡、不用手机录屏** 的前提下，通过 USB（macOS ImageCaptureCore / Windows WPD）或 Wi-Fi PTP/IP 直接查看 Z30 菜单图层、读取 `WL.LOG`、遥控机身导航按键与拨轮，并在获得人工确认后推送新的 `WL.PATCH`。

## 安全红线（人工与 AI Agent 均须严格遵守）

1. **禁止未经人工审议与明确授权直接写卡或刷机**：
   - AI Agent 可以独立完成代码修改、构建检查与 Unicorn/单元测试，但**在向相机推送 `WL.PATCH`、`EG209020.BIN`、`CORE.ZMOD` 或执行任何固件刷写前，必须先向用户展示变更摘要与离线测试结果，获得明确批准后再执行**。
   - 严禁未经允许在循环中自动反复覆盖 `WL.PATCH` 或尝试未知内存地址写入。
2. **严禁绕过 `WL.DEV` 门控或扩展高危按键**：
   - 相机端遥控指令 `0x9FFC` 强制校验卡上存在 `A:\Z30\WL.DEV`；无此标记时拒绝执行（返回 `0x2002`）。
   - `0x9FFC` 仅允许 11 个导航动作白名单（`up`、`down`、`left`、`right`、`ok`、`back`、`menu`、`main_left`、`main_right`、`sub_left`、`sub_right`）。**禁止将快门、半按、录像、删除、格式化、菜单重置或固件更新加入白名单**。
3. **区分临时热加载（`TEST.PAT`）与持久化补丁（`WL.PATCH`）**：
   - 遥控模块编译为独立的 `TEST.PAT`（0 条 ROM 改动，仅链式挂接 `DEBUG_STATE_CELL + 0x60`），经 `0x9FF9` 热加载进内存，**相机重启即自动卸载**，不影响日常拍摄。
   - 正式功能补丁 `WL.PATCH` 会持久化写入 SD 卡 `A:\Z30\WL.PATCH`，推送完成后需人工开关相机电源重启生效。
4. **单步可逆验证原则**：
   - 每次按键带递增序号 `seq`（相机端自动去重，防止 USB 重试误连发 `ok`）。
   - 实机测试优先做可逆操作（例如 `menu → down → up → menu` 或 `back → right → left → back`），确认无误后再测保存类操作。

## 前置条件

- 相机已刷入 **Resident Loader 2.5+**（含常驻 `debug_ptp`：`0x9FF1..0x9FF9`）。
- SD 卡上存在开发标记文件 `A:\Z30\WL.DEV`（启用 `0x9FF1` 读画面、`0x9FF9` 热加载、`0x9FFC` 遥控）。
- 本地具备原厂固件更新包 `Z_30_0120.bin`（用于内存构建 `TEST.PAT`，默认自动在仓库根目录或上级 `WonderLanternZ30/` 查找，也可通过 `--source` 指定）。

## 常用方式

### 1. 本地 Web 调试台（人工交互）

```sh
python tools/z30_remote_gui.py
```

默认打开 `http://127.0.0.1:8768/`（仅监听本机回环并启用 `X-Z30-Token` 校验）：
- 进页面自动抓取首帧并默认每 2.5s 串行刷新（720×480 RGBA UI 图层）；
- 点击 **「⚡ 启用遥控」** 自动读 `WL.LOG` 获取常驻加载器 ID、在内存构建 `TEST.PAT`、推送并热加载；
- 支持网页方向盘/拨轮点击与键盘快捷键（方向键、`Enter`=OK、`Esc`/`Backspace`=i/返回、`M`=MENU、`[`/`]`=主拨轮、`,`/`.`=副拨轮）；
- 右下角支持拖入或选择已审核的新 `WL.PATCH` 一键推送到卡。

### 2. AI Agent / 脚本化单会话闭环（无需浏览器）

使用 `--script` 可在**同一次 USB 会话**内连续执行启用遥控、按键、等待、截屏与读日志，输出结构化 JSON，AI 可直接读取保存的 PNG 截图做视觉验收：

```sh
python tools/z30_remote_gui.py --script \
  "enable,back,wait:300,shot:/tmp/01_imenu.png,right,wait:250,shot:/tmp/02_next.png,left,wait:250,back,log"
```

支持的批处理指令：
- `enable`：自动读 `WL.LOG` 提取加载器 ID，构建并热加载遥控模块 `TEST.PAT`
- `up` / `down` / `left` / `right` / `ok` / `back` / `menu` / `main_left` / `main_right` / `sub_left` / `sub_right`（或加前缀 `key:`）：发送对应遥控指令
- `wait:<ms>`：延时（`0..30000` 毫秒）
- `shot:<path>`：抓取当前 720×480 UI 画面为 PNG
- `log`：读取 `A:\Z30\WL.LOG`

单项快捷命令：

```sh
python tools/z30_remote_gui.py --screenshot /tmp/z30.png
python tools/z30_remote_gui.py --log
python tools/z30_remote_gui.py --enable-remote
python tools/z30_remote_gui.py --key menu
```

## 相关文件与离线验证

- `src/z30_extensions/features/research/ptp_remote.py`：相机端 `0x9FFC` 汇编模块（经 `0x102F0D14` + `0x102F1844` 写入输入环并调用 `0x1046283C` + `0x10462894(handle, 2)` 唤醒 UI 任务）。
- `tools/build_ptp_remote.py`：独立构建 `TEST.PAT` 的命令行脚本。
- `tools/z30_remote_gui.py`：Web 调试台、`RemoteSession` Python API 与 `--script` 批处理入口。
- 离线验证命令（无需连接相机，含 Unicorn 原厂解码器 `0x102F0E38` 对照验证）：

```sh
python -m unittest tests/test_ptp_remote.py tests/test_z30_remote_gui.py tests/test_ptp_icc.py -v
```
