"""Tests for training/dino.py (#43 slice 4b, the linear heads on DINOv2 embeddings).

Written from docs/milestones/v0.2/43-hold-type/spec.md, "Contracts (for the
Tester): slice 4b", without reading the implementation. Everything here uses
small made-up feature arrays: DINOv2 and the real datasets are never loaded.
"""

import math

import numpy as np
import pytest

from training import dino
from training.hold_dataset import group_folds

# --- constants -------------------------------------------------------------------


def test_constants():
    assert dino.COARSE == ("up", "side", "down", "none")
    assert dino.NO_FACING == ("jib", "macro", "volume", "pinch")


# --- train_linear / predict ------------------------------------------------------


def _clusters(centres, per, seed=0, spread=0.3):
    rng = np.random.default_rng(seed)
    x = np.concatenate([rng.normal(c, spread, size=(per, len(c))) for c in centres])
    y = np.repeat(np.arange(len(centres)), per)
    return x.astype(np.float32), y


def test_train_linear_head_is_a_dict_with_mean_std_layer():
    x, y = _clusters([[0, 0], [4, 4]], 10)
    head = dino.train_linear(x, y, 2)
    assert {"mean", "std", "layer"} <= set(head)


def test_train_linear_learns_separable_data():
    x, y = _clusters([[0, 0, 0, 0], [5, 0, 0, 0], [0, 5, 0, 0], [0, 0, 5, 5]], 25)
    head = dino.train_linear(x, y, 4)
    p = dino.predict(head, x)
    assert p.shape == (100, 4)
    assert (p.argmax(axis=1) == y).all()


def test_train_linear_weights_rare_classes():
    # 1-D: point P (x=0) has 10 of class 0 and all 5 of class 1; point Q (x=5)
    # has 90 of class 0. Unweighted, P is class 0 (10 vs 5). Weighted by
    # len(y) / (n_classes * count): class 0 weight 105/200, class 1 105/10, so
    # at P class 1 carries 52.5 against 5.25 and wins (optimum p1 ~ 0.91).
    x = np.array([[0.0]] * 15 + [[5.0]] * 90, dtype=np.float32)
    y = np.array([0] * 10 + [1] * 5 + [0] * 90)
    head = dino.train_linear(x, y, 2)
    p = dino.predict(head, np.array([[0.0], [5.0]], dtype=np.float32))
    assert p[0].argmax() == 1, p[0]
    assert p[1].argmax() == 0, p[1]


def test_train_linear_absent_class_is_never_chosen_and_nothing_breaks():
    # n_classes 3, class 2 absent: weight 0, no division by zero.
    x, y = _clusters([[0, 0], [4, 0]], 20)
    head = dino.train_linear(x, y, 3)
    p = dino.predict(head, x)
    assert p.shape == (40, 3)
    assert np.isfinite(p).all()
    assert (p.argmax(axis=1) != 2).all()
    assert (p.argmax(axis=1) == y).all()


def test_train_linear_is_seeded():
    x, y = _clusters([[0, 0, 0], [2, 1, 0], [0, 2, 1]], 15, spread=1.0)
    probe = np.random.default_rng(5).normal(size=(30, 3)).astype(np.float32)
    a = dino.predict(dino.train_linear(x, y, 3, seed=3), probe)
    b = dino.predict(dino.train_linear(x, y, 3, seed=3), probe)
    np.testing.assert_array_equal(a, b)
    c = dino.predict(dino.train_linear(x, y, 3), probe)
    d = dino.predict(dino.train_linear(x, y, 3), probe)
    np.testing.assert_array_equal(c, d)


def test_train_linear_constant_feature_gets_std_1():
    x, y = _clusters([[0, 0], [4, 4]], 20)
    x = np.concatenate([x, np.full((40, 1), 7.0, dtype=np.float32)], axis=1)
    head = dino.train_linear(x, y, 2)
    std = np.asarray(head["std"], dtype=float).ravel()
    mean = np.asarray(head["mean"], dtype=float).ravel()
    assert std[2] == 1.0
    assert mean[2] == pytest.approx(7.0)
    # A value the training set never had: finite probabilities, not inf / nan.
    probe = x[:5].copy()
    probe[:, 2] = 8.0
    p = dino.predict(head, probe)
    assert np.isfinite(p).all()
    np.testing.assert_allclose(p.sum(axis=1), 1.0, atol=1e-5)
    assert (p.argmax(axis=1) == y[:5]).all()


def test_predict_rows_sum_to_one():
    x, y = _clusters([[0, 0, 0], [3, 0, 0], [0, 3, 0], [0, 0, 3], [3, 3, 3]], 8)
    head = dino.train_linear(x, y, 5, steps=50)
    probe = np.random.default_rng(1).normal(scale=4, size=(17, 3)).astype(np.float32)
    p = dino.predict(head, probe)
    assert p.shape == (17, 5)
    assert (p >= 0).all() and np.isfinite(p).all()
    np.testing.assert_allclose(p.sum(axis=1), 1.0, atol=1e-5)


# --- apply_rules / facing_mask ---------------------------------------------------


@pytest.mark.parametrize("hold_type, facing, expected", [
    ("macro", "up", "none"),
    ("macro", None, "none"),
    ("volume", "down", "none"),
    ("volume", "none", "none"),
    ("pinch", "side", None),
    ("pinch", "vertical", None),
    ("jug", "up", "up"),
    ("crimp", "none", "none"),
    ("rail", None, None),
    ("jib", "down", "down"),
    ("sloper", "side", "side"),
])
def test_apply_rules(hold_type, facing, expected):
    assert dino.apply_rules([hold_type], [facing]) == [expected]


def test_apply_rules_is_per_row():
    assert dino.apply_rules(["jug", "macro", "pinch", "pocket"], ["down", "up", "up", "side"]) == \
        ["down", "none", None, "side"]


@pytest.mark.parametrize("hold_type, facing, expected", [
    ("jug", "up", True),
    ("crimp", "side", True),
    ("rail", "down", True),
    ("sloper", "none", True),       # "none" is in COARSE
    ("pocket", None, False),
    ("jug", "up-left", False),      # fine scale isn't COARSE
    ("jug", "vertical", False),
    ("pinch", "vertical", False),
    ("pinch", "up", False),
    ("jib", "up", False),
    ("macro", "none", False),
    ("volume", "none", False),
])
def test_facing_mask(hold_type, facing, expected):
    m = dino.facing_mask([hold_type], [facing])
    assert m.dtype == bool and m.shape == (1,)
    assert bool(m[0]) is expected


def test_facing_mask_is_per_row():
    m = dino.facing_mask(["jug", "jib", "crimp", "volume"], ["up", "up", None, "none"])
    assert m.tolist() == [True, False, False, False]


# --- fit / run -------------------------------------------------------------------

# Six well-separated clusters (cluster c at 5·e_c in 6-D):
#   0 "A": 10 jug facing up, and 30 jib facing down (jib isn't trained for facing)
#   1 "C": 30 jug up      2 "B": 20 crimp side     3 "D": 15 macro none
#   4 "E": 10 pinch vertical                         5 "F": 10 volume none
# The facing head sees only the 60 jug/crimp rows (up 40, side 20), so at A
# it says "up". Had it seen the jib rows it would say "down" at A: with class
# weights, down's 30 rows there carry N/4 against up's 10/40 · N/4.
CLUSTERS = [
    [("jug", "up", 10), ("jib", "down", 30)],
    [("jug", "up", 30)],
    [("crimp", "side", 20)],
    [("macro", "none", 15)],
    [("pinch", "vertical", 10)],
    [("volume", "none", 10)],
]


def _fit_data(seed=0):
    rng = np.random.default_rng(seed)
    xs, types, facings, cluster = [], [], [], []
    for c, rows in enumerate(CLUSTERS):
        centre = np.zeros(6)
        centre[c] = 5.0
        for t, f, n in rows:
            xs.append(rng.normal(centre, 0.3, size=(n, 6)))
            types += [t] * n
            facings += [f] * n
            cluster += [c] * n
    return np.concatenate(xs).astype(np.float32), types, facings, np.array(cluster)


def _centre(c):
    v = np.zeros((1, 6), dtype=np.float32)
    v[0, c] = 5.0
    return v


@pytest.fixture(scope="module")
def fitted():
    x, types, facings, cluster = _fit_data()
    return dino.fit(x, types, facings), x, types, facings, cluster


def test_fit_returns_two_heads(fitted):
    heads = fitted[0]
    assert len(heads) == 2
    for head in heads:
        assert {"mean", "std", "layer"} <= set(head)


def test_fit_facing_head_only_sees_mask_rows(fitted):
    heads, x, types, facings, _ = fitted
    # Control: a head trained on every row with a coarse facing says "down" at A.
    rows = [i for i, f in enumerate(facings) if f in dino.COARSE]
    y = np.array([dino.COARSE.index(facings[i]) for i in rows])
    leaky = dino.train_linear(x[rows], y, len(dino.COARSE))
    assert dino.COARSE[dino.predict(leaky, _centre(0))[0].argmax()] == "down"

    [a] = dino.run(heads, _centre(0))
    assert a["type"] in ("jug", "jib")
    assert a["facing_coarse"] == "up", "the jib rows' 'down' must not reach the facing head"
    # "down" was only on non-mask rows, so the head never gives it.
    assert all(r["facing_coarse"] != "down" for r in dino.run(heads, x))


def test_fit_type_head_sees_every_row(fitted):
    heads = fitted[0]
    got = [dino.run(heads, _centre(c))[0]["type"] for c in (1, 2, 3, 4, 5)]
    assert got == ["jug", "crimp", "macro", "pinch", "volume"]


def test_run_outputs_per_row_with_rules(fitted):
    heads, x, types, facings, cluster = fitted
    out = dino.run(heads, x)
    assert len(out) == len(x)
    for r in out:
        assert set(r) == {"type", "type_p", "facing_coarse", "facing_p"}
    by = {c: dino.run(heads, _centre(c))[0] for c in range(6)}
    assert by[1]["facing_coarse"] == "up" and by[2]["facing_coarse"] == "side"
    assert by[3]["facing_coarse"] == "none" and by[3]["facing_p"] is None    # macro
    assert by[4]["facing_coarse"] is None and by[4]["facing_p"] is None      # pinch
    assert by[5]["facing_coarse"] == "none" and by[5]["facing_p"] is None    # volume


def test_run_probabilities(fitted):
    heads, x, *_ = fitted
    out = dino.run(heads, x)
    type_p = dino.predict(heads[0], x).max(axis=1)
    facing_p = dino.predict(heads[1], x).max(axis=1)
    # The values may be rounded for the pre-label file: 2 decimals allowed.
    for i, r in enumerate(out):
        assert r["type_p"] == pytest.approx(float(type_p[i]), abs=5e-3)
        if r["type"] in ("macro", "volume", "pinch"):
            assert r["facing_p"] is None
        else:
            # Assumed: facing_p is the facing head's top probability, as type_p is the type head's.
            assert r["facing_p"] == pytest.approx(float(facing_p[i]), abs=5e-3)


def test_run_rules_follow_the_predicted_type():
    # Whatever the facing head says, a predicted macro/volume gets "none" and a pinch None.
    x, types, facings, _ = _fit_data(seed=1)
    out = dino.run(dino.fit(x, types, facings), x)
    for r in out:
        if r["type"] in ("macro", "volume"):
            assert r["facing_coarse"] == "none"
        elif r["type"] == "pinch":
            assert r["facing_coarse"] is None
        else:
            assert r["facing_coarse"] in dino.COARSE


# --- out_of_fold -----------------------------------------------------------------


def _paired_groups(n_groups=12, k=3, rows=3):
    """Groups in pairs (g, h) that fall in different folds. Each pair has its own
    one-hot feature; g's rows are jug, h's crimp. A model that never saw g (its
    fold held out) but saw h says crimp for g, and the other way round: so a
    correct out-of-fold prediction is always the *opposite* of the row's label.
    A model that saw the row's group has both labels at that point (a tie)."""
    groups = [f"wall{i:02d}" for i in range(n_groups)]
    folds = dict(zip(groups, group_folds(groups, k)))
    buckets = {}
    for g in groups:
        buckets.setdefault(folds[g], []).append(g)
    pairs = []
    while sum(len(b) > 0 for b in buckets.values()) >= 2:
        a, b = sorted(buckets, key=lambda f: -len(buckets[f]))[:2]
        pairs.append((buckets[a].pop(), buckets[b].pop()))
    assert len(pairs) >= 4, "need several cross-fold pairs"
    dim = len(pairs)
    x, types, facings, row_groups = [], [], [], []
    for p, (g, h) in enumerate(pairs):
        for group, label in ((g, "jug"), (h, "crimp")):
            for _ in range(rows):
                v = np.zeros(dim, dtype=np.float32)
                v[p] = 1.0
                x.append(v)
                types.append(label)
                facings.append("up")
                row_groups.append(group)
    return np.stack(x), types, facings, row_groups


def test_out_of_fold_never_predicts_with_a_model_that_saw_the_group():
    x, types, facings, groups = _paired_groups()
    out = dino.out_of_fold(x, types, facings, groups, k=3)
    assert len(out) == len(x)
    for r in out:
        assert set(r) == {"type", "type_p", "facing_coarse", "facing_p"}
    predicted = [r["type"] for r in out]
    flipped = {"jug": "crimp", "crimp": "jug"}
    assert predicted == [flipped[t] for t in types]


def test_out_of_fold_default_k_is_5():
    x, types, facings, groups = _paired_groups(n_groups=20, k=5)
    out = dino.out_of_fold(x, types, facings, groups)
    flipped = {"jug": "crimp", "crimp": "jug"}
    assert [r["type"] for r in out] == [flipped[t] for t in types]


# --- features --------------------------------------------------------------------


def test_features_are_embedding_log_size_and_volume_flag():
    records = [
        {"id": "a", "rel_size": 2.0, "detector_class": "HOLD"},
        {"id": "b", "rel_size": None, "detector_class": "VOLUME"},
        {"id": "c", "rel_size": 0.5, "detector_class": "VOLUME"},
    ]
    emb = np.arange(12, dtype=np.float32).reshape(3, 4) / 10
    f = np.asarray(dino.features(records, emb), dtype=float)
    expected = np.array([
        [0.0, 0.1, 0.2, 0.3, math.log(2.0), 0.0],
        [0.4, 0.5, 0.6, 0.7, 0.0, 1.0],
        [0.8, 0.9, 1.0, 1.1, math.log(0.5), 1.0],
    ])
    assert f.shape == (3, 6)
    np.testing.assert_allclose(f, expected, atol=1e-6)
