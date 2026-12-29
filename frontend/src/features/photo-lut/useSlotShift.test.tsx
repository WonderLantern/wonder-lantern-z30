// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* useSlotFlip（FLIP 落位过渡层）hook 级测试：jsdom 无布局，容器与格子节点自建，
   offset 用 Object.defineProperty 注入（configurable，可改值模拟换槽）；renderHook
   驱动重渲染，无依赖数组的 layout effect 每次提交都重读布局。matchMedia 桩照
   App.test.tsx 的模式（用后恢复）；本仓未装 jest-dom，断言全部用原生比较。
   观测手段：FLIP 的 apply 以 transform='' 收尾（反演向量只存在于写入瞬间，内联
   style 事后读回是终态；jsdom cssstyle 还会把 translate(x, 0px) 折叠成 translate(x)），
   故 recordStyleWrites 用记录代理包住 el.style——写入照常落到真实声明，另存流水
   逐条断言写入值与顺序。另有一组 useSlotPreview（拖拽实时让位预览层）契约用例：
   复用同一套容器/offset 注入/写入流水工具，preview 回调经 act 驱动；渲染状态机
   用例（hiddenSource/vacated）另用空容器台架（effect 早退，纯状态断言）。 */
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { RefObject } from 'react';
import type { QueuedLut } from './slotAssign';
import { useSlotFlip, useSlotPreview, type SlotPreview } from './useSlotShift';

/** el.style 的内联写入流水条目（apply/清理各步写入的属性与值，顺序保留）。 */
interface StyleWrite {
  prop: 'transition' | 'transform' | 'opacity';
  value: string;
}

/** 本次测试建过的容器（挂进 body，用后统一摘除）。 */
const containers: HTMLElement[] = [];

function makeContainer(): HTMLElement {
  const container = document.createElement('div');
  document.body.appendChild(container);
  containers.push(container);
  return container;
}

/** 注入/改写布局位置（jsdom 无布局；configurable 才能二次改值模拟换槽）。 */
function setOffset(el: HTMLElement, x: number, y: number): void {
  Object.defineProperty(el, 'offsetLeft', { value: x, configurable: true });
  Object.defineProperty(el, 'offsetTop', { value: y, configurable: true });
}

/** 建一个格子（壳 div[data-slot] > 视觉格 div[data-mid]，嵌套两层，与组件 DOM 同构；
    jsdom 无布局，offset 注入壳与视觉格两层——真实 DOM 里视觉格填满壳、offset 一致）：
    有 mid 返回视觉格（FLIP/预览的写入落在它身上），无 mid 返回壳。 */
function addCell(
  container: HTMLElement,
  mid: string | null,
  slot: number | null,
  x: number,
  y: number,
): HTMLElement {
  const shell = document.createElement('div');
  if (slot !== null) shell.setAttribute('data-slot', String(slot));
  const face = document.createElement('div');
  if (mid !== null) face.setAttribute('data-mid', mid);
  shell.appendChild(face);
  setOffset(shell, x, y);
  setOffset(face, x, y);
  container.appendChild(shell);
  return mid !== null ? face : shell;
}

/** 用记录代理包住 el 的 style：真实写入照常落到 cssstyle，另存一份写入流水。
    （实例上重定义 style 存取器遮蔽原型同名 getter，仅本测试实例生效。） */
function recordStyleWrites(el: HTMLElement): StyleWrite[] {
  const log: StyleWrite[] = [];
  const proxied = new Proxy(el.style, {
    get(target, prop) {
      const value = Reflect.get(target, prop);
      return typeof value === 'function' ? value.bind(target) : value;
    },
    set(target, prop, value) {
      if (prop === 'transition' || prop === 'transform' || prop === 'opacity') {
        log.push({ prop, value: String(value) });
      }
      return Reflect.set(target, prop, value);
    },
  });
  Object.defineProperty(el, 'style', { get: (): CSSStyleDeclaration => proxied, configurable: true });
  return log;
}

/** 一套 hook 台架：容器 + 外部可控的 skipRef + 挂载（挂载即首次提交，只记基线）。 */
function makeRig(): {
  container: HTMLElement;
  skipRef: RefObject<ReadonlySet<string>>;
  mount: () => { rerender: () => void; unmount: () => void };
} {
  const container = makeContainer();
  const skipRef: RefObject<ReadonlySet<string>> = { current: new Set() };
  const containerRef: RefObject<HTMLElement | null> = { current: container };
  return {
    container,
    skipRef,
    mount: () => {
      const view = renderHook(() => useSlotFlip(containerRef, skipRef));
      return { rerender: view.rerender, unmount: view.unmount };
    },
  };
}

/** 一轮反演应用的完整写入序列（行为逐条钉死的四步）。 */
function flipWrites(vector: string): StyleWrite[] {
  return [
    { prop: 'transition', value: 'none' },
    { prop: 'transform', value: vector },
    { prop: 'transition', value: 'transform 200ms ease-out' },
    { prop: 'transform', value: '' },
  ];
}

/** 一轮落位渐显的完整写入序列（与反演应用同构的四步，属性换成 opacity）。 */
function fadeWrites(): StyleWrite[] {
  return [
    { prop: 'transition', value: 'none' },
    { prop: 'opacity', value: '0' },
    { prop: 'transition', value: 'opacity 200ms ease-out' },
    { prop: 'opacity', value: '' },
  ];
}

afterEach(() => {
  cleanup();
  for (const c of containers.splice(0)) c.remove();
});

test('初次提交只记基线：renderHook 后零写入，无 transition/transform 残留', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const slotBox = addCell(rig.container, null, 3, 312, 0);
  const logA = recordStyleWrites(a);
  const logBox = recordStyleWrites(slotBox);
  rig.mount();
  expect(logA).toEqual([]);
  expect(logBox).toEqual([]);
  expect(a.style.transition).toBe('');
  expect(a.style.transform).toBe('');
  expect(slotBox.style.transition).toBe('');
  expect(slotBox.style.transform).toBe('');
});

test('成员换槽：反演向量 = 旧 − 新，四步写入序列与终态过渡声明落上', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount();
  setOffset(a, 100, 0); // 换槽：布局位置 200 → 100
  rerender();
  // 旧(200,0) − 新(100,0) = (100,0)：写入串即 brief 钉的 'translate(100px, 0px)'
  expect(log).toEqual(flipWrites('translate(100px, 0px)'));
  // 终态：过渡声明保留（transition 驱动归零动画），transform 已清空
  expect(a.style.transition).toBe('transform 200ms ease-out');
  expect(a.style.transform).toBe('');
});

test('过渡结束清理：MOTION_MS(200) 到点 transition 清空（transform 已是空串）', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount();
  vi.useFakeTimers();
  try {
    setOffset(a, 100, 0);
    rerender();
    expect(a.style.transition).toBe('transform 200ms ease-out');
    vi.advanceTimersByTime(200);
    // 清理只有一条写入（transition ''），到点前无任何多余写入
    expect(log).toEqual([...flipWrites('translate(100px, 0px)'), { prop: 'transition', value: '' }]);
    expect(a.style.transition).toBe('');
    expect(a.style.transform).toBe('');
  } finally {
    vi.useRealTimers();
  }
});

test('动画中再触发：旧清理定时器被替换，新 transform 基于新布局位置（Review Focus 1）', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount();
  vi.useFakeTimers();
  try {
    setOffset(a, 100, 0);
    rerender();
    expect(log).toEqual(flipWrites('translate(100px, 0px)'));
    // 不 advance 定时器——动画进行中布局再次变化（快速连续操作）
    setOffset(a, 300, 40);
    rerender();
    // 旧(100,0) − 新(300,40) = (-200,-40)：基于新注入的布局位置，不受在飞 transform 污染
    expect(log).toEqual([
      ...flipWrites('translate(100px, 0px)'),
      ...flipWrites('translate(-200px, -40px)'),
    ]);
    expect(a.style.transition).toBe('transform 200ms ease-out');
    vi.advanceTimersByTime(200);
    // 只剩新一轮清理生效：全程恰一条清理写入（旧定时器若未替换会出现第二条）
    expect(log).toEqual([
      ...flipWrites('translate(100px, 0px)'),
      ...flipWrites('translate(-200px, -40px)'),
      { prop: 'transition', value: '' },
    ]);
    expect(a.style.transition).toBe('');
    expect(a.style.transform).toBe('');
  } finally {
    vi.useRealTimers();
  }
});

test('reduced motion：零视觉写入、基线照常更新，恢复后动画照常（Review Focus 2）', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount();
  const w = window as unknown as { matchMedia?: unknown };
  w.matchMedia = vi.fn(() => ({
    matches: true,
    addEventListener: (): void => undefined,
    removeEventListener: (): void => undefined,
  }));
  try {
    setOffset(a, 100, 0);
    rerender();
    expect(log).toEqual([]); // reduce 提交零写入（transition/transform 都不碰）
  } finally {
    delete w.matchMedia; // 恢复 jsdom 自带（App.test.tsx:408 同款）
  }
  // 基线在 reduce 提交里照常更新成 (100,0)：恢复后 100→300 的反演是 −200 而非 −100
  setOffset(a, 300, 0);
  rerender();
  expect(log).toEqual(flipWrites('translate(-200px, 0px)'));
  expect(a.style.transition).toBe('transform 200ms ease-out');
});

test('页面隐藏：整轮跳过零写入、基线不毒化，恢复后照常动画（切页假飞入回归）', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount(); // 可见提交：基线 (200,0)
  // 模拟切页隐藏（App 四页常驻、hidden=display:none）：布局读数归 0；jsdom 用
  // checkVisibility 桩表达「无布局」（真实浏览器该调用在祖先 display:none 时为 false）
  Object.defineProperty(rig.container, 'checkVisibility', { value: (): boolean => false, configurable: true });
  setOffset(a, 0, 0);
  rerender();
  // 隐藏提交必须整轮跳过：零写入（无守卫时此处会写入一轮不可见反演）且基线不动
  expect(log).toEqual([]);
  // 模拟切回：hidden 移除、布局恢复真实坐标（位置其实没变过）
  Object.defineProperty(rig.container, 'checkVisibility', { value: (): boolean => true, configurable: true });
  setOffset(a, 200, 0);
  rerender();
  // 基线未被毒化成 (0,0)：位置没变 → 无动画（毒化时会写出 translate(-200px, 0px) 假飞入）
  expect(log).toEqual([]);
  expect(a.style.transition).toBe('');
  expect(a.style.transform).toBe('');
  // 基线仍是挂载时的 (200,0)：此后真实换槽照常播放
  setOffset(a, 100, 0);
  rerender();
  expect(log).toEqual(flipWrites('translate(100px, 0px)'));
  expect(a.style.transition).toBe('transform 200ms ease-out');
});

test('skipRef 消费即清：跳过的成员无动画，集合读后即空（Review Focus 4 后半）', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender } = rig.mount();
  rig.skipRef.current = new Set(['a']);
  setOffset(a, 100, 0);
  rerender();
  expect(rig.skipRef.current.size).toBe(0);
  expect(log).toEqual([]); // 被 skip 的成员零写入
  expect(a.style.transition).toBe('');
  expect(a.style.transform).toBe('');
});

test('卸载：unmount 后定时器不再触发，advance 不抛错且无写入', () => {
  const rig = makeRig();
  const a = addCell(rig.container, 'a', 2, 200, 0);
  const log = recordStyleWrites(a);
  const { rerender, unmount } = rig.mount();
  vi.useFakeTimers();
  try {
    setOffset(a, 100, 0);
    rerender();
    expect(log).toEqual(flipWrites('translate(100px, 0px)'));
    unmount();
    expect(() => vi.advanceTimersByTime(200)).not.toThrow();
    // 清理定时器已随卸载取消：到点不再碰（已脱离的）节点，流水不新增
    expect(log).toEqual(flipWrites('translate(100px, 0px)'));
    expect(a.style.transition).toBe('transform 200ms ease-out');
  } finally {
    vi.useRealTimers();
  }
});

/* ── useSlotPreview（拖拽实时让位预览层）契约用例 ─────────────────────────── */

/** useSlotPreview 台架：挂到给定容器（displayed/cardSlots 由调用方给），
    返回预览 API。挂载提交 targets 为空的基线 tick，无任何写入。 */
function mountPreview(
  containerRef: RefObject<HTMLElement | null>,
  displayed: readonly QueuedLut[],
  cardSlots: ReadonlySet<number> = new Set<number>(),
): SlotPreview {
  return renderHook(() => useSlotPreview(containerRef, displayed, cardSlots)).result.current;
}

/** 预览契约公共 displayed：a@2,b@3,c@4（与组件级用例同队形）。 */
const PREVIEW_QUEUE: readonly QueuedLut[] = [
  { id: 'a', slot: 2 },
  { id: 'b', slot: 3 },
  { id: 'c', slot: 4 },
];

test('预览 I：dragFrom 未设时 onHover 全程 no-op——零 style 写入、不抛错（外来拖拽）', () => {
  const container = makeContainer();
  const containerRef: RefObject<HTMLElement | null> = { current: container };
  const a = addCell(container, 'a', 2, 100, 0);
  const b = addCell(container, 'b', 3, 212, 0);
  const c = addCell(container, 'c', 4, 324, 0);
  const slot5 = addCell(container, null, 5, 436, 0);
  const preview = mountPreview(containerRef, PREVIEW_QUEUE);
  const logs = [a, b, c, slot5].map(recordStyleWrites);
  expect(() => act(() => preview.onHover(4))).not.toThrow();
  for (const log of logs) expect(log).toEqual([]);
});

test('预览 J：onDragDone 把被预览成员交接 skipRef，FLIP 提交消费即清且跳过动画', () => {
  const container = makeContainer();
  const containerRef: RefObject<HTMLElement | null> = { current: container };
  addCell(container, 'a', 2, 100, 0);
  addCell(container, 'b', 3, 212, 0);
  const c = addCell(container, 'c', 4, 324, 0);
  addCell(container, null, 5, 436, 0);
  // 两 hook 接力：同一 skipRef 实例（preview 产出 → FLIP 消费）、containerRef 同指一容器
  const preview = mountPreview(containerRef, PREVIEW_QUEUE);
  const logC = recordStyleWrites(c);
  const flip = renderHook(() => useSlotFlip(containerRef, preview.skipRef));
  act(() => preview.onDragStartFrom(2));
  act(() => preview.onHover(4));
  // 预览写入：c 被挤到槽5（436 − 324 = 112）
  expect(logC).toEqual([
    { prop: 'transition', value: 'transform 200ms ease-out' },
    { prop: 'transform', value: 'translate(112px, 0px)' },
  ]);
  act(() => preview.onDragDone());
  // 复位 + 交接：被预览成员 id 集合进 skipRef
  expect(logC).toEqual([
    { prop: 'transition', value: 'transform 200ms ease-out' },
    { prop: 'transform', value: 'translate(112px, 0px)' },
    { prop: 'transform', value: '' },
  ]);
  expect(preview.skipRef.current.has('c')).toBe(true);
  expect(preview.skipRef.current.size).toBe(1);
  // 换槽落位（c 324 → 436）后 FLIP 提交：skipRef 消费即清，c 被跳过零写入
  setOffset(c, 436, 0);
  flip.rerender();
  expect(preview.skipRef.current.size).toBe(0);
  expect(logC).toEqual([
    { prop: 'transition', value: 'transform 200ms ease-out' },
    { prop: 'transform', value: 'translate(112px, 0px)' },
    { prop: 'transform', value: '' },
  ]);
  expect(c.style.transform).toBe('');
});

/* ── SlotPreview 渲染状态机（hiddenSource / vacated，渲染式通道）——状态契约：
   dragStart 不置位（浏览器在 dragstart 处理器返回后才截取原生拖拽幽灵快照，先
   隐藏 = 隐形幽灵）；首次 onHover 置位——targets 非空（占位目标）→ vacated =
   {来源,目标}，否则 {来源}，hiddenSource 恒 = 来源；onDragDone 双双清空；去重
   早退不置位（引用不变 → React bail out → effect 不空跑）。状态机不关心
   transform 应用，容器为空引用（effect 早退零写入）即可。 ── */

/** 状态机用例公共队列：a@1,b@2（槽2 = 占位目标，槽3 = 空槽）。 */
const STATE_QUEUE: readonly QueuedLut[] = [
  { id: 'a', slot: 1 },
  { id: 'b', slot: 2 },
];

/** 带渲染状态观测的预览台架：返回 renderHook 的 result——current 恒为最新值。
    回调闭包读 ref 恒可用；hiddenSource/vacated 渲染状态须每次取 result.current。 */
function mountPreviewState(
  displayed: readonly QueuedLut[],
  cardSlots: ReadonlySet<number> = new Set<number>(),
): { current: SlotPreview } {
  const containerRef: RefObject<HTMLElement | null> = { current: null };
  return renderHook(() => useSlotPreview(containerRef, displayed, cardSlots)).result;
}

test('dragStart 只记来源不置位状态（幽灵快照在其后截取）', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  expect(state.current.hiddenSource).toBeNull();
  expect(state.current.vacated.size).toBe(0);
});

test('首次悬停占位目标：hiddenSource=来源，vacated={来源,目标}', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onHover(2)); // a@1 插入占位槽2：b 被挤到槽3，targets 非空
  expect(state.current.hiddenSource).toBe(1);
  expect([...state.current.vacated].sort()).toEqual([1, 2]);
});

test('悬停空槽目标：vacated 仅 {来源}（空格自身已有虚线视觉）', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onHover(3)); // 槽3 空闲：直接移动，targets 空
  expect(state.current.hiddenSource).toBe(1);
  expect([...state.current.vacated].sort()).toEqual([1]);
});

test('悬停来源槽自身：targets 为空，vacated 仅 {来源}', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onHover(1));
  expect(state.current.hiddenSource).toBe(1);
  expect([...state.current.vacated].sort()).toEqual([1]);
});

test('onDragDone 清空两个状态', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onHover(2));
  expect(state.current.hiddenSource).toBe(1);
  expect(state.current.vacated.size).toBe(2);
  act(() => state.current.onDragDone());
  expect(state.current.hiddenSource).toBeNull();
  expect(state.current.vacated.size).toBe(0);
});

test('外来拖拽悬停不置位状态', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onHover(2)); // 未 dragStart：no-op
  expect(state.current.hiddenSource).toBeNull();
  expect(state.current.vacated.size).toBe(0);
});

test('去重早退不置位：同目标重复悬停 vacated 引用不变（effect 不空跑）', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onHover(2));
  const first = state.current.vacated;
  act(() => state.current.onHover(2)); // 去重：no-op，渲染状态引用不变
  expect(state.current.vacated).toBe(first);
  expect(state.current.hiddenSource).toBe(1);
});

/* ── 落位渐显交接（dropRef）：真实 drop 且本轮确有本组件发起的拖拽时，onDragDone
   把拖动者 id 写入 dropRef；FLIP 下一提交消费即清（读到即置 null，无论是否用上），
   该成员确有换槽时免滑动、改渐显。无效落位（dragend 取消 / 外来拖拽 / 找不到拖动
   者）不写；残留的旧交接一次提交自愈（拖动者下一提交未换槽则不渐显，由 FLIP 消费
   掉，hook 不动它）。 ── */

test('onDragDone(true)：dropRef 写入拖动者 id', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onDragDone(true));
  expect(state.current.dropRef.current).toEqual({ id: 'a' });
});

test('dragend 路径（非 drop）不写也不清 dropRef', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragStartFrom(1));
  act(() => state.current.onDragDone(true)); // 先真实 drop（写入）
  const held = state.current.dropRef.current;
  act(() => state.current.onDragStartFrom(1)); // 新一轮拖拽
  act(() => state.current.onDragDone()); // dragend 取消路径
  // dropRef 保持上一份（由 FLIP 消费，hook 不动它）
  expect(state.current.dropRef.current).toBe(held);
  expect(state.current.dropRef.current).toEqual({ id: 'a' });
});

test('外来拖拽（未 dragStart）真实 drop 不写 dropRef', () => {
  const state = mountPreviewState(STATE_QUEUE);
  act(() => state.current.onDragDone(true)); // 未 dragStart：不写
  expect(state.current.dropRef.current).toBeNull();
});

/* ── 卡上源（onDragStartCard）：来源从「来源槽位」升级为 sourceRef（槽位 + 是否
   卡上），让位目标按来源类型分流——卡上源走 cardPreviewTargets（目标成员让到源
   位），真实 drop 收尾 dropRef 用最近悬停槽的新标识（cardSlotMid(最近悬停槽位)）；
   互换落位经 noteSwap 写换槽表（新标识 → 旧标识）交 FLIP 的 invertDeltas 消费
   （读到即置 null，契约同 skipRef/dropRef），跳过名单按「新标识换回的旧标识」
   判断。 ── */

test('卡上源拖到卡上格：目标成员让到源位、两格腾空；收尾时拖动者按目标槽的新标识交接渐显', () => {
  const container = makeContainer();
  addCell(container, 'c:3', 3, 0, 0);
  const writes = recordStyleWrites(addCell(container, 'c:5', 5, 200, 0));
  const view = renderHook(() => useSlotPreview({ current: container }, [], new Set([3, 5])));
  const p = () => view.result.current;
  act(() => p().onDragStartCard(3));
  expect(p().sourceRef.current).toEqual({ slot: 3, card: true });
  act(() => p().onHover(5));
  expect(new Set(p().vacated)).toEqual(new Set([3, 5]));
  expect(p().hiddenSource).toBe(3);
  expect(writes).toContainEqual({ prop: 'transform', value: 'translate(-200px, 0px)' });
  act(() => p().onDragDone(true));
  expect(p().dropRef.current).toEqual({ id: 'c:5' });
  expect([...p().skipRef.current]).toEqual(['c:5']);
  expect(p().sourceRef.current).toBeNull();
});

test('卡上源拖到空格：没有成员让位，只腾空源格，渐显交接的是空格的新标识', () => {
  const container = makeContainer();
  addCell(container, 'c:3', 3, 0, 0);
  const view = renderHook(() => useSlotPreview({ current: container }, [], new Set([3, 5])));
  const p = () => view.result.current;
  act(() => p().onDragStartCard(3));
  act(() => p().onHover(7));
  expect([...p().vacated]).toEqual([3]);
  act(() => p().onDragDone(true));
  expect(p().dropRef.current).toEqual({ id: 'c:7' });
  expect(p().skipRef.current.size).toBe(0);
});

test('noteSwap + FLIP：换槽表让拖动者从旧位滑入，被预览过的那格直落；表读到即清', () => {
  // 无 dropRef 交接的兜底路径（如测试桩直发 drop）：拖动者照基线反演从旧位滑入，
  // 真实拖拽有交接时改渐显（见落位渐显小节）。
  const container = makeContainer();
  addCell(container, 'c:3', 3, 0, 0);
  addCell(container, 'c:5', 5, 200, 0);
  const skipRef: RefObject<ReadonlySet<string>> = { current: new Set() };
  const swapRef: RefObject<ReadonlyMap<string, string> | null> = { current: null };
  const containerRef: RefObject<HTMLElement | null> = { current: container };
  const view = renderHook(() => useSlotFlip(containerRef, skipRef, undefined, swapRef));
  // 首次提交只记基线。互换后两个位置的标识对调：节点不动，靠换槽表说明谁从哪来
  const face3 = recordStyleWrites(container.querySelector('[data-mid="c:3"]') as HTMLElement);
  const face5 = recordStyleWrites(container.querySelector('[data-mid="c:5"]') as HTMLElement);
  swapRef.current = new Map([['c:5', 'c:3'], ['c:3', 'c:5']]);
  skipRef.current = new Set(['c:5']);   // 被预览让位的是「原 c:5」，现在叫 c:3
  view.rerender();
  expect(swapRef.current).toBeNull();
  expect(face3).toEqual([]);                                  // 已在位：直落
  expect(face5).toEqual(flipWrites('translate(-200px, 0px)')); // 拖动者：从槽 3 的旧位滑入
});

test('useSlotFlip 消费 dropRef：提交后置 null；成员未换槽也照样消费（无渐显）', () => {
  const container = makeContainer();
  const containerRef: RefObject<HTMLElement | null> = { current: container };
  const a = addCell(container, 'a', 1, 100, 0);
  const logA = recordStyleWrites(a);
  // 两 hook 接力：同一 skipRef/dropRef 实例（preview 产出 → FLIP 消费）、containerRef 同指一容器
  const preview = mountPreview(containerRef, STATE_QUEUE);
  const flip = renderHook(() => useSlotFlip(containerRef, preview.skipRef, preview.dropRef));
  // dropRef 写入走真实交接 API：dragStart + drop
  act(() => preview.onDragStartFrom(1));
  act(() => preview.onDragDone(true));
  expect(preview.dropRef.current).toEqual({ id: 'a' });
  // A 换槽（100 → 212）提交：FLIP 消费 dropRef，落位改渐显（松手点起飞已废止）
  setOffset(a, 212, 0);
  flip.rerender();
  expect(preview.dropRef.current).toBeNull(); // 消费即清
  expect(logA).toEqual(fadeWrites());
  // 无动画路径（成员未换槽，deltas 为空）：dropRef 照样消费置 null，零新增写入
  act(() => preview.onDragStartFrom(1));
  act(() => preview.onDragDone(true));
  flip.rerender();
  expect(preview.dropRef.current).toBeNull();
  expect(logA).toEqual(fadeWrites()); // 累计流水无新增（渐显不重播）
});

/* ── 落位渐显（P4 松手点起飞废止，用户裁定 2026-12-28）：确有换槽的拖动者不再
   从松手点/旧位滑入，改为在新槽位 opacity 0→1 渐显（时长/缓动与落位过渡一致）；
   其余换槽成员照常滑动；无效落位（无提交，deltas 不含拖动者）不渐显，消费即清
   与一次提交自愈不变。 ── */

test('落位渐显：确有换槽的拖动者零 transform 写入，改为 opacity 四步渐显', () => {
  const container = makeContainer();
  const a = addCell(container, 'a', 1, 100, 0);
  const logA = recordStyleWrites(a);
  const skipRef: RefObject<ReadonlySet<string>> = { current: new Set() };
  const dropRef: RefObject<{ id: string } | null> = { current: null };
  const view = renderHook(() => useSlotFlip({ current: container }, skipRef, dropRef));
  dropRef.current = { id: 'a' }; // 真实拖拽落位交接
  setOffset(a, 212, 0);
  view.rerender();
  expect(dropRef.current).toBeNull(); // 消费即清不变
  expect(logA).toEqual(fadeWrites()); // 无任何 transform 写入，只有 opacity 渐显
  expect(a.style.transition).toBe('opacity 200ms ease-out');
  expect(a.style.opacity).toBe(''); // 终态：内联 opacity 清空（回到声明值）
});

test('落位渐显清理：MOTION_MS(200) 到点 transition 清空', () => {
  const container = makeContainer();
  const a = addCell(container, 'a', 1, 100, 0);
  const logA = recordStyleWrites(a);
  const dropRef: RefObject<{ id: string } | null> = { current: null };
  const view = renderHook(() => useSlotFlip({ current: container }, { current: new Set() }, dropRef));
  vi.useFakeTimers();
  try {
    dropRef.current = { id: 'a' };
    setOffset(a, 212, 0);
    view.rerender();
    expect(a.style.transition).toBe('opacity 200ms ease-out');
    vi.advanceTimersByTime(200);
    expect(logA).toEqual([...fadeWrites(), { prop: 'transition', value: '' }]);
    expect(a.style.transition).toBe('');
  } finally {
    vi.useRealTimers();
  }
});

test('落位渐显不误伤：同提交其余换槽成员照常滑动', () => {
  const container = makeContainer();
  const a = addCell(container, 'a', 1, 100, 0);
  const b = addCell(container, 'b', 2, 300, 0);
  const logA = recordStyleWrites(a);
  const logB = recordStyleWrites(b);
  const dropRef: RefObject<{ id: string } | null> = { current: null };
  const view = renderHook(() => useSlotFlip({ current: container }, { current: new Set() }, dropRef));
  dropRef.current = { id: 'a' };
  setOffset(a, 212, 0);
  setOffset(b, 100, 0);
  view.rerender();
  expect(logA).toEqual(fadeWrites()); // 拖动者：渐显
  expect(logB).toEqual(flipWrites('translate(200px, 0px)')); // 其余成员：照常滑动（300→100）
});
