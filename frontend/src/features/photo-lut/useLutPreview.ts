// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 照片 LUT 页的预览数据钩子（按原型重构）：底图三选一（第一张样图 → 合成
   色卡兜底 → 自己的照片），preview_lut 逐项顺序取回网格（Map 缓存 +
   in-flight 去重，单项失败记 'error' 占位不阻塞其余项）。像素管线全部来自
   pv.ts，本文件不做任何 canvas 依赖 —— 色卡兜底是纯像素函数，任何环境可用。 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { callApi, getBridge } from '../../bridge/api';
import type { SampleImage } from '../../bridge/types';
import {
  applyLutToPixels,
  chartPixels,
  cropSmall,
  decodeGrid,
  loadPhotoPixels,
  type PixSrc,
  type PvGrid,
} from '../preview/pv';

/** 一个可预览项：内置预设或 .cube/.NP3 文件。 */
export interface LutPreviewFocus {
  kind: 'builtin' | 'file';
  ref: string;
  name: string;
}

/** 预览数据：底图（大图 + 缩略图小裁切）、网格缓存、换照片失败旗标、
    随包样图清单（缩略图条数据源）与当前底图来源。 */
export interface LutPreviewData {
  photo: PixSrc | null;
  small: PixSrc | null;
  ownBad: boolean;
  grids: ReadonlyMap<string, PvGrid | 'error'>;
  /** 随包样图清单（展示顺序 = 后端清单顺序）；未启用/失败时为空。 */
  samples: readonly SampleImage[];
  /** 当前底图来源：样图 id；null = 自己的照片（缩略图条全部熄灭）。 */
  photoSource: string | null;
  gridKey(f: LutPreviewFocus): string;
}

/** 网格缓存键：内置 b:<id>、文件 f:<path>。 */
export function gridKey(f: LutPreviewFocus): string {
  return (f.kind === 'builtin' ? 'b:' : 'f:') + f.ref;
}

/** 底图小裁切套网格 → tile 缩略图像素；无网格返回原图副本。 */
export function thumbPixels(small: PixSrc, grid: PvGrid | null): PixSrc {
  return { w: small.w, h: small.h, data: applyLutToPixels(small, grid) };
}

function asImages(reply: unknown): SampleImage[] {
  if (!Array.isArray(reply)) return [];
  return reply.filter(
    (s): s is SampleImage => !!s && typeof (s as SampleImage).id === 'string' && typeof (s as SampleImage).url === 'string',
  );
}

/** preview_lut 回复窄化：ok + size + grid_b64 → 网格；否则 null（占位）。 */
function asGrid(reply: unknown): PvGrid | null {
  if (reply && typeof reply === 'object' && (reply as { ok?: unknown }).ok === true) {
    const rec = reply as { size?: unknown; grid_b64?: unknown };
    if (typeof rec.size === 'number' && typeof rec.grid_b64 === 'string') {
      return decodeGrid(rec.grid_b64, rec.size);
    }
  }
  return null;
}

/** 默认换照片实现：文件 → objectURL → pv 管线解码。 */
async function defaultLoadOwn(file: File): Promise<PixSrc> {
  const url = URL.createObjectURL(file);
  try {
    return (await loadPhotoPixels('own', url)).src;
  } finally {
    URL.revokeObjectURL(url);
  }
}

/**
 * 底图 + 全量网格的取回与缓存。enabled=false 时不发任何调用（版本未就绪的
 * 零调用契约）；网格逐项顺序取回，已有的不重复请求，单项失败记 'error'。
 */
export function useLutPreview(
  focusList: readonly LutPreviewFocus[],
  enabled: boolean,
  loadOwnImpl?: (file: File) => Promise<PixSrc>,
): LutPreviewData & { loadOwn: (file: File) => void; pickSample: (id: string, url: string) => void } {
  const [photo, setPhoto] = useState<PixSrc | null>(null);
  const [source, setSource] = useState<string | null>(null);
  const [ownBad, setOwnBad] = useState(false);
  const [samples, setSamples] = useState<readonly SampleImage[]>([]);
  const [grids, setGrids] = useState<ReadonlyMap<string, PvGrid | 'error'>>(new Map());
  const cacheRef = useRef<ReadonlyMap<string, PvGrid | 'error'>>(new Map());
  const inFlight = useRef<ReadonlySet<string>>(new Set<string>());
  // 样图像素按 url 缓存（缩略图条点击切换时复用，避免重复解码）；
  // pickingPix 去重同一 url 的并发点击。
  const samplePix = useRef<ReadonlyMap<string, PixSrc>>(new Map());
  const pickingPix = useRef<ReadonlySet<string>>(new Set<string>());

  // 底图链：第一张能解码的样图 → 合成色卡（chart 任何环境都可用）
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    void (async () => {
      // 样图是窗口层（Api 自身）的方法：必须直调 bridge.sample_images；
      // 经 callApi 走 call 通用转发只覆盖固件 worker 的 METHODS，窗口层
      // 方法不在名单里，真机上永远失败，样图就会全部落空只余色卡。
      let samples: SampleImage[] = [];
      try {
        const b = getBridge();
        samples = b ? asImages(await b.sample_images()) : [];
      } catch {
        samples = [];
      }
      let picked: PixSrc | null = null;
      let pickedId: string | null = null;
      for (const s of samples) {
        try {
          const { src } = await loadPhotoPixels(s.id, s.url);
          // 首张直接进缓存：缩略图条点回这张时不再解码
          samplePix.current = new Map(samplePix.current).set(s.url, src);
          picked = src;
          pickedId = s.id;
          break;
        } catch {
          // 跳过无法解码的样图
        }
      }
      if (!alive) return;
      setSamples(samples);
      setPhoto(picked ?? chartPixels());
      setSource(pickedId);
    })();
    return () => {
      alive = false;
    };
  }, [enabled]);

  // 网格：逐项顺序取回；写前重读 cacheRef，两个循环并发交错也不丢更新
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    void (async () => {
      for (const f of focusList) {
        const key = gridKey(f);
        if (cacheRef.current.has(key) || inFlight.current.has(key)) continue;
        inFlight.current = new Set(inFlight.current).add(key);
        let entry: PvGrid | 'error';
        try {
          entry = asGrid(await callApi('preview_lut', [f.kind, f.ref])) ?? 'error';
        } catch {
          entry = 'error';
        }
        const rest = new Set(inFlight.current);
        rest.delete(key);
        inFlight.current = rest;
        // 缓存写入在 alive 检查之前：失活循环在途回复也要落缓存，否则该键既不
        // 在缓存也不在 in-flight，新循环被去重跳过 → 整个会话永久缺图（终审
        // Important 2）。setGrids 无条件调用：页面常驻挂载（React 18 卸载后
        // setState 是安全的 no-op），失活循环带回的缓存同样值得快照进 UI。
        cacheRef.current = new Map(cacheRef.current).set(key, entry);
        setGrids(cacheRef.current);
        if (!alive) return;
      }
    })();
    return () => {
      alive = false;
    };
  }, [enabled, focusList]);

  const loadOwn = useCallback(
    (file: File): void => {
      void (async () => {
        try {
          const pix = await (loadOwnImpl ?? defaultLoadOwn)(file);
          setPhoto(pix);
          setSource(null);   // 上传后样图缩略图全部熄灭
          setOwnBad(false);
        } catch {
          setOwnBad(true);
        }
      })();
    },
    [loadOwnImpl],
  );

  // 缩略图条点选：切到指定样图。解码按 url 缓存（首个样图已在底图链里缓存），
  // 失败保持当前底图与来源不变。
  const pickSample = useCallback((id: string, url: string): void => {
    void (async () => {
      const hit = samplePix.current.get(url);
      if (hit) {
        setPhoto(hit);
        setSource(id);
        return;
      }
      if (pickingPix.current.has(url)) return;
      pickingPix.current = new Set(pickingPix.current).add(url);
      try {
        const { src } = await loadPhotoPixels(id, url);
        samplePix.current = new Map(samplePix.current).set(url, src);
        setPhoto(src);
        setSource(id);
      } catch {
        // 某张样图解不了：底图与来源保持不变
      } finally {
        const rest = new Set(pickingPix.current);
        rest.delete(url);
        pickingPix.current = rest;
      }
    })();
  }, []);

  return {
    photo,
    small: photo ? cropSmall(photo) : null,
    ownBad,
    grids,
    gridKey,
    loadOwn,
    samples,
    photoSource: source,
    pickSample,
  };
}
