# Z30 C1.20 shared AF inference

The [optional bird-only Flow experiment](af-bird-hybrid-v5.md) uses six auxiliary models and a separate one-cycle build. Its measured tracking throughput includes local verification and sliced refreshes. This build feeds the packed image directly into the first depthwise layer. With the pipe profile, it also schedules depthwise tap loads and paired output scaling for the Cortex-A7. The combined build keeps the original kernels. The hybrid path has its own per-layer checks in `tests/test_qnn.py`.

See the [model baseline and compact training results](af-model-improvement-plan.md) and the [Q82 offline follow-up](af-bird-hybrid-v12.md). The later experiments require local model files and replay data, which are not distributed here. Their simulated AF entries do not establish optical focus or on-camera frame rate.

The card features `face-v2` and `bird-v1` share the existing mailbox, RTOS worker and main/eye arenas. The common QNN code also packs the input window for both models. Face and bird keep separate weights, decoders, gates and tracking rules. Only one uses the arenas at a time. Leaving a mode expires the previous result without freeing buffers under a pending inference.

## Building and testing

From the repository root with the local firmware, research weights, Flow headers generator, ARM toolchain and sh available, run

```sh
python research/detect/bird/build_flow.py --with-face
python research/detect/build_af_replay.py face --profile pipe
python research/detect/build_af_replay.py bird --profile pipe
WL_QNN_PROFILE=pipe python -m unittest tests.test_qnn tests.test_face_fuse tests.test_face_fuse_v2 tests.test_face_v2_builtin
```

The first command builds the remote-capable combined Flow test card at `build/af-combined`. Without `--with-face` the Flow builder retains its previous bird-only behavior. Set `--output` to use another directory. The two replay commands build separate instrumentation packages under `build/af-replay-<subject>-<profile>` and check dispatch offline. These commands do not deploy. Keep the original card package and check resident compatibility, remote access, reboot and rollback before a device test. The replay packages use different input mailboxes. Do not install them as a daily card.

The built-in module defaults to `WL_QNN_PROFILE=pipe`. QNN and injection shell scripts by themselves retain caller flags unless a profile is supplied. The replay CLI explicitly defaults to pipe.

- `legacy` preserves compiler flags from the caller. Flow already uses unrolling. This switch alone does not undo the shared packer.
- `unroll` selects unrolled kernels and the first-pair optimization.
- `packed` additionally reuses unpacked pixel pairs. On the tested bird set packing alone did not improve median latency.
- `pipe` interleaves paired weight loads with multiply-accumulates. Common fixed widths use up to 384 extra stack bytes. Other widths use the general path.

The combined build records `qnn_profile`, `bird_monitor` and `face_monitor` in link.json. Relocate monitor addresses by the runtime base minus card.LINK_BASE. Bird words are selected profile, completed runs, AF, history and candidate count. Face words are completed runs and last main pass in microseconds. Read as diagnostic samples, not an atomic frame snapshot.

## Live bird detection rate

Run `python research/detect/bird/build_flow.py --every 2` to build a separate Flow research package at `build/bird-flow-memory-every2`. The optional `--every` accepts 1, 2 or 4 detector cycles. The default remains 4. The interval is a minimum between submissions, and a busy worker skips incoming frames. Face timing, confirmation count, thresholds and model weights stay unchanged. The test builder never uploads.

In a Z30 live-view trial with profile 2, the same Flow package switched intervals after each 600 valid inputs. A USB reader sampled counters approximately twice a second. The first 35 inputs of each stage were excluded, and sampling began after SD card restoration. Frame sampling compared eight words in the central crop on consecutive inputs. It detects changes including sensor noise and cannot establish independent exposures. No timing probe is needed in the regular build.

| Minimum cycles | Sampled time (s) | Valid inputs/s | Completed inference passes/s |
|---:|---:|---:|---:|
| 4 | 16.81 | 29.99 | 7.50 |
| 2 | 18.35 | 29.96 | 13.89 |
| 1 | 18.54 | 29.94 | 13.81 |

This short trial measures a stationary scene under USB. It does not establish performance with a moving bird, a change in recall, or an improvement in lens focus. A 30 Hz target requires one fresh result per incoming frame, with the eye network included whenever triggered. Measure missed inputs, result age, false locks, small-bird recall and eye localization alongside the completion rate before changing defaults.

## Z30 USB replay results

One ordered pass per version, four hold steps per picture, final response scored. The baseline used the previous packer and caller-specific kernels. Timings are camera medians in ms. USB, AF settling and lens movement are outside the measurements.

| Stage | N | Previous | Pipe | P95 previous | P95 pipe |
| --- | ---: | ---: | ---: | ---: | ---: |
| Face main including input copy | 1000 | 77.630 | 71.561 | 134.110 | 131.451 |
| Bird main | 656 | 45.466 | 41.936 | 107.853 | 99.654 |
| Bird main plus diagnostic hash, decode and refinement | 656 | 69.762 | 55.071 | 135.986 | 120.258 |

Face main hashes and boxes matched throughout. Scoring the recorded fused candidates produced 904 then 905 hits out of 1531 valid faces, with 12 false positives each. Stock results varied across runs. Bird hashes and detection records matched on all 656 pictures. On inject_eyes, 199/250 images had a candidate inside the box and 135/250 had a valid eye within 10% of the annotated scale. On inject_p2_field those counts fell to 61/156 and 20/156 before publication gates.

Live mode switching on the combined package advanced only the selected counter. Replay uses single-picture gates. It does not measure continuous tracking, subject selection, or optical focus accuracy.
