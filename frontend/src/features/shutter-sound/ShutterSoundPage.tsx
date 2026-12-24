// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页（Task 11，旧 page.html 标记 369–396 + wireSound/renderSound/
   exportSound 语义替代）：音频管线语义不变（示例或拖入音频 → 波形选区
   1.08 s 上限 → 渲染 8 kHz PCM 写入卡上快门声音槽位），版式按定稿原型
   重排为三段：上方两栏（制作卡：拖入区 / 波形 / 控制行；试听卡：试听 /
   已选长度 / 示例），下方写入卡（位置行 + 五个位置格子 + 结果面板）。
   页面常驻隐藏挂载；进入页面不做卡片检查（旧 setActivePage 的 sound 分支
   无检查），全部交互由用户事件驱动。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { callApi, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t, tl, useLang } from '../../i18n/i18n';
import { cardStatusOf, joinPath, outputPath } from '../../state/target';
import { inspectTarget, setCustomFolder, targetStore, useTargetPage } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { TargetCard } from '../../shared/TargetCard';
import {
  b64ToArrayBuffer,
  bytesToB64,
  mixToMono,
  MAX_SND_DUR,
  renderPcm,
  autoTrimSelection,
  sndRel,
  type SoundSlotId,
} from './pcm';
import { SndSlotTiles } from './SndSlotTiles';
import { slotTitle } from './soundState';

interface SoundReply {
  ok: boolean;
  key?: string;
  detail?: string;
  error?: string;
  folder?: string;
  file?: string;
  duration_ms?: number;
  bytes?: number;
}

/** save_sound 回复的窄化：字段缺失按 undefined 透传（旧 r.file · r.duration_ms
 *  · r.bytes 直拼的等价物）。 */
function asSoundResult(reply: ApiReply): SoundReply {
  if (reply && typeof reply === 'object' && !Array.isArray(reply)) {
    const rec = reply as Record<string, unknown>;
    return {
      ok: rec.ok === true,
      key: typeof rec.key === 'string' ? rec.key : undefined,
      detail: typeof rec.detail === 'string' ? rec.detail : undefined,
      error: typeof rec.error === 'string' ? rec.error : undefined,
      folder: typeof rec.folder === 'string' ? rec.folder : undefined,
      file: typeof rec.file === 'string' ? rec.file : undefined,
      duration_ms: typeof rec.duration_ms === 'number' ? rec.duration_ms : undefined,
      bytes: typeof rec.bytes === 'number' ? rec.bytes : undefined,
    };
  }
  return { ok: false, error: typeof reply === 'string' ? reply : undefined };
}

/** example_sound 回复：ok + data_b64 才载入（旧 data-ex 点击处理）。 */
function asExampleReply(reply: ApiReply): { name: string; b64: string } | null {
  if (!reply || typeof reply !== 'object' || Array.isArray(reply)) return null;
  const rec = reply as Record<string, unknown>;
  if (rec.ok !== true || typeof rec.data_b64 !== 'string') return null;
  return { name: typeof rec.name === 'string' ? rec.name : '', b64: rec.data_b64 };
}

interface ShutterSoundPageProps {
  bridge: BuilderBridge;
}

type DragMode = 'start' | 'end' | 'move' | null;

export function ShutterSoundPage(props: ShutterSoundPageProps): JSX.Element {
  useLang();
  const bridge = props.bridge;
  const tgt = useStoreValue(targetStore, s => s);
  const page = useTargetPage('sound');

  const [sndBuf, setSndBuf] = useState<AudioBuffer | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  const [sel, setSel] = useState({ start: 0, end: 0 });
  const [slot, setSlot] = useState<SoundSlotId>('root');
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<ApiReply | null>(null);
  const [clipped, setClipped] = useState(false);
  const [gainDb, setGainDb] = useState(0);
  const [norm, setNorm] = useState(true);
  const [fade, setFade] = useState(true);
  const [drag, setDrag] = useState(false);

  const monoRef = useRef<Float32Array | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const playSrcRef = useRef<AudioBufferSourceNode | null>(null);
  const playRafRef = useRef(0);
  const playHeadRef = useRef(-1);
  const dragRef = useRef<{ mode: DragMode; anchor: number; o0: number; o1: number }>({ mode: null, anchor: 0, o0: 0, o1: 0 });
  const drawWaveRef = useRef<() => void>(() => undefined);
  const stopLatestRef = useRef<() => void>(() => undefined);

  const getAudioCtx = (): AudioContext => {
    const w = window as unknown as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext };
    const Ctor = w.AudioContext ?? w.webkitAudioContext;
    if (!Ctor) throw new Error('Web Audio API unavailable');
    if (!audioCtxRef.current) audioCtxRef.current = new Ctor();
    if (audioCtxRef.current.state === 'suspended') {
      void audioCtxRef.current.resume().catch(() => undefined);
    }
    return audioCtxRef.current;
  };

  /** 波形绘制（旧 drawWave）：dpr 适配、选区外压暗、逐列 min/max 条、
   *  选区边界与播放头。上下文不可用（jsdom）时直接跳过。 */
  const drawWave = useCallback((): void => {
    const canvas = canvasRef.current;
    if (!canvas || !canvas.offsetWidth) return;
    const g = canvas.getContext('2d');
    if (!g) return;
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.offsetWidth;
    const h = canvas.offsetHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const cs = getComputedStyle(document.documentElement);
    const col = (n: string): string => cs.getPropertyValue(n).trim();
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = col('--elev');
    g.fillRect(0, 0, w, h);
    g.strokeStyle = col('--hairline');
    g.beginPath();
    g.moveTo(0, h / 2);
    g.lineTo(w, h / 2);
    g.stroke();
    const mono = monoRef.current;
    if (!sndBuf || !mono) return;
    const dur = sndBuf.duration || 1;
    const xs = (sel.start / dur) * w;
    const xe = (sel.end / dur) * w;
    g.fillStyle = document.documentElement.dataset.theme === 'light' ? 'rgba(0,0,0,0.06)' : 'rgba(0,0,0,0.42)';
    g.fillRect(0, 0, xs, h);
    g.fillRect(xe, 0, w - xe, h);
    const step = Math.max(1, Math.floor(mono.length / w));
    const mid = h / 2;
    const amp = h * 0.44;
    for (let x = 0; x < w; x++) {
      const i0 = Math.floor((x / w) * mono.length);
      const i1 = Math.min(mono.length, i0 + step);
      let mn = 0;
      let mx = 0;
      for (let i = i0; i < i1; i++) {
        const v = mono[i];
        if (v < mn) mn = v;
        if (v > mx) mx = v;
      }
      g.fillStyle = x >= xs && x <= xe ? col('--ink') : col('--ink-3');
      g.fillRect(x, mid - mx * amp, 1, Math.max(1, (mx - mn) * amp));
    }
    g.fillStyle = col('--accent');
    g.fillRect(xs - 1, 0, 2, h);
    g.fillRect(xe - 1, 0, 2, h);
    g.fillRect(Math.max(0, xs - 5), 0, 10, 14);
    g.fillRect(Math.min(w - 10, xe - 5), h - 14, 10, 14);
    if (playHeadRef.current >= 0) {
      g.fillStyle = col('--accent-text');
      g.fillRect((playHeadRef.current / dur) * w - 1, 0, 2, h);
    }
  }, [sndBuf, sel]);

  useEffect(() => {
    drawWaveRef.current = drawWave;
    drawWave();
  });

  useEffect(() => {
    const onResize = (): void => drawWaveRef.current();
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);

  const stopPlayback = (): void => {
    if (playSrcRef.current) {
      try {
        playSrcRef.current.stop();
      } catch {
        /* 已停止的源再 stop 会抛错，忽略（旧 try/catch 同款） */
      }
      playSrcRef.current = null;
    }
    if (playRafRef.current) {
      cancelAnimationFrame(playRafRef.current);
      playRafRef.current = 0;
    }
    playHeadRef.current = -1;
    drawWaveRef.current();
  };
  useEffect(() => {
    stopLatestRef.current = stopPlayback;
  });
  useEffect(() => () => stopLatestRef.current(), []);

  const loadAudio = async (arrayBuf: ArrayBuffer, audioName: string): Promise<void> => {
    stopPlayback();
    setError('');
    setResult(null);
    try {
      const decoded = await getAudioCtx().decodeAudioData(arrayBuf.slice(0));
      if (!decoded || !decoded.length) throw new Error('Empty audio');
      monoRef.current = mixToMono(decoded);
      setSel(autoTrimSelection(monoRef.current, decoded.sampleRate));
      setSndBuf(decoded);
      setName(audioName);
      setClipped(false);
    } catch (e) {
      monoRef.current = null;
      setSndBuf(null);
      setName('');
      setSel({ start: 0, end: 0 });
      setError(String(e instanceof Error && e.message ? e.message : e));
    }
  };

  const loadExample = async (n: number): Promise<void> => {
    const ex = asExampleReply(await callApi('example_sound', [n]));
    if (ex) await loadAudio(b64ToArrayBuffer(ex.b64), ex.name);
  };

  const pickFile = async (f: File | undefined): Promise<void> => {
    if (!f) return;
    await loadAudio(await f.arrayBuffer(), f.name);
  };

  const autoTrim = (): void => {
    if (!sndBuf || !monoRef.current) return;
    setSel(autoTrimSelection(monoRef.current, sndBuf.sampleRate));
    setClipped(false);
  };

  const preview = async (mode: '8k' | 'orig'): Promise<void> => {
    if (!sndBuf) return;
    stopPlayback();
    try {
      const ctx = getAudioCtx();
      const src = ctx.createBufferSource();
      const start = sel.start;
      let dur: number;
      if (mode === 'orig') {
        src.buffer = sndBuf;
        dur = Math.max(0.005, sel.end - sel.start);
      } else {
        const { int16 } = await renderPcm(sndBuf, { normalize: norm, fade, gainDb, selStart: sel.start, selEnd: sel.end });
        const buf = ctx.createBuffer(1, int16.length, 8000);
        const ch = buf.getChannelData(0);
        for (let i = 0; i < int16.length; i++) ch[i] = int16[i] / 32768;
        src.buffer = buf;
        dur = int16.length / 8000;
      }
      src.connect(ctx.destination);
      src.onended = () => {
        if (playSrcRef.current === src) {
          playSrcRef.current = null;
          playHeadRef.current = -1;
          drawWaveRef.current();
        }
      };
      playSrcRef.current = src;
      if (mode === 'orig') src.start(0, sel.start, dur);
      else src.start(0);
      const ctxTime = ctx.currentTime;
      const tick = (): void => {
        const el = (audioCtxRef.current ? audioCtxRef.current.currentTime : ctxTime) - ctxTime;
        if (el >= dur || !playSrcRef.current) {
          playHeadRef.current = -1;
          playRafRef.current = 0;
          drawWaveRef.current();
          return;
        }
        playHeadRef.current = start + el;
        drawWaveRef.current();
        playRafRef.current = requestAnimationFrame(tick);
      };
      playRafRef.current = requestAnimationFrame(tick);
    } catch {
      /* Web Audio 不可用（无音频设备/测试环境）时试听整体不生效 */
    }
  };

  const exportSound = async (overwrite: boolean): Promise<void> => {
    if (!sndBuf || saving) return;
    setSaving(true);
    let reply: ApiReply;
    try {
      const { int16, clipped: cl } = await renderPcm(sndBuf, { normalize: norm, fade, gainDb, selStart: sel.start, selEnd: sel.end });
      setClipped(cl > 0);
      const st = targetStore.getState();
      const driveSelected = st.drives.some(d => d.path === st.folders.sound);
      reply = await callApi('save_sound', [st.folders.sound, slot, bytesToB64(new Uint8Array(int16.buffer)), overwrite === true || driveSelected]);
    } catch (e) {
      reply = { ok: false, key: 'sound_failed', detail: String(e) };
    }
    setSaving(false);
    setResult(reply);
    const st = targetStore.getState();
    const res = asSoundResult(reply);
    if (res.ok && res.folder === outputPath(st.folders.sound) && cardStatusOf(st.card) === 'access') {
      void inspectTarget();
    }
  };

  const secAt = (e: React.PointerEvent<HTMLCanvasElement>): number => {
    const canvas = canvasRef.current;
    if (!canvas) return 0;
    const r = canvas.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(1, r.width)));
    return frac * (sndBuf ? sndBuf.duration : 0);
  };

  const onCanvasPointerDown = (e: React.PointerEvent<HTMLCanvasElement>): void => {
    if (!sndBuf) return;
    const canvas = canvasRef.current;
    if (!canvas) return;
    const r = canvas.getBoundingClientRect();
    const w = Math.max(1, r.width);
    const dur = sndBuf.duration;
    const x = e.clientX - r.left;
    const xs = (sel.start / dur) * w;
    const xe = (sel.end / dur) * w;
    let mode: Exclude<DragMode, null>;
    let n0 = sel.start;
    let n1 = sel.end;
    if (Math.abs(x - xs) <= 10) mode = 'start';
    else if (Math.abs(x - xe) <= 10) mode = 'end';
    else if (x > xs && x < xe) mode = 'move';
    else {
      const span = Math.min(MAX_SND_DUR, sel.end - sel.start || Math.min(dur, MAX_SND_DUR));
      n0 = Math.max(0, Math.min(dur - span, secAt(e) - span / 2));
      n1 = Math.min(dur, n0 + span);
      setSel({ start: n0, end: n1 });
      mode = 'move';
    }
    const d = dragRef.current;
    d.mode = mode;
    d.anchor = secAt(e);
    d.o0 = n0;
    d.o1 = n1;
    canvas.setPointerCapture(e.pointerId);
    setClipped(false);
  };

  const onCanvasPointerMove = (e: React.PointerEvent<HTMLCanvasElement>): void => {
    const d = dragRef.current;
    if (!d.mode || !sndBuf) return;
    const dur = sndBuf.duration;
    const cur = secAt(e);
    const minSpan = Math.min(dur, 0.01);
    if (d.mode === 'start') {
      const st = Math.max(0, Math.min(dur - minSpan, cur));
      let en = sel.end;
      if (en < st + minSpan) en = Math.min(dur, st + minSpan);
      if (en - st > MAX_SND_DUR) en = Math.min(dur, st + MAX_SND_DUR);
      setSel({ start: st, end: en });
    } else if (d.mode === 'end') {
      const en = Math.max(minSpan, Math.min(dur, cur));
      let st = sel.start;
      if (st > en - minSpan) st = Math.max(0, en - minSpan);
      if (en - st > MAX_SND_DUR) st = Math.max(0, en - MAX_SND_DUR);
      setSel({ start: st, end: en });
    } else {
      const span = d.o1 - d.o0;
      const ns = Math.max(0, Math.min(dur - span, d.o0 + (cur - d.anchor)));
      setSel({ start: ns, end: ns + span });
    }
    setClipped(false);
  };

  const onCanvasPointerEnd = (): void => {
    dragRef.current.mode = null;
  };

  const res = asSoundResult(result);
  const local = !tgt.drives.some(d => d.path === page.out);
  const steps = tl(local ? 'next_sound_local' : 'next_sound');
  const len = Math.min(MAX_SND_DUR, Math.max(0, sel.end - sel.start)).toFixed(2);

  return (
    <div className="snd-page">
      <div className="snd-cols">
        <section className="panel snd-make">
          <div className="snd-ch">
            <b>{t('snd_make_head')}</b>
            <span className={error ? 'note badc' : 'note'}>
              {error ? t('snd_err', { d: error }) : sndBuf ? t('snd_loaded', { name, dur: sndBuf.duration.toFixed(2) }) : ''}
            </span>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="audio/*,.wav,.mp3,.m4a,.aac,.ogg,.flac,.opus,.webm"
            hidden
            onChange={e => {
              void pickFile(e.target.files?.[0]);
              e.target.value = '';
            }}
          />
          <div
            className={drag ? 'snd-drop drag' : 'snd-drop'}
            onClick={() => fileRef.current?.click()}
            onDragOver={e => {
              e.preventDefault();
              setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={e => {
              e.preventDefault();
              setDrag(false);
              void pickFile(e.dataTransfer?.files?.[0]);
            }}
          >
            {t('snd_drop')}
          </div>
          <div className="snd-wave">
            <canvas
              ref={canvasRef}
              data-testid="wave-canvas"
              onPointerDown={onCanvasPointerDown}
              onPointerMove={onCanvasPointerMove}
              onPointerUp={onCanvasPointerEnd}
              onPointerCancel={onCanvasPointerEnd}
            />
            {sndBuf ? null : <div className="we">—</div>}
          </div>
          <div className="row snd-ctl">
            <button type="button" className="btn sm" disabled={!sndBuf} onClick={autoTrim}>{t('snd_trim')}</button>
            <label className="wl-tgl">
              <input type="checkbox" checked={norm} onChange={e => { setNorm(e.target.checked); setClipped(false); }} />
              <span>{t('snd_norm')}</span>
            </label>
            <label className="wl-tgl">
              <input type="checkbox" checked={fade} onChange={e => { setFade(e.target.checked); setClipped(false); }} />
              <span>{t('snd_fade')}</span>
            </label>
            <label className="snd-gain">
              <span>{t('snd_gain')}</span>
              <input
                type="range"
                min={-12}
                max={12}
                step={0.5}
                value={gainDb}
                onChange={e => { setGainDb(parseFloat(e.target.value) || 0); setClipped(false); }}
              />
              <span className="mono" data-testid="gain-value">{`${gainDb > 0 ? '+' : ''}${gainDb} dB`}</span>
            </label>
          </div>
          <div className="note snd-hint">{t('snd_drag_hint')}</div>
        </section>
        <section className="panel snd-listen">
          <div className="snd-ch"><b>{t('snd_listen_head')}</b></div>
          <div className="row">
            <button type="button" className="btn pri snd-play" disabled={!sndBuf} onClick={() => void preview('8k')}>{t('snd_play')}</button>
            <button type="button" className="btn snd-play" disabled={!sndBuf} onClick={() => void preview('orig')}>{t('snd_orig')}</button>
          </div>
          <div className="note">{t('snd_listen_note')}</div>
          <hr className="snd-hr" />
          <div className="snd-kv">
            <span className="note">{t('snd_len')}</span>
            <b className="snd-len" data-testid="snd-len">
              {sndBuf ? `${len} s` : '—'}
              <span className="note"> {t('snd_len_cap')}</span>
            </b>
            {clipped ? <span className="warnc">{t('snd_clip')}</span> : null}
          </div>
          <div className="snd-kv">
            <span className="note">{t('snd_examples')}</span>
            <span className="snd-ex">
              {[1, 2, 3, 4].map(n => (
                <button key={n} type="button" className="btn sm" onClick={() => void loadExample(n)}>
                  {n}
                </button>
              ))}
            </span>
          </div>
        </section>
      </div>
      <section className="panel snd-target">
        <div className="snd-trow">
          <span className="lab">{t('snd_where')}</span>
          <TargetCard
            page="sound"
            drives={tgt.drives}
            out={page.out}
            busy={saving}
            onSelectDrive={v => {
              if (v !== '') {
                setCustomFolder('sound', v);
                return;
              }
              setCustomFolder('sound', tgt.outputs ? tgt.outputs.sound || '' : '');
            }}
            onBrowse={() => {
              void (async () => {
                const p = await bridge.choose_folder(page.out);
                if (!p) return;
                setCustomFolder('sound', p);
              })();
            }}
          />
          {page.out ? <code className="snd-path" data-testid="sound-target-path">{joinPath(page.out, sndRel(slot))}</code> : null}
          <span className="note">{t('snd_slot_hint')}</span>
          <span className="sp" />
          <button
            type="button"
            className="go"
            data-testid="sound-write"
            disabled={!sndBuf || saving || !page.out}
            onClick={() => void exportSound(false)}
          >
            {saving ? (
              <>
                <span className="spin" />
                {t('saving')}
              </>
            ) : (
              t('snd_write_slot', { t: slotTitle(slot) })
            )}
          </button>
        </div>
        {tgt.drives.length === 0 ? <div className="faint">{t('no_card_tab')}</div> : null}
        <SndSlotTiles selected={slot} busy={saving} onSelect={setSlot} />
        {result ? (
          res.ok ? (
            <div className="result ok">
              <h3>
                <span className="okc">✓</span>
                {t('done')}
                <span className="sp" />
                <button type="button" className="btn sm" onClick={() => void bridge.open_folder(res.folder ?? '')}>
                  {t('open')}
                </button>
              </h3>
              <ol>
                {steps.map((s, i) => (
                  <li key={i}>{s}</li>
                ))}
              </ol>
              <details>
                <summary>{t('details')}</summary>
                {res.file} · {res.duration_ms} ms · {res.bytes} B
              </details>
            </div>
          ) : (
            <div className="result bad">
              <h3>
                <span className="badc">✗</span>
                {t('failed_t')}
              </h3>
              <div>{msgOf(result)}</div>
              {res.key === 'sound_exists' ? (
                <div className="row">
                  <button type="button" className="btn" onClick={() => void exportSound(true)}>{t('overwrite')}</button>
                </div>
              ) : null}
            </div>
          )
        ) : null}
      </section>
    </div>
  );
}
