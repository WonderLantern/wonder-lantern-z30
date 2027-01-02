# Features and usage

[简体中文](features.md) · **English**

How it works, every feature, the menus and the verification status. To install, see the [README](../README.en.md) and the [GUI packaging tutorial](gui-tutorial.en.md).

## How it works

| Part | Where | Contents |
| --- | --- | --- |
| Loader firmware `EG209020.BIN` | Flashed into the camera, **once** | Stock firmware, Chinese fonts with the common character sets (GB2312 level 1, Big5 level 1) and a loader. Without a card it behaves as stock |
| Feature card file `Z30/WL.PATCH` | Memory card | Code and patches of the chosen features. The loader reads it into memory about 0.5 s after power-on and the features appear |
| Load log `Z30/WL.LOG` | Memory card (written by the loader) | One line of result; `S=01` means loaded |
| Diagnostic logs `Z30/WL-DIAG.LOG`, `Z30/WL-EXC.LOG` | Memory card (written by Status → Export log) | Camera state, errors, and the stock firmware's record of its last exception; see [diagnostic log](diagnostic-log.md) (Chinese) |
| [USB debugging and agent guide](usb-remote-debug.md) (Chinese) | Computer and `Z30/TEST.PAT` on the development card | Temporary remote control and fast screenshots for menu testing, shooting and media downloads |

- **Changing features only changes the card file:** pick the features again in the packaging tool, copy the new `WL.PATCH` to the card and restart.
- **When the loader needs reflashing:** card files are built for the loader on the camera. Only when a new card file needs something that loader lacks (such as a new card file format), or characters its fonts do not have, does the packaging tool refuse and ask for a loader update. Adding features or updating versions normally does not.
- **Safety checks:** before writing anything the loader checks the card file's CRC, the loader identity and every original byte; if anything differs it leaves the camera's memory untouched and the camera behaves as stock.
- **Load feedback:** once loaded, the photo live view shows a small check (a thin white line over a dark outline, the weight of the stock live-view icons, no plate) for about 1.2 s, and the Status page of the extension menu shows whether the card file loaded, its version and the feature count.

Design, log codes and camera records: [SD card loading](card-loader.md) (Chinese).

## Features

The `full` card preset includes 34 features with the menu tab and ready banner. Custom builds support individual selections subject to the dependencies and conflicts below. Features with a menu page automatically include the extension menu framework; the framework no longer depends on the shutter sound, so without `shutter-sound` no sound feature is built.

| Preset | What it does | Notes |
| --- | --- | --- |
| `custom-disp` | Custom DISP & live exposure scopes: in Focus & display → Custom DISP, configure per-page level (OFF / Stock / Type A), exposure graph (OFF / Stock histogram / Luma Wave / RGB Parade / RGB Wave / RGB Hist) and Detailed / Simple info for `DISP 0–3`; `DISP 4` stays Monitor off; turning Custom DISP OFF restores 100% stock behavior; replaces `liveview-dual` and `level-type-a` in `full` | [Doc (Chinese)](custom-disp.md) |
| `red-night` | Red night mode: turns the whole screen red, or only the menus and live-view info, to keep your night vision. Display only: photos, video and HDMI are unaffected. Focus & display → Red night mode | — |
| `shutter-sound` | Custom electronic shutter sound and a half-press focus cue (experimental, off by default), with separate files, previews and volume levels (25%–200%) | [Audio tutorial (ZH)](shutter-sound-tutorial.md) · [Doc](shutter-sound.md) |
| `m900` | Enables the stock M-mode long-exposure path, up to 900 s | — |
| `mtp-fast` | Faster MTP property-list queries with identical replies | [Verification](verification.md) |
| `video-rot` | Writes orientation metadata for new videos, locked when recording starts | [Doc](video-rotation.md) |
| `bitrate-slowmo-uncap` | Three in-camera bitrate profiles with memory, higher 4K/1080p high-quality bitrates, 25-minute slow-motion limit | [Doc](bitrate-slowmo-uncap.md) |
| `aspect-profiles` | Six photo aspect ratios with native camera live-view cropping and stock black bars (like stock 1:1 / 16:9); stock grid stays | [Doc](aspect-profiles.md) |
| `photo-zebra` | Extends the stock zebra pattern to photo live view, with its own switch, pattern and threshold, and a Custom Setting f2 Fn1/Fn2 toggle | [Doc](photo-zebra.md) |
| `wifi-5ghz` | Requests the US/-1 country code on every valid wireless profile to unlock 5 GHz connections | See note¹ |
| `date-stamp` | Film-style date stamp in the lower right of JPEGs: six formats including `YYYY-MM-DD`, four colors, optional glow, follows portrait orientation | [Doc](date-stamp.md) |
| `film-grain` | Film grain on in-camera JPEGs: FUJI400 / HP5 styles, strength 1–6, ported from Wonder Lantern Z5; optional "Write to NEF" puts the matching Lightroom grain in the NEF's own XMP; off by default in the camera menu | [Doc (Chinese)](film-grain.md), confirmed on a camera (Write to NEF checked in Lightroom Classic and Adobe Camera Raw) |
| `soft-focus` | In-camera soft focus (White / Black, Low / Mid / High, ported from Wonder Lantern Z5) applied to JPEG luma before LUT & grain, with i-menu shortcut; off by default | — |
| `skin-soften` | In-camera portrait skin softening (OFF / Low / Mid / High, ported from Wonder Lantern Z5) using stock face boxes with edge-preserving smoothing and feathered blending, with i-menu shortcut; off by default | — |
| `portrait-ui` | Photo live-view info and the i menu turn to a portrait layout when the camera is held upright and fill in on their own after a turn; off by default; touch follows the portrait layout and i-menu setting pages show upright at 2/3; the shutter, aperture and ISO slider pages turn upright too; the histogram pages show an upright histogram | [Doc](portrait-ui.md) |
| `nef-menu` | Choose the NEF compression type (lossless / compressed / uncompressed) in the extension menu, saved to `Z30/WL.CFG` | [Doc](nef-compression.md), all three choices confirmed on a camera in 12-bit and 14-bit |
| `gyro-evr` | Gyro e-VR & Gyroflow metadata: in-body gyro stabilization while recording with electronic VR on (yaw, pitch, roll, cooperates with lens VR, AF/subject boxes follow crop); Extensions menu: Standard / Enhanced / Native crop / OFF, plus an independent toggle to embed 200 Hz gyro, accelerometer and per-frame focal length / exposure metadata for Gyroflow | [Gyro e-VR](gyro-evr.md) · [Gyroflow metadata](imu-embedding.md) |
| `3d-tracking` | 3D tracking: with photo AF-C and auto-area AF the start box comes up by itself, a half-press tracks what is in it and the box returns on release; with Auto-area AF (people) or (animals) it hands over to the eye / face and goes on tracking the object when detection loses it; a lost object is tracked again from its last place, and the box stays put while something covers it; photo shooting menu Disable / Enable, OFF by default; Enhanced AF-C is off while it is on | [Doc](3d-tracking.md), confirmed on a camera |
| `af-frame-colour` | AF frame colours in the style of Nikon EXPEED 7 cameras (Z9, Z8, Z6III and others): the tracking and person / animal boxes are white, green when a half-press focuses and red when it does not, in AF-S and AF-C alike; the movie-mode person / animal box is white; plain auto-area AF-C frames turn green in focus; other frames unchanged; photo shooting menu Enable / Disable (Enable by default) | [Doc](af-frame-colour.md); in use on a camera, the AF-A frame colours are to be confirmed |
| `af-enhance` | AF enhancement combines enhanced AF-C and jump confirmation. Custom mode adds individual switches for experimental subject shield and track recovery. | [Guide (Chinese)](af-enhancement.md), new integration tested offline only |
| `mf-assist` | Non-CPU lens focus aid. In photo MF, two reliable in-focus readings at the same point turn its frame green. Off by default. | [Guide (Chinese)](af-enhancement.md), new integration tested offline only² |
| `focus-lock` | Focus limit and distance scale: turning the focus ring shows an EXPEED 7-style distance scale on the photo live view (flower ... infinity, x.x m above the marker); Focus & display -> Focus limit sets the current distance as this lens's near / far limit and AF stays inside; kept per lens (serial number) in `WL-FOCUS.CFG`; lenses that report no distance (third-party) are not supported | [Doc](lens-focus-lock.md), confirmed on a camera |
| `iso-double-click` | Double press of the body ISO button on the shooting screen toggles Auto ISO: ISO sensitivity auto control in photo mode, auto ISO in M in movie mode; holding ISO and turning a dial works as before; Photo -> ISO x2: Auto can turn it off (Enable by default) | [Doc](iso-double-click.md); to be confirmed on a camera |
| `focal-length` | Shows the focal length for every CPU lens in photo live view (stock: power-zoom lenses only); always on | [Doc](focal-length.md), confirmed on a camera |
| `photo-lut` | Photo LUT uses a full 64 MiB table on both cores for DLTP v5 `.YF4` files by default. **Fast LUT** uses the EXPEED 6 MIPU live-view parameters and strength for stills and SDR video. Regular LUTs apply to photos only. HLG and N-Log bypass all extension LUTs. Supports 1 KiB Direct-ISP files, 16 slots (`Z30/LUT/LUT01..16.YF4`), custom labels, four strengths (100/75/50/25%) and a two-row Fn+dial strip. **Cloud Color** offers 16 `.NP3` slots and is mutually exclusive with Photo LUT | [LUT tutorial (ZH)](lut-tutorial.md) · [Cloud Color (ZH)](cloud-color.md) |
| `mode-look-memory` | Per-mode look memory: remembers and restores Photo LUT (with strength), Cloud Color, Film grain (with Write to NEF) and Soft focus settings for `P/S/A/M/U1/U2/U3` when the mode dial turns (`AUTO` is skipped), off by default; snapshots live in `Z30/WL.CFG` (`WML0/WML1/WML2`) | [Doc (Chinese)](mode-look-memory.md) |
| `imenu-page2` | Extends the photo i-menu to 2 pages (24 cells, customizable via Custom Setting f1) | — |
| `pre-capture` | Standard mode saves the last 3 or 5 electronic-shutter photos before a full press and takes one mechanical shot. With high-speed burst installed, experimental [C20 / C30 pre-capture](high-speed-burst.md#高速预拍摄) saves JPEGs from the preceding 0.3, 0.5 or 1 second. Off by default. Requires 1/60 s or faster. | [Doc](jpeg-precapture-queue.md), card files only² |
| `live-photo` | Live Photo: buffers from 0.3 s into a half press and saves an extra JPEG with about 3 s of video from before the shot. Photo → Live Photo, off by default | [Doc](live-photo.md), card files only² |
| `high-speed-burst` | C20 / C30 bursts, up to 100 / 54 shots per group. Hold the rear release-mode button and turn the main dial. Selecting a burst temporarily enables silent photography and JPEG only, and pauses idle standard Pre-capture or Live Photo. Previous settings are restored on exit. With `shutter-sound`, the built-in Click plays by default. Turn it off under Burst sound for the current session. A verified local `Z8-C.wav` next to the stock firmware selects Z8 C instead. | [Instructions and limits](high-speed-burst.md), card files only² |
| `tone-mode` | Select SDR (default), HLG or N-Log from the Movie shooting menu or Extensions. Photo mode restores SDR. Encoding stays at 8-bit 4:2:0. After rebooting, switch from photo to video once to activate HLG or N-Log. | The stock monochrome histogram reached 255 in both white-screen tests. Custom RGB remains untested in [#163](https://github.com/WonderLantern/wonder-lantern-z30/issues/163) |
| `open-gate` | Open gate: 3:2 full-sensor video, encoded as 3072×2048 (24p / 25p / 30p), at the end of the stock Frame size/frame rate list | [Doc](open-gate-32-readout.md), card files only² |
| `oversampled-1080p` | Oversampled 1080p: 1080p HQ (24p / 25p / 30p) at the end of the stock Frame size/frame rate list, averaged 2×2 from the 4K readout. Less moiré than stock 1080p, same readout time as 4K. Needs `open-gate` | [Doc](oversampled-1080p.md), card files only² |
| `starlight` | Starlight view: photo live view exposed for 1/15, 1/8 or 1/4 s, stock again on a half press, while shooting and while recording; Fn toggle, off at every power-on | [Doc](starlight.md) |

¹ `wifi-5ghz` only changes the wireless country request; it does not write the camera's sales region or NVRAM. Cameras that could use 2.4 GHz channels 12 and 13 may no longer connect on them (inferred, not tested). It does not promise a 5 GHz access point from the camera itself or faster transfers, and the channels and power in use must suit local rules.

² These six features require the eighth menu tab and the ready banner. Use the GUI, `patch.py --card --menu-tab` or `tools/build_card.py --menu-tab`. Flash builds and `full` card builds without the tab omit them. Pre-capture and Live Photo both start on a half press and share photo memory. Turning one on turns the other off.

### Optional presets (not in `full`)

The presets below are not included in `full` and can be selected individually or combined as needed:

| Preset | What it does | Notes |
| --- | --- | --- |
| `liveview-dual` | Legacy full-info DISP page (top info + histogram + level after the level page); replaced by `custom-disp` in `full`, cannot be combined with `custom-disp` | [Doc](liveview-full-info.md) |
| `level-type-a` | Legacy global Type A virtual horizon (EXPEED 7 / Z8 style, needs `focus-lock`); replaced by per-page Type A in `custom-disp`, cannot be combined with `custom-disp` | [Doc](level-type-a-research.md) |
| `nef-uncompressed` | Fixes NEF to uncompressed at build time (no menu); replaces `nef-menu` when combined with `full` | [Doc](nef-compression.md), confirmed on a camera |
| `nef-compressed` | Fixes NEF to compressed (lossy) at build time (no menu); replaces `nef-menu` when combined with `full` | [Doc](nef-compression.md), confirmed on a camera |
| `battery-percent` | Experimental: displays exact battery percentage on the photo live-view battery icon (red at ≤20%); always on | — |
| `net-priority` | Experimental: network priority menu (Stock / Higher / Aggressive) for Wi-Fi / PTP-IP tasks | — |
| `af-priority` | Experimental: raises CONTAF / AF_AREA task priorities for AF-C (full-flash builds only) | — |

> Note: the former standalone `imu-embedding` preset has been integrated into `gyro-evr` as a menu toggle and is kept as a legacy alias for `gyro-evr`. See [Gyroflow metadata](imu-embedding.md).

## Using the features

### Menus and language

- **Menu entry:** new features live in **Setup menu → Extensions** (Simplified Chinese 自定义菜单, Traditional 自訂選單). A sound-only build names the entry `Shutter sound`. Built with the GUI, or with `--menu-tab` on the command line, the menu is an eighth tab (lantern icon) on the left of the menu instead.
- **Root page:** the first row is Status (whether the card file loaded, version, feature count, whether settings were saved); below it the features are grouped by purpose, each feature page inside its category page ([notes](menu-framework.md#根页分类2026-11-25), Chinese).
- **Direct access.** The photo shooting menu includes AF enhancement, Non-CPU lens focus aid, Fast LUT and other installed features. The movie shooting menu includes bitrate and tone mode. These shortcuts share settings with the Extensions menu.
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
   └─ HALF.WAV
```

- **Format:** 8000 Hz, mono, 16-bit signed PCM, non-empty and at most 1.08 s, with a standard 44-byte WAV header. Convert with `python tools/prepare_wav.py input.wav SHUTTER.WAV`.
- Turn on **Full press** and the stock **Silent photography** setting to play the shutter sound when taking silent photos.
- The **half-press focus cue** is experimental and off by default. Choose `HALF.WAV` or an existing shutter sound under **Half press (Exp.)**. Silent photography can stay off. In photo mode, half-press the shutter to hear the cue the first time focus is achieved. Failed focus, face detection, 3D tracking and AF-ON alone do not trigger it. Holding the button in AF-C does not repeat the cue. Release fully to rearm.
- **Memory:** the selection, switch and volume are saved to `Z30/WL.CFG` on the card and restored after a restart.

See the [sound notes](shutter-sound.md).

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

- **Video orientation:** locks 0°, 90°, 180° or 270° when recording starts and writes orientation metadata only, without rotating pixels ([doc](video-rotation.md)).
- **Photo aspect:** native camera live-view cropping with stock black bars; choosing Off restores the stock frame ([doc](aspect-profiles.md)).
- **Date stamp:** off by default, and applies to in-camera JPEGs only ([doc](date-stamp.md)).

## Verification status

Offline checks and camera feedback are recorded separately. This table lists existing evidence only and does not claim every mode or failure condition is covered.

| Area | Evidence |
| --- | --- |
| Build and unit tests | CI runs the unit tests before a release; builds are byte-for-byte reproducible with zero CRC residue |
| Loader installation | Maintainer confirmed installation on Z30 C 1.20; the firmware update page still works afterwards |
| Menus, language and added glyphs | QEMU native pages and Unicorn instruction checks; the added Chinese glyphs, the Language page (every region's list) and the firmware update page have QEMU checks and user camera confirmation |
| Full-press shutter sound, M900, aspect profiles | Confirmed by users on camera |
| Half-press focus cue | [Tested on an experimental build](shutter-sound.md#验证范围). The integrated build awaits a camera test. |
| Custom DISP | The scopes show correctly in movie standby and while recording, confirmed by a user on camera |
| 3D tracking, Enhanced AF-C, focus limit | Earlier versions tested on camera. The combined AF page and non-CPU lens aid have been tested in emulation only. |
| Standard pre-capture, Live Photo, Open Gate, Starlight view | All four were tested together on an earlier `full` build. Starlight frame rates and star visibility were not recorded per level. |
| High-speed burst and pre-capture | Earlier builds completed finite C20 and C30 bursts on camera. Only the 0.3 s C20 pre-capture setting has been tested on camera. Card writes, live-view recovery and Fast LUT still need testing on the integrated build. |
| Date stamp | Original five formats, four colors, glow and both portrait orientations confirmed on camera. `YYYY-MM-DD` awaits camera testing |
| Video orientation | Camera feedback for landscape, both portrait sides and in-recording lock; no separate record for upside-down landscape |
| Portrait UI | Layout, automatic fill-in after a turn (about 0.3–0.5 s by USB timing) and switching back and forth confirmed on camera; the release build without the diagnostic readout is confirmed separately |
| Bitrate and slow motion | Profiles, Balanced and memory confirmed on camera; the 4K 200/168 row has no camera record yet |
| Photo zebra | Live view, the separate switch, pattern and threshold, and file integrity verified on camera |
| MTP acceleration | Matches stock on 590 property-list replies, with faster queries |
| Wi-Fi 5 GHz | A user confirmed 5 GHz connections; throughput and long-term stability untested |
| SD card loading | The loader matches the reference implementation byte for byte in Unicorn; the resident EG's Language and firmware version pages are checked in QEMU; loading the `full` card file, recovery by removing the card, rejection of a damaged file and firmware updates are confirmed on camera; the category root page, the eighth tab and the ready banner are confirmed on camera |
| Gyroflow metadata | 24-120p, slow motion and 4K all embed, the camera plays the clips, gyro-to-image alignment is within +4 to +7 ms; per-frame focal length, back-to-back recording and power-off while recording are verified on a camera; the embed yielding to a new recording, FAT32 splitting and others are not; every frame's exposure time: on the camera the alignment holds from 1/30 to 1/512 s without syncing, and an exposure change lands on the same frame as in the picture (measured at 60p and 120p), see the [doc](imu-embedding.md#验证) |

`camera_verified: false` in a build report means **the build script itself ran no camera test**; camera results are recorded in the feature documents.
