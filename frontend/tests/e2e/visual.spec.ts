// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 视觉门禁：在真实浏览器里量原型（lut-layout-v2 的两栏布局 + slot-assignment 的
// 2×8 槽位架）的关键几何与计算样式。行为测试量不出视觉层——一轮目检的教训：
// 类名/文案断言全绿时，页面仍可能被无尺寸约束的画布撑破、两卡不等高、搜索框挤进
// 网格。所以这里逐条量真实几何（溢出、等高、帧比例、滚动条、渐隐、行列数）。
// 页面数据走 #mock 假接口，被测对象是构建产物（helpers.ts）。
import { expect, test, type Locator, type Page } from '@playwright/test'

import { openApp } from './helpers'

const vis = (page: Page, loc: Locator): Locator => loc.filter({ visible: true })

/** 默认视口 = 实测的真机网页可视区：pywebview 的 1100×800 是窗口外框，扣掉标题栏后
    网页只有 1084×761（DPI 缩放 1.0 实测）。按外框尺寸当视口来排版，真机会多出 39px
    放不下；此前所有视觉用例都按 1100×800 跑，所以量不出这个问题。 */
const GUI_VIEWPORT = { width: 1084, height: 761 } as const
/** 最小窗口 820×600（外框）同理 → 视口 804×561。 */
const GUI_MIN_VIEWPORT = { width: 804, height: 561 } as const

/** 打开 LUT 页并等缩略图网格出现。 */
async function openLut(page: Page, hash: string, viewport = GUI_VIEWPORT): Promise<void> {
  const { width, height } = viewport
  await page.setViewportSize({ width, height })
  await openApp(page, hash)
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile').first()).toBeVisible()
}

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

test('两栏三轨（中缝 12px 拖把轨）：左宽右自适应轨（384–552），选 LUT 卡与预览卡等高，缩略图区吃满预览卡的高度', async ({ page }) => {
  await openLut(page, '#mock')
  const cols = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' '))
  expect(cols).toHaveLength(3)
  const dragRail = Math.round(parseFloat(cols[1] ?? ''))
  expect(dragRail).toBe(12)
  const rail = Math.round(parseFloat(cols[2] ?? ''))
  // 默认窗（1084 视口）：40% ≈ 421px，比原型定值 366px 宽（目检反馈：预览偏窄）
  expect(rail).toBeGreaterThanOrEqual(384)
  expect(rail).toBeLessThanOrEqual(552)
  const g = await page.evaluate(() => {
    const box = (sel: string) => {
      const b = (document.querySelector(sel) as HTMLElement).getBoundingClientRect()
      return { x: b.x, y: b.y, w: b.width, h: b.height, bottom: b.bottom }
    }
    return {
      pick: box('.panel.lut-pick'),
      pv: box('.panel.pv'),
      wrap: box('.lut-scrollwrap'),
      foot: box('.lut-foot'),
      target: box('.lut-page > .lut-target'),
    }
  })
  // 等高：同一行顶、同一行底（原型 .wl-split 网格默认 stretch）
  expect(Math.abs(g.pick.y - g.pv.y)).toBeLessThanOrEqual(1)
  expect(Math.abs(g.pick.h - g.pv.h)).toBeLessThanOrEqual(1)
  // 左卡比右卡宽（原型 542 : 366 的比例方向；新轨下 ≈619:421 ≈ 1.47），不是被挤窄的一条
  expect(g.pick.w / g.pv.w).toBeGreaterThan(1.4)
  expect(g.pick.w / g.pv.w).toBeLessThan(1.75)
  // 高度跟随窗口：两卡吃掉页面剩余高度（flex:1 0 auto），不是只包住自身内容
  expect(g.pick.h).toBeGreaterThanOrEqual(360)
  // 缩略图区填满头行与脚注之间的全部高度，不是只包住一两行内容
  expect(g.wrap.h).toBeGreaterThanOrEqual(250)
  expect(g.wrap.bottom).toBeLessThanOrEqual(g.foot.y + 0.5)
  // 写入卡在两栏下方、通栏
  expect(g.target.y).toBeGreaterThanOrEqual(g.pv.bottom)
  expect(g.target.w).toBeCloseTo(g.pick.w + g.pv.w + 12, 0)
})

test('整页无横向溢出：预览画布收在卡片内，缩略图区不出现横向滚动条', async ({ page }) => {
  await openLut(page, '#mock')
  // 点一个预设 → 焦点落格、网格取回 → 对比滑条（双画布）出现，这是画布撑破卡片的高发态
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.locator('.panel.pv .cmp')).toBeVisible()
  const m = await page.evaluate(() => {
    const over = (sel: string): number => {
      const el = document.querySelector(sel) as HTMLElement | null
      return el ? el.scrollWidth - el.clientWidth : Number.NaN
    }
    return {
      doc: document.documentElement.scrollWidth - window.innerWidth,
      page: over('.lut-page'),
      cols: over('.lut-cols'),
      pick: over('.panel.lut-pick'),
      scroll: over('.lut-scroll'),
      pv: over('.panel.pv'),
      cmp: over('.panel.pv .cmp'),
    }
  })
  for (const [name, value] of Object.entries(m)) expect(value, name).toBeLessThanOrEqual(0)
})

test('预览帧：3:2 位图等比收纳在帧内，帧收在卡片的居中区里', async ({ page }) => {
  await openLut(page, '#mock')
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.locator('.panel.pv .cmp')).toBeVisible()
  const g = await page.evaluate(() => {
    const frame = document.querySelector('.panel.pv .cmp, .panel.pv .pv-frame') as HTMLElement
    const f = frame.getBoundingClientRect()
    const card = (document.querySelector('.panel.pv') as HTMLElement).getBoundingClientRect()
    const cwrap = (document.querySelector('.panel.pv .pv-cwrap') as HTMLElement).getBoundingClientRect()
    const inside = (b: DOMRect): boolean =>
      b.left >= f.left - 0.5 && b.right <= f.right + 0.5 && b.top >= f.top - 0.5 && b.bottom <= f.bottom + 0.5
    return {
      ratio: f.width / f.height,
      canvases: [...frame.querySelectorAll('canvas')].map(c => ({ inside: inside(c.getBoundingClientRect()), w: c.getBoundingClientRect().width })),
      frameInsideCard: f.left >= card.left && f.right <= card.right,
      // 帧在居中区里：上下（或左右）留白均匀，位图不变形
      frameInCwrap: f.top >= cwrap.top - 0.5 && f.bottom <= cwrap.bottom + 0.5,
      cwrapH: cwrap.height,
      tags: [...frame.querySelectorAll('.cmp-tag')].map(el => ({ text: el.textContent, inside: inside(el.getBoundingClientRect()) })),
    }
  })
  // 帧不再是定值 3:2——高度跟随窗口后帧高由剩余空间决定：只能被高度封顶变宽
  //（默认窗 ~1.63），永远不会窄于 3:2；位图始终由 object-fit 等比收纳
  expect(g.ratio).toBeGreaterThanOrEqual(1.49)
  expect(g.frameInsideCard).toBe(true)
  expect(g.frameInCwrap).toBe(true)
  expect(g.cwrapH).toBeGreaterThanOrEqual(200)
  // 左右两层画布都铺满整个帧（不是位图固有尺寸）
  expect(g.canvases).toHaveLength(2)
  for (const c of g.canvases) {
    expect(c.inside).toBe(true)
    expect(c.w).toBeGreaterThan(300)
  }
  // 原片 / 效果名角标在帧内（目检三轮：左 = 效果名、右 = 原图）
  expect(g.tags.map(t => t.text)).toEqual(['电影质感', '原图'])
  for (const tg of g.tags) expect(tg.inside).toBe(true)
})

test('窗口拉高后两卡跟着扩高，写入卡贴住窗口底部', async ({ page }) => {
  await openLut(page, '#mock')
  const h761 = await page.locator('.lut-cols').evaluate(el => el.getBoundingClientRect().height)
  await page.setViewportSize({ width: 1084, height: 900 })
  const g = await page.evaluate(() => {
    const h = (sel: string) => (document.querySelector(sel) as HTMLElement).getBoundingClientRect().height
    const b = (sel: string) => (document.querySelector(sel) as HTMLElement).getBoundingClientRect().bottom
    return { cols: h('.lut-cols'), pick: h('.panel.lut-pick'), pv: h('.panel.pv'), targetBottom: b('.lut-target') }
  })
  // 高度跟随窗口：从 761 拉到 900，两卡显著扩高（不是只包住自身内容）
  expect(g.cols).toBeGreaterThan(h761 + 100)
  expect(g.pick).toBeGreaterThanOrEqual(450)
  expect(g.pv).toBeGreaterThanOrEqual(450)
  // 死空间收口：写入卡底距窗口底 ≤ 20px
  expect(900 - g.targetBottom).toBeLessThanOrEqual(20)
})

test('卡片头行：切换按钮带轨道底，搜索框在头行右端而不在缩略图网格里', async ({ page }) => {
  await openLut(page, '#mock')
  const g = await page.evaluate(() => {
    const head = document.querySelector('.panel.lut-pick > .lut-ch') as HTMLElement
    const h = head.getBoundingClientRect()
    const seg = document.querySelector('.panel.lut-pick .seg-row') as HTMLElement
    const search = document.querySelector('[data-testid="lut-search"]') as HTMLElement
    const b = search.getBoundingClientRect()
    const card = (document.querySelector('.panel.lut-pick') as HTMLElement).getBoundingClientRect()
    const cs = (el: Element): CSSStyleDeclaration => getComputedStyle(el)
    return {
      title: head.querySelector('b')?.textContent,
      titleSize: cs(head.querySelector('b') as Element).fontSize,
      segBg: cs(seg).backgroundColor,
      thumbBg: cs(document.querySelector('.panel.lut-pick .seg-thumb') as Element).backgroundColor,
      offBg: cs(document.querySelector('.panel.lut-pick .seg:not(.on)') as Element).backgroundColor,
      inHead: head.contains(search),
      inScroll: !!document.querySelector('.lut-scroll input'),
      sameRow: b.top >= h.top - 1 && b.bottom <= h.bottom + 1,
      searchW: b.width,
      rightGap: card.right - b.right,
      headBottom: h.bottom,
      gridTop: (document.querySelector('.lut-scrollwrap') as HTMLElement).getBoundingClientRect().top,
    }
  })
  expect(g.title).toBe('选 LUT')
  expect(g.titleSize).toBe('14px')
  // 原型 .wl-seg：轨道底；选中段浮起为卡片底色——底色画在滑块层（.seg-thumb），
  // 切档时滑动，按钮自身透明
  expect(g.segBg).toBe('rgb(245, 245, 247)')
  expect(g.thumbBg).toBe('rgb(250, 250, 250)')
  expect(g.offBg).toBe('rgba(0, 0, 0, 0)')
  expect(g.inHead).toBe(true)
  expect(g.inScroll).toBe(false)
  expect(g.sameRow).toBe(true)
  expect(g.searchW).toBeGreaterThanOrEqual(120)
  expect(g.rightGap).toBeLessThanOrEqual(16)
  // 搜索框不与切换按钮贴在一起：搜索框左缘在切换按钮右缘 + 间距之后
  const gap = await page.evaluate(() => {
    const seg = document.querySelector('.panel.lut-pick .seg-row') as HTMLElement
    const s = document.querySelector('[data-testid="lut-search"]') as HTMLElement
    return s.getBoundingClientRect().left - seg.getBoundingClientRect().right
  })
  expect(gap).toBeGreaterThanOrEqual(8)
})

test('缩略图区：无滚动条；内容放不下时底部渐隐提示，滚到底渐隐消失', async ({ page }) => {
  // #mock+overflow：20 个预设，缩略图区放不下
  await openLut(page, '#mock+overflow')
  const g = await page.evaluate(() => {
    const sc = document.querySelector('.lut-scroll') as HTMLElement
    const fadeB = document.querySelector('.lut-fade.b') as HTMLElement
    const fadeT = document.querySelector('.lut-fade.t') as HTMLElement
    const tilesInside = [...document.querySelectorAll('.lut-tile')].every(t => {
      const tb = t.getBoundingClientRect()
      const th = (t.querySelector('.lut-th') as HTMLElement).getBoundingClientRect()
      return th.left >= tb.left - 0.5 && th.right <= tb.right + 0.5
    })
    return {
      gutter: sc.offsetWidth - sc.clientWidth,
      xOver: sc.scrollWidth - sc.clientWidth,
      yOver: sc.scrollHeight - sc.clientHeight,
      fadeB: getComputedStyle(fadeB).opacity,
      fadeT: getComputedStyle(fadeT).opacity,
      fadePE: getComputedStyle(fadeB).pointerEvents,
      tilesInside,
    }
  })
  // 竖向滚动条不占位（隐藏），横向零溢出，每格缩略图收在自己的瓦片里
  expect(g.gutter).toBe(0)
  expect(g.xOver).toBeLessThanOrEqual(0)
  expect(g.tilesInside).toBe(true)
  expect(g.fadePE).toBe('none')
  // 目检五轮：渐隐层随滚动容器一起外扩 -2px（无衔接缝）、28px 高、透明度过渡柔和
  const fg = await page.evaluate(() => {
    const f = document.querySelector('.lut-fade.b') as HTMLElement
    const r = f.getBoundingClientRect()
    const w = (document.querySelector('.lut-scrollwrap') as HTMLElement).getBoundingClientRect()
    const c = getComputedStyle(f)
    return {
      h: r.height,
      leftOutside: r.left <= w.left - 1.5,
      rightOutside: r.right >= w.right + 1.5,
      bottomBeyond: r.bottom >= w.bottom + 1.5,
      trProp: c.transitionProperty,
      trDur: c.transitionDuration,
    }
  })
  expect(Math.abs(fg.h - 28)).toBeLessThanOrEqual(1)
  expect(fg.leftOutside).toBe(true)
  expect(fg.rightOutside).toBe(true)
  expect(fg.bottomBeyond).toBe(true)
  // 过渡契约（0.18s 柔和渐隐）只在正常模式下成立；e2e 默认 reduced-motion，
  // 全局兜底把 transition 关掉，computed 合法地变成 none
  if (!(await page.evaluate(() => matchMedia('(prefers-reduced-motion: reduce)').matches))) {
    expect(fg.trProp).toBe('opacity')
    expect(fg.trDur).toBe('0.18s')
  }
  // 内容确实放不下 → 底部渐隐出现（.18s 过渡，轮询等稳态）、顶部不渐隐
  expect(g.yOver).toBeGreaterThan(0)
  await expect.poll(() => page.locator('.lut-fade.b').evaluate(el => getComputedStyle(el).opacity)).toBe('1')
  expect(g.fadeT).toBe('0')
  // 滚到底：底部渐隐消失，顶部渐隐出现
  await page.locator('.lut-scroll').evaluate(el => {
    el.scrollTop = el.scrollHeight
  })
  await expect.poll(() => page.locator('.lut-fade.b').evaluate(el => getComputedStyle(el).opacity)).toBe('0')
  await expect.poll(() => page.locator('.lut-fade.t').evaluate(el => getComputedStyle(el).opacity)).toBe('1')
})

test('内容放得下时两侧都不渐隐', async ({ page }) => {
  // #mock：2 个预设，一行就放完
  await openLut(page, '#mock')
  const g = await page.evaluate(() => ({
    yOver: (document.querySelector('.lut-scroll') as HTMLElement).scrollHeight
      - (document.querySelector('.lut-scroll') as HTMLElement).clientHeight,
    fadeB: getComputedStyle(document.querySelector('.lut-fade.b') as Element).opacity,
    fadeT: getComputedStyle(document.querySelector('.lut-fade.t') as Element).opacity,
  }))
  expect(g.yOver).toBeLessThanOrEqual(0)
  expect(g.fadeB).toBe('0')
  expect(g.fadeT).toBe('0')
})

test('默认窗口（视口 1084×761）：选 LUT 卡、预览卡、写入卡与槽位架一屏放下，不出滚动条', async ({ page }) => {
  await openLut(page, '#mock')
  const g = await page.evaluate(() => ({
    yOver: document.documentElement.scrollHeight - window.innerHeight,
    rackBottom: (document.querySelector('.ss-rack') as HTMLElement).getBoundingClientRect().bottom,
    vh: window.innerHeight,
  }))
  expect(g.yOver).toBeLessThanOrEqual(0)
  expect(g.rackBottom).toBeLessThanOrEqual(g.vh)
  // 留一点余量：说明行换字体或换语言时可能多折一行
  expect(g.vh - g.rackBottom).toBeGreaterThanOrEqual(8)
})

test('槽位架 2 行 × 8：16 格，前 8 格同一行，第 9 格回到行首', async ({ page }) => {
  await openLut(page, '#mock')
  const tracks = await page.locator('.ss-rack').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(8)
  const cells = await page.locator('.ss-cell').evaluateAll(els => els.map(c => {
    const b = c.getBoundingClientRect()
    return [b.x, b.y, b.width, b.height]
  }))
  expect(cells).toHaveLength(16)
  const rowTop = (i: number): number => cells[i][1]
  for (let i = 1; i < 8; i++) expect(Math.abs(rowTop(i) - rowTop(0))).toBeLessThanOrEqual(0.5)
  expect(rowTop(8)).toBeGreaterThan(rowTop(0) + 40)
  for (let i = 9; i < 16; i++) expect(Math.abs(rowTop(i) - rowTop(8))).toBeLessThanOrEqual(0.5)
  // 第二行与第一行左对齐、各列同宽
  expect(Math.abs(cells[8][0] - cells[0][0])).toBeLessThanOrEqual(0.5)
  for (let i = 0; i < 8; i++) expect(Math.abs(cells[i + 8][2] - cells[i][2])).toBeLessThanOrEqual(0.5)
  // 格子够大：放得下槽位号 + 状态标签 + 名称（原型每格 100×67 缩略图）
  expect(cells[0][2]).toBeGreaterThanOrEqual(100)
})

test('槽位架三种状态：空槽位虚线、卡上已有灰标、本次写入黄环 + 名称 + 缩略图', async ({ page }) => {
  await openLut(page, '#mock+ran')
  // 卡上槽 1 已有（Film），其余 15 格空
  const cell = (n: number): Locator => page.locator('.ss-cell').nth(n - 1)
  await expect(cell(1)).toHaveClass(/has/)
  await expect(cell(1).locator('.ss-stt')).toHaveText('卡上已有')
  await expect(cell(1).locator('.ss-name')).toHaveText('Film')
  await expect(cell(1).locator('.ss-num')).toHaveText('01')
  await expect(cell(2)).toHaveClass(/empty/)
  await expect(cell(2).locator('.ss-name')).toHaveText('空槽位')
  const emptyBorder = await cell(2).locator('.ss-th').evaluate(el => getComputedStyle(el).borderStyle)
  expect(emptyBorder).toBe('dashed')
  // 点电影质感：自动从 LUT02 起 → 该格本次写入
  await page.getByRole('button', { name: '电影质感' }).click()
  const fresh = page.locator('.ss-cell.new')
  await expect(fresh).toHaveCount(1)
  await expect(cell(2)).toHaveClass(/new/)
  await expect(cell(2).locator('.ss-stt')).toHaveText('新写入')
  // 黄格显示写进相机的名字（卡上已有格读到的也是它）
  await expect(cell(2).locator('.ss-name')).toHaveText('Film Look')
  await expect(cell(2).locator('.ss-num')).toHaveText('02')
  // 琥珀内描边 + 新写入标签琥珀底
  const th = await cell(2).locator('.ss-th').evaluate(el => getComputedStyle(el).boxShadow)
  expect(th).toContain('rgb(245, 184, 61)')
  const stt = await cell(2).locator('.ss-stt').evaluate(el => getComputedStyle(el).backgroundColor)
  expect(stt).toBe('rgb(245, 184, 61)')
  // 真缩略图（preview_lut 网格到位后）画在格内、不溢出格子
  await expect(cell(2).locator('canvas')).toHaveCount(1)
  const inside = await cell(2).evaluate(el => {
    const c = el.getBoundingClientRect()
    const cv = (el.querySelector('canvas') as HTMLElement).getBoundingClientRect()
    return cv.left >= c.left - 0.5 && cv.right <= c.right + 0.5 && cv.top >= c.top - 0.5 && cv.bottom <= c.bottom + 0.5
  })
  expect(inside).toBe(true)
  // 其余格子仍是空槽位
  await expect(page.locator('.ss-cell.empty')).toHaveCount(14)
})

test('缩略图瓦片选中态与主按钮皮肤', async ({ page }) => {
  await openLut(page, '#mock')
  const panel = await page.locator('.panel.lut-pick').evaluate(el => getComputedStyle(el).borderRadius)
  expect(panel).toBe('11px')
  await page.getByRole('button', { name: '电影质感' }).click()
  // 左键 = 入队 + 预览焦点：焦点蓝最高优先（2026-12-28 裁定，覆盖勾选琥珀）
  const focused = await page.locator('.lut-tile.on.lut-focus .lut-th').evaluate(el => getComputedStyle(el).borderColor)
  expect(focused).toBe('rgb(61, 125, 200)')
  // 再点第二块：第一块失去焦点仍选中 → 琥珀描边
  await page.getByRole('button', { name: '夜景' }).click()
  const th = await page.locator('.lut-tile.on:not(.lut-focus) .lut-th').evaluate(el => getComputedStyle(el).borderColor)
  expect(th).toBe('rgb(245, 184, 61)')
  // 选 2 个时主按钮标签带数量（写入 2 个 LUT）
  const go = await vis(page, page.getByRole('button', { name: '写入 2 个 LUT' })).evaluate(el => getComputedStyle(el).backgroundColor)
  expect(go).toBe('rgb(245, 184, 61)')
})

test('预览面板深色固定底', async ({ page }) => {
  await openLut(page, '#mock')
  const s = await page.locator('.panel.pv').evaluate(el => getComputedStyle(el).backgroundColor)
  expect(s).toBe('rgb(32, 32, 34)')
})

test('LUT 提示分布：脚注教学文案、槽位说明与 cap 控件、预览说明各在其位', async ({ page }) => {
  await openLut(page, '#mock')
  await expect(page.getByText('选 LUT', { exact: true })).toBeVisible()
  // 空态：教学文案占左侧第一个 span；选中后才移到右侧 .faint（用户裁定随队列换边）
  await expect(page.locator('.lut-foot span').first()).toHaveText('点击滤镜选入槽位 · 右键点击预览')
  // cap 行：说明 + 自动补位勾选（默认开）+ 整理 + 已有计数；「点击槽位可改起始位置」
  // 已随起始槽位机制整体移除
  const cap = page.locator('.ss-cap')
  await expect(cap).toContainText('写入后卡上的 16 个槽位 · 黄色 = 本次写入')
  await expect(cap).toContainText('自动补位')
  await expect(cap).toContainText('整理')
  await expect(cap).toContainText('已有 0 个')
  await expect(cap).not.toContainText('起始')
  await expect(cap.locator('input[type="checkbox"]')).toBeChecked()
  await expect(page.locator('.panel.pv .lut-ch').getByText('成片效果')).toBeVisible()
  // 元信息行：强度档位靠左 + 换照片链接靠右（不单占一行按钮）；渲染说明并入卡片底部说明行
  await expect(page.locator('.panel.pv .pv-prow')).toHaveCount(0)
  await expect(page.locator('.panel.pv .pv-pmeta .pv-own')).toHaveText('换照片 ›')
  await expect(page.locator('.panel.pv .faint')).toContainText('近似相机成片')
  // mock 两个内置预设，真缩略图（preview_lut）到位后每格一块画布
  await expect(page.locator('.lut-tile canvas')).toHaveCount(2)
})

test('搜索过滤预设', async ({ page }) => {
  await openLut(page, '#mock')
  await expect(page.locator('.lut-tile')).toHaveCount(2)
  await page.getByTestId('lut-search').fill('夜景')
  await expect(page.locator('.lut-tile')).toHaveCount(1)
})

test('放大弹窗：对比帧收在弹窗内，翻看按钮在头行', async ({ page }) => {
  await openLut(page, '#mock')
  await page.getByRole('button', { name: '电影质感' }).click()
  await vis(page, page.getByRole('button', { name: '放大' })).click()
  const modal = page.locator('.modal-content')
  await expect(modal).toBeVisible()
  await expect(page.locator('.modal-title')).toContainText('预览：')
  await expect(page.locator('.modal-title')).toContainText('电影质感')
  // 原型 .wl-dlg：标题与「上一个 / 下一个」同在头行
  const head = page.locator('.modal-head')
  await expect(head.getByRole('button', { name: '‹ 上一个' })).toBeVisible()
  await expect(head.getByRole('button', { name: '下一个 ›' })).toBeVisible()
  // 弹窗打开后预览卡与弹窗各有一组角标，断言必须收进弹窗；目检三轮：滤镜在左、原图在右
  await expect(modal.locator('.cmp-tag.l')).toHaveText('电影质感')
  await expect(modal.locator('.cmp-tag.r')).toHaveText('原图')
  // 目检三轮：弹窗随视口加宽（.modal-content.wide），不再固定 720
  const w761 = await modal.evaluate(el => el.getBoundingClientRect().width)
  // 实测默认窗 ~806px（86vh 高度约束收出 739px 的 3:2 帧）；720px 固定宽已退役
  expect(w761).toBeGreaterThanOrEqual(700)
  // 强度行在弹窗内，与预览卡共享状态：弹窗里切 50%，关闭后卡片上 50% 亮起
  await vis(page, modal.locator('.pv-srow button.seg', { hasText: '50%' })).click()
  await expect(modal.locator('.pv-srow button.seg.on')).toHaveText('50%')
  const g = await page.evaluate(() => {
    const m = (document.querySelector('.modal-content') as HTMLElement).getBoundingClientRect()
    const f = (document.querySelector('.modal-content .cmp, .modal-content .pv-frame') as HTMLElement).getBoundingClientRect()
    return {
      inside: f.left >= m.left && f.right <= m.right && f.top >= m.top && f.bottom <= m.bottom,
      ratio: f.width / f.height,
      fits: m.top >= 0 && m.bottom <= window.innerHeight,
    }
  })
  expect(g.inside).toBe(true)
  expect(g.fits).toBe(true)
  expect(Math.abs(g.ratio - 1.5)).toBeLessThan(0.01)
  await vis(page, page.getByRole('button', { name: '完成' })).click()
  await expect(modal).toBeHidden()
  // 弹窗里切的 50% 在预览卡上保持（同一状态；卡片上的档位在元信息行内）
  await expect(page.locator('.panel.pv .pv-pmeta button.seg.on')).toHaveText('50%')
  // 重开弹窗，方向键在预设间循环翻看
  await vis(page, page.getByRole('button', { name: '放大' })).click()
  await expect(modal).toBeVisible()
  await page.keyboard.press('ArrowRight')
  await expect(page.locator('.modal-title')).toContainText('夜景')
})

test('点击黄格 = 取消滤镜，空格与卡上格点击无反应，脚注随队列切换', async ({ page }) => {
  await openLut(page, '#mock+ran')
  // 卡上槽 1 已有 Film；点击两个滤镜 → 全局第一个空闲槽 LUT02、LUT03（补洞语义）
  await page.getByRole('button', { name: '电影质感' }).click()
  await page.getByRole('button', { name: '夜景' }).click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(2)
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText(['02', '03'])
  // 脚注槽位串折叠为连续段（队列信息在左侧第一个 span，教学文案移到右侧 .faint）
  await expect(page.locator('.lut-foot span').first()).toHaveText('已选 2 / 16 → 写入 LUT02–03')
  await expect(page.locator('.lut-foot span.faint')).toHaveText('点击滤镜选入槽位 · 右键点击预览')
  // 点击 LUT03 黄格 = 取消该滤镜（不再有起始槽位机制）；自动补位开着 → 无洞
  await page.locator('.ss-cell.new').nth(1).click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(1)
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText('02')
  // 点击空格无反应（aria-disabled 的格子真实用户可点但无 handler，force 绕过
  // Playwright 对 aria-disabled 元素的 actionability 拒点）
  await page.locator('.ss-cell.empty').first().click({ force: true })
  await expect(page.locator('.ss-cell.new')).toHaveCount(1)
  // 点击卡上已有格无反应
  await page.locator('.ss-cell.has').first().click({ force: true })
  await expect(page.locator('.ss-cell.new')).toHaveCount(1)
  // 取消最后一个 → 队列空，教学文案回左侧第一个 span（右侧 .faint 消失）
  await page.locator('.ss-cell.new').click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(0)
  await expect(page.locator('.lut-foot span').first()).toHaveText('点击滤镜选入槽位 · 右键点击预览')
  await expect(page.locator('.lut-foot span.faint')).toHaveCount(0)
})

test('右键 = 仅预览：焦点蓝描边、队列不动、悬浮不切焦点', async ({ page }) => {
  await openLut(page, '#mock')
  // 瓦片 locator 一律收窄到 .lut-tile：选中后槽位架格子的可访问名也含相机名
  // （瓦片第二行也是它），getByRole('button', { name }) 会歧义
  const tileOf = (name: string): Locator => page.locator('.lut-tile', { hasText: name })
  await tileOf('夜景').click({ button: 'right' })
  // 预览切到夜景（对比帧出现、角标在位），队列不动、无弹窗
  await expect(page.locator('.panel.pv .cmp')).toBeVisible()
  await expect(page.locator('.modal-content')).toHaveCount(0)
  await expect(page.locator('.ss-cell.new')).toHaveCount(0)
  await expect(page.locator('.panel.pv .cmp-tag.l')).toHaveText('夜景')
  // 焦点瓦片蓝描边（--focus #3d7dc8，与琥珀选中区分）
  const tile = tileOf('夜景')
  await expect(tile).toHaveClass(/lut-focus/)
  expect(await tile.locator('.lut-th').evaluate(el => getComputedStyle(el).borderColor)).toBe('rgb(61, 125, 200)')
  // 悬浮经过另一块瓦片不切焦点（目检五轮：去悬浮跟随，防误触）
  await tileOf('电影质感').hover()
  await expect(page.locator('.panel.pv .cmp-tag.l')).toHaveText('夜景')
  // 左键才进队列：点电影质感 → 空卡落 LUT01，角标在位；点击同时切预览焦点，
  // 焦点蓝最高优先（2026-12-28 裁定：覆盖勾选琥珀）
  await tileOf('电影质感').click()
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText('01')
  await expect(page.locator('.lut-tile.on .lut-badge')).toHaveText('01')
  expect(await page.locator('.lut-tile.on.lut-focus .lut-th').evaluate(el => getComputedStyle(el).borderColor)).toBe('rgb(61, 125, 200)')
  // 选中的瓦片上右键 = 仍只预览，队列保持 1 个
  await tileOf('电影质感').click({ button: 'right' })
  await expect(page.locator('.ss-cell.new')).toHaveCount(1)
})

test('取消勾选自动补位后取消滤镜留洞，整理按钮压实', async ({ page }) => {
  await openLut(page, '#mock+ran')
  await page.getByRole('button', { name: '电影质感' }).click()
  await page.getByRole('button', { name: '夜景' }).click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(2)
  // 取消勾选自动补位 → 取消 LUT02 时 LUT03 留在原位（洞在 LUT02）
  await page.locator('.ss-cap input[type="checkbox"]').uncheck()
  await page.locator('.ss-cell.new').nth(0).click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(1)
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText('03')
  // 整理 → 按原槽位序压实到最前连续空闲槽（卡上 LUT01 不动）
  await page.getByRole('button', { name: '整理' }).click()
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText('02')
})

test('拖拽 = 插入挤占顺延，成功后自动补位勾选被取消，拖到空槽留洞可整理', async ({ page }) => {
  await openLut(page, '#mock+ran')
  await page.getByRole('button', { name: '电影质感' }).click()
  await page.getByRole('button', { name: '夜景' }).click()
  await expect(page.locator('.ss-cell.new')).toHaveCount(2)
  // 拖 LUT02 → LUT03：不是交换，而是插入挤占——电影质感落 03，夜景顺延到 04
  await page.locator('.ss-cell.new').nth(0).dragTo(page.locator('.ss-cell.new').nth(1))
  await expect(page.locator('.ss-cell.new').nth(0).locator('.ss-num')).toHaveText('03')
  await expect(page.locator('.ss-cell.new').nth(0).locator('.ss-name')).toHaveText('Film Look')
  await expect(page.locator('.ss-cell.new').nth(1).locator('.ss-num')).toHaveText('04')
  await expect(page.locator('.ss-cell.new').nth(1).locator('.ss-name')).toHaveText('Night')
  // 裁定：拖拽产生的空位用户自己管 → 自动补位勾选自动取消
  await expect(page.locator('.ss-cap input[type="checkbox"]')).not.toBeChecked()
  // 拖到后面的空槽（LUT05）= 原槽留洞（02、04 空）
  await page.locator('.ss-cell.new').nth(1).dragTo(page.locator('.ss-cell.empty').nth(1))
  await expect(page.locator('.ss-cell.new').nth(0).locator('.ss-num')).toHaveText('03')
  await expect(page.locator('.ss-cell.new').nth(1).locator('.ss-num')).toHaveText('05')
  // 整理压实回最前连续空闲槽
  await page.getByRole('button', { name: '整理' }).click()
  await expect(page.locator('.ss-cell.new .ss-num')).toHaveText(['02', '03'])
})

test('最小窗口（视口 804×561）：单栏、缩略图区定高 300、槽位架仍 2×8、整页无横向溢出', async ({ page }) => {
  await openLut(page, '#mock', GUI_MIN_VIEWPORT)
  const tracks = await page.locator('.lut-cols').evaluate(el => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(tracks).toBe(1)
  const g = await page.evaluate(() => {
    const sc = (document.querySelector('.lut-scroll') as HTMLElement)
    const cells = [...document.querySelectorAll('.ss-cell')].map(c => c.getBoundingClientRect().y)
    return {
      wrapH: (document.querySelector('.lut-scrollwrap') as HTMLElement).getBoundingClientRect().height,
      xOver: document.documentElement.scrollWidth - window.innerWidth,
      scXOver: sc.scrollWidth - sc.clientWidth,
      rackTracks: getComputedStyle(document.querySelector('.ss-rack') as Element).gridTemplateColumns.split(' ').length,
      rows: new Set(cells.map(y => Math.round(y))).size,
      pvOver: (document.querySelector('.panel.pv') as HTMLElement).scrollWidth
        - (document.querySelector('.panel.pv') as HTMLElement).clientWidth,
    }
  })
  // 单栏时没有预览卡定高：缩略图区取原型的 300px
  expect(Math.abs(g.wrapH - 300)).toBeLessThanOrEqual(1)
  expect(g.xOver).toBeLessThanOrEqual(0)
  expect(g.scXOver).toBeLessThanOrEqual(0)
  expect(g.pvOver).toBeLessThanOrEqual(0)
  expect(g.rackTracks).toBe(8)
  expect(g.rows).toBe(2)
})

test('全屏（视口 1520×900）：槽位架封顶不再变高、弹窗加宽、强度档位与放大图标在位', async ({ page }) => {
  await openLut(page, '#mock', { width: 1520, height: 900 })
  // 槽位架：格子封顶 150px 宽（3:2 高 ~100px），全屏时不再随窗口变宽变高
  const cellW = await page.evaluate(() =>
    Math.max(...[...document.querySelectorAll('.ss-cell')].map(c => c.getBoundingClientRect().width)))
  expect(cellW).toBeLessThanOrEqual(151)
  // 放大按钮带图标（svg 在文本前）
  await expect(page.locator('.panel.pv .lut-ch button.btn.sm svg')).toBeVisible()
  // 强度档位在元信息行内（有焦点网格后才渲染，先点预设）
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.locator('.panel.pv .pv-pmeta .seg-row')).toBeVisible()
  await expect(page.locator('.panel.pv .pv-pmeta button.seg')).toHaveCount(4)
  // 滤镜瓦片封顶：全屏加列不加宽（单格 ≤121px，默认窗口 5 列 ~112px，旧全屏会放大到 ~260px；
  // 预览列上限提到 552px 后左卡收窄 32px，瓦片分列数变化，上限相应放宽）
  const tileW = await page.evaluate(() =>
    Math.max(...[...document.querySelectorAll('.lut-tile')].map(c => c.getBoundingClientRect().width)))
  expect(tileW).toBeLessThanOrEqual(121)
  expect(tileW).toBeGreaterThanOrEqual(104)
  // 弹窗加宽：全屏下至少 880px（wide 的 min(920px, 92vw, …) 封顶 920），且完整落在视口内
  await vis(page, page.getByRole('button', { name: '放大' })).click()
  const modal = page.locator('.modal-content')
  await expect(modal).toBeVisible()
  const g = await modal.evaluate(el => {
    const r = el.getBoundingClientRect()
    return { w: r.width, fits: r.top >= 0 && r.bottom <= window.innerHeight && r.left >= 0 && r.right <= window.innerWidth,
      noScroll: el.scrollHeight - el.clientHeight }
  })
  expect(g.w).toBeGreaterThanOrEqual(880)
  expect(g.fits).toBe(true)
  expect(g.noScroll).toBeLessThanOrEqual(0)
})
