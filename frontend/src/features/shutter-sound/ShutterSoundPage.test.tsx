// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
/* 快门声音页行为测试（Task 11，旧 wireSound/renderSound/exportSound 语义
   替代）：示例载入与导出启用、导出成功与下一步骤、sound_exists 覆盖流程、
   未选目标禁用。jsdom 无 AudioContext：注入只实现 decodeAudioData 的假
   上下文（1 s @ 8 kHz 单声道脉冲），页面据此走完示例载入路径。 */
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { setBridgeForTesting, setMethods, type BuilderBridge } from '../../bridge/api';
import type { BootInfo, VersionsInfo } from '../../bridge/types';
import { setLang } from '../../i18n/i18n';
import { appStore, initialAppState, type AppState } from '../../state/appStore';
import { applyInitial, initialTargetState, targetStore } from '../../state/targetStore';
import { ShutterSoundPage } from './ShutterSoundPage';

const DRIVE = {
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

class FakeAudioContext {
  decodeAudioData(): Promise<AudioBuffer> { return Promise.resolve(FAKE_BUF); }
  resume(): Promise<void> { return Promise.resolve(); }
  state = 'running';
  currentTime = 0;
  destination = {} as AudioDestinationNode;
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

/** 声音场景：版本就绪、sound 标签激活、单卡自动选中（folders.sound = 卡根）。 */
function seedSound(methods: string[] = SND_METHODS): BuilderBridge {
  appStore.setState(() => ({
    ...initialAppState(),
    booted: true,
    vstat: { state: 'ready', sel: { kind: 'builtin', name: '' }, methods },
    vers: VER,
  } as Partial<AppState>));
  targetStore.setState(() => ({ ...initialTargetState(), page: 'sound' }));
  setLang('zh');
  setMethods(methods);
  applyInitial({ drives: [DRIVE], outputs: { patch: '', loader: '', lut: '', sound: '', np3: '' }, source: '' });
  const bridge = baseBridge();
  setBridgeForTesting(bridge);
  return bridge;
}

afterEach(() => {
  cleanup();
  setBridgeForTesting(null);
  setMethods([]);
  setLang('zh');
  appStore.setState(() => initialAppState());
  targetStore.setState(() => initialTargetState());
});

function exampleReply(): { ok: true; name: string; data_b64: string } {
  return { ok: true, name: 'Click.wav', data_b64: window.btoa('RIFFfake') };
}

test('示例按钮载入后显示 snd_loaded 文案并启用导出', async () => {
  const bridge = seedSound();
  bridge.call = vi.fn(async () => exampleReply());
  render(<ShutterSoundPage bridge={bridge} />);
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy());
  expect((screen.getByRole('button', { name: '导出快门声音' }) as HTMLButtonElement).disabled).toBe(false);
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
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '导出快门声音' }));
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
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy());
  fireEvent.click(screen.getByRole('button', { name: '导出快门声音' }));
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
  fireEvent.click(screen.getByRole('button', { name: '1' }));
  await waitFor(() => expect(screen.getByText('Click.wav · 1.00 s')).toBeTruthy());
  expect((screen.getByRole('button', { name: '导出快门声音' }) as HTMLButtonElement).disabled).toBe(true);
});
