"""Tests for the dev-only labelling tool (#43 slice 2): only what protects the
human's labels (trimmed by the human, 2026-11-29; the tool and these tests are
removed in slice 6). Written from the spec's "Contracts: slice 2, labelling",
with its "slice 2, orientation" changes (2026-12-01): each hold also has
`facing` and `turned`, and a hold is done with a type AND a facing, or a flag.
Slice 4a (2026-12-11): pass 2 is gone (one file, `LABEL_FILE`) and there's a
relabel list (`field_captures/relabel.json`).
The server is driven over HTTP on 127.0.0.1 with a synthetic capture in
tmp_path; the real field_captures folders are never touched.
"""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image

from accuracy_checks.label_hold_types import (
    LABEL_FILE,
    capture_folders,
    make_handler,
    progress,
    relabel_ids,
    validate_holds,
)


def _write_result(path, types):
    path.write_text(json.dumps({"types": types}), encoding="utf-8")
    return path


def _entry(i, t, type2=None, confidence=0.9):
    return {"id": i, "type": t, "type2": type2, "confidence": confidence, "source": "vlm"}


CAP = "2026-11-29_120000_synthetic"
CAP_NO_PREFILL = "2026-11-29_120500_noprefill"


def _square(cx, cy, r=0.05):
    return [
        {"x": cx - r, "y": cy - r}, {"x": cx + r, "y": cy - r},
        {"x": cx + r, "y": cy + r}, {"x": cx - r, "y": cy + r},
    ]


def _det(i, cls, cx, cy):
    return {
        "id": i, "class_name": cls, "centroid": {"x": cx, "y": cy},
        "polygon": _square(cx, cy), "confidence": 0.9, "size": 0.05,
    }


def _make_capture(folder, size=(240, 320)):
    folder.mkdir(parents=True)
    img = Image.new("RGB", size, (200, 180, 150))
    for x in range(0, size[0], 20):
        for y in range(0, size[1], 20):
            img.putpixel((x, y), (20, 40, 60))
    img.save(folder / "photo.jpg", format="JPEG", quality=85)
    capture = {
        "schema": 1,
        "detection_id": "f" * 32,
        "photo": {"file": "photo.jpg", "raw_size": list(size), "upright_size": list(size),
                  "exif_orientation": 1},
        "detections": [
            _det(0, "HOLD", 0.25, 0.25),
            _det(1, "VOLUME", 0.6, 0.4),
            _det(2, "BOLT", 0.5, 0.8),
            _det(4, "HOLD", 0.7, 0.75),
        ],
    }
    (folder / "capture.json").write_text(json.dumps(capture), encoding="utf-8")


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "field_captures"
    _make_capture(root / CAP)
    _make_capture(root / CAP_NO_PREFILL)
    (root / "no_capture_json").mkdir()
    (root / "no_capture_json" / "photo.jpg").write_bytes(b"x")
    (root / "loose_file.txt").write_text("not a folder", encoding="utf-8")
    # A capture-looking folder outside root, for the traversal checks.
    _make_capture(tmp_path / "x")

    prefill_dir = tmp_path / "prefill"
    (prefill_dir / CAP).mkdir(parents=True)
    # Pre-fill for 0 and 1 only, so the file starts incomplete (4 missing).
    # id 2 is another class and must not appear.
    _write_result(prefill_dir / CAP / "result.json", [
        _entry(0, "jug"), _entry(1, "volume"), _entry(2, "crimp"),
    ])
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    # Slice 4a: only holds 0 and 4 of CAP are listed for relabelling.
    (root / "relabel.json").write_text(json.dumps({CAP: [0, 4]}), encoding="utf-8")

    captures = capture_folders(root)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(captures, prefill_dir, cache_dir, root=root))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"root": root, "tmp": tmp_path, "port": server.server_address[1], "captures": captures}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _raw_request(env, method, path, data=None):
    conn = http.client.HTTPConnection("127.0.0.1", env["port"], timeout=30)
    try:
        headers = {"Content-Type": "application/json"} if data is not None else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = raw
        return resp.status, payload
    finally:
        conn.close()


def _request(env, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    return _raw_request(env, method, path, data)


def _open(env, name=CAP):
    status, payload = _request(env, "GET", f"/api/capture/{name}")
    assert status == 200, payload
    return payload


def _save(env, holds, name=CAP):
    return _request(env, "POST", f"/api/save/{name}", {"holds": holds})


def _label_path(env, name=CAP):
    return env["root"] / name / LABEL_FILE


def _read_label(env, name=CAP):
    return json.loads(_label_path(env, name).read_text(encoding="utf-8"))


def _listing_row(env, name=CAP):
    status, listing = _request(env, "GET", "/api/captures")
    assert status == 200
    [row] = [c for c in listing["captures"] if c["name"] == name]
    return row


def test_save_writes_the_file_and_complete_flips(env):
    _open(env)
    # A save with no answers changes nothing: done 0.
    status, body = _save(env, {})
    assert status == 200
    assert body == {"done": 0, "total": 3, "complete": False}

    # A type without a facing isn't done yet (slice 2 orientation).
    status, body = _save(env, {"0": {"type": "jug"}, "1": {"type": "volume"}})
    assert status == 200
    assert body == {"done": 0, "total": 3, "complete": False}

    status, body = _save(env, {"0": {"type": "jug", "facing": "up"}, "1": {"type": "volume", "facing": "none"}})
    assert status == 200
    assert body == {"done": 2, "total": 3, "complete": False}
    assert _read_label(env)["complete"] is False

    status, body = _save(env, {
        "0": {"type": "crimp", "facing": "down", "turned": True}, "1": {"type": "volume", "facing": "none"},
        "4": {"flag": "unclear"},
    })
    assert status == 200
    assert body == {"done": 3, "total": 3, "complete": True}
    f = _read_label(env)
    assert f["complete"] is True
    assert f["holds"]["0"] == {"type": "crimp", "type2": None, "facing": "down", "turned": True, "flag": None, "prefill": "jug"}
    assert f["holds"]["1"] == {"type": "volume", "type2": None, "facing": "none", "turned": False, "flag": None, "prefill": "volume"}
    assert f["holds"]["4"] == {"type": None, "type2": None, "facing": None, "turned": False, "flag": "unclear", "prefill": None}
    # Header fields survive a save; new files have no "pass" key (slice 4a).
    assert f["capture"] == CAP and f["prefilled"] is True and "pass" not in f


@pytest.mark.parametrize("holds", [
    {"99": {"type": "jug"}},                      # unknown id
    {"2": {"type": "jug"}},                       # another class's id
    {"0": {"type": "edge"}},                      # type not in list
    {"0": {"type": "jug", "type2": "jug"}},       # type2 == type
    {"0": {"type2": "sloper"}},                   # type2 without type
    {"0": {"flag": "skip"}},                      # unknown flag
    {"0": {"type": "jug", "flag": "unclear"}},    # flag with a type
    {"1": {"type": "volume", "facing": "up-left"}},  # a volume always faces none
])
def test_invalid_save_is_400_and_leaves_the_file_unchanged(env, holds):
    _open(env)
    assert _save(env, {"4": {"type": "crimp"}})[0] == 200
    before = _label_path(env).read_bytes()
    status, _ = _save(env, holds)
    assert status == 400
    assert _label_path(env).read_bytes() == before


def test_reopening_resumes_from_the_file(env):
    _open(env)
    saved = {"0": {"type": "rail", "facing": "left"}, "1": {"flag": "not_a_hold"},
             "4": {"type": "pinch", "type2": "sloper", "facing": "vertical", "turned": True}}
    assert _save(env, saved)[0] == 200
    on_disk = _label_path(env).read_bytes()

    payload = _open(env)
    holds = payload["file"]["holds"]
    assert holds["0"]["type"] == "rail" and holds["0"]["facing"] == "left" and holds["0"]["turned"] is False
    assert holds["1"]["flag"] == "not_a_hold" and holds["1"]["type"] is None
    assert holds["4"]["type"] == "pinch" and holds["4"]["type2"] == "sloper"
    assert holds["4"]["facing"] == "vertical" and holds["4"]["turned"] is True
    assert payload["file"]["complete"] is True
    # Reopening doesn't rewrite the file (it isn't re-prefilled).
    assert _label_path(env).read_bytes() == on_disk


# --- slice 2 orientation (2026-12-01): facing and turned ---------------------------
# Kept to two tests, as the spec asks.


def test_validate_holds_facing_and_turned_rules():
    ids = [0, 1, 4]
    assert validate_holds({0: {"type": "jug"}, "1": {"type": "rail", "facing": "left", "turned": True},
                           "4": {"flag": "unclear", "turned": False}}, ids) == {
        "0": {"type": "jug", "type2": None, "facing": None, "turned": False, "flag": None},
        "1": {"type": "rail", "type2": None, "facing": "left", "turned": True, "flag": None},
        "4": {"type": None, "type2": None, "facing": None, "turned": False, "flag": "unclear"},
    }
    directions = ("up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left")
    for facing in (*directions, "none"):
        assert validate_holds({"0": {"type": "sloper", "facing": facing}}, ids)["0"]["facing"] == facing
    for facing in (None, "none"):
        assert validate_holds({"0": {"type": "volume", "facing": facing}}, ids)["0"]["facing"] == facing
        assert validate_holds({"0": {"type": "macro", "facing": facing}}, ids)["0"]["facing"] == facing
    # Slice 4a: a pinch's facing is an axis (or null); jib keeps a direction.
    for facing in (None, "vertical", "horizontal"):
        assert validate_holds({"0": {"type": "pinch", "facing": facing}}, ids)["0"]["facing"] == facing
    assert validate_holds({"0": {"type": "jib", "facing": "up-left"}}, ids)["0"]["facing"] == "up-left"

    invalid = [
        *({"0": {"type": "volume", "facing": d}} for d in directions),  # a volume's facing isn't null or none
        *({"0": {"type": "macro", "facing": d}} for d in (*directions, "vertical")),  # nor a macro's (slice 4a)
        *({"0": {"type": "pinch", "facing": d}} for d in (*directions, "none")),     # a pinch's is an axis
        {"0": {"type": "jug", "facing": "vertical"}},              # an axis is only a pinch's
        {"0": {"type": "jib", "facing": "horizontal"}},
        {"0": {"type": "other", "facing": "up"}},                  # "other" is no longer a type
        {"0": {"type": "jug", "facing": "north"}},                 # unknown facing
        {"0": {"facing": "up"}},                                   # facing without a type
        {"0": {"type": "jug", "facing": "up", "turned": "yes"}},   # turned not a boolean
        {"0": {"type": "jug", "facing": "up", "turned": 1}},       # turned not a boolean
        {"0": {"turned": True}},                                   # turned without a type
        {"0": {"flag": "unclear", "facing": "up"}},                # flag with a facing
        {"0": {"flag": "not_a_hold", "turned": True}},             # flag with turned
    ]
    for holds in invalid:
        with pytest.raises(ValueError):
            validate_holds(holds, ids)


def test_older_file_without_facing_reopens_with_types_kept_and_not_done(env):
    # Written before facing existed: no facing or turned keys, stored complete.
    old = {
        "capture": CAP, "pass": 1, "prefilled": True, "prefill_model": "claude-haiku-5-5",
        "updated_at": "2026-11-29T12:00:00Z", "complete": True,
        "holds": {
            "0": {"type": "jug", "type2": None, "flag": None, "prefill": "jug"},
            "1": {"type": None, "type2": None, "flag": "not_a_hold", "prefill": "volume"},
            "4": {"type": "pinch", "type2": "sloper", "flag": None, "prefill": None},
        },
    }
    _label_path(env).write_text(json.dumps(old), encoding="utf-8")

    holds = _open(env)["file"]["holds"]
    assert holds["0"]["type"] == "jug" and holds["0"].get("facing") is None
    assert holds["1"]["flag"] == "not_a_hold"
    assert holds["4"]["type"] == "pinch" and holds["4"]["type2"] == "sloper" and holds["4"].get("facing") is None

    # Progress works complete out from the holds: only the flagged hold is done.
    assert _listing_row(env)["progress"] == {"done": 1, "total": 3, "complete": False}

    # Adding the facings completes it; the types and the pre-fill are kept.
    status, body = _save(env, {"0": {"type": "jug", "facing": "up"}, "1": {"flag": "not_a_hold"},
                               "4": {"type": "pinch", "type2": "sloper", "facing": "horizontal"}})
    assert status == 200
    assert body == {"done": 3, "total": 3, "complete": True}
    f = _read_label(env)
    assert f["holds"]["0"] == {"type": "jug", "type2": None, "facing": "up", "turned": False, "flag": None, "prefill": "jug"}
    assert f["holds"]["1"]["prefill"] == "volume"


# --- slice 4a: facing rules by type, the re-shots and the relabel list ---------------


def test_hold_whose_facing_breaks_the_rules_by_type_is_not_done(env):
    # A file written before slice 4a: a pinch with a direction, a macro with a
    # direction. They keep their types but need relabelling, so aren't done.
    old = {
        "capture": CAP, "pass": 1, "prefilled": True, "prefill_model": "claude-haiku-5-5",
        "updated_at": "2026-12-10T12:00:00Z", "complete": True,
        "holds": {
            "0": {"type": "pinch", "type2": None, "facing": "none", "turned": False, "flag": None, "prefill": "pinch"},
            "1": {"type": "macro", "type2": None, "facing": "up", "turned": False, "flag": None, "prefill": "volume"},
            "4": {"type": "jug", "type2": None, "facing": "up", "turned": False, "flag": None, "prefill": None},
        },
    }
    _label_path(env).write_text(json.dumps(old), encoding="utf-8")

    assert _listing_row(env)["progress"] == {"done": 1, "total": 3, "complete": False}

    status, body = _save(env, {"0": {"type": "pinch", "facing": "vertical"}, "1": {"type": "macro", "facing": "none"},
                               "4": {"type": "jug", "facing": "up"}})
    assert status == 200
    assert body == {"done": 3, "total": 3, "complete": True}


def test_capture_folders_leaves_out_the_reshots(tmp_path):
    # Re-shots of 173154 (spec, slice 4a), by their real folder names.
    names = ["2026-11-18_173154_e5fa8472", "2026-11-18_173256_39de9e4b", "2026-11-18_173344_9ee79fae",
             "2026-11-18_173610_3c85ab53"]
    for name in names:
        (tmp_path / name).mkdir()
        (tmp_path / name / "capture.json").write_text("{}", encoding="utf-8")

    assert set(capture_folders(tmp_path)) == {"2026-11-18_173154_e5fa8472", "2026-11-18_173610_3c85ab53"}


def test_relabel_list_counts_only_the_listed_holds_and_saving_keeps_the_rest(env):
    assert {k: sorted(map(int, v)) for k, v in relabel_ids(env["root"]).items()} == {CAP: [0, 4]}
    assert relabel_ids(env["tmp"] / "x") == {}  # no relabel.json

    assert sorted(map(int, _open(env)["relabel_ids"])) == [0, 4]
    # Hold 1 (not listed) is done; listed holds 0 and 4 aren't yet.
    assert _save(env, {"1": {"type": "volume", "facing": "none"}})[0] == 200
    assert progress(env["root"] / CAP, only=[0, 4]) == {"done": 0, "total": 2, "complete": False}
    row = _listing_row(env)
    assert row["progress"] == {"done": 1, "total": 3, "complete": False}
    assert row["relabel"] == {"done": 0, "total": 2, "complete": False}
    assert _listing_row(env, CAP_NO_PREFILL)["relabel"] is None

    # The page sends every hold: the listed ones change, hold 1 stays as it was.
    status, body = _save(env, {"0": {"type": "pinch", "facing": "vertical"}, "1": {"type": "volume", "facing": "none"},
                               "4": {"flag": "unclear"}})
    assert status == 200 and body == {"done": 3, "total": 3, "complete": True}
    assert progress(env["root"] / CAP, only=[0, 4]) == {"done": 2, "total": 2, "complete": True}
    assert _read_label(env)["holds"]["1"] == {"type": "volume", "type2": None, "facing": "none", "turned": False,
                                              "flag": None, "prefill": "volume"}
