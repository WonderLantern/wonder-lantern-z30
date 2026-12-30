// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两页共用的删除流程 hook：确认开关（store 里的 confirm_delete）、确认弹窗状态、
   删除请求与回复守卫（票号 / 写入代次 / 目录）、状态行（含「不再确认」没保存的
   补充说明）与它的清空时机。桥桩经 setBridgeForTesting 注入。 */
import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { appStore, confirmDeleteOn, initialAppState, setConfirmDelete } from '../../state/appStore';
import { useSlotDelete, type SlotDeleteOptions } from './useSlotDelete';

interface Slot { slot: number; exists: boolean; title?: string }

function setup() {
  const checkTicket = { current: 0 };
  const writeSeq = { current: 0 };
  const onSlots = vi.fn();
  const onAccess = vi.fn();
  const call = vi.fn(async (): Promise<ApiReply> => ({ ok: true, lut_slots: [{ slot: 3, exists: false }] }));
  const save = vi.fn(async (): Promise<unknown> => null);
  setBridgeForTesting({ call, save_settings: save } as unknown as BuilderBridge);
  const opts = { method: 'delete_lut_slot' as const, slotsKey: 'lut_slots' as const, folder: 'E:\\', sig: '1:A|3:Velvia 50',
    busy: false, canDelete: true, checkTicket, writeSeq, onSlots, onAccess };
  const view = renderHook((o: SlotDeleteOptions<Slot>) => useSlotDelete(o), { initialProps: opts });
  return { ...view, opts, checkTicket, writeSeq, onSlots, onAccess, call, save };
}

const flush = async (): Promise<void> => { await act(async () => { await Promise.resolve(); }); };

beforeEach(() => {
  appStore.setState(() => initialAppState());
});

test('默认确认开着：requestDelete 只开弹窗；confirmDelete(false) 才调后端，回写槽位表并显示「已删除」', async () => {
  const t = setup();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).toEqual({ slot: 3, title: 'Velvia 50', folder: 'E:\\', sig: '1:A|3:Velvia 50', wseq: 0 });
  expect(t.call).not.toHaveBeenCalled();
  await act(async () => { await t.result.current.confirmDelete(false); });
  // callApi 调 bridge.call(method, args, requestAccess)：桩按实参收到第三个 undefined。
  expect(t.call).toHaveBeenCalledWith('delete_lut_slot', ['E:\\', 3], undefined);
  expect(t.onSlots).toHaveBeenCalledWith([{ slot: 3, exists: false }]);
  expect(t.result.current.note).toEqual({ text: '已删除 LUT03「Velvia 50」', bad: false });
  expect(t.checkTicket.current).toBe(1);
});

test('确认关着：requestDelete 直接删除，不开弹窗', async () => {
  setConfirmDelete(false);
  const t = setup();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).toBeNull();
  await flush();
  expect(t.call).toHaveBeenCalledWith('delete_lut_slot', ['E:\\', 3], undefined);
  expect(t.onSlots).toHaveBeenCalledWith([{ slot: 3, exists: false }]);
});

test('confirmDelete(true)：先存 confirm_delete false 再删除；保存失败照常删除并说明', async () => {
  const t = setup();
  const order: string[] = [];
  t.save.mockImplementation(async () => { order.push('save'); return null; });
  t.call.mockImplementation(async () => {
    order.push('call');
    return { ok: true, lut_slots: [{ slot: 3, exists: false }] };
  });
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t.result.current.confirmDelete(true); });
  expect(t.save).toHaveBeenCalledWith({ confirm_delete: false });
  expect(order).toEqual(['save', 'call']);
  expect(confirmDeleteOn()).toBe(false);
  expect(t.call).toHaveBeenCalledWith('delete_lut_slot', ['E:\\', 3], undefined);
  expect(t.result.current.note).toEqual({ text: '已删除 LUT03「Velvia 50」', bad: false });
  // 保存失败：本次照常删除，状态行补充说明，「不再确认」保持开启（下次仍然询问）。
  setConfirmDelete(true);
  t.save.mockImplementation(async () => ({ ok: false, key: 'failed', detail: 'x' }));
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t.result.current.confirmDelete(true); });
  expect(t.result.current.note).toEqual({ text: '已删除 LUT03「Velvia 50」 · 「不再确认」没有保存：失败：x', bad: false });
  expect(confirmDeleteOn()).toBe(true);
});

test('（补充钉住行为 4）saveNoAsk 失败的两条路：桥缺席、save_settings 抛异常——都不关「不再确认」', async () => {
  // 桥缺席：删除回复也是同形的 failed，状态行红字，开关保持开启。
  const t = setup();
  setBridgeForTesting(null);
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t.result.current.confirmDelete(true); });
  expect(t.result.current.note).toEqual({ text: '失败：Error: bridge unavailable', bad: true });
  expect(t.onSlots).not.toHaveBeenCalled();
  expect(confirmDeleteOn()).toBe(true);
  // save_settings 抛异常：说明 = String(e)，本次照常删除（成功状态行带补充说明）。
  const t2 = setup();
  t2.save.mockRejectedValueOnce(new Error('save gone'));
  act(() => { t2.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t2.result.current.confirmDelete(true); });
  expect(t2.result.current.note).toEqual({ text: '已删除 LUT03「Velvia 50」 · 「不再确认」没有保存：Error: save gone', bad: false });
  expect(t2.call).toHaveBeenCalledWith('delete_lut_slot', ['E:\\', 3], undefined);
  expect(confirmDeleteOn()).toBe(true);
});

test('confirmDelete：saveNoAsk 落盘窗口里目标变了就作废（签名 / 写入代次 / 目录），不发删除请求', async () => {
  // 子场景 A：落盘期间卡内容签名变了（并发移动 / 写入刷新了槽位表）——确认过的东西已经不在了。
  let releaseA!: () => void;
  const a = setup();
  a.save.mockImplementation(() => new Promise<void>(res => { releaseA = res; }));
  act(() => { a.result.current.requestDelete(3, 'Velvia 50'); });
  let doneA!: Promise<void>;
  act(() => { doneA = a.result.current.confirmDelete(true); });
  a.rerender({ ...a.opts, sig: '1:A|4:Provia' });
  await act(async () => { releaseA(); await doneA; });
  expect(a.call).not.toHaveBeenCalled();
  expect(a.onSlots).not.toHaveBeenCalled();
  expect(a.result.current.deleting).toBe(false);
  // 子场景 B：落盘期间写入开始过（writeSeq +1）。（A 的保存成功关掉了「不再确认」，先恢复）
  setConfirmDelete(true);
  let releaseB!: () => void;
  const b = setup();
  b.save.mockImplementation(() => new Promise<void>(res => { releaseB = res; }));
  act(() => { b.result.current.requestDelete(3, 'Velvia 50'); });
  let doneB!: Promise<void>;
  act(() => { doneB = b.result.current.confirmDelete(true); });
  act(() => { b.writeSeq.current += 1; });
  await act(async () => { releaseB(); await doneB; });
  expect(b.call).not.toHaveBeenCalled();
  expect(b.result.current.deleting).toBe(false);
  // 子场景 C：落盘期间目标目录变了（换卡 / 换目标）。
  setConfirmDelete(true);
  let releaseC!: () => void;
  const c = setup();
  c.save.mockImplementation(() => new Promise<void>(res => { releaseC = res; }));
  act(() => { c.result.current.requestDelete(3, 'Velvia 50'); });
  let doneC!: Promise<void>;
  act(() => { doneC = c.result.current.confirmDelete(true); });
  c.rerender({ ...c.opts, folder: 'F:\\' });
  await act(async () => { releaseC(); await doneC; });
  expect(c.call).not.toHaveBeenCalled();
  // 子场景 D：落盘期间写入开始（busy 变真）。弹窗已关、渲染期作废够不着，只有 busyRef 守得住。
  setConfirmDelete(true);
  let releaseD!: () => void;
  const d = setup();
  d.save.mockImplementation(() => new Promise<void>(res => { releaseD = res; }));
  act(() => { d.result.current.requestDelete(3, 'Velvia 50'); });
  let doneD!: Promise<void>;
  act(() => { doneD = d.result.current.confirmDelete(true); });
  d.rerender({ ...d.opts, busy: true });
  await act(async () => { releaseD(); await doneD; });
  expect(d.call).not.toHaveBeenCalled();
  expect(d.result.current.deleting).toBe(false);
});

test('cancelDelete：关弹窗、不发请求', () => {
  const t = setup();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).not.toBeNull();
  act(() => { t.result.current.cancelDelete(); });
  expect(t.result.current.pending).toBeNull();
  expect(t.call).not.toHaveBeenCalled();
});

test('弹窗开着时换了目录 / 卡内容签名变了 / 开始写入 → 弹窗自动关闭', () => {
  const t = setup();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).not.toBeNull();
  t.rerender({ ...t.opts, folder: 'F:\\' });
  expect(t.result.current.pending).toBeNull();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  t.rerender({ ...t.opts, sig: '1:A|4:Provia' });
  expect(t.result.current.pending).toBeNull();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  t.rerender({ ...t.opts, busy: true });
  expect(t.result.current.pending).toBeNull();
  expect(t.call).not.toHaveBeenCalled();
});

test('回复迟到：被重查顶掉或期间开始写入 → 丢弃', async () => {
  // 子场景 A：回复到达前票号被顶掉（重查 / 再次删除都会顶）。
  let release!: (r: ApiReply) => void;
  const t = setup();
  t.call.mockImplementationOnce(() => new Promise<ApiReply>(res => { release = res; }));
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  let done!: Promise<void>;
  act(() => { done = t.result.current.confirmDelete(false); });
  expect(t.call).toHaveBeenCalledOnce();
  act(() => { t.checkTicket.current += 1; });
  release({ ok: true, lut_slots: [{ slot: 3, exists: false }] });
  await act(async () => { await done; });
  expect(t.onSlots).not.toHaveBeenCalled();
  expect(t.result.current.note).toBeNull();
  // 子场景 B：回复到达前写入开始（writeSeq +1）。
  let release2!: (r: ApiReply) => void;
  const t2 = setup();
  t2.call.mockImplementationOnce(() => new Promise<ApiReply>(res => { release2 = res; }));
  act(() => { t2.result.current.requestDelete(3, 'Velvia 50'); });
  let done2!: Promise<void>;
  act(() => { done2 = t2.result.current.confirmDelete(false); });
  act(() => { t2.writeSeq.current += 1; });
  release2({ ok: true, lut_slots: [{ slot: 3, exists: false }] });
  await act(async () => { await done2; });
  expect(t2.onSlots).not.toHaveBeenCalled();
  expect(t2.result.current.note).toBeNull();
});

test('失败：access → onAccess；delete_denied 原样；无错误码 → 「删除失败：…」', async () => {
  // macOS 待授权：交给页面的授权提示，不显示状态行。
  const a = setup();
  a.call.mockResolvedValueOnce({ ok: false, status: 'access', key: 'card_access', detail: '' });
  act(() => { a.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await a.result.current.confirmDelete(false); });
  expect(a.onAccess).toHaveBeenCalledOnce();
  expect(a.result.current.note).toBeNull();
  expect(a.onSlots).not.toHaveBeenCalled();
  // delete_denied 原样（macOS 透传时 detail 为空串也走这条路）。
  const d = setup();
  d.call.mockResolvedValueOnce({ ok: false, key: 'delete_denied', detail: '' });
  act(() => { d.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await d.result.current.confirmDelete(false); });
  expect(d.result.current.note).toEqual({ text: '没有删除权限：存储卡可能开了写保护，或文件正被其他程序占用。', bad: true });
  // 回复不带错误码（旧后端 / 桥异常）：包一层「删除失败：」。
  const n = setup();
  n.call.mockResolvedValueOnce({ ok: false, error: 'locked' });
  act(() => { n.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await n.result.current.confirmDelete(false); });
  expect(n.result.current.note).toEqual({ text: '删除失败：locked', bad: true });
});

test('busy、方法不可用、没有目标目录：requestDelete 不响应', () => {
  const t = setup();
  t.rerender({ ...t.opts, busy: true });
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).toBeNull();
  t.rerender({ ...t.opts, canDelete: false });
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).toBeNull();
  t.rerender({ ...t.opts, folder: '' });
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.pending).toBeNull();
  expect(t.call).not.toHaveBeenCalled();
});

test('clearNote 清空状态行；换了目标目录状态行也清空', async () => {
  const t = setup();
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t.result.current.confirmDelete(false); });
  expect(t.result.current.note).not.toBeNull();
  act(() => { t.result.current.clearNote(); });
  expect(t.result.current.note).toBeNull();
  // 另起一轮删除成功后换了目标目录：上一张卡的「已删除」不留在新目标下面。
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  await act(async () => { await t.result.current.confirmDelete(false); });
  expect(t.result.current.note).not.toBeNull();
  t.rerender({ ...t.opts, folder: 'F:\\' });
  expect(t.result.current.note).toBeNull();
});

test('deleting：发起后为真、回复后为假（直接删除与确认弹窗两条路径）', async () => {
  let resolve!: (r: ApiReply) => void;
  const pending = (): Promise<ApiReply> => new Promise<ApiReply>(done => { resolve = done; });
  setConfirmDelete(false);
  const t = setup();
  t.call.mockImplementation(pending);
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  expect(t.result.current.deleting).toBe(true);
  await act(async () => { resolve({ ok: true, lut_slots: [{ slot: 3, exists: false }] }); });
  expect(t.result.current.deleting).toBe(false);

  setConfirmDelete(true);
  act(() => { t.result.current.requestDelete(3, 'Velvia 50'); });
  t.call.mockImplementation(pending);
  await act(async () => { void t.result.current.confirmDelete(false); });
  expect(t.result.current.deleting).toBe(true);
  await act(async () => { resolve({ ok: true, lut_slots: [{ slot: 3, exists: false }] }); });
  expect(t.result.current.deleting).toBe(false);
});
