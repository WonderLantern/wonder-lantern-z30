# Building on the command line

[简体中文](command-line.md) · **English**

Most people should use the [graphical app](gui-tutorial.en.md). Prepare the stock firmware as the [README](../README.en.md#stock-firmware) says.

## Build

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
- Without presets, `patch.py` shows an interactive multi-select menu covering `full`, the [features](features.en.md#features) and optional presets; press Enter for `full`. Separate several presets with spaces; repeated features are applied once.
- Card files from the GUI packaging program always have the eighth tab. Even when no selected feature has a menu page, the tab holds the Status page.
- For the complete `full` the GUI builds (extension menu in the eighth tab, with Pre-capture, Live Photo, Open Gate and oversampled 1080p), use `python tools/build_card.py --preset full --menu-tab --source "Z_30_0120.bin" --output "output/card"` instead. `--no-banner` drops the live-view ready banner, and these four features with it.
- **macOS:** if you see `fail to load the dynamic library` after installation, run this in the Python environment used for building:

```bash
brew install keystone
ln -s "$(brew --prefix keystone)/lib/libkeystone.dylib" "$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/keystone/libkeystone.dylib"
```

For step-by-step instructions and common errors, see the [offline build guide](../PATCH_GUIDE.md) (Chinese).

## Output

| File | Purpose |
| --- | --- |
| `EG209020.BIN` | The loader firmware, a standalone EG module (not a repacked `Z_30_0120.bin`), flashed into the camera once |
| `EG209020.json` | The loader's build report: digests, loader identity and capabilities; `--patch-only` card builds read it, so keep it next to the BIN |
| `Z30/WL.PATCH` | The feature card file, copied to the `Z30` folder at the root of the memory card |

- The packaging tool checks the stock package size and SHA-256, decodes it internally and checks every CRC level, then verifies original bytes, bounds and non-overlap for each change.
- It never modifies its input and refuses to overwrite existing output.
- A finished build only means the local build succeeded; it does not mean every camera behavior has been verified.

Implementation details: [build notes](build.md) (Chinese).

## Without a card: flashing everything (developers)

Without `--card` the command line writes the features straight into one complete EG (`python patch.py full --source "Z_30_0120.bin" --output "output/EG209020.BIN"`). Every feature change then needs a reflash and removing the card cannot recover from a problem, so this is kept for development and comparison tests only; the graphical app does not offer it.
