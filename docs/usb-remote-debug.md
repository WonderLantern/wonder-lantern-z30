# USB Remote Debugging

## 1. Overview

This developer tooling enables inspecting the Nikon Z30 UI overlay canvas (720×480 RGBA), reading `A:\Z30\WL.LOG`, pushing new `WL.PATCH` card files, and sending whitelisted menu navigation inputs over USB or Wi-Fi PTP/IP without repeatedly removing the SD card.

It consists of:
- `src/z30_extensions/features/research/ptp_remote.py` — standalone hot-loadable camera module (`0x9FFC RemoteInput`) with 0 ROM edits.
- `tools/ptp_remote_client.py` — thread-safe PTP session client, PNG encoder, and validated batch script runner.
- `tools/z30_remote_gui.py` + `tools/z30_remote_gui.html` — loopback-only local Web GUI and CLI entry point.
- `tools/build_ptp_remote.py` — standalone builder for `TEST.PAT`.

## 2. Supported Platforms & Dependencies

- **macOS (USB)**: Native ImageCaptureCore bridge (`tools/ptp_icc.py` + `tools/ptp_icc_bridge.m`, requires Xcode Command Line Tools `clang` on first run).
- **Windows (USB)**: Windows Portable Devices (`WpdClient` in `tools/z30_ptp_xfer.py`).
- **Cross-platform (Wi-Fi)**: Stock Nikon PTP/IP over TCP port 15740 (`--ip <camera-ip>`).
- **Python**: Standard library only for the Web GUI and PNG encoder; building `TEST.PAT` uses the project's existing `keystone` dependency.

## 3. Camera & Loader Requirements

- **Nikon Z30 C 1.20** running **Resident Loader 2.5+** (includes resident `debug_ptp`: `0x9FF1..0x9FF9`).
- Developer gate file `A:\Z30\WL.DEV` present on the SD card (required by `0x9FF1 ReadMem`, `0x9FF9 LoadPatch`, and `0x9FFC RemoteInput`).
- Stock update container `Z_30_0120.bin` in the repository root (or passed via `--source` / `Z30_FIRMWARE`) when building `TEST.PAT` on the fly.

## 4. Starting the Console

```sh
python tools/z30_remote_gui.py
```

By default, the server binds strictly to `127.0.0.1:8768` and requires a per-run random `X-Z30-Token` on all `/api/*` endpoints.

Optional flags:
- `--ip <addr>` — connect via Wi-Fi PTP/IP instead of USB.
- `--source <path>` — path to `Z_30_0120.bin` (defaults to `<repo>/Z_30_0120.bin` or `Z30_FIRMWARE`).
- `--resident-id <hex>` — override resident loader ID (auto-detected from `WL.LOG` `R=xxxxxxxx` by default).
- `--http-port <port>` — change local HTTP port.
- `--no-browser` — do not open the browser automatically.

## 5. Web GUI Operations

- **Camera Screen**: Captures the first frame automatically on load and refreshes every 2.5 s sequentially (pauses during remote/upload operations).
- **Remote Control**: Click **启用遥控** to auto-detect the resident loader ID from `WL.LOG`, build `TEST.PAT` in memory, upload it, and hot-load it via `0x9FF9`. Keyboard shortcuts: Arrow keys, `Enter` (OK), `Esc`/`Backspace` (i / Back), `M` (MENU), `[`/`]` (Main Dial), `,`/`.` (Sub Dial).
- **Patch Upload**: Accepts only validated `WLCP` files for `A:\Z30\WL.PATCH` with an explicit confirmation prompt before overwriting. Reboot the camera after upload for the new `WL.PATCH` to take effect.
- **Runtime Log**: Reads `A:\Z30\WL.LOG` via `0x9FF6`.

## 6. CLI & Scripted Automation

One-shot commands:

```sh
python tools/z30_remote_gui.py --screenshot /tmp/z30.png
python tools/z30_remote_gui.py --log
python tools/z30_remote_gui.py --enable-remote
python tools/z30_remote_gui.py --key menu
```

Single-session batch mode (all steps are validated before step 1 runs; stops immediately if any loader or key injection step fails):

```sh
python tools/z30_remote_gui.py --script \
  "enable,back,wait:300,shot:/tmp/01_imenu.png,right,wait:250,shot:/tmp/02_next.png,left,wait:250,back,log"
```

Supported steps: `enable`, `up`, `down`, `left`, `right`, `ok`, `back`, `menu`, `main_left`, `main_right`, `sub_left`, `sub_right` (or `key:<action>`), `wait:<ms>` (`0..30000`), `shot:<path>`, `log`.

## 7. Temporary Module Lifecycle (`TEST.PAT`)

- `ptp_remote.py` links as a standalone `TEST.PAT` with **0 ROM edits**; it chains onto `DEBUG_STATE_CELL (0xC1832D40) + 0x60` so Core API (`0x9FFA`) and `ReadNamed` (`0x9FFB`) continue to work.
- On camera reboot, the in-RAM module is cleared automatically. The file `A:\Z30\TEST.PAT` remains on the SD card until overwritten or deleted, and is never auto-loaded at boot.

## 8. Safety Restrictions

- **Developer gate**: `0x9FFC` returns `0x2002` if `A:\Z30\WL.DEV` is absent.
- **Navigation whitelist**: Only the 11 menu/dial actions above exist in the action table. Shutter, half-press, record, delete, and format switches are excluded. Note that sending `ok` while a destructive menu item is highlighted is still controlled by the caller.
- **Sequence deduplication**: The camera remembers the last non-zero `seq` value and ignores consecutive duplicate requests (`result=2`) so transport retries do not double-press `ok`.
- **Web upload scope**: The Web GUI only allows `WLCP` uploads to `wl-patch` whose `resident_id` matches the connected camera (or is universal `0`); other write targets (`eg-bin`, `zimage`, etc.) remain restricted to `tools/z30_ptp_xfer.py`.
- **Human review before flashing**: Never push `WL.PATCH` or firmware images automatically without reviewing diffs and offline test results first.

## 9. Testing & Verification Status

Run offline unit and Unicorn tests:

```sh
python -m unittest tests/test_ptp_remote.py tests/test_ptp_remote_client.py tests/test_z30_remote_gui.py tests/test_ptp_icc.py -v
```

- **Verified offline**: All 11 actions decoded via stock Z30 C1.20 decoder `0x102F0E38` in Unicorn; UI wakeup (`0x1046283C` + `0x10462894`), `WL.DEV` gate, sequence deduplication, handler chaining, loader failure propagation, incomplete key rejection, truncated HTTP upload rejection, target scoping, token enforcement, and two-phase `--script` validation.
- **Verified on hardware (Z30 C 1.20, Resident Loader 2.5, macOS USB, prior to final refactor commit `766992f`)**: 720×480 UI canvas capture (`0x9FF1`), `WL.LOG` read (`0x9FF6`), `TEST.PAT` push + hot-load (`0x9FF9`), `MENU` toggle, D-pad navigation in Setup Menu and submenus, and i-Menu open/navigate/close (`back`, `right`, `left`).
- **Not yet verified on hardware**: Windows WPD and Wi-Fi PTP/IP with `z30_remote_gui.py`, concurrent multi-tab browser stress, and touchscreen gesture synthesis (not implemented).

## 10. Known Limitations

- The UI canvas readout (`0xC18200BC`) shows the 720×480 UI overlay layer, not live video frames from the image sensor.
- Pushing a new `WL.PATCH` still requires a manual camera power cycle for the resident loader to load the updated patch.
- `0x9FFC` does not synthesize touchscreen coordinates or gestures.
