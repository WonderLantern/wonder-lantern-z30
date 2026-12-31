<p align="center">
  <img src="docs/assets/header.en.svg" alt="Wonder Lantern Z30" width="100%">
</p>

<p align="center">
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/releases"><img src="https://img.shields.io/github/v/release/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=builder-v*&label=release" alt="Latest builder release"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/tags"><img src="https://img.shields.io/github/v/tag/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=d9822b&filter=v*&sort=semver&label=firmware" alt="Latest firmware version"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/actions/workflows/ci.yml"><img src="https://img.shields.io/github/actions/workflow/status/WonderLantern/wonder-lantern-z30/ci.yml?style=for-the-badge&labelColor=0b3f46&branch=main&label=CI" alt="CI"></a>
  <a href="https://github.com/WonderLantern/wonder-lantern-z30/stargazers"><img src="https://img.shields.io/github/stars/WonderLantern/wonder-lantern-z30?style=for-the-badge&labelColor=0b3f46&color=177a7c" alt="Stars"></a>
  <a href="NOTICE"><img src="https://img.shields.io/badge/license-WLCL%202.0-177a7c?style=for-the-badge&labelColor=0b3f46" alt="License: WLCL 2.0, see NOTICE for exceptions"></a>
</p>

# Wonder Lantern Z30

[简体中文](README.md) · **English**

Unofficial firmware extensions for the **Nikon Z30 (firmware C 1.20)**: photo LUTs, live scopes, 3D tracking, pre-capture and more, 31 features in all. For the Z30 only, and not affiliated with Nikon.

You flash the loader firmware **once**. After that, every feature lives in `Z30/WL.PATCH` on the memory card, and changing features means replacing that file. Take the card out and the camera behaves as stock.

> [!WARNING]
> Modified firmware carries risk. Before flashing, keep the unmodified `Z_30_0120.bin` and know how to update from **Setup menu → Firmware version**: as long as that page opens, you can return to stock firmware.

## Features

| Area | Features |
| --- | --- |
| Color and effects | [Photo LUT](docs/lut-tutorial.md) (16 slots, live preview), [Cloud Color](docs/cloud-color.md) (`.NP3` recipes), [film grain](docs/film-grain.md), soft focus, skin softening, [date stamp](docs/date-stamp.md) |
| Photo | [Pre-capture](docs/jpeg-precapture-queue.md), [Live Photo](docs/live-photo.md), [six aspect ratios](docs/aspect-profiles.md), M-mode exposures up to 900 s, [NEF compression choice](docs/nef-compression.md) |
| Video | [Open Gate 3:2](docs/open-gate-32-readout.md), [oversampled 1080p](docs/oversampled-1080p.md), [higher bitrates and longer slow motion](docs/bitrate-slowmo-uncap.md), [gyro stabilization](docs/gyro-evr.md), [Gyroflow metadata](docs/imu-embedding.md), [orientation metadata](docs/video-rotation.md) |
| Focus | [3D tracking](docs/3d-tracking.md), [Enhanced AF-C](docs/af-tracker.md), [focus limit and distance scale](docs/lens-focus-lock.md), [AF frame colours](docs/af-frame-colour.md), [AF jump confirm](docs/af-jump-confirm.md) |
| Live view and controls | [Custom DISP and scopes](docs/custom-disp.md), [photo zebra](docs/photo-zebra.md), [portrait UI](docs/portrait-ui.md), [Starlight view](docs/starlight.md), red night mode, [focal length display](docs/focal-length.md), [ISO double press](docs/iso-double-click.md), two-page `i` menu |
| Sound and connection | [Custom shutter sound](docs/shutter-sound-tutorial.md) with an optional half-press focus cue (experimental, off by default), 5 GHz Wi-Fi, faster MTP |

What each feature does, its limits, where it is in the menus and how far it is verified: **[Features and usage](docs/features.en.md)**.

### [Five-tile previews for Cloud Color and Photo LUT](docs/color-five-ui.md)

- **Choose a look.** Add Cloud Color or Photo LUT in f1 (Customize i menu). In the photo i menu, press OK on that item to compare up to five flower previews at a time. Move left or right, press OK to save or i to cancel. Turning a dial directly on the grid still opens the original strip.
- **Adjust strength.** With a Photo LUT active, use the sub-command dial or up/down to select 100%, 75%, 50% or 25%. The title shows the strength. The thumbnails stay fixed.
- **Change recipes.** GUI card patch builds with Photo LUT or `full` include the picker and fill in missing previews for compatible recipes. Later imports write a matching PNG alongside each recipe. Reinsert the card and restart the camera without rebuilding `WL.PATCH`. Photo LUT alone keeps the single-page menu. CLI builds require an explicit `--preset color-five-ui`.

## Quick start

### Stock firmware

The repository does not contain stock firmware; bring your own. The packaging tool accepts only this file: `Z_30_0120.bin`, 34,496,798 bytes, SHA-256 `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a`.

### Graphical app (Windows / macOS, recommended)

1. Download the app from [Releases](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest), **extract the whole archive**, put `Z_30_0120.bin` into the extracted folder and open it.
2. **Flash the loader (once).** Select the memory card, click "Start: build loader", then flash it in the camera from **Setup menu → Firmware version**. Before adding a feature file, check that the camera behaves as stock and the Firmware version page still opens.
3. **Write the features.** Put the card back in the computer, choose features, click "Write features", then put the card in the camera and turn it on.

To change features or update later, repeat step 3 only; the program tells you if the loader needs an update.

Screenshots, system security prompts and common problems are in the **[GUI packaging tutorial](docs/gui-tutorial.en.md)**. The program is not code-signed; you can check the SHA-256 on the Release page first. There is no Linux package at the moment: use the [command line](docs/command-line.en.md).

> [!NOTE]
> - The card can be exFAT or FAT32; loaders up to v2.2 read exFAT only.
> - The app (`builder-vX.Y.Z`) and the firmware features (`vX.Y.Z`) have separate versions. The app fetches the newest features by itself, so download it again only when the app changes. Apps up to v0.8.x need one fresh download.

## Documentation

| To | Read |
| --- | --- |
| Install and change features | [GUI packaging tutorial](docs/gui-tutorial.en.md) · [Command line](docs/command-line.en.md) · [Offline build guide](PATCH_GUIDE.md) (Chinese) |
| Use the features | [Features and usage](docs/features.en.md) · [Photo LUT](docs/lut-tutorial.md), [Cloud Color](docs/cloud-color.md), [Shutter sound](docs/shutter-sound-tutorial.md) (Chinese) |
| Solve a problem | [Support](SUPPORT.md) · [Diagnostic log](docs/diagnostic-log.md), [Load log codes](docs/card-loader.md) (Chinese) |
| Developer tools | [Z30 USB debugging and agent guide: menu control, screenshots, shooting and downloads (Chinese)](docs/usb-remote-debug.md) |
| Contribute | [Contributor guide](CONTRIBUTING.en.md) · [Code of Conduct](CODE_OF_CONDUCT.md) · [Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) |
| See how it works | [SD card loading](docs/card-loader.md) · [Build process](docs/build.md) · [Verification](docs/verification.md) · [Menu framework](docs/menu-framework.md) (Chinese) · [z30-sapp](https://github.com/WonderLantern/z30-sapp) (boot region and recovery path) |

All other topic documents are in [docs](docs/), mostly in Chinese.

## Acknowledgements

Thanks to everyone who has [contributed code](https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors), [reported issues and shared ideas](https://github.com/WonderLantern/wonder-lantern-z30/issues?q=is%3Aissue) or tested on a camera.

<a href="https://github.com/WonderLantern/wonder-lantern-z30/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=wonderlantern/wonder-lantern-z30&max=100" alt="Code contributors">
</a>

## License

[Wonder Lantern Community License 2.0](LICENSE) applies project-wide to original content we have authority to license, including code, tools, tests, documentation and original assets. **Distribute for free and preserve notices.** Public modifications require matching source or editable files. Prominently identify and link upstream in public fork descriptions, downloads and promotions. Distinguish inherited features, improvements and additions.

> **Example for forks** — Based on [Wonder Lantern Z30](https://github.com/WonderLantern/wonder-lantern-z30). This is not an official Wonder Lantern release.

Prior grants continue. Third-party material and contributions without authorization for the change keep their own terms. The Cloud Color white-box engine remains non-commercial only. See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).

## Star history

<a href="https://star-history.com/#WonderLantern/wonder-lantern-z30&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=WonderLantern/wonder-lantern-z30&type=Date" alt="Star history chart" width="600">
  </picture>
</a>
