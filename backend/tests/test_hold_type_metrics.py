"""Tests for accuracy_checks/hold_type_metrics.py (#43 slice 2, scoring).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 2, scoring" and "... facing and turned scoring", without
reading the implementation. Every expected
number below is worked out by hand in the comments. The eval script's API
paths (real calls) aren't tested.

"""

from collections import Counter

import pytest

from accuracy_checks.hold_type_metrics import (
    agreement,
    facings_from_result,
    orientation_from_labels,
    predictions_from_result,
    score,
    score_facing,
    truth_from_labels,
)
from wall_analysis.hold_type_defs import FACINGS, HOLD_TYPES

APPROX = 1e-9


def _p(t, confidence=0.9):
    return {"type": t, "confidence": confidence}


def _label_file(holds):
    return {
        "capture": "synthetic", "pass": 1, "prefilled": True, "prefill_model": "claude-haiku-5-5",
        "updated_at": "2026-11-29T12:00:00Z", "complete": False, "holds": holds,
    }


def _h(t=None, t2=None, flag=None, prefill=None):
    return {"type": t, "type2": t2, "flag": flag, "prefill": prefill}


def _close(a, b):
    return a is not None and abs(a - b) < APPROX


# --------------------------------------------------------------------------
# truth_from_labels
# --------------------------------------------------------------------------


def test_truth_from_labels_keeps_typed_holds_with_int_ids():
    truth, other = truth_from_labels(_label_file({
        "0": _h("jug"),
        "3": _h("pinch", "sloper"),
        "7": _h("macro"),
    }))
    assert truth == {0: ("jug", None), 3: ("pinch", "sloper"), 7: ("macro", None)}
    assert sum(other.values()) == 0


def test_truth_from_labels_counts_the_holds_left_out():
    truth, other = truth_from_labels(_label_file({
        "0": _h("jug"),
        "1": _h(flag="unclear"),
        "2": _h(flag="unclear"),
        "3": _h(flag="not_a_hold"),
        "4": _h(),
        "5": _h(),
        "6": _h(),
    }))
    assert truth == {0: ("jug", None)}
    assert isinstance(other, Counter)
    assert other["unclear"] == 2
    assert other["not_a_hold"] == 1
    assert other["unlabelled"] == 3
    assert sum(other.values()) == 6


@pytest.mark.parametrize("bad2", ["edge", "none", "Sloper", ""])
def test_truth_from_labels_type2_not_in_list_becomes_none(bad2):
    truth, _ = truth_from_labels(_label_file({"0": _h("pinch", bad2)}))
    assert truth == {0: ("pinch", None)}


def test_truth_from_labels_type2_equal_to_type_becomes_none():
    truth, _ = truth_from_labels(_label_file({"0": _h("crimp", "crimp")}))
    assert truth == {0: ("crimp", None)}


def test_truth_from_labels_type_not_in_list_is_not_truth():
    # "other" is no longer a type (slice 4a).
    truth, _ = truth_from_labels(_label_file({"0": _h("edge"), "1": _h("jug"), "2": _h("other")}))
    assert truth == {1: ("jug", None)}


def test_truth_from_labels_every_type_accepted():
    holds = {str(i): _h(t) for i, t in enumerate(HOLD_TYPES)}
    truth, _ = truth_from_labels(_label_file(holds))
    assert truth == {i: (t, None) for i, t in enumerate(HOLD_TYPES)}


def test_truth_from_labels_empty_holds():
    truth, other = truth_from_labels(_label_file({}))
    assert truth == {}
    assert sum(other.values()) == 0


# --------------------------------------------------------------------------
# predictions_from_result
# --------------------------------------------------------------------------


def _types_entry(i, t, confidence=0.8, type2=None):
    return {"id": i, "type": t, "type2": type2, "confidence": confidence, "source": "vlm"}


def test_predictions_from_result_reads_type_and_confidence():
    result = {"status": "done", "model": "claude-haiku-5-5", "types": [
        _types_entry(0, "jug", 0.95),
        _types_entry(3, "pinch", 0.4, type2="sloper"),
        _types_entry(7, None, None),
    ]}
    assert predictions_from_result(result) == {
        0: {"type": "jug", "confidence": 0.95},
        3: {"type": "pinch", "confidence": 0.4},
        7: {"type": None, "confidence": None},
    }


@pytest.mark.parametrize("bad", ["unsure", "edge", "Jug", "", "other"])
def test_predictions_from_result_type_not_in_list_becomes_none(bad):
    pred = predictions_from_result({"types": [_types_entry(5, bad, 0.6)]})
    assert pred[5]["type"] is None


def test_predictions_from_result_empty_types():
    assert predictions_from_result({"types": []}) == {}


# --------------------------------------------------------------------------
# score: a hand-worked case with no type2
# --------------------------------------------------------------------------
# truth: 1 jug, 2 jug, 3 crimp, 4 crimp, 5 sloper
# pred:  1 jug, 2 crimp, 3 crimp, 4 (missing), 5 jug
#   correct: 1, 3 -> accuracy 2/5 = 0.4 (strict the same); coverage 4/5 = 0.8
#   jug:    predicted 2 (1, 5), hits 1 -> P 0.5; support 2 (1, 2) -> R 0.5; F1 0.5
#   crimp:  predicted 2 (2, 3), hits 1 -> P 0.5; support 2 (3, 4) -> R 0.5; F1 0.5
#   sloper: predicted 0 -> P None; support 1 -> R 0; F1 0
#   macro_f1 = (0.5 + 0.5 + 0) / 3 = 1/3

TRUTH_A = {1: ("jug", None), 2: ("jug", None), 3: ("crimp", None), 4: ("crimp", None), 5: ("sloper", None)}
PRED_A = {1: _p("jug"), 2: _p("crimp"), 3: _p("crimp"), 5: _p("jug")}


def test_score_accuracy_and_coverage():
    s = score(TRUTH_A, PRED_A)
    assert _close(s["accuracy"], 0.4)
    assert _close(s["accuracy_strict"], 0.4)
    assert _close(s["coverage"], 0.8)
    assert "other_rate" not in s  # slice 4a: gone with the "other" type


def test_score_per_class():
    pc = score(TRUTH_A, PRED_A)["per_class"]
    assert set(pc) == {"jug", "crimp", "sloper"}
    for t in ("jug", "crimp"):
        assert _close(pc[t]["precision"], 0.5)
        assert _close(pc[t]["recall"], 0.5)
        assert _close(pc[t]["f1"], 0.5)
        assert pc[t]["support"] == 2
        assert pc[t]["predicted"] == 2
    assert pc["sloper"]["precision"] is None
    assert _close(pc["sloper"]["recall"], 0.0)
    assert pc["sloper"]["f1"] == 0
    assert pc["sloper"]["support"] == 1
    assert pc["sloper"]["predicted"] == 0


def test_score_macro_f1():
    assert _close(score(TRUTH_A, PRED_A)["macro_f1"], 1 / 3)


def test_score_confusion():
    confusion = score(TRUTH_A, PRED_A)["confusion"]

    def nonzero(row):
        return {k: v for k, v in row.items() if v}

    assert {k: nonzero(v) for k, v in confusion.items() if nonzero(v)} == {
        "jug": {"jug": 1, "crimp": 1},
        "crimp": {"crimp": 1, "?": 1},
        "sloper": {"jug": 1},
    }


def test_score_all_correct():
    truth = {1: ("jug", None), 2: ("crimp", None)}
    s = score(truth, {1: _p("jug"), 2: _p("crimp")})
    assert _close(s["accuracy"], 1.0)
    assert _close(s["accuracy_strict"], 1.0)
    assert _close(s["coverage"], 1.0)
    assert _close(s["macro_f1"], 1.0)
    for t in ("jug", "crimp"):
        assert _close(s["per_class"][t]["precision"], 1.0)
        assert _close(s["per_class"][t]["recall"], 1.0)
        assert _close(s["per_class"][t]["f1"], 1.0)


# --------------------------------------------------------------------------
# score: lenient vs strict (type2)
# --------------------------------------------------------------------------
# truth: 1 pinch/sloper, 2 pinch/sloper, 3 jug
# pred:  1 sloper, 2 pinch, 3 pinch
#   lenient: 1 ok (type2), 2 ok, 3 wrong -> 2/3; strict: only 2 -> 1/3
#   matched human type: 1 -> sloper, 2 -> pinch, 3 -> jug (matched neither)
#   pinch:  predicted 2 (2, 3), hits 1 -> P 0.5; support 1 (2) -> R 1; F1 2/3
#   sloper: predicted 1 (1), hits 1 -> P 1; support 1 (1) -> R 1; F1 1
#   jug:    predicted 0 -> P None; support 1 -> R 0; F1 0
#   macro_f1 = (2/3 + 1 + 0) / 3 = 5/9

TRUTH_B = {1: ("pinch", "sloper"), 2: ("pinch", "sloper"), 3: ("jug", None)}
PRED_B = {1: _p("sloper"), 2: _p("pinch"), 3: _p("pinch")}


def test_score_lenient_accepts_type2_strict_does_not():
    s = score(TRUTH_B, PRED_B)
    assert _close(s["accuracy"], 2 / 3)
    assert _close(s["accuracy_strict"], 1 / 3)
    assert _close(s["coverage"], 1.0)


def test_score_per_class_uses_the_matched_human_type():
    pc = score(TRUTH_B, PRED_B)["per_class"]
    assert set(pc) == {"pinch", "sloper", "jug"}
    assert _close(pc["pinch"]["precision"], 0.5)
    assert _close(pc["pinch"]["recall"], 1.0)
    assert _close(pc["pinch"]["f1"], 2 / 3)
    assert pc["pinch"]["support"] == 1 and pc["pinch"]["predicted"] == 2
    assert _close(pc["sloper"]["precision"], 1.0)
    assert _close(pc["sloper"]["recall"], 1.0)
    assert _close(pc["sloper"]["f1"], 1.0)
    assert pc["sloper"]["support"] == 1 and pc["sloper"]["predicted"] == 1
    assert pc["jug"]["precision"] is None
    assert _close(pc["jug"]["recall"], 0.0)
    assert pc["jug"]["f1"] == 0
    assert pc["jug"]["support"] == 1 and pc["jug"]["predicted"] == 0


def test_score_macro_f1_with_type2():
    assert _close(score(TRUTH_B, PRED_B)["macro_f1"], 5 / 9)


def test_score_confusion_uses_the_matched_human_type():
    # matched: 1 -> sloper (pred sloper), 2 -> pinch (pred pinch), 3 -> jug (pred pinch)
    confusion = score(TRUTH_B, PRED_B)["confusion"]
    nonzero = {k: {p: c for p, c in v.items() if c} for k, v in confusion.items()}
    assert {k: v for k, v in nonzero.items() if v} == {
        "sloper": {"sloper": 1},
        "pinch": {"pinch": 1},
        "jug": {"pinch": 1},
    }


def test_score_prediction_matching_neither_counts_against_type():
    # truth pinch/sloper, pred crimp: a miss for pinch; sloper is never
    # matched, so it gets no per_class row and no confusion row.
    #   pinch: P None, R 0 -> F1 0; crimp: P 0, R None -> F1 0; macro 0
    s = score({1: ("pinch", "sloper")}, {1: _p("crimp")})
    pc = s["per_class"]
    assert set(pc) == {"pinch", "crimp"}
    assert pc["pinch"]["support"] == 1 and _close(pc["pinch"]["recall"], 0.0)
    assert _close(s["accuracy"], 0.0) and _close(s["accuracy_strict"], 0.0)
    assert pc["crimp"]["predicted"] == 1 and _close(pc["crimp"]["precision"], 0.0)
    assert _close(s["macro_f1"], 0.0)
    assert set(s["confusion"]) == {"pinch"}
    assert {p: c for p, c in s["confusion"]["pinch"].items() if c} == {"crimp": 1}


def test_score_unmatched_type2_does_not_count_in_macro_f1():
    # truth 1 jug/rail, 2 jug; pred 1 jug, 2 jug. rail is never matched:
    # per_class only jug (P 1, R 1, F1 1), macro_f1 1.
    s = score({1: ("jug", "rail"), 2: ("jug", None)}, {1: _p("jug"), 2: _p("jug")})
    assert set(s["per_class"]) == {"jug"}
    assert _close(s["macro_f1"], 1.0)
    assert set(s["confusion"]) == {"jug"}


def test_score_missing_prediction_on_a_type2_hold_counts_against_type():
    s = score({1: ("pinch", "sloper")}, {})
    assert set(s["per_class"]) == {"pinch"}
    assert set(s["confusion"]) == {"pinch"}
    assert {p: c for p, c in s["confusion"]["pinch"].items() if c} == {"?": 1}


# --------------------------------------------------------------------------
# score: a type only in the predictions
# --------------------------------------------------------------------------
# truth: 1 jug, 2 jug; pred: 1 jug, 2 pocket
#   accuracy 0.5, coverage 1
#   jug:    P 1/1 = 1, R 1/2 -> F1 2/3
#   pocket: P 0/1 = 0, R None (never in labels) -> F1 0
#   macro_f1 = (2/3 + 0) / 2 = 1/3


def test_score_type_only_predicted_has_recall_none_and_f1_zero():
    s = score({1: ("jug", None), 2: ("jug", None)}, {1: _p("jug"), 2: _p("pocket")})
    assert _close(s["accuracy"], 0.5)
    assert _close(s["coverage"], 1.0)
    pc = s["per_class"]
    assert set(pc) == {"jug", "pocket"}
    assert _close(pc["jug"]["f1"], 2 / 3)
    assert _close(pc["pocket"]["precision"], 0.0)
    assert pc["pocket"]["recall"] is None
    assert pc["pocket"]["f1"] == 0
    assert pc["pocket"]["support"] == 0 and pc["pocket"]["predicted"] == 1
    assert _close(s["macro_f1"], 1 / 3)


# --------------------------------------------------------------------------
# score: missing and None predictions
# --------------------------------------------------------------------------


def test_score_none_type_is_wrong_and_lowers_coverage():
    truth = {1: ("jug", None), 2: ("crimp", None)}
    s = score(truth, {1: _p(None, 0.9), 2: _p("crimp")})
    assert _close(s["accuracy"], 0.5)
    assert _close(s["accuracy_strict"], 0.5)
    assert _close(s["coverage"], 0.5)
    assert s["confusion"]["jug"].get("?") == 1


def test_score_no_predictions_at_all():
    truth = {1: ("jug", None), 2: ("crimp", "rail")}
    s = score(truth, {})
    assert _close(s["accuracy"], 0.0)
    assert _close(s["accuracy_strict"], 0.0)
    assert _close(s["coverage"], 0.0)
    assert s["confusion"]["jug"].get("?") == 1
    assert s["confusion"]["crimp"].get("?") == 1
    assert s["per_class"]["jug"]["precision"] is None
    assert s["per_class"]["jug"]["f1"] == 0


def test_score_ignores_predictions_for_holds_not_in_truth():
    truth = {1: ("jug", None)}
    s = score(truth, {1: _p("jug"), 99: _p("jib"), 100: _p("pocket")})
    assert _close(s["accuracy"], 1.0)
    assert _close(s["coverage"], 1.0)
    assert set(s["per_class"]) == {"jug"}
    assert _close(s["macro_f1"], 1.0)
    assert set(s["confusion"]) == {"jug"}


# --------------------------------------------------------------------------
# score: confidence bands (low end included), and "none"
# --------------------------------------------------------------------------
# All truth is jug. id: confidence, prediction -> band
#   1: 0.0  jug   ok    -> 0-0.5
#   2: 0.49 crimp wrong -> 0-0.5
#   3: 0.5  jug   ok    -> 0.5-0.8   (edge: low end included)
#   4: 0.79 jug   ok    -> 0.5-0.8
#   5: 0.8  crimp wrong -> 0.8-1     (edge)
#   6: 1.0  jug   ok    -> 0.8-1     (top end)
#   7: None jug   ok    -> none
#   8: (missing)  wrong -> none
# -> 0-0.5 {2, 0.5}, 0.5-0.8 {2, 1.0}, 0.8-1 {2, 0.5}, none {2, 0.5}


def test_score_confidence_bands_and_edges():
    truth = {i: ("jug", None) for i in range(1, 9)}
    pred = {
        1: _p("jug", 0.0), 2: _p("crimp", 0.49), 3: _p("jug", 0.5), 4: _p("jug", 0.79),
        5: _p("crimp", 0.8), 6: _p("jug", 1.0), 7: _p("jug", None),
    }
    bands = score(truth, pred)["bands"]
    assert bands["0-0.5"]["n"] == 2 and _close(bands["0-0.5"]["accuracy"], 0.5)
    assert bands["0.5-0.8"]["n"] == 2 and _close(bands["0.5-0.8"]["accuracy"], 1.0)
    assert bands["0.8-1"]["n"] == 2 and _close(bands["0.8-1"]["accuracy"], 0.5)
    assert bands["none"]["n"] == 2 and _close(bands["none"]["accuracy"], 0.5)


@pytest.mark.parametrize("confidence, band", [
    (0.0, "0-0.5"), (0.4999, "0-0.5"), (0.5, "0.5-0.8"), (0.7999, "0.5-0.8"), (0.8, "0.8-1"), (1.0, "0.8-1"),
])
def test_score_single_hold_band_edges(confidence, band):
    bands = score({1: ("jug", None)}, {1: _p("jug", confidence)})["bands"]
    # Only bands with at least one hold appear.
    assert set(bands) == {band}
    assert bands[band]["n"] == 1
    assert _close(bands[band]["accuracy"], 1.0)


def test_score_bands_are_lenient():
    # truth pinch/sloper x2, crimp; pred sloper (type2, ok), crimp-for-pinch
    # (wrong), crimp (ok), all at 0.6 -> 0.5-0.8 {n 3, accuracy 2/3}.
    truth = {1: ("pinch", "sloper"), 2: ("pinch", "sloper"), 3: ("crimp", None)}
    pred = {1: _p("sloper", 0.6), 2: _p("crimp", 0.6), 3: _p("crimp", 0.6)}
    bands = score(truth, pred)["bands"]
    assert set(bands) == {"0.5-0.8"}
    assert bands["0.5-0.8"]["n"] == 3
    assert _close(bands["0.5-0.8"]["accuracy"], 2 / 3)


def test_score_only_none_band_when_nothing_predicted():
    bands = score({1: ("jug", None), 2: ("rail", None)}, {})["bands"]
    assert set(bands) == {"none"}
    assert bands["none"]["n"] == 2
    assert _close(bands["none"]["accuracy"], 0.0)


def test_score_empty_truth_has_no_bands():
    assert score({}, {1: _p("jug", 0.9)})["bands"] == {}


def test_score_bands_cover_every_truth_hold():
    truth = {i: ("crimp", None) for i in range(1, 6)}
    pred = {1: _p("crimp", 0.2), 2: _p("crimp", 0.6), 3: _p("jug", 0.9), 4: _p("crimp", None)}
    bands = score(truth, pred)["bands"]
    assert sum(b["n"] for b in bands.values()) == 5
    assert bands["none"]["n"] == 2  # id 4 (no confidence) and id 5 (no prediction)
    assert _close(bands["none"]["accuracy"], 0.5)


def test_score_missing_confidence_key_goes_in_none():
    bands = score({1: ("jug", None)}, {1: {"type": "jug"}})["bands"]
    assert bands["none"]["n"] == 1
    assert _close(bands["none"]["accuracy"], 1.0)


# --------------------------------------------------------------------------
# score: empty truth
# --------------------------------------------------------------------------


def test_score_empty_truth_gives_none_rates():
    s = score({}, {1: _p("jug"), 2: _p("crimp")})
    assert s["accuracy"] is None
    assert s["coverage"] is None


def test_score_empty_truth_and_empty_predictions():
    s = score({}, {})
    assert s["accuracy"] is None
    assert s["coverage"] is None


# --------------------------------------------------------------------------
# end to end: a label file and a classify result
# --------------------------------------------------------------------------


def test_score_from_a_label_file_and_a_classify_result():
    labels = _label_file({
        "0": _h("jug"), "1": _h("pinch", "sloper"), "2": _h(flag="unclear"),
        "3": _h(flag="not_a_hold"), "4": _h(), "5": _h("crimp"),
    })
    result = {"types": [
        _types_entry(0, "jug", 0.9), _types_entry(1, "sloper", 0.6), _types_entry(2, "jug", 0.9),
        _types_entry(3, "volume", 0.9), _types_entry(4, "rail", 0.9), _types_entry(5, "unsure", 0.3),
    ]}
    truth, other = truth_from_labels(labels)
    s = score(truth, predictions_from_result(result))
    # Scored holds: 0 (ok), 1 (ok via type2), 5 (None -> wrong).
    assert _close(s["accuracy"], 2 / 3)
    assert _close(s["accuracy_strict"], 1 / 3)
    assert _close(s["coverage"], 2 / 3)
    assert (other["unclear"], other["not_a_hold"], other["unlabelled"]) == (1, 1, 1)


# --------------------------------------------------------------------------
# agreement({id: type or None}, {id: type or None})
# --------------------------------------------------------------------------


def test_agreement_counts_ids_typed_in_both():
    # Typed in both: 1 (jug/jug), 2 (crimp/pinch), 5 (sloper/sloper).
    # 3 is None in a, 4 is None in b, 6 is only in b, 7 only in a.
    a = {1: "jug", 2: "crimp", 3: None, 4: "rail", 5: "sloper", 7: "jib"}
    b = {1: "jug", 2: "pinch", 3: "jug", 4: None, 5: "sloper", 6: "jug"}
    out = agreement(a, b)
    assert out["n"] == 3
    assert out["agree"] == 2
    assert _close(out["rate"], 2 / 3)


def test_agreement_is_symmetric():
    a = {1: "jug", 2: "crimp", 3: "rail"}
    b = {1: "jug", 2: "pinch", 3: None}
    assert agreement(a, b) == agreement(b, a)


def test_agreement_full_and_none():
    assert agreement({1: "jug", 2: "rail"}, {1: "jug", 2: "rail"})["rate"] == 1
    out = agreement({1: "jug", 2: "rail"}, {1: "crimp", 2: "pocket"})
    assert out["n"] == 2 and out["agree"] == 0 and _close(out["rate"], 0.0)


@pytest.mark.parametrize("a, b", [
    ({}, {}),
    ({1: "jug"}, {}),
    ({1: "jug"}, {2: "jug"}),
    ({1: None, 2: "jug"}, {1: "jug", 2: None}),
])
def test_agreement_with_nothing_in_common_has_rate_none(a, b):
    out = agreement(a, b)
    assert out["n"] == 0
    assert out["agree"] == 0
    assert out["rate"] is None


def test_agreement_on_two_label_files():
    # Pass 1 vs pass 2 as the eval would build them: {id: type or None}.
    t1, _ = truth_from_labels(_label_file({"0": _h("jug"), "1": _h("pinch", "sloper"), "2": _h(flag="unclear")}))
    t2, _ = truth_from_labels(_label_file({"0": _h("jug"), "1": _h("sloper"), "2": _h("crimp")}))
    a = {i: t for i, (t, _) in t1.items()}
    b = {i: t for i, (t, _) in t2.items()}
    assert agreement(a, b) == {"n": 2, "agree": 1, "rate": 0.5}


# --------------------------------------------------------------------------
# Facing and turned (spec: "slice 2, facing and turned scoring")
# --------------------------------------------------------------------------


def _ho(t=None, facing=None, turned=False, flag=None, t2=None):
    return {"type": t, "type2": t2, "facing": facing, "turned": turned, "flag": flag, "prefill": None}


def test_orientation_from_labels_facings_and_turned():
    facings, turned = orientation_from_labels(_label_file({
        "0": _ho("jug", "up"),
        "1": _ho("crimp", "down-left", turned=True),
        "2": _ho("sloper", "none"),
        "3": _ho("volume", "none", turned=True),       # volume: turned yes, facing no
        "4": _ho("pinch", "north"),                     # facing not in FACINGS
        "5": _ho("edge", "up", turned=True),            # type not in HOLD_TYPES
        "6": _ho(flag="unclear"),
        "7": _ho(flag="not_a_hold"),
        "8": _ho(),                                     # unlabelled
        "9": {"type": "rail", "type2": None, "flag": None, "prefill": None},  # older file: no facing/turned
    }))
    assert facings == {0: "up", 1: "down-left", 2: "none"}
    assert isinstance(turned, set)
    assert turned == {1, 3}


def test_orientation_from_labels_slice_4a_facing_rules_by_type():
    # Slice 4a: volume, macro and jib facings aren't scored; a pinch counts
    # only with an axis, every other type only with one of FACINGS.
    facings, turned = orientation_from_labels(_label_file({
        "0": _ho("pinch", "vertical"),
        "1": _ho("pinch", "horizontal", turned=True),
        "2": _ho("pinch", "up"),                         # a direction isn't a pinch facing
        "3": _ho("pinch", "none"),
        "4": _ho("macro", "none", turned=True),          # macro: turned yes, facing no
        "5": _ho("jib", "up"),                           # jib: kept in the file, not scored
        "6": _ho("jug", "vertical"),                     # an axis is only a pinch's
        "7": _ho("crimp", "right"),
    }))
    assert facings == {0: "vertical", 1: "horizontal", 7: "right"}
    assert turned == {1, 4}


def test_orientation_from_labels_empty():
    assert orientation_from_labels(_label_file({})) == ({}, set())


def test_facings_from_result():
    def entry(i, t, facing="__missing__"):
        e = {"id": i, "type": t, "type2": None, "confidence": 0.8, "source": "vlm"}
        if facing != "__missing__":
            e["facing"] = facing
        return e

    result = {"types": [
        entry(0, "jug", "up-left"),
        entry(1, "volume", "none"),
        entry(2, "crimp", "north"),
        entry(3, "crimp", "Up"),
        entry(4, "crimp", ""),
        entry(5, "crimp", None),
        entry(6, "crimp"),
        entry(7, None, None),
        entry(8, "pinch", "vertical"),      # slice 4a: axes are accepted
        entry(9, "pinch", "horizontal"),
        entry(10, "pinch", "diagonal"),
    ]}
    assert facings_from_result(result) == {
        0: "up-left", 1: "none", 2: None, 3: None, 4: None, 5: None, 6: None, 7: None,
        8: "vertical", 9: "horizontal", 10: None,
    }
    assert facings_from_result({"types": []}) == {}


# One hold each: (human facing, prediction, exact, within_45). "missing" = no
# prediction for the hold.
@pytest.mark.parametrize("truth_f, pred_f, exact, within", [
    ("up", "up", 1, 1),
    ("up", "up-right", 0, 1),
    ("up", "up-left", 0, 1),          # wraps round the circle
    ("up-left", "up", 0, 1),          # wraps the other way
    ("down", "down-left", 0, 1),
    ("up", "right", 0, 0),            # two steps apart
    ("up-left", "up-right", 0, 0),    # two steps apart across the wrap
    ("left", "right", 0, 0),          # opposite
    ("none", "none", 1, 1),
    ("none", "up", 0, 0),
    ("up", "none", 0, 0),
    ("up", None, 0, 0),
    ("none", None, 0, 0),
    ("up", "missing", 0, 0),
    # Slice 4a: an axis matches only the same axis; within 45 is exact only.
    ("vertical", "vertical", 1, 1),
    ("horizontal", "horizontal", 1, 1),
    ("vertical", "horizontal", 0, 0),
    ("vertical", "up", 0, 0),
    ("horizontal", "right", 0, 0),
    ("vertical", "none", 0, 0),
    ("up", "vertical", 0, 0),
    ("none", "horizontal", 0, 0),
    ("vertical", None, 0, 0),
])
def test_score_facing_single_hold(truth_f, pred_f, exact, within):
    pred = {} if pred_f == "missing" else {1: pred_f}
    s = score_facing({1: truth_f}, pred)
    assert s["n"] == 1
    assert _close(s["accuracy"], exact)
    assert _close(s["within_45"], within)


def test_score_facing_within_45_every_pair():
    # FACINGS[:8] are clockwise from up in 45 degree steps, so two directions
    # are within 45 degrees when their index distance round the circle is <= 1.
    for i, a in enumerate(FACINGS):
        for j, b in enumerate(FACINGS):
            if "none" in (a, b):
                expected = a == b
            else:
                d = abs(i - j) % 8
                expected = min(d, 8 - d) <= 1
            s = score_facing({1: a}, {1: b})
            assert _close(s["within_45"], float(expected)), (a, b)
            assert _close(s["accuracy"], float(a == b)), (a, b)


# truth: 1 up, 2 up, 3 right, 4 none, 5 down-left, 6 left
# pred:  1 up, 2 up-left, 3 down, 4 none, 5 None, 6 (missing), 99 up (not in truth)
#   exact: 1, 4 -> 2/6; within 45: 1, 2, 4 -> 3/6
TRUTH_F = {1: "up", 2: "up", 3: "right", 4: "none", 5: "down-left", 6: "left"}
PRED_F = {1: "up", 2: "up-left", 3: "down", 4: "none", 5: None, 99: "up"}


def test_score_facing_hand_worked():
    s = score_facing(TRUTH_F, PRED_F)
    assert s["n"] == 6
    assert _close(s["accuracy"], 2 / 6)
    assert _close(s["within_45"], 3 / 6)


def test_score_facing_confusion():
    confusion = score_facing(TRUTH_F, PRED_F)["confusion"]
    nonzero = {k: {p: c for p, c in v.items() if c} for k, v in confusion.items()}
    assert {k: v for k, v in nonzero.items() if v} == {
        "up": {"up": 1, "up-left": 1},
        "right": {"down": 1},
        "none": {"none": 1},
        "down-left": {"?": 1},
        "left": {"?": 1},
    }


@pytest.mark.parametrize("pred", [{}, {1: "up"}])
def test_score_facing_empty_truth(pred):
    s = score_facing({}, pred)
    assert s["n"] == 0
    assert s["accuracy"] is None
    assert s["within_45"] is None


def test_score_facing_from_a_label_file_and_a_classify_result():
    labels = _label_file({
        "0": _ho("jug", "up"), "1": _ho("crimp", "right", turned=True), "2": _ho("volume", "none"),
        "3": _ho(flag="unclear"), "4": _ho("sloper", "down"),
    })
    result = {"types": [
        {"id": 0, "type": "jug", "type2": None, "confidence": 0.9, "facing": "up-right", "source": "vlm"},
        {"id": 1, "type": "crimp", "type2": None, "confidence": 0.9, "facing": "right", "source": "vlm"},
        {"id": 2, "type": "volume", "type2": None, "confidence": 0.9, "facing": "none", "source": "vlm"},
        {"id": 3, "type": "jug", "type2": None, "confidence": 0.9, "facing": "up", "source": "vlm"},
        {"id": 4, "type": "sloper", "type2": None, "confidence": 0.9, "facing": "sideways", "source": "vlm"},
    ]}
    facings, turned = orientation_from_labels(labels)
    assert turned == {1}
    # Scored: 0 (within 45 only), 1 (exact), 4 (bad facing -> None -> wrong). Volume 2 and flagged 3 left out.
    s = score_facing(facings, facings_from_result(result))
    assert s["n"] == 3
    assert _close(s["accuracy"], 1 / 3)
    assert _close(s["within_45"], 2 / 3)
