// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from 'vitest';

const css = (): string => readFileSync(resolve(process.cwd(), 'src/shared/shared.css'), 'utf8');

function stripComments(text: string): string {
  let out = '';
  let rest = text;
  for (;;) {
    const start = rest.indexOf('/*');
    if (start < 0) return out + rest;
    const end = rest.indexOf('*/', start + 2);
    out += rest.slice(0, start);
    rest = end < 0 ? '' : rest.slice(end + 2);
  }
}

/** 拆出每条选择器（按逗号分开），带上所在的 @media / @supports 前言：`前言#选择器`。 */
function selectorParts(text: string): string[] {
  const out: string[] = [];
  const stack: string[] = [];
  let buf = '';
  for (const ch of stripComments(text)) {
    if (ch === '{') {
      const head = buf.trim();
      buf = '';
      if (head.startsWith('@media') || head.startsWith('@supports')) stack.push(head);
      else {
        stack.push('');
        const scope = stack.filter(Boolean).join(' & ');
        for (const sel of head.split(',')) out.push(`${scope}#${sel.trim()}`);
      }
    } else if (ch === '}') {
      buf = '';
      stack.pop();
    } else buf += ch;
  }
  return out;
}

/** LUT 皮肤选择器 → 云创页孪生选择器的固定映射（与 skinCls 的 token 规则一一对应）。 */
const twin = (part: string): string => part
  .split('.lut-page').join('.np3-page')
  .split('.lut-').join('.np3-')
  .split('.ss-').join('.np3-ss-')
  .split('.panel.pv').join('.panel.np3-pv');

test('LUT 皮肤的每条规则都有云创页孪生选择器（同一 @media 上下文，声明块共用）', () => {
  const parts = new Set(selectorParts(css()));
  const lutScoped = [...parts].filter(part => {
    const sel = part.slice(part.indexOf('#') + 1);
    return (sel.startsWith('.lut-page') || sel.startsWith('.lut-cols'))
      && !sel.includes('.panel.pv .pv-srow') && !sel.includes('.panel.pv .seg');
  });
  // 强度行专属的 5 条不进孪生；其余一条不落
  expect(lutScoped.length).toBeGreaterThan(80);
  for (const part of lutScoped) expect(parts.has(twin(part)), part).toBe(true);
});

test('云创页专属规则：创作者行、文件卡片、删除按钮', () => {
  const text = css();
  const block = (sel: string): string => {
    const at = text.indexOf(`${sel} {`);
    return at < 0 ? '' : text.slice(at, text.indexOf('}', at));
  };
  for (const sel of [
    '.np3-page .np3-ts', '.np3-page .np3-addrow', '.np3-page .np3-fgrid',
    '.np3-page .np3-fmeta', '.np3-page .np3-frow', '.np3-page .np3-frow .in', '.np3-page .np3-frm',
    '.np3-page .np3-fcard.bad', '.np3-page .np3-ss-del',
  ]) expect(block(sel), sel).not.toBe('');
  expect(block('.np3-page .np3-fgrid')).toContain('repeat(auto-fill, minmax(150px, 1fr))');
  expect(block('.np3-page .np3-ss-del')).toContain('cursor: pointer');
});
