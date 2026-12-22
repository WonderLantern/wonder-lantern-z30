# 第三方声明 / Third-party notices

本文件列出会打进构建产物 `src/wl_builder/page.html` 的前端运行时依赖及其许可证。
This file lists the frontend runtime dependencies that ship inside the built page artifact
`src/wl_builder/page.html`, with their licenses.

| 组件 / Component | 版本 / Version | 许可证 / License | 版权 / Copyright |
| --- | --- | --- | --- |
| react | 19.3.1 | MIT | Copyright (c) Meta Platforms, Inc. and affiliates. |
| react-dom | 19.3.1 | MIT | Copyright (c) Meta Platforms, Inc. and affiliates. |
| radix-ui（`@radix-ui/react-dialog` 等子包） / radix-ui (the `@radix-ui/react-dialog` subpackages) | 1.9.1 | MIT | Copyright (c) 2022 WorkOS |

许可证全文随各 npm 包分发，见 `node_modules/<包名>/LICENSE`。
The full license texts ship with each npm package, under `node_modules/<package>/LICENSE`.

说明 / Note: `package.json` 里声明的 lucide-react、@dnd-kit/* 与 zod 未被任何源码引用，
不会进入产物，故不列于此。
lucide-react, @dnd-kit/* and zod are declared in `package.json` but never imported by the
source, so they are not bundled and are not listed here.
