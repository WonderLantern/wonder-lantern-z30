// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import { resolveBridge } from './bridge/api'
import { applyTrilinear } from './features/photo-lut/trilinear'

window.__wl = { applyTrilinear }

const container = document.getElementById('app')

if (!container) {
  throw new Error('找不到 #app 挂载点')
}

// The page renders only once a bridge exists — no timeout fallback, no fake
// data in a plain browser without #mock (old page.html start()).
void resolveBridge().then(bridge => {
  createRoot(container).render(<App bridge={bridge} />)
  window.__APP_READY__ = true
})
