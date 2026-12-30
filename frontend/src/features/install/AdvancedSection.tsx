// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The install page's advanced fold (spec 高级设置): the code-version picker
   entry, the force-loader reflash switch, the extra mods toggles (moved out
   of the feature picker) and the result detail — collapsed by default. */
import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { t, useLang } from '../../i18n/i18n';
import { appStore, useAppValue } from '../../state/appStore';
import { resultDetailOf } from './buildFlow';

/** The advanced fold of the install page, below the three steps. */
export function AdvancedSection(): JSX.Element {
  const [open, setOpen] = useState(false);
  const info = useAppValue(s => s.info);
  const mods = useAppValue(s => s.mods);
  const force = useAppValue(s => s.forceLoader);
  const result = useAppValue(s => s.result);
  useLang();
  const ok = result && result.ok ? result : null;
  return (
    <section className="adv">
      <button type="button" className="adv-t" aria-expanded={open} onClick={() => setOpen(o => !o)}>
        <ChevronRight size={12} style={{ transform: open ? 'rotate(90deg)' : undefined }} aria-hidden />
        {t('adv_title')}
      </button>
      {open ? null : <span className="wl-note">{t('adv_summary')}</span>}
      {open ? (
        <div className="adv-b">
          <div className="adv-row">
            <button
              type="button"
              className="btn sm"
              onClick={() => appStore.setState(s => ({ ...s, verModalOpen: true }))}
            >
              {t('adv_code_version')}
            </button>
          </div>
          <label className="adv-row">
            <input
              type="checkbox"
              checked={force}
              onChange={e => appStore.setState(s => ({ ...s, forceLoader: e.target.checked }))}
            />
            <span>{t('adv_force_loader')}</span>
          </label>
          {info && info.mods.length ? (
            <div className="adv-col">
              <div className="adv-h">{t('adv_modules')}</div>
              <div className="wl-chips">
                {info.mods.map(m => (
                  <button
                    type="button"
                    key={m.id}
                    className={`wl-fchip ${mods[m.id] ? 'on' : 'off'}`}
                    onClick={() => appStore.setState(s => ({ ...s, mods: { ...s.mods, [m.id]: !s.mods[m.id] } }))}
                  >
                    {m.title} <span className="faint">{m.file}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          <div className="adv-col">
            <div className="adv-h">{t('adv_result_detail')}</div>
            {ok ? <pre>{resultDetailOf(ok)}</pre> : null}
          </div>
        </div>
      ) : null}
    </section>
  );
}
