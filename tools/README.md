# tools/

构建、验证与研究工具。命名约定是「动词_主题」，从名字就能看出用途；同一主题的工具共用主题词（如 `aspect`、`lut`、`wireless`、`portrait`）。以 `_qemu` 结尾的工具需要 QEMU，在 WSL 中运行并传 `--qemu-root ../z30-qemu`，见 [CONTRIBUTING](../CONTRIBUTING.md) 的「QEMU 检查」一节。

## 前缀约定

| 前缀 | 用途 |
| --- | --- |
| `build_*` | 生成数据或构建产物：卡文件（`build_card.py`）、CJK 补字（`build_cjk_glyphs.py`）、GUI 发布包（`build_gui_exe.py`）、各功能载荷与研究夹具 |
| `verify_*` | 检查构建产物或功能行为是否符合预期（QEMU、Unicorn 或离线），交付前检查用它 |
| `probe_*` | 在 QEMU 或真机上探测原厂行为、挂钩点与状态，多为一次研究课题的探针 |
| `inspect_*` | 解析原厂模块与协议，弄清某块功能如何实现 |
| `read_*` | 读取日志与转储（`WL.LOG`、CMOS/DSP/EXMCU 日志、trace 等） |
| `trace_*` | 跟踪原厂调用链与数据流 |
| `make_*`、`gen_*` | 生成测试素材、截图与文档 |
| `compare_*`、`analyze_*`、`check_*`、`eval_*`、`decode_*`、`parse_*` | 对照、分析与解码类工具 |
| `run_*`、`replay_*`、`prepare_*`、`render_*`、`collect_*` | 含义与英文动词一致：运行、重放、打包素材、渲染、收集 |
| `gr1_*` | GR1 显示协处理器相关研究 |
| 其他无前缀 | 各专项现场工具，见下表与目录清单 |

## 常用入口

| 工具 | 用途 |
| --- | --- |
| `regress.py` | 一键回归：`--fast` 日常改动后跑，全量提交前跑（见 CONTRIBUTING「测试」） |
| `z30_remote_gui.py` | [USB 直连调试](../docs/usb-remote-debug.md)、菜单遥控与批处理截图（`--script`） |
| `build_ptp_remote.py` | 构建开发调试用的独立 `TEST.PAT`（遥控和高速截图） |
| `build_card.py` | 构建 `WL.PATCH` 卡文件（`--patch-only` 按已刷常驻 EG 构建） |
| `verify_firmware_update_qemu.py` | 升级路径检查，交付前必跑 |
| `verify_ui_qemu.py` | 自定义菜单、中文显示与返回检查 |
| `probe_language_page_qemu.py` | 语言页在各地区码下的检查 |
| `build_cjk_glyphs.py` / `font_coverage.py` / `render_stock_glyphs.py` | 中文字库补字、查缺字与预览 |
| `build_gui_exe.py` | 打包 Windows 发布程序 |
| `prepare_module.py` / `verify_module_host.py` | SD 原生模块（ZMOD）打包与检查，见 [docs/modules.md](../docs/modules.md) |
| `build_mod.py` / `new_mod.py` | 构建与新建跨机型 Mod，见 [docs/mod-framework-architecture.md](../docs/mod-framework-architecture.md) |
| `read_wl_log.py` | 读卡上的 `Z30/WL.LOG` |

一次性研究探针的使用背景和运行命令记录在 `docs/` 对应专题文档里；新功能的开发与交付流程见 [CONTRIBUTING](../CONTRIBUTING.md)。
