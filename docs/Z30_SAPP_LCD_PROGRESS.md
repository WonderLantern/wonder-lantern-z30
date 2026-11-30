# Nikon Z30 裸机 `SAPP.BIN` 亮屏（救砖图形界面）阶段性总结

> 更新时间：2026-11-30  
> 目标：在主固件 `MAIN` 损坏（变砖）无法启动时，通过 NOR BootLoader 的 `PLAY + i + DELETE` 加载纯裸机 `SAPP.BIN`（加载地址 `0x40100000`，`Device=3, Model=10`，对 NOR 100% 只读），独立点亮 Nikon Z30 LCD 屏幕并绘制救砖图形界面。

---

## 一、已在真机 Nikon Z30 上 100% 验证通过的里程碑

1. **完整备份真机 128 KB NOR BootLoader**：
   - 文件：`build/z30-hw-capture/BLDUMP.BIN`（131,072 B，SHA-256 `b5e331a1c0c5d310df44ab768cdc9ae51fefb42bb768548bd185a08c88f4d96f`）。
   - 提取出 Z30 精确 BootLoader 入口与地址：
     - CPU1 WFE 邮箱：`0x100126A0`
     - 片上 Boot SRAM 栈：`0x04008E00`
     - 无缝交接回原厂 `MAIN` (`0x10020000`)：`0x1000A22C`
   - 确认 BootLoader 本身只初始化了 `0x04264000 / 0x04266000 / 0x04280000..2000 / DDR / SDHCI`，不碰 ExMCU、`DISP1` 或 `0x20016000`。

2. **`C2` 最小 SAPP → 原厂 `MAIN` 无缝交接 + PWM 邮箱回读链路全通**：
   - 最小交接脚本：`tools/build_sapp_c2_handoff.py`（绿灯闪 3 下 → 写 PWM ch 2/3 邮箱 `0x2C011200..0x2C0113FF` → 停 `0x04266000` → 跳 `0x1000A22C` 正常进原厂 UI）。
   - 邮箱落盘补丁：`tools/build_mbox_dump_patch.py`（纯只读 `WL.PATCH`，`resident_id = 0xFB4015B4`，正常开机自动写 `A:\Z30\MBOX.BIN`）。

3. **裸机 `SPI0`/`SPI1` 物理 ExMCU 双向通信 100% 比特级打通**：
   - 修复了 4 处协议细节：`+0x3C = 1` 整帧保持、`+0x34 = 0x0990` + Bank `0x18` bits 10/13、发完 128 word 后延时 500 µs 再拉低 `+0x3C`、帧尾 `total_frags/frag_index` 位于 `buf[0xFC]/buf[0xFD]`（非 `0xF8/0xF9`）。
   - 用 `tools/build_sapp_exmcu_mbox.py` 抓回真机物理 ExMCU 对 `CH 1 cmd 1` 的真实 `SPI1` 回包并归档到 `build/z30-hw-capture/MBOX_exmcu.BIN`：
     - `0x2C011208` (`reply[0..3]`): `01 01 1C 00`（`CH=1, SEQ=1, LEN=0x1C`）
     - `0x2C01122C` (`reply[8..11]`): `02 02 00 00`（`CMD=0x02` Boot Hello ACK）
     - `0x2C011308` (`reply[12..15]`): `30 31 2E 32`（ASCII `"01.2"`，真机 ExMCU 版本号）
     - `0x2C01132C`: `0x5A300312`（`TX_ACK=1, RX_RDY=1`）

4. **裸机 `SPI9` (`0x2C0A0900` + CS `0x04282010 b8`) 100% 直控物理 LCD 面板**：
   - 在 `tools/build_baremetal_takeover_patch.py` 亮屏接管态下，用与 `SAPP.BIN` 完全相同的裸机 `SPI9` 驱动发送 `0x028`（DISPOFF）→ 延时 2 秒 → `0x029`（DISPON），真机面板实测**熄灭约 2 秒后重新亮起**。

5. **裸机 720×480 YUYV422 + Alpha (`DISP1`) 显存渲染 100% 真机验证通过**：
   - `tools/build_baremetal_takeover_patch.py` 在 `cpsid if` 纯裸机模式下直接接管 `0x20146440`（YUYV422 颜色缓冲）与 `0x201464C0`（8-bit Alpha 缓冲），真机 LCD 成功显示 **8 色彩条 + 中间流畅滑动的白色动画方块**。

6. **真机亮屏全寄存器抓取 & 裸机 `SAPP.BIN` 逐位对齐验证**：
   - 已归档真机抓取：`build/z30-hw-capture/LCDDUMP.BIN`（CRG / 16 组 GPIO / SyncGen / `DISP1` / 9-bit SPI 亮度表）、`build/z30-hw-capture/DISPEX.BIN`（SysCtl `0x04280024..88` / `0x04287000..08` / `0x2014D000..E000`）。
   - 在 `tools/build_sapp_baremetal_disp.py` 中逐项反汇编原厂初始化链（`0x1002D700` → `0x10053884` → `0x100539CC` → ROM PLL 表 `0x11F88910` → `0x101FF7CA/83C` → `0x101229E0` SyncGen → `0x10282C00/102830BC` `DISP1`），并通过真机 5-bit 绿灯回读 100% 确认以下寄存器在 `SAPP.BIN` 中已与真机亮屏态逐位一致：
     - 主 PLL：`0x04281028 == 0x31004110`（`PLL[0,1,3,5]` 全开）、`0x04281030 == 0x09032C00`（`PLL8`）
     - CRG 分频与选通：`0x04281010 == 0x32000000`（需带 `0x8` 写选通位写 `0xBA100010`）、`0x04281060 == 8`、`0x04281068 == 0x00080009`、`0x04281038..48` 全部工作时钟门控打开
     - SysCtl / PERSEL / 时钟切换：`0x04280030=0x410, 0x34=0x50000000, 0x38=0x620000, 0x44=0x40`、`0x04280078=0, 0x04280084=0x11FFFFC3`、`0x04287000=0x3110`
     - 全部 12 组 GPIO（`0x00..0x2C` 的 `DATA / DIR / MUX / PULL / +0x400`）
     - `DISP1`：`0x20145100 == 1`、`0x20145210 == 0x0011F1F1`、`0x20145300 == 0x11`、`0x20145224 == 1`、`0x20145200 == 0x13`（RUNNING）、`0x2014D004 == 3`（RUNNING）

---

## 二、已排除的干扰项与最终根因锁定

1. **排除 `0x20145214` (VSYNC) 误报**：
   - 在真机原厂亮屏状态下关中断测 50 ms，`0x20145214` 读回同样为 `0x00000000`（通过 `MBOX.BIN+0x1F0..1FB` 实测确认）。此前一直为 0 是探针误报，不代表 `DISP1` 没跑。
2. **排除 `0x20016000` DRAM 重映射器**：
   - 即使搬到片上 Boot SRAM (`0x04008000`) 无 DRAM 栈执行，写 `0x20016000 = 1` 仍会导致总线挂死（绿灯长亮），裸机 `SAPP` 阶段不可触碰。
3. **排除 `DISP1` 像素时钟决定背光的可能**：
   - 在亮屏接管态下直接写 `0x20145200 = 2` 停掉 `DISP1` 输出，真机**背光依然发亮**（甚至能看到取景辅助线）。
4. **排除 I2C PMIC / 外置 PWM 背光脚 / 漏配 GPIO**：
   - Z30 无 I2C PMIC（仅 `I2C ch=2 addr=0x68` 陀螺仪）；`TFTBACK` (`0x1028BE68`) 只调用 `SPI9`；12 组 GPIO 输出脚（高有效 + 低有效）已与 `LCDDUMP.BIN` 100% 对齐。
5. **最终锁定唯一未打通环节——物理 ExMCU 面板供电 / 背光轨命令**：
   - `SPI9`、`DISP1`、CRG/PLL、全部 GPIO 均已真机实锤或逐位对齐，而纯冷启动 `SAPP.BIN` 依然无任何微弱背光（哪怕在零 DMA 纯白背景 `0x20145618 = 0x03EBEBEB` 下）。
   - 说明物理 ExMCU 尚未收到真正打开 LCD 面板/背光供电轨的命令（目前只发送了 `z30-qemu` mock 跑出来的 7 帧，尚未读过物理 ExMCU 对 `CH 1 cmd 8` / `CH 1 cmd 10` 的真实回包，也尚未反汇编 ROM 中 `0x11F879E0..0x11F87A24` 电源轨表的所有调用者）。

---

## 三、下次拿到相机后的精确推进步骤

1. **在 `eg2090_0120a0.bi` 中完整反汇编 `0x11F879E0..0x11F87A24`（ExMCU 电源轨表）及其调用链**（无需真机即可先做完）：
   - 查清 `CH 1 cmd 8`、`CH 1 cmd 10` 以及 `0x11F879E0..0x11F87A24` 里每一行（如 `03 0c 0a 01`、`01 0a 0c 01`、`03 0c 0d 02` 等）分别控制哪路电源轨，尤其是哪一条命令真正开启 LCD/背光供电。
2. **用 `SAPP.BIN` 5-bit 绿灯（或写 SRAM 后单帧交接）读回物理 ExMCU 对 `CH 1 cmd 8` 和 `CH 1 cmd 10` 的真实状态码**：
   - 确认物理 ExMCU 是否接受了 `cmd 8 / cmd 10`，还是返回了错误/需要前置命令。
   - 也可在正常开机 `WL.PATCH` 里做一个早期 `exmcu_tx` 钩子，直接抓真机原厂开机前 2 秒发给物理 ExMCU 的**每一帧真实命令**（此前 `MCULOG.BIN` 挂得太晚，只抓到了开机后的 `CH 10` 心跳）。
3. **一旦零 DMA 纯白背景点亮 LCD 背光**：
   - 立即切回 720×480 YUYV422 彩条，确认 `DISP1` 访问 `0x40200000` DRAM 显存的 DMA 地址（直通或别名）；
   - 封装成干净的救砖 `SAPP.BIN` 图形界面框架（文字菜单 + 按键轮询 + 进度条）。

---

## 四、关键脚本与真机归档索引

- 裸机冷启动亮屏主脚本：`tools/build_sapp_baremetal_disp.py` → `SAPP.BIN`
- 亮屏后纯裸机接管验证脚本：`tools/build_baremetal_takeover_patch.py` → `output/takeover/Z30/WL.PATCH`
- `C2` 最小 SAPP 无缝交接：`tools/build_sapp_c2_handoff.py` → `output/sapp-c2/SAPP.BIN`
- `C2` ExMCU 回包抓取对：`tools/build_sapp_exmcu_mbox.py` + `tools/build_mbox_dump_patch.py`
- 真机只读寄存器抓取补丁：`tools/build_bl_dump_patch.py`、`tools/build_lcd_dump_patch.py`、`tools/build_disp_extra_dump_patch.py`
- 真机硬件归档目录：`build/z30-hw-capture/`（含 `BLDUMP.BIN`、`LCDDUMP.BIN`、`DISPEX.BIN`、`MBOX_exmcu.BIN`、`WL.PATCH.prev`）
- QEMU 跟踪归档：`build/z30-qemu-lcd-trace/devices.log`、`build/z30-crg-syncgen-disp.txt`、`build/z30-persel-bus.txt`、`build/z30-axi-fabric.txt`、`build/z30-disp-bridge.txt`、`build/z30-soc-blocks.txt`
