# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Host reference model for in-camera Portrait Skin Softening (F5).

Ported bit-for-bit from WonderLantern Z5 skin_softening/f5_core.h (B84).
4x4 block means -> multi-pass 4-neighbour edge-preserving smoothing ->
bilinearly upsampled delta weighted by a feathered ellipse and pixel gradient gate.
"""

LEVELS = ('OFF', 'Low', 'Mid', 'Strong')

# Level -> (passes, thr, k) matching Z5 f5_soften.inc
LEVEL_PARAMS = {
    1: (2, 18, 160),   # Low
    2: (2, 23, 216),   # Mid
    3: (3, 27, 256),   # Strong
}

F5_BLOCK = 4
F5_MAX_W = 1024
F5_SCRATCH = 0x4000
F5_HALO = 16
F5_MS_PER_MPX = 474
F5_BUDGET = 255_000_000
F5_MAX_FACES = 4


def _div24(n):
    return (n * 43691) >> 20


def f5_scratch_bytes(w, passes):
    cw = (((w + 3) >> 2) + 3) & ~3
    fw = (w + 3) & ~3
    return (2 * passes + 3) * cw + passes * 3 * cw + 4 * cw + 4 * fw + fw + 3 * fw


def f5_same_ratio(w, h, other_w, other_h):
    """Check aspect ratio agreement within 2%."""
    a = w * other_h
    b = h * other_w
    return 50 * abs(a - b) < b


def f5_pick(width, height, x0, x1, y0, y1, budget):
    """Select the largest scale in 100..75% fitting F5_MAX_W and budget."""
    if x0 < 0 or y0 < 0 or x1 <= x0 or y1 <= y0 or x1 > width or y1 > height or (width & 3):
        return None
    for scale in range(100, 74, -1):
        bw = ((x1 - x0) * scale) // 100
        bh = ((y1 - y0) * scale) // 100
        x = (x0 + x1 - bw) >> 1
        y = (y0 + y1 - bh) >> 1
        left = (x - F5_HALO) & ~3 if x - F5_HALO > 0 else 0
        top = y - F5_HALO if y - F5_HALO > 0 else 0
        right = (x + bw + F5_HALO + 3) & ~3
        bottom = y + bh + F5_HALO
        if right > width:
            right = width
        if bottom > height:
            bottom = height
        w = right - left
        h = bottom - top
        if w > F5_MAX_W or w < 4 or h < 4 or bw < 4 or bh < 4:
            continue
        cost = w * h * F5_MS_PER_MPX
        if cost > budget:
            continue
        s = (1 << 25) // bw
        t = (1 << 25) // bh
        ell = dict(
            x0=x - left, x1=x - left + bw,
            y0=y - top, y1=y - top + bh,
            s=s, u0=-(((bw - 1) * s) >> 1),
            t=t, v0=-(((bh - 1) * t) >> 1),
        )
        return dict(left=left, top=top, w=w, h=h, scale=scale, cost=cost, ell=ell)
    return None


def f5_region(luma, base, pitch, w, h, ell, passes, thr, k):
    """Apply F5 skin softening in place to one face region of luma. Returns changed pixel count."""
    if w < 4 or h < 4 or w > F5_MAX_W or (w & 3) or (pitch & 3) or (base & 3):
        return 0
    if passes < 1 or passes > 3 or f5_scratch_bytes(w, passes) > F5_SCRATCH:
        return 0

    sw = (w + 3) >> 2
    sh = (h + 3) >> 2

    # 4x4 block means
    orig = []
    for j in range(sh):
        y0 = j << 2
        row = [0] * sw
        for bx in range(sw):
            total = 0
            for dy in range(4):
                yy = y0 + dy if y0 + dy < h else h - 1
                off = base + yy * pitch + (bx << 2)
                total += luma[off] + luma[off + 1] + luma[off + 2] + luma[off + 3]
            row[bx] = (total + 8) >> 4
        orig.append(row)

    # Multi-pass 4-neighbour edge-preserving smoothing
    cur = orig
    for _ in range(passes):
        nxt = []
        for j in range(sh):
            top = cur[j - 1 if j > 0 else 0]
            mid = cur[j]
            bot = cur[j + 1 if j + 1 < sh else sh - 1]
            out = [0] * sw
            for x in range(sw):
                m = mid[x]
                acc = 0
                left = mid[x - 1] if x > 0 else mid[0]
                right = mid[x + 1] if x + 1 < sw else mid[sw - 1]
                for nb in (top[x], bot[x], left, right):
                    d = nb - m
                    if -thr <= d <= thr:
                        acc += d
                out[x] = m + ((acc + 2) >> 2) if acc >= 0 else m - ((2 - acc) >> 2)
            nxt.append(out)
        cur = nxt

    delta = [[cur[j][x] - orig[j][x] for x in range(sw)] for j in range(sh)]

    # Snapshot original region rows (the streaming C code guarantees no row is read after overwrite)
    raw = [bytes(luma[base + y * pitch:base + y * pitch + w]) for y in range(h)]

    changed = 0
    for r in range(h):
        v_pos = 2 * r + 1 - F5_BLOCK + 8
        j = (v_pos >> 3) - 1
        fy = v_pos & 7
        a = delta[j if j > 0 else 0]
        b = delta[j + 1 if j + 1 < sh else sh - 1]

        rows4 = [raw[max(0, min(h - 1, r - 1 + i))] for i in range(4)]

        # Feathered ellipse weight for row r
        alpha = [0] * w
        any_alpha = False
        if 0 < r < h - 1 and ell['y0'] <= r < ell['y1']:
            v_ell = (ell['v0'] + (r - ell['y0']) * ell['t']) >> 12
            for x in range(ell['x0'], ell['x1']):
                if x <= 0 or x + 1 >= w:
                    continue
                u_ell = (ell['u0'] + (x - ell['x0']) * ell['s']) >> 12
                r2 = (u_ell * u_ell + v_ell * v_ell) >> 12
                if r2 < 4096:
                    al = ((4096 - r2) * 8000) >> 16
                    if al > 255:
                        al = 255
                    if al:
                        alpha[x] = al
                        any_alpha = True
        if not any_alpha:
            continue

        # 3-pair gradient window
        grads = []
        for pair in range(3):
            uu = rows4[pair]
            vv = rows4[pair + 1]
            g = [0] * w
            for x in range(w):
                d = abs(vv[x] - uu[x])
                n_val = abs(uu[x + 1] - uu[x]) if x + 1 < w else 0
                g[x] = d if d > n_val else n_val
            grads.append(g)

        cur_row = rows4[1]
        dst = base + r * pitch
        for x in range(w):
            al = alpha[x]
            if not al:
                continue
            edge = 0
            for g in grads:
                m = g[x]
                if x > 0 and g[x - 1] > m:
                    m = g[x - 1]
                if x + 1 < w and g[x + 1] > m:
                    m = g[x + 1]
                if m > edge:
                    edge = m
            gate = max(0, min(24, 44 - edge))
            op = _div24(al * gate + 12)
            q = 2 * x + 1 - F5_BLOCK + 8
            bx = (q >> 3) - 1
            fx = q & 7
            lft = max(0, min(sw - 1, bx))
            rgt = max(0, min(sw - 1, bx + 1))
            ha = a[lft] * (8 - fx) + a[rgt] * fx
            hb = b[lft] * (8 - fx) + b[rgt] * fx
            lin = ha * (8 - fy) + hb * fy
            res = (lin + 32) >> 6 if lin >= 0 else -((32 - lin) >> 6)
            mag = abs(res)
            adj = (mag * op * k + 32768) >> 16
            if res < 0:
                adj = -adj
            out = max(0, min(255, cur_row[x] + adj))
            if out != cur_row[x]:
                luma[dst + x] = out
                changed += 1
    return changed


def map_face_boxes(gw, gh, faces, width, height):
    """Map detector-grid faces [(cx, cy, w, h), ...] to image coordinates [(x0, x1, y0, y1), ...]."""
    if gw <= 0 or gh <= 0 or gw > 4096 or gh > 4096:
        return []
    if not f5_same_ratio(width, height, gw, gh):
        return []
    out = []
    for cx, cy, fw, fh in faces[:F5_MAX_FACES]:
        if fw <= 0 or fh <= 0 or cx < 0 or cy < 0 or cx >= gw or cy >= gh:
            continue
        x0 = max(0, cx - (fw >> 1))
        y0 = max(0, cy - (fh >> 1))
        x1 = min(gw, x0 + fw)
        y1 = min(gh, y0 + fh)
        ix0 = (x0 * width) // gw
        ix1 = min(width, (x1 * width + gw - 1) // gw)
        iy0 = (y0 * height) // gh
        iy1 = min(height, (y1 * height + gh - 1) // gh)
        if ix1 - ix0 < 4 or iy1 - iy0 < 4:
            continue
        out.append((ix0, ix1, iy0, iy1))
    return out


def skin_soften_plane(luma, width, height, pitch, level, gw, gh, faces):
    """Apply F5 skin softening to all detected human faces on a luma plane."""
    if level not in LEVEL_PARAMS:
        return 0, 0
    passes, thr, k = LEVEL_PARAMS[level]
    boxes = map_face_boxes(gw, gh, faces, width, height)
    budget = F5_BUDGET
    changed = 0
    done = 0
    for x0, x1, y0, y1 in boxes:
        pk = f5_pick(width, height, x0, x1, y0, y1, budget)
        if pk is None:
            continue
        base = pk['top'] * pitch + pk['left']
        changed += f5_region(luma, base, pitch, pk['w'], pk['h'], pk['ell'], passes, thr, k)
        budget -= pk['cost']
        done += 1
    return done, changed
