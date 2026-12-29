// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: 'tests/e2e',
  fullyParallel: true,
  retries: 0,
  reporter: 'list',
  // e2e 跑在 reduced-motion 下：入场动画与颜色过渡被全局禁用（shared.css 兜底），
  // 布局/颜色断言不与 180ms 动画竞速，同时覆盖可访问性路径
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], reducedMotion: 'reduce' } }],
})
