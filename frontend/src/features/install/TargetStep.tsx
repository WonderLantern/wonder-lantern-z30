// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The card step body (prototype: card tiles + the state note): one tile per
   inserted card plus the local-folder entry (CardTiles); the path input and
   browse appear only when no card is inserted or the target is local. The
   verdict rows became state notes — the phase decides the wording for a
   matched card (prototype .wl-callout), amber marks "an action is needed".
   Recheck clears an override and does NOT request access (old vRecheck 1142),
   while the access callout's retry still does. */
import { t } from '../../i18n/i18n';
import { appStore } from '../../state/appStore';
import { cardStatusOf, installPhaseOf, type CardStatus, type InstallPhase } from '../../state/target';
import {
  inspectTarget,
  selectDrive,
  setCustomFolder,
  setOverride,
  targetStore,
  useTargetPage,
} from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { AccessCallout } from '../../shared/AccessCallout';
import type { BuilderBridge } from '../../bridge/api';
import type { CardInfo } from '../../bridge/types';
import { CardTiles } from './CardTiles';

/** The state notes (old renderDrives 1114–1143): amber marks that an action
 *  is needed. onRetry serves the access callout (requests access); onRecheck
 *  is the plain recheck button. */
function Verdict(props: {
  card: CardInfo | null;
  status: CardStatus | null;
  phase: InstallPhase;
  local: boolean;
  out: string;
  onRetry: () => void;
  onRecheck: () => void;
}): JSX.Element | null {
  const { card, status, phase, local, out, onRetry, onRecheck } = props;
  if (!out) return null;
  if (status === null) {
    return <div className="verdict"><span className="spin" /><span className="vt">{t('v_checking')}</span></div>;
  }
  if (status === 'access') return <AccessCallout result={card} onRetry={onRetry} />;
  const recheck = <button type="button" className="btn sm" onClick={onRecheck}>{t('recheck')}</button>;
  const resident = (id: string | undefined, fallback: string | undefined): string =>
    id ? `v${id}` : fallback ?? '?';
  let row: JSX.Element;
  if (status === 'mismatch') {
    const old = resident(card?.card_version, card?.card_resident_id);
    const need = resident(card?.expected_version, card?.expected_resident_id);
    row = (
      <div className="verdict warn amber">
        <span className="vi warnc">!</span>
        <span className="vt">{t('v_mismatch')} <span className="mono">{old} → {need}</span></span>
        {recheck}
      </div>
    );
  } else if (status === 'present') {
    row = (
      <div className="verdict warn amber">
        <span className="vi warnc">!</span>
        <span className="vt">{t('v_present')}</span>
        {recheck}
      </div>
    );
  } else if (status === 'legacy') {
    return null;
  } else if (status === 'match') {
    if (phase === 'patch-update') {
      row = <div className="verdict"><span className="vt">{t('card_installed')}</span></div>;
    } else if (phase === 'patch-first') {
      row = <div className="verdict"><span className="vt">{t('card_ran')}</span></div>;
    } else if (phase === 'awaiting-camera') {
      row = <div className="verdict amber"><span className="vt">{t('card_await')}</span></div>;
    } else {
      row = (
        <div className="verdict ok">
          <span className="vi okc">✓</span>
          <span className="vt">{t('v_match')}</span>
        </div>
      );
    }
  } else {
    // missing on a real card → first-time install; on a local folder → plain
    // path note; anything else (unknown) → no loader record.
    row = status === 'missing' && !local ? (
      <div className="verdict amber"><span className="vt">{t('card_new')}</span></div>
    ) : status === 'missing' ? (
      <div className="verdict warn amber">
        <span className="vi warnc">!</span>
        <span className="vt">{t('v_missing')}</span>
        {recheck}
      </div>
    ) : (
      <div className="verdict warn amber">
        <span className="vi warnc">?</span>
        <span className="vt">{t('v_unknown')}</span>
        {recheck}
      </div>
    );
  }
  return (
    <>
      {row}
      {card?.fat32_pat_sync === 'missing' ? (
        <div className="verdict warn amber"><span className="vi warnc">!</span><span className="vt">{t('fat32_pat_missing')}</span></div>
      ) : null}
      {card?.fat32_pat_sync === 'mismatch' ? (
        <div className="verdict warn amber"><span className="vi warnc">!</span><span className="vt">{t('fat32_pat_mismatch')}</span></div>
      ) : null}
    </>
  );
}

/** The card step body of the install page. */
export function TargetStep(props: { bridge: BuilderBridge }): JSX.Element {
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('build');
  const status = cardStatusOf(tgt.card);
  const phase = installPhaseOf(tgt.card ?? { ok: false });
  // The access callout's retry still asks the OS for card access; a plain
  // recheck does not (old vRecheck) and drops any pinned override.
  const retryAccess = (): void => void inspectTarget(true);
  const recheck = (): void => {
    setOverride(null);
    void inspectTarget(false);
  };
  const dropPin = (): void => {
    setOverride(null);
    targetStore.setState(p => ({ ...p, card: null, cardBusy: false }));
    appStore.setState(s => ({ ...s, result: null, opened: null }));
  };
  const pickDrive = (path: string): void => {
    if (path !== '') {
      selectDrive(path, true);
      return;
    }
    // The local-folder tile: switch to a folder target — the last local
    // value, else the boot default — dropping the pinned step and result.
    const local = tgt.mode === 'local'
      ? tgt.path
      : tgt.outputs ? tgt.outputs.patch || tgt.outputs.loader || '' : '';
    dropPin();
    setCustomFolder('build', local);
    void inspectTarget();
  };
  const browse = async (): Promise<void> => {
    const p = await props.bridge.choose_folder(page.out);
    if (!p) return;
    dropPin();
    setCustomFolder('build', p);
    void inspectTarget();
  };
  const hasDrives = tgt.drives.length > 0;
  const mark: 'ok' | 'warn' | null = status === 'match' || status === 'legacy'
    ? 'ok'
    : status === 'mismatch' ? 'warn' : null;
  return (
    <>
      {hasDrives ? (
        <CardTiles
          drives={tgt.drives}
          selected={tgt.mode === 'drive' ? tgt.path : null}
          local={tgt.mode === 'local'}
          mark={mark}
          busy={tgt.cardBusy}
          onSelectDrive={pickDrive}
          onPickLocal={() => pickDrive('')}
        />
      ) : null}
      {!hasDrives || tgt.mode === 'local' ? (
        <div className="row">
          <input
            className="in"
            type="text"
            spellCheck={false}
            data-testid="build-folder-input"
            value={page.out}
            disabled={tgt.cardBusy}
            onChange={e => { setCustomFolder('build', e.target.value); void inspectTarget(); }}
          />
          <button type="button" className="btn sm" disabled={tgt.cardBusy} onClick={() => void browse()}>
            {t('browse')}
          </button>
        </div>
      ) : null}
      <Verdict
        card={tgt.card}
        status={status}
        phase={phase}
        local={tgt.mode === 'local'}
        out={page.out}
        onRetry={retryAccess}
        onRecheck={recheck}
      />
    </>
  );
}
