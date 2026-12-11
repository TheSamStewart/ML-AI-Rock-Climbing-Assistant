"""DEV ONLY - the first local hold classifier (#43, slice 4a): DINOv2 ViT-S/14
embeds each hold's crop, and a linear layer predicts type and coarse facing.

v1 trains on the CVAT human labels only. It's scored on CVAT (5 folds by
photo) and on the labelled field captures next to Haiku, then pre-labels every
record in datasets/merged/holds.jsonl for the human's review.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 4a".
Run from backend/ after training.hold_dataset:
    uv run python -m training.dino
"""

import json
import math
import tempfile
from pathlib import Path

import numpy as np
import torch
from PIL import Image

from accuracy_checks import hold_type_metrics as metrics
from training.hold_dataset import BACKEND, CAPTURES, DATASETS, OUT, _open, coarse_facing, group_folds, square_crop_box
from wall_analysis.hold_type_defs import HOLD_TYPES

MODEL = "dinov2_vits14"
EMBEDDINGS = DATASETS / "merged" / f"embeddings_{MODEL}.npz"
PRELABELS = DATASETS / "merged" / "prelabels_v1.jsonl"
WEIGHTS = BACKEND / "models" / "hold_head_v1.pt"
HAIKU = Path(tempfile.gettempdir()) / "eval_hold_type"
COARSE = ("up", "side", "down", "none")
SIZE = 224   #DINOv2's training resolution; a multiple of its 14 px patch
#ImageNet statistics, which DINOv2 was trained with.
MEAN = torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)
STD = torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)


def load_records() -> list[dict]:
    return [json.loads(line) for line in OUT.read_text(encoding="utf-8").splitlines()]


def embed(records: list[dict]) -> np.ndarray:
    """(n, 384) DINOv2 CLS embeddings, cached by record id; each image is opened once."""
    cache = dict(np.load(EMBEDDINGS)) if EMBEDDINGS.exists() else {}
    cached = {i: v for i, v in zip(cache.get("ids", []), cache.get("emb", []))}
    todo = [r for r in records if r["id"] not in cached]
    if todo:
        model = torch.hub.load("facebookresearch/dinov2", MODEL).eval()
        by_image: dict[str, list[dict]] = {}
        for r in todo:
            by_image.setdefault(r["image"], []).append(r)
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
                for r in recs:
                    crop = im.crop(square_crop_box(r["box"], *im.size)).resize((SIZE, SIZE), Image.Resampling.BICUBIC)
                    x = torch.from_numpy(np.asarray(crop, dtype=np.float32) / 255).permute(2, 0, 1)
                    batch.append((x - MEAN) / STD)
                    batch_ids.append(r["id"])
                    if len(batch) == 64:
                        flush()
            if n % 200 == 0:
                print(f"  embedded {len(cached)} of {len(records)}", flush=True)
        if batch:
            flush()
        ids = list(cached)
        np.savez(EMBEDDINGS, ids=np.array(ids), emb=np.stack([cached[i] for i in ids]))
    return np.stack([cached[r["id"]] for r in records])


def features(records: list[dict], emb: np.ndarray) -> np.ndarray:
    """[embedding, log relative size, detector says VOLUME]. A missing size
    (pre-cropped images) is log(1) = 0, the median hold."""
    size = np.array([math.log(r["rel_size"]) if r["rel_size"] else 0.0 for r in records])
    volume = np.array([r["detector_class"] == "VOLUME" for r in records], dtype=float)
    return np.hstack([emb, size[:, None], volume[:, None]]).astype(np.float32)


def train_linear(x: np.ndarray, y: np.ndarray, n_classes: int, steps: int = 300) -> dict:
    """Softmax regression on standardised features, each class weighted by
    1 / its count so rare types count as much as jugs. Full batch, Adam."""
    mean, std = x.mean(0), x.std(0) + 1e-6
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


def _apply_rules(types: list[str], facings: list[str | None]) -> list[str | None]:
    """Facing rules by type: macro and volume are none; v1 can't give a pinch's axis."""
    return ["none" if t in ("macro", "volume") else None if t == "pinch" else f for t, f in zip(types, facings)]


def fit(x: np.ndarray, types: list[str], facings: list[str | None]) -> tuple[dict, dict]:
    y_type = np.array([HOLD_TYPES.index(t) for t in types])
    has_facing = np.array([f in COARSE for f in facings])
    y_facing = np.array([COARSE.index(f) for f in facings if f in COARSE])
    return (train_linear(x, y_type, len(HOLD_TYPES)),
            train_linear(x[has_facing], y_facing, len(COARSE)))


def run(heads: tuple[dict, dict], x: np.ndarray) -> list[dict]:
    pt, pf = predict(heads[0], x), predict(heads[1], x)
    types = [HOLD_TYPES[i] for i in pt.argmax(1)]
    facings = _apply_rules(types, [COARSE[i] for i in pf.argmax(1)])
    return [{"type": t, "type_p": round(float(a.max()), 3), "facing_coarse": f,
             "facing_p": round(float(b.max()), 3) if f is not None else None}
            for t, f, a, b in zip(types, facings, pt, pf)]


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
    train = [i for i, r in enumerate(records) if r["source"] == "cvat" and r["label_source"] == "human"]
    tr = [records[i] for i in train]

    #CVAT, 5 folds by photo: each photo is predicted by a model that never saw it.
    folds = group_folds([r["group"] for r in tr], 5)
    oof: dict[int, dict] = {}
    for k in range(5):
        fit_idx = [train[j] for j in range(len(train)) if folds[j] != k]
        test_idx = [train[j] for j in range(len(train)) if folds[j] == k]
        heads = fit(x[fit_idx], [records[i]["type"] for i in fit_idx], [records[i]["facing_coarse"] for i in fit_idx])
        oof.update(zip(test_idx, run(heads, x[test_idx])))
    _report("\nCVAT, 5 folds by photo",
            {i: (records[i]["type"], None) for i in train},
            {i: {"type": oof[i]["type"], "confidence": oof[i]["type_p"]} for i in train},
            {i: records[i]["facing_coarse"] for i in train
             if records[i]["facing_coarse"] in COARSE and records[i]["type"] not in ("volume", "macro", "jib", "pinch")},
            {i: oof[i]["facing_coarse"] for i in train})

    #Field captures: trained on all of CVAT, scored next to Haiku on the same holds.
    heads = fit(x[train], [r["type"] for r in tr], [r["facing_coarse"] for r in tr])
    WEIGHTS.parent.mkdir(exist_ok=True)
    torch.save({"model": MODEL, "types": HOLD_TYPES, "facings": COARSE, "heads": heads}, WEIGHTS)
    all_pred = run(heads, x)
    truth, facing_truth = _field_truth()
    field = {_field_key(r): p for r, p in zip(records, all_pred) if r["source"] == "field"}
    _report("\nField captures, DINOv2 v1", truth,
            {k: {"type": p["type"], "confidence": p["type_p"]} for k, p in field.items()},
            facing_truth, {k: p["facing_coarse"] for k, p in field.items()})
    haiku, haiku_facing = {}, {}
    for capture in {k[0] for k in truth}:
        path = HAIKU / capture / "result.json"
        if path.exists():
            result = json.loads(path.read_text(encoding="utf-8"))
            haiku.update({(capture, i): p for i, p in metrics.predictions_from_result(result).items()})
            haiku_facing.update({(capture, i): coarse_facing(f) for i, f in metrics.facings_from_result(result).items()})
    if haiku:
        _report(f"Field captures, Haiku sheets ({HAIKU})", truth, haiku, facing_truth, haiku_facing)

    #Pre-labels: out-of-fold for CVAT, so a disagreement isn't the model repeating its training label.
    with PRELABELS.open("w", encoding="utf-8") as f:
        for i, (r, p) in enumerate(zip(records, all_pred)):
            p = oof.get(i, p)
            f.write(json.dumps({"id": r["id"], **p, "disagrees": p["type"] not in (r["type"], r["type2"])}) + "\n")
    print(f"\npre-labels -> {PRELABELS.relative_to(BACKEND).as_posix()}; weights -> {WEIGHTS.relative_to(BACKEND).as_posix()}")


if __name__ == "__main__":
    main()
