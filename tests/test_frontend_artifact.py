# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""前端单文件产物的静态性质测试。

只依赖标准库与 unittest，不 import 仓库任何包、不依赖 Node——CI 的 tests job
无需额外安装即可运行。产物未构建时整类跳过（CI 在前端 job 里先构建再跑）。
"""

import re
import unittest
from pathlib import Path

ARTIFACT = Path(__file__).resolve().parents[1] / 'frontend' / 'dist' / 'page.html'
PACKAGE_PAGE = Path(__file__).resolve().parents[1] / 'src' / 'wl_builder' / 'page.html'
# 与 frontend/index.html 的 meta 自闭合风格一致（计划里的常量漏了 " /"）。
GENERATOR = '<meta name="generator" content="wl-builder-frontend" />'
SIZE_BUDGET = 1024 * 1024

# 外部地址规则：扫描全部 src=、href=、url(...)、@import 的值，
# 以 http://、https://、// 开头即外部资源；#anchor 与 data: 放行。
_RESOURCE_VALUE = re.compile(
    r"(?:\b(?:src|href)\s*=\s*|url\(\s*|@import\s+)['\"]?([^'\"\s)>]+)",
    re.IGNORECASE,
)
_EXTERNAL_PREFIX = ('http://', 'https://', '//')

# 中文应原样输出为 UTF-8，不允许出现 \\uXXXX 转义序列。
_UNICODE_ESCAPE = re.compile(r'\\u[0-9a-fA-F]{4}')

# React-dom 19.3.1 运行时正则自带的字符区间转义（标签名校验、组合记号、控制
# 字符）。这些是 JavaScript 源码里的正则字面量，与中文转义无关，按计划的
# 白名单机制放行。若构建新增其他转义（例如 esbuild charset 改成 ascii 会把
# 中文转成 \u4E2D 一类，不在名单内），断言会列出新增序列，强制人工复核。
_RUNTIME_REGEX_ESCAPES = frozenset(
    {
        r'\u0000',
        r'\u001F',
        r'\u00B7',
        r'\u00C0',
        r'\u00D6',
        r'\u00D8',
        r'\u00F6',
        r'\u00F8',
        r'\u02FF',
        r'\u0300',
        r'\u036F',
        r'\u0370',
        r'\u037D',
        r'\u037F',
        r'\u1FFF',
        r'\u200C',
        r'\u200D',
        r'\u203F',
        r'\u2040',
        r'\u2070',
        r'\u218F',
        r'\u2C00',
        r'\u2FEF',
        r'\u3001',
        r'\uD7FF',
        r'\uF900',
        r'\uFDCF',
        r'\uFDF0',
        r'\uFFFD',
    }
)


def _collect_external_addresses(text: str) -> list[str]:
    """返回产物文本中所有指向外部地址的资源值。"""
    found: list[str] = []
    for match in _RESOURCE_VALUE.finditer(text):
        value = match.group(1)
        if value.startswith(_EXTERNAL_PREFIX):
            found.append(value)
    return found


@unittest.skipUnless(ARTIFACT.exists(), '构建产物不存在（未跑 npm run build），跳过')
class ArtifactTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.text = ARTIFACT.read_text(encoding='utf-8')

    def test_artifact_carries_generator_meta(self):
        # 生成标记出现在文件前 2 KiB（<head> 顶部）。
        self.assertIn(GENERATOR, self.text[:2048])

    def test_artifact_has_no_external_addresses(self):
        self.assertEqual(_collect_external_addresses(self.text), [])

    def test_artifact_keeps_chinese_unescaped(self):
        unwhitelisted = [
            escape.group()
            for escape in _UNICODE_ESCAPE.finditer(self.text)
            if escape.group() not in _RUNTIME_REGEX_ESCAPES
        ]
        self.assertEqual(unwhitelisted, [])

    def test_artifact_size_within_budget(self):
        self.assertLessEqual(ARTIFACT.stat().st_size, SIZE_BUDGET)

    def test_artifact_carries_glass_and_supports_fallback(self):
        # 玻璃 token 与 @supports 实底退化进产物（视觉对齐第一步，Task 1）。
        self.assertIn('--glass:', self.text)
        self.assertIn('@supports', self.text)
        self.assertIn('-webkit-backdrop-filter', self.text)
        self.assertIn('backdrop-filter', self.text)

    def test_package_page_is_the_built_artifact(self):
        # 切换日（2026-12-24）起 src/wl_builder/page.html 就是构建产物：
        # npm run build 把 dist/page.html 同步进包，两处逐字节一致。
        self.assertTrue(PACKAGE_PAGE.exists(), '包内 page.html 不存在')
        self.assertEqual(PACKAGE_PAGE.read_bytes(), ARTIFACT.read_bytes())


if __name__ == '__main__':
    unittest.main()
