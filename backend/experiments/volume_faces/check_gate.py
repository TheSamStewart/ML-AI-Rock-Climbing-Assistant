"""#38 slice 13, the gate (AC 11): face angles from the human's hand-marked corners on the two measured trial
scans, through scan_volume(face_outlines=...) with the scan's own poses, against the level readings.
Run from backend/: uv run python experiments/volume_faces/check_gate.py [--marks field_captures_volumes/face_corners.json]

The gate is scored over every face with a level reading in truth.json; a measured face that's unmarked or
unsolved counts as wrong. Faces marked without a reading are shown, not scored. Two more reports, not the gate:
- the rotation error between burst photos (AC 11): per marked burst photo, the total turn about its centre that
  best lines the solved faces up with the marks (2 rounds of turn, then re-solve), and the angles after it;
- option A (2026-12-09): each marked burst photo's whole pose (turn and shift) refined against the marks, with
  the wall anchored where the line-up put it, alternating with re-solving the faces. Tuned and scored on the
  same marks (in-sample); a photo whose wall moves more than the anchor allows is flagged."""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")
from accuracy_checks.eval_volume_scan import SCANS_DIR, TRUTH, detections_for, open_upright  # noqa: E402
from wall_analysis import angle, face_planes, volume, volume_scan  # noqa: E402

SIGN_DEAD_BAND_DEG = 10.0   # AC 11: faces nearer vertical than this don't count for the sign
MEDIAN_BAR_DEG = 10.0
ROUNDS = 2
POSE_ROUNDS = 8             # option A: alternate (fix poses, re-solve faces) this many times
MARK_SIGMA_PX = 3.0         # hand-marked corner noise, as in slice 12's AC 10
WALL_GRID = 9               # wall anchor points per side
WALL_SPAN = 1.0             # the anchor reaches this many volume footprints beyond the volume, each side
LM_ITERATIONS = 30


def _outlines(marks, cams, sizes):
    """face -> one entry per camera, in px, for face_planes.solve_faces."""
    out = {}
    for name, pts in marks.get("photo", {}).items():
        if not pts:
            continue
        out[name] = []
        for cam, size in zip(cams, sizes):
            p = marks.get(cam["image"], {}).get(name)
            a = np.asarray(p, float) if p else None
            out[name].append(None if a is None or len(a) < 3 else
                             {"corners": a[:, :2] * size, "guessed": a[:, 2].astype(bool)})
    return out


def _moved(cam, p):
    """cam turned by rotation vector p[:3] (rad) about its centre, and with p[3:] (cm, wall frame) added to it."""
    C = -cam["R"].T @ cam["t"] + (p[3:] if len(p) > 3 else 0.0)
    R = cv2.Rodrigues(np.asarray(p[:3], float))[0] @ cam["R"]
    return {**cam, "R": R, "t": -R @ C}


def _project(cam, X):
    Xc = X @ cam["R"].T + cam["t"]
    return (Xc @ cam["K"].T)[:, :2] / Xc[:, 2:]


def _pose_fix(cam, faces, wall=None):
    """The fix that best lines up the fixed faces (corners_cm, marked outline px) in this camera, by
    Levenberg-Marquardt (a step is kept only if the cost drops). Without `wall`, a turn about the camera's
    centre; with wall = (X, q, sigma_px), wall points (cm) and where the line-up's pose put them (px), also
    a shift of the centre. Returns (p, cost before, cost after).
    Residuals are in standard errors. A face's 2 x SAMPLES boundary distances carry only about 2 numbers
    per marked corner (as in face_planes._budget), so they're scaled by sqrt(corners / SAMPLES): each face
    then weighs what its corners know, not what its sample count says."""
    n = 3 if wall is None else 6

    def res(p):
        m = _moved(cam, p)
        r = np.concatenate([face_planes._residuals(X[None], np.ones((1, len(X)), bool), [(m, Q)])[0]
                            * np.sqrt(len(Q) / face_planes.SAMPLES) for X, Q in faces]) / MARK_SIGMA_PX
        if wall is None:
            return r
        return np.concatenate([r, (_project(m, wall[0]) - wall[1]).ravel() / wall[2]])

    #Steps: 1e-5 rad and 1e-3 cm move a point 2-3 m away by a few hundredths of a px.
    h = np.r_[np.full(3, 1e-5), np.full(n - 3, 1e-3)]
    p = np.zeros(n)
    r = res(p)
    cost0 = cost = float(r @ r)
    lam = 1e-3
    for _ in range(LM_ITERATIONS):
        J = np.column_stack([(res(p + e) - res(p - e)) / (2 * e.max()) for e in np.diag(h)])
        A = J.T @ J
        step = np.linalg.solve(A + lam * np.diag(np.diag(A)), -J.T @ r)
        r_new = res(p + step)
        cost_new = float(r_new @ r_new)
        if cost_new < cost:
            done = cost - cost_new < 1e-6 * cost
            p, r, cost, lam = p + step, r_new, cost_new, lam / 10
            if done:
                break
        else:
            lam *= 10
            if lam > 1e8:
                break
    return p, cost0, cost


def _angles(solved, R0, wall_n, g):
    return {n: (None if r["normal"] is None else volume.describe_face(R0 @ r["normal"], wall_n, g)["steepness_deg"])
            for n, r in solved.items()}


def _faces_in(solved, outlines, j):
    return [(r["corners_cm"], outlines[n][j]["corners"]) for n, r in solved.items()
            if r["normal"] is not None and outlines[n][j] is not None]


def _turn_deg(c, c0):
    return float(np.degrees(np.linalg.norm(cv2.Rodrigues(c["R"] @ c0["R"].T)[0])))


def _score(rows, key):
    """(signs right, signs counted, median error, errors, measured faces with no angle) over measured faces."""
    counted = [r for r in rows if abs(r["measured"]) >= SIGN_DEAD_BAND_DEG]
    signs = sum(r[key] is not None and np.sign(r[key]) == np.sign(r["measured"]) for r in counted)
    errs = [abs(r[key] - r["measured"]) for r in rows if r[key] is not None]
    missing = sum(r[key] is None for r in rows)
    return signs, len(counted), float(np.median(errs)) if errs else float("nan"), len(errs), missing


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--marks", type=Path, default=Path("field_captures_volumes/face_corners.json"))
    ap.add_argument("--wall-sigma", type=float, default=3.0,
                    help="px: option A's wall anchor tolerance per anchor point (the line-up's inlier bar, 3 px)")
    args = ap.parse_args()
    marks_all = json.loads(args.marks.read_text())["scans"]
    truth_all = json.loads(TRUTH.read_text())
    spacing = float(truth_all.get("bolt_spacing_cm", 25.0))
    rows = []
    for scan, marks in marks_all.items():
        folder = SCANS_DIR / scan
        record = json.loads((folder / "scan.json").read_text())
        photo, focal = open_upright(folder / "photo.jpg")
        frames = [open_upright(p)[0] for p in sorted(folder.glob("frame_*.jpg"))]
        result = volume_scan.scan_volume(photo, frames, record["volume_polygon"], detections_for(folder, photo, False),
                                         gravity_reading=record.get("gravity"), focal_35mm=focal,
                                         bolt_spacing_cm=spacing, face_outlines=marks)
        print(f"\n== {scan}  ({result['frames_used']}/{result['frames_sent']} burst photos lined up, "
              f"wall {result['wall_angle_deg']:+.1f}°, {result['seconds']} s)")

        #The same solve again here, with the cameras, so the poses can be refined. Gravity as scan_volume finds it.
        cams = [{"image": c["image"], **{m: np.array(c[m], float) for m in ("K", "R", "t")}} for c in result["cameras"]]
        sizes = [photo.size] + [frames[int(c["image"][6:])].size for c in cams[1:]]
        outlines = _outlines(marks, cams, sizes)
        marked = [j for j in range(1, len(cams)) if any(outlines[n][j] is not None for n in outlines)]
        R0 = cams[0]["R"]
        C0 = face_planes._centre(cams[0])
        side = 1.0 if C0[2] >= 0 else -1.0
        wall_n = R0 @ np.array([0.0, 0.0, side])
        sensed = angle.gravity_from_sensor(record["gravity"]) if record.get("gravity") is not None else None
        g = sensed[0] if sensed is not None else angle.gravity_from_pitch(angle.DEFAULT_PITCH_DEG)
        first = face_planes.solve_faces(cams, outlines)
        lined_up = list(cams)

        #Rotation error: ROUNDS of (turn each marked burst photo to fit the fixed faces, re-solve).
        solved = first
        for _ in range(ROUNDS):
            for j in marked:
                if faces := _faces_in(solved, outlines, j):
                    cams[j] = _moved(cams[j], _pose_fix(cams[j], faces)[0])
            solved = face_planes.solve_faces(cams, outlines)
        refined = _angles(solved, R0, wall_n, g)
        print("   rotation error (total turn to fit the marks, marked burst photos): "
              + ", ".join(f"{cams[j]['image']} {_turn_deg(cams[j], lined_up[j]):.2f}°" for j in marked))

        #Option A. The wall anchor: a grid on the wall over the volume's footprint and WALL_SPAN footprints
        #round it, kept to the points each burst photo's line-up pose puts inside its picture.
        P0 = np.concatenate([outlines[n][0]["corners"] for n in outlines])
        hit, ok = face_planes._on_planes(C0, face_planes._rays(cams[0], P0), np.array([[0.0, 0.0, side]]), np.zeros(1))
        foot = hit[0][ok[0]][:, :2]
        lo, hi = foot.min(0), foot.max(0)
        gx, gy = (np.linspace(a - WALL_SPAN * (b - a), b + WALL_SPAN * (b - a), WALL_GRID) for a, b in zip(lo, hi))
        grid = np.column_stack([np.repeat(gx, WALL_GRID), np.tile(gy, WALL_GRID), np.zeros(WALL_GRID ** 2)])
        anchors = {}
        for j in marked:
            Xc = grid @ lined_up[j]["R"].T + lined_up[j]["t"]
            q = _project(lined_up[j], grid)
            inside = (Xc[:, 2] > 0) & (q >= 0).all(1) & (q < sizes[j]).all(1)
            anchors[j] = (grid[inside], q[inside], args.wall_sigma)
        cams = list(lined_up)
        solved = first
        costs = {}
        for _ in range(POSE_ROUNDS):
            for j in marked:
                if faces := _faces_in(solved, outlines, j):
                    p, c0, c1 = _pose_fix(cams[j], faces, anchors[j])
                    cams[j] = _moved(cams[j], p)
                    costs[j] = (costs.get(j, (c0,))[0], c1)  # first round's start, latest round's end
            solved = face_planes.solve_faces(cams, outlines)
        posed = _angles(solved, R0, wall_n, g)
        over = 0
        moves = []
        for j in marked:
            X, q, _ = anchors[j]
            drift = float(np.sqrt(np.mean(np.sum((_project(cams[j], X) - q) ** 2, 1))))
            over += drift > args.wall_sigma
            shift = np.linalg.norm(face_planes._centre(cams[j]) - face_planes._centre(lined_up[j]))
            c = costs.get(j, (float("nan"),) * 2)
            moves.append(f"{cams[j]['image']} {_turn_deg(cams[j], lined_up[j]):.2f}° {shift:.1f} cm, wall moved "
                         f"{drift:.1f} px{' OVER' if drift > args.wall_sigma else ''}, cost {c[0]:.0f}->{c[-1]:.0f}")
        print(f"   option A (in-sample, not the gate; wall anchor {args.wall_sigma:g} px over "
              f"{min(len(a[0]) for a in anchors.values())}+ points): "
              + "; ".join(moves))
        if over:
            print(f"   option A: {over} burst photo(s) moved the wall beyond the anchor; their poses would fail "
                  "the line-up's own wall check, so option A's angles here aren't trustworthy")

        truth = {f["name"]: f.get("angle_deg") for f in truth_all["scans"][scan]["faces"]}
        by_name = {f["name"]: f for f in result["faces"]}
        for name in list(truth) + [n for n in by_name if n not in truth]:
            measured, f = truth.get(name), by_name.get(name)
            got = None if f is None else f["steepness_deg"]
            if measured is not None:
                rows.append({"measured": measured, "got": got, "refined": refined.get(name), "posed": posed.get(name)})
            if f is None:
                if measured is not None:
                    print(f"   {name:>12}: measured {measured:+.0f}°  ->  NOT MARKED (counts as wrong)")
                continue
            err = None if got is None or measured is None else abs(got - measured)
            sign = ("" if measured is None or abs(measured) < SIGN_DEAD_BAND_DEG else
                    "  sign ok" if got is not None and np.sign(got) == np.sign(measured) else "  SIGN WRONG")
            a, b = refined.get(name), posed.get(name)
            print(f"   {name:>12}: measured {'none (not scored)' if measured is None else f'{measured:+.0f}°'}  ->  "
                  f"{'-' if got is None else f'{got:+.1f}°'} ({f['band']}, {f['method']}, {f['views']} views, "
                  f"±{f['uncertainty_deg'] or 0:.1f}°, {f['residual_px'] or 0:.1f} px)  "
                  f"err {'-' if err is None else f'{err:.1f}°'}{sign}{'  LOW: ' + f['reason'] if f['low_confidence'] else ''}"
                  f"   | rotation fixed: {'-' if a is None else f'{a:+.1f}°'}"
                  f" | option A: {'-' if b is None else f'{b:+.1f}°'} ({solved[name]['residual_px'] or 0:.1f} px)")

    signs, counted, median, n, missing = _score(rows, "got")
    ok = counted and signs == counted and not missing and median <= MEDIAN_BAR_DEG
    print(f"\n== AC 11: signs {signs}/{counted} (need all), median error {median:.1f}° over {n} of {len(rows)} measured "
          f"faces (need ≤ {MEDIAN_BAR_DEG:.0f}°){f', {missing} measured face(s) with no angle' if missing else ''}: "
          f"{'PASS' if ok else 'FAIL'}")
    for key, label in (("refined", "with the rotation error fixed"), ("posed", "option A, poses refined")):
        s, c, m, n, _ = _score(rows, key)
        print(f"   {label} (in-sample, not the gate): median {m:.1f}° over {n} faces, signs {s}/{c}")


if __name__ == "__main__":
    main()
