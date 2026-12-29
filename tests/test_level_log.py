# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The level-log research module (research/level/modules/level_log) in Unicorn:
it must find the planted angle word, skip the always-changing one, log the
accelerometer, and write nothing outside its pool and the file."""
import shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'research' / 'level'))


@unittest.skipUnless(shutil.which('arm-none-eabi-gcc'), 'needs arm-none-eabi-gcc')
class LevelLog(unittest.TestCase):
    def test_finds_angle(self):
        import emulate_levellog as emu, parse_levellog as parse
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / 'level_log.bin'
            subprocess.run(['sh', str(ROOT / 'research/level/modules/level_log/build.sh'), str(raw)], check=True)
            log = parse.load(emu.main(str(raw)))
        self.assertEqual(log['dropped'], 0)
        self.assertGreater(len(log['accel']), 100)
        top = parse.rank(log)
        self.assertEqual(top[0][1], emu.ANGLE)
        self.assertNotIn(emu.NOISE, {a for _, a, _ in log['changes']})


if __name__ == '__main__':
    unittest.main()
