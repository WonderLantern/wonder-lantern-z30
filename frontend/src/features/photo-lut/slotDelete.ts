// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 槽位删除流程两页共用的文案与类型（照片 LUT 页 / 云创色彩页）：× 按钮与弹窗里的
   槽位指称、待确认的删除、槽位架下方的删除状态行。 */
import { t } from '../../i18n/i18n';
import { pad2 } from './lutState';

/** 卡上槽位在删除文案里的指称：带标题 = t('del_target') → LUT03「Velvia 50」，无标题只有编号 → LUT03。 */
export function slotTarget(prefix: string, slot: number, title: string): string {
  const id = `${prefix}${pad2(slot)}`;
  return title ? t('del_target', { s: id, n: title }) : id;
}

/** 待确认的删除：槽位、打开弹窗时看到的卡上标题、目标目录、卡内容签名、写入代次快照。 */
export interface PendingDelete {
  /** 要删的槽位号（1 起）。 */
  readonly slot: number;
  /** 打开弹窗时看到的卡上标题（无标题为空串）。 */
  readonly title: string;
  /** 目标目录；弹窗开着时目录变了就自动关闭。 */
  readonly folder: string;
  /** 打开弹窗时的卡内容签名；变了（换卡）就自动关闭。 */
  readonly sig: string;
  /** 发起时的写入代次；确认落盘的窗口里有写入开始过（≠ 快照）就作废这次删除。 */
  readonly wseq: number;
}

/** 卡上槽位操作的状态行（删除 / 拖动调整共用）；bad = 操作失败（红）。 */
export interface DeleteNote {
  /** 状态行文字：「已删除 …」「已互换 …」或「删除失败：…」等。 */
  readonly text: string;
  /** 操作失败：红色。 */
  readonly bad: boolean;
}
