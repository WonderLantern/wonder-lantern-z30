# 用 `nor_dump` 读 NOR 引导区

Z30 的引导区在 NOR `0x10000000..0x1001FFFF`（128 KiB，分区表见
[硬件地址表](z30-hardware-map.md)），和 Z5 的 `LAPP` 是同一个槽位。这段代码决定相机
是否从 SD 卡启动，是“有没有 `SAPP` 式免拆机恢复通道、由哪个按键组合触发”的唯一答案
来源，而它**不在**升级包里，离线读不到。

`nor_dump` 是一个 WL.PATCH：在原有 `ptp_xfer` 通道上加一个只读窗口，`ptp_xfer` 的全部
操作（`0x9FF2..0x9FF6`，白名单卡文件的推送与读取）照常可用，另外
`0x9FF7 ReadTrace(offset, max_len)` 返回 NOR 窗口里的字节。

## 为什么运行中的 EG 能读到 `0x10000000`

原厂固件在开 MMU 之前，把 NOR `0x10000000..0x106FFFFF`（7 MiB）拷到 DRAM
`0xCC400000..0xCCAFFFFF`，再把这段虚拟窗口映射到副本上。偏移量有实机页表读取为证
（[MMU 探测](card-loader-probe.md)：`VA 0x10031000 -> PA 0xCC431000`，差
`0xBC400000`）；而且这份拷贝在整个窗口上是 1:1 的——EG 自己就跑在
`VA 0x10020000 -> PA 0xCC420000` 上，也就是 DRAM `0xCC420000` 里装的正是 NOR
`0x10020000`。所以**读 `VA 0x10000000` 拿到的就是 NOR `0x10000000`**，逐字节就是引导
程序。`0x10700000` 以上仍是 NOR 恒等映射，整个 64 MiB NOR 窗口都能按原地址读。

读这个窗口是安全的：`0x10000000..0x106FFFFF` 在任何情况下都落到有效 DRAM，再往上就是
NOR 本身。

## 构建

```sh
python tools/build_nor_dump.py --source Z_30_0120.bin \
    --resident-dir output/card-banner-v1 --output output/nor-dump
```

输出 `output/nor-dump/Z30/WL.PATCH`。`--base` / `--size` 可以收窄窗口（例如
`--size 0x20000` 只覆盖引导区），默认是整个 NOR `0x10000000..0x14000000`。

## 推送与读取

```sh
python tools/z30_ptp_xfer.py push --target wl-patch output/nor-dump/Z30/WL.PATCH
python tools/read_trace.py --length 0x20000 --out LAPP.BIN
python tools/read_trace.py --ip 192.168.1.136 --length 0x20000 --out LAPP.BIN
```

`read_trace.py` 会按块读完整段窗口（每次最多 `0x1FFFF8` 字节，即原厂数据缓冲区容量），
打印 CRC32 / SHA-256 和一份简单的描述。`--offset` 读 NOR 里任意位置，`--report` 写出
JSON 描述，`--eg` 在“转储以 EG 代码开头”时给出警告——那是 DRAM 副本从 `0x10020000`
开始的症状。

## 读出来应该是什么样

一个 ARM 镜像：头两个字是初始栈指针和一个落在 `0x10000000..0x1001FFFF` 里的复位向量，
后面是异常向量表。在文本里搜 `SAPP` 和 `DSC BootLoader`；Z5 的版本打印
`DSC BootLoader <Ver.0.04>`，并在卡文件末尾检查 16 字节尾标（`"SAPP"`、加载地址、
设备号、机型号）。

拿到镜像后要回答的两个问题：

1. 引导流程在去找卡文件之前采样的是 SoC 的哪一位 GPIO——Z5 测的是 `0x0428201C` 的
   bit 9（`GPIO 0x76`），而 Z30 的实机快照里 `0x0428201C = 0x0000C008`，同一位、平时
   为 0（`build/z30-hw-capture/round3_irq_crg_gpio.json`）；
2. `PowMg` 电源管理代码为按键组合拉起的是 EX 副核的哪个引脚——也就是“物理按键 → EX
   引脚”这一半，它在 EX 固件（`Z_30_0120.bin` 的第 0 个模块 `ex2090_012000.bi`）里。

## 说明

- 不写 NOR、不写任何分区：这个功能只读。
- `nor_dump` 和 `ptp_read`（`0x9FF1`）挂的是同一个原厂 PTP 查表点，不能同时启用；
  `nor_dump` 用 `0x9FF7` 覆盖了内存读取。
- `tests/test_nor_dump.py` 用常驻加载器启动构建出的补丁，检查操作码表、窗口读取、
  `0x1045AD50` 上限和窗口末尾的行为。
