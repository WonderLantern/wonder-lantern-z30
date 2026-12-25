## 改动说明 / What does this change?

<!-- 一两句话说明改了什么、为什么。关联 issue 请写 Fixes #123。 -->

## 测试 / Testing

- [ ] Lint 与格式检查通过（`python tools/lint.py`）
- [ ] 相关单元测试通过（`python tools/run_tests.py test_模块名`；全部测试由 CI 运行）
- [ ] 改了 `frontend/`：前端检查通过，并已提交重新构建的 `src/wl_builder/page.html`（适用时）
- [ ] 离线/QEMU 检查（适用时）
- [ ] 实机验证（适用时，注明机型与固件版本）
- [ ] 未验证的部分已在下方说明

## 未验证 / Not verified

<!-- 哪些路径没测、为什么。没有就写「无」。 -->

## 检查清单 / Checklist

- [ ] 升级路径仍可用（改动刷入相机的部分时，见 CONTRIBUTING 基本原则）
- [ ] 不包含原厂固件、解码模块等原厂内容
- [ ] 文档/README 已同步更新（适用时）
