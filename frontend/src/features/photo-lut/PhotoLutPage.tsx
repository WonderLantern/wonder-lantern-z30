// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页（旧 page.html 1190–1337 + 事件 2015–2042）：内置预设与 .cube
   两种模式的多槽位写入。页面由 App 常驻隐藏挂载（hidden 切换可见），
   状态在切页后保留 —— 与旧页全局变量跨页存活一致。预览面板属 Task 12。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinLut, LutSlot } from '../../bridge/types';
import { joinPath, outputPath } from '../../state/target';
import {
  inspectTarget,
  setCustomFolder,
  setLutSlotAuto,
  setPageBusy,
  targetStore,
  useTargetPage,
} from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { useAppValue } from '../../state/appStore';
import { t, tl, useLang } from '../../i18n/i18n';
import { AccessCallout } from '../../shared/AccessCallout';
import { SlotsGrid } from '../../shared/SlotsGrid';
import { TargetCard } from '../../shared/TargetCard';
import { PreviewPanel } from '../preview/PreviewPanel';
import { firstFreeLutSlot, foldRange, LUT_SLOTS, lutOverflow, pad2 } from './lutState';

/** .cube 检查回复里用到的字段（inspect_cube）。 */
interface CubeInfo {
  name: string;
  size: number;
  stem?: string;
}

/** 一次写入循环的收尾状态（旧 lutResult）。 */
interface LutResult {
  folder: string;
  written: string[];
  errors: string[];
}

/** 写入队列项：内置预设带 id，cube 项带展示名（旧 lutItems）。 */
type LutItem = { cube: false; id: string; title: string; zh: string; en: string }
  | { cube: true; id: undefined; title: string; name: string };

/** 旧 targetPath()：构建页当前目标，access 授权后需要联动重查。 */
function currentTargetPath(): string {
  const st = targetStore.getState();
  return st.mode === 'drive' ? st.path : st.mode === 'local' ? outputPath(st.path) : '';
}

function lutName(p: BuiltinLut, lang: 'zh' | 'en'): string {
  return lang === 'zh' ? p.zh : p.en;
}

function asRecord(r: ApiReply): Record<string, unknown> | null {
  return r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
}

/** 照片 LUT 页主体。 */
export function PhotoLutPage(props: { bridge: BuilderBridge }): JSX.Element {
  const { bridge } = props;
  const lang = useLang();
  const info = useAppValue(s => s.info);
  const builtinLuts = useAppValue(s => s.builtinLuts);
  const vstat = useAppValue(s => s.vstat);
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('lut');

  const [mode, setMode] = useState<'builtin' | 'cube'>('builtin');
  const [picked, setPicked] = useState<string[]>([]);
  const [cubePath, setCubePath] = useState('');
  const [cubeInfo, setCubeInfo] = useState<CubeInfo | null>(null);
  const [cubeError, setCubeError] = useState<Record<string, unknown> | null>(null);
  const [title, setTitle] = useState('');
  const [preciseOn, setPreciseOn] = useState(false);
  const [slot, setSlot] = useState(1);
  const [slotsInfo, setSlotsInfo] = useState<LutSlot[]>([]);
  const [access, setAccess] = useState<ApiReply | null>(null);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState<{ cur: number; total: number; name: string } | null>(null);
  const [result, setResult] = useState<LutResult | null>(null);
  const checkTicket = useRef(0);
  const cancelRef = useRef(false);
  /** 手动选卡刚发起的检查（folder@drivesEpoch）：随后一次同签名 effect 不重复触发。 */
  const manualCheckRef = useRef('');

  /** 槽位检查的异步核心（旧 checkLutFolder 1287–1293）：所有 setState 都在
      await 之后，effect 挂载时可直接复用而不触发 set-state-in-effect。 */
  const runLutCheck = useCallback(async (folder: string, requestAccess: boolean, ticket: number): Promise<void> => {
    const r = await callApi('inspect_card', [folder, '', true], requestAccess);
    const st = targetStore.getState();
    if (ticket !== checkTicket.current || outputPath(st.folders.lut) !== folder) return;
    const rec = asRecord(r);
    if (rec && rec.status === 'access') setAccess(r);
    else if (requestAccess && folder === currentTargetPath()) void inspectTarget();
    const slots = rec && Array.isArray(rec.lut_slots) ? (rec.lut_slots as LutSlot[]) : [];
    setSlotsInfo(slots);
    if (st.lutSlotAuto) setSlot(firstFreeLutSlot(slots));
  }, []);

  /** 旧 checkLutFolder 1283–1294：检查目标卡的 LUT 槽位占用。 */
  const checkLut = useCallback((requestAccess = false): void => {
    const folder = outputPath(targetStore.getState().folders.lut);
    const ticket = ++checkTicket.current;
    setAccess(null);
    if (!folder || !has('inspect_card')) {
      setSlotsInfo([]);
      if (targetStore.getState().lutSlotAuto) setSlot(firstFreeLutSlot([]));
      return;
    }
    // 手动发起的检查先记账：随后一次同签名（folder@drivesEpoch）effect 不重复触发。
    manualCheckRef.current = `${folder}@${targetStore.getState().drivesEpoch}`;
    void runLutCheck(folder, requestAccess, ticket);
  }, [runLutCheck]);

  useEffect(() => {
    // 进入页面（旧 switchTab）、版本就绪、或换卡（lut 文件夹或驱动器集变化，
    // 旧 pollDrives 982-994 / selectTarget 923-935）都补跑检查；页面常驻挂载，
    // 不能只依赖挂载时机 —— 启动时方法集尚未就绪，首次切到本页时才是首次检查。
    if (tgt.page !== 'lut' || vstat.state !== 'ready') return;
    if (!page.out || !has('inspect_card')) return;
    if (manualCheckRef.current === `${page.out}@${tgt.drivesEpoch}`) {
      manualCheckRef.current = '';
      return;
    }
    void runLutCheck(page.out, false, ++checkTicket.current);
  }, [tgt.page, vstat.state, page.out, tgt.drivesEpoch, runLutCheck]);

  useEffect(() => {
    // 写入忙旗标同步进共享 store，供 App 的轮询 untouched 判定（旧页全局 lutBusy）。
    setPageBusy('lut', busy);
  }, [busy]);

  const pickCube = async (): Promise<void> => {
    const p = await bridge.choose_cube();
    if (!p) return;
    setCubePath(p);
    // 旧 pickCube 1327–1337：旧代码版本会在这里误收 .NP3。
    const r = /\.np3$/i.test(p) ? { ok: false, key: 'lut_np3' } : await callApi('inspect_cube', [p]);
    const rec = asRecord(r as ApiReply);
    if (rec && rec.ok) {
      setCubeInfo({
        name: typeof rec.name === 'string' ? rec.name : '',
        size: typeof rec.size === 'number' ? rec.size : 0,
        stem: typeof rec.stem === 'string' ? rec.stem : '',
      });
      setCubeError(null);
      setTitle(typeof rec.stem === 'string' ? rec.stem : '');
    } else {
      setCubeInfo(null);
      setCubeError(rec ?? {});
    }
  };

  const togglePick = (id: string): void => {
    if (busy) return;
    // 不在点选时设上限：超过 16 个由 goDisabled + 越界提示接管（旧页同款）。
    setPicked(prev => (prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]));
    setResult(null);
  };

  const pickSlot = (n: number): void => {
    if (busy) return;
    setSlot(n);
    setLutSlotAuto(false);
    setResult(null);
  };

  /** 旧 lutItems 1203–1206。 */
  const lutItems = (): LutItem[] => {
    if (mode === 'cube') {
      return cubeInfo
        ? [{ cube: true, id: undefined, title: title.trim() || cubeInfo.stem || '', name: cubeInfo.name }]
        : [];
    }
    return picked
      .map(id => builtinLuts.find(p => p.id === id))
      .filter((p): p is BuiltinLut => !!p)
      .map(p => ({ cube: false, id: p.id, title: p.title, zh: p.zh, en: p.en }));
  };

  /** 旧 runLut 1295–1326。 */
  const runLut = async (): Promise<void> => {
    const items = lutItems();
    const folder = outputPath(targetStore.getState().folders.lut);
    if (busy || access || !items.length || !folder) return;
    if (lutOverflow(slot, items.length)) {
      setResult({ folder, written: [], errors: [t('lut_slot_range')] });
      return;
    }
    setBusy(true);
    cancelRef.current = false;
    setResult(null);
    const precise = !!info?.lut_precise && preciseOn;
    const multi = items.length > 1;
    const written: string[] = [];
    const errors: string[] = [];
    let slots = slotsInfo;
    for (let i = 0; i < items.length && !cancelRef.current; i++) {
      const it = items[i];
      const cur = slot + i;
      if (multi) setProg({ cur: i, total: items.length, name: it.cube ? it.name : lutName(it, lang) });
      const r = await callApi(
        it.cube ? 'convert_lut' : 'convert_builtin_lut',
        it.cube
          ? [cubePath, folder, cur, it.title, true, precise]
          : [it.id, folder, cur, it.title, true, precise],
      );
      const rec = asRecord(r);
      if (rec && rec.ok) {
        written.push(`LUT${pad2(cur)} · ${(typeof rec.title === 'string' && rec.title) || it.title}`);
        if (Array.isArray(rec.lut_slots)) {
          slots = rec.lut_slots as LutSlot[];
          setSlotsInfo(slots);
        }
      } else {
        errors.push(`LUT${pad2(cur)}: ${msgOf(r)}`);
        if (rec && rec.status === 'access') {
          if (folder === outputPath(targetStore.getState().folders.lut)) setAccess(r);
          break;
        }
      }
    }
    setBusy(false);
    setProg(null);
    setResult({ folder, written, errors });
    if (written.length > 0) {
      setSlot(firstFreeLutSlot(slots));
      setLutSlotAuto(true);
    }
  };

  const items = lutItems();
  const count = items.length;
  const overflow = count > 0 && lutOverflow(slot, count);
  const willOverwrite: string[] = [];
  if (count > 0 && !busy) {
    const end = Math.min(LUT_SLOTS, slot + Math.max(1, count) - 1);
    for (let i = slot; i <= end; i++) {
      const s = slotsInfo.find(x => x.slot === i);
      if (s && s.exists) willOverwrite.push(`LUT${pad2(i)}`);
    }
  }
  const goDisabled = busy || !!access || !count || !page.out || overflow;
  const local = !tgt.drives.some(d => d.path === page.out);
  const slotItems: LutSlot[] = Array.from({ length: LUT_SLOTS }, (_v, k) => {
    const s = slotsInfo.find(x => x.slot === k + 1);
    return { slot: k + 1, exists: !!s?.exists, title: s?.title };
  });
  const usedSlots = slotItems.filter(s => s.exists).length;

  return (
    <div className="lut-page">
    <div className="lut-cols">
    <div className="panel">
      <div className="field">
        <div className="blk-head">
          <span className="t">{t('lut_slots_head')}</span>
          <span className="stat">{t('lut_slots_used', { n: usedSlots, total: LUT_SLOTS })}</span>
        </div>
        <SlotsGrid
          items={slotItems}
          labelOf={s => (s.exists ? s.title || 'YF4' : `LUT${pad2(s.slot)}`)}
          pickedSlot={slot}
          onPick={pickSlot}
        />
      </div>

      <div className="field">
        <div className="blk-head">
          <span className="t">{t('lut_presets_head')}</span>
          {mode === 'builtin' ? <span className="stat">{t('lut_presets_stat', { n: builtinLuts.length })}</span> : null}
        </div>
      <div className="seg-row" role="tablist" aria-label={t('tab_lut')}>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'builtin'}
          className={mode === 'builtin' ? 'seg on' : 'seg'}
          onClick={() => { setMode('builtin'); setResult(null); }}
        >
          {t('lut_builtin')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'cube'}
          className={mode === 'cube' ? 'seg on' : 'seg'}
          onClick={() => { setMode('cube'); setResult(null); }}
        >
          {t('lut_cube')}
        </button>
      </div>

      {mode === 'builtin' ? (
        <div>
          <div className="lut-head">
            <span className="muted">
              {picked.length ? t('lut_sel', { n: picked.length, slot: `LUT${pad2(slot)}` }) : t('lut_none')}
            </span>
            <button type="button" className="btn sm" disabled={busy} onClick={() => {
              setPicked(builtinLuts.slice(0, LUT_SLOTS).map(p => p.id));
              setResult(null);
            }}>
              {t('lut_first16')}
            </button>
            <button type="button" className="btn sm" disabled={busy} onClick={() => { setPicked([]); setResult(null); }}>
              {t('clear')}
            </button>
          </div>
          <div className="lut-grid">
            {builtinLuts.map(p => {
              const i = picked.indexOf(p.id);
              return (
                <button key={p.id} type="button" className={i >= 0 ? 'lp on' : 'lp'} disabled={busy} onClick={() => togglePick(p.id)}>
                  <div className="n">{lutName(p, lang)}</div>
                  {lang === 'zh' ? <div className="s">{p.title}</div> : null}
                  {i >= 0 ? <span className="badge">{pad2(i + 1)}</span> : null}
                </button>
              );
            })}
          </div>
        </div>
      ) : (
        <div>
          <div className="row">
            <button type="button" className="btn" disabled={busy} onClick={() => void pickCube()}>{t('pick_file')}</button>
            {cubeInfo ? (
              <span><span className="okc">✓</span> {cubeInfo.name} · {cubeInfo.size}³</span>
            ) : cubeError ? (
              <span className="badc">
                {cubeError.key === 'lut_np3'
                  ? t(has('convert_cloud_np3') ? 'lut_np3' : 'lut_np3_old')
                  : t('lut_bad', { d: msgOf(cubeError as ApiReply) })}
              </span>
            ) : null}
          </div>
          <div className="row">
            <input
              className="in"
              value={title}
              placeholder={t('lut_title_ph')}
              onChange={e => setTitle(e.target.value)}
            />
          </div>
        </div>
      )}
      </div>

      {info?.lut_precise ? (
        <div className="row">
          <label>
            <input type="checkbox" checked={preciseOn} disabled={busy} onChange={e => setPreciseOn(e.target.checked)} />{' '}
            {t('lut_precise')}
          </label>
        </div>
      ) : null}

      <div className="field">
        <div className="lbl">{t('lut_where')}</div>
        <TargetCard
          page="lut"
          drives={tgt.drives}
          out={page.out}
          onSelectDrive={v => {
            if (v !== '') {
              setCustomFolder('lut', v);
              checkLut(true);
              return;
            }
            setCustomFolder('lut', tgt.outputs ? tgt.outputs.lut || '' : '');
            checkLut(false);
          }}
          onBrowse={() => {
            void (async () => {
              const p = await bridge.choose_folder(page.out);
              if (!p) return;
              setCustomFolder('lut', p);
              checkLut(false);
            })();
          }}
          onCustomChange={v => { setCustomFolder('lut', v); checkLut(false); }}
          busy={page.busy}
        />
        {tgt.drives.length === 0 ? <div className="faint mt">{t('no_card_tab')}</div> : null}
        {access ? <AccessCallout result={access} onRetry={() => checkLut(true)} /> : null}
      </div>

      {prog ? (
        <div className="mt">
          <div className="mono">{t('lut_batch', { cur: prog.cur + 1, total: prog.total, name: prog.name })}</div>
          <div className="progress"><i style={{ width: `${Math.round((prog.cur * 100) / prog.total)}%` }} /></div>
        </div>
      ) : null}

      {result ? (
        !result.written.length && result.errors.length ? (
          <div className="result bad">
            <h3>✗ {t('failed_t')}</h3>
            {result.errors.map((e, i) => <div key={i}>{e}</div>)}
          </div>
        ) : (
          <div className="result ok">
            <h3>
              <span className="okc">✓</span>
              {t('lut_done', { n: result.written.length })}
              <span className="sp" />
              <button type="button" className="btn sm" onClick={() => void bridge.open_folder(result.folder)}>{t('open')}</button>
            </h3>
            <ol>{tl(local ? 'next_lut_local' : 'next_lut').map((s, i) => <li key={i}>{s}</li>)}</ol>
            {result.errors.length ? <div className="badc">{result.errors.map((e, i) => <div key={i}>{e}</div>)}</div> : null}
            <details><summary>{t('details')}</summary>{result.written.join('\n')}</details>
          </div>
        )
      ) : null}
    </div>
    <PreviewPanel bridge={bridge} variant="pv" />
    </div>

    <div className="build-bar">
      {count > 0 ? (
        <span className="bar-stat">
          {t('lut_bar_stat', { n: count, b: mode === 'builtin' ? count : 0, c: mode === 'cube' ? count : 0 })}
        </span>
      ) : null}
      {overflow ? (
        <span className="target-line badc">{t('lut_slot_range')}</span>
      ) : page.out ? (
        <span className={'target-line' + (willOverwrite.length ? ' warnc' : '')}>
          {t('to', { p: joinPath(page.out, `Z30/LUT/${foldRange(slot, count)}.YF4`) })}
          {willOverwrite.length ? ` · ${t('lut_will_overwrite', { d: willOverwrite.join(', ') })}` : ''}
        </span>
      ) : (
        <span className="target-line" />
      )}
      <button type="button" className="btn" hidden={!(busy && count > 1)} onClick={() => { cancelRef.current = true; }}>
        {t('stop')}
      </button>
      <button type="button" className="go" disabled={goDisabled} onClick={() => void runLut()}>
        {busy ? <><span className="spin" />{t('converting')}</> : count > 1 ? t('go_lut_n', { n: count }) : t('go_lut')}
      </button>
    </div>
    </div>
  );
}
