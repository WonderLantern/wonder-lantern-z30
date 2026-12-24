// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 构建后置处理：dist/index.html → dist/page.html，清理其余临时产物，
// 并把同一产物同步到 src/wl_builder/page.html（切换日起随包发布）。
import { copyFileSync, readdirSync, renameSync, rmSync } from 'node:fs'
import { join } from 'node:path'

const dist = join(process.cwd(), 'dist')
const page = join(dist, 'page.html')
renameSync(join(dist, 'index.html'), page)

for (const name of readdirSync(dist)) {
  if (name !== 'page.html') {
    rmSync(join(dist, name), { recursive: true, force: true })
  }
}

copyFileSync(page, join(process.cwd(), '..', 'src', 'wl_builder', 'page.html'))
