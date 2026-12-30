// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位架动画层（hooks）：useSlotFlip = FLIP 落位过渡。格子 key 含槽位号，成员换槽
   即销毁重建节点，CSS transition 无旧位可过渡——FLIP 不依赖节点存活：每次提交读
   容器成员的布局位置（offsetLeft/offsetTop，不受 transform 影响，动画进行中再测也
   取不到中间态），与上次提交对比，对换槽成员的新节点施加反演 transform 再过渡归零。
   useSlotPreview = 拖拽实时让位预览，两条通道互不越界（设计 §3 React 协作纪律）：
   命令式通道——dragOver 有效落点时把被挤成员平移到目标槽位（纯视觉，不改状态），
   目标变化才重算去重；dragend/drop 复位并把被预览成员 id 写入 skipRef——FLIP 对
   这些成员直落免动画（它们已与最终位重合），读取一次后立即清空（消费即清）；真实
   drop 另把拖动者 id 写入 dropRef——FLIP 对该成员免滑动、改在新槽位渐显（松手点
   起飞已废止，用户裁定 2026-12-28），同为消费即清；无效落位残留一次提交自愈
   （下一提交拖动者未换槽则不渐显）；卡上源（onDragStartCard）让位目标走
   cardPreviewTargets、dropRef 用最近悬停槽的新标识，互换落位经 noteSwap 写换槽表
   （新标识 → 旧标识）由 FLIP 的 invertDeltas 消费——卡上互换后两个视觉格的
   data-mid 对调，节点不动、靠换槽表说明谁从哪来，跳过名单按新标识换回的旧标识
   判断；
   渲染式通道——hiddenSource（源格视觉格应 opacity 0 的槽位号）与 vacated（应显示
   空槽内衬的槽位号集合）随状态重渲染，由组件声明式消费，单一事实来源。transform/
   transition 全内联命令式写入，组件只声明渲染态对应的样式属性——React 只 diff
   自己声明的属性，命令式写入跨重渲染存活。渲染状态不在 dragStart 置位（浏览器在
   dragstart 处理器返回后才截取原生拖拽幽灵快照，先隐藏 = 隐形幽灵），首次 onHover
   才置位。零新增 CSS。 */
import { useLayoutEffect, useRef, useState, type RefObject } from 'react';
import type { QueuedLut } from './slotAssign';
import {
  cardPreviewTargets,
  cardSlotMid,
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
    skipRef：本次提交跳过动画的成员 id 集合（存旧标识）——读取一次后立即清空
    （消费即清）；跳过判断按「delta 的新标识经换槽表换回的旧标识」比对该集合。
    dropRef（可选，落位渐显交接）：真实 drop 把拖动者 id 交接进来——同为消费即清
    （读到即置 null，无论本轮是否用上）；该成员确有换槽时从反演表中摘除（不滑动），
    改在新槽位 opacity 0→1 渐显（其余成员照旧），无效落位残留一次提交自愈（下一
    提交拖动者未换槽则不渐显）。
    swapRef（可选，卡上源换槽表，新标识 → 旧标识）：卡上源互换后两个视觉格的
    data-mid 对调（节点销毁重建、标识换名），反演按 next 成员的新标识经表换回旧
    标识到 prev 取旧位——FLIP 靠它知道谁从哪来；同为消费即清（读到即置 null）。
    prefersReducedMotion() 为真时只更新基线、不做任何视觉。 */
export function useSlotFlip(
  containerRef: RefObject<HTMLElement | null>,
  skipRef: RefObject<ReadonlySet<string>>,
  dropRef?: RefObject<{ id: string } | null>,
  swapRef?: RefObject<ReadonlyMap<string, string> | null>,
): void {
  const prevPos = useRef<ReadonlyMap<string, SlotPos>>(new Map());
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  useLayoutEffect(() => {
    const container = containerRef.current;
    if (!container) return undefined; // 未挂载：只跳过，不抛错
    // 页面隐藏守卫：App 四页常驻挂载、切页只翻 hidden（display:none），隐藏期间
    // 布局读数全 0——照常读基线会把它毒化成 (0,0)，切回时全体成员被反演成
    // translate(−x,−y) 起飞（切页假飞入）。checkVisibility 在祖先 display:none 时
    // 为 false（WebView2/Chromium 可用；jsdom 无此方法，typeof 守卫使既有桩免改）。
    // 整轮跳过：不读布局、不更新基线、不播动画；skipRef/dropRef/swapRef 留待下一
    // 可见提交消费（这些交接只在可见拖拽中写入，隐藏轮本就不会有新值）。
    if (typeof container.checkVisibility === 'function' && !container.checkVisibility()) {
      return undefined;
    }
    const layout = readSlotLayout(container);
    const posTable = new Map<string, SlotPos>();
    for (const [id, entry] of layout.byMember) posTable.set(id, entry.pos);
    const skipIds = skipRef.current;
    skipRef.current = new Set(); // 消费即清：读到本次集合后立即换空
    const swap = swapRef?.current ?? null;
    if (swapRef) swapRef.current = null; // 消费即清：换槽表读到即置 null
    const deltas = invertDeltas(prevPos.current, posTable, swap ?? undefined);
    // 落位渐显交接：dropRef 消费即清（读到即置 null——无论本轮是否用上，无效落位
    // 残留一次提交自愈）。渐显判定放在 skip 删除之后：拖动者从不被预览
    // （previewTargets 排除拖动者自身），不在 skipIds 里。reduce 模式照旧整轮丢弃
    // 视觉（交接已消费，自愈）。
    const drop = dropRef?.current ?? null;
    if (dropRef) dropRef.current = null;
    // 跳过名单按「delta 新标识经换槽表换回的旧标识」比对（卡上互换后被预览成员
    // 已改名）：无换槽表时映射恒等，行为与直接比对新标识一致。Map 迭代中删除
    // 当前项安全（规范保证）。
    for (const id of deltas.keys()) {
      if (skipIds.has(swap?.get(id) ?? id)) deltas.delete(id);
    }
    // 落位渐显：确有换槽的拖动者从 deltas 摘除——不再从松手点/旧位滑入（P4 松手
    // 点起飞废止，用户裁定 2026-12-28），改在新槽位 opacity 0→1 渐显（时长/缓动
    // 与落位过渡一致）。无效落位（无提交，deltas 不含拖动者）不渐显：dropRef 照样
    // 消费置 null，一次提交自愈不变。
    let fadeEl: HTMLElement | null = null;
    if (drop && deltas.has(drop.id) && !prefersReducedMotion()) {
      const entry = layout.byMember.get(drop.id);
      if (entry) {
        deltas.delete(drop.id);
        fadeEl = entry.el;
      }
    }
    prevPos.current = posTable; // 基线照常更新（reduce 下亦然，关闭后动画恢复）
    if (prefersReducedMotion() || (deltas.size === 0 && !fadeEl)) return undefined;
    const moved = applyFlip(layout.byMember, deltas);
    if (fadeEl) {
      applyFadeIn(fadeEl);
      moved.push(fadeEl);
    }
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

/** 落位渐显：与 applyFlip 同构的四步（属性换成 opacity）——none + opacity 0 →
    强制回流 → 过渡声明 + opacity 归空（计算值回 1）。节点由清理定时器到点清空
    transition（transform/opacity 均已是终态空值）。 */
function applyFadeIn(el: HTMLElement): void {
  el.style.transition = 'none';
  el.style.opacity = '0';
  void el.offsetWidth; // 强制回流：先让 'none' 生效，再换上真实过渡
  el.style.transition = `opacity ${MOTION_MS}ms ${MOTION_EASE}`;
  el.style.opacity = '';
}

/** 拖拽实时让位预览（两条通道）：命令式——dragStart（队列源 onDragStartFrom /
    卡上源 onDragStartCard）把来源记进 sourceRef（槽位 + 是否卡上，不触发渲染），
    dragOver 有效落点时按来源类型算让位目标（队列源 previewTargets 假想挤占 /
    卡上源 cardPreviewTargets 目标成员让到源位）并对被挤成员当前节点施加目标位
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
  /** 当前拖拽的来源与类型；null = 没有本组件发起的拖拽在进行（外壳的落点路由读它）。 */
  readonly sourceRef: RefObject<{ slot: number; card: boolean } | null>;
  onDragStartFrom(from: number): void;
  /** 卡上已有格发起拖拽（卡上源的让位目标走 cardPreviewTargets）。 */
  onDragStartCard(from: number): void;
  onHover(to: number): void;
  /** 收尾：真实接受的 drop 传 true（交接 dropRef）；dragend（取消路径）传无参——
      非 drop 不写 dropRef。 */
  onDragDone(dropped?: boolean): void;
  /** 写换槽表（卡上源互换落位）：FLIP 下一次提交消费 invertDeltas 的 rename——
      互换 = { c:dst → c:src, c:src → c:dst }，移到空格 = { c:dst → c:src }。 */
  noteSwap(src: number, dst: number, swapped: boolean): void;
  /** 换槽表本体（新标识 → 旧标识），传给 useSlotFlip 的第四个参数；FLIP 读到即置
      null（消费即清契约同 skipRef/dropRef）。 */
  swapRef: RefObject<ReadonlyMap<string, string> | null>;
  skipRef: RefObject<ReadonlySet<string>>;
  /** 拖动者落位渐显交接（消费即清契约同 skipRef）：真实 drop 且本轮有本组件发起
      的拖拽时写入 {拖动者 id}；FLIP 下一提交消费后置 null——该成员确有换槽则免
      滑动、改渐显。无效落位（无提交）残留一次提交自愈——下一提交未换槽则不渐显。 */
  dropRef: RefObject<{ id: string } | null>;
}

/** 拖拽收尾后的空 vacated 集合（模块级恒定引用）：已空时重复 onDragDone 的
    setState 同引用被 React bail out，不再触发重渲染与 effect 空跑。 */
const EMPTY_VACATED: ReadonlySet<number> = new Set();

export function useSlotPreview(
  containerRef: RefObject<HTMLElement | null>,
  displayed: readonly QueuedLut[],
  cardSlots: ReadonlySet<number>,
): SlotPreview {
  const sourceRef = useRef<{ slot: number; card: boolean } | null>(null);
  const lastToRef = useRef<number | null>(null);
  const targetsRef = useRef<ReadonlyMap<string, number>>(new Map());
  const appliedElsRef = useRef<HTMLElement[]>([]);
  const skipRef = useRef<ReadonlySet<string>>(new Set());
  const dropRef = useRef<{ id: string } | null>(null);
  const swapRef = useRef<ReadonlyMap<string, string> | null>(null);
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
    sourceRef,
    onDragStartFrom: (from: number): void => {
      sourceRef.current = { slot: from, card: false };
      lastToRef.current = null; // 新一轮悬停去重从头计
      // 只写 refs 不置位任何渲染状态：浏览器在 dragstart 处理器返回后才截取原生
      // 拖拽幽灵快照，此刻隐藏源格会得到隐形幽灵（设计 §3 P2）。
    },
    onDragStartCard: (from: number): void => {
      sourceRef.current = { slot: from, card: true };
      lastToRef.current = null;
      // 同 onDragStartFrom：只写 ref 不置位渲染状态（幽灵快照在其后截取）。
    },
    onHover: (to: number): void => {
      const source = sourceRef.current;
      if (!source || to === lastToRef.current) return; // 外来拖拽 / 未 dragStart / 去重：no-op 不置位
      lastToRef.current = to;
      // 让位目标按来源类型分流：卡上源走 cardPreviewTargets（目标成员让到源位），
      // 队列源照旧 previewTargets（假想挤占）。两者键都是预览时点的成员标识。
      const targets = source.card
        ? cardPreviewTargets(cardSlots, source.slot, to)
        : previewTargets(displayed, source.slot, to, cardSlots);
      targetsRef.current = targets;
      // 渲染式通道置位：占位目标（targets 非空）= 来源与目标壳都腾空出内衬位；
      // 其余（空格 / 自槽 / 卡上格）= 仅来源槽。每次都新 Set 引用 → 驱动 effect。
      setHiddenSource(source.slot);
      setVacated(targets.size > 0 ? new Set([source.slot, to]) : new Set([source.slot]));
    },
    onDragDone: (dropped?: boolean): void => {
      // 落位渐显交接（写在状态清空之前）：仅真实接受的 drop 且本轮确有本组件发起
      // 的拖拽（sourceRef 在场）时写入拖动者 id。队列源从 displayed 找来源槽位
      // 成员（成员 id 即新标识）；卡上源用最近一次悬停槽位的新标识 cardSlotMid(to)
      // （互换后拖动者的 data-mid 是目标槽的）。非 drop（dragend 取消）/外来拖拽/
      // 找不到拖动者不写：残留的旧交接由 FLIP 下一次提交消费即清，一次提交自愈。
      const source = sourceRef.current;
      if (dropped && source) {
        if (source.card) {
          const to = lastToRef.current;
          if (to !== null) dropRef.current = { id: cardSlotMid(to) };
        } else {
          const dragged = displayed.find(m => m.slot === source.slot);
          if (dragged) dropRef.current = { id: dragged.id };
        }
      }
      resetPreview(appliedElsRef.current);
      if (targetsRef.current.size > 0) {
        skipRef.current = new Set(targetsRef.current.keys()); // 交接给 FLIP（消费即清）
      }
      sourceRef.current = null;
      lastToRef.current = null;
      targetsRef.current = new Map();
      appliedElsRef.current = [];
      setHiddenSource(null);
      setVacated(EMPTY_VACATED); // 恒定引用：已空时重复 onDragDone 不触发重渲染
    },
    noteSwap: (src: number, dst: number, swapped: boolean): void => {
      // 换槽表（新标识 → 旧标识）：互换 = 双向两键；移到空格 = 只有目标格换名。
      // FLIP 下一次提交消费（invertDeltas 的 rename），读到即置 null。
      const table = new Map<string, string>([[cardSlotMid(dst), cardSlotMid(src)]]);
      if (swapped) table.set(cardSlotMid(src), cardSlotMid(dst));
      swapRef.current = table;
    },
    swapRef,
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
