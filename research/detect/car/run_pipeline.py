# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""All-in-one sequential pipeline runner + live Web Dashboard for Z30 car distillation.

Runs the 3 stages in order:
  1. distill_label.py  (Teacher FasterRCNN-ResNet50-FPN-v2 soft pseudo-labeling)
  2. train.py          (Z30TinyDet 160x112 grayscale distillation training)
  3. export_int8.py    (BN folding, INT8 verification, car_int8.bin export)

Simultaneously hosts a live Web Dashboard (default http://127.0.0.1:8765) showing:
  - 3-stage pipeline progress, throughput, and ETA
  - Live Loss & AP@0.5 / Recall / Precision / NegFPR curves (inline SVG, offline-ready)
  - FP32 vs INT8 quantization comparison
  - Live Validation Prediction gallery (red=GT, green=pred) & Teacher Distillation samples
  - Live terminal log tail

Usage:
  python research/detect/car/run_pipeline.py
  python research/detect/car/run_pipeline.py --epochs 80 --batch 64 --port 8765
  python research/detect/car/run_pipeline.py --skip-distill
  python research/detect/car/run_pipeline.py --dashboard-only
"""
import argparse
import collections
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Z30 Car Distillation Dashboard</title>
<style>
  :root {
    --bg: #0b0f17; --card: #131a26; --border: #233044; --text: #e6edf7;
    --muted: #8b9bb4; --accent: #38bdf8; --green: #34d399; --amber: #fbbf24; --red: #f87171;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.45; }
  header { padding: 16px 24px; border-bottom: 1px solid var(--border); display: flex;
           justify-content: space-between; align-items: center; background: #0f1520; }
  header h1 { margin: 0; font-size: 18px; font-weight: 600; letter-spacing: .2px; }
  .badge { padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600;
           background: #1e293b; color: var(--accent); border: 1px solid var(--border); }
  .badge.done { color: var(--green); border-color: #14532d; background: #052e16; }
  .badge.error { color: var(--red); border-color: #7f1d1d; background: #450a0a; }
  .live-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: var(--green);
              margin-right: 6px; animation: pulse 1.2s infinite; vertical-align: middle; }
  @keyframes pulse { 0%,100% { opacity: 1; } 50% { opacity: .25; } }
  .subbar-bg { height: 5px; background: #1e293b; border-radius: 3px; overflow: hidden; margin-top: 6px; }
  .subbar-fill { height: 100%; background: var(--amber); transition: width .35s; }
  main { max-width: 1440px; margin: 0 auto; padding: 20px 24px 40px; display: grid; gap: 16px; }
  .stages { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .stage-title { display: flex; justify-content: space-between; font-size: 13px; font-weight: 600; margin-bottom: 8px; }
  .bar-bg { height: 8px; background: #1f2937; border-radius: 4px; overflow: hidden; margin: 6px 0 8px; }
  .bar-fill { height: 100%; background: linear-gradient(90deg, #0284c7, #38bdf8); transition: width .35s; }
  .bar-fill.done { background: linear-gradient(90deg, #059669, #34d399); }
  .meta { font-size: 12px; color: var(--muted); }
  .kpis { display: grid; grid-template-columns: repeat(6, 1fr); gap: 12px; }
  .kpi .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: .5px; }
  .kpi .val { font-size: 22px; font-weight: 700; margin-top: 4px; }
  .charts { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
  .chart-title { font-size: 13px; font-weight: 600; margin-bottom: 8px; display: flex; justify-content: space-between; }
  .legend { display: flex; gap: 12px; font-size: 11px; color: var(--muted); }
  .legend span::before { content: ""; display: inline-block; width: 9px; height: 9px; border-radius: 2px;
                         margin-right: 4px; vertical-align: middle; background: currentColor; }
  svg.plot { width: 100%; height: 220px; display: block; background: #0d131d; border-radius: 6px; }
  .gallery-hdr { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
  .tabs { display: flex; gap: 8px; }
  .tab { padding: 5px 12px; border-radius: 6px; border: 1px solid var(--border); background: #0f1520;
         color: var(--muted); cursor: pointer; font-size: 12px; }
  .tab.active { background: #1e293b; color: var(--text); border-color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 10px; }
  .grid img { width: 100%; border-radius: 6px; border: 1px solid var(--border); display: block; background: #000; }
  pre.logs { margin: 0; max-height: 240px; overflow: auto; background: #090d14; padding: 12px;
             border-radius: 6px; border: 1px solid var(--border); font-size: 11.5px; color: #cbd5e1;
             font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; }
  @media (max-width: 960px) { .stages, .charts { grid-template-columns: 1fr; } .kpis { grid-template-columns: repeat(3, 1fr); } }
</style>
</head>
<body>
<header>
  <h1>Nikon Z30 汽车检测蒸馏训练面板</h1>
  <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
    <span id="gpuInfo" class="badge" style="color:var(--green)">GPU: ...</span>
    <span id="runInfo" class="meta"></span>
    <span id="statusBadge" class="badge">Connecting...</span>
  </div>
</header>
<main>
  <section class="stages">
    <div class="card">
      <div class="stage-title"><span>1. Teacher 离线打标</span><span id="s1Pct">0%</span></div>
      <div class="bar-bg"><div id="s1Bar" class="bar-fill" style="width:0%"></div></div>
      <div id="s1Meta" class="meta">等待开始...</div>
    </div>
    <div class="card">
      <div class="stage-title"><span>2. Z30TinyDet 蒸馏训练</span><span id="s2Pct">0%</span></div>
      <div class="bar-bg"><div id="s2Bar" class="bar-fill" style="width:0%"></div></div>
      <div id="s2Meta" class="meta">等待开始...</div>
      <div class="subbar-bg"><div id="s2SubBar" class="subbar-fill" style="width:0%"></div></div>
      <div id="s2SubMeta" class="meta" style="margin-top:4px;">本轮 step 进度: -</div>
    </div>
    <div class="card">
      <div class="stage-title"><span>3. INT8 量化与导出</span><span id="s3Pct">0%</span></div>
      <div class="bar-bg"><div id="s3Bar" class="bar-fill" style="width:0%"></div></div>
      <div id="s3Meta" class="meta">等待开始...</div>
    </div>
  </section>

  <section class="kpis">
    <div class="card kpi"><div class="lbl">当前轮次 Epoch</div><div id="kEpoch" class="val">-</div></div>
    <div class="card kpi"><div class="lbl">最佳 AP@0.5</div><div id="kBestAp" class="val" style="color:var(--green)">-</div></div>
    <div class="card kpi"><div class="lbl">当前 Loss</div><div id="kLoss" class="val">-</div></div>
    <div class="card kpi"><div class="lbl">Recall / Prec</div><div id="kPR" class="val">-</div></div>
    <div class="card kpi"><div class="lbl">负样本误检率 FPR</div><div id="kFpr" class="val" style="color:var(--amber)">-</div></div>
    <div class="card kpi"><div class="lbl">INT8 体积 / 算力</div><div id="kSize" class="val" style="color:var(--accent)">-</div></div>
  </section>

  <section class="charts">
    <div class="card">
      <div class="chart-title">
        <span>训练损失 (Loss)</span>
        <div class="legend">
          <span style="color:#38bdf8">Total</span>
          <span style="color:#fbbf24">Obj</span>
          <span style="color:#f87171">Box</span>
        </div>
      </div>
      <svg id="lossSvg" class="plot" viewBox="0 0 560 220"></svg>
    </div>
    <div class="card">
      <div class="chart-title">
        <span>验证指标 (Val Metrics)</span>
        <div class="legend">
          <span style="color:#34d399">AP@0.5</span>
          <span style="color:#38bdf8">Recall</span>
          <span style="color:#a78bfa">Prec</span>
          <span style="color:#f87171">NegFPR</span>
        </div>
      </div>
      <svg id="metricSvg" class="plot" viewBox="0 0 560 220"></svg>
    </div>
  </section>

  <section class="card">
    <div class="gallery-hdr">
      <div class="tabs">
        <button id="tabLive" class="tab active" onclick="setTab('live', true)"><span class="live-dot"></span>实时训练样本 (Live Batch)</button>
        <button id="tabVal" class="tab" onclick="setTab('val', true)">验证集预测 (每轮轮换)</button>
        <button id="tabTeacher" class="tab" onclick="setTab('teacher', true)">Teacher 实时打标流</button>
      </div>
      <span id="galleryMeta" class="meta"></span>
    </div>
    <div id="gallery" class="grid"></div>
  </section>

  <section class="card">
    <div class="chart-title"><span>实时终端日志</span><span id="logMeta" class="meta"></span></div>
    <pre id="logs" class="logs"></pre>
  </section>
</main>
<script>
let activeTab = 'live';
let userPinnedTab = false;
let lastGalleryKey = '';

function setTab(t, manual) {
  if (manual) userPinnedTab = true;
  activeTab = t;
  document.getElementById('tabLive').classList.toggle('active', t === 'live');
  document.getElementById('tabVal').classList.toggle('active', t === 'val');
  document.getElementById('tabTeacher').classList.toggle('active', t === 'teacher');
  lastGalleryKey = '';
  if (manual) poll();
}

function drawPlot(svgId, history, series, fixedMax) {
  const svg = document.getElementById(svgId);
  const W = 560, H = 220, padL = 42, padR = 14, padT = 14, padB = 26;
  const pw = W - padL - padR, ph = H - padT - padB;
  if (!history || history.length === 0) {
    svg.innerHTML = `<text x="${W/2}" y="${H/2}" fill="#64748b" font-size="13" text-anchor="middle">等待第 1 个 Epoch 完成...</text>`;
    return;
  }
  let maxY = fixedMax || 0.1;
  if (!fixedMax) {
    for (const h of history) for (const s of series) maxY = Math.max(maxY, h[s.key] || 0);
    maxY *= 1.1;
  }
  let html = '';
  for (let i = 0; i <= 4; i++) {
    const y = padT + ph * (i / 4);
    const val = (maxY * (1 - i / 4)).toFixed(2);
    html += `<line x1="${padL}" y1="${y}" x2="${W-padR}" y2="${y}" stroke="#1e293b" stroke-width="1"/>`;
    html += `<text x="${padL-6}" y="${y+4}" fill="#64748b" font-size="10" text-anchor="end">${val}</text>`;
  }
  const n = history.length;
  for (const s of series) {
    const pts = history.map((h, i) => {
      const x = padL + (n === 1 ? pw / 2 : pw * i / (n - 1));
      const y = padT + ph * (1 - Math.min(1, Math.max(0, (h[s.key] || 0) / maxY)));
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    html += `<polyline fill="none" stroke="${s.color}" stroke-width="2" points="${pts}"/>`;
    const last = history[n - 1];
    const lx = padL + (n === 1 ? pw / 2 : pw);
    const ly = padT + ph * (1 - Math.min(1, Math.max(0, (last[s.key] || 0) / maxY)));
    html += `<circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="3.5" fill="${s.color}"/>`;
  }
  html += `<text x="${padL}" y="${H-6}" fill="#64748b" font-size="10">Ep 1</text>`;
  html += `<text x="${W-padR}" y="${H-6}" fill="#64748b" font-size="10" text-anchor="end">Ep ${history[n-1].epoch}</text>`;
  svg.innerHTML = html;
}

async function poll() {
  try {
    const r = await fetch('/api/status?_=' + Date.now());
    const d = await r.json();
    const badge = document.getElementById('statusBadge');
    badge.textContent = d.pipeline_state;
    badge.className = 'badge' + (d.pipeline_state === 'DONE' ? ' done' : (d.pipeline_state === 'ERROR' ? ' error' : ''));
    document.getElementById('runInfo').textContent = `${d.run_dir} · 运行 ${Math.round(d.elapsed_s)}s`;
    if (d.gpu) {
      document.getElementById('gpuInfo').textContent = `GPU ${d.gpu.util}% · VRAM ${d.gpu.mem_used}/${d.gpu.mem_total} MB · ${d.gpu.temp}°C`;
    }
    if (!userPinnedTab) {
      if (d.pipeline_state.includes('DISTILL') && activeTab !== 'teacher') setTab('teacher', false);
      else if (d.pipeline_state.includes('TRAIN') && activeTab !== 'live') setTab('live', false);
      else if (d.pipeline_state === 'DONE' && activeTab !== 'val') setTab('val', false);
    }

    // Stage 1
    const s1 = d.distill;
    if (s1) {
      const p = s1.total ? Math.min(100, 100 * s1.done / s1.total) : 0;
      document.getElementById('s1Pct').textContent = p.toFixed(1) + '%';
      const b1 = document.getElementById('s1Bar');
      b1.style.width = p + '%'; b1.classList.toggle('done', !!s1.finished);
      const rem = (s1.new_total || s1.total) - (s1.new_done || s1.done);
      const eta = s1.rate_ips > 0 && !s1.finished ? ` · ETA ${Math.round(rem / s1.rate_ips)}s` : '';
      document.getElementById('s1Meta').textContent =
        `${s1.done}/${s1.total} 图 · ${s1.pos_imgs} 车图 (${s1.pos_boxes} 软框, ${s1.ign_boxes} ignore) · ${s1.rate_ips} img/s${eta}`;
    } else if (d.skipped_distill) {
      document.getElementById('s1Pct').textContent = '跳过';
      document.getElementById('s1Bar').style.width = '100%';
      document.getElementById('s1Bar').classList.add('done');
      document.getElementById('s1Meta').textContent = '已跳过 (--skip-distill)';
    }

    // Stage 2
    const s2 = d.train;
    if (s2) {
      const frac = ((s2.epoch - 1) + (s2.step / Math.max(s2.steps_per_epoch, 1))) / Math.max(s2.epochs, 1);
      const p = Math.min(100, 100 * (s2.finished ? 1 : frac));
      document.getElementById('s2Pct').textContent = p.toFixed(1) + '%';
      const b2 = document.getElementById('s2Bar');
      b2.style.width = p + '%'; b2.classList.toggle('done', !!s2.finished);
      document.getElementById('s2Meta').textContent =
        `Epoch ${s2.epoch}/${s2.epochs} · ${s2.manifest} (${s2.train_imgs} 训练 / ${s2.val_imgs} 验证)`;
      const stepPct = Math.min(100, 100 * s2.step / Math.max(s2.steps_per_epoch, 1));
      document.getElementById('s2SubBar').style.width = stepPct + '%';
      document.getElementById('s2SubMeta').textContent =
        `Step ${s2.step}/${s2.steps_per_epoch} (${stepPct.toFixed(0)}%) · ${s2.rate_ips || 0} img/s · 本轮 ETA ${s2.ep_eta_s || 0}s · LR ${(s2.lr || 0).toExponential(1)}`;

      document.getElementById('kEpoch').textContent = `${s2.epoch}/${s2.epochs}`;
      document.getElementById('kBestAp').textContent = (s2.best_ap50 * 100).toFixed(1) + '%';
      document.getElementById('kLoss').textContent = s2.loss.toFixed(3);
      const last = (s2.history && s2.history.length) ? s2.history[s2.history.length - 1] : null;
      document.getElementById('kPR').textContent = last ? `${(last.rec*100).toFixed(0)}% / ${(last.prec*100).toFixed(0)}%` : '-';
      document.getElementById('kFpr').textContent = last ? (last.neg_fpr * 100).toFixed(1) + '%' : '-';
      document.getElementById('kSize').textContent = `${(s2.params / 1024).toFixed(1)}KB · ${s2.macs_m}M`;

      drawPlot('lossSvg', s2.history, [
        {key: 'loss', color: '#38bdf8'}, {key: 'obj_loss', color: '#fbbf24'}, {key: 'box_loss', color: '#f87171'}
      ]);
      drawPlot('metricSvg', s2.history, [
        {key: 'ap50', color: '#34d399'}, {key: 'rec', color: '#38bdf8'},
        {key: 'prec', color: '#a78bfa'}, {key: 'neg_fpr', color: '#f87171'}
      ], 1.0);
    }

    // Stage 3
    const s3 = d.export;
    if (s3 && s3.finished) {
      document.getElementById('s3Pct').textContent = '100%';
      const b3 = document.getElementById('s3Bar');
      b3.style.width = '100%'; b3.classList.add('done');
      document.getElementById('s3Meta').textContent =
        `FP32 AP=${(s3.fp32.ap50*100).toFixed(1)}% → INT8 AP=${(s3.int8.ap50*100).toFixed(1)}% · ${(s3.bin_bytes/1024).toFixed(1)} KB`;
    }

    // Gallery (live rolling streams)
    const imgs = activeTab === 'live' ? d.live_previews : (activeTab === 'val' ? d.val_previews : d.teacher_previews);
    const ver = activeTab === 'live' ? ((s2 && s2.live_ver) || 0)
              : (activeTab === 'val' ? ((s2 && s2.val_ver) || 0) : ((s1 && s1.preview_ver) || 0));
    const gKey = activeTab + ':' + imgs.join(',') + ':' + ver;
    if (gKey !== lastGalleryKey) {
      lastGalleryKey = gKey;
      const g = document.getElementById('gallery');
      document.getElementById('galleryMeta').textContent = `${imgs.length} 张实时滚动样本 (刷新 #${ver})`;
      if (imgs.length === 0) {
        g.innerHTML = '<div class="meta">暂无实时样本，进入该阶段后每 1~2 秒自动滚动刷新...</div>';
      } else {
        g.innerHTML = imgs.map(name => `<img src="/img/${activeTab}/${encodeURIComponent(name)}?v=${ver}" alt="${name}"/>`).join('');
      }
    }

    // Logs
    const pre = document.getElementById('logs');
    const atBottom = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
    pre.textContent = d.logs.join('\n');
    document.getElementById('logMeta').textContent = `最近 ${d.logs.length} 行`;
    if (atBottom) pre.scrollTop = pre.scrollHeight;
  } catch (e) {}
}

poll();
setInterval(poll, 1500);
</script>
</body>
</html>
"""


class PipelineState:
    def __init__(self, out_dir: Path, skipped_distill: bool):
        self.out_dir = out_dir
        self.skipped_distill = skipped_distill
        self.t0 = time.time()
        self.state = 'STARTING'
        self.logs = collections.deque(maxlen=250)
        self.lock = threading.Lock()

    def log(self, line: str):
        with self.lock:
            self.logs.append(line.rstrip('\r\n'))

    def _read_json(self, name: str):
        p = self.out_dir / name
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            return None

    def _list_pngs(self, sub: str) -> list[str]:
        d = self.out_dir / sub
        if not d.exists():
            return []
        return sorted(p.name for p in d.glob('*.png') if not p.name.endswith('.tmp.png'))

    def _gpu_stats(self):
        now = time.time()
        if hasattr(self, '_gpu_ts') and now - self._gpu_ts < 2.0:
            return self._gpu_cache
        self._gpu_ts = now
        try:
            out = subprocess.check_output(
                ['nvidia-smi', '--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu',
                 '--format=csv,noheader,nounits'],
                timeout=1.5, text=True, stderr=subprocess.DEVNULL,
            ).strip().splitlines()[0]
            util, mu, mt, temp = [x.strip() for x in out.split(',')]
            self._gpu_cache = dict(util=util, mem_used=mu, mem_total=mt, temp=temp)
        except Exception:
            self._gpu_cache = None
        return self._gpu_cache

    def snapshot(self) -> dict:
        with self.lock:
            logs = list(self.logs)
            st = self.state
        return dict(
            pipeline_state=st,
            run_dir=str(self.out_dir),
            elapsed_s=round(time.time() - self.t0, 1),
            skipped_distill=self.skipped_distill,
            gpu=self._gpu_stats(),
            distill=self._read_json('distill_status.json'),
            train=self._read_json('train_status.json'),
            export=self._read_json('export_status.json'),
            live_previews=self._list_pngs('live_train'),
            val_previews=self._list_pngs('val_preview'),
            teacher_previews=self._list_pngs('teacher_preview'),
            logs=logs,
        )


def start_dashboard(state: PipelineState, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # keep terminal clean

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path in ('/', '/index.html'):
                body = DASHBOARD_HTML.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path == '/api/status':
                body = json.dumps(state.snapshot(), ensure_ascii=False).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif parsed.path.startswith(('/img/live/', '/img/val/', '/img/teacher/')):
                parts = parsed.path.split('/')
                sub = {'live': 'live_train', 'val': 'val_preview', 'teacher': 'teacher_preview'}[parts[2]]
                fname = Path(parts[3]).name
                fpath = state.out_dir / sub / fname
                if fpath.exists() and fpath.suffix.lower() == '.png':
                    data = fpath.read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/png')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(404)
            else:
                self.send_error(404)

    srv = ThreadingHTTPServer((host, port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


def run_step(title: str, cmd: list[str], state: PipelineState) -> int:
    banner = f'=== [{title}] {" ".join(cmd)} ==='
    print(banner, flush=True)
    state.log(banner)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding='utf-8', errors='replace', bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        state.log(line)
    return proc.wait()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--data-dir', type=Path, default=HERE / 'data')
    ap.add_argument('--out-dir', type=Path, default=HERE / 'runs' / 'car_v1')
    ap.add_argument('--epochs', type=int, default=80)
    ap.add_argument('--batch', type=int, default=64)
    ap.add_argument('--distill-batch', type=int, default=8)
    ap.add_argument('--width', type=float, default=1.0)
    ap.add_argument('--v2', action='store_true', help='Train Z30TinyDetV2 (192x128 dual-scale + Mosaic, <=80KB INT8)')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--skip-distill', action='store_true')
    ap.add_argument('--skip-train', action='store_true')
    ap.add_argument('--resume', type=Path, default=None, help='Resume training from a checkpoint (e.g. last.pt)')
    ap.add_argument('--dashboard-only', action='store_true')
    ap.add_argument('--exit-on-done', action='store_true', help='Exit immediately after stage 3 finishes')
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    state = PipelineState(args.out_dir, skipped_distill=args.skip_distill)
    srv = start_dashboard(state, args.host, args.port)
    print(f'\n>>> Web Dashboard 已启动: http://{args.host}:{args.port}/ <<<\n', flush=True)

    py = sys.executable
    try:
        if args.dashboard_only:
            state.state = 'VIEW ONLY'
        else:
            if not args.skip_distill:
                state.state = 'STAGE 1/3: DISTILLING'
                rc = run_step('Stage 1: Teacher Distillation', [
                    py, str(HERE / 'distill_label.py'),
                    '--data-dir', str(args.data_dir),
                    '--batch', str(args.distill_batch),
                    '--status-file', str(args.out_dir / 'distill_status.json'),
                    '--preview-dir', str(args.out_dir / 'teacher_preview'),
                ], state)
                if rc != 0:
                    state.state = 'ERROR'
                    raise SystemExit(rc)

            if not args.skip_train:
                state.state = 'STAGE 2/3: TRAINING'
                train_cmd = [
                    py, str(HERE / 'train.py'),
                    '--data-dir', str(args.data_dir),
                    '--out-dir', str(args.out_dir),
                    '--epochs', str(args.epochs),
                    '--batch', str(args.batch),
                    '--width', str(args.width),
                    '--status-file', str(args.out_dir / 'train_status.json'),
                ]
                if args.v2:
                    train_cmd += ['--v2']
                if args.resume is not None:
                    train_cmd += ['--resume', str(args.resume)]
                rc = run_step('Stage 2: Z30TinyDet Training', train_cmd, state)
                if rc != 0:
                    state.state = 'ERROR'
                    raise SystemExit(rc)

            state.state = 'STAGE 3/3: EXPORT INT8'
            rc = run_step('Stage 3: INT8 Quantize & Export', [
                py, str(HERE / 'export_int8.py'),
                '--ckpt', str(args.out_dir / 'best.pt'),
                '--data-dir', str(args.data_dir),
                '--status-file', str(args.out_dir / 'export_status.json'),
            ], state)
            if rc != 0:
                state.state = 'ERROR'
                raise SystemExit(rc)

            state.state = 'DONE'
            print(f'\n>>> 全部 3 个阶段完成！Dashboard 仍在运行: http://{args.host}:{args.port}/ (按 Ctrl+C 退出) <<<',
                  flush=True)

        if not args.exit_on_done:
            while True:
                time.sleep(1.0)
    except KeyboardInterrupt:
        print('\nStopping dashboard server.')
    finally:
        srv.shutdown()


if __name__ == '__main__':
    main()
