// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* window 上的入口协议：main.tsx 挂载完成后置 __APP_READY__，并初始化 __wl 调试命名空间。 */

interface Window {
  __APP_READY__?: boolean
  __wl: Record<string, unknown>
}
