// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两页共用的槽位移动流程 hook：乐观提交（swapSlots 出新表先上屏）、回复守卫
   （票号 / 目录 / 写入代次）、成功 / 失败 / 待授权三路与状态行。桥桩经
   setBridgeForTesting 注入。 */
import { act, renderHook } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import { setBridgeForTesting, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { swapSlots } from './slotAssign';
import { useSlotMove, type SlotMoveOptions } from './useSlotMove';

interface Slot { slot: number; exists: boolean; title?: string }

const SLOTS: Slot[] = Array.from({ length: 16 }, (_, i): Slot =>
  i === 2 ? { slot: 3, exists: true, title: 'Velvia 50' } : i === 4 ? { slot: 5, exists: true, title: 'Mono' } : { slot: i + 1, exists: false });
const SWAPPED = swapSlots(SLOTS, 3, 5);
const MOVED = swapSlots(SLOTS, 3, 7);

function setup() {
  const checkTicket = { current: 0 };
  const writeSeq = { current: 0 };
  const onSlots = vi.fn();
  const onAccess = vi.fn();
  const call = vi.fn(async (): Promise<ApiReply> => ({ ok: true, swapped: true, lut_slots: SWAPPED }));
  setBridgeForTesting({ call } as unknown as BuilderBridge);
  const opts = { method: 'move_lut_slot' as const, slotsKey: 'lut_slots' as const, slots: SLOTS, folder: 'E:\\',
    busy: false, canMove: true, checkTicket, writeSeq, onSlots, onAccess };
  const view = renderHook((o: SlotMoveOptions<Slot>) => useSlotMove(o), { initialProps: opts });
  return { ...view, opts, checkTicket, writeSeq, onSlots, onAccess, call };
}

const flush = async (): Promise<void> => { await act(async () => { await Promise.resolve(); }); };

test('swap：同步乐观提交、置在途、调后端；成功以后端表覆盖并显示「已互换 …」', async () => {
  const t = setup();
  expect(t.result.current.canSwap).toBe(true);
  act(() => t.result.current.swap(3, 5));
  expect(t.onSlots).toHaveBeenNthCalledWith(1, SWAPPED);
  expect(t.result.current.moving).toBe(true);
  expect(t.result.current.canSwap).toBe(false);
  expect(t.call).toHaveBeenCalledWith('move_lut_slot', ['E:\\', 3, 5], undefined);
  expect(t.checkTicket.current).toBe(1);
  await flush();
  expect(t.result.current.moving).toBe(false);
  expect(t.onSlots).toHaveBeenNthCalledWith(2, SWAPPED);
  expect(t.result.current.note).toEqual({ text: '已互换 LUT03「Velvia 50」和 LUT05「Mono」', bad: false });
});

test('swap 到空槽位：目标位填入源记录、源位变空；成功显示「已把 … 移到 …」', async () => {
  const t = setup();
  t.call.mockImplementation(async (): Promise<ApiReply> => ({ ok: true, swapped: false, lut_slots: MOVED }));
  act(() => t.result.current.swap(3, 7));
  expect(t.onSlots).toHaveBeenLastCalledWith(MOVED);
  await flush();
  expect(t.result.current.note).toEqual({ text: '已把 LUT03「Velvia 50」移到 LUT07', bad: false });
});

test('失败：退回发起前的表并红字——回复带的是空表也不拿它用；带错误码走 msgOf，否则包「调整顺序失败：」', async () => {
  const cases: ReadonlyArray<readonly [ApiReply, string]> = [
    [{ ok: false, key: 'move_denied', detail: '', lut_slots: [] }, '没有修改权限：存储卡可能开了写保护，或文件正被其他程序占用。'],
    [{ ok: false, key: 'move_busy', detail: '' }, '正在写入，完成后再调整顺序。'],
    [{ ok: false, key: 'move_stuck', detail: 'E:/Z30/LUT/WLMV0305.TMP' }, '上次调整顺序没有完成，无法自动恢复。请手动处理：E:/Z30/LUT/WLMV0305.TMP'],
    [{ ok: false, detail: 'boom', lut_slots: [] }, '调整顺序失败：boom'],
  ];
  for (const [reply, text] of cases) {
    const t = setup();
    t.call.mockImplementation(async (): Promise<ApiReply> => reply);
    act(() => t.result.current.swap(3, 5));
    await flush();
    expect(t.onSlots).toHaveBeenNthCalledWith(1, SWAPPED);
    expect(t.onSlots).toHaveBeenNthCalledWith(2, SLOTS);
    expect(t.result.current.note).toEqual({ text, bad: true });
    expect(t.result.current.moving).toBe(false);
    t.unmount();
  }
});

test('macOS 待授权：退回发起前的表，交给 onAccess，不显示状态行', async () => {
  const t = setup();
  t.call.mockImplementation(async (): Promise<ApiReply> =>
    ({ ok: false, status: 'access', key: 'card_access', detail: '', lut_slots: [], np3_slots: [] }));
  act(() => t.result.current.swap(3, 5));
  await flush();
  expect(t.onSlots).toHaveBeenLastCalledWith(SLOTS);
  expect(t.onAccess).toHaveBeenCalledTimes(1);
  expect(t.result.current.note).toBeNull();
});

test('门控：写入忙 / 后端没这个方法 / 没有目标目录 → 不可拖且 swap 无动作；同槽、目标越界、源槽为空、在途中 → 忽略', () => {
  for (const patch of [{ busy: true }, { canMove: false }, { folder: '' }]) {
    const t = setup();
    t.rerender({ ...t.opts, ...patch });
    expect(t.result.current.canSwap).toBe(false);
    act(() => t.result.current.swap(3, 5));
    expect(t.onSlots).not.toHaveBeenCalled();
    expect(t.call).not.toHaveBeenCalled();
    t.unmount();
  }
  const t = setup();
  act(() => { t.result.current.swap(3, 3); t.result.current.swap(3, 17); t.result.current.swap(7, 5); });
  expect(t.call).not.toHaveBeenCalled();
  act(() => t.result.current.swap(3, 5));
  act(() => t.result.current.swap(5, 3));
  expect(t.call).toHaveBeenCalledTimes(1);
});

test('守卫：票号被顶掉的回复只复位在途、不动槽位表；换了目标目录状态行清空；clearNote 清空', async () => {
  const t = setup();
  let resolve!: (r: ApiReply) => void;
  t.call.mockImplementation(() => new Promise<ApiReply>(done => { resolve = done; }));
  act(() => t.result.current.swap(3, 5));
  t.checkTicket.current += 1;                        // 期间发起了别的检查或删除
  await act(async () => { resolve({ ok: true, swapped: true, lut_slots: SWAPPED }); });
  expect(t.result.current.moving).toBe(false);
  expect(t.onSlots).toHaveBeenCalledTimes(1);         // 只有乐观提交那一次
  expect(t.result.current.note).toBeNull();
  t.unmount();

  const t2 = setup();
  act(() => t2.result.current.swap(3, 5));
  await flush();
  expect(t2.result.current.note).not.toBeNull();
  t2.rerender({ ...t2.opts, folder: 'F:\\' });
  expect(t2.result.current.note).toBeNull();
  act(() => t2.result.current.swap(5, 3));
  await flush();
  act(() => t2.result.current.clearNote());
  expect(t2.result.current.note).toBeNull();
});

test('守卫：写入代次递增的回复只复位在途、不动槽位表', async () => {
  const t = setup();
  let resolve!: (r: ApiReply) => void;
  t.call.mockImplementation(() => new Promise<ApiReply>(done => { resolve = done; }));
  act(() => t.result.current.swap(3, 5));
  t.writeSeq.current += 1;                           // 期间发起了一次写入
  await act(async () => { resolve({ ok: true, swapped: true, lut_slots: SWAPPED }); });
  expect(t.result.current.moving).toBe(false);
  expect(t.onSlots).toHaveBeenCalledTimes(1);         // 只有乐观提交那一次
  expect(t.result.current.note).toBeNull();
  t.unmount();
});
