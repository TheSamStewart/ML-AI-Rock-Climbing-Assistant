"""Face planes from outlines (#38 slice 12): tests written from
docs/milestones/v0.2/38-volume-scan-trial/spec.md, "Slice 12: face planes from
outlines (contract for the Tester)" and acceptance criterion 10.

Geometry comes from experiments/two_photo/synth.py (`scenes()`, `_setup`,
`burst_positions`, `look_at`, `wall_frame`) and accuracy_checks/fakewall.py
(`wall_point`). Nothing is rendered: each face's 3D corners are projected
analytically into every camera that sees its front (normal . (camera - face
centre) > 0), with Gaussian pixel noise, the start corner rolled and the order
sometimes reversed per image (the contract doesn't match corners by index).

Frames. synth's world is X right, Y up, Z out of the wall towards the climber.
The contract's wall frame has the wall as z = 0: x = r_world, y = u_world,
z = n_world (out of the wall, the volume's side), origin
fakewall.wall_point(0, 0, fr, 0). look_at gives the world -> camera rotation
R_wc (x right, y down, z forward), so a camera at world C sees the wall-frame
point X at K (R X + t) with R = R_wc M^T, t = R_wc (O - C), where M's rows are
(r, u, n) and O is the origin.

The photo's camera is synth's: `camera_height_cm` above and `distance_cm` out
from the look-at target (checked against `_setup` with the distance
overridden), with the distance overridden to 150 and 200 cm (AC 10: within
2 m). Burst photos: 4 positions from `burst_positions` along step / height /
arc paths with at least 20 cm of sideways movement.

AC 10 ambiguity, kept visible: some photo-visible faces are seen more than
75 deg edge-on from the photo, which the contract marks low_confidence. The
accuracy bar is checked on the other faces (test_ac10_*), and separately, as
the AC's literal "every face", on the edge-on ones
(test_ac10_edge_on_faces_within_10deg).

The AC 10 grid tests and the rotation-noise report are marked slow (the grid
takes ~25 s); run them with -m slow -s to see the per-scene tables.
"""
import copy
import dataclasses
import sys
from pathlib import Path

import numpy as np
import pytest

from wall_analysis import face_planes

SYNTH_DIR = Path(__file__).resolve().parents[1] / "experiments" / "two_photo"

F_PX = 2884.0
WIDTH, HEIGHT = 1776, 3840
K = np.array([[F_PX, 0.0, WIDTH / 2], [0.0, F_PX, HEIGHT / 2], [0.0, 0.0, 1.0]])

NOISE_PX = 3.0
N_BURST = 4
DISTANCES_CM = (150.0, 200.0)
# (distance, label, burst_positions kwargs): each path at both distances, the
# step and arc at two sizes split between them to keep the file fast. Every
# path ends at least 20 cm to the side (arc 15 deg at 200 cm: 200 sin 15 = 52 cm).
CONFIGS = [
    (150.0, "step20", dict(span_cm=20.0, path="step")),
    (200.0, "step40", dict(span_cm=40.0, path="step")),
    (150.0, "height20", dict(span_cm=20.0, path="height", drop_cm=40.0)),
    (200.0, "height20", dict(span_cm=20.0, path="height", drop_cm=40.0)),
    (150.0, "arc45", dict(span_cm=20.0, path="arc", arc_deg=45.0)),
    (200.0, "arc15", dict(span_cm=20.0, path="arc", arc_deg=15.0)),
]
MIN_SIDE_CM = 20.0
EDGE_ON_DEG = 75.0


# ---------------------------------------------------------------------------
# synthetic geometry helpers
# ---------------------------------------------------------------------------

def _synth():
    if not (SYNTH_DIR / "synth.py").is_file():
        pytest.skip("experiments/two_photo/synth.py missing")
    if str(SYNTH_DIR) not in sys.path:
        sys.path.insert(0, str(SYNTH_DIR))
    import synth
    return synth


def _axes(fr):
    """Rows (r, u, n): world vector -> wall-frame vector."""
    return np.stack([fr["r_world"], fr["u_world"], fr["n_world"]])


def _origin(fr):
    from accuracy_checks import fakewall
    return np.asarray(fakewall.wall_point(0, 0, fr, 0), float).ravel()


def _to_wall(points_world, fr):
    return (np.atleast_2d(points_world) - _origin(fr)) @ _axes(fr).T


def _camera(synth, position_world, target_world, fr):
    R_wc = synth.look_at(np.asarray(position_world, float), np.asarray(target_world, float))
    return {"K": K.copy(), "R": R_wc @ _axes(fr).T, "t": R_wc @ (_origin(fr) - position_world)}


def _project(cam, X):
    x = np.atleast_2d(X) @ cam["R"].T + cam["t"]
    uvw = x @ cam["K"].T
    return uvw[:, :2] / uvw[:, 2:]


def _centre(cam):
    return -cam["R"].T @ cam["t"]


def _rot(axis, deg):
    a = np.asarray(axis, float) / np.linalg.norm(axis)
    k = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    th = np.radians(deg)
    return np.eye(3) + np.sin(th) * k + (1 - np.cos(th)) * k @ k


def _angle_deg(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(np.degrees(np.arccos(np.clip(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)), -1, 1))))


def _view_angle(cam, corners, normal):
    """Degrees between a face's normal and the ray from its centre to the camera."""
    return _angle_deg(normal, _centre(cam) - corners.mean(0))


def _shortest_side(corners):
    return float(np.linalg.norm(np.roll(corners, -1, 0) - corners, axis=1).min())


def _faces_wall(setup):
    """synth's faces in the wall frame: corners (N, 3) round the face, outward unit normal."""
    fr = setup["fr"]
    out = []
    for f in setup["faces"]:
        n = _axes(fr) @ np.asarray(f["n"], float)
        out.append({"corners": _to_wall(f["corners"], fr), "normal": n / np.linalg.norm(n)})
    return out


def _photo_position(sc, setup, distance_cm):
    # synth's photo camera: camera_height_cm up (world Y) and distance_cm out
    # (world Z) from the look-at target; test_helper_photo_position_matches_setup.
    return setup["target"] + np.array([0.0, sc.camera_height_cm, distance_cm])


def _cameras(synth, sc, setup, distance_cm, path_kw, n_burst=N_BURST):
    base = _photo_position(sc, setup, distance_cm)
    target = setup["target"]
    burst = synth.burst_positions(base, target, n_burst, **path_kw)
    return [_camera(synth, p, target, setup["fr"]) for p in [base, *burst]]


def _outline(cams, corners, normal, rng, noise_px=0.0, mark_out_of_frame=True):
    """One face's entry per camera, and the true-corner index order of each entry.

    None where the camera sees the face's back. Corners out of the picture are
    marked guessed (their position is still the projected one)."""
    entries, orders = [], []
    n = len(corners)
    for cam in cams:
        if normal @ (_centre(cam) - corners.mean(0)) <= 0:
            entries.append(None)
            orders.append(None)
            continue
        px = _project(cam, corners) + rng.normal(0.0, noise_px, (n, 2)) if noise_px else _project(cam, corners)
        order = np.roll(np.arange(n), int(rng.integers(n)))
        if rng.random() < 0.5:
            order = order[::-1]
        out = (px[:, 0] < 0) | (px[:, 0] > WIDTH) | (px[:, 1] < 0) | (px[:, 1] > HEIGHT)
        guessed = out if mark_out_of_frame else np.zeros(n, bool)
        entries.append({"corners": px[order], "guessed": guessed[order]})
        orders.append(order)
    return entries, orders


def _views(entries):
    return sum(e is not None for e in entries[1:])


def _base_edge(corners):
    """True-corner indices on the wall (z = 0), or None."""
    on = np.flatnonzero(np.abs(corners[:, 2]) < 1e-6)
    return set(on.tolist()) if len(on) == 2 else None


# ---------------------------------------------------------------------------
# module fixtures: synth scenes (built once; _setup costs ~0.6 s for its textures)
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def scenes():
    synth = _synth()
    return synth, [(sc, synth._setup(sc)) for sc in synth.scenes()]


def _scene(scenes, name):
    synth, all_ = scenes
    sc, setup = next((s, st) for s, st in all_ if s.name == name)
    return synth, sc, setup


def _case(synth, sc, setup, distance_cm, path_kw, rng, noise_px, rotation_deg=0.0):
    """Outlines of every photo-visible face; burst cameras optionally given a
    rotation error (about each camera's centre) after projecting with the true poses."""
    cams = _cameras(synth, sc, setup, distance_cm, path_kw)
    outlines, truth = {}, {}
    for i, f in enumerate(_faces_wall(setup)):
        if f["normal"] @ (_centre(cams[0]) - f["corners"].mean(0)) <= 0:
            continue
        name = f"{sc.name}_f{i}"
        outlines[name], orders = _outline(cams, f["corners"], f["normal"], rng, noise_px)
        truth[name] = dict(f, orders=orders, view_deg=_view_angle(cams[0], f["corners"], f["normal"]))
    if rotation_deg:
        solved = [cams[0]]
        for cam in cams[1:]:
            dR = _rot(rng.normal(size=3), rotation_deg)
            solved.append({"K": cam["K"], "R": dR @ cam["R"], "t": dR @ cam["t"]})
        cams = solved
    return cams, outlines, truth


# ---------------------------------------------------------------------------
# helper sanity checks (the test geometry itself)
# ---------------------------------------------------------------------------

def test_helper_camera_projects_wall_points(scenes):
    synth, sc, setup = _scene(scenes, "s_wedge_over35")  # 35 deg overhang: a non-trivial wall frame
    fr = setup["fr"]
    from accuracy_checks import fakewall
    C = _photo_position(sc, setup, 150.0)
    cam = _camera(synth, C, setup["target"], fr)
    # The look-at target lands on the principal point.
    assert np.allclose(_project(cam, _to_wall(setup["target"], fr)), [[WIDTH / 2, HEIGHT / 2]], atol=1e-6)
    R_wc = synth.look_at(C, setup["target"])
    for a, b in [(0, 0), (30, -20), (-45, 60)]:
        Xw = np.asarray(fakewall.wall_point(a, b, fr, 0), float).ravel()
        X = _to_wall(Xw, fr)
        assert np.allclose(X, [[a, b, 0.0]], atol=1e-9)
        xc = R_wc @ (Xw - C)
        assert xc[2] > 0
        assert np.allclose(_project(cam, X), [(K @ xc)[:2] / xc[2]], atol=1e-6)
    # The camera is on the volume's side of the wall (z > 0 in the wall frame).
    assert _centre(cam)[2] > 0
    for f in _faces_wall(setup):
        assert np.all(f["corners"][:, 2] >= -1e-6)


def test_helper_photo_position_matches_setup(scenes):
    synth, sc, setup = _scene(scenes, "s_pyr4_over20")
    for d in DISTANCES_CM:
        moved = synth._setup(dataclasses.replace(sc, distance_cm=d))
        assert np.allclose(moved["base_pos"], _photo_position(sc, setup, d), atol=1e-9)
        assert np.allclose(moved["target"], setup["target"], atol=1e-9)


# ---------------------------------------------------------------------------
# AC 10: accuracy on every synth scene, camera within 2 m, >= 20 cm sideways
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def ac10(scenes):
    """Every AC 10 face's error, per (distance, path): rows of
    (config, scene, face, error_deg, view_deg, views, low_confidence, reason)."""
    synth, all_ = scenes
    rows = []
    for ci, (d, label, kw) in enumerate(CONFIGS):
        for si, (sc, setup) in enumerate(all_):
            rng = np.random.default_rng([38, 12, ci, si])
            cams, outlines, truth = _case(synth, sc, setup, d, kw, rng, NOISE_PX)
            if not outlines:
                continue
            result = face_planes.solve_faces(cams, outlines)
            for name, t in truth.items():
                if _shortest_side(t["corners"]) < MIN_SIDE_CM or _views(outlines[name]) == 0:
                    continue
                r = result[name]
                err = 180.0 if r["normal"] is None else _angle_deg(r["normal"], t["normal"])
                rows.append((f"{d:.0f}cm/{label}", sc.name, name, err, t["view_deg"],
                             _views(outlines[name]), r["low_confidence"], r["reason"]))
    return rows


def _print_table(rows, title):
    print(f"\n{title}")
    print(f"{'config':<16}{'scene':<16}{'faces':>6}{'median':>8}{'max':>8}{'low-conf':>9}")
    keys = sorted({(r[0], r[1]) for r in rows})
    for cfg, scene in keys:
        errs = [r[3] for r in rows if r[0] == cfg and r[1] == scene]
        low = sum(r[6] for r in rows if r[0] == cfg and r[1] == scene)
        print(f"{cfg:<16}{scene:<16}{len(errs):>6}{np.median(errs):>8.2f}{max(errs):>8.2f}{low:>9}")


def _measurable(rows):
    return [r for r in rows if r[4] <= EDGE_ON_DEG]


@pytest.mark.slow
def test_ac10_median_normal_error_within_5deg(ac10):
    rows = _measurable(ac10)
    _print_table(ac10, "AC 10: normal error (deg), 3 px noise, faces >= 20 cm, all photo-visible faces")
    reasons = {}
    for r in rows:
        if r[6]:
            reasons[r[7]] = reasons.get(r[7], 0) + 1
    print(f"faces not edge-on: {len(rows)}, median {np.median([r[3] for r in rows]):.2f} deg, "
          f"max {max(r[3] for r in rows):.2f} deg; low_confidence among them: {reasons}")
    assert len(rows) >= 100, f"only {len(rows)} AC 10 faces: the synthetic setup changed?"
    assert np.median([r[3] for r in rows]) <= 5.0


@pytest.mark.slow
@pytest.mark.parametrize("config", [f"{d:.0f}cm/{label}" for d, label, _ in CONFIGS])
def test_ac10_every_face_within_10deg(ac10, config):
    rows = [r for r in _measurable(ac10) if r[0] == config]
    assert rows
    bad = [(r[2], round(r[3], 2), round(r[4], 1), r[5]) for r in rows if r[3] > 10.0]
    assert not bad, f"faces over 10 deg (face, error, photo view angle, views): {bad}"


@pytest.mark.slow
def test_ac10_edge_on_faces_within_10deg(ac10):
    """AC 10's literal "every face" on the faces > 75 deg edge-on from the photo
    (the contract flags them low_confidence; whether AC 10's bar covers them is
    an open question for the human)."""
    rows = [r for r in ac10 if r[4] > EDGE_ON_DEG]
    for r in rows:
        print(f"edge-on {r[0]:<14}{r[2]:<20} view {r[4]:5.1f} deg  error {r[3]:6.2f} deg  low_conf {r[6]}")
    assert rows, "expected some edge-on faces (box tops, s_pyr4_over20's first face)"
    assert all(r[6] for r in rows), "edge-on faces must come back low_confidence"
    bad = [(r[0], r[2], round(r[3], 2)) for r in rows if r[3] > 10.0]
    assert not bad, f"edge-on faces over 10 deg: {bad}"


# ---------------------------------------------------------------------------
# hinge or free, corners_cm, no noise
# ---------------------------------------------------------------------------

HINGE_SCENES = ["s_pyr4_wall0", "s_pyr3_wall0", "s_wedge_wall0", "s_pyr4_over20",
                "s_wedge_over35", "s_pyr3_slab15", "s_wedge_slab15"]


@pytest.mark.parametrize("name", HINGE_SCENES)
def test_hinge_on_base_edge_without_noise(scenes, name):
    synth, sc, setup = _scene(scenes, name)
    rng = np.random.default_rng(7)
    cams, outlines, truth = _case(synth, sc, setup, 150.0, dict(span_cm=40.0, path="step"), rng, 0.0)
    result = face_planes.solve_faces(cams, outlines)
    checked = 0
    for face, t in truth.items():
        if _views(outlines[face]) == 0:
            continue
        base = _base_edge(t["corners"])
        assert base is not None, "pyramid and wedge faces all meet the wall"
        r = result[face]
        order = t["orders"][0]
        expected = {int(p) for p in np.flatnonzero(np.isin(order, list(base)))}
        assert r["method"] == "hinge", (face, r["method"], r["residual_px"])
        assert set(map(int, r["hinge_edge"])) == expected, (face, r["hinge_edge"], expected)
        assert _angle_deg(r["normal"], t["normal"]) < 0.5
        # The photo's corners on the solved plane are the true corners.
        assert np.allclose(np.asarray(r["corners_cm"], float), t["corners"][order], atol=0.5)
        checked += 1
    assert checked >= 2


@pytest.mark.parametrize("name", ["s_box_wall0", "s_box_over20", "s_box_dark"])
def test_box_front_face_is_free_without_noise(scenes, name):
    """The box's outer face (parallel to the wall, no edge on it): a hinge on
    any edge misfits by far more than 1.5 px, so the free plane wins."""
    synth, sc, setup = _scene(scenes, name)
    rng = np.random.default_rng(8)
    cams, outlines, truth = _case(synth, sc, setup, 150.0, dict(span_cm=40.0, path="step"), rng, 0.0)
    result = face_planes.solve_faces(cams, outlines)
    front = [f for f, t in truth.items() if _base_edge(t["corners"]) is None and np.all(t["corners"][:, 2] > 1)]
    assert len(front) == 1
    r = result[front[0]]
    assert r["method"] == "free"
    assert r["hinge_edge"] is None
    assert _angle_deg(r["normal"], truth[front[0]]["normal"]) < 0.5
    assert np.allclose(np.asarray(r["corners_cm"], float), truth[front[0]]["corners"][truth[front[0]]["orders"][0]],
                       atol=0.5)


@pytest.mark.parametrize("name", ["s_box_wall0", "s_box_over20", "s_box_dark"])
def test_clean_box_front_face_is_confident_with_small_uncertainty(scenes, name):
    """Noise-free, every corner in every picture, seen face-on: nothing in the
    contract's low-confidence list applies, and the uncertainty is a few
    degrees at most (it used to report thousands)."""
    synth, sc, setup = _scene(scenes, name)
    rng = np.random.default_rng(8)
    cams, outlines, truth = _case(synth, sc, setup, 150.0, dict(span_cm=40.0, path="step"), rng, 0.0)
    front = next(f for f, t in truth.items() if _base_edge(t["corners"]) is None and np.all(t["corners"][:, 2] > 1))
    assert truth[front]["view_deg"] < 60.0
    assert _views(outlines[front]) >= 2
    assert not any(e["guessed"].any() for e in outlines[front] if e is not None)
    r = face_planes.solve_faces(cams, {front: outlines[front]})[front]
    assert r["method"] == "free"
    u = float(r["uncertainty_deg"])
    assert np.isfinite(u) and 0 <= u <= 10.0, u
    assert float(r["residual_px"]) < 1.0
    assert not r["low_confidence"], (r["reason"], u, r["residual_px"])
    assert r["reason"] is None


# ---------------------------------------------------------------------------
# a wall frame whose volume side is z < 0 (side = -1)
# ---------------------------------------------------------------------------

FLIP = np.diag([1.0, -1.0, -1.0])  # a proper rotation (det +1) about the wall frame's x axis


@pytest.mark.parametrize("name", ["s_pyr4_over20", "s_wedge_slab15", "s_pyr3_wall0", "s_box_over20"])
def test_flipped_wall_frame_gives_the_same_faces(scenes, name):
    """The same pixels and poses, written in a wall frame turned 180 deg about
    x (X' = FLIP X, so R' = R FLIP): the cameras and the volume sit at z < 0.
    Mapped back, every face's normal, corners, method and hinge edge match the
    z > 0 solve."""
    synth, sc, setup = _scene(scenes, name)
    rng = np.random.default_rng(16)
    cams, outlines, _ = _case(synth, sc, setup, 150.0, dict(span_cm=40.0, path="step"), rng, NOISE_PX)
    flipped = [{"K": c["K"], "R": c["R"] @ FLIP, "t": c["t"]} for c in cams]
    assert all(_centre(c)[2] < 0 for c in flipped)
    a = face_planes.solve_faces(copy.deepcopy(cams), copy.deepcopy(outlines))
    b = face_planes.solve_faces(flipped, copy.deepcopy(outlines))
    assert set(a) == set(b)
    measured = 0
    for face in a:
        ra, rb = a[face], b[face]
        assert rb["method"] == ra["method"], face
        assert rb["views"] == ra["views"]
        assert bool(rb["low_confidence"]) == bool(ra["low_confidence"]), (face, ra["reason"], rb["reason"])
        if ra["normal"] is None:
            assert rb["normal"] is None
            continue
        measured += 1
        assert _angle_deg(FLIP @ np.asarray(rb["normal"], float), ra["normal"]) < 0.1, face
        assert np.allclose(np.asarray(rb["corners_cm"], float) @ FLIP, np.asarray(ra["corners_cm"], float),
                           atol=0.05), face
        if ra["method"] == "hinge":
            assert set(map(int, rb["hinge_edge"])) == set(map(int, ra["hinge_edge"])), face
        else:
            assert rb["hinge_edge"] is None
        assert abs(float(rb["residual_px"]) - float(ra["residual_px"])) < 0.05, face
        assert abs(float(rb["uncertainty_deg"]) - float(ra["uncertainty_deg"])) < 0.1, face
    assert measured >= 2


# ---------------------------------------------------------------------------
# returned shape and types
# ---------------------------------------------------------------------------

def test_result_shape_and_types(scenes):
    synth, sc, setup = _scene(scenes, "s_pyr4_over20")
    rng = np.random.default_rng(9)
    cams, outlines, truth = _case(synth, sc, setup, 200.0, dict(span_cm=40.0, path="step"), rng, NOISE_PX)
    result = face_planes.solve_faces(cams, outlines)
    assert set(result) == set(outlines)
    photo_centre = _centre(cams[0])
    keys = {"normal", "corners_cm", "method", "hinge_edge", "residual_px", "views",
            "uncertainty_deg", "low_confidence", "reason"}
    for face, r in result.items():
        assert keys <= set(r), f"missing {keys - set(r)}"
        n_corners = len(outlines[face][0]["corners"])
        assert r["views"] == _views(outlines[face])
        assert isinstance(r["low_confidence"], (bool, np.bool_))
        if r["low_confidence"]:
            assert isinstance(r["reason"], str) and r["reason"]
        else:
            assert r["reason"] is None
        if r["normal"] is None:
            continue
        n = np.asarray(r["normal"], float)
        assert n.shape == (3,)
        assert abs(np.linalg.norm(n) - 1.0) < 1e-6
        corners = np.asarray(r["corners_cm"], float)
        assert corners.shape == (n_corners, 3)
        assert n @ (photo_centre - corners.mean(0)) > 0, "normal must point towards the photo's camera"
        assert r["method"] in ("hinge", "free")
        assert np.isfinite(float(r["residual_px"])) and float(r["residual_px"]) >= 0
        assert np.isfinite(float(r["uncertainty_deg"])) and 0 <= float(r["uncertainty_deg"]) <= 90
        if r["method"] == "hinge":
            i, j = (int(v) for v in r["hinge_edge"])
            assert i != j and 0 <= i < n_corners and 0 <= j < n_corners
            assert (i - j) % n_corners in (1, n_corners - 1), "the hinge is an edge: adjacent corners"
            assert np.allclose(corners[[i, j], 2], 0.0, atol=1e-6)
        else:
            assert r["hinge_edge"] is None


def test_deterministic(scenes):
    synth, sc, setup = _scene(scenes, "s_wedge_over35")
    rng = np.random.default_rng(10)
    cams, outlines, _ = _case(synth, sc, setup, 150.0, dict(span_cm=20.0, path="arc", arc_deg=15.0), rng, NOISE_PX)
    a = face_planes.solve_faces(copy.deepcopy(cams), copy.deepcopy(outlines))
    b = face_planes.solve_faces(copy.deepcopy(cams), copy.deepcopy(outlines))
    assert set(a) == set(b)
    for face in a:
        assert set(a[face]) == set(b[face])
        for k in a[face]:
            x, y = a[face][k], b[face][k]
            if x is None or isinstance(x, (str, bool, np.bool_)):
                assert x == y, (face, k)
            else:
                assert np.array_equal(np.asarray(x, float), np.asarray(y, float), equal_nan=True), (face, k)


# ---------------------------------------------------------------------------
# low confidence
# ---------------------------------------------------------------------------

def _good_face(scenes, rng, noise_px=0.0):
    """s_pyr4_wall0 at 150 cm with a 40 cm step: its first photo-visible face
    with every burst photo seeing it."""
    synth, sc, setup = _scene(scenes, "s_pyr4_wall0")
    cams, outlines, truth = _case(synth, sc, setup, 150.0, dict(span_cm=40.0, path="step"), rng, noise_px)
    face = next(f for f in outlines if _views(outlines[f]) == N_BURST and truth[f]["view_deg"] < 65)
    return cams, {face: outlines[face]}, truth[face]


def test_well_seen_face_is_not_low_confidence(scenes):
    cams, outlines, t = _good_face(scenes, np.random.default_rng(11))
    r = face_planes.solve_faces(cams, outlines)[next(iter(outlines))]
    assert not r["low_confidence"], r["reason"]
    assert r["reason"] is None
    assert _angle_deg(r["normal"], t["normal"]) < 0.5


def test_photo_only_face_has_no_normal_and_low_confidence(scenes):
    cams, outlines, _ = _good_face(scenes, np.random.default_rng(12))
    face = next(iter(outlines))
    outlines[face] = [outlines[face][0]] + [None] * N_BURST
    r = face_planes.solve_faces(cams, outlines)[face]
    assert r["normal"] is None
    assert r["corners_cm"] is None
    assert r["method"] is None
    assert r["hinge_edge"] is None
    assert r["views"] == 0
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


def test_guessed_photo_corner_is_low_confidence(scenes):
    cams, outlines, _ = _good_face(scenes, np.random.default_rng(13))
    face = next(iter(outlines))
    photo = outlines[face][0]
    guessed = np.zeros(len(photo["corners"]), bool)
    guessed[1] = True
    outlines[face][0] = {"corners": photo["corners"], "guessed": guessed}
    r = face_planes.solve_faces(cams, outlines)[face]
    assert r["normal"] is not None
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


def test_edge_on_face_in_photo_is_low_confidence(scenes):
    """A hinge face standing almost square to the wall, just left of the
    photo's line of sight: ~80 deg between its normal and the photo's view ray
    (over the contract's 75 deg), while the burst stepping right sees it well."""
    synth = _synth()
    fr = synth.wall_frame(0.0)
    corners = np.array([[-15.0, -25.0, 0.0], [-15.0, 25.0, 0.0], [-17.0, 25.0, 40.0], [-17.0, -25.0, 40.0]])
    normal = np.cross(corners[1] - corners[0], corners[3] - corners[0])
    normal /= np.linalg.norm(normal)
    photo = np.array([0.0, 0.0, 150.0])
    if normal @ (photo - corners.mean(0)) < 0:
        normal = -normal
    target = corners.mean(0)
    positions = [photo] + [photo + [dx, 0.0, 0.0] for dx in (20.0, 40.0, 60.0)]
    # fr is the identity frame with the origin on the wall, so world = wall frame.
    cams = [_camera(synth, p, target, fr) for p in positions]
    view = _view_angle(cams[0], corners, normal)
    assert 78.0 < view < 85.0, view
    assert all(_view_angle(c, corners, normal) < 70.0 for c in cams[2:])
    entries, _ = _outline(cams, corners, normal, np.random.default_rng(14))
    assert _views(entries) == 3
    r = face_planes.solve_faces(cams, {"edge_on": entries})["edge_on"]
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


def test_guessed_corner_in_used_burst_outline_is_low_confidence(scenes):
    cams, outlines, t = _good_face(scenes, np.random.default_rng(17))
    face = next(iter(outlines))
    burst = outlines[face][2]
    guessed = np.zeros(len(burst["corners"]), bool)
    guessed[0] = True
    outlines[face][2] = {"corners": burst["corners"], "guessed": guessed}
    r = face_planes.solve_faces(cams, outlines)[face]
    assert r["views"] == N_BURST
    assert r["normal"] is not None
    assert _angle_deg(r["normal"], t["normal"]) < 0.5
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


@pytest.mark.parametrize("n_corners", [0, 1, 2])
def test_burst_entry_with_fewer_than_3_corners_is_ignored(scenes, n_corners):
    """Ignored: not counted in views, and its guessed flags don't count either."""
    cams, outlines, t = _good_face(scenes, np.random.default_rng(18))
    face = next(iter(outlines))
    burst = outlines[face][2]
    outlines[face][2] = {"corners": np.asarray(burst["corners"], float)[:n_corners].reshape(n_corners, 2),
                         "guessed": np.ones(n_corners, bool)}
    r = face_planes.solve_faces(cams, outlines)[face]
    assert r["views"] == N_BURST - 1
    assert _angle_deg(r["normal"], t["normal"]) < 0.5
    assert not r["low_confidence"], r["reason"]
    assert r["reason"] is None


def test_inconsistent_burst_outline_gives_residual_over_6px(scenes):
    """One burst outline scaled 1.5x about its centre and moved 40 px: no plane
    fits every image, so the RMS residual passes the contract's 6 px."""
    cams, outlines, _ = _good_face(scenes, np.random.default_rng(19))
    face = next(iter(outlines))
    burst = outlines[face][2]
    px = np.asarray(burst["corners"], float)
    c = px.mean(0)
    outlines[face][2] = {"corners": c + 1.5 * (px - c) + [40.0, 0.0], "guessed": burst["guessed"]}
    r = face_planes.solve_faces(cams, outlines)[face]
    assert r["views"] == N_BURST
    assert float(r["residual_px"]) > 6.0, r["residual_px"]
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


def test_tiny_baseline_gives_uncertainty_over_10deg(scenes):
    """Burst photos within 1 cm of the photo, 3 px corner noise: the parallax
    (~19 px per cm of baseline at 150 cm) changes by under 1 px for a 10 deg
    turn of a 40 cm face, so the normal is not pinned down."""
    synth, sc, setup = _scene(scenes, "s_pyr4_wall0")
    photo = _photo_position(sc, setup, 150.0)
    positions = [photo] + [photo + d for d in ([0.3, 0.0, 0.0], [0.6, 0.0, 0.0], [1.0, 0.0, 0.0])]
    cams = [_camera(synth, p, setup["target"], setup["fr"]) for p in positions]
    rng = np.random.default_rng(20)
    face = None
    for f in _faces_wall(setup):
        if _view_angle(cams[0], f["corners"], f["normal"]) < 65:
            face = f
            break
    entries, _ = _outline(cams, face["corners"], face["normal"], rng, NOISE_PX)
    assert _views(entries) == 3
    assert not any(e["guessed"].any() for e in entries)
    r = face_planes.solve_faces(cams, {"tiny": entries})["tiny"]
    u = float(r["uncertainty_deg"])
    assert np.isfinite(u) and 10.0 < u <= 90.0, u
    assert r["low_confidence"]
    assert isinstance(r["reason"], str) and r["reason"]


def test_uncertainty_is_finite_and_within_0_to_90_on_every_scene(scenes):
    """One AC 10 configuration (150 cm, 20 cm step, 3 px noise) over every
    scene, every photo-visible face including small, edge-on and guessed ones."""
    synth, all_ = scenes
    checked = 0
    for si, (sc, setup) in enumerate(all_):
        rng = np.random.default_rng([38, 21, si])
        cams, outlines, _ = _case(synth, sc, setup, 150.0, dict(span_cm=20.0, path="step"), rng, NOISE_PX)
        if not outlines:
            continue
        for face, r in face_planes.solve_faces(cams, outlines).items():
            if r["normal"] is None:
                continue
            u = float(r["uncertainty_deg"])
            assert np.isfinite(u) and 0 <= u <= 90, (sc.name, face, u)
            assert (u > 10.0) <= bool(r["low_confidence"]), (sc.name, face, u)
            assert (float(r["residual_px"]) > 6.0) <= bool(r["low_confidence"]), (sc.name, face, r["residual_px"])
            checked += 1
    assert checked >= 20


# ---------------------------------------------------------------------------
# ValueError cases
# ---------------------------------------------------------------------------

def _value_error_case(scenes):
    cams, outlines, _ = _good_face(scenes, np.random.default_rng(15))
    return cams, outlines, next(iter(outlines))


@pytest.mark.parametrize("change", ["one_short", "one_long", "photo_none", "photo_two_corners"])
def test_value_errors(scenes, change):
    cams, outlines, face = _value_error_case(scenes)
    entries = outlines[face]
    if change == "one_short":
        outlines[face] = entries[:-1]
    elif change == "one_long":
        outlines[face] = entries + [entries[-1]]
    elif change == "photo_none":
        outlines[face] = [None] + entries[1:]
    else:
        photo = entries[0]
        outlines[face] = [{"corners": photo["corners"][:2], "guessed": photo["guessed"][:2]}] + entries[1:]
    with pytest.raises(ValueError):
        face_planes.solve_faces(cams, outlines)


@pytest.mark.parametrize("shape", ["collinear", "all_repeated", "two_points_repeated"])
def test_photo_outline_without_area_raises(scenes, shape):
    cams, outlines, face = _value_error_case(scenes)
    entries = outlines[face]
    px = np.asarray(entries[0]["corners"], float)
    a, b = px[0], px[1]
    n = len(px)
    if shape == "collinear":
        corners = a + np.linspace(0.0, 1.0, n)[:, None] * (b - a)
    elif shape == "all_repeated":
        corners = np.repeat(a[None], n, 0)
    else:
        corners = np.array([a, b] * ((n + 1) // 2))[:n]
    outlines[face] = [{"corners": corners, "guessed": np.zeros(n, bool)}] + entries[1:]
    with pytest.raises(ValueError):
        face_planes.solve_faces(cams, outlines)


def test_no_photo_edge_reaching_the_wall_raises():
    """A photo camera 150 cm out, looking along the wall (+x) with its right
    (+u) pointing away from it: every pixel right of the centre is a ray that
    never meets z = 0 in front of the camera."""
    R = np.array([[0.0, 0.0, 1.0],    # camera x (right)   = wall-frame +z
                  [0.0, -1.0, 0.0],   # camera y (down)    = wall-frame -y
                  [1.0, 0.0, 0.0]])   # camera z (forward) = wall-frame +x
    assert np.isclose(np.linalg.det(R), 1.0)
    cams = []
    for C in ([0.0, 0.0, 150.0], [0.0, 30.0, 150.0]):
        cams.append({"K": K.copy(), "R": R, "t": -R @ np.asarray(C)})
    square = np.array([[1200.0, 1500.0], [1600.0, 1500.0], [1600.0, 2300.0], [1200.0, 2300.0]])
    entries = [{"corners": square, "guessed": np.zeros(4, bool)},
               {"corners": square + [0.0, 120.0], "guessed": np.zeros(4, bool)}]
    with pytest.raises(ValueError):
        face_planes.solve_faces(cams, {"away": entries})


# ---------------------------------------------------------------------------
# report only: rotation error per burst photo (AC 10, not pass/fail)
# ---------------------------------------------------------------------------

@pytest.mark.slow  # three passes over the AC 10 grid
def test_report_rotation_error(scenes):
    synth, all_ = scenes
    print("\nAC 10 report: normal error (deg) with a random rotation error per burst photo, 3 px noise,"
          " faces not edge-on")
    print(f"{'rotation':>9}{'faces':>7}{'median':>8}{'p90':>8}{'max':>8}{'>10deg':>8}")
    for rot in (0.0, 0.5, 1.0):
        errs = []
        for ci, (d, label, kw) in enumerate(CONFIGS):
            for si, (sc, setup) in enumerate(all_):
                rng = np.random.default_rng([38, 13, ci, si, int(rot * 10)])
                cams, outlines, truth = _case(synth, sc, setup, d, kw, rng, NOISE_PX, rotation_deg=rot)
                if not outlines:
                    continue
                result = face_planes.solve_faces(cams, outlines)
                for name, t in truth.items():
                    if (_shortest_side(t["corners"]) < MIN_SIDE_CM or _views(outlines[name]) == 0
                            or t["view_deg"] > EDGE_ON_DEG):
                        continue
                    n = result[name]["normal"]
                    errs.append(180.0 if n is None else _angle_deg(n, t["normal"]))
        e = np.asarray(errs)
        print(f"{rot:>8.1f}°{len(e):>7}{np.median(e):>8.2f}{np.percentile(e, 90):>8.2f}{e.max():>8.2f}"
              f"{int((e > 10).sum()):>8}")
