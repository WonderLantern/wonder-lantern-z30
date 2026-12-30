// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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

interface DeclBlock { scope: string; sels: string[]; body: string }

/** 拆出每个声明块：所在的 @media / @supports 前言、选择器列表（按逗号分开）、声明体。 */
function declBlocks(text: string): DeclBlock[] {
  const out: DeclBlock[] = [];
  // 开着的外层：@media / @supports 留前言，其余（样式规则）留选择器
  const open: { head: string; atRule: boolean }[] = [];
  let buf = '';
  for (const ch of stripComments(text)) {
    if (ch === '{') {
      const head = buf.trim();
      buf = '';
      open.push({ head, atRule: head.startsWith('@media') || head.startsWith('@supports') });
    } else if (ch === '}') {
      const top = open.pop();
      if (top && !top.atRule) {
        out.push({
          scope: open.filter(o => o.atRule).map(o => o.head).join(' & '),
          sels: top.head.split(',').map(sel => sel.trim()),
          body: buf,
        });
      }
      buf = '';
    } else buf += ch;
  }
  return out;
}

/** 拆出每条选择器（按逗号分开），带上所在的 @media / @supports 前言：`前言#选择器`。 */
function selectorParts(text: string): string[] {
  return declBlocks(text).flatMap(b => b.sels.map(sel => (b.scope ? `${b.scope}#${sel}` : `#${sel}`)));
}

/** 含该选择器的声明块（选择器整项匹配——孪生块里选择器不止一个）；找不到给空串。 */
function blockWith(text: string, sel: string): string {
  const hit = declBlocks(text).find(b => b.sels.includes(sel));
  return hit ? hit.body : '';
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
      && !sel.includes('.panel.pv .seg');
  });
  // 强度档位专属的 3 条不进孪生（云创页没有强度概念）；其余一条不落
  expect(lutScoped.length).toBeGreaterThan(80);
  for (const part of lutScoped) expect(parts.has(twin(part)), part).toBe(true);
});

test('名称行下的第二行两页共用一条规则：云创页 = 创作者，照片 LUT 页 = 写进相机的名字', () => {
  const text = css();
  // 两个选择器写在同一个声明块里（孪生守卫只要求同 @media，这里进一步要求同一条规则）
  const block = declBlocks(text).find(
    b => b.sels.includes('.np3-page .np3-ts') && b.sels.includes('.lut-page .lut-ts'),
  );
  expect(block, '两页的第二行应共用同一声明块').toBeTruthy();
  const body = block!.body;
  // 比名称行小一号、更淡；放不下时省略，不撑破瓦片
  expect(body).toContain('font-size: 10px');
  expect(body).toContain('color: var(--ink-3)');
  expect(body).toContain('white-space: nowrap');
  expect(body).toContain('text-overflow: ellipsis');
});

test('云创页专属规则：文件卡片', () => {
  const text = css();
  const block = (sel: string): string => blockWith(text, sel);
  for (const sel of [
    '.np3-page .np3-addrow', '.np3-page .np3-fgrid',
    '.np3-page .np3-fmeta', '.np3-page .np3-frow', '.np3-page .np3-frow .in', '.np3-page .np3-frm',
    '.np3-page .np3-fcard.bad',
  ]) expect(block(sel), sel).not.toBe('');
  expect(block('.np3-page .np3-fgrid')).toContain('repeat(auto-fill, minmax(150px, 1fr))');
});

test('删除按钮两页共用一条规则：22px 点击区，悬浮红取 token', () => {
  const text = css();
  const block = declBlocks(text).find(b => b.sels.includes('.np3-page .np3-ss-del') && b.sels.includes('.lut-page .ss-del'));
  expect(block, '删除按钮的两个选择器应在同一个声明块里').toBeTruthy();
  for (const decl of ['width: 22px', 'height: 22px', 'cursor: pointer']) expect(block!.body, decl).toContain(decl);
  const hover = blockWith(text, '.lut-page .ss-del:hover');
  expect(hover).toContain('background: var(--bad)');
  expect(blockWith(text, '.np3-page .np3-ss-del:hover')).toBe(hover);
});
