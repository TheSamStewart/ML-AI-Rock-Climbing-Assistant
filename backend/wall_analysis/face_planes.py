"""Volume face planes from each face's corner outline in the photo and the burst photos (#38 slice 12).

Coordinates: the wall frame, in cm. The wall is the plane z = 0; the cameras (and the volume) are on one
side of it. A camera {"K", "R", "t"} sees the wall-frame point X at pixel K (R X + t) (x right, y down).
cameras[0] is the photo: its outline fixes each face's shape (every corner lies on its photo ray), so a
plane hypothesis gives the face's 3D corners, which are projected into the burst photos and compared with
their outlines. Outlines are compared as shapes (distance between boundaries), so corners need not be
matched between photos: a face model's outlines won't have corner identities either.

Two hypotheses per face:
  hinge  the face turns about one of its photo edges, lying on the wall (most volume faces meet the wall
         along their base): one unknown, the turn, found by a dense 1-D search;
  free   any plane (faces not touching the wall): three unknowns, Levenberg-Marquardt from the best hinge.
"""
import numpy as np

SAMPLES = 40                 # points along each outline's boundary, per image
PHI_STEP_DEG = 1.0           # hinge search step; the plane through an edge, -90..90 deg from the wall
HINGE_SLACK_PX = 1.5         # a free plane must fit this much better (RMS) to beat the hinge
BEHIND_WALL_CM = 2.0         # a corner further behind the wall than this rules the plane out
INVALID_PX = 1e3             # residual for a corner that can't be placed (ray misses the plane, behind a camera)
MIN_NOISE_PX = 1.0           # noise floor for uncertainty_deg, so perfect outlines don't claim 0 deg
UNCERTAINTY_SIGMAS = 2.0     # uncertainty_deg covers this many standard errors: the true error is within it on
                             # 94.8% of synthetic hinge faces, 85% of free ones (612 faces, 2026-12-08)
EDGE_ON_DEG = 75.0           # normal more than this from the photo's view ray: seen almost edge-on
MAX_UNCERTAINTY_DEG = 10.0      # the go threshold: unflagged synthetic faces stay within 5.7 deg (2026-12-08)
MAX_RESIDUAL_PX = 6.0          # 3 px corner noise alone gives up to ~5 px on grazing faces
LM_ITERATIONS = 40


def _centre(cam):
    return -cam["R"].T @ cam["t"]


def _rays(cam, px):
    """Unit wall-frame directions of the photo rays through pixels px (N, 2)."""
    d = (cam["R"].T @ (np.column_stack([px, np.ones(len(px))]) @ np.linalg.inv(cam["K"]).T).T).T
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def _on_planes(C, rays, n, d):
    """Corners where the photo rays meet the planes n.X = d: n (P, 3), d (P,) -> X (P, N, 3), ok (P, N).
    A ray parallel to the plane, or meeting it behind the camera, isn't ok."""
    denom = n @ rays.T                                          # (P, N)
    with np.errstate(divide="ignore", invalid="ignore"):
        s = (d - n @ C)[:, None] / denom
    ok = np.isfinite(s) & (s > 0) & (np.abs(denom) > 1e-6)
    s = np.where(ok, s, 1.0)
    return C + s[..., None] * rays, ok


def _perimeter_samples(poly):
    """SAMPLES points evenly along each closed polygon's boundary: poly (P, N, 2) -> (P, SAMPLES, 2)."""
    nxt = np.roll(poly, -1, axis=-2)
    seg = np.linalg.norm(nxt - poly, axis=-1)                   # (P, N)
    cum = np.concatenate([np.zeros(seg.shape[:-1] + (1,)), np.cumsum(seg, -1)], -1)
    target = cum[..., -1:] * (np.arange(SAMPLES) + 0.5) / SAMPLES
    idx = np.clip((cum[..., None, 1:] <= target[..., None]).sum(-1), 0, poly.shape[-2] - 1)
    frac = (target - np.take_along_axis(cum, idx, -1)) / np.maximum(np.take_along_axis(seg, idx, -1), 1e-9)
    a = np.take_along_axis(poly, idx[..., None], -2)
    b = np.take_along_axis(nxt, idx[..., None], -2)
    return a + frac[..., None] * (b - a)


def _to_boundary(pts, poly):
    """Distance from each point to a closed polygon's boundary: pts (P, S, 2), poly (P, N, 2) -> (P, S)."""
    a, b = poly[:, None], np.roll(poly, -1, axis=-2)[:, None]   # (P, 1, N, 2)
    ab = b - a
    t = np.clip(((pts[:, :, None] - a) * ab).sum(-1) / np.maximum((ab * ab).sum(-1), 1e-12), 0, 1)
    return np.linalg.norm(pts[:, :, None] - (a + t[..., None] * ab), axis=-1).min(-1)


def _residuals(X, ok, views):
    """Per hypothesis, the boundary distances (px) between the projected face and each burst outline,
    both ways: X (P, N, 3), ok (P, N) -> (P, 2 SAMPLES x views)."""
    out = []
    for cam, Q in views:
        Xc = X @ cam["R"].T + cam["t"]
        front = Xc[..., 2] > 1e-6
        q = (Xc @ cam["K"].T)[..., :2] / np.where(front, Xc[..., 2], 1.0)[..., None]
        bad = ~(ok & front).all(-1)
        q = np.where(bad[:, None, None], 0.0, q)
        Qs = np.broadcast_to(Q, (len(X),) + Q.shape)
        r = np.concatenate([_to_boundary(_perimeter_samples(q), Qs),
                            _to_boundary(np.broadcast_to(_perimeter_samples(Q[None])[0], (len(X), SAMPLES, 2)), q)], 1)
        out.append(np.where(bad[:, None], INVALID_PX, r))
    return np.concatenate(out, 1)


def _rms(r):
    return np.sqrt(np.mean(r ** 2, axis=-1))


def _plane_residuals(C0, rays, n, d, side, views):
    """Residuals for the planes (n, d), with corners behind the wall ruled out."""
    X, ok = _on_planes(C0, rays, n, d)
    behind = side * X[..., 2] < -BEHIND_WALL_CM
    ok = ok & ~behind
    return _residuals(X, ok, views), X


def _budget(rms, views, n_photo):
    """How much the mean squared residual may grow within UNCERTAINTY_SIGMAS standard errors of the angle.
    Boundary samples aren't independent: an outline carries about 2 numbers per corner. With corner noise
    sigma (estimated by the RMS), k standard errors of one unknown add k^2 sigma^2 / n_burst to the mean
    squared residual, n_burst = 2 x the burst outlines' corners. The photo's corners set the rays and are
    never averaged over views, so their noise adds about sigma^2 / n_photo (n_photo = 2 x its corners)."""
    n_burst = 2 * sum(len(Q) for _, Q in views)
    return UNCERTAINTY_SIGMAS ** 2 * max(rms, MIN_NOISE_PX) ** 2 * (1 / n_burst + 1 / (2 * n_photo))


def _hinge(C0, rays, side, views, i, j):
    """The best plane through photo edge (i, j) laid on the wall. The plane through the edge's wall line
    at phi from the wall has normal cos(phi) w + sin(phi) m (w the wall normal towards the cameras, m in
    the wall, across the edge); phi in [-90, 90) covers every plane through the line once (-90 and 90
    are the same plane), so the search wraps round."""
    w = np.array([0.0, 0.0, side])
    B, ok = _on_planes(C0, rays[[i, j]], w[None], np.zeros(1))
    if not ok.all():
        return None
    B = B[0]
    u = B[1] - B[0]
    if np.linalg.norm(u) < 1e-6:
        return None
    m = np.cross(u / np.linalg.norm(u), w)
    step = np.radians(PHI_STEP_DEG)
    phi = np.radians(np.arange(-90.0, 90.0, PHI_STEP_DEG))
    n = np.cos(phi)[:, None] * w + np.sin(phi)[:, None] * m
    rms = _rms(_plane_residuals(C0, rays, n, n @ B[0], side, views)[0])
    k = int(np.argmin(rms))
    #Polish: a fine grid (0.05 deg) across the best coarse step's neighbours, in one call.
    offsets = np.linspace(-step, step, 41)
    nf = np.cos(phi[k] + offsets)[:, None] * w + np.sin(phi[k] + offsets)[:, None] * m
    r, X = _plane_residuals(C0, rays, nf, nf @ B[0], side, views)
    f = int(np.argmin(_rms(r)))
    best_rms = float(_rms(r[f]))
    #Uncertainty: from the best angle, how far each way (round the circle) the coarse grid stays within
    #the budget; the crossing is interpolated between grid angles.
    excess = rms ** 2 - (best_rms ** 2 + _budget(best_rms, views, len(rays)))

    def reach(direction):
        for s in range(1, len(phi) // 2 + 1):
            e = excess[(k + direction * s) % len(phi)]
            if e > 0:
                prev = min(excess[(k + direction * (s - 1)) % len(phi)], 0.0)
                return (s - 1 - prev / (e - prev)) * step
        return np.pi / 2

    unc = max(reach(1) - offsets[f], reach(-1) + offsets[f], abs(offsets[1] - offsets[0]))
    return {"n": nf[f], "rms": best_rms, "X": X[f], "edge": [i, j], "unc": float(np.degrees(min(unc, np.pi / 2)))}


def _basis(n):
    """Two unit vectors perpendicular to n and to each other."""
    a = np.cross(n, [1.0, 0.0, 0.0] if abs(n[0]) < 0.9 else [0.0, 1.0, 0.0])
    a /= np.linalg.norm(a)
    return a, np.cross(n, a)


def _free(C0, rays, side, views, n, d):
    """Levenberg-Marquardt on the plane n.X = d. Each step turns n within its tangent plane (by a, b
    along _basis(n); small a, b are angles in rad) and moves d, so no direction is a singular pole."""
    eps = np.array([1e-4, 1e-4, 1e-3])
    probe = np.vstack([np.diag(eps), -np.diag(eps)])

    def planes(n, d, D):
        e1, e2 = _basis(n)
        N = n + D[:, :1] * e1 + D[:, 1:2] * e2
        return N / np.linalg.norm(N, axis=1, keepdims=True), d + D[:, 2]

    def res(n, d, D):
        return _plane_residuals(C0, rays, *planes(n, d, D), side, views)[0]

    def jacobian(n, d):
        R = res(n, d, probe)
        return ((R[:3] - R[3:]) / (2 * eps)[:, None]).T

    lam = 1e-3
    r = res(n, d, np.zeros((1, 3)))[0]
    for _ in range(LM_ITERATIONS):
        J = jacobian(n, d)
        A, g = J.T @ J, J.T @ r
        step = np.linalg.solve(A + lam * np.diag(np.diag(A) + 1e-9), -g)
        r_new = res(n, d, step[None])[0]
        if r_new @ r_new < r @ r:
            gain = 1 - (r_new @ r_new) / (r @ r)
            (n,), (d,) = planes(n, d, step[None])
            r, lam = r_new, lam / 3
            if gain < 1e-6:
                break
        else:
            lam *= 4
            if lam > 1e6:
                break
    _, X = _plane_residuals(C0, rays, n[None], np.array([d]), side, views)
    #Uncertainty: the largest turn of the normal (offset re-fitted) within the budget, from the local
    #quadratic model of the mean squared residual f: f grows by delta' (H / 2) delta, H its Hessian by
    #central second differences (a Jacobian of the distances would vanish on a perfect fit, where each
    #distance has a V-shaped minimum; f is smooth there); Schur complement over d. A probe that makes a
    #corner invalid means the fit sits on the edge of the valid planes, where the model doesn't hold.
    h = np.array([2e-3, 2e-3, 0.05])          # rad, rad, cm
    E = np.diag(h)
    pairs = [(i, j) for i in range(3) for j in range(i + 1, 3)]
    D = np.vstack([np.zeros(3), E, -E] + [E[i] * si + E[j] * sj for i, j in pairs
                                         for si, sj in ((1, 1), (1, -1), (-1, 1), (-1, -1))])
    R = res(n, d, D)
    straddles = bool((R >= INVALID_PX).any())
    f = np.mean(R ** 2, axis=1)
    H = np.diag((f[1:4] - 2 * f[0] + f[4:7]) / h ** 2)
    for k, (i, j) in enumerate(pairs):
        pp, pm, mp, mm = f[7 + 4 * k: 11 + 4 * k]
        H[i, j] = H[j, i] = (pp - pm - mp + mm) / (4 * h[i] * h[j])
    A = H / 2
    rms = float(_rms(r))
    try:
        S = A[:2, :2] - np.outer(A[:2, 2], A[2, :2]) / A[2, 2]
        curv = np.linalg.eigvalsh(S).min()      # a flat or saddle direction: nothing pins the normal
        unc = float(np.degrees(np.sqrt(_budget(rms, views, len(rays)) / curv))) if curv > 0 else 90.0
    except np.linalg.LinAlgError:
        unc = 90.0
    unc = min(unc, 90.0) if np.isfinite(unc) else 90.0
    return {"n": n, "rms": rms, "X": X[0], "edge": None, "unc": unc, "straddles": straddles}


def _outline(entry):
    if entry is None or len(entry["corners"]) < 3:
        return None
    return np.asarray(entry["corners"], float)


def solve_faces(cameras, outlines) -> dict:
    """Each face's plane from its outlines; see the module docstring and the #38 spec, slice 12 contract."""
    cams = [{"K": np.asarray(c["K"], float), "R": np.asarray(c["R"], float), "t": np.asarray(c["t"], float).ravel()}
            for c in cameras]
    C0 = _centre(cams[0])
    side = 1.0 if C0[2] >= 0 else -1.0
    out = {}
    for name, entries in outlines.items():
        if len(entries) != len(cams):
            raise ValueError(f"face {name!r}: {len(entries)} outline entries for {len(cams)} cameras")
        P0 = _outline(entries[0])
        if P0 is None:
            raise ValueError(f"face {name!r}: needs a photo outline with at least 3 corners")
        #Shoelace area: collinear or repeated corners outline nothing.
        if abs(np.sum(P0[:, 0] * np.roll(P0[:, 1], -1) - np.roll(P0[:, 0], -1) * P0[:, 1])) / 2 < 1.0:
            raise ValueError(f"face {name!r}: the photo outline has no area")
        used = [(c, e) for c, e in zip(cams[1:], entries[1:]) if _outline(e) is not None]
        views = [(c, _outline(e)) for c, e in used]
        guessed = any(bool(np.any(e["guessed"])) for e in [entries[0]] + [e for _, e in used])
        result = {"normal": None, "corners_cm": None, "method": None, "hinge_edge": None,
                  "residual_px": None, "views": len(views), "uncertainty_deg": None}
        if not views:
            out[name] = {**result, "low_confidence": True, "reason": "seen in the photo only"}
            continue
        rays = _rays(cams[0], P0)
        hinges = [h for i in range(len(P0)) if (h := _hinge(C0, rays, side, views, i, (i + 1) % len(P0)))]
        if not hinges:
            raise ValueError(f"face {name!r}: no photo edge reaches the wall in front of the camera")
        best = min(hinges, key=lambda h: h["rms"])
        free = _free(C0, rays, side, views, best["n"], best["n"] @ best["X"][best["edge"][0]])
        fit = free if free["rms"] < best["rms"] - HINGE_SLACK_PX else best
        n = fit["n"]
        if n @ (C0 - fit["X"].mean(0)) < 0:  # outward: towards the photo's camera
            n = -n
        view = C0 - fit["X"].mean(0)
        edge_on = np.degrees(np.arccos(np.clip(n @ view / np.linalg.norm(view), -1, 1))) > EDGE_ON_DEG
        reasons = [r for r, bad in [("a corner is guessed", guessed), ("seen almost edge-on from the photo", edge_on),
                                    (f"angle uncertain by about {fit['unc']:.0f} deg", fit["unc"] > MAX_UNCERTAINTY_DEG),
                                    (f"outlines disagree by {fit['rms']:.1f} px", fit["rms"] > MAX_RESIDUAL_PX),
                                    ("the plane sits at the edge of the possible ones", fit.get("straddles", False))]
                   if bad]
        out[name] = {**result, "normal": n, "corners_cm": fit["X"], "method": "hinge" if fit["edge"] else "free",
                     "hinge_edge": fit["edge"], "residual_px": fit["rms"], "uncertainty_deg": fit["unc"],
                     "low_confidence": bool(reasons), "reason": "; ".join(reasons) or None}
    return out
