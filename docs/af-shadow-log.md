# AF shadow log

A research card patch that records what the stock AF was given and what it decided, and changes nothing.
Other rules (subject shield, another prediction) are then replayed on a computer from the same inputs, so
no side-by-side shooting is needed. Recording and the USB read work on the camera (2026-12-23).

- **Recorded**, in photo live view while the shutter is half-pressed in AF-C: once per AF cycle the candidate
  cells round the subject, the chosen cell, the newest sample, stock's line through the samples, its decision
  and the lens position; once per frame the tracker's box and match state (this one also without a half-press).
- **With `af-jump-confirm` in the build** its choice and verdict are recorded too, and the report compares the jumps it
  confirmed first with those left to stock (`docs/af-jump-confirm.md`).
- **Hooks** (`src/z30_extensions/features/research/af_shadow_log.py`): the phase selector `0x101AC8F6`, the AF-C
  decision `0x101B0E32`, the tracker's matcher call `0x100AC81C`. Each runs the stock code to its end first.
- **Memory**: 3 MiB from pool 0 at load (2 or 1 if that fails, none: no log). Rings: about 3950 AF cycles and
  6000 tracker frames, the newest are kept. Switching the camera off clears them.
- **Build**: `python tools/build_af_shadow_log.py --source Z_30_0120.bin --resident-dir KIT --output NEW`
- **Read** over USB without switching the camera off: `python tools/af_shadow_log.py read --report NEW/af-log-report.json --out FILE.afl`,
  then `python tools/af_shadow_log.py report FILE.afl`. The report runs the built subject shield on the records and compares
  the error of the last position, stock's line and three weighted lines 50 and 100 ms ahead.
- **Limits**: "stock" there is the line stock fits through its samples, before its later corrections. Where the
  subject really was is itself taken from later phase measurements. Track recovery is not replayed.
- **Tests**: `tests/test_af_shadow_log.py` runs the three stock functions with and without the log in Unicorn and
  compares registers, results and memory.
