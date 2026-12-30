// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 云创色彩页的 .NP3 文件卡片列表（原型 content-pages.html 的文件区）：选择入口行 +
   滚动区（顶部/底部渐隐提示）里的文件卡网格。正常卡 = 缩略图瓦片（左键 入队/移出
   + 切焦点，右键 仅预览）+ 版本行 + 相机名输入框（≤31 字符）+ 移除按钮；读取失败
   的卡 = 原因 + 移除。类名全部 np3 命名空间（与照片 LUT 页不撞名）。busy 拦截
   选择与移除，切换回调透传父层。 */
import { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { t } from '../../i18n/i18n';
import { paintPix, type PixSrc } from '../preview/pv';
import { pad2 } from '../photo-lut/lutState';
import { useMarkMore } from '../photo-lut/pageSkin';
import { NP3_TITLE_MAX, type Np3File } from './cloudState';

export interface Np3FileListProps {
  files: readonly Np3File[];
  /** 队列绑定的槽位（-1 = 未入队）。 */
  slotOf: (path: string) => number;
  /** 预览焦点的文件路径（'' = 无）。 */
  focusId: string;
  canThumb: boolean;
  thumbOf: (path: string) => PixSrc | null;
  busy: boolean;
  /** 「选择 .NP3 文件…」 */
  onPick: () => void;
  /** 左键卡片主体：入队 / 移出。 */
  onToggle: (path: string) => void;
  onFocus: (path: string) => void;
  /** 右键：仅预览。 */
  onPreview: (path: string) => void;
  onTitleChange: (path: string, value: string) => void;
  onRemove: (path: string) => void;
}

function Np3Thumb(props: { thumb: PixSrc }): JSX.Element {
  const cvRef = useRef<HTMLCanvasElement | null>(null);
  // 缩略图像素到位/更换后重画（jsdom 无 2d 上下文静默跳过）
  useEffect(() => {
    paintPix(cvRef.current, props.thumb);
  }, [props.thumb]);
  return <canvas ref={cvRef} width={props.thumb.w} height={props.thumb.h} />;
}

interface Np3CardProps {
  f: Np3File;
  /** 队列绑定的槽位号（-1 = 未入队）。 */
  slot: number;
  focused: boolean;
  thumb: PixSrc | null;
  busy: boolean;
  onToggle: (path: string) => void;
  onFocus: (path: string) => void;
  onPreview: (path: string) => void;
  onTitleChange: (path: string, value: string) => void;
  onRemove: (path: string) => void;
}

function Np3Card(props: Np3CardProps): JSX.Element {
  const { f, slot, focused, thumb, busy } = props;
  const err = f.error;
  if (err != null) {
    return (
      <div className="np3-fcard bad">
        <span>{t('np3_bad', { d: err })}</span>
        <button type="button" className="btn sm" aria-label={t('np3_remove')} title={t('np3_remove')} disabled={busy} onClick={() => props.onRemove(f.path)}>
          <X size={13} />
        </button>
      </div>
    );
  }
  const on = slot >= 0;
  return (
    <div className="np3-fcard">
      <button
        type="button"
        className={`np3-tile${on ? ' on' : ''}${focused ? ' np3-focus' : ''}`}
        onClick={() => {
          props.onFocus(f.path);
          props.onToggle(f.path);
        }}
        onContextMenu={e => {
          e.preventDefault();
          props.onFocus(f.path);
          props.onPreview(f.path);
        }}
      >
        <span className="np3-th">
          {thumb ? <Np3Thumb thumb={thumb} /> : null}
          {on ? <i className="np3-badge">{pad2(slot)}</i> : null}
        </span>
        <span className="np3-tn">{f.name}</span>
      </button>
      <span className="np3-fmeta">{`NP3 ${f.version} · ${f.base_name}${f.has_curve ? ' · 257pt' : ''}`}</span>
      <div className="np3-frow">
        <input
          className="in"
          value={f.title}
          maxLength={NP3_TITLE_MAX}
          placeholder={t('np3_title_ph')}
          aria-label={t('cc_name_aria', { name: f.name })}
          onChange={e => props.onTitleChange(f.path, e.target.value)}
        />
        <button type="button" className="np3-frm" aria-label={t('np3_remove')} title={t('np3_remove')} disabled={busy} onClick={() => props.onRemove(f.path)}>
          <X size={13} />
        </button>
      </div>
    </div>
  );
}

export function Np3FileList(props: Np3FileListProps): JSX.Element {
  const wrapRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  // 渐隐标记：依赖 = 文件数（内容增减不触发 scroll，靠这里重算）
  useMarkMore(wrapRef, scrollRef, props.files.length);
  return (
    <>
      <div className="np3-addrow">
        <button type="button" className="btn" disabled={props.busy} onClick={props.onPick}>
          {t('np3_pick')}
        </button>
        <span className="faint">{t('np3_support')}</span>
      </div>
      <div className="np3-scrollwrap" ref={wrapRef}>
        <div className="np3-scroll" ref={scrollRef}>
          {props.files.length === 0 ? (
            <div className="faint">{t('cc_no_files')}</div>
          ) : (
            <div className="np3-fgrid">
              {props.files.map(f => (
                <Np3Card
                  key={f.path}
                  f={f}
                  slot={props.slotOf(f.path)}
                  focused={props.focusId === f.path}
                  thumb={props.canThumb ? props.thumbOf(f.path) : null}
                  busy={props.busy}
                  onToggle={props.onToggle}
                  onFocus={props.onFocus}
                  onPreview={props.onPreview}
                  onTitleChange={props.onTitleChange}
                  onRemove={props.onRemove}
                />
              ))}
            </div>
          )}
        </div>
        <div className="np3-fade t" aria-hidden="true" />
        <div className="np3-fade b" aria-hidden="true" />
      </div>
    </>
  );
}
