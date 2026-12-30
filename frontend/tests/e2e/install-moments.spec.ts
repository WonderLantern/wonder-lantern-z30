// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页三个时刻的端到端验证（设计文档 §4.3–4.5）：默认 #mock 是时刻①（卡上无加载记录）；
   构建加载器后进入时刻②；#mock+ran 卡上已有相机运行记录（可直接写入功能）；
   #mock+done 是日常更新的一步直达态；#mock+noloader 让卡上始终读不到加载记录
   （时刻②点「继续」被拦下）。断言只落在用户可见行为上。 */
import { expect, test, type Locator, type Page } from '@playwright/test'

import { openApp } from './helpers'

const vis = (loc: Locator): Locator => loc.filter({ visible: true })
/** 右栏面板里的元素（四个页面常驻挂载，一律收窄到安装页面板内）。 */
const panel = (page: Page, selector: string): Locator => page.locator(`.install .ap ${selector}`)
/** 面板里的主按钮：开始 / 继续 / 仍然继续 / 写入 / 更新 / 生成加载器固件。 */
const mainButton = (page: Page): Locator =>
  vis(page.getByRole('button', { name: /^开始：生成加载器$|^我已在相机里更新，继续$|^仍然继续$|^写入功能$|^更新功能到/ }))

test('时刻①→②：构建加载器后面板进入「安装进度」，列出相机上的三步', async ({ page }) => {
  await openApp(page, '#mock')
  await expect(panel(page, '.wl-ptitle')).toHaveText(/这次会做什么/)
  await mainButton(page).click()
  await expect(panel(page, '.wl-ptitle')).toHaveText(/安装进度/)
  await expect(panel(page, '.wl-vs')).toHaveText([/^加载器已生成$/, /在相机里更新固件/, /^写入功能$/])
  await expect(panel(page, '.wl-callout.amber')).toContainText('相机：设定菜单 › 固件版本 › 更新')
  await expect(mainButton(page)).toHaveText(/我已在相机里更新，继续/)
})

test('时刻②继续：卡上有加载记录但没有相机记录 → 面板内提示，仍然继续后写入并显示安装完成', async ({ page }) => {
  await openApp(page, '#mock')
  await mainButton(page).click()
  await mainButton(page).click()
  await expect(panel(page, '[role="status"]')).toHaveText(/卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。/)
  await expect(mainButton(page)).toHaveText(/仍然继续/)
  await mainButton(page).click()
  await expect(panel(page, '.wl-ok')).toHaveText(/安装完成/)
  await expect(vis(page.getByRole('button', { name: '打开文件夹' }))).toBeEnabled()
})

test('时刻②继续：卡上没有加载记录 → 提示并停留，不发起写入', async ({ page }) => {
  await openApp(page, '#mock+noloader')
  await mainButton(page).click()
  await mainButton(page).click()
  await expect(panel(page, '[role="status"]')).toHaveText(/还没检测到加载器，请先在相机里完成固件更新/)
  await expect(mainButton(page)).toHaveText(/我已在相机里更新，继续/)
  await expect(page.getByRole('button', { name: '仍然继续' })).toHaveCount(0)
  await expect(panel(page, '.wl-ok')).toHaveCount(0)
})

test('#mock+ran：卡上已有相机运行记录，写入功能不弹提示，完成后三步全对勾', async ({ page }) => {
  await openApp(page, '#mock+ran')
  // 先等主按钮就位（boot：版本下载 + 卡检测完成后相位才落 patch-first），
  // 否则面板还是时刻①的三行，单值断言会撞 strict mode violation。
  await expect(vis(page.getByRole('button', { name: '写入功能' }))).toBeEnabled()
  await expect(panel(page, '.wl-vs')).toHaveText(/写入所选功能/)
  await mainButton(page).click()
  await expect(panel(page, '.wl-ok')).toHaveText(/安装完成/)
  await expect(panel(page, '.wl-vs')).toHaveText([/^加载器已生成$/, /^相机固件已更新$/, /已写入 10 项功能/])
  // 面板里只有「安装完成」这一处状态提示，没有任何「没有记录」之类的提醒
  await expect(panel(page, '[role="status"]')).toHaveCount(1)
})

test('#mock+done：日常更新一步直达，主按钮是更新功能', async ({ page }) => {
  await openApp(page, '#mock+done')
  await expect(vis(page.getByRole('button', { name: /更新功能到/ }))).toBeVisible()
  await expect(page.locator('.step.active .step-t')).toHaveText('选择功能')
  await expect(vis(page.getByRole('button', { name: '全部功能（推荐）' }))).toBeVisible()
})

test('窄视口 700×900：摘要面板在步骤之后且无横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 700, height: 900 })
  await openApp(page, '#mock+done')
  const order = await page.evaluate(() => {
    const main = document.querySelector('main.install-main')
    const ap = document.querySelector('.install .ap')
    if (!main || !ap) return false
    // ap.compareDocumentPosition(main) 含 PRECEDING ⇔ main 在 ap 之前
    return !!(ap.compareDocumentPosition(main) & Node.DOCUMENT_POSITION_PRECEDING)
  })
  expect(order).toBe(true)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(700)
})
