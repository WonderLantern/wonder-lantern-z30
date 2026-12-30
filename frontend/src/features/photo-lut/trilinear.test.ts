// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test } from 'vitest'

import { applyTrilinear } from './trilinear'

const fixturePath = resolve(dirname(fileURLToPath(import.meta.url)), '../../../tests/fixtures/trilinear-ref.json')
const ref = JSON.parse(readFileSync(fixturePath, 'utf-8')) as {
  n: number
  grid: number[][]
  inputs: number[][]
  outputs: number[][]
}

test('与 numpy 参考实现逐分量一致（±1 允许求和顺序噪声）', () => {
  const pixels = new Uint8ClampedArray(ref.inputs.length * 4)
  ref.inputs.forEach(([r, g, b], i) => {
    pixels[i * 4] = r
    pixels[i * 4 + 1] = g
    pixels[i * 4 + 2] = b
    pixels[i * 4 + 3] = 255
  })
  const out = applyTrilinear(pixels, new Float32Array(ref.grid.flat()), ref.n)
  ref.outputs.forEach(([r, g, b], i) => {
    expect(Math.abs(out[i * 4] - r)).toBeLessThanOrEqual(1)
    expect(Math.abs(out[i * 4 + 1] - g)).toBeLessThanOrEqual(1)
    expect(Math.abs(out[i * 4 + 2] - b)).toBeLessThanOrEqual(1)
  })
})

test('n=1 的退化网格所有像素取唯一节点色，alpha 原样保留', () => {
  const pixels = new Uint8ClampedArray([1, 2, 3, 200, 250, 251, 252, 90])
  const out = applyTrilinear(pixels, new Float32Array([12, 200, 34]), 1)
  expect([...out]).toEqual([12, 200, 34, 200, 12, 200, 34, 90])
})

test('返回全新数组且不修改入参', () => {
  const pixels = new Uint8ClampedArray([10, 20, 30, 255, 40, 50, 60, 128])
  const snapshot = [...pixels]
  const out = applyTrilinear(pixels, new Float32Array(17 * 17 * 17 * 3).fill(128), 17)
  expect(out).not.toBe(pixels)
  expect([...pixels]).toEqual(snapshot)
  expect(out[1]).toBe(128)
})

test('网格长度与 n 不符时快速失败', () => {
  expect(() => applyTrilinear(new Uint8ClampedArray(4), new Float32Array(3), 2)).toThrow()
})
