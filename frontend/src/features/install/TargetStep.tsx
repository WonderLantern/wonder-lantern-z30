// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The card step body (old st3 markup + renderDrives 1098–1143): the shared
   target card and the verdict rows. The old override buttons are gone — the
   phase decides the next action (spec 7.1); recheck clears an override and
   does NOT request access (old vRecheck 1142), while the access callout's
   retry still does. */
import { t } from '../../i18n/i18n';
import { appStore } from '../../state/appStore';
import { cardStatusOf, type CardStatus } from '../../state/target';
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
import { TargetCard } from '../../shared/TargetCard';
import type { BuilderBridge } from '../../bridge/api';
import type { CardInfo } from '../../bridge/types';

/** The verdict rows (old renderDrives 1114–1143). onRetry serves the access
 *  callout (requests access); onRecheck is the plain recheck button. */
function Verdict(props: {
  card: CardInfo | null;
  status: CardStatus | null;
  out: string;
  onRetry: () => void;
  onRecheck: () => void;
}): JSX.Element | null {
  const { card, status, out, onRetry, onRecheck } = props;
  if (!out) return null;
  if (status === null) {
    return <div className="verdict"><span className="spin" /><span className="vt">{t('v_checking')}</span></div>;
  }
  if (status === 'access') return <AccessCallout result={card} onRetry={onRetry} />;
  const recheck = <button type="button" className="btn sm" onClick={onRecheck}>{t('recheck')}</button>;
  const resident = (id: string | undefined, fallback: string | undefined): string =>
    id ? `v${id}` : fallback ?? '?';
  let row: JSX.Element;
  if (status === 'match') {
    row = (
      <div className="verdict ok">
        <span className="vi okc">✓</span>
        <span className="vt">{t('v_match')}</span>
      </div>
    );
  } else if (status === 'mismatch') {
    const old = resident(card?.card_version, card?.card_resident_id);
    const need = resident(card?.expected_version, card?.expected_resident_id);
    row = (
      <div className="verdict warn">
        <span className="vi warnc">!</span>
        <span className="vt">{t('v_mismatch')} <span className="mono">{old} → {need}</span></span>
        {recheck}
      </div>
    );
  } else if (status === 'present') {
    row = <div className="verdict"><span className="vi">i</span><span className="vt">{t('v_present')}</span></div>;
  } else if (status === 'legacy') {
    return null;
  } else {
    row = (
      <div className="verdict">
        <span className="vi">?</span>
        <span className="vt">{t(status === 'missing' ? 'v_missing' : 'v_unknown')}</span>
        {recheck}
      </div>
    );
  }
  return (
    <>
      {row}
      {card?.fat32_pat_sync === 'missing' ? (
        <div className="verdict warn mt"><span className="vi warnc">!</span><span className="vt">{t('fat32_pat_missing')}</span></div>
      ) : null}
      {card?.fat32_pat_sync === 'mismatch' ? (
        <div className="verdict warn mt"><span className="vi warnc">!</span><span className="vt">{t('fat32_pat_mismatch')}</span></div>
      ) : null}
    </>
  );
}

/** The card step body of the install page. */
export function TargetStep(props: { bridge: BuilderBridge }): JSX.Element {
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('build');
  const status = cardStatusOf(tgt.card);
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
    // The old __local__ tile: switch to a folder target — the last local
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
  return (
    <>
      <TargetCard
        page="build"
        drives={tgt.drives}
        out={page.out}
        onSelectDrive={pickDrive}
        onBrowse={() => void browse()}
        busy={tgt.cardBusy}
        onCustomChange={v => { setCustomFolder('build', v); void inspectTarget(); }}
      />
      <Verdict card={tgt.card} status={status} out={page.out} onRetry={retryAccess} onRecheck={recheck} />
    </>
  );
}
