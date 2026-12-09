"""Volume face angles from one photo plus a sideways burst (test feature).

Spec: docs/milestones/v0.2/38-volume-scan-trial/spec.md. Not used by /detect or /analysis.

How it works
------------
1. The photo's camera pose comes from the bolt grid: the homography of the
   panel under the volume (grid units -> px), split with K into R, t in cm.
   Wall frame = that panel's grid in cm, z = 0 on the wall.
2. Each burst frame's pose comes from the WALL homography between the photo
   and the frame (RANSAC over SIFT matches on plain wall on the same panel),
   decomposed with the photo's known wall plane: H = Kf (R + t n^T / d) Kp^-1.
   This needs no bolts in the frames.
3. A plane sweep: for heights 0..H_MAX_CM off the wall, each frame is warped
   onto the photo through the wall-parallel plane at that height; the windowed
   NCC is averaged over the frames, and each pixel keeps its best height.
4. Faces are sequential RANSAC planes on the resulting 3D points. A plane only
   counts as one compact patch in the photo (scattered outliers don't form one).
   Steepness and facing come from volume.describe_face.

The design history (and what failed) is in docs/features_deprecated/wall_size_hold_distance_handover.md, slice 11.
Synthetic test cases: backend/experiments/two_photo/synth.py.
"""

from __future__ import annotations

import time

import cv2
import numpy as np
from PIL import Image

from wall_analysis import angle
from wall_analysis import bolts
from wall_analysis import face_planes
from wall_analysis import scale
from wall_analysis import volume

#Sweep resolution: the photo is processed at this scale (bolt holes are not
#needed here, only texture), and heights are tried every H_STEP_CM up to H_MAX_CM.
SWEEP_SCALE = 0.5
H_MAX_CM = 90.0
H_STEP_CM = 1.0
#NCC window (px at SWEEP_SCALE) and the tests a pixel's best height must pass:
#a good match, some texture in the window, and a clear winner over heights at
#least UNIQUE_SEP_CM away.
NCC_WIN = 13
MIN_NCC = 0.55
#Grey-level spread a window needs. Kept low on purpose: a face turned away from
#the light (an underside) is darker, so the same texture is fewer grey levels.
#At 4.0 the 4-sided pyramid's down-facing face lost most of its points and was
#missed; at 2.0 all four faces are found within 0.8°. The real guard against
#matching noise is MIN_NCC and MIN_GAP: noise doesn't correlate between photos.
MIN_STD = 2.0
MIN_GAP = 0.04
UNIQUE_SEP_CM = 4.0
#Context kept around the volume in the sweep crop (px at SWEEP_SCALE).
CROP_MARGIN = 40
#SIFT features are found at this scale; brute-force matches pass Lowe's ratio test.
FEATURE_SCALE = 0.5
RATIO = 0.8
#Wall homography: RANSAC tolerance (full-res px) and the support a frame needs.
WALL_RANSAC_PX = 3.0
MIN_WALL_INLIERS = 30
#Detections are grown by this much (full-res px) before "outside every
#detection" picks wall features.
DETECTION_DILATE_PX = 25
#A frame closer than this to the photo's camera gives no usable parallax; one
#further than this is a wrong pose, not a step.
MIN_BASELINE_CM = 5.0
MAX_BASELINE_CM = 500.0
MIN_FRAMES = 2
MAX_FRAMES = 12
#An outline smaller than this (full-res px^2) is no volume: a mis-tap, or a
#collinear / single-point polygon.
MIN_POLYGON_AREA_PX = 100.0
#Faces: RANSAC tolerance (cm), minimum points per face, the share of a
#plane's inliers that must form one patch, and the share of all points a face
#needs to count towards the depth.
PLANE_TOL_CM = 2.0
MIN_FACE_POINTS = 75
COMPACT_FRAC = 0.6
DEPTH_FACE_FRAC = 0.03
MAX_FACES = 10
RANSAC_ITERATIONS = 600
RANSAC_SAMPLE = 4000
#A plane within this of the wall, and parallel to it, is wall seen through
#the outline, not a face.
WALL_PLANE_H_CM = 4.0
WALL_PARALLEL_COS = 0.97

#Line-up (slice 5). Each burst photo gets a wall homography (photo -> frame):
#  - directly, when enough of the photo's wall features match it (an anchor), or
#  - through a posed neighbour (up to CHAIN_REACH photos away in the burst):
#    the neighbour -> frame homography on all features, tried for up to
#    CHAIN_PLANES planes, composed with the neighbour's own.
#Either way the guess is then refined against the photo: the frame is warped
#into the photo's view (so the wall looks as it does in the photo, however far
#round the user walked), and the photo's wall features are matched to it near
#where the guess puts them (GATE_COARSE_PX, then GATE_FINE_PX), together with
#the posed neighbours' wall features. The refined homography is kept only if
#it passes the pose check: MIN_WALL_INLIERS inliers, MIN_PHOTO_INLIERS of
#them straight from the photo (so chained errors can't drift unchecked), and
#the wall agreeing with the photo once warped. "Agreeing" is a peak test, not
#a level: a correct pose must beat the same pose nudged NCC_NUDGE_PX by
#MIN_NCC_PEAK. On trial 1 a level couldn't work - an oblique frame's warp is
#soft, so a correct pose scored 0.11-0.24 while a near-frontal pose 15 px off
#still scored up to 0.23 - but every correct pose beat its nudged copies by
#0.11 or more, and the nudged copies sat at -0.16..0.09.
ANCHOR_MIN_INLIERS = 12
GATE_COARSE_PX = 80.0
GATE_FINE_PX = 20.0
COARSE_RANSAC_PX = 8.0
CHAIN_RANSAC_PX = 8.0
CHAIN_PLANES = 3
CHAIN_REACH = 2
#How far past the photo's edges a neighbour's matches still count, as a
#fraction of the photo's size (slice 7d: matches beyond the photo).
BEYOND_PHOTO_FRAC = 1.0
#A match beyond the photo joins the fit only within this of the fit made
#inside the photo (first pass; then the fine RANSAC tolerance).
BEYOND_GUIDE_PX = 8.0
#Slice 7c-1: rounds of "line up again without a rejected lender, refit".
RELINE_ROUNDS = 2
#...and only for a frame whose inliers inside the photo lie in a strip: std
#across it under this fraction of the photo's shorter side (a uniform strip
#about 3.5x as wide). The 36 deg arc frame: a 33 px strip on a 1200 px photo.
NARROW_OVERLAP_FRAC = 0.05
MIN_PHOTO_INLIERS = 8
MIN_WALL_NCC = 0.08
MIN_NCC_PEAK = 0.06
NCC_NUDGE_PX = 12.0
MIN_NCC_PIXELS = 2000
#Joint pose (slice 7d, `_joint_pose`): one wall plane, a rigid pose per frame.
JOINT_PRIOR_DEG = 2.0            # how far the plane may tilt from the bolt grid's, softly
JOINT_HUBER_PX = 1.5
JOINT_ROUNDS = 3                 # fit, re-select inliers (WALL_RANSAC_PX), repeat
JOINT_ITERS = 12
#The guard: gross errors only. On trial 1 the rigid and 8-DoF poses of good
#frames differed by up to 21 cm (10%) and 7.6 deg.
JOINT_MAX_TURN_DIFF_DEG = 10.0
JOINT_MAX_BASELINE_DIFF_CM = 25.0
JOINT_MAX_BASELINE_DIFF_FRAC = 0.25
#Above this, the bolt grid and the burst photos disagree about the wall
#(`wall_plane_disagrees`). On trial 1 the fit moved the plane 0.9-5.0 deg on
#six scans and 18.9 on 113654, whose bolt-grid focal check was 2x off.
WALL_PLANE_DISAGREE_DEG = 8.0
#Not "too few wall inliers": the entry still shows the line-up's own
#wall_inliers and wall_ncc, which passed.
FEW_PLANE_INLIERS_REASON = "pose check: too few inliers on the shared wall plane"
PLANE_MISFIT_REASON = "pose check: the pose doesn't fit the shared wall plane"
TAINTED_REASON = "pose check: lined up through a frame that was rejected"
OFFER_BACK_REASON = "pose check: taking it back made another frame fail the shared wall plane"
BASELINE_LONG_REASON = "baseline too long"
#High-pass for the wall check (sigma, px at FEATURE_SCALE): lighting changes
#between views, texture doesn't.
NCC_HIGHPASS_SIGMA = 6.0
#Faces from the base outline (slice 7). Real volume faces are mostly smooth
#plastic with nothing for the sweep to match: on trial 1 only edges and ridges
#came back as 3D points, so planes fitted to dense points found few faces
#(synthetic faces are speckled, which is why that passed AC 1). A face that
#meets the wall is found from its base edge instead. The volume is convex, so
#the face's plane is the supporting plane through that edge: the steepest tilt
#up from the wall that the raised points beside the edge reach
#(BASE_TILT_PERCENTILE, against stray matches), refined to the median tilt of
#the points within SUPPORT_DEG of it. An outline edge only counts as a base
#edge when the sweep puts the points along it on the wall (a raised edge seen
#from the side, like a box's front edge from above, is not one). Faces that
#don't meet the wall still come from the dense plane fit below.
BASE_SIMPLIFY_FRAC = 0.03     # of the outline's perimeter (cv2.approxPolyDP)
MIN_BASE_EDGE_CM = 8.0
MIN_RAISED_CM = 1.5           # points this far off the wall count as raised
MIN_RAISED_FRAC = 0.1         # a volume with fewer of its points raised is flat: no faces
MIN_INSET_CM = 3.0            # raised points nearer the edge than this (in the wall plane) are ignored
BASE_TILT_PERCENTILE = 95
MIN_EDGE_POINTS = 20
SUPPORT_DEG = 4.0
EDGE_BAND_PX = 8.0            # full-res px inside the outline: the points that say if an edge is on the wall
MIN_EDGE_BAND_POINTS = 10
#The band's 25th-percentile height must be under this: a sloping face is a little
#off the wall even 8 px in, and stray matches sit high. Trial 1: base edges
#0-3 cm (the wedge's lower edges 7), raised outline edges 11-15 cm.
BASE_EDGE_LOW_PERCENTILE = 25
BASE_EDGE_MAX_H_CM = 8.0
DUPLICATE_FACE_DEG = 8.0      # a dense-fit face this close to a base-edge face is the same face
OUTSIDE_PROBE_PX = 6.0        # full-res px out from an outline edge's middle, to its outside

#No blur gate: tried in slice 5 (sharpness below a share of the burst's
#median), but trial 1's blurred and sharp frames overlap too much for any
#cut-off (28 vs 28-45 vs 55), and the pose check already decides.
#The wall mask is decided on a grid this coarse (full-res px).
MASK_STEP_PX = 16


#Focal length (slice 6). With no EXIF focal, phones' 26 mm equivalent is for
#the full 4:3 sensor, and a photo cropped to the screen's shape (the app's are
#1776 x 3840) keeps the sensor's long side. angle.focal_px spreads 26 mm over
#the CROP's diagonal instead: 2542 px where 2884 px is right, and with burst
#photos turned 30-45 deg that 13 % error broke the poses (trial 1). For a 4:3
#photo both give the same value. angle.focal_px itself is left alone: /detect
#uses it and must not change in this issue (spec AC 4).
SENSOR_LONG_SIDE_35MM = 0.8 * angle.DIAGONAL_35MM  # a 4:3 frame's long side, in 35 mm-equivalent mm
#The cross-check: oblique views of the square bolt grid fix the focal length
#(its two axes must come out the same length). Views turned less than this
#give no useful estimate.
FOCAL_CHECK_MIN_TURN_DEG = 15.0


def _focal_px(size, focal_35mm: float | None) -> float:
    if focal_35mm:
        return angle.focal_px(size, focal_35mm)  # EXIF's equivalent is for the image as recorded
    return angle.DEFAULT_FOCAL_35MM / SENSOR_LONG_SIDE_35MM * float(max(size))


def _focal_check(H_grid, size) -> float | None:
    """The focal length (px) at which the bolt grid's two axes come out the
    same length, for one view: H_grid maps grid units to that view's pixels.
    Assumes square pixels and the principal point at the centre."""
    w, h = size
    G = np.array([[1, 0, -w / 2], [0, 1, -h / 2], [0, 0, 1.0]]) @ H_grid
    (a1, b1, c1), (a2, b2, c2) = G[:, 0], G[:, 1]
    den = c2 * c2 - c1 * c1
    if abs(den) < 1e-12:
        return None
    f2 = (a1 * a1 + b1 * b1 - a2 * a2 - b2 * b2) / den
    return float(np.sqrt(f2)) if f2 > 0 else None


class ScanError(ValueError):
    """A scan that can't run, with a message fit for the user. `diagnostics`
    is the per-frame list (as in the result's `frame_diagnostics`) when the
    scan got as far as lining frames up, else None."""

    def __init__(self, message: str, diagnostics: list[dict] | None = None):
        super().__init__(message)
        self.diagnostics = diagnostics


def _gray(image: Image.Image) -> np.ndarray:
    return cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2GRAY)


def _polygon_mask(polygon_norm, size) -> np.ndarray:
    w, h = size
    pts = np.array([[float(p["x"]) * w, float(p["y"]) * h] for p in polygon_norm], np.float64)
    if len(pts) < 3 or not np.isfinite(pts).all():
        raise ScanError("The volume outline is not a polygon.")
    #A collinear or single-point outline still fills a line of pixels, so the
    #mask check below alone doesn't catch it. The hull's area, not the
    #polygon's: a self-crossing outline's lobes would cancel.
    if cv2.contourArea(cv2.convexHull(pts.astype(np.float32))) < MIN_POLYGON_AREA_PX:
        raise ScanError("The volume outline is empty.")
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(pts).astype(np.int32)], 1)
    if not mask.any():
        raise ScanError("The volume outline is empty.")
    return mask.astype(bool)


def _features(gray: np.ndarray):
    small = cv2.resize(gray, None, fx=FEATURE_SCALE, fy=FEATURE_SCALE, interpolation=cv2.INTER_AREA)
    keypoints, descriptors = cv2.SIFT_create(nfeatures=20000).detectAndCompute(small, None)
    xy = np.array([k.pt for k in keypoints], np.float64).reshape(-1, 2) / FEATURE_SCALE
    return xy, descriptors


def _match(des_a, des_b) -> np.ndarray:
    """Lowe-ratio matches a -> b. Brute force, not FLANN: FLANN's randomised
    trees draw on the C library's rand(), so the same scan gave different
    frames and faces from run to run (slice 4, 2026-11-27)."""
    if des_a is None or des_b is None or len(des_a) < 1 or len(des_b) < 2:
        return np.zeros((0, 2), int)
    bf = cv2.BFMatcher(cv2.NORM_L2)
    pairs = [(m[0].queryIdx, m[0].trainIdx)
             for m in bf.knnMatch(des_a.astype(np.float32), des_b.astype(np.float32), k=2)
             if len(m) == 2 and m[0].distance < RATIO * m[1].distance]
    return np.array(pairs, int).reshape(-1, 2)


def _photo_pose(lattice, centre_px, K, spacing_cm):
    """The photo's camera: R, t (camera <- wall cm), the panel and its homography."""
    homographies = scale.panel_homographies(lattice)
    if not homographies:
        return None
    idx, _ = scale.knn(np.asarray([centre_px], float), lattice.xy, volume.PANEL_NEIGHBOURS)
    near = [int(lattice.panel[i]) for i in idx[0] if i >= 0 and int(lattice.panel[i]) in homographies]
    if not near:
        return None
    panel = max(set(near), key=near.count)
    H = homographies[panel]
    A = np.linalg.inv(K) @ H
    l1, l2 = np.linalg.norm(A[:, 0]), np.linalg.norm(A[:, 1])
    if l1 < 1e-12 or l2 < 1e-12:
        return None
    s = 2.0 / (l1 + l2)
    r1, r2, t = s * A[:, 0], s * A[:, 1], s * A[:, 2]
    if t[2] < 0:
        r1, r2, t = -r1, -r2, -t
    U, _, Vt = np.linalg.svd(np.column_stack([r1, r2, np.cross(r1, r2)]))
    R = U @ Vt
    return {"R": R, "t": t * spacing_cm, "panel": panel, "axis_ratio": float(l1 / l2), "H": H}


def _sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian at FEATURE_SCALE: low = blurred (diagnostic only)."""
    small = cv2.resize(gray, None, fx=FEATURE_SCALE, fy=FEATURE_SCALE, interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(small, cv2.CV_64F).var())


def _pose_from_h(Kp, Kf, R, t, H):
    """A frame's R, t from the photo->frame wall homography H, decomposed with
    the photo's known wall plane: H = Kf (R + t n^T / d) Kp^-1."""
    n_c = R @ np.array([0.0, 0.0, 1.0])
    off = float((R.T @ t)[2])  # the wall in the photo's camera: n_c . X = off
    want = n_c * np.sign(off)  # cv2's normal convention: n . X = d > 0
    G = np.linalg.inv(Kf) @ H @ Kp
    _, Rs, ts, ns = cv2.decomposeHomographyMat(G, np.eye(3))
    k = int(np.argmax([float(n.ravel() @ want) for n in ns]))
    Rrel, trel = Rs[k], ts[k].ravel() * abs(off)
    Rf, tf = Rrel @ R, Rrel @ t + trel
    baseline = float(np.linalg.norm(-R.T @ t + Rf.T @ tf))
    turn = float(np.degrees(np.arccos(np.clip((np.trace(Rrel) - 1) / 2, -1.0, 1.0))))
    return {"R": Rf, "t": tf, "baseline_cm": baseline, "turn_deg": turn}


def _rot(v) -> np.ndarray:
    return cv2.Rodrigues(np.asarray(v, np.float64).reshape(3, 1))[0]


def _joint_pose(Kp, R, t, Kfs, f8, corrs, held=None):
    """Slice 7d: one wall plane for the whole scan and a rigid pose for every
    lined-up frame, fitted together to the line-up's wall inliers.

    A frame's own 8-DoF homography also fits the wall's tilt, so a frame
    that sees only a small patch of wall (the oblique end of an arc) can
    slide into a wrong pose that still warps the wall well. Sharing the plane
    stops that. The plane starts at the bolt grid's and may tilt (with a
    JOINT_PRIOR_DEG prior): on trial 1 the frames moved it 1-5 degrees.

    `f8` maps frame index -> that frame's pose decomposed from its 8-DoF
    homography (the start); `corrs` holds each frame's inliers (photo px,
    frame px). `held` {k: reason}: rejections carried in from an earlier fit;
    those frames start outside the fit and are offered back (slice 7c-1b).

    The guard drops the worst frame, refits, and repeats. Gross frames (a
    pose far from its homography's, or more than MAX_BASELINE_CM from the
    photo) go before frames that only lost inliers. Then every dropped frame
    (last dropped first), and then every held one, is offered back. It's
    kept only if the refit with it passes the guard for every frame. If not,
    its reason is the one its own offer-back check gave it, or
    OFFER_BACK_REASON when another frame failed instead.

    Returns a dict. `rejected` {k: reason} and `baseline_cm` (the
    shared-plane baseline of each frame rejected as too far) always hold.
    With a fit: the photo's new R, t (the wall still z = 0), `poses`
    {k: (R, t) in wall coordinates}, `plane_moved_deg`. Without one (nothing
    left to fit, the guard still failing with MIN_FRAMES left, or a
    non-finite fit), `poses` is None. Then frames this call dropped for too
    few inliers aren't rejected, gross ones stay rejected, and every frame
    not rejected keeps its own 8-DoF pose."""
    held = held or {}
    side = np.sign(float((R.T @ t)[2])) or 1.0
    off = abs(float((R.T @ t)[2]))
    n0 = R @ np.array([0.0, 0.0, 1.0]) * side
    a = np.array([1.0, 0, 0]) if abs(n0[0]) < 0.9 else np.array([0, 1.0, 0])
    e1 = np.cross(n0, a)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(n0, e1)
    Kp_inv = np.linalg.inv(Kp)
    prior = np.radians(JOINT_PRIOR_DEG)

    def normal(w):
        return _rot(w[0] * e1 + w[1] * e2) @ n0

    rejected = {}
    fittable = {k for k in f8 if corrs[k] is not None and len(corrs[k][0]) >= MIN_WALL_INLIERS}
    ks = [k for k in sorted(f8) if k not in held and k in fittable]
    for k in sorted(f8):
        if k not in ks:
            rejected[k] = held.get(k, FEW_PLANE_INLIERS_REASON)
    offer = [k for k in sorted(held, reverse=True) if k in fittable]
    dropped = {}   # k -> why, in drop order
    long_cm = {}   # shared-plane baselines of frames rejected as too long

    def no_fit():
        #The fits were abandoned. A frame dropped for too few inliers may only
        #have lost them to a gross frame, so it comes back; a gross frame
        #(misfit, too far) stays out (human, 2026-12-01).
        for k, why in dropped.items():
            if why == FEW_PLANE_INLIERS_REASON:
                rejected.pop(k, None)
            else:
                rejected[k] = why
        rejected.update({k: why for k, why in held.items() if k in f8})
        return {"rejected": rejected, "poses": None, "baseline_cm": long_cm}

    def fit(ks):
        """The plane (w) and each frame's rigid pose (q) fitted together, and
        each frame's inliers under them (sel)."""
        rays = {k: Kp_inv @ np.column_stack([corrs[k][0], np.ones(len(corrs[k][0]))]).T for k in ks}
        obs = {k: corrs[k][1] for k in ks}
        sel = {k: np.ones(len(obs[k]), bool) for k in ks}
        w = np.zeros(2)
        q = {}
        for k in ks:
            Rrel = f8[k]["R"] @ R.T
            q[k] = np.concatenate([cv2.Rodrigues(Rrel)[0].ravel(), f8[k]["t"] - Rrel @ t])

        def res(k, wk, qk, mask=None):
            r = rays[k] if mask is None else rays[k][:, mask]
            with np.errstate(divide="ignore", invalid="ignore"):
                X = r * (off / (normal(wk) @ r))
                P = Kfs[k] @ (_rot(qk[:3]) @ X + qk[3:, None])
                uv = (P[:2] / P[2]).T
            o = obs[k] if mask is None else obs[k][mask]
            return np.nan_to_num(uv - o, nan=1e6, posinf=1e6, neginf=-1e6).ravel()

        def cost(wk, qs):
            c = float(wk @ wk) / prior ** 2
            for k in ks:
                e = res(k, wk, qs[k], sel[k])
                c += float(np.sum(np.where(np.abs(e) <= JOINT_HUBER_PX, e * e,
                                           2 * JOINT_HUBER_PX * np.abs(e) - JOINT_HUBER_PX ** 2)))
            return c

        lam, h = 1e-3, 1e-6
        for _rnd in range(JOINT_ROUNDS):
            for _it in range(JOINT_ITERS):
                #Gauss-Newton on the Huber-weighted residuals: the plane's 2
                #parameters touch every frame, a frame's 6 only its own.
                P = 2 + 6 * len(ks)
                Hm, g = np.zeros((P, P)), np.zeros(P)
                Hm[:2, :2] += np.eye(2) / prior ** 2
                g[:2] += w / prior ** 2
                for i, k in enumerate(ks):
                    e = res(k, w, q[k], sel[k])
                    wt = np.where(np.abs(e) <= JOINT_HUBER_PX, 1.0, JOINT_HUBER_PX / np.maximum(np.abs(e), 1e-9))
                    J = np.zeros((len(e), 8))
                    for j in range(2):
                        d = np.zeros(2)
                        d[j] = h
                        J[:, j] = (res(k, w + d, q[k], sel[k]) - res(k, w - d, q[k], sel[k])) / (2 * h)
                    for j in range(6):
                        d = np.zeros(6)
                        d[j] = h
                        J[:, 2 + j] = (res(k, w, q[k] + d, sel[k]) - res(k, w, q[k] - d, sel[k])) / (2 * h)
                    #IRLS: the Huber cost's normal equations are J'WJ and J'We,
                    #so J and e each carry sqrt(W).
                    sw = np.sqrt(wt)
                    Jw = J * sw[:, None]
                    idx = np.r_[0:2, 2 + 6 * i: 8 + 6 * i]
                    Hm[np.ix_(idx, idx)] += Jw.T @ Jw
                    g[idx] += Jw.T @ (e * sw)
                try:
                    step = np.linalg.solve(Hm + lam * np.diag(np.diag(Hm) + 1e-12), -g)
                except np.linalg.LinAlgError:
                    break
                w1 = w + step[:2]
                q1 = {k: q[k] + step[2 + 6 * i: 8 + 6 * i] for i, k in enumerate(ks)}
                if cost(w1, q1) < cost(w, q):
                    w, q, lam = w1, q1, max(lam * 0.3, 1e-9)
                else:
                    lam *= 10
                if float(np.abs(step).max()) < 1e-8:
                    break
            for k in ks:
                sel[k] = np.linalg.norm(res(k, w, q[k]).reshape(-1, 2), axis=1) <= WALL_RANSAC_PX
        return w, q, sel

    def check(ks, q, sel):
        """The guard against gross errors: frames whose rigid pose is far from
        their own homography's or more than MAX_BASELINE_CM from the photo,
        or with too few inliers on the shared plane.
        [(gross?, how bad, k, reason)]: gross frames rank first (a gross
        frame can cost a good one its inliers, not the other way round).
        Within the gross ones, the furthest past its limit (the larger of
        the turn and centre ratios, or baseline / MAX_BASELINE_CM); within
        the few-inlier ones, the largest fraction of its correspondences lost."""
        bad = []
        for k in ks:
            #Compare the poses themselves, not the sizes of their turns and
            #baselines: a pose rolled 20 deg off its homography's can have a
            #turn of about the same size.
            Rrel, trel = _rot(q[k][:3]), q[k][3:]
            R8 = f8[k]["R"] @ R.T
            t8 = f8[k]["t"] - R8 @ t
            dR = Rrel.T @ R8
            turn_diff = float(np.degrees(np.arccos(np.clip((np.trace(dR) - 1) / 2, -1.0, 1.0))))
            centre_diff = float(np.linalg.norm(Rrel.T @ trel - R8.T @ t8))
            centre_lim = max(JOINT_MAX_BASELINE_DIFF_CM, JOINT_MAX_BASELINE_DIFF_FRAC * f8[k]["baseline_cm"])
            baseline = float(np.linalg.norm(Rrel.T @ trel))
            #Written as "not within" so a non-finite pose counts as a misfit.
            if not (turn_diff <= JOINT_MAX_TURN_DIFF_DEG and centre_diff <= centre_lim):
                how = max(turn_diff / JOINT_MAX_TURN_DIFF_DEG, centre_diff / centre_lim)
                bad.append((True, how if np.isfinite(how) else np.inf, k, PLANE_MISFIT_REASON))
            elif baseline > MAX_BASELINE_CM:
                bad.append((True, baseline / MAX_BASELINE_CM, k, BASELINE_LONG_REASON))
            elif sel[k].sum() < MIN_WALL_INLIERS:
                bad.append((False, 1.0 - float(sel[k].mean()), k, FEW_PLANE_INLIERS_REASON))
        return bad

    def reject(b):
        _gross, how, k, why = b
        rejected[k] = why
        if why == BASELINE_LONG_REASON:  # so the diagnostics show the baseline that was too long
            long_cm[k] = how * MAX_BASELINE_CM
        else:
            long_cm.pop(k, None)

    #Slice 7c-1: one frame is dropped per pass (the worst), then the rest are
    #refitted, so a gross frame can't drag a good one over the limits with it.
    #Dropping stops at MIN_FRAMES; then there's no fit (the rest keep their
    #own poses). Frames dropped along the way, then held ones, are offered
    #back at the end (slice 7c-1b).
    while True:
        if not ks:
            return no_fit()
        w, q, sel = fit(ks)
        bad = check(ks, q, sel)
        if not bad:
            break
        if len(ks) <= MIN_FRAMES:
            return no_fit()
        worst = max(bad, key=lambda b: (b[0], b[1], -b[2]))
        k = worst[2]
        reject(worst)
        dropped[k] = worst[3]
        ks.remove(k)
    for k in [*reversed(dropped), *offer]:
        trial = sorted(ks + [k])
        w2, q2, sel2 = fit(trial)
        fails = check(trial, q2, sel2)
        if not fails:
            ks, w, q, sel = trial, w2, q2, sel2
            del rejected[k]
            long_cm.pop(k, None)
        else:
            own = [b for b in fails if b[2] == k]
            if own:
                reject(own[0])
            else:
                rejected[k] = OFFER_BACK_REASON
    if not np.all(np.isfinite(w)) or not all(np.all(np.isfinite(q[k])) for k in ks):
        return no_fit()
    n = normal(w)
    ax = np.cross(n0, n)
    sa = float(np.linalg.norm(ax))
    Q = np.eye(3) if sa < 1e-12 else _rot(ax / sa * np.arctan2(sa, float(n0 @ n)))
    Rp, tp = Q @ R, Q @ t  # same distance to the wall, the wall turned onto the new plane
    poses = {}
    for k in ks:
        Rrel, trel = _rot(q[k][:3]), q[k][3:]
        poses[k] = (Rrel @ Rp, Rrel @ tp + trel)
    return {"R": Rp, "t": tp, "poses": poses, "rejected": rejected, "baseline_cm": long_cm,
            "plane_moved_deg": float(np.degrees(np.arctan2(sa, float(n0 @ n))))}



def _wall_mask(size, lattice, panel, excluded) -> np.ndarray:
    """Photo pixels on the volume's panel (most of the 6 nearest bolts are on
    it), outside `excluded`. Decided on a MASK_STEP_PX grid."""
    w, h = size
    gy, gx = np.mgrid[0:h:MASK_STEP_PX, 0:w:MASK_STEP_PX]
    nn, _ = scale.knn(np.column_stack([gx.ravel(), gy.ravel()]).astype(float), lattice.xy, 6)
    valid = nn >= 0
    same = (lattice.panel[np.where(valid, nn, 0)] == panel) & valid
    on = (same.sum(1) > 0.5 * valid.sum(1)) & valid.any(1)
    coarse = on.reshape(gy.shape).astype(np.uint8)
    return cv2.resize(coarse, (w, h), interpolation=cv2.INTER_NEAREST).astype(bool) & ~excluded


def _to(H, xy) -> np.ndarray:
    xy = np.asarray(xy, np.float64).reshape(-1, 1, 2)
    if not len(xy):
        return xy.reshape(0, 2)
    return cv2.perspectiveTransform(xy, H).reshape(-1, 2)


def _gated(xa, da, xb, db, gate) -> np.ndarray:
    """Matches a -> b where a's points are already in b's coordinates: only b's
    features within `gate` px are candidates, and the best must pass the ratio
    test against the second best of those. Brute force per cell, deterministic."""
    if len(xa) == 0 or len(xb) < 2 or da is None or db is None:
        return np.zeros((0, 2), int)
    cell_b = np.floor(xb / gate).astype(np.int64)
    order = np.lexsort((cell_b[:, 1], cell_b[:, 0]))
    cells = {}
    for j in order:
        cells.setdefault((int(cell_b[j, 0]), int(cell_b[j, 1])), []).append(j)
    out = []
    da, db = da.astype(np.float32), db.astype(np.float32)
    for i, (cx, cy) in enumerate(np.floor(xa / gate).astype(np.int64)):
        cand = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in cells.get((int(cx) + dx, int(cy) + dy), ())]
        if not cand:
            continue
        cand = np.array(cand)
        cand = cand[np.hypot(*(xb[cand] - xa[i]).T) <= gate]
        if not len(cand):
            continue
        dist = np.linalg.norm(db[cand] - da[i], axis=1)
        o = np.argsort(dist, kind="stable")
        if len(o) >= 2 and dist[o[0]] >= RATIO * dist[o[1]]:
            continue
        out.append((i, int(cand[o[0]])))
    return np.array(out, int).reshape(-1, 2)


def _rectify(fgray, H, size):
    """The frame warped into the photo's view through H (photo -> frame), at
    FEATURE_SCALE, with its valid-pixel mask."""
    w, h = size
    S = np.diag([FEATURE_SCALE, FEATURE_SCALE, 1.0])
    M = H @ np.linalg.inv(S)
    out = (int(round(w * FEATURE_SCALE)), int(round(h * FEATURE_SCALE)))
    rect = cv2.warpPerspective(fgray, M, out, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    valid = cv2.warpPerspective(np.full_like(fgray, 255), M, out, flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
    return rect, valid


def _highpass(img: np.ndarray) -> np.ndarray:
    img = img.astype(np.float32)
    return img - cv2.GaussianBlur(img, (0, 0), NCC_HIGHPASS_SIGMA)


def _wall_ncc(ctx, fgray, H) -> tuple[float, float] | None:
    """Agreement of the plain wall around the volume, the photo against the
    frame warped into the photo's view through H: (NCC at H, its lead over H
    nudged NCC_NUDGE_PX up / down / left / right in the frame). None with too
    little wall in view."""
    def ncc(Hx, m=None):
        rect, valid = _rectify(fgray, Hx, ctx["size"])
        if m is None:
            m = ctx["wall_small"] & (cv2.erode(valid, np.ones((5, 5), np.uint8)) > 0)
            if m.sum() < MIN_NCC_PIXELS:
                return None, m
        a, b = ctx["photo_hp"][m], _highpass(rect)[m]
        a, b = a - a.mean(), b - b.mean()
        return float((a * b).mean() / (a.std() * b.std() + 1e-6)), m

    at, m = ncc(H)
    if at is None:
        return None
    s = NCC_NUDGE_PX
    nudged = [ncc(np.array([[1, 0, dx], [0, 1, dy], [0, 0, 1.0]]) @ H, m)[0]
              for dx, dy in ((s, 0), (-s, 0), (0, s), (0, -s))]
    return at, at - max(nudged)


def _refine(ctx, k, Hpred, Hs, gate, tol):
    """Photo -> frame k homography from (a) the photo's wall features against
    the frame warped into the photo's view by Hpred, and (b) posed neighbours'
    wall features against frame k, all in photo coordinates. Returns (H, counts)."""
    size, (xk, dk) = ctx["size"], ctx["feats"][k]
    A, B, from_photo, out, src = [], [], [], [], []
    rect, valid = _rectify(ctx["grays"][k], Hpred, size)
    kp, des = cv2.SIFT_create(nfeatures=20000).detectAndCompute(rect, valid)
    if des is not None and len(kp):
        xr = np.array([p.pt for p in kp], np.float64) / FEATURE_SCALE
        M = _gated(ctx["xy_w"], ctx["des_w"], xr, des, gate)
        if len(M):
            A.append(ctx["xy_w"][M[:, 0]])
            B.append(_to(Hpred, xr[M[:, 1]]))
            from_photo.append(np.ones(len(M), bool))
            out.append(np.zeros(len(M), bool))
            src.append(np.full(len(M), -1))
    w, h = size
    for j in range(max(0, k - CHAIN_REACH), min(len(Hs), k + CHAIN_REACH + 1)):
        if j == k or Hs[j] is None:
            continue
        xj, dj = ctx["feats"][j]
        try:
            back = _to(np.linalg.inv(Hs[j]), xj)  # frame j's features in photo px
        except np.linalg.LinAlgError:
            continue  # a degenerate neighbour can't lend matches
        finite = np.isfinite(back).all(axis=1)
        ij = np.zeros((len(back), 2), int)
        ij[finite] = np.clip(np.round(back[finite]), -1e6, 1e6).astype(int)
        inside = finite & (ij[:, 0] >= 0) & (ij[:, 1] >= 0) & (ij[:, 0] < w) & (ij[:, 1] < h)
        on_wall = np.zeros(len(xj), bool)
        on_wall[inside] = ctx["wall_mask"][ij[inside, 1], ij[inside, 0]]
        #Slice 7d: beyond the photo's edges there's no wall mask, but the wall
        #plane carries on, so a neighbour's matches there still pin down an
        #oblique frame that shares only a strip with the photo. They only
        #refine the fit made inside the photo (below): unchecked, they can
        #outvote it, e.g. with the next panel at a panel join.
        mx, my = BEYOND_PHOTO_FRAC * w, BEYOND_PHOTO_FRAC * h
        beyond = (finite & ~inside & (back[:, 0] >= -mx) & (back[:, 1] >= -my)
                  & (back[:, 0] < w + mx) & (back[:, 1] < h + my))
        use = on_wall | beyond
        if not use.any():
            continue
        M = _gated(_to(Hpred, back[use]), dj[use], xk, dk, gate)
        if len(M):
            A.append(back[use][M[:, 0]])
            B.append(xk[M[:, 1]])
            from_photo.append(np.zeros(len(M), bool))
            out.append(beyond[use][M[:, 0]])
            src.append(np.full(len(M), j))
    if not A:
        return None, {"inliers": 0, "photo_inliers": 0}
    A, B = np.vstack(A), np.vstack(B)
    from_photo, out, src = np.concatenate(from_photo), np.concatenate(out), np.concatenate(src)
    if (~out).sum() < MIN_WALL_INLIERS:
        return None, {"inliers": 0, "photo_inliers": 0}
    H, inl = cv2.findHomography(A[~out], B[~out], cv2.RANSAC, tol)
    if H is None or inl is None:
        return None, {"inliers": 0, "photo_inliers": 0}
    ransac_inl = inl.ravel().astype(bool)
    inl = np.zeros(len(A), bool)
    inl[~out] = ransac_inl
    if out.any() and _narrow(A[inl], min(w, h)):
        #Guided: take the matches beyond the photo that agree with the fit
        #inside it, refit on both, repeat with the tighter tolerance. Only
        #for a frame whose overlap with the photo is a narrow strip, which
        #lets its homography slide; elsewhere the fit stays inside the photo,
        #where one homography fits best (lens distortion grows towards the
        #edges, and on trial 1 borderline frames lost photo inliers).
        for guide in (max(BEYOND_GUIDE_PX, tol), tol):
            r = np.linalg.norm(_to(H, A) - B, axis=1)
            sel = (inl & ~out) | (out & (r <= guide))
            if sel.sum() < 4:
                break
            H1, _ = cv2.findHomography(A[sel], B[sel], 0)
            if H1 is None:
                break
            H = H1
        inl = np.linalg.norm(_to(H, A) - B, axis=1) <= tol
    return H, {"inliers": int(inl.sum()), "photo_inliers": int((inl & from_photo).sum()), "_corr": (A[inl], B[inl]),
               "_lenders": {int(j) for j in np.unique(src[inl]) if j >= 0}}


def _narrow(pts, photo_min_side) -> bool:
    """True when photo points lie in a strip: their spread across its
    narrowest direction (std) is under NARROW_OVERLAP_FRAC of the photo's
    shorter side. Such a frame's homography is poorly pinned down."""
    if len(pts) < 3:
        return True
    s = np.linalg.svd(pts - pts.mean(axis=0), compute_uv=False)
    return float(s[-1] / np.sqrt(len(pts))) < NARROW_OVERLAP_FRAC * photo_min_side


def _try_frame(ctx, k, Hpred, Hs):
    """Refine a guess for frame k (coarse, then fine) and run the pose check.
    Returns (H or None, info)."""
    H1, c1 = _refine(ctx, k, Hpred, Hs, GATE_COARSE_PX, COARSE_RANSAC_PX)
    if H1 is None or c1["inliers"] < MIN_WALL_INLIERS:
        return None, {"reason": "too few wall inliers", "wall_inliers": c1["inliers"]}
    H2, c2 = _refine(ctx, k, H1, Hs, GATE_FINE_PX, WALL_RANSAC_PX)
    info = {"wall_inliers": c2["inliers"], "photo_inliers": c2["photo_inliers"]}
    if H2 is None or c2["inliers"] < MIN_WALL_INLIERS:
        return None, {**info, "reason": "too few wall inliers"}
    if c2["photo_inliers"] < MIN_PHOTO_INLIERS:
        return None, {**info, "reason": "pose check: too few matches with the photo"}
    check = _wall_ncc(ctx, ctx["grays"][k], H2)
    if check is not None:
        info.update(wall_ncc=round(check[0], 2), wall_ncc_peak=round(check[1], 2))
    if check is None or check[0] < MIN_WALL_NCC or check[1] < MIN_NCC_PEAK:
        #Not trusted for the sweep, but close enough to chain the next frame
        #from: that frame is checked against the photo on its own.
        return None, {**info, "reason": "pose check: the wall doesn't agree with the photo", "_link": H2}
    return H2, {**info, "_corr": c2["_corr"], "_lenders": c2["_lenders"]}


#How far an attempt got through the pose check, so an unused frame reports
#its best attempt (spec, slice 7b: one attempt per entry, never a mix).
_STAGE = {"too few wall matches": 0, "too few wall inliers": 1,
          "pose check: too few matches with the photo": 2,
          "pose check: the wall doesn't agree with the photo": 3}


def _line_up(ctx):
    """Photo -> frame wall homographies (None where a frame can't be lined up)
    and per-frame line-up info. Anchors first, then chains outwards. A frame
    that failed only the wall check still serves as a link in a chain.
    Each frame's info describes one attempt: the one that lined it up; else
    the one whose pose became its chain link; else the one that got furthest.
    Also returns each lined-up frame's wall inliers (photo px, frame px), for
    the joint pose fit, and the neighbours that lent it matches (slice 7c-1)."""
    n = len(ctx["grays"])
    Hs, links, corrs = [None] * n, [None] * n, [None] * n
    lenders = [set() for _ in range(n)]
    matches = [0] * n
    attempt = [{"reason": "too few wall matches", "linked_from": None} for _ in range(n)]
    locked = [False] * n           # the recorded attempt is final (used, or it gave the link)

    def better(new, old):
        a, b = _STAGE.get(new.get("reason"), 0), _STAGE.get(old.get("reason"), 0)
        return a > b or (a == b and new.get("wall_inliers", 0) > old.get("wall_inliers", 0))

    def settle(k, Hk, more, linked_from):
        link = more.pop("_link", None)
        corr = more.pop("_corr", None)
        lent = more.pop("_lenders", set())
        rec = {**more, "linked_from": linked_from}
        if Hk is not None:
            Hs[k] = links[k] = Hk
            corrs[k] = corr
            lenders[k] = set(lent)
            rec.pop("reason", None)
            attempt[k], locked[k] = rec, True
        elif link is not None and links[k] is None:
            links[k] = link
            attempt[k], locked[k] = rec, True
        elif not locked[k] and better(rec, attempt[k]):
            attempt[k] = rec

    for k in range(n):
        xk, dk = ctx["feats"][k]
        M = _match(ctx["des_w"], dk)
        matches[k] = int(len(M))
        if len(M) < ANCHOR_MIN_INLIERS:
            continue
        H, inl = cv2.findHomography(ctx["xy_w"][M[:, 0]], xk[M[:, 1]], cv2.RANSAC, WALL_RANSAC_PX)
        anchor_inliers = 0 if inl is None else int(inl.sum())
        if H is None or anchor_inliers < ANCHOR_MIN_INLIERS:
            settle(k, None, {"reason": "too few wall inliers", "wall_inliers": anchor_inliers}, None)
            continue
        settle(k, *_try_frame(ctx, k, H, Hs), None)
    tried = set()
    changed = True
    while changed:
        changed = False
        for k in range(n):
            if Hs[k] is not None:
                continue
            reach = sorted(range(max(0, k - CHAIN_REACH), min(n, k + CHAIN_REACH + 1)), key=lambda j: (abs(j - k), j))
            #Retry a pair only when more of k's neighbours have been lined up since.
            support = sum(Hs[j] is not None for j in reach)
            for j in reach:
                if j == k or links[j] is None or (j, k, support) in tried:
                    continue
                tried.add((j, k, support))
                (xj, dj), (xk, dk) = ctx["feats"][j], ctx["feats"][k]
                M = _match(dj, dk)
                a, b = (xj[M[:, 0]], xk[M[:, 1]]) if len(M) else (np.zeros((0, 2)), np.zeros((0, 2)))
                for _ in range(CHAIN_PLANES):
                    if len(a) < MIN_WALL_INLIERS:
                        break
                    Hjk, inl = cv2.findHomography(a, b, cv2.RANSAC, CHAIN_RANSAC_PX)
                    if Hjk is None or inl is None or int(inl.sum()) < MIN_WALL_INLIERS:
                        break
                    had_link = links[k] is not None
                    settle(k, *_try_frame(ctx, k, Hjk @ links[j], Hs), j)
                    if Hs[k] is not None or (links[k] is not None and not had_link):
                        changed = True
                    if Hs[k] is not None:
                        break
                    keep = ~inl.ravel().astype(bool)
                    a, b = a[keep], b[keep]
                if Hs[k] is not None:
                    break
    info = [{"wall_matches": matches[k], **attempt[k]} for k in range(n)]
    return Hs, corrs, info, lenders


def _segment_distance(px: np.ndarray, p: np.ndarray, q: np.ndarray) -> np.ndarray:
    d = q - p
    t = np.clip(((px - p) @ d) / max(float(d @ d), 1e-9), 0.0, 1.0)
    return np.linalg.norm(px - (p + t[:, None] * d), axis=1)


def _base_edge_faces(mask, X, hh, px, backproject, side) -> list[dict]:
    """Faces through the base outline's edges (see BASE_SIMPLIFY_FRAC).
    X: confident 3D points (wall frame, cm), hh their heights off the wall, px
    their full-res photo pixels. `backproject(px, h)` gives wall-frame points.
    Each edge's face uses only the points nearest that edge in the photo (its
    region: for a pyramid or a wedge, the volume split along its ridges), so
    another face's ridge can't lend it a tilt.
    Returns [{"n": outward normal (wall frame), "support": point indices,
    "region": point indices, "base_px": the edge's two photo pixels, "alpha": tilt (deg)}]."""
    cs, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cs or len(X) == 0:
        return []
    c = max(cs, key=cv2.contourArea)
    poly = cv2.approxPolyDP(c, BASE_SIMPLIFY_FRAC * cv2.arcLength(c, True), True).reshape(-1, 2).astype(float)
    if len(poly) < 3:
        return []
    B = backproject(poly, np.zeros(len(poly)))
    centre = B.mean(0)
    #Shoelace: the sign of the simplified outline's area gives its winding,
    #so each edge's outward side (slice 7c-1; concave outlines too).
    xs, ys = poly[:, 0], poly[:, 1]
    winding = float(np.sign(np.sum(xs * np.roll(ys, -1) - np.roll(xs, -1) * ys)))
    z_hat = np.array([0.0, 0.0, side])
    z = X @ z_hat
    raised = hh >= MIN_RAISED_CM
    edges = [(poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly))]
    nearest = np.argmin(np.column_stack([_segment_distance(px, p, q) for p, q in edges]), axis=1)
    out = []
    for i, (p, q) in enumerate(edges):
        a, b = B[i], B[(i + 1) % len(B)]
        length = float(np.linalg.norm(b - a))
        if length < MIN_BASE_EDGE_CM:
            continue
        #On the wall? The confident points in a band just inside this edge.
        band = (nearest == i) & (_segment_distance(px, p, q) <= EDGE_BAND_PX)
        if (band.sum() < MIN_EDGE_BAND_POINTS
                or float(np.percentile(hh[band], BASE_EDGE_LOW_PERCENTILE)) > BASE_EDGE_MAX_H_CM):
            continue
        u = (b - a) / length
        m = np.cross(u, z_hat)
        m /= np.linalg.norm(m)
        #m points out of the volume: the edge's outward side from the
        #outline's winding (right for concave outlines too); the centroid if
        #the outline has no area.
        out_side = _outside_sign(winding, p, q)
        if out_side is not None:
            o = backproject(((p + q) / 2 + out_side)[None], np.zeros(1))[0]
            if (o - (a + b) / 2) @ m < 0:
                m = -m
        elif (centre - a) @ m > 0:
            m = -m
        inset = -((X - a) @ m)
        region = np.nonzero(nearest == i)[0]
        idx = region[raised[region] & (inset[region] > MIN_INSET_CM)]
        if len(idx) < MIN_EDGE_POINTS:
            continue
        tilt = np.degrees(np.arctan2(z[idx], inset[idx]))
        alpha0 = float(np.percentile(tilt, BASE_TILT_PERCENTILE))
        sup = np.abs(tilt - alpha0) <= SUPPORT_DEG
        if not sup.any():
            continue
        alpha = float(np.median(tilt[sup]))
        v = -m + np.tan(np.radians(alpha)) * z_hat
        n = np.cross(u, v / np.linalg.norm(v))
        n /= np.linalg.norm(n)
        if n @ m < 0:
            n = -n
        #Only the support is taken from the dense fit, not the region or the
        #points on this plane: taking more (tried in slice 7b) dropped the
        #synthetic wedge's accurate dense-fit face and broke AC 1.
        out.append({"n": n, "support": idx[sup], "region": region, "base_px": np.array([p, q]), "alpha": alpha})
    return out


def _outside_sign(winding, p, q, step=OUTSIDE_PROBE_PX):
    """The photo-pixel offset from edge pq's middle to its outside, for an
    edge of an outline whose shoelace area has sign `winding` (vertices in
    order p -> q). With a positive area the inside is on the edge's left (in
    x, y), so the outside is on its right. None for a zero-area outline or a
    zero-length edge."""
    d = np.asarray(q, float) - np.asarray(p, float)
    norm = float(np.hypot(*d))
    if norm < 1e-9 or winding == 0:
        return None
    return np.array([d[1], -d[0]]) / norm * step * winding


def _box(x):
    return cv2.boxFilter(x, cv2.CV_32F, (NCC_WIN, NCC_WIN))


def _sweep(A, x0, y0, Kp, R, t, frames):
    """Mean NCC over frames, per height, for the photo crop A (at SWEEP_SCALE);
    -2 where fewer than half the frames that see a pixel at any height see
    it at that height (slice 7c-2)."""
    S = np.diag([SWEEP_SCALE, SWEEP_SCALE, 1.0])
    T = np.array([[1, 0, x0], [0, 1, y0], [0, 0, 1.0]])
    Ka_inv = np.linalg.inv(S @ Kp)
    mA = _box(A)
    vA = _box(A * A) - mA ** 2
    hs = np.arange(0.0, H_MAX_CM + 1e-9, H_STEP_CM)
    total = np.zeros((len(hs),) + A.shape, np.float32)
    count = np.zeros((len(hs),) + A.shape, np.float32)
    n_seen = np.zeros(A.shape, np.float32)  # distinct frames that see each pixel at any height
    n_c = R @ np.array([0.0, 0.0, 1.0])
    off = float((R.T @ t)[2])
    side = float(np.sign((-R.T @ t)[2]))  # +1 when the cameras are on the wall frame's +z side
    for f in frames:
        B = f["small"]
        ones = np.ones_like(B)
        Kb = S @ f["K"]
        Rrel = f["R"] @ R.T
        trel = f["t"] - Rrel @ t
        seen = np.zeros(A.shape, bool)
        for i, h in enumerate(hs):
            d = side * h + off
            H = Kb @ (Rrel + np.outer(trel, n_c) / d) @ Ka_inv @ T
            Bw = cv2.warpPerspective(B, H, A.shape[::-1], flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            valid = cv2.warpPerspective(ones, H, A.shape[::-1], flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
            mB = _box(Bw)
            vB = _box(Bw * Bw) - mB ** 2
            ncc = (_box(A * Bw) - mA * mB) / np.sqrt(np.maximum(vA * vB, 1e-6))
            ok = (_box(valid) > 0.99) & (vB > MIN_STD ** 2)
            total[i] += np.where(ok, ncc, 0)
            count[i] += ok
            seen |= ok
        n_seen += seen
    #A height only counts where at least half the frames that see this pixel
    #at any height see it: otherwise the frames that would contradict it are
    #out of view, and the best of a few single-frame scores wins by chance
    #(the wedge's arc sweep: 86-89 cm points on a 30 cm volume, seen by 2 of
    #6 frames, took over a face's tilt; slice 7c-2).
    mean = np.where((count > 0) & (2 * count >= n_seen), total / np.maximum(count, 1), -2.0)
    return hs, mean, np.sqrt(np.maximum(vA, 0)), side


def _fit_plane(P, rng):
    """RANSAC plane. Candidates are scored on a random sample of at most
    RANSAC_SAMPLE points (the full set was 35 s of a 70 s scan at 100k
    points); the winner then takes its inliers from every point."""
    sample = P if len(P) <= RANSAC_SAMPLE else P[rng.choice(len(P), RANSAC_SAMPLE, replace=False)]
    best, best_count = None, -1
    for _ in range(RANSAC_ITERATIONS):
        s3 = sample[rng.choice(len(sample), 3, replace=False)]
        n = np.cross(s3[1] - s3[0], s3[2] - s3[0])
        norm = np.linalg.norm(n)
        if norm < 1e-6:
            continue
        n = n / norm
        count = int((np.abs((sample - s3[0]) @ n) < PLANE_TOL_CM).sum())
        if count > best_count:
            best, best_count = (s3[0], n), count
    if best is None:
        return None
    inl = np.abs((P - best[0]) @ best[1]) < PLANE_TOL_CM
    if inl.sum() < MIN_FACE_POINTS:
        return None
    Q = P[inl]
    c = Q.mean(0)
    return c, np.linalg.svd(Q - c, full_matrices=False)[2][2]


#Angle bands (spec decision "Redesign: tap each face", 2026-12-07): degrees from vertical, + overhang / - slab.
BANDS = ((-45.0, "steep slab"), (-15.0, "slab"), (15.0, "vertical"), (45.0, "overhang"), (float("inf"), "roof"))


def _outline_faces(face_outlines, size, Kp, R, t, posed, source, frames, g, wall_n, scale_ok):
    """Faces from outlines (slice 14) in place of the sweep. face_outlines[image][face] is a list of
    [x, y, guessed] corners normalised on the upright image; image is "photo" or "frame_NN", NN the
    frame's index in the burst as sent. Faces not outlined in the photo are left out. Returns the faces
    (angle, band, confidence, outline on the photo), the depth (the largest corner height, in cm) and the
    cameras used (wall frame, cm)."""
    cams = [{"K": Kp, "R": R, "t": t}] + [{"K": p["K"], "R": p["R"], "t": p["t"]} for p in posed]
    sizes = [size] + [frames[p["k"]].size for p in posed]
    keys = ["photo"] + [f"frame_{source[p['k']]:02d}" for p in posed]

    def entry(key, name, sz):
        pts = face_outlines.get(key, {}).get(name)
        if not pts:
            return None
        a = np.asarray(pts, float)
        return {"corners": a[:, :2] * sz, "guessed": a[:, 2].astype(bool)}

    names = [n for n, pts in face_outlines.get("photo", {}).items() if pts]
    solved = face_planes.solve_faces(cams, {n: [entry(k, n, s) for k, s in zip(keys, sizes)] for n in names})
    faces, heights = [], []
    for name, r in solved.items():
        face = {"name": name, "outline": [{"x": x, "y": y} for x, y, _ in face_outlines["photo"][name]],
                "steepness_deg": None, "facing": None, "facing_deg": None, "band": None, "method": r["method"],
                "views": r["views"], "uncertainty_deg": r["uncertainty_deg"], "residual_px": r["residual_px"],
                "low_confidence": r["low_confidence"], "reason": r["reason"]}
        if r["normal"] is not None:
            d = volume.describe_face(R @ r["normal"], wall_n, g)
            band = next(b for top, b in BANDS if d["steepness_deg"] < top)
            face.update(steepness_deg=d["steepness_deg"], facing=d["facing"], facing_deg=d["facing_deg"], band=band)
            heights.extend(np.abs(r["corners_cm"][:, 2]))
        faces.append(face)
    depth = round(float(max(heights)), 1) if heights and scale_ok else None
    #The poses, for the slice 13 check (rotation error between burst photos); plain lists for JSON.
    cameras = [{"image": k, **{m: np.asarray(c[m]).tolist() for m in ("K", "R", "t")}} for k, c in zip(keys, cams)]
    return faces, depth, cameras


def scan_volume(photo: Image.Image, frames: list[Image.Image], volume_polygon, detections: list[dict],
                gravity_reading=None, focal_35mm: float | None = None, bolt_spacing_cm: float = 25.0,
                face_outlines: dict | None = None) -> dict:
    """Face angles of one volume from an upright photo and an upright burst.

    `volume_polygon` is the volume's outline, normalised on the photo;
    `detections` are /detect's (to keep bolt and wall features off holds).
    `face_outlines` (slice 14), when given, replaces the automatic faces: see _outline_faces.
    Raises ScanError when the scan can't run.
    """
    started = time.perf_counter()
    if len(frames) < MIN_FRAMES:
        raise ScanError(f"Need at least {MIN_FRAMES} burst photos, got {len(frames)}.")
    source = list(range(len(frames)))  # each frame's index in the burst as sent
    if len(frames) > MAX_FRAMES:  # evenly spread, keeping both ends of the step
        source = [int(i) for i in np.unique(np.round(np.linspace(0, len(frames) - 1, MAX_FRAMES)).astype(int))]
        frames = [frames[i] for i in source]
    size = photo.size
    mask = _polygon_mask(volume_polygon, size)
    Kp = volume.camera_matrix(size, _focal_px(size, focal_35mm))
    gray = _gray(photo)

    found = bolts.detect_bolt_holes(photo, detections)
    if len(found) < 6:
        raise ScanError("No bolt holes found around the volume.")
    lattice = scale.fit_lattice(np.array([[b["x"] * size[0], b["y"] * size[1]] for b in found]))
    ys, xs = np.nonzero(mask)
    pose = _photo_pose(lattice, np.array([xs.mean(), ys.mean()]), Kp, bolt_spacing_cm)
    if pose is None:
        raise ScanError("No bolt grid next to the volume.")
    R, t = pose["R"], pose["t"]

    #Wall features: outside every detection (grown), on the volume's panel.
    any_det = np.zeros((size[1], size[0]), np.uint8)
    for d in detections:
        pts = np.array([[p["x"] * size[0], p["y"] * size[1]] for p in d.get("polygon", [])], np.int32)
        if len(pts) >= 3:
            cv2.fillPoly(any_det, [pts], 1)
    any_det = cv2.dilate(any_det | mask.astype(np.uint8),
                         np.ones((2 * DETECTION_DILATE_PX + 1,) * 2, np.uint8)).astype(bool)
    wall_mask = _wall_mask(size, lattice, pose["panel"], any_det)
    xy_p, des_p = _features(gray)
    ij = np.clip(np.round(xy_p).astype(int), 0, [size[0] - 1, size[1] - 1])
    wall_p = wall_mask[ij[:, 1], ij[:, 0]]
    #Only the photo's wall features are matched: the ratio test looks at the
    #frame's features, so dropping the others changes no match, and it keeps
    #the brute-force matcher fast.
    small_size = (int(round(size[0] * FEATURE_SCALE)), int(round(size[1] * FEATURE_SCALE)))
    grays = [_gray(f) for f in frames]
    ctx = {"size": size, "wall_mask": wall_mask, "xy_w": xy_p[wall_p],
           "des_w": des_p[wall_p] if des_p is not None else None,
           "wall_small": cv2.resize(wall_mask.astype(np.uint8), small_size, interpolation=cv2.INTER_NEAREST).astype(bool),
           "photo_hp": _highpass(cv2.resize(gray, small_size, interpolation=cv2.INTER_AREA)),
           "grays": grays, "feats": [_features(g) for g in grays]}
    Hs, corrs, lineup, lenders = _line_up(ctx)

    sharp = [_sharpness(g) for g in grays]
    Kfs = [volume.camera_matrix(f.size, _focal_px(f.size, focal_35mm)) for f in frames]
    f8 = {}
    for k in range(len(frames)):
        if Hs[k] is not None:
            fp = _pose_from_h(Kp, Kfs[k], R, t, Hs[k])
            if np.isfinite(fp["baseline_cm"]) and np.isfinite(fp["turn_deg"]) and np.all(np.isfinite(fp["t"])):
                f8[k] = fp
    #Untrusted homographies (slice 7c-1b): a pose that isn't finite, a frame
    #dropped when lined up again, one left out of the fit for good
    #(`excluded`), and whatever the joint fit rejected (the guard, or
    #baseline too long).
    nonfinite = {k for k in range(len(frames)) if Hs[k] is not None and k not in f8}
    dropped, excluded, long_cm = set(), {}, {}

    def joint_fit(held):
        #Slice 7d's joint fit, without the excluded frames. Without a fit each
        #frame keeps its own 8-DoF pose, so its baseline is checked here.
        use = {k: v for k, v in f8.items() if k not in excluded}
        j = _joint_pose(Kp, R, t, Kfs, use, corrs, held) if use else {"rejected": {}, "poses": None}
        long_cm.update(j.get("baseline_cm", {}))
        if j["poses"] is None:
            for k, fp in use.items():
                if k not in j["rejected"] and fp["baseline_cm"] > MAX_BASELINE_CM:
                    j["rejected"][k] = BASELINE_LONG_REASON
        return j

    def untrusted(j):
        return nonfinite | dropped | set(excluded) | set(j["rejected"])

    def spread(bad):
        """Frames to line up again: ones that borrowed from an untrusted frame,
        or from a frame that is itself being lined up again (down the chain)."""
        out, grew = set(), True
        while grew:
            grew = False
            for k in f8:
                if k not in bad and k not in out and lenders[k] & (bad | out):
                    out.add(k)
                    grew = True
        return out

    joint = joint_fit({})
    #Slice 7c-1: a frame that borrowed matches from an untrusted frame is
    #lined up again without them (or dropped), and the joint fit rerun; the
    #untrusted frame's matches came through its wrong homography. Slice
    #7c-1b: its own borrowers too, all the way down the chain, lenders first.
    for _ in range(RELINE_ROUNDS):
        bad = untrusted(joint)
        redo = spread(bad)
        if not redo:
            break
        #Lend only from trusted frames: not bad, not waiting to be lined up
        #again, with a pose. A frame lined up again lends from then on.
        Hs_ok = [H if (j in f8 and j not in bad and j not in redo) else None for j, H in enumerate(Hs)]
        #Lenders first, so a frame lined up again can lend to its borrowers.
        #`spread` took in every frame borrowing (at any depth) from one in
        #`redo`, so no trusted frame does, and a frame lined up again borrows
        #only from trusted ones: no cycle within `redo`, and `min` finds one.
        while redo:
            k = min(k for k in redo if not lenders[k] & redo)
            redo.discard(k)
            H, more = _try_frame(ctx, k, Hs[k], Hs_ok)
            more.pop("_link", None)
            corr, lent = more.pop("_corr", None), more.pop("_lenders", set())
            fp = _pose_from_h(Kp, Kfs[k], R, t, H) if H is not None else None
            if fp is None or not (np.isfinite(fp["baseline_cm"]) and np.isfinite(fp["turn_deg"])
                                  and np.all(np.isfinite(fp["t"]))):
                Hs[k], corrs[k] = None, None
                f8.pop(k)
                dropped.add(k)
                more["reason"] = more.get("reason") or "bad pose"
            else:
                Hs[k], corrs[k], lenders[k], f8[k] = H, corr, set(lent), fp
                Hs_ok[k] = H
                more.pop("reason", None)
            #The entry describes the new attempt; linked_from (and so
            #served_as_link) describe the original line-up (spec, 7c-1).
            lineup[k] = {"wall_matches": lineup[k]["wall_matches"], **more,
                         "linked_from": lineup[k].get("linked_from"), "relined": True}
        #Refit. The frames already rejected start outside the fit (their
        #homographies are the reason for all this) and are offered back.
        joint = joint_fit(joint["rejected"])
    #Out of rounds: a frame still borrowing from an untrusted one isn't used,
    #nor are its borrowers, and the fit is rerun without them, until none is
    #left (each pass takes at least one frame out, so it ends). The frames
    #rejected so far stay out too, not offered back: taking a lender back
    #would leave its borrowers tainted through a frame that ends up used.
    while redo := spread(untrusted(joint)):
        excluded.update(joint["rejected"])
        excluded.update(dict.fromkeys(redo, TAINTED_REASON))
        joint = joint_fit({})
    joint["rejected"].update(excluded)
    plane_moved = None
    if joint["poses"] is not None:
        R, t = joint["R"], joint["t"]
        plane_moved = round(joint["plane_moved_deg"], 1)
    posed, diagnostics = [], []
    for k, frame in enumerate(frames):
        info = {"frame": k, "source_frame": source[k], "sharpness": round(sharp[k], 1), **lineup[k]}
        if Hs[k] is not None:
            Kf = Kfs[k]
            fp = None
            if k not in f8:
                info["reason"] = "bad pose"
            elif k in joint["rejected"]:
                info["reason"] = joint["rejected"][k]
                info.update(baseline_cm=round(long_cm.get(k, f8[k]["baseline_cm"]), 1),
                            turn_deg=round(f8[k]["turn_deg"], 1))
            elif joint["poses"] is None:
                fp = f8[k]
            else:
                Rf, tf = joint["poses"][k]
                Rrel = Rf @ R.T
                fp = {"R": Rf, "t": tf, "baseline_cm": float(np.linalg.norm(-R.T @ t + Rf.T @ tf)),
                      "turn_deg": float(np.degrees(np.arccos(np.clip((np.trace(Rrel) - 1) / 2, -1.0, 1.0))))}
            #fp is finite here: f8 holds only finite poses, and _joint_pose
            #returns no fit when its poses aren't finite.
            if fp is not None:
                info.update(baseline_cm=round(fp["baseline_cm"], 1), turn_deg=round(fp["turn_deg"], 1))
                #Too long was rejected above (the guard, or joint_fit).
                if fp["baseline_cm"] < MIN_BASELINE_CM:
                    info["reason"] = "baseline too short"
                else:
                    small = cv2.resize(grays[k], None, fx=SWEEP_SCALE, fy=SWEEP_SCALE,
                                       interpolation=cv2.INTER_AREA).astype(np.float32)
                    posed.append({**fp, "K": Kf, "small": small, "k": k})
                    info["used"] = True
        info.setdefault("used", False)
        diagnostics.append(info)
    #An unused frame whose pose another frame's recorded attempt was chained from.
    sources = {d["linked_from"] for d in diagnostics if d.get("linked_from") is not None}
    for d in diagnostics:
        if not d["used"] and d["frame"] in sources:
            d["served_as_link"] = True
    checks = [_focal_check(Hs[d["frame"]] @ pose["H"], frames[d["frame"]].size) for d in diagnostics
              if d["used"] and d.get("turn_deg", 0) >= FOCAL_CHECK_MIN_TURN_DEG]
    checks = [c for c in checks if c is not None]
    focal_check = round(float(np.median(checks))) if len(checks) >= 2 else None
    if len(posed) < MIN_FRAMES:
        raise ScanError("Couldn't line up enough burst photos with the wall. "
                        "Keep the volume and the wall around it in frame while you move the phone.",
                        diagnostics)

    #Gravity and the wall, in the photo's camera; the cameras are on the wall frame's `side` of z = 0.
    side = float(np.sign((-R.T @ t)[2]))
    solved = angle.gravity_from_sensor(gravity_reading) if gravity_reading is not None else None
    g = solved[0] if solved is not None else angle.gravity_from_pitch(angle.DEFAULT_PITCH_DEG)
    wall_n = R @ np.array([0.0, 0.0, side])
    wall_angle = volume.describe_face(wall_n, wall_n, g)["steepness_deg"]
    #An uneven grid fit (axes not equal) leaves the wall's DIRECTION right but
    #its distance wrong, so the angles stand and the depth (in cm) does not.
    scale_ok = abs(pose["axis_ratio"] - 1.0) <= volume.MAX_AXIS_RATIO_DEVIATION
    common = {
        "wall_angle_deg": wall_angle,
        "frames_used": len(posed),
        "frames_sent": len(frames),
        "wall_features": int(len(ctx["xy_w"])),
        "focal_px": round(float(Kp[0, 0])),
        "focal_check_px": focal_check,
        "photo_axis_ratio": round(pose["axis_ratio"], 3),
        "wall_plane_moved_deg": plane_moved,
        #None with no joint fit: the burst photos never checked the wall, so
        #it's unconfirmed, not agreed (human, 2026-11-30).
        "wall_plane_disagrees": None if plane_moved is None else plane_moved > WALL_PLANE_DISAGREE_DEG,
        "frame_diagnostics": diagnostics,
    }
    if face_outlines is not None:
        faces, depth, cameras = _outline_faces(face_outlines, size, Kp, R, t, posed, source, frames, g, wall_n, scale_ok)
        return {"faces": faces, "depth_cm": depth, "points": 0, "cameras": cameras, **common,
                "seconds": round(time.perf_counter() - started, 1)}

    #Sweep on a crop around the volume.
    m_s = cv2.resize(mask.astype(np.uint8), None, fx=SWEEP_SCALE, fy=SWEEP_SCALE,
                     interpolation=cv2.INTER_NEAREST).astype(bool)
    sy, sx = np.nonzero(m_s)
    y0, y1 = max(0, sy.min() - CROP_MARGIN), min(m_s.shape[0], sy.max() + CROP_MARGIN + 1)
    x0, x1 = max(0, sx.min() - CROP_MARGIN), min(m_s.shape[1], sx.max() + CROP_MARGIN + 1)
    small_p = cv2.resize(gray, None, fx=SWEEP_SCALE, fy=SWEEP_SCALE, interpolation=cv2.INTER_AREA).astype(np.float32)
    A = small_p[y0:y1, x0:x1].copy()
    hs, ncc, sA, _ = _sweep(A, x0, y0, Kp, R, t, posed)
    best = ncc.max(0)
    hbest = hs[ncc.argmax(0)]
    far = np.abs(hs[:, None, None] - hbest[None]) >= UNIQUE_SEP_CM
    second = np.where(far, ncc, -2.0).max(0)
    inside = cv2.erode(m_s[y0:y1, x0:x1].astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    good = inside & (best > MIN_NCC) & (sA > MIN_STD) & (best - second > MIN_GAP) & (hbest < H_MAX_CM)
    gy, gx = np.nonzero(good)
    hh = hbest[gy, gx]
    Ka_inv = np.linalg.inv(np.diag([SWEEP_SCALE, SWEEP_SCALE, 1.0]) @ Kp)
    Ca = -R.T @ t
    rays = (R.T @ (np.column_stack([gx + x0, gy + y0, np.ones(len(gx))]) @ Ka_inv.T).T).T
    X = Ca + ((side * hh - Ca[2]) / rays[:, 2])[:, None] * rays

    faces, normals = [], []
    Kp_inv = np.linalg.inv(Kp)

    def backproject(pix, h):
        pix = np.asarray(pix, np.float64).reshape(-1, 2)
        r = (R.T @ (np.column_stack([pix, np.ones(len(pix))]) @ Kp_inv.T).T).T
        return Ca + ((side * np.asarray(h, np.float64) - Ca[2]) / r[:, 2])[:, None] * r

    px_full = np.column_stack([gx + x0, gy + y0]) / SWEEP_SCALE
    taken = np.zeros(len(X), bool)
    #A flat region has no faces: its "raised" points are matching noise, a few
    #of which still make tilted planes (synthetic flat walls: 0.4-1.8% of
    #points raised, giving 2-4 faces of 2-10 points; trial 1's volumes: 59-94%;
    #slice 7c-2). Judged on the whole volume, as a real face can have few
    #support points (trial 1's pyramid right face: 8).
    flat = bool(len(hh)) and float(np.mean(hh >= MIN_RAISED_CM)) < MIN_RAISED_FRAC
    base_faces = [] if flat else _base_edge_faces(mask, X, hh, px_full, backproject, side)
    if len(base_faces) > MAX_FACES:  # MAX_FACES counts every face: keep the best supported, in outline order
        keep = sorted(sorted(range(len(base_faces)), key=lambda i: -len(base_faces[i]["support"]))[:MAX_FACES])
        base_faces = [base_faces[i] for i in keep]
    for bf in base_faces:
        #No "turned away from the camera" test: its points were matched in the
        #photo, so it is seen, and a few degrees of tilt error put a steep
        #underside's plane behind the camera (trial 1's pyramid bottom).
        d = volume.describe_face(R @ bf["n"], wall_n, g)
        pts = np.vstack([bf["base_px"], px_full[bf["region"]]]) * SWEEP_SCALE
        hull = cv2.convexHull(pts.astype(np.float32)).reshape(-1, 2)
        faces.append({"steepness_deg": d["steepness_deg"], "facing": d["facing"], "facing_deg": d["facing_deg"],
                      "outline": [{"x": round(float(px) / SWEEP_SCALE / size[0], 5),
                                   "y": round(float(py) / SWEEP_SCALE / size[1], 5)} for px, py in hull],
                      "n_points": int(len(bf["support"])), "method": "base_edge",
                      "base": [{"x": round(float(bx) / size[0], 5), "y": round(float(by) / size[1], 5)}
                               for bx, by in bf["base_px"]],
                      "_h95": float(np.percentile(hh[bf["support"]], 95)) if len(bf["support"]) else 0.0})
        normals.append(bf["n"])
        taken[bf["support"]] = True

    rng = np.random.default_rng(0)
    if not flat and (~taken).sum() >= 3 * MIN_FACE_POINTS:
        interior = np.array([*np.median(X[:, :2], 0), 0.0])
        remaining = np.nonzero(~taken)[0]
        while len(remaining) >= MIN_FACE_POINTS and len(faces) < MAX_FACES:
            fit = _fit_plane(X[remaining], rng)
            if fit is None:
                break
            c, n = fit
            on = np.abs((X[remaining] - c) @ n) < PLANE_TOL_CM
            members, remaining = remaining[on], remaining[~on]
            patch_img = np.zeros(good.shape, np.uint8)
            patch_img[gy[members], gx[members]] = 1
            _, comp = cv2.connectedComponents(cv2.dilate(patch_img, np.ones((5, 5), np.uint8)))
            cid = comp[gy[members], gx[members]]
            patch = members[cid == np.bincount(cid).argmax()]
            if len(patch) < max(MIN_FACE_POINTS, COMPACT_FRAC * len(members)):
                continue
            P = X[patch]
            c = P.mean(0)
            n = np.linalg.svd(P - c, full_matrices=False)[2][2]
            if (c - interior) @ n < 0:
                n = -n
            if abs(c[2]) < WALL_PLANE_H_CM and abs(n[2]) > WALL_PARALLEL_COS:
                continue
            if any(float(n @ m) > np.cos(np.radians(DUPLICATE_FACE_DEG)) for m in normals):
                continue
            normals.append(n)
            d = volume.describe_face(R @ n, wall_n, g)
            hull = cv2.convexHull(np.column_stack([gx[patch] + x0, gy[patch] + y0]).astype(np.float32)).reshape(-1, 2)
            outline = [{"x": round(float(px) / SWEEP_SCALE / size[0], 5), "y": round(float(py) / SWEEP_SCALE / size[1], 5)}
                       for px, py in hull]
            faces.append({"steepness_deg": d["steepness_deg"], "facing": d["facing"], "facing_deg": d["facing_deg"],
                          "outline": outline, "n_points": int(len(patch)), "method": "surface",
                          "_h95": float(np.percentile(hh[patch], 95))})
    big = [f for f in faces if f["n_points"] >= DEPTH_FACE_FRAC * max(1, len(hh))]
    depth = round(max(f["_h95"] for f in big), 1) if big and scale_ok else None
    for f in faces:
        f.pop("_h95")
    return {"faces": faces, "depth_cm": depth, "points": int(len(hh)), **common,
            "seconds": round(time.perf_counter() - started, 1)}
