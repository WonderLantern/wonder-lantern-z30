# 图形界面（前端）

这是 `WonderLanternZ30` 窗口的界面源码：React 19 + TypeScript + Vite，构建产物是**单个离线 HTML 文件**（`src/wl_builder/page.html`），由 pywebview 桌面程序加载（Windows 用 WebView2，macOS 用 WKWebView）。运行时不发任何网络请求，构建产物里有对应检查。

## 目录结构

```text
frontend/
├─ index.html            # 唯一入口，vite 从它开始打包
├─ src/
│  ├─ main.tsx           # resolveBridge() 成功后才渲染——纯浏览器里没有桥也无 #mock 时是白屏，不是假数据
│  ├─ app/               # 壳：标签栏、设置窗口、版本窗口、主题 token（tokens.css）
│  ├─ bridge/            # pywebview 桥：resolveBridge + BuilderBridge 接口与类型
│  ├─ features/          # 每个标签页一个目录，互不 import 对方的组件
│  │  ├─ install/        #   安装页：三步流程 + 右侧动作面板 + 高级设置
│  │  ├─ photo-lut/      #   照片 LUT：预览（三线性上屏）、2×8 槽位架、缩略图、放大翻看
│  │  ├─ cloud-color/    #   云创色彩：NP3 导入与转换
│  │  ├─ shutter-sound/  #   快门声音：波形裁剪、8 kHz 试听、槽位写入
│  │  └─ preview/        #   预览引擎共用件：网格解码、上色、画布绘制、色卡与样图
│  ├─ state/             # 全局状态：自写的小型 store（不可变更新）+ 跨页共享的目标卡/槽位状态
│  ├─ shared/            # 跨页组件（Modal、CompareSlider、TargetCard…）+ shared.css（皮肤）
│  ├─ i18n/              # zh / en 词表 + t()，切语言不改布局
│  └─ mock/              # createMockApi：#mock 场景旗标驱动的假后端，只用于开发与 e2e
├─ tests/e2e/            # Playwright 用例（Chromium，直接打开构建产物 page.html）
├─ tests/fixtures/       # trilinear 的 Python 参考实现输出，用于对照
├─ scripts/              # rename-artifact.mjs：构建产物改名与同步
└─ tools/                # preview-fidelity.mjs（预览保真对账）、bench.mjs、launch_probe.py
```

## 关键机制

**桥（bridge/）**——所有后端能力都经 `BuilderBridge` 接口进出，方法名与 Python 侧一致（snake_case，如 `boot`、`save_settings`、`convert_builtin_lut`）。`resolveBridge()` 优先取 pywebview 注入的真实桥；URL 带 `#mock` 时改用 `mock/mockApi.ts` 的假后端，场景旗标是同一串里的普通词（如 `#mock+np3fill` 预填槽位，全部旗标见 `parseScenarios`）。页面组件只依赖接口类型，单测因此可以不启 Python。

**常驻挂载**——四个标签页各自挂在一个 `.page-slot` 上，用 `hidden` 切换而不是卸载：切页不丢状态（选中的目标卡、展开的预览都保留）。新标签页照这个模式加。

**全局状态（state/）**——`createStore` 是个几十行的极简实现：订阅 + 不可变更新，不引第三方状态库。`targetStore` 放跨页共享的目标卡与槽位状态；页面私有状态留在各自 feature 里。

**皮肤**——`shared/shared.css` 是全部页面的组件语言（wl-* 类名），主题 token 在 `app/tokens.css`（琥珀主色、玻璃头部）。改颜色先看 token；两页共用的第二行文案这类孪生样式用同一个声明块，`sndSkin-css.test.ts` / `cloudSkin-css.test.ts` 这类测试直接解析 CSS 断言，防止两页漂移。

## 构建与产物契约

```powershell
npm ci
npm run build    # vite build → dist/index.html 改名 dist/page.html，清掉其余临时产物，
                 #   并复制到 ../src/wl_builder/page.html（打包读的就是它）
```

- `vite-plugin-singlefile` 把 JS/CSS 全部内联，产物约 445 kB；`build.target: 'safari15'`。
- 改了前端源码，提交时**必须带上重新生成的 `src/wl_builder/page.html`**——CI 会重新构建两遍并要求字节一致、且等于仓库里那份（`tests/test_frontend_artifact.py` 本地也查）。
- 没改源码就不要手动碰 page.html；构建是确定性的，任何不一致都说明产物过期。

## 测试与门禁

```powershell
npm test                    # vitest + 覆盖率，四项阈值 ≥80%，覆盖率不达标即失败
npm run lint                # eslint，零告警硬门
npx tsc --noEmit            # 仓库尚有历史遗留类型告警，以归一化基线衡量：不新增净告警即可
npm run e2e                 # 先 build 再跑 Playwright（Chromium）；tests/e2e 里有视觉回归与逐页交互
node tools/preview-fidelity.mjs --preset film-look   # 预览保真对账（与 Python 侧同一网格逐像素比）
```

- 单测都在 `src/` 内（`*.test.ts(x)`），jsdom 环境；e2e 在 `tests/e2e/`，两者分开跑。
- e2e 打开的是**构建产物**——改过源码先 build 再跑 e2e，否则测的是旧页面。
- CI（上游 `.github/workflows/ci.yml` 的 frontend job）跑同一组检查；release 流程另在真 macOS WKWebView 里探针验证页面就绪。

## 平台基线

Tailwind v4 要求 Chrome 111+ / Safari 16.4+ / Firefox 128+，加上 `build.target: 'safari15'`，实际按 WebView2 与 WKWebView 的现状验证；设计视口 1084×761，最小 804×561。

## 第三方依赖

运行时依赖只有 react、react-dom、radix-ui、lucide-react；许可证全文在 `licenses/Frontend-Third-Party.txt`，登记在仓库根的 `THIRD_PARTY_NOTICES.md`。加依赖前先想清楚：产物是单文件内联，每个依赖都会直接变大 page.html。
