// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test, type Locator, type Page } from '@playwright/test'

import { openApp, PAGE_URL, tracks, xOver } from './helpers'

// 断言一律落在用户可见行为上（可见文案、可点按钮、画布像素），选择器优先
// accessible name / role；画布类控件用 data-testid。四个页面常驻挂载
// （App.tsx 的 hidden div），跨页同名控件一律 filter({ visible: true }) 收窄
// 到当前页。新前端在 #mock 下由假接口驱动（mockApi.ts:5 的场景旗标）。

const vis = (loc: Locator): Locator => loc.filter({ visible: true })

/** 画布上按比例取一点的颜色（新前端左右两层画布，分隔条是 clip 不是像素）。 */
function pixelAt(page: Page, loc: Locator, fx: number, fy: number): Promise<[number, number, number] | null> {
  return loc.evaluate(
    (c: HTMLCanvasElement, p: { fx: number; fy: number }) => {
      const g = c.getContext('2d')
      if (!g) return null
      const d = g.getImageData(Math.floor(c.width * p.fx), Math.floor(c.height * p.fy), 1, 1).data
      return [d[0], d[1], d[2]] as [number, number, number]
    },
    { fx, fy },
  )
}

test('四个标签页可切换', async ({ page }) => {
  await openApp(page, '#mock')
  await expect(page.getByRole('tab', { name: '安装' })).toBeVisible()
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.getByText('选 LUT', { exact: true })).toBeVisible()
  await expect(page.getByRole('tab', { name: '内置 2' })).toBeVisible()
  await page.getByRole('tab', { name: '云创色彩' }).click()
  await expect(page.getByText('选择配方', { exact: true })).toBeVisible()
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(vis(page.getByRole('button', { name: '写入「主快门声」' }))).toBeVisible()
})

test('不带 mock 时不落假数据', async ({ page }) => {
  await page.goto(PAGE_URL)
  // 桥缺席：main.tsx 等 resolveBridge 才渲染 —— 零渲染、零假数据
  await expect(page.getByText('E: (NIKON Z 30)')).toHaveCount(0)
  await expect(page.getByText('电影质感')).toHaveCount(0)
  await expect(page.getByText('示例 1.wav')).toHaveCount(0)
  const ready = await page.evaluate(() => (window as unknown as { __APP_READY__?: boolean }).__APP_READY__ === true)
  expect(ready).toBe(false)
})

test('照片 LUT 页的多槽位写入', async ({ page }) => {
  // +ran：卡上带相机 WL.LOG 记录（槽 1 已占用）→ 全局第一个空闲槽 = LUT02（旧测试同款前置）
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  // 显式切到卡驱动器：卷名落卡后槽位检查看到槽 1 已占用 → 新滤镜从 LUT02 起
  const drive = page.getByTestId('lut-drive-select')
  await drive.click()
  await page.getByTestId('lut-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('lut-drive-opt-E:\\').click()
  // 等槽位检查落地（已有 1 个）再点预设，避免与异步 inspect 竞速
  await expect(page.getByText('已有 1 个')).toBeVisible()
  await page.getByRole('button', { name: '电影质感' }).click()
  await expect(page.getByText('已选 1 / 16 → 写入 LUT02', { exact: true })).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入 LUT' }))).toBeEnabled()
  await page.getByRole('button', { name: '夜景' }).click()
  await expect(page.getByText('已选 2 / 16 → 写入 LUT02–03', { exact: true })).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入 2 个 LUT' }))).toBeEnabled()
  await vis(page.getByRole('button', { name: '清空' })).click()
  // 队列空后脚注回教学文案（目检五轮：左右键入口提示）
  await expect(page.getByText('点击滤镜选入槽位 · 右键点击预览', { exact: true })).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入 LUT' }))).toBeDisabled()
})

test('照片 LUT：卡上已有格的 × → 确认弹窗 → 删除 → 空槽', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const drive = page.getByTestId('lut-drive-select')
  await drive.click()
  await page.getByTestId('lut-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('lut-drive-opt-E:\\').click()
  await expect(page.getByText('已有 1 个')).toBeVisible()
  await expect(page.locator('.ss-cell.has .ss-del')).toHaveCount(1)
  await page.locator('.ss-cell.has .ss-del').click()
  const dlg = page.locator('.modal-content')
  await expect(dlg.locator('.modal-title')).toHaveText('删除照片 LUT？')
  await expect(dlg.locator('.del-body')).toHaveText('将从存储卡删除LUT01「Film」。')
  await dlg.getByRole('button', { name: '删除', exact: true }).click()
  await expect(page.locator('.ss-cell.has')).toHaveCount(0)
  // 收窄到照片 LUT 页 cap：四页常驻挂载，云创页 cap 同文案（strict 模式下撞双匹配）
  await expect(page.locator('.ss-cap').getByText('已有 0 个')).toBeVisible()
  await expect(page.locator('.ss-delnote')).toHaveText('已删除 LUT01「Film」')
})

test('照片 LUT：拖卡上已有格到空槽位 → 移动并显示回执', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const drive = page.getByTestId('lut-drive-select')   // 选卡步骤与上一条删除用例相同
  await drive.click()
  await page.getByTestId('lut-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('lut-drive-opt-E:\\').click()
  await expect(page.getByText('已有 1 个')).toBeVisible()
  await page.locator('.ss-cell.has').dragTo(page.locator('.ss-cell.empty').nth(3))   // 第 4 个空格 = LUT05
  await expect(page.locator('.ss-cell.has')).toHaveAttribute('aria-label', 'LUT05 · 卡上已有：Film')
  await expect(page.locator('.ss-delnote')).toHaveText('已把 LUT01「Film」移到 LUT05')
})

test('照片 LUT：预设下方显示写进相机的名字，槽位架黄格同名', async ({ page }) => {
  await openApp(page, '#mock+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const drive = page.getByTestId('lut-drive-select')
  await drive.click()
  await page.getByTestId('lut-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('lut-drive-opt-E:\\').click()
  await expect(page.getByText('已有 1 个')).toBeVisible()
  // 名称行仍是界面语言的名字；第二行是相机里显示的名字
  // 瓦片锚在相机名上：中文界面它在第二行，英文界面它在名称行——切语言后定位不失效
  const tile = page.locator('.lut-tile', { hasText: 'Film Look' })
  await expect(tile.locator('.lut-tn')).toHaveText('电影质感')
  await expect(tile.locator('.lut-ts')).toHaveText('Film Look')
  // 第二行不撑破瓦片：文字完整显示，不出省略号
  const clipped = await tile.locator('.lut-ts').evaluate(el => el.scrollWidth > el.clientWidth)
  expect(clipped).toBe(false)
  await tile.click()
  // 黄格显示相机名——与写入后「卡上已有」格（槽 1 的 Film）读到的是同一个来源
  const fresh = page.locator('.ss-cell.new')
  await expect(fresh.locator('.ss-num')).toHaveText('02')
  await expect(fresh.locator('.ss-name')).toHaveText('Film Look')
  const cellClipped = await fresh.locator('.ss-name').evaluate(el => el.scrollWidth > el.clientWidth)
  expect(cellClipped).toBe(false)
  // 预览卡图上角标跟随界面语言，不换成相机名
  await expect(page.locator('.panel.pv .cmp-tag.l')).toHaveText('电影质感')
  // 切英文：名字与相机名相同的预设不出第二行，黄格仍是相机名
  await page.getByRole('button', { name: '设置', exact: true }).click()
  await page.getByRole('combobox', { name: '语言' }).click()
  await page.getByTestId('set-lang-opt-en').click()
  await page.getByRole('button', { name: '✕' }).click()
  await expect(tile.locator('.lut-tn')).toHaveText('Film Look')
  await expect(tile.locator('.lut-ts')).toHaveCount(0)
  await expect(fresh.locator('.ss-name')).toHaveText('Film Look')
})

test('云创色彩页的卷名与授权', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '云创色彩' }).click()
  const drive = page.getByTestId('np3-drive-select')
  // 旧测试同款：切本地文件夹拿默认输出；对话框 mock 固定返回带尾空格的
  // 尼康卷名 → 目标行逐字保留不裁剪
  await drive.click()
  await page.getByTestId('np3-drive-opt-custom').click()
  const browse = page.getByTestId('np3-folder-browse')
  await expect(browse).toBeVisible()
  await expect(page.getByText('C:/WL/output/np3/Z30/NP3', { exact: true })).toBeVisible()
  await browse.click()
  await expect(page.getByText('/Volumes/NIKON Z 30 /Z30/NP3', { exact: true })).toBeVisible()
  await expect(page.getByText('点击配方选入槽位 · 右键点击预览', { exact: true })).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入云创色彩' }))).toBeDisabled()
})

test('快门声音页冒烟', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByText('示例：')).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入「主快门声」' }))).toBeDisabled()
  await expect(page.locator('.snd-tiles > .snd-tile')).toHaveCount(5)
  for (const n of ['1', '2', '3', '4']) {
    await expect(page.getByRole('button', { name: n, exact: true })).toBeVisible()
  }
  await page.locator('label:has-text("增益") input[type="range"]').fill('6')
  await expect(page.getByTestId('gain-value')).toHaveText('+6 dB')
})

test('构建页冒烟：下载源与时刻②', async ({ page }) => {
  await openApp(page, '#mock')
  // 顶栏齿轮在无障碍树里的名字是「设置」（App.test.tsx 钉住）；exact 避免误中「高级设置」
  await page.getByRole('button', { name: '设置', exact: true }).click()
  await expect(page.getByRole('combobox', { name: '下载源' })).toBeVisible()
  await page.getByText('各源速度', { exact: true }).click()
  await expect(vis(page.getByText('gh-proxy.com', { exact: true })).first()).toBeVisible()
  await expect(vis(page.getByText('不可用'))).toBeVisible()
  await page.getByRole('button', { name: '完成', exact: true }).click()
  // 默认 mock 即安装时刻①（卡上无加载记录）：主按钮发起加载器构建
  await page.getByRole('button', { name: '开始：生成加载器' }).click()
  await expect(page.locator('.install .ap .wl-ptitle')).toHaveText('安装进度')
  await expect(vis(page.getByRole('button', { name: '我已在相机里更新，继续' }))).toBeEnabled()
})

test('预览卡的基础行为', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile')).toHaveCount(2)
  await page.getByRole('button', { name: '电影质感' }).click()
  // 焦点落格 → 网格取回，左原图右 LUT 的对比视图出现
  const cmp = page.locator('.panel.pv .cmp')
  await expect(cmp).toBeVisible()
  const left = page.locator('.panel.pv .cmp-left canvas')
  const right = page.locator('.panel.pv .cmp-right canvas')
  await expect(right).toBeVisible()
  // 左层是原图、右层是 LUT 结果：同一点像素必然漂移（网格取回后）
  await expect
    .poll(async () => {
      const b = await pixelAt(page, left, 0.3, 0.3)
      const a = await pixelAt(page, right, 0.3, 0.3)
      if (!b || !a) return 0
      return Math.abs(b[0] - a[0]) + Math.abs(b[1] - a[1]) + Math.abs(b[2] - a[2])
    }, { timeout: 5000 })
    .toBeGreaterThan(10)
  // 拖动分隔条到 25%
  const box = await cmp.boundingBox()
  if (!box) throw new Error('对比视图未渲染')
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height * 0.5)
  await page.mouse.up()
  await expect(page.locator('.panel.pv .cmp-handle')).toHaveAttribute('aria-valuenow', '25')
})

test('有样图时预览底图是样图，不是合成色卡', async ({ page }) => {
  await openApp(page, '#mock+samples')
  for (const [tab, ns] of [['照片 LUT', 'lut'], ['云创色彩', 'np3']] as const) {
    await page.getByRole('tab', { name: tab }).click()
    await vis(page.locator(`.${ns}-tile`)).first().click()
    // 原图在右层（左层是套了效果的结果）
    const before = page.locator(`.${ns}-page .panel .cmp-right canvas`)
    await expect(before).toBeVisible()
    await expect.poll(() => pixelAt(page, before, 0.3, 0.3), { message: tab }).toEqual([0, 0, 255])
    await expect.poll(() => pixelAt(page, before, 0.7, 0.8), { message: tab }).toEqual([0, 0, 255])
  }
})

test('带 hidden 的元素都不显示', async ({ page }) => {
  // 旧页的全局提示框（#tip）在前端重构时随 tooltip 一并移除，此守卫只保留 hidden 行为。
  await openApp(page, '#mock')
  for (const tab of ['安装', '照片 LUT', '云创色彩', '快门声音']) {
    await page.getByRole('tab', { name: tab }).click()
    await expect(vis(page.getByRole('button', { name: '停止' }))).toHaveCount(0)
    const shown = await page.locator('[hidden]').evaluateAll(els =>
      els.filter(el => getComputedStyle(el).display !== 'none').map(el => el.outerHTML.slice(0, 120)))
    expect(shown, tab).toEqual([])
  }
  // 停止按钮仍在页面里，只是没有写入时不显示
  await expect(page.locator('.lut-page button[hidden]', { hasText: '停止' })).toHaveCount(1)
})

test('主题与语言切换', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '设置', exact: true }).click()
  // 设置弹窗的主题/语言是下拉（Task 3 重构后的形态）
  await page.getByRole('combobox', { name: '主题' }).click()
  await page.getByTestId('set-theme-opt-dark').click()
  await expect(page.locator('body')).toHaveCSS('background-color', 'rgb(28, 28, 30)')
  await page.getByRole('combobox', { name: '语言' }).click()
  await page.getByTestId('set-lang-opt-en').click()
  // 模态框开着时 radix Dialog 会把背景从无障碍树里藏起来，先关再断言页签
  await page.getByRole('button', { name: '✕' }).click()
  await expect(page.getByRole('tab', { name: 'Install' })).toBeVisible()
  await expect(page.getByRole('tab', { name: 'Shutter sound' })).toBeVisible()
})

test('照片 LUT 满载：16 槽占满后点击不再入列（旧「越界」态结构性移除）', async ({ page }) => {
  // +ran+overflow：槽 1 已占用 + 20 个预设 → 可入列的只有 LUT02–16 共 15 个；
  // 队列绑定模型下分配永不越过 LUT16，满载后继续点击是 no-op，不再有溢出提示
  await openApp(page, '#mock+overflow+ran')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const drive = page.getByTestId('lut-drive-select')
  await drive.click()
  await page.getByTestId('lut-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('lut-drive-opt-E:\\').click()
  await expect(page.getByText('已有 1 个')).toBeVisible()
  const tiles = page.locator('.lut-tile')
  for (let i = 0; i < 20; i++) await tiles.nth(i).click()
  await expect(page.getByText('已选 15 / 16 → 写入 LUT02–16', { exact: true })).toBeVisible()
  await expect(page.locator('.ss-cell.new')).toHaveCount(15)
  await expect(vis(page.getByRole('button', { name: '写入 15 个 LUT' }))).toBeEnabled()
})

test('云创色彩授权待决：显示允许访问且写入禁用', async ({ page }) => {
  await openApp(page, '#mock+access')
  await page.getByRole('tab', { name: '云创色彩' }).click()
  const drive = page.getByTestId('np3-drive-select')
  // 选中卡驱动器触发带 requestAccess 的槽位检查 → 授权待决
  await drive.click()
  await page.getByTestId('np3-drive-opt-custom').click()
  await drive.click()
  await page.getByTestId('np3-drive-opt-E:\\').click()
  await expect(vis(page.getByText('请在 macOS 窗口中确认存储卡'))).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '允许访问…' }))).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '写入云创色彩' }))).toBeDisabled()
})

test('快门声音示例与导出成功反馈', async ({ page }) => {
  await openApp(page, '#mock+sound')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await page.getByRole('button', { name: '1', exact: true }).click()
  await expect(page.getByText(/示例 1\.wav/)).toBeVisible()
  await vis(page.getByRole('button', { name: '写入「主快门声」' })).click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await expect(vis(page.getByRole('button', { name: '打开文件夹' }))).toBeEnabled()
})

test('半按合焦音独立写入，写入后给出启用步骤并可从卡上试听', async ({ page }) => {
  await openApp(page, '#mock+sound')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByTestId('snd-tile-root')).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByText(/半按合焦音（实验性，默认关闭）/)).toBeVisible()
  await page.getByRole('button', { name: '1', exact: true }).click()
  const half = page.getByTestId('snd-tile-half')
  await half.click()
  await expect(page.getByText(/每次半按首次合焦时响一次/)).toBeVisible()
  await expect(page.getByTestId('sound-target-path')).toHaveText(/SHUTTER[\\/]HALF\.WAV$/)
  await page.getByRole('button', { name: '写入「半按合焦」' }).click()
  await expect(page.locator('.snd-target .result')).toContainText('半按声音(实验)')
  await expect(page.locator('.snd-target .result')).not.toContainText('静音拍摄')
  await expect(half.getByRole('button', { name: '试听卡上的「半按合焦」' })).toBeVisible()
  await expect(page.getByTestId('snd-tile-root')).toContainText('空')
})

test('预览分隔条支持键盘左右微调', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  await expect(page.locator('.lut-tile')).toHaveCount(2)
  await page.getByRole('button', { name: '电影质感' }).click()
  const handle = page.locator('.panel.pv .cmp-handle')
  await expect(handle).toBeVisible()
  await expect(handle).toHaveAttribute('aria-valuenow', '50')
  await handle.focus()
  await page.keyboard.press('ArrowLeft')
  await expect(handle).toHaveAttribute('aria-valuenow', '48')
})

test('快门声音页显示卡上已有的位置，写入后状态刷新', async ({ page }) => {
  await openApp(page, '#mock+sound+sndfill')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByTestId('snd-tile-root')).toContainText('本次写入（替换原有的 0.9 s）')
  await expect(page.getByTestId('snd-tile-1')).toContainText('已有 · 1.0 s')
  await expect(page.getByTestId('snd-tile-3')).toContainText('空')
  await expect(page.getByTestId('snd-tile-1').getByRole('button', { name: '试听卡上的「快门声 1」' })).toBeVisible()
  await expect(page.getByTestId('snd-tile-3').getByRole('button')).toHaveCount(0)
  await page.getByRole('button', { name: '1', exact: true }).click()
  await expect(page.getByText(/示例 1\.wav/)).toBeVisible()
  await vis(page.getByRole('button', { name: '写入「主快门声」' })).click()
  await expect(page.locator('.result h3', { hasText: '完成' })).toBeVisible()
  await expect(page.getByTestId('snd-tile-root')).toContainText('本次写入（替换原有的 0.5 s）')
})

test('快门声音页最小窗口（视口 804×561）：单栏、无横向溢出、六个位置仍一行', async ({ page }) => {
  await page.setViewportSize({ width: 804, height: 561 })
  await openApp(page, '#mock+sound+sndfill')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByTestId('snd-tile-1')).toContainText('已有 · 1.0 s')
  expect(await tracks(page, '.snd-cols')).toBe(1)
  for (const sel of ['html', '.snd-page', '.panel.snd-make', '.panel.snd-listen', '.panel.snd-target', '.snd-tiles']) {
    expect(await xOver(page, sel), sel).toBeLessThanOrEqual(0)
  }
  expect(await tracks(page, '.snd-tiles')).toBe(6)
  await expect(page.getByRole('button', { name: '写入「主快门声」' })).toBeVisible()
})

test('快门声音页默认窗口（视口 1084×761）：三张卡不贴窗口边，留白与照片 LUT 页一致', async ({ page }) => {
  const edge = (sel: string): Promise<{ left: number; top: number; right: number }> =>
    page.locator(sel).first().evaluate(el => {
      const b = el.getBoundingClientRect()
      return { left: b.left, top: b.top, right: b.right }
    })
  await page.setViewportSize({ width: 1084, height: 761 })
  await openApp(page, '#mock+sound+sndfill')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByTestId('snd-tile-1')).toContainText('已有 · 1.0 s')
  const head = await page.locator('.tabs').evaluate(el => el.getBoundingClientRect().bottom)
  const view = await page.evaluate(() => document.documentElement.clientWidth)
  const cards = {
    make: await edge('.panel.snd-make'),
    listen: await edge('.panel.snd-listen'),
    target: await edge('.panel.snd-target'),
  }
  // 左 16px / 右 16px / 页签栏下 8px：页面外壳漏掉内边距时这三项全是 0
  expect(Math.round(cards.make.left)).toBe(16)
  expect(Math.round(cards.target.left)).toBe(16)
  expect(Math.round(cards.listen.right)).toBe(view - 16)
  expect(Math.round(cards.target.right)).toBe(view - 16)
  expect(Math.round(cards.make.top - head)).toBe(8)
  expect(Math.round(cards.listen.top - head)).toBe(8)
  await page.getByRole('tab', { name: '照片 LUT' }).click()
  const lut = await edge('.panel.lut-pick')
  expect(Math.round(lut.left)).toBe(16)
  expect(Math.round(lut.top - head)).toBe(8)
})

/** 打开快门声音页并载入示例 1：波形与试听卡都有内容的状态。 */
async function openSound(page: Page, viewport: { width: number; height: number } = { width: 1084, height: 761 }): Promise<void> {
  await page.setViewportSize(viewport)
  await openApp(page, '#mock+sound+sndfill')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await page.getByRole('button', { name: '1', exact: true }).click()
  await expect(page.getByText(/示例 1\.wav/)).toBeVisible()
}

test('增益滑杆：关掉浏览器原生画法，产物带着细轨道规则（4px 轨道 + 琥珀圆钮）', async ({ page }) => {
  await openSound(page)
  const skin = await page.evaluate(() => {
    const el = document.querySelector('.snd-gain input[type="range"]') as HTMLInputElement
    // 轨道 / 滑钮是旧式伪元素，getComputedStyle 取回来的是宿主元素自己的样式：
    // 这里查页面实际加载的样式表规则，验证的是构建产物而不是源码
    const rules = Array.from(document.styleSheets)
      .flatMap(sheet => Array.from(sheet.cssRules))
      .filter((rule): rule is CSSStyleRule => rule instanceof CSSStyleRule && rule.selectorText.includes('.snd-gain input[type="range"]'))
    const decl = (suffix: string): CSSStyleDeclaration | undefined =>
      rules.find(rule => rule.selectorText.endsWith(suffix))?.style
    return {
      appearance: getComputedStyle(el).appearance,
      track: decl('::-webkit-slider-runnable-track')?.height,
      thumb: decl('::-webkit-slider-thumb')?.background,
    }
  })
  expect(skin.appearance).toBe('none')
  expect(skin.track).toBe('4px')
  expect(skin.thumb).toBe('var(--accent)')
})

/** 快门声音页的整页几何：两张上卡与波形区的高度、写入卡底边，以及文档的纵向溢出。 */
function soundLayout(page: Page): Promise<{ make: number; listen: number; wave: number; targetBottom: number; viewH: number; scroll: number }> {
  return page.evaluate(() => {
    const box = (sel: string) => (document.querySelector(sel) as HTMLElement).getBoundingClientRect()
    const doc = document.documentElement
    return {
      make: box('.panel.snd-make').height,
      listen: box('.panel.snd-listen').height,
      wave: box('.snd-wave').height,
      targetBottom: box('.panel.snd-target').bottom,
      viewH: doc.clientHeight,
      scroll: doc.scrollHeight - doc.clientHeight,
    }
  })
}

test('快门声音页默认窗口（视口 1084×761）：内容撑到底——写入卡贴着页面底部留白，两栏等高变高，波形吃掉制作卡余下高度', async ({ page }) => {
  await page.setViewportSize({ width: 1084, height: 761 })
  await openApp(page, '#mock+sound+sndfill')
  await page.getByRole('tab', { name: '快门声音' }).click()
  await expect(page.getByTestId('snd-tile-1')).toContainText('已有 · 1.0 s')
  const g = await soundLayout(page)
  // 撑满后仍一屏放下
  expect(g.scroll).toBeLessThanOrEqual(0)
  // 死空间收口：写入卡底距窗口底 = 页面外壳的下内边距 12px（撑满前是 250px）
  expect(Math.round(g.viewH - g.targetBottom)).toBe(12)
  // 两栏吃掉写入卡上方的余下高度（默认窗口下 ≈ 480px），不是只包住自身内容的 256px
  expect(g.make).toBeGreaterThan(400)
  expect(Math.abs(g.make - g.listen)).toBeLessThanOrEqual(1)
  // 制作卡里变高的是波形区（92px 是下限）
  expect(g.wave).toBeGreaterThan(250)
})

test('快门声音页窗口拉高到 1084×900：两栏与波形跟着变高，写入卡仍贴底', async ({ page }) => {
  await openSound(page)
  const at761 = await soundLayout(page)
  await page.setViewportSize({ width: 1084, height: 900 })
  const g = await soundLayout(page)
  expect(g.make).toBeGreaterThan(at761.make + 100)
  expect(g.wave).toBeGreaterThan(at761.wave + 100)
  expect(Math.round(g.viewH - g.targetBottom)).toBe(12)
})

/** 波形画布的两个高度：页面上的盒子高与位图高（换算回 CSS 像素）。位图没跟上盒子时两者不等。 */
function waveSize(canvas: Locator): Promise<{ box: number; bmp: number }> {
  return canvas.evaluate(el => ({ box: el.getBoundingClientRect().height, bmp: (el as HTMLCanvasElement).height / (window.devicePixelRatio || 1) }))
}

/** 写入「主快门声」并等结果面板弹出。 */
async function writeSound(page: Page): Promise<void> {
  await vis(page.getByRole('button', { name: '写入「主快门声」' })).click()
  await expect(page.locator('.snd-target .result h3', { hasText: '完成' })).toBeVisible()
}

test('写入完成弹出结果面板：写入卡长高，两栏让出高度，波形跟着变矮', async ({ page }) => {
  await openSound(page)
  const canvas = page.getByTestId('wave-canvas')
  const waveBox = async (): Promise<number> => (await waveSize(canvas)).box
  const before = await waveBox()
  await writeSound(page)
  // 写入卡长出结果面板 → 两栏让出高度 → 波形变矮（默认窗口下 326 → 207）
  await expect.poll(waveBox).toBeLessThan(before - 20)
})

test('点开写入结果的「详情」：只变布局、界面不刷新，波形位图仍与新盒子同高', async ({ page }) => {
  await openSound(page)
  const canvas = page.getByTestId('wave-canvas')
  const waveBox = async (): Promise<number> => (await waveSize(canvas)).box
  const waveGap = async (): Promise<number> => {
    const s = await waveSize(canvas)
    return Math.abs(s.bmp - s.box)
  }
  await writeSound(page)
  const folded = await waveBox()
  await expect.poll(waveGap).toBeLessThanOrEqual(1)
  const details = page.locator('.snd-target .result summary')
  // 详情是原生开合：页面不刷新，不会顺带重画波形——位图能跟上，靠的是盯住波形盒子的尺寸。
  // 不盯的话位图停在旧高度，被压进变矮的盒子（实测 207 的位图压进 189.5 的盒子）
  await details.click()
  await expect.poll(waveBox).toBeLessThan(folded - 10)
  await expect.poll(waveGap).toBeLessThanOrEqual(1)
  await details.click()
  await expect.poll(waveBox).toBeGreaterThan(folded - 1)
  await expect.poll(waveGap).toBeLessThanOrEqual(1)
})

test('试听卡铺满整张卡：播放 / 已选长度 / 示例三段被分隔线隔开，各段内容上下留白相等，示例按钮落到卡片下部', async ({ page }) => {
  await openSound(page)
  const g = await page.locator('.panel.snd-listen').evaluate(card => {
    const r = (el: Element) => el.getBoundingClientRect()
    const zoneEls = [...card.querySelectorAll(':scope > .snd-zone')]
    const hrEls = [...card.querySelectorAll(':scope > .snd-hr')]
    const head = r(card.querySelector('.snd-ch') as Element)
    return {
      zones: zoneEls.map(z => ({
        top: r(z).top,
        bottom: r(z).bottom,
        // 段内第一行的上留白 / 末行的下留白：内容在段内垂直居中时两者相等
        above: r(z.firstElementChild as Element).top - r(z).top,
        below: r(z).bottom - r(z.lastElementChild as Element).bottom,
      })),
      hrTops: hrEls.map(h => r(h).top),
      hrBottoms: hrEls.map(h => r(h).bottom),
      plays: [...card.querySelectorAll('.snd-plays > .btn')].map(b => r(b).width),
      ex: [...card.querySelectorAll('.snd-ex > .btn')].map(b => r(b).width),
      innerW: head.width,
      // 卡片内容区：头行下沿 → 卡片内底（外壳内边距 12px）；lastBottom = 末段内容的底边
      bodyTop: head.bottom,
      bodyBottom: r(card).bottom - 12,
      lastBottom: r(zoneEls[zoneEls.length - 1]?.lastElementChild ?? card).bottom,
    }
  })
  const [play, len, ex] = g.zones
  expect(g.zones).toHaveLength(3)
  expect(g.hrTops).toHaveLength(2)
  // 段与段之间只有一条分隔线（上下各留一点空），顺序：播放 / 已选长度 / 示例
  const gaps = [g.hrTops[0] ?? NaN, g.hrTops[1] ?? NaN].map((hrTop, i) => {
    const above = i === 0 ? play : len
    const below = i === 0 ? len : ex
    return [hrTop - (above?.bottom ?? NaN), (below?.top ?? NaN) - (g.hrBottoms[i] ?? NaN)]
  }).flat()
  for (const gap of gaps) {
    expect(gap).toBeGreaterThanOrEqual(0)
    expect(gap).toBeLessThanOrEqual(16)
  }
  // 每一段都有可观的高度，且内容在段内上下居中（不是贴着上沿挤成一堆）
  g.zones.forEach((z, i) => {
    expect(z.bottom - z.top, `第 ${i + 1} 段高度`).toBeGreaterThan(80)
    expect(Math.abs(z.above - z.below), `第 ${i + 1} 段上下留白`).toBeLessThanOrEqual(1)
  })
  // 下半部分不再空置：示例按钮的底边越过卡片内容区的 85% 线
  expect((g.lastBottom - g.bodyTop) / (g.bodyBottom - g.bodyTop)).toBeGreaterThan(0.85)
  // 两个试听按钮各占一半宽；示例四格等宽、铺满卡片内容宽度
  expect(g.plays).toHaveLength(2)
  expect(Math.abs((g.plays[0] ?? 0) - (g.plays[1] ?? 0))).toBeLessThanOrEqual(1)
  expect(g.ex).toHaveLength(4)
  expect(Math.abs(g.ex.reduce((a, b) => a + b, 0) + 24 - g.innerW)).toBeLessThanOrEqual(1)
})
