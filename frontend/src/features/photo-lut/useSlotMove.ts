// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两页共用的卡上槽位拖动调整流程（照片 LUT 页 / 云创色彩页）：槽位架的 onSwap →
   乐观提交（swapSlots 出新表先上屏）→ 后端移动 → 回执。回复守卫与删除、槽位检
   查同款：共用 checkTicket（重查、删除、再次移动都会顶掉在途回复），writeSeq
   另守写入开始；状态行与删除回执同形（DeleteNote），只记目录、只按目录作废。
   失败一律退回发起前的表；macOS 待授权交给页面的授权链路。 */
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { callApi, msgOf } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { swapSlots } from './slotAssign';
import { slotTarget, type DeleteNote } from './slotDelete';

/** useSlotMove 的输入：两页各自组装（移动方法、回复里的槽位键、当前槽位表与
    目标、在途守卫的票号与代次、槽位表回写 / 待授权的回调）。 */
export interface SlotMoveOptions<S> {
  readonly method: 'move_lut_slot' | 'move_cloud_np3_slot';
  readonly slotsKey: 'lut_slots' | 'np3_slots';      // 也决定回执里的槽位前缀：LUT / B
  readonly slots: readonly S[];                      // 当前槽位表（16 条，按槽位号有序）
  readonly folder: string;                           // 当前目标目录；空串 = 没有目标
  readonly busy: boolean;                            // 写入忙
  readonly canMove: boolean;                         // = has(method)
  readonly checkTicket: RefObject<number>;           // 与槽位检查、删除共用
  readonly writeSeq: RefObject<number>;
  /** 槽位表每次变化都经它（乐观提交 / 退回 / 以后端表覆盖）：页面在里面同步 setSlotsInfo 并刷新 seenEnv。 */
  readonly onSlots: (slots: S[]) => void;
  readonly onAccess: (r: ApiReply) => void;          // macOS 待授权
}

/** useSlotMove 的输出：槽位架的 onSwap 入口、在途标志与可拖条件、移动状态行。 */
export interface SlotMove {
  readonly swap: (src: number, dst: number) => void;   // 槽位架的 onSwap 调它
  readonly moving: boolean;                            // 在途
  readonly canSwap: boolean;                           // canMove && 有目标目录 && !busy && !moving
  readonly note: DeleteNote | null;                    // 与删除回执同形的状态行
  readonly clearNote: () => void;
}

/** 状态行的内部形态：附上产生它的目录，渲染期比较目录决定去留（与删除 hook 同款）。 */
interface NoteState {
  readonly note: DeleteNote;
  readonly folder: string;
}

/** 一次移动的发起快照：守卫与回执都用发起时的值，回复到达前 props 再变也不影响。 */
interface MoveRequest<S> {
  readonly src: number;
  readonly dst: number;
  readonly folder: string;
  readonly before: readonly S[];                     // 发起前的表：失败退回、成功无表时兜底
  readonly srcTitle: string;                         // 发起时源槽位的标题
  readonly dstTitle: string;                         // 发起时目标槽位的标题
  readonly dstExists: boolean;                       // 发起时目标槽位是否占用（选回执键）
}

export function useSlotMove<S extends { slot: number; exists: boolean; title?: string }>(
  o: SlotMoveOptions<S>,
): SlotMove {
  const [moving, setMoving] = useState(false);
  const [noteState, setNoteState] = useState<NoteState | null>(null);
  /** 门控用的在途标志：与 state 同步置位复位，同批次内的连续 swap 也不会重复发起。 */
  const movingRef = useRef(false);
  /** 回复守卫用的最新目录：在 effect 里同步（渲染期不读写 ref），异步回调里读不受限。 */
  const folderRef = useRef(o.folder);
  useEffect(() => {
    folderRef.current = o.folder;
  }, [o.folder]);

  // 状态行不是当前目标产生的 → 清空，不让上一张卡的「已互换」留在新目标下面
  // （与删除 hook 同款写法）。
  if (noteState && noteState.folder !== o.folder) {
    setNoteState(null);
  }

  /** 状态行里的槽位前缀：照片 LUT 用 LUT，云创色彩用 B。 */
  const prefix = o.slotsKey === 'lut_slots' ? 'LUT' : 'B';

  /** 移动动作本体：按发起时的票号 / 代次 / 目录守卫回复，迟到的过期快照一律丢弃。
      顶票号与代次快照在本函数的同步前缀完成——async 函数体在调用处同步执行到第
      一个 await，与乐观提交同属一个同步块，先于 callApi 与一切回复处理，时序与
      细则「++checkTicket → 记 writeSeq → 置在途 → onSlots → callApi」等价。写
      props 里的 ref 放在 async 函数内是给 react-hooks/immutability 的：它只把
      异步回调里的这类写入视作事件路径（同 useSlotDelete 的 runDelete）。 */
  const runMove = async (req: MoveRequest<S>): Promise<void> => {
    const checkTicketRef = o.checkTicket;
    const writeSeqRef = o.writeSeq;
    const ticket = ++checkTicketRef.current;
    const wseq = writeSeqRef.current;
    try {
      const r = await callApi(o.method, [req.folder, req.src, req.dst]);
      if (ticket !== checkTicketRef.current || req.folder !== folderRef.current || writeSeqRef.current !== wseq) return;
      const rec = r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
      if (rec && rec.ok) {
        // 成功：以后端表覆盖（后端契约保证成功必带表——gui / mock / e2e 均如此，
        // 无表兜底分支不可达，仅为类型安全保留）；回执按发起时目标槽位是否占用
        // 选键。
        o.onSlots(Array.isArray(rec[o.slotsKey]) ? (rec[o.slotsKey] as S[]) : [...req.before]);
        const a = slotTarget(prefix, req.src, req.srcTitle);
        const b = slotTarget(prefix, req.dst, req.dstTitle);
        const text = req.dstExists ? t('move_done_swap', { a, b }) : t('move_done_to_empty', { a, b });
        setNoteState({ folder: req.folder, note: { text, bad: false } });
        return;
      }
      // 失败（含待授权）：退回发起前的表——回复带的表（哪怕是空表）也不拿它用。
      o.onSlots([...req.before]);
      if (rec && rec.status === 'access') {
        // macOS 待授权：交给页面的授权提示链路，不动状态行。
        o.onAccess(r);
        return;
      }
      // 红字：回复带错误码就照原样走 msgOf（move_denied / move_busy / move_stuck
      // 都有自己的文案键）；否则（旧后端 / 桥异常，没有码可查）包一层「调整顺序失败：」。
      const keyed = rec !== null && typeof rec.key === 'string' && rec.key !== '';
      setNoteState({
        folder: req.folder,
        note: { text: keyed ? msgOf(r) : t('move_failed', { d: msgOf(r) }), bad: true },
      });
    } finally {
      // 无论哪条路（含过期回复）：最后都在途复位。
      movingRef.current = false;
      setMoving(false);
    }
  };

  /** 拖拽落位：在途中、写入忙、后端没有这个方法、没有目标目录、同槽、源槽不在表里
      或不占用、目标槽位不在表里 → 静默返回（不提交、不调后端）。通过门控后：置在
      途、记下目录快照、同步乐观提交，再发后端（票号与代次在 runMove 的同步前缀
      处理，仍先于请求发出）。 */
  const swap = (src: number, dst: number): void => {
    if (movingRef.current || o.busy || !o.canMove || !o.folder || src === dst) return;
    const srcRec = o.slots.find(s => s.slot === src);
    const dstRec = o.slots.find(s => s.slot === dst);
    if (!srcRec || !srcRec.exists || !dstRec) return;
    const req: MoveRequest<S> = {
      src,
      dst,
      folder: o.folder,
      before: o.slots,
      srcTitle: srcRec.title ?? '',
      dstTitle: dstRec.title ?? '',
      dstExists: dstRec.exists,
    };
    movingRef.current = true;
    setMoving(true);
    o.onSlots(swapSlots(req.before, src, dst));        // 乐观提交：换好的表先上屏
    void runMove(req);
  };

  const clearNote = useCallback((): void => {
    setNoteState(null);
  }, []);

  return {
    swap,
    moving,
    canSwap: o.canMove && !!o.folder && !o.busy && !moving,
    note: noteState === null ? null : noteState.note,
    clearNote,
  };
}
