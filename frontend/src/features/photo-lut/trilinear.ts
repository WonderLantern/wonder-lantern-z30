// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 三线性插值——旧页 pvApply（src/wl_builder/page.html:1354）的移植。
 * 网格为 n³ 节点、每节点 RGB 三分量（0..255 标度），红色最快（.cube 顺序）；
 * pvApply 直接在 RGB 上插值，无 YCbCr 步骤，此处照搬。返回全新数组，不改入参。 */
export function applyTrilinear(
  pixels: Uint8ClampedArray,
  grid: Float32Array,
  n: number,
): Uint8ClampedArray {
  if (grid.length !== n * n * n * 3) {
    throw new Error(`网格长度与 n 不符：期望 ${n * n * n * 3}，实际 ${grid.length}`)
  }
  const out = new Uint8ClampedArray(pixels) // 拷贝：不动入参，alpha 原样保留
  if (n <= 1) {
    // 退化网格：唯一节点即“中点色”，所有像素取该色（pvApply 的 r|0 在 n=1 下越界，故单列）
    for (let i = 0; i < out.length; i += 4) {
      out[i] = grid[0]
      out[i + 1] = grid[1]
      out[i + 2] = grid[2]
    }
    return out
  }
  const k = (n - 1) / 255
  const dg = n * 3
  const db = n * n * 3
  for (let i = 0; i < out.length; i += 4) {
    const r = pixels[i] * k
    const g = pixels[i + 1] * k
    const b = pixels[i + 2] * k
    const r0 = Math.min(r | 0, n - 2)
    const g0 = Math.min(g | 0, n - 2)
    const b0 = Math.min(b | 0, n - 2)
    const fr = r - r0
    const fg = g - g0
    const fb = b - b0
    const o = r0 * 3 + g0 * dg + b0 * db
    for (let c = 0; c < 3; c++) {
      const p = o + c
      const c00 = grid[p] + (grid[p + 3] - grid[p]) * fr
      const c10 = grid[p + dg] + (grid[p + dg + 3] - grid[p + dg]) * fr
      const c01 = grid[p + db] + (grid[p + db + 3] - grid[p + db]) * fr
      const c11 = grid[p + db + dg] + (grid[p + db + dg + 3] - grid[p + db + dg]) * fr
      const lo = c00 + (c10 - c00) * fg
      const hi = c01 + (c11 - c01) * fg
      out[i + c] = lo + (hi - lo) * fb
    }
  }
  return out
}
