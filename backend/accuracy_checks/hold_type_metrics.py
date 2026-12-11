"""DEV ONLY - scoring for the hold type eval (#43, slice 2): a classifier's
types against the human's labels, and agreement between two sets of types.
Pure functions; eval_hold_type.py does the I/O.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 2, scoring"
and "Contracts: slice 2, facing and turned scoring".
"""

from collections import Counter

from wall_analysis.hold_type_defs import FACINGS, HOLD_TYPES, PINCH_AXES, facing_allowed

#Every value a facing can take: the 8 directions, none, and a pinch's axis.
_ALL_FACINGS = (*FACINGS, *PINCH_AXES)

#Re-shots of 173154's wall (spec Decisions, "Duplicates are labelled once"):
#left out everywhere, so the same holds aren't scored or trained on twice.
RESHOTS = ("2026-11-18_173256_39de9e4b", "2026-11-18_173344_9ee79fae")

#Confidence bands for "accuracy by confidence band" (AC 3): [low, high).
BANDS = ((0.0, 0.5), (0.5, 0.8), (0.8, 1.01))


def truth_from_labels(label_file: dict) -> tuple[dict[int, tuple[str, str | None]], Counter]:
    """{id: (type, type2)} for every hold the human typed, plus counts of the
    rest: "unclear", "not_a_hold" and "unlabelled" (no type, no flag)."""
    truth: dict[int, tuple[str, str | None]] = {}
    other = Counter()
    for key, h in (label_file.get("holds") or {}).items():
        if h.get("type") in HOLD_TYPES:
            t2 = h.get("type2") if h.get("type2") in HOLD_TYPES and h.get("type2") != h.get("type") else None
            truth[int(key)] = (h["type"], t2)
        elif h.get("flag") in ("unclear", "not_a_hold"):
            other[h["flag"]] += 1
        else:
            other["unlabelled"] += 1
    return truth, other


def predictions_from_result(result: dict) -> dict[int, dict]:
    """{id: {"type", "confidence"}} from a classify() result."""
    out = {}
    for t in result.get("types") or []:
        if isinstance(t, dict) and isinstance(t.get("id"), int):
            out[t["id"]] = {
                "type": t.get("type") if t.get("type") in HOLD_TYPES else None,
                "confidence": t.get("confidence"),
            }
    return out


def _band(conf) -> str:
    if not isinstance(conf, (int, float)) or isinstance(conf, bool):
        return "none"
    for lo, hi in BANDS:
        if lo <= conf < hi:
            return f"{lo:g}-{min(hi, 1):g}"
    return "none"


def score(truth: dict[int, tuple[str, str | None]], pred: dict[int, dict]) -> dict:
    """Scores the predictions on the holds in `truth` (holds the human didn't
    type are left out).

    A prediction is correct if it equals the human's type or second type
    ("lenient", the headline, as a sloping pinch called a sloper isn't wrong);
    "strict" counts the first type only. A hold with no prediction, or a None
    type, is wrong and counts against coverage. Per-class precision and recall
    and the confusion matrix use the human type the prediction matched (its
    first type when it matched neither)."""
    n = len(truth)
    correct = strict = covered = 0
    confusion: dict[str, Counter] = {}
    bands: dict[str, list[int]] = {}
    for hold_id, (t, t2) in truth.items():
        p = (pred.get(hold_id) or {}).get("type")
        conf = (pred.get(hold_id) or {}).get("confidence")
        ok = p is not None and p in (t, t2)
        correct += ok
        strict += p is not None and p == t
        covered += p is not None
        actual = p if ok else t
        confusion.setdefault(actual, Counter())[p or "?"] += 1
        b = bands.setdefault(_band(conf) if p is not None else "none", [0, 0])
        b[0] += 1
        b[1] += ok

    per_class = {}
    f1s = []
    for c in HOLD_TYPES:
        tp = confusion.get(c, Counter())[c]
        support = sum(confusion.get(c, Counter()).values())
        predicted = sum(row[c] for row in confusion.values())
        if not support and not predicted:
            continue
        precision = tp / predicted if predicted else None
        recall = tp / support if support else None
        f1 = (2 * precision * recall / (precision + recall)) if precision and recall else 0.0
        per_class[c] = {"precision": precision, "recall": recall, "f1": f1, "support": support, "predicted": predicted}
        f1s.append(f1)

    return {
        "n": n,
        "accuracy": correct / n if n else None,
        "accuracy_strict": strict / n if n else None,
        "coverage": covered / n if n else None,
        "macro_f1": sum(f1s) / len(f1s) if f1s else None,
        "per_class": per_class,
        "confusion": {k: dict(v) for k, v in confusion.items()},
        "bands": {k: {"n": v[0], "accuracy": v[1] / v[0]} for k, v in sorted(bands.items())},
    }


def orientation_from_labels(label_file: dict) -> tuple[dict[int, str], set[int]]:
    """{id: facing} for typed holds whose facing follows the rules for their
    type, and the ids the human ticked "turned". Volumes and macros are left
    out (always none by rule, so scoring them would inflate the result), and so
    are jibs (not scored, human 2026-12-11)."""
    facings: dict[int, str] = {}
    turned: set[int] = set()
    for key, h in (label_file.get("holds") or {}).items():
        if h.get("type") not in HOLD_TYPES:
            continue
        if h["type"] not in ("volume", "macro", "jib") and facing_allowed(h["type"], h.get("facing")):
            facings[int(key)] = h["facing"]
        if h.get("turned") is True:
            turned.add(int(key))
    return facings, turned


def facings_from_result(result: dict) -> dict[int, str | None]:
    """{id: facing} from a classify() result; an unknown facing becomes None."""
    return {t["id"]: t.get("facing") if t.get("facing") in _ALL_FACINGS else None
            for t in result.get("types") or [] if isinstance(t, dict) and isinstance(t.get("id"), int)}


#FACINGS lists the 8 directions clockwise in 45-degree steps, then "none".
_DIRECTIONS = FACINGS[:8]


def _within_45(a: str, b: str) -> bool:
    """Same facing, or two directions one 45-degree step apart; the circle wraps (up-left / up).
    A pinch axis isn't on the circle, so it's within 45 only of itself."""
    if a == b:
        return True
    if a not in _DIRECTIONS or b not in _DIRECTIONS:
        return False
    steps = abs(_DIRECTIONS.index(a) - _DIRECTIONS.index(b)) % 8
    return min(steps, 8 - steps) == 1


def score_facing(truth: dict[int, str], pred: dict[int, str | None]) -> dict:
    """Facing on the holds in `truth`: exact, and within one 45-degree step.
    A missing or None prediction is wrong."""
    n = len(truth)
    exact = near = 0
    confusion: dict[str, Counter] = {}
    for hold_id, f in truth.items():
        p = pred.get(hold_id)
        exact += p == f
        near += p is not None and _within_45(f, p)
        confusion.setdefault(f, Counter())[p or "?"] += 1
    return {
        "n": n,
        "accuracy": exact / n if n else None,
        "within_45": near / n if n else None,
        "confusion": {k: dict(v) for k, v in confusion.items()},
    }


def agreement(a: dict[int, str | None], b: dict[int, str | None]) -> dict:
    """How often two sets of types agree, over ids typed in both."""
    both = [i for i in a if a[i] is not None and b.get(i) is not None]
    same = sum(a[i] == b[i] for i in both)
    return {"n": len(both), "agree": same, "rate": same / len(both) if both else None}


def pct(x) -> str:
    return "  -  " if x is None else f"{x:5.1%}"


def format_score(s: dict, title: str) -> str:
    if not s["n"]:
        return f"{title}: no labelled holds"
    lines = [
        f"{title}: {s['n']} holds | accuracy {pct(s['accuracy'])} (target 95%; first type only {pct(s['accuracy_strict'])}) "
        f"| macro-F1 {s['macro_f1']:.3f} | coverage {pct(s['coverage'])}",
        "  class     precision  recall   F1     truth  predicted",
    ]
    for c, m in s["per_class"].items():
        lines.append(f"  {c:9s} {pct(m['precision'])}     {pct(m['recall'])}  {m['f1']:.2f}  {m['support']:5d}  {m['predicted']:5d}")
    lines.append("  by confidence: " + ", ".join(
        f"{k}: {pct(v['accuracy'])} of {v['n']}" for k, v in s["bands"].items()))
    cols = [c for c in HOLD_TYPES if c in s["confusion"] or any(c in r for r in s["confusion"].values())]
    if any("?" in r for r in s["confusion"].values()):
        cols.append("?")
    lines.append("  confusion (rows = human, columns = predicted):")
    lines.append("            " + " ".join(f"{c[:6]:>6s}" for c in cols))
    for r in [c for c in HOLD_TYPES if c in s["confusion"]]:
        lines.append(f"  {r:9s} " + " ".join(f"{s['confusion'][r].get(c, 0) or '.':>6}" for c in cols))
    return "\n".join(lines)


def format_facing(s: dict, title: str) -> str:
    if not s["n"]:
        return f"{title}: no labelled facings"
    cols = [f for f in _ALL_FACINGS if f in s["confusion"] or any(f in r for r in s["confusion"].values())]
    if any("?" in r for r in s["confusion"].values()):
        cols.append("?")
    lines = [
        f"{title}: {s['n']} holds (volumes, macros and jibs left out) | exact {pct(s['accuracy'])} | within 45 deg {pct(s['within_45'])}",
        "  confusion (rows = human, columns = predicted):",
        "              " + " ".join(f"{c[:7]:>7s}" for c in cols),
    ]
    for r in [f for f in _ALL_FACINGS if f in s["confusion"]]:
        lines.append(f"  {r:11s} " + " ".join(f"{s['confusion'][r].get(c, 0) or '.':>7}" for c in cols))
    return "\n".join(lines)
