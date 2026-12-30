# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Active-learning error miner + local Web relabeling UI for Z30TinyDet.

1. Mines suspicious images from a manifest using your trained checkpoint:
   - "missed": model predicts high-confidence car (>= 0.65) where manifest has no box
               (either a genuinely missed car, or a hard negative to confirm!)
   - "wrong":  manifest has a visible car box (>= 20px) that the model strongly rejects
               (either a Teacher false label, or a hard car!)
2. Launches a fast keyboard-driven HTML5 Canvas review UI (http://127.0.0.1:8766/):
   - Red dashed = current manifest boxes (click inside to delete)
   - Green solid = model predictions (press A to accept all, or click to accept)
   - Drag mouse = draw a new car box
   - Keys: A=accept model boxes, C=clear all (hard negative), K=keep original,
           Enter/Space=save & next, Z=undo, Left/Right=navigate
3. Click "Export Cleaned Manifest" (or run --export) to merge all human-verified fixes
   into data/distill_train_cleaned.jsonl for clean fine-tuning!

Usage:
  # Mine top 300 suspicious images and open the review UI immediately:
  python research/detect/car/mine_and_review.py --ckpt research/detect/car/runs/car_v2_focus_w12/best.pt

  # Re-open an existing review queue without re-mining:
  python research/detect/car/mine_and_review.py --ckpt research/detect/car/runs/car_v2_focus_w12/best.pt --skip-mine
"""
import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import numpy as np
import torch
from PIL import Image
from torch.utils.data import DataLoader
from tqdm import tqdm

from dataset import CarDataset, collate_fn, load_manifest
from model import IN_H, IN_W, STRIDE, Z30TinyDet, Z30TinyDetV2, decode_predictions_multi
from train import box_iou_np

HERE = Path(__file__).resolve().parent

REVIEW_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>Z30 数据清洗与人工复标工具</title>
<style>
  :root { --bg:#0b0f17; --card:#131a26; --border:#243247; --text:#e6edf7; --muted:#8b9bb4; --green:#34d399; --red:#f87171; --accent:#38bdf8; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); }
  header { padding:12px 20px; background:#0f1520; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; gap:12px; }
  header h1 { margin:0; font-size:16px; }
  .pill { padding:4px 10px; border-radius:999px; font-size:12px; background:#1e293b; border:1px solid var(--border); color:var(--accent); }
  main { max-width:1280px; margin:0 auto; padding:16px 20px; display:grid; grid-template-columns:1fr 310px; gap:16px; }
  .stage { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:12px; display:flex; flex-direction:column; align-items:center; }
  canvas { max-width:100%; max-height:72vh; border-radius:6px; cursor:crosshair; background:#000; }
  .panel { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px; display:flex; flex-direction:column; gap:12px; }
  .btn { padding:9px 12px; border-radius:7px; border:1px solid var(--border); background:#1a2436; color:var(--text); cursor:pointer; font-size:13px; font-weight:600; text-align:left; }
  .btn:hover { border-color:var(--accent); }
  .btn.primary { background:#0284c7; border-color:#38bdf8; color:#fff; }
  .btn.green { background:#065f46; border-color:#34d399; color:#ecfdf5; }
  .btn.danger { background:#7f1d1d; border-color:#f87171; color:#fef2f2; }
  .meta { font-size:12px; color:var(--muted); line-height:1.5; }
  .kbd { display:inline-block; padding:1px 6px; border-radius:4px; background:#0b0f17; border:1px solid #334155; font-size:11px; margin-right:6px; color:#cbd5e1; }
  .legend { display:flex; gap:14px; font-size:12px; margin-top:8px; color:var(--muted); }
  .row { display:flex; gap:8px; }
  .row .btn { flex:1; text-align:center; }
  #toast { font-size:12px; color:var(--green); min-height:18px; }
</style>
</head>
<body>
<header>
  <h1>Z30 错标 / 漏标人工复标工具</h1>
  <div style="display:flex;gap:10px;align-items:center;">
    <span id="prog" class="pill">0 / 0</span>
    <span id="reviewedCount" class="pill" style="color:var(--green)">已复标: 0</span>
    <button class="btn green" style="padding:5px 12px;" onclick="exportCleaned()">导出清洗后训练集</button>
  </div>
</header>
<main>
  <div class="stage">
    <canvas id="cv"></canvas>
    <div class="legend">
      <span style="color:#f87171">■ 红色虚线：原标签 (右键或点×删除)</span>
      <span style="color:#34d399">■ 绿色实线：模型预测 (按 A 采纳)</span>
      <span style="color:#38bdf8">■ 蓝色实线：当前待保存标注 (左键拖拽画框)</span>
    </div>
  </div>
  <div class="panel">
    <div id="itemInfo" class="meta">加载中...</div>
    <button class="btn green" onclick="acceptPreds()"><span class="kbd">A</span>采纳模型绿框 (修漏标)</button>
    <button class="btn" onclick="keepOrig()"><span class="kbd">K</span>保留原红框 (原标注没错)</button>
    <button class="btn danger" onclick="clearBoxes()"><span class="kbd">C</span>清空全部框 (确认纯负样本)</button>
    <button class="btn" onclick="undoBox()"><span class="kbd">Z</span>撤销上一个框</button>
    <button class="btn primary" onclick="saveAndNext()"><span class="kbd">Enter / Space</span>保存并下一张</button>
    <div class="row">
      <button class="btn" onclick="nav(-1)">← 上一张</button>
      <button class="btn" onclick="nav(1)">下一张 →</button>
    </div>
    <div id="toast"></div>
    <div class="meta">
      <b>操作提示：</b><br/>
      • 鼠标左键拖拽：画新的汽车框<br/>
      • 鼠标右键点某个蓝框内：删除该框<br/>
      • 建议快速过 100~300 张最可疑图，点右上角「导出清洗后训练集」即可微调！
    </div>
  </div>
</main>
<script>
let queue = [];
let idx = 0;
let curBoxes = [];      // editable [x1,y1,x2,y2] in original image coords
let imgObj = new Image();
let scale = 1.0;
let drawing = false, sx = 0, sy = 0, cx = 0, cy = 0;

const cv = document.getElementById('cv');
const ctx = cv.getContext('2d');

async function init() {
  const r = await fetch('/api/queue');
  const d = await r.json();
  queue = d.items;
  updateStats();
  if (queue.length === 0) {
    document.getElementById('itemInfo').textContent = '没有可疑样本。';
    return;
  }
  const firstUnrev = queue.findIndex(x => !x.reviewed);
  loadItem(firstUnrev >= 0 ? firstUnrev : 0);
}

function updateStats() {
  const rev = queue.filter(x => x.reviewed).length;
  document.getElementById('prog').textContent = `${idx + 1} / ${queue.length}`;
  document.getElementById('reviewedCount').textContent = `已复标: ${rev}`;
}

function loadItem(i) {
  if (!queue.length) return;
  idx = Math.max(0, Math.min(queue.length - 1, i));
  const it = queue[idx];
  curBoxes = (it.edited_boxes || it.orig_boxes).map(b => [b[0], b[1], b[2], b[3]]);
  updateStats();
  document.getElementById('itemInfo').innerHTML =
    `<b>类型：</b>${it.reason === 'missed' ? '<span style="color:#34d399">疑似漏标 / 困难负样本</span>' : '<span style="color:#f87171">疑似错标 / 难例</span>'}<br/>` +
    `<b>可疑度：</b>${it.suspicion.toFixed(2)} · <b>原框：</b>${it.orig_boxes.length} · <b>模型预测：</b>${it.pred_boxes.length}<br/>` +
    `<b>状态：</b>${it.reviewed ? '<span style="color:#34d399">已保存</span>' : '待复标'}<br/>` +
    `<span style="word-break:break-all;font-size:11px;">${it.path}</span>`;
  imgObj = new Image();
  imgObj.onload = () => {
    const maxW = 900, maxH = 620;
    scale = Math.min(maxW / imgObj.width, maxH / imgObj.height, 2.0);
    cv.width = Math.round(imgObj.width * scale);
    cv.height = Math.round(imgObj.height * scale);
    redraw();
  };
  imgObj.src = '/api/image?path=' + encodeURIComponent(it.path);
}

function redraw() {
  if (!imgObj.complete || !queue.length) return;
  const it = queue[idx];
  ctx.clearRect(0, 0, cv.width, cv.height);
  ctx.drawImage(imgObj, 0, 0, cv.width, cv.height);

  // Original boxes (red dashed)
  ctx.save();
  ctx.strokeStyle = '#f87171';
  ctx.lineWidth = 1.5;
  ctx.setLineDash([5, 4]);
  for (const b of it.orig_boxes) {
    ctx.strokeRect(b[0]*scale, b[1]*scale, (b[2]-b[0])*scale, (b[3]-b[1])*scale);
  }
  ctx.restore();

  // Model predicted boxes (green)
  ctx.save();
  ctx.strokeStyle = '#34d399';
  ctx.fillStyle = '#34d399';
  ctx.lineWidth = 2;
  ctx.font = '12px monospace';
  for (const b of it.pred_boxes) {
    ctx.strokeRect(b[0]*scale, b[1]*scale, (b[2]-b[0])*scale, (b[3]-b[1])*scale);
    ctx.fillText((b[4]||0).toFixed(2), b[0]*scale + 3, Math.max(12, b[1]*scale - 3));
  }
  ctx.restore();

  // Current edited boxes to save (bright cyan)
  ctx.save();
  ctx.strokeStyle = '#38bdf8';
  ctx.lineWidth = 2.5;
  for (const b of curBoxes) {
    ctx.strokeRect(b[0]*scale, b[1]*scale, (b[2]-b[0])*scale, (b[3]-b[1])*scale);
  }
  if (drawing) {
    ctx.strokeStyle = '#fbbf24';
    ctx.strokeRect(Math.min(sx, cx), Math.min(sy, cy), Math.abs(cx - sx), Math.abs(cy - sy));
  }
  ctx.restore();
}

function canvasPos(e) {
  const r = cv.getBoundingClientRect();
  return [(e.clientX - r.left) * (cv.width / r.width), (e.clientY - r.top) * (cv.height / r.height)];
}

cv.addEventListener('mousedown', e => {
  const [x, y] = canvasPos(e);
  if (e.button === 2) {
    const ox = x / scale, oy = y / scale;
    for (let i = curBoxes.length - 1; i >= 0; i--) {
      const b = curBoxes[i];
      if (ox >= b[0] && ox <= b[2] && oy >= b[1] && oy <= b[3]) {
        curBoxes.splice(i, 1);
        redraw();
        return;
      }
    }
    return;
  }
  drawing = true; sx = cx = x; sy = cy = y;
});
cv.addEventListener('mousemove', e => { if (!drawing) return; [cx, cy] = canvasPos(e); redraw(); });
cv.addEventListener('mouseup', e => {
  if (!drawing) return;
  drawing = false;
  const x1 = Math.min(sx, cx) / scale, y1 = Math.min(sy, cy) / scale;
  const x2 = Math.max(sx, cx) / scale, y2 = Math.max(sy, cy) / scale;
  if (x2 - x1 >= 6 && y2 - y1 >= 6) {
    curBoxes.push([Math.round(x1*10)/10, Math.round(y1*10)/10, Math.round(x2*10)/10, Math.round(y2*10)/10]);
  }
  redraw();
});
cv.addEventListener('contextmenu', e => e.preventDefault());

function acceptPreds() { curBoxes = queue[idx].pred_boxes.map(b => [b[0], b[1], b[2], b[3]]); redraw(); }
function keepOrig() { curBoxes = queue[idx].orig_boxes.map(b => [b[0], b[1], b[2], b[3]]); redraw(); }
function clearBoxes() { curBoxes = []; redraw(); }
function undoBox() { curBoxes.pop(); redraw(); }
function nav(d) { loadItem(idx + d); }

async function saveAndNext() {
  const it = queue[idx];
  it.edited_boxes = curBoxes.map(b => [b[0], b[1], b[2], b[3], 1.0]);
  it.reviewed = true;
  await fetch('/api/save', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({path: it.path, boxes: it.edited_boxes}),
  });
  document.getElementById('toast').textContent = `已保存 (${curBoxes.length} 框)`;
  updateStats();
  if (idx + 1 < queue.length) loadItem(idx + 1);
}

async function exportCleaned() {
  const r = await fetch('/api/export', {method: 'POST'});
  const d = await r.json();
  document.getElementById('toast').textContent = `已导出 ${d.out} (更新了 ${d.updated} 张人工复标图)`;
}

window.addEventListener('keydown', e => {
  if (e.key === 'a' || e.key === 'A') acceptPreds();
  else if (e.key === 'k' || e.key === 'K') keepOrig();
  else if (e.key === 'c' || e.key === 'C') clearBoxes();
  else if (e.key === 'z' || e.key === 'Z') undoBox();
  else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); saveAndNext(); }
  else if (e.key === 'ArrowRight') nav(1);
  else if (e.key === 'ArrowLeft') nav(-1);
});

init();
</script>
</body>
</html>
"""


def _unletterbox(boxes, ow: int, oh: int, in_w: int, in_h: int):
    scale = min(in_w / ow, in_h / oh)
    nw, nh = max(1, int(round(ow * scale))), max(1, int(round(oh * scale)))
    dx, dy = (in_w - nw) // 2, (in_h - nh) // 2
    out = []
    for b in boxes:
        x1 = max(0.0, min(float(ow), (b[0] - dx) / scale))
        y1 = max(0.0, min(float(oh), (b[1] - dy) / scale))
        x2 = max(0.0, min(float(ow), (b[2] - dx) / scale))
        y2 = max(0.0, min(float(oh), (b[3] - dy) / scale))
        if x2 - x1 >= 4 and y2 - y1 >= 4:
            out.append([round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1), round(float(b[4]), 3)])
    return out


@torch.no_grad()
def mine_errors(ckpt_path: Path, data_dir: Path, manifest_path: Path, queue_path: Path,
                top_k: int = 300, high_thr: float = 0.65, low_thr: float = 0.15, batch: int = 128):
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    ckpt = torch.load(ckpt_path, map_location=device, weights_only=False)
    arch = ckpt.get('arch', 'v1')
    width = ckpt.get('width', 1.0)
    if arch == 'v2':
        in_w, in_h, strides = Z30TinyDetV2.IN_W, Z30TinyDetV2.IN_H, Z30TinyDetV2.STRIDES
        model = Z30TinyDetV2(width=width).to(device)
    else:
        in_w, in_h, strides = IN_W, IN_H, (STRIDE,)
        model = Z30TinyDet(width=width).to(device)
    model.load_state_dict(ckpt.get('ema', ckpt['model']))
    model.eval()

    rows = load_manifest(manifest_path)
    ds = CarDataset(data_dir, manifest_path, train=False, in_w=in_w, in_h=in_h, multi_scale=(arch == 'v2'))
    loader = DataLoader(ds, batch_size=batch, shuffle=False, num_workers=4,
                        pin_memory=(device.type == 'cuda'), collate_fn=collate_fn)

    missed_cands = []
    wrong_cands = []
    offset = 0
    for imgs, _, raw_boxes in tqdm(loader, desc='Mining mislabeled/missed samples'):
        pred = model(imgs.to(device, non_blocking=True))
        dets_batch = decode_predictions_multi(pred, strides=strides, in_w=in_w, in_h=in_h,
                                              score_thr=0.20, nms_iou=0.45, max_det=10)
        for i, (dets, gt_in) in enumerate(zip(dets_batch, raw_boxes)):
            row = rows[offset + i]
            ow, oh = int(row.get('w', 0)), int(row.get('h', 0))
            if not ow or not oh:
                with Image.open(data_dir / row['path']) as im:
                    ow, oh = im.size
            orig_boxes = row.get('boxes', [])
            ign_boxes = row.get('ignore', [])
            pred_orig = _unletterbox(dets, ow, oh, in_w, in_h)

            # 1) Missed label / hard negative: model confident (>= high_thr) with no matching orig/ign box
            ref_all = orig_boxes + ign_boxes
            ref_np = np.asarray([b[:4] for b in ref_all], dtype=np.float32) if ref_all else np.zeros((0, 4), np.float32)
            max_unmatched = 0.0
            for pb in pred_orig:
                if pb[4] < high_thr:
                    continue
                iou = float(box_iou_np(np.asarray([pb[:4]], np.float32), ref_np).max()) if len(ref_np) else 0.0
                if iou < 0.25:
                    max_unmatched = max(max_unmatched, pb[4])
            if max_unmatched >= high_thr:
                missed_cands.append(dict(
                    path=row['path'], reason='missed', suspicion=max_unmatched,
                    orig_boxes=orig_boxes, pred_boxes=pred_orig, reviewed=False,
                ))
                continue

            # 2) Wrong label / hard car: visible GT (>= 20px in input space) completely rejected by model
            if len(gt_in):
                vis_gt = [g for g in gt_in if max(g[2] - g[0], g[3] - g[1]) >= 20.0]
                if vis_gt:
                    p_np = np.asarray([d[:4] for d in dets], np.float32) if dets else np.zeros((0, 4), np.float32)
                    worst = 0.0
                    for g in vis_gt:
                        best_sc = 0.0
                        if len(p_np):
                            ious = box_iou_np(p_np, g[None, :4])[:, 0]
                            for d, iv in zip(dets, ious):
                                if iv >= 0.30:
                                    best_sc = max(best_sc, d[4])
                        if best_sc < low_thr:
                            worst = max(worst, float(g[4]) * (1.0 - best_sc))
                    if worst > 0.0:
                        wrong_cands.append(dict(
                            path=row['path'], reason='wrong', suspicion=worst,
                            orig_boxes=orig_boxes, pred_boxes=pred_orig, reviewed=False,
                        ))
        offset += len(raw_boxes)

    missed_cands.sort(key=lambda x: -x['suspicion'])
    wrong_cands.sort(key=lambda x: -x['suspicion'])
    half = top_k // 2
    picked = missed_cands[:half] + wrong_cands[:top_k - half]
    picked.sort(key=lambda x: -x['suspicion'])
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    queue_path.write_text(json.dumps(dict(manifest=str(manifest_path), items=picked), ensure_ascii=False), encoding='utf-8')
    print(f'Mined {len(missed_cands)} suspected missed + {len(wrong_cands)} suspected wrong -> '
          f'saved top {len(picked)} to {queue_path}')


def export_cleaned_manifest(manifest_path: Path, queue_path: Path, out_path: Path) -> int:
    q = json.loads(queue_path.read_text(encoding='utf-8'))
    fixes = {it['path']: it['edited_boxes'] for it in q['items'] if it.get('reviewed') and 'edited_boxes' in it}
    rows = load_manifest(manifest_path)
    out_lines = []
    updated = 0
    for r in rows:
        if r['path'] in fixes:
            r['boxes'] = fixes[r['path']]
            r['ignore'] = []
            r['source'] = 'human_reviewed'
            updated += 1
        out_lines.append(json.dumps(r))
    out_path.write_text('\n'.join(out_lines) + '\n', encoding='utf-8')
    return updated


def serve_review_ui(data_dir: Path, manifest_path: Path, queue_path: Path, out_manifest: Path, host: str, port: int):
    state = json.loads(queue_path.read_text(encoding='utf-8'))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send_json(self, obj, code=200):
            body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ('/', '/index.html'):
                body = REVIEW_HTML.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == '/api/queue':
                self._send_json(state)
            elif u.path == '/api/image':
                from urllib.parse import parse_qs
                rel = parse_qs(u.query).get('path', [''])[0]
                fp = (data_dir / rel).resolve()
                if fp.exists() and data_dir.resolve() in fp.parents:
                    data = fp.read_bytes()
                    ctype = mimetypes.guess_type(str(fp))[0] or 'image/jpeg'
                    self.send_response(200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(404)
            else:
                self.send_error(404)

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(n) if n else b'{}'
            if u.path == '/api/save':
                req = json.loads(body.decode('utf-8'))
                for it in state['items']:
                    if it['path'] == req['path']:
                        it['edited_boxes'] = req['boxes']
                        it['reviewed'] = True
                        break
                queue_path.write_text(json.dumps(state, ensure_ascii=False), encoding='utf-8')
                self._send_json({'ok': True})
            elif u.path == '/api/export':
                updated = export_cleaned_manifest(manifest_path, queue_path, out_manifest)
                self._send_json({'ok': True, 'out': str(out_manifest), 'updated': updated})
            else:
                self.send_error(404)

    srv = ThreadingHTTPServer((host, port), Handler)
    print(f'\n>>> 人工复标界面已启动: http://{host}:{port}/ (按 Ctrl+C 退出) <<<\n', flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\nReview UI stopped.')
    finally:
        srv.shutdown()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ckpt', type=Path, required=True)
    ap.add_argument('--data-dir', type=Path, default=HERE / 'data')
    ap.add_argument('--manifest', type=Path, default=None, help='Defaults to data/distill_train.jsonl')
    ap.add_argument('--queue', type=Path, default=None, help='Defaults to <ckpt_dir>/review_queue.json')
    ap.add_argument('--out-manifest', type=Path, default=None, help='Defaults to data/distill_train_cleaned.jsonl')
    ap.add_argument('--top-k', type=int, default=300)
    ap.add_argument('--skip-mine', action='store_true')
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8766)
    args = ap.parse_args()

    manifest = args.manifest or (args.data_dir / 'distill_train.jsonl')
    queue_path = args.queue or (args.ckpt.parent / 'review_queue.json')
    out_manifest = args.out_manifest or (args.data_dir / 'distill_train_cleaned.jsonl')

    if not args.skip_mine:
        mine_errors(args.ckpt, args.data_dir, manifest, queue_path, top_k=args.top_k)
    serve_review_ui(args.data_dir, manifest, queue_path, out_manifest, args.host, args.port)


if __name__ == '__main__':
    main()
