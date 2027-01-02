# EyeNet e16 V1 model note

This model was trained for the Z30 EyeNet e16 eye-refinement input and is provided for non-commercial research only. It was trained using RetinaFace five-point eye annotations referenced by the upstream project in research/detect/face/eyes.py. The annotations and models trained with them are not relicensed under the Wonder Lantern Community License. Do not use this model commercially or redistribute it under a more permissive license.

- Runtime file: eye.qnn
- Architecture: unchanged upstream EyeNet e16, 48 x 48 grayscale input
- Weights: locally trained V1 checkpoint exported through the upstream QNN1 exporter
- Evaluation: 6,063 held-out faces from 1,225 source images, with no image overlap with training or threshold-selection splits
- Visibility threshold used for evaluation: 142 on the fused two-pass score
- Training images, annotations, and checkpoints are not included in this repository
- Source annotation reference: https://github.com/ShiqiYu/libfacedetection.train/tree/3e238d4/data/widerface/labelv2

The upstream project's own eyes.py file documents the non-commercial research restriction. This notice applies specifically to the model asset in this directory.

- QNN SHA-256: d6f66049c3e5e48877bc24fb06db44b1a8f0c9ed030de66ff752abc4258fe8f9
