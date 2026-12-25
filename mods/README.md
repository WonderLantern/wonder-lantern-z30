# mods/

跨机型 Mod 的 C 源码（实验性，暂停开发）：每个 Mod 一个子目录，由 `tools/build_mod.py` 用 arm-none-eabi-gcc 编成卡上的 `Z30/MODS/*.PAT`，开机由卡上核心的 Mod 加载器按 `MODS.LST` 逐个载入；统一 C SDK 与链接脚本在 `sdk/`。架构与移植说明见 [docs/mod-framework-architecture.md](../docs/mod-framework-architecture.md)；GUI 需设 `WL_MODS=1` 才显示 Mod 选项。
