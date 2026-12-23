// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 视觉对齐第二步的 computed style 门禁：在真实浏览器里断言原型
// （lut-layout-v2）的关键值——两栏栅格、写入卡、槽位条、缩略图瓦片选中态、
// 深色预览底。行为测试无法覆盖的视觉层。与 page.spec.ts 同款约定：断言落在
// 样式计算值上，页面数据走 #mock 假接口。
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

test('LUT 两栏与写入卡（1100px）', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile').first()).toBeVisible()
  const tracks = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(2)
  // sticky 玻璃写入条退役：写入卡收进左栏底部，槽位条在其内
  const target = page.locator('.lut-page > .lut-target')
  await expect(target).toBeVisible()
  await expect(target.locator('.slotstrip')).toBeVisible()
})

test('LUT 最小窗宽 820px 单列与槽位条 8 列', async ({ page }) => {
  await page.setViewportSize({ width: 820, height: 600 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile').first()).toBeVisible()
  const tracks = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(1)
  const stripTracks = await page.locator('.slotstrip').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(stripTracks).toBe(8)
  // 原型窄屏规则：整页不出现横向滚动
  const overflow = await page.evaluate(() => document.body.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(0)
})

test('缩略图瓦片选中态与主按钮皮肤', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const panel = await page.locator('.lut-cols > .panel').first().evaluate(el => getComputedStyle(el).borderRadius)
  expect(panel).toBe('11px')
  await page.getByRole('button', { name: '电影质感' }).click()
  const th = await page.locator('.lut-tile.on .lut-th').evaluate(el => getComputedStyle(el).borderColor)
  expect(th).toBe('rgb(245, 184, 61)')
  const go = await vis(page, page.getByRole('button', { name: '写入 LUT' })).evaluate(el => getComputedStyle(el).backgroundColor)
  expect(go).toBe('rgb(245, 184, 61)')
})

test('槽位条写入预览', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.ss-cell')).toHaveCount(16)
  await page.getByRole('button', { name: '电影质感' }).click()
  // 卡上槽 1 已有（em 显示 01），本次写入落在 LUT02：em 显示「新」+ 琥珀描边
  const fresh = page.locator('.ss-cell.new')
  await expect(fresh).toHaveCount(1)
  await expect(fresh.locator('em')).toHaveText('新')
  const th = await fresh.locator('.ss-th').evaluate(el => getComputedStyle(el).boxShadow)
  expect(th).toContain('rgb(245, 184, 61)')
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

test('LUT 布局对齐：选 LUT 头、槽位 caption 与预览卡', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.getByText('选 LUT', { exact: true })).toBeVisible()
  await expect(page.getByText('卡上的 16 个槽位 · 黄色 = 本次写入 · 点击槽位可改位置')).toBeVisible()
  await expect(page.getByText('已有 0 个')).toBeVisible()
  await expect(page.getByText('已选 0 / 16', { exact: true })).toBeVisible()
  await expect(page.locator('.panel.pv').getByText('按相机成片算法渲染')).toBeVisible()
  // mock 两个内置预设，真缩略图（preview_lut）到位后每格一块画布
  await expect(page.locator('.lut-tile canvas')).toHaveCount(2)
})

test('搜索过滤预设', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile')).toHaveCount(2)
  await page.getByTestId('lut-search').fill('夜景')
  await expect(page.locator('.lut-tile')).toHaveCount(1)
})

test('放大弹窗', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await page.getByRole('button', { name: '电影质感' }).click()
  await vis(page, page.getByRole('button', { name: '放大' })).click()
  const modal = page.locator('.modal-content')
  await expect(modal).toBeVisible()
  await expect(page.locator('.modal-title')).toContainText('预览：')
  await expect(page.locator('.modal-title')).toContainText('电影质感')
  await vis(page, page.getByRole('button', { name: '完成' })).click()
  await expect(modal).toBeHidden()
  // 重开弹窗，方向键在预设间循环翻看
  await vis(page, page.getByRole('button', { name: '放大' })).click()
  await expect(modal).toBeVisible()
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.modal-title')).toContainText('夜景')
})

test('槽位条点击改起始', async ({ page }) => {
  await page.setViewportSize({ width: 1100, height: 800 })
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile').first()).toBeVisible()
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.getByText('将写入 LUT01', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'LUT05', exact: true }).click()
  await expect(page.getByText('将写入 LUT05', { exact: true })).toBeVisible()
})
