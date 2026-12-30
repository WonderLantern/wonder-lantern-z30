// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The feature picker (old featBox + renderFeatures 1149–1165 + handlers
   1998–2012), rebuilt on the prototype's segmented control: the
   everything/custom switch is a .wl-seg pair, the feature chips stay visible
   in both modes, and the description panel under them follows hover, focus
   and click. Changing the selection clears the right-hand done card. The
   experimental mods moved to the page's advanced section (AdvancedSection). */
import { useRef, useState } from 'react';
import type { JSX } from 'react';
import { t, useLang } from '../../i18n/i18n';
import { useSlideThumb } from '../../shared/useSlideThumb';
import { appStore, useAppValue } from '../../state/appStore';

/** Seed a non-full states map from the version's full set (old handlers). */
function seedFull(full: string[]): Record<string, boolean> {
  const seeded: Record<string, boolean> = {};
  for (const m of full) seeded[m] = true;
  return seeded;
}

/** The feature picker of the build step. */
export function FeaturePicker(): JSX.Element | null {
  const info = useAppValue(s => s.info);
  const states = useAppValue(s => s.states);
  const lang = useLang();
  // 列表下方固定说明区：默认全部功能总说明，悬停/聚焦/点击胶囊后跟随该功能。
  const [descId, setDescId] = useState('full');
  const segRef = useRef<HTMLDivElement>(null);
  const thumb = useSlideThumb(segRef);
  if (!info) return null;
  const full = !!states.full;
  // 三处写 store 的地方统一走这里：改动选择即收起右栏完成卡。
  const setStates = (next: Record<string, boolean>): void => {
    appStore.setState(s => ({ ...s, states: next, result: null }));
  };
  const pickSegment = (wantFull: boolean): void => {
    if (wantFull && !full) setStates({ full: true });      // 已是满选则不动，完成卡保留
    else if (!wantFull && full) setStates(seedFull(info.full ?? []));   // 满选 → 逐项全开；已是自定义则不动
  };
  const pickPreset = (n: string): void => {
    const base = full ? seedFull(info.full ?? []) : states;
    setStates({ ...base, [n]: !base[n] });
  };
  const chips = (info.presets ?? []).filter(n => n !== 'full');
  const descTitle = descId === 'full'
    ? (info.titles[lang]?.full ?? t('all'))
    : (info.titles[lang]?.[descId] ?? descId);
  return (
    <div>
      <div ref={segRef} className="wl-seg" role="group" aria-label={t('s_feat')}>
        {thumb && (
          <span
            aria-hidden
            className="seg-thumb"
            style={{ transform: `translateX(${thumb.x}px)`, width: `${thumb.w}px` }}
          />
        )}
        <button
          type="button"
          className={`seg${full ? ' on' : ''}`}
          aria-pressed={full}
          onMouseEnter={() => setDescId('full')}
          onClick={() => { setDescId('full'); pickSegment(true); }}
        >
          {t('feat_all')}
        </button>
        <button
          type="button"
          className={`seg${full ? '' : ' on'}`}
          aria-pressed={!full}
          onMouseEnter={() => setDescId('full')}
          onClick={() => pickSegment(false)}
        >
          {t('custom')}
        </button>
      </div>
      <div className="wl-chips">
        {chips.map(n => (
          <button
            type="button"
            key={n}
            className={`wl-fchip${(full ? (info.full ?? []).includes(n) : !!states[n]) ? ' on' : ' off'}${descId === n ? ' cur' : ''}`}
            onMouseEnter={() => setDescId(n)}
            onFocus={() => setDescId(n)}
            onClick={() => { setDescId(n); pickPreset(n); }}
          >
            {info.titles[lang]?.[n] ?? n}
          </button>
        ))}
      </div>
      <div className="wl-desc">
        <b>{descTitle}</b>
        <span>{info.labels?.[lang]?.[descId] ?? ''}</span>
      </div>
      <div className="wl-note">{t('feat_hint')}</div>
    </div>
  );
}
