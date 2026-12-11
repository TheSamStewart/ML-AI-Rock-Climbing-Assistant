"""Tests for training/hold_dataset.py (#43 slice 4a, the merged dataset).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4a" and the "slice 3, label mapping" table, without reading the
implementation. Only the pure functions are tested; `main` (the real datasets)
isn't. Expected numbers are worked out by hand in the comments.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from training import hold_dataset

BACKEND_DIR = Path(__file__).resolve().parents[1]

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
    ("patrick", "Foothold"),    # patrick has no foothold class    ("clinbing", "Rail"),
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
