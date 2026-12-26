# 云创色彩与照片 LUT 五图预览（实验）

适用于 Z30 C 1.20 的命令行卡补丁。预设 `color-five-ui` 自动带入 `imenu-page2` 和 `photo-lut`。单独的 `full` 不含五图。无需改动常驻加载器。图形构建器尚无配方目录入口。

## 本地构建

安装项目的 GUI 和验证依赖（包括 NumPy 和 Pillow）。准备与卡上内容一致的本地 Z30 目录，包含 `NP3/B01.YF4` 至 `B16.YF4` 和 `LUT/LUT01.YF4` 至 `LUT16.YF4`。当前页面按连续 16 槽导航，缺槽会使逐项预览中断，因此构建要求两组齐全。构建只检查每个文件前 1024 字节的 ZYF4、MP01、HS01、RG01 标记，不能代替配方完整性校验。

按[卡加载器说明](card-loader.md)准备独立工作目录 `out`，放入与机身已刷版本对应的 EG209020.BIN 和 EG209020.json，保留原卡文件，不要将输出目录指向 SD 卡。

```sh
python tools/build_card.py --source Z_30_0120.bin --output out --patch-only --menu-tab \
  --preset full color-five-ui --color-five-dir /path/to/local/Z30
```

输出为 `out/Z30/WL.PATCH`。仅用 `patch.py` 的 `--card --patch-only` 在空目录构建时，工具会按当前源码推算加载器，不能证明与已刷版本匹配。

构建时用 `wl_builder/samples/flower.jpg` 与已有 RGB65 模型生成 102×76 静态图，两组共享 OFF，共 33 张。图片近似展示配方风格，不随强度变化。名称取自文件头中的 ASCII 字段。更换或重排卡上配方后需重新构建，否则图片与实际效果可能错位。补丁包含配方名称和缩略图，请勿随 PR 发布。

## 交互和实现

- 在拍照 i 菜单添加云创色彩或照片 LUT。网格直接转拨轮沿用原有条带。按 OK 借用原厂优化校准事件和五图页面，四页分别容纳 5、5、5、2 项，含 OFF。
- 左右移动预览，实体或屏幕 OK 保存，取消或半按退出应恢复进入前状态。照片 LUT 开启时，前拨轮或上下键调节 100%、75%、50%、25%，标题显示强度。
- `features/photo/imenu_page2.py` 仅在启用时分配 OK 回调。`features/photo/color_five_ui.py` 的 SITE_* 常量记录十处 C 1.20 指令窗口及预期字节，覆盖图像描述、两个标签入口、标题、分页、焦点、优化校准预览、输入、清理与退出。会话标志为 0 时走原厂分支。共用 `features/menu/images.py` 注册资源，仅五图的连续 33 个 ID 跳过原厂范围检查。
- 预览和保存复用两套颜色控制器。页面退出时对未确认的改动执行恢复。带启动提示的卡补丁复用现有叠加层画前拨轮图标。

## 验证边界

运行 `python tools/lint.py` 和 `python tools/run_tests.py test_color_five_ui test_presets test_gui test_imenu_page2 test_photo_lut_menu test_card`。本地完整运行五图指令测试需要根目录下的 C 1.20 更新包和 Unicorn。测试使用真实链接的 Thumb 代码，模拟控件、预览和保存回调，无法验证显示效果、真实文件写入和取景器颜色。

合并前建议真机记录补丁 SHA-256、日期及 WL.LOG 的 S=01。逐项核对两种入口、跨页与末页、触摸跳选后立即确认、四档强度及 OFF 图标清除、半按取消、两种引擎互换后的恢复、重启保存、原厂优化校准、网格拨轮和拔卡恢复。当前合并版尚无本分支的完整真机验证记录。
