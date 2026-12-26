# Graphical interface (frontend)

Source of the `WonderLanternZ30` window UI: React 19 + TypeScript + Vite. The build product is a **single offline HTML file** (`src/wl_builder/page.html`) loaded by the pywebview desktop app (WebView2 on Windows, WKWebView on macOS). It performs no network requests at runtime, and the build is checked for that.

## Layout

```text
frontend/
├─ index.html            # the only entry; vite starts bundling from it
├─ src/
│  ├─ main.tsx           # renders only after resolveBridge() succeeds — in a plain browser with
│  │                     #   neither a bridge nor #mock you get a blank page, not fake data
│  ├─ app/               # shell: tab bar, settings modal, version modal, theme tokens (tokens.css)
│  ├─ bridge/            # pywebview bridge: resolveBridge + the BuilderBridge interface and types
│  ├─ features/          # one directory per tab; features never import each other's components
│  │  ├─ install/        #   Install: three-step flow + action panel + advanced settings
│  │  ├─ photo-lut/      #   Photo LUT: preview (trilinear on-canvas), 2×8 slot rack, thumbs, zoom
│  │  ├─ cloud-color/    #   Cloud Color: NP3 import and conversion
│  │  ├─ shutter-sound/  #   Shutter Sound: waveform trim, 8 kHz audition, slot writing
│  │  └─ preview/        #   shared preview engine: grid decode, tinting, canvas painting, charts
│  ├─ state/             # global state: a small hand-written store (immutable updates) + the
│  │                     #   target card / slot state shared across pages
│  ├─ shared/            # cross-page components (Modal, CompareSlider, TargetCard…) + shared.css
│  ├─ i18n/              # zh / en tables + t(); switching language never reflows layout
│  └─ mock/              # createMockApi: a fake backend driven by #mock scenario flags, for dev and e2e
├─ tests/e2e/            # Playwright specs (Chromium, opening the built page.html directly)
├─ tests/fixtures/       # trilinear reference output from the Python implementation, for comparison
├─ scripts/              # rename-artifact.mjs: rename the build product and sync it
└─ tools/                # preview-fidelity.mjs (preview fidelity check), bench.mjs, launch_probe.py
```

## Key mechanisms

**Bridge (bridge/)** — every backend capability enters and leaves through the `BuilderBridge` interface, whose method names match the Python side (snake_case: `boot`, `save_settings`, `convert_builtin_lut`, …). `resolveBridge()` prefers the real bridge injected by pywebview; when the URL carries `#mock`, it falls back to the fake backend in `mock/mockApi.ts` — scenario flags are plain words in the same string (`#mock+np3fill` pre-fills slots; the full list is in `parseScenarios`). Page components only depend on the interface types, so unit tests run without Python.

**Persistent mounting** — the four tab pages each mount into their own `.page-slot`, switched with `hidden` instead of unmounting: switching tabs loses no state (selected target card, open previews all stay). Add new tabs following the same pattern.

**Global state (state/)** — `createStore` is a few dozen lines: subscription plus immutable updates, no third-party state library. `targetStore` holds the target card and slot state shared across pages; page-private state stays inside each feature.

**Skin** — `shared/shared.css` is the component language of every page (the wl-* classes); theme tokens live in `app/tokens.css` (amber accent, glass header). To change colors, start from the tokens. Twin styles shared by two pages (such as the second name line) live in one declaration block, and tests like `sndSkin-css.test.ts` / `cloudSkin-css.test.ts` parse the CSS and assert on it so the pages cannot drift apart.

## Build and the artifact contract

```powershell
npm ci
npm run build    # vite build → rename dist/index.html to dist/page.html, remove the other
                 #   temp outputs, then copy to ../src/wl_builder/page.html (packaging reads that one)
```

- `vite-plugin-singlefile` inlines all JS/CSS; the artifact is about 445 kB; `build.target: 'safari15'`.
- When you change frontend sources, **commits must carry the regenerated `src/wl_builder/page.html`** — CI builds twice and requires byte-identical output that equals the committed copy (`tests/test_frontend_artifact.py` checks it locally too).
- Don't touch page.html by hand when sources didn't change; the build is deterministic, so any mismatch means a stale artifact.

## Tests and gates

```powershell
npm test                    # vitest + coverage, four thresholds at ≥80%; the run fails below them
npm run lint                # eslint with a zero-warning hard gate
npx tsc --noEmit            # the repo still has legacy type warnings; measure against the normalized
                            #   baseline — no net new warnings is the bar
npm run e2e                 # builds first, then Playwright (Chromium); tests/e2e has visual and per-page specs
node tools/preview-fidelity.mjs --preset film-look   # preview fidelity vs the Python side, pixel by pixel
```

- Unit tests live inside `src/` (`*.test.ts(x)`), jsdom environment; e2e lives in `tests/e2e/`; they run separately.
- e2e opens the **built artifact** — after touching sources, build before running e2e or you are testing a stale page.
- CI (the frontend job in the upstream `.github/workflows/ci.yml`) runs the same checks; the release flow additionally probes a real macOS WKWebView for page readiness.

## Platform baselines

Tailwind v4 requires Chrome 111+ / Safari 16.4+ / Firefox 128+, and with `build.target: 'safari15'` what we actually verify is the current WebView2 and WKWebView; the design viewport is 1084×761, minimum 804×561.

## Third-party dependencies

Runtime dependencies are just react, react-dom, radix-ui and lucide-react; the full license texts are in `licenses/Frontend-Third-Party.txt`, recorded in the repo-root `THIRD_PARTY_NOTICES.md`. Think twice before adding one: the artifact is a single inlined file, so every dependency makes page.html bigger.
