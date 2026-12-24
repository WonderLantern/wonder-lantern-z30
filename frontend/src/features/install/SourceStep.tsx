// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* The firmware-source step body (old st2 markup + pickSource 1988–1990 +
   renderBuild 1073–1076): pick a folder, type a path, and the check state. */
import { useState } from 'react';
import { t, useLang, type Lang, type TextKey } from '../../i18n/i18n';
import { appStore } from '../../state/appStore';
import { checkSource, targetStore, type SrcState } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import type { BuilderBridge } from '../../bridge/api';

const SRC_KEYS: Record<SrcState, TextKey> = {
  empty: 'src_empty',
  wait: 'src_wait',
  ok: 'src_ok',
  bad: 'src_bad',
  missing: 'src_missing',
};

const SRC_CLS: Record<SrcState, string> = {
  empty: 'muted',
  wait: 'muted',
  ok: 'okc',
  bad: 'badc',
  missing: 'badc',
};

/** Nikon download center per-language entry. The brief's product URL
    (/products/Z30/) returns 404; the language home is the reachable
    search entry the user picks Z30 from (Task 9 ruling, noted in commit). */
const FW_URL: Record<Lang, string> = {
  zh: 'https://downloadcenter.nikonimglib.com/zh-cn/',
  en: 'https://downloadcenter.nikonimglib.com/en/',
};

/** The firmware source step body of the build page. */
export function SourceStep(props: { bridge: BuilderBridge }): JSX.Element {
  const bridge = props.bridge;
  const tgt = useStoreValue(targetStore, s => s);
  const source = tgt.source;
  const srcState = tgt.srcState;
  const lang = useLang();
  const [manual, setManual] = useState(false);
  const pickFile = async (): Promise<void> => {
    const p = await bridge.choose_source();
    if (p) {
      appStore.setState(s => ({ ...s, opened: null }));
      void checkSource(p);
    }
  };
  return (
    <>
      <div className="row">
        <button type="button" className="btn sm" onClick={() => void pickFile()}>{t('pick_file')}</button>
        {source ? (
          <span>
            <span className={SRC_CLS[srcState]}>{t(SRC_KEYS[srcState])}</span>{' '}
            <code className="mono">{source}</code>
          </span>
        ) : null}
      </div>
      <div className="row mt" hidden={!manual}>
        <input
          className="in"
          type="text"
          spellCheck={false}
          placeholder="Z_30_0120.bin"
          value={source}
          onChange={e => void checkSource(e.target.value)}
        />
      </div>
      <div className="row mt">
        <span className="faint">{t('src_hint')}</span>
        <button type="button" className="btn link" onClick={() => setManual(!manual)}>{t('type_path')}</button>
      </div>
      {srcState === 'bad' || srcState === 'missing' ? (
        <div className="row mt">
          <button type="button" className="btn link" onClick={() => void bridge.open_url(FW_URL[lang])}>
            {t('fw_download_link')}
          </button>
          <span className="faint">{t('fw_download_hint')}</span>
        </div>
      ) : null}
    </>
  );
}
