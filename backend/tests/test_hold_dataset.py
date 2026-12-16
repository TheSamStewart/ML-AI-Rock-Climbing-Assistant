"""Tests for training/hold_dataset.py (#43 slices 4a and 4b, the merged dataset).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4a" / "slice 4b" / "slice 4b, reviewer fixes" / "... round 2"
(the newest wins)
and the "slice 3, label mapping" table, without reading the implementation.
The pure functions are tested with made-up data; the built
`datasets/merged/holds.jsonl` is checked by `slow` tests that skip when it's
missing. Expected numbers are worked out by hand in the comments.
"""

import copy
import hashlib
import inspect
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from training import hold_dataset
from wall_analysis.hold_type_defs import HOLD_TYPES, PINCH_AXES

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
    # Reviewer fixes: scaled by size / 104 (the full square's side), so the
    # photo is 60/104 of the side tall and 100/104 wide.
    assert abs(green_rows - 60 / 104 * size) <= 2, green_rows
    green_cols = sum(_close(px[x, mid], GREEN, tol=10) for x in range(size))
    assert abs(green_cols - 100 / 104 * size) <= 2, green_cols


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


# --- Reviewer fixes: constants, fit_square ------------------------------------------


def test_reviewer_fix_constants():
    assert hold_dataset.CROP_PAD == 0.15
    assert hold_dataset.FLAGS == ("type", "direction", "outline")
    # Round 2: COARSE lives here and FACINGS is renamed CORRECTION_FACINGS.
    assert hold_dataset.COARSE == ("up", "side", "down", "none")
    assert hold_dataset.CORRECTION_FACINGS == ("up", "side", "down", "none", "vertical", "horizontal")


def test_correction_facings_are_coarse_then_pinch_axes():
    assert hold_dataset.CORRECTION_FACINGS == (*hold_dataset.COARSE, *PINCH_AXES)
    # The coarse list isn't hold_type_defs.FACINGS (8 directions and none) under the same name.
    assert getattr(hold_dataset, "FACINGS", None) != hold_dataset.CORRECTION_FACINGS


@pytest.mark.parametrize("name", ["square_crop_box", "square_crop", "fit_square"])
def test_default_pad_is_crop_pad(name):
    pad = inspect.signature(getattr(hold_dataset, name)).parameters["pad"]
    assert pad.default == hold_dataset.CROP_PAD


def _runs(values):
    """Length of the run of True values, and how many runs there are."""
    values = list(values)
    runs = sum(1 for i, v in enumerate(values) if v and (i == 0 or not values[i - 1]))
    return sum(values), runs


def test_fit_square_contract_example():
    # 100x60 photo, box [0,0,100,60]: side 100 * 1.3 = 130, so at size 130 the
    # scale is 1: the photo is 100x60 px in the middle (x 15..114, y 35..94).
    im = Image.new("RGB", (100, 60), GREEN)
    out = hold_dataset.fit_square(im, [0, 0, 100, 60], 130)
    assert out.size == (130, 130) and out.mode == "RGB"
    px = out.load()
    assert _runs(_close(px[x, 65], GREEN) for x in range(130)) == (100, 1)
    assert _runs(_close(px[65, y], GREEN) for y in range(130)) == (60, 1)
    assert _close(px[15, 35], GREEN) and _close(px[114, 94], GREEN)
    for x, y in [(14, 65), (115, 65), (65, 34), (65, 95), (0, 0), (129, 129)]:
        assert _close(px[x, y], hold_dataset.FILL, tol=1), (x, y)


def test_square_crop_contract_example():
    im = Image.new("RGB", (100, 60), GREEN)
    out = hold_dataset.square_crop(im, [0, 0, 100, 60], 130)
    px = out.convert("RGB").load()
    assert _runs(_close(px[x, 65], GREEN) for x in range(130)) == (100, 1)
    assert _runs(_close(px[65, y], GREEN) for y in range(130)) == (60, 1)


def _red_extent(im, background, size):
    """Width and height of the red hold through the middle, in pixels, counting
    a resampled edge pixel by how red it is (green channel: 20 red, background's)."""
    g = np.asarray(im.convert("RGB"), dtype=float)[:, :, 1]
    cover = np.clip((background[1] - g) / (background[1] - RED[1]), 0, 1)
    mid = size // 2
    return cover[mid, :].sum(), cover[:, mid].sum()


@pytest.mark.parametrize("size", [130, 65, 52])
def test_fit_square_hold_scale_is_the_same_with_or_without_margin(size):
    # The same 100x60 hold: once filling its photo, once with margin all round.
    filled = Image.new("RGB", (100, 60), RED)
    framed = Image.new("RGB", (400, 400), WHITE)
    framed.paste(RED, (150, 170, 250, 230))
    wa, ha = _red_extent(hold_dataset.square_crop(filled, [0, 0, 100, 60], size), hold_dataset.FILL, size)
    wb, hb = _red_extent(hold_dataset.square_crop(framed, [150, 170, 250, 230], size), WHITE, size)
    # scale size / 130: the hold is 100 * size / 130 by 60 * size / 130 in both.
    assert abs(wa - wb) <= 1 and abs(ha - hb) <= 1, (wa, wb, ha, hb)
    assert abs(wa - 100 * size / 130) <= 1 and abs(ha - 60 * size / 130) <= 1, (wa, ha)


def test_fit_square_is_not_enlarged_to_fill():
    # A small clipped crop of a big box: scale 64 / 1300, not 64 / 200.
    crop = Image.new("RGB", (200, 100), BLUE)
    out = hold_dataset.fit_square(crop, [0, 0, 1000, 500], 64, pad=0.15)
    px = out.load()
    w, _ = _runs(_close(px[x, 32], BLUE, tol=10) for x in range(64))
    h, _ = _runs(_close(px[32, y], BLUE, tol=10) for y in range(64))
    assert abs(w - 200 * 64 / 1300) <= 1.5 and abs(h - 100 * 64 / 1300) <= 1.5, (w, h)


def test_fit_square_pad_sets_the_side():
    # pad 0: side = max(w, h) = 100, so at size 100 the 100x60 crop is unscaled.
    crop = Image.new("RGB", (100, 60), GREEN)
    out = hold_dataset.fit_square(crop, [0, 0, 100, 60], 100, pad=0.0)
    px = out.load()
    assert _runs(_close(px[x, 50], GREEN) for x in range(100)) == (100, 1)
    assert _runs(_close(px[50, y], GREEN) for y in range(100)) == (60, 1)


def test_fit_square_side_is_at_least_one_pixel():
    # 1x200 crop at scale 50 / 1000: 0.05 px wide -> 1 px; 10 px tall.
    crop = Image.new("RGB", (1, 200), RED)
    out = hold_dataset.fit_square(crop, [0, 0, 1000, 200], 50, pad=0.0)
    assert out.size == (50, 50)
    arr = np.asarray(out.convert("RGB"), dtype=int)
    red = (np.abs(arr - np.array(RED)) <= 10).all(axis=2)
    cols = np.flatnonzero(red.any(axis=0))
    rows = np.flatnonzero(red.any(axis=1))
    assert len(cols) == 1 and abs(len(rows) - 10) <= 1, (cols, rows)
    assert 23 <= cols[0] <= 26 and abs(rows.mean() - 24.5) <= 1.5


def test_fit_square_tiny_crop_is_one_pixel():
    crop = Image.new("RGB", (2, 2), RED)
    out = hold_dataset.fit_square(crop, [0, 0, 1000, 1000], 10, pad=0.0)
    arr = np.asarray(out.convert("RGB"), dtype=int)
    red = (np.abs(arr - np.array(RED)) <= 10).all(axis=2)
    assert red.sum() == 1
    assert (np.abs(arr[~red] - np.array(hold_dataset.FILL)) <= 1).all()


def test_fit_square_sides_are_capped_at_size():
    # Scale 50 / 100 = 0.5: a 300x300 crop would be 150x150 -> capped to 50x50.
    out = hold_dataset.fit_square(Image.new("RGB", (300, 300), BLUE), [0, 0, 100, 100], 50, pad=0.0)
    assert out.size == (50, 50)
    arr = np.asarray(out.convert("RGB"), dtype=int)
    assert (np.abs(arr - np.array(BLUE)) <= 10).all()


def test_fit_square_each_side_is_capped_on_its_own():
    # 300x30 at scale 0.5 -> 150x15: width capped at 50, height stays 15.
    out = hold_dataset.fit_square(Image.new("RGB", (300, 30), BLUE), [0, 0, 100, 100], 50, pad=0.0)
    px = out.convert("RGB").load()
    assert _runs(_close(px[x, 25], BLUE, tol=10) for x in range(50)) == (50, 1)
    h, runs = _runs(_close(px[25, y], BLUE, tol=10) for y in range(50))
    assert runs == 1 and abs(h - 15) <= 1, h


# Round 2: a crop side within 1 px of the full square's side is scaled to exactly
# `size`, so an unclipped crop has no FILL strip from rounding.


def _not_fill(arr):
    return (np.abs(arr.astype(int) - np.array(hold_dataset.FILL)) > 8).any(axis=-1)


@pytest.mark.parametrize("size", [224, 192])
def test_square_crop_unclipped_has_no_fill_strip(size):
    # Random float boxes well inside a 4000x3000 red photo: every padded square
    # fits, so no output column or row may be FILL.
    # Half the boxes are on a half-pixel grid, as outlines often are.
    im = Image.new("RGB", (4000, 3000), RED)
    rng = np.random.default_rng(size)
    for i in range(300):
        w, h = rng.uniform(5, 400, size=2)
        cx, cy = rng.uniform(400, 3600), rng.uniform(400, 2600)
        if i % 2:
            w, h, cx, cy = (round(v * 2) / 2 for v in (w, h, cx, cy))
        box = [float(cx - w / 2), float(cy - h / 2), float(cx + w / 2), float(cy + h / 2)]
        arr = np.asarray(hold_dataset.square_crop(im, box, size).convert("RGB"))
        assert arr.shape == (size, size, 3)
        ok = _not_fill(arr)
        assert ok[:, 0].all() and ok[:, -1].all() and ok[0, :].all() and ok[-1, :].all(), box
        assert ok.all(), box


@pytest.mark.parametrize("box_side, crop_w, crop_h", [
    (100, 130, 130),                                        # side 130
    (99.5, 129, 130), (99.5, 130, 129), (99.5, 129, 129),   # side 129.35
    (100.5, 130, 131), (100.5, 131, 130), (100.5, 130, 130),  # side 130.65
])
@pytest.mark.parametrize("size", [224, 130, 64])
def test_fit_square_side_within_1_px_fills_the_output(box_side, crop_w, crop_h, size):
    # pad 0.15: full side box_side * 1.3. Crop sides under 1 px off are rounding.
    out = hold_dataset.fit_square(Image.new("RGB", (crop_w, crop_h), BLUE), [0, 0, box_side, box_side], size)
    arr = np.asarray(out.convert("RGB"))
    assert out.size == (size, size)
    assert (np.abs(arr.astype(int) - np.array(BLUE)) <= 10).all()


@pytest.mark.parametrize("size", [224, 192, 130])
def test_fit_square_side_exactly_1_px_short_fills_the_output(size):
    # Side 130.0 (box 100, pad 0.15), crop 129: 1 px off is "within 1 px".
    out = hold_dataset.fit_square(Image.new("RGB", (129, 129), BLUE), [0, 0, 100, 100], size)
    assert (np.abs(np.asarray(out.convert("RGB")).astype(int) - np.array(BLUE)) <= 10).all()


@pytest.mark.parametrize("size", [224, 192])
def test_square_crop_unclipped_1_px_short_crop_has_no_fill_strip(size):
    # A real case: box 25.5x50 on half pixels, side 65.0, well inside the photo.
    # Its square_crop_box is 1 px short of 65 on one side by rounding; the crop
    # is unclipped, so the output must have no FILL strip.
    im = Image.new("RGB", (4000, 3000), RED)
    box = [2339.25, 1153.5, 2364.75, 1203.5]
    x0, y0, x1, y1 = hold_dataset.square_crop_box(box, 4000, 3000)
    assert 0 < x0 and x1 < 4000 and 0 < y0 and y1 < 3000, "unclipped"
    assert _not_fill(np.asarray(hold_dataset.square_crop(im, box, size).convert("RGB"))).all()


def test_fit_square_side_within_1_px_only_on_that_side():
    # 130x60 crop of a 100x100 box (side 130), at size 260: width fills all 260,
    # height is as before, 60 * 260 / 130 = 120, FILL above and below.
    out = hold_dataset.fit_square(Image.new("RGB", (130, 60), BLUE), [0, 0, 100, 100], 260)
    px = out.convert("RGB").load()
    assert _runs(_close(px[x, 130], BLUE, tol=10) for x in range(260)) == (260, 1)
    h, runs = _runs(_close(px[130, y], BLUE, tol=10) for y in range(260))
    assert runs == 1 and abs(h - 120) <= 1, h
    assert _close(px[130, 0], hold_dataset.FILL, tol=1) and _close(px[130, 259], hold_dataset.FILL, tol=1)


def test_fit_square_side_2_px_short_is_scaled_as_before():
    # pad 0, box 130x130: side exactly 130. Crop 128 at size 130: scale 1, so
    # 128 px with a 1 px FILL strip each side (not stretched to fill).
    out = hold_dataset.fit_square(Image.new("RGB", (128, 128), BLUE), [0, 0, 130, 130], 130, pad=0.0)
    px = out.convert("RGB").load()
    w, runs = _runs(_close(px[x, 65], BLUE, tol=10) for x in range(130))
    assert runs == 1 and w == 128, w
    assert _close(px[0, 65], hold_dataset.FILL, tol=1) and _close(px[129, 65], hold_dataset.FILL, tol=1)


@pytest.mark.parametrize("box, size, pad", [
    ([150, 150, 250, 250], 64, 0.15),     # fits
    ([10, 10, 90, 50], 48, 0.15),         # clipped both ways
    ([5, 20, 60, 70], 33, 0.3),           # shifted and clipped, odd size
    ([180, 0, 200, 15], 24, 0.0),         # in a corner
])
def test_square_crop_is_fit_square_of_the_square_crop_box(box, size, pad):
    rng = np.random.default_rng(3)
    im = Image.fromarray(rng.integers(0, 256, size=(90, 200, 3), dtype=np.uint8))
    expected = hold_dataset.fit_square(im.crop(hold_dataset.square_crop_box(box, *im.size, pad)), box, size, pad)
    got = hold_dataset.square_crop(im, box, size, pad)
    assert got.size == (size, size)
    np.testing.assert_array_equal(np.asarray(got), np.asarray(expected))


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
    # Round 2: "facing_unknown": true closes a direction flag, and only that.
    (["type", "direction", "outline"], {"facing": None, "facing_unknown": True}, ["type", "outline"]),
    (["direction"], {"facing": None, "facing_unknown": True}, []),
    (["direction", "outline"], {"type": "crimp", "facing": None, "facing_unknown": True}, ["outline"]),
    (["direction"], {"facing_unknown": True}, []),
    (["type", "direction"], {"facing": None, "facing_unknown": False}, ["type", "direction"]),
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
    # Round 2: a not_a_hold record (f) is kept, not removed.
    assert [r["id"] for r in out] == ["a", "b", "c", "d", "e", "f", "g"]
    got = _by_id(out)

    # a: seen, nothing else.
    assert got["a"] == {**RECORDS[0], "type_original": "jug", "flags": [], "reviewed": True}
    # b: seen with open flags; label unchanged.
    assert got["b"] == {**RECORDS[1], "type_original": "jug", "flags": ["type", "outline"], "reviewed": True}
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
    # f: not_a_hold is a type correction like any other.
    assert got["f"]["type"] == "not_a_hold" and got["f"]["type2"] is None and got["f"]["label_source"] == "human"
    assert got["f"]["facing_coarse"] == "up" and got["f"]["facing_ok"] is False
    assert got["f"]["reviewed"] is True and got["f"]["flags"] == []
    # g: seen only.
    assert got["g"]["reviewed"] is True and got["g"]["flags"] == []
    # Every record has its type before the review.
    assert {rid: r["type_original"] for rid, r in got.items()} == \
        {"a": "jug", "b": "jug", "c": "jug", "d": "jug", "e": "rail", "f": "jug", "g": "jug"}


def test_apply_review_other_fields_untouched_by_corrections():
    got = _by_id(hold_dataset.apply_review(RECORDS, REVIEW_ALL))
    changed = {"type", "type2", "label_source", "facing_coarse", "facing_ok", "flags", "reviewed", "type_original"}
    for rid in "cdef":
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
    assert out == [{**r, "type_original": r["type"], "flags": [], "reviewed": False} for r in RECORDS]


def test_apply_review_flag_without_seen_is_not_reviewed():
    out = _by_id(hold_dataset.apply_review(RECORDS, {"flags": {"a": ["direction"]}}))
    assert out["a"]["flags"] == ["direction"] and out["a"]["reviewed"] is False


def test_apply_review_not_a_hold_keeps_the_sample_size():
    # Round 2: a rebuild keeps every record, so the review sample doesn't shift.
    review = {"seen": ["a", "b"], "corrections": {"a": {"type": "not_a_hold"}, "b": {"type": "not_a_hold"}}}
    out = hold_dataset.apply_review(RECORDS, review)
    assert len(out) == len(RECORDS) and [r["id"] for r in out] == [r["id"] for r in RECORDS]
    got = _by_id(out)
    for rid in "ab":
        assert got[rid]["type"] == "not_a_hold" and got[rid]["type_original"] == "jug"
        assert got[rid]["type2"] is None and got[rid]["label_source"] == "human"


def test_apply_review_facing_unknown_closes_direction():
    review = {"seen": ["c"], "flags": {"c": ["direction", "outline"]},
              "corrections": {"c": {"facing": None, "facing_unknown": True}}}
    got = _by_id(hold_dataset.apply_review(RECORDS, review))
    assert got["c"]["facing_coarse"] is None and got["c"]["facing_ok"] is True
    assert got["c"]["flags"] == ["outline"] and got["c"]["reviewed"] is True
    assert got["c"]["type"] == "jug" and got["c"]["type_original"] == "jug"


def test_apply_review_type_original_is_the_type_before_this_review():
    # A type correction: type_original keeps the record's own type.
    got = _by_id(hold_dataset.apply_review(RECORDS, {"corrections": {"e": {"type": "crimp"}}}))
    assert got["e"]["type"] == "crimp" and got["e"]["type_original"] == "rail"


# --- check_review ----------------------------------------------------------------

IDS = {"a", "b", "c", "d"}


def test_check_review_valid_review_has_no_orphans():
    review = {
        "seen": ["a", "b"],
        "flags": {"a": ["type", "direction", "outline"], "b": []},
        "corrections": {
            "a": {"type": "not_a_hold"},
            "b": {"type": "pinch", "facing": None},
            "c": {"facing": "vertical"},
            "d": {},
        },
    }
    assert hold_dataset.check_review(review, IDS) == []


@pytest.mark.parametrize("hold_type", [*HOLD_TYPES, "not_a_hold"])
def test_check_review_accepts_every_type(hold_type):
    assert hold_dataset.check_review({"corrections": {"a": {"type": hold_type}}}, IDS) == []


@pytest.mark.parametrize("facing", ["up", "side", "down", "none", "vertical", "horizontal", None])
def test_check_review_accepts_every_facing_and_null(facing):
    assert hold_dataset.check_review({"corrections": {"a": {"facing": facing}}}, IDS) == []


def test_check_review_accepts_correction_facings_and_facing_unknown():
    # Round 2: the facings come from CORRECTION_FACINGS, and review_grid.correct
    # stores "facing_unknown": true next to a null facing.
    corrections = {f"h{i}": {"facing": f} for i, f in enumerate(hold_dataset.CORRECTION_FACINGS)}
    corrections["a"] = {"facing": None, "facing_unknown": True}
    corrections["b"] = {"type": "crimp", "facing": None, "facing_unknown": True}
    assert hold_dataset.check_review({"corrections": corrections}, IDS) == sorted(
        f"h{i}" for i in range(len(hold_dataset.CORRECTION_FACINGS)))


@pytest.mark.parametrize("review", [
    {"corrections": {"a": {"type": "other"}}},         # not a type any more
    {"corrections": {"a": {"type": "Jug"}}},
    {"corrections": {"a": {"type": None}}},
    {"corrections": {"a": {"type": "edge"}}},
    {"corrections": {"a": {"facing": "up-left"}}},     # fine scale isn't stored
    {"corrections": {"a": {"facing": "left"}}},
    {"corrections": {"a": {"facing": "unknown"}}},     # the page sends it; null is stored
    {"corrections": {"a": {"facing": "Up"}}},
    {"corrections": {"a": {"type": "jug", "facing": "north"}}},
    {"flags": {"a": ["bogus"]}},
    {"flags": {"a": ["type", "Type"]}},
    {"flags": {"a": ["pinch_axis"]}},                  # a fix list, not a flag
    {"flags": {"a": ["direction"], "b": ["outline", "x"]}},
    # An orphan doesn't hide a bad value.
    {"corrections": {"zz": {"type": "banana"}}},
    {"flags": {"zz": ["banana"]}},
])
def test_check_review_bad_values_raise(review):
    with pytest.raises(ValueError):
        hold_dataset.check_review(review, IDS)


@pytest.mark.parametrize("review", [{}, {"seen": []}, {"flags": {}}, {"corrections": {}},
                                    {"seen": ["a"], "flags": {"b": ["type"]}}])
def test_check_review_any_key_may_be_missing(review):
    assert hold_dataset.check_review(review, IDS) == []


def test_check_review_orphans_from_each_key_sorted_once():
    review = {
        "seen": ["a", "z-seen", "m-both", "b"],
        "flags": {"m-both": ["outline"], "c": ["type"], "k-flag": ["direction"]},
        "corrections": {"d": {"type": "jug"}, "m-both": {"facing": "up"}, "b-corr": {"type": "not_a_hold"}},
    }
    assert hold_dataset.check_review(review, IDS) == ["b-corr", "k-flag", "m-both", "z-seen"]


def test_check_review_box_key_ids():
    # The realistic orphan: an outline moved in CVAT changes its box_key.
    old = hold_dataset.box_key("datasets/cvat/a.jpg", [1, 2, 30, 40])
    new = hold_dataset.box_key("datasets/cvat/a.jpg", [1, 2, 31, 40])
    review = {"seen": [old], "flags": {old: ["outline"]}}
    assert hold_dataset.check_review(review, {new}) == [old]


def test_check_review_does_not_modify_the_review():
    review = {"seen": ["a", "q"], "flags": {"q": ["type"]}, "corrections": {"p": {"facing": None}}}
    before = copy.deepcopy(review)
    hold_dataset.check_review(review, IDS)
    assert review == before


# --- datasets/cvat/detections.json -----------------------------------------------


def test_cvat_detections_file_names_its_model():
    if not DETECTIONS.exists():
        pytest.skip("datasets/cvat/detections.json missing")
    detections = json.loads(DETECTIONS.read_text(encoding="utf-8"))
    model = detections["_model"]
    assert isinstance(model, str) and len(model) == 16
    int(model, 16)
    for name, dets in detections.items():
        if name == "_model":
            continue
        assert isinstance(dets, list), name
        for d in dets:
            assert set(d) == {"box", "class"} and d["class"] in ("HOLD", "VOLUME"), name
            x0, y0, x1, y1 = d["box"]
            assert x1 > x0 and y1 > y0, name


@pytest.mark.slow
def test_cvat_detections_model_hash_matches_best_pt():
    model_path = BACKEND_DIR / "models" / "best.pt"
    if not DETECTIONS.exists() or not model_path.exists():
        pytest.skip("needs datasets/cvat/detections.json and models/best.pt")
    digest = hashlib.sha256(model_path.read_bytes()).hexdigest()[:16]
    assert json.loads(DETECTIONS.read_text(encoding="utf-8"))["_model"].lower() == digest


# --- Round 2: MODEL_PATH and _cvat_detections's branches ---------------------------

_MODEL_PATH_PROBE = r"""
from training import hold_dataset
print("MODEL_PATH " + str(hold_dataset.MODEL_PATH))
print("TYPE " + type(hold_dataset.MODEL_PATH).__name__)
"""


def _probe_model_path(env):
    proc = subprocess.run([sys.executable, "-c", _MODEL_PATH_PROBE], cwd=BACKEND_DIR, env=env,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr[-2000:]
    lines = dict(ln.split(" ", 1) for ln in proc.stdout.splitlines() if ln.startswith(("MODEL_PATH ", "TYPE ")))
    return Path(lines["MODEL_PATH"]), lines["TYPE"]


def test_model_path_default_is_backend_models_best_pt():
    env = {k: v for k, v in os.environ.items() if k != "MODEL_PATH"}
    path, kind = _probe_model_path(env)
    assert kind.endswith("Path")
    assert path.resolve() == (BACKEND_DIR / "models" / "best.pt").resolve()


def test_model_path_env_override(tmp_path):
    target = tmp_path / "elsewhere" / "weights.pt"
    path, _ = _probe_model_path({**os.environ, "MODEL_PATH": str(target)})
    assert path.resolve() == target.resolve()


class _DetectionCalled(Exception):
    pass


class _PoisonDetection(type(sys)):
    """Stands in for wall_analysis.detection: any use of it fails the test's branch."""

    def __getattr__(self, name):
        raise _DetectionCalled(name)


DETS = {
    "a.jpg": [{"box": [1.0, 2.0, 30.0, 40.0], "class": "HOLD"}, {"box": [50.0, 50.0, 90.0, 95.0], "class": "VOLUME"}],
    "b.jpg": [],
    "c.jpg": [{"box": [0.0, 0.0, 5.0, 5.0], "class": "HOLD"}],
}
FAKE_WEIGHTS = b"not really yolo weights\x00\x01\x02"
FAKE_HASH = hashlib.sha256(FAKE_WEIGHTS).hexdigest()[:16]


@pytest.fixture
def cvat_env(tmp_path, monkeypatch):
    """A tmp detections file and model path, and a detection module that fails if used."""
    detections = tmp_path / "detections.json"
    model = tmp_path / "models" / "best.pt"
    model.parent.mkdir()
    monkeypatch.setattr(hold_dataset, "CVAT_DETECTIONS", detections)
    monkeypatch.setattr(hold_dataset, "MODEL_PATH", model)
    import wall_analysis
    poison = _PoisonDetection("wall_analysis.detection")
    monkeypatch.setitem(sys.modules, "wall_analysis.detection", poison)
    monkeypatch.setattr(wall_analysis, "detection", poison, raising=False)
    return detections, model


def _write_detections(path, model_hash, names):
    path.write_text(json.dumps({"_model": model_hash, **{n: DETS[n] for n in names}}, indent=2), encoding="utf-8")
    return path.read_bytes()


def test_cvat_detections_hash_matches_and_all_present_uses_the_file(cvat_env):
    detections, model = cvat_env
    model.write_bytes(FAKE_WEIGHTS)
    before = _write_detections(detections, FAKE_HASH, ["a.jpg", "b.jpg", "c.jpg"])
    got = hold_dataset._cvat_detections(["a.jpg", "b.jpg", "c.jpg"])
    assert {n: got[n] for n in ("a.jpg", "b.jpg", "c.jpg")} == {n: DETS[n] for n in ("a.jpg", "b.jpg", "c.jpg")}
    assert detections.read_bytes() == before, "used as it is: not rewritten"


def test_cvat_detections_subset_of_names_uses_the_file(cvat_env):
    detections, model = cvat_env
    model.write_bytes(FAKE_WEIGHTS)
    _write_detections(detections, FAKE_HASH, ["a.jpg", "b.jpg", "c.jpg"])
    got = hold_dataset._cvat_detections(["c.jpg"])
    assert got["c.jpg"] == DETS["c.jpg"]


def test_cvat_detections_without_best_pt_and_all_present_uses_the_file(cvat_env):
    detections, model = cvat_env
    # Even with a hash that no longer matches anything: without best.pt it can't check.
    before = _write_detections(detections, "0123456789abcdef", ["a.jpg", "b.jpg"])
    assert not model.exists()
    got = hold_dataset._cvat_detections(["a.jpg", "b.jpg"])
    assert {n: got[n] for n in ("a.jpg", "b.jpg")} == {n: DETS[n] for n in ("a.jpg", "b.jpg")}
    assert detections.read_bytes() == before


@pytest.mark.parametrize("names, missing", [
    (["a.jpg", "b.jpg", "c.jpg", "x.jpg", "y.jpg"], 2),
    (["a.jpg", "q1.jpg", "q2.jpg", "q3.jpg"], 3),
])
def test_cvat_detections_without_best_pt_and_photos_missing_raises(cvat_env, names, missing):
    detections, model = cvat_env
    before = _write_detections(detections, FAKE_HASH, ["a.jpg", "b.jpg", "c.jpg"])
    with pytest.raises(FileNotFoundError) as exc:
        hold_dataset._cvat_detections(names)
    assert re.search(rf"\b{missing}\b", str(exc.value)), "names the count of missing photos"
    assert detections.read_bytes() == before


def test_cvat_detections_without_best_pt_or_file_raises(cvat_env):
    detections, model = cvat_env
    with pytest.raises(FileNotFoundError):
        hold_dataset._cvat_detections(["a.jpg"])


def test_cvat_detections_changed_model_does_not_use_the_stale_file(cvat_env):
    # best.pt present with a different hash: every photo is detected again. The
    # photos and detector aren't here, so it must fail rather than return the
    # stale detections.
    detections, model = cvat_env
    model.write_bytes(FAKE_WEIGHTS)
    _write_detections(detections, "0123456789abcdef", ["a.jpg", "b.jpg"])
    with pytest.raises((_DetectionCalled, OSError)):
        hold_dataset._cvat_detections(["a.jpg", "b.jpg"])


_IMPORT_PROBE = r"""
import json, sys
from pathlib import Path
from training import hold_dataset
hold_dataset.CVAT_DETECTIONS = Path(sys.argv[1])
hold_dataset.MODEL_PATH = Path(sys.argv[2])
hold_dataset._cvat_detections(json.loads(sys.argv[3]))
print("IMPORTED " + str("wall_analysis.detection" in sys.modules))
"""


@pytest.mark.parametrize("with_model", [True, False])
def test_cvat_detections_from_the_file_does_not_import_detection(tmp_path, with_model):
    detections = tmp_path / "detections.json"
    model = tmp_path / "best.pt"
    if with_model:
        model.write_bytes(FAKE_WEIGHTS)
    _write_detections(detections, FAKE_HASH, ["a.jpg", "b.jpg"])
    proc = subprocess.run(
        [sys.executable, "-c", _IMPORT_PROBE, str(detections), str(model), json.dumps(["a.jpg", "b.jpg"])],
        cwd=BACKEND_DIR, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    [line] = [ln for ln in proc.stdout.splitlines() if ln.startswith("IMPORTED ")]
    assert line == "IMPORTED False"


# --- The built dataset (slow: needs datasets/merged/holds.jsonl) -----------------

FIELDS_4B = {
    "id", "source", "image", "box", "group", "licence", "type", "type2", "facing", "facing_coarse",
    "facing_ok", "label_source", "detector_class", "rel_size", "occluded", "flags", "reviewed",
    "type_original",   # round 2: apply_review gives every record its type before the review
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
