// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// 构建后置处理：dist/index.html → dist/page.html，并清理其余临时产物。
import { readdirSync, renameSync, rmSync } from 'node:fs'
import { join } from 'node:path'

const dist = join(process.cwd(), 'dist')
renameSync(join(dist, 'index.html'), join(dist, 'page.html'))

for (const name of readdirSync(dist)) {
  if (name !== 'page.html') {
    rmSync(join(dist, name), { recursive: true, force: true })
  }
}
