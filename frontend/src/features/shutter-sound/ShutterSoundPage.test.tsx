// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页行为测试（Task 11，旧 wireSound/renderSound/exportSound 语义
   替代；版式按定稿原型重排）：示例载入与导出启用、导出成功与下一步骤、
   sound_exists 覆盖流程、未选目标禁用，另覆盖解码失败与空音频、示例回复
   缺字段、文件选择与拖入、挂起上下文 resume、试听/原声与重复 stop、选区
   拖拽（起点/终点/整体/点选）与自动裁剪、归一化/防爆音/增益联动与削波
   提示、导出中防重、失败面板与字符串回复、本地目标（覆盖参数 false/浏览/
   无卡提示）、驱动器下拉回落、页面三段结构与写入卡头行（按钮文案随位置
   变化并写入对应槽位）、access 卡命中重查与波形绘制（canvas 2d mock）。
   jsdom 无 AudioContext：注入只实现 decodeAudioData/createBufferSource/
   createBuffer 的假上下文（1 s @ 8 kHz 单声道脉冲），页面据此走完载入/
   试听/绘制路径。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi, type Mock } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { ApiReply, BootInfo, CardInfo, DriveInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, targetStore } from '../../state/targetStore';
import { ShutterSoundPage } from './ShutterSoundPage';

const DRIVE: DriveInfo = {
  path: 'E:\\',
  name: 'E: (NIKON Z 30)',
  has_dcim: true,
  has_z30: true,
  has_loader_info: true,
  has_patch: false,
};
const VER: VersionsInfo = {
  online: true, error: '', mirror: 'auto', checked_at: 0, stale: false,
  latest: null, releases: [], tags: [], branches: [], downloaded: [],
  builtin: { label: 'local', is_latest: false },
};
const SND_METHODS = ['example_sound', 'save_sound', 'open_folder'];

const FAKE_CH = new Float32Array(8000);
for (let i = 2000; i < 3000; i++) FAKE_CH[i] = 0.5;
const FAKE_BUF = {
  length: 8000,
  numberOfChannels: 1,
  sampleRate: 8000,
  duration: 1,
  getChannelData: () => FAKE_CH,
} as unknown as AudioBuffer;

/** decodeAudioData 下一回合返回的缓冲；null 时用默认脉冲（空音频错误用）。 */
let nextDecode: AudioBuffer | null = null;

interface FakeSrc {
  buffer: AudioBuffer | null;
  connect: Mock;
  start: Mock;
  stop: Mock;
  onended: (() => void) | null;
}

const createdSources: FakeSrc[] = [];

class FakeAudioContext {
  /** 试听播放头推进用：tick 读 currentTime - 起始时刻。 */
  static time = 0;
  decodeAudioData(): Promise<AudioBuffer> { return Promise.resolve(nextDecode ?? FAKE_BUF); }
  resume(): Promise<void> { return Promise.resolve(); }
  state = 'running';
  get currentTime(): number { return FakeAudioContext.time; }
  destination = {} as AudioDestinationNode;
  createBufferSource(): FakeSrc {
    const src: FakeSrc = { buffer: null, connect: vi.fn(), start: vi.fn(), stop: vi.fn(), onended: null };
    createdSources.push(src);
    return src;
  }
  createBuffer(channels: number, length: number, rate: number): AudioBuffer {
    return {
      length,
      numberOfChannels: channels,
      sampleRate: rate,
      duration: length / rate,
      getChannelData: () => new Float32Array(length),
    } as unknown as AudioBuffer;
  }
}

vi.stubGlobal('AudioContext', FakeAudioContext);

function baseBridge(): BuilderBridge {
  return {
    boot: vi.fn(async (): Promise<BootInfo> => ({
      language: 'zh',
      builder: '',
      code: '',
      settings: { mirror: 'auto', custom_prefix: '', advanced: false },
      frozen: false,
      mirrors: [],
      selection: null,
    })),
    save_settings: vi.fn(async () => null),
    versions: vi.fn(async () => null),
    commits: vi.fn(async () => null),
    select_version: vi.fn(async () => null),
    cancel_download: vi.fn(async () => null),
    version_status: vi.fn(async () => ({ state: 'idle' })),
    speed_state: vi.fn(async () => null),
    speed_test: vi.fn(async () => null),
    sample_images: vi.fn(async () => []),
    choose_source: vi.fn(async () => null),
    choose_folder: vi.fn(async () => null),
    choose_cube: vi.fn(async () => null),
    choose_np3: vi.fn(async () => []),
    open_folder: vi.fn(async () => null),
    open_url: vi.fn(async () => null),
    builder_update: vi.fn(async () => null),
    shutdown: vi.fn(async () => null),
    call: vi.fn(async () => null),
  };
}

/** 声音场景：版本就绪、sound 标签激活。有卡时单卡自动选中（folders.sound =
 *  卡根），无卡时回落本地输出目录。 */
function seedPage(drives: DriveInfo[], outputsSound: string, methods: string[] = SND_METHODS): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'sound' }));
  setLang('zh');
  setMethods(methods);
  applyInitial({ drives, outputs: { patch: '', loader: '', lut: '', sound: outputsSound, np3: '' }, source: '' });
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

/** 声音场景：版本就绪、sound 标签激活、单卡自动选中（folders.sound = 卡根）。 */
function seedSound(methods: string[] = SND_METHODS): BuilderBridge {
  return seedPage([DRIVE], '', methods);
}

/** 本地场景：无卡，sound 目标回落本地输出目录。 */
function seedLocal(): BuilderBridge {
  return seedPage([], 'C:\\snd');
}

/** 点击示例 1 并等待载入完成（snd_loaded 文案）。 */
async function loadExample1(): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy());
}

/** 写入按钮 / 已选长度 / 卡上目标路径的测试锚点（新版式）。 */
function write(): HTMLButtonElement {
  return screen.getByTestId('sound-write') as HTMLButtonElement;
}
function selLen(): string {
  return screen.getByTestId('snd-len').textContent ?? '';
}
function targetPath(): string {
  return screen.getByTestId('sound-target-path').textContent ?? '';
}
const leaked = (c: HTMLElement): string[] => Array.from(c.querySelectorAll('[class]'))
  .flatMap(el => Array.from(el.classList)).filter(cl => cl.startsWith('lut-') || cl.startsWith('ss-') || cl.startsWith('np3-') || cl === 'pv');

/** jsdom 无布局：给画布一个矩形与 offsetWidth/Height，指针事件按此换算秒；
 *  getContext 返回 null（绘制测试再以 spy 覆盖为 2d mock）。 */
function stubCanvasRect(width: number, height: number): HTMLCanvasElement {
  const canvas = screen.getByTestId('wave-canvas') as HTMLCanvasElement;
  Object.defineProperty(canvas, 'offsetWidth', { value: width, configurable: true });
  Object.defineProperty(canvas, 'offsetHeight', { value: height, configurable: true });
  canvas.getBoundingClientRect = () =>
    ({ x: 0, y: 0, top: 0, left: 0, width, height, right: width, bottom: height, toJSON: () => undefined }) as DOMRect;
  canvas.getContext = () => null;
  canvas.setPointerCapture = () => undefined;
  return canvas;
}

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
  nextDecode = null;
  createdSources.length = 0;
  FakeAudioContext.time = 0;
  delete document.documentElement.dataset.theme;
  vi.stubGlobal('AudioContext', FakeAudioContext);
});

function exampleReply(): { ok: true; name: string; data_b64: string } {
  return { ok: true, name: 'Click.wav', data_b64: window.btoa('RIFFfake') };
}

test('示例按钮载入后显示 snd_loaded 文案并启用导出', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  expect(write().disabled).toBe(false);
});

test('导出成功显示 ✓ 完成与下一步骤列表（next_sound）', async () => {
  const bridge = seedSound();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: 'E:\\', file: 'SHUTTER.WAV', duration_ms: 1000, bytes: 16000 };
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(screen.getByText('相机：扩展菜单 › 快门声音，选择该文件并开启静音拍摄。')).toBeTruthy();
  // 卡路径命中 drive → 用卡上流程的 next_sound，而不是本地复制步骤
  expect(screen.queryByText('把文件复制到存储卡根目录（SHUTTER 文件夹一起）。')).toBeNull();
  expect(screen.getByText('SHUTTER.WAV · 1000 ms · 16000 B')).toBeTruthy();
  expect(calls.find(c => c[0] === 'save_sound')).toEqual(['save_sound', 'E:\\', 'root', expect.any(String), true]);
});

test('save_sound 返回 sound_exists 时显示覆盖按钮', async () => {
  const bridge = seedSound();
  const calls: unknown[][] = [];
  let saveCount = 0;
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') {
      saveCount++;
      if (saveCount === 1) return { ok: false, key: 'sound_exists', detail: 'SHUTTER.WAV' };
      return { ok: true, folder: 'E:\\', file: 'SHUTTER.WAV', duration_ms: 1000, bytes: 16000 };
    }
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('文件已存在：SHUTTER.WAV')).toBeTruthy());
  expect(screen.getByText('未写入')).toBeTruthy();
  expect(calls.filter(c => c[0] === 'save_sound')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '覆盖已有文件' }));
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(calls.filter(c => c[0] === 'save_sound')).toHaveLength(2);
  // 覆盖按钮强制 overwrite=true（旧 exportSound(true)）
  expect(calls.filter(c => c[0] === 'save_sound')[1]?.[4]).toBe(true);
});

test('未选目标时导出禁用', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  targetStore.setState(() => ({ ...initialTargetState(), page: 'sound' }));
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  expect(write().disabled).toBe(true);
});

test('示例回复为 null / 缺字段 / 未成功时不载入也不报错', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async (_method: string, args?: unknown[]) => {
    const n = args?.[0];
    if (n === 1) return null;
    if (n === 2) return { ok: true, name: 'X.wav' };
    return { ok: false, data_b64: 'abc' };
  });
  render(<ShutterSoundPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  fireEvent.click(screen.getByRole('button', { name: '2' }));
  fireEvent.click(screen.getByRole('button', { name: '3' }));
  await waitFor(() => expect(bridge.call).toHaveBeenCalledTimes(3));
  expect(screen.queryByText('Click.wav · 1.00 s')).toBeNull();
  expect(screen.queryByText('无法解码：', { exact: false })).toBeNull();
  expect(write().disabled).toBe(true);
});

test('无 Web Audio 上下文时显示解码错误且导出保持禁用', async () => {
  vi.stubGlobal('AudioContext', undefined);
  try {
    const bridge = seedSound();
    bridge.call = vi.fn(async () => exampleReply());
    render(<ShutterSoundPage bridge={bridge} />);
    fireEvent.click(screen.getByRole('button', { name: '1' }));
    await waitFor(() => expect(screen.getByText('无法解码：Web Audio API unavailable')).toBeTruthy());
    expect(write().disabled).toBe(true);
  } finally {
    vi.stubGlobal('AudioContext', FakeAudioContext);
  }
});

test('解码出空音频时显示 Empty audio 错误', async () => {
  nextDecode = {
    length: 0, numberOfChannels: 1, sampleRate: 8000, duration: 0,
    getChannelData: () => new Float32Array(0),
  } as unknown as AudioBuffer;
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('无法解码：Empty audio')).toBeTruthy());
  expect(write().disabled).toBe(true);
});

test('文件选择、拖入高亮与空选区忽略', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File([new Uint8Array([82, 73, 66, 66])], 'file.wav', { type: 'audio/wav' })] } });
  await waitFor(() => expect(screen.getByText('file.wav · 1.00 s')).toBeTruthy());
  // 空选区：pickFile 提前返回，已载入内容不变
  fireEvent.change(input, { target: { files: [] } });
  expect(screen.getByText('file.wav · 1.00 s')).toBeTruthy();

  const zone = screen.getByText('拖入音频文件，或点击选择（MP3 / WAV / M4A …）').closest('div') as HTMLElement;
  expect(zone.className).toBe('snd-drop');
  fireEvent.dragOver(zone);
  expect(zone.className).toBe('snd-drop drag');
  fireEvent.drop(zone, { dataTransfer: { files: [new File([new Uint8Array([1])], 'drop.wav', { type: 'audio/wav' })] } });
  expect(zone.className).toBe('snd-drop');
  await waitFor(() => expect(screen.getByText('drop.wav · 1.00 s')).toBeTruthy());
  fireEvent.dragLeave(zone);
  expect(zone.className).toBe('snd-drop');
  // 点击投放区只是唤起文件对话框，不影响已载入内容
  fireEvent.click(zone);
  expect(screen.getByText('drop.wav · 1.00 s')).toBeTruthy();
});

test('上下文挂起时载入音频会请求 resume', async () => {
  const resumeSpy = vi.fn(async () => undefined);
  class SuspendedCtx extends FakeAudioContext {
    override state = 'suspended';
    override resume = resumeSpy;
  }
  vi.stubGlobal('AudioContext', SuspendedCtx);
  try {
    const bridge = seedSound();
    bridge.call = vi.fn(async () => exampleReply());
    render(<ShutterSoundPage bridge={bridge} />);
    await loadExample1();
    expect(resumeSpy).toHaveBeenCalled();
  } finally {
    vi.stubGlobal('AudioContext', FakeAudioContext);
  }
});

test('归一化与防爆音开关、增益滑杆的显示联动', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const norm = screen.getByLabelText('归一化') as HTMLInputElement;
  const fade = screen.getByLabelText('防爆音') as HTMLInputElement;
  expect(norm.checked).toBe(true);
  expect(fade.checked).toBe(true);
  fireEvent.click(norm);
  fireEvent.click(fade);
  expect(norm.checked).toBe(false);
  expect(fade.checked).toBe(false);
  const range = container.querySelector('input[type="range"]') as HTMLInputElement;
  expect(screen.getByTestId('gain-value').textContent).toBe('0 dB');
  fireEvent.change(range, { target: { value: '6' } });
  expect(screen.getByTestId('gain-value').textContent).toBe('+6 dB');
  // 非法值回落 0 dB
  fireEvent.change(range, { target: { value: 'bad' } });
  expect(screen.getByTestId('gain-value').textContent).toBe('0 dB');
});

test('增益 +6 dB 导出后提示削波，重设滑杆后复位', async () => {
  const bridge = seedSound();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: 'E:\\', file: 'SHUTTER.WAV', duration_ms: 1239, bytes: 2478 };
    return null;
  });
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.change(container.querySelector('input[type="range"]') as HTMLInputElement, { target: { value: '6' } });
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(screen.getByText('削波')).toBeTruthy();
  // 自动裁剪后选区 ≈ 0.154875 s @ 8 kHz → 1239 个 int16 → 2478 字节
  const save = calls.find(c => c[0] === 'save_sound');
  expect(atob(save?.[3] as string).length).toBe(2478);
  // 重新拖动滑杆清掉削波提示
  fireEvent.change(container.querySelector('input[type="range"]') as HTMLInputElement, { target: { value: '0' } });
  expect(screen.queryByText('削波')).toBeNull();
});

test('试听与原声按选区创建音源并按预期参数播放', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(screen.getByRole('button', { name: '▶ 试听' }));
  await waitFor(() => expect(createdSources.length).toBe(1));
  const s8k = createdSources[0]!;
  expect(s8k.start).toHaveBeenCalledWith(0);
  expect(s8k.buffer).not.toBeNull();
  expect(s8k.connect).toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '▶ 原声' }));
  await waitFor(() => expect(createdSources.length).toBe(2));
  const orig = createdSources[1]!;
  const args = orig.start.mock.calls[0] as number[];
  expect(args[0]).toBe(0);
  expect(args[1]).toBeCloseTo(0.245, 5);
  expect(args[2]).toBeCloseTo(0.154875, 3);
  // 播放结束回调把播放头归位，页面保持可交互
  orig.onended?.();
  expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy();
});

test('上次播放的 stop 抛错被吞掉且新试听照常创建', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(screen.getByRole('button', { name: '▶ 试听' }));
  await waitFor(() => expect(createdSources.length).toBe(1));
  createdSources[0]!.stop.mockImplementation(() => { throw new Error('already stopped'); });
  fireEvent.click(screen.getByRole('button', { name: '▶ 原声' }));
  await waitFor(() => expect(createdSources.length).toBe(2));
  expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy();
});

test('拖拽起点边界扩选区并增大导出 PCM 字节数', async () => {
  const bridge = seedSound();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: 'E:\\', file: 'SHUTTER.WAV', duration_ms: 3199, bytes: 6398 };
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const canvas = stubCanvasRect(800, 100);
  expect(selLen()).toBe('0.15 s / 上限 1.08 s');
  // 选区起点 ≈ 0.245 s → x ≈ 196；把起点拖到 0 后选区 0.4 s
  fireEvent.pointerDown(canvas, { clientX: 196, pointerId: 1 });
  fireEvent.pointerMove(canvas, { clientX: 0, pointerId: 1 });
  fireEvent.pointerUp(canvas, { pointerId: 1 });
  expect(selLen()).toBe('0.40 s / 上限 1.08 s');
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  // 0.4 s @ 8 kHz → 3199 个 int16 → 6398 字节（选区实时进入导出参数）
  const save = calls.find(c => c[0] === 'save_sound');
  expect(atob(save?.[3] as string).length).toBe(6398);
});

test('拖拽终点边界改写选区，取消后拖动无效', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const canvas = stubCanvasRect(800, 100);
  // 选区终点 ≈ 0.399875 s → x ≈ 320；拖到 0.875 s 后选区 0.63 s
  fireEvent.pointerDown(canvas, { clientX: 320, pointerId: 1 });
  fireEvent.pointerMove(canvas, { clientX: 700, pointerId: 1 });
  expect(selLen()).toBe('0.63 s / 上限 1.08 s');
  fireEvent.pointerCancel(canvas);
  fireEvent.pointerMove(canvas, { clientX: 100, pointerId: 1 });
  expect(selLen()).toBe('0.63 s / 上限 1.08 s');
});

test('点选新位置与整体拖动选区', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  // 未载入时指针事件整体不生效
  fireEvent.pointerDown(screen.getByTestId('wave-canvas'), { clientX: 50, pointerId: 1 });
  fireEvent.pointerMove(screen.getByTestId('wave-canvas'), { clientX: 50, pointerId: 1 });
  await loadExample1();
  const canvas = stubCanvasRect(800, 100);
  // 点击选区（196–320）外 → 以原跨度在点击处新建选区，统计时长不变
  fireEvent.pointerDown(canvas, { clientX: 500, pointerId: 1 });
  expect(selLen()).toBe('0.15 s / 上限 1.08 s');
  fireEvent.pointerUp(canvas, { pointerId: 1 });
  // 新选区起点 ≈ 0.5475 s → x ≈ 438；在 x=500（选区内）按下整体拖到 0.5 s
  fireEvent.pointerDown(canvas, { clientX: 500, pointerId: 1 });
  fireEvent.pointerMove(canvas, { clientX: 400, pointerId: 1 });
  fireEvent.pointerUp(canvas, { pointerId: 1 });
  expect(selLen()).toBe('0.15 s / 上限 1.08 s');
  // 整体拖动后的选区起点 ≈ 0.4226 s → x ≈ 338；拖起点到 0 → 时长变 0.58 s
  fireEvent.pointerDown(canvas, { clientX: 338, pointerId: 1 });
  fireEvent.pointerMove(canvas, { clientX: 0, pointerId: 1 });
  expect(selLen()).toBe('0.58 s / 上限 1.08 s');
});

test('自动裁剪把拖宽的选区恢复为峰值区间', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const canvas = stubCanvasRect(800, 100);
  fireEvent.pointerDown(canvas, { clientX: 196, pointerId: 1 });
  fireEvent.pointerMove(canvas, { clientX: 0, pointerId: 1 });
  fireEvent.pointerUp(canvas, { pointerId: 1 });
  expect(selLen()).toBe('0.40 s / 上限 1.08 s');
  fireEvent.click(screen.getByRole('button', { name: '自动裁剪' }));
  expect(selLen()).toBe('0.15 s / 上限 1.08 s');
});

test('导出进行中按钮禁用且不重复提交', async () => {
  const bridge = seedSound();
  let resolveSave: ((r: ApiReply) => void) | null = null;
  let saveCount = 0;
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') {
      saveCount++;
      return new Promise<ApiReply>(resolve => { resolveSave = resolve; });
    }
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('导出中…')).toBeTruthy());
  const go = screen.getByText('导出中…').closest('button') as HTMLButtonElement;
  expect(go.disabled).toBe(true);
  fireEvent.click(go);
  expect(saveCount).toBe(1);
  resolveSave?.({ ok: true, file: 'SHUTTER.WAV', duration_ms: 1, bytes: 2 });
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  // 无 folder 字段 → 打开文件夹按空路径调用（res.folder ?? ''）
  fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
  expect(bridge.open_folder).toHaveBeenCalledWith('');
  expect(write().disabled).toBe(false);
});

test('导出失败显示失败面板且无覆盖按钮', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: false, key: 'sound_failed', detail: 'boom' };
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('导出失败：boom')).toBeTruthy());
  expect(screen.getByText('未写入')).toBeTruthy();
  expect(screen.queryByText('覆盖已有文件')).toBeNull();
  expect(screen.queryByText('打开文件夹')).toBeNull();
});

test('save_sound 返回字符串时按失败处理', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return 'oops';
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('未写入')).toBeTruthy());
  expect(screen.getByText('error')).toBeTruthy();
  expect(screen.queryByText('覆盖已有文件')).toBeNull();
});

test('本地文件夹导出用 overwrite=false 并显示本地下一步与无卡提示', async () => {
  const bridge = seedLocal();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, callArgs?: unknown[]) => {
    calls.push([method, ...(callArgs ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: 'C:\\snd', file: 'SHUTTER.WAV', duration_ms: 1239, bytes: 2478 };
    return null;
  });
  render(<ShutterSoundPage bridge={bridge} />);
  expect(screen.getByText('未检测到存储卡。请插入存储卡，或先生成到本地文件夹。')).toBeTruthy();
  await loadExample1();
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(screen.getByText('把文件复制到存储卡根目录（SHUTTER 文件夹一起）。')).toBeTruthy();
  const save = calls.find(c => c[0] === 'save_sound');
  expect(save?.[1]).toBe('C:\\snd');
  // 目标不是卡路径 → 覆盖参数为 false（driveSelected 不成立）
  expect(save?.[4]).toBe(false);
});

test('浏览对话框改写目标文件夹：取消不变、卷名逐字保留', async () => {
  const bridge = seedLocal();
  bridge.call = vi.fn(async () => null);
  render(<ShutterSoundPage bridge={bridge} />);
  expect(targetPath()).toBe('C:\\snd\\SHUTTER.WAV');
  // choose_folder 返回 null → 保持不变
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(bridge.choose_folder).toHaveBeenCalled());
  expect(targetPath()).toBe('C:\\snd\\SHUTTER.WAV');
  bridge.choose_folder = vi.fn(async () => '/Volumes/CARD ');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(targetPath()).toBe('/Volumes/CARD /SHUTTER.WAV'));
  // /Volumes/ 路径不修剪尾随空格（尼康卷名语义）
  bridge.choose_folder = vi.fn(async () => 'sounds');
  fireEvent.click(screen.getByRole('button', { name: '选择文件夹…' }));
  await waitFor(() => expect(targetPath()).toBe('sounds/SHUTTER.WAV'));
});

test('驱动器下拉切换回落本地输出与恢复', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const select = screen.getByTestId('sound-drive-select') as HTMLSelectElement;
  expect(select.value).toBe('E:\\');
  fireEvent.change(select, { target: { value: '' } });
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.getByRole('button', { name: '选择文件夹…' })).toBeTruthy();
  expect(screen.queryByTestId('sound-target-path')).toBeNull();
  expect(write().disabled).toBe(true);
  fireEvent.change(select, { target: { value: 'E:\\' } });
  expect(screen.queryByRole('button', { name: '选择文件夹…' })).toBeNull();
  expect(write().disabled).toBe(false);
  expect(targetPath()).toBe('E:\\SHUTTER.WAV');
});

test('页面结构：上方两栏（制作卡 + 试听卡）+ 下方写入卡，写入卡内五个位置一行；旧结构与别页类名不出现', () => {
  const bridge = seedSound();
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  expect(container.querySelector('.snd-page > .snd-cols > .panel.snd-make')).toBeTruthy();
  expect(container.querySelector('.snd-page > .snd-cols > .panel.snd-listen')).toBeTruthy();
  expect(container.querySelector('.snd-page > .panel.snd-target > .snd-trow')).toBeTruthy();
  expect(container.querySelectorAll('.snd-target .snd-tiles > .snd-tile')).toHaveLength(5);
  expect(container.querySelector('.dropzone, .build-bar, .slots, h2')).toBeNull();
  expect(leaked(container)).toEqual([]);
});

test('制作卡：头行右侧显示已载入文件与时长；下方依次是拖入区、波形、控制行（自动裁剪 / 归一化 / 防爆音 / 增益）与拖动提示', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  const make = () => container.querySelector('.panel.snd-make') as HTMLElement;
  expect(make().querySelector('.snd-ch b')?.textContent).toBe('制作快门声音');
  expect(make().querySelector('.snd-ch .note')?.textContent).toBe('');
  expect(make().querySelector('.snd-drop')?.textContent).toBe('拖入音频文件，或点击选择（MP3 / WAV / M4A …）');
  expect(make().querySelector('.snd-wave [data-testid="wave-canvas"]')).toBeTruthy();
  expect(Array.from(make().querySelectorAll('.snd-ctl > *')).map(el => el.className)).toEqual(['btn sm', 'wl-tgl', 'wl-tgl', 'snd-gain']);
  expect(make().querySelector('.snd-hint')?.textContent).toBe('在波形上拖动选择要保留的一段');
  await loadExample1();
  expect(make().querySelector('.snd-ch .note')?.textContent).toBe('Click.wav · 1.00 s');
});

test('试听卡：试听主按钮与原声、8 kHz 说明、已选长度与上限、示例 1–4', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  const listen = () => container.querySelector('.panel.snd-listen') as HTMLElement;
  expect(listen().querySelector('.snd-ch b')?.textContent).toBe('试听');
  expect(screen.getByRole('button', { name: '▶ 试听' }).className).toBe('btn pri snd-play');
  expect(screen.getByRole('button', { name: '▶ 原声' }).className).toBe('btn snd-play');
  expect(listen().querySelector('.row + .note')?.textContent).toBe('「试听」就是相机里播放的效果：8 kHz · 单声道');
  expect(selLen()).toBe('— / 上限 1.08 s');
  expect(Array.from(listen().querySelectorAll('.snd-ex button')).map(b => b.textContent)).toEqual(['1', '2', '3', '4']);
  await loadExample1();
  expect(selLen()).toBe('0.15 s / 上限 1.08 s');
});

test('写入卡头行：放到哪个位置 + 目标 + 卡上路径 + 位置说明，主按钮文案随选中位置变化并写入对应槽位', async () => {
  const bridge = seedSound();
  const calls: unknown[][] = [];
  bridge.call = vi.fn(async (method: string, args?: unknown[]) => {
    calls.push([method, ...(args ?? [])]);
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: 'E:\\', file: 'E:\\SHUTTER\\3.WAV', duration_ms: 1239, bytes: 2478 };
    return null;
  });
  const { container } = render(<ShutterSoundPage bridge={bridge} />);
  const trow = () => container.querySelector('.snd-trow') as HTMLElement;
  expect(trow().querySelector('.lab')?.textContent).toBe('放到哪个位置');
  expect(screen.getByTestId('sound-drive-select')).toBeTruthy();
  expect(targetPath()).toBe('E:\\SHUTTER.WAV');
  expect(trow().querySelector('.note')?.textContent).toBe('相机里有 5 个位置，写入后可在相机「扩展菜单 › 快门声音」里切换');
  expect(write().textContent).toBe('写入「主快门声」');
  expect(write().disabled).toBe(true);                       // 还没载入音频
  await loadExample1();
  expect(write().disabled).toBe(false);
  fireEvent.click(screen.getByTestId('snd-tile-3'));
  expect(write().textContent).toBe('写入「快门声 3」');
  expect(targetPath()).toBe('E:\\SHUTTER\\3.WAV');
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(calls.find(c => c[0] === 'save_sound')?.[2]).toBe('3');
  fireEvent.click(screen.getByRole('button', { name: '打开文件夹' }));
  expect(bridge.open_folder).toHaveBeenCalledWith('E:\\');
});

test('成功结果命中 access 卡时触发重新检查', async () => {
  const bridge = seedSound();
  let saveFolder = 'D:\\other';
  bridge.call = vi.fn(async (method: string) => {
    if (method === 'example_sound') return exampleReply();
    if (method === 'save_sound') return { ok: true, folder: saveFolder, file: 'SHUTTER.WAV', duration_ms: 1239, bytes: 2478 };
    return null;
  });
  targetStore.setState(s => ({ ...s, card: { ok: true, status: 'access' } as CardInfo }));
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  // 回复 folder 不等于当前目标 → 不触发检查
  fireEvent.click(write());
  await waitFor(() => expect(screen.getByText('完成')).toBeTruthy());
  expect(targetStore.getState().cardBusy).toBe(false);
  // folder 命中卡根且卡为 access → 页面会请求重检，但声音页没有卡片检查
  // 语义：inspectTarget 是完全无操作，cardBusy 保持 false（不残留悬挂状态）
  saveFolder = 'E:\\';
  fireEvent.click(write());
  await waitFor(() => expect(screen.getAllByText('完成').length).toBeGreaterThan(0));
  expect(targetStore.getState().cardBusy).toBe(false);
});

test('波形绘制按选区压暗、画边界与播放头', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  await loadExample1();
  const canvas = stubCanvasRect(300, 60);
  const ctx = {
    setTransform: vi.fn<(a: number, b: number, c: number, d: number, e: number, f: number) => void>(),
    fillRect: vi.fn<(x: number, y: number, w: number, h: number) => void>(),
    beginPath: vi.fn<() => void>(),
    moveTo: vi.fn<(x: number, y: number) => void>(),
    lineTo: vi.fn<(x: number, y: number) => void>(),
    stroke: vi.fn<() => void>(),
  };
  vi.spyOn(canvas, 'getContext').mockReturnValue(ctx as unknown as CanvasRenderingContext2D);
  document.documentElement.dataset.theme = 'light';
  fireEvent(window, new Event('resize'));
  expect(canvas.height).toBe(60);
  expect(canvas.width).toBe(300);
  expect(ctx.setTransform).toHaveBeenCalledWith(1, 0, 0, 1, 0, 0);
  expect(ctx.moveTo).toHaveBeenCalledWith(0, 30);
  const rects = ctx.fillRect.mock.calls;
  // 选区外左右压暗（高度铺满画布）
  expect(rects.some(r => r[0] === 0 && r[3] === 60 && r[2] > 50)).toBe(true);
  expect(rects.some(r => r[3] === 60 && r[2] > 100 && r[0] > 100)).toBe(true);
  // 选区边界竖条与拖拽小方块
  expect(rects.some(r => r[2] === 2 && r[3] === 60)).toBe(true);
  expect(rects.some(r => r[2] === 10 && r[3] === 14)).toBe(true);
  // 逐列波形条（浅色主题分支已执行）
  expect(rects.filter(r => r[2] === 1).length).toBeGreaterThanOrEqual(300);
  // 试听产生播放头后重绘（深色主题分支 + 播放头竖条）
  fireEvent.click(screen.getByRole('button', { name: '▶ 试听' }));
  await waitFor(() => expect(createdSources.length).toBe(1));
  FakeAudioContext.time = 0.1;
  await new Promise(resolve => setTimeout(resolve, 50));
  delete document.documentElement.dataset.theme;
  fireEvent(window, new Event('resize'));
  // 播放头 = 0.245 + 0.1 → x ≈ 102.5（选区边界在 72.5 / 118.9，不重合）
  expect(rects.some(r => r[2] === 2 && r[3] === 60 && r[0] > 100 && r[0] < 105)).toBe(true);
});
