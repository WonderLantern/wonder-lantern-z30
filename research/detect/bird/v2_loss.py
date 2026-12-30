# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import torch
import torch.nn.functional as F
import net_bird as nb


@torch.no_grad()
def assign(box, logit, grid, stride, gt):
    # Work only on populated targets, including crowd/ignore for background masking.
    n, a = logit.shape
    owner = torch.full_like(logit, -1, dtype=torch.long)
    ignore = torch.zeros_like(logit, dtype=torch.bool)
    bi, gi = (gt[:, :, 14] >= 0).nonzero(as_tuple=True)
    if not bi.numel():
        return owner, ignore
    b = gt[bi, gi, :4][:, None]
    inside = ((grid >= b[:, :, :2]) & (grid <= b[:, :, 2:])).all(-1)
    indices = bi[:, None].expand_as(inside)
    ignore = torch.zeros_like(logit).scatter_reduce_(0, indices, inside.float(), 'amax').bool()
    mid = (b[:, :, :2] + b[:, :, 2:]) * 0.5
    side = (b[:, :, 2:] - b[:, :, :2]).prod(2).clamp_min(0).sqrt()
    good = (
        ((stride == 8) & (side <= 64))
        | ((stride == 16) & (side >= 20) & (side <= 140))
        | ((stride == 32) & (side >= 48))
    )
    valid = gt[bi, gi, 14] > 0
    cand = (inside | ((grid - mid).abs().amax(-1) <= 2 * stride)) & good & valid[:, None]
    iou, eiou = nb.iou_eiou(box[bi], b)
    cost = F.binary_cross_entropy_with_logits(logit[bi], iou, reduction='none') + 3 * eiou
    cost.masked_fill_(~cand, 1e6)
    k = (iou * cand).topk(10).values.sum(1).round().clamp(1, 6)
    picks = cost.topk(6, largest=False).indices
    sel = torch.zeros_like(cand).scatter_(1, picks, torch.arange(6, device=box.device) < k[:, None])

    def resolve(proposals):
        # Lowest cost wins. Integer target index breaks exact ties.
        best = logit.new_full((n, a), 1e6)
        best.scatter_reduce_(0, indices, cost.masked_fill(~proposals, 1e6), 'amin')
        ok = proposals & cand & (cost == best[bi])
        ids = torch.where(ok, gi[:, None], gt.size(1))
        out = torch.full_like(owner, gt.size(1))
        out.scatter_reduce_(0, indices, ids, 'amin')
        return torch.where(out < gt.size(1), out, owner)

    owner = resolve(sel)
    for _ in range(2):
        missing = valid & ~(owner[bi] == gi[:, None]).any(1)
        free = owner[bi] < 0
        idx = cost.masked_fill(~free, 1e6).argmin(1, keepdim=True)
        owner = resolve(torch.zeros_like(cand).scatter_(1, idx, missing[:, None]) & free)
    return owner, ignore


def masked(x, mask):
    return (x * mask).sum() / mask.sum().clamp_min(1)


def visibility(logit, target):
    return masked(F.binary_cross_entropy_with_logits(logit, target.clamp(0, 1), reduction='none'), target >= 0)


def eye_loss(xy, logit, eyes, scale):
    d = (xy[:, None] - eyes[:, :, :2]) / scale[:, None, None]
    err = F.smooth_l1_loss(d, torch.zeros_like(d), beta=0.04, reduction='none').mean(-1)
    vis = eyes[:, :, 2]
    best = err.masked_fill(vis <= 0, 1e4).amin(1)
    state = vis.amax(1)
    return masked(best, state > 0) + 0.25 * visibility(logit, state)


def detection(outs, gt, small_gain=1.0):
    grids, steps, decoded = [], [], []
    for o, s in zip(outs, nb.STRIDES):
        grids.append(nb.grid(o.shape[2:], s, o.device).reshape(-1, 2))
        steps.append(grids[-1].new_full((len(grids[-1]),), s))
        decoded.append([v.flatten(1, 2) for v in nb.decode_bird_head(o, s)])
    boxes, hxy, hs, ex, lg, ev, hv = [torch.cat(t, 1) for t in zip(*decoded)]
    owner, ignore = assign(boxes, lg, torch.cat(grids), torch.cat(steps), gt)
    pos = owner >= 0
    b, a = pos.nonzero(as_tuple=True)
    t = gt[b, owner[b, a]]
    iou, eiou = nb.iou_eiou(boxes[b, a], t[:, :4])
    target = torch.zeros_like(lg)
    target[b, a] = iou.detach().clamp(0.1, 1)
    p = lg.detach().sigmoid()
    weight = torch.where(pos, (target - p).abs() + 0.25, 1.5 * p.square() * (~ignore))
    if small_gain != 1.0:
        small = (t[:, 2:4] - t[:, :2]).prod(1) < 40**2
        weight[b, a] *= 1 + (small_gain - 1) * small.float()
        eiou = eiou * (1 + (small_gain - 1) * small.float())
    cls = F.binary_cross_entropy_with_logits(lg, target, weight=weight, reduction='sum')
    side = (t[:, 2:4] - t[:, :2]).prod(1).clamp_min(4).sqrt()
    delta = (hxy[b, a] - t[:, 4:6]) / side[:, None]
    loc = F.smooth_l1_loss(delta, torch.zeros_like(delta), beta=0.05, reduction='none').mean(1)
    size = F.smooth_l1_loss(hs[b, a].clamp_min(1).log(), t[:, 6].clamp_min(1).log(), beta=0.1, reduction='none')
    head = masked(loc + 0.5 * size, t[:, 7] > 0) + 0.25 * visibility(hv[b, a], t[:, 7])
    eye = eye_loss(ex[b, a], ev[b, a], t[:, 8:14].reshape(-1, 2, 3), t[:, 6].clamp_min(4))
    return (2 * cls + 2.5 * eiou.sum()) / max(1, len(a)) + 1.5 * head + 2 * eye


def refinement(pred, t, dual):
    head = t[:, 10]
    geo = F.smooth_l1_loss(pred[:, 3:6], t[:, 6:9], beta=0.04, reduction='none')
    loc = masked(geo[:, :2].mean(1) + 0.5 * geo[:, 2], head > 0)
    eye = eye_loss(pred[:, :2], pred[:, 2], t[:, :6].reshape(-1, 2, 3), torch.ones_like(head))
    gate = visibility(pred[:, 6], t[:, 9] if dual else head)
    if dual:
        gate = gate + visibility(pred[:, 7], head)
    return eye + 0.5 * loc + 0.25 * gate
