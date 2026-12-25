# GUI packaging tutorial

[简体中文](gui-tutorial.md) · **English**

A step-by-step walk through the packaging program `WonderLanternZ30`: building the **loader firmware** and the **feature card file**, and installing them on a Nikon Z30. The program comes for Windows, Linux and macOS with the same window on all three; no Python and no command line are needed.

> [!NOTE]
> Paths such as `D:\WonderLanternZ30\…` in the screenshots are examples; the program shows the folder it actually runs from. The interface follows the system language (Chinese or English) and picks a light or dark theme with the system; both can be changed in ⚙ Settings.

> [!WARNING]
> Modifying firmware carries risk. Keep an unmodified `Z_30_0120.bin`, and make sure you know how to update through **Setup menu → Firmware version**: as long as that page opens, you can flash the stock firmware back.

## Overview

![Overview: the loader is flashed once; every later change only builds a card file, copies it to the card and restarts](images/gui-tutorial/11-workflow.en.png)

| Step | What | How often |
| --- | --- | --- |
| 1 | Download the program, prepare the stock firmware | once |
| 2 | Build the **loader EG** (`EG209020.BIN`) and flash it | once (unless the program asks for a loader update) |
| 3 | Build the **feature card file** (`Z30/WL.PATCH`) and copy it to the card | whenever you change features or update; **no** new loader build |

The program can write directly to the selected SD card, or to a local folder that you copy yourself. It never connects to the camera; flashing is done in the camera.

## 1. Download the program and prepare the firmware

### 1.1 Download for your system

Download one archive from the [Releases page](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) (`builder-vX.Y.Z` is the app's own version). Both systems build byte-identical loaders and card files, and the release build checks that:

| System | Download | Start after extracting |
| --- | --- | --- |
| Windows 10/11 | `WonderLanternZ30-windows-x64.zip` | `WonderLanternZ30\WonderLanternZ30.exe` |
| macOS 11 or later (Apple silicon) | `WonderLanternZ30-macos-arm64.zip` | `WonderLanternZ30/WonderLanternZ30.app` |

There is no Linux package at the moment; run `python patch_gui.py` from source there.

Check the archive's SHA-256 against the Release page if you like. **Extract the whole archive** before starting the program; do not run it from inside the archive.

### 1.2 Add the stock firmware

Put Nikon's Z30 C 1.20 firmware `Z_30_0120.bin` into the extracted `WonderLanternZ30` folder, next to the program; it finds the file on start.

| Item | Value |
| --- | --- |
| File | `Z_30_0120.bin`, 34,496,798 bytes |
| SHA-256 | `1a5449ef505f1f347ed4e066a6a3f588ea542240680e83f4ebcae3b16da3434a` |

The program verifies the file on start; when the check passes, step 1 folds up:

![Firmware verified, step 1 done](images/gui-tutorial/02-source-ok.en.png)

When the check fails (for example a firmware for another camera), step 1 says why and links to Nikon's download site:

![Firmware check failed, with a download entry](images/gui-tutorial/03-source-bad.en.png)

**Windows / Linux:**

```text
WonderLanternZ30\
├─ WonderLanternZ30.exe    ← WonderLanternZ30 (no .exe) on Linux
├─ _internal\              ← the program's runtime, keep it
├─ licenses\               ← licences
└─ Z_30_0120.bin           ← the stock firmware you add
```

**macOS:**

```text
WonderLanternZ30/
├─ WonderLanternZ30.app
├─ licenses/
└─ Z_30_0120.bin           ← in the folder that holds the .app
```

Builds go to `output` in the same folder. On macOS, when that folder cannot be written (for example when the app runs quarantined from Downloads), the program uses `~/WonderLanternZ30/output` instead, and the firmware may go in `~/WonderLanternZ30`.

### 1.3 First start

The program is not code-signed, so each system asks once:

| System | What to do |
| --- | --- |
| Windows | When SmartScreen warns, choose "More info → Run anyway". The window is drawn by the Microsoft Edge WebView2 runtime that comes with Windows 10/11 |
| macOS | In Finder, **right-click `WonderLanternZ30.app` → Open** and confirm, or run `xattr -dr com.apple.quarantine WonderLanternZ30.app` |

## 2. The window

Four tabs at the top: **Install**, **Photo LUT** (built-in looks or `.cube`), **Cloud Color** (built-in recipes or `.NP3`) and **Shutter sound**; at the top right, the firmware version chip (click it to choose a version) and ⚙ Settings (language, theme, download source, advanced mode, checking for updates, and help links).

![The Install page: three step cards on the left, the panel and main button on the right](images/gui-tutorial/01-overview.en.png)

**Install** is three guided steps. On the left are three step cards — click a title to fold or unfold one; finished steps fold up on their own. On the right are the panel and the main button: on a first install the panel shows "What this will do", then "Install progress", then "Install finished", while later updates only show "What this will do":

| Step | What |
| --- | --- |
| 1 Stock firmware | Choose `Z_30_0120.bin` once; it is remembered after the check (a failed check comes with a link to Nikon's download site) |
| 2 Memory card | Lists inserted removable disks only, never an empty card reader; without one it asks you to insert a card and selects it once inserted. Its loader is checked once access is granted. You can also press "Local folder…" to build to a folder on your computer instead |
| 3 Choose features | Switch between "All features (recommended)" and "Customize"; click a feature name to toggle it. What the main button does follows from the card check, see sections 4 and 5 |

The firmware code is downloaded in the background (section 3); to pick another version, turn on **Advanced mode** in ⚙ Settings and an "Advanced" section appears at the bottom of the Install page with the code version, a forced loader re-flash and extra modules.

Feature descriptions show under the list: all features by default, and the description of whichever feature you point at or select. The interface follows the system language and theme by default; both can be changed in ⚙ Settings. The screenshot shows English with the light theme:

![The English interface with the light theme](images/gui-tutorial/10-light-en.png)

**Writing directly to a card on macOS**

Click the card name, or **Allow access…** if the card was selected automatically. Confirm the card root in the macOS dialog and click **Allow Access**. Keep any trailing spaces in the volume name and avoid selecting the `Z30` subfolder. The window reuses this selection for the loader, feature patch, photo LUTs and shutter sounds. If you cancel, select the card again to retry.

If access is denied, check the app's Removable Volumes permission in **System Settings → Privacy & Security → Files & Folders**. For a read-only card, check its write-protect switch. An older app needs an `.app` update to get the access dialog.

## 3. Code version and download source

The program is only a builder: the code that builds the firmware is downloaded per version from the GitHub repository (about 13 MB; downloaded versions are kept), so **a new release does not need a new program**: it is used automatically the next time you start.

- **Normally only the newest firmware version** (a commit with a `vX.Y.Z` tag) can be built. Click the version chip at the top right to see all of them; older ones are locked. Firmware versions are tags only, not entries on the Releases page.
- **Download source**: ⚙ Settings → Download source. "Automatic" checks on each start which sources answer, measures the download speed of up to three of them one by one and uses the fastest, moving to the next one if it fails. **Test speed** in the settings measures every source within about 20 seconds ("too slow" did not respond in time and stays a fallback); the fastest one is shown below, and "Speed per source" expands to show each source's speed. In the "Download source" dropdown you can fix one mirror or choose "Custom address…" and enter your own prefix (such as `https://example.com/`, put in front of the GitHub address).
- **Offline**: without a connection the newest release downloaded before is used, or the version built into the program.
- **Advanced mode**: ⚙ Settings → Advanced mode. With it on, an "Advanced" section appears at the bottom of the Install page: any tag, branch, recent commit (or a 40-character commit SHA), the built-in version and a local source folder, plus a forced loader re-flash and extra modules, for testing.
- **Updating the app itself**: the app has its own version (`builder-vX.Y.Z`), see ⚙ Settings → Check for updates. The update link of apps up to v0.8.x may not open; download the new app once from the [Releases page](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest). A new app is needed only when a version needs a newer one (choosing a version says "This version needs a newer app").

## 4. Flash the loader (first time, or when the loader is outdated)

The loader firmware is the stock firmware plus a CJK font with the common characters and a loader that reads the card file. Without a card file the camera behaves as stock.

When step 2 finds **no load record** on the card, the panel's "On the card" shows the loader as "Not installed" and the main button is **Start: build loader**:

1. Press **Start: build loader**: `EG209020.BIN` goes to the card root (with `EG209020.json` and `Z30\WL-LOADER.JSON`), and the right panel becomes "Install progress", listing the three camera steps that follow:

![Loader firmware built](images/gui-tutorial/04-loader.en.png)

2. With a charged battery, insert the card, open **Setup menu → Firmware version** and follow the prompts. Do not switch off or remove the card while updating. After the restart, check that menus, photo and video behave as stock and that **Firmware version** opens.
3. When the update is done, power the camera on once, put the card back into the computer and press **I've updated on the camera, continue**. The program checks the card again and, once it reads the camera's load record (`WL.LOG`), writes the features directly:

![The panel tells you to update the firmware on the camera; press "Continue" when done](images/gui-tutorial/05-loader-done.en.png)

Two exceptions:

- The card has no load record (for example it was just formatted): after you press **I've updated on the camera, continue**, the panel says "No loader detected yet — finish the firmware update in the camera first" and stays on this step — build the loader again as in step 1 above.
- There is a load record but the camera's load record (`WL.LOG`) cannot be read: the panel says "There's no camera load record on this card yet" and the main button becomes **Continue anyway**; press it once more to write the features directly.
- The card's loader doesn't match this build (it is outdated): the main button is **Build loader firmware**; flash again as in steps 1 and 2 above.

This is done once. You can delete `EG209020.BIN` from the card root afterwards.

## 5. Write features (all you do later)

When the card's loader is up to date, the main button is **Write features** (or **Update features to vX.Y.Z** when features are already installed):

![Everything is on by default](images/gui-tutorial/06-patch-full.en.png)

1. **Everything** is on by default (recommended). To pick features, switch to **Customize** and click feature names to toggle them. The features are described in the [feature list](features.en.md#features):

![Customize: pick features one by one](images/gui-tutorial/07-patch-custom.en.png)

2. Press **Write features**: a few seconds later `E:\Z30\WL.PATCH` is written:

![Written](images/gui-tutorial/08-patch-done.en.png)

   When the write is done the panel shows "Install finished"; press **Open folder** to take a look. With a local folder, copy the whole `Z30` folder to the card root:

![Local folder: build to the computer first, then copy yourself](images/gui-tutorial/09-patch-for-folder.en.png)

```text
card root\
└─ Z30\
   └─ WL.PATCH
```

Start the camera: about 0.5 seconds later the features appear and photo live view briefly shows a **small check**. The features are in the **eighth tab** on the left of the menu (lantern icon); its first row, Status, shows whether the card file loaded, its version and the feature count.

The loader writes `Z30\WL.LOG`; a line starting with `WL.PATCH S=01` means success, the other codes are in the [SD card loader notes](card-loader.md) (Chinese).

## 6. Changing features or updating later

Start the program → insert the card → press **Write features**. The newest release is used automatically; when it needs a new loader, the panel's "On the card" shows "Doesn't match this build" and you repeat section 4.

## Back to stock

- **For now:** delete `Z30\WL.PATCH` from the card (or use a card without it) and restart. No reflash.
- **Completely:** copy the stock `Z_30_0120.bin` to the card root and flash it through **Setup menu → Firmware version**.

## Common problems

| Message or symptom | Cause and fix |
| --- | --- |
| "Not the original Z30 C 1.20" | Not an unmodified Z30 C 1.20 firmware; download it again and compare size and SHA-256 |
| "File not found" | Wrong path; choose the file again with **Choose file…** |
| "Incomplete loader files in this folder" | The loader in the output folder is incomplete; keep both files together or choose another folder |
| "Already exists" | The local folder already has that output: press **Overwrite** in the result, or choose another folder. Writing to a card overwrites |
| The version chip says "Unavailable" | Network or mirror unreachable: click the version chip at the top right, press **Change source** for another mirror, or **Retry** later; offline, a version downloaded before is used |
| "This version needs a newer app" | Check for updates in ⚙ Settings and download the new app |
| The panel's "On the card" shows "Doesn't match this build" | New card files need the new loader; repeat section 4 |
| Features do not appear | No `Z30\WL.LOG` on the card means `Z30\WL.PATCH` was not found (check folder name and place); otherwise look up its code in the [SD card loader notes](card-loader.md). For a loader id mismatch, flash the loader again (section 4) |
| The camera freezes or restarts by itself | Soon after switching it on again, open the extension menu → Status → Export log and attach `Z30\WL-DIAG.LOG` and, if present, `Z30\WL-EXC.LOG` to your report; see [diagnostic log](diagnostic-log.md) (Chinese) |
| Windows: nothing happens or it closes at once | Extract the whole archive; make sure the WebView2 runtime is installed |
| macOS: "cannot be opened" or "is damaged" | The program is not signed; right-click → Open as in section 1.3, or remove the quarantine attribute |
| Linux: `libnss3.so` or another library not found | Install NSS (`libnss3`) with your package manager; starting the program from a terminal shows what is missing |

For the command line and running from source, see [Building on the command line](command-line.en.md) and the [offline build guide](../PATCH_GUIDE.md) (Chinese).
