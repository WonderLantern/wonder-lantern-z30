// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test, type Locator, type Page } from '@playwright/test'

import { openApp, tracks, xOver } from './helpers'

const GUI_VIEWPORT = { width: 1084, height: 761 } as const
const GUI_MIN_VIEWPORT = { width: 804, height: 561 } as const

/** 打开云创色彩页并等内置配方网格出现（视口参数显式标宽类型，别被字面量类型卡住）。 */
async function openNp3(page: Page, hash: string, viewport: { width: number; height: number } = GUI_VIEWPORT): Promise<void> {
  await page.setViewportSize(viewport)
  await openApp(page, hash)
  await page.getByRole('tab', { name: '云创色彩' }).click()
  await expect(page.locator('.np3-tile').first()).toBeVisible()
}

const cell = (page: Page, n: number): Locator => page.locator('.np3-ss-cell').nth(n - 1)
const tileOf = (page: Page, name: string): Locator => page.locator('.np3-tile', { hasText: name })
const writeBtn = (page: Page): Locator => page.getByRole('button', { name: /^写入/ })
const foot = (page: Page): Locator => page.locator('.np3-foot span').first()

test('① 选内置配方 → B01 新写入 → 写入成功 → 卡上已有', async ({ page }) => {
  await openNp3(page, '#mock')
  await tileOf(page, '暖琥珀').click()
  await expect(page.locator('.np3-ss-cell.new')).toHaveCount(1)
  await expect(cell(page, 1).locator('.np3-ss-stt')).toHaveText('新写入')
  // 黄格显示写进相机的配方名：写入前后格子的名字不变
  await expect(cell(page, 1).locator('.np3-ss-name')).toHaveText('Warm Amber')
  await expect(foot(page)).toHaveText('已选 1 / 16 → 写入 B01')
  await writeBtn(page).click()
  await expect(page.getByText('已写入 1 个云创色彩预设')).toBeVisible()
  await expect(cell(page, 1)).toHaveClass(/has/)
  await expect(cell(page, 1).locator('.np3-ss-stt')).toHaveText('卡上已有')
  await expect(cell(page, 1).locator('.np3-ss-name')).toHaveText('Warm Amber')
  await expect(page.locator('.np3-ss-cell.new')).toHaveCount(0)
})

test('② 拖拽 = 插入挤占顺延，成功后自动补位取消，整理压实', async ({ page }) => {
  await openNp3(page, '#mock')
  await tileOf(page, '暖琥珀').click()
  await tileOf(page, '电影青橙').click()
  await expect(page.locator('.np3-ss-cell.new .np3-ss-num')).toHaveText(['01', '02'])
  await page.locator('.np3-ss-cell.new').nth(0).dragTo(page.locator('.np3-ss-cell.new').nth(1))
  await expect(page.locator('.np3-ss-cell.new .np3-ss-num')).toHaveText(['02', '03'])
  // 拖拽项落到目标格、原占者顺延（Task 8 单测钉住的语义：B01 拖到 B03 → 黑白顺延 B04）
  await expect(page.locator('.np3-ss-cell.new .np3-ss-name')).toHaveText(['Warm Amber', 'Cine Teal'])
  await expect(page.locator('.np3-ss-cap input[type=checkbox]')).not.toBeChecked()
  await page.getByRole('button', { name: '整理' }).click()
  await expect(page.locator('.np3-ss-cell.new .np3-ss-num')).toHaveText(['01', '02'])
})

test('③ 卡上已有格删除：× → 确认弹窗 → 空槽；队列不受影响', async ({ page }) => {
  await openNp3(page, '#mock+np3fill')
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(2)
  // np3fill 的 B01/B02 恰是暖琥珀/电影青橙：列表已写入徽标上线后这两个不可再入队，改走未写入的清透肤色（断言语义不变）
  await tileOf(page, '清透肤色').click()
  await expect(foot(page)).toHaveText('已选 1 / 16 → 写入 B03')
  await cell(page, 1).getByRole('button', { name: /^删除 B01/ }).click()
  const dlg = page.locator('.modal-content')
  await expect(dlg).toBeVisible()
  await expect(dlg.locator('.modal-title')).toHaveText('删除云创色彩？')
  await expect(dlg.locator('.del-body')).toHaveText('将从存储卡删除B01「Warm Amber」。')
  await expect(dlg.getByRole('button', { name: '取消' })).toBeFocused()
  expect(await xOver(page, '.modal-content')).toBeLessThanOrEqual(0)
  await page.keyboard.press('Escape')
  await expect(dlg).toHaveCount(0)
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(2)
  await cell(page, 1).getByRole('button', { name: /^删除 B01/ }).click()
  await dlg.getByRole('button', { name: '删除', exact: true }).click()
  await expect(cell(page, 1)).toHaveClass(/empty/)
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(1)
  await expect(page.locator('.np3-ss-delnote')).toHaveText('已删除 B01「Warm Amber」')
  // 删除翻动了卡内容签名，但队列不该被清
  await expect(foot(page)).toHaveText('已选 1 / 16 → 写入 B03')
})

test('④ 互斥说明：云创色彩页与照片 LUT 页各显示一次', async ({ page }) => {
  const SENTENCE = '照片 LUT 和云创色彩在相机里只能开一个。'
  await openNp3(page, '#mock')
  await expect(page.locator('.np3-ss-cap .np3-ss-note')).toHaveText(SENTENCE)
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.ss-cap .ss-note')).toHaveText(SENTENCE)
})

test('⑤ 换目标 → 队列清空', async ({ page }) => {
  await openNp3(page, '#mock')
  await tileOf(page, '暖琥珀').click()
  await tileOf(page, '电影青橙').click()
  await expect(foot(page)).toHaveText('已选 2 / 16 → 写入 B01–02')
  await page.getByTestId('np3-drive-select').click()
  await page.getByTestId('np3-drive-opt-custom').click()
  await expect(foot(page)).toHaveText('点击配方选入槽位 · 右键点击预览')
  await expect(writeBtn(page)).toBeDisabled()
})

test('两栏等高、写入卡通栏、默认窗口一屏放下、无横向溢出（内置与我的 .NP3 两个页签）', async ({ page }) => {
  await openNp3(page, '#mock+np3files')
  const geometry = (): Promise<{ pickH: number; pvH: number; pvBottom: number; targetTop: number; pageYOver: number; rackBottom: number; vh: number }> =>
    page.evaluate(() => {
      const box = (sel: string) => (document.querySelector(sel) as HTMLElement).getBoundingClientRect()
      return {
        pickH: box('.panel.np3-pick').height,
        pvH: box('.panel.np3-pv').height,
        pvBottom: box('.panel.np3-pv').bottom,
        targetTop: box('.np3-page > .np3-target').top,
        pageYOver: document.documentElement.scrollHeight - window.innerHeight,
        rackBottom: box('.np3-ss-rack').bottom,
        vh: window.innerHeight,
      }
    })
  const check = async (extra: string[]): Promise<void> => {
    const g = await geometry()
    expect(Math.abs(g.pickH - g.pvH)).toBeLessThanOrEqual(1)
    expect(g.targetTop).toBeGreaterThanOrEqual(g.pvBottom)
    expect(g.pageYOver).toBeLessThanOrEqual(0)
    expect(g.vh - g.rackBottom).toBeGreaterThanOrEqual(8)
    for (const sel of ['.np3-page', '.np3-cols', '.panel.np3-pick', '.np3-scroll', '.panel.np3-pv', ...extra]) {
      expect(await xOver(page, sel), sel).toBeLessThanOrEqual(0)
    }
  }
  await check([])
  await page.getByRole('tab', { name: '我的 .NP3' }).click()
  await page.getByRole('button', { name: '选择 .NP3 文件…' }).click()
  await expect(page.locator('.np3-fcard canvas')).toHaveCount(3)
  await check(['.np3-fgrid'])
})

test('槽位架 2 行 × 8 与三态皮肤；预览卡没有强度行', async ({ page }) => {
  await openNp3(page, '#mock+np3fill')
  expect(await tracks(page, '.np3-ss-rack')).toBe(8)
  expect(await page.locator('.np3-ss-cell').evaluateAll(els => new Set(els.map(c => Math.round(c.getBoundingClientRect().y))).size)).toBe(2)
  await expect(cell(page, 1).locator('.np3-ss-stt')).toHaveText('卡上已有')
  // 列表已写入瓦片：右上角「已写入」tag + 同色绿描边（np3fill 已把暖琥珀写上卡）
  await expect(tileOf(page, '暖琥珀').locator('.np3-wtag')).toHaveText('已写入')
  await expect(tileOf(page, '暖琥珀')).toHaveClass(/written/)
  await expect(tileOf(page, '暖琥珀').locator('.np3-th')).toHaveCSS('border-color', 'rgb(103, 194, 58)')
  await expect(cell(page, 4).locator('.np3-ss-th')).toHaveCSS('border-style', 'dashed')
  // 同上：np3fill 已把暖琥珀写上卡，入队断言改走未写入的清透肤色
  await tileOf(page, '清透肤色').click()
  await expect(cell(page, 3)).toHaveClass(/new/)
  await expect(cell(page, 3).locator('.np3-ss-stt')).toHaveCSS('background-color', 'rgb(245, 184, 61)')
  await expect(cell(page, 3).locator('canvas')).toHaveCount(1)
  await expect(page.locator('.panel.np3-pv .cmp')).toBeVisible()
  await expect(page.locator('.panel.np3-pv .pv-srow')).toHaveCount(0)
})

test('我的 .NP3 页签：选文件即入队，卡片带缩略图 / 角标 / 名称输入框；点卡片移出', async ({ page }) => {
  await openNp3(page, '#mock+np3files')
  await page.getByRole('tab', { name: '我的 .NP3' }).click()
  await expect(page.getByText('还没有 .NP3 文件')).toBeVisible()
  await page.getByRole('button', { name: '选择 .NP3 文件…' }).click()
  await expect(page.locator('.np3-fcard')).toHaveCount(3)
  await expect(page.locator('.np3-fcard canvas')).toHaveCount(3)
  await expect(page.locator('.np3-fcard .np3-badge')).toHaveText(['01', '02', '03'])
  await expect(page.locator('.np3-fcard input')).toHaveCount(3)
  await expect(foot(page)).toHaveText('已选 3 / 16 → 写入 B01–03')
  await page.locator('.np3-tile', { hasText: 'Cinematic_Teal.NP3' }).click()
  await expect(page.locator('.np3-fcard .np3-badge')).toHaveText(['01', '02'])
  await expect(foot(page)).toHaveText('已选 2 / 16 → 写入 B01–02')
})

test('最小窗口（视口 804×561）：单栏、无横向溢出、槽位架仍 2×8', async ({ page }) => {
  await openNp3(page, '#mock+np3files', GUI_MIN_VIEWPORT)
  expect(await tracks(page, '.np3-cols')).toBe(1)
  await page.getByRole('tab', { name: '我的 .NP3' }).click()
  await page.getByRole('button', { name: '选择 .NP3 文件…' }).click()
  await expect(page.locator('.np3-fcard')).toHaveCount(3)
  for (const sel of ['html', '.np3-page', '.panel.np3-pick', '.np3-scroll', '.np3-fgrid', '.panel.np3-pv']) {
    expect(await xOver(page, sel), sel).toBeLessThanOrEqual(0)
  }
  expect(await tracks(page, '.np3-ss-rack')).toBe(8)
  expect(await page.locator('.np3-ss-cell').evaluateAll(els => new Set(els.map(c => Math.round(c.getBoundingClientRect().y))).size)).toBe(2)
})

test('放大弹窗：无强度行，方向键在配方间翻看', async ({ page }) => {
  await openNp3(page, '#mock')
  await tileOf(page, '暖琥珀').click()
  await page.locator('.panel.np3-pv').getByRole('button', { name: '放大' }).click()
  const modal = page.locator('.modal-content')
  await expect(modal).toBeVisible()
  await expect(modal.locator('.pv-srow')).toHaveCount(0)
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.modal-title')).toContainText('电影青橙')
})

test('⑥ 勾「以后删除不再确认」：下次点 × 直接删；设置里的「删除前先确认」能改回', async ({ page }) => {
  await openNp3(page, '#mock+np3fill')
  await cell(page, 1).getByRole('button', { name: /^删除 B01/ }).click()
  const dlg = page.locator('.modal-content')
  await dlg.getByRole('checkbox').check()
  await dlg.getByRole('button', { name: '删除', exact: true }).click()
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(1)
  await cell(page, 2).getByRole('button', { name: /^删除 B02/ }).click()
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(0)
  await expect(page.locator('.modal-content')).toHaveCount(0)
  await page.getByRole('button', { name: '设置', exact: true }).click()
  const sw = page.getByRole('switch', { name: '删除前先确认' })
  await expect(sw).not.toBeChecked()
  await sw.click()
  await expect(sw).toBeChecked()
  await page.getByRole('button', { name: '完成', exact: true }).click()
})

test('⑦ 卡上已有格拖到卡上已有格 = 互换，回执即时', async ({ page }) => {
  await openNp3(page, '#mock+np3fill')
  await expect(page.locator('.np3-ss-cell.has')).toHaveCount(2)
  await page.locator('.np3-ss-cell.has').first().dragTo(page.locator('.np3-ss-cell.has').nth(1))
  await expect(cell(page, 1)).toHaveAttribute('aria-label', 'B01 · 卡上已有：Cine Teal')
  await expect(page.locator('.np3-ss-delnote')).toHaveText('已互换 B01「Warm Amber」和 B02「Cine Teal」')
})
