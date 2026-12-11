"""DEV ONLY - the merged hold dataset (#43, slice 4a): every source's typed
holds in one format, for training and scoring the local classifier.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 4a" and
"Contracts: slice 3, label mapping". Sources and licences: datasets/README.md.
Run from backend/:
    uv run python -m training.hold_dataset
"""

import json
import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from accuracy_checks.hold_type_metrics import RESHOTS

BACKEND = Path(__file__).resolve().parents[1]
DATASETS = BACKEND / "datasets"
CAPTURES = BACKEND / "field_captures"
OUT = DATASETS / "merged" / "holds.jsonl"

#Earlier sources win when the same photo is in two (see _near_duplicate).
SOURCES = ("field", "cvat", "maine", "patrick", "capstone", "clinbing")
ROBOFLOW_DIRS = {
    "maine": "roboflow-rock-climbing",
    "patrick": "roboflow-climbingholddetection-5pem8",
    "capstone": "roboflow-hold-classification",
    "clinbing": "roboflow-clinbingholdtype",
}
LICENCES = {"field": "own", "cvat": "own", "maine": "MIT", "patrick": "CC BY 4.0",
            "capstone": "CC BY 4.0", "clinbing": "CC BY 4.0"}
#training_8 is the same photo as training_17 (spec, "Left out of the dataset").
CVAT_DUPLICATES = ("training_8.jpg",)

#The "slice 3, label mapping" table: lower-case source class -> (our type, status).
_COMMON = {n: (n, "exact") for n in ("jug", "crimp", "sloper", "pinch", "pocket")}
CLASS_MAP = {
    "cvat": {**_COMMON, "jib": ("jib", "exact"), "edge": ("rail", "exact"), "macro": ("macro", "exact"),
             "volume": ("volume", "exact"), "unknown": (None, "dropped_hold"), "start_tag": (None, "not_a_hold"),
             "downclimb": (None, "not_a_hold"), "skip": (None, "not_a_hold")},
    "maine": {**_COMMON, "edges": ("rail", "flagged"), "foothold": (None, "dropped_hold"),
              "hand-holds": (None, "dropped_hold")},
    "capstone": {**_COMMON, "foot": (None, "dropped_hold")},
    "patrick": dict(_COMMON),
    "clinbing": {**_COMMON, "foothold": (None, "dropped_hold"), "other": (None, "dropped_hold")},
}

#Fine facing -> coarse (up / side / down / none); a pinch's axis stays itself.
_COARSE = {"up-left": "up", "up": "up", "up-right": "up", "left": "side", "right": "side",
           "down-left": "down", "down": "down", "down-right": "down", "none": "none",
           "vertical": "vertical", "horizontal": "horizontal"}
_CVAT_ORIENTATION = {"upward": "up", "side (opens left or right)": "side", "downward (under cling)": "down",
                     "wrapped (gaston)": "side"}


def map_class(source: str, name: str, category_id: int | None = None) -> tuple[str | None, str]:
    """(our type or None, status) for a source's class name. A COCO category 0
    is Roboflow's dataset-wide parent class, never a hold type."""
    if category_id == 0:
        return None, "not_a_hold"
    try:
        return CLASS_MAP[source][name.lower()]
    except KeyError:
        raise ValueError(f"{source}: class {name!r} isn't in the label mapping") from None


def coarse_facing(facing: str | None) -> str | None:
    return _COARSE.get(facing)


def cvat_facing(orientation: str | None, our_type: str) -> str | None:
    """Coarse facing from CVAT's Orientation. Macros and volumes are always none;
    a pinch's orientation doesn't say its axis, so it's unknown."""
    if our_type in ("macro", "volume"):
        return "none"
    if our_type == "pinch" or orientation is None:
        return None
    return _CVAT_ORIENTATION.get(orientation.lower())


def relative_sizes(boxes: list) -> list[float]:
    """Each box's size, sqrt(w*h) in pixels, over the median size of the boxes
    in the same photo: scale-free, so photos at any resolution compare."""
    if not boxes:
        return []
    b = np.asarray(boxes, dtype=float).reshape(-1, 4)
    w, h = b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]
    if np.any(w <= 0) or np.any(h <= 0):
        raise ValueError("a box has zero or negative width or height")
    size = np.sqrt(w * h)
    return (size / np.median(size)).tolist()


def square_crop_box(box, width: int, height: int, pad: float = 0.15) -> list[int]:
    """A square around the box, side max(w, h) * (1 + 2*pad), so the crop keeps
    the hold's shape unstretched. Shifted to stay inside the image where it
    fits, clipped where it doesn't."""
    x0, y0, x1, y1 = box
    side = max(x1 - x0, y1 - y0) * (1 + 2 * pad)
    out = []
    for c, limit in (((x0 + x1) / 2, width), ((y0 + y1) / 2, height)):
        lo = min(max(c - side / 2, 0), max(limit - side, 0))
        out.append((lo, min(lo + side, limit)))
    (ax, bx), (ay, by) = out
    return [int(round(ax)), int(round(ay)), int(round(bx)), int(round(by))]


_RF_SUFFIX = re.compile(r"\.rf\.[0-9a-f]+\.[^.]+$")


def roboflow_stem(filename: str) -> str:
    """The original image's name before Roboflow's ".rf.<hash>" suffix, so an
    image's augmented copies (rotated, flipped) share one group."""
    stem = _RF_SUFFIX.sub("", filename)
    return stem if stem != filename else Path(filename).stem


def group_folds(groups: list[str], k: int) -> list[int]:
    """A fold per item, the same for a whole group: groups sorted by name, then
    dealt round the folds, so the split is deterministic and uses every fold."""
    fold_of = {g: i % k for i, g in enumerate(sorted(set(groups)))}
    return [fold_of[g] for g in groups]


# ------------------------------------------------------------------ sources
# Each yields photos: {"image": Path, "group": str, "holds": [hold]}, where a
# hold is {"box", "status", "type", "type2", "facing", "detector_class"}, plus
# "key" for field captures: the detection id, used in the record id so the
# eval can match the human's labels and Haiku's answers.

def _open(path: Path) -> Image.Image:
    #Every source's boxes are in the EXIF-upright frame (checked 2026-12-11).
    return ImageOps.exif_transpose(Image.open(path))


def _poly_box(points) -> list[float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _field_photos():
    for folder in sorted(CAPTURES.iterdir()):
        labels_path = folder / "hold_types.json"
        if folder.name in RESHOTS or not labels_path.exists():
            continue
        capture = json.loads((folder / "capture.json").read_text(encoding="utf-8"))
        labels = json.loads(labels_path.read_text(encoding="utf-8"))["holds"]
        image = folder / capture["photo"]["file"]
        with _open(image) as im:
            w, h = im.size
        holds = []
        for d in capture["detections"]:
            if d["class_name"] not in ("HOLD", "VOLUME"):
                continue
            lab = labels.get(str(d["id"]), {})
            status = ("exact" if lab.get("type")
                      else "not_a_hold" if lab.get("flag") == "not_a_hold" else "dropped_hold")
            holds.append({"box": _poly_box([(p["x"] * w, p["y"] * h) for p in d["polygon"]]),
                          "status": status,
                          "type": lab.get("type"), "type2": lab.get("type2"),
                          "facing": lab.get("facing"), "detector_class": d["class_name"], "key": d["id"]})
        if any(x["type"] for x in holds):
            yield {"image": image, "group": folder.name, "holds": holds}


def _cvat_photos():
    root = ET.parse(DATASETS / "cvat" / "annotations.xml").getroot()
    for im in root.iter("image"):
        if im.get("name") in CVAT_DUPLICATES:
            continue
        holds = []
        for shape in im.findall("polygon"):
            attrs = {a.get("name"): a.text for a in shape.findall("attribute")}
            label = shape.get("label")
            name = attrs.get("Grip-Type") if label == "Hold" else label
            our, status = map_class("cvat", name)
            if status == "not_a_hold":
                continue
            points = [tuple(map(float, p.split(","))) for p in shape.get("points").split(";")]
            holds.append({"box": _poly_box(points), "status": status, "type": our, "type2": None,
                          "facing": cvat_facing(attrs.get("Orientation"), our) if our else None,
                          "detector_class": "VOLUME" if label == "Volume" else "HOLD"})
        yield {"image": DATASETS / "cvat" / "images" / im.get("name"), "group": im.get("name"), "holds": holds}


def _coco_photos(source: str):
    base = DATASETS / ROBOFLOW_DIRS[source]
    for split in ("train", "valid", "test"):
        coco = json.loads((base / split / "_annotations.coco.json").read_text(encoding="utf-8"))
        cats = {c["id"]: map_class(source, c["name"], c["id"]) for c in coco["categories"]}
        by_image: dict[int, list] = {}
        for a in coco["annotations"]:
            our, status = cats[a["category_id"]]
            x, y, w, h = a["bbox"]
            if status != "not_a_hold" and w > 0 and h > 0:
                by_image.setdefault(a["image_id"], []).append(
                    {"box": [x, y, x + w, y + h], "status": status, "type": our, "type2": None,
                     "facing": None, "detector_class": "HOLD"})
        for im in coco["images"]:
            if im["id"] in by_image:
                yield {"image": base / split / im["file_name"], "group": f"{source}/{roboflow_stem(im['file_name'])}",
                       "holds": by_image[im["id"]]}


def _folder_photos(source: str):
    """Pre-cropped classification images: one hold per image, the whole image."""
    base = DATASETS / ROBOFLOW_DIRS[source]
    for split in ("train", "valid", "test"):
        for class_dir in sorted(p for p in (base / split).iterdir() if p.is_dir()):
            our, status = map_class(source, class_dir.name)
            if status in ("not_a_hold", "dropped_hold"):
                continue
            for path in sorted(class_dir.iterdir()):
                with Image.open(path) as im:
                    w, h = im.size
                yield {"image": path, "group": f"{source}/{roboflow_stem(path.name)}",
                       "holds": [{"box": [0, 0, w, h], "status": status, "type": our, "type2": None,
                                  "facing": None, "detector_class": "HOLD"}]}


def _photos(source: str):
    if source == "field":
        return _field_photos()
    if source == "cvat":
        return _cvat_photos()
    return _folder_photos(source) if source == "clinbing" else _coco_photos(source)


def _thumbnail(path: Path) -> np.ndarray:
    """32x32 greyscale, zero mean, unit length, so a dot product of two is their
    correlation. Survives resizing, stretching and recompression."""
    with _open(path) as im:
        im.draft("L", (128, 128))
        a = np.asarray(im.convert("L").resize((32, 32), Image.Resampling.BOX), dtype=float).ravel()
    a -= a.mean()
    return a / (np.linalg.norm(a) or 1.0)


#Same photo in two sources. Different gym photos reached 0.87 (2026-12-11:
#pale wall over a dark floor all look alike to an 8x8 hash, which gave only
#false matches), so 0.97 leaves a wide margin.
DUPLICATE_CORRELATION = 0.97


def _near_duplicate(t: np.ndarray, kept: np.ndarray) -> bool:
    """`kept` is (n, 1024) thumbnails from earlier sources."""
    return bool(len(kept)) and bool((kept @ t).max() >= DUPLICATE_CORRELATION)


def build() -> list[dict]:
    records: list[dict] = []
    kept_thumbs = np.zeros((0, 1024))
    for source in SOURCES:
        source_thumbs: list[np.ndarray] = []
        kept, left_out = Counter(), Counter()
        for photo in _photos(source):
            t = _thumbnail(photo["image"])
            if _near_duplicate(t, kept_thumbs):
                left_out.update(x["type"] for x in photo["holds"] if x["type"])
                continue
            source_thumbs.append(t)
            holds = [x for x in photo["holds"] if x["status"] != "not_a_hold"]
            sizes = [None] * len(holds) if source == "clinbing" else relative_sizes([x["box"] for x in holds])
            image = photo["image"].relative_to(BACKEND).as_posix()
            for n, (x, size) in enumerate(zip(holds, sizes)):
                if x["status"] not in ("exact", "flagged"):
                    continue
                facing = x["facing"]
                records.append({
                    "id": f"{image}#{x.get('key', n)}",
                    "source": source,
                    "image": image,
                    "box": [round(v, 1) for v in x["box"]],
                    "group": photo["group"],
                    "licence": LICENCES[source],
                    "type": x["type"],
                    "type2": x["type2"],
                    "facing": facing if source == "field" else None,
                    "facing_coarse": coarse_facing(facing) if source == "field" else facing,
                    "facing_ok": source in ("field", "cvat"),
                    "label_source": ("flagged" if x["status"] == "flagged"
                                     else "human" if source in ("field", "cvat") else "mapped"),
                    "detector_class": x["detector_class"],
                    "rel_size": None if size is None else round(size, 4),
                })
                kept[x["type"]] += 1
        #Cross-source only: within a source, a photo's augmented copies are
        #kept and share a group instead.
        if source_thumbs:
            kept_thumbs = np.vstack([kept_thumbs, *source_thumbs])
        print(f"{source:9s} kept {sum(kept.values()):6d} {dict(sorted(kept.items()))}"
              + (f"\n          left out as duplicates of an earlier source: {dict(left_out)}" if left_out else ""))
    return records


def main() -> None:
    records = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")
    print(f"{len(records)} holds -> {OUT.relative_to(BACKEND).as_posix()}")
    print("by type:", dict(sorted(Counter(r["type"] for r in records).items())))
    print("left out: re-shots", ", ".join(RESHOTS), "and CVAT", ", ".join(CVAT_DUPLICATES))


if __name__ == "__main__":
    main()
