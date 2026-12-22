// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'

import App from './App'

test('渲染阶段 0 占位文案', () => {
  render(<App />)
  expect(screen.getByText(/阶段 0 占位/)).toBeTruthy()
})

test('应用根元素以 canvas token 作为底色', () => {
  const { container } = render(<App />)
  const root = container.firstElementChild
  if (!(root instanceof HTMLElement)) {
    throw new Error('App 根元素缺失')
  }
  expect(root.style.background).toContain('var(--canvas)')
  expect(root.style.color).toContain('var(--ink)')
})

test('入口模块挂载后置 __APP_READY__ 并在 __wl 上挂调试入口', async () => {
  vi.resetModules()
  document.body.innerHTML = '<div id="app"></div>'
  await import('../main')
  expect(window.__APP_READY__).toBe(true)
  expect(typeof window.__wl.applyTrilinear).toBe('function')
})

test('缺少 #app 挂载点时入口抛错', async () => {
  vi.resetModules()
  document.body.innerHTML = ''
  await expect(import('../main')).rejects.toThrow('找不到 #app 挂载点')
})
