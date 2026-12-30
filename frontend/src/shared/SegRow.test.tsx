// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import { SegRow } from './SegRow';

afterEach(cleanup);

test('tablist 模式：role=tab/aria-selected 结构与滑块层渲染', () => {
  render(
    <SegRow
      mode="tabs"
      label="来源"
      value="b"
      options={[{ key: 'b', label: '内置 2' }, { key: 'c', label: '.cube 文件' }]}
      onChange={() => undefined}
    />,
  );
  expect(screen.getByRole('tablist', { name: '来源' })).toBeTruthy();
  const tabs = screen.getAllByRole('tab');
  expect(tabs.map(x => x.textContent)).toEqual(['内置 2', '.cube 文件']);
  expect(tabs[0]?.className).toBe('seg on');
  expect(tabs[1]?.className).toBe('seg');
  expect(tabs[0]?.getAttribute('aria-selected')).toBe('true');
  expect(tabs[1]?.getAttribute('aria-selected')).toBe('false');
  // 滑块层在（jsdom 尺寸恒 0，位置逻辑由真实浏览器覆盖）
  const thumb = document.querySelector('.seg-thumb');
  expect(thumb).toBeTruthy();
  expect(thumb?.getAttribute('aria-hidden')).toBe('true');
});

test('toggle 模式：aria-pressed；点选回传 key 且选中类迁移', () => {
  const picked: string[] = [];
  render(
    <SegRow
      mode="toggle"
      label="强度"
      value="50"
      options={[{ key: '25', label: '25%' }, { key: '50', label: '50%' }, { key: '100', label: '100%' }]}
      onChange={key => picked.push(key)}
    />,
  );
  expect(screen.getByRole('group', { name: '强度' })).toBeTruthy();
  expect(screen.getByText('50%').className).toBe('seg on');
  expect(screen.getByText('50%').getAttribute('aria-pressed')).toBe('true');
  expect(screen.getByText('25%').getAttribute('aria-pressed')).toBe('false');
  fireEvent.click(screen.getByText('100%'));
  expect(picked).toEqual(['100']);
});

test('disabled 项点击不回传；切换 value 后选中类跟随', () => {
  const picked: string[] = [];
  const opts = [
    { key: 'a', label: 'A' },
    { key: 'b', label: 'B', disabled: true },
  ];
  const { rerender } = render(
    <SegRow mode="toggle" label="g" value="a" options={opts} onChange={key => picked.push(key)} />,
  );
  fireEvent.click(screen.getByText('B'));
  expect(picked).toEqual([]);
  expect((screen.getByText('B') as HTMLButtonElement).disabled).toBe(true);
  rerender(<SegRow mode="toggle" label="g" value="b" options={opts} onChange={key => picked.push(key)} />);
  expect(screen.getByText('B').className).toBe('seg on');
  expect(screen.getByText('A').className).toBe('seg');
});
