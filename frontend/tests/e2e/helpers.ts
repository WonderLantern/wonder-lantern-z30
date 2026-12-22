// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import type { Page } from '@playwright/test'

// 被测对象：npm run build 产出的单文件新前端。file:// 直开即可运行；
// #mock 时使用假接口（mockApi.ts 的注释约定——不带 mock 的真实窗口永不落假数据）。
// 任务 14 产物替换后，dist/page.html 与 src/wl_builder/page.html 逐字节一致。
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
