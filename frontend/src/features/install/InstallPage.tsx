// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The build page shell (old tab-build main + renderBuild 1057): four steps,
   the done/active/locked classes, and per-step summaries. Step bodies live in
   their own files beside this one. */
import { cardStatusOf, nextActionOf } from '../../state/target';
import type { BuilderBridge } from '../../bridge/api';
import { targetStore, useTargetPage } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { t, useLang } from '../../i18n/i18n';
import { useAppValue, type StepId } from '../../state/appStore';
import { verLabel } from './versionFlow';
import { VersionStep } from './VersionStep';
import { SourceStep } from './SourceStep';
import { TargetStep } from './TargetStep';
import { BuildStep } from './BuildStep';

interface InstallPageProps {
  bridge: BuilderBridge;
}

/** The build tab (old tab-build): four steps with done/active/locked styling
 *  and the per-step summaries of old renderBuild 1069–1096. */
export function InstallPage(props: InstallPageProps): JSX.Element {
  const page = useTargetPage('build');
  const tgt = useStoreValue(targetStore, s => s);
  const app = useAppValue(s => s);
  useLang();
  const v = tgt.versionReady && app.vstat.state === 'ready';
  const srcOk = tgt.srcState === 'ok';
  const tgtGate = !!page.out && !!tgt.card && !tgt.cardBusy && cardStatusOf(tgt.card) !== 'access';
  const act = nextActionOf(tgt.card, tgt.override, tgtGate);
  const active: StepId = !v ? 'st1' : !srcOk ? 'st2' : !tgtGate ? 'st3' : 'st4';
  const openId: StepId = app.opened ?? active;
  const order: StepId[] = ['st1', 'st2', 'st3', 'st4'];
  const ai = order.indexOf(active);
  const cls = (id: StepId): string => {
    const i = order.indexOf(id);
    if (i < ai) return 'done';
    return i === ai ? 'active' : 'locked';
  };
  const srcName = tgt.source ? tgt.source.split(/[\\/]/).pop() ?? '' : '';
  const tgtName = tgt.mode === 'drive' ? (tgt.drives.find(d => d.path === tgt.path)?.name ?? tgt.path) : page.out;
  return (
    <main>
      <section className={`step ${cls('st1')}${openId === 'st1' ? ' open' : ''}`}>
        <div className="step-h">
          <span className="num">1</span>
          <span className="step-t">{t('s1')}</span>
          <span className="step-s">{v ? <b>{verLabel(app.vstat.sel)}</b> : null}</span>
        </div>
        <div className="step-b"><VersionStep bridge={props.bridge} /></div>
      </section>
      <section className={`step ${cls('st2')}${openId === 'st2' ? ' open' : ''}`}>
        <div className="step-h">
          <span className="num">2</span>
          <span className="step-t">{t('s2')}</span>
          <span className="step-s">{srcOk ? <b>{srcName}</b> : null}</span>
        </div>
        <div className="step-b"><SourceStep bridge={props.bridge} /></div>
      </section>
      <section className={`step ${cls('st3')}${page.cardStatus === 'mismatch' && cls('st3') === 'done' ? ' warn' : ''}${openId === 'st3' ? ' open' : ''}`}>
        <div className="step-h">
          <span className="num">3</span>
          <span className="step-t">{t('s3')}</span>
          <span className="step-s">
            {page.out ? (
              <>
                <b>{tgtName}</b>
                {page.cardStatus === 'match' ? <span className="okc"> ✓</span> : null}
                {page.cardStatus === 'mismatch' ? <span className="warnc"> !</span> : null}
              </>
            ) : null}
          </span>
        </div>
        <div className="step-b"><TargetStep bridge={props.bridge} /></div>
      </section>
      <section className={`step ${cls('st4')}${openId === 'st4' && ai >= 3 ? ' open' : ''}`}>
        <div className="step-h">
          <span className="num">4</span>
          <span className="step-t">{t(act === 'loader' ? 's4_loader' : 's4_patch')}</span>
          <span className="step-s">{act === 'patch' ? <FeatureSummary /> : null}</span>
        </div>
        <div className="step-b"><BuildStep bridge={props.bridge} act={act} goReady={!app.running && !!act && v && srcOk} out={page.out} /></div>
      </section>
    </main>
  );
}

/** Old featSummary 1144: what the patch flow will write. */
function FeatureSummary(): JSX.Element | null {
  const info = useAppValue(s => s.info);
  const states = useAppValue(s => s.states);
  const lang = useLang();
  if (!info) return null;
  if (states.full) {
    const title = info.titles[lang]?.full || t('all');
    return <>{title} · {t('all_sub', { n: (info.full ?? []).length })}</>;
  }
  return <>{t('picked', { n: Object.keys(states).filter(k => states[k]).length })}</>;
}
