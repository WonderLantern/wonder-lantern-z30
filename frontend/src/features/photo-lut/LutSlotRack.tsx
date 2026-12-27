// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 写入卡的槽位架（原型 slot-assignment 的 wl-rack，目检五轮改队列绑定模型）：
   2 行 × 8 大格子，表示「写入后卡上的样子」。三种状态——本次写入（队列绑定的
   槽位：琥珀内描边 +「新写入」标签 + 写进相机的名字 + 真缩略图）、卡上已有（「卡上
   已有」标签 + 卡上标题，标题匹配到内置预设时画其缩略图）、空槽位（虚线框）。
   黄格显示的是写进卡后的名字：写入完成该格变成「卡上已有」，带了相机名时名字不变
   （相机名缺失时页面退回界面语言名，写入后以卡上标题为准）。
   黄格点击 = 取消该滤镜（自动补位开时由页面压实）；卡上已有格与空格点击无反应
   （拖拽与点击互不相干）。黄格可拖拽：落到空格/黄格 = 移动/插入挤占
   （onMove，由页面按挤占顺延语义裁决）。卡上已有格在 canSwap && onSwap 接线后
   同样可拖（movable 类 + 拖动提示 title）：落卡上格 = 互换、落空格 = 移动
   （onSwap，页面须在调用栈里同步提交乐观表），拖到黄格无反应；黄格（队列源）
   不接卡上格的落点语义——落点路由按 preview.sourceRef 的来源分流，未接线时
   卡上已有格与旧版行为完全一致。cap 行右侧 =
   自动补位勾选 + 整理按钮。提供 onDeleteSlot 时卡上已有格的缩略图右下角多一个
   × 删除按钮（可访问名 =「删除」+ 槽位指称，见 slotDelete.ts），点击只回调槽位号，
   删不删、先不先确认由页面裁决。每格两层（transform 类拖拽预览的标准架构）：壳 =
   无类名普通 div，data-slot 锚点 + draggable + 全部拖拽事件（dragstart 以壳为原生
   拖拽源），永不 transform、父层 key=String(n) 永不重挂——CSS transform 参与命中
   测试，命中层钉死格位 drop 才必达；内层视觉格（.ss-cell）= role/tabIndex/aria/
   点击键盘 + data-mid 成员锚点 + 全部视觉类，drag 事件自它冒泡到壳处理器，预览/
   FLIP 的 transform 也落在它身上。壳里另垫空槽内衬（拖拽腾空位的空槽虚线框，与
   真实空格视觉格同构同款，aria-hidden；壳是单格 grid，内衬与视觉格同格叠放——
   内衬垫底不占布局流，视觉格滑走或透明时露出，壳与行高不变）。样式两条通道互不
   越界（设计 §3 React 协作纪律）：transform/transition 只由预览层命令式写入视觉格
   （视觉格只声明 opacity 与叠放位——React 不碰它没声明的样式，命令式写入跨重渲染
   存活）；源格隐藏（preview.hiddenSource → opacity 0）与内衬显隐（preview.vacated）
   走 React 渲染，单一事实来源。动画两层均已接线：落位 FLIP 过渡层（useSlotFlip
   ——换槽成员从旧位滑到新位，拖动者例外：drop 把松手点视口坐标经 dropRef 交接，
   FLIP 让该成员从松手点居中起飞——P4 松手点吸附；消费即清；无效落位残留一次提交
   自愈）与拖拽实时让位预览层（useSlotPreview——拖拽悬停有效落点时被挤视觉格实时
   平移让路，dragend/drop 复位并经 skipRef 交接落位直落），两层只写内联
   transform/transition；壳 data-slot、成员视觉格 data-mid 是布局测量锚点。 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { X } from 'lucide-react';
import type { LutSlot } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { LUT_SLOTS, pad2 } from './lutState';
import { skinCls } from './pageSkin';
import { slotTarget } from './slotDelete';
import { cardSlotMid } from './slotShift';
import { useSlotFlip, useSlotPreview, type SlotPreview } from './useSlotShift';

interface QueuedCell {
  /** 队列成员标识：内置预设 id；cube 文件为 'cube'。 */
  id: string;
  /** 绑定的写入槽位（1 起）。 */
  slot: number;
  /** 静态黄格（cube 单文件项）：点击/拖拽无意义，title/aria 换写入说明。 */
  readonly inert?: boolean;
}

export interface LutSlotRackProps {
  slotsInfo: readonly LutSlot[];
  /** 待写入队列成员（含绑定槽位），名字与缩略图向父层要。 */
  queue: readonly QueuedCell[];
  /** 队列成员写进卡后的名字（相机里显示的那个）：黄格的名称行与可访问名。 */
  nameOf: (id: string) => string;
  /** 队列成员的缩略图：按成员 id 向父层要（cube 成员父层返回 null）。 */
  thumbOf: (id: string) => PixSrc | null;
  /** 卡上已有槽位的缩略图：按卡上 LUT 标题向父层要（匹配到内置预设才有图）。 */
  cardThumbOf: (title: string) => PixSrc | null;
  canThumb: boolean;
  usedCount: number;
  autoFill: boolean;
  canCompact: boolean;
  /** 点击黄格：取消该槽位上的滤镜。 */
  onCancel: (slot: number) => void;
  /** 拖拽落位：来源槽位 → 目标槽位（无效移动由页面返回不生效）。 */
  onMove: (from: number, to: number) => void;
  onAutoFillChange: (next: boolean) => void;
  onCompact: () => void;
  /** 皮肤命名空间（云创页传 'np3'）；缺省 = 照片 LUT 页类名。 */
  ns?: string;
  /** 可访问名里的槽位前缀（云创页传 'B'）；缺省 'LUT'。 */
  slotPrefix?: string;
  /** 提供时：卡上已有格渲染删除按钮，点击回调槽位号。 */
  onDeleteSlot?: (slot: number) => void;
  /** 提供时：cap 行在说明与控件之间居中显示一行提示（两页的互斥说明）；缺省 DOM 不变。 */
  capNote?: string;
  /** 卡上已有格可拖（页面已接卡上移动/互换）：缺省时卡上已有格行为与旧版完全一致。 */
  canSwap?: boolean;
  /** 卡上源落位（落卡上格 = 互换、落空格 = 移动，语义由页面裁决）。约定：必须在
      调用栈里同步提交乐观表（FLIP 的换槽表交接依赖下一次提交读到它）。 */
  onSwap?: (src: number, dst: number) => void;
}

/** 一个格子的展示状态。 */
type RackCellView =
  | { kind: 'new'; slot: number; id: string; name: string; thumb: PixSrc | null; inert: boolean }
  | { kind: 'card'; slot: number; title: string; thumb: PixSrc | null }
  | { kind: 'empty'; slot: number };

/** 第 n 格的状态：队列绑定的槽位 = 本次写入（即使卡上已有——写入覆盖旧内容）；
    否则卡上已占用 = 卡上已有；否则空槽位。 */
function cellView(n: number, props: LutSlotRackProps): RackCellView {
  const member = props.queue.find(m => m.slot === n);
  if (member) {
    return {
      kind: 'new',
      slot: n,
      id: member.id,
      name: props.nameOf(member.id),
      thumb: props.canThumb ? (props.thumbOf(member.id) ?? null) : null,
      inert: !!member.inert,
    };
  }
  const onCard = props.slotsInfo.find(s => s.slot === n);
  if (onCard?.exists) {
    const title = onCard.title ?? '';
    return { kind: 'card', slot: n, title, thumb: props.canThumb && title ? (props.cardThumbOf(title) ?? null) : null };
  }
  return { kind: 'empty', slot: n };
}

function cellLabel(cell: RackCellView, prefix: string): string {
  const n = pad2(cell.slot);
  if (cell.kind === 'new') {
    return cell.inert
      ? t('lut_slot_aria_cube', { n, name: cell.name })
      : t('lut_slot_aria_new', { p: prefix, n, name: cell.name });
  }
  if (cell.kind === 'card') {
    return cell.title
      ? t('lut_slot_aria_card', { p: prefix, n, name: cell.title })
      : `${prefix}${n} · ${t('lut_slot_card')}`;
  }
  return t('lut_slot_aria_empty', { p: prefix, n });
}

interface RackSlotProps {
  cell: RackCellView;
  onCancel: (slot: number) => void;
  onMove: (from: number, to: number) => void;
  /** 拖拽实时让位预览层（useSlotPreview 实例）：dragStart/悬停/收尾三个入口。 */
  preview: SlotPreview;
  /** 皮肤命名空间（skinCls 缺省原样返回，照片 LUT 页 DOM 不变）。 */
  ns?: string;
  onDeleteSlot?: (slot: number) => void;
  slotPrefix: string;
  /** 卡上已有格可拖（页面已接 canSwap && onSwap）：卡上格发起拖拽的前提。 */
  canSwap: boolean;
  /** 卡上源落位回调（页面同步提交乐观表）；canSwap 的另一半前提。 */
  onSwap?: (src: number, dst: number) => void;
}

interface RackCellFaceProps {
  cell: RackCellView;
  onCancel: (slot: number) => void;
  /** 壳的拖拽瞬时态：壳持有并随 dragend/drop 自然复位，视觉格只收 props 拼 className。 */
  dragging: boolean;
  dropOk: boolean;
  /** 源格隐藏（P2 渲染式通道）：拖拽悬停期间源格视觉格整格 opacity 0——与命令式
      transform 互不越界，face 声明的唯一动态样式属性。 */
  hidden?: boolean;
  /** 卡上已有格可拖：拼 movable 类、title 换拖动提示（仅 canSwap 接线时为真）。 */
  cardMovable?: boolean;
  ns?: string;
  onDeleteSlot?: (slot: number) => void;
  slotPrefix: string;
}

/** 壳：命中与拖拽层（无类名普通 div）。data-slot 锚点 + draggable + 全部拖拽事件
    都在壳上——CSS transform 参与命中测试，预览平移只落在内层视觉格上，壳钉死格位
    （父层 key=String(n) 永不重挂）drop 才必达（被挤视觉格挪走后光标下仍有壳）。
    盒尺寸三声明内联镜像 shared.css:493 .ss-cell（width:100%/max-width:150px/
    border-box）：.ss-rack 是 justify-items:center 的 grid，壳接管 grid 项地位后
    内层 width:100% 才有确定的包含块。黄格（本次写入）可拖拽；卡上已有格在 canSwap
    接线后同样可拖，落点按拖拽来源路由（卡上源 → 卡上格/空格，见 acceptsDrag）；
    未 preventDefault 的 drop 浏览器不会派发（默认策略），测试桩直发的 drop 由
    onDrop 开头守卫拦下。视觉格 key 含
    成员 id：成员变化重挂视觉格，canvas 等展示态随旧实例丢弃（设计不动）；壳不随其
    重挂，dragging/dropOk 由壳上的 dragend/drop 自然复位，不依赖重挂（dragend 处理器
    恒挂不按 canDrag 收窄：drop 腾空源格后源壳已非交互，dragend 仍须送达复位）。
    壳里按 preview.vacated 条件渲染空槽内衬（视觉格之前的兄弟节点，同格叠放垫底，
    见壳 style 注释）。 */
function RackSlot(props: RackSlotProps): JSX.Element {
  const [dragging, setDragging] = useState(false);
  const [dropOk, setDropOk] = useState(false);
  const { cell } = props;
  const interactive = cell.kind === 'new' && !cell.inert;
  const swappable = cell.kind === 'card' && props.canSwap && !!props.onSwap;
  const canDrag = interactive || swappable;
  // 本格是否接受当前拖拽落点（事件时点判定，不进渲染——读的是 ref）：按 preview.sourceRef
  // 的来源分流。外来拖拽（ref 空，含测试桩直发的 drop）或队列源 → 原规则（可拖的黄格
  // 或空格）；卡上源 → 卡上已有格或空格。卡上源在场蕴含 onSwap 已接线（只有 swappable
  // 格能发起卡上拖拽）。
  const acceptsDrag = (): boolean => {
    const source = props.preview.sourceRef.current;
    if (!source || !source.card) return interactive || cell.kind === 'empty';
    return cell.kind === 'card' || cell.kind === 'empty';
  };
  return (
    <div
      data-slot={cell.slot}
      draggable={canDrag}
      // 盒尺寸镜像 shared.css:493 .ss-cell 的三声明（width:100%/max-width:150px/border-box）——
      // .ss-rack 是 justify-items:center 的 grid，壳接管后内层 width:100% 才有确定的包含块。
      // display:grid 单列满宽 = 内衬叠加轨（零新增 CSS 约束下的叠加机制）：内衬与视觉格
      // 同格叠放（各占 row1/col1——两个子节点都得显式定位，否则 auto 放置光标会把
      // 后者挤进隐式第二列），内衬垫底不占布局流：壳盒尺寸与 .ss-rack 行高不变（两
      // 节点等高），视觉格 offset 与壳一致（readSlotLayout 测量不变式）。壳不得加
      // position:relative——视觉格 offsetParent 会变成壳，成员测量塌缩为 0。
      style={{
        width: '100%',
        maxWidth: '150px',
        boxSizing: 'border-box',
        display: 'grid',
        gridTemplateColumns: 'minmax(0, 1fr)',
      }}
      onDragStart={canDrag
        ? e => {
            e.dataTransfer.setData('text/plain', String(cell.slot));
            e.dataTransfer.effectAllowed = 'move';
            if (swappable) props.preview.onDragStartCard(cell.slot);
            else props.preview.onDragStartFrom(cell.slot);
            setDragging(true);
          }
        : undefined}
      // dragend 不按 canDrag 收窄（其余四个事件照旧）：能发起拖拽的只有 canDrag
      // 壳，而 drop 腾空源格的重渲染恰会让源壳变非交互——dragend 在 drop 之后必达
      // （壳永不重挂），此刻处理器必须仍在，否则 dragging 残留（旧单层靠 key 重挂丢
      // 状态兜底）。未发起拖拽的壳收不到 dragend，恒挂无副作用；onDragDone 幂等
      // （useSlotShift 的空表守卫），drop 已调用过时重复调用为 no-op。
      onDragEnd={() => {
        setDragging(false);
        props.preview.onDragDone();
      }}
      onDragOver={e => {
        // 接受才 preventDefault/dropEffect/dropOk（不可落语义与光标行为不变——浏览器
        // 默认策略下未 preventDefault 的 drop 不会发生）；接受与否都向预览层报告悬停
        // （接受的 = 正常让位预览；不接受的 = 无效目标，让位目标经 previewTargets /
        // cardPreviewTargets 返回空表而复位）。
        if (acceptsDrag()) {
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          setDropOk(true);
        }
        props.preview.onHover(cell.slot);
      }}
      onDragLeave={() => setDropOk(false)}
      onDrop={e => {
        // 开头守卫：本格不接受当前拖拽就什么都不做（真实浏览器里这种 drop 不会发生，
        // 测试桩直发的 drop 必须保持「无反应」——不调任何回调、不带坐标收尾）。
        if (!acceptsDrag()) return;
        e.preventDefault();
        setDropOk(false);
        const source = props.preview.sourceRef.current;
        const onSwap = props.onSwap; // 局部常量收窄：可选 prop 闭包里无法条件收窄
        if (source && source.card && onSwap) {
          // 卡上源：页面同步提交乐观表，noteSwap 写换槽表（互换双射 / 移空格单键）
          // 交 FLIP 下一提交消费。
          onSwap(source.slot, cell.slot);
          props.preview.noteSwap(source.slot, cell.slot, cell.kind === 'card');
        } else {
          // 队列源（或外来拖拽误落进来的接受格）：原 onMove 路径不变。
          const from = Number(e.dataTransfer.getData('text/plain'));
          if (Number.isInteger(from) && from >= 1) props.onMove(from, cell.slot);
        }
        // P4 松手点吸附：只在真实接受 drop 时带坐标收尾（视口坐标原值直传，转换在
        // FLIP 用 getBoundingClientRect 做，不在此处碰 offsetParent）；dragend
        // （取消路径）仍传无参——无坐标不写 dropRef。
        props.preview.onDragDone({ x: e.clientX, y: e.clientY });
      }}
    >
      {/* 空槽内衬（P3）：vacated 含本槽位时渲染，置于视觉格之前（后者画在其上层）。
          与真实空格视觉格同构同款（同类名同内容，逐像素一致；无 canvas）；aria-hidden
          且无 role/tabIndex——纯视觉，不进 a11y 树。视觉格滑走（预览 transform）或
          整格透明（源格 hidden）时露出虚线框；dragDone 清 vacated 即消失。 */}
      {props.preview.vacated.has(cell.slot) ? (
        <div
          className={skinCls(props.ns, 'ss-cell empty')}
          aria-hidden="true"
          style={{ gridArea: '1 / 1' }}
        >
          <span className={skinCls(props.ns, 'ss-th')}>
            <em className={skinCls(props.ns, 'ss-num')}>{pad2(cell.slot)}</em>
          </span>
          <span className={skinCls(props.ns, 'ss-name')}>{t('lut_slot_empty')}</span>
        </div>
      ) : null}
      <RackCellFace
        key={cell.kind === 'new' ? `${cell.slot}:${cell.id}` : String(cell.slot)}
        cell={cell}
        dragging={dragging}
        dropOk={dropOk}
        hidden={props.preview.hiddenSource === cell.slot}
        cardMovable={swappable}
        onCancel={props.onCancel}
        ns={props.ns}
        onDeleteSlot={props.onDeleteSlot}
        slotPrefix={props.slotPrefix}
      />
    </div>
  );
}

/** 视觉格：现 .ss-cell 降为壳的内层——role/tabIndex/aria/title/onClick/onKeyDown、
    data-mid 成员锚点（队列成员格 = 成员 id、卡上已有格 = cardSlotMid，FLIP 的
    换槽表按它对调标识）、全部视觉类与内容都在这层，drag 事件自它冒泡到壳处理器；
    预览/FLIP 的内联 transform 也落在它身上（两条通道互不越界：本组件声明的样式属性
    只有叠放位与 opacity——React 只 diff 自己声明的属性，命令式 transform 跨重渲染
    存活；源格隐藏 hidden→opacity 0 走渲染，单一事实来源）。黄格（本次写入）可
    点击取消（含键盘 Enter/Space）；inert 黄格
    （cube 单文件）只展示不交互；其余格子无反应（aria-disabled）。卡上已有格可拖
    （cardMovable）只改观感：movable 类 + 拖动提示 title，点击语义不变（拖拽发起
    在壳上）。根节点是
    div[role=button]（云创页卡上已有格内嵌删除按钮，× 不能嵌套在 button 里）；黄格
    键盘 Space 触发取消并 preventDefault（防页面滚动），非交互格不拦截。带删除按钮
    的卡上格不置 aria-disabled：AXTree 会把它传播给后代，内嵌的删除按钮会被标成
    disabled（读屏不可用、Playwright 拒点）。dragging/dropOk 由壳传入拼 className。 */
function RackCellFace(props: RackCellFaceProps) {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  const { cell } = props;
  const thumb = cell.kind === 'empty' ? null : cell.thumb;
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, thumb);
  }, [thumb]);
  const interactive = cell.kind === 'new' && !cell.inert;
  const cls = `ss-cell ${cell.kind === 'new' ? 'new' : cell.kind === 'card' ? 'has' : 'empty'}${
    props.dragging ? ' dragging' : ''
  }${props.dropOk ? ' drop-ok' : ''}${cell.kind === 'new' && cell.inert ? ' inert' : ''}${
    cell.kind === 'card' && props.cardMovable ? ' movable' : ''
  }`;
  const label = cellLabel(cell, props.slotPrefix);
  const name = cell.kind === 'new' ? cell.name : cell.kind === 'card' ? cell.title : t('lut_slot_empty');
  const isNew = cell.kind === 'new';
  // 局部常量收窄：闭包里直接访问可选属性 props.onDeleteSlot 无法被条件收窄
  const onDeleteSlot = props.onDeleteSlot;
  return (
    <div
      role="button"
      tabIndex={0}
      className={skinCls(props.ns, cls)}
      // 叠放位（壳 grid row1/col1，见壳 style 注释）+ 源格隐藏（P2 渲染式通道）——
      // face 声明的样式属性仅此两项，transform/transition 不在其中（命令式写入跨
      // 重渲染存活，React 只 diff 自己声明的属性）
      style={{ gridArea: '1 / 1', opacity: props.hidden ? 0 : undefined }}
      data-mid={isNew ? cell.id : cell.kind === 'card' ? cardSlotMid(cell.slot) : undefined}
      aria-label={label}
      title={isNew
        ? (cell.inert ? t('lut_slot_hint_cube') : t('lut_slot_hint_new', { name: cell.name }))
        : cell.kind === 'card' && props.cardMovable ? t('move_hint_card') : label}
      aria-disabled={isNew && !cell.inert ? undefined
        : cell.kind === 'card' && onDeleteSlot ? undefined : 'true'}
      onClick={interactive ? () => props.onCancel(cell.slot) : undefined}
      onKeyDown={interactive
        ? e => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              props.onCancel(cell.slot);
            }
          }
        : undefined}
    >
      <span className={skinCls(props.ns, 'ss-th')}>
        {thumb ? <canvas ref={cvRef} width={thumb.w} height={thumb.h} /> : null}
        <em className={skinCls(props.ns, 'ss-num')}>{pad2(cell.slot)}</em>
        {cell.kind === 'new' ? <i className={skinCls(props.ns, 'ss-stt')}>{t('lut_slot_new')}</i> : null}
        {cell.kind === 'card' ? <i className={skinCls(props.ns, 'ss-stt')}>{t('lut_slot_card')}</i> : null}
        {cell.kind === 'card' && onDeleteSlot ? (
          <button
            type="button"
            className={skinCls(props.ns, 'ss-del')}
            aria-label={`${t('del_btn')} ${slotTarget(props.slotPrefix, cell.slot, cell.title)}`}
            title={`${t('del_btn')} ${slotTarget(props.slotPrefix, cell.slot, cell.title)}`}
            onClick={e => {
              e.stopPropagation();
              onDeleteSlot(cell.slot);
            }}
          >
            <X size={14} aria-hidden="true" />
          </button>
        ) : null}
      </span>
      <span className={skinCls(props.ns, 'ss-name')}>{name}</span>
    </div>
  );
}

export function LutSlotRack(props: LutSlotRackProps): JSX.Element {
  // 动画两层（均已接线）：预览层 useSlotPreview 在拖拽悬停有效落点时实时平移被挤
  // 成员的视觉格（纯视觉不改状态），dragend/drop 复位并把被预览成员 id 交给 skipRef、
  // drop 的松手点坐标交给 dropRef（P4 松手点吸附）；FLIP 过渡层 useSlotFlip 在每次
  // 提交后让换槽成员从旧位滑到新位——被预览过的成员已与最终位重合，直落免动画，
  // 拖动者例外：起始向量被 dropRef 覆盖为从松手点居中起飞；卡上源的互换/移空格经
  // noteSwap 写换槽表（swapRef，新标识 → 旧标识）由 FLIP 反演消费。rackRef 挂 .ss-rack
  // （16 个壳 = 直接子元素带 data-slot、成员视觉格带 data-mid 作测量锚点）。样式
  // 两条通道互不越界（设计 §3 协作纪律）：transform/transition 命令式（只写视觉格
  // 内联，face 声明的样式属性不含它们——重渲染不清）；源格隐藏与空槽内衬渲染式
  // （preview.hiddenSource / preview.vacated 随状态重渲染）。
  const rackRef = useRef<HTMLDivElement | null>(null);
  /** 卡上已占用槽位集合：预览层判无效落点的公共输入（与两页 cardSlots 同式）。 */
  const cardSlots = useMemo(() => new Set(props.slotsInfo.filter(s => s.exists).map(s => s.slot)), [props.slotsInfo]);
  const preview = useSlotPreview(rackRef, props.queue, cardSlots);
  // 第四参 swapRef：卡上源互换/移空格的换槽表（新标识 → 旧标识），FLIP 消费即清。
  useSlotFlip(rackRef, preview.skipRef, preview.dropRef, preview.swapRef);
  const cells: JSX.Element[] = [];
  for (let n = 1; n <= LUT_SLOTS; n++) {
    const cell = cellView(n, props);
    // 壳 key=String(n) 钉死格位：源节点永不重挂 → dragend 必达 → dragging/dropOk
    // 随壳状态自然复位（旧行为把复位押在「成员变化换 key 重挂丢弃旧实例」上，是
    // 对 dragend 不可达的妥协——真实浏览器 drop 触发重渲染后源格重挂，dragend
    // 无处可投，残留 .dragging 让之后落进本槽的新滤镜整格 0.55 透明泛白；两层化
    // 后根因反转，复位由事件本身保证）。视觉格 key 仍含成员 id（成员变化重挂，
    // 保证 canvas 等展示态干净——设计不动）；视觉格重挂不影响壳状态。
    cells.push(
      <RackSlot
        key={String(n)}
        cell={cell}
        onCancel={props.onCancel}
        onMove={props.onMove}
        preview={preview}
        ns={props.ns}
        onDeleteSlot={props.onDeleteSlot}
        slotPrefix={props.slotPrefix ?? 'LUT'}
        canSwap={props.canSwap ?? false}
        onSwap={props.onSwap}
      />,
    );
  }
  return (
    <div>
      <div className={skinCls(props.ns, 'ss-cap')}>
        <span>{t('lut_slots_cap')}</span>
        <span className="sp" />
        {props.capNote != null ? (
          <>
            <span className={skinCls(props.ns, 'ss-note')}>{props.capNote}</span>
            <span className="sp" />
          </>
        ) : null}
        <label className={skinCls(props.ns, 'ss-auto')}>
          <input
            type="checkbox"
            checked={props.autoFill}
            onChange={e => props.onAutoFillChange(e.target.checked)}
          />{' '}
          {t('lut_autofill')}
        </label>
        <button type="button" className="btn sm" disabled={!props.canCompact} onClick={props.onCompact}>
          {t('lut_compact')}
        </button>
        <span>{t('lut_slots_have', { n: props.usedCount })}</span>
      </div>
      <div ref={rackRef} className={skinCls(props.ns, 'ss-rack')}>{cells}</div>
    </div>
  );
}
