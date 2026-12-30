# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""前端阶段接进发布流水线的三道结构门禁（2026-12-23 终审修复）。

release.yml 是配置，运行时行为只有 CI 实跑才能证明；这里钉住的是
三条结构性不变量——release 的 if 必须拦下 frontend 与 probe 两个新 job、
Linux 探针腿必须跑在带 gi 的系统解释器下、lock 文件的 resolved 不得
指向第三方 registry（本机镜像偏好放用户级 npm 配置，仓库不表达它）。
"""

import json
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / '.github' / 'workflows' / 'release.yml'
LOCK = ROOT / 'frontend' / 'package-lock.json'


@unittest.skipUnless(yaml is not None, 'needs pyyaml')
class ReleaseGateTests(unittest.TestCase):
    def test_release_gates_on_frontend_and_probe(self):
        """needs 列了五项不代表门禁有五项：if 逐个点名才算拦。"""
        workflow = yaml.safe_load(RELEASE.read_text(encoding='utf-8'))
        condition = str(workflow['jobs']['release']['if'])
        self.assertIn("needs.frontend.result == 'success'", condition)
        self.assertIn("needs.probe.result == 'success'", condition)

    def test_linux_probe_runs_under_system_python(self):
        """python3-gi 由 apt 装进系统解释器；setup-python 的 3.14 有独立
        sys.path，import gi 必然 ModuleNotFoundError——探针腿必须用 python3。"""
        workflow = yaml.safe_load(RELEASE.read_text(encoding='utf-8'))
        probe = workflow['jobs']['probe']
        setups = [s for s in probe['steps'] if 'setup-python' in str(s.get('uses', ''))]
        self.assertTrue(setups, 'probe job must declare its Python deliberately')
        for step in setups:
            self.assertIn('macOS', str(step.get('if', '')), 'setup-python on the probe job must be macOS-only')
        runs = [str(s.get('run', '')) for s in probe['steps'] if 'launch_probe' in str(s.get('run', ''))]
        linux = [r for r in runs if '--gui gtk' in r or 'xvfb-run' in r]
        self.assertTrue(linux, 'Linux probe step missing')
        for run in linux:
            self.assertIn(
                'python3 frontend/tools/launch_probe.py', run, 'Linux probe must run under the system python3'
            )
        for run in runs:  # The probe job has no working-directory: paths start at the repository root.
            script = next(word for word in run.split() if word.endswith('launch_probe.py'))
            self.assertTrue((ROOT / script).is_file(), f'{script} does not exist')


class LockRegistryTests(unittest.TestCase):
    def test_resolved_urls_point_to_official_registry(self):
        """镜像地址进了 lock 就会跟着仓库走，CI 与上游贡献者一律从它拉包。"""
        lock = json.loads(LOCK.read_text(encoding='utf-8'))
        bad = []
        for name, info in lock.get('packages', {}).items():
            resolved = info.get('resolved')
            if resolved and not resolved.startswith('https://registry.npmjs.org/'):
                bad.append(f'{name}: {resolved}')
        self.assertEqual(bad, [], 'lock 的 resolved 只许官方 registry；镜像偏好留在用户级 npm 配置')


if __name__ == '__main__':
    unittest.main()
