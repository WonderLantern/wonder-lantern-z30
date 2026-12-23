// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 视觉对齐第一步的 computed style 门禁：在真实浏览器里断言样张关键值
// （吸顶玻璃、两栏栅格、写入条、深色预览底），行为测试无法覆盖的视觉层。
// 与 page.spec.ts 同款约定：断言落在样式计算值上，页面数据走 #mock 假接口。
import { expect, test, type Locator, type Page } from '@playwright/test'

import { openApp } from './helpers'

const vis = (page: Page, loc: Locator): Locator => loc.filter({ visible: true })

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

test('设置弹窗玻璃化', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '设置', exact: true }).click()
  const s = await page.locator('.modal-content').evaluate(el => {
    const c = getComputedStyle(el)
    return { radius: c.borderRadius, bf: c.backdropFilter, bg: c.backgroundColor }
  })
  expect(s.radius).toBe('18px')
  expect(s.bf).toContain('blur(24px)')
  expect(s.bg).toBe('rgba(250, 250, 252, 0.78)')
})

test('LUT 两栏与玻璃写入条（1100px）', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const tracks = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(2)
  const bar = await page.locator('.lut-page > .build-bar').evaluate(el => {
    const c = getComputedStyle(el)
    return { pos: c.position, bottom: c.bottom, bf: c.backdropFilter }
  })
  expect(bar.pos).toBe('sticky')
  expect(parseFloat(bar.bottom)).toBe(0)
  expect(bar.bf).toContain('blur(14px)')
})

test('LUT 最小窗宽 820px 单列', async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 600 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const tracks = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(1)
})

test('预设行与主按钮皮肤', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const panel = await page.locator('.lut-cols > .panel').first().evaluate(el => getComputedStyle(el).borderRadius)
  expect(panel).toBe('11px')
  await page.getByRole('button', { name: '电影质感' }).click()
  const sel = await page.locator('.lp.on').evaluate(el => getComputedStyle(el).borderColor)
  expect(sel).toBe('rgb(245, 184, 61)')
  const go = await vis(page, page.getByRole('button', { name: '写入 LUT' })).evaluate(el => getComputedStyle(el).backgroundColor)
  expect(go).toBe('rgb(245, 184, 61)')
})

test('槽位瓷片上样', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.stile')).toHaveCount(16)
  const filled = await page.locator('.stile.filled').first().evaluate(el => getComputedStyle(el).borderColor)
  expect(filled).toBe('rgb(245, 184, 61)')
})

test('预览面板深色固定底', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const pv = page.locator('.panel.pv')
  await expect(pv).toBeVisible()
  const s = await pv.evaluate(el => getComputedStyle(el).backgroundColor)
  expect(s).toBe('rgb(32, 32, 34)')
})

test('LUT 布局对齐：槽位统计头、写入条统计与 pv 名签化', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.getByText('槽位', { exact: true })).toBeVisible()
  await expect(page.getByText('0 / 16 已用')).toBeVisible()
  await expect(page.getByText('2 个 · 点击选入槽位')).toBeVisible()
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.getByText('1 个槽位待写入 · 1 内置 + 0 .cube')).toBeVisible()
  const selBg = await page.locator('.panel.pv .sel').evaluate(el => getComputedStyle(el).backgroundColor)
  expect(selBg).toBe('rgba(0, 0, 0, 0)')
})
