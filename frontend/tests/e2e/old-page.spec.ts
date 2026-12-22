// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { expect, test, type Page } from '@playwright/test'

import { openApp } from './helpers'

// 断言一律落在用户可见行为上（可见文案、可点按钮、画布呈现），选择器优先
// accessible name / role。旧页在 #mock 下由假接口驱动（page.html:2164）。

test('四个标签页可切换', async ({ page }) => {
  await openApp(page, '#mock')
  await expect(page.getByRole('button', { name: '写入功能' })).toBeVisible()

  await page.getByRole('button', { name: '照片 LUT' }).click()
  await expect(page.getByRole('heading', { name: /选择 LUT/ })).toBeVisible()

  await page.getByRole('button', { name: '云创色彩' }).click()
  await expect(page.getByText('选择 .NP3 文件…')).toBeVisible()

  await page.getByRole('button', { name: '快门声音' }).click()
  await expect(page.getByRole('button', { name: '导出快门声音' })).toBeVisible()
})

test('不带 mock 时不落假数据', async ({ page }) => {
  // 旧页约定（page.html:2156 注释）：真实窗口的 pywebview 桥可能几秒才就绪，
  // 页面绝不回退到假数据——不带 mock 时骨架静止，标签无文案、无任何假内容。
  await openApp(page)
  await expect(page.getByRole('button', { name: '构建' })).toHaveCount(0)
  await expect(page.getByText('代码版本')).toHaveCount(0)
  await expect(page.getByText('E: (NIKON Z 30)')).toHaveCount(0)

  // 带 #mock 时假数据出现（Review Focus 第 1 条：假数据只允许 mock 入口）。
  await openApp(page, '#mock')
  await expect(page.getByText('代码版本')).toBeVisible()
  await expect(page.getByText('E: (NIKON Z 30)').first()).toBeVisible()
})

test('照片 LUT 页的多槽位写入', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '照片 LUT' }).click()

  // 卡上槽位 1 已占用（mock inspect_card 返回 slot 1「Film」）→ 从下一个空槽起写。
  await page.getByRole('button', { name: /电影质感/ }).click()
  await expect(page.getByText(/已选 1\/16 · 从 LUT02 起依次写入/)).toBeVisible()
  await expect(page.getByText('→ E:\\Z30\\LUT\\LUT02.YF4')).toBeVisible()
  await expect(page.getByRole('button', { name: '写入 LUT', exact: true })).toBeEnabled()

  // 多选依次排布，写入按钮随数量变化。
  await page.getByRole('button', { name: /夜景/ }).click()
  await expect(page.getByText(/已选 2\/16/)).toBeVisible()
  await expect(page.getByRole('button', { name: '写入 2 个 LUT' })).toBeEnabled()
  // 连续槽位折叠成区间显示。
  await expect(page.getByText('→ E:\\Z30\\LUT\\LUT02–03.YF4')).toBeVisible()

  await page.getByRole('button', { name: '清空' }).click()
  await expect(page.getByText('点选预设（可多选）')).toBeVisible()
  await expect(page.getByRole('button', { name: '写入 LUT', exact: true })).toBeDisabled()

  // 「超过 16 号时按钮禁用且有错文案」的溢出分支在 mock 下不可达——假接口只有
  // 两个内置预设（全选也仅 2 个），.cube 文件选择也被 mock 挡住；阶段 1 扩展
  // mock 后补上该断言。
})

test('云创色彩页的卷名与授权', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '云创色彩' }).click()
  const np3Out = page.locator('#np3Out')
  const np3Drive = page.locator('#np3Drive')

  // 等启动落定：mock 检测到 SD 卡后自动选中卡驱动器，自定义路径输入随之隐藏。
  await expect(np3Out).toBeHidden()
  // 切到「本地文件夹」输入框回来，带默认本地输出。
  await np3Drive.selectOption('')
  await expect(np3Out).toBeVisible()
  await expect(np3Out).toHaveValue('C:/WL/output/np3')

  // Nikon 卷名尾部空格是挂载路径的一部分（page.html outputPath：/Volumes/ 原样保留），
  // 输入框不改写用户输入，原样保留。
  await np3Out.fill('/Volumes/NIKON Z 30 ')
  await expect(np3Out).toHaveValue('/Volumes/NIKON Z 30 ')

  // 去首尾空白在使用时生效：输入带杂散空白的盘符路径后，驱动器组合框吸附到该盘，
  // 自由输入框随之隐藏（outputPath trim 的可见效果）。
  await np3Out.fill('  E:\\  ')
  await expect(np3Drive).toHaveValue('E:\\')
  await expect(np3Out).toBeHidden()

  await np3Drive.selectOption('')
  await expect(np3Out).toBeVisible()
  // 没选配方时写入禁用（空态守门）。
  await expect(page.getByText('尚未选择配方')).toBeVisible()
  await expect(page.getByRole('button', { name: '写入云创色彩' })).toBeDisabled()

  // 「授权请求提示 + 授权未决时写入禁用」在 mock 下不可达：inspect_np3_slots
  // 恒返回 ok，api 与 mockApi 都是脚本内闭包，无法从外部注入 access 状态。
  // 阶段 1 扩展 mock（支持 status:'access'）后补上这两个断言。
})

test('快门声音页冒烟', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '快门声音' }).click()

  // 示例列表可见。
  await expect(page.getByText('示例：')).toBeVisible()
  for (const name of ['1', '2', '3', '4']) {
    await expect(page.locator('#tab-sound').getByRole('button', { name, exact: true })).toBeVisible()
  }

  // 控件有即时反馈：增益改变后 dB 读数更新。
  await page.locator('#sndGain').fill('6')
  await expect(page.locator('#sndGainVal')).toHaveText('+6 dB')

  // 示例点击与导出在 mock 下静默（example_sound/save_sound 恒 ok:false，
  // 页面只响应 ok:true 分支），因此不在此断言其反馈。
})

test('安装页冒烟', async ({ page }) => {
  await openApp(page, '#mock')

  // 下载源展示（设置面板里的测速结果）。
  await page.getByRole('button', { name: '⚙' }).click()
  await expect(page.getByText('下载源')).toBeVisible()
  await expect(page.getByRole('radio', { name: /ghfast\.top/ })).toBeVisible()
  await expect(page.getByRole('radio', { name: /gh-proxy\.com 最快/ })).toBeVisible()
  await expect(page.getByRole('radio', { name: /GitHub 不可用/ })).toBeVisible()
  await page.getByRole('button', { name: '✕' }).click()

  // 开始构建有反馈：写入后出现完成判定与后续动作。
  await page.getByRole('button', { name: '写入功能' }).click()
  await expect(page.getByRole('heading', { name: /完成/ })).toBeVisible()
  await expect(page.getByRole('button', { name: '打开文件夹' })).toBeVisible()
})

test('预览面板的基础行为', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '照片 LUT' }).click()

  // 内置样图缩略可见。
  await expect(page.getByRole('button', { name: '肤色与色卡' })).toBeVisible()

  // 选预设后进入对比视图：LUT 选择出现，画布渲染。
  await page.getByRole('button', { name: /电影质感/ }).click()
  const pvPick = page.locator('#pvPick')
  await expect(pvPick).toBeVisible()
  await expect(pvPick).toContainText('电影质感')

  // 分割线可拖（鼠标）：把分割拖到 25%，30% 宽度处的像素从「之前」侧进入
  // 「之后」侧，颜色随之改变。mock 的 2³ LUT 是强暖调，任何像素位移都远超噪声。
  const cv = page.locator('#pvCanvas')
  const box = await cv.boundingBox()
  if (!box) {
    throw new Error('预览画布不可见')
  }
  const pixelAt = (fx: number, fy: number) =>
    page.evaluate(
      ([fx, fy]) => {
        const el = document.getElementById('pvCanvas') as HTMLCanvasElement
        const x = el.getContext('2d')!
        const d = x.getImageData(Math.round((el.width * fx) / 1), Math.round((el.height * fy) / 1), 1, 1).data
        return [d[0], d[1], d[2]] as [number, number, number]
      },
      [fx, fy],
    )
  const before = await pixelAt(0.3, 0.3)
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 3)
  await page.mouse.down()
  await page.mouse.move(box.x + box.width * 0.25, box.y + box.height / 3)
  await page.mouse.up()
  const after = await pixelAt(0.3, 0.3)
  const drift = Math.abs(after[0] - before[0]) + Math.abs(after[1] - before[1]) + Math.abs(after[2] - before[2])
  expect(drift).toBeGreaterThan(10)

  // 「分割也可用键盘移动」在旧页不可达：分割只绑定了 pointer 事件，没有键盘
  // 处理。键盘支持是新前端的设计要求，阶段 1 迁移后把这条断言升级进来。
})

test('主题与语言切换', async ({ page }) => {
  await openApp(page, '#mock')
  await page.getByRole('button', { name: '⚙' }).click()

  // 主题三态循环：自动 → 浅色 → 深色 → 自动，深色时页面底色随态变化。
  const theme = page.getByRole('button', { name: /主题：/ })
  await expect(theme).toHaveText('主题：自动')
  await theme.click()
  await expect(theme).toHaveText('主题：浅色')
  await theme.click()
  await expect(theme).toHaveText('主题：深色')
  await expect
    .poll(() => page.evaluate(() => getComputedStyle(document.body).backgroundColor))
    .toBe('rgb(15, 17, 21)')
  await theme.click()
  await expect(theme).toHaveText('主题：自动')

  // 语言切换后关键文案变为另一语言。
  await page.getByRole('button', { name: 'English' }).click()
  await expect(page.getByRole('button', { name: 'Build', exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Shutter sound', exact: true })).toBeVisible()
})
