// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 教程截图（docs/images/gui-tutorial/）：WL_SHOTS=1 才执行，平时整文件跳过。
   每条用例打开对应 #mock 场景，等版本与来源就绪后截图，覆盖同名 PNG。
   12-platforms 记录三平台窗口外观，本机生成不了 mac/linux，保留旧图。 */
import { expect, test, type Page } from '@playwright/test'
import * as path from 'node:path'
import { fileURLToPath } from 'node:url'
import { openApp } from './helpers'

test.skip(process.env.WL_SHOTS !== '1', '教程截图仅在 WL_SHOTS=1 时生成')
test.use({ viewport: { width: 1280, height: 800 } })

const OUT = fileURLToPath(new URL('../../../docs/images/gui-tutorial/', import.meta.url))

// 主按钮五个相位的标签（zh/en），相位由卡上状态决定，不能写死一个。
const MAIN_BTN = /开始：生成加载器|Start: build loader|我已在相机里更新|I've updated on the camera|写入功能|Write features|更新功能到|Update features to|生成加载器固件|Build loader firmware/

function mainButton(page: Page): ReturnType<Page['getByRole']> {
  return page.getByRole('button', { name: MAIN_BTN })
}

function shot(page: Page, name: string, fullPage = false): Promise<Buffer> {
  return page.screenshot({ path: path.join(OUT, `${name}.png`), fullPage })
}

// 版本就绪的稳定标志：徽章出现「· 最新 / · latest」。
async function waitSettled(page: Page): Promise<void> {
  await expect(page.locator('.chip')).toContainText(/· (最新|latest)/, { timeout: 20000 })
}

/** 等默认页就绪：版本就绪且来源校验通过后主按钮才可用。 */
async function waitReady(page: Page): Promise<void> {
  await expect(mainButton(page)).toBeEnabled({ timeout: 20000 })
}

/** 英文截图都从中文界面出发：开设置弹窗切语言（从中文弹窗操作——
 *  切语言后弹窗里的 aria-label 会变成英文）。 */
async function switchToEnglish(page: Page): Promise<void> {
  await page.getByRole('button', { name: '设置', exact: true }).click()
  await page.getByRole('combobox', { name: '语言' }).click()
  await page.getByTestId('set-lang-opt-en').click()
  await page.getByRole('button', { name: '✕' }).click()
}

/** 时刻①：点主按钮构建加载器，等面板进入「安装进度」。 */
async function buildLoader(page: Page): Promise<void> {
  await mainButton(page).click()
  await expect(page.locator('.install .ap .wl-ptitle')).toContainText(/安装进度|Install progress/)
}

test('01-overview：默认安装页', async ({ page }) => {
  await openApp(page, '#mock')
  await waitReady(page)
  await shot(page, '01-overview')
})

test('02-source-ok：固件就绪', async ({ page }) => {
  await openApp(page, '#mock')
  await waitReady(page)
  await shot(page, '02-source-ok')
})

test('03-source-bad：固件校验失败', async ({ page }) => {
  await openApp(page, '#mock+badsrc')
  await expect(page.getByRole('button', { name: /尼康官网|Nikon's website/ })).toBeVisible({ timeout: 20000 })
  await waitSettled(page)
  await shot(page, '03-source-bad')
})

test('04-loader：加载器构建完成', async ({ page }) => {
  await openApp(page, '#mock')
  await waitReady(page)
  await buildLoader(page)
  await shot(page, '04-loader')
})

test('05-loader-done：时刻②整页', async ({ page }) => {
  await openApp(page, '#mock')
  await waitReady(page)
  await buildLoader(page)
  await expect(page.locator('.install .ap .wl-vs.cur')).toContainText(/在相机里更新固件|Update the firmware in the camera/)
  await shot(page, '05-loader-done', true)
})

test('06-patch-full：全部功能', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await waitReady(page)
  await shot(page, '06-patch-full')
})

test('07-patch-custom：自定义展开', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await waitReady(page)
  await page.getByRole('button', { name: '自定义', exact: true }).click()
  await shot(page, '07-patch-custom')
})

test('08-patch-done：写入完成', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await waitReady(page)
  await mainButton(page).click()
  await expect(page.locator('.install .ap .wl-ok')).toContainText(/安装完成|Install complete/)
  await shot(page, '08-patch-done')
})

test('09-patch-for-folder：本地文件夹', async ({ page }) => {
  await openApp(page, '#mock')
  await waitReady(page)
  await page.getByTestId('build-folder-tile').click()
  await expect(page.getByTestId('build-folder-browse')).toBeVisible()
  await shot(page, '09-patch-for-folder')
})

test('10-light-en：英文浅色主题', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '设置', exact: true }).click()
  await page.getByRole('combobox', { name: '主题' }).click()
  await page.getByTestId('set-theme-opt-light').click()
  await page.getByRole('combobox', { name: '语言' }).click()
  await page.getByTestId('set-lang-opt-en').click()
  await page.getByRole('button', { name: '✕' }).click()
  await waitReady(page)
  await shot(page, '10-light-en')
})

test('11-workflow：整页', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await waitReady(page)
  await shot(page, '11-workflow', true)
})

// —— 英文版（与中文一一对应；截图名带 .en）——

test('01-overview.en：默认安装页', async ({ page }) => {
  await openApp(page, '#mock')
  await switchToEnglish(page)
  await waitReady(page)
  await shot(page, '01-overview.en')
})

test('02-source-ok.en：固件就绪', async ({ page }) => {
  await openApp(page, '#mock')
  await switchToEnglish(page)
  await waitReady(page)
  await shot(page, '02-source-ok.en')
})

test('03-source-bad.en：固件校验失败', async ({ page }) => {
  await openApp(page, '#mock+badsrc')
  await switchToEnglish(page)
  await expect(page.getByRole('button', { name: /Nikon's website/ })).toBeVisible({ timeout: 20000 })
  await waitSettled(page)
  await shot(page, '03-source-bad.en')
})

test('04-loader.en：加载器构建完成', async ({ page }) => {
  await openApp(page, '#mock')
  await switchToEnglish(page)
  await waitReady(page)
  await buildLoader(page)
  await shot(page, '04-loader.en')
})

test('05-loader-done.en：时刻②整页', async ({ page }) => {
  await openApp(page, '#mock')
  await switchToEnglish(page)
  await waitReady(page)
  await buildLoader(page)
  await expect(page.locator('.install .ap .wl-vs.cur')).toContainText('Update the firmware in the camera')
  await shot(page, '05-loader-done.en', true)
})

test('06-patch-full.en：全部功能', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await switchToEnglish(page)
  await waitReady(page)
  await shot(page, '06-patch-full.en')
})

test('07-patch-custom.en：自定义展开', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await switchToEnglish(page)
  await waitReady(page)
  await page.getByRole('button', { name: 'Customize', exact: true }).click()
  await shot(page, '07-patch-custom.en')
})

test('08-patch-done.en：写入完成', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await switchToEnglish(page)
  await waitReady(page)
  await mainButton(page).click()
  await expect(page.locator('.install .ap .wl-ok')).toContainText('Install complete')
  await shot(page, '08-patch-done.en')
})

test('09-patch-for-folder.en：本地文件夹', async ({ page }) => {
  await openApp(page, '#mock')
  await switchToEnglish(page)
  await waitReady(page)
  await page.getByTestId('build-folder-tile').click()
  await expect(page.getByTestId('build-folder-browse')).toBeVisible()
  await shot(page, '09-patch-for-folder.en')
})

test('11-workflow.en：整页', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await switchToEnglish(page)
  await waitReady(page)
  await shot(page, '11-workflow.en', true)
})
