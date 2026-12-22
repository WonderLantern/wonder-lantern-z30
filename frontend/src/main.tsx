// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './app/App'
import { applyTrilinear } from './features/photo-lut/trilinear'

window.__wl = { applyTrilinear }

const container = document.getElementById('app')

if (!container) {
  throw new Error('找不到 #app 挂载点')
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

window.__APP_READY__ = true
