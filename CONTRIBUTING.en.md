# Contributor guide

[简体中文](CONTRIBUTING.md) · **English**

This guide is for developers who want to change or add features. For usage, see [Features and usage](docs/features.en.md).

## How to submit a change

1. **Talk first.** Bug fixes and documentation can go straight to a PR. For a new feature, a menu layout change or a larger refactoring, open an issue first and say what problem it solves, so that nobody finishes work that does not fit or is already under way.
2. **Branch.** Fork the repository and branch from the latest `main`. One PR does one thing.
3. **Check.** Run `python tools/lint.py` and the related [unit tests](#unit-tests). Changes that get flashed into the camera also need the [pre-delivery checks](#pre-delivery-checks).
4. **Open the PR** against `main` and fill in the template: what changed, how you tested it and what is not verified. You do not need a camera; just say "not tested on a camera". Use a draft PR for unfinished work.
5. **CI and review.** CI runs lint and all unit tests; for a first contribution it may wait for a maintainer's approval to start. A maintainer reviews and merges once CI passes. This is a spare-time project with no promised response time; if a PR stays quiet, leave a comment as a reminder.

Do not open a public PR or issue for a security problem; see [SECURITY.md](SECURITY.md). By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Ground rules

1. **The update path must keep working.** Every EG that gets flashed (a full build, or the resident EG for SD card loading) must still open **Setup menu → Firmware version** and update normally; that is the only way to replace it. Any feature that touches shared stock data (fonts, styles, menu tables) needs the [pre-delivery checks](#pre-delivery-checks) first. Tests that only replace the SD card file (`Z30/WL.PATCH`) skip this check: removing the card or replacing the file restores the camera.
2. **Patch against stock bytes.** Every edit carries the original bytes, and the build refuses to run if they differ. Never modify stock data in place: copy the table into the tail and redirect its references.
3. **Do not distribute stock content.** The repository and release packages never contain stock firmware, the decoded module, generated EGs or stock glyph bitmaps. Read stock data from the user's firmware at build time.
4. **Record evidence separately.** Keep offline checks, QEMU checks and camera feedback apart. Documents state only what the evidence shows, and say "unverified" otherwise.

## Development environment

```powershell
python -m pip install -e '.[sound,verify]'
```

- **Python 3.10+.** `sound` installs Keystone (assembling patch code); `verify` installs Unicorn (tests that execute stock and patch instructions).
- **Stock firmware.** Put an unmodified `Z_30_0120.bin` in the repository root (ignored by `.gitignore`). Firmware-dependent tests and tools pick it up automatically and are skipped without it.
- **QEMU (optional).** Clone [z30-qemu](https://github.com/WonderLantern/z30-qemu) (the Z30 machine based on WonderLantern/z7-qemu) next to this repository as `../z30-qemu`, build it as its README describes, and put the decoded stock module at `../z30-qemu/.local/firmware/eg2090_0120a0.bi`. QEMU tools run under Linux or WSL with `python3` and take `--qemu-root ../z30-qemu`. The resident EG for SD card loading is about 37 MB, beyond the emulator's original `0x2200000` ROM region; the ROM region must match the camera's EG bank (`0x2940000`, in `nikon-z30.c` and `nikon-z30-display.c`), otherwise writing the image fails with `E14`.
- **Glyph fonts (only when adding Chinese labels).** Run `python -m pip install fonttools`, then download `Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf`, `Sans/OTF/TraditionalChinese/NotoSansCJKtc-Regular.otf` and `Sans/Mono/NotoSansMonoCJKsc-Regular.otf` from [noto-cjk](https://github.com/notofonts/noto-cjk) into `build/fonts/noto-cjk/`.
- **C payload compiler (only when changing the built-in modules in `modules/gyro_evr/` or `modules/imu_embedding/`).** arm-none-eabi-gcc 13.2.1: the Debian / Ubuntu package `gcc-arm-none-eabi` `15:13.2.rel1-2`, or Arm GNU Toolchain 13.2.Rel1 (on macOS arm64 the `darwin-arm64` build, confirmed on 2026-11-21 to reproduce the committed payloads byte for byte). Generate with `tools/build_gyro_evr.py` and `tools/build_imu_embedding.py`; `--check` compares. Normal builds need no compiler.

## Repository layout

| Path | Contents |
| --- | --- |
| `patch.py`, `patch_gui.py` | Run the command line or GUI straight from the source tree |
| `src/z30_extensions/cli.py`, `gui.py` | Command line and GUI; both take the preset list from `build.py` |
| `src/z30_extensions/build.py` | `PRESETS`, `FEATURE_ORDER`, preset expansion and feature composition |
| `src/z30_extensions/container.py` | Verifies and decodes `Z_30_0120.bin`, extracts the EG module |
| `src/z30_extensions/plan.py`, `patch.py` | Patch plan (tail allocation, original-byte checks), patch application, CRC rebuild, report |
| `src/z30_extensions/card.py` | SD card loading: resident EG, links at several bases and relocations, the `WL.PATCH` format, reference loader |
| `src/z30_extensions/features/card/loader.py` | Resident loader (Thumb, triggered from the IMU task) |
| `src/z30_extensions/features/research/mmu_probe.py` | Research ZMOD: reads the MMU setup and tests whether code memory can be written |
| `src/z30_extensions/assembly.py` | Keystone assembly, pre-assembled cache, common instruction snippets |
| `src/z30_extensions/platform/z30_120.py` | Stock module identity and address mapping (`StockImage`) |
| `src/z30_extensions/platform/fonts.py` | Stock font format: character maps, glyph index, outline codec, font rebuild |
| `src/z30_extensions/features/` | Feature implementations, one subpackage per subsystem: `menu/` (the extension menu framework `framework.py`/`ui.py`, labels `text.py`, extra glyphs `cjk_fonts.py`, page and state layout `layout.py`, text slots `slots.py`; `tab.py` is the optional eighth tab of the stock menu, whose icons start at image ID `0x15E6`, so add further images after them), `card/` (resident loader `loader.py`, project name on the firmware version page `firmware_banner.py`, the card build's live-view ready banner `ready_banner*.py`), `sound/` (the optional shutter sound), `photo/`, `video/`, `liveview/`, `connect/`, `aspect/`, `portrait/`, `nef/`, `gyro/`, `tracking3d/` (features and their menu pages), `modules/` (research SD module host and hooks), `lut/` and `research/` (research pages and probes) |
| `src/z30_extensions/host/` | Host-side reference models of camera code (date-stamp pixels, 3D LUT) |
| `tests/` | Unit tests (`unittest`) |
| `frontend/` | Frontend sources of the builder window's page (React + TypeScript); `npm run build` produces a single-file `page.html`, copied into `src/wl_builder/` for packaging |
| `tools/` | Research and verification tools (see [tools/README.md](tools/README.md) for the prefix conventions): `inspect_*` and `probe_*` analyze, `verify_*` check, `build_*` generate data and releases |
| `docs/` | Design, evidence and verification records per feature (mostly Chinese); versioned research notes are archived in `docs/research/` |
| `examples/modules/` | SD module interface header (research) |
| `modules/` | Feature payloads that need cross-compilation: position-independent Thumb sources per subdirectory, with `build.sh` (occasionally `build.py`) and `module.ld`; needs arm-none-eabi-gcc |
| `mods/` | C sources of the cross-camera mods (experimental, paused): one directory per mod, built into `Z30/MODS/*.PAT` by `tools/build_mod.py`; SDK in `sdk/` |

`build/`, `output/`, `analysis/` and `dist/` hold local products and are all ignored by Git.

## Writing a patch

Each feature is a module in a subpackage of `features/` exposing `add(plan, ...)`. `Plan` wraps the stock image and the "tail" appended to the end of the module:

```python
from ..assembly import assemble, constant, invoke

def add(plan):
    code = plan.alloc(bytes(64))                     # reserve tail space; returns its runtime address
    plan.put(code, assemble(f'''
        push {{r4,lr}}; {constant('r0', 0x1400)} {invoke(0x10465984)}
        pop {{r4,pc}};
    ''', code, 64))                                  # Thumb assembly, must fit the reserved size
    plan.edit(SITE, new_bytes, 'my-feature-hook',
              expected=STOCK_BYTES)                  # same-length edit; the original bytes must match
    plan.features['my_feature'] = dict(hook=hex(code))  # goes into the JSON report
```

- **Addresses:** all addresses are runtime addresses. ROM starts at `0x10020000`; initialized data is mapped from `0xC1800000`, and `StockImage` converts to file offsets. Read stock content with `plan.image.read(address, size)` and `plan.image.words(address, count)`.
- **Hooks:** to hook stock code, build long jumps with `assembly.jump(site, target, length)`. The patch must re-execute the displaced instructions and then jump back.
- **Stock tables:** never edit them in place. Copy the table into the tail and point the literals that reference it at the copy. Find every reference first. `features/menu/cjk_fonts.py` is the example: the font pointer table and the size table are two tables, and copying only one of them hung the stock Language page.
- **RAM flag words shared between tasks:** hooks stay dormant while a RAM word that is zero at boot stays zero. Such words in the page-0 menu record at `0xC1832D24` are all taken (map in [Gyro e-VR](docs/gyro-evr.md#内部接口), Chinese), so a new feature needs other RAM verified as free. When a feature only needs to know stock state, it can poll the structure stock already keeps from an existing hook instead of adding one, as `imu-embedding` does (example: [the movie file writer call chain](docs/video-rotation.md#录像文件写入的上层调用链), Chinese).
- **Assembly cache:** `assemble()` checks `asm_cache.gz` first and only calls Keystone on a miss. The Windows release no longer uses the cache; it bundles Keystone.
- **Align your own image data to 256 bytes.** If a pixel buffer handed to the stock renderer is not aligned, the camera draws nothing, while QEMU does not check and shows it anyway. A card file's tail always starts on a 64 KiB boundary, so aligning offsets inside the tail is enough (see the [ready banner notes](docs/ready-banner.md), Chinese).

### Extra rules for SD card builds

`card.build_card` links the tail with `Plan(card=True, tail_base=…)` at three bases starting with `0x20000000`, derives relocations by comparing them, and the loader places the tail in RAM ([details](docs/card-loader.md), Chinese). Feature code must also:

- **Depend on the tail base only linearly.** Addresses from `plan.alloc`, `constant()` (MOVW/MOVT) and 32-bit literals are fine; shifting or truncating a tail address makes the build fail with "address dependence is neither ABS32 nor MOVT". Never hard-code tail addresses or assume the tail directly follows the stock image (`liveview_dual` and `liveview_full_info` take `tail_base` for this).
- **Edit only writable memory.** On the camera only EG `0x10000000..0x106FFFFF` is a DRAM copy, and the scatter data is RAM at `0xC1800000..` after boot; tables, menu records and anything else from `0x10700000` on cannot be written, and `card.runtime_address` rejects such edits. For such a table, add a `getattr(plan, 'card', False)` branch that uses `plan.copy_table` for an edited copy and changes the pointer to it in writable memory. Examples: `features/connect/wifi_5ghz.py`, `features/video/bitrate.py`, `shutter_sound.seed_record`. Full builds skip that branch and stay byte-identical.
- **Keep data read at boot in the resident EG.** The loader runs about 3 s after power-on; the CJK font tables, for example, live in the resident EG (`cjk_fonts.add(..., common=True)`) and card builds reach them through `plan.resident`.
- **Main RAM and load-time setup.** `plan.ram_edit(address, replacement, expected, name)` changes main RAM `0xC1800000..0xC79FFFFF` (scatter, bss, heap) after the loader checks `expected`. `plan.on_load(function)` registers a function called once after loading as `f(info, tail_base, tail_size)`, returning 1 on success. Both exist only in card builds; see the [interface notes](docs/card-loader.md) (Chinese).
- **Do not rely on the newest loader.** Card files are built for the resident EG already on the camera (`--patch-only`), and its `capabilities` decide which sections and ranges a patch may use. For a new capability, add a section type in `features/card/loader.py` and mark it REQUIRED so older loaders refuse the file (`S=0D`) instead of half-loading it; use optional sections for extra information only.
- `tests/test_card.py` and `tests/test_card_loader.py` cover the `full` card build, so a new feature in `full` is checked automatically.

## Adding a feature or preset

1. Implement it in the matching subpackage of `src/z30_extensions/features/` and call it in order from `build()` in `build.py`.
2. Public preset: add it to both `PRESETS` and `FEATURE_ORDER`. `FULL_FEATURES` currently equals `FEATURE_ORDER`, so a new feature joins `full` automatically. To make an opt-in preset outside `full`, turn `FULL_FEATURES` into an explicit list; the GUI shows only `full` and what it contains, so presets outside `full` are command-line only. A feature with a menu page also goes into `MENU_FEATURES` in `build.py`, which brings the menu framework (`features/menu/framework.py`).
3. The command-line menu and GUI read `PRESETS` directly, but update the numbering and combination expectations in `tests/test_presets.py`.
4. Write unit tests for new code. Where patch code can run under Unicorn, execute it (see `tests/test_ui_text.py`).
5. Write a topic document in `docs/` covering hooks, evidence and what is unverified, and update the feature tables in `docs/features.md` and `docs/features.en.md` and the feature lists in both READMEs.
6. If a new file uses the Wonder Lantern Community License, list it in `THIRD_PARTY_NOTICES.md`; other new files default to MIT. Every source file starts with the SPDX, copyright and repository lines (`tests/test_license_headers.py` checks the first two); ported code keeps its original author's copyright line.

## Menu text and Chinese fonts

- **Labels and translations:** menu labels are allocated with `ui_text.TextResources.alloc('English text')`. Chinese translations live in `ui_text.TRANSLATIONS`, at most 24 UTF-16 code units each.
- **Stock fonts:** the stock Chinese fonts (Simplified font 2, Traditional font 0) only contain menu characters, about 720 hanzi each. `platform/z30_120_extra_glyphs.json` holds all printable ASCII, the characters the labels need and the common sets: GB2312 level 1 for Simplified, Big5 level 1 for Traditional, about 7700 glyphs in all. Full builds add only ASCII and label characters (`cjk_fonts.label_chars`); the resident EG for SD card loading adds everything with `common=True`, so new labels usually need no EG reflash.
- **Several index ranges:** offsets inside a glyph index range are 16-bit, so `extend_font` splits the new glyphs into ranges of at most 64 KiB.
- **Missing-glyph check:** `check_glyphs()` checks every label during the build and fails if a label uses a character the font lacks. When a new label needs missing glyphs, run:

  ```powershell
  python tools/build_cjk_glyphs.py --firmware Z_30_0120.bin --write
  ```

  It converts the missing characters and the common sets from the Noto fonts and updates the JSON (about 5.6 MB). Commit the JSON together with the code. A new character outside the common sets changes the resident EG for SD card loading, which then needs a reflash.
- **Query and preview:** `tools/font_coverage.py <text>` lists which characters the stock fonts lack; `tools/render_stock_glyphs.py --fill-from <Noto OTF> <text> -o out.png` previews stock and added glyphs side by side.
- **Format details:** the font format and its evidence are in the [UI verification log](docs/ui-qemu.md) (Chinese).

## Testing

### Lint and format checks

```powershell
python -m pip install -e '.[dev]'
python tools/lint.py          # the same checks as CI
python tools/lint.py --fix    # apply the safe fixes and format the new files
```

- **Lint** (`ruff check`) covers every Python file: syntax (as Python 3.10 reads it), undefined names, unused imports and so on. The rules are under `[tool.ruff]` in `pyproject.toml`.
- **Format** (`ruff format`) covers only the `.py` files added after the check was introduced (the base commit is `FORMAT_BASE` in `tools/lint.py`). Older files keep their layout; please do not reformat them in passing.
- For something intentional, such as a name imported for another file, end the line with `# noqa: <rule>`.
- C code is not checked: the built-in payloads must be reproducible byte for byte.

### Unit tests

```powershell
python tools/run_tests.py test_presets test_ui_text   # only the related modules, for everyday changes
python tools/run_tests.py                             # everything, as in CI
```

- Firmware-dependent tests are skipped without the stock firmware in the root.
- Instruction-executing tests are skipped without Unicorn.
- Before a PR, the modules related to your change are enough. CI runs all tests, and they must pass before merging.

To pick the fast set, see the time of each module or compare with the baseline (`tests/regress_baseline.json`; exit status 1 on a new failure), use the regression tool:

```powershell
python tools/regress.py --fast    # the fast set, under about a minute
python tools/regress.py           # everything, including the whole-firmware Unicorn modules
python tools/regress.py -k imenu --times -v   # modules named *imenu*, with times and tracebacks
```

The slow modules are listed in `SLOW` in `tools/regress.py` (more than about 25 s each when run in parallel); re-measure with `--times` after big changes.

### Static checks and coverage

```powershell
python -m pip install -e '.[dev]'
python -m ruff check .
python -m coverage run -m unittest discover -s tests   # serial full run, including firmware tests
python -m coverage report
```

- ruff keeps correctness rules only (pyflakes, bare except, …); the repo's existing style — chained semicolon statements, lambda assignments, … — is explicitly exempt in `pyproject.toml`, and the top-level `research/` is excluded (the `features/research` product package under `src/` is not).
- black is configured (120 columns, quotes kept as written) but a whole-tree format does not suit this repo (it would reflow ~600 files and split the tools' semicolon style); use it selectively on new pure-Python modules.
- CI lives in `.github/workflows/release.yml` (it runs when a release is published or by hand from Actions): the unit tests run on Windows in 3 parallel parts and are skipped when a run of the same commit already passed; there is no per-push CI. CI has no stock firmware, GCC or capstone, so the tests that need them skip.

### Frontend interface

The window page's sources are in `frontend/` (React + TypeScript, Node 22+):

```powershell
cd frontend
npm ci
npx vitest run --coverage      # unit tests, line/branch coverage at 80% or better
npx eslint . --max-warnings 0  # static checks
npm run build                  # produces frontend/dist/page.html
npx playwright test            # e2e opens the built artifact directly, so build after source changes
```

- `tests/test_frontend_artifact.py` runs static checks on the built artifact (generator marker, no external addresses, size budget) and skips when it is missing.
- Before committing a change, copy the new `frontend/dist/page.html` to `src/wl_builder/page.html` and commit both — packaging (PyInstaller and the wheel) reads the latter.

### QEMU checks

Run them in WSL with `--image`/`--report` pointing at a build. The common ones:

| Tool | Checks |
| --- | --- |
| `verify_firmware_update_qemu.py --expect-page 0xc1839680` | The stock Firmware version page opens |
| `probe_language_page_qemu.py --region N --scroll 35` | The Language page's full list opens and scrolls for a given region code |
| `verify_ui_qemu.py` | Extensions menu, Chinese text, back navigation and first entry |
| `verify_<feature>_qemu.py` | Each feature's menu flow (date stamp, bitrate, aspect, zebra, …) |

QEMU limits to keep in mind:
- **Region code:** the emulated region byte defaults to the invalid `0xFF`, so the Language page shows English only. Pass `--region` 0–12 to cover real language lists (region 9 lists Simplified and Traditional Chinese; regions 5, 6, 7 and 12 are long lists including Chinese).
- **SD card:** the machine does not mount a virtual SD card, so the update itself can only be verified on the camera.
- **Boot:** QEMU uses assisted boot and does not replace camera tests of real start-up, recording, SD or USB.
- **`--observe-fonts`:** `probe_language_page_qemu.py --observe-fonts` currently stops with `Guest stopped unexpectedly: T02` on stock firmware too, so it is not a pass/fail check; use `--region N --scroll 35` for the Language page.

### Pre-delivery checks

Before handing an EG that gets flashed (a full build or the resident EG) to someone for camera tests:

1. All unit tests pass.
2. Build into a new `output/<name>/` directory (the app neither creates directories nor overwrites files) and record its SHA-256 so the tester can check it.
3. `verify_firmware_update_qemu.py` opens the stock Firmware version page in Simplified Chinese, Traditional Chinese and English.
4. If the change touches shared stock data (fonts, styles, menus), check the Language page under several region codes and run the affected menu verifications.
5. The first item of the camera checklist is always: the Firmware version page opens and a normal update works.

When only a new `WL.PATCH` is handed out (resident EG unchanged):

1. All unit tests pass, and `tools/build_card.py --patch-only` succeeds in the output folder of the flashed EG (the flashed resident's capabilities and fonts cover the patch).
2. Camera checklist: with the card file in place, `Z30/WL.LOG` shows `S=01` and the affected features work; removing the card restores stock.

## Camera records

- Write camera results into the matching topic document, with the date, the build (directory name or SHA-256) and what was observed.
- For a reported problem, first try to reproduce it in QEMU, then fix it, then run the pre-delivery checks again.
- Rename a broken build's directory (for example `-BAD-...`) so it is not tested again by mistake.

## Documents, licenses and commits

- **Documents:** topic documents are mostly Chinese; keep the two READMEs in step.
- **Commit messages:** use an English imperative subject such as `Add missing CJK and ASCII glyphs to the stock UI fonts`, and explain the reason and evidence in the body. Keep each commit to one change.
- **Never commit:** stock firmware, generated BIN/EG files, `asm_cache.gz`, Noto font files or private test media; `.gitignore` covers these.
- **Third-party material:** when adding third-party code, fonts or data, record its source and license in `THIRD_PARTY_NOTICES.md` and put the full license text in `licenses/`.

## Releases

The Windows release bundles Keystone; the interface is `src/wl_builder/page.html` (pywebview), whose sources live in `frontend/` (see "Frontend interface" under Testing):

```powershell
python -m pip install '.[gui-exe]'
python tools/build_gui_exe.py
```

- **Package:** `build_gui_exe.py` produces `dist/WonderLanternZ30-windows-x64.zip` with every license text: MIT, the Wonder Lantern Community License, OFL, Python, PyInstaller, Keystone, pywebview and pythonnet.
- **Versions:** two independent lines. The builder is `wl_builder.VERSION`, released on GitHub as `builder-vX.Y.Z`; the firmware code is `vX.Y.Z`, a tag without a release, which the builder lists and downloads, with its notes in the tag message. `build_gui_exe.py` takes them as `--builder-version` and `--version`; without them it uses the short git commit, with `+` when tracked files have changes. The status page of every card file shows "MM-DD v0.9.0" (the day the card file was built), or the commit for branches, commits and source builds.
- **Self-test:** `WonderLanternZ30.exe --selftest Z_30_0120.bin <empty folder>` builds the loader EG and a `full` card file without a window and writes `selftest.json`.
- **Steps:**
  1. If the builder changed, raise `wl_builder.VERSION`. Push main and run Release build by hand in Actions with no tag, as a trial.
  2. When it passes, push the firmware tag `vX.Y.Z` (with its notes) on that commit, then `builder-vX.Y.Z`. Users' builders offer the new version as soon as the firmware tag is pushed. A firmware-only update ends here, without a release.
  3. If the builder changed, publish a release for `builder-vX.Y.Z`.
- **Automatic build:** once a release is published, `.github/workflows/release.yml` packages Windows and macOS (Linux is paused: its packaged self-test fails on CI only, with `KsError(512)`), runs the self-test, checks that the loader EG equals the source build, uploads the programs and appends the download table to the notes (replaced on a re-run). The unit tests run on Windows in 3 parallel parts and are skipped when a run of the same commit already passed. A manual run uploads when given a `builder-v` tag (creating a draft when there is no release) and only leaves Actions artifacts without one.
- **Types:** the method names and return shapes of both API layers (builder window and per-version backend) are transcribed as TypeScript types in `frontend/src/bridge/types.ts`; keep it in sync by hand when an interface changes.
- **Preview:** after `npm run build` in `frontend/`, open `frontend/dist/page.html#mock` in a browser to see the layout with canned data.
