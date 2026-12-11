"""Tests for training/hold_dataset.py (#43 slices 4a and 4b, the merged dataset).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4a" / "slice 4b" and the "slice 3, label mapping" table, without
reading the implementation. The pure functions are tested with made-up data;
the built `datasets/merged/holds.jsonl` is checked by `slow` tests that skip
when it's missing. Expected numbers are worked out by hand in the comments.
"""

import copy
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from training import hold_dataset

BACKEND_DIR = Path(__file__).resolve().parents[1]
MERGED = BACKEND_DIR / "datasets" / "merged" / "holds.jsonl"
DETECTIONS = BACKEND_DIR / "datasets" / "cvat" / "detections.json"
REVIEW = BACKEND_DIR / "datasets" / "review" / "review.json"

# --- map_class: every row of the "slice 3, label mapping" table --------------------

FIVE = ["jug", "crimp", "sloper", "pinch", "pocket"]

MAPPED = [
    # CVAT: Grip-Type values and labels.
    *(("cvat", t.capitalize(), t, "exact") for t in [*FIVE, "jib"]),
    ("cvat", "Edge", "rail", "exact"),     # human 2026-12-11: was flagged
    ("cvat", "Macro", "macro", "exact"),
    ("cvat", "Volume", "volume", "exact"),
    ("cvat", "Unknown", None, "dropped_hold"),
    ("cvat", "start_tag", None, "not_a_hold"),
    ("cvat", "Downclimb", None, "not_a_hold"),
    ("cvat", "Skip", None, "not_a_hold"),
    # university-of-maine/rock-climbing
    *(("maine", t.capitalize(), t, "exact") for t in FIVE),
    ("maine", "Edges", "rail", "flagged"),
    ("maine", "Foothold", None, "dropped_hold"),
    ("maine", "Hand-holds", None, "dropped_hold"),
    # capstone hold-classification (lower-case names in its COCO file)
    *(("capstone", t, t, "exact") for t in FIVE),
    ("capstone", "foot", None, "dropped_hold"),
    # patrick climbingholddetection
    *(("patrick", t.capitalize(), t, "exact") for t in FIVE),
    # personal clinbingholdtype
    *(("clinbing", t.capitalize(), t, "exact") for t in FIVE),
    ("clinbing", "Foothold", None, "dropped_hold"),
    ("clinbing", "Other", None, "dropped_hold"),
]


@pytest.mark.parametrize("source, name, our_type, status", MAPPED)
def test_map_class_follows_the_mapping_table(source, name, our_type, status):
    assert tuple(hold_dataset.map_class(source, name)) == (our_type, status)


@pytest.mark.parametrize("source, name", [
    # Each COCO file's real category 0, then other names: id 0 wins whatever the name.
    ("patrick", "climbing-holds"),
    ("capstone", "climbing-holds-Eg3x"),
    ("maine", "Hand-holds"),
    ("patrick", "Jug"),
    ("maine", "banana"),
])
def test_map_class_coco_category_0_is_never_a_hold(source, name):
    assert tuple(hold_dataset.map_class(source, name, category_id=0)) == (None, "not_a_hold")


@pytest.mark.parametrize("source, name, category_id, expected", [
    ("maine", "Hand-holds", 4, (None, "dropped_hold")),   # Maine's second Hand-holds (id 4)
    ("maine", "Edges", 2, ("rail", "flagged")),
    ("patrick", "Jug", 2, ("jug", "exact")),
    ("capstone", "foot", 2, (None, "dropped_hold")),
])
def test_map_class_other_category_ids_follow_the_name(source, name, category_id, expected):
    assert tuple(hold_dataset.map_class(source, name, category_id=category_id)) == expected


@pytest.mark.parametrize("source, name, expected", [
    ("cvat", "JUG", ("jug", "exact")),
    ("cvat", "edge", ("rail", "exact")),
    ("cvat", "START_TAG", (None, "not_a_hold")),
    ("maine", "hand-holds", (None, "dropped_hold")),
    ("capstone", "Sloper", ("sloper", "exact")),
    ("clinbing", "OTHER", (None, "dropped_hold")),
])
def test_map_class_is_case_insensitive(source, name, expected):
    assert tuple(hold_dataset.map_class(source, name)) == expected


@pytest.mark.parametrize("source, name", [
    ("cvat", "banana"),
    ("cvat", "Hand-holds"),     # a Maine class, not a CVAT one
    ("maine", "Jib"),           # no jib in Maine
    ("maine", "Edge"),          # Maine's is "Edges"
    ("capstone", "Edges"),
    ("patrick", "Foothold"),    # patrick has no foothold class
    ("clinbing", "Rail"),
    ("cvat", "other"),          # `other` is no longer a type
])
def test_map_class_unlisted_name_raises(source, name):
    with pytest.raises(ValueError):
        hold_dataset.map_class(source, name)


# --- coarse_facing ---------------------------------------------------------------


@pytest.mark.parametrize("fine, coarse", [
    ("up-left", "up"), ("up", "up"), ("up-right", "up"),
    ("left", "side"), ("right", "side"),
    ("down-left", "down"), ("down", "down"), ("down-right", "down"),
    ("none", "none"),
    ("vertical", "vertical"), ("horizontal", "horizontal"),   # a pinch axis stays itself
    (None, None), ("north", None), ("", None),
])
def test_coarse_facing(fine, coarse):
    assert hold_dataset.coarse_facing(fine) == coarse


# --- cvat_facing -----------------------------------------------------------------

ORIENTATIONS = {
    "Upward": "up",
    "Side (opens left or right)": "side",
    "Downward (under cling)": "down",
    "Wrapped (Gaston)": "side",
}


@pytest.mark.parametrize("our_type", ["jug", "crimp", "rail", "sloper", "pocket", "jib"])
@pytest.mark.parametrize("orientation, expected", [*ORIENTATIONS.items(), (None, None), ("Sideways", None)])
def test_cvat_facing_maps_orientations_for_directional_types(orientation, expected, our_type):
    assert hold_dataset.cvat_facing(orientation, our_type) == expected


@pytest.mark.parametrize("orientation", [*ORIENTATIONS, None, "Sideways"])
def test_cvat_facing_volume_and_macro_are_none_pinch_is_unknown(orientation):
    assert hold_dataset.cvat_facing(orientation, "volume") == "none"
    assert hold_dataset.cvat_facing(orientation, "macro") == "none"
    assert hold_dataset.cvat_facing(orientation, "pinch") is None


# --- relative_sizes --------------------------------------------------------------


def test_relative_sizes_divides_by_the_median_size():
    # sizes sqrt(w*h): 2x2 -> 2, 2x8 -> 4, 8x8 -> 8; median 4 -> 0.5, 1, 2
    boxes = [[10, 10, 12, 12], [0, 0, 2, 8], [100, 50, 108, 58]]
    assert hold_dataset.relative_sizes(boxes) == pytest.approx([0.5, 1.0, 2.0])


def test_relative_sizes_even_count_uses_the_middle_two():
    # sizes 1, 3, 4, 4 -> median (3 + 4) / 2 = 3.5
    boxes = [[0, 0, 4, 4], [0, 0, 2, 8], [10, 10, 11, 11], [0, 0, 9, 1]]
    assert hold_dataset.relative_sizes(boxes) == pytest.approx([4 / 3.5, 4 / 3.5, 1 / 3.5, 3 / 3.5])


@pytest.mark.parametrize("box", [[5, 5, 25, 15], [0.5, 0.5, 1.5, 3.5]])
def test_relative_sizes_single_box_is_one(box):
    assert hold_dataset.relative_sizes([box]) == pytest.approx([1.0])


@pytest.mark.parametrize("bad", [[10, 10, 10, 20], [10, 10, 20, 10], [20, 10, 10, 20], [10, 20, 20, 10]])
def test_relative_sizes_degenerate_box_raises(bad):
    with pytest.raises(ValueError):
        hold_dataset.relative_sizes([[0, 0, 4, 4], bad])


# --- square_crop_box -------------------------------------------------------------


def _assert_ints(crop):
    assert len(crop) == 4 and all(isinstance(v, int) for v in crop), crop


@pytest.mark.parametrize("pad, expected", [
    # box 40x20 centred on (120, 110): side 40 * (1 + 2 * pad)
    (0.15, [94, 84, 146, 136]),   # side 52
    (0.0, [100, 90, 140, 130]),   # side 40
    (0.5, [80, 70, 160, 150]),    # side 80
])
def test_square_crop_box_is_a_padded_square_centred_on_the_box(pad, expected):
    crop = hold_dataset.square_crop_box([100, 100, 140, 120], 1000, 1000, pad=pad)
    _assert_ints(crop)
    assert list(crop) == expected


def test_square_crop_box_default_pad_is_0_15():
    assert list(hold_dataset.square_crop_box([100, 100, 140, 120], 1000, 1000)) == [94, 84, 146, 136]


@pytest.mark.parametrize("box, expected", [
    # 20x10 box, side 26. Centred it would be [-3, -8, 23, 18]: shifted right and down.
    ([0, 0, 20, 10], [0, 0, 26, 26]),
    # Centred [977, 982, 1003, 1008]: shifted left and up, keeping side 26.
    ([980, 990, 1000, 1000], [974, 974, 1000, 1000]),
])
def test_square_crop_box_is_shifted_inside_the_image_where_it_fits(box, expected):
    crop = hold_dataset.square_crop_box(box, 1000, 1000)
    _assert_ints(crop)
    assert list(crop) == expected


@pytest.mark.parametrize("box, width, height, expected", [
    # 80x40 box, side 104: larger than a 100x60 image both ways.
    ([10, 10, 90, 50], 100, 60, [0, 0, 100, 60]),
    # 200 wide: x fits ([38, 142]); y doesn't (104 > 60), so it's clipped to 0..60.
    ([50, 10, 130, 50], 200, 60, [38, 0, 142, 60]),
])
def test_square_crop_box_is_clipped_where_it_does_not_fit(box, width, height, expected):
    crop = hold_dataset.square_crop_box(box, width, height)
    _assert_ints(crop)
    assert list(crop) == expected


# --- roboflow_stem ---------------------------------------------------------------


@pytest.mark.parametrize("filename, stem", [
    ("IMG_12_jpg.rf.abc.jpg", "IMG_12_jpg"),
    ("climbing-detection-bj3mn-gwhka_123_jpg.rf.0a1b2c3d4e5f6a7b8c9d.jpg", "climbing-detection-bj3mn-gwhka_123_jpg"),
    ("training_3.jpg", "training_3"),
    ("IMG_1.jpeg", "IMG_1"),
])
def test_roboflow_stem(filename, stem):
    assert hold_dataset.roboflow_stem(filename) == stem


def test_roboflow_stem_rotated_copies_share_a_stem():
    copies = ["wall_7_jpg.rf.1111aaaa.jpg", "wall_7_jpg.rf.2222bbbb.jpg", "wall_7_jpg.rf.3333cccc.jpg"]
    assert {hold_dataset.roboflow_stem(f) for f in copies} == {"wall_7_jpg"}


# --- group_folds -----------------------------------------------------------------

GROUPS = ["a", "a", "b", "c", "c", "c", "d", "e", "f", "f", "g"]


@pytest.mark.parametrize("k", [2, 3, 5, 7])
def test_group_folds_keeps_groups_together_and_uses_every_fold(k):
    folds = hold_dataset.group_folds(GROUPS, k)

    assert len(folds) == len(GROUPS)
    assert all(isinstance(f, int) and 0 <= f < k for f in folds)
    by_group = {}
    for g, f in zip(GROUPS, folds):
        by_group.setdefault(g, set()).add(f)
    assert all(len(fs) == 1 for fs in by_group.values()), by_group
    assert set(folds) == set(range(k)), "7 groups, so every fold is used"


def test_group_folds_fewer_groups_than_folds_stay_in_range():
    folds = hold_dataset.group_folds(["x", "y", "x"], 5)
    assert folds[0] == folds[2]
    assert all(0 <= f < 5 for f in folds)


_FOLDS_PROBE = r"""
import json, sys
from training import hold_dataset
print("FOLDS " + json.dumps(hold_dataset.group_folds(json.loads(sys.argv[1]), 3)))
"""


def test_group_folds_is_deterministic_across_runs():
    # Child processes with different hash seeds: a fold from Python's
    # randomised str hash would differ between runs.
    runs = []
    for seed in ("1", "2"):
        proc = subprocess.run(
            [sys.executable, "-c", _FOLDS_PROBE, json.dumps(GROUPS)], cwd=BACKEND_DIR,
            env={**os.environ, "PYTHONHASHSEED": seed}, capture_output=True, text=True, timeout=120,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        [line] = [ln for ln in proc.stdout.splitlines() if ln.startswith("FOLDS ")]
        runs.append(json.loads(line[len("FOLDS "):]))
    assert runs[0] == runs[1] == list(hold_dataset.group_folds(GROUPS, 3))


# === Slice 4b ====================================================================
# No 4a assertion above is superseded: the 4a tests only covered the pure
# functions, and 4b changes none of them. The record-level 4b changes (ids,
# occluded, flags, reviewed, CVAT detector_class) are checked on the built
# dataset at the end of this file.

# --- box_key ---------------------------------------------------------------------


@pytest.mark.parametrize("image, box, key", [
    ("cvat/a.jpg", [1, 2.5, 30, 40], "cvat/a.jpg#1.0,2.5,30.0,40.0"),     # the contract's example
    ("datasets/x/IMG_1.jpg", [12.34, 0.06, 100.0, 7], "datasets/x/IMG_1.jpg#12.3,0.1,100.0,7.0"),
    ("p.jpg", (0.0, 0.0, 3.0, 4.0), "p.jpg#0.0,0.0,3.0,4.0"),
    ("p.jpg", np.array([5.0, 6.0, 7.0, 8.0]), "p.jpg#5.0,6.0,7.0,8.0"),
])
def test_box_key_is_image_and_box_with_one_decimal(image, box, key):
    assert hold_dataset.box_key(image, box) == key


def test_box_key_differs_only_with_the_box_or_image():
    a = hold_dataset.box_key("a.jpg", [1, 2, 3, 4])
    assert a == hold_dataset.box_key("a.jpg", [1.0, 2.0, 3.0, 4.0])
    assert a != hold_dataset.box_key("a.jpg", [1, 2, 3, 5])
    assert a != hold_dataset.box_key("b.jpg", [1, 2, 3, 4])


# --- square_crop -----------------------------------------------------------------

RED, BLUE, GREEN, WHITE = (220, 20, 20), (20, 20, 220), (20, 200, 20), (255, 255, 255)


def _close(pixel, colour, tol=3):
    return all(abs(int(p) - c) <= tol for p, c in zip(pixel[:3], colour))


def test_fill_is_imagenet_mean_colour():
    assert tuple(hold_dataset.FILL) == (124, 116, 104)


def test_square_crop_unclipped_is_the_square_crop_box_region():
    # 400x400 in quadrants; box [150,150,250,250] -> square_crop_box [135,135,265,265],
    # centred on (200, 200), so each quadrant fills a quarter of the output.
    im = Image.new("RGB", (400, 400))
    for colour, xy in [(RED, (0, 0)), (BLUE, (200, 0)), (GREEN, (0, 200)), (WHITE, (200, 200))]:
        im.paste(colour, (*xy, xy[0] + 200, xy[1] + 200))
    crop = hold_dataset.square_crop(im, [150, 150, 250, 250], 64)
    assert crop.size == (64, 64)
    px = crop.convert("RGB").load()
    assert _close(px[16, 16], RED) and _close(px[48, 16], BLUE)
    assert _close(px[16, 48], GREEN) and _close(px[48, 48], WHITE)
    assert _close(px[0, 0], RED) and _close(px[63, 63], WHITE), "no fill when the square fits"


@pytest.mark.parametrize("size", [100, 50])
def test_square_crop_clipped_both_ways_is_padded_with_fill_not_stretched(size):
    # 100x60 photo, box [10,10,90,50]: square_crop_box is [0,0,100,60] (clipped).
    # The 100x60 region keeps its aspect: ~60% of the side is photo, the rest
    # FILL above and below.
    im = Image.new("RGB", (100, 60), GREEN)
    crop = hold_dataset.square_crop(im, [10, 10, 90, 50], size)
    assert crop.size == (size, size)
    px = crop.convert("RGB").load()
    mid = size // 2
    assert _close(px[mid, mid], GREEN)
    assert _close(px[mid, size * 3 // 100], hold_dataset.FILL)
    assert _close(px[mid, size - 1 - size * 3 // 100], hold_dataset.FILL)
    green_rows = sum(_close(px[mid, y], GREEN, tol=10) for y in range(size))
    # 60/100 of the side (60/104 if the square keeps its full 104 px side).
    assert 0.55 * size <= green_rows <= 0.62 * size, green_rows


def test_square_crop_clipped_one_way_keeps_the_hold_centred_across():
    # 200x60 photo, left half red, right half blue. Box [50,10,130,50]:
    # square_crop_box [38,0,142,60], 104x60. At size 52 (scale 0.5): photo rows
    # ~11..41, FILL above and below; the red/blue edge (x=100) lands at x=31.
    im = Image.new("RGB", (200, 60), RED)
    im.paste(BLUE, (100, 0, 200, 60))
    crop = hold_dataset.square_crop(im, [50, 10, 130, 50], 52)
    assert crop.size == (52, 52)
    px = crop.convert("RGB").load()
    assert _close(px[10, 26], RED) and _close(px[45, 26], BLUE)
    assert _close(px[26, 3], hold_dataset.FILL) and _close(px[26, 48], hold_dataset.FILL)
    red_rows = sum(_close(px[10, y], RED, tol=10) for y in range(52))
    assert 28 <= red_rows <= 32, red_rows


def test_square_crop_default_pad_matches_square_crop_box():
    # A box whose padded square fits: the output is exactly the square_crop_box
    # region (here one solid block inside a different background).
    im = Image.new("RGB", (300, 300), WHITE)
    x0, y0, x1, y1 = hold_dataset.square_crop_box([100, 100, 140, 120], 300, 300)
    im.paste(RED, (x0, y0, x1, y1))
    crop = hold_dataset.square_crop(im, [100, 100, 140, 120], 32).convert("RGB").load()
    assert all(_close(crop[x, y], RED, tol=10) for x in (1, 16, 30) for y in (1, 16, 30))


# --- match_detector_classes -------------------------------------------------------

BOX = [0, 0, 10, 10]   # area 100


@pytest.mark.parametrize("dets, classes, expected", [
    # IoU 0.8 (HOLD) beats 0.6 (VOLUME), and the other way round.
    ([[0, 0, 10, 8], [0, 0, 10, 6]], ["HOLD", "VOLUME"], "HOLD"),
    ([[0, 0, 10, 8], [0, 0, 10, 6]], ["VOLUME", "HOLD"], "VOLUME"),
    ([[0, 0, 10, 6], [0, 0, 10, 8]], ["HOLD", "VOLUME"], "VOLUME"),
    ([[0, 0, 10, 4]], ["VOLUME"], "HOLD"),                  # best IoU 0.4 < 0.5
    ([[0, 0, 10, 5]], ["VOLUME"], "VOLUME"),                # IoU exactly 0.5 is not below
    ([[0, 0, 20, 10]], ["VOLUME"], "VOLUME"),               # detection bigger: 100 / 200 = 0.5
    ([[50, 50, 60, 60]], ["VOLUME"], "HOLD"),               # no overlap
    ([], [], "HOLD"),                                       # no detections
])
def test_match_detector_classes_takes_the_best_iou_detection(dets, classes, expected):
    assert hold_dataset.match_detector_classes([BOX], dets, classes) == [expected]


def test_match_detector_classes_min_iou_is_a_parameter():
    assert hold_dataset.match_detector_classes([BOX], [[0, 0, 10, 4]], ["VOLUME"], min_iou=0.3) == ["VOLUME"]
    assert hold_dataset.match_detector_classes([BOX], [[0, 0, 10, 8]], ["VOLUME"], min_iou=0.9) == ["HOLD"]


def test_match_detector_classes_per_box_in_order():
    boxes = [[0, 0, 10, 10], [100, 100, 120, 120], [500, 500, 510, 510]]
    dets = [[101, 101, 120, 120], [0, 0, 10, 9]]   # IoU 361/400 and 0.9
    assert hold_dataset.match_detector_classes(boxes, dets, ["VOLUME", "HOLD"]) == ["HOLD", "VOLUME", "HOLD"]


def test_match_detector_classes_empty_boxes():
    assert hold_dataset.match_detector_classes([], [[0, 0, 1, 1]], ["VOLUME"]) == []
    assert hold_dataset.match_detector_classes([], [], []) == []


# --- duplicate_groups ------------------------------------------------------------


def _unit(i, j=None, c=1.0):
    """A unit 1024-vector: c on axis i, sqrt(1 - c²) on axis j."""
    v = np.zeros(1024)
    v[i] = c
    if j is not None:
        v[j] = math.sqrt(1 - c * c)
    return v


def test_duplicate_correlation_is_0_97():
    assert hold_dataset.DUPLICATE_CORRELATION == 0.97


def test_duplicate_groups_any_photo_marks_the_whole_group():
    kept = np.stack([_unit(0), _unit(1)])
    groups = ["g1", "g1", "g2", "g3", "g4", "g5"]
    thumbs = np.stack([
        _unit(5),               # g1: unrelated photo...
        _unit(0, 6, 0.98),      # ...and one at 0.98 with kept[0] -> all of g1
        _unit(1, 7, 0.96),      # g2: 0.96, kept
        _unit(1, 8, 0.97),      # g3: exactly 0.97 -> left out ("or more")
        _unit(0, 9, -0.99),     # g4: anti-correlated, kept
        _unit(10),              # g5: unrelated
    ])
    assert hold_dataset.duplicate_groups(groups, thumbs, kept) == {"g1", "g3"}


def test_duplicate_groups_empty_kept_is_empty():
    thumbs = np.stack([_unit(0), _unit(1)])
    assert hold_dataset.duplicate_groups(["a", "b"], thumbs, np.zeros((0, 1024))) == set()


# --- open_flags ------------------------------------------------------------------


@pytest.mark.parametrize("flags, correction, expected", [
    (None, None, []),
    (["type", "direction", "outline"], None, ["type", "direction", "outline"]),
    (["outline", "type"], None, ["outline", "type"]),                     # stored order
    (["type", "direction", "outline"], {"type": "crimp"}, ["direction", "outline"]),
    (["type", "direction", "outline"], {"type": "not_a_hold"}, ["direction", "outline"]),
    (["type", "direction", "outline"], {"facing": "up"}, ["type", "outline"]),
    (["type", "direction"], {"facing": None}, ["type", "direction"]),     # unknown doesn't close it
    (["direction", "type"], {"type": "pinch", "facing": "vertical"}, []),
    (["outline"], {"type": "jug", "facing": "down"}, ["outline"]),       # never closed here
])
def test_open_flags(flags, correction, expected):
    review = {"seen": ["h1"], "flags": {}, "corrections": {}}
    if flags is not None:
        review["flags"]["h1"] = flags
    if correction is not None:
        review["corrections"]["h1"] = correction
    assert hold_dataset.open_flags(review, "h1") == expected


def test_open_flags_review_with_missing_keys():
    assert hold_dataset.open_flags({}, "h1") == []
    assert hold_dataset.open_flags({"flags": {"h1": ["type"]}}, "h1") == ["type"]


# --- apply_review ----------------------------------------------------------------


def _record(rid, **kw):
    r = {
        "id": rid, "source": "cvat", "image": "datasets/cvat/images/a.jpg", "box": [0, 0, 10, 10],
        "group": "a.jpg", "licence": "own", "type": "jug", "type2": "crimp", "facing": None,
        "facing_coarse": "up", "facing_ok": False, "label_source": "mapped", "detector_class": "HOLD",
        "occluded": False, "rel_size": 1.0,
    }
    r.update(kw)
    return r


RECORDS = [
    _record("a"),
    _record("b"),
    _record("c"),
    _record("d"),
    _record("e", source="maine", label_source="flagged", type="rail", facing_coarse=None, occluded=None),
    _record("f"),
    _record("g"),
]

REVIEW_ALL = {
    "seen": ["a", "b", "c", "g"],
    "flags": {"b": ["type", "outline"], "c": ["direction"], "d": ["type"]},
    "corrections": {
        "c": {"facing": "down"},
        "d": {"type": "sloper"},
        "e": {"type": "pinch", "facing": None},
        "f": {"type": "not_a_hold"},
    },
}


def _by_id(records):
    return {r["id"]: r for r in records}


def test_apply_review_corrections_flags_and_reviewed():
    out = hold_dataset.apply_review(RECORDS, REVIEW_ALL)
    assert [r["id"] for r in out] == ["a", "b", "c", "d", "e", "g"], "f is not_a_hold: removed"
    got = _by_id(out)

    # a: seen, nothing else.
    assert got["a"] == {**RECORDS[0], "flags": [], "reviewed": True}
    # b: seen with open flags; label unchanged.
    assert got["b"] == {**RECORDS[1], "flags": ["type", "outline"], "reviewed": True}
    # c: facing corrected -> facing_coarse replaced, facing_ok true, direction flag closed.
    assert got["c"]["facing_coarse"] == "down" and got["c"]["facing_ok"] is True
    assert got["c"]["type"] == "jug" and got["c"]["type2"] == "crimp" and got["c"]["label_source"] == "mapped"
    assert got["c"]["flags"] == [] and got["c"]["reviewed"] is True
    # d: not seen, but a correction makes it reviewed; type flag closed.
    assert got["d"]["type"] == "sloper" and got["d"]["type2"] is None and got["d"]["label_source"] == "human"
    assert got["d"]["facing_coarse"] == "up" and got["d"]["facing_ok"] is False, "no facing correction"
    assert got["d"]["flags"] == [] and got["d"]["reviewed"] is True
    # e: type and an unknown (null) facing.
    assert got["e"]["type"] == "pinch" and got["e"]["type2"] is None and got["e"]["label_source"] == "human"
    assert got["e"]["facing_coarse"] is None and got["e"]["facing_ok"] is True
    assert got["e"]["reviewed"] is True and got["e"]["flags"] == []
    # g: seen only.
    assert got["g"]["reviewed"] is True and got["g"]["flags"] == []


def test_apply_review_other_fields_untouched_by_corrections():
    got = _by_id(hold_dataset.apply_review(RECORDS, REVIEW_ALL))
    changed = {"type", "type2", "label_source", "facing_coarse", "facing_ok", "flags", "reviewed"}
    for rid in "cde":
        original = next(r for r in RECORDS if r["id"] == rid)
        for key in original.keys() - changed:
            if key == "facing":
                continue   # the contract doesn't say whether the fine facing changes
            assert got[rid][key] == original[key], (rid, key)


def test_apply_review_does_not_modify_its_input():
    records = copy.deepcopy(RECORDS)
    review = copy.deepcopy(REVIEW_ALL)
    hold_dataset.apply_review(records, review)
    assert records == RECORDS and review == REVIEW_ALL


@pytest.mark.parametrize("review", [{}, {"seen": []}, {"seen": [], "flags": {}, "corrections": {}}])
def test_apply_review_with_no_entries_only_adds_flags_and_reviewed(review):
    out = hold_dataset.apply_review(RECORDS, review)
    assert out == [{**r, "flags": [], "reviewed": False} for r in RECORDS]


def test_apply_review_flag_without_seen_is_not_reviewed():
    out = _by_id(hold_dataset.apply_review(RECORDS, {"flags": {"a": ["direction"]}}))
    assert out["a"]["flags"] == ["direction"] and out["a"]["reviewed"] is False


# --- The built dataset (slow: needs datasets/merged/holds.jsonl) -----------------

FIELDS_4B = {
    "id", "source", "image", "box", "group", "licence", "type", "type2", "facing", "facing_coarse",
    "facing_ok", "label_source", "detector_class", "rel_size", "occluded", "flags", "reviewed",
}


@pytest.fixture(scope="module")
def merged():
    if not MERGED.exists():
        pytest.skip("datasets/merged/holds.jsonl not built")
    with MERGED.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.mark.slow
def test_merged_records_have_the_4b_fields(merged):
    for r in merged:
        assert set(r) == FIELDS_4B, (r["id"], set(r) ^ FIELDS_4B)
        assert isinstance(r["flags"], list) and isinstance(r["reviewed"], bool)


@pytest.mark.slow
def test_merged_ids_are_unique_and_name_the_crop(merged):
    ids = [r["id"] for r in merged]
    assert len(ids) == len(set(ids))
    for r in merged:
        if r["source"] == "field":
            image, _, det = r["id"].rpartition("#")
            assert image == r["image"] and det.isdigit(), r["id"]
        else:
            assert r["id"] == hold_dataset.box_key(r["image"], r["box"]), r["id"]


@pytest.mark.slow
def test_merged_one_hold_per_box_per_photo(merged):
    # CVAT and public outlines only: field records are keyed by detection id,
    # and the detector can give one box as both a HOLD and a VOLUME.
    keys = [hold_dataset.box_key(r["image"], r["box"]) for r in merged if r["source"] != "field"]
    assert len(keys) == len(set(keys))


@pytest.mark.slow
def test_merged_occluded_is_a_bool_for_cvat_only(merged):
    for r in merged:
        if r["source"] == "cvat":
            assert isinstance(r["occluded"], bool), r["id"]
        else:
            assert r["occluded"] is None, r["id"]
    assert any(r["occluded"] for r in merged if r["source"] == "cvat"), "expected some occluded CVAT holds"


@pytest.mark.slow
def test_merged_flags_and_reviewed_without_a_review_file(merged):
    if REVIEW.exists():
        pytest.skip("datasets/review/review.json exists; holds are reviewed")
    assert all(r["flags"] == [] and r["reviewed"] is False for r in merged)


@pytest.mark.slow
def test_merged_cvat_detector_class_comes_from_detections(merged):
    if not DETECTIONS.exists():
        pytest.skip("datasets/cvat/detections.json missing")
    detections = json.loads(DETECTIONS.read_text(encoding="utf-8"))
    by_image = {}
    for r in merged:
        if r["source"] == "cvat":
            by_image.setdefault(r["image"], []).append(r)
    assert by_image
    for image, records in by_image.items():
        dets = detections[Path(image).name]
        expected = hold_dataset.match_detector_classes(
            [r["box"] for r in records], [d["box"] for d in dets], [d["class"] for d in dets],
        )
        assert [r["detector_class"] for r in records] == expected, image
