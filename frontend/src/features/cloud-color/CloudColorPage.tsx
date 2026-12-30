// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页（按最初原型重构，队列绑定模型）：上排两卡等高——左卡 = 选择配方
   （头行：标题 + 内置/我的 .NP3 切换 + 搜索；内置 = LutThumbGrid 配方瓦片，
   文件 = Np3FileList 卡片列表；脚注），右卡 = 效果预览（LutPreviewCard）；
   下方独立写入卡 = 写入到 + 目标行 + 槽位架（黄格点击取消、拖拽移动、自动补位
   勾选 + 整理按钮、卡上已有格可拖动互换/移空格、内嵌删除点 × 先弹确认）+ 写入
   进度与结果。页面由
   App 常驻隐藏挂载（hidden 切换可见），状态在切页后保留 —— 与旧页全局变量跨页
   存活一致。
   队列模型：待写入项（内置配方引用或 .NP3 文件路径）各自绑定槽位（全局第一个
   空闲槽分配，涵盖补洞与尾部追加）；取消后按「自动补位」勾选决定是否压实；
   拖拽 = 插入挤占顺延（slotAssign.ts）。槽位架黄格显示写进相机的名字（配方原标题，
   lutCameraName）——与「卡上已有」格读到的是同一个；瓦片名称行与预览标题仍是配方名。
   缩略图与预览数据来自 useLutPreview（preview_lut 逐项取回，全部项按 file 引用取网格）。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, Np3SlotInfo } from '../../bridge/types';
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
import { DeleteSlotConfirm } from '../photo-lut/DeleteSlotConfirm';
import { LutPreviewCard } from '../photo-lut/LutPreviewCard';
import { LutSlotRack } from '../photo-lut/LutSlotRack';
import { LutThumbGrid } from '../photo-lut/LutThumbGrid';
import { LutZoomModal } from '../photo-lut/LutZoomModal';
import { compactQueue, moveSlot, nextFreeSlot, type QueuedLut } from '../photo-lut/slotAssign';
import { cardSigOf, foldSlots, lutCameraName, lutName, pad2, writtenSlotsByTitle } from '../photo-lut/lutState';
import { gridKey, thumbPixels, useLutPreview, type LutPreviewFocus } from '../photo-lut/useLutPreview';
import { useSlotDelete } from '../photo-lut/useSlotDelete';
import { useSlotMove } from '../photo-lut/useSlotMove';
import type { PixSrc } from '../preview/pv';
import { Np3FileList } from './Np3FileList';
import { fileDisplayName, mergeChosenFiles, type Np3File } from './cloudState';

/** 一次写入循环的收尾状态（旧 np3Result）。 */
interface Np3Result {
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

/** 云创色彩页主体。 */
export function CloudColorPage(props: { bridge: BuilderBridge }): JSX.Element {
  const { bridge } = props;
  const lang = useLang();
  const builtinNp3 = useAppValue(s => s.builtinNp3);
  const vstat = useAppValue(s => s.vstat);
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('np3');
  const split = useSplitDrag();

  const [mode, setMode] = useState<'builtin' | 'file'>('builtin');
  const [files, setFiles] = useState<Np3File[]>([]);
  const [queue, setQueue] = useState<QueuedLut[]>([]);
  const [autoFill, setAutoFill] = useState(true);
  const [query, setQuery] = useState('');
  const [slotsInfo, setSlotsInfo] = useState<Np3SlotInfo[]>([]);
  const [access, setAccess] = useState<ApiReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState<{ cur: number; total: number; name: string } | null>(null);
  const [result, setResult] = useState<Np3Result | null>(null);
  const [focusKey, setFocusKey] = useState('');
  const [zoomOpen, setZoomOpen] = useState(false);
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

  /** 槽位检查的异步核心（旧 checkNp3Folder 1657–1669）：所有 setState 都在
      await 之后，effect 挂载时可直接复用而不触发 set-state-in-effect。 */
  const runNp3Check = useCallback(async (folder: string, requestAccess: boolean, ticket: number): Promise<void> => {
    const r = await callApi('inspect_np3_slots', [folder], requestAccess);
    const st = targetStore.getState();
    if (ticket !== checkTicket.current || outputPath(st.folders.np3) !== folder) return;
    const rec = asRecord(r);
    if (rec && rec.status === 'access') {
      // access 回复不带卡上内容（macOS 授权重试链路）：保留上次已知的槽位占用，
      // 不当「空卡」读——否则重查期间签名塌缩为空会误清队列（照片 LUT 页同款）。
      setAccess(r);
      return;
    }
    if (requestAccess && folder === currentTargetPath()) void inspectTarget();
    setSlotsInfo(rec && Array.isArray(rec.np3_slots) ? (rec.np3_slots as Np3SlotInfo[]) : []);
  }, []);

  /** 旧 checkNp3Folder 1653–1670：检查目标卡的 NP3 槽位占用。 */
  const checkNp3 = useCallback((requestAccess = false): void => {
    const folder = outputPath(targetStore.getState().folders.np3);
    const ticket = ++checkTicket.current;
    setAccess(null);
    if (!folder || !has('inspect_np3_slots')) {
      setSlotsInfo([]);
      return;
    }
    // 手动发起的检查先记账：随后一次同签名（folder@drivesEpoch）effect 不重复触发。
    manualCheckRef.current = `${folder}@${targetStore.getState().drivesEpoch}`;
    void runNp3Check(folder, requestAccess, ticket);
  }, [runNp3Check]);

  useEffect(() => {
    // 进入页面（旧 switchTab）、版本就绪、或换卡（np3 文件夹或驱动器集变化，
    // 旧 pollDrives 982-994 / selectTarget 923-935）都补跑检查；页面常驻挂载，
    // 不能只依赖挂载时机 —— 启动时方法集尚未就绪，首次切到本页时才是首次检查。
    if (tgt.page !== 'np3' || vstat.state !== 'ready') return;
    if (!page.out || !has('inspect_np3_slots')) return;
    if (manualCheckRef.current === `${page.out}@${tgt.drivesEpoch}`) {
      manualCheckRef.current = '';
      return;
    }
    void runNp3Check(page.out, false, ++checkTicket.current);
  }, [tgt.page, vstat.state, page.out, tgt.drivesEpoch, runNp3Check]);

  useEffect(() => {
    // 写入忙旗标同步进共享 store，供 App 的轮询 untouched 判定（旧页全局 np3Busy）。
    setPageBusy('np3', busy);
  }, [busy]);

  // 目标位置或卡上内容变化 → 队列整体作废：写入对象换了（换卡、手动改目录）
  // 或卡上占用分布变了（拔插卡先 bump drivesEpoch 触发上方 effect 重查，重查
  // 结果不同才到这），旧队列绑定的槽位不再可信——runNp3Write 恒按绑定槽位写入，
  // 续用会静默覆盖卡上内容。签名用 cardSigOf（槽位:卡上标题）而不用 drivesEpoch
  // 本身：启动期首次 poll 的 epoch 收敛不动队列；切页补查返回相同内容也不清。
  // busy 门：写入循环自身对成功回复 setSlotsInfo(rec.np3_slots)，busy 期间签名
  // 必然变化——不清，否则多选批量第一项一成功就把队列、已选计数与停止按钮抹掉，
  // 2..N 无法取消；收尾 setQueue([]) 已按「写入完成 = 使命结束」清空。渲染期间
  // 调整模式（官方对「prop/state 变化时重置 state」的推荐写法）。
  const cardSig = cardSigOf(slotsInfo);
  const [seenEnv, setSeenEnv] = useState({ out: page.out, sig: cardSig });
  if (!busy && (seenEnv.out !== page.out || seenEnv.sig !== cardSig)) {
    setSeenEnv({ out: page.out, sig: cardSig });
    setQueue([]);
  }

  /** 16 槽全量表（卡上没列的槽补 exists:false）：只依赖 slotsInfo——定义在两个
      槽位 hook 之前，它们都要用（useSlotMove 排前面，见下）。 */
  const slotItems: Np3SlotInfo[] = Array.from({ length: 16 }, (_v, k) => {
    const s = slotsInfo.find(x => x.slot === k + 1);
    return { slot: k + 1, exists: !!s?.exists, title: s?.title };
  });

  /** 后端回执统一落槽位表（删除与移动两个 hook 共用 onSlots）：同步刷新
      seenEnv——这次占用变化来自回执本身，不是环境变化，不能触发队列清空。
      目录取 page.out：与上面 seenEnv 的初始化 / 比较同一个来源（原样提取）。 */
  const applySlots = (slots: Np3SlotInfo[]): void => {
    setSlotsInfo(slots);
    setSeenEnv({ out: page.out, sig: cardSigOf(slots) });
    setResult(null);
  };

  /** 卡上槽位移动（两页共用 hook）：拖卡上已有格 = 互换 / 移到空槽，乐观提交
      （换好的表先上屏）+ 回执守卫，说明见 useSlotMove.ts 文件头。排在
      useSlotDelete 之前：删除 hook 的 onStart 要拿 move.clearNote。 */
  const move = useSlotMove({
    method: 'move_cloud_np3_slot', slotsKey: 'np3_slots', slots: slotItems,
    folder: outputPath(tgt.folders.np3), busy, canMove: has('move_cloud_np3_slot'),
    checkTicket, writeSeq, onSlots: applySlots, onAccess: setAccess,
  });

  /** 卡上槽位删除（两页共用 hook）：× 点击先弹确认（确认开关 = 设置里的
      confirm_delete），回复守卫（票号 / 写入代次 / 目录）与页面的槽位检查同款，
      说明见 useSlotDelete.ts 文件头。busy 加上 move.moving：移动在途时 × 不响应
      （requestDelete 本来就按 busy 门控）；onStart 清掉移动回执——状态行移动与
      删除共用一行（下方 slotNote）。 */
  const del = useSlotDelete({
    method: 'delete_cloud_np3_slot', slotsKey: 'np3_slots',
    folder: outputPath(tgt.folders.np3), sig: cardSig, busy: busy || move.moving, canDelete: has('delete_cloud_np3_slot'),
    checkTicket, writeSeq,
    onSlots: applySlots,
    onStart: move.clearNote,
    onAccess: setAccess,
  });

  /** 槽位回执状态行：移动与删除共用这一行，只渲染一条。 */
  const slotNote = move.note ?? del.note;

  /** 左键内置 tile：选入（落到全局第一个空闲槽）或移出（自动补位开时压实）。 */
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

  /** 左键文件卡主体：入队（落到全局第一个空闲槽）或移出（自动补位开时压实）。 */
  const toggleFile = (path: string): void => {
    if (busy) return;
    setResult(null);
    setQueue(prev => {
      if (prev.some(m => m.id === path)) {
        const rest = prev.filter(m => m.id !== path);
        return autoFill ? compactQueue(rest, cardSlots) : rest;
      }
      const s = nextFreeSlot(cardSlots, prev);
      return s === -1 ? prev : [...prev, { id: path, slot: s }];
    });
  };

  /** 点击槽位架黄格：取消该槽位上的待写项（自动补位开时压实）。 */
  const cancelSlot = (slot: number): void => {
    if (busy) return;
    setResult(null);
    setQueue(prev => {
      const rest = prev.filter(m => m.slot !== slot);
      return rest.length === prev.length ? prev : autoFill ? compactQueue(rest, cardSlots) : rest;
    });
  };

  /** 拖拽落位：插入挤占顺延（无效移动不生效）；拖拽产生空位 → 自动取消补位勾选。 */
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

  /** 旧 pickNp3Files 1671–1692：选文件 → 逐个读取标题/版本（mergeChosenFiles），
      新入列的可写文件依次落全局第一空闲槽；卡满分不到槽的留在列表不入队。 */
  const pickNp3Files = async (): Promise<void> => {
    if (busy) return;
    const chosen = await bridge.choose_np3();
    if (!chosen || !chosen.length) return;
    const known = new Set(files.map(f => f.path));
    const next = await mergeChosenFiles(files, chosen);
    setFiles(next);
    setResult(null);
    setQueue(prev => {
      let q = prev;
      const seen = new Set<string>();
      for (const p of chosen) {
        if (known.has(p) || seen.has(p)) continue;
        seen.add(p);
        const f = next.find(g => g.path === p);
        if (!f || f.error) continue;
        const s = nextFreeSlot(cardSlots, q);
        if (s === -1) continue;
        q = [...q, { id: p, slot: s }];
      }
      return q;
    });
  };

  /** 移除文件：卡片与其队列成员一起移除（自动补位开时压实）；焦点是该文件则预览清空。 */
  const removeFile = (path: string): void => {
    setFiles(prev => prev.filter(f => f.path !== path));
    setFocusKey(k => (k === `f:${path}` ? '' : k));
    setResult(null);
    setQueue(prev => {
      const rest = prev.filter(m => m.id !== path);
      return rest.length === prev.length ? prev : autoFill ? compactQueue(rest, cardSlots) : rest;
    });
  };

  /** 相机名实时改名：槽位架格名与写入参数随之变化。 */
  const setTitleAt = (path: string, value: string): void => {
    setFiles(prev => prev.map(f => (f.path === path ? { ...f, title: value } : f)));
  };

  // 预览：全部可预览项（内置配方 + 已选 .NP3 文件）；网格按 file 引用逐项取回
  // 在 hook 内。页面不在前台时给空表：页常驻隐藏挂载，隐藏时不得取预览。
  const active = tgt.page === 'np3';
  const focusList = useMemo<LutPreviewFocus[]>(() => {
    if (!active) return [];
    const list = builtinNp3.map(p => ({ kind: 'file' as const, ref: p.ref, name: lutName(p, lang) }));
    for (const f of files) {
      if (f.error) continue;
      list.push({ kind: 'file', ref: f.path, name: fileDisplayName(f) });
    }
    return list;
  }, [active, builtinNp3, files, lang]);
  const focus = focusList.find(f => gridKey(f) === focusKey) ?? null;
  const focusRef = useCallback((ref: string): void => setFocusKey(`f:${ref}`), []);
  const canThumb = vstat.state === 'ready' && has('preview_lut');
  const preview = useLutPreview(focusList, canThumb);
  /** tile / 卡片缩略图像素：全部项按 `f:引用` 取网格（无网格/取回失败不给）。 */
  const thumbsMap = useMemo(() => {
    const m = new Map<string, PixSrc>();
    if (!preview.small) return m;
    for (const f of focusList) {
      const e = preview.grids.get(gridKey(f));
      if (e && e !== 'error') m.set(gridKey(f), thumbPixels(preview.small, e));
    }
    return m;
  }, [preview.small, preview.grids, focusList]);
  const thumbOf = useCallback((id: string): PixSrc | null => thumbsMap.get(`f:${id}`) ?? null, [thumbsMap]);

  /** 卡上已有槽位的缩略图：卡上 NP3 标题与某个内置配方的标题一致时取该配方的图；
      其余（文件写入的、别的设备写的）效果未知，不画。 */
  const cardThumbOf = useCallback((cardTitle: string): PixSrc | null => {
    const p = builtinNp3.find(x => x.title === cardTitle);
    return p ? thumbsMap.get(`f:${p.ref}`) ?? null : null;
  }, [builtinNp3, thumbsMap]);

  /** 队列成员 → 绑定槽位（tile 选中态与角标、文件卡角标、槽位架）。 */
  const slotOf = useCallback(
    (id: string) => queue.find(m => m.id === id)?.slot ?? -1,
    [queue],
  );

  /** 配方 → 已写入槽位列表（内置列表「已写入」徽标）：np3 槽位 title 与配方相机名
      精确等值，槽位刷新时实时重算。只接内置 tab——「我的」文件列表不匹配。 */
  const writtenMap = useMemo(() => writtenSlotsByTitle(slotItems), [slotItems]);
  const writtenOf = useCallback(
    (id: string) => {
      const p = builtinNp3.find(x => x.ref === id);
      return (p && writtenMap.get(p.title)) ?? [];
    },
    [builtinNp3, writtenMap],
  );

  /** 放大弹窗的上一个/下一个：在全部可预览项中循环。 */
  const zoomMove = useCallback(
    (delta: number): void => {
      const idx = focusList.findIndex(f => gridKey(f) === focusKey);
      if (idx < 0) return;
      const nx = focusList[(idx + delta + focusList.length) % focusList.length];
      if (!nx) return;
      setFocusKey(gridKey(nx));
    },
    [focusList, focusKey],
  );

  const count = queue.length;
  // 移动在途时写入不能开始（守卫同款进 runNp3Write）：槽位表正被移动改写。
  const goDisabled = busy || move.moving || !!access || !count || !page.out;
  const local = !tgt.drives.some(d => d.path === page.out);
  const usedSlots = slotItems.filter(s => s.exists).length;
  /** 队列成员显示名（进度行、结果回落）：内置配方名或文件相机名。 */
  const nameOf = useCallback((id: string): string => {
    const p = builtinNp3.find(x => x.ref === id);
    if (p) return lutName(p, lang);
    const f = files.find(g => g.path === id);
    return f ? fileDisplayName(f) : id;
  }, [builtinNp3, files, lang]);
  /** 队列成员写进卡后的名字（槽位架黄格）：内置配方 = 配方原标题，文件 = 文件相机名。
      与「卡上已有」格读到的是同一个名字——配方带了原标题时，写入前后格子文字不变
      （原标题缺失的旧版本后端退回界面语言名，写入后以卡上标题为准）。 */
  const cameraNameOf = useCallback((id: string): string => {
    const p = builtinNp3.find(x => x.ref === id);
    return p ? lutCameraName(p, lang) : nameOf(id);
  }, [builtinNp3, lang, nameOf]);
  /** 写入参数里的相机名：内置 = 配方原标题；文件 = 输入框当前值（不 trim）。 */
  const writeTitleOf = useCallback((id: string): string => {
    const p = builtinNp3.find(x => x.ref === id);
    if (p) return p.title;
    const f = files.find(g => g.path === id);
    return f ? f.title : '';
  }, [builtinNp3, files]);

  /** 内置配方 → LutThumbGrid 条目（标题下带创作者行，搜索含标签）。直接算：
      t() 的语言依赖对 lint 不可见，useMemo 反而要在依赖里骗 lang（Task 8）。 */
  const recipeItems = builtinNp3.map(p => ({
    id: p.ref,
    zh: p.zh,
    en: p.en,
    title: p.title,
    sub: p.author ? t('cc_creator', { a: p.author }) : '',
    keywords: [p.author, p.tags_zh, p.tags_en].join(' '),
  }));

  /** 旧 runNp3 1614–1651：按队列绑定的槽位逐项写入。 */
  const runNp3Write = async (): Promise<void> => {
    const items = [...queue].sort((a, b) => a.slot - b.slot);
    const folder = outputPath(targetStore.getState().folders.np3);
    if (busy || move.moving || access || !items.length || !folder) return;
    setBusy(true);
    cancelRef.current = false;
    setStopReq(false);
    writeSeq.current += 1;
    del.clearNote();
    move.clearNote();
    setResult(null);
    const multi = items.length > 1;
    const written: string[] = [];
    const errors: string[] = [];
    for (let i = 0; i < items.length && !cancelRef.current; i++) {
      const m = items[i];
      if (!m) break;
      const cur = m.slot;
      const itemName = nameOf(m.id);
      if (multi) setProg({ cur: i, total: items.length, name: itemName });
      const r = await callApi('convert_cloud_np3', [m.id, folder, cur, writeTitleOf(m.id)]);
      const rec = asRecord(r);
      if (rec && rec.ok) {
        written.push(`B${pad2(cur)} · ${(typeof rec.title === 'string' && rec.title) || itemName}`);
        // ok 回复携带最新槽位占用：刷新网格（旧 runNp3 1658）。
        if (Array.isArray(rec.np3_slots)) setSlotsInfo(rec.np3_slots as Np3SlotInfo[]);
      } else {
        errors.push(`B${pad2(cur)}: ${msgOf(r)}`);
        if (rec && rec.status === 'access') {
          if (folder === outputPath(targetStore.getState().folders.np3)) setAccess(r);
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
    <div className="np3-page">
    <div className="np3-cols" style={split.style}>
    <div className="panel np3-pick">
      <div className="np3-ch">
        <b>{t('cc_pick_head')}</b>
        <SegRow
          mode="tabs"
          label={t('tab_np3')}
          value={mode}
          options={[
            { key: 'builtin', label: t('lut_builtin', { n: builtinNp3.length }) },
            { key: 'file', label: t('cc_mine') },
          ]}
          onChange={key => { setMode(key as 'builtin' | 'file'); setResult(null); }}
        />
        {mode === 'builtin' ? (
          // 搜索框在头行右端（原型 .wl-search margin-left:auto），不占缩略图网格的格子
          <input
            className="np3-search"
            type="text"
            data-testid="np3-search"
            placeholder={t('cc_search_ph')}
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
        ) : null}
      </div>

      {mode === 'builtin' ? (
        <>
          <LutThumbGrid
            ns="np3"
            luts={recipeItems}
            slotOf={slotOf}
            writtenOf={writtenOf}
            focusId={focus?.ref ?? ''}
            query={query}
            canThumb={canThumb}
            thumbOf={thumbOf}
            onToggle={togglePick}
            onFocus={focusRef}
            onPreview={focusRef}
            emptyText={t('cc_search_none')}
          />
        </>
      ) : (
        <Np3FileList
          files={files}
          slotOf={slotOf}
          focusId={focus?.ref ?? ''}
          canThumb={canThumb}
          thumbOf={thumbOf}
          busy={busy}
          onPick={() => void pickNp3Files()}
          onToggle={toggleFile}
          onFocus={focusRef}
          onPreview={focusRef}
          onTitleChange={setTitleAt}
          onRemove={removeFile}
        />
      )}
      <div className="np3-foot">
        {/* 教学文案随队列换边（照片 LUT 页同款）：空态占左侧；选中后左 span 让给
            「已选…」，文案移到右侧紧挨清空按钮。页签切换是纯展示，脚注两态通用 */}
        <span>
          {count
            ? t('lut_foot', { n: count, d: foldSlots(queue.map(m => m.slot), lang, 'B') })
            : t('cc_foot_hint')}
        </span>
        <span className="sp" />
        {count ? <span className="faint">{t('cc_foot_hint')}</span> : null}
        <button type="button" className="btn sm" disabled={busy} onClick={() => { setQueue([]); setResult(null); }}>
          {t('clear')}
        </button>
      </div>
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
      ns="np3"
      focus={focus}
      preview={preview}
      subtitle={t('cc_pv_subtitle')}
      note={t('cc_pv_note')}
      onZoom={() => setZoomOpen(true)}
    />
    </div>

    <div className="np3-target">
      <div className="np3-target-row">
        <span className="lbl">{t('cc_write_to')}</span>
        <TargetCard
          page="np3"
          drives={tgt.drives}
          out={page.out}
          onSelectDrive={v => {
            if (v !== '') {
              setCustomFolder('np3', v);
              checkNp3(true);
              return;
            }
            setCustomFolder('np3', tgt.outputs ? tgt.outputs.np3 || '' : '');
            checkNp3(false);
          }}
          onBrowse={() => {
            void (async () => {
              const p = await bridge.choose_folder(page.out);
              if (!p) return;
              setCustomFolder('np3', p);
              checkNp3(false);
            })();
          }}
          busy={page.busy}
        />
        {page.out ? <code className="np3-path">{joinPath(page.out, 'Z30/NP3')}</code> : null}
        <span className="sp" />
        <button type="button" className="go" disabled={goDisabled} onClick={() => void runNp3Write()}>
          {busy ? <><span className="spin" />{t('np3_converting')}</> : count > 1 ? t('np3_go_n', { n: count }) : t('np3_go')}
        </button>
        <button type="button" className="btn danger" hidden={!(busy && count > 1)} disabled={stopReq} onClick={() => { cancelRef.current = true; setStopReq(true); }}>
          {t(stopReq ? 'stopping' : 'stop')}
        </button>
      </div>

      {/* 卡上已有格拖动 = move.swap（页面在调用栈里同步提交乐观表，FLIP 依赖）：
          canSwap 在删除在途时收掉；onSwap 先清删除回执——移动与删除共用下面那行
          状态行，先到先清、只渲染一条。 */}
      <LutSlotRack
        ns="np3"
        slotsInfo={slotItems}
        queue={queue}
        nameOf={cameraNameOf}
        thumbOf={thumbOf}
        cardThumbOf={cardThumbOf}
        canThumb={canThumb}
        usedCount={usedSlots}
        autoFill={autoFill}
        canCompact={count > 0}
        onCancel={cancelSlot}
        onMove={moveQueued}
        onAutoFillChange={setAutoFill}
        onCompact={compactNow}
        slotPrefix="B"
        onDeleteSlot={
          has('delete_cloud_np3_slot')
            ? slot => del.requestDelete(slot, slotItems.find(s => s.slot === slot)?.title ?? '')
            : undefined
        }
        capNote={t('cc_mutual')}
        canSwap={move.canSwap && !del.deleting}
        onSwap={(src, dst) => { if (del.deleting) return; del.clearNote(); move.swap(src, dst); }}
      />

      {/* 槽位回执状态行与确认弹窗（两页共用 hook / 组件）：状态行默认灰、失败红
          （.bad）——移动与删除共用这一行回执（slotNote = move.note ?? del.note），
          后触发的先清掉对方的，只渲染一条。 */}
      {slotNote ? <div className={slotNote.bad ? 'np3-ss-delnote bad' : 'np3-ss-delnote'}>{slotNote.text}</div> : null}
      <DeleteSlotConfirm pending={del.pending} kind="np3" local={local} onCancel={del.cancelDelete} onConfirm={del.confirmDelete} />

      {/* 写入的进度与结果跟着写入按钮，落在写入卡里（照片 LUT 页同款） */}
      {prog ? (
        <div className={`wl-status${stopReq ? ' stopping' : ''}`}>
          <div className="wl-status-line">
            <span className="spin" />
            <span>{stopReq ? t('stopping_wait') : t('np3_running', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</span>
            {stopReq ? <span className="mono wl-status-tail">{t('np3_batch', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</span> : null}
          </div>
          <div className="progress"><i style={{ width: `${Math.round((prog.cur * 100) / prog.total)}%` }} /></div>
        </div>
      ) : null}

      {result ? (
        <>
          <div className={`wl-status ${!result.written.length && result.errors.length ? 'bad' : 'ok'}${result.stopped ? ' stopped' : ''}`}>
            <div className="wl-status-line">
              {!result.written.length && result.errors.length ? <span className="bad-mark">✗</span> : <span className="okc">✓</span>}
              <span>{!result.written.length && result.errors.length ? t('failed_t') : t('np3_done', { n: result.written.length })}</span>
              {result.written.length ? (
                <span className="wl-hint">{t('howto')}
                  <div className="wl-detail">
                    <ol>{tl(local ? 'next_np3_local' : 'next_np3').map((s, i) => <li key={i}>{s}</li>)}</ol>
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
      {access ? <AccessCallout result={access} onRetry={() => checkNp3(true)} /> : null}
    </div>

    {zoomOpen ? (
      <LutZoomModal
        items={focusList}
        focus={focus}
        preview={preview}
        onMove={zoomMove}
        onClose={() => setZoomOpen(false)}
      />
    ) : null}
    </div>
  );
}
