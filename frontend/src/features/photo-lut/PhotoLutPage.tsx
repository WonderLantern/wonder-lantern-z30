// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页（按最初原型重构：布局 = lut-layout-v2，槽位区 = slot-assignment 的
   2×8 槽位架；目检五轮起改队列绑定模型）：上排两卡等高——左卡 = 选 LUT（头行：
   标题 + 内置/.cube 切换 + 搜索；缩略图滚动区；脚注），右卡 = 效果预览
   （LutPreviewCard）；下方独立写入卡 = 写入到 + 目标行 + 槽位架（黄格点击取消、
   拖拽移动、自动补位勾选 + 整理按钮）+ 写入进度与结果；卡上已有格右下角 × = 删除
   （先弹确认）。页面由 App 常驻隐藏挂载
   （hidden 切换可见），状态在切页后保留 —— 与旧页全局变量跨页存活一致。
   缩略图与预览数据来自 useLutPreview（preview_lut 批量取网格）。
   队列模型：待写入滤镜各自绑定槽位（全局第一个空闲槽分配，涵盖补洞与尾部追加）；
   取消后按「自动补位」勾选决定是否压实；拖拽 = 插入挤占顺延（slotAssign.ts）。
   名字分两处：瓦片名称行、预览标题、进度行用界面语言的名字；瓦片名称行下的第二行
   与槽位架黄格用写进相机的名字（lutCameraName）——与「卡上已有」格读到的是同一个。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, LutSlot } from '../../bridge/types';
import { joinPath, outputPath } from '../../state/target';
import {
  inspectTarget,
  setCustomFolder,
  setPageBusy,
  targetStore,
  useTargetPage,
} from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { useAppValue } from '../../state/appStore';
import { t, tl, useLang } from '../../i18n/i18n';
import { AccessCallout } from '../../shared/AccessCallout';
import { SegRow } from '../../shared/SegRow';
import { SPLIT_MIN, splitMaxNow, useSplitDrag } from '../../shared/useSplitDrag';
import { TargetCard } from '../../shared/TargetCard';
import { DeleteSlotConfirm } from './DeleteSlotConfirm';
import { LutPreviewCard } from './LutPreviewCard';
import { LutSlotRack } from './LutSlotRack';
import { LutThumbGrid } from './LutThumbGrid';
import { LutZoomModal } from './LutZoomModal';
import { compactQueue, moveSlot, nextFreeSlot, type QueuedLut } from './slotAssign';
import { cardSigOf, foldSlots, lutCameraName, lutName, pad2, writtenSlotsByTitle } from './lutState';
import { gridKey, thumbPixels, useLutPreview, type LutPreviewFocus } from './useLutPreview';
import { useSlotDelete } from './useSlotDelete';
import { useSlotMove } from './useSlotMove';
import type { PixSrc } from '../preview/pv';

/** .cube 检查回复里用到的字段（inspect_cube）。 */
interface CubeInfo {
  name: string;
  size: number;
  stem?: string;
}

/** 一次写入循环的收尾状态（旧 lutResult）。 */
interface LutResult {
  folder: string;
  written: string[];
  errors: string[];
  /** 用户点了停止：本次收尾是「已停止」而非自然完成。 */
  stopped: boolean;
  /** 本轮队列总数（含未写入的），停止文案的「剩余 {m} 个」用。 */
  total: number;
}

/** 旧 targetPath()：构建页当前目标，access 授权后需要联动重查。 */
function currentTargetPath(): string {
  const st = targetStore.getState();
  return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
}

function asRecord(r: ApiReply): Record<string, unknown> | null {
  return r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
}

/** 照片 LUT 页主体。 */
export function PhotoLutPage(props: { bridge: BuilderBridge }): JSX.Element {
  const { bridge } = props;
  const lang = useLang();
  const info = useAppValue(s => s.info);
  const builtinLuts = useAppValue(s => s.builtinLuts);
  const vstat = useAppValue(s => s.vstat);
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('lut');
  const split = useSplitDrag();

  const [mode, setMode] = useState<'builtin' | 'cube'>('builtin');
  const [queue, setQueue] = useState<QueuedLut[]>([]);
  const [autoFill, setAutoFill] = useState(true);
  const [query, setQuery] = useState('');
  const [cubePath, setCubePath] = useState('');
  const [cubeInfo, setCubeInfo] = useState<CubeInfo | null>(null);
  const [cubeError, setCubeError] = useState<Record<string, unknown> | null>(null);
  const [title, setTitle] = useState('');
  const [preciseOn, setPreciseOn] = useState(false);
  const [slotsInfo, setSlotsInfo] = useState<LutSlot[]>([]);
  const [access, setAccess] = useState<ApiReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState<{ cur: number; total: number; name: string } | null>(null);
  const [result, setResult] = useState<LutResult | null>(null);
  const [focusKey, setFocusKey] = useState('');
  const [zoomOpen, setZoomOpen] = useState(false);
  /** 预览滤镜强度（0..1）：预览卡与放大弹窗共享同一份（目检三轮）。 */
  const [strength, setStrength] = useState(1);
  const [advOpen, setAdvOpen] = useState(false);
  const checkTicket = useRef(0);
  const cancelRef = useRef(false);
  /** 停止已受理：按钮立即变「停止中…」并禁用（点停 → 当前写完 → 收尾复位）。 */
  const [stopReq, setStopReq] = useState(false);
  /** 手动选卡刚发起的检查（folder@drivesEpoch）：随后一次同签名 effect 不重复触发。 */
  const manualCheckRef = useRef('');
  /** 写入代次：写入开始 +1，删除回复按发起时的代次守卫——写入期间到达的删除
      回复（旧快照）不得覆盖写入刚刷新的槽位表。 */
  const writeSeq = useRef(0);

  /** 卡上已占用槽位集合：分配/压实/拖拽的公共输入。 */
  const cardSlots = useMemo(() => new Set(slotsInfo.filter(s => s.exists).map(s => s.slot)), [slotsInfo]);

  /** 槽位检查的异步核心（旧 checkLutFolder 1287–1293）：所有 setState 都在
      await 之后，effect 挂载时可直接复用而不触发 set-state-in-effect。 */
  const runLutCheck = useCallback(async (folder: string, requestAccess: boolean, ticket: number): Promise<void> => {
    const r = await callApi('inspect_card', [folder, '', true], requestAccess);
    const st = targetStore.getState();
    if (ticket !== checkTicket.current || outputPath(st.folders.lut) !== folder) return;
    const rec = asRecord(r);
    if (rec && rec.status === 'access') {
      // access 回复不带卡上内容（macOS 授权重试链路）：保留上次已知的槽位占用，
      // 不当「空卡」读——否则重查期间签名塌缩为空会误清队列（re-review Minor 2）。
      setAccess(r);
      return;
    }
    if (requestAccess && folder === currentTargetPath()) void inspectTarget();
    setSlotsInfo(rec && Array.isArray(rec.lut_slots) ? (rec.lut_slots as LutSlot[]) : []);
  }, []);

  /** 旧 checkLutFolder 1283–1294：检查目标卡的 LUT 槽位占用。 */
  const checkLut = useCallback((requestAccess = false): void => {
    const folder = outputPath(targetStore.getState().folders.lut);
    const ticket = ++checkTicket.current;
    setAccess(null);
    if (!folder || !has('inspect_card')) {
      setSlotsInfo([]);
      return;
    }
    // 手动发起的检查先记账：随后一次同签名（folder@drivesEpoch）effect 不重复触发。
    manualCheckRef.current = `${folder}@${targetStore.getState().drivesEpoch}`;
    void runLutCheck(folder, requestAccess, ticket);
  }, [runLutCheck]);

  useEffect(() => {
    // 进入页面（旧 switchTab）、版本就绪、或换卡（lut 文件夹或驱动器集变化，
    // 旧 pollDrives 982-994 / selectTarget 923-935）都补跑检查；页面常驻挂载，
    // 不能只依赖挂载时机 —— 启动时方法集尚未就绪，首次切到本页时才是首次检查。
    if (tgt.page !== 'lut' || vstat.state !== 'ready') return;
    if (!page.out || !has('inspect_card')) return;
    if (manualCheckRef.current === `${page.out}@${tgt.drivesEpoch}`) {
      manualCheckRef.current = '';
      return;
    }
    void runLutCheck(page.out, false, ++checkTicket.current);
  }, [tgt.page, vstat.state, page.out, tgt.drivesEpoch, runLutCheck]);

  useEffect(() => {
    // 写入忙旗标同步进共享 store，供 App 的轮询 untouched 判定（旧页全局 lutBusy）。
    setPageBusy('lut', busy);
  }, [busy]);

  // 目标位置或卡上内容变化 → 队列整体作废：写入对象换了（换卡、手动改目录）
  // 或卡上占用分布变了（拔插卡先 bump drivesEpoch 触发上方 effect 重查，重查
  // 结果不同才到这），旧队列绑定的槽位不再可信——runLut 恒覆盖目标槽位，续用
  // 会静默覆盖卡上内容（终审 Important 1，裁定 = 清空）。清空信号用「位置 +
  // 卡内容签名」而不用 drivesEpoch 本身：启动期首次 poll 的 epoch 收敛（0→1）
  // 不动队列，刚勾选不会被误清；切页补查返回相同内容也不清。渲染期间调整
  // 模式（官方对「prop/state 变化时重置 state」的推荐写法，避免 effect 内
  // 同步 setState）。
  const cardSig = cardSigOf(slotsInfo);
  const [seenEnv, setSeenEnv] = useState({ out: page.out, sig: cardSig });
  // busy 门：写入循环自身对成功回复 setSlotsInfo(rec.lut_slots)（后端 convert
  // 两处都带），busy 期间签名必然变化——不清，否则多选批量第一项一成功就把
  // 队列、已选计数与停止按钮抹掉，2..N 无法取消；收尾 setQueue([]) 已按
  // 「写入完成 = 使命结束」清空，busy 期间的目标变化推迟到写入结束的渲染再算。
  if (!busy && (seenEnv.out !== page.out || seenEnv.sig !== cardSig)) {
    setSeenEnv({ out: page.out, sig: cardSig });
    setQueue([]);
  }

  /** 16 槽全量表（卡上没列的槽补 exists:false）：只依赖 slotsInfo——定义在两个
      槽位 hook 之前，它们都要用（useSlotMove 排前面，见下）。 */
  const slotItems: LutSlot[] = Array.from({ length: 16 }, (_v, k) => {
    const s = slotsInfo.find(x => x.slot === k + 1);
    return { slot: k + 1, exists: !!s?.exists, title: s?.title };
  });

  /** 后端回执统一落槽位表（删除与移动两个 hook 共用 onSlots）：同步刷新
      seenEnv——这次占用变化来自回执本身，不是环境变化，不能触发队列清空。 */
  const applySlots = (slots: LutSlot[]): void => {
    setSlotsInfo(slots);
    setSeenEnv({ out: page.out, sig: cardSigOf(slots) });
    setResult(null);
  };

  /** 卡上槽位移动（两页共用 hook）：拖卡上已有格 = 互换 / 移到空槽，乐观提交
      （换好的表先上屏）+ 回执守卫，说明见 useSlotMove.ts 文件头。排在
      useSlotDelete 之前：删除 hook 的 onStart 要拿 move.clearNote。 */
  const move = useSlotMove({
    method: 'move_lut_slot', slotsKey: 'lut_slots', slots: slotItems,
    folder: outputPath(tgt.folders.lut), busy, canMove: has('move_lut_slot'),
    checkTicket, writeSeq, onSlots: applySlots, onAccess: setAccess,
  });

  /** 卡上槽位删除（两页共用 hook）：× 点击先弹确认（确认开关 = 设置里的
      confirm_delete），回复守卫（票号 / 写入代次 / 目录）与页面的槽位检查同款，
      说明见 useSlotDelete.ts 文件头。busy 加上 move.moving：移动在途时 × 不响应
      （requestDelete 本来就按 busy 门控）；onStart 清掉移动回执——状态行移动与
      删除共用一行（下方 slotNote）。 */
  const del = useSlotDelete({
    method: 'delete_lut_slot', slotsKey: 'lut_slots',
    folder: outputPath(tgt.folders.lut), sig: cardSig, busy: busy || move.moving, canDelete: has('delete_lut_slot'),
    checkTicket, writeSeq,
    onSlots: applySlots,
    onStart: move.clearNote,
    onAccess: setAccess,
  });

  /** 槽位回执状态行：移动与删除共用这一行，只渲染一条。 */
  const slotNote = move.note ?? del.note;

  const pickCube = async (): Promise<void> => {
    const p = await bridge.choose_cube();
    if (!p) return;
    setCubePath(p);
    // 旧 pickCube 1327–1337：旧代码版本会在这里误收 .NP3。
    const r = /\.np3$/i.test(p) ? { ok: false, key: 'lut_np3' } : await callApi('inspect_cube', [p]);
    const rec = asRecord(r as ApiReply);
    if (rec && rec.ok) {
      setCubeInfo({
        name: typeof rec.name === 'string' ? rec.name : '',
        size: typeof rec.size === 'number' ? rec.size : 0,
        stem: typeof rec.stem === 'string' ? rec.stem : '',
      });
      setCubeError(null);
      setTitle(typeof rec.stem === 'string' ? rec.stem : '');
      // 选入文件即切预览焦点：预览卡直接显示该文件的成片效果
      setFocusKey(`f:${p}`);
    } else {
      setCubeInfo(null);
      setCubeError(rec ?? {});
    }
  };

  /** 左键 tile：选入（落到全局第一个空闲槽）或移出（自动补位开时压实）。 */
  const togglePick = (id: string): void => {
    if (busy) return;
    setResult(null);
    setQueue(prev => {
      if (prev.some(m => m.id === id)) {
        const rest = prev.filter(m => m.id !== id);
        return autoFill ? compactQueue(rest, cardSlots) : rest;
      }
      const s = nextFreeSlot(cardSlots, prev);
      return s === -1 ? prev : [...prev, { id, slot: s }];
    });
  };

  /** 点击槽位架黄格：取消该槽位上的滤镜（自动补位开时压实）。 */
  const cancelSlot = (slot: number): void => {
    if (busy) return;
    setResult(null);
    setQueue(prev => {
      const rest = prev.filter(m => m.slot !== slot);
      return rest.length === prev.length ? prev : autoFill ? compactQueue(rest, cardSlots) : rest;
    });
  };

  /** 拖拽落位：插入挤占顺延（无效移动不生效）；拖拽产生空位 → 自动取消补位勾选。
      moveSlot 只算一次（旧写法吃 prev / 过期 queue 各算一遍）；自拖自放返回 null，
      不动队列也不误关勾选（终审 Minor 1）。 */
  const moveQueued = (from: number, to: number): void => {
    if (busy) return;
    const next = moveSlot(queue, from, to, cardSlots);
    if (!next) return;
    setQueue(next);
    if (autoFill) setAutoFill(false);
    setResult(null);
  };

  /** 整理按钮：手动压实一次。 */
  const compactNow = (): void => {
    if (busy) return;
    setResult(null);
    setQueue(prev => compactQueue(prev, cardSlots));
  };

  // 预览：全部可预览项（内置预设 + 已选中的 cube 文件）；网格批量取回在 hook 内
  const focusList = useMemo<LutPreviewFocus[]>(() => {
    const list = builtinLuts.map(p => ({ kind: 'builtin' as const, ref: p.id, name: lutName(p, lang) }));
    if (mode === 'cube' && cubeInfo) list.push({ kind: 'file', ref: cubePath, name: cubeInfo.name });
    return list;
  }, [builtinLuts, lang, mode, cubeInfo, cubePath]);
  const focus = focusList.find(f => gridKey(f) === focusKey) ?? null;
  const canThumb = vstat.state === 'ready' && has('preview_lut');
  const preview = useLutPreview(focusList, canThumb);
  /** tile 缩略图像素：底图小裁切套各预设网格（无网格/取回失败不给）。 */
  const thumbsMap = useMemo(() => {
    const m = new Map<string, PixSrc>();
    if (!preview.small) return m;
    for (const f of focusList) {
      if (f.kind !== 'builtin') continue;
      const e = preview.grids.get(gridKey(f));
      if (e && e !== 'error') m.set(gridKey(f), thumbPixels(preview.small, e));
    }
    return m;
  }, [preview.small, preview.grids, focusList]);
  const thumbOf = useCallback((id: string): PixSrc | null => thumbsMap.get(`b:${id}`) ?? null, [thumbsMap]);

  /** 滤镜 → 队列绑定槽位（tile 选中态与角标）。 */
  const slotOf = useCallback(
    (id: string) => queue.find(m => m.id === id)?.slot ?? -1,
    [queue],
  );

  /** 预设 → 已写入槽位列表（列表「已写入」徽标）：卡上槽位 title 与预设相机名
      精确等值（与 cardThumbOf 同一匹配先例），槽位刷新时实时重算。 */
  const writtenMap = useMemo(() => writtenSlotsByTitle(slotItems), [slotItems]);
  const writtenOf = useCallback(
    (id: string) => {
      const p = builtinLuts.find(x => x.id === id);
      return (p && writtenMap.get(p.title)) ?? [];
    },
    [builtinLuts, writtenMap],
  );

  /** 放大弹窗的上一个/下一个：在全部可预览项中循环。useCallback 让弹窗的
      document 监听依赖 onMove 引用变化而不是每次渲染重挂。 */
  const zoomMove = useCallback(
    (delta: number): void => {
      const idx = focusList.findIndex(f => gridKey(f) === focusKey);
      if (idx < 0) return;
      setFocusKey(gridKey(focusList[(idx + delta + focusList.length) % focusList.length]));
    },
    [focusList, focusKey],
  );

  /** 实际待写入队列：内置 = 选择队列；cube = 单个文件项（占用第一个空闲槽，
      inert = 槽位架上的静态黄格：点击/拖拽无意义，title 换写入说明）。 */
  const cubeSlot = useMemo(() => nextFreeSlot(cardSlots, queue), [cardSlots, queue]);
  const writeQueue: (QueuedLut & { readonly inert?: boolean })[] = mode === 'cube'
    ? (cubeInfo && cubeSlot !== -1 ? [{ id: 'cube', slot: cubeSlot, inert: true }] : [])
    : queue;
  const count = writeQueue.length;
  // 移动在途时写入不能开始（守卫同款进 runLut）：槽位表正被移动改写。
  const goDisabled = busy || move.moving || !!access || !count || !page.out;
  const local = !tgt.drives.some(d => d.path === page.out);
  const usedSlots = slotItems.filter(s => s.exists).length;
  /** 队列成员显示名（进度行、结果回落）：界面语言的预设名或 cube 卷名。 */
  const nameOf = useCallback((id: string): string => {
    if (id === 'cube') return title.trim() || cubeInfo?.stem || cubeInfo?.name || 'cube';
    const p = builtinLuts.find(x => x.id === id);
    return p ? lutName(p, lang) : id;
  }, [builtinLuts, lang, title, cubeInfo]);
  /** 队列成员写进卡后的名字（槽位架黄格）：内置预设 = 相机里显示的名字，cube = 卷名。
      与「卡上已有」格读到的是同一个名字——预设带了相机名时，写入前后格子文字不变
      （相机名缺失的旧版本后端退回界面语言名，写入后以卡上标题为准）。 */
  const cameraNameOf = useCallback((id: string): string => {
    const p = builtinLuts.find(x => x.id === id);
    return p ? lutCameraName(p, lang) : nameOf(id);
  }, [builtinLuts, lang, nameOf]);
  /** 缩略图条目：名称行下多一行写进相机的名字。与名称行相同（英文界面下多数预设
      如此）或相机名缺失时不给第二行——那一行只放新信息。 */
  const thumbItems = useMemo(
    () => builtinLuts.map(p => {
      const camera = lutCameraName(p, lang);
      return { ...p, sub: camera !== lutName(p, lang) ? camera : undefined };
    }),
    [builtinLuts, lang],
  );
  /** 卡上已有槽位的缩略图：卡上 LUT 标题与某个内置预设的标题一致时取该预设的图；
      其余（cube 写入的、别的版本写的）效果未知，不画。 */
  const cardThumbOf = useCallback((cardTitle: string): PixSrc | null => {
    const p = builtinLuts.find(x => x.title === cardTitle);
    return p ? thumbOf(p.id) : null;
  }, [builtinLuts, thumbOf]);

  /** 旧 runLut 1295–1326：按队列绑定的槽位逐项写入。 */
  const runLut = async (): Promise<void> => {
    const items = [...writeQueue].sort((a, b) => a.slot - b.slot);
    const folder = outputPath(targetStore.getState().folders.lut);
    if (busy || move.moving || access || !items.length || !folder) return;
    setBusy(true);
    cancelRef.current = false;
    setStopReq(false);
    writeSeq.current += 1;
    del.clearNote();
    move.clearNote();
    setResult(null);
    const precise = !!info?.lut_precise && preciseOn;
    const multi = items.length > 1;
    const written: string[] = [];
    const errors: string[] = [];
    for (let i = 0; i < items.length && !cancelRef.current; i++) {
      const m = items[i];
      const cur = m.slot;
      const isCube = m.id === 'cube';
      // 进度行用界面语言的显示名（与瓦片名称行一致）；下面传的相机名才是写进卡的那个
      const itemName = isCube ? nameOf('cube') : nameOf(m.id);
      if (multi) setProg({ cur: i, total: items.length, name: itemName });
      const r = await callApi(
        isCube ? 'convert_lut' : 'convert_builtin_lut',
        isCube
          ? [cubePath, folder, cur, title.trim() || cubeInfo?.stem || '', true, precise]
          : [m.id, folder, cur, builtinLuts.find(x => x.id === m.id)?.title ?? '', true, precise],
      );
      const rec = asRecord(r);
      if (rec && rec.ok) {
        written.push(`LUT${pad2(cur)} · ${(typeof rec.title === 'string' && rec.title) || itemName}`);
        if (Array.isArray(rec.lut_slots)) setSlotsInfo(rec.lut_slots as LutSlot[]);
      } else {
        errors.push(`LUT${pad2(cur)}: ${msgOf(r)}`);
        if (rec && rec.status === 'access') {
          if (folder === outputPath(targetStore.getState().folders.lut)) setAccess(r);
          break;
        }
      }
    }
    setBusy(false);
    setProg(null);
    setStopReq(false);
    setResult({ folder, written, errors, stopped: cancelRef.current, total: items.length });
    // 写入完成 = 队列使命结束：清空待写队列（再写重新选）
    if (written.length > 0) setQueue([]);
  };

  return (
    <div className="lut-page">
    <div className="lut-cols" style={split.style}>
    <div className="panel lut-pick">
      <div className="lut-ch">
        <b>{t('lut_pick_head')}</b>
        <SegRow
          mode="tabs"
          label={t('tab_lut')}
          value={mode}
          options={[
            { key: 'builtin', label: t('lut_builtin', { n: builtinLuts.length }) },
            { key: 'cube', label: t('lut_cube') },
          ]}
          onChange={key => { setMode(key as 'builtin' | 'cube'); setResult(null); }}
        />
        {mode === 'builtin' ? (
          // 搜索框在头行右端（原型 .wl-search margin-left:auto），不占缩略图网格的格子
          <input
            className="lut-search"
            type="text"
            data-testid="lut-search"
            placeholder={t('lut_search_ph')}
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
        ) : null}
      </div>

      {mode === 'builtin' ? (
        <>
          <LutThumbGrid
            luts={thumbItems}
            slotOf={slotOf}
            writtenOf={writtenOf}
            focusId={focus?.kind === 'builtin' ? focus.ref : ''}
            query={query}
            canThumb={canThumb}
            thumbOf={thumbOf}
            onToggle={togglePick}
            onFocus={id => setFocusKey(`b:${id}`)}
            onPreview={id => setFocusKey(`b:${id}`)}
          />
          <div className="lut-foot">
            {/* 教学文案随队列换边（用户裁定）：空态占左侧；选中后左 span 让给
                「已选…」，文案移到右侧紧挨清空按钮 */}
            <span>
              {count
                ? t('lut_foot', { n: count, d: foldSlots(queue.map(m => m.slot), lang) })
                : t('lut_foot_hint')}
            </span>
            <span className="sp" />
            {count ? <span className="faint">{t('lut_foot_hint')}</span> : null}
            <button type="button" className="btn sm" disabled={busy} onClick={() => { setQueue([]); setResult(null); }}>
              {t('clear')}
            </button>
          </div>
        </>
      ) : (
        <div>
          <div className="row">
            <button type="button" className="btn" disabled={busy} onClick={() => void pickCube()}>{t('pick_file')}</button>
            {cubeInfo ? (
              <span><span className="okc">✓</span> {cubeInfo.name} · {cubeInfo.size}³</span>
            ) : cubeError ? (
              <span className="badc">
                {cubeError.key === 'lut_np3'
                  ? t(has('convert_cloud_np3') ? 'lut_np3' : 'lut_np3_old')
                  : t('lut_bad', { d: msgOf(cubeError as ApiReply) })}
              </span>
            ) : null}
          </div>
          <div className="row">
            <input
              className="in"
              value={title}
              placeholder={t('lut_title_ph')}
              onChange={e => setTitle(e.target.value)}
            />
          </div>
        </div>
      )}
    </div>
    <div
      className="col-drag"
      role="separator"
      aria-orientation="vertical"
      aria-label={t('split_cols')}
      aria-valuemin={SPLIT_MIN}
      aria-valuemax={splitMaxNow()}
      aria-valuenow={split.width ?? undefined}
      tabIndex={0}
      onPointerDown={split.onDown}
      onPointerMove={split.onMove}
      onKeyDown={split.onKey}
    />
    <LutPreviewCard
      focus={focus}
      preview={preview}
      strength={strength}
      onStrengthChange={setStrength}
      onZoom={() => setZoomOpen(true)}
    />
    </div>

    <div className="lut-target">
      <div className="lut-target-row">
        <span className="lbl">{t('lut_write_to')}</span>
        <TargetCard
          page="lut"
          drives={tgt.drives}
          out={page.out}
          onSelectDrive={v => {
            if (v !== '') {
              setCustomFolder('lut', v);
              checkLut(true);
              return;
            }
            setCustomFolder('lut', tgt.outputs ? tgt.outputs.lut || '' : '');
            checkLut(false);
          }}
          onBrowse={() => {
            void (async () => {
              const p = await bridge.choose_folder(page.out);
              if (!p) return;
              setCustomFolder('lut', p);
              checkLut(false);
            })();
          }}
          busy={page.busy}
        />
        {page.out ? <code className="lut-path">{joinPath(page.out, 'Z30/LUT')}</code> : null}
        <span className="sp" />
        {info?.lut_precise ? (
          <button type="button" className="btn" onClick={() => setAdvOpen(o => !o)}>{t('adv_title')}</button>
        ) : null}
        <button type="button" className="go" disabled={goDisabled} onClick={() => void runLut()}>
          {busy ? <><span className="spin" />{t('converting')}</> : count > 1 ? t('go_lut_n', { n: count }) : t('go_lut')}
        </button>
        <button type="button" className="btn danger" hidden={!(busy && count > 1)} disabled={stopReq} onClick={() => { cancelRef.current = true; setStopReq(true); }}>
          {t(stopReq ? 'stopping' : 'stop')}
        </button>
      </div>

      {advOpen && info?.lut_precise ? (
        <div className="row">
          <label>
            <input type="checkbox" checked={preciseOn} disabled={busy} onChange={e => setPreciseOn(e.target.checked)} />{' '}
            {t('lut_precise')}
          </label>
        </div>
      ) : null}

      {/* 卡上已有格拖动 = move.swap（页面在调用栈里同步提交乐观表，FLIP 依赖）：
          canSwap 在删除在途时收掉；onSwap 先清删除回执——移动与删除共用下面那行
          状态行，先到先清、只渲染一条。 */}
      <LutSlotRack
        slotsInfo={slotItems}
        queue={writeQueue}
        nameOf={cameraNameOf}
        thumbOf={thumbOf}
        cardThumbOf={cardThumbOf}
        capNote={t('lut_mutual')}
        canThumb={canThumb}
        usedCount={usedSlots}
        autoFill={autoFill}
        canCompact={count > 0}
        onCancel={cancelSlot}
        onMove={moveQueued}
        onAutoFillChange={setAutoFill}
        onCompact={compactNow}
        onDeleteSlot={
          has('delete_lut_slot')
            ? slot => del.requestDelete(slot, slotItems.find(s => s.slot === slot)?.title ?? '')
            : undefined
        }
        canSwap={move.canSwap && !del.deleting}
        onSwap={(src, dst) => { if (del.deleting) return; del.clearNote(); move.swap(src, dst); }}
      />

      {/* 槽位回执状态行与确认弹窗（两页共用 hook / 组件）：状态行默认灰、失败红
          （.bad）——移动与删除共用这一行回执（slotNote = move.note ?? del.note），
          后触发的先清掉对方的，只渲染一条。 */}
      {slotNote ? <div className={slotNote.bad ? 'ss-delnote bad' : 'ss-delnote'}>{slotNote.text}</div> : null}
      <DeleteSlotConfirm pending={del.pending} kind="lut" local={local} onCancel={del.cancelDelete} onConfirm={del.confirmDelete} />

      {/* 写入的进度与结果跟着写入按钮，落在写入卡里（不挤占与预览卡等高的选 LUT 卡） */}
      {prog ? (
        <div className={`wl-status${stopReq ? ' stopping' : ''}`}>
          <div className="wl-status-line">
            <span className="spin" />
            <span>{stopReq ? t('stopping_wait') : t('lut_running', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</span>
            {stopReq ? <span className="mono wl-status-tail">{t('lut_batch', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</span> : null}
          </div>
          <div className="progress"><i style={{ width: `${Math.round((prog.cur * 100) / prog.total)}%` }} /></div>
        </div>
      ) : null}

      {result ? (
        <>
          <div className={`wl-status ${!result.written.length && result.errors.length ? 'bad' : 'ok'}${result.stopped ? ' stopped' : ''}`}>
            <div className="wl-status-line">
              {!result.written.length && result.errors.length ? <span className="bad-mark">✗</span> : <span className="okc">✓</span>}
              <span>{!result.written.length && result.errors.length ? t('failed_t') : t('lut_done', { n: result.written.length })}</span>
              {result.written.length ? (
                <span className="wl-hint">{t('howto')}
                  <div className="wl-detail">
                    <ol>{tl(local ? 'next_lut_local' : 'next_lut').map((s, i) => <li key={i}>{s}</li>)}</ol>
                    <ol className="wl-writtens">{result.written.map((w, i) => <li key={i}>{w}</li>)}</ol>
                  </div>
                </span>
              ) : null}
              {result.stopped
                ? <span className="wl-chip">{t('stopped_badge')} · {t('n_skipped', { m: result.total - result.written.length })}</span>
                : (result.written.length && result.errors.length ? <span className="wl-chip">{t('n_failed', { m: result.errors.length })}</span> : null)}
              <span className="sp" />
              {result.written.length ? <button type="button" className="btn sm" onClick={() => void bridge.open_folder(result.folder)}>{t('open')}</button> : null}
            </div>
          </div>
          {result.errors.length ? <div className="badc wl-errors">{result.errors.map((e, i) => <div key={i}>{e}</div>)}</div> : null}
        </>
      ) : null}

      {tgt.drives.length === 0 ? <div className="faint mt">{t('no_card_tab')}</div> : null}
      {access ? <AccessCallout result={access} onRetry={() => checkLut(true)} /> : null}
    </div>

    {zoomOpen ? (
      <LutZoomModal
        items={focusList}
        focus={focus}
        preview={preview}
        strength={strength}
        onStrengthChange={setStrength}
        onMove={zoomMove}
        onClose={() => setZoomOpen(false)}
      />
    ) : null}
    </div>
  );
}
