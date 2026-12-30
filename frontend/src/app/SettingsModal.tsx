// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The settings sheet (old setModal + renderMirrors 867–900 + handlers
   2079–2105 + showBuilderUpdate), rebuilt on the prototype's .wl-dlg form:
   label-left / control-right rows, the download source as a select with the
   speed test folded into a summary + details, the advanced mode as a real
   switch, and a Done-only footer — every change still saves immediately.
   A failed save shows the backend key message — plan-mandated behavior. */
import { useEffect, useRef, useState } from 'react';
import type { JSX } from 'react';
import { Select } from 'radix-ui';
import { getLang, setLang, t, useLang, type TextKey } from '../i18n/i18n';
import { msgOf, type BuilderBridge } from '../bridge/api';
import type { ApiReply, Lang, MirrorSpeedRow, Settings, SpeedState } from '../bridge/types';
import { appStore, confirmDeleteOn, useAppValue } from '../state/appStore';
import { applyBuilderUpdate, chooseVersion, isLatest } from '../features/install/versionFlow';
import { Modal } from '../shared/Modal';

/** Poll cadence while a speed test runs (old pollSpeed 886). */
const SPEED_POLL_MS = 300;

const TUTORIAL_URL = 'https://github.com/WonderLantern/wonder-lantern-z30/blob/main/docs/';
const FEEDBACK_URL = 'https://github.com/WonderLantern/wonder-lantern-z30/issues';

/** Radix Select trigger 右端的自绘箭头（2026-12-25 原生 select 退役；
 *  设置弹窗三处下拉共用）。 */
function SelArrow(): JSX.Element {
  return (
    <Select.Icon className="sel-arr">
      <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
        <path d="M1.5 3.5 5 7l3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </Select.Icon>
  );
}

/** The tutorial document follows the UI language. */
function tutorialUrl(): string {
  return `${TUTORIAL_URL}${getLang() === 'en' ? 'gui-tutorial.en.md' : 'gui-tutorial.md'}`;
}

function isSpeedState(r: unknown): r is SpeedState {
  if (r === null || typeof r !== 'object' || Array.isArray(r)) return false;
  const rec = r as Record<string, unknown>;
  return typeof rec.running === 'boolean' && rec.rows !== null && typeof rec.rows === 'object';
}

function SpeedResult(props: { id: string; row: MirrorSpeedRow | undefined; best: string; top: number; running: boolean }): JSX.Element | null {
  const r = props.row;
  if (!r) return null;
  if (r.state === 'ok') {
    return (
      <>
        {props.id === props.best ? <span className="tag ok">{t('m_best')}</span> : null}
        <span className="bar"><i style={{ width: `${Math.max(3, Math.round((r.rate ?? 0) * 100 / props.top))}%` }} /></span>
        <span className="mv">{((r.rate ?? 0) / 1e6).toFixed(1)} MB/s</span>
      </>
    );
  }
  if (r.state === 'speed') {
    return <><span className="spin" /><span className="mv">{t('m_testing')}</span></>;
  }
  const key: TextKey = r.state === 'down' ? 'm_down' : r.state === 'slow' ? 'm_slow' : r.state === 'check' ? 'm_check' : props.running ? 'm_wait' : 'm_up';
  return <span className={`mv${r.state === 'down' ? ' badc' : ''}`}>{t(key)}</span>;
}

/** The settings sheet. */
export function SettingsModal(props: { bridge: BuilderBridge; open: boolean; onClose: () => void }): JSX.Element | null {
  const bridge = props.bridge;
  const settings = useAppValue(s => s.settings);
  const mirrors = useAppValue(s => s.mirrors);
  const builder = useAppValue(s => s.builder);
  const code = useAppValue(s => s.code);
  const theme = useAppValue(s => s.theme);
  useLang();
  const [speed, setSpeed] = useState<SpeedState | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [updState, setUpdState] = useState('');
  // 自定义镜像输入草稿（旧页 2086 非受控语义）：键入只进草稿，慢回复不回写。
  const [prefixDraft, setPrefixDraft] = useState<string | null>(null);
  const pollRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    if (!props.open) return;
    let stopped = false;
    const tick = async (): Promise<void> => {
      let running = false;
      try {
        const r = await bridge.speed_state();
        if (!stopped && isSpeedState(r)) {
          setSpeed(r);
          running = r.running;
        }
      } catch {
        // keep the last state
      }
      if (!stopped && running) setTimeout(() => void tick(), SPEED_POLL_MS);
    };
    pollRef.current = (): void => { if (!stopped) void tick(); };
    void tick();
    return () => { stopped = true; };
  }, [props.open, bridge]);

  const save = async (upd: Partial<Settings>): Promise<void> => {
    try {
      const r = await bridge.save_settings(upd);
      if (r !== null && typeof r === 'object' && !Array.isArray(r) && (r as { ok?: unknown }).ok === false) {
        setSaveError(msgOf(r as ApiReply));
        return;
      }
      mergeSettings(r);
      setSaveError(null);
    } catch (e) {
      setSaveError(String(e));
    }
  };

  const pickMirror = (id: string): void => {
    void save({ mirror: id }).then(() => pollRef.current());
  };

  const runSpeedTest = async (): Promise<void> => {
    try {
      const r = await bridge.speed_test();
      if (isSpeedState(r)) setSpeed(r);
    } catch {
      // keep the last state
    }
    pollRef.current();
  };

  const checkUpdate = async (): Promise<void> => {
    setUpdState(t('checking'));
    try {
      showBuilderUpdate(await bridge.builder_update(), true, setUpdState);
    } catch (e) {
      setUpdState(String(e));
    }
  };

  const advToggle = async (on: boolean): Promise<void> => {
    await save({ advanced: on });
    const st = appStore.getState();
    const sel = st.vstat.sel;
    if (!st.settings.advanced && sel && !(sel.kind === 'release' && isLatest(sel)) && st.vers?.latest) {
      await chooseVersion(bridge, { kind: 'release', name: st.vers.latest.name, sha: st.vers.latest.sha });
    }
  };

  /** Language: persist the raw choice; resolve 'auto' on the spot so the UI
   *  switches immediately (the backend resolves it again at boot). */
  const pickLang = (v: 'auto' | Lang): void => {
    const resolved: Lang = v === 'zh' || v === 'en' ? v : navigator.language.startsWith('zh') ? 'zh' : 'en';
    setLang(resolved);
    void save({ language: v });
  };

  const pickTheme = (v: 'auto' | 'light' | 'dark'): void => {
    appStore.setState(s => ({ ...s, theme: v }));
    void save({ theme: v });
  };

  /** 失焦/回车才保存自定义前缀；草稿与已存值相同则不重复提交。 */
  const commitPrefix = (): void => {
    const v = prefixDraft ?? settings.custom_prefix;
    if (v !== settings.custom_prefix) void save({ custom_prefix: v });
  };

  const rows = speed?.rows ?? {};
  const running = speed?.running ?? false;
  const best = speed?.best ?? '';
  const top = Math.max(0, ...Object.values(rows).map(r => r.rate ?? 0));
  const done = Object.values(rows).filter(r => ['ok', 'slow', 'down'].includes(r.state)).length;
  const all = running && (speed?.everything ?? false);
  const names = Object.fromEntries(mirrors.map(m => [m.id, m.name] as const));
  // 设置文件里的镜像已下线时下拉回落到 auto：只影响显示，不改 store、不保存。
  const mirrorIds = ['auto', ...mirrors.map(m => m.id), 'custom'];
  const mirrorValue = mirrorIds.includes(settings.mirror) ? settings.mirror : 'auto';
  const bestRow = best !== '' ? rows[best] : undefined;

  return (
    <Modal open={props.open} title={t('settings')} className="wl-dlg" onClose={props.onClose}>
      <form className="wl-form" onSubmit={e => e.preventDefault()}>
        <label htmlFor="set-lang">{t('set_language')}</label>
        <div>
          <Select.Root value={settings.language} onValueChange={v => pickLang(v as 'auto' | Lang)}>
            <Select.Trigger className="in" id="set-lang" data-testid="set-lang-select">
              <Select.Value>
                {{ auto: t('lang_auto'), zh: t('lang_zh'), en: t('lang_en') }[settings.language]}
              </Select.Value>
              <SelArrow />
            </Select.Trigger>
            <Select.Portal>
              <Select.Content position="popper" sideOffset={5} className="sel-pop">
                <Select.Viewport>
                  {(['auto', 'zh', 'en'] as const).map(v => (
                    <Select.Item key={v} value={v} className="sel-it" data-testid={`set-lang-opt-${v}`}>
                      <Select.ItemText>
                        {v === 'auto' ? t('lang_auto') : v === 'zh' ? t('lang_zh') : t('lang_en')}
                      </Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.Viewport>
              </Select.Content>
            </Select.Portal>
          </Select.Root>
        </div>
        <label htmlFor="set-theme">{t('set_theme')}</label>
        <div>
          <Select.Root value={theme} onValueChange={v => pickTheme(v as 'auto' | 'light' | 'dark')}>
            <Select.Trigger className="in" id="set-theme" data-testid="set-theme-select">
              <Select.Value>
                {{ auto: t('theme_auto'), light: t('theme_light'), dark: t('theme_dark') }[theme]}
              </Select.Value>
              <SelArrow />
            </Select.Trigger>
            <Select.Portal>
              <Select.Content position="popper" sideOffset={5} className="sel-pop">
                <Select.Viewport>
                  {(['auto', 'light', 'dark'] as const).map(v => (
                    <Select.Item key={v} value={v} className="sel-it" data-testid={`set-theme-opt-${v}`}>
                      <Select.ItemText>
                        {v === 'auto' ? t('theme_auto') : v === 'light' ? t('theme_light') : t('theme_dark')}
                      </Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.Viewport>
              </Select.Content>
            </Select.Portal>
          </Select.Root>
        </div>
        <label htmlFor="set-mirror">{t('mirror')}</label>
        <div>
          <Select.Root value={mirrorValue} onValueChange={v => pickMirror(v)}>
            <Select.Trigger className="in" id="set-mirror" data-testid="set-mirror-select">
              <Select.Value>
                {mirrorValue === 'auto' ? t('m_auto') : mirrorValue === 'custom' ? t('m_custom') : names[mirrorValue] ?? mirrorValue}
              </Select.Value>
              <SelArrow />
            </Select.Trigger>
            <Select.Portal>
              <Select.Content position="popper" sideOffset={5} className="sel-pop">
                <Select.Viewport>
                  {mirrorIds.map(id => (
                    <Select.Item key={id} value={id} className="sel-it" data-testid={`set-mirror-opt-${id}`}>
                      <Select.ItemText>
                        {id === 'auto' ? t('m_auto') : id === 'custom' ? t('m_custom') : names[id] ?? id}
                      </Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.Viewport>
              </Select.Content>
            </Select.Portal>
          </Select.Root>
          <div className="wl-note">{t('m_auto_note')}</div>
          {bestRow ? (
            <div className="wl-speed">
              <span className="wl-badge ok">{t('m_best')}</span>
              <b>{names[best] ?? best}</b>
              <span>{((bestRow.rate ?? 0) / 1e6).toFixed(1)} MB/s</span>
            </div>
          ) : null}
          <div className="row">
            <details className="wl-detail">
              <summary>{t('m_detail')}</summary>
              <div className="wl-mirrors">
                {mirrors.map(m => (
                  <div key={m.id} className="wl-mrow">
                    <span className="mn">{m.name}</span>
                    <SpeedResult id={m.id} row={rows[m.id]} best={best} top={top} running={running} />
                  </div>
                ))}
              </div>
            </details>
            <button type="button" className="btn sm" disabled={all} onClick={() => void runSpeedTest()}>
              {all ? <><span className="spin" /> {done}/{mirrors.length}</> : t((speed?.everything ?? false) ? 'm_retest' : 'm_test')}
            </button>
          </div>
          {settings.mirror === 'custom' ? (
            <input
              className="in mt"
              style={{ width: '100%' }}
              placeholder="https://example.com/"
              spellCheck={false}
              value={prefixDraft ?? settings.custom_prefix}
              onChange={e => setPrefixDraft(e.target.value)}
              onBlur={() => commitPrefix()}
              onKeyDown={e => { if (e.key === 'Enter') commitPrefix(); }}
            />
          ) : null}
          {saveError ? <div className="badc mt">{saveError}</div> : null}
        </div>
        <label htmlFor="set-advanced">{t('advanced')}</label>
        <div>
          <label className="wl-tgl">
            <input
              id="set-advanced"
              type="checkbox"
              role="switch"
              aria-label={t('advanced')}
              checked={settings.advanced}
              onChange={e => void advToggle(e.target.checked)}
            />
            <span>{settings.advanced ? t('adv_on') : t('adv_off')}</span>
          </label>
          <div className="wl-note">{t('adv_note')}</div>
        </div>
        <label htmlFor="set-confirm-delete">{t('set_confirm_delete')}</label>
        <div>
          <label className="wl-tgl">
            <input
              id="set-confirm-delete"
              type="checkbox"
              role="switch"
              aria-label={t('set_confirm_delete')}
              checked={confirmDeleteOn()}
              onChange={e => void save({ confirm_delete: e.target.checked })}
            />
            <span>{confirmDeleteOn() ? t('adv_on') : t('adv_off')}</span>
          </label>
          <div className="wl-note">{t('set_confirm_note')}</div>
        </div>
      </form>
      <hr className="wl-hr" />
      <dl className="wl-form">
        <dt>{t('st_version')}</dt>
        <dd>
          <div className="row">
            <span className="mono">{builder || '—'}</span>
            <button type="button" className="btn sm" onClick={() => void checkUpdate()}>{t('check_update')}</button>
            <span className="muted">{updState}</span>
          </div>
          {code ? <div className="wl-note">{t('st_code', { v: code })}</div> : null}
        </dd>
        <dt>{t('st_help')}</dt>
        <dd>
          <div className="row">
            <button type="button" className="btn sm" onClick={() => void bridge.open_url(tutorialUrl())}>{t('help_tutorial')}</button>
            <button type="button" className="btn sm" onClick={() => void bridge.open_url(FEEDBACK_URL)}>{t('help_feedback')}</button>
          </div>
          <div className="wl-note">{t('st_help_note')}</div>
        </dd>
      </dl>
      <div className="wl-foot">
        <button type="button" className="btn pri" onClick={props.onClose}>{t('st_done')}</button>
      </div>
    </Modal>
  );
}

// -- helpers kept small and below the component ---------------------------

function mergeSettings(r: unknown): void {
  if (r === null || typeof r !== 'object' || Array.isArray(r)) return;
  const rec = r as Record<string, unknown>;
  appStore.setState(s => ({
    ...s,
    settings: {
      mirror: typeof rec.mirror === 'string' ? rec.mirror : s.settings.mirror,
      custom_prefix: typeof rec.custom_prefix === 'string' ? rec.custom_prefix : s.settings.custom_prefix,
      advanced: typeof rec.advanced === 'boolean' ? rec.advanced : s.settings.advanced,
      confirm_delete: typeof rec.confirm_delete === 'boolean' ? rec.confirm_delete : s.settings.confirm_delete,
      language: rec.language === 'zh' || rec.language === 'en' || rec.language === 'auto' ? rec.language : s.settings.language,
      theme: rec.theme === 'auto' || rec.theme === 'light' || rec.theme === 'dark' ? rec.theme : s.settings.theme,
    },
  }));
}

function showBuilderUpdate(r: unknown, manual: boolean, setUpdState: (msg: string) => void): void {
  const rec = r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
  if (!rec || rec.ok !== true) {
    if (manual) setUpdState(typeof rec?.error === 'string' && rec.error ? rec.error : 'error');
    return;
  }
  if (rec.newer !== true) {
    if (manual) setUpdState(t('up_to_date'));
    return;
  }
  applyBuilderUpdate(r as ApiReply);
  setUpdState(t('update_found', { v: String(rec.latest ?? '').replace(/^builder-v/, '') }));
}
