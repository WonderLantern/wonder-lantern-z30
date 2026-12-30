// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页（Task 11，旧 page.html 标记 369–396 + wireSound/renderSound/
   exportSound 语义替代）：音频管线语义不变（示例或拖入音频 → 波形选区
   1.08 s 上限 → 渲染 8 kHz PCM 写入卡上快门声音槽位），版式按定稿原型
   重排为三段：上方两栏（制作卡：拖入区 / 波形 / 控制行；试听卡：试听 /
   已选长度 / 示例），下方写入卡（位置行 + 位置格子 + 结果面板）。
   页面常驻隐藏挂载；前台 + 版本就绪 + 有目标时自动检查各位置的卡上
   状态（inspect_sound_slots）并支持试听卡上已有声音（read_sound，与播放
   头音源分开），旧版后端没有这两个方法时自动降级，其余交互由用户事件
   驱动。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply } from '../../bridge/types';
import { t, tl, useLang } from '../../i18n/i18n';
import { joinPath, outputPath } from '../../state/target';
import { setCustomFolder, targetStore, useTargetPage } from '../../state/targetStore';
import { useStoreValue } from '../../state/store';
import { appStore, useAppValue } from '../../state/appStore';
import { AccessCallout } from '../../shared/AccessCallout';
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
import { slotTitle, soundDataFromReply, soundSlotsFromReply, type SoundSlotInfo } from './soundState';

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

/** 回复的窄化起点（云创页同款）：对象回复按记录读，其余 null。 */
function asRecord(r: ApiReply): Record<string, unknown> | null {
  return r !== null && typeof r === 'object' && !Array.isArray(r) ? (r as Record<string, unknown>) : null;
}

/** 卡上位置状态（检查成功后落地）；换目标瞬间回落 UNKNOWN_CARD（未知）。 */
interface CardSlots {
  folder: string;
  slots: SoundSlotInfo[];
  access: ApiReply | null;
}

const UNKNOWN_CARD: CardSlots = { folder: '', slots: [], access: null };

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
  const vstat = useAppValue(s => s.vstat);
  const info = useAppValue(s => s.info);
  // 新版本先报告 ready，initial() 才会给出可用位置。等待期间不能把半按写到主快门声。
  const ready = vstat.state === 'ready' && info !== null;
  const supportsHalf = info?.half_sound_path === sndRel('half');
  const page = useTargetPage('sound');
  /** 当前目标目录：写入 / 检查 / 试读卡上声音都以它为准。 */
  const folder = outputPath(page.out);
  const canInspect = has('inspect_sound_slots');

  const [sndBuf, setSndBuf] = useState<AudioBuffer | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  const [sel, setSel] = useState({ start: 0, end: 0 });
  const [selected, setSlot] = useState<SoundSlotId>('root');
  const slot = selected === 'half' && !supportsHalf ? 'root' : selected;
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{
    reply: ApiReply; slot: SoundSlotId; folder: string; version: typeof info; drivesEpoch: number;
  } | null>(null);
  const [clipped, setClipped] = useState(false);
  const [gainDb, setGainDb] = useState(0);
  const [norm, setNorm] = useState(true);
  const [fade, setFade] = useState(true);
  const [drag, setDrag] = useState(false);
  const [card, setCard] = useState<CardSlots>({ folder: '', slots: [], access: null });
  const [cardPlaying, setCardPlaying] = useState<SoundSlotId | null>(null);
  const [readError, setReadError] = useState('');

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
  const checkTicket = useRef(0);      // 检查迟到回复守卫
  const readTicket = useRef(0);       // 试读迟到回复守卫
  const cardSrcRef = useRef<AudioBufferSourceNode | null>(null);   // 卡上声音的音源，与播放头音源分开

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
    // 波形区的高度有三条路会变，各有一条重画路径：窗口尺寸变 → 上面的 resize 监听；
    // 组件重渲染（写入完成弹出结果面板等）→ 每次渲染后的重画；只变布局、不重渲染的
    // 原生开合（点开结果面板的「详情」）→ 盯住盒子尺寸补画。页面撑满后写入卡变高会
    // 反向挤压两栏，漏了最后这条，旧位图会被压进变矮的盒子。jsdom 无此全局，缺席时跳过
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(onResize);
    if (canvasRef.current) observer?.observe(canvasRef.current);
    return () => {
      window.removeEventListener('resize', onResize);
      observer?.disconnect();
    };
  }, []);

  const stopPlayback = (): void => {
    if (cardSrcRef.current) {
      try {
        cardSrcRef.current.stop();
      } catch {
        /* 已停止的源再 stop 会抛错，忽略（旧 try/catch 同款） */
      }
      cardSrcRef.current = null;
    }
    readTicket.current += 1;          // 作废进行中的卡上声音读取
    setCardPlaying(null);
    setReadError('');                 // 错误行是卡上试听的伴随状态：停止就连它一起清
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

  // 换目标或换页（页面常驻隐藏挂载，切页不会卸载）→ 停掉卡上试听并清掉过期错误；
  // 切换固件版本也会更换可用位置，不能继续播放旧版本的回复。
  useEffect(() => {
    stopLatestRef.current();
  }, [tgt.page, folder, vstat]);

  /** 卡上位置检查的异步核心：回复落地时 ticket 过期或目标已换 → 丢弃；
   *  access 回复只记授权、位置表置空（未知，不冒充「空卡」）。 */
  const runCheck = useCallback(async (f: string, requestAccess: boolean, ticket: number): Promise<void> => {
    const r = await callApi('inspect_sound_slots', [f], requestAccess);
    if (ticket !== checkTicket.current || appStore.getState().info !== info
      || outputPath(targetStore.getState().folders.sound) !== f) return;
    const denied = asRecord(r)?.status === 'access';
    setCard({ folder: f, slots: denied ? [] : soundSlotsFromReply(r, supportsHalf), access: denied ? r : null });
  }, [info, supportsHalf]);

  useEffect(() => {
    // 进入页面（旧 switchTab）、版本就绪、换目标或换卡（drivesEpoch 变化）都
    // 补跑检查；页面常驻隐藏挂载，启动期方法集未就绪，首次进页才是首次检查。
    if (tgt.page !== 'sound' || !ready) return;
    if (!folder || !canInspect) return;
    void runCheck(folder, false, ++checkTicket.current);
  }, [tgt.page, ready, folder, tgt.drivesEpoch, canInspect, runCheck]);

  /** 试听卡上已有声音（格子内按钮）：读取 → 解码 → 播放；正在播放同一位置
   *  则停止。迟到回复（换目标 / 新试听开始）一律丢弃；读取失败给原因并重查
   *  位置状态，解码失败只给原因。 */
  const playCard = async (id: SoundSlotId): Promise<void> => {
    if (saving) return;
    if (cardPlaying === id) {
      stopPlayback();
      return;
    }
    stopPlayback();
    setReadError('');
    const f = folder;
    const seq = ++readTicket.current;
    const r = await callApi('read_sound', [f, id]);
    if (seq !== readTicket.current || outputPath(targetStore.getState().folders.sound) !== f) return;
    const data = soundDataFromReply(r);
    if (!data) {
      setReadError(msgOf(r));
      const cur = outputPath(targetStore.getState().folders.sound);
      if (cur) void runCheck(cur, false, ++checkTicket.current);
      return;
    }
    try {
      const decoded = await getAudioCtx().decodeAudioData(b64ToArrayBuffer(data.b64).slice(0));
      if (seq !== readTicket.current) return;
      const ctx = getAudioCtx();
      const src = ctx.createBufferSource();
      src.buffer = decoded;
      src.connect(ctx.destination);
      src.onended = () => {
        if (cardSrcRef.current === src) {
          cardSrcRef.current = null;
          setCardPlaying(null);
        }
      };
      cardSrcRef.current = src;
      src.start(0);
      setCardPlaying(id);
    } catch (e) {
      // 解码失败落地时读取意图可能已被顶掉（新试听 / 换目标）：过期错误不显示
      if (seq === readTicket.current) setReadError(t('snd_err', { d: String(e instanceof Error && e.message ? e.message : e) }));
    }
  };

  const loadAudio = async (arrayBuf: ArrayBuffer, audioName: string): Promise<void> => {
    stopPlayback();
    setError('');
    setSaved(null);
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
    if (!sndBuf || saving || !folder || !ready) return;
    // 渲染期间可能换卡或切换固件版本。覆盖确认和半按位置只对原目标有效。
    const current = (): boolean => {
      const st = targetStore.getState();
      const app = appStore.getState();
      return app.vstat === vstat && app.info === info && st.drivesEpoch === tgt.drivesEpoch
        && outputPath(st.folders.sound) === folder;
    };
    setSaving(true);
    setSaved(null);
    let reply: ApiReply;
    try {
      const { int16, clipped: cl } = await renderPcm(sndBuf, { normalize: norm, fade, gainDb, selStart: sel.start, selEnd: sel.end });
      if (!current()) return;
      setClipped(cl > 0);
      const driveSelected = tgt.drives.some(d => d.path === page.out);
      reply = await callApi('save_sound', [page.out, slot, bytesToB64(new Uint8Array(int16.buffer)), overwrite || driveSelected]);
    } catch (e) {
      reply = { ok: false, key: 'sound_failed', detail: String(e) };
    } finally {
      setSaving(false);
    }
    if (!current()) return;
    setSaved({ reply, slot, folder, version: info, drivesEpoch: tgt.drivesEpoch });
    const res = asSoundResult(reply);
    // 写入的目标就是当前目标 → 重查位置状态（格子从「本次写入」刷新为「已有」）；
    // 旧版后端没有检查方法，跳过这次注定失败的调用
    if (res.ok && res.folder === folder && canInspect) void runCheck(folder, false, ++checkTicket.current);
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

  const result = ready && saved?.slot === slot && saved.folder === folder && saved.version === info
    && saved.drivesEpoch === tgt.drivesEpoch ? saved.reply : null;
  const res = asSoundResult(result);
  const known = ready && folder && card.folder === folder ? card : UNKNOWN_CARD;   // 换目标瞬间回到「未知」
  const local = !tgt.drives.some(d => d.path === page.out);
  const slotHint = supportsHalf ? 'snd_slots_hint' : 'snd_slot_hint';
  const steps = slot === 'half'
    ? tl(local ? 'next_sound_half_local' : 'next_sound_half')
    : tl(local ? 'next_sound_local' : 'next_sound');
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
          <div className="snd-zone">
            <div className="snd-plays">
              <button type="button" className="btn pri snd-play" disabled={!sndBuf} onClick={() => void preview('8k')}>{t('snd_play')}</button>
              <button type="button" className="btn snd-play" disabled={!sndBuf} onClick={() => void preview('orig')}>{t('snd_orig')}</button>
            </div>
            <div className="note">{t('snd_listen_note')}</div>
          </div>
          <hr className="snd-hr" />
          <div className="snd-zone">
            <div className="snd-kv">
              <span className="note">{t('snd_len')}</span>
              <b className="snd-len" data-testid="snd-len">
                {sndBuf ? `${len} s` : '—'}
                <span className="note"> {t('snd_len_cap')}</span>
              </b>
              {clipped ? <span className="warnc">{t('snd_clip')}</span> : null}
            </div>
          </div>
          <hr className="snd-hr" />
          <div className="snd-zone">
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
          <span className="note">{t(slot === 'half' ? 'snd_half_hint' : slotHint)}</span>
          <span className="sp" />
          <button
            type="button"
            className="go"
            data-testid="sound-write"
            disabled={!sndBuf || saving || !folder || !!known.access || !ready}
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
        {known.access ? (
          <AccessCallout result={known.access} onRetry={() => void runCheck(folder, true, ++checkTicket.current)} />
        ) : null}
        {tgt.drives.length === 0 ? <div className="faint">{t('no_card_tab')}</div> : null}
        <SndSlotTiles
          selected={slot}
          supportsHalf={supportsHalf}
          busy={saving}
          onSelect={id => { setSlot(id); setSaved(null); }}
          slots={known.slots}
          canRead={has('read_sound')}
          playing={cardPlaying}
          onPlay={id => void playCard(id)}
        />
        {readError ? <div className="verdict warn"><span className="vt">{readError}</span></div> : null}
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
