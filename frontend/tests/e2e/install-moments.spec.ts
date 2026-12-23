// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 安装页三个时刻的端到端验证（spec §11 任务 12）：默认 #mock 是时刻①
   （卡上无加载记录）；构建加载器后进入时刻②；#mock+ran 直接落在时刻③；
   #mock+done 是相机已更新且卡上带补丁的一步直达态。断言只落在用户可见
   行为上：状态行文案、主按钮名字、确认模态框、功能列表与窄视口布局。 */
import { expect, test } from '@playwright/test'

import { openApp } from './helpers'

const vis = (loc: import('@playwright/test').Locator) => loc.filter({ visible: true })

test('时刻①→②：构建加载器后状态行与主按钮进入等待相机', async ({ page }) => {
  await openApp(page, '#mock')
  const start = vis(page.getByRole('button', { name: '开始：生成加载器' }))
  await expect(start).toBeEnabled()
  await start.click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await expect(page.getByText('固件已生成，相机还没更新')).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '我已在相机里更新，继续' }))).toBeVisible()
})

test('时刻②确认：无加载记录时弹确认，仍然继续后功能列表可见', async ({ page }) => {
  await openApp(page, '#mock')
  const start = vis(page.getByRole('button', { name: '开始：生成加载器' }))
  await expect(start).toBeEnabled()
  await start.click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await vis(page.getByRole('button', { name: '我已在相机里更新，继续' })).click()
  await expect(page.getByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toBeVisible()
  await vis(page.getByRole('button', { name: '仍然继续' })).click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await expect(vis(page.getByText('全部功能'))).toBeVisible()
})

test('时刻③ #mock+ran：已在相机里运行，写入功能不弹确认', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await expect(page.getByText('已在相机里运行')).toBeVisible()
  const go = vis(page.getByRole('button', { name: '写入功能' }))
  await expect(go).toBeEnabled()
  await go.click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await expect(page.getByText('卡上还没有相机的加载记录。如果相机已经更新完成，可以继续。')).toHaveCount(0)
})

test('#mock+done：一步直达功能步骤，主按钮是更新功能', async ({ page }) => {
  await openApp(page, '#mock+done')
  await expect(vis(page.getByRole('button', { name: /更新功能到/ }))).toBeVisible()
  await expect(page.locator('.step.active .step-t')).toHaveText('选择功能')
  await expect(vis(page.getByText('全部功能'))).toBeVisible()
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
