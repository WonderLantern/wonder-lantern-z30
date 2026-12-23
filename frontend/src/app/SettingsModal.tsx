// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The settings sheet (old setModal + renderMirrors 867–900 + handlers
   2079–2105 + showBuilderUpdate): download mirrors with live speed test,
   advanced mode, language/theme, builder version and update check. A failed
   save shows the backend key message — plan-mandated new behavior. */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { getLang, setLang, t, useLang, type TextKey } from '../i18n/i18n';
import { msgOf, type BuilderBridge } from '../bridge/api';
import type { ApiReply, Lang, MirrorSpeedRow, Settings, SpeedState } from '../bridge/types';
import { appStore, useAppValue } from '../state/appStore';
import { applyBuilderUpdate, chooseVersion, isLatest } from '../features/install/versionFlow';
import { Modal } from '../shared/Modal';

/** Poll cadence while a speed test runs (old pollSpeed 886). */
const SPEED_POLL_MS = 300;

const TUTORIAL_URL = 'https://github.com/WonderLantern/wonder-lantern-z30/blob/main/docs/';
const FEEDBACK_URL = 'https://github.com/WonderLantern/wonder-lantern-z30/issues';

/** The tutorial document follows the UI language. */
function tutorialUrl(): string {
  return `${TUTORIAL_URL}${getLang() === 'en' ? 'gui-tutorial.en.md' : 'gui-tutorial.md'}`;
}

function isSpeedState(r: unknown): r is SpeedState {
  if (r === null || typeof r !== 'object' || Array.isArray(r)) return false;
  const rec = r as Record<string, unknown>;
  return typeof rec.running === 'boolean' && rec.rows !== null && typeof rec.rows === 'object';
}

/** One mirror row (old renderMirrors row()): radio semantics, result extras. */
function MirrorRow(props: {
  id: string;
  name: string;
  checked: boolean;
  onPick: () => void;
  children?: ReactNode;
}): JSX.Element {
  return (
    <button type="button" className={`mr${props.checked ? ' on' : ''}`} role="radio" aria-checked={props.checked} onClick={props.onPick}>
      <span className="mn">{props.name}</span>
      {props.children ?? null}
    </button>
  );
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

  return (
    <Modal open={props.open} title={t('settings')} onClose={props.onClose}>
      <div className="field">
        <div className="row">
          <label style={{ flex: 1, fontWeight: 600 }}>{t('mirror')}</label>
          <button type="button" className="btn sm" disabled={all} onClick={() => void runSpeedTest()}>
            {all ? <><span className="spin" /> {done}/{mirrors.length}</> : t((speed?.everything ?? false) ? 'm_retest' : 'm_test')}
          </button>
        </div>
        <div className="mirrors" role="radiogroup">
          <MirrorRow id="auto" name={t('m_auto')} checked={settings.mirror === 'auto'} onPick={() => pickMirror('auto')}>
            {best ? <span className="muted">{names[best] ?? ''}</span> : null}
          </MirrorRow>
          {mirrors.map(m => (
            <MirrorRow key={m.id} id={m.id} name={m.name} checked={settings.mirror === m.id} onPick={() => pickMirror(m.id)}>
              <SpeedResult id={m.id} row={rows[m.id]} best={best} top={top} running={running} />
            </MirrorRow>
          ))}
          <MirrorRow id="custom" name={t('m_custom')} checked={settings.mirror === 'custom'} onPick={() => pickMirror('custom')} />
        </div>
        {saveError ? <div className="badc mt">{saveError}</div> : null}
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
      </div>
      <div className="field">
        <label className="toggle" style={{ color: 'var(--ink)' }}>
          <input type="checkbox" checked={settings.advanced} onChange={e => void advToggle(e.target.checked)} />
          <b>{t('advanced')}</b>
        </label>
      </div>
      <div className="field row">
        <label className="row" style={{ gap: 8 }}>
          <span>{t('set_language')}</span>
          <select
            className="in"
            aria-label={t('set_language')}
            value={settings.language}
            onChange={e => pickLang(e.target.value as 'auto' | Lang)}
          >
            <option value="auto">{t('lang_auto')}</option>
            <option value="zh">{t('lang_zh')}</option>
            <option value="en">{t('lang_en')}</option>
          </select>
        </label>
        <label className="row" style={{ gap: 8 }}>
          <span>{t('set_theme')}</span>
          <select
            className="in"
            aria-label={t('set_theme')}
            value={theme}
            onChange={e => pickTheme(e.target.value as 'auto' | 'light' | 'dark')}
          >
            <option value="auto">{t('theme_auto')}</option>
            <option value="light">{t('theme_light')}</option>
            <option value="dark">{t('theme_dark')}</option>
          </select>
        </label>
      </div>
      <div className="field">
        <div className="row">
          <span className="mono">{builder}</span>
          <button type="button" className="btn sm" onClick={() => void checkUpdate()}>{t('check_update')}</button>
          <span className="muted">{updState}</span>
        </div>
        <div className="faint">{code ? t('bundled_code', { v: code }) : ''}</div>
      </div>
      <div className="field row">
        <button type="button" className="btn" onClick={() => void bridge.open_url(tutorialUrl())}>{t('help_tutorial')}</button>
        <button type="button" className="btn" onClick={() => void bridge.open_url(FEEDBACK_URL)}>{t('help_feedback')}</button>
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
