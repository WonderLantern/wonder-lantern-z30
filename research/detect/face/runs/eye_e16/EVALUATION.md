# EyeNet e16 V1 mirrored-inference evaluation

V1 keeps the upstream EyeNet e16 architecture and model weights. The change runs the same QNN once on the centered crop and once on a horizontally mirrored crop. It unmirrors the second output, swaps eye slots, and averages coordinates and visibility logits. Both runs are complete before fusion. Threshold 142 was selected on a separate development split, then fixed for the held-out evaluation.

| Held-out metric | One pass, threshold 140 | Mirrored two-pass, threshold 142 | Paired delta |
|---|---:|---:|---:|
| Single-eye hit at 5% face scale, all labeled eyes | 61.918% | 63.709% | +1.791 pp, 95% CI +1.199 to +2.392 |
| Clear-eye subset | 70.500% | 72.521% | +2.021 pp, 95% CI +1.343 to +2.686 |
| Difficult-eye subset | 50.649% | 52.138% | +1.489 pp, 95% CI +0.468 to +2.504 |

The held-out set contains 6,063 faces from 1,225 source images. Bootstrap resampling is grouped by source image. A hit requires both the model's per-eye visibility score to pass the stated threshold and the eye coordinate error to be at most 5% of face scale.

On 6,400 natural background crops sampled wholly outside labeled face boxes, any-eye visibility activations at the threshold fell from 87.422% to 79.297%. This is a background-crop proxy, not a camera false-lock rate.

Compute cost doubles for the EyeNet stage. The exported e16 model remains 792,144 MAC and 38,504 bytes. Two passes are 1,584,288 MAC. A static upstream SMLAD estimate is approximately 4.0 ms per pass, or 8.0 ms for two passes. Actual Z30 latency, live-view cadence, and optical focus were not tested.

C verification compiled face_fuse.c for Cortex-A7. A packed mirrored-crop test passed 1,000 randomized crops. ARM Thumb QNN emulation passed 20 paired inference samples and verified output unmirroring and C score averaging. A full C 1.20 firmware image was not available for an end-to-end device build or camera test.

QNN SHA-256: d6f66049c3e5e48877bc24fb06db44b1a8f0c9ed030de66ff752abc4258fe8f9.
