# modules/

需要交叉编译的功能 C 载荷：每个子目录是一个位置无关的 Thumb 模块，内含 C 源码、`build.sh`（个别为 `build.py`）和链接脚本 `module.ld`，用 arm-none-eabi-gcc 编译（开发环境见 [CONTRIBUTING](../CONTRIBUTING.md)），由 `tools/build_*.py` 接入构建。SD 原生模块（ZMOD）的接口头文件在 `examples/modules/`，宿主与打包说明见 [docs/modules.md](../docs/modules.md)。
