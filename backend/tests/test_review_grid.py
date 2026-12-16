"""Tests for training/review_grid.py (#43 slice 4b, the grid review page).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4b", "slice 4b, reviewer fixes" and "... round 2" (the newest
wins), without
reading the implementation. Records are made up
with the record fields of the 4a/4b contracts; tiles are tiny JPEGs in
tmp_path, so no real photos are needed.

The contract doesn't give the JSON shape of `summary` or of the GET responses;
these tests use `{"sources": [{"source", ...}], "fix": {...}}` and
`{"holds": [...]}`, as the page serves them. The values are from the contract.
"""

import hashlib
import http.client
import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from PIL import Image

from training import hold_dataset
from training import dino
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
    assert rg.FIX_LISTS == ("type", "direction", "pinch_axis", "outline")
    assert rg.PUBLIC == ("maine", "patrick", "capstone", "clinbing")
    assert rg.SAMPLE == 250
    assert rg.SCREEN == 50


def test_flags_live_in_hold_dataset():
    assert rg.FLAGS is hold_dataset.FLAGS


def test_tiles_folder_is_the_fit_square_one():
    assert Path(rg.TILES).as_posix().endswith("datasets/merged/tiles_fit")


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


def _lowest_hashes(ids, n, seed=0):
    return set(sorted(ids, key=lambda i: hashlib.sha1(f"{seed}:{i}".encode()).hexdigest())[:n])


@pytest.mark.parametrize("seed", [0, 1, 7])
def test_review_set_takes_the_lowest_sha1_ids(seed):
    got = _by_source(rg.review_set(_population(), n=20, seed=seed))
    assert got["maine"] == _lowest_hashes([f"maine{i}" for i in range(300)], 20, seed)
    assert got["clinbing"] == _lowest_hashes([f"clinbing{i}" for i in range(260)], 20, seed)
    assert got["patrick"] == _lowest_hashes([f"patrick{i}" for i in range(40)], 20, seed)
    assert got["capstone"] == {f"capstone{i}" for i in range(5)}


def test_review_set_order_of_records_does_not_matter():
    records = _population()
    assert _by_source(rg.review_set(records, n=20)) == _by_source(rg.review_set(records[::-1], n=20))


def test_review_set_removing_one_record_changes_at_most_one():
    records = _population()
    base = _by_source(rg.review_set(records, n=20))["maine"]
    for removed in (sorted(base)[0], "maine299", "maine0"):
        after = _by_source(rg.review_set([r for r in records if r["id"] != removed], n=20))["maine"]
        assert len(after) == 20
        assert len(base - after) <= 1 and len(after - base) <= 1, removed
        if removed in base:
            assert base - after == {removed}


def test_review_set_adding_one_record_changes_at_most_one():
    records = _population()
    base = _by_source(rg.review_set(records, n=20))["maine"]
    for i in range(10):
        added = _hold(f"maine_added{i}", source="maine")
        after = _by_source(rg.review_set([*records, added], n=20))["maine"]
        assert len(after) == 20
        assert len(base - after) <= 1 and after - base <= {added["id"]}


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


# Reviewer fixes: a macro/volume's "none" came from its type, not the hold.


@pytest.mark.parametrize("old, new", [
    ("macro", "jug"), ("macro", "crimp"), ("macro", "jib"), ("macro", "pinch"),
    ("volume", "sloper"), ("volume", "rail"), ("volume", "pocket"),
])
def test_correct_from_macro_or_volume_facing_becomes_unknown(old, new):
    review, h = _review(), _hold("h", hold_type=old, facing="none")
    rg.correct(review, h, hold_type=new)
    assert tuple(rg.current(h, review)) == (new, None)


def test_correct_from_a_corrected_macro_facing_becomes_unknown():
    # The current type is macro from an earlier correction, not the record.
    review, h = _review(), _hold("h", hold_type="jug", facing="up")
    rg.correct(review, h, hold_type="macro")
    assert tuple(rg.current(h, review)) == ("macro", "none")
    rg.correct(review, h, hold_type="crimp")
    assert tuple(rg.current(h, review)) == ("crimp", None)


@pytest.mark.parametrize("old, new", [("macro", "volume"), ("volume", "macro")])
def test_correct_between_macro_and_volume_stays_none(old, new):
    review, h = _review(), _hold("h", hold_type=old, facing="none")
    rg.correct(review, h, hold_type=new)
    assert tuple(rg.current(h, review)) == (new, "none")


def test_correct_from_macro_with_a_facing_given_uses_it():
    review, h = _review(), _hold("h", hold_type="macro", facing="none")
    rg.correct(review, h, hold_type="jug", facing="down")
    assert tuple(rg.current(h, review)) == ("jug", "down")


def test_correct_other_types_still_keep_an_allowed_none():
    # Only a macro/volume's "none" is dropped: a crimp facing "none" corrected to jug keeps it.
    review, h = _review(), _hold("h", hold_type="crimp", facing="none")
    rg.correct(review, h, hold_type="jug")
    assert tuple(rg.current(h, review)) == ("jug", "none")


@pytest.mark.parametrize("hold_type, facing", [
    *((t, "up") for t in ("jug", "crimp", "rail", "sloper", "pocket", "jib")),
    ("pinch", "vertical"), ("pinch", None), ("macro", "none"), ("volume", "none"),
])
def test_correct_facing_unknown_works_for_every_type(hold_type, facing):
    review, h = _review(), _hold("h", hold_type=hold_type, facing=facing)
    rg.correct(review, h, facing="unknown")
    assert tuple(rg.current(h, review)) == (hold_type, None)
    assert "facing" in review["corrections"]["h"] and review["corrections"]["h"]["facing"] is None
    assert review["corrections"]["h"]["facing_unknown"] is True


def test_correct_facing_unknown_covers_every_hold_type():
    for hold_type in HOLD_TYPES:
        review = _review()
        rg.correct(review, _hold("h", hold_type=hold_type, facing=None), facing="unknown")
        assert review["corrections"]["h"]["facing"] is None, hold_type
        assert review["corrections"]["h"]["facing_unknown"] is True, hold_type


def test_correct_facing_unknown_keeps_an_earlier_type_correction():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="sloper")
    rg.correct(review, h, facing="unknown")
    assert review["corrections"]["h"] == {"type": "sloper", "facing": None, "facing_unknown": True}


def test_correct_facing_unknown_with_a_type():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="pinch", facing="unknown")
    assert tuple(rg.current(h, review)) == ("pinch", None)


# Round 2: the direction flag stays stored; open_flags treats it as closed.


@pytest.mark.parametrize("flags, still_open", [
    (["direction"], []),
    (["type", "direction", "outline"], ["type", "outline"]),
    (["direction", "outline"], ["outline"]),
    (["type"], ["type"]),
])
def test_correct_facing_unknown_keeps_the_flags_and_closes_direction(flags, still_open):
    review = _review(seen=["h", "o"], flags={"h": list(flags), "o": ["direction"]})
    rg.correct(review, _hold("h"), facing="unknown")
    assert review["flags"]["h"] == flags, "the stored flags are unchanged"
    assert hold_dataset.open_flags(review, "h") == still_open
    assert review["flags"]["o"] == ["direction"] and hold_dataset.open_flags(review, "o") == ["direction"]


def test_correct_facing_unknown_then_a_real_facing_drops_facing_unknown():
    review = _review(flags={"h": ["direction"]})
    h = _hold("h", facing="up")
    rg.correct(review, h, facing="unknown")
    rg.correct(review, h, facing="down")
    assert "facing_unknown" not in review["corrections"]["h"]
    assert tuple(rg.current(h, review)) == ("jug", "down")
    assert hold_dataset.open_flags(review, "h") == [], "a real facing closes it"


def test_correct_facing_unknown_then_a_rule_set_facing_drops_facing_unknown():
    # Corrected to macro: the rule sets "none", so the hold's facing is known.
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, facing="unknown")
    rg.correct(review, h, hold_type="macro")
    assert tuple(rg.current(h, review)) == ("macro", "none")
    assert "facing_unknown" not in review["corrections"]["h"]


def test_correct_facing_unknown_survives_a_type_only_correction():
    # Assumed: jug -> crimp sets no facing by rule (unknown is allowed), so the
    # climber's "unknown" stands.
    review, h = _review(flags={"h": ["direction"]}), _hold("h", facing="up")
    rg.correct(review, h, facing="unknown")
    rg.correct(review, h, hold_type="crimp")
    assert tuple(rg.current(h, review)) == ("crimp", None)
    assert review["corrections"]["h"].get("facing_unknown") is True
    assert hold_dataset.open_flags(review, "h") == []


def test_correct_macro_facing_unknown_then_a_directional_type_asks_again():
    # macro -> unknown -> jug: the rule sets None (the "none" came from the
    # type), facing_unknown goes, and the direction pass asks for its facing.
    review, h = _review(seen=["h"]), _hold("h", hold_type="macro", facing="none")
    rg.correct(review, h, facing="unknown")
    rg.correct(review, h, hold_type="jug")
    assert tuple(rg.current(h, review)) == ("jug", None)
    assert "facing_unknown" not in review["corrections"]["h"]
    assert review["flags"]["h"] == ["direction"]
    assert hold_dataset.open_flags(review, "h") == ["direction"]


# Round 2: from macro/volume to a type that takes a facing, the direction pass asks for it.


@pytest.mark.parametrize("old", ["macro", "volume"])
@pytest.mark.parametrize("new", [t for t in HOLD_TYPES if t not in dino.NO_FACING])
def test_correct_from_macro_or_volume_adds_a_direction_flag(old, new):
    review, h = _review(), _hold("h", hold_type=old, facing="none")
    rg.correct(review, h, hold_type=new)
    assert tuple(rg.current(h, review)) == (new, None)
    assert review["flags"]["h"] == ["direction"]
    assert hold_dataset.open_flags(review, "h") == ["direction"]


@pytest.mark.parametrize("flags, after", [
    (["outline"], ["direction", "outline"]),
    (["type"], ["type", "direction"]),
    (["type", "outline"], ["type", "direction", "outline"]),
    (["direction"], ["direction"]),                          # once
    (["outline", "type"], ["type", "direction", "outline"]),  # FLAGS order
])
def test_correct_from_macro_direction_flag_in_flags_order_once(flags, after):
    review, h = _review(flags={"h": list(flags), "o": ["outline"]}), _hold("h", hold_type="macro", facing="none")
    rg.correct(review, h, hold_type="crimp")
    assert review["flags"]["h"] == after
    assert review["flags"]["o"] == ["outline"]


@pytest.mark.parametrize("old, new", [
    ("macro", "pinch"), ("macro", "jib"), ("volume", "pinch"), ("volume", "jib"),
    ("macro", "volume"), ("volume", "macro"),
])
def test_correct_from_macro_or_volume_to_a_no_facing_type_adds_no_flag(old, new):
    review, h = _review(), _hold("h", hold_type=old, facing="none")
    rg.correct(review, h, hold_type=new)
    assert "h" not in review["flags"]


@pytest.mark.parametrize("facing", ["down", "none", "unknown"])
def test_correct_from_macro_with_a_facing_given_adds_no_flag(facing):
    review, h = _review(), _hold("h", hold_type="macro", facing="none")
    rg.correct(review, h, hold_type="jug", facing=facing)
    assert "h" not in review["flags"]


def test_correct_between_directional_types_adds_no_flag():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="crimp")
    rg.correct(review, _hold("p", hold_type="pinch", facing="vertical"), hold_type="jug")
    assert review["flags"] == {}


def test_correct_from_a_corrected_macro_adds_a_direction_flag():
    review, h = _review(), _hold("h", facing="up")
    rg.correct(review, h, hold_type="macro")
    assert "h" not in review["flags"]
    rg.correct(review, h, hold_type="sloper")
    assert review["flags"]["h"] == ["direction"]


# --- unflag ----------------------------------------------------------------------


@pytest.mark.parametrize("flags, flag, after", [
    (["type", "direction", "outline"], "outline", ["type", "direction"]),
    (["type", "direction", "outline"], "type", ["direction", "outline"]),
    (["outline"], "outline", None),
    (["type"], "outline", ["type"]),          # hasn't it: unchanged
])
def test_unflag(flags, flag, after):
    review = _review(seen=["h", "o"], flags={"h": list(flags), "o": ["outline"]},
                     corrections={"h": {"type": "jug"}})
    rg.unflag(review, "h", flag)
    if after is None:
        assert "h" not in review["flags"]
    else:
        assert review["flags"]["h"] == after
    assert review["flags"]["o"] == ["outline"]
    assert review["seen"] == ["h", "o"] and review["corrections"] == {"h": {"type": "jug"}}


def test_unflag_hold_without_flags_is_unchanged():
    review = _review(seen=["h"])
    rg.unflag(review, "h", "outline")
    assert review == _review(seen=["h"])


@pytest.mark.parametrize("flag", ["bogus", "Outline", "", "pinch_axis"])
def test_unflag_unknown_flag_raises(flag):
    with pytest.raises(ValueError):
        rg.unflag(_review(flags={"h": ["outline"]}), "h", flag)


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
            "f4": {"facing": None},                # null without facing_unknown: direction stays open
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


@pytest.mark.parametrize("name", ["outlines", "pinch", "", "TYPE"])
def test_fix_list_unknown_name_raises(name):
    holds, review = _fix_data()
    with pytest.raises(ValueError):
        rg.fix_list(holds, review, name)


def test_fix_list_outline_is_open_outline_flags_by_image_then_id():
    holds = [
        _hold("o3", image="b.jpg"),
        _hold("o1", image="b.jpg"),
        _hold("o2", source="maine", image="a.jpg"),
        _hold("o4", image="c.jpg"),
        _hold("o5", image="a.jpg"),
        _hold("o6", image="a.jpg"),
    ]
    review = _review(
        seen=_ids(holds),
        flags={"o3": ["outline"], "o1": ["type", "outline"], "o2": ["outline"], "o4": ["type"],
               "o6": ["direction", "outline"]},
        # A correction never closes an outline flag.
        corrections={"o1": {"type": "crimp", "facing": "down"}, "o6": {"facing": "up"}},
    )
    assert _ids(rg.fix_list(holds, review, "outline")) == ["o2", "o6", "o1", "o3"]


def test_fix_list_pinch_axis_leaves_out_facing_unknown_pinches():
    holds = [
        _hold("p1", image="a.jpg", hold_type="pinch", facing=None),
        _hold("p2", image="a.jpg", hold_type="pinch", facing=None),
        _hold("p3", image="b.jpg", facing="up"),
        _hold("p4", image="b.jpg", hold_type="pinch", facing=None),
    ]
    review = _review(corrections={
        "p1": {"facing": None, "facing_unknown": True},
        "p3": {"type": "pinch", "facing": None, "facing_unknown": True},
        "p4": {"facing": None},                        # null alone: still on the list
    })
    assert _ids(rg.fix_list(holds, review, "pinch_axis")) == ["p2", "p4"]


def test_fix_list_pinch_axis_after_correct_unknown():
    holds = [_hold("p1", hold_type="pinch", facing=None), _hold("p2", hold_type="pinch", facing=None)]
    review = _review()
    rg.correct(review, holds[0], facing="unknown")
    assert _ids(rg.fix_list(holds, review, "pinch_axis")) == ["p2"]


def test_fix_list_direction_leaves_out_facing_unknown():
    holds = [_hold("d1", image="a.jpg"), _hold("d2", image="a.jpg"), _hold("d3", image="a.jpg")]
    review = _review(seen=_ids(holds), flags={h: ["direction"] for h in ("d1", "d2", "d3")},
                     corrections={"d3": {"facing": None}})
    rg.correct(review, holds[0], facing="unknown")
    assert _ids(rg.fix_list(holds, review, "direction")) == ["d2", "d3"]


def test_fix_list_outline_follows_unflag():
    holds, review = _fix_data()
    assert _ids(rg.fix_list(holds, review, "outline")) == ["f5"]
    rg.unflag(review, "f5", "outline")
    assert rg.fix_list(holds, review, "outline") == []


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
    assert s["fix"] == {"type": 3, "direction": 2, "pinch_axis": 1, "outline": 1}   # c1 m1 m2; c3 m2; c4; c1
    assert s["fix"] == {n: len(rg.fix_list(holds, review, n)) for n in rg.FIX_LISTS}


def test_summary_type_flag_rate_leaves_out_confirmed_mis_clicks():
    holds = [
        _hold("a"), _hold("b"), _hold("c", hold_type="crimp"), _hold("d"), _hold("e", hold_type="sloper"),
        _hold("m1", source="maine", hold_type="crimp"), _hold("m2", source="maine"),
    ]
    review = _review(
        seen=["a", "b", "c", "d", "e", "m1", "m2"],
        flags={"a": ["type"], "b": ["type", "outline"], "c": ["type"], "e": ["type"],
               "m1": ["type"], "m2": ["type"]},
        corrections={
            "a": {"type": "jug"},                       # mis-click, confirmed right
            "b": {"type": "crimp"},                     # a real type error
            "e": {"type": "sloper", "facing": "up"},    # mis-click too, with a facing fix
            "m1": {"type": "crimp"},                    # mis-click
            "m2": {"type": "not_a_hold"},               # a real error
        },
    )
    by = {e["source"]: e for e in rg.summary(holds, review)["sources"]}
    # cvat: 4 seen with a type flag (a b c e) less 2 mis-clicks (a e), over 5 seen.
    assert by["cvat"]["type_flag_rate"] == pytest.approx(2 / 5)
    assert by["cvat"]["flags"]["type"] == 4, "flags still counts every flag"
    assert by["cvat"]["flags"]["outline"] == 1
    # maine: 2 flagged less 1 mis-click, over 2 seen.
    assert by["maine"]["type_flag_rate"] == pytest.approx(1 / 2)
    assert by["maine"]["flags"]["type"] == 2


def test_summary_type_flag_rate_uses_type_original():
    # Round 2: records rebuilt with the review applied carry type_original.
    holds = [
        _hold("a", hold_type="crimp", type_original="jug"),       # crimp is the correction: a real error
        _hold("b", hold_type="jug", type_original="jug"),         # mis-click, confirmed jug
        _hold("c", hold_type="not_a_hold", type_original="jug"),  # not a hold: a real error
        _hold("d", hold_type="sloper"),                           # no type_original: its type
        _hold("e", hold_type="sloper"),                           # no type_original, real error
        _hold("f", hold_type="crimp", type_original="crimp"),     # seen, no flag
    ]
    review = _review(
        seen=_ids(holds),
        flags={h: ["type"] for h in "abcde"},
        corrections={"a": {"type": "crimp"}, "b": {"type": "jug"}, "c": {"type": "not_a_hold"},
                     "d": {"type": "sloper"}, "e": {"type": "pocket"}},
    )
    cvat = rg.summary(holds, review)["sources"][0]
    assert cvat["source"] == "cvat"
    # 5 type flags less 2 mis-clicks (b, d), over 6 seen.
    assert cvat["type_flag_rate"] == pytest.approx(3 / 6)
    assert cvat["flags"]["type"] == 5


def test_summary_type_flag_rate_can_be_zero():
    holds = [_hold("a"), _hold("b")]
    review = _review(seen=["a", "b"], flags={"a": ["type"]}, corrections={"a": {"type": "jug"}})
    cvat = rg.summary(holds, review)["sources"][0]
    assert cvat["source"] == "cvat"
    assert cvat["type_flag_rate"] == 0 and cvat["flags"]["type"] == 1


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


# --- reviewer fixes: unflag, bad ids, conflicts, failed writes ---------------------


def test_post_unflag_writes_the_review(server):
    status, _ = _request(server, "POST", "/api/screen",
                         {"ids": ["c2", "c3"], "flags": {"c2": ["type", "outline"], "c3": ["outline"]}})
    assert status == 200
    status, data = _request(server, "POST", "/api/unflag", {"id": "c2", "flag": "outline"})
    assert status == 200
    assert "error" not in _json(data)
    saved = rg.load_review(server["review_path"])
    assert saved["flags"] == {"c2": ["type"], "c3": ["outline"]}
    status, _ = _request(server, "POST", "/api/unflag", {"id": "c3", "flag": "outline"})
    assert status == 200
    assert rg.load_review(server["review_path"])["flags"] == {"c2": ["type"]}
    status, data = _request(server, "GET", "/api/fix?list=outline")
    assert status == 200 and _json(data)["holds"] == []


def test_post_unflag_answers_like_correct(server):
    # "answered like /api/correct (the hold's view)": the same shape of answer.
    _, correct = _request(server, "POST", "/api/correct", {"id": "c2", "type": "crimp"})
    status, unflag = _request(server, "POST", "/api/unflag", {"id": "c2", "flag": "type"})
    assert status == 200
    a, b = _json(correct), _json(unflag)
    assert type(a) is type(b)
    if isinstance(a, dict):
        assert set(a) == set(b)


def test_post_correct_facing_unknown(server):
    status, _ = _request(server, "POST", "/api/screen", {"ids": ["c3"], "flags": {"c3": ["direction", "outline"]}})
    assert status == 200
    status, _ = _request(server, "POST", "/api/correct", {"id": "c3", "facing": "unknown"})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert tuple(rg.current(server["holds"][2], saved)) == ("crimp", None)
    assert saved["corrections"]["c3"] == {"facing": None, "facing_unknown": True}
    # Round 2: the flag stays stored; open_flags closes it, so the direction list is empty.
    assert saved["flags"] == {"c3": ["direction", "outline"]}
    assert hold_dataset.open_flags(saved, "c3") == ["outline"]
    status, data = _request(server, "GET", "/api/fix?list=direction")
    assert status == 200 and _json(data)["holds"] == []
    status, data = _request(server, "GET", "/api/fix?list=outline")
    assert [h["id"] for h in _json(data)["holds"]] == ["c3"]


@pytest.mark.parametrize("path, body", [
    ("/api/unflag", {"id": "c2", "flag": "bogus"}),
    ("/api/unflag", {"id": "not-a-hold-id", "flag": "type"}),
    ("/api/unflag", "{not json"),
    # Ids that aren't strings (a TypeError inside) are a 400 too.
    ("/api/screen", {"ids": [["c2"]], "flags": {}}),
    ("/api/screen", {"ids": [{"id": "c2"}], "flags": {}}),
    ("/api/screen", {"ids": [1, 2], "flags": {}}),
    ("/api/screen", {"ids": None, "flags": {}}),
    ("/api/screen", {"ids": ["c2"], "flags": {"c2": [["type"]]}}),
    ("/api/correct", {"id": ["c2"], "type": "jug"}),
    ("/api/correct", {"id": {"x": 1}, "type": "jug"}),
    ("/api/correct", {"id": 5, "type": "jug"}),
    ("/api/unflag", {"id": ["c2"], "flag": "type"}),
    ("/api/unflag", {"id": None, "flag": "type"}),
])
def test_bad_post_is_400_and_saves_nothing_reviewer_fixes(server, path, body):
    status, data = _request(server, "POST", path, body)
    assert status == 400
    assert "error" in _json(data)
    assert not server["review_path"].exists()
    # The server is still up.
    status, _ = _request(server, "GET", "/api/summary")
    assert status == 200


def _change_on_disk(path, review):
    """Write `review` to `path` as another review page would, with a later mtime."""
    before = path.stat().st_mtime if path.exists() else None
    path.write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
    if before is not None:
        os.utime(path, (before + 100, before + 100))


OTHER_PAGE = {"seen": ["m1"], "flags": {"m1": ["outline"]}, "corrections": {"m1": {"type": "sloper"}},
              "note": "written by another page"}


@pytest.mark.parametrize("path, body", [
    ("/api/screen", {"ids": ["c3"], "flags": {"c3": ["type"]}}),
    ("/api/correct", {"id": "c3", "type": "jug"}),
    ("/api/unflag", {"id": "c2", "flag": "type"}),
])
def test_post_after_the_file_changed_on_disk_is_409(server, path, body):
    status, _ = _request(server, "POST", "/api/screen", {"ids": ["c2"], "flags": {"c2": ["type"]}})
    assert status == 200
    _change_on_disk(server["review_path"], OTHER_PAGE)
    on_disk = server["review_path"].read_bytes()

    status, data = _request(server, "POST", path, body)
    assert status == 409
    assert "error" in _json(data)
    assert server["review_path"].read_bytes() == on_disk, "nothing is saved"


def test_post_after_the_file_appeared_on_disk_is_409(server):
    # The handler started with no review file; another page then wrote one.
    assert not server["review_path"].exists()
    _change_on_disk(server["review_path"], OTHER_PAGE)
    on_disk = server["review_path"].read_bytes()
    status, data = _request(server, "POST", "/api/correct", {"id": "c2", "type": "crimp"})
    assert status == 409 and "error" in _json(data)
    assert server["review_path"].read_bytes() == on_disk


def test_own_writes_are_not_conflicts(server):
    for body in ({"ids": ["c2"], "flags": {"c2": ["type"]}}, {"ids": ["c3"], "flags": {}}):
        status, _ = _request(server, "POST", "/api/screen", body)
        assert status == 200
    status, _ = _request(server, "POST", "/api/correct", {"id": "c2", "type": "crimp"})
    assert status == 200
    status, _ = _request(server, "POST", "/api/unflag", {"id": "c2", "flag": "type"})
    assert status == 200
    saved = rg.load_review(server["review_path"])
    assert sorted(saved["seen"]) == ["c2", "c3"] and saved["flags"] == {}
    assert saved["corrections"] == {"c2": {"type": "crimp"}}


def _failing_write(*args, **kwargs):
    raise OSError("disk full")


def _cvat(env):
    _, data = _request(env, "GET", "/api/summary")
    return next(e for e in _json(data)["sources"] if e["source"] == "cvat")


@pytest.mark.parametrize("path, body", [
    ("/api/screen", {"ids": ["c2", "c3"], "flags": {"c2": ["type"]}}),
    ("/api/correct", {"id": "c2", "type": "pinch"}),
    ("/api/correct", {"id": "c2", "facing": "unknown"}),
])
def test_failed_write_is_500_and_changes_nothing(server, monkeypatch, path, body):
    before_summary = _request(server, "GET", "/api/summary")
    before_screen = _request(server, "GET", "/api/screen?source=cvat&type=jug")
    monkeypatch.setattr(rg, "write_atomic", _failing_write)

    status, data = _request(server, "POST", path, body)
    assert status == 500
    assert "error" in _json(data)
    assert not server["review_path"].exists()
    assert _request(server, "GET", "/api/summary") == before_summary
    assert _request(server, "GET", "/api/screen?source=cvat&type=jug") == before_screen

    # The next successful save doesn't carry the failed change.
    monkeypatch.undo()
    status, _ = _request(server, "POST", "/api/correct", {"id": "m1", "type": "crimp"})
    assert status == 200
    assert rg.load_review(server["review_path"]) == {"seen": [], "flags": {}, "corrections": {"m1": {"type": "crimp"}}}


def test_failed_unflag_write_keeps_the_flag(server, monkeypatch):
    status, _ = _request(server, "POST", "/api/screen", {"ids": ["c2"], "flags": {"c2": ["outline"]}})
    assert status == 200
    saved = server["review_path"].read_bytes()
    monkeypatch.setattr(rg, "write_atomic", _failing_write)
    status, data = _request(server, "POST", "/api/unflag", {"id": "c2", "flag": "outline"})
    assert status == 500 and "error" in _json(data)
    assert server["review_path"].read_bytes() == saved
    assert _cvat(server)["flags"]["outline"] == 1
    status, data = _request(server, "GET", "/api/fix?list=outline")
    assert [h["id"] for h in _json(data)["holds"]] == ["c2"]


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



# --- Round 2: the server's 500 and the mtime taken before the read ------------------


def test_failed_write_any_oserror_is_500(server, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError("review.json is open elsewhere")

    monkeypatch.setattr(rg, "write_atomic", denied)
    status, data = _request(server, "POST", "/api/correct", {"id": "c2", "type": "crimp"})
    assert status == 500 and "error" in _json(data)
    assert not server["review_path"].exists()


def test_first_save_with_no_file_on_disk_is_not_an_error(server):
    # The file's mtime can't be read before the first save (no file): that
    # OSError isn't the save's, so it isn't a 500.
    assert not server["review_path"].exists()
    status, _ = _request(server, "POST", "/api/unflag", {"id": "c2", "flag": "type"})
    assert status == 200
    assert server["review_path"].exists()


def test_change_between_mtime_and_read_is_a_conflict(tmp_path, monkeypatch):
    # Another page writes the file just after this handler reads it. Taking the
    # mtime before the read, the handler's mtime is the old one, so its next
    # POST is refused; taking it after the read would miss the change and
    # overwrite the other page's work.
    holds = [_hold("a"), _hold("b")]
    review_path = tmp_path / "review.json"
    review_path.write_text(json.dumps({"seen": ["a"]}), encoding="utf-8")
    original = rg.load_review
    calls = []

    def load_then_other_page_writes(path):
        review = original(path)
        if not calls:
            _change_on_disk(review_path, OTHER_PAGE)
        calls.append(path)
        return review

    monkeypatch.setattr(rg, "load_review", load_then_other_page_writes)
    handler = rg.make_handler(holds, {}, review_path, _tiles(tmp_path, holds))
    if not calls:
        pytest.skip("make_handler doesn't read through rg.load_review: the read can't be intercepted")
    on_disk = review_path.read_bytes()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        status, data = _request({"port": srv.server_address[1]}, "POST", "/api/screen", {"ids": ["b"], "flags": {}})
        assert status == 409 and "error" in _json(data)
        assert review_path.read_bytes() == on_disk, "the other page's work is kept"
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
