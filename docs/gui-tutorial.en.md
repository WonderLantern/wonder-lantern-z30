# GUI packaging tutorial

[简体中文](gui-tutorial.md) · **English**

A step-by-step walk through the packaging program `WonderLanternZ30`: building the **loader firmware** and the **feature card file**, and installing them on a Nikon Z30. The program comes for Windows, Linux and macOS with the same window on all three; no Python and no command line are needed.

> [!NOTE]
> Paths such as `D:\WonderLanternZ30\…` in the screenshots are examples; the program shows the folder it actually runs from. The interface follows the system language (Chinese or English).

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

Download one archive from the [Releases page](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest) (`builder-vX.Y.Z` is the builder's own version). Both systems build byte-identical loaders and card files, and the release build checks that:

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

Four tabs at the top: **Build**, **Photo LUT** (built-in looks or `.cube`), **Cloud Color** (built-in recipes or `.NP3`) and **Shutter sound**; at the top right, the code version in use (green dot: ready) and ⚙ Settings.

**Build** is four guided steps. Each finished step folds up and the next one opens; click a finished step to change it:

| Step | What |
| --- | --- |
| 1 Code version | The program fetches the newest firmware version (e.g. `v0.9.0`) from the repository and downloads it; normally nothing to do |
| 2 Stock firmware | Choose `Z_30_0120.bin` once; it is remembered after the check |
| 3 Memory card | Lists inserted removable disks only, never an empty card reader; without one it asks you to insert a card and selects it once inserted. Its loader is checked once access is granted. You can also choose "Local folder" |
| 4 Write features / Flash the loader | What this step does follows from the check; press the button |

Hover a feature name for its description.

**Writing directly to a card on macOS**

Click the card name, or **Allow access…** if the card was selected automatically. Confirm the card root in the macOS dialog and click **Allow Access**. Keep any trailing spaces in the volume name and avoid selecting the `Z30` subfolder. The window reuses this selection for the loader, feature patch, photo LUTs and shutter sounds. If you cancel, select the card again to retry.

If access is denied, check the builder's Removable Volumes permission in **System Settings → Privacy & Security → Files & Folders**. For a read-only card, check its write-protect switch. Update the `.app` to get the access dialog. Changing the code version in step 1 alone does not update the window.

## 3. Code version and download source

The program is only a builder: the code that builds the firmware is downloaded per version from the GitHub repository (about 13 MB; downloaded versions are kept), so **a new release does not need a new program**: it is used automatically the next time you start.

- **Normally only the newest firmware version** (a commit with a `vX.Y.Z` tag) can be built. Click the version at the top right to see all of them; older ones are locked. Firmware versions are tags only, not entries on the Releases page.
- **Download source**: ⚙ Settings → Download source. "Automatic" checks on each start which sources answer, measures the download speed of up to three of them one by one and uses the fastest, moving to the next one if it fails. **Test speed** in the settings measures every source within about 20 seconds and shows the results ("too slow" did not respond in time and stays a fallback); click a row to always use that source. You can also fix one mirror or enter your own prefix (such as `https://example.com/`, put in front of the GitHub address).
- **Offline**: without a connection the newest release downloaded before is used, or the version built into the program.
- **Advanced mode**: ⚙ Settings → Advanced mode. Unlocks any tag, branch, recent commit (or a 40-character commit SHA), the built-in version and a local source folder, for testing.
- **Updating the builder itself**: the builder has its own version (`builder-vX.Y.Z`), see ⚙ Settings → Check for updates. The update link of builders up to v0.8.x may not open; download the new builder once from the [Releases page](https://github.com/WonderLantern/wonder-lantern-z30/releases/latest). A new program is needed only when a version needs a newer builder (step 1 says so).

## 4. Flash the loader (first time, or when the loader is outdated)

The loader firmware is the stock firmware plus a CJK font with the common characters and a loader that reads the card file. Without a card file the camera behaves as stock.

When step 3 finds **no loader record** or an **outdated loader** on the card, step 4 becomes "Flash the loader", in three steps:

1. Press **Build loader firmware**: `EG209020.BIN` goes to the card root (with `EG209020.json` and `Z30\WL-LOADER.JSON`).
2. With a charged battery, insert the card, open **Setup menu → Firmware version** and follow the prompts. Do not switch off or remove the card while updating. After the restart, check that menus, photo and video behave as stock and that **Firmware version** opens.
3. Put the card back into the computer and press **Flashed — re-check**; step 4 becomes "Write features".

This is done once. If the camera already has this loader (for example the card was just formatted), press **Already flashed — write features** in step 3. You can delete `EG209020.BIN` from the card root afterwards.

## 5. Write features (all you do later)

When the card's loader is up to date, step 3 shows a green ✓ and step 4 is "Write features":

1. **Everything** is on by default (recommended). To pick features, press **Customize** and click feature names to switch them. The features are described in the [feature list](features.en.md#features).
2. Press **Write features**: a few seconds later `E:\Z30\WL.PATCH` is written. With a local folder, press **Open folder** and copy the whole `Z30` folder to the card root:

```text
card root\
└─ Z30\
   └─ WL.PATCH
```

Start the camera: about 0.5 seconds later the features appear and photo live view briefly shows a **small check**. The features are in the **eighth tab** on the left of the menu (lantern icon); its first row, Status, shows whether the card file loaded, its version and the feature count.

The loader writes `Z30\WL.LOG`; a line starting with `WL.PATCH S=01` means success, the other codes are in the [SD card loader notes](card-loader.md) (Chinese).

## 6. Changing features or updating later

Start the program → insert the card → press **Write features**. The newest release is used automatically; when it needs a new loader, step 3 says so and you repeat section 4.

## Back to stock

- **For now:** delete `Z30\WL.PATCH` from the card (or use a card without it) and restart. No reflash.
- **Completely:** copy the stock `Z_30_0120.bin` to the card root and flash it through **Setup menu → Firmware version**.

## Common problems

| Message or symptom | Cause and fix |
| --- | --- |
| "Not the original Z30 C 1.20" | Not an unmodified Z30 C 1.20 firmware; download it again and compare size and SHA-256 |
| "File not found" | Wrong path; choose the file with **Choose file…** |
| "only one of EG209020.BIN and EG209020.json" | The loader in the output folder is incomplete; keep both files together or choose another folder |
| "Already exists" | The local folder already has that output: press **Overwrite** in the result, or choose another folder. Writing to a card overwrites |
| Step 1 "Unavailable" | Network or mirror unreachable: press **Change source** for another mirror, or **Retry** later; offline, a version downloaded before is used |
| "This version needs a newer builder" | Check for updates in ⚙ Settings and download the new program |
| The loader is outdated | New card files need the new loader; repeat section 4 |
| Features do not appear | No `Z30\WL.LOG` on the card means `Z30\WL.PATCH` was not found (check folder name and place); otherwise look up its code in the [SD card loader notes](card-loader.md). For a loader id mismatch, flash the loader again (section 4) |
| The camera freezes or restarts by itself | Soon after switching it on again, open the extension menu → Status → Export log and attach `Z30\WL-DIAG.LOG` and, if present, `Z30\WL-EXC.LOG` to your report; see [diagnostic log](diagnostic-log.md) (Chinese) |
| Windows: nothing happens or it closes at once | Extract the whole archive; make sure the WebView2 runtime is installed |
| macOS: "cannot be opened" or "is damaged" | The program is not signed; right-click → Open as in section 1.3, or remove the quarantine attribute |
| Linux: `libnss3.so` or another library not found | Install NSS (`libnss3`) with your package manager; starting the program from a terminal shows what is missing |

For the command line and running from source, see [Building on the command line](command-line.en.md) and the [offline build guide](../PATCH_GUIDE.md) (Chinese).
