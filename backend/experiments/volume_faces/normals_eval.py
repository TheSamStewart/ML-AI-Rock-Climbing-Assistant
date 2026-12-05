"""Trial (b): faces and angles from a normal map (7c-2b, 2026-12-05).
Normals from the crop's camera are rotated into the photo's camera (the crop looks
along the ray through its centre), turned to face the camera, and read against
gravity with angle.py's convention (+ overhang / - slab, asin(n . g)).
Faces: spherical k-means inside the outline, the smallest k whose pixels sit
within SPREAD of their centre (median), small pieces dropped.
Run from backend/: uv run python <this> <crops_dir> <normals_dir> <out_dir>"""
import itertools
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

from cases import COLOURS, save_tile, sheets
from wall_analysis import angle

E = os.environ.get
SPREAD = float(E("SPREAD", 7.0))    # deg: median distance to the cluster centre to stop adding clusters
MIN_FACE = float(E("MIN_FACE", 0.04))  # share of the volume
K_MAX = 7
FULL = int(E("FULL", 0))  # normals came from the whole photo: already in its camera frame


def to_photo_frame(n, meta, shape):
    """Rotate crop-camera normals into the photo's camera frame and make them face the camera.
    Crop camera's z axis = the photo ray through the crop centre (smallest rotation)."""
    x0, y0, x1, y1 = meta["box"]
    W, H = meta["size"]
    f = meta["f"]
    c = np.array([0, 0, 1.0]) if FULL else np.array([((x0 + x1) / 2 - W / 2) / f, ((y0 + y1) / 2 - H / 2) / f, 1.0])
    c /= np.linalg.norm(c)
    z = np.array([0, 0, 1.0])
    v, s, cth = np.cross(z, c), np.linalg.norm(np.cross(z, c)), z @ c
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    R = np.eye(3) + vx + vx @ vx * ((1 - cth) / s**2 if s > 1e-9 else 0)
    n = n.astype(np.float64) @ R.T
    n /= np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12
    h, w = shape
    yy, xx = np.mgrid[0:h, 0:w]
    ray = np.dstack([(xx + x0 - W / 2) / f, (yy + y0 - H / 2) / f, np.ones((h, w))])
    flip = (n * ray).sum(-1) > 0  # angle.py: normals point back at the camera
    n[flip] *= -1
    return n


def mean_dir(v):
    m = v.mean(0)
    return m / np.linalg.norm(m)


def kmeans_sphere(X, k, iters=30, seed=0):
    rng = np.random.default_rng(seed)
    C = [X[rng.integers(len(X))]]
    for _ in range(1, k):  # k-means++ on angular distance
        d = 1 - np.max(X @ np.array(C).T, 1)
        C.append(X[rng.choice(len(X), p=d / d.sum())] if d.sum() > 0 else X[rng.integers(len(X))])
    C = np.array(C)
    for _ in range(iters):
        lab = np.argmax(X @ C.T, 1)
        C = np.array([mean_dir(X[lab == j]) if (lab == j).any() else C[j] for j in range(k)])
    lab = np.argmax(X @ C.T, 1)
    return lab, C


def segment(n, m):
    """Labels (0 = none) inside mask m from normals n, and the cluster normals."""
    s = min(1.0, 160 / max(m.shape))
    small = cv2.resize(n, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    small /= np.linalg.norm(small, axis=-1, keepdims=True) + 1e-12
    ms = cv2.resize(m.astype(np.uint8), (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST) > 0
    X = small[ms]
    for k in range(1, K_MAX + 1):
        lab, C = kmeans_sphere(X, k)
        dev = np.degrees(np.arccos(np.clip((X * C[lab]).sum(1), -1, 1)))
        if np.median(dev) < SPREAD:
            break
    full = np.argmax(n.reshape(-1, 3) @ C.T, 1).reshape(m.shape)
    full = cv2.medianBlur(full.astype(np.uint8), 5).astype(np.int32)
    labels = np.zeros(m.shape, np.int32)
    keep = []
    for j in range(k):
        cnt, cc, stats, _ = cv2.connectedComponentsWithStats(((full == j) & m).astype(np.uint8), connectivity=8)
        for i in range(1, cnt):
            if stats[i, cv2.CC_STAT_AREA] >= MIN_FACE * m.sum():
                keep.append(mean_dir(n[cc == i]))
                labels[cc == i] = len(keep)
    return labels, np.array(keep).reshape(-1, 3)


def directions(nf, nw, g):
    """Words for which way a face points, relative to the wall beside it."""
    words = set()
    d = np.degrees(np.arcsin(np.clip(nf @ g, -1, 1))) - np.degrees(np.arcsin(np.clip(nw @ g, -1, 1)))
    if d > 12:
        words.add("down")
    if d < -12:
        words.add("up")
    side = nf[0] - nw[0]
    if side > 0.25:
        words.add("right")
    if side < -0.25:
        words.add("left")
    return words


def match(truth, faces):
    """Truth faces to found faces: the faces' directions must agree with the truth's
    up/down/left/right words; least total angle error."""
    big = 1e3
    cost = np.full((len(truth), max(len(faces), 1)), big)
    for i, t in enumerate(truth):
        want = {w for w in ("up", "down", "left", "right") if w in (t.get("points") or "")}
        for j, fc in enumerate(faces):
            if want <= fc["dirs"]:
                cost[i, j] = abs(fc["steep"] - t["angle_deg"])
    best, pick = np.inf, ()
    for perm in itertools.permutations(range(cost.shape[1]), min(len(truth), cost.shape[1])):
        total = sum(min(cost[i, j], big) for i, j in enumerate(perm)) + big * (len(truth) - len(perm))
        if total < best:
            best, pick = total, perm
    return {i: j for i, j in enumerate(pick) if cost[i, j] < big}


def normal_rgb(n):
    return ((n * [1, -1, -1] + 1) * 127.5).clip(0, 255).astype(np.uint8)  # x right red, up green, toward camera blue


def main():
    crops, ndir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    tiles, rows = [], []
    for meta_path in sorted(crops.glob("*.json")):
        meta = json.loads(meta_path.read_text())
        name = meta["name"]
        rgb = cv2.cvtColor(cv2.imread(str(crops / f"{name}_rgb.png")), cv2.COLOR_BGR2RGB)
        m = cv2.imread(str(crops / f"{name}_mask.png"), 0) > 0
        n = to_photo_frame(np.load(ndir / f"{name}_normal.npy"), meta, m.shape)
        g, _ = angle.gravity_from_sensor(meta["gravity"])
        steep = lambda v: float(angle.angles_from_normals(v[None], g)[0])  # noqa: E731
        size = int(np.sqrt(m.sum()))
        ring = cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(3, size // 3)) > 0
        ring &= ~(cv2.dilate(m.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(2, size // 25)) > 0)
        nw = mean_dir(n[ring])
        wall = steep(nw)
        labels, C = segment(n, m)
        faces = [{"steep": steep(c), "dirs": directions(c, nw, g), "share": float((labels == i + 1).sum() / m.sum())}
                 for i, c in enumerate(C)]
        # truth: by polygon where drawn (trial 1), else matched by direction words
        res = []
        poly_truth = [t for t in meta["faces"] if t["polygon"]]
        for t in poly_truth:
            pm = np.zeros(m.shape, np.uint8)
            cv2.fillPoly(pm, [np.round(np.array(t["polygon"])).astype(np.int32)], 1)
            pm = cv2.erode(pm, np.ones((3, 3), np.uint8), iterations=max(1, size // 40)) > 0
            res.append((t, steep(mean_dir(n[pm & m])), "polygon"))
        others = [t for t in meta["faces"] if not t["polygon"]]
        mt = match(others, faces)
        for i, t in enumerate(others):
            res.append((t, faces[mt[i]]["steep"] if i in mt else None, f"face {mt[i] + 1}" if i in mt else "missed"))
        wall_txt = f"wall {wall:+.0f} (true {meta['wall_deg']:+.0f})" if meta["wall_deg"] is not None else f"wall {wall:+.0f}"
        print(f"\n{name}: {len(faces)} faces, {wall_txt}")
        for i, fc in enumerate(faces):
            print(f"  face {i + 1}: {fc['steep']:+.1f}  {'/'.join(sorted(fc['dirs'])) or 'at me'}  {fc['share']:.0%}")
        for t, got, how in res:
            err = None if got is None else got - t["angle_deg"]
            print(f"  truth {t['name']:<28} {t['angle_deg']:+4.0f}  got {'-' if got is None else f'{got:+.1f}'}  ({how})"
                  + ("" if err is None else f"  err {err:+.1f}"))
            rows.append({"case": name, "truth": t["angle_deg"], "got": got, "how": how,
                         "wall_off": None if meta["wall_deg"] is None else wall - meta["wall_deg"]})
        # sheet tile: photo | normals | faces with angles
        over = rgb.copy()
        for i in range(1, labels.max() + 1):
            sel = labels == i
            over[sel] = (0.45 * over[sel] + 0.55 * np.array(COLOURS[(i - 1) % len(COLOURS)])).astype(np.uint8)
        th = max(2, size // 120)
        cs, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(over, cs, -1, (255, 255, 255), th)
        fs = max(0.6, size / 500)
        for i, fc in enumerate(faces):
            ys, xs = np.nonzero(labels == i + 1)
            p = (int(np.median(xs)) - int(40 * fs), int(np.median(ys)))
            for col, w in (((0, 0, 0), 3 * th), ((255, 255, 255), th)):
                cv2.putText(over, f"{fc['steep']:+.0f}", p, cv2.FONT_HERSHEY_SIMPLEX, fs, col, w)
        nv = normal_rgb(n)
        nv[~m] = (0.5 * nv[~m] + 0.5 * rgb[~m]).astype(np.uint8)
        gap = np.full((rgb.shape[0], 12, 3), 255, np.uint8)
        tile = np.hstack([rgb, gap, nv, gap, over])
        sc = 2100 / tile.shape[1]
        tile = cv2.resize(tile, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
        title = f"{name}: {len(faces)} faces, {wall_txt}"
        for col, w in (((0, 0, 0), 4), ((255, 255, 255), 2)):
            cv2.putText(tile, title, (10, 34), cv2.FONT_HERSHEY_SIMPLEX, 1.0, col, w)
        save_tile(out / f"{name}.jpg", tile)
        tiles.append(tile)
    sheets(tiles, out, per=4, width=4200)
    got = [r for r in rows if r["got"] is not None]
    errs = np.array([r["got"] - r["truth"] for r in got])
    signed = [r for r in rows if abs(r["truth"]) >= 10]
    right = sum(1 for r in signed if r["got"] is not None and np.sign(r["got"]) == np.sign(r["truth"]))
    print(f"\nfaces measured {len(rows)}, found {len(got)}; |err| median {np.median(np.abs(errs)):.1f}, "
          f"max {np.abs(errs).max():.1f}; sign right {right}/{len(signed)} (|truth| >= 10, missed = wrong)")
    offs = [r["wall_off"] for r in rows if r["wall_off"] is not None]
    corr = np.array([r["got"] - r["wall_off"] - r["truth"] for r in got if r["wall_off"] is not None])
    if len(corr):
        print(f"wall-corrected (faces minus the wall's error, V0x only): |err| median {np.median(np.abs(corr)):.1f}, "
              f"max {np.abs(corr).max():.1f}; wall errors {sorted(set(round(o, 1) for o in offs))}")
    json.dump(rows, open(out / "rows.json", "w"), indent=1)


if __name__ == "__main__":
    main()
