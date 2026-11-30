"""Replay tool accuracy_checks/eval_volume_scan.py (#38, slice 4): tests written
from docs/milestones/v0.2/38-volume-scan-trial/spec.md ("Contracts (for the
Tester)", AC 6 and AC 7) and the trial-1 truth file
backend/field_captures_volumes/scan_trial_2026-11-27/truth.json.

    pair_faces(truth_faces, app_faces, aspect) -> one row per measured face, in order
        truth face: {name, angle_deg, polygon: [[x, y], ...]}   (normalised, on the photo)
        app face:   {steepness_deg, facing, n_points, outline: [{x, y}, ...]}
        row keys include name, truth, app (None when no app face lies mostly on
        the measured face), err, sign_counts (|angle_deg| >= 10) and sign_ok
        (when sign_counts; a missed face counts as wrong).
        Pairing is by position, not by angle.
        Slice 5: "mostly" is more than 50% of the app face inside the measured
        face's polygon; pairs are one-to-one, taken highest share first; a
        paired row carries `share`.
    lineup_needed(n) = ceil(0.75 n)

The spec doesn't say whether `truth` / `app` hold the angle or the whole face,
or whether `err` is signed, so the tests read an angle from either and compare
|err| with |app - truth|. It also doesn't say whether `share` is a fraction or
a percentage; paired shares are over 50%, so a value above 1 is read as a
percentage. "Share of the outline inside" is read as the share of the app
face's area (the outline is its polygon).
"""
import json
from pathlib import Path

import numpy as np
import pytest

from accuracy_checks import eval_volume_scan as evs

BACKEND = Path(__file__).resolve().parents[1]
TRUTH_JSON = BACKEND / "field_captures_volumes" / "scan_trial_2026-11-27" / "truth.json"

# Trial-1 photos reach the server as 3840 x 1776. Pairing in the cases below
# must not depend on the aspect (faces are fully inside, or far away), so
# tests that care run with both orientations.
ASPECTS = [3840 / 1776, 1776 / 3840, 1.0]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _square(cx, cy, half):
    return [(cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half)]


def _truth(name, angle, poly):
    return {"name": name, "angle_deg": angle, "polygon": [[x, y] for x, y in poly]}


def _app(steepness, poly, facing="out", n_points=150):
    return {"steepness_deg": steepness, "facing": facing, "facing_deg": 0.0, "n_points": n_points,
            "outline": [{"x": x, "y": y} for x, y in poly]}


def _shrink(poly, k):
    """Scale a (convex) polygon towards its centroid; k < 1 keeps it inside."""
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    return [(cx + k * (x - cx), cy + k * (y - cy)) for x, y in poly]


def _deg(value, what):
    """The angle in a row's `truth` / `app` entry: a number or a face dict."""
    if isinstance(value, dict):
        for key in ("steepness_deg", "angle_deg"):
            if key in value:
                return value[key]
        raise AssertionError(f"{what} is a dict without an angle: {value}")
    assert isinstance(value, (int, float)) and not isinstance(value, bool), f"{what} is {value!r}"
    return value


def _flag(row, key):
    """A row's yes/no field as a bool (numpy bools are fine: the spec doesn't fix the type)."""
    value = row[key]
    assert isinstance(value, (bool, np.bool_)), f"{key} is {value!r} in {row}"
    return bool(value)


def _share(row):
    """A paired row's share as a fraction (a percentage is accepted, see the module docstring)."""
    assert "share" in row, f"paired row without share: {row}"
    value = row["share"]
    assert isinstance(value, (int, float, np.floating)) and not isinstance(value, bool), f"share is {value!r}"
    value = float(value)
    return value / 100.0 if value > 1.0 + 1e-9 else value


def _rows(truth_faces, app_faces, aspect=1.0):
    rows = evs.pair_faces(truth_faces, app_faces, aspect)
    rows = list(rows)
    assert len(rows) == len(truth_faces), f"{len(rows)} rows for {len(truth_faces)} measured faces: {rows}"
    for row, t in zip(rows, truth_faces):
        assert isinstance(row, dict), row
        assert {"name", "truth", "app", "err", "sign_counts"} <= set(row), f"row keys {sorted(row)}"
        assert row["name"] == t["name"], f"rows out of order: {[r['name'] for r in rows]}"
        assert _deg(row["truth"], "truth") == t["angle_deg"], row
        if _flag(row, "sign_counts"):
            assert "sign_ok" in row, f"sign_counts row without sign_ok: {row}"
        if row["app"] is not None:
            # Slice 5: paired only when more than 50% of the app face is on the measured face.
            assert 0.5 < _share(row) <= 1.0 + 1e-6, f"paired with share {row['share']}: {row}"
    # One-to-one: no app face on two rows (the tests never pass two identical app faces).
    paired = [json.dumps(r["app"], sort_keys=True, default=str) for r in rows if isinstance(r["app"], dict)]
    assert len(paired) == len(set(paired)), f"one app face paired with two measured faces: {rows}"
    return rows


def _paired_angle(row):
    assert row["app"] is not None, f"{row['name']}: expected a paired app face, got None ({row})"
    return _deg(row["app"], "app")


def _assert_err(row):
    app, truth = _paired_angle(row), _deg(row["truth"], "truth")
    assert row["err"] is not None, row
    assert abs(abs(row["err"]) - abs(app - truth)) < 1e-6, f"err {row['err']} for app {app} vs truth {truth}"


# Two measured faces well apart, as on a wedge: A on the left, B on the right.
A_POLY = _square(0.30, 0.50, 0.10)
B_POLY = _square(0.70, 0.50, 0.10)


def _two_faces(angle_a=-40, angle_b=53):
    return [_truth("A", angle_a, A_POLY), _truth("B", angle_b, B_POLY)]


# ---------------------------------------------------------------------------
# pair_faces
# ---------------------------------------------------------------------------

def test_no_app_faces_one_unpaired_row_per_measured_face_in_order():
    truth = [_truth("left", -48, _square(0.2, 0.2, 0.05)),
             _truth("right", 7, _square(0.5, 0.5, 0.05)),
             _truth("bottom", 30, _square(0.8, 0.8, 0.05))]
    rows = _rows(truth, [])
    assert [r["name"] for r in rows] == ["left", "right", "bottom"]
    assert all(r["app"] is None for r in rows), rows


@pytest.mark.parametrize("aspect", ASPECTS)
def test_app_face_inside_measured_face_pairs_with_it(aspect):
    app = [_app(-35, _square(0.30, 0.50, 0.04))]  # entirely inside A
    rows = _rows(_two_faces(), app, aspect)
    assert _paired_angle(rows[0]) == -35
    _assert_err(rows[0])
    assert abs(rows[0]["err"]) == 5
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_far_away_app_face_pairs_with_nothing(aspect):
    app = [_app(-40, _square(0.50, 0.08, 0.04)), _app(53, _square(0.92, 0.92, 0.04))]
    rows = _rows(_two_faces(), app, aspect)
    assert all(r["app"] is None for r in rows), rows


@pytest.mark.parametrize("aspect", ASPECTS)
def test_pairing_is_by_position_not_angle(aspect):
    # Each app face carries the *other* measured face's angle.
    app = [_app(53, _square(0.30, 0.50, 0.05)), _app(-40, _square(0.70, 0.50, 0.05))]
    rows = _rows(_two_faces(-40, 53), app, aspect)
    assert _paired_angle(rows[0]) == 53, rows[0]
    assert _paired_angle(rows[1]) == -40, rows[1]
    for row in rows:
        _assert_err(row)
        assert abs(row["err"]) == 93
        assert _flag(row, "sign_counts") is True
        assert _flag(row, "sign_ok") is False, row


def test_app_face_order_does_not_matter():
    a_face, b_face = _app(-38, _square(0.30, 0.50, 0.05)), _app(50, _square(0.70, 0.50, 0.05))
    for app in ([a_face, b_face], [b_face, a_face]):
        rows = _rows(_two_faces(), app)
        assert _paired_angle(rows[0]) == -38
        assert _paired_angle(rows[1]) == 50


def test_more_app_faces_than_measured_faces_still_one_row_each():
    app = [_app(-38, _square(0.30, 0.50, 0.05)), _app(50, _square(0.70, 0.50, 0.05)),
           _app(10, _square(0.10, 0.10, 0.03)), _app(-5, _square(0.90, 0.10, 0.03))]
    rows = _rows(_two_faces(), app)
    assert _paired_angle(rows[0]) == -38
    assert _paired_angle(rows[1]) == 50


def test_app_face_barely_touching_is_not_mostly_on_it():
    # Overlap with A is a 0.02 x 0.02 corner: ~1% of the app face and of A.
    app = [_app(-40, [(0.38, 0.58), (0.60, 0.58), (0.60, 0.80), (0.38, 0.80)])]
    rows = _rows(_two_faces(), app)
    assert rows[0]["app"] is None, rows[0]
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_app_face_mostly_on_one_measured_face_pairs_with_that_one(aspect):
    # 0.15 wide: 0.12 of it over A (80%), the rest over the gap between A and B.
    app = [_app(-42, [(0.28, 0.45), (0.43, 0.45), (0.43, 0.55), (0.28, 0.55)])]
    rows = _rows(_two_faces(), app, aspect)
    assert _paired_angle(rows[0]) == -42
    assert abs(_share(rows[0]) - 0.8) <= 0.02, rows[0]  # share is an area ratio, so aspect-free
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_share_of_app_face_wholly_inside_is_one(aspect):
    rows = _rows(_two_faces(), [_app(-35, _square(0.30, 0.50, 0.04))], aspect)
    assert abs(_share(rows[0]) - 1.0) <= 0.02, rows[0]


def test_two_app_faces_on_one_measured_face_pairs_one_of_them():
    # Both wholly inside A (equal shares), so either may be the pair.
    app = [_app(-30, [(0.22, 0.42), (0.29, 0.42), (0.29, 0.58), (0.22, 0.58)]),
           _app(-45, [(0.31, 0.42), (0.38, 0.42), (0.38, 0.58), (0.31, 0.58)])]
    rows = _rows(_two_faces(), app)
    assert _paired_angle(rows[0]) in (-30, -45), rows[0]
    _assert_err(rows[0])
    assert rows[1]["app"] is None, rows[1]


# Slice 5 boundary cases on two measured faces that share an edge at x = 0.5:
# L = [0.25, 0.5] x [0.375, 0.625], R = [0.5, 0.75] x [0.375, 0.625].
# Coordinates are exact in binary and the aspects are powers of two, so a
# share of exactly one half is computed exactly.
L_POLY = [(0.25, 0.375), (0.5, 0.375), (0.5, 0.625), (0.25, 0.625)]
R_POLY = [(0.5, 0.375), (0.75, 0.375), (0.75, 0.625), (0.5, 0.625)]
EXACT_ASPECTS = [1.0, 2.0, 0.5]


def _adjacent_faces():
    return [_truth("L", -40, L_POLY), _truth("R", 30, R_POLY)]


def _rect(x0, x1, y0=0.4375, y1=0.5625):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


@pytest.mark.parametrize("aspect", EXACT_ASPECTS)
def test_app_face_split_50_50_across_two_faces_pairs_with_neither(aspect):
    # Half of the app face on L, half on R: not "more than 50%" on either.
    rows = _rows(_adjacent_faces(), [_app(-35, _rect(0.4375, 0.5625))], aspect)
    assert rows[0]["app"] is None, rows[0]
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_app_face_under_half_on_each_of_two_faces_pairs_with_neither(aspect):
    # 0.2 wide and 0.25 tall, centred on the shared edge, its top 0.05 above
    # both faces: 40% on L, 40% on R, 20% outside every measured face.
    app = [_app(-35, [(0.4, 0.325), (0.6, 0.325), (0.6, 0.575), (0.4, 0.575)])]
    rows = _rows(_adjacent_faces(), app, aspect)
    assert rows[0]["app"] is None, rows[0]
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", EXACT_ASPECTS)
def test_app_face_half_on_one_face_half_off_pairs_with_nothing(aspect):
    # Half on L, half to the left of it (outside every measured face).
    rows = _rows(_adjacent_faces(), [_app(-35, _rect(0.1875, 0.3125))], aspect)
    assert rows[0]["app"] is None, rows[0]
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_app_face_just_over_half_on_one_face_pairs_with_it(aspect):
    # 0.125 wide: 0.075 on L (60%), 0.05 on R (40%).
    rows = _rows(_adjacent_faces(), [_app(-35, _rect(0.425, 0.55))], aspect)
    assert _paired_angle(rows[0]) == -35, rows[0]
    assert abs(_share(rows[0]) - 0.6) <= 0.02, rows[0]
    assert rows[1]["app"] is None, rows[1]


@pytest.mark.parametrize("order", ["low-first", "high-first"])
def test_highest_share_pairs_first(order):
    # Both app faces are mostly on A: X has 70% on A (the rest in the gap),
    # Y lies wholly inside. A pairs with Y, whatever the order of the app faces.
    x = _app(-31, [(0.26, 0.45), (0.46, 0.45), (0.46, 0.55), (0.26, 0.55)])   # 0.2 wide, 0.14 over A
    y = _app(-44, _square(0.30, 0.50, 0.05))
    app = [x, y] if order == "low-first" else [y, x]
    rows = _rows(_two_faces(), app)
    assert _paired_angle(rows[0]) == -44, rows[0]
    assert abs(_share(rows[0]) - 1.0) <= 0.02, rows[0]
    assert rows[1]["app"] is None, rows[1]


def test_pairs_are_one_to_one_highest_share_first_across_overlapping_faces():
    # Measured faces A = [0.2, 0.5] and B = [0.35, 0.7] wide (same height)
    # overlap. App face X is wholly on A (share 1.0) and 87% on B; app face Y
    # is 83% on B and 17% on A. Highest share first: X -> A, then X is taken,
    # so B gets Y, not X.
    a = _truth("A", -40, [(0.2, 0.4), (0.5, 0.4), (0.5, 0.6), (0.2, 0.6)])
    b = _truth("B", 53, [(0.35, 0.4), (0.7, 0.4), (0.7, 0.6), (0.35, 0.6)])
    x = _app(-38, [(0.33, 0.42), (0.48, 0.42), (0.48, 0.58), (0.33, 0.58)])
    y = _app(50, [(0.45, 0.42), (0.75, 0.42), (0.75, 0.58), (0.45, 0.58)])
    for app in ([x, y], [y, x]):
        rows = _rows([a, b], app)
        assert _paired_angle(rows[0]) == -38, rows[0]
        assert _paired_angle(rows[1]) == 50, rows[1]
        assert abs(_share(rows[1]) - 0.25 / 0.30) <= 0.02, rows[1]


@pytest.mark.parametrize("angle, counts", [
    (-48, True), (30, True), (53, True), (-40, True), (10, True), (-10, True),
    (9.9, False), (-9.9, False), (7, False), (-5, False), (0, False),
])
def test_sign_counts_when_at_least_10_deg_from_vertical(angle, counts):
    rows = _rows([_truth("f", angle, A_POLY)], [])
    assert _flag(rows[0], "sign_counts") is counts, rows[0]


@pytest.mark.parametrize("truth_angle, app_angle, ok", [
    (-48, -40, True), (30, 22, True), (53, 60, True),
    (-48, 12, False), (30, -20, False), (-40, 35, False),
])
def test_sign_ok_compares_signs(truth_angle, app_angle, ok):
    rows = _rows([_truth("f", truth_angle, A_POLY)], [_app(app_angle, _square(0.30, 0.50, 0.05))])
    assert _flag(rows[0], "sign_counts") is True
    assert _flag(rows[0], "sign_ok") is ok, rows[0]


def test_missed_face_counts_as_wrong_sign():
    rows = _rows([_truth("f", -48, A_POLY)], [_app(-48, _square(0.85, 0.85, 0.05))])
    assert rows[0]["app"] is None
    assert _flag(rows[0], "sign_counts") is True
    assert _flag(rows[0], "sign_ok") is False, rows[0]


def test_near_vertical_face_error_still_reported():
    # AC 7: faces within 10 deg of vertical don't count for the sign, but their error is reported.
    rows = _rows([_truth("right", 7, A_POLY)], [_app(-5, _square(0.30, 0.50, 0.05))])
    assert _flag(rows[0], "sign_counts") is False
    _assert_err(rows[0])
    assert abs(rows[0]["err"]) == 12


# ---------------------------------------------------------------------------
# pair_faces on the trial-1 truth (reference data)
# ---------------------------------------------------------------------------

def _truth_scans():
    if not TRUTH_JSON.is_file():
        pytest.skip(f"{TRUTH_JSON} missing")
    return json.loads(TRUTH_JSON.read_text())["scans"]


@pytest.mark.parametrize("aspect", ASPECTS[:2])
def test_trial1_faces_that_count_for_the_sign(aspect):
    # AC 7: exactly 4 faces are >= 10 deg from vertical; with nothing found, each is wrong.
    counted = set()
    for scan_id, scan in _truth_scans().items():
        faces = [f for f in scan["faces"] if f.get("angle_deg") is not None]
        rows = _rows(faces, [], aspect)
        for row in rows:
            assert row["app"] is None
            if row["sign_counts"]:
                assert _flag(row, "sign_ok") is False, f"{scan_id} {row['name']}: missed face must count as wrong"
                counted.add((scan["image"], row["name"], _deg(row["truth"], "truth")))
    assert counted == {(1, "left", -48), (1, "bottom", 30), (2, "top", -40), (2, "bottom", 53)}, counted


@pytest.mark.parametrize("aspect", ASPECTS[:2])
def test_trial1_image1_faces_pair_with_faces_drawn_inside_them(aspect):
    # Image 1's three triangles, each with an app face at half size inside it,
    # given in reverse order, with the right signs.
    scan = next(s for s in _truth_scans().values() if s["image"] == 1 and s["faces"])
    faces = scan["faces"]
    app_angle = {"left": -41, "right": 3, "bottom": 36}
    app = [_app(app_angle[f["name"]], _shrink([tuple(p) for p in f["polygon"]], 0.5)) for f in reversed(faces)]
    rows = _rows(faces, app, aspect)
    for row, face in zip(rows, faces):
        assert _paired_angle(row) == app_angle[face["name"]], row
        _assert_err(row)
        assert _flag(row, "sign_counts") is (abs(face["angle_deg"]) >= 10)
        if row["sign_counts"]:
            assert _flag(row, "sign_ok") is True, row


# ---------------------------------------------------------------------------
# lineup_needed (AC 6: at least 75% of the burst photos line up)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("n, needed", [(8, 6), (9, 7), (7, 6)])
def test_lineup_needed_spec_examples(n, needed):
    assert evs.lineup_needed(n) == needed


@pytest.mark.parametrize("n", range(1, 25))
def test_lineup_needed_is_ceil_three_quarters(n):
    got = evs.lineup_needed(n)
    assert isinstance(got, int) and not isinstance(got, bool), repr(got)
    assert got == -(-3 * n // 4), f"lineup_needed({n}) = {got}"


# ---------------------------------------------------------------------------
# pair_faces, slice 7: base-edge faces pair by a probe point
# ---------------------------------------------------------------------------
#
# A base-edge app face is paired by the point BASE_PROBE_PX raster px inside
# the middle of its base edge, towards its outline's centre: it pairs with the
# measured face holding that point, and its share is exactly 1.0 or 0.0. The
# spec doesn't fix the raster's size, so the measured faces below put the
# probe well inside one face whatever it is: the "near" face reaches 0.18 of
# the photo in from the base edge (a raster under ~60 px would be needed to
# miss it) and starts just past the edge (any probe distance >= 0 lands in it).

def _base_app(steepness, poly, base, method="base_edge"):
    f = _app(steepness, poly)
    f["method"] = method
    if base is not None:
        f["base"] = [{"x": x, "y": y} for x, y in base]
    return f


TALL = _rect(0.40, 0.60, 0.10, 0.70)        # the app face: 0.2 wide, 0.6 tall
WIDE = _rect(0.10, 0.70, 0.40, 0.60)        # the app face for a left base edge: 0.6 wide, 0.2 tall
BASE_SIDES = {
    # side: (app outline, base edge, near measured face (holds the probe), far measured face, near's share)
    "bottom": (TALL, [(0.40, 0.70), (0.60, 0.70)], _rect(0.38, 0.62, 0.52, 0.72), _rect(0.38, 0.62, 0.05, 0.52), 0.3),
    "top": (TALL, [(0.60, 0.10), (0.40, 0.10)], _rect(0.38, 0.62, 0.08, 0.28), _rect(0.38, 0.62, 0.28, 0.75), 0.3),
    "left": (WIDE, [(0.10, 0.60), (0.10, 0.40)], _rect(0.08, 0.28, 0.38, 0.62), _rect(0.28, 0.75, 0.38, 0.62), 0.3),
}


def test_base_probe_px_constant():
    assert evs.BASE_PROBE_PX == 10


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("side", list(BASE_SIDES))
@pytest.mark.parametrize("order", ["near-first", "far-first"])
def test_base_edge_face_pairs_by_probe_not_by_outline_share(side, aspect, order):
    # 70% of the app face's outline is on the far face, but its base edge's
    # probe is in the near face: it pairs with the near face, share exactly 1.0.
    outline, base, near, far, _ = BASE_SIDES[side]
    near_t, far_t = _truth("near", -40, near), _truth("far", 30, far)
    truth = [near_t, far_t] if order == "near-first" else [far_t, near_t]
    rows = {r["name"]: r for r in _rows(truth, [_base_app(-37, outline, base)], aspect)}
    assert _paired_angle(rows["near"]) == -37, rows
    assert float(rows["near"]["share"]) == 1.0, rows["near"]
    assert rows["far"]["app"] is None, rows["far"]


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("side", list(BASE_SIDES))
def test_face_without_base_still_pairs_by_outline_share(side, aspect):
    outline, _, near, far, near_share = BASE_SIDES[side]
    for app in (_base_app(-37, outline, None, method="surface"), _app(-37, outline)):
        rows = {r["name"]: r for r in _rows([_truth("near", -40, near), _truth("far", 30, far)], [app], aspect)}
        assert _paired_angle(rows["far"]) == -37, rows
        assert abs(_share(rows["far"]) - (1.0 - near_share)) <= 0.02, rows["far"]
        assert rows["near"]["app"] is None, rows["near"]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_base_edge_face_with_probe_outside_every_measured_face_is_unpaired(aspect):
    # 75% of the outline lies on the one measured face, which stops 0.15 short
    # of the base edge: the probe is outside it, so no pair (share 0.0).
    far = _rect(0.38, 0.62, 0.05, 0.55)
    rows = _rows([_truth("far", 30, far)], [_base_app(-37, TALL, [(0.40, 0.70), (0.60, 0.70)])], aspect)
    assert rows[0]["app"] is None, rows[0]


@pytest.mark.parametrize("aspect", ASPECTS)
def test_base_probe_goes_towards_the_outline_centre(aspect):
    # One measured face just inside the base edge, one just outside it (beyond
    # the outline): the probe goes inwards.
    inside, outside = _rect(0.38, 0.62, 0.52, 0.70), _rect(0.38, 0.62, 0.70, 0.90)
    rows = _rows([_truth("outside", 20, outside), _truth("inside", -40, inside)],
                 [_base_app(-37, TALL, [(0.40, 0.70), (0.60, 0.70)])], aspect)
    assert rows[0]["app"] is None, rows[0]
    assert _paired_angle(rows[1]) == -37, rows[1]
    assert float(rows[1]["share"]) == 1.0, rows[1]


@pytest.mark.parametrize("order", ["base-first", "surface-first"])
def test_base_edge_share_one_beats_a_surface_face_on_the_same_measured_face(order):
    # The near face holds the base-edge face's probe (share 1.0) and 90% of a
    # small surface face. Highest share first: near gets the base-edge face;
    # the surface face's other 10% is on far, so far stays unpaired.
    outline, base, near, far, _ = BASE_SIDES["bottom"]
    b = _base_app(-37, outline, base)
    s = _base_app(12, _rect(0.45, 0.55, 0.50, 0.70), None, method="surface")
    app = [b, s] if order == "base-first" else [s, b]
    rows = {r["name"]: r for r in _rows([_truth("near", -40, near), _truth("far", 30, far)], app)}
    assert _paired_angle(rows["near"]) == -37, rows
    assert float(rows["near"]["share"]) == 1.0
    assert rows["far"]["app"] is None, rows["far"]


# ---------------------------------------------------------------------------
# run_one (slice 7b): never raises
# ---------------------------------------------------------------------------
#
# run_one(folder, truth, args, out_dir) -> dict. The spec doesn't say whether
# `truth` is truth.json as a whole or the scan's own entry, so the truth dict
# here is both: the whole file's keys, with the scan's entry keys copied to the
# top level. `args` has the replay CLI's options (from its --help). YOLO and
# the scan itself are replaced by fakes: these tests are about reading the
# saved scan and the truth, not about the scan.

from types import SimpleNamespace  # noqa: E402

from PIL import Image  # noqa: E402

from wall_analysis import detection, volume_scan  # noqa: E402

SCAN_NAME = "2026-11-27_000000_7btest00"
POLY_JSON = [{"x": 0.40, "y": 0.40}, {"x": 0.60, "y": 0.40}, {"x": 0.60, "y": 0.60}, {"x": 0.40, "y": 0.60}]
TRUTH_POLY = [[0.40, 0.40], [0.60, 0.40], [0.60, 0.60], [0.40, 0.60]]
FAKE_DETS = [{"id": 0, "class_name": "VOLUME", "confidence": 0.9, "centroid": {"x": 0.5, "y": 0.5},
              "polygon": POLY_JSON, "size": 0.04}]


def _fake_scan_result(n_frames):
    return {
        "faces": [{"steepness_deg": -35.0, "facing": "out", "facing_deg": 0.0, "n_points": 50, "method": "surface",
                   "outline": [{"x": 0.45, "y": 0.45}, {"x": 0.55, "y": 0.45}, {"x": 0.55, "y": 0.55},
                               {"x": 0.45, "y": 0.55}]}],
        "depth_cm": 12.0, "wall_angle_deg": 0.0, "frames_used": n_frames, "frames_sent": n_frames,
        "points": 300, "wall_features": 200, "focal_px": 2884, "focal_check_px": None,
        "photo_axis_ratio": 1.0, "seconds": 0.1,
        "frame_diagnostics": [{"frame": i, "source_frame": i, "wall_matches": 100, "sharpness": 500.0,
                               "used": True, "wall_inliers": 90, "photo_inliers": 90, "wall_ncc": 0.9,
                               "wall_ncc_peak": 0.5, "linked_from": None, "baseline_cm": 10.0 * (i + 1),
                               "turn_deg": 0.0} for i in range(n_frames)],
    }


def _write_jpeg(path, size=(320, 240), color=(150, 140, 130)):
    Image.new("RGB", size, color).save(path, format="JPEG")


def _make_scan(root, n_frames=3, name=SCAN_NAME):
    folder = root / name
    folder.mkdir(parents=True)
    _write_jpeg(folder / "photo.jpg")
    for i in range(n_frames):
        _write_jpeg(folder / f"frame_{i:02d}.jpg", color=(150 + i, 140, 130))
    scan = {"scan_id": name, "frames_received": n_frames, "gravity": [0.0, -9.8, 0.0], "bolt_spacing_cm": 20.0,
            "volume_polygon": POLY_JSON, "focal_35mm": None, "result": _fake_scan_result(n_frames)}
    (folder / "scan.json").write_text(json.dumps(scan))
    return folder


def _truth_for(faces=None, name=SCAN_NAME):
    if faces is None:
        faces = [{"name": "front", "angle_deg": -40, "points": "up", "polygon": TRUTH_POLY}]
    entry = {"image": 1, "volume": "7b test volume", "wall_angle_deg": None, "faces": faces}
    return {"bolt_spacing_cm": 25.0, "scans": {name: entry}, **entry}


@pytest.fixture
def replay(tmp_path, monkeypatch):
    """Fakes for YOLO and the scan; returns a function running run_one on a folder."""
    calls = {"scan": 0}

    def fake_detect(*a, **k):
        return [dict(d) for d in FAKE_DETS]

    def fake_scan(*a, **k):
        calls["scan"] += 1
        frames = k.get("frames", a[1] if len(a) > 1 else [])
        return _fake_scan_result(len(frames))

    monkeypatch.setattr(detection, "run_detection", fake_detect)
    for name in ("run_detection",):
        if hasattr(evs, name):
            monkeypatch.setattr(evs, name, fake_detect)
    monkeypatch.setattr(volume_scan, "scan_volume", fake_scan)
    if hasattr(evs, "scan_volume"):
        monkeypatch.setattr(evs, "scan_volume", fake_scan)

    out_dir = tmp_path / "replay_out"
    out_dir.mkdir()

    def run(folder, truth=None):
        truth = _truth_for() if truth is None else truth
        truth_path = tmp_path / "truth.json"
        truth_path.write_text(json.dumps(truth))
        args = SimpleNamespace(scans=[str(folder)], truth=str(truth_path), spacing=None, as_sent=False,
                               focal_35mm=None, refresh_detections=False, out=str(out_dir), json=None)
        entry = evs.run_one(folder, truth, args, out_dir)  # must not raise
        assert isinstance(entry, dict), f"run_one returned {type(entry).__name__}: {entry!r}"
        return entry

    def direct(folder, truth):
        """run_one with `truth` passed as is (None included)."""
        truth_path = tmp_path / "truth.json"
        truth_path.write_text(json.dumps(truth))
        args = SimpleNamespace(scans=[str(folder)], truth=str(truth_path), spacing=None, as_sent=False,
                               focal_35mm=None, refresh_detections=False, out=str(out_dir), json=None)
        entry = evs.run_one(folder, truth, args, out_dir)  # must not raise
        assert isinstance(entry, dict), f"run_one returned {type(entry).__name__}: {entry!r}"
        return entry

    run.calls = calls
    run.root = tmp_path / "scans"
    run.direct = direct
    return run


def _assert_error_entry(entry):
    assert entry.get("error"), f"no error in the entry: {entry}"


def test_run_one_valid_scan_has_no_error(replay):
    # The control: the same fakes and folder layout with nothing broken.
    entry = replay(_make_scan(replay.root))
    assert not entry.get("error"), entry
    assert replay.calls["scan"] == 1


def test_run_one_corrupt_photo(replay):
    folder = _make_scan(replay.root)
    (folder / "photo.jpg").write_bytes(b"not a jpeg at all")
    _assert_error_entry(replay(folder))


def test_run_one_missing_photo(replay):
    folder = _make_scan(replay.root)
    (folder / "photo.jpg").unlink()
    _assert_error_entry(replay(folder))


def test_run_one_missing_scan_json(replay):
    folder = _make_scan(replay.root)
    (folder / "scan.json").unlink()
    _assert_error_entry(replay(folder))


@pytest.mark.parametrize("text", ["{not json", "", "[1, 2, 3]", '"a string"'], ids=["broken", "empty", "list", "string"])
def test_run_one_invalid_scan_json(replay, text):
    folder = _make_scan(replay.root)
    (folder / "scan.json").write_text(text)
    _assert_error_entry(replay(folder))


def test_run_one_unreadable_frame(replay):
    folder = _make_scan(replay.root)
    (folder / "frame_01.jpg").write_bytes(b"\xff\xd8 garbage, not a frame")
    _assert_error_entry(replay(folder))


@pytest.mark.parametrize("polygon", [
    [[0.5], [0.6], [0.7]],                          # points without y
    [[0.1, 0.2], [0.3], [0.4, 0.5]],                # ragged
    [["a", "b"], ["c", "d"], ["e", "f"]],           # not numbers
    "not a polygon",
], ids=["no-y", "ragged", "strings", "string"])
def test_run_one_malformed_truth_polygon(replay, polygon):
    faces = [{"name": "front", "angle_deg": -40, "points": "up", "polygon": polygon}]
    _assert_error_entry(replay(_make_scan(replay.root), truth=_truth_for(faces)))


@pytest.mark.parametrize("exc", [volume_scan.ScanError("Couldn't line up enough burst photos with the wall."),
                                 RuntimeError("boom")], ids=["ScanError", "RuntimeError"])
def test_run_one_scan_failure_is_an_entry(replay, monkeypatch, exc):
    def failing(*a, **k):
        raise exc
    monkeypatch.setattr(volume_scan, "scan_volume", failing)
    if hasattr(evs, "scan_volume"):
        monkeypatch.setattr(evs, "scan_volume", failing)
    _assert_error_entry(replay(_make_scan(replay.root)))


REAL_SCAN_VOLUME = volume_scan.scan_volume  # taken before the replay fixture patches it


# ---------------------------------------------------------------------------
# run_one (slice 7d): null truth, malformed truth counted as missed, lineup_ok
# ---------------------------------------------------------------------------
#
# The entry's face rows are read from its `pairs` list (rows as pair_faces
# gives them: name, app, sign_counts, sign_ok, ...).

MALFORMED_POLYGONS = {
    "no-y": [[0.5], [0.6], [0.7]],
    "ragged": [[0.1, 0.2], [0.3], [0.4, 0.5]],
    "strings": [["a", "b"], ["c", "d"], ["e", "f"]],
    "string": "not a polygon",
}


def _pairs(entry):
    assert "pairs" in entry, f"entry has no pairs: keys {sorted(entry)}"
    rows = entry["pairs"]
    assert isinstance(rows, list), f"pairs is {rows!r}"
    return {r["name"]: r for r in rows}


def test_run_one_null_truth_gives_an_entry(replay):
    # truth=None passed straight to run_one: an entry, not an exception.
    replay.direct(_make_scan(replay.root), None)


def test_run_one_null_scan_entry_in_truth_gives_an_entry(replay):
    # The same as a null entry under truth.json's "scans" (the spec doesn't say
    # whether `truth` is the whole file or the scan's entry).
    replay.direct(_make_scan(replay.root), {"bolt_spacing_cm": 25.0, "scans": {SCAN_NAME: None}})


@pytest.mark.parametrize("polygon", list(MALFORMED_POLYGONS.values()), ids=list(MALFORMED_POLYGONS))
def test_run_one_malformed_truth_polygon_counts_the_face_as_missed(replay, polygon):
    # AC 7: a face >= 10 deg from vertical whose truth polygon is malformed is
    # still a row, unpaired, counting for the sign, and wrong.
    faces = [{"name": "front", "angle_deg": -40, "points": "up", "polygon": polygon}]
    entry = replay(_make_scan(replay.root), truth=_truth_for(faces))
    _assert_error_entry(entry)
    rows = _pairs(entry)
    assert "front" in rows, f"no row for the malformed face: {entry.get('pairs')}"
    row = rows["front"]
    assert row["app"] is None, row
    assert _flag(row, "sign_counts") is True, row
    assert "sign_ok" in row and _flag(row, "sign_ok") is False, row


@pytest.mark.parametrize("polygon", list(MALFORMED_POLYGONS.values()), ids=list(MALFORMED_POLYGONS))
def test_run_one_malformed_truth_polygon_counts_the_scans_faces_as_missed(replay, polygon):
    # The spec's 7d decision: a malformed polygon counts *that scan's* measured
    # faces as missed in AC 7, so the well-formed face (which the fake scan's
    # face lies inside) is missed too.
    faces = [{"name": "front", "angle_deg": -40, "points": "up", "polygon": TRUTH_POLY},
             {"name": "bad", "angle_deg": 30, "points": "down", "polygon": polygon}]
    entry = replay(_make_scan(replay.root), truth=_truth_for(faces))
    _assert_error_entry(entry)
    rows = _pairs(entry)
    assert set(rows) >= {"front", "bad"}, f"rows {sorted(rows)}"
    for name in ("front", "bad"):
        assert rows[name]["app"] is None, rows[name]
        assert _flag(rows[name], "sign_counts") is True, rows[name]
        assert _flag(rows[name], "sign_ok") is False, rows[name]


@pytest.mark.parametrize("left", [0, 1])
def test_run_one_scan_without_frames_does_not_line_up(replay, monkeypatch, left):
    # No (or one) frame_*.jpg in the folder: lineup_ok is false. The real
    # scan_volume is used, which raises for fewer than MIN_FRAMES frames.
    monkeypatch.setattr(volume_scan, "scan_volume", REAL_SCAN_VOLUME)
    if hasattr(evs, "scan_volume"):
        monkeypatch.setattr(evs, "scan_volume", REAL_SCAN_VOLUME)
    folder = _make_scan(replay.root)
    for p in sorted(folder.glob("frame_*.jpg"))[left:]:
        p.unlink()
    assert len(list(folder.glob("frame_*.jpg"))) == left
    entry = replay(folder)
    assert "lineup_ok" in entry, f"entry has no lineup_ok: keys {sorted(entry)}"
    assert _flag(entry, "lineup_ok") is False, entry


def test_run_one_scan_without_frames_does_not_line_up_even_if_the_scan_returns(replay):
    # The same with the fake scan, which returns a result for no frames
    # (frames_used 0, lineup_needed(0) == 0): 0 of 0 is not a line-up.
    folder = _make_scan(replay.root)
    for p in folder.glob("frame_*.jpg"):
        p.unlink()
    entry = replay(folder)
    assert "lineup_ok" in entry, f"entry has no lineup_ok: keys {sorted(entry)}"
    assert _flag(entry, "lineup_ok") is False, entry


def test_run_one_other_scans_still_run_after_a_broken_one(replay):
    bad = _make_scan(replay.root, name="2026-11-27_000000_7bbroken")
    (bad / "scan.json").write_text("{not json")
    good = _make_scan(replay.root)
    _assert_error_entry(replay(bad, truth=_truth_for(name=bad.name)))
    assert not replay(good).get("error")


# ---------------------------------------------------------------------------
# run_one / report (slice 7d): wall_plane_moved_deg / wall_plane_disagrees
# ---------------------------------------------------------------------------
#
# Spec (human, 2026-11-30): wall_plane_disagrees is null when there was no
# joint fit (wall_plane_moved_deg null), "unchecked, not agreed"; the replay
# prints "(unchecked: no joint fit)". A true flag is printed as a WARNING. The
# entry may hold the result's fields at its top level or under "result".
# report(o, truth) takes run_one's entry (signature seen at run time).

WALL_PLANE_CASES = {"agrees": (3.2, False), "disagrees": (18.9, True), "no_fit": (None, None)}


def _wall_plane_entry(replay, monkeypatch, moved, disagrees, name=SCAN_NAME):
    def fake(*a, **k):
        frames = k.get("frames", a[1] if len(a) > 1 else [])
        r = _fake_scan_result(len(frames))
        r.update(wall_plane_moved_deg=moved, wall_plane_disagrees=disagrees)
        return r
    monkeypatch.setattr(volume_scan, "scan_volume", fake)
    if hasattr(evs, "scan_volume"):
        monkeypatch.setattr(evs, "scan_volume", fake)
    entry = replay(_make_scan(replay.root, name=name), truth=_truth_for(name=name))
    assert not entry.get("error"), entry
    return entry


def _report_text(entry, capsys, name):
    capsys.readouterr()
    evs.report(entry, _truth_for(name=name))
    return capsys.readouterr().out


@pytest.mark.parametrize("case", list(WALL_PLANE_CASES))
def test_run_one_carries_the_wall_plane_fields(replay, monkeypatch, case):
    moved, disagrees = WALL_PLANE_CASES[case]
    entry = _wall_plane_entry(replay, monkeypatch, moved, disagrees)
    holder = entry if "wall_plane_disagrees" in entry else entry.get("result")
    assert isinstance(holder, dict) and "wall_plane_disagrees" in holder and "wall_plane_moved_deg" in holder, \
        f"wall plane fields not in the entry (nor its result): keys {sorted(entry)}"
    assert holder["wall_plane_moved_deg"] == moved, holder["wall_plane_moved_deg"]
    assert holder["wall_plane_disagrees"] is disagrees, holder["wall_plane_disagrees"]


def test_report_prints_unchecked_and_warning(replay, monkeypatch, capsys):
    # Counted against the agreeing case, so other lines of the report that
    # might say "WARNING" or "unchecked" don't matter.
    out = {}
    for case, (moved, disagrees) in WALL_PLANE_CASES.items():
        name = f"2026-11-27_000000_7d{case}"
        out[case] = _report_text(_wall_plane_entry(replay, monkeypatch, moved, disagrees, name), capsys, name)
    assert out["no_fit"].lower().count("unchecked") > out["agrees"].lower().count("unchecked"), \
        f"no 'unchecked' for a null flag:\n{out['no_fit']}"
    assert out["disagrees"].count("WARNING") > out["agrees"].count("WARNING"), \
        f"no WARNING for wall_plane_disagrees true:\n{out['disagrees']}"
