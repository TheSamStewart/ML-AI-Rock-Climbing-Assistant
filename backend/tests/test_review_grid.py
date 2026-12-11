"""Tests for training/review_grid.py (#43 slice 4b, the grid review page).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4b", without reading the implementation. Records are made up
with the record fields of the 4a/4b contracts; tiles are tiny JPEGs in
tmp_path, so no real photos are needed.

The contract doesn't give the JSON shape of `summary` or of the GET responses;
these tests use `{"sources": [{"source", ...}], "fix": {...}}` and
`{"holds": [...]}`, as the page serves them. The values are from the contract.
"""

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest
from PIL import Image

from training import review_grid as rg
from wall_analysis.hold_type_defs import HOLD_TYPES, PINCH_AXES

COARSE = ("up", "side", "down", "none")


def _hold(rid, source="cvat", hold_type="jug", facing="up", image=None, **kw):
    r = {
        "id": rid, "source": source, "image": image or f"datasets/{source}/{rid}.jpg",
        "box": [10.0, 20.0, 50.0, 60.0], "group": f"{source}/{rid}", "licence": "own",
        "type": hold_type, "type2": None, "facing": None, "facing_coarse": facing,
        "facing_ok": source in ("cvat", "field"), "label_source": "human" if source == "cvat" else "mapped",
        "detector_class": "HOLD", "occluded": False if source == "cvat" else None, "rel_size": 1.0,
        "flags": [], "reviewed": False,
    }
    r.update(kw)
    return r


def _review(seen=(), flags=None, corrections=None):
    return {"seen": list(seen), "flags": dict(flags or {}), "corrections": dict(corrections or {})}


def _ids(holds):
    return [h["id"] for h in holds]


# --- constants -------------------------------------------------------------------


def test_constants():
    assert rg.FLAGS == ("type", "direction", "outline")
    assert rg.FIX_LISTS == ("type", "direction", "pinch_axis")
    assert rg.PUBLIC == ("maine", "patrick", "capstone", "clinbing")
    assert rg.SAMPLE == 250
    assert rg.SCREEN == 50


# --- review_set ------------------------------------------------------------------


def _population(maine=300, extra_maine=()):
    records = [_hold(f"cvat{i}") for i in range(30)]
    records += [_hold(f"field{i}", source="field") for i in range(10)]
    records += [_hold(f"maine{i}", source="maine") for i in range(maine)]
    records += [_hold(f"patrick{i}", source="patrick") for i in range(40)]
    records += [_hold(f"capstone{i}", source="capstone") for i in range(5)]
    records += [_hold(f"clinbing{i}", source="clinbing") for i in range(260)]
    return [*extra_maine, *records]


def _by_source(holds):
    out = {}
    for h in holds:
        out.setdefault(h["source"], set()).add(h["id"])
    return out


def test_review_set_every_cvat_and_up_to_n_per_public_source():
    records = _population()
    sample = rg.review_set(records)
    assert len(_ids(sample)) == len(set(_ids(sample)))
    got = _by_source(sample)
    assert "field" not in got, "field records are the test set"
    assert got["cvat"] == {f"cvat{i}" for i in range(30)}
    assert len(got["maine"]) == 250 and got["maine"] <= {f"maine{i}" for i in range(300)}
    assert got["patrick"] == {f"patrick{i}" for i in range(40)}     # fewer than 250: all
    assert got["capstone"] == {f"capstone{i}" for i in range(5)}
    assert len(got["clinbing"]) == 250


def test_review_set_small_n_still_takes_every_cvat_record():
    got = _by_source(rg.review_set(_population(), n=20))
    assert len(got["cvat"]) == 30
    assert {s: len(got[s]) for s in rg.PUBLIC} == {"maine": 20, "patrick": 20, "capstone": 5, "clinbing": 20}


def test_review_set_returns_the_records():
    records = _population()
    by_id = {r["id"]: r for r in records}
    for h in rg.review_set(records, n=10):
        assert h == by_id[h["id"]]


def test_review_set_is_deterministic():
    assert _ids(rg.review_set(_population())) == _ids(rg.review_set(_population()))
    assert _by_source(rg.review_set(_population(), seed=1))["maine"] != \
        _by_source(rg.review_set(_population(), seed=0))["maine"]


def test_review_set_one_source_does_not_move_another():
    base = _by_source(rg.review_set(_population(), n=20))
    # Fewer Maine records, and new ones at the front of the list.
    changed = _population(maine=200, extra_maine=[_hold(f"maine_new{i}", source="maine") for i in range(30)])
    after = _by_source(rg.review_set(changed, n=20))
    for source in ("cvat", "patrick", "capstone", "clinbing"):
        assert after[source] == base[source], source


# --- empty_review / load_review --------------------------------------------------

EMPTY = {"seen": [], "flags": {}, "corrections": {}}


def test_empty_review():
    assert rg.empty_review() == EMPTY


def test_load_review_missing_file(tmp_path):
    assert rg.load_review(tmp_path / "nope.json") == EMPTY


@pytest.mark.parametrize("stored, expected", [
    ({"seen": ["a"]}, {"seen": ["a"], "flags": {}, "corrections": {}}),
    ({"flags": {"a": ["type"]}}, {"seen": [], "flags": {"a": ["type"]}, "corrections": {}}),
    ({}, EMPTY),
    (
        {"seen": ["a", "b"], "flags": {"b": ["outline"]}, "corrections": {"a": {"type": "crimp"}}},
        {"seen": ["a", "b"], "flags": {"b": ["outline"]}, "corrections": {"a": {"type": "crimp"}}},
    ),
])
def test_load_review_fills_missing_keys(tmp_path, stored, expected):
    path = tmp_path / "review.json"
    path.write_text(json.dumps(stored), encoding="utf-8")
    assert rg.load_review(path) == expected


# --- current / facing_ok ---------------------------------------------------------


@pytest.mark.parametrize("correction, expected", [
    (None, ("jug", "up")),
    ({"type": "crimp"}, ("crimp", "up")),
    ({"facing": "down"}, ("jug", "down")),
    ({"facing": None}, ("jug", None)),
    ({"type": "pinch", "facing": "vertical"}, ("pinch", "vertical")),
    ({"type": "not_a_hold"}, ("not_a_hold", "up")),
])
def test_current(correction, expected):
    review = _review(corrections={"h": correction} if correction is not None else {})
    assert tuple(rg.current(_hold("h"), review)) == expected


def test_current_ignores_other_holds_corrections():
    review = _review(corrections={"other": {"type": "sloper", "facing": "side"}})
    assert tuple(rg.current(_hold("h", facing=None), review)) == ("jug", None)


@pytest.mark.parametrize("hold_type, facing, ok", [
    *((t, None, True) for t in HOLD_TYPES),
    ("pinch", "vertical", True), ("pinch", "horizontal", True),
    ("pinch", "up", False), ("pinch", "none", False),
    ("macro", "none", True), ("macro", "up", False), ("macro", "vertical", False),
    ("volume", "none", True), ("volume", "side", False),
    *((t, f, True) for t in ("jug", "crimp", "rail", "sloper", "pocket", "jib") for f in COARSE),
    ("jug", "vertical", False), ("crimp", "horizontal", False),
    ("jug", "up-left", False), ("rail", "left", False),     # fine scale isn't coarse
])
def test_facing_ok(hold_type, facing, ok):
    assert rg.facing_ok(hold_type, facing) is ok


# --- screen ----------------------------------------------------------------------


def _screen_data():
    holds = [
        _hold("h1", image="b.jpg"),                          # pre-label crimp 0.6: disagrees
        _hold("h2", image="a.jpg"),                          # pre-label jug: agrees
        _hold("h0", image="a.jpg"),                          # no pre-label: agrees
        _hold("h4", image="c.jpg"),                          # pre-label sloper 0.9: disagrees
        _hold("h5", image="a.jpg"),                          # seen: left out
        _hold("h6", image="a.jpg", hold_type="crimp"),       # corrected to jug: in
        _hold("h7", image="0.jpg"),                          # corrected to crimp: out
        _hold("h8", image="0.jpg", source="maine"),          # other source
        _hold("h9", image="0.jpg", hold_type="sloper"),      # other type
        _hold("h3", image="d.jpg"),                          # pre-label pocket 0.3: disagrees
    ]
    prelabels = {
        "h1": {"type": "crimp", "type_p": 0.6},
        "h2": {"type": "jug", "type_p": 0.95},
        "h4": {"type": "sloper", "type_p": 0.9},
        "h5": {"type": "crimp", "type_p": 0.99},
        "h6": {"type": "jug", "type_p": 0.7},
        "h7": {"type": "jug", "type_p": 0.8},
        "h8": {"type": "crimp", "type_p": 0.99},
        "h3": {"type": "pocket", "type_p": 0.3},
    }
    review = _review(seen=["h5"], corrections={"h6": {"type": "jug"}, "h7": {"type": "crimp"}})
    return holds, prelabels, review


def test_screen_orders_disagreements_first_then_by_image_and_id():
    holds, prelabels, review = _screen_data()
    got = rg.screen(holds, prelabels, review, "cvat", "jug")
    assert _ids(got) == ["h4", "h1", "h3", "h0", "h2", "h6"]


def test_screen_is_at_most_size():
    holds, prelabels, review = _screen_data()
    assert _ids(rg.screen(holds, prelabels, review, "cvat", "jug", size=2)) == ["h4", "h1"]
    assert _ids(rg.screen(holds, prelabels, review, "cvat", "jug", size=4)) == ["h4", "h1", "h3", "h0"]


def test_screen_uses_the_current_type_and_source():
    holds, prelabels, review = _screen_data()
    # h7: jug corrected to crimp, pre-label jug -> disagrees with crimp.
    assert _ids(rg.screen(holds, prelabels, review, "cvat", "crimp")) == ["h7"]
    assert _ids(rg.screen(holds, prelabels, review, "maine", "jug")) == ["h8"]
    assert _ids(rg.screen(holds, prelabels, review, "patrick", "jug")) == []


def test_screen_default_size_is_50():
    holds = [_hold(f"j{i:03d}", image="a.jpg") for i in range(80)]
    got = rg.screen(holds, {}, rg.empty_review(), "cvat", "jug")
    assert _ids(got) == [f"j{i:03d}" for i in range(50)]


# --- submit_screen ---------------------------------------------------------------


def test_submit_screen_marks_seen_and_sets_flags():
    review = _review(seen=["a"], flags={"b": ["outline"], "c": ["type"]})
    rg.submit_screen(
        review, ["a", "b", "c", "d"],
        {"a": ["outline", "type", "outline"], "d": ["direction"]},
        allowed={"a", "b", "c", "d", "e"},
    )
    assert sorted(review["seen"]) == ["a", "b", "c", "d"] and len(review["seen"]) == 4
    # Deduplicated and in FLAGS order; b and c had no flags this time: removed.
    assert review["flags"] == {"a": ["type", "outline"], "d": ["direction"]}


def test_submit_screen_empty_flag_list_removes_the_entry():
    review = _review(flags={"a": ["type"]})
    rg.submit_screen(review, ["a"], {"a": []}, allowed={"a"})
    assert "a" not in review["flags"] and review["seen"] == ["a"]


def test_submit_screen_leaves_other_holds_alone():
    review = _review(seen=["z"], flags={"z": ["direction"]}, corrections={"z": {"type": "jug"}})
    rg.submit_screen(review, ["a"], {}, allowed={"a", "z"})
    assert review["flags"] == {"z": ["direction"]}
    assert review["corrections"] == {"z": {"type": "jug"}}
    assert sorted(review["seen"]) == ["a", "z"]


@pytest.mark.parametrize("ids, flags", [
    (["a", "x"], {}),                       # x not allowed
    (["a"], {"b": ["type"]}),               # flags key not in ids
    (["a"], {"a": ["wrong"]}),              # unknown flag
    (["a"], {"a": ["type", "Type"]}),
])
def test_submit_screen_bad_input_raises(ids, flags):
    with pytest.raises(ValueError):
        rg.submit_screen(_review(), ids, flags, allowed={"a", "b"})


# --- correct ---------------------------------------------------------------------


def test_correct_type_then_facing_merges():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="crimp")
    rg.correct(review, h, facing="down")
    assert tuple(rg.current(h, review)) == ("crimp", "down")
    assert review["corrections"]["h"]["type"] == "crimp" and review["corrections"]["h"]["facing"] == "down"


def test_correct_type_keeps_an_allowed_facing():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="sloper")
    assert tuple(rg.current(h, review)) == ("sloper", "up")


@pytest.mark.parametrize("hold_type", ["macro", "volume"])
def test_correct_to_macro_or_volume_sets_none(hold_type):
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type=hold_type)
    assert tuple(rg.current(h, review)) == (hold_type, "none")


def test_correct_disallowed_current_facing_becomes_unknown():
    # The contract's example: a jug facing up corrected to pinch.
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="pinch")
    assert tuple(rg.current(h, review)) == ("pinch", None)
    # And back: a pinch axis isn't a jug facing.
    review, p = _review(), _hold("p", hold_type="pinch", facing="vertical")
    rg.correct(review, p, hold_type="jug")
    assert tuple(rg.current(p, review)) == ("jug", None)
    # A macro's "none" isn't a pinch axis either.
    review, m = _review(), _hold("m", hold_type="macro", facing="none")
    rg.correct(review, m, hold_type="pinch")
    assert tuple(rg.current(m, review)) == ("pinch", None)


def test_correct_type_and_facing_together():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="pinch", facing="horizontal")
    assert tuple(rg.current(h, review)) == ("pinch", "horizontal")


def test_correct_facing_against_the_earlier_corrected_type():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="pinch")
    rg.correct(review, h, facing="vertical")
    assert tuple(rg.current(h, review)) == ("pinch", "vertical")
    with pytest.raises(ValueError):
        rg.correct(review, h, facing="up")


def test_correct_not_a_hold_replaces_the_correction():
    review, h = _review(corrections={"h": {"type": "crimp", "facing": "down"}}), _hold("h")
    rg.correct(review, h, hold_type="not_a_hold")
    assert review["corrections"]["h"] == {"type": "not_a_hold"}


def test_correct_only_touches_its_hold():
    review = _review(seen=["h"], flags={"h": ["type"]}, corrections={"o": {"type": "rail"}})
    rg.correct(review, _hold("h"), hold_type="crimp")
    assert review["corrections"]["o"] == {"type": "rail"}
    assert review["flags"] == {"h": ["type"]} and review["seen"] == ["h"]


@pytest.mark.parametrize("hold, kwargs", [
    (_hold("h"), {}),                                          # neither argument
    (_hold("h"), {"hold_type": "other"}),                      # not in HOLD_TYPES
    (_hold("h"), {"hold_type": "Jug"}),
    (_hold("h"), {"hold_type": "pinch", "facing": "up"}),      # facing fails the new type
    (_hold("h"), {"hold_type": "volume", "facing": "up"}),
    (_hold("h"), {"hold_type": "jug", "facing": "vertical"}),
    (_hold("h"), {"facing": "vertical"}),                      # fails the current type (jug)
    (_hold("h"), {"facing": "up-left"}),                       # fine scale
    (_hold("h", hold_type="pinch", facing=None), {"facing": "side"}),
    (_hold("h", hold_type="macro", facing="none"), {"facing": "up"}),
])
def test_correct_bad_input_raises(hold, kwargs):
    review = _review()
    with pytest.raises(ValueError):
        rg.correct(review, hold, **kwargs)


# --- fix_list --------------------------------------------------------------------


def _fix_data():
    holds = [
        _hold("f1", image="b.jpg", hold_type="crimp"),
        _hold("f2", source="maine", image="a.jpg"),
        _hold("f3", image="a.jpg"),
        _hold("f4", image="c.jpg"),
        _hold("f5", image="a.jpg"),
        _hold("p1", image="b.jpg", hold_type="pinch", facing=None),
        _hold("p2", image="a.jpg", hold_type="pinch", facing="vertical"),
        _hold("p3", source="maine", image="a.jpg", hold_type="pinch", facing=None),
        _hold("p4", image="a.jpg", facing="up"),
        _hold("p5", image="a.jpg", hold_type="pinch", facing=None),
        _hold("p0", image="b.jpg", hold_type="pinch", facing="up"),
    ]
    review = _review(
        seen=[h["id"] for h in holds],
        flags={"f1": ["type"], "f2": ["type", "direction"], "f3": ["type"], "f4": ["direction"],
               "f5": ["direction", "outline"]},
        corrections={
            "f3": {"type": "sloper"},              # closes its type flag
            "f4": {"facing": None},                # unknown: direction stays open
            "f5": {"facing": "up"},                # closes direction
            "p4": {"type": "pinch", "facing": None},
            "p5": {"facing": "horizontal"},
        },
    )
    return holds, review


@pytest.mark.parametrize("name, expected", [
    ("type", ["f2", "f1"]),                 # a.jpg then b.jpg; maine included
    ("direction", ["f2", "f4"]),
    ("pinch_axis", ["p4", "p0", "p1"]),     # cvat pinches with no axis; a.jpg, then b.jpg by id
])
def test_fix_list(name, expected):
    holds, review = _fix_data()
    assert _ids(rg.fix_list(holds, review, name)) == expected


@pytest.mark.parametrize("name", ["outline", "pinch", "", "TYPE"])
def test_fix_list_unknown_name_raises(name):
    holds, review = _fix_data()
    with pytest.raises(ValueError):
        rg.fix_list(holds, review, name)


# --- export ----------------------------------------------------------------------


def _tiles(tmp_path, holds):
    tiles = tmp_path / "tiles"
    tiles.mkdir()
    for i, h in enumerate(holds):
        Image.new("RGB", (8, 8), (i * 20 % 256, 50, 90)).save(tiles / rg.tile_name(h["id"]), "JPEG")
    return tiles


def test_tile_name_is_a_plain_file_name():
    names = {rg.tile_name(i) for i in ["datasets/cvat/a.jpg#1.0,2.0,3.0,4.0", "field_captures/x/photo.jpg#3", "b"]}
    assert len(names) == 3
    for n in names:
        assert "/" not in n and "\\" not in n and ".." not in n and n.strip()
    assert rg.tile_name("b") == rg.tile_name("b")


def test_export_writes_each_open_flag_folder(tmp_path):
    holds = [
        _hold("datasets/cvat/a.jpg#1.0,2.0,3.0,4.0", image="datasets/cvat/a.jpg", hold_type="crimp", facing="down"),
        _hold("datasets/cvat/a.jpg#5.0,6.0,7.0,8.0", image="datasets/cvat/a.jpg"),
        _hold("m1", source="maine", image="datasets/maine/m.jpg", hold_type="sloper", facing=None),
        _hold("c1", image="datasets/cvat/b.jpg"),
        _hold("c2", image="datasets/cvat/b.jpg"),
    ]
    ids = _ids(holds)
    review = _review(
        seen=ids,
        flags={ids[0]: ["type", "outline"], ids[1]: ["type"], "m1": ["type", "direction"],
               "c1": ["type"], "c2": ["direction"]},
        corrections={"c1": {"type": "jug"}, "c2": {"facing": "up"}},     # both closed
    )
    tiles = _tiles(tmp_path, holds)
    out = tmp_path / "flagged"
    (out / "type").mkdir(parents=True)
    (out / "type" / "stale.jpg").write_bytes(b"old")
    (out / "outline").mkdir()
    (out / "outline" / "list.json").write_text("{}", encoding="utf-8")

    counts = rg.export(holds, review, out, tiles)

    assert {f: counts.get(f, 0) for f in rg.FLAGS} == {"type": 3, "direction": 1, "outline": 1}
    assert not (out / "type" / "stale.jpg").exists(), "the folder is emptied first"

    expected = {"type": [ids[0], ids[1], "m1"], "direction": ["m1"], "outline": [ids[0]]}
    by_id = {h["id"]: h for h in holds}
    for flag, flagged in expected.items():
        listing = json.loads((out / flag / "list.json").read_text(encoding="utf-8"))
        assert listing["flag"] == flag
        assert sorted(h["id"] for h in listing["holds"]) == sorted(flagged)
        photos = {}
        for rid in flagged:
            photos[by_id[rid]["image"]] = photos.get(by_id[rid]["image"], 0) + 1
        assert listing["photos"] == photos
        for entry in listing["holds"]:
            assert set(entry) == {"file", "id", "source", "image", "box", "type", "facing_coarse"}
            h = by_id[entry["id"]]
            assert entry["file"] == rg.tile_name(h["id"])
            assert (entry["source"], entry["image"], entry["box"]) == (h["source"], h["image"], h["box"])
            assert (entry["type"], entry["facing_coarse"]) == (h["type"], h["facing_coarse"])
            with Image.open(out / flag / entry["file"]) as im:
                assert im.size == (8, 8)
        files = {p.name for p in (out / flag).iterdir()}
        assert files == {"list.json", *(rg.tile_name(r) for r in flagged)}


def test_export_twice_gives_the_same_folders(tmp_path):
    holds = [_hold("a"), _hold("b")]
    review = _review(seen=["a", "b"], flags={"a": ["outline"], "b": ["outline"]})
    tiles = _tiles(tmp_path, holds)
    out = tmp_path / "flagged"
    rg.export(holds, review, out, tiles)
    review["flags"] = {"a": ["outline"]}
    counts = rg.export(holds, review, out, tiles)
    assert counts.get("outline") == 1
    assert {p.name for p in (out / "outline").iterdir()} == {"list.json", rg.tile_name("a")}


# --- summary ---------------------------------------------------------------------


def _summary_data():
    holds = [
        _hold("c1"), _hold("c2"), _hold("c3", hold_type="crimp"), _hold("c4", hold_type="pinch", facing=None),
        _hold("m1", source="maine"), _hold("m2", source="maine", hold_type="sloper"),
        _hold("m3", source="maine", hold_type="sloper"), _hold("m4", source="maine", hold_type="sloper"),
        _hold("k1", source="capstone"),
    ]
    review = _review(
        seen=["c1", "c2", "c3", "m1", "m2"],
        flags={"c1": ["type", "outline"], "c3": ["direction"], "m1": ["type"], "m2": ["type", "direction"]},
    )
    return holds, review


def test_summary_per_source():
    holds, review = _summary_data()
    s = rg.summary(holds, review)
    assert [e["source"] for e in s["sources"]] == ["cvat", *rg.PUBLIC]
    by = {e["source"]: e for e in s["sources"]}

    cvat = by["cvat"]
    assert (cvat["total"], cvat["seen"]) == (4, 3)
    assert cvat["flags"] == {"type": 1, "direction": 1, "outline": 1}
    assert cvat["type_flag_rate"] == pytest.approx(1 / 3)
    assert {t["type"]: (t["total"], t["unseen"]) for t in cvat["types"]} == \
        {"jug": (2, 0), "crimp": (1, 0), "pinch": (1, 1)}

    maine = by["maine"]
    assert (maine["total"], maine["seen"]) == (4, 2)
    assert maine["flags"] == {"type": 2, "direction": 1, "outline": 0}
    assert maine["type_flag_rate"] == pytest.approx(1.0)
    assert {t["type"]: (t["total"], t["unseen"]) for t in maine["types"]} == {"jug": (1, 0), "sloper": (3, 2)}

    capstone = by["capstone"]
    assert (capstone["total"], capstone["seen"]) == (1, 0)
    assert capstone["type_flag_rate"] is None, "none seen"
    assert by["patrick"]["total"] == 0 and by["patrick"]["type_flag_rate"] is None


def test_summary_fix_lengths():
    holds, review = _summary_data()
    s = rg.summary(holds, review)
    assert s["fix"] == {"type": 3, "direction": 2, "pinch_axis": 1}   # c1 m1 m2; c3 m2; c4
    assert s["fix"] == {n: len(rg.fix_list(holds, review, n)) for n in rg.FIX_LISTS}


# --- make_handler over a real server ---------------------------------------------

SECRET = "top-secret-not-a-tile"


@pytest.fixture
def server(tmp_path):
    holds = [
        _hold("datasets/cvat/a.jpg#1.0,2.0,3.0,4.0", image="datasets/cvat/a.jpg"),
        _hold("c2", image="datasets/cvat/b.jpg"),
        _hold("c3", image="datasets/cvat/b.jpg", hold_type="crimp", facing="side"),
        _hold("m1", source="maine", image="datasets/maine/m.jpg"),
    ]
    prelabels = {"c2": {"type": "crimp", "type_p": 0.9, "facing_coarse": "up", "facing_p": 0.5}}
    tiles = _tiles(tmp_path, holds)
    (tmp_path / "secret.txt").write_text(SECRET, encoding="utf-8")
    review_path = tmp_path / "review" / "review.json"
    review_path.parent.mkdir()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), rg.make_handler(holds, prelabels, review_path, tiles))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"port": srv.server_address[1], "holds": holds, "prelabels": prelabels,
               "review_path": review_path, "tiles": tiles}
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)


def _request(env, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", env["port"], timeout=30)
    try:
        headers = {}
        if body is not None:
            if not isinstance(body, (bytes, str)):
                body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def _json(data):
    return json.loads(data.decode("utf-8"))


def test_get_summary(server):
    status, data = _request(server, "GET", "/api/summary")
    assert status == 200
    expected = json.loads(json.dumps(rg.summary(server["holds"], rg.empty_review())))
    got = _json(data)
    assert {k: got[k] for k in expected} == expected   # the page may get extra keys


def test_get_screen(server):
    status, data = _request(server, "GET", "/api/screen?source=cvat&type=jug")
    assert status == 200
    expected = rg.screen(server["holds"], server["prelabels"], rg.empty_review(), "cvat", "jug")
    assert [h["id"] for h in _json(data)["holds"]] == _ids(expected) == ["c2", "datasets/cvat/a.jpg#1.0,2.0,3.0,4.0"]


def test_get_fix(server):
    status, data = _request(server, "GET", "/api/fix?list=type")
    assert status == 200 and _json(data)["holds"] == []
    status, data = _request(server, "GET", "/api/fix?list=nonsense")
    assert status == 400 and "error" in _json(data)


def test_get_tile(server):
    name = rg.tile_name("c2")
    status, data = _request(server, "GET", f"/tile/{name}")
    assert status == 200
    assert data == (server["tiles"] / name).read_bytes()


@pytest.mark.parametrize("path", [
    "/tile/../secret.txt",
    "/tile/..%2fsecret.txt",
    "/tile/%2e%2e%2fsecret.txt",
    "/tile/..%5csecret.txt",
    "/tile/..\\secret.txt",
    "/tile/%2e%2e/secret.txt",
])
def test_get_tile_refuses_names_outside_tiles(server, path):
    status, data = _request(server, "GET", path)
    assert status != 200
    assert SECRET.encode() not in data


def test_get_tile_missing_is_not_200(server):
    status, _ = _request(server, "GET", "/tile/nope.jpg")
    assert status != 200


def test_post_screen_writes_the_review(server):
    ids = ["c2", "datasets/cvat/a.jpg#1.0,2.0,3.0,4.0"]
    status, _ = _request(server, "POST", "/api/screen", {"ids": ids, "flags": {"c2": ["outline", "type"]}})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert sorted(saved["seen"]) == sorted(ids)
    assert saved["flags"] == {"c2": ["type", "outline"]}
    status, data = _request(server, "GET", "/api/summary")
    cvat = next(e for e in _json(data)["sources"] if e["source"] == "cvat")
    assert cvat["seen"] == 2 and cvat["flags"]["type"] == 1


def test_post_correct_writes_the_review(server):
    status, _ = _request(server, "POST", "/api/correct", {"id": "c2", "type": "pinch"})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert tuple(rg.current(server["holds"][1], saved)) == ("pinch", None)
    status, _ = _request(server, "POST", "/api/correct", {"id": "c2", "facing": "vertical"})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert tuple(rg.current(server["holds"][1], saved)) == ("pinch", "vertical")


@pytest.mark.parametrize("path, body", [
    ("/api/screen", {"ids": ["c2", "not-a-hold-id"], "flags": {}}),
    ("/api/screen", {"ids": ["c2"], "flags": {"c3": ["type"]}}),
    ("/api/screen", {"ids": ["c2"], "flags": {"c2": ["bogus"]}}),
    ("/api/screen", "{not json"),
    ("/api/correct", {"id": "not-a-hold-id", "type": "jug"}),
    ("/api/correct", {"id": "c2", "type": "other"}),
    ("/api/correct", {"id": "c2"}),
    ("/api/correct", {"id": "c2", "facing": "vertical"}),          # c2 is a jug
    ("/api/correct", {"id": "c2", "type": "volume", "facing": "up"}),
    ("/api/correct", "{not json"),
])
def test_bad_post_is_400_and_saves_nothing(server, path, body):
    status, data = _request(server, "POST", path, body)
    assert status == 400
    assert "error" in _json(data)
    assert not server["review_path"].exists()


def test_rejected_post_leaves_no_trace_in_a_later_save(server):
    # Assumed from "nothing is saved": a rejected request changes nothing, so
    # the next successful save doesn't carry part of it.
    status, _ = _request(server, "POST", "/api/screen",
                         {"ids": ["c2", "c3", "not-a-hold-id"], "flags": {"c2": ["type"]}})
    assert status == 400
    status, _ = _request(server, "POST", "/api/correct", {"id": "m1", "type": "crimp"})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert saved["seen"] == [] and saved["flags"] == {}
    assert saved["corrections"] == {"m1": {"type": "crimp"}}


def test_handler_starts_from_the_saved_review(tmp_path):
    holds = [_hold("a"), _hold("b")]
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps({"seen": ["a"], "flags": {"a": ["direction"]}}), encoding="utf-8")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), rg.make_handler(holds, {}, review_path, _tiles(tmp_path, holds)))
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        env = {"port": srv.server_address[1]}
        status, data = _request(env, "GET", "/api/summary")
        cvat = next(e for e in _json(data)["sources"] if e["source"] == "cvat")
        assert status == 200 and cvat["seen"] == 1 and cvat["flags"]["direction"] == 1
        status, _ = _request(env, "POST", "/api/screen", {"ids": ["b"], "flags": {}})
        assert status == 200
        saved = rg.load_review(review_path)
        assert sorted(saved["seen"]) == ["a", "b"] and saved["flags"] == {"a": ["direction"]}
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)

