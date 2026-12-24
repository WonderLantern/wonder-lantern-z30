<p align="center">
  <img src="docs/assets/header.en.svg" alt="Wonder Lantern Z30" width="100%">
</p>

<p align="center">
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/releases"><img src="https://img.shields.io/github/v/release/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=builder-v*&label=release" alt="Latest builder release"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/tags"><img src="https://img.shields.io/github/v/tag/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=v*&sort=semver&label=firmware" alt="Latest firmware version"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/WonderLantern/wonder-lantern-z30/ci.yml?style=for-the-badge&labelColor=0b3f46&branch=main&label=CI" alt="CI"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/stargazers"><img src="https://img.shields.io/github/stars/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=177a7c" alt="Stars"></a>
  <a href="NOTICE"><img src="https://img.shields.io/badge/license-MIT%20and%20others-177a7c?style=for-the-badge&labelColor=0b3f46" alt="License: MIT and others, see NOTICE"></a>
</p>

# Wonder Lantern Z30

[简体中文](README.md) · **English**

Wonder Lantern Z30 is the WonderLantern organization's firmware extension project for the **Nikon Z30 C 1.20**, exploring Magic Lantern-style on-camera extensions. It is specific to the Z30, not a cross-model framework, and it is not supported or endorsed by Nikon.

**New features load from a patch file on the memory card.** You flash the **loader firmware** into the camera once; after that, adding, removing or updating features only means replacing `Z30/WL.PATCH` on the card, with no further flashing. The loader itself needs flashing again only when it gets a low-level update, and the packaging tool tells you when.

> [!TIP]
> ### 📖 [GUI packaging tutorial →](docs/gui-tutorial.en.md) · 🎨 [Photo LUT tutorial (ZH) →](docs/lut-tutorial.md) · 🌈 [Cloud Color (.NP3) guide (ZH) →](docs/cloud-color.md) · 🔊 [Custom shutter sound tutorial (ZH) →](docs/shutter-sound-tutorial.md)
> New here? Follow it step by step: download the packaging program → select your SD card to auto-check the loader → build and flash the loader / write the feature card file. The program also has **Photo LUT** (34 curated 3D LUTs, or your own `.cube`), **Cloud Color** (16 Nikon Imaging Cloud recipes, or your own `.NP3`), both with a preview on photos, and **Shutter sound**.

> [!IMPORTANT]
> ### 💾 SD card filesystem (exFAT / FAT32)
> - **Loader v2.3+**: supports both **FAT32** (automatically falls back to 8.3 short filenames `Z30/WL~1.PAT` and `Z30/WL.PAT` under the stock FAT32 driver) and **exFAT**.
> - **Older loaders (v2.2 and earlier)**: **exFAT** only; FAT32 cards cannot load `Z30/WL.PATCH`. Upgrade to loader v2.3+ or format the card as exFAT on a computer.

> [!WARNING]
> Modified firmware carries risk. Before flashing the loader:
> - keep the unmodified `Z_30_0120.bin`;
> - know how to update again from **Setup menu → Firmware version**.
>
> As long as the update page opens, you can return to stock firmware; every loader firmware the project hands out is checked for this first. If a card file misbehaves, remove the card or replace the file and restart; no reflash is needed. The packaging tool itself never connects to the camera.

## How it works

| Part | Where | Contents |
| --- | --- | --- |
| Loader firmware `EG209020.BIN` | Flashed into the camera, **once** | Stock firmware, Chinese fonts with the common character sets (GB2312 level 1, Big5 level 1) and a loader. Without a card it behaves as stock |
| Feature card file `Z30/WL.PATCH` | Memory card | Code and patches of the chosen features. The loader reads it into memory about 3 s after power-on and the features appear |
| Load log `Z30/WL.LOG` | Memory card (written by the loader) | One line of result; `S=01` means loaded |
| Diagnostic logs `Z30/WL-DIAG.LOG`, `Z30/WL-EXC.LOG` | Memory card (written by Status → Export log) | Camera state, errors, and the stock firmware's record of its last exception; see [diagnostic log](docs/diagnostic-log.md) (Chinese) |

- **Changing features only changes the card file:** pick the features again in the packaging tool, copy the new `WL.PATCH` to the card and restart.
- **When the loader needs reflashing:** card files are built for the loader on the camera. Only when a new card file needs something that loader lacks (such as a new card file format), or characters its fonts do not have, does the packaging tool refuse and ask for a loader update. Adding features or updating versions normally does not.
- **Safety checks:** before writing anything the loader checks the card file's CRC, the loader identity and every original byte; if anything differs it leaves the camera's memory untouched and the camera behaves as stock.
- **Load feedback:** once loaded, the photo live view shows a small check (a thin white line over a dark outline, the weight of the stock live-view icons, no plate) for about 1.2 s, and the Status page of the extension menu shows whether the card file loaded, its version and the feature count.

Design, log codes and camera records: [SD card loading](docs/card-loader.md) (Chinese).

## Features

`full` enables all twenty-nine features below; each one can also be selected alone or in any combination. Features with a menu page automatically include the extension menu framework; the framework no longer depends on the shutter sound, so without `shutter-sound` no sound feature is built.

| Preset | What it does | Notes |
| --- | --- | --- |
| `custom-disp` | Custom DISP & live exposure scopes: in Focus & display → Custom DISP, configure per-page level (OFF / Stock / Type A), exposure graph (OFF / Stock histogram / Luma Wave / RGB Parade / RGB Wave / RGB Hist) and Detailed / Simple info for `DISP 0–3`; `DISP 4` stays Monitor off; turning Custom DISP OFF restores 100% stock behavior; replaces `liveview-dual` and `level-type-a` in `full` | [Doc (Chinese)](docs/custom-disp.md) |
| `red-night` | Red night mode: turns the whole screen red, or only the menus and live-view info, to keep your night vision. Display only: photos, video and HDMI are unaffected. Focus & display → Red night mode | — |
| `shutter-sound` | Custom electronic-shutter sound from the SD card, with on/off, file choice, volume (25%–200%), preview and reload | [Audio tutorial (ZH)](docs/shutter-sound-tutorial.md) · [Doc](docs/shutter-sound.md) |
| `m900` | Enables the stock M-mode long-exposure path, up to 900 s | — |
| `mtp-fast` | Faster MTP property-list queries with identical replies | [Verification](docs/verification.md) |
| `video-rot` | Writes orientation metadata for new videos, locked when recording starts | [Doc](docs/video-rotation.md) |
| `bitrate-slowmo-uncap` | Three in-camera bitrate profiles with memory, higher 4K/1080p high-quality bitrates, 25-minute slow-motion limit | [Doc](docs/bitrate-slowmo-uncap.md) |
| `aspect-profiles` | Six photo aspect ratios with native camera live-view cropping and stock black bars (like stock 1:1 / 16:9); stock grid stays | [Doc](docs/aspect-profiles.md) |
| `photo-zebra` | Extends the stock zebra pattern to photo live view, with its own switch, pattern and threshold, and a Custom Setting f2 Fn1/Fn2 toggle | [Doc](docs/photo-zebra.md) |
| `wifi-5ghz` | Requests the US/-1 country code on every valid wireless profile to unlock 5 GHz connections | See note¹ |
| `date-stamp` | Film-style date stamp in the lower right of JPEGs: five formats, four colors, optional glow, follows portrait orientation | [Doc](docs/date-stamp.md) |
| `film-grain` | Film grain on in-camera JPEGs: FUJI400 / HP5 styles, strength 1–6, ported from Wonder Lantern Z5; optional "Write to NEF" puts the matching Lightroom grain in the NEF's own XMP; off by default in the camera menu | [Doc (Chinese)](docs/film-grain.md), confirmed on a camera (Write to NEF checked in Lightroom Classic and Adobe Camera Raw) |
| `soft-focus` | In-camera soft focus (White / Black, Low / Mid / High, ported from Wonder Lantern Z5) applied to JPEG luma before LUT & grain, with i-menu shortcut; off by default | — |
| `skin-soften` | In-camera portrait skin softening (OFF / Low / Mid / High, ported from Wonder Lantern Z5) using stock face boxes with edge-preserving smoothing and feathered blending, with i-menu shortcut; off by default | — |
| `portrait-ui` | Photo live-view info and the i menu turn to a portrait layout when the camera is held upright and fill in on their own after a turn; off by default; touch follows the portrait layout and i-menu setting pages show upright at 2/3; the shutter, aperture and ISO slider pages turn upright too; the histogram pages show an upright histogram | [Doc](docs/portrait-ui.md) |
| `nef-menu` | Choose the NEF compression type (lossless / compressed / uncompressed) in the extension menu, saved to `Z30/WL.CFG` | [Doc](docs/nef-compression.md), all three choices confirmed on a camera in 12-bit and 14-bit |
| `gyro-evr` | Gyro e-VR & Gyroflow metadata: in-body gyro stabilization while recording with electronic VR on (yaw, pitch, roll, cooperates with lens VR, AF/subject boxes follow crop); Extensions menu: Standard / Enhanced / Native crop / OFF, plus an independent toggle to embed 200 Hz gyro, accelerometer and per-frame focal length / exposure metadata for Gyroflow | [Gyro e-VR](docs/gyro-evr.md) · [Gyroflow metadata](docs/imu-embedding.md) |
| `3d-tracking` | 3D tracking: with photo AF-C and auto-area AF the start box comes up by itself, a half-press tracks what is in it and the box returns on release; with Auto-area AF (people) or (animals) it hands over to the eye / face and goes on tracking the object when detection loses it; a lost object is tracked again from its last place, and the box stays put while something covers it; photo shooting menu Disable / Enable, OFF by default; Enhanced AF-C is off while it is on | [Doc](docs/3d-tracking.md), confirmed on a camera |
| `af-frame-colour` | AF frame colours in the style of Nikon EXPEED 7 cameras (Z9, Z8, Z6III and others): the tracking and person / animal boxes are white, green when a half-press focuses and red when it does not, in AF-S and AF-C alike; the movie-mode person / animal box is white; plain auto-area AF-C frames turn green in focus; other frames unchanged; photo shooting menu Enable / Disable (Enable by default) | [Doc](docs/af-frame-colour.md); in use on a camera, the AF-A frame colours are to be confirmed |
| `af-tracker` | Enhanced AF-C: subject-free tracking AF after the EXPEED 7 bodies. In photo auto-area AF-C a half-press locks an image tracker on the region the camera first focused on and steers the focus point, the search window and the green zones with it, so nearer objects elsewhere do not take the focus; scenes it cannot track (flat, defocused, too dark) are left to stock AF; photo shooting menu / Focus & display: OFF / ON (zone group always 3x3) | [Doc](docs/af-tracker.md), confirmed on a camera |
| `focus-lock` | Focus limit and distance scale: turning the focus ring shows an EXPEED 7-style distance scale on the photo live view (flower ... infinity, x.x m above the marker); Focus & display -> Focus limit sets the current distance as this lens's near / far limit and AF stays inside; kept per lens (serial number) in `WL-FOCUS.CFG`; lenses that report no distance (third-party) are not supported | [Doc](docs/lens-focus-lock.md), confirmed on a camera |
| `iso-double-click` | Double press of the body ISO button on the shooting screen toggles Auto ISO: ISO sensitivity auto control in photo mode, auto ISO in M in movie mode; holding ISO and turning a dial works as before; Photo -> ISO x2: Auto can turn it off (Enable by default) | [Doc](docs/iso-double-click.md); to be confirmed on a camera |
| `focal-length` | Shows the focal length for every CPU lens in photo live view (stock: power-zoom lenses only); always on | [Doc](docs/focal-length.md), confirmed on a camera |
| `photo-lut` | Direct-capture 3D LUTs: supports DLTP v5 `.YF4` files expanded to 64 MiB in camera (dual-core accelerated JPEG capture + EXPEED 6 MIPU 60fps live-view preview) and 1 KiB Direct-ISP hardware mode; 16 card slots (`Z30/LUT/LUT01..16.YF4`), custom labels, LUT strength (100/75/50/25%) and native 2-row Fn+dial strip. Includes **Cloud Color**: 16 `.NP3` preset slots; only one of the two can be on | [LUT tutorial (ZH)](docs/lut-tutorial.md) · [Cloud Color (ZH)](docs/cloud-color.md) |
| `imenu-page2` | Extends the photo i-menu to 2 pages (24 cells, customizable via Custom Setting f1) | — |
| `pre-capture` | Pre-capture: a half press in focus keeps buffering; the full press saves the 3 or 5 electronic-shutter photos before it and takes one mechanical shot. Photo → Pre-capture, off by default; 1/60 s or faster | [Doc](docs/jpeg-precapture-queue.md), card files only² |
| `live-photo` | Live Photo: buffers from 0.3 s into a half press and saves an extra JPEG with about 3 s of video from before the shot. Photo → Live Photo, off by default | [Doc](docs/live-photo.md), card files only² |
| `open-gate` | Open gate: 3:2 full-sensor video, encoded as 3072×2048 (24p / 25p / 30p), at the end of the stock Frame size/frame rate list | [Doc](docs/open-gate-32-readout.md), card files only² |
| `oversampled-1080p` | Oversampled 1080p: 1080p HQ (24p / 25p / 30p) at the end of the stock Frame size/frame rate list, averaged 2×2 from the 4K readout. Less moiré than stock 1080p, same readout time as 4K. Needs `open-gate` | [Doc](docs/oversampled-1080p.md), card files only² |
| `starlight` | Starlight view: photo live view exposed for 1/15, 1/8 or 1/4 s, stock again on a half press, while shooting and while recording; Fn toggle, off at every power-on | [Doc](docs/starlight.md) |

¹ `wifi-5ghz` only changes the wireless country request; it does not write the camera's sales region or NVRAM. Cameras that could use 2.4 GHz channels 12 and 13 may no longer connect on them (inferred, not tested). It does not promise a 5 GHz access point from the camera itself or faster transfers, and the channels and power in use must suit local rules.

² Only in card files with the eighth menu tab and the ready banner: use the GUI, or `tools/build_card.py --menu-tab` on the command line. `full` from `patch.py --card` or as a flashed image leaves these three out. Pre-capture and Live Photo both start on a half press and need the same photo memory, so only one can be on: turning one on turns the other off.

### Optional presets (not in `full`)

The presets below are not included in `full` and can be selected individually or combined as needed:

| Preset | What it does | Notes |
| --- | --- | --- |
| `liveview-dual` | Legacy full-info DISP page (top info + histogram + level after the level page); replaced by `custom-disp` in `full`, cannot be combined with `custom-disp` | [Doc](docs/liveview-full-info.md) |
| `level-type-a` | Legacy global Type A virtual horizon (EXPEED 7 / Z8 style, needs `focus-lock`); replaced by per-page Type A in `custom-disp`, cannot be combined with `custom-disp` | [Doc](docs/level-type-a-research.md) |
| `nef-uncompressed` | Fixes NEF to uncompressed at build time (no menu); replaces `nef-menu` when combined with `full` | [Doc](docs/nef-compression.md), confirmed on a camera |
| `nef-compressed` | Fixes NEF to compressed (lossy) at build time (no menu); replaces `nef-menu` when combined with `full` | [Doc](docs/nef-compression.md), confirmed on a camera |
| `battery-percent` | Experimental: displays exact battery percentage on the photo live-view battery icon (red at ≤20%); always on | — |
| `net-priority` | Experimental: network priority menu (Stock / Higher / Aggressive) for Wi-Fi / PTP-IP tasks | — |
| `af-priority` | Experimental: raises CONTAF / AF_AREA task priorities for AF-C (full-flash builds only) | — |

> Note: the former standalone `imu-embedding` preset has been integrated into `gyro-evr` as a menu toggle and is kept as a legacy alias for `gyro-evr`. See [Gyroflow metadata](docs/imu-embedding.md).

## Quick start

### Stock firmware

You supply the firmware yourself; the repository contains neither stock firmware nor modified update packages. The packaging tool accepts only this stock file:

| Item | Value |
| --- | --- |
| Camera / firmware | Nikon Z30 / C 1.20 |
| File | `Z_30_0120.bin`, 34,496,798 bytes |
| SHA-256 | `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a` |

### Graphical app (Windows / macOS, recommended)

Screenshots of every step and common problems are in the **[GUI packaging tutorial](docs/gui-tutorial.en.md)**.

1. Download `WonderLanternZ30-windows-x64.zip` or `WonderLanternZ30-macos-arm64.zip` (Apple silicon native) from [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) and **extract the whole archive** before running it. There is no Linux package at the moment; run from source there.
2. Put `Z_30_0120.bin` into the extracted folder, or choose it in the program.
3. Open `WonderLanternZ30` (`WonderLanternZ30.exe` on Windows, `WonderLanternZ30.app` on macOS) and wait for the firmware check to pass. The interface switches between Chinese and English, dark and light.
4. **Install the loader firmware once.** Select the memory card. On macOS, confirm the card root and click "Allow Access" when prompted. Click "Build loader firmware" to write `EG209020.BIN` directly to the card root. Eject the card, insert it into the camera and flash the loader (Setup menu → Firmware version). Without a card file, check that the camera behaves as stock and the firmware version page works.
5. **Write the feature card file.** Put the card back in the computer, choose the features and click "Write features" to write `Z30/WL.PATCH` directly to the card. If you chose "Local folder", copy the generated `Z30` folder to the card root. Eject the card, insert it into the camera and turn it on.
6. **Later feature changes:** just build the card file; no loader build, no reflash. An output folder without a loader EG gets a card file for the loader this program builds (a given program version always builds the same loader). If the camera has a loader from an **older** program version, choose that build's output folder (move the old `Z30/WL.PATCH` away first). Repeat step 4 only when the program asks for a loader update.

The program is not code-signed; check the SHA-256 listed on the Release page first. Windows SmartScreen may warn, and the program needs the Microsoft Edge WebView2 runtime that comes with Windows 10/11; if Windows fails on startup with `Failed to resolve Python.Runtime.Loader.Initialize` (caused by Windows Mark of the Web on extracted downloads), right-click the `.zip` → Properties → check **Unblock** before extracting, or run `Get-ChildItem -Recurse | Unblock-File` in PowerShell inside the extracted folder. On macOS right-click → Open the first time. Section 1 of the tutorial has the details. From source, run `python patch_gui.py`, or use the command line.

### Version numbers

The builder and the firmware have separate versions:

| | Version | Where | When to update |
| --- | --- | --- | --- |
| Builder (packaging program) | `builder-vX.Y.Z` | download from [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases) | only when the builder itself changes |
| Firmware features (`WL.PATCH`) | `vX.Y.Z` | [tags](https://github.com/WonderLantern/wonder-lantern-z30/tags), no separate download | the builder fetches the newest one on start; just write the features again |

Builders up to v0.8.x have no version of their own and their update link may not open: download the new builder once from [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest).

### Command line

You need Python **3.10+** and the complete source tree. Run these commands in the project root (PowerShell):

```powershell
python -m pip install '.[sound]'
python patch.py full --card --source "Z_30_0120.bin" --output "output/card"
```

- This writes `output/card/EG209020.BIN` (the loader firmware, flashed once) and `output/card/Z30/WL.PATCH` (copied to the card).
- To change features later, add `--patch-only` to build only the card file. Into a new empty folder it is built for the loader this program builds (the same every time for a given version); into a folder holding the flashed `EG209020.BIN`/`.json` it is built for that loader (move the old `Z30/WL.PATCH` away first):

```powershell
python patch.py liveview-dual m900 mtp-fast --card --patch-only --source "Z_30_0120.bin" --output "output/card-2"
```

- `.[sound]` installs the Keystone assembler.
- Without presets the builder shows an interactive multi-select menu covering `full`, the features above and optional presets; press Enter for `full`. Separate several presets with spaces; repeated features are applied once.
- Card files from the GUI packaging program always have the eighth tab. Even when no selected feature has a menu page, the tab holds the Status page.
- For the complete `full` the GUI builds (extension menu in the eighth tab, with Pre-capture, Live Photo and Open Gate), use `python tools/build_card.py --preset full --menu-tab --source "Z_30_0120.bin" --output "output/card"` instead. `--no-banner` drops the live-view ready banner, and these three features with it.
- **macOS:** if you see `fail to load the dynamic library` after installation, run this in the Python environment used for building:

```bash
brew install keystone
ln -s "$(brew --prefix keystone)/lib/libkeystone.dylib" "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/keystone/libkeystone.dylib"
```

For step-by-step instructions and common errors, see the [offline build guide](PATCH_GUIDE.md) (Chinese).

### Output

| File | Purpose |
| --- | --- |
| `EG209020.BIN` | The loader firmware, a standalone EG module (not a repacked `Z_30_0120.bin`), flashed into the camera once |
| `EG209020.json` | The loader's build report: digests, loader identity and capabilities; `--patch-only` card builds read it, so keep it next to the BIN |
| `Z30/WL.PATCH` | The feature card file, copied to the `Z30` folder at the root of the memory card |

- The packaging tool checks the stock package size and SHA-256, decodes it internally and checks every CRC level, then verifies original bytes, bounds and non-overlap for each change.
- It never modifies its input and refuses to overwrite existing output.
- A finished build only means the local build succeeded; it does not mean every camera behavior has been verified.

Implementation details: [build notes](docs/build.md) (Chinese).

### Without a card: flashing everything (developers)

Without `--card` the command line writes the features straight into one complete EG (`python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"`). Every feature change then needs a reflash and removing the card cannot recover from a problem, so this is kept for development and comparison tests only; the graphical app does not offer it.

## Using the features

### Menus and language

- **Menu entry:** new features live in **Setup menu → Extensions** (Simplified Chinese 自定义菜单, Traditional 自訂選單). A sound-only build names the entry `Shutter sound`. Built with the GUI, or with `--menu-tab` on the command line, the menu is an eighth tab (lantern icon) on the left of the menu instead.
- **Root page:** the first row is Status (whether the card file loaded, version, feature count, whether settings were saved); below it the features are grouped by purpose, each feature page inside its category page ([notes](docs/menu-framework.md#根页分类2026-11-25), Chinese).
- **Direct rows:** Photo aspect, Photo zebra, Portrait UI, Date stamp, 3D tracking, AF frame colour and Enhanced AF-C are also listed at the end of the photo shooting menu, and Video bitrate at the end of the video shooting menu; press up once from the first row to reach them. Direct rows show `--` on the right.
- **Language:** menus follow the stock **Language** setting and show Simplified Chinese, Traditional Chinese or English; other languages show English.
- **Added glyphs:** the stock Chinese fonts only carry menu characters. The loader firmware adds every printable ASCII character, the characters the Chinese labels need, GB2312 level 1 and Big5 level 1 to the stock Chinese fonts. The glyphs are converted from Noto Sans CJK (SIL OFL 1.1). This does not provide arbitrary Chinese text input.
- **Firmware version page:** the loader firmware adds `+WL` and the loader version after the version number on Setup → Firmware version, with or without a card. The project name, copyright and GitHub organization are the first three rows of the extension menu's Status page.

### Custom shutter sound

Put the sounds on the SD card:

```text
SD card root/
├─ SHUTTER.WAV
└─ SHUTTER/
   ├─ 1.WAV  …  4.WAV
```

- **Format:** 8000 Hz, mono, 16-bit signed PCM, non-empty and at most 1.08 s, with a standard 44-byte WAV header. Convert with `python tools/prepare_wav.py input.wav SHUTTER.WAV`.
- **Trigger:** it plays for silent photos only, so the stock **Silent photography** must be on; videos and non-silent photos don't trigger it.
- **Memory:** the selection, switch and volume are saved to `Z30/WL.CFG` on the card and restored after a restart.

See the [sound notes](docs/shutter-sound.md).

### Video bitrate and slow motion

Pick a profile in **Extensions → Video → Video bitrate**. The default is High quality, saved in `Z30/WL.CFG`. Values in Mbps, maximum / average:

| High-quality mode | Stock | Balanced | High quality (default) |
| --- | --- | --- | --- |
| 4K 30p, 25p, 24p | 144 / 120 | 168 / 140 | 200 / 168 |
| 1080p 60p, 50p | 56 / 48 | 84 / 70 | 108 / 90 |
| 1080p 30p, 25p, 24p | 28 / 24 | 48 / 40 | 72 / 60 |

- The slow-motion recording limit grows from 3 to 25 minutes: up to 8 files on FAT32, one file on exFAT.
- Other modes keep their stock bitrates, frame rates and 125-minute limit.
- The Stock profile restores bitrates only; it does not undo the slow-motion extension.

### Other features

- **Video orientation:** locks 0°, 90°, 180° or 270° when recording starts and writes orientation metadata only, without rotating pixels ([doc](docs/video-rotation.md)).
- **Photo aspect:** native camera live-view cropping with stock black bars; choosing Off restores the stock frame ([doc](docs/aspect-profiles.md)).
- **Date stamp:** off by default, and applies to in-camera JPEGs only ([doc](docs/date-stamp.md)).

## Verification status

Offline checks and camera feedback are recorded separately. This table lists existing evidence only and does not claim every mode or failure condition is covered.

| Area | Evidence |
| --- | --- |
| Build and unit tests | CI runs the unit tests before a release; builds are byte-for-byte reproducible with zero CRC residue |
| Loader installation | Maintainer confirmed installation on Z30 C 1.20; the firmware update page still works afterwards |
| Menus, language and added glyphs | QEMU native pages and Unicorn instruction checks; the added Chinese glyphs, the Language page (every region's list) and the firmware update page have QEMU checks and user camera confirmation |
| Shutter sound, M900, aspect profiles | Confirmed by users on camera |
| Custom DISP | The scopes show correctly in movie standby and while recording, confirmed by a user on camera |
| 3D tracking, Enhanced AF-C, focus limit | Confirmed by users on camera |
| Pre-capture, Live Photo, Open Gate, Starlight view | Each tested on camera, and so was `full` with all four; Starlight frame rates and star visibility were not recorded per level |
| Date stamp | Five formats, four colors, glow and both portrait orientations confirmed on camera |
| Video orientation | Camera feedback for landscape, both portrait sides and in-recording lock; no separate record for upside-down landscape |
| Portrait UI | Layout, automatic fill-in after a turn (about 0.3–0.5 s by USB timing) and switching back and forth confirmed on camera; the release build without the diagnostic readout is confirmed separately |
| Bitrate and slow motion | Profiles, Balanced and memory confirmed on camera; the 4K 200/168 row has no camera record yet |
| Photo zebra | Live view, the separate switch, pattern and threshold, and file integrity verified on camera |
| MTP acceleration | Matches stock on 590 property-list replies, with faster queries |
| Wi-Fi 5 GHz | A user confirmed 5 GHz connections; throughput and long-term stability untested |
| SD card loading | The loader matches the reference implementation byte for byte in Unicorn; the resident EG's Language and firmware version pages are checked in QEMU; loading the `full` card file, recovery by removing the card, rejection of a damaged file and firmware updates are confirmed on camera; the category root page, the eighth tab and the ready banner are confirmed on camera |
| Gyroflow metadata | 24-120p, slow motion and 4K all embed, the camera plays the clips, gyro-to-image alignment is within +4 to +7 ms; per-frame focal length, back-to-back recording and power-off while recording are verified on a camera; the embed yielding to a new recording, FAT32 splitting and others are not; every frame's exposure time: on the camera the alignment holds from 1/30 to 1/512 s without syncing, and an exposure change lands on the same frame as in the picture (measured at 60p and 120p), see the [doc](docs/imu-embedding.md#验证) |

`camera_verified: false` in a build report means **the build script itself ran no camera test**; camera results are recorded in the feature documents.

## Documentation

| Document | Contents |
| --- | --- |
| [GUI packaging tutorial](docs/gui-tutorial.en.md) | Illustrated walk-through: check the firmware, build and flash the loader, build the card file, troubleshooting |
| [Offline build guide](PATCH_GUIDE.md) | GUI and command-line steps, common errors (Chinese) |
| [Contributor guide](CONTRIBUTING.en.md) | How to submit a PR, code layout, writing patches, tests and QEMU checks, commits and releases |
| [Build notes](docs/build.md) | Input checks, decoding, preset composition, patch flow |
| [Verification](docs/verification.md) | Unit tests, stock instruction execution, camera evidence |
| [UI verification log](docs/ui-qemu.md) | Menus, Chinese text, fonts and added glyphs, Language and firmware update pages |
| [SD card loading](docs/card-loader.md) | Resident EG, card file format, loading steps, log codes and camera record; the earlier memory probe is in [MMU probe](docs/card-loader-probe.md) |
| [Custom DISP & exposure scopes](docs/custom-disp.md) | Per-page DISP customization (Stock / Type A level, Luma Wave / RGB Parade / RGB Wave / RGB Hist scopes, Detailed / Simple info) (Chinese) |
| [Extension menu framework](docs/menu-framework.md) | Framework split from the shutter sound, category root page, Status page, eighth tab; layout plan in [menu-layout](docs/menu-layout.md) |
| [Ready banner](docs/ready-banner.md) | Live-view banner after the card file loads, image alignment rule |
| [NOR boot region read-out](docs/nor-dump.md) | A read-only window on `0x10000000..0x1001FFFF` inside `ptp_xfer`, the groundwork for a `SAPP`-style recovery path |
| [Boot region and the SAPP recovery path](https://github.com/WonderLantern/z30-sapp) (separate `z30-sapp` repo) | Recovered from hardware: strap `0x0428201C` bit 9, `A:\SAPP*.BIN`, the 16-byte trailer (Device 3 / Model 10), load and jump |
| Feature documents | Linked from the feature table |
| [Support](SUPPORT.md) | What to read first and where to ask |
| [Changelog](CHANGELOG.md) | Changes in each version (mostly Chinese) |
| [Security policy](SECURITY.md), [Code of Conduct](CODE_OF_CONDUCT.md) | Reporting security problems privately, and how we treat each other |
| [Licenses and third-party notices](THIRD_PARTY_NOTICES.md) | Per-file licenses and asset sources |

Topic documents are mostly in Chinese; this English README covers the same content as the Chinese one.

## Acknowledgements

Thanks to everyone who has [contributed code](https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors), [reported issues and shared ideas](https://github.com/WonderLantern/wonder-lantern-z30/issues?q=is%3Aissue) or tested on a camera.

<a href="https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=WonderLantern/wonder-lantern-z30&max=100" alt="Code contributors">
</a>

## License

- **Project identity:** this project belongs to the **WonderLantern** organization and is an independent project, not supported or endorsed by Nikon.
- **Code:** original code and documents are under the [MIT License](LICENSE); see [NOTICE](NOTICE) for the scope. The files listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) (menu framework, photo LUT and effects, aspect ratios, focus, sound and others) are under the [Wonder Lantern Community License](licenses/Wonder-Lantern.txt), which allows use, modification and free redistribution but forbids paid distribution. The white-box engine of Cloud Color is for non-commercial use only.
- **Added glyphs:** the glyphs converted from Noto fonts are under the [SIL OFL 1.1](licenses/OFL-Noto-CJK.txt).
- **Per-file terms:** the SPDX tag at the top of each file decides.
- **Nikon:** nothing here grants rights to Nikon firmware, Nikon resources or trademarks.

## Star history

<a href="https://star-history.com/#WonderLantern/wonder-lantern-z30&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date" alt="Star history chart" width="600">
  </picture>
</a>
