// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import type { Page } from '@playwright/test'

// 被测对象：npm run build 产出的单文件新前端。file:// 直开即可运行；
// #mock 时使用假接口（mockApi.ts 的注释约定——不带 mock 的真实窗口永不落假数据）。
// 切换日（2026-12-24）后 src/wl_builder/page.html 就是同一份构建产物；
// e2e 与 CI probe 打 dist 这份，release job 的 cmp 保证两处逐字节一致。
export const PAGE_URL = new URL('../../dist/page.html', import.meta.url).href

let openSeq = 0

// #mock 只在脚本求值时读取一次：同文档的纯 hash 变更不会重跑脚本，因此
// openApp 每次都带一次性 query，保证页面是一次全新加载。
export async function openApp(page: Page, hash?: string): Promise<Page> {
  const url = new URL(PAGE_URL)
  url.searchParams.set('open', String(++openSeq))
  if (hash) url.hash = hash
  await page.goto(url.href)
  return page
}

// 窄窗口断言的两个公共量：横向溢出像素（≤0 = 不溢出）与网格列数。
// 原在 cloud-color.spec.ts 内联，快门声音页窄窗口用例也用到后上提至此。
export const xOver = (page: Page, sel: string): Promise<number> => page.locator(sel).evaluate(el => el.scrollWidth - el.clientWidth)
export const tracks = (page: Page, sel: string): Promise<number> => page.locator(sel).evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
