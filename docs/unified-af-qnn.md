# Z30 C1.20 shared AF inference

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

## Z30 USB replay results

One ordered pass per version, four hold steps per picture, final response scored. The baseline used the previous packer and caller-specific kernels. Timings are camera medians in ms. USB, AF settling and lens movement are outside the measurements.

| Stage | N | Previous | Pipe | P95 previous | P95 pipe |
| --- | ---: | ---: | ---: | ---: | ---: |
| Face main including input copy | 1000 | 77.630 | 71.561 | 134.110 | 131.451 |
| Bird main | 656 | 45.466 | 41.936 | 107.853 | 99.654 |
| Bird main plus diagnostic hash, decode and refinement | 656 | 69.762 | 55.071 | 135.986 | 120.258 |

Face main hashes and boxes matched throughout. Scoring the recorded fused candidates produced 904 then 905 hits out of 1531 valid faces, with 12 false positives each. Stock results varied across runs. Bird hashes and detection records matched on all 656 pictures. On inject_eyes, 199/250 images had a candidate inside the box and 135/250 had a valid eye within 10% of the annotated scale. On inject_p2_field those counts fell to 61/156 and 20/156 before publication gates.

Live mode switching on the combined package advanced only the selected counter. Replay uses single-picture gates. It does not measure continuous tracking, subject selection, or optical focus accuracy.
