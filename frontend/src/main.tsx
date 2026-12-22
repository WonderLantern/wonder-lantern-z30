import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App from './app/App'

window.__wl = {}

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
