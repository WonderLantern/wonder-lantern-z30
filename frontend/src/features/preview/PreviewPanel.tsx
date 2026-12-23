// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 效果预览面板（Task 12，旧 page.html renderPreview/pvFetch/drawPreview 语义
   替代）：照片源三选一（样图 / 合成色卡 / 自己的照片），LUT 选择（内置预设
   或 .cube）；preview_lut 取网格后左原图 / 右 LUT 层，CompareSlider 拖动
   对比。面板自带 LUT 选择（组件只收 bridge，旧 pvSel 随页签的语义由宿主
   页面各自挂载替代）；左右分层 + 裁切与旧单画布 cut 等价。 */
import { useEffect, useMemo, useRef, useState } from 'react';
import type { ChangeEvent } from 'react';
import { callApi, has, msgOf, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BuiltinLut, SampleImage } from '../../bridge/types';
import { t, useLang } from '../../i18n/i18n';
import { useAppValue } from '../../state/appStore';
import { CompareSlider } from '../../shared/CompareSlider';
import { applyLutToPixels, chartPixels, cropSmall, decodeGrid, loadPhotoPixels, type PvGrid } from './pv';

interface PreviewPanelProps {
  bridge: BuilderBridge;
  /** 皮肤变体：pv = 照片 LUT 页的固定深灰底（样式作用域 .lut-page .panel.pv）。 */
  variant?: 'pv';
}

interface PvImage {
  id: string;
  src: { w: number; h: number; data: Uint8ClampedArray };
  small: { w: number; h: number; data: Uint8ClampedArray };
}

interface PvItem {
  key: string;
  kind: 'builtin' | 'file';
  ref: string;
  name: string;
}

interface CacheEntry {
  grid?: PvGrid;
  error?: string;
}

function lutName(p: BuiltinLut, lang: 'zh' | 'en'): string {
  return lang === 'zh' ? p.zh : p.en;
}

function asImages(reply: ApiReply): SampleImage[] {
  if (!Array.isArray(reply)) return [];
  return reply.filter(
    (s): s is SampleImage => !!s && typeof (s as SampleImage).id === 'string' && typeof (s as SampleImage).url === 'string',
  );
}

/** preview_lut 回复窄化：ok + size + grid_b64 → 网格；否则 msgOf 文案（旧
 *  pvFetch 的 r.ok / else msg(r)）。kind/ref 两参与 gui.py preview_lut 一致。 */
function asGrid(reply: ApiReply): PvGrid | string {
  if (reply && typeof reply === 'object' && (reply as { ok?: unknown }).ok === true) {
    const rec = reply as { size?: unknown; grid_b64?: unknown };
    if (typeof rec.size === 'number' && typeof rec.grid_b64 === 'string') {
      return decodeGrid(rec.grid_b64, rec.size);
    }
  }
  return msgOf(reply);
}

const CANVAS_MAX = { maxWidth: '100%', maxHeight: 'min(560px, calc(100vh - 330px))', display: 'block' } as const;

export function PreviewPanel(props: PreviewPanelProps): JSX.Element | null {
  const lang = useLang();
  const canPreview = useAppValue(s => s.vstat.state === 'ready') && has('preview_lut');
  const builtinLuts = useAppValue(s => s.builtinLuts);
  const [images, setImages] = useState<readonly PvImage[]>([]);
  const [imgId, setImgId] = useState('');
  const [selKey, setSelKey] = useState('');
  const [cubePath, setCubePath] = useState('');
  const [cache, setCache] = useState<ReadonlyMap<string, CacheEntry>>(new Map());
  const [ownBad, setOwnBad] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const leftRef = useRef<HTMLCanvasElement | null>(null);
  const rightRef = useRef<HTMLCanvasElement | null>(null);
  const thumbRefs = useRef<Array<HTMLCanvasElement | null>>([]);
  const inFlight = useRef<ReadonlySet<string>>(new Set<string>());

  const items = useMemo<readonly PvItem[]>(() => {
    const list: PvItem[] = builtinLuts.map(p => ({ key: `b:${p.id}`, kind: 'builtin', ref: p.id, name: lutName(p, lang) }));
    if (cubePath) {
      list.push({ key: `f:${cubePath}`, kind: 'file', ref: cubePath, name: cubePath.split(/[\\/]/).pop() || cubePath });
    }
    return list;
  }, [builtinLuts, cubePath, lang]);

  // 旧 renderPreview：选中项缺省取最后一项
  const current = items.find(it => it.key === selKey) ?? items[items.length - 1] ?? null;

  const img = images.find(p => p.id === imgId) ?? images[images.length - 1] ?? null;
  const entry = current ? cache.get(current.key) : undefined;
  const grid = entry?.grid ?? null;

  // 样图 + 合成色卡（chart 任何环境都可用；样图解码失败逐个跳过，旧 pvLoadSamples 同）。
  // 方法未就绪不发任何调用（PhotoLutPage 的就绪前零调用契约）。
  useEffect(() => {
    if (!canPreview) return;
    let alive = true;
    void (async () => {
      const loaded: PvImage[] = [];
      let samples: SampleImage[] = [];
      try {
        samples = asImages(await callApi('sample_images'));
      } catch {
        samples = [];
      }
      for (const s of samples) {
        try {
          loaded.push(await loadPhotoPixels(s.id, s.url));
        } catch {
          // 跳过无法解码的样图
        }
      }
      const chart = chartPixels();
      loaded.push({ id: 'chart', src: chart, small: cropSmall(chart) });
      if (alive) setImages(loaded);
    })();
    return () => {
      alive = false;
    };
  }, [canPreview]);

  // 取当前 LUT 的网格（旧 pvFetch：回复写缓存；在途项用 ref 去重，避免
  // effect 内同步 setState 造成级联渲染）
  useEffect(() => {
    if (!canPreview || !current || cache.has(current.key) || inFlight.current.has(current.key)) return;
    const key = current.key;
    inFlight.current = new Set(inFlight.current).add(key);
    void (async () => {
      let fetched: CacheEntry;
      try {
        const reply = await callApi('preview_lut', [current.kind, current.ref]);
        const g = asGrid(reply);
        fetched = typeof g === 'string' ? { error: g } : { grid: g };
      } catch (e) {
        fetched = { error: String((e as Error)?.message ?? e) };
      }
      setCache(m => new Map(m).set(key, fetched));
      const rest = new Set(inFlight.current);
      rest.delete(key);
      inFlight.current = rest;
    })();
  }, [canPreview, current, cache]);

  const afterData = img && grid ? applyLutToPixels(img.src, grid) : null;
  const thumbData = images.map(p => applyLutToPixels(p.small, grid));

  // 绘制（每次渲染后重画；jsdom 无 2d 上下文时静默跳过，浏览器端与
  // 旧 drawPreview 同一 putImageData 路径，标签画在各自层上）
  const drawLabel = (ctx: CanvasRenderingContext2D, text: string, right: boolean, w: number, h: number): void => {
    const fs = Math.max(12, Math.round(w / 45));
    ctx.font = `600 ${fs}px sans-serif`;
    ctx.textBaseline = 'middle';
    const tw = ctx.measureText(text).width + fs;
    const y = h - fs * 2.4;
    const at = right ? w - tw - fs * 0.6 : fs * 0.6;
    ctx.fillStyle = 'rgba(0,0,0,.55)';
    ctx.fillRect(at, y, tw, fs * 1.8);
    ctx.fillStyle = '#fff';
    ctx.fillText(text, at + fs / 2, y + fs * 0.95);
  };
  const paint = (cv: HTMLCanvasElement | null, w: number, h: number, data: Uint8ClampedArray | null, label: string | null, right: boolean): void => {
    if (!cv) return;
    if (cv.width !== w) cv.width = w;
    if (cv.height !== h) cv.height = h;
    const ctx = cv.getContext('2d');
    if (!ctx || !data || typeof ImageData === 'undefined') return;
    ctx.putImageData(new ImageData(data, w, h), 0, 0);
    if (label) drawLabel(ctx, label, right, w, h);
  };
  useEffect(() => {
    if (!img) return;
    paint(leftRef.current, img.src.w, img.src.h, img.src.data, afterData ? t('pv_before') : null, false);
    if (rightRef.current) {
      paint(rightRef.current, img.src.w, img.src.h, afterData, afterData ? t('pv_after') : null, true);
    }
    images.forEach((p, i) => {
      paint(thumbRefs.current[i], p.small.w, p.small.h, thumbData[i] ?? null, null, false);
    });
  });

  const pickCube = (): void => {
    void (async () => {
      const p = await props.bridge.choose_cube();
      if (p) setCubePath(p);
    })();
  };

  const onOwnFile = (e: ChangeEvent<HTMLInputElement>): void => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    void (async () => {
      const url = URL.createObjectURL(f);
      try {
        const added = await loadPhotoPixels('own', url);
        setImages(prev => {
          const i = prev.findIndex(p => p.id === 'own');
          return i >= 0 ? prev.map((p, j) => (j === i ? added : p)) : [...prev, added];
        });
        setImgId('own');
        setOwnBad(false);
      } catch {
        setOwnBad(true);
      } finally {
        URL.revokeObjectURL(url);
      }
    })();
  };

  if (!canPreview || images.length === 0) return null;

  const stateText = ownBad
    ? t('pv_own_bad')
    : !current
      ? t('pv_none')
      : entry?.error
        ? t('pv_failed', { d: entry.error })
        : grid
          ? ''
          : t('pv_loading');

  return (
    <div className={props.variant ? `panel ${props.variant}` : 'panel'}>
      <h2>
        {t('pv_title')}
        <span className={entry?.error || ownBad ? 'badc' : 'muted'}>{stateText}</span>
        <span className="sp" />
        <select
          className="sel"
          data-testid="pv-pick"
          value={current?.key ?? ''}
          hidden={items.length === 0}
          onChange={e => setSelKey(e.target.value)}
        >
          {items.map(it => <option key={it.key} value={it.key}>{it.name}</option>)}
        </select>
        <button type="button" className="btn sm" onClick={pickCube}>{t('lut_cube')}</button>
      </h2>
      {img && afterData ? (
        <CompareSlider
          left={<canvas ref={leftRef} data-testid="pv-canvas" width={img.src.w} height={img.src.h} style={CANVAS_MAX} />}
          right={<canvas ref={rightRef} data-testid="pv-canvas-after" width={img.src.w} height={img.src.h} style={{ width: '100%', height: '100%', display: 'block' }} />}
        />
      ) : img ? (
        <canvas ref={leftRef} data-testid="pv-canvas" width={img.src.w} height={img.src.h} style={CANVAS_MAX} />
      ) : null}
      <div className="pv-thumbs">
        {images.map((p, i) => (
          <button
            key={p.id}
            type="button"
            className={img?.id === p.id ? 'th on' : 'th'}
            title={t(`pv_img_${p.id}` as Parameters<typeof t>[0])}
            aria-label={t(`pv_img_${p.id}` as Parameters<typeof t>[0])}
            onClick={() => setImgId(p.id)}
          >
            <canvas ref={el => { thumbRefs.current[i] = el; }} width={p.small.w} height={p.small.h} />
          </button>
        ))}
        <button type="button" className="btn sm" onClick={() => fileRef.current?.click()}>{t('pv_own')}</button>
        <input ref={fileRef} type="file" accept="image/*" hidden onChange={onOwnFile} />
      </div>
      <div className="faint mt">{t('pv_note')}</div>
    </div>
  );
}
