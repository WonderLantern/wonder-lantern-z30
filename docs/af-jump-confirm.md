# AF jump confirm

AF-C in photo live view: one measurement that suddenly jumps far away does not move the lens until the next
one agrees. Preset `af-jump-confirm`, part of `full`, default OFF. Runs on the camera (2026-12-23).

- **Why**: in the first camera recording (`docs/af-shadow-log.md`, 41 s indoors, the camera moved by hand) 42 of 1299
  measurements were more than 60 lens steps off for one frame. Stock sends the lens there; its lock-on then refuses
  the way back and the lens stood wrong for up to 462 ms.
- **Rule** (`modules/af_jump_confirm`): a measurement farther than 130 defocus units (76 steps on the lens of the
  recording) from the last accepted one is held for one cycle. The next one is always taken: near the jump
  (confirmed), near the old place (returned) or elsewhere. So a real jump costs one AF cycle, about 33 ms, and
  two cycles are never held in a row. The first search of a half-press is not touched.
- **Early end of a wait**: while stock's lock-on waits, three measurements in a row that each lie within 5/8 of the band of the
  one before, and outside the band round the last accepted place, end the wait: the lens goes there. Runs on the camera (2026-12-23).
- **Hook**: `0x101B2518`, stock's check whether a measurement still belongs to the followed subject. The payload runs
  after it and turns its "yes" into "no" for the held cycle, and answers "yes" in the next.
- **Menu**: Photo > AF jump confirm: OFF, ON, Compare. Compare acts on every other jump and every other such wait and leaves the rest to
  stock, so one recording holds both. Saved in `WL-JUMP.CFG`.
- **Replay** of that recording through the real stock decision in Unicorn: with one unknown lens input fitted (0x3200) stock
  asks for the camera's own target within 8 steps in 648 of 667 and 696 of 716 cycles, with the same long stalls.
  Lens standing wrong, both half-presses, for four values of that input (0x2400, 0x2a00, 0x3200, 0x4000):

  | | 0x2400 | 0x2a00 | 0x3200 | 0x4000 |
  |---|---|---|---|---|
  | stock | 3016 ms | 2322 ms | 992 ms | 728 ms |
  | confirm, 130 units | 897 ms | 897 ms | 762 ms | 229 ms |

  At the best fitting value the gain is small: some stalls start with smaller jumps or after two wrong
  measurements, and the rule can start new ones. The threshold was picked on this same recording.
- **First Compare recording** (2026-12-23, 53 s, the camera moved indoors): of the jumps that came straight back, the lens
  got stuck after 3 of the 6 left to stock (66 to about 260 ms) and after 0 of the 7 held. The held real jumps cost their
  one cycle. Too few to be sure. The longest stall (445 ms) is another kind: a 55-step move, below the threshold, then the
  subject really went the other way and stock's lock-on waited. The rule cannot help there.
- **Replay of both recordings with the early end** (lens standing wrong, same emulation; 0x2400 / 0x3200 / 0x4000): first
  recording, first press 746 -> 98, 611 -> 461, 78 -> 62 ms against the jump rule alone; Compare recording, its two long presses
  together 2925 -> 1775, 1748 -> 1678, 2132 -> 1630 ms. The rule was chosen on these recordings.
- **Second Compare recording** (2026-12-23, 58 s, both rules): lens stuck after 5 of 36 jumps left to stock (446 ms) and 0 of
  36 held. Only jumps that came straight back: 2 of 10 against 0 of 14; with the first recording 5 of 16 against 0 of 21.
  Waits ended early: 4, all to the right place. Waits left to stock: 3, stock then waited 17, 99 and 379 ms more though the new
  place was right. Not covered: a wait whose measurements scatter by more than 5/8 of the band (330 ms of a 428 ms stall).
  All recordings: indoors, moving the camera, auto area, no subject detected.
- **Judging it**: `tools/af_shadow_log.py report` prints how long the lens stood wrong after jumps confirmed first and after
  jumps left to stock. Build: `python tools/build_af_shadow_log.py ...`.
- **Tests**: `tests/test_af_jump_confirm.py`.
