// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页的位置格子（原型 wl-sslots 的移植）：全按五个，可选半按一个，标题 +
   卡上路径 + 状态行。格子是 div[role=button] 而不是 <button>——试听按钮要嵌
   在格子内（button 不可嵌套）；Enter / Space 选中（Space 阻止页面滚动），
   aria-pressed 标单选；写入进行中格子不可切换。canRead 且卡上已有的格子
   底部有试听按钮（裁定 1：含当前选中的格子——替换前试听最合理），点击
   stopPropagation 不触发选中；播放中的按钮文字与无障碍名同为「停止」。 */

import type { JSX, KeyboardEvent } from 'react';
import { t } from '../../i18n/i18n';
import { soundSlots, sndRel, type SoundSlotId } from './pcm';
import { slotTitle, tileState, type SoundSlotInfo, type TileState } from './soundState';

export interface SndSlotTilesProps {
  selected: SoundSlotId;
  supportsHalf?: boolean;
  busy: boolean;                         // 写入进行中：格子不可切换、试听禁用
  onSelect: (id: SoundSlotId) => void;
  /** 位置状态表（页面检查后接入）；缺省 = 状态未知，状态行为空。 */
  slots?: readonly SoundSlotInfo[];
  /** has('read_sound')；true 时卡上已有的格子渲染试听按钮。 */
  canRead?: boolean;
  /** 正在试听的卡上位置；该格按钮显示「停止」。 */
  playing?: SoundSlotId | null;
  onPlay?: (id: SoundSlotId) => void;
}

/** 格子状态行的文案：状态未知为空；选中的已有位置预告本次写入。
 *  时长单位在数值文案后拼接（secsOf 只给数值）。 */
function noteText(state: TileState): string {
  switch (state.kind) {
    case 'unknown':
      return '';
    case 'new':
      return t('snd_slot_new');
    case 'replace':
      return state.d ? t('snd_slot_replace', { d: `${state.d} s` }) : t('snd_slot_new');
    case 'has':
      return state.d ? t('snd_slot_has', { d: `${state.d} s` }) : t('snd_slot_has_plain');
    case 'empty':
      return t('snd_slot_empty');
  }
}

export function SndSlotTiles(props: SndSlotTilesProps): JSX.Element {
  return (
    <div className='snd-tiles' data-testid='snd-tiles'>
      {soundSlots(props.supportsHalf).map(id => {
        const on = id === props.selected;
        const path = sndRel(id);
        const file = path.lastIndexOf('/') + 1;   // 窄窗口优先在目录后换行，保留完整文件名
        const readable = props.canRead === true
          && props.slots?.find(s => s.slot === id)?.exists === true;
        return (
          <div key={id} role='button' tabIndex={0} aria-pressed={on}
            aria-disabled={props.busy || undefined}
            className={on ? 'snd-tile on' : 'snd-tile'} data-testid={`snd-tile-${id}`}
            onClick={() => { if (!props.busy) props.onSelect(id); }}
            onKeyDown={(e: KeyboardEvent<HTMLDivElement>) => {
              if (props.busy || (e.key !== 'Enter' && e.key !== ' ')) return;
              if (e.key === ' ') e.preventDefault();
              props.onSelect(id);
            }}>
            <b>{slotTitle(id)}</b>
            <code>{path.slice(0, file)}<wbr />{path.slice(file)}</code>
            <span className='note'>{noteText(tileState(props.slots ?? [], id, on))}</span>
            {readable && (
              <button type='button' className={props.playing === id ? 'btn sm snd-try on' : 'btn sm snd-try'}
                aria-label={props.playing === id ? t('stop') : t('snd_try_aria', { t: slotTitle(id) })} disabled={props.busy}
                onClick={e => { e.stopPropagation(); props.onPlay?.(id); }}>
                {props.playing === id ? t('stop') : t('snd_try')}
              </button>
            )}
          </div>
        );
      })}
    </div>
  );
}
