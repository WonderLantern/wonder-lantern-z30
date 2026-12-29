// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 两页共用的卡上槽位删除流程（照片 LUT 页 / 云创色彩页）：× 点击 → 默认弹确认
   （DeleteSlotConfirm 渲染 pending）→ 后端删除 → 槽位架下方的删除状态行。
   回复守卫与页面的槽位检查同款：删除与检查共用 checkTicket（重查或再次删除都会
   顶掉在途回复），writeSeq 另守写入开始；确认弹窗记着产生它的目标目录、卡内容
   签名与写入代次，变了（渲染期比较）就自动作废，勾了「不再确认」时落盘的窗口
   里变了（confirmDelete 发请求前重验）就丢弃，不发请求；状态行只记目录、只按
   目录作废——不让上一张卡的提示留在新目标下。 */
import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { callApi, getBridge, msgOf } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t } from '../../i18n/i18n';
import { confirmDeleteOn, setConfirmDelete } from '../../state/appStore';
import { slotTarget, type DeleteNote, type PendingDelete } from './slotDelete';

/** useSlotDelete 的输入：两页各自组装（删除方法、回复里的槽位键、当前目标、
    在途守卫的票号与代次、成功 / 待授权的回调）。 */
export interface SlotDeleteOptions<S> {
  readonly method: 'delete_lut_slot' | 'delete_cloud_np3_slot';
  readonly slotsKey: 'lut_slots' | 'np3_slots';      // 也决定状态行里的槽位前缀：LUT / B
  readonly folder: string;                           // 当前目标目录；空串 = 没有目标
  readonly sig: string;                              // 当前卡内容签名
  readonly busy: boolean;
  readonly canDelete: boolean;                       // = has(method)
  readonly checkTicket: RefObject<number>;           // 与槽位检查共用：重查或再次删除都会顶掉在途回复
  readonly writeSeq: RefObject<number>;              // 页面在写入循环开始时 +1
  readonly onSlots: (slots: S[]) => void;            // 成功：回复里的新槽位表
  readonly onAccess: (r: ApiReply) => void;          // macOS 待授权
  /** 通过门控、即将发起删除时调用（开弹窗或直接删除之前；页面用来清掉移动回执）。 */
  readonly onStart?: () => void;
}

/** useSlotDelete 的输出：确认弹窗状态（pending / cancelDelete / confirmDelete）、
    在途标志（deleting）与槽位架下方的删除状态行（note / clearNote）。 */
export interface SlotDelete {
  readonly requestDelete: (slot: number, title: string) => void;   // × 点击
  readonly pending: PendingDelete | null;
  readonly cancelDelete: () => void;
  readonly confirmDelete: (dontAsk: boolean) => Promise<void>;
  readonly deleting: boolean;                        // 从发起删除到回复之间为真
  readonly note: DeleteNote | null;
  readonly clearNote: () => void;
}

/** 状态行的内部形态：附上产生它的目录，渲染期比较目录决定去留（行为第 6 条）。 */
interface NoteState {
  readonly note: DeleteNote;
  readonly folder: string;
}

export function useSlotDelete<S extends { slot: number; exists: boolean; title?: string }>(
  o: SlotDeleteOptions<S>,
): SlotDelete {
  const [pending, setPending] = useState<PendingDelete | null>(null);
  const [noteState, setNoteState] = useState<NoteState | null>(null);
  /** 在途标志：runDelete 里置位与复位（try / finally），供页面禁用拖拽等在途互斥。 */
  const [deleting, setDeleting] = useState(false);
  /** 回复守卫用的最新目录 / 卡内容签名 / 忙碌：在 effect 里同步（渲染期不读写 ref），
      异步回调里读不受限——confirmDelete 落盘后的续体里，闭包 props 还是点击那一刻
      的旧值，重验必须读这里。 */
  const folderRef = useRef(o.folder);
  const sigRef = useRef(o.sig);
  const busyRef = useRef(o.busy);
  useEffect(() => {
    folderRef.current = o.folder;
    sigRef.current = o.sig;
    busyRef.current = o.busy;
  });

  // 渲染期间调整模式（官方对「prop/state 变化时重置 state」的推荐写法，两页已用）：
  // 弹窗开着时开始写入、目标目录或卡内容签名变了 → 自动关闭，不执行；
  // 状态行不是当前目标产生的 → 清空，不让上一张卡的「已删除」留在新目标下面。
  if (pending && (o.busy || pending.folder !== o.folder || pending.sig !== o.sig)) {
    setPending(null);
  }
  if (noteState && noteState.folder !== o.folder) {
    setNoteState(null);
  }

  /** 把「以后删除不再确认」先落盘再改 store（只改内存不落盘的话重启后就回来了）。
      返回给状态行的补充说明；null = 保存成功。 */
  const saveNoAsk = async (): Promise<string | null> => {
    const bridge = getBridge();
    if (!bridge) return msgOf({ ok: false, key: 'failed', detail: 'Error: bridge unavailable' });
    try {
      const r = await bridge.save_settings({ confirm_delete: false });
      if (r !== null && typeof r === 'object' && !Array.isArray(r) && (r as Record<string, unknown>).ok === false) {
        return msgOf(r as ApiReply);
      }
    } catch (e) {
      return String(e);
    }
    setConfirmDelete(false);
    return null;
  };

  /** 状态行里的槽位前缀：照片 LUT 用 LUT，云创色彩用 B。 */
  const prefix = o.slotsKey === 'lut_slots' ? 'LUT' : 'B';

  /** 删除动作本体：按发起时的票号 / 代次 / 目录守卫回复，迟到的过期快照一律丢弃。
      saveNote 非 null = 「不再确认」没保存成功的说明，追加在成功状态行后面。
      开头的两个本地别名：react-hooks/immutability 只把「名字以 Ref 结尾的变量的
      .current」当作可写 ref（官方 hint：rename the variable to end in "Ref"），
      而共用票号本来就要在删除发起时顶掉在途回复——别名放在本函数内（只在事件
      回调里执行，渲染期不碰），语义不变，仍是与页面槽位检查共用的同一票号。 */
  const runDelete = async (req: PendingDelete, saveNote: string | null): Promise<void> => {
    const checkTicketRef = o.checkTicket;
    const writeSeqRef = o.writeSeq;
    const ticket = ++checkTicketRef.current;
    const wseq = writeSeqRef.current;
    setDeleting(true);
    try {
      const r = await callApi(o.method, [req.folder, req.slot]);
      if (ticket !== checkTicketRef.current || req.folder !== folderRef.current || writeSeqRef.current !== wseq) return;
      const rec = r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
      if (rec && rec.ok) {
        o.onSlots(Array.isArray(rec[o.slotsKey]) ? (rec[o.slotsKey] as S[]) : []);
        const done = t('del_done', { target: slotTarget(prefix, req.slot, req.title) });
        setNoteState({
          folder: req.folder,
          note: { text: saveNote === null ? done : `${done} · ${t('del_pref_savefail', { d: saveNote })}`, bad: false },
        });
        return;
      }
      if (rec && rec.status === 'access') {
        // macOS 待授权：交给页面的授权提示链路，不动状态行。
        o.onAccess(r);
        return;
      }
      // 失败：回复带错误码就照原样走 msgOf（delete_denied / delete_failed 都有自己的
      // 文案键）；否则（旧后端 / 桥异常，没有码可查）包一层「删除失败：」。
      const keyed = rec !== null && typeof rec.key === 'string' && rec.key !== '';
      setNoteState({
        folder: req.folder,
        note: { text: keyed ? msgOf(r) : t('del_failed', { d: msgOf(r) }), bad: true },
      });
    } finally {
      setDeleting(false);
    }
  };

  /** × 点击：写入忙、后端没有这个方法、或没有目标目录时忽略；确认开着先弹窗，
      关着（勾过「不再确认」或设置里关了）直接删。 */
  const requestDelete = (slot: number, title: string): void => {
    if (o.busy || !o.canDelete || !o.folder) return;
    const req: PendingDelete = { slot, title, folder: o.folder, sig: o.sig, wseq: o.writeSeq.current };
    o.onStart?.();                                     // 通过门控、开弹窗或发起之前（页面清掉移动回执）
    if (confirmDeleteOn()) {
      setPending(req);
      return;
    }
    void runDelete(req, null);
  };

  const cancelDelete = (): void => {
    setPending(null);
  };

  /** 弹窗点「删除」：取走待删项并关弹窗；勾了「不再确认」先落盘——保存失败不影响
      本次删除，说明进状态行，下次仍然询问。落盘的窗口里目标可能变了（并发写入 /
      换卡 / 换目录）：按发起时的快照重验，变了就作废——用户确认过的东西已经不在
      那张卡的那个位置上，宁可不删（后端另有写锁兜底：忙时删除不动文件）。 */
  const confirmDelete = async (dontAsk: boolean): Promise<void> => {
    const req = pending;
    setPending(null);
    if (!req) return;
    const saveNote = dontAsk ? await saveNoAsk() : null;
    if (busyRef.current || req.folder !== folderRef.current || req.sig !== sigRef.current
      || o.writeSeq.current !== req.wseq) return;
    await runDelete(req, saveNote);
  };

  const clearNote = useCallback((): void => {
    setNoteState(null);
  }, []);

  return { requestDelete, pending, cancelDelete, confirmDelete, deleting, note: noteState === null ? null : noteState.note, clearNote };
}
