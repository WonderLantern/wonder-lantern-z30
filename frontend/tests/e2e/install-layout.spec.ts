// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页与弹窗的真实浏览器几何门禁（设计文档 §9）：行为测试量不出视觉层——
   类名/文案断言全绿时，面板仍可能溢出视口或被挤成一栏。数据走 #mock 假接口。 */
import { expect, test, type Page } from '@playwright/test'

import { openApp } from './helpers'

/** 默认窗口 = 真机网页可视区（1100×800 外框扣除标题栏，DPI 1.0 实测）；最小窗口 820×600 同理。 */
const GUI_VIEWPORT: { width: number; height: number } = { width: 1084, height: 761 }
const GUI_MIN_VIEWPORT: { width: number; height: number } = { width: 804, height: 561 }

interface Box { x: number; y: number; right: number; bottom: number; w: number }

async function measure(page: Page): Promise<{ main: Box; ap: Box; rail: number; tracks: number; overflow: number }> {
  return page.evaluate(() => {
    const box = (sel: string): { x: number; y: number; right: number; bottom: number; w: number } => {
      const b = (document.querySelector(sel) as HTMLElement).getBoundingClientRect()
      return { x: b.x, y: b.y, right: b.right, bottom: b.bottom, w: b.width }
    }
    const cols = getComputedStyle(document.querySelector('.install') as HTMLElement).gridTemplateColumns.split(' ')
    return {
      main: box('main.install-main'),
      ap: box('.install .ap'),
      rail: Math.round(parseFloat(cols[1] ?? '')),
      tracks: cols.length,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }
  })
}

test('默认窗口（视口 1084×761）：步骤在左、282px 面板在右且顶对齐，整页无横向溢出', async ({ page }) => {
  await page.setViewportSize(GUI_VIEWPORT)
  await openApp(page, '#mock')
  await expect(page.locator('.install .ap')).toBeVisible()
  const m = await measure(page)
  expect(m.tracks).toBe(2)
  expect(m.rail).toBe(282)
  expect(Math.round(m.ap.w)).toBe(282)
  expect(m.ap.x).toBeGreaterThanOrEqual(m.main.right)
  expect(Math.abs(m.ap.y - m.main.y)).toBeLessThanOrEqual(1)
  expect(m.overflow).toBeLessThanOrEqual(0)
})

test('最小窗口（视口 804×561）：单栏，面板排在步骤之后，无横向溢出', async ({ page }) => {
  await page.setViewportSize(GUI_MIN_VIEWPORT)
  await openApp(page, '#mock')
  await expect(page.locator('.install .ap')).toBeVisible()
  const m = await measure(page)
  expect(m.tracks).toBe(1)
  expect(m.ap.y).toBeGreaterThanOrEqual(m.main.bottom)
  expect(m.overflow).toBeLessThanOrEqual(0)
})

test('存储卡磁贴：点「本地文件夹…」后出现选择文件夹按钮，不再有路径输入框', async ({ page }) => {
  await page.setViewportSize(GUI_VIEWPORT)
  await openApp(page, '#mock')
  await page.getByTestId('build-folder-tile').click()
  await expect(page.getByTestId('build-folder-browse')).toBeVisible()
  await expect(page.getByTestId('build-folder-input')).toHaveCount(0)
  await expect(page.getByTestId('build-drive-tile')).toHaveAttribute('aria-checked', 'false')
})

test('设置窗口：570px 居中弹窗，标签在左控件在右，完成按钮关闭', async ({ page }) => {
  await page.setViewportSize(GUI_VIEWPORT)
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '设置', exact: true }).click()
  const dlg = page.locator('.modal-content.wl-dlg')
  await expect(dlg).toBeVisible()
  expect(Math.round((await dlg.boundingBox())?.width ?? 0)).toBe(570)
  const g = await page.evaluate(() => {
    const r = (el: Element): DOMRect => el.getBoundingClientRect()
    return { labelRight: r(document.querySelector('.wl-dlg label[for="set-lang"]') as Element).right, selectLeft: r(document.querySelector('.wl-dlg #set-lang') as Element).left }
  })
  expect(g.labelRight).toBeLessThanOrEqual(g.selectLeft)
  await page.getByRole('button', { name: '完成', exact: true }).click()
  await expect(dlg).toHaveCount(0)
})
