// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import type { Page } from '@playwright/test'

// 迁移对象：仓库里的旧页面。file:// 直开即可运行；#mock 时使用假接口
// （page.html:2156 的注释约定——不带 mock 的真实窗口永不落假数据）。
// 阶段 1 迁移后只换这一个常量为新产物路径或 npm run preview 地址，用例不改。
export const OLD_PAGE_URL = new URL('../../../src/wl_builder/page.html', import.meta.url).href

let openSeq = 0

// #mock 只在脚本求值时读取一次：同文档的纯 hash 变更不会重跑脚本，因此
// openApp 每次都带一次性 query，保证页面是一次全新加载。
export async function openApp(page: Page, hash?: string): Promise<Page> {
  const url = new URL(OLD_PAGE_URL)
  url.searchParams.set('open', String(++openSeq))
  if (hash) url.hash = hash
  await page.goto(url.href)
  return page
}
