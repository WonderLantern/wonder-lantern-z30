# EyeNet e16 V1

This experiment exports a replacement for the built-in EyeNet e16. It keeps the existing architecture and QNN1 runtime contract. The trained weights were produced from RetinaFace five-point eye annotations and are restricted to non-commercial research. Read the adjacent MODEL_NOTICE.md before use.

The original training images and labels are not included. Prepare the existing research caches using the upstream scripts, then fetch the pinned RetinaFace labels to research/detect/face/data/retinaface/train.txt:


Create the parent folder and download the pinned label file:

~~~powershell
New-Item -ItemType Directory -Force research/detect/face/data/retinaface
curl.exe -fL https://raw.githubusercontent.com/ShiqiYu/libfacedetection.train/3e238d4/data/widerface/labelv2/train/labelv2.txt -o research/detect/face/data/retinaface/train.txt
~~~

The project's eyes.py describes the third-party restriction.

From the repository root, prepare the crop cache and train/export e16:

~~~powershell
python research/detect/face/experiments/eye_e16_v1/cache.py
python research/detect/face/experiments/eye_e16_v1/train.py
~~~

Training uses the fixed seed 2027, e16, 60 float epochs, 10 QAT epochs, and the same source-image split as the experiment report. The exporter writes research/detect/face/runs/eye_e16/eye.qnn. Files under data/ and runs/ remain ignored and are not source changes. The exported model in the PR is the exact QNN file used by the reported evaluation.

The test in test_flip_input.c validates the 4x4 packed 48x48 mirrored crop indexing over randomized pixel data. Run it with a host C compiler:

~~~powershell
gcc -std=c11 -O2 -Wall -Wextra -Werror research/detect/face/experiments/eye_e16_v1/test_flip_input.c -o eye_flip_test.exe
.\eye_flip_test.exe
~~~

The ARM integration was separately compiled and checked with QNN Thumb emulation. A complete C 1.20 firmware and camera were not available for end-to-end validation.
