// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* window 上的入口协议：pywebview 注入 api 并派发 pywebviewready；main.tsx 挂载
   完成后置 __APP_READY__，并初始化 __wl 调试命名空间。 */

interface PywebviewApi {
  [name: string]: ((...args: unknown[]) => Promise<unknown>) | undefined
}

interface Window {
  __APP_READY__?: boolean
  __wl: Record<string, unknown>
  pywebview?: { api: PywebviewApi }
}
