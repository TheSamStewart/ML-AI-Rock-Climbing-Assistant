"""Trial (a): SAM zero-shot face masks inside each volume outline (7c-2b, 2026-12-05).
A grid of single-point prompts inside the (eroded) outline, 3 masks each; keep masks
mostly inside the volume and neither tiny nor the whole volume; take them greedily by
SAM's predicted IoU, skipping any that mostly overlap what's taken.
Run from backend/: uv run python <this> <weights.pt> <out_dir>"""
import os
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from ultralytics import SAM

from cases import cases, crop_box, save_tile, sheet_tile, sheets

E = os.environ.get
N_PTS = int(E("N_PTS", 64))
INSIDE = float(E("INSIDE", 0.85))   # share of a mask that must lie in the volume
MIN_A = float(E("MIN_A", 0.03))     # smallest face, as a share of the volume
MAX_A = float(E("MAX_A", 0.80))     # bigger than this is the whole volume
OVERLAP = float(E("OVERLAP", 0.25))  # skip a mask this much covered by faces already taken
PICK = E("PICK", "score")  # "smallest": per point, only the smallest valid of its 3 masks
ENH = int(E("ENH", 0))       # stretch the volume's brightness (2-98th percentile) to full range


def faces(pred, rgb, mask):
    x0, y0, x1, y1 = crop_box(mask)
    crop, m = rgb[y0:y1, x0:x1], mask[y0:y1, x0:x1]
    src = crop
    if ENH:
        lab = cv2.cvtColor(crop, cv2.COLOR_RGB2LAB).astype(np.float32)
        lo, hi = np.percentile(lab[..., 0][m], [2, 98])
        lab[..., 0] = np.clip((lab[..., 0] - lo) * 255 / max(hi - lo, 1), 0, 255)
        src = cv2.cvtColor(lab.astype(np.uint8), cv2.COLOR_LAB2RGB)
    pred.set_image(cv2.cvtColor(src, cv2.COLOR_RGB2BGR))
    inner = cv2.erode(m.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(2, int(0.03 * max(m.shape))))
    ys, xs = np.nonzero(inner)
    step = max(1.0, np.sqrt(len(xs) / N_PTS))
    g = np.unique(np.round(np.c_[xs, ys] / step).astype(int), axis=0) * step
    g = g[inner[np.clip(g[:, 1].astype(int), 0, m.shape[0] - 1), np.clip(g[:, 0].astype(int), 0, m.shape[1] - 1)] > 0]
    masks, boxes = pred.inference_features(pred.features, src_shape=m.shape, points=g.astype(np.float32),
                                           multimask_output=True)
    masks = masks.cpu().numpy()
    scores = boxes[:, 4].cpu().numpy()
    area_v = m.sum()
    a = masks.reshape(len(masks), -1).sum(1)
    ins = (masks & m).reshape(len(masks), -1).sum(1)
    ok = (a > 0) & (ins >= INSIDE * a) & (ins >= MIN_A * area_v) & (ins <= MAX_A * area_v)
    if PICK == "smallest":
        a3 = np.where(ok, a, np.inf).reshape(-1, 3)
        best = np.argmin(a3, 1) + 3 * np.arange(len(a3))
        ok = np.zeros_like(ok)
        ok[best[np.isfinite(a3.min(1))]] = True
    labels = np.zeros(m.shape, np.int32)
    n = 0
    for i in np.argsort(-scores):
        if not ok[i]:
            continue
        mi = masks[i] & m
        if (mi & (labels > 0)).sum() > OVERLAP * mi.sum():
            continue
        free = mi & (labels == 0)
        if free.sum() < MIN_A * area_v:
            continue
        n += 1
        labels[free] = n
    return crop, m, labels, len(g), float(ok.sum())


def main():
    model = SAM(sys.argv[1])
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    model.predict(np.zeros((64, 64, 3), np.uint8), verbose=False)  # build the predictor
    pred = model.predictor
    tiles = []
    for c in cases():
        t0 = time.perf_counter()
        crop, m, labels, n_pts, n_ok = faces(pred, c["rgb"], c["mask"])
        dt = time.perf_counter() - t0
        cover = (labels > 0).sum() / m.sum()
        title = f"{c['name']}: {labels.max()} faces, cover {cover:.0%}, {dt:.1f}s"
        print(f"{title}  (points {n_pts}, masks ok {n_ok:.0f}, truth faces {len(c['faces'])})")
        tile = sheet_tile(crop, m, labels, title)
        save_tile(out / f"{c['name']}.jpg", tile)
        tiles.append(tile)
    sheets(tiles, out)


if __name__ == "__main__":
    main()
