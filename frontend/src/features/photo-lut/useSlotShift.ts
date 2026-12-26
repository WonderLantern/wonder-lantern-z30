// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位架动画层（hooks）：useSlotFlip = FLIP 落位过渡。格子 key 含槽位号，成员换槽
   即销毁重建节点，CSS transition 无旧位可过渡——FLIP 不依赖节点存活：每次提交读
   容器成员的布局位置（offsetLeft/offsetTop，不受 transform 影响，动画进行中再测也
   取不到中间态），与上次提交对比，对换槽成员的新节点施加反演 transform 再过渡归零。
   useSlotPreview = 拖拽实时让位预览，两条通道互不越界（设计 §3 React 协作纪律）：
   命令式通道——dragOver 有效落点时把被挤成员平移到目标槽位（纯视觉，不改状态），
   目标变化才重算去重；dragend/drop 复位并把被预览成员 id 写入 skipRef——FLIP 对
   这些成员直落免动画（它们已与最终位重合），读取一次后立即清空（消费即清）；drop
   带松手点视口坐标时另把拖动者 id + 坐标原值写入 dropRef——FLIP 对该成员改用松手
   点起始向量（P4 松手点吸附，居中对齐光标），同为消费即清；无效落位残留一次提交
   自愈（拖动者下一提交未换槽则向量作废）；
   渲染式通道——hiddenSource（源格视觉格应 opacity 0 的槽位号）与 vacated（应显示
   空槽内衬的槽位号集合）随状态重渲染，由组件声明式消费，单一事实来源。transform/
   transition 全内联命令式写入，组件只声明渲染态对应的样式属性——React 只 diff
   自己声明的属性，命令式写入跨重渲染存活。渲染状态不在 dragStart 置位（浏览器在
   dragstart 处理器返回后才截取原生拖拽幽灵快照，先隐藏 = 隐形幽灵），首次 onHover
   才置位。零新增 CSS。 */
import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import type { QueuedLut } from './slotAssign';
import {
  dropStartDelta,
  invertDeltas,
  MOTION_EASE,
  MOTION_MS,
  previewDeltas,
  previewTargets,
  prefersReducedMotion,
  readSlotLayout,
  type SlotPos,
} from './slotShift';

/** FLIP 落位过渡：每次提交（useLayoutEffect 无依赖数组）读取容器内成员布局位置，
    与上次提交对比，换槽成员施加反演 transform 播放 MOTION_MS 过渡。
    skipRef：本次提交跳过动画的成员 id 集合——读取一次后立即清空（消费即清）。
    dropRef（可选，P4 松手点吸附）：拖动者落位起点交接 {成员 id, 松手点视口坐标原值}
    ——同为消费即清（读到即置 null，无论本轮是否用上）；对该成员用 dropStartDelta
    从松手点起飞的起始向量覆盖基线反演（其余成员照旧），无效落位残留一次提交自愈
    （拖动者下一提交未换槽则向量作废）。
    prefersReducedMotion() 为真时只更新基线、不做任何视觉。 */
export function useSlotFlip(
  containerRef: RefObject<HTMLElement | null>,
  skipRef: RefObject<ReadonlySet<string>>,
  dropRef?: RefObject<{ id: string; x: number; y: number } | null>,
): void {
  const prevPos = useRef<ReadonlyMap<string, SlotPos>>(new Map());
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined; // 未挂载：只跳过，不抛错
    const layout = readSlotLayout(container);
    const posTable = new Map<string, SlotPos>();
    for (const [id, entry] of layout.byMember) posTable.set(id, entry.pos);
    const skipIds = skipRef.current;
    skipRef.current = new Set(); // 消费即清：读到本次集合后立即换空
    const deltas = invertDeltas(prevPos.current, posTable);
    // P4 松手点吸附交接：dropRef 消费即清（读到即置 null——无论本轮是否用上，无效
    // 落位残留一次提交自愈）。覆盖放在 skip 删除之后：拖动者从不被预览
    // （previewTargets 排除拖动者自身），不在 skipIds 里，覆盖必然生效。此刻视觉格
    // transform 为空（预览复位已保证），getBoundingClientRect 即布局位——全程视口
    // 坐标相减，不碰 offsetParent（滚动/跨行安全）；reduce 模式照旧整轮丢弃视觉
    // （向量已消费，自愈）。
    const drop = dropRef?.current ?? null;
    if (dropRef) dropRef.current = null;
    for (const id of skipIds) deltas.delete(id);
    if (drop && deltas.has(drop.id) && !prefersReducedMotion()) {
      const entry = layout.byMember.get(drop.id);
      if (entry) {
        const rect = entry.el.getBoundingClientRect();
        deltas.set(drop.id, dropStartDelta(drop, rect));
      }
    }
    prevPos.current = posTable; // 基线照常更新（reduce 下亦然，关闭后动画恢复）
    if (prefersReducedMotion() || deltas.size === 0) return undefined;
    const moved = applyFlip(layout.byMember, deltas);
    timerRef.current = setTimeout(() => {
      for (const el of moved) el.style.transition = '';
    }, MOTION_MS);
    return () => {
      if (timerRef.current !== null) {
        clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
  });
}

/** FLIP 三步应用：none + 反演 transform → 强制回流 → 过渡声明 + transform 归零。
    返回本轮被动画的节点——清理定时器到点逐个把 transition 清空（transform 已是 ''）。 */
function applyFlip(
  byMember: ReadonlyMap<string, { pos: SlotPos; el: HTMLElement }>,
  deltas: ReadonlyMap<string, SlotPos>,
): HTMLElement[] {
  const moved: HTMLElement[] = [];
  for (const [id, d] of deltas) {
    const entry = byMember.get(id);
    if (!entry) continue;
    entry.el.style.transition = 'none';
    entry.el.style.transform = `translate(${d.x}px, ${d.y}px)`;
    void entry.el.offsetWidth; // 强制回流：先让 'none' 生效，再换上真实过渡
    entry.el.style.transition = `transform ${MOTION_MS}ms ${MOTION_EASE}`;
    entry.el.style.transform = '';
    moved.push(entry.el);
  }
  return moved;
}

/** 拖拽实时让位预览（两条通道）：命令式——dragStart 记录来源（不触发渲染），
    dragOver 有效落点时 previewTargets 算假想挤占并对被挤成员当前节点施加目标位
    transform（纯视觉，不改任何状态）；目标不变去重；dragend/drop 清除并把被预览
    成员 id 集合写入 skipRef（FLIP 对这些成员直落免动画——它们已与最终位重合）。
    渲染式——hiddenSource/vacated 供组件声明源格 opacity 与空槽内衬，与命令式
    transform 互不越界（组件只声明这两个渲染态对应的样式属性，transform 命令式
    写入跨重渲染存活）。displayed 就是 LutSlotRack 的 queue prop（QueuedCell 结构
    兼容 QueuedLut）。 */
export interface SlotPreview {
  /** 源格视觉格应 opacity 0 的槽位号（null = 无拖拽悬停进行中）。 */
  readonly hiddenSource: number | null;
  /** 应显示空槽内衬的槽位号集合：占位目标悬停 = {来源, 目标}，其余 = {来源}。 */
  readonly vacated: ReadonlySet<number>;
  onDragStartFrom(from: number): void;
  onHover(to: number): void;
  /** 收尾：drop 传松手点视口坐标原值（P4 交接 dropRef）；dragend（取消路径）传
      无参——无坐标不写 dropRef。 */
  onDragDone(at?: SlotPos): void;
  skipRef: RefObject<ReadonlySet<string>>;
  /** 拖动者落位起点交接（P4 松手点吸附，消费即清契约同 skipRef）：drop 带坐标且
      本轮有本组件发起的拖拽时写入 {拖动者 id, 视口坐标原值}；FLIP 下一提交消费后
      置 null。无效落位（无提交）残留一次提交自愈——拖动者下一提交未换槽则向量
      作废。 */
  dropRef: RefObject<{ id: string; x: number; y: number } | null>;
}

/** 拖拽收尾后的空 vacated 集合（模块级恒定引用）：已空时重复 onDragDone 的
    setState 同引用被 React bail out，不再触发重渲染与 effect 空跑。 */
const EMPTY_VACATED: ReadonlySet<number> = new Set();

export function useSlotPreview(
  containerRef: RefObject<HTMLElement | null>,
  displayed: readonly QueuedLut[],
  cardSlots: ReadonlySet<number>,
): SlotPreview {
  const dragFromRef = useRef<number | null>(null);
  const lastToRef = useRef<number | null>(null);
  const targetsRef = useRef<ReadonlyMap<string, number>>(new Map());
  const appliedElsRef = useRef<HTMLElement[]>([]);
  const skipRef = useRef<ReadonlySet<string>>(new Set());
  const dropRef = useRef<{ id: string; x: number; y: number } | null>(null);
  const [hiddenSource, setHiddenSource] = useState<number | null>(null);
  const [vacated, setVacated] = useState<ReadonlySet<number>>(EMPTY_VACATED);
  // vacated 引用变化驱动本 effect 应用/复位 transform：每次非去重 hover 都是新
  // Set 引用（去重早退不置位 → 不触发，与旧 tick 计数同语义——触发源从计数换成
  // 渲染状态引用）；dragDone 收敛回模块级 EMPTY_VACATED 恒定引用，无悬停时重复
  // onDragDone 不再空跑。containerRef 恒定（useRef 产出），列入依赖只为满足
  // exhaustive-deps，不引入额外重跑。
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined;
    resetPreview(appliedElsRef.current);
    const applied =
      targetsRef.current.size > 0 && !prefersReducedMotion()
        ? applyPreview(container, targetsRef.current)
        : [];
    appliedElsRef.current = applied;
    return undefined;
  }, [vacated, containerRef]);
  return {
    hiddenSource,
    vacated,
    onDragStartFrom: (from: number): void => {
      dragFromRef.current = from;
      lastToRef.current = null; // 新一轮悬停去重从头计
      // 只写 refs 不置位任何渲染状态：浏览器在 dragstart 处理器返回后才截取原生
      // 拖拽幽灵快照，此刻隐藏源格会得到隐形幽灵（设计 §3 P2）。
    },
    onHover: (to: number): void => {
      const from = dragFromRef.current;
      if (from === null || to === lastToRef.current) return; // 外来拖拽 / 未 dragStart / 去重：no-op 不置位
      lastToRef.current = to;
      const targets = previewTargets(displayed, from, to, cardSlots);
      targetsRef.current = targets;
      // 渲染式通道置位：占位目标（targets 非空）= 来源与目标壳都腾空出内衬位；
      // 其余（空格 / 自槽 / 卡上格）= 仅来源槽。每次都新 Set 引用 → 驱动 effect。
      setHiddenSource(from);
      setVacated(targets.size > 0 ? new Set([from, to]) : new Set([from]));
    },
    onDragDone: (at?: SlotPos): void => {
      // P4 松手点吸附交接（写在状态清空之前）：仅 drop 带坐标且本轮确有本组件发起
      // 的拖拽（dragFromRef 在场）时，从 displayed 找来源槽位成员，找得到才写入
      // 拖动者 id + 坐标原值——坐标原值直存，转换在 FLIP 用 getBoundingClientRect
      // 做，不在此处碰 offsetParent。无效落位（dragend 取消 / 外来拖拽 / 找不到
      // 拖动者）不写：残留的旧向量由 FLIP 下一次提交消费即清，一次提交自愈。
      const from = dragFromRef.current;
      if (at && from !== null) {
        const dragged = displayed.find(m => m.slot === from);
        if (dragged) dropRef.current = { id: dragged.id, x: at.x, y: at.y };
      }
      resetPreview(appliedElsRef.current);
      if (targetsRef.current.size > 0) {
        skipRef.current = new Set(targetsRef.current.keys()); // 交接给 FLIP（消费即清）
      }
      dragFromRef.current = null;
      lastToRef.current = null;
      targetsRef.current = new Map();
      appliedElsRef.current = [];
      setHiddenSource(null);
      setVacated(EMPTY_VACATED); // 恒定引用：已空时重复 onDragDone 不触发重渲染
    },
    skipRef,
    dropRef,
  };
}

/** 预览复位：被平移节点的 transform 清空（transition 留存让「移开滑回」平滑；
    残留声明由 FLIP 四步开头的 transition='none' 或下次预览 apply 覆盖，Task 2
    已证无害）。 */
function resetPreview(applied: readonly HTMLElement[]): void {
  for (const el of applied) el.style.transform = '';
}

/** 预览应用：targets（成员 id → 目标槽位）里每个被挤成员的当前节点平移到目标
    槽位盒位置（transition 先行再写 transform，位移动画生效）。返回本轮被平移
    的节点——下轮复位或 dragDone 清理用。 */
function applyPreview(
  container: HTMLElement,
  targets: ReadonlyMap<string, number>,
): HTMLElement[] {
  const layout = readSlotLayout(container);
  const posByMember = new Map<string, SlotPos>();
  const posBySlot = new Map<number, SlotPos>();
  for (const [id, entry] of layout.byMember) posByMember.set(id, entry.pos);
  for (const [slot, entry] of layout.bySlot) posBySlot.set(slot, entry.pos);
  const applied: HTMLElement[] = [];
  for (const [id, d] of previewDeltas(targets, posByMember, posBySlot)) {
    const entry = layout.byMember.get(id);
    if (!entry) continue;
    entry.el.style.transition = `transform ${MOTION_MS}ms ${MOTION_EASE}`;
    entry.el.style.transform = `translate(${d.x}px, ${d.y}px)`;
    applied.push(entry.el);
  }
  return applied;
}
