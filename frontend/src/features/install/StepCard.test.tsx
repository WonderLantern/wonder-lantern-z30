// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 步骤卡折叠外壳：标题行是折叠按钮（摘要与状态胶囊只在收起时渲染在标题行，
   展开时步骤体替代摘要），序号圆点三态（locked 数字灰 / active 数字主色 /
   done 对勾）。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { StepCard } from './StepCard';

afterEach(cleanup);

test('收起：标题行带摘要与状态胶囊，不渲染步骤体', () => {
  const { container } = render(
    <StepCard n={2} state="done" title="存储卡" summary="E: (NIKON Z 30) · 已安装" badge={{ text: '已安装', tone: 'ok' }} open={false} onToggle={() => undefined}>
      <input aria-label="步骤体" />
    </StepCard>,
  );
  const head = screen.getByRole('button', { expanded: false });
  expect(head.textContent).toContain('存储卡');
  expect(head.textContent).toContain('E: (NIKON Z 30) · 已安装');
  expect(head.textContent).toContain('已安装');
  expect(screen.queryByLabelText('步骤体')).toBeNull();
  expect(container.querySelector('section.step.done:not(.open)')).toBeTruthy();
});

test('展开：没有摘要，渲染步骤体；已完成的序号位是对勾不是数字', () => {
  const { container } = render(
    <StepCard n={2} state="done" title="存储卡" summary="E: · 已安装" badge={null} open onToggle={() => undefined}><span>步骤体</span></StepCard>,
  );
  expect(screen.getByRole('button', { expanded: true }).textContent).toBe('存储卡');
  expect(screen.getByText('步骤体')).toBeTruthy();
  expect(container.querySelector('section.step.done.open')).toBeTruthy();
});

test('当前步显示序号；警示时卡片带 warn；点标题行回调 onToggle；未到步带 locked', () => {
  const onToggle = vi.fn();
  const active = render(<StepCard n={3} state="active" title="选择功能" summary="" badge={null} open warn onToggle={onToggle}>x</StepCard>);
  const head = screen.getByRole('button', { expanded: true });
  expect(head.textContent).toContain('3');
  expect(active.container.querySelector('section.step.active.warn')).toBeTruthy();
  fireEvent.click(head);
  expect(onToggle).toHaveBeenCalledTimes(1);
  cleanup();
  const locked = render(<StepCard n={2} state="locked" title="存储卡" summary="" badge={null} open={false} onToggle={() => undefined}>x</StepCard>);
  expect(locked.container.querySelector('section.step.locked')).toBeTruthy();
});
