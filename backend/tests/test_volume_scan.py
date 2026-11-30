"""Volume scan (test feature): tests written from docs/milestones/v0.2/38-volume-scan-trial/spec.md.

Fast tests cover the POST /dev/volume-scan contract (scan_volume and YOLO
patched, scans saved under tmp_path) and scan_volume's input rules. Slow
tests cover acceptance criterion 1 on synthetic sweeps from
experiments/two_photo/synth.py (each rendered image takes ~15 s).

Slice 4 contracts (frame_diagnostics, ScanError.diagnostics, determinism, and
the endpoint saving diagnostics on a failed line-up) are tested fast on a
drawn front-on wall: a bolt lattice plus speckle texture, with burst frames
that are the photo shifted sideways (a camera step parallel to a front-on
wall moves the whole picture by the same amount, so each frame's true camera
move is known), or noise images that share nothing with the photo.

Slice 5 (chained line-up): every diagnostics entry has `source_frame`; a used
(lined-up) entry has photo_inliers, wall_ncc, wall_ncc_peak, linked_from and
turn_deg, and passes the pose check (volume_scan.MIN_* thresholds);
wall_inliers may exceed wall_matches; the result has `wall_features`. These
are checked on every diagnostics list the tests see (_assert_diagnostics).
Slow tests cover AC 6's synthetic part: step, arc (45 deg, phone turned to
keep the volume centred) and height (40 cm drop) sweeps from synth.py with
known camera moves, where every burst photo must line up within 2 cm and 1 deg.

Slices 6-7 and 7b (review fixes): _focal_px and the result's focal_px /
focal_check_px; each face's method / base, the 8 deg duplicate rule and the
MAX_FACES cap; the 7b frame_diagnostics rules (linked_from is a `frame` index,
one attempt per unused entry, served_as_link only on unused frames, wall_matches
not per attempt), checked on every diagnostics list via _assert_diagnostics;
the line-up failure message; robustness to a singular homography; the
endpoint's 422 on a result that isn't valid JSON (NaN). The fast tests that
need a turned camera use a *planar* wall rendered exactly from any camera pose
(a plane-induced homography of a larger drawn wall), so an arc with the phone
turned to keep the volume centred costs no ray tracing. Slow tests add AC 1 on
the arc and height paths (decided 2026-11-27).

Slice 7d (the 7b reviewer's gaps): served_as_link true exactly on an unused
frame another entry's linked_from names (in _assert_one_attempt, so on every
diagnostics list), including a chain through a frame rejected for its
baseline; the MAX_FACES cap forced with more base-edge candidates than the
cap; base_edge faces on concave outlines (U, L, chevron) facing out of the
volume across their base edge.

Slice 7d (2026-11-30): wall_plane_moved_deg / wall_plane_disagrees on results
and through the endpoint; the joint fit's guard reasons on the shared wall
plane (never "too few wall inliers"), reached by wrapping `_joint_pose`; guard
rejections kept when no joint fit comes out; the endpoint's 422 (and saved
scan.json) on a result value that is neither JSON nor float()-convertible.
"""
import functools
import inspect
import io
import json
import math
import random
import re
import statistics
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image

from api import main
from wall_analysis import angle, volume_scan
from api.main import app

BACKEND = Path(__file__).resolve().parents[1]
SYNTH_DIR = BACKEND / "experiments" / "two_photo"

RESPONSE_KEYS = {"scan_id", "faces", "depth_cm", "wall_angle_deg", "frames_used", "frames_sent", "seconds"}
FACE_KEYS = {"steepness_deg", "facing", "facing_deg", "outline", "n_points"}
FACINGS = {"out", "left", "right", "undefined"}
FRAME_FILE = re.compile(r"^frame_\d\d\.jpg$")

POLYGON = [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.4}, {"x": 0.6, "y": 0.6}, {"x": 0.4, "y": 0.6}]
GRAVITY = [0.0, -9.5, 2.4]


# ---------------------------------------------------------------------------
# helpers / fixtures
# ---------------------------------------------------------------------------

def _jpeg(size=(64, 48), color=(120, 80, 40)):
    buf = io.BytesIO()
    Image.new("RGB", size, color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _fake_result(frames_sent=3):
    """What scan_volume returns per the contract: the response fields except
    scan_id, plus points, photo_axis_ratio and frame_diagnostics."""
    return {
        "faces": [
            {"steepness_deg": 23.0, "facing": "out", "facing_deg": 1.5,
             "outline": [{"x": 0.45, "y": 0.45}, {"x": 0.55, "y": 0.45}, {"x": 0.5, "y": 0.55}],
             "n_points": 120},
            {"steepness_deg": -10.0, "facing": "left", "facing_deg": -40.0,
             "outline": [{"x": 0.40, "y": 0.45}, {"x": 0.45, "y": 0.45}, {"x": 0.42, "y": 0.55}],
             "n_points": 80},
        ],
        "depth_cm": 30.0,
        "wall_angle_deg": 20.0,
        "frames_used": min(frames_sent, 12),
        "frames_sent": frames_sent,
        "seconds": 1.25,
        "points": [[0.0, 0.0, 1.0]],
        "photo_axis_ratio": 1.01,
        "frame_diagnostics": [],
    }


@pytest.fixture
def scans_dir(tmp_path, monkeypatch):
    d = tmp_path / "scans"
    d.mkdir()
    monkeypatch.setattr(main, "SCANS_DIR", d)
    return d


@pytest.fixture
def fake_scan():
    """Patches volume_scan.scan_volume (and main's own name for it, if main
    imported the function directly) with one shared mock."""
    mock = MagicMock(side_effect=lambda *a, **k: _fake_result(len(_bound(a, k)["frames"])))
    patches = [patch.object(volume_scan, "scan_volume", mock)]
    if hasattr(main, "scan_volume"):
        patches.append(patch.object(main, "scan_volume", mock))
    for p in patches:
        p.start()
    yield mock
    for p in reversed(patches):
        p.stop()


REAL_SCAN_VOLUME = volume_scan.scan_volume


def _bound(args, kwargs):
    """Call arguments by name, using the real scan_volume signature."""
    b = inspect.signature(REAL_SCAN_VOLUME).bind(*args, **kwargs)
    b.apply_defaults()
    return b.arguments


async def _post(photo=None, frames=None, polygon=POLYGON, gravity=None, spacing=None):
    photo = _jpeg((640, 480)) if photo is None else photo
    frames = [_jpeg((640, 480)) for _ in range(3)] if frames is None else frames
    files = [("photo", ("photo.jpg", photo, "image/jpeg"))]
    files += [("frames", (f"f{i}.jpg", fr, "image/jpeg")) for i, fr in enumerate(frames)]
    data = {}
    if polygon is not None:
        data["volume_polygon"] = polygon if isinstance(polygon, str) else json.dumps(polygon)
    if gravity is not None:
        data["gravity"] = gravity if isinstance(gravity, str) else json.dumps(gravity)
    if spacing is not None:
        data["bolt_spacing_cm"] = str(spacing)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        return await ac.post("/dev/volume-scan", files=files, data=data)


def _scan_json(scans_dir, scan_id):
    folder = scans_dir / scan_id
    assert folder.is_dir(), f"no scan folder {folder}"
    path = folder / "scan.json"
    assert path.is_file(), "scan.json not saved"
    return json.loads(path.read_text())


def _assert_422_saved(response, scans_dir):
    assert response.status_code == 422, response.text
    body = response.json()
    assert isinstance(body.get("detail"), str) and body["detail"].strip(), body
    assert isinstance(body.get("scan_id"), str) and body["scan_id"], body
    saved = _scan_json(scans_dir, body["scan_id"])
    assert saved.get("error"), f"scan.json has no error: {saved}"
    assert "result" not in saved or not saved["result"]
    return body


# ---------------------------------------------------------------------------
# endpoint: success
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_success_returns_documented_shape(scans_dir, fake_scan, mock_run_detection):
    r = await _post(gravity=GRAVITY, spacing=25)
    assert r.status_code == 200, r.text
    body = r.json()
    assert RESPONSE_KEYS <= set(body), set(body)
    assert isinstance(body["scan_id"], str) and body["scan_id"]
    assert isinstance(body["faces"], list) and len(body["faces"]) == 2
    for face in body["faces"]:
        assert FACE_KEYS <= set(face)
        assert face["facing"] in FACINGS
        assert isinstance(face["n_points"], int)
        assert all(set(p) >= {"x", "y"} for p in face["outline"])
    assert body["faces"][0]["steepness_deg"] == 23.0
    assert body["depth_cm"] == 30.0
    assert body["wall_angle_deg"] == 20.0
    assert body["frames_sent"] == 3
    assert isinstance(body["frames_used"], int)
    assert isinstance(body["seconds"], (int, float))


@pytest.mark.anyio
async def test_success_saves_inputs_result_and_template(scans_dir, fake_scan, mock_run_detection):
    r = await _post(frames=[_jpeg((640, 480)) for _ in range(4)])
    assert r.status_code == 200, r.text
    scan_id = r.json()["scan_id"]
    folder = scans_dir / scan_id
    assert (folder / "photo.jpg").is_file()
    Image.open(folder / "photo.jpg").verify()
    frame_files = sorted(p.name for p in folder.iterdir() if FRAME_FILE.match(p.name))
    assert len(frame_files) == 4, sorted(p.name for p in folder.iterdir())
    saved = _scan_json(scans_dir, scan_id)
    assert saved.get("result"), saved
    assert not saved.get("error")
    json.loads((folder / "volume.json").read_text())  # a valid JSON template


@pytest.mark.anyio
async def test_each_request_gets_a_new_folder(scans_dir, fake_scan, mock_run_detection):
    a = (await _post()).json()["scan_id"]
    b = (await _post()).json()["scan_id"]
    assert a != b
    assert (scans_dir / a).is_dir() and (scans_dir / b).is_dir()


@pytest.mark.anyio
async def test_scan_volume_gets_inputs(scans_dir, fake_scan, mock_run_detection, sample_detections):
    r = await _post(gravity=GRAVITY, spacing=30)
    assert r.status_code == 200, r.text
    fake_scan.assert_called_once()
    args = _bound(fake_scan.call_args.args, fake_scan.call_args.kwargs)
    assert isinstance(args["photo"], Image.Image)
    assert len(args["frames"]) == 3 and all(isinstance(f, Image.Image) for f in args["frames"])
    poly = [(p["x"], p["y"]) for p in args["volume_polygon"]] if isinstance(args["volume_polygon"][0], dict) \
        else [tuple(p) for p in args["volume_polygon"]]
    assert poly == [(p["x"], p["y"]) for p in POLYGON]
    assert args["detections"] == sample_detections
    assert args["gravity_reading"] is not None
    assert float(args["bolt_spacing_cm"]) == 30.0
    mock_run_detection.assert_called_once()


@pytest.mark.anyio
async def test_default_spacing_is_20(scans_dir, fake_scan, mock_run_detection):
    r = await _post()
    assert r.status_code == 200, r.text
    args = _bound(fake_scan.call_args.args, fake_scan.call_args.kwargs)
    assert float(args["bolt_spacing_cm"]) == 20.0


@pytest.mark.anyio
@pytest.mark.parametrize("spacing", [10, 50])
async def test_spacing_range_ends_accepted(scans_dir, fake_scan, mock_run_detection, spacing):
    r = await _post(spacing=spacing)
    assert r.status_code == 200, r.text


@pytest.mark.anyio
async def test_yolo_failure_does_not_stop_scan(scans_dir, fake_scan):
    with patch("api.main.detection.run_detection", side_effect=RuntimeError("model blew up")):
        r = await _post()
    assert r.status_code == 200, r.text
    fake_scan.assert_called_once()
    assert (scans_dir / r.json()["scan_id"] / "scan.json").is_file()


@pytest.mark.anyio
async def test_twenty_frames_accepted(scans_dir, fake_scan, mock_run_detection):
    r = await _post(frames=[_jpeg() for _ in range(20)])
    assert r.status_code == 200, r.text
    args = _bound(fake_scan.call_args.args, fake_scan.call_args.kwargs)
    assert len(args["frames"]) == 20  # thinning to 12 is scan_volume's job


# ---------------------------------------------------------------------------
# endpoint: 422s, each saved with an error
# ---------------------------------------------------------------------------

@pytest.mark.anyio
@pytest.mark.parametrize("polygon", [
    "not json",
    "{}",
    '{"x": 0.5, "y": 0.5}',
    "[]",
    json.dumps([{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.6}]),          # too short
    json.dumps([{"x": 0.4}, {"y": 0.4}, {"x": 0.6, "y": 0.6}]),          # missing keys
    json.dumps([{"x": "a", "y": 0.4}, {"x": 0.6, "y": 0.4}, {"x": 0.5, "y": 0.6}]),
    json.dumps([1, 2, 3]),
])
async def test_bad_polygon_422(scans_dir, fake_scan, mock_run_detection, polygon):
    r = await _post(polygon=polygon)
    _assert_422_saved(r, scans_dir)
    fake_scan.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("spacing", ["abc", "", "nan", "inf", 5, 9.9, 50.1, 60, -20, 0])
async def test_bad_spacing_422(scans_dir, fake_scan, mock_run_detection, spacing):
    r = await _post(spacing=spacing)
    if spacing == "" and r.status_code == 200:
        pytest.skip("empty spacing treated as absent (spec doesn't say)")
    _assert_422_saved(r, scans_dir)
    fake_scan.assert_not_called()


@pytest.mark.anyio
async def test_more_than_20_frames_422(scans_dir, fake_scan, mock_run_detection):
    r = await _post(frames=[_jpeg() for _ in range(21)])
    _assert_422_saved(r, scans_dir)
    fake_scan.assert_not_called()


@pytest.mark.anyio
async def test_unreadable_photo_422(scans_dir, fake_scan, mock_run_detection):
    r = await _post(photo=b"definitely not an image")
    _assert_422_saved(r, scans_dir)
    fake_scan.assert_not_called()


@pytest.mark.anyio
async def test_unreadable_frame_422(scans_dir, fake_scan, mock_run_detection):
    r = await _post(frames=[_jpeg(), b"garbage bytes", _jpeg()])
    _assert_422_saved(r, scans_dir)
    fake_scan.assert_not_called()


@pytest.mark.anyio
async def test_scan_error_422_with_its_message(scans_dir, fake_scan, mock_run_detection):
    fake_scan.side_effect = volume_scan.ScanError("No bolt grid at the volume.")
    r = await _post()
    body = _assert_422_saved(r, scans_dir)
    assert "No bolt grid at the volume." in body["detail"]


@pytest.mark.anyio
async def test_unexpected_exception_422_not_500(scans_dir, fake_scan, mock_run_detection):
    fake_scan.side_effect = ZeroDivisionError("boom")
    r = await _post()
    _assert_422_saved(r, scans_dir)


@pytest.mark.anyio
async def test_missing_required_fields_never_500(scans_dir, fake_scan, mock_run_detection):
    # Missing polygon / frames / photo: framework validation is fine, but never a 500.
    r = await _post(polygon=None)
    assert r.status_code == 422
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        r = await ac.post("/dev/volume-scan", files=[("photo", ("p.jpg", _jpeg(), "image/jpeg"))],
                          data={"volume_polygon": json.dumps(POLYGON)})
        assert r.status_code == 422
        r = await ac.post("/dev/volume-scan", files=[("frames", ("f.jpg", _jpeg(), "image/jpeg"))],
                          data={"volume_polygon": json.dumps(POLYGON)})
        assert r.status_code == 422
    fake_scan.assert_not_called()


# ---------------------------------------------------------------------------
# scan_volume input rules (fast)
# ---------------------------------------------------------------------------

def _img():
    return Image.new("RGB", (640, 480), color=(120, 165, 205))


DETS = [{"id": 0, "class_name": "VOLUME", "confidence": 1.0, "polygon": POLYGON}]


def test_constants_and_error_type():
    assert volume_scan.MIN_FRAMES == 2
    assert volume_scan.MAX_FRAMES == 12
    assert issubclass(volume_scan.ScanError, ValueError)


POSE_CHECK_CONSTANTS = ["MIN_WALL_INLIERS", "MIN_PHOTO_INLIERS", "MIN_WALL_NCC", "MIN_NCC_PEAK",
                        "MIN_BASELINE_CM", "MAX_BASELINE_CM"]


def test_pose_check_constants():
    # Slice 5: the pose check's thresholds are module constants; the baseline cap is now 500 cm.
    for name in POSE_CHECK_CONSTANTS:
        assert hasattr(volume_scan, name), f"volume_scan.{name} missing"
        value = getattr(volume_scan, name)
        assert isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value), \
            f"{name} = {value!r}"
    assert volume_scan.MAX_BASELINE_CM == 500
    assert volume_scan.MIN_BASELINE_CM < volume_scan.MAX_BASELINE_CM
    assert -1.0 <= volume_scan.MIN_WALL_NCC <= 1.0, volume_scan.MIN_WALL_NCC


@pytest.mark.parametrize("n", [0, 1])
def test_too_few_frames_raises(n):
    with pytest.raises(volume_scan.ScanError) as e:
        volume_scan.scan_volume(_img(), [_img() for _ in range(n)], POLYGON, DETS)
    assert str(e.value).strip()


@pytest.mark.parametrize("polygon", [
    [],
    [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.6}],
    [{"x": 0.4, "y": 0.4}, {"x": 0.5, "y": 0.5}, {"x": 0.6, "y": 0.6}],  # collinear, zero area
    [{"x": 0.5, "y": 0.5}] * 4,                                          # one point repeated
])
def test_degenerate_polygon_raises(polygon):
    # Blank images have no bolt grid either, so any ScanError passes here; the
    # contract only promises a ScanError (not which check fires first).
    with pytest.raises(volume_scan.ScanError):
        volume_scan.scan_volume(_img(), [_img() for _ in range(3)], polygon, DETS)


# ---------------------------------------------------------------------------
# slice 4: frame_diagnostics, ScanError.diagnostics, determinism (fast)
# ---------------------------------------------------------------------------
#
# The photo is a drawn front-on wall: light grey with grain, 4000 small dark
# speckles (texture for matching), and a centred-square bolt lattice of side
# LAT_S px (the same lattice test_bolts.py draws). With bolt_spacing_cm =
# SPACING_CM, LAT_S px on the wall is SPACING_CM cm. A frame shifted by dx px
# is the view after the camera moved |dx| / LAT_S * SPACING_CM cm sideways.

LAT_W, LAT_H, LAT_S, LAT_D = 1600, 1200, 120, 12
SPACING_CM = 25.0
UPRIGHT_GRAVITY = [0.0, -9.8, 0.0]
DIAG_REQUIRED = {"frame", "source_frame", "wall_matches", "sharpness", "used"}
# Slice 5: fields of a lined-up (used) frame.
LINEUP_FIELDS = {"wall_inliers", "baseline_cm", "photo_inliers", "wall_ncc", "wall_ncc_peak", "linked_from",
                 "turn_deg"}
# Diagnostics may be rounded for scan.json, while the pose check runs on the
# unrounded numbers; allow half a unit of a 2-decimal NCC / 1-decimal cm value
# when checking that a used frame passed the thresholds.
NCC_ROUNDING, CM_ROUNDING = 0.005, 0.05


def _discs(canvas, centres, diameters, contrast):
    h, w = canvas.shape
    ss = 4
    mask = np.zeros((h * ss, w * ss), dtype=np.uint8)
    for (x, y), d in zip(centres, diameters):
        cv2.circle(mask, (int(round(x * ss)), int(round(y * ss))), max(1, int(round(d / 2 * ss))), 255,
                   thickness=-1, lineType=cv2.LINE_AA)
    mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
    return canvas * (1.0 - contrast * mask)


@functools.lru_cache(maxsize=None)
def _wall_array(lattice=True):
    """RGB uint8 array of the drawn wall (with or without the bolt lattice)."""
    rng = np.random.default_rng(0)
    canvas = 205.0 + rng.normal(0.0, 4.0, size=(LAT_H, LAT_W)).astype(np.float32)
    if lattice:
        cx, cy, margin = LAT_W / 2, LAT_H / 2, 0.25 * LAT_S
        n = int(max(LAT_W, LAT_H) / LAT_S) + 3
        pts = [(cx + (i + du) * LAT_S, cy + (j + du) * LAT_S)
               for i in range(-n, n + 1) for j in range(-n, n + 1) for du in (0.0, 0.5)]
        pts = [(x, y) for x, y in pts if margin <= x <= LAT_W - margin and margin <= y <= LAT_H - margin]
        canvas = _discs(canvas, pts, [LAT_D] * len(pts), 0.75)
    n_speckle = 4000
    sx, sy = rng.uniform(0, LAT_W, n_speckle), rng.uniform(0, LAT_H, n_speckle)
    sd = rng.uniform(2.0, 5.0, n_speckle)
    canvas = _discs(canvas, list(zip(sx, sy)), list(sd), 0.7)
    grey = np.clip(canvas, 0, 255).astype(np.uint8)
    arr = np.stack([grey, grey, grey], axis=-1)
    arr.setflags(write=False)
    return arr


def _wall_photo(lattice=True):
    return Image.fromarray(_wall_array(lattice).copy())


def _shifted(dx, lattice=True):
    """The photo moved dx px sideways (dx < 0: the camera stepped right)."""
    m = np.float32([[1, 0, dx], [0, 1, 0]])
    arr = cv2.warpAffine(_wall_array(lattice), m, (LAT_W, LAT_H), borderMode=cv2.BORDER_REFLECT)
    return Image.fromarray(arr)


def _true_move_cm(dx):
    return abs(dx) / LAT_S * SPACING_CM


def _noise_frame(seed):
    rng = np.random.default_rng(1000 + seed)
    return Image.fromarray(rng.integers(0, 256, (LAT_H, LAT_W, 3), dtype=np.uint8))


def _grainy(img, sigma, seed):
    rng = np.random.default_rng(2000 + seed)
    a = np.asarray(img).astype(np.float32) + rng.normal(0.0, sigma, (LAT_H, LAT_W, 1)).astype(np.float32)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def _blurred(img, sigma):
    return Image.fromarray(cv2.GaussianBlur(np.asarray(img), (0, 0), sigma))


def _scan(frames, photo=None, polygon=POLYGON):
    return volume_scan.scan_volume(
        _wall_photo() if photo is None else photo, frames, polygon, DETS,
        gravity_reading=UPRIGHT_GRAVITY, bolt_spacing_cm=SPACING_CM)


def _scan_error(frames, photo=None, polygon=POLYGON):
    with pytest.raises(volume_scan.ScanError) as e:
        _scan(frames, photo=photo, polygon=polygon)
    assert str(e.value).strip(), "ScanError without a message"
    return e.value


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _assert_lineup_fields(entry):
    """Slice 5: the numbers of a lined-up frame, and the pose check it passed."""
    assert LINEUP_FIELDS <= set(entry), f"used frame missing {LINEUP_FIELDS - set(entry)}: {entry}"
    wi, pi = entry["wall_inliers"], entry["photo_inliers"]
    assert _is_int(wi) and wi > 0, entry
    assert _is_int(pi) and pi >= 0, entry
    # wall_inliers also counts guided and neighbour matches, so it includes the
    # photo's own inliers (and may exceed wall_matches, which it is not checked against).
    assert pi <= wi, f"photo_inliers {pi} > wall_inliers {wi}: {entry}"
    assert _is_num(entry["wall_ncc"]) and -1.0 - 1e-9 <= entry["wall_ncc"] <= 1.0 + 1e-9, entry
    assert _is_num(entry["wall_ncc_peak"]), entry
    assert _is_num(entry["turn_deg"]) and entry["turn_deg"] >= 0.0, entry
    assert _is_num(entry["baseline_cm"]), entry
    lf = entry["linked_from"]
    assert lf is None or _is_int(lf), f"linked_from is {lf!r}: {entry}"
    # The pose check (spec, "Changed in slice 5"): used implies every threshold holds.
    vs = volume_scan
    assert wi >= vs.MIN_WALL_INLIERS, f"used with wall_inliers {wi} < {vs.MIN_WALL_INLIERS}: {entry}"
    assert pi >= vs.MIN_PHOTO_INLIERS, f"used with photo_inliers {pi} < {vs.MIN_PHOTO_INLIERS}: {entry}"
    assert entry["wall_ncc"] >= vs.MIN_WALL_NCC - NCC_ROUNDING, \
        f"used with wall_ncc {entry['wall_ncc']} < {vs.MIN_WALL_NCC}: {entry}"
    assert entry["wall_ncc_peak"] >= vs.MIN_NCC_PEAK - NCC_ROUNDING, \
        f"used with wall_ncc_peak {entry['wall_ncc_peak']} < {vs.MIN_NCC_PEAK}: {entry}"
    b = entry["baseline_cm"]
    assert vs.MIN_BASELINE_CM - CM_ROUNDING <= b <= vs.MAX_BASELINE_CM + CM_ROUNDING, \
        f"used with baseline {b} cm outside {vs.MIN_BASELINE_CM}..{vs.MAX_BASELINE_CM}: {entry}"


def _assert_diag_entry(entry):
    assert isinstance(entry, dict), entry
    assert DIAG_REQUIRED <= set(entry), f"missing {DIAG_REQUIRED - set(entry)} in {entry}"
    assert _is_int(entry["frame"]), entry
    assert _is_int(entry["source_frame"]) and entry["source_frame"] >= 0, entry
    assert _is_int(entry["wall_matches"]), entry
    assert entry["wall_matches"] >= 0, entry
    assert isinstance(entry["sharpness"], float) and math.isfinite(entry["sharpness"]), entry
    assert isinstance(entry["used"], bool), entry
    if not entry["used"]:
        assert isinstance(entry.get("reason"), str) and entry["reason"].strip(), f"unused frame, no reason: {entry}"
    if entry["used"]:
        # A used frame was posed from a wall homography and passed the pose check.
        _assert_lineup_fields(entry)
    elif entry.get("linked_from") is not None:
        assert _is_int(entry["linked_from"]), entry


def _assert_links(diags, thinned):
    """linked_from names another frame of the scan, and chains end at a frame
    lined up straight with the photo (no loops). Which numbering linked_from
    uses (`frame` or `source_frame`) is only visible when frames were thinned,
    so then either is accepted and the loop check is skipped."""
    by_frame = {e["frame"]: e for e in diags}
    by_source = {e["source_frame"]: e for e in diags}
    for e in diags:
        lf = e.get("linked_from")
        if lf is None:
            continue
        targets = [t for t in (by_frame.get(lf), by_source.get(lf) if thinned else None)
                   if t is not None and t is not e]
        assert targets, f"frame {e['frame']}: linked_from {lf} names no other frame of the scan: {diags}"
    if thinned:
        return
    for e in diags:
        seen, cur = {e["frame"]}, e
        while cur.get("linked_from") is not None:
            cur = by_frame[cur["linked_from"]]
            assert cur["frame"] not in seen, f"linked_from loop through frame {cur['frame']}: {diags}"
            seen.add(cur["frame"])


def _assert_source_frames(diags, n_sent):
    """source_frame is the index in the burst as sent: equal to `frame` when
    nothing was thinned, else increasing with `frame` and spread evenly."""
    ordered = sorted(diags, key=lambda e: e["frame"])
    src = [e["source_frame"] for e in ordered]
    assert all(0 <= s < n_sent for s in src), f"source_frame outside 0..{n_sent - 1}: {src}"
    if n_sent == len(diags):
        assert src == [e["frame"] for e in ordered], f"nothing thinned, yet source_frame != frame: {src}"
        return
    assert all(a < b for a, b in zip(src, src[1:])), f"source_frame not increasing with frame: {src}"
    gaps = [b - a for a, b in zip(src, src[1:])]
    assert max(gaps) - min(gaps) <= 1, f"{n_sent} frames not thinned evenly: kept {src}"


def _assert_diagnostics(diags, n_frames, n_sent=None):
    n_sent = n_frames if n_sent is None else n_sent
    assert isinstance(diags, list), f"frame_diagnostics is {type(diags).__name__}: {diags!r}"
    assert len(diags) == n_frames, f"{len(diags)} entries for {n_frames} frames: {diags}"
    for entry in diags:
        _assert_diag_entry(entry)
    assert sorted(e["frame"] for e in diags) == list(range(n_frames)), diags
    _assert_source_frames(diags, n_sent)
    _assert_links(diags, thinned=n_sent != n_frames)
    _assert_one_attempt(diags)  # slice 7b
    json.dumps(diags)  # saved to scan.json, so it must be plain JSON


def _assert_wall_features(result):
    assert "wall_features" in result, f"result keys: {sorted(result)}"
    assert _is_int(result["wall_features"]) and result["wall_features"] >= 0, result["wall_features"]


def _by_frame(diags):
    return {e["frame"]: e for e in diags}


def _without_seconds(result):
    return {k: v for k, v in result.items() if k != "seconds"}


def _shuffle_global_rngs(seed):
    """Moves every global random state a scan could lean on, so a result that
    depends on run-to-run randomness shows up as a difference."""
    random.seed(seed)
    np.random.seed(seed)
    cv2.setRNGSeed(seed)


def test_scan_error_has_diagnostics_attribute_default_none():
    err = volume_scan.ScanError("No bolt grid at the volume.")
    assert hasattr(err, "diagnostics")
    assert err.diagnostics is None


@pytest.mark.parametrize("n", [0, 1])
def test_too_few_frames_error_has_no_diagnostics(n):
    # Raised before any frame is lined up, so diagnostics is None.
    err = _scan_error([_shifted(-40 * (i + 1)) for i in range(n)])
    assert err.diagnostics is None


def test_bad_polygon_error_has_no_diagnostics():
    # Frames that would line up; only the polygon (two points) is bad.
    polygon = [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.6}]
    err = _scan_error([_shifted(-40), _shifted(-80), _shifted(-120)], polygon=polygon)
    assert err.diagnostics is None


@pytest.mark.parametrize("polygon", [
    [{"x": 0.4, "y": 0.4}, {"x": 0.5, "y": 0.5}, {"x": 0.6, "y": 0.6}],  # collinear, zero area
    [{"x": 0.5, "y": 0.5}] * 4,                                          # one point repeated
], ids=["collinear", "one-point"])
def test_zero_area_polygon_raises_on_a_wall_with_bolt_grid(polygon):
    # test_degenerate_polygon_raises uses blank images, which also have no bolt
    # grid; here the grid and the frames are good, so only the polygon is wrong.
    err = _scan_error([_shifted(-40), _shifted(-80), _shifted(-120)], polygon=polygon)
    assert err.diagnostics is None


def test_no_bolt_grid_error_has_no_diagnostics():
    # Textured wall with no bolt lattice; the frames are its own shifted copies,
    # so they would match. The scan fails on the missing grid, not on line-up.
    photo = _wall_photo(lattice=False)
    frames = [_shifted(-40, lattice=False), _shifted(-80, lattice=False), _shifted(-120, lattice=False)]
    err = _scan_error(frames, photo=photo)
    assert err.diagnostics is None, f"{err}: {err.diagnostics}"


@pytest.mark.parametrize("make_frame", [_noise_frame, lambda i: Image.new("RGB", (LAT_W, LAT_H), (128, 128, 128))],
                         ids=["noise", "blank"])
def test_lineup_failure_carries_per_frame_diagnostics(make_frame):
    frames = [make_frame(i) for i in range(3)]
    err = _scan_error(frames)
    _assert_diagnostics(err.diagnostics, 3)
    assert not any(e["used"] for e in err.diagnostics), err.diagnostics


def test_lineup_failure_diagnostics_cover_thinned_frames():
    # More than MAX_FRAMES are thinned evenly; `frame` indexes the frames as
    # scanned, `source_frame` (slice 5) the burst as sent.
    n_sent = volume_scan.MAX_FRAMES + 3
    frames = [_noise_frame(i) for i in range(n_sent)]
    err = _scan_error(frames)
    _assert_diagnostics(err.diagnostics, volume_scan.MAX_FRAMES, n_sent=n_sent)


@functools.lru_cache(maxsize=None)
def _shift_scan(shifts):
    """One scan of the photo's shifted copies, shared by tests that only read it."""
    return _scan([_shifted(dx) for dx in shifts])


def _shift_scan_copy(shifts):
    return json.loads(json.dumps(_shift_scan(tuple(shifts))))


def test_success_diagnostics_one_per_frame_with_homography_fields():
    # Slice 5: wall_inliers is the refined homography's support (guided and
    # neighbour matches too), so it may be larger than wall_matches; it is
    # positive and at least MIN_WALL_INLIERS on a used frame. The new fields
    # and the pose check are checked by _assert_diagnostics.
    shifts = [-40, -80, -120, -160]
    result = _shift_scan_copy(shifts)
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, len(shifts))
    assert all(e["used"] for e in diags), diags
    for e in diags:
        assert _is_int(e["wall_inliers"]) and e["wall_inliers"] > 0, e
        assert e["wall_inliers"] >= volume_scan.MIN_WALL_INLIERS, e
        assert _is_num(e["baseline_cm"]), e


def test_success_result_has_wall_features():
    # Slice 5: how many of the photo's features are on the plain wall around
    # the volume. The drawn wall is speckled everywhere, so there are some.
    result = _shift_scan_copy([-40, -80, -120, -160])
    _assert_wall_features(result)
    assert result["wall_features"] > 0, result["wall_features"]


def test_baseline_cm_is_the_camera_move():
    # Within AC 6's pose tolerance (2 cm) of the known sideways move.
    shifts = [-40, -80, -120]
    result = _shift_scan_copy(shifts)
    got = _by_frame(result["frame_diagnostics"])
    for i, dx in enumerate(shifts):
        assert got[i]["used"], got[i]
        assert abs(got[i]["baseline_cm"] - _true_move_cm(dx)) <= 2.0, \
            f"frame {i}: baseline {got[i]['baseline_cm']} cm, camera moved {_true_move_cm(dx):.2f} cm"


def test_turn_deg_is_zero_for_a_sideways_step():
    # A whole-picture shift of a front-on wall is a camera step with no turn,
    # so turn_deg is 0 within AC 6's 1 deg.
    shifts = [-40, -80, -120]
    result = _shift_scan_copy(shifts)
    got = _by_frame(result["frame_diagnostics"])
    for i in range(len(shifts)):
        assert got[i]["used"], got[i]
        assert got[i]["turn_deg"] <= 1.0, f"frame {i}: turn {got[i]['turn_deg']} deg for a pure sideways step"


def test_frame_identical_to_photo_is_not_used():
    # No camera move means a baseline of ~0 cm, below the pose check's MIN_BASELINE_CM.
    if volume_scan.MIN_BASELINE_CM <= 0:
        pytest.skip(f"MIN_BASELINE_CM is {volume_scan.MIN_BASELINE_CM}: a zero baseline passes the pose check")
    result = _scan([_wall_photo(), _shifted(-60), _shifted(-120)])
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, 3)
    got = _by_frame(diags)
    assert got[0]["used"] is False, got[0]
    assert got[1]["used"] and got[2]["used"], diags
    assert result["frames_used"] == 2, (result["frames_used"], diags)


def test_thinned_success_source_frame_maps_back():
    # 15 frames, each a different camera step (3.3 cm apart, more than AC 6's
    # 2 cm), thinned to MAX_FRAMES. Each entry's baseline must be the move of
    # the burst photo its source_frame names.
    n_sent = volume_scan.MAX_FRAMES + 3
    shifts = [-(30 + 16 * i) for i in range(n_sent)]
    result = _scan([_shifted(dx) for dx in shifts])
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, volume_scan.MAX_FRAMES, n_sent=n_sent)
    assert all(e["used"] for e in diags), diags
    for e in diags:
        truth = _true_move_cm(shifts[e["source_frame"]])
        assert abs(e["baseline_cm"] - truth) <= 2.0, \
            f"frame {e['frame']} (source {e['source_frame']}): baseline {e['baseline_cm']} cm, " \
            f"that burst photo moved {truth:.2f} cm"


def test_mixed_frames_unused_one_has_reason_and_frames_used_matches():
    frames = [_shifted(-60), _noise_frame(0), _shifted(-120)]
    result = _scan(frames)
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, 3)
    got = _by_frame(diags)
    assert got[0]["used"] and got[2]["used"], diags
    assert got[1]["used"] is False and got[1]["reason"].strip(), diags
    assert result["frames_used"] == sum(e["used"] for e in diags), (result["frames_used"], diags)
    assert result["frames_sent"] == 3
    _assert_wall_features(result)


def test_sharpness_higher_is_sharper():
    frames = [_shifted(-40), _blurred(_shifted(-80), 3.0), _shifted(-120)]
    result = _scan(frames)
    got = _by_frame(result["frame_diagnostics"])
    assert got[1]["sharpness"] < min(got[0]["sharpness"], got[2]["sharpness"]), \
        [got[i]["sharpness"] for i in range(3)]


def test_same_inputs_same_result_every_call():
    # A frame with grain (so matching has outliers) and a frame that won't line up.
    frames = [_shifted(-40), _noise_frame(1), _grainy(_shifted(-90), 12.0, 0), _shifted(-130)]
    photo = _wall_photo()
    runs = []
    for seed in (1, 2, 3):
        _shuffle_global_rngs(seed)
        runs.append(_without_seconds(volume_scan.scan_volume(
            photo, frames, POLYGON, DETS, gravity_reading=UPRIGHT_GRAVITY, bolt_spacing_cm=SPACING_CM)))
    assert runs[0] == runs[1] == runs[2], [r["frame_diagnostics"] for r in runs]


def test_same_failing_inputs_same_error_every_call():
    frames = [_noise_frame(i) for i in range(3)]
    errors = []
    for seed in (1, 2):
        _shuffle_global_rngs(seed)
        errors.append(_scan_error(frames))
    assert str(errors[0]) == str(errors[1])
    assert errors[0].diagnostics == errors[1].diagnostics


# ---------------------------------------------------------------------------
# slice 4: endpoint saves diagnostics of a failed line-up
# ---------------------------------------------------------------------------

FAKE_DIAGS = [
    {"frame": 0, "source_frame": 0, "wall_matches": 3, "sharpness": 812.5, "used": False,
     "reason": "too few wall matches"},
    {"frame": 1, "source_frame": 1, "wall_matches": 140, "sharpness": 905.0, "wall_inliers": 190,
     "baseline_cm": 2.1, "photo_inliers": 60, "wall_ncc": 0.12, "wall_ncc_peak": 0.01, "linked_from": 0,
     "turn_deg": 3.4, "used": False, "reason": "pose check: wall_ncc 0.12"},
    {"frame": 2, "source_frame": 2, "wall_matches": 1, "sharpness": 15.25, "used": False, "reason": "bad pose"},
]


def _jpeg_of(img, quality=95):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


@pytest.mark.anyio
async def test_scan_error_diagnostics_saved_in_scan_json(scans_dir, fake_scan, mock_run_detection):
    err = volume_scan.ScanError("Couldn't line up enough burst photos with the wall.")
    err.diagnostics = [dict(d) for d in FAKE_DIAGS]
    fake_scan.side_effect = err
    r = await _post()
    body = _assert_422_saved(r, scans_dir)
    assert set(body) == {"detail", "scan_id"}, body  # response unchanged
    assert "Couldn't line up enough burst photos" in body["detail"]
    saved = _scan_json(scans_dir, body["scan_id"])
    assert saved.get("frame_diagnostics") == FAKE_DIAGS, saved


@pytest.mark.anyio
async def test_real_lineup_failure_diagnostics_saved(scans_dir, mock_run_detection):
    # No mock of scan_volume: a bolt-grid photo with noise frames fails while lining up.
    frames = [_jpeg_of(_noise_frame(i)) for i in range(3)]
    r = await _post(photo=_jpeg_of(_wall_photo()), frames=frames, gravity=UPRIGHT_GRAVITY, spacing=SPACING_CM)
    body = _assert_422_saved(r, scans_dir)
    assert set(body) == {"detail", "scan_id"}, body
    saved = _scan_json(scans_dir, body["scan_id"])
    assert "frame_diagnostics" in saved, f"scan.json keys: {sorted(saved)}"
    _assert_diagnostics(saved["frame_diagnostics"], 3)
    assert not any(e["used"] for e in saved["frame_diagnostics"])


# ---------------------------------------------------------------------------
# slow: acceptance criterion 1 on synthetic sweeps
# ---------------------------------------------------------------------------

SLOW_SCENES = ["s_wedge_over35", "s_box_over20", "s_pyr4_wall0"]
N_FRAMES, SPAN_CM = 6, 60.0


def _synth():
    if not (SYNTH_DIR / "synth.py").is_file():
        pytest.skip("experiments/two_photo/synth.py missing")
    if str(SYNTH_DIR) not in sys.path:
        sys.path.insert(0, str(SYNTH_DIR))
    try:
        import synth
    except ImportError as e:
        pytest.skip(f"synth.py not importable: {e}")
    return synth


@pytest.fixture(scope="module", params=SLOW_SCENES)
def synth_run(request):
    synth = _synth()
    sc = next(s for s in synth.scenes() if s.name == request.param)
    case = synth.sweep_case(sc, n_frames=N_FRAMES, span_cm=SPAN_CM)
    result = volume_scan.scan_volume(
        case["photo"], case["frames"], case["volume_polygon"], case["detections"],
        gravity_reading=case["gravity"], focal_35mm=sc.focal_35mm, bolt_spacing_cm=synth.BOLT_SPACING_CM)
    return sc.name, case, result


def _match(truth_faces, found_faces):
    """Pair each truth face with one found face.

    A found face can only stand for a truth face that faces the same way
    (the `facing` label is part of the output, so a face labelled "left" is
    not a measurement of the face that points "out"). Within a facing, pairs
    are taken greedily by smallest steepness difference, each found face used
    at most once. A truth face with no same-facing found face left is
    unmatched ("not found"). Extra found faces aren't penalised: AC 1 is about
    the truth faces being found and measured."""
    pairs = sorted(
        ((abs(f["steepness_deg"] - t["angle_deg"]), ti, fi)
         for ti, t in enumerate(truth_faces) for fi, f in enumerate(found_faces)
         if f["facing"] == t["facing"]),
        key=lambda p: p[0])
    used_t, used_f, matched = set(), set(), {}
    for err, ti, fi in pairs:
        if ti in used_t or fi in used_f:
            continue
        used_t.add(ti)
        used_f.add(fi)
        matched[ti] = (fi, err)
    return matched


def _summary(name, case, result, matched=None):
    truth = [(t["facing"], round(t["angle_deg"], 1)) for t in case["truth_faces"]]
    found = [(f["facing"], round(f["steepness_deg"], 1), f.get("n_points")) for f in result["faces"]]
    return (f"{name}: truth {truth}; found {found}; matched {matched}; "
            f"depth {result.get('depth_cm')} vs {case['depth_cm']}; wall {result.get('wall_angle_deg')} vs "
            f"{case.get('wall_deg')}; frames {result.get('frames_used')}/{result.get('frames_sent')}")


@pytest.mark.slow
def test_synthetic_faces_found_and_measured(synth_run):
    name, case, result = synth_run
    truth, found = case["truth_faces"], result["faces"]
    assert truth, f"{name}: synth gave no visible faces"
    matched = _match(truth, found)
    msg = _summary(name, case, result, matched)
    missing = [truth[i] for i in range(len(truth)) if i not in matched]
    assert not missing, f"faces not found: {missing}; {msg}"
    errors = [err for _, err in matched.values()]
    assert statistics.median(errors) <= 3.0, f"median {statistics.median(errors):.2f} deg; {msg}"
    assert max(errors) <= 6.0, f"max {max(errors):.2f} deg; {msg}"


@pytest.mark.slow
def test_synthetic_depth(synth_run):
    name, case, result = synth_run
    msg = _summary(name, case, result)
    assert "depth_cm" in result
    if result["depth_cm"] is None:
        pytest.skip(f"depth_cm null (photo bolt-grid fit uneven); {msg}")
    assert math.isfinite(result["depth_cm"])
    assert abs(result["depth_cm"] - case["depth_cm"]) <= 5.0, msg


@pytest.mark.slow
def test_synthetic_response_shape(synth_run):
    name, case, result = synth_run
    for key in RESPONSE_KEYS - {"scan_id"} | {"points", "photo_axis_ratio", "frame_diagnostics"}:
        assert key in result, f"{name}: missing {key}"
    assert result["frames_sent"] == N_FRAMES
    assert 2 <= result["frames_used"] <= N_FRAMES
    _assert_wall_features(result)
    for f in result["faces"]:
        assert FACE_KEYS <= set(f)
        assert f["facing"] in FACINGS


@pytest.mark.slow
def test_synthetic_frame_diagnostics(synth_run):
    name, case, result = synth_run
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, N_FRAMES)
    assert result["frames_used"] == sum(e["used"] for e in diags), (name, result["frames_used"], diags)


@pytest.mark.slow
def test_synthetic_same_result_twice(synth_run):
    # Re-scan the same rendered case (faces come from RANSAC planes, so this is
    # where run-to-run randomness would show).
    name, case, first = synth_run
    synth = _synth()
    sc = next(s for s in synth.scenes() if s.name == name)
    _shuffle_global_rngs(12345)
    again = volume_scan.scan_volume(
        case["photo"], case["frames"], case["volume_polygon"], case["detections"],
        gravity_reading=case["gravity"], focal_35mm=sc.focal_35mm, bolt_spacing_cm=synth.BOLT_SPACING_CM)
    a, b = _without_seconds(first), _without_seconds(again)
    assert a.keys() == b.keys()
    for key in a:
        assert a[key] == b[key], f"{name}: {key} differs between two scans of the same inputs"


# ---------------------------------------------------------------------------
# slow: acceptance criterion 6, synthetic part (slice 5)
# ---------------------------------------------------------------------------
#
# The movements trial 1 recorded, rendered by synth.sweep_case with known
# camera poses: a straight step, an arc round the volume ending 45 deg to the
# right with the phone turned to keep the volume centred, and a step while
# lowering the phone 40 cm. The step is 40 cm, the top of trial 1's 10-40 cm.
# A used burst photo (it passed the pose check) must have baseline_cm within
# max(2 cm, 2% of frame_baseline_cm) and turn_deg within 1 deg of
# frame_turn_deg. Slice 7d (human, 2026-11-28): a burst photo rejected with a
# `reason` is acceptable, as long as the sweep lines up at least
# lineup_needed(n) of its photos.

AC6_SCENE = "s_pyr4_wall0"
AC6_N_FRAMES, AC6_SPAN_CM = 6, 40.0
AC6_PATHS = {"step": {}, "arc": {"arc_deg": 45}, "height": {"drop_cm": 40}}
AC6_BASELINE_MIN_TOL_CM, AC6_BASELINE_TOL_FRAC, AC6_TURN_TOL_DEG = 2.0, 0.02, 1.0


def _ac6_baseline_tol_cm(true_baseline_cm):
    """AC 6 baseline tolerance: 2 cm or 2% of the true baseline, whichever is larger."""
    return max(AC6_BASELINE_MIN_TOL_CM, AC6_BASELINE_TOL_FRAC * abs(true_baseline_cm))


def _lineup_needed(n):
    from accuracy_checks.eval_volume_scan import lineup_needed
    return lineup_needed(n)


def _assert_ac6_rejections(diags, what):
    """Unused frames carry a `reason`, and at least lineup_needed(n) frames are used."""
    for e in diags:
        if not e["used"]:
            assert isinstance(e.get("reason"), str) and e["reason"], \
                f"{what}: unused #{e['source_frame']} has no reason: {e}"
    n, used = len(diags), sum(1 for e in diags if e["used"])
    assert used >= _lineup_needed(n), f"{what}: {used} of {n} lined up, needs {_lineup_needed(n)}"


@pytest.fixture(scope="module", params=list(AC6_PATHS))
def sweep_run(request):
    synth = _synth()
    path = request.param
    sc = next(s for s in synth.scenes() if s.name == AC6_SCENE)
    case = synth.sweep_case(sc, AC6_N_FRAMES, AC6_SPAN_CM, path=path, **AC6_PATHS[path])
    try:
        result, error = volume_scan.scan_volume(
            case["photo"], case["frames"], case["volume_polygon"], case["detections"],
            gravity_reading=case["gravity"], focal_35mm=sc.focal_35mm,
            bolt_spacing_cm=synth.BOLT_SPACING_CM), None
    except volume_scan.ScanError as e:  # reported by the tests, with its diagnostics
        result, error = None, e
    return path, case, result, error


def _truth_moves(case):
    base, turn = case["frame_baseline_cm"], case["frame_turn_deg"]
    assert len(base) == len(turn) == len(case["frames"]) == AC6_N_FRAMES, (len(base), len(turn))
    return [float(b) for b in base], [float(t) for t in turn]


def _sweep_diags(path, result, error):
    if error is not None:
        pytest.fail(f"{path}: ScanError {error!s}; diagnostics {error.diagnostics}")
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, AC6_N_FRAMES)
    return diags


def _sweep_table(path, case, diags):
    base, turn = _truth_moves(case)
    rows = []
    for e in sorted(diags, key=lambda e: e["source_frame"]):
        s = e["source_frame"]
        rows.append(f"#{s} used={e['used']} reason={e.get('reason')!r} "
                    f"baseline {e.get('baseline_cm')} vs {base[s]:.2f} cm, turn {e.get('turn_deg')} vs "
                    f"{turn[s]:.2f} deg, linked_from={e.get('linked_from')}, matches={e.get('wall_matches')}, "
                    f"inliers={e.get('wall_inliers')}, photo_inliers={e.get('photo_inliers')}, "
                    f"ncc={e.get('wall_ncc')}, peak={e.get('wall_ncc_peak')}")
    return f"{path}:\n  " + "\n  ".join(rows)


@pytest.mark.slow
def test_sweep_every_burst_photo_lines_up(sweep_run):
    path, case, result, error = sweep_run
    diags = _sweep_diags(path, result, error)
    table = _sweep_table(path, case, diags)
    # Slice 7d: a photo rejected with a reason is fine, as long as the sweep
    # lines up at least lineup_needed(n) of its photos.
    _assert_ac6_rejections(diags, table)
    assert result["frames_used"] == sum(1 for e in diags if e["used"]), \
        f"frames_used {result['frames_used']}; {table}"
    _assert_wall_features(result)


@pytest.mark.slow
def test_sweep_baseline_within_ac6_tolerance_of_true_move(sweep_run):
    path, case, result, error = sweep_run
    diags = _sweep_diags(path, result, error)
    base, _ = _truth_moves(case)
    table = _sweep_table(path, case, diags)
    for e in diags:
        if not e["used"]:
            continue
        assert "baseline_cm" in e and _is_num(e["baseline_cm"]), f"#{e['source_frame']} has no pose; {table}"
        true_b = base[e["source_frame"]]
        err, tol = abs(e["baseline_cm"] - true_b), _ac6_baseline_tol_cm(true_b)
        assert err <= tol, f"#{e['source_frame']}: baseline off by {err:.2f} cm (tol {tol:.2f}); {table}"


@pytest.mark.slow
def test_sweep_turn_within_1deg_of_true_turn(sweep_run):
    path, case, result, error = sweep_run
    diags = _sweep_diags(path, result, error)
    _, turn = _truth_moves(case)
    table = _sweep_table(path, case, diags)
    for e in diags:
        if not e["used"]:
            continue
        assert "turn_deg" in e and _is_num(e["turn_deg"]), f"#{e['source_frame']} has no turn_deg; {table}"
        err = abs(e["turn_deg"] - turn[e["source_frame"]])
        assert err <= AC6_TURN_TOL_DEG, f"#{e['source_frame']}: turn off by {err:.2f} deg; {table}"


# ---------------------------------------------------------------------------
# slices 6-7 and 7b: shared checks
# ---------------------------------------------------------------------------

FACE_METHODS = {"base_edge", "surface"}
# Normals are rebuilt from the rounded steepness_deg / facing_deg, so allow
# half a degree under DUPLICATE_FACE_DEG.
NORMAL_ROUNDING_DEG = 0.5
# 7b reason wording (spec: "too few wall inliers", "too few matches with the photo").
WALL_INLIER_REASON = re.compile(r"wall inliers", re.I)
PHOTO_MATCH_REASON = re.compile(r"matches with the photo|photo inliers|photo matches", re.I)
# Slice 7d: the joint fit's guard reasons (spec Decisions, "The 7b + 7d
# reviewer's concerns" and "Shared wall plane + rigid poses").
FEW_PLANE_INLIERS_TEXT = "pose check: too few inliers on the shared wall plane"
PLANE_MISFIT_TEXT = "pose check: the pose doesn't fit the shared wall plane"
SHARED_PLANE_REASONS = {FEW_PLANE_INLIERS_TEXT, PLANE_MISFIT_TEXT}


def _assert_one_attempt(diags):
    """Slice 7b frame_diagnostics rules.

    - served_as_link (when there) is a bool, and true only on unused frames.
    - Slice 7d: served_as_link is true *exactly* when the frame is unused and
      another entry's linked_from is this frame's `frame` (absent or false
      otherwise).
    - linked_from is a `frame` index of another entry, and that frame either
      lined up or is marked served_as_link (its pose served as the link).
    - An unused entry is one attempt. The pose check runs wall inliers ->
      photo inliers -> wall NCC, so an attempt that has a wall_ncc passed the
      inlier checks, and one stopped for too few wall inliers / photo matches
      has no NCC fields and shows the count that failed.
    """
    by = _by_frame(diags)
    vs = volume_scan
    for e in diags:
        assert "wall_matches" in e and _is_int(e["wall_matches"]), e
        sal = e.get("served_as_link")
        if sal is not None:
            assert isinstance(sal, bool), f"served_as_link is {sal!r}: {e}"
        if sal:
            assert e["used"] is False, f"served_as_link on a used frame: {e}"
        named = [o["frame"] for o in diags if o is not e and o.get("linked_from") == e["frame"]]
        should = (not e["used"]) and bool(named)
        assert (sal is True) == should, \
            f"frame {e['frame']}: served_as_link {sal!r}, but it is {'unused' if not e['used'] else 'used'} " \
            f"and linked_from by frames {named}: {diags}"
        lf = e.get("linked_from")
        if lf is not None:
            assert _is_int(lf) and lf in by and lf != e["frame"], \
                f"frame {e['frame']}: linked_from {lf!r} is not another frame's `frame` index: {diags}"
            src = by[lf]
            assert src["used"] or src.get("served_as_link") is True, \
                f"frame {e['frame']} linked from frame {lf}, which is neither used nor served_as_link: {diags}"
        if e["used"]:
            continue
        reason = e.get("reason") or ""
        if "shared wall plane" in reason:
            # Slice 7d: a guard rejection on the shared plane never reads as the
            # line-up's own "too few wall inliers" (which the entry passed).
            assert reason in SHARED_PLANE_REASONS, f"shared-plane reason {reason!r} not one of {SHARED_PLANE_REASONS}"
        if "wall_ncc_peak" in e:
            assert "wall_ncc" in e, f"wall_ncc_peak without wall_ncc: {e}"
        if "wall_ncc" in e:
            assert e.get("wall_inliers", -1) >= vs.MIN_WALL_INLIERS, \
                f"an attempt that reached the NCC check has wall_inliers < {vs.MIN_WALL_INLIERS}: {e}"
            assert e.get("photo_inliers", -1) >= vs.MIN_PHOTO_INLIERS, \
                f"an attempt that reached the NCC check has photo_inliers < {vs.MIN_PHOTO_INLIERS}: {e}"
        if "ncc" not in reason.lower():
            if WALL_INLIER_REASON.search(reason):
                assert "wall_ncc" not in e and "wall_ncc_peak" not in e, f"two attempts mixed: {e}"
                if "wall_inliers" in e:
                    assert e["wall_inliers"] < vs.MIN_WALL_INLIERS, f"reason and wall_inliers disagree: {e}"
            if PHOTO_MATCH_REASON.search(reason):
                assert "wall_ncc" not in e and "wall_ncc_peak" not in e, f"two attempts mixed: {e}"
                if "photo_inliers" in e:
                    assert e["photo_inliers"] < vs.MIN_PHOTO_INLIERS, f"reason and photo_inliers disagree: {e}"


def _assert_wall_plane_fields(result, agree=None):
    """Slice 7d result fields. wall_plane_moved_deg is a finite number >= 0 or
    None (no joint fit). wall_plane_disagrees (human, 2026-11-30) is None
    exactly when moved is None (unchecked, not agreed); otherwise a bool equal
    to moved > WALL_PLANE_DISAGREE_DEG. agree=True also requires a joint fit
    whose plane stayed under the threshold."""
    assert "wall_plane_moved_deg" in result, f"result keys: {sorted(result)}"
    assert "wall_plane_disagrees" in result, f"result keys: {sorted(result)}"
    moved, dis = result["wall_plane_moved_deg"], result["wall_plane_disagrees"]
    assert moved is None or (_is_num(moved) and moved >= 0.0), f"wall_plane_moved_deg {moved!r}"
    if moved is None:
        assert dis is None, f"wall_plane_disagrees is {dis!r} without a joint fit; want None (unchecked)"
        return
    assert isinstance(dis, bool), f"wall_plane_disagrees is {dis!r} ({type(dis).__name__})"
    want = moved > volume_scan.WALL_PLANE_DISAGREE_DEG
    assert dis is want, \
        f"wall_plane_disagrees {dis} for wall_plane_moved_deg {moved} (threshold {volume_scan.WALL_PLANE_DISAGREE_DEG})"
    if agree:
        assert moved is not None, "no joint fit on a clean planar sweep"
        assert dis is False, f"the plane moved {moved} deg on a planar sweep"


def _seg_dist(p, a, b):
    ab, ap = b - a, p - a
    t = float(np.clip(np.dot(ap, ab) / max(float(np.dot(ab, ab)), 1e-12), 0.0, 1.0))
    return float(np.linalg.norm(p - (a + t * ab)))


def _dist_to_outline_px(pt, polygon, size):
    w, h = size
    poly = [np.array([q["x"] * w, q["y"] * h]) for q in polygon]
    p = np.array([pt["x"] * w, pt["y"] * h])
    return min(_seg_dist(p, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


def _face_normal(face):
    """Unit normal from steepness (the normal's tilt from horizontal) and
    facing_deg (its turn about gravity from the wall's facing). Pairwise angles
    between these are the 3D normals' angles."""
    s, a = math.radians(face["steepness_deg"]), math.radians(face["facing_deg"])
    return np.array([math.cos(s) * math.sin(a), -math.sin(s), math.cos(s) * math.cos(a)])


def _assert_faces_7(result, polygon, size, base_pairs=True):
    """Slice 7 face rules: method and base, no near-duplicate normals, the cap.

    A base point is "on the volume's outline" within max(3 px, 0.5% of the
    photo's long side): the outline is rasterised into a mask at the photo's
    resolution, so a point taken from the mask's contour can sit a pixel or two
    off the polygon the app sent.

    base_pairs=False is the slice 7d contract: the 8 deg duplicate rule applies
    to a surface face against every face, while two base_edge faces against
    each other are left to 7c item 2. The default (every pair) is the 7b rule
    the existing tests were written to."""
    faces = result["faces"]
    assert len(faces) <= volume_scan.MAX_FACES, f"{len(faces)} faces > MAX_FACES {volume_scan.MAX_FACES}"
    tol_px = max(3.0, 0.005 * max(size))
    for f in faces:
        assert f.get("method") in FACE_METHODS, f"method {f.get('method')!r}: {f}"
        if f["method"] == "base_edge":
            base = f.get("base")
            assert isinstance(base, list) and len(base) == 2, f"base_edge face base {base!r}"
            for p in base:
                assert isinstance(p, dict) and {"x", "y"} <= set(p), base
                assert _is_num(p["x"]) and _is_num(p["y"]), base
                assert 0.0 <= p["x"] <= 1.0 and 0.0 <= p["y"] <= 1.0, f"base point not normalised: {base}"
                d = _dist_to_outline_px(p, polygon, size)
                assert d <= tol_px, f"base point {p} is {d:.1f} px off the volume outline (tol {tol_px:.1f}): {f}"
            (ax, ay), (bx, by) = (base[0]["x"], base[0]["y"]), (base[1]["x"], base[1]["y"])
            assert math.hypot((ax - bx) * size[0], (ay - by) * size[1]) > 1.0, f"base is one point: {base}"
        else:
            assert f.get("base") is None, f"surface face with a base: {f}"
    checked = [f for f in faces if f.get("facing_deg") is not None]
    for i in range(len(checked)):
        for j in range(i + 1, len(checked)):
            if not base_pairs and checked[i].get("method") == checked[j].get("method") == "base_edge":
                continue
            c = float(np.clip(np.dot(_face_normal(checked[i]), _face_normal(checked[j])), -1.0, 1.0))
            deg = math.degrees(math.acos(c))
            assert deg >= volume_scan.DUPLICATE_FACE_DEG - NORMAL_ROUNDING_DEG, \
                f"faces {checked[i]} and {checked[j]}: normals {deg:.1f} deg apart"


def _focal_check_rule(result):
    """focal_px an int; focal_check_px an int or None, and None when fewer than
    2 used frames turned >= FOCAL_CHECK_MIN_TURN_DEG. turn_deg is rounded, so a
    frame within 0.1 deg of the threshold may count either way: None is
    required only when even counting those there are fewer than 2. Returns the
    number of used frames that surely count."""
    assert _is_int(result.get("focal_px")) and result["focal_px"] > 0, result.get("focal_px")
    assert "focal_check_px" in result, sorted(result)
    fc = result["focal_check_px"]
    assert fc is None or (_is_int(fc) and fc > 0), f"focal_check_px {fc!r}"
    turns = [e["turn_deg"] for e in result["frame_diagnostics"] if e["used"]]
    thr = volume_scan.FOCAL_CHECK_MIN_TURN_DEG
    sure, maybe = sum(t >= thr + 0.1 for t in turns), sum(t >= thr - 0.1 for t in turns)
    if maybe < 2:
        assert fc is None, f"focal_check_px {fc} from {maybe} used frame(s) turned >= {thr} deg"
    return sure


# ---------------------------------------------------------------------------
# slice 6: focal length
# ---------------------------------------------------------------------------

FOCAL_LONG_SIDE = 26.0 / (0.8 * 43.27)  # focal px per px of the long side, no EXIF


def test_slice7b_constants():
    assert volume_scan.FOCAL_CHECK_MIN_TURN_DEG == 15
    assert volume_scan.MAX_FACES == 10
    assert volume_scan.DUPLICATE_FACE_DEG == 8


@pytest.mark.parametrize("size", [(1776, 3840), (3840, 1776)], ids=["upright", "landscape"])
@pytest.mark.parametrize("focal_35mm", [None, 0], ids=["None", "zero"])
def test_focal_px_app_photo_without_exif_is_2884(size, focal_35mm):
    f = volume_scan._focal_px(size, focal_35mm)
    assert abs(f - 2884) <= 1, f
    assert f == pytest.approx(FOCAL_LONG_SIDE * 3840, rel=1e-6)


@pytest.mark.parametrize("size", [(4000, 3000), (3000, 4000), (1600, 1200), (4032, 3024)])
@pytest.mark.parametrize("focal_35mm", [None, 0], ids=["None", "zero"])
def test_focal_px_without_exif_matches_angle_for_4_3(size, focal_35mm):
    assert volume_scan._focal_px(size, focal_35mm) == pytest.approx(angle.focal_px(size, None), rel=1e-6)


@pytest.mark.parametrize("size", [(1776, 3840), (3840, 1776), (4000, 3000), (1600, 1200)])
@pytest.mark.parametrize("focal_35mm", [13.0, 26.0, 52.0, 77.0])
def test_focal_px_with_exif_uses_angle_focal_px(size, focal_35mm):
    assert volume_scan._focal_px(size, focal_35mm) == pytest.approx(angle.focal_px(size, focal_35mm), rel=1e-9)


def test_step_scan_focal_px_is_the_photos_and_no_focal_check():
    # A front-on sideways step: no frame is turned, so there is no cross-check.
    result = _shift_scan_copy([-40, -80, -120, -160])
    assert result["focal_px"] == round(volume_scan._focal_px((LAT_W, LAT_H), None)), result["focal_px"]
    assert _focal_check_rule(result) == 0
    assert result["focal_check_px"] is None


# ---------------------------------------------------------------------------
# a planar wall seen from any camera pose (fast)
# ---------------------------------------------------------------------------
#
# A drawn wall three times the photo's size each way; the photo is its centre.
# The photo's camera looks straight at the wall at distance D = f * SPACING_CM
# / LAT_S (so LAT_S px on the photo is one bolt spacing), with f the scan's
# own no-EXIF focal length for the photo size. A burst photo from any pose is
# the plane-induced homography K (R + t n^T / D) K^-1 of the big wall, so its
# true baseline and turn are exact. `theta` walks the camera round the
# volume's centre at the photo's distance, turned to keep it centred (the
# trial-1 arc); `step_cm` moves it sideways and `drop_cm` down.

F_PLANAR = FOCAL_LONG_SIDE * max(LAT_W, LAT_H)


@functools.lru_cache(maxsize=None)
def _big_wall(seed=7, lattice=True):
    bw, bh = 3 * LAT_W, 3 * LAT_H
    rng = np.random.default_rng(seed)
    canvas = 205.0 + rng.normal(0.0, 4.0, size=(bh, bw)).astype(np.float32)
    if lattice:
        cx, cy, margin = bw / 2, bh / 2, 0.25 * LAT_S
        n = int(max(bw, bh) / LAT_S) + 3
        pts = [(cx + (i + du) * LAT_S, cy + (j + du) * LAT_S)
               for i in range(-n, n + 1) for j in range(-n, n + 1) for du in (0.0, 0.5)]
        pts = [(x, y) for x, y in pts if margin <= x <= bw - margin and margin <= y <= bh - margin]
        canvas = _discs(canvas, pts, [LAT_D] * len(pts), 0.75)
    n_speckle = 36000
    sx, sy = rng.uniform(0, bw, n_speckle), rng.uniform(0, bh, n_speckle)
    canvas = _discs(canvas, list(zip(sx, sy)), list(rng.uniform(2.0, 5.0, n_speckle)), 0.7)
    grey = np.clip(canvas, 0, 255).astype(np.uint8)
    arr = np.stack([grey, grey, grey], axis=-1)
    arr.setflags(write=False)
    return arr


def _planar_photo(seed=7, lattice=True):
    return Image.fromarray(_big_wall(seed, lattice)[LAT_H:2 * LAT_H, LAT_W:2 * LAT_W].copy())


def _planar_view(theta_deg=0.0, step_cm=0.0, drop_cm=0.0, focal=F_PLANAR, seed=7):
    """(image, true baseline cm, true turn deg) of the camera after the move."""
    d = focal * SPACING_CM / LAT_S
    th = math.radians(theta_deg)
    centre = np.array([d * math.sin(th) + step_cm, drop_cm, d - d * math.cos(th)])
    c, s = math.cos(th), math.sin(th)
    r = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]).T  # world -> camera
    t = -r @ centre
    k = np.array([[focal, 0, LAT_W / 2], [0, focal, LAT_H / 2], [0, 0, 1.0]])
    off = np.array([[1, 0, -LAT_W], [0, 1, -LAT_H], [0, 0, 1.0]])  # big wall px -> photo px
    hm = k @ (r + np.outer(t, [0.0, 0.0, 1.0]) / d) @ np.linalg.inv(k) @ off
    arr = cv2.warpPerspective(_big_wall(seed), hm, (LAT_W, LAT_H), flags=cv2.INTER_LINEAR,
                              borderMode=cv2.BORDER_CONSTANT, borderValue=(205, 205, 205))
    return Image.fromarray(arr), float(np.linalg.norm(centre)), abs(theta_deg)


def _planar_scan(frames, photo=None, polygon=POLYGON):
    return volume_scan.scan_volume(
        _planar_photo() if photo is None else photo, frames, polygon, DETS,
        gravity_reading=UPRIGHT_GRAVITY, bolt_spacing_cm=SPACING_CM)


@functools.lru_cache(maxsize=None)
def _arc_scan(thetas):
    views = [_planar_view(th) for th in thetas]
    result = _planar_scan([v[0] for v in views])
    return result, [v[1] for v in views], [v[2] for v in views]


def _arc_scan_copy(thetas):
    result, base, turn = _arc_scan(tuple(thetas))
    return json.loads(json.dumps(result)), base, turn


ARC_30 = (5, 10, 17, 21, 25, 30)                      # 4 frames turned >= 15 deg (none at 15)
ARC_ONE_TURNED = (3, 6, 9, 12, 16)                    # 1 frame turned >= 15 deg
ARC_THINNED = tuple(3 * (i + 1) for i in range(15))   # 3..45 deg, 15 photos thinned to 12


def test_planar_view_renderer_is_exact():
    # The renderer's own check: no move gives the photo itself.
    img, base, turn = _planar_view(0.0)
    assert np.array_equal(np.asarray(img), np.asarray(_planar_photo()))
    assert base == 0.0 and turn == 0.0


# ---------------------------------------------------------------------------
# slice 6: focal_check_px
# ---------------------------------------------------------------------------

# On an exact render the bolt grid's cross-check should land on the focal
# length the views were rendered with. 2% (24 px here) is a sixth of the gap
# between the two focal fallbacks in the spec's Decisions (2542 vs 2884 px,
# 12.6% apart), so a check within it can tell them apart, and it leaves room
# for bolt centres found on foreshortened 12 px discs.
FOCAL_CHECK_TOL = 0.02


def test_arc_focal_check_close_to_focal_px():
    result, _, _ = _arc_scan_copy(ARC_30)
    _assert_diagnostics(result["frame_diagnostics"], len(ARC_30))
    n = _focal_check_rule(result)
    assert n >= 2, f"{n} used frames turned >= 15 deg: {result['frame_diagnostics']}"
    fc, fp = result["focal_check_px"], result["focal_px"]
    assert fp == round(F_PLANAR), fp
    assert fc is not None, f"no focal check from {n} turned frames"
    assert abs(fc - fp) <= FOCAL_CHECK_TOL * fp, f"focal_check_px {fc} vs focal_px {fp}"


def test_one_turned_frame_gives_no_focal_check():
    result, _, _ = _arc_scan_copy(ARC_ONE_TURNED)
    assert _focal_check_rule(result) <= 1
    assert result["focal_check_px"] is None


def test_focal_check_finds_a_focal_length_unlike_the_guess():
    # The views are rendered with a lens 10% longer than the scan's no-EXIF
    # guess. focal_px stays the guess; the cross-check should see the real one
    # (3% tolerance: the poses themselves come from the wrong focal length).
    f_true = 1.10 * F_PLANAR
    frames = [_planar_view(th, focal=f_true)[0] for th in ARC_30]
    result = _planar_scan(frames)
    _focal_check_rule(result)
    assert result["focal_px"] == round(F_PLANAR)
    fc = result["focal_check_px"]
    assert fc is not None, result["frame_diagnostics"]
    assert abs(fc - f_true) <= 0.03 * f_true, f"focal_check_px {fc}, rendered with {f_true:.0f}, guess {F_PLANAR:.0f}"


# ---------------------------------------------------------------------------
# slice 7: faces (method, base, duplicates, cap)
# ---------------------------------------------------------------------------
#
# The drawn walls are flat, so any faces found on them are whatever the scan
# makes of plain wall; the shape rules hold for every face whatever it is.

def test_faces_shape_on_a_step_scan():
    _assert_faces_7(_shift_scan_copy([-40, -80, -120, -160]), POLYGON, (LAT_W, LAT_H))


def test_faces_shape_on_an_arc_scan():
    result, _, _ = _arc_scan_copy(ARC_30)
    _assert_faces_7(result, POLYGON, (LAT_W, LAT_H))


@pytest.mark.parametrize("n_sides", [12, 40])
def test_faces_shape_and_cap_on_a_many_sided_outline(n_sides):
    # Many outline edges, so many candidate base edges: the cap counts them all.
    poly = [{"x": 0.5 + 0.11 * math.cos(2 * math.pi * k / n_sides),
             "y": 0.5 + 0.15 * math.sin(2 * math.pi * k / n_sides)} for k in range(n_sides)]
    frames = [_planar_view(th)[0] for th in (4, 8, 12, 16, 20, 24)]
    result = _planar_scan(frames, polygon=poly)
    _assert_faces_7(result, poly, (LAT_W, LAT_H))


# ---------------------------------------------------------------------------
# slice 7b: frame_diagnostics, one attempt per entry
# ---------------------------------------------------------------------------

def test_diagnostics_linked_from_is_a_frame_index_when_thinned():
    # 15 photos along a 3..45 deg arc, thinned to 12: `frame` and
    # `source_frame` differ, and the oblique end needs chaining.
    result, _, _ = _arc_scan_copy(ARC_THINNED)
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, volume_scan.MAX_FRAMES, n_sent=len(ARC_THINNED))
    by = _by_frame(diags)
    for e in diags:
        # Chains end at a frame lined up straight with the photo, by `frame` index.
        seen, cur = {e["frame"]}, e
        while cur.get("linked_from") is not None:
            cur = by[cur["linked_from"]]
            assert cur["frame"] not in seen, f"linked_from loop: {diags}"
            seen.add(cur["frame"])


def _mixed_planar_frames():
    """Good views, plus frames that fail at different stages of the line-up."""
    return [
        _planar_view(6)[0],                                  # good
        _noise_frame(3),                                     # nothing in common
        _planar_photo(),                                     # no move: baseline too short
        _planar_view(12)[0],                                 # good
        _planar_photo(seed=11, lattice=False),               # an unrelated wall
        Image.new("RGB", (LAT_W, LAT_H), (128, 128, 128)),   # no features at all
        _blurred(_planar_view(18)[0], 9.0),                  # far too blurred
        _planar_view(55)[0],                                 # too oblique for the photo
        _planar_view(24)[0],                                 # good
    ]


def test_diagnostics_unused_frames_describe_one_attempt():
    frames = _mixed_planar_frames()
    result = _planar_scan(frames)
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, len(frames))
    assert len([e for e in diags if not e["used"]]) >= 4, diags
    assert result["frames_used"] == sum(e["used"] for e in diags)
    _assert_wall_plane_fields(result, agree=True)


def test_diagnostics_on_a_failed_lineup_describe_one_attempt():
    # Only one good view, so the scan fails while lining up; every entry is checked.
    frames = [_planar_view(8)[0], _noise_frame(5), _planar_photo(seed=12, lattice=False), _planar_view(60)[0],
              _planar_view(70)[0]]
    err = _scan_error(frames, photo=_planar_photo())
    assert err.diagnostics is not None, err
    _assert_diagnostics(err.diagnostics, len(frames))


def test_wall_matches_does_not_depend_on_the_other_frames():
    # wall_matches is the frame's direct matches with the photo, not per attempt.
    a, b = _planar_view(5)[0], _planar_view(10)[0]
    first = _planar_scan([a, b, _planar_view(20)[0]])
    second = _planar_scan([b, _noise_frame(7), _planar_view(30)[0], a])
    m1, m2 = _by_frame(first["frame_diagnostics"]), _by_frame(second["frame_diagnostics"])
    assert m1[0]["wall_matches"] == m2[3]["wall_matches"], (m1[0], m2[3])
    assert m1[1]["wall_matches"] == m2[0]["wall_matches"], (m1[1], m2[0])


# Planar sweeps with known poses: (theta deg, drop cm, blur sigma, grain sigma[, step cm]) per burst photo.
PLANAR_SWEEPS = {
    "arc_thinned": [(th, 0, 0, 0) for th in ARC_THINNED],
    "arc_blurring": [(th, 0, 1.0 + 0.4 * i, 0) for i, th in enumerate((6, 12, 18, 24, 30, 34, 38))],
    "arc_dropping": [(th, 8 * i, 0, 0) for i, th in enumerate((5, 10, 15, 20, 25, 30, 35))],
    "arc_mixed": [(10, 0, 0, 0), (20, 0, 0, 0), (28, 0, 0, 30.0), (32, 0, 0, 0), (36, 0, 2.5, 0), (39, 0, 0, 0)],
    # Found by the Tester in slice 7d: a burst photo from (almost) the photo's
    # position in the middle of an arc. Before the AC 6 change the 36 deg frame
    # was used at 378 cm / 12.4 deg.
    # Per-frame only (human, 2026-11-30): the 0 deg frame has no baseline and 42 deg shares no wall, so 3 of 5 by design.
    "arc_photo_position": [(10, 0, 0, 0), (20, 0, 0, 0), (0, 0, 0, 0, 2.0), (36, 0, 0, 0), (42, 0, 0, 0)],
    # The same arc without the photo-position frame (Tester, slice 7d): the
    # 36 deg frame, chained across a 16 deg gap, was used at 163.2 cm / 33.4 deg
    # for 154.7 cm / 36.0 deg.
    "arc_wide_gap": [(10, 0, 0, 0), (20, 0, 0, 0), (36, 0, 0, 0), (42, 0, 0, 0)],
}
# Sweeps checked only for the per-used-frame pose tolerance, not lineup_needed(n).
PLANAR_SWEEPS_PER_FRAME_ONLY = {"arc_photo_position"}


def _planar_sweep(name):
    frames, base, turn = [], [], []
    for i, (th, drop, blur, grain, *step) in enumerate(PLANAR_SWEEPS[name]):
        img, b, t = _planar_view(th, step_cm=step[0] if step else 0.0, drop_cm=drop)
        if blur:
            img = _blurred(img, blur)
        if grain:
            img = _grainy(img, grain, i)
        frames.append(img)
        base.append(b)
        turn.append(t)
    return frames, base, turn


@pytest.mark.parametrize("sweep", list(PLANAR_SWEEPS))
def test_planar_sweep_used_frames_within_ac6_pose_tolerance(sweep):
    # AC 6 (slice 7d, human 2026-11-28): a burst photo that lines up is within
    # max(2 cm, 2% of the true baseline) and 1 deg of its true pose; one
    # rejected with a `reason` is fine, as long as the sweep lines up at least
    # lineup_needed(n) of the n photos it works on (at most MAX_FRAMES). The
    # oblique end of these arcs has to be chained; a used frame whose pose is
    # off has passed the pose check wrongly.
    if sweep == "arc_thinned":
        result, base, turn = _arc_scan_copy(ARC_THINNED)
    else:
        frames, base, turn = _planar_sweep(sweep)
        result = _planar_scan(frames)
    diags = result["frame_diagnostics"]
    n = min(len(base), volume_scan.MAX_FRAMES)
    _assert_diagnostics(diags, n, n_sent=len(base))
    _assert_wall_plane_fields(result, agree=True)  # slice 7d: a planar sweep's plane barely moves
    bad = []
    for e in diags:
        if not e["used"]:
            continue
        s = e["source_frame"]
        db, dt = abs(e["baseline_cm"] - base[s]), abs(e["turn_deg"] - turn[s])
        tol = _ac6_baseline_tol_cm(base[s])
        if db > tol or dt > AC6_TURN_TOL_DEG:
            bad.append(f"#{s} (frame {e['frame']}, linked_from {e['linked_from']}): baseline {e['baseline_cm']} vs "
                       f"{base[s]:.1f} cm (tol {tol:.2f}), turn {e['turn_deg']} vs {turn[s]:.1f} deg")
    assert not bad, f"{sweep}: used frames off their true pose: " + "; ".join(bad)
    if sweep in PLANAR_SWEEPS_PER_FRAME_ONLY:
        return
    summary = "; ".join(f"#{e['source_frame']} used={e['used']} reason={e.get('reason')!r} "
                        f"baseline={e.get('baseline_cm')} turn={e.get('turn_deg')}" for e in diags)
    _assert_ac6_rejections(diags, f"{sweep}: {summary}")
    assert result["frames_used"] == sum(1 for e in diags if e["used"]), (result["frames_used"], summary)


# ---------------------------------------------------------------------------
# slice 7d: served_as_link on a frame rejected for its baseline
# ---------------------------------------------------------------------------
#
# The rule itself (served_as_link exactly on an unused frame that another
# entry's linked_from names) is in _assert_one_attempt, so it is checked on
# every diagnostics list. Here a chain is made to go *through* a frame that is
# posed but rejected for its baseline.
#
# A first burst photo from (almost) the photo's position is rejected for its
# baseline, but no frame chains from it: it is the photo's own view, so a frame
# that fails to line up with the photo fails with it too (tried, 2026-11-28).
# Instead MIN_BASELINE_CM is raised to 150 cm, so arc views up to ~34 deg
# (<= 146 cm) are posed straight from the photo but rejected for their baseline,
# and the 35-37 deg views, which line up only through a neighbour, can only
# chain from a rejected frame. One arc lines up 2 frames (a result), the other
# 1 (a ScanError with diagnostics); both are checked.

LINK_MIN_BASELINE_CM = 150.0
LINK_ARCS = {"result": (28, 31, 33, 34, 35, 36, 37), "lineup_failure": (24, 30, 32, 34, 36)}


@pytest.mark.parametrize("arc", list(LINK_ARCS))
def test_served_as_link_on_a_frame_rejected_for_its_baseline(monkeypatch, arc):
    monkeypatch.setattr(volume_scan, "MIN_BASELINE_CM", LINK_MIN_BASELINE_CM)
    frames = [_planar_view(th)[0] for th in LINK_ARCS[arc]]
    try:
        diags = _planar_scan(frames)["frame_diagnostics"]
    except volume_scan.ScanError as e:
        assert e.diagnostics is not None, f"not a line-up failure: {e}"
        diags = e.diagnostics
    _assert_diagnostics(diags, len(frames))  # includes the served_as_link rule
    by = _by_frame(diags)
    through = [(e["frame"], by[e["linked_from"]]) for e in diags if e.get("linked_from") is not None
               and not by[e["linked_from"]]["used"] and _is_num(by[e["linked_from"]].get("baseline_cm"))
               and by[e["linked_from"]]["baseline_cm"] < LINK_MIN_BASELINE_CM]
    if not through:
        pytest.skip(f"no frame chained through a frame rejected for its baseline: {diags}")
    for frame, src in through:
        assert src.get("served_as_link") is True, \
            f"frame {frame} linked from frame {src['frame']} (rejected, baseline {src['baseline_cm']} cm), " \
            f"which has served_as_link {src.get('served_as_link')!r}: {diags}"


def test_frame_rejected_for_its_baseline_and_not_a_link_has_no_served_as_link():
    # The near-photo first frame: posed, rejected for its baseline, linked from by nobody.
    frames = [_planar_view(0, step_cm=2)[0]] + [_planar_view(th)[0] for th in (12, 24, 34)]
    diags = _planar_scan(frames)["frame_diagnostics"]
    _assert_diagnostics(diags, len(frames))
    first = _by_frame(diags)[0]
    assert first["used"] is False, first
    if not any(e.get("linked_from") == 0 for e in diags):
        assert first.get("served_as_link") in (None, False), first


# ---------------------------------------------------------------------------
# slice 7d: the face cap, and base edges on concave outlines
# ---------------------------------------------------------------------------
#
# On the drawn front-on wall the scan finds base_edge faces on the outline's
# edges, each tilted away from the volume across its base edge (on a flat wall
# these are 7c item 7's "faces" of nothing raised; the shape rules hold for
# them anyway). The U's notch, the L's inner corner and the chevron's inner
# top edges are concave: there the outline's vertex centroid lies on the
# *outside* of the edge, so an outward direction taken from it would be wrong.

def _pts(pts):
    return [{"x": x, "y": y} for x, y in pts]


CONCAVE_OUTLINES = {
    "U": _pts([(0.30, 0.30), (0.42, 0.30), (0.42, 0.55), (0.58, 0.55), (0.58, 0.30), (0.70, 0.30), (0.70, 0.70),
               (0.30, 0.70)]),
    "L": _pts([(0.30, 0.30), (0.40, 0.30), (0.40, 0.60), (0.70, 0.60), (0.70, 0.70), (0.30, 0.70)]),
    "chevron": _pts([(0.30, 0.30), (0.50, 0.50), (0.70, 0.30), (0.70, 0.55), (0.50, 0.72), (0.30, 0.55)]),
}
CONCAVE_SHIFTS = (-40, -80, -120, -160)


@functools.lru_cache(maxsize=None)
def _concave_scan(shape):
    return _scan([_shifted(dx) for dx in CONCAVE_SHIFTS], polygon=CONCAVE_OUTLINES[shape])


@pytest.mark.parametrize("cap", [2, 3])
def test_face_cap_counts_base_edge_faces(monkeypatch, cap):
    # More base-edge candidates than the cap: at most MAX_FACES faces in total,
    # and the faces kept still follow the face shape contract (method / base).
    poly = CONCAVE_OUTLINES["U"]
    uncapped = _concave_scan("U")
    n = len(uncapped["faces"])
    if n <= cap:
        pytest.skip(f"the U scan gives only {n} faces, not more than the cap {cap}")
    assert sum(f.get("method") == "base_edge" for f in uncapped["faces"]) > cap, \
        f"fewer than {cap + 1} base_edge faces uncapped: {uncapped['faces']}"
    monkeypatch.setattr(volume_scan, "MAX_FACES", cap)
    result = _scan([_shifted(dx) for dx in CONCAVE_SHIFTS], polygon=poly)
    faces = result["faces"]
    assert len(faces) <= cap, \
        f"{len(faces)} faces with MAX_FACES patched to {cap} (uncapped {n}): {[f.get('method') for f in faces]}"
    assert faces, f"no faces kept under a cap of {cap} (uncapped {n})"
    _assert_faces_7(result, poly, (LAT_W, LAT_H), base_pairs=False)  # also len <= the patched MAX_FACES


def _outward_px(base, polygon, size, probe_px=6.0):
    """Unit vector (px) across the base edge to the side outside the outline,
    from a point probe_px either side of the edge's middle; None when both
    probes are on the same side (the base isn't along an outline edge)."""
    w, h = size
    a, b = np.array([base[0]["x"] * w, base[0]["y"] * h]), np.array([base[1]["x"] * w, base[1]["y"] * h])
    m, d = (a + b) / 2, b - a
    n = np.array([-d[1], d[0]]) / np.linalg.norm(d)
    cnt = np.array([[p["x"] * w, p["y"] * h] for p in polygon], np.float32).reshape(-1, 1, 2)
    plus = cv2.pointPolygonTest(cnt, (float(m[0] + probe_px * n[0]), float(m[1] + probe_px * n[1])), False)
    minus = cv2.pointPolygonTest(cnt, (float(m[0] - probe_px * n[0]), float(m[1] - probe_px * n[1])), False)
    if (plus < 0) == (minus < 0):
        return None, m
    return (n if plus < 0 else -n), m


def _inplane_normal(face):
    """The face normal's component along the wall, in image axes (x right, y
    down). The photo is front-on with gravity upright, so + facing_deg (climber's
    right) is image right and + steepness (overhang, facing down) is image down."""
    s = math.radians(face["steepness_deg"])
    a = math.radians(face["facing_deg"]) if face.get("facing_deg") is not None else 0.0
    return np.array([math.cos(s) * math.sin(a), math.sin(s)])


@pytest.mark.parametrize("shape", list(CONCAVE_OUTLINES))
def test_base_edge_faces_face_out_across_their_base_on_concave_outlines(shape):
    # A face rising from its base edge into the volume has a normal that
    # points out of the volume across that edge (its in-wall component · the
    # edge's outward direction > 0). Checked on every base_edge face, and the
    # test needs at least one on a concave edge.
    poly = CONCAVE_OUTLINES[shape]
    size = (LAT_W, LAT_H)
    result = _concave_scan(shape)
    _assert_faces_7(result, poly, size, base_pairs=False)
    vc = np.array([np.mean([p["x"] for p in poly]) * size[0], np.mean([p["y"] for p in poly]) * size[1]])
    checked, concave, wrong = 0, 0, []
    for f in result["faces"]:
        if f.get("method") != "base_edge":
            continue
        u, mid = _outward_px(f["base"], poly, size)
        v = _inplane_normal(f)
        if u is None or np.linalg.norm(v) < math.sin(math.radians(2.0)):
            continue  # not along an outline edge, or lying flat on the wall: no direction to check
        checked += 1
        on_concave = float(np.dot(mid - vc, u)) < 0.0  # the vertex centroid is outside this edge
        concave += on_concave
        if float(np.dot(v, u)) <= 0.0:
            wrong.append(f"{'concave' if on_concave else 'convex'} edge at ({mid[0]:.0f}, {mid[1]:.0f}) px, "
                         f"outward {np.round(u, 2).tolist()}: steepness {f['steepness_deg']}, facing "
                         f"{f['facing']} ({f.get('facing_deg')} deg)")
    assert not wrong, f"{shape}: base_edge faces facing into the volume: " + "; ".join(wrong)
    if not concave:
        pytest.skip(f"{shape}: no base_edge face on a concave edge ({checked} checked): {result['faces']}")


# ---------------------------------------------------------------------------
# slice 7b: line-up failure message
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("make_frame", [_noise_frame, lambda i: Image.new("RGB", (LAT_W, LAT_H), (128, 128, 128))],
                         ids=["noise", "blank"])
def test_lineup_failure_message_wording(make_frame):
    err = _scan_error([make_frame(i) for i in range(4)])
    assert err.diagnostics is not None, "not a line-up failure"
    msg = str(err).lower()
    assert "slowly" not in msg, str(err)
    assert "step sideways" not in msg, str(err)
    assert "volume" in msg and "wall" in msg, str(err)
    assert "in frame" in msg, str(err)


# ---------------------------------------------------------------------------
# slice 7b: robustness
# ---------------------------------------------------------------------------

def _tiny_texture_frame():
    """The photo shrunk to 2% and pasted on a plain frame."""
    small = _wall_photo().resize((LAT_W // 50, LAT_H // 50), Image.LANCZOS)
    frame = Image.new("RGB", (LAT_W, LAT_H), (205, 205, 205))
    frame.paste(small, (LAT_W // 2, LAT_H // 2))
    return frame


def _squashed_frame():
    """The photo squashed to a 6 px strip: a near-degenerate view of the wall."""
    arr = cv2.resize(np.asarray(_wall_photo()), (LAT_W, 6), interpolation=cv2.INTER_AREA)
    frame = np.full((LAT_H, LAT_W, 3), 205, np.uint8)
    frame[LAT_H // 2:LAT_H // 2 + 6] = arr
    return Image.fromarray(frame)


@pytest.mark.parametrize("odd", ["blank", "tiny", "squashed"])
def test_degenerate_burst_photo_does_not_stop_the_scan(odd):
    make = {"blank": lambda: Image.new("RGB", (LAT_W, LAT_H), (205, 205, 205)),
            "tiny": _tiny_texture_frame, "squashed": _squashed_frame}[odd]
    frames = [_shifted(-50), make(), _shifted(-100), _shifted(-150)]
    try:
        result = _scan(frames)
    except volume_scan.ScanError:
        return
    _assert_diagnostics(result["frame_diagnostics"], len(frames))
    json.dumps(result, allow_nan=False)


SINGULAR_H = {
    "singular": np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
    "near_singular": np.array([[1.0, 0.0, 0.0], [0.0, 1e-13, 0.0], [0.0, 0.0, 1.0]]),
}


@pytest.mark.parametrize("sweep", ["step", "arc"])
@pytest.mark.parametrize("which", ["third", "every_other", "all_but_first"])
@pytest.mark.parametrize("kind", list(SINGULAR_H))
def test_singular_homography_does_not_stop_the_scan(monkeypatch, kind, which, sweep):
    # Fault injection: some of cv2.findHomography's answers are replaced by a
    # (near-)singular matrix. The scan must still return or raise ScanError.
    # The arc's oblique end is chained through neighbouring burst photos, so
    # neighbours' homographies get inverted too.
    real = cv2.findHomography
    calls = {"n": 0}
    pick = {"third": lambda n: n == 3, "every_other": lambda n: n % 2 == 0, "all_but_first": lambda n: n > 1}[which]

    def fake(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        calls["n"] += 1
        if not pick(calls["n"]):
            return out
        mask = out[1] if out[1] is not None else np.ones((len(np.asarray(src).reshape(-1, 2)), 1), np.uint8)
        return SINGULAR_H[kind].copy(), mask

    if sweep == "step":
        photo, frames = _wall_photo(), [_shifted(-50), _shifted(-100), _shifted(-150), _shifted(-200)]
    else:
        photo, frames = _planar_photo(), [_planar_view(th)[0] for th in (6, 12, 18, 24, 30, 33, 36)]
    monkeypatch.setattr(cv2, "findHomography", fake)
    try:
        result = _scan(frames, photo=photo)
    except volume_scan.ScanError:
        result = None
    if calls["n"] == 0:
        pytest.skip("scan_volume doesn't call cv2.findHomography; nothing was injected")
    if result is not None:
        _assert_diagnostics(result["frame_diagnostics"], len(frames))


def _full_fake_result(frames_sent=3, **over):
    r = {
        "faces": [
            {"steepness_deg": 23.0, "facing": "out", "facing_deg": 1.5, "method": "base_edge",
             "base": [{"x": 0.45, "y": 0.55}, {"x": 0.55, "y": 0.55}],
             "outline": [{"x": 0.45, "y": 0.45}, {"x": 0.55, "y": 0.45}, {"x": 0.55, "y": 0.55},
                         {"x": 0.45, "y": 0.55}], "n_points": 120},
            {"steepness_deg": -10.0, "facing": "left", "facing_deg": -40.0, "method": "surface",
             "outline": [{"x": 0.40, "y": 0.45}, {"x": 0.45, "y": 0.45}, {"x": 0.42, "y": 0.55}], "n_points": 80},
        ],
        "depth_cm": 30.0, "wall_angle_deg": 20.0, "frames_used": frames_sent, "frames_sent": frames_sent,
        "points": 812, "wall_features": 340, "focal_px": 2884, "focal_check_px": 2790,
        "photo_axis_ratio": 1.01, "wall_plane_moved_deg": 3.2, "wall_plane_disagrees": False,
        "seconds": 1.25, "frame_diagnostics": [],
    }
    r.update(over)
    return r


@pytest.mark.anyio
async def test_endpoint_returns_slice_6_7_fields(scans_dir, fake_scan, mock_run_detection):
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(len(_bound(a, k)["frames"]))
    r = await _post()
    assert r.status_code == 200, r.text
    body = r.json()
    for key in ("points", "wall_features", "focal_px", "focal_check_px", "photo_axis_ratio"):
        assert key in body, f"response missing {key}: {sorted(body)}"
    assert body["focal_px"] == 2884 and body["focal_check_px"] == 2790
    assert body["faces"][0]["method"] == "base_edge"
    assert body["faces"][0]["base"] == [{"x": 0.45, "y": 0.55}, {"x": 0.55, "y": 0.55}]
    assert body["faces"][1]["method"] == "surface" and body["faces"][1].get("base") is None


NAN_RESULTS = {
    "depth_nan": {"depth_cm": float("nan")},
    "wall_inf": {"wall_angle_deg": float("inf")},
    "face_nan": {"faces": [{"steepness_deg": float("nan"), "facing": "out", "facing_deg": 0.0, "method": "surface",
                            "outline": [{"x": 0.4, "y": 0.4}, {"x": 0.6, "y": 0.4}, {"x": 0.5, "y": 0.6}],
                            "n_points": 10}]},
}


@pytest.mark.anyio
@pytest.mark.parametrize("case", list(NAN_RESULTS))
async def test_result_not_valid_json_gives_422_and_is_saved(scans_dir, fake_scan, mock_run_detection, case):
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(len(_bound(a, k)["frames"]), **NAN_RESULTS[case])
    r = await _post()
    assert r.status_code == 422, f"{r.status_code}: {r.text}"
    body = r.json()
    assert set(body) == {"detail", "scan_id"}, body
    assert isinstance(body["detail"], str) and body["detail"].strip()
    folder = scans_dir / body["scan_id"]
    assert (folder / "photo.jpg").is_file(), sorted(p.name for p in folder.iterdir())
    assert len([p for p in folder.iterdir() if FRAME_FILE.match(p.name)]) == 3
    saved = _scan_json(scans_dir, body["scan_id"])
    assert saved.get("error"), f"scan.json has no error: {sorted(saved)}"


@pytest.mark.anyio
async def test_nan_in_unsent_diagnostics_never_500(scans_dir, fake_scan, mock_run_detection):
    # frame_diagnostics isn't in the response, so a NaN there may give a 200;
    # either way never a 500, and the scan is saved.
    diags = [{"frame": 0, "source_frame": 0, "wall_matches": 10, "sharpness": float("nan"), "used": False,
              "reason": "bad pose"}]
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(len(_bound(a, k)["frames"]), frame_diagnostics=diags)
    r = await _post()
    assert r.status_code in (200, 422), f"{r.status_code}: {r.text}"
    scan_id = r.json()["scan_id"]
    assert (scans_dir / scan_id / "scan.json").is_file()


# Slice 7d (reviewer, 2026-11-30): a result value that is neither valid JSON
# nor float()-convertible. The response is a 422, never a 500, and the scan is
# still saved (AC 2).
UNSENDABLE_RESULTS = {
    "depth_ndarray3": {"depth_cm": np.array([1.0, 2.0, 3.0])},
    "points_set": {"points": {1, 2, 3}},
    "moved_ndarray3": {"wall_plane_moved_deg": np.array([0.5, 1.0, 1.5])},
    "face_outline_set": {"faces": [{"steepness_deg": 10.0, "facing": "out", "facing_deg": 0.0, "method": "surface",
                                    "outline": {(0.4, 0.4), (0.6, 0.4), (0.5, 0.6)}, "n_points": 10}]},
}


@pytest.mark.anyio
@pytest.mark.parametrize("case", list(UNSENDABLE_RESULTS))
async def test_result_with_unconvertible_value_gives_422_and_is_saved(scans_dir, fake_scan, mock_run_detection, case):
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(len(_bound(a, k)["frames"]), **UNSENDABLE_RESULTS[case])
    r = await _post()
    assert r.status_code == 422, f"{r.status_code}: {r.text}"
    body = r.json()
    assert set(body) == {"detail", "scan_id"}, body
    assert isinstance(body["detail"], str) and body["detail"].strip()
    folder = scans_dir / body["scan_id"]
    assert (folder / "photo.jpg").is_file(), sorted(p.name for p in folder.iterdir())
    assert len([p for p in folder.iterdir() if FRAME_FILE.match(p.name)]) == 3
    saved = _scan_json(scans_dir, body["scan_id"])  # must exist and parse
    assert saved.get("error"), f"scan.json has no error: {sorted(saved)}"


@pytest.mark.anyio
async def test_unconvertible_value_in_unsent_diagnostics_never_500(scans_dir, fake_scan, mock_run_detection):
    diags = [{"frame": 0, "source_frame": 0, "wall_matches": 10, "sharpness": 1.0, "used": False,
              "reason": "bad pose", "odd": {1, 2}, "arr": np.array([1.0, 2.0, 3.0])}]
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(len(_bound(a, k)["frames"]), frame_diagnostics=diags)
    r = await _post()
    assert r.status_code in (200, 422), f"{r.status_code}: {r.text}"
    _scan_json(scans_dir, r.json()["scan_id"])


# ---------------------------------------------------------------------------
# slice 7d: wall_plane_moved_deg / wall_plane_disagrees
# ---------------------------------------------------------------------------

def test_slice7d_constants():
    assert volume_scan.WALL_PLANE_DISAGREE_DEG == 8
    assert volume_scan.FEW_PLANE_INLIERS_REASON == FEW_PLANE_INLIERS_TEXT
    assert not WALL_INLIER_REASON.search(volume_scan.FEW_PLANE_INLIERS_REASON), \
        "the shared-plane reason reads as 'too few wall inliers'"


@pytest.mark.anyio
@pytest.mark.parametrize("moved, disagrees", [(3.2, False), (18.9, True), (None, None)])
async def test_endpoint_returns_wall_plane_fields(scans_dir, fake_scan, mock_run_detection, moved, disagrees):
    fake_scan.side_effect = lambda *a, **k: _full_fake_result(
        len(_bound(a, k)["frames"]), wall_plane_moved_deg=moved, wall_plane_disagrees=disagrees)
    r = await _post()
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("wall_plane_moved_deg", "missing") == moved, sorted(body)
    assert body.get("wall_plane_disagrees", "missing") is disagrees, sorted(body)
    saved = _scan_json(scans_dir, body["scan_id"]).get("result") or {}
    assert saved.get("wall_plane_moved_deg", "missing") == moved, sorted(saved)
    assert saved.get("wall_plane_disagrees", "missing") is disagrees, sorted(saved)


def test_wall_plane_fields_on_a_step_scan():
    _assert_wall_plane_fields(_shift_scan_copy([-40, -80, -120, -160]), agree=True)


def test_wall_plane_fields_on_an_arc_scan():
    result, _, _ = _arc_scan_copy(ARC_30)
    _assert_wall_plane_fields(result, agree=True)


@pytest.mark.parametrize("threshold, expect", [(-1.0, True), (1000.0, False)])
def test_wall_plane_disagrees_follows_the_threshold(monkeypatch, threshold, expect):
    # The rule is moved > WALL_PLANE_DISAGREE_DEG: with the threshold below any
    # move the flag is set whenever there is a joint fit; far above, never.
    monkeypatch.setattr(volume_scan, "WALL_PLANE_DISAGREE_DEG", threshold)
    result = _planar_scan([_planar_view(th)[0] for th in (6, 12, 18, 24)])
    _assert_wall_plane_fields(result)
    assert result["wall_plane_moved_deg"] is not None, "no joint fit on a clean planar arc"
    assert result["wall_plane_disagrees"] is expect, \
        f"moved {result['wall_plane_moved_deg']}, threshold {threshold}: disagrees {result['wall_plane_disagrees']}"


# ---------------------------------------------------------------------------
# slice 7d: the joint fit's guard (fault injection through _joint_pose)
# ---------------------------------------------------------------------------
#
# The spec names `_joint_pose`, which always returns `rejected` (frame -> reason)
# and `poses` (None when no joint fit comes out). On clean planar sweeps the
# guard never fires, so it is reached by wrapping `_joint_pose`:
#  - fake outcomes: the real fit's result replaced by {"rejected": ..., "poses": None};
#  - real guard: the real fit run on one frame's wall correspondences cut to
#    fewer than MIN_WALL_INLIERS (or turned in the image), so the real guard
#    rejects it. The correspondences' layout (a list by frame of (src, dst)
#    N x 2 arrays, None for frames not lined up) was seen at run time; the
#    test skips if it differs.

GUARD_ARC = (6, 12, 18, 24)


@functools.lru_cache(maxsize=None)
def _guard_frames():
    return [_planar_view(th) for th in GUARD_ARC]


def _guard_scan(monkeypatch, wrap):
    real = volume_scan._joint_pose
    seen = {}

    def spy(*args, **kwargs):
        seen["called"] = True
        return wrap(real, *args, **kwargs)

    monkeypatch.setattr(volume_scan, "_joint_pose", spy)
    views = _guard_frames()
    try:
        result, err = _planar_scan([v[0] for v in views]), None
    except volume_scan.ScanError as e:
        result, err = None, e
    if not seen:
        pytest.skip("scan_volume never called _joint_pose")
    return result, err, [v[1] for v in views], [v[2] for v in views]


GUARD_FAKES = {
    "one_rejected": {2: FEW_PLANE_INLIERS_TEXT},
    "two_rejected": {0: PLANE_MISFIT_TEXT, 3: FEW_PLANE_INLIERS_TEXT},
    "none_rejected": {},
    "all_but_one_rejected": {0: FEW_PLANE_INLIERS_TEXT, 1: PLANE_MISFIT_TEXT, 2: FEW_PLANE_INLIERS_TEXT},
}


@pytest.mark.parametrize("case", list(GUARD_FAKES))
def test_guard_rejected_frames_stay_rejected_without_a_joint_fit(monkeypatch, case):
    # Spec (7b + 7d reviewer's concerns): a frame the guard rejected stays
    # rejected when no fit comes out; only frames *not* rejected fall back to
    # their own (8-DoF) poses. No joint fit: wall_plane_moved_deg is null.
    rejected = GUARD_FAKES[case]

    def wrap(real, *args, **kwargs):
        return {"rejected": dict(rejected), "poses": None}

    result, err, base, turn = _guard_scan(monkeypatch, wrap)
    n_left = len(GUARD_ARC) - len(rejected)
    if n_left < volume_scan.MIN_FRAMES:
        assert err is not None, f"{n_left} frame(s) left after the guard, yet a result: {result}"
        assert err.diagnostics is not None, f"guard rejections lost from the ScanError: {err}"
        diags = err.diagnostics
    else:
        assert err is None, f"ScanError with {n_left} frames left: {err}; {getattr(err, 'diagnostics', None)}"
        diags = result["frame_diagnostics"]
        _assert_wall_plane_fields(result)
        assert result["wall_plane_moved_deg"] is None, \
            f"wall_plane_moved_deg {result['wall_plane_moved_deg']} without a joint fit"
        assert result["wall_plane_disagrees"] is None, \
            f"wall_plane_disagrees {result['wall_plane_disagrees']!r} without a joint fit; want None (unchecked)"
        assert result["frames_used"] == n_left == sum(e["used"] for e in diags), diags
    _assert_diagnostics(diags, len(GUARD_ARC))
    for e in diags:
        k = e["frame"]
        if k in rejected:
            assert e["used"] is False, f"frame {k} rejected by the guard, yet used: {e}"
            assert e.get("reason") == rejected[k], f"frame {k}: reason {e.get('reason')!r}, want {rejected[k]!r}"
        elif result is not None:
            assert e["used"] is True, f"frame {k} not rejected by the guard, yet unused: {e}"
            s = e["source_frame"]
            assert abs(e["baseline_cm"] - base[s]) <= _ac6_baseline_tol_cm(base[s]), (e, base[s])
            assert abs(e["turn_deg"] - turn[s]) <= AC6_TURN_TOL_DEG, (e, turn[s])


def _cut_corrs(corrs, frames, fn):
    """corrs with fn applied to the (src, dst) pair of each of `frames`;
    skips the test if corrs isn't a list by frame of (N x 2, N x 2) arrays."""
    if not isinstance(corrs, (list, tuple)):
        pytest.skip(f"correspondences are a {type(corrs).__name__}, not a list by frame")
    out = list(corrs)
    for k in frames:
        c = out[k] if k < len(out) else None
        if not (isinstance(c, tuple) and len(c) == 2 and all(isinstance(a, np.ndarray) and a.ndim == 2
                                                           and a.shape[1] == 2 for a in c)):
            pytest.skip(f"frame {k}'s correspondences aren't (src, dst) N x 2 arrays: {type(c).__name__}")
        out[k] = fn(*c)
    return out


def _run_real_with(real, args, kwargs, frames, fn):
    """The real _joint_pose, with fn applied to `frames`' correspondences
    (its `corrs` argument)."""
    b = inspect.signature(real).bind(*args, **kwargs)
    if "corrs" not in b.arguments:
        pytest.skip(f"_joint_pose has no corrs argument: {inspect.signature(real)}")
    b.arguments["corrs"] = _cut_corrs(b.arguments["corrs"], frames, fn)
    return real(*b.args, **b.kwargs)


def _few(src, dst):
    keep = min(len(src), max(4, volume_scan.MIN_WALL_INLIERS // 3))
    return src[:keep].copy(), dst[:keep].copy()


@pytest.mark.parametrize("cut", [(2,), (0, 3)], ids=["one", "two"])
def test_too_few_shared_plane_inliers_reason(monkeypatch, cut):
    # The real guard, on frames left with fewer correspondences than
    # MIN_WALL_INLIERS: rejected with exactly FEW_PLANE_INLIERS_REASON, which
    # doesn't read as the line-up's "too few wall inliers" (the entry's own
    # wall_inliers passed).
    result, err, _, _ = _guard_scan(
        monkeypatch, lambda real, *a, **k: _run_real_with(real, a, k, cut, _few))
    assert err is None, f"{err}; {getattr(err, 'diagnostics', None)}"
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, len(GUARD_ARC))
    _assert_wall_plane_fields(result)
    by = _by_frame(diags)
    for k in cut:
        e = by[k]
        assert e["used"] is False, f"frame {k} with {volume_scan.MIN_WALL_INLIERS // 3} correspondences used: {e}"
        assert e.get("reason") == FEW_PLANE_INLIERS_TEXT, f"frame {k}: reason {e.get('reason')!r}"
        assert "too few wall inliers" not in e["reason"]
        if _is_int(e.get("wall_inliers")):
            assert e["wall_inliers"] >= volume_scan.MIN_WALL_INLIERS, \
                f"the entry should show the line-up's own wall_inliers, which passed: {e}"
    assert sum(e["used"] for e in diags) == len(GUARD_ARC) - len(cut) == result["frames_used"], diags


def test_guard_rejecting_every_frame_raises_with_the_reasons(monkeypatch):
    # Nothing left to fit (spec: poses None) and fewer than MIN_FRAMES posed:
    # a ScanError whose diagnostics keep each frame's guard reason.
    every = tuple(range(len(GUARD_ARC)))
    result, err, _, _ = _guard_scan(
        monkeypatch, lambda real, *a, **k: _run_real_with(real, a, k, every, _few))
    assert err is not None, f"a result with every frame rejected by the guard: {result}"
    assert err.diagnostics is not None, f"no diagnostics on the ScanError: {err}"
    _assert_diagnostics(err.diagnostics, len(GUARD_ARC))
    for e in err.diagnostics:
        assert e["used"] is False and e.get("reason") == FEW_PLANE_INLIERS_TEXT, e


def _rolled(deg):
    def fn(src, dst):
        # Turn the frame side of the correspondences about the frame's centre:
        # a camera roll, which a rigid pose explains exactly but the frame's own
        # homography doesn't (it was found on the unturned points).
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        rot = np.array([[c, -s], [s, c]])
        ctr = np.array([LAT_W / 2, LAT_H / 2])
        return src.copy(), ((dst - ctr) @ rot.T + ctr).astype(dst.dtype)
    return fn


@pytest.mark.parametrize("roll_deg", [20.0, 40.0])
def test_pose_that_doesnt_fit_the_shared_plane_is_rejected_with_a_shared_plane_reason(monkeypatch, roll_deg):
    # One frame's (the 18 deg view's) correspondences turned roll_deg in the
    # image: its rigid pose on the shared plane is ~roll_deg from its own
    # homography's (> the guard's 10 deg), so the guard rejects it. Which side
    # of (src, dst) is the frame's isn't in the spec; either way the rigid pose
    # moves ~roll_deg away from the homography's.
    result, err, _, _ = _guard_scan(
        monkeypatch, lambda real, *a, **k: _run_real_with(real, a, k, (2,), _rolled(roll_deg)))
    assert err is None, f"{err}; {getattr(err, 'diagnostics', None)}"
    diags = result["frame_diagnostics"]
    _assert_diagnostics(diags, len(GUARD_ARC))
    e = _by_frame(diags)[2]
    assert e["used"] is False, f"a frame turned {roll_deg} deg off its own homography used: {e}"
    assert e.get("reason") in SHARED_PLANE_REASONS, f"reason {e.get('reason')!r}"
    assert "too few wall inliers" not in e["reason"]


# ---------------------------------------------------------------------------
# slow: slices 6-7 on the synthetic sweeps; AC 1 on the arc and height paths
# ---------------------------------------------------------------------------

# The synthetic renders' focal length is exact (EXIF focal_35mm given), so the
# cross-check is compared with focal_px at 5%: under half the 12.6% gap
# between the 2542 / 2884 px fallbacks, with room for bolts found on a
# ray-traced, anti-aliased wall.
SYNTH_FOCAL_CHECK_TOL = 0.05


@pytest.mark.slow
def test_synthetic_focal_fields(synth_run):
    name, case, result = synth_run
    assert result["focal_px"] == round(angle.focal_px(case["photo"].size, 26.0)), (name, result["focal_px"])
    _focal_check_rule(result)


@pytest.mark.slow
def test_synthetic_faces_shape(synth_run):
    name, case, result = synth_run
    _assert_faces_7(result, case["volume_polygon"], case["photo"].size)


@pytest.mark.slow
def test_sweep_focal_check(sweep_run):
    path, case, result, error = sweep_run
    if error is not None:
        pytest.fail(f"{path}: ScanError {error!s}")
    n = _focal_check_rule(result)
    if path == "arc":
        assert n >= 2, f"arc: {n} used frames turned >= 15 deg"
        fc, fp = result["focal_check_px"], result["focal_px"]
        assert fc is not None, f"arc: no focal check; {result['frame_diagnostics']}"
        assert abs(fc - fp) <= SYNTH_FOCAL_CHECK_TOL * fp, f"arc: focal_check_px {fc} vs focal_px {fp}"


@pytest.mark.slow
def test_sweep_faces_shape(sweep_run):
    path, case, result, error = sweep_run
    if error is not None:
        pytest.fail(f"{path}: ScanError {error!s}")
    _assert_faces_7(result, case["volume_polygon"], case["photo"].size)


AC1_PATHS = ["arc", "height"]


@pytest.fixture(scope="module", params=[(s, p) for p in AC1_PATHS for s in SLOW_SCENES],
                ids=lambda sp: f"{sp[0]}-{sp[1]}")
def path_run(request):
    # The trial-1 movements with synth's defaults: a 45 deg arc, a 40 cm drop.
    synth = _synth()
    name, path = request.param
    sc = next(s for s in synth.scenes() if s.name == name)
    case = synth.sweep_case(sc, N_FRAMES, SPAN_CM, path=path)
    try:
        result, error = volume_scan.scan_volume(
            case["photo"], case["frames"], case["volume_polygon"], case["detections"],
            gravity_reading=case["gravity"], focal_35mm=sc.focal_35mm,
            bolt_spacing_cm=synth.BOLT_SPACING_CM), None
    except volume_scan.ScanError as e:
        result, error = None, e
    return f"{name}/{path}", case, result, error


def _path_result(path_run):
    name, case, result, error = path_run
    if error is not None:
        pytest.fail(f"{name}: ScanError {error!s}; diagnostics {error.diagnostics}")
    return name, case, result


@pytest.mark.slow
def test_ac1_paths_faces_found_and_measured(path_run):
    name, case, result = _path_result(path_run)
    truth, found = case["truth_faces"], result["faces"]
    assert truth, f"{name}: synth gave no visible faces"
    matched = _match(truth, found)
    msg = _summary(name, case, result, matched)
    missing = [truth[i] for i in range(len(truth)) if i not in matched]
    assert not missing, f"faces not found: {missing}; {msg}"
    errors = [err for _, err in matched.values()]
    assert statistics.median(errors) <= 3.0, f"median {statistics.median(errors):.2f} deg; {msg}"
    assert max(errors) <= 6.0, f"max {max(errors):.2f} deg; {msg}"


@pytest.mark.slow
def test_ac1_paths_depth(path_run):
    name, case, result = _path_result(path_run)
    msg = _summary(name, case, result)
    if result["depth_cm"] is None:
        pytest.skip(f"depth_cm null (photo bolt-grid fit uneven); {msg}")
    assert math.isfinite(result["depth_cm"])
    assert abs(result["depth_cm"] - case["depth_cm"]) <= 5.0, msg


@pytest.mark.slow
def test_ac1_paths_shape_and_diagnostics(path_run):
    name, case, result = _path_result(path_run)
    _assert_diagnostics(result["frame_diagnostics"], N_FRAMES)
    _assert_faces_7(result, case["volume_polygon"], case["photo"].size)
    _focal_check_rule(result)
