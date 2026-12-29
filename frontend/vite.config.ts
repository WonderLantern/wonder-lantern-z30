// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { viteSingleFile } from 'vite-plugin-singlefile'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react(), tailwindcss(), viteSingleFile()],
  build: {
    target: 'safari15',
    outDir: 'dist',
    rollupOptions: { input: 'index.html', output: { entryFileNames: 'assets/app.js' } },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    // jsdom 缺 PointerEvent/ResizeObserver，Radix Select 的单测需要（src/test-setup.ts）
    setupFiles: ['src/test-setup.ts'],
    // 单测都在 src 下；tests/e2e 是 Playwright 用例（npm run e2e），vitest 默认 glob 会误抓 .spec.ts
    include: ['src/**/*.test.{ts,tsx}'],
    coverage: {
      provider: 'v8',
      include: ['src'],
      thresholds: {
        lines: 80,
        statements: 80,
        functions: 80,
        branches: 80,
      },
    },
  },
})
