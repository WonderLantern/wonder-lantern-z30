// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 视觉对齐第一步的 computed style 门禁：在真实浏览器里断言样张关键值
// （吸顶玻璃、两栏栅格、写入条、深色预览底），行为测试无法覆盖的视觉层。
// 与 page.spec.ts 同款约定：断言落在样式计算值上，页面数据走 #mock 假接口。
import { expect, test } from '@playwright/test'

import { openApp } from './helpers'

test('吸顶玻璃头部（浅色）', async ({ page }) => {
  await openApp(page, '#mock')
  const header = page.locator('header.tabs')
  await expect(header).toBeVisible()
  const s = await header.evaluate(el => {
    const c = getComputedStyle(el)
    return { pos: c.position, top: c.top, bf: c.backdropFilter, bg: c.backgroundColor }
  })
  expect(s.pos).toBe('sticky')
  expect(parseFloat(s.top)).toBe(0)
  expect(s.bf).toContain('blur(14px)')
  expect(s.bg).toBe('rgba(255, 255, 255, 0.72)')
})

test('吸顶玻璃头部（深色）', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' })
  await openApp(page, '#mock')
  const s = await page.locator('header.tabs').evaluate(el => getComputedStyle(el).backgroundColor)
  expect(s).toBe('rgba(28, 28, 30, 0.72)')
})
