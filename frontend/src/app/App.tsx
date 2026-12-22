// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import './tokens.css'

function App() {
  return (
    <div
      style={{
        background: 'var(--canvas)',
        color: 'var(--ink)',
        minHeight: '100vh',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 12,
        fontFamily: 'system-ui, -apple-system, sans-serif',
      }}
    >
      <h1 style={{ fontSize: 20, margin: 0 }}>Wonder Lantern Z30 构建器</h1>
      <p style={{ color: 'var(--ink-2)', margin: 0 }}>阶段 0 占位：工程骨架已就绪</p>
      <p style={{ color: 'var(--ink-3)', margin: 0, fontSize: 12 }}>react 19.3.1 · vite 8.4.5 · typescript 6.0.3</p>
    </div>
  )
}

export default App
