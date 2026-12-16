"""DEV ONLY - the first local hold classifier (#43, slices 4a-4b): DINOv2 ViT-S/14
embeds each hold's crop, and a linear layer predicts type and coarse facing.

v1 trains on the CVAT human labels only, leaving out holds the human flagged
and hasn't corrected yet. It's scored on CVAT (5 folds by photo) and on the
labelled field captures next to Haiku, then pre-labels every record in
datasets/merged/holds.jsonl for the human's review.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 4b".
Run from backend/ after training.hold_dataset:
    uv run python -m training.dino
"""

import json
import math
import tempfile
from pathlib import Path

import numpy as np
import torch

from accuracy_checks import hold_type_metrics as metrics
from training.hold_dataset import (BACKEND, CAPTURES, COARSE, CROP_PAD, DATASETS, OUT, _open, box_key,
                                   coarse_facing, group_folds, square_crop)
from wall_analysis.hold_type_defs import HOLD_TYPES

MODEL = "dinov2_vits14"
SIZE = 224   #DINOv2's training resolution; a multiple of its 14 px patch
#Keyed by crop (image and box); the name carries the crop settings ("fit" =
#square_crop at one scale per box, padded to square; "pad" = CROP_PAD), so
#changing them starts a new cache.
EMBEDDINGS = DATASETS / "merged" / f"embeddings_{MODEL}_fit{SIZE}_pad{CROP_PAD:g}.npz"
#v1b: v1 retrained after the slice 4b fixes. Each version keeps its own files.
VERSION = "v1b"
PRELABELS = DATASETS / "merged" / f"prelabels_{VERSION}.jsonl"
WEIGHTS = BACKEND / "models" / f"hold_head_{VERSION}.pt"
HAIKU = Path(tempfile.gettempdir()) / "eval_hold_type"
#Types whose facing is trained and scored: jib facings are unreliable to read,
#macro and volume are always none, and a pinch has an axis instead.
NO_FACING = ("jib", "macro", "volume", "pinch")
#ImageNet statistics, which DINOv2 was trained with.
MEAN = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)


def load_records() -> list[dict]:
    return [json.loads(line) for line in OUT.read_text(encoding="utf-8").splitlines()]


def embed(records: list[dict]) -> np.ndarray:
    """(n, 384) DINOv2 CLS embeddings, cached by crop; each image is opened once.
    The saved cache holds only these records' crops, so it doesn't grow with
    every outline that has since changed."""
    cache = dict(np.load(EMBEDDINGS)) if EMBEDDINGS.exists() else {}
    cached = {i: v for i, v in zip(cache.get("ids", []), cache.get("emb", []))}
    keys = [box_key(r["image"], r["box"]) for r in records]
    todo = [(k, r) for k, r in zip(keys, records) if k not in cached]
    if todo:
        model = torch.hub.load("facebookresearch/dinov2", MODEL).eval()
        by_image: dict[str, list[tuple[str, dict]]] = {}
        for k, r in todo:
            by_image.setdefault(r["image"], []).append((k, r))
        batch_ids, batch = [], []

        def flush():
            with torch.inference_mode():
                out = model(torch.stack(batch)).numpy()
            cached.update(zip(batch_ids, out))
            batch_ids.clear()
            batch.clear()

        for n, (image, recs) in enumerate(by_image.items()):
            with _open(BACKEND / image) as im:
                im = im.convert("RGB")
                for k, r in recs:
                    crop = square_crop(im, r["box"], SIZE)
                    x = torch.from_numpy(np.asarray(crop, dtype=np.float32) / 255).permute(2, 0, 1)
                    batch.append((x - MEAN) / STD)
                    batch_ids.append(k)
                    if len(batch) == 64:
                        flush()
            if n % 200 == 0:
                print(f"  embedded {len(cached)} of {len(records)}", flush=True)
        if batch:
            flush()
    if todo or len(cached) > len(set(keys)):
        ids = list(dict.fromkeys(keys))
        np.savez(EMBEDDINGS, ids=np.array(ids), emb=np.stack([cached[i] for i in ids]))
    #Caches made with other crop settings can't be reused.
    for old in EMBEDDINGS.parent.glob(f"embeddings_{MODEL}_*.npz"):
        if old != EMBEDDINGS:
            old.unlink()
    return np.stack([cached[k] for k in keys])


def features(records: list[dict], emb: np.ndarray) -> np.ndarray:
    """[embedding, log relative size, detector says VOLUME]. A missing size
    (pre-cropped images) is log(1) = 0, the median hold."""
    size = np.array([math.log(r["rel_size"]) if r["rel_size"] else 0.0 for r in records])
    volume = np.array([r["detector_class"] == "VOLUME" for r in records], dtype=float)
    return np.hstack([emb, size[:, None], volume[:, None]]).astype(np.float32)


def train_linear(x: np.ndarray, y: np.ndarray, n_classes: int, steps: int = 300, seed: int = 0) -> dict:
    """Softmax regression on standardised features, each class weighted by
    1 / its count so rare types count as much as jugs. Full batch, Adam;
    seeded, so a run repeats exactly."""
    torch.manual_seed(seed)
    mean, std = x.mean(0), x.std(0)
    #A feature that never varies in training is left unscaled, not divided by ~0.
    #float32 rounding leaves a constant column a std of about 1e-7 of its size
    #(not exactly 0), so the floor is relative to the column's mean.
    std = np.where(std > 1e-6 * np.maximum(1.0, np.abs(mean)), std, 1.0).astype(x.dtype)
    xt = torch.from_numpy((x - mean) / std)
    yt = torch.from_numpy(y).long()
    counts = np.bincount(y, minlength=n_classes)
    weight = torch.tensor([len(y) / (n_classes * c) if c else 0.0 for c in counts], dtype=torch.float32)
    layer = torch.nn.Linear(x.shape[1], n_classes)
    opt = torch.optim.Adam(layer.parameters(), lr=1e-2, weight_decay=1e-3)
    for _ in range(steps):
        opt.zero_grad()
        torch.nn.functional.cross_entropy(layer(xt), yt, weight=weight).backward()
        opt.step()
    return {"mean": mean, "std": std, "layer": layer}


def predict(head: dict, x: np.ndarray) -> np.ndarray:
    """(n, classes) probabilities."""
    with torch.inference_mode():
        return torch.softmax(head["layer"](torch.from_numpy((x - head["mean"]) / head["std"])), 1).numpy()


def apply_rules(types: list[str], facings: list[str | None]) -> list[str | None]:
    """Facing rules by type: macro and volume are none; v1 can't give a pinch's axis."""
    return ["none" if t in ("macro", "volume") else None if t == "pinch" else f for t, f in zip(types, facings)]


def facing_mask(types: list[str], facings: list[str | None]) -> np.ndarray:
    """Which holds the facing head trains on: a coarse facing, on a type whose facing is scored."""
    return np.array([t not in NO_FACING and f in COARSE for t, f in zip(types, facings)], dtype=bool)


def fit(x: np.ndarray, types: list[str], facings: list[str | None]) -> tuple[dict, dict]:
    y_type = np.array([HOLD_TYPES.index(t) for t in types])
    keep = facing_mask(types, facings)
    y_facing = np.array([COARSE.index(f) for f, k in zip(facings, keep) if k])
    return (train_linear(x, y_type, len(HOLD_TYPES)),
            train_linear(x[keep], y_facing, len(COARSE)))


def run(heads: tuple[dict, dict], x: np.ndarray) -> list[dict]:
    """Type and coarse facing per row. facing_p is None where a rule, not the
    head, set the facing."""
    pt, pf = predict(heads[0], x), predict(heads[1], x)
    types = [HOLD_TYPES[i] for i in pt.argmax(1)]
    facings = apply_rules(types, [COARSE[i] for i in pf.argmax(1)])
    return [{"type": t, "type_p": round(float(a.max()), 3), "facing_coarse": f,
             "facing_p": None if t in ("macro", "volume", "pinch") else round(float(b.max()), 3)}
            for t, f, a, b in zip(types, facings, pt, pf)]


def out_of_fold(x: np.ndarray, types: list[str], facings: list[str | None], groups: list[str],
                k: int = 5) -> list[dict]:
    """run() for every row, each from heads trained on the other k-1 folds
    (folds by group), so no row is predicted by a model that saw its photo."""
    folds = np.array(group_folds(groups, k))
    out: list[dict] = [{}] * len(types)
    for f in range(k):
        test, train = np.flatnonzero(folds == f), np.flatnonzero(folds != f)
        heads = fit(x[train], [types[i] for i in train], [facings[i] for i in train])
        for i, p in zip(test, run(heads, x[test])):
            out[i] = p
    return out


def _field_truth() -> tuple[dict, dict]:
    """The human's types and coarse facings on the field captures, keyed (capture, id)."""
    truth, facing = {}, {}
    for folder in sorted(CAPTURES.iterdir()):
        path = folder / "hold_types.json"
        if folder.name in metrics.RESHOTS or not path.exists():
            continue
        labels = json.loads(path.read_text(encoding="utf-8"))
        t, _ = metrics.truth_from_labels(labels)
        truth.update({(folder.name, i): v for i, v in t.items()})
        f, _ = metrics.orientation_from_labels(labels)
        facing.update({(folder.name, i): coarse_facing(v) for i, v in f.items() if coarse_facing(v) in COARSE})
    return truth, facing


def _field_key(record: dict) -> tuple[str, int]:
    return record["group"], int(record["id"].rsplit("#", 1)[1])


def _report(name: str, truth: dict, pred: dict, facing_truth: dict, facing_pred: dict) -> None:
    print(metrics.format_score(metrics.score(truth, pred), name))
    f = metrics.score_facing(facing_truth, facing_pred)
    print(f"  coarse facing (up / side / down / none; volumes, macros, jibs and pinches left out): "
          f"{metrics.pct(f['accuracy'])} of {f['n']}")


def main() -> None:
    records = load_records()
    print(f"embedding {len(records)} crops with {MODEL} (cached in {EMBEDDINGS.name})")
    x = features(records, embed(records))
    #CVAT human labels, less holds flagged wrong type or outline and not yet
    #corrected, and holds the human found aren't holds.
    train = [i for i, r in enumerate(records) if r["source"] == "cvat" and r["label_source"] == "human"
             and r["type"] in HOLD_TYPES and not {"type", "outline"} & set(r["flags"])]
    tr = [records[i] for i in train]
    types = [r["type"] for r in tr]
    facings = [None if "direction" in r["flags"] else r["facing_coarse"] for r in tr]
    counts = {f: sum(1 for g, k in zip(facings, facing_mask(types, facings)) if k and g == f) for f in COARSE}
    print(f"training on {len(tr)} CVAT holds; facing examples {counts}")

    #CVAT, 5 folds by photo: each photo is predicted by a model that never saw it.
    oof = dict(zip(train, out_of_fold(x[train], types, facings, [r["group"] for r in tr])))
    _report("\nCVAT, 5 folds by photo",
            {i: (records[i]["type"], None) for i in train},
            {i: {"type": oof[i]["type"], "confidence": oof[i]["type_p"]} for i in train},
            {i: f for i, f, k in zip(train, facings, facing_mask(types, facings)) if k},
            {i: oof[i]["facing_coarse"] for i in train})

    #Field captures: trained on all of CVAT, scored next to Haiku on the same holds.
    heads = fit(x[train], types, facings)
    WEIGHTS.parent.mkdir(exist_ok=True)
    torch.save({"model": MODEL, "types": HOLD_TYPES, "facings": COARSE, "heads": heads}, WEIGHTS)
    all_pred = run(heads, x)
    truth, facing_truth = _field_truth()
    field = {_field_key(r): p for r, p in zip(records, all_pred) if r["source"] == "field"}
    _report(f"\nField captures, DINOv2 {VERSION}", truth,
            {k: {"type": p["type"], "confidence": p["type_p"]} for k, p in field.items()},
            facing_truth, {k: p["facing_coarse"] for k, p in field.items()})
    #Haiku only where its answers were saved, on the same holds as DINOv2 there.
    haiku, haiku_facing, covered = {}, {}, set()
    for capture in sorted({k[0] for k in truth}):
        path = HAIKU / capture / "result.json"
        if path.exists():
            covered.add(capture)
            result = json.loads(path.read_text(encoding="utf-8"))
            haiku.update({(capture, i): p for i, p in metrics.predictions_from_result(result).items()})
            haiku_facing.update({(capture, i): coarse_facing(f) for i, f in metrics.facings_from_result(result).items()})
    if covered:
        on = lambda d: {k: v for k, v in d.items() if k[0] in covered}
        _report(f"Field captures, Haiku sheets, slice 2 prompt ({len(covered)} captures with saved answers in {HAIKU})",
                on(truth), haiku, on(facing_truth), haiku_facing)
        if covered != {k[0] for k in truth}:
            _report(f"Field captures, DINOv2 {VERSION}, the same captures", on(truth),
                    {k: {"type": p["type"], "confidence": p["type_p"]} for k, p in on(field).items()},
                    on(facing_truth), {k: p["facing_coarse"] for k, p in on(field).items()})

    #Pre-labels: out-of-fold for CVAT, so a disagreement isn't the model repeating its training label.
    with PRELABELS.open("w", encoding="utf-8") as f:
        for i, (r, p) in enumerate(zip(records, all_pred)):
            p = oof.get(i, p)
            f.write(json.dumps({"id": r["id"], **p, "disagrees": p["type"] not in (r["type"], r["type2"])}) + "\n")
    print(f"\npre-labels -> {PRELABELS.relative_to(BACKEND).as_posix()}; weights -> {WEIGHTS.relative_to(BACKEND).as_posix()}")


if __name__ == "__main__":
    main()
