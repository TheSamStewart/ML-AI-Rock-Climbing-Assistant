"""DEV ONLY - the merged hold dataset (#43, slices 4a-4b): every source's typed
holds in one format, with the human's grid review applied, for training and
scoring the local classifier.

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 4b", "slice 4a"
and "slice 3, label mapping". Sources and licences: datasets/README.md.
Run from backend/:
    uv run python -m training.hold_dataset
"""

import hashlib
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from accuracy_checks.hold_type_metrics import RESHOTS
from wall_analysis.hold_type_defs import HOLD_TYPES, PINCH_AXES

BACKEND = Path(__file__).resolve().parents[1]
DATASETS = BACKEND / "datasets"
CAPTURES = BACKEND / "field_captures"
OUT = DATASETS / "merged" / "holds.jsonl"
#The human's grid flags and corrections (training.review_grid), tracked in git.
REVIEW = DATASETS / "review" / "review.json"
#The detector's boxes on the CVAT photos, tracked so the build runs without best.pt.
CVAT_DETECTIONS = DATASETS / "cvat" / "detections.json"
#The detector's weights, found as wall_analysis.detection finds them (that
#module isn't imported for this: it loads ultralytics, which is slow).
MODEL_PATH = Path(os.getenv("MODEL_PATH", BACKEND / "models" / "best.pt"))
#Flags the human sets in training.review_grid.
FLAGS = ("type", "direction", "outline")
#Margin round a hold's box in its square crop, as a fraction of the box's long side.
CROP_PAD = 0.15

#Earlier sources win when the same photo is in two (see duplicate_groups).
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


def square_crop_box(box, width: int, height: int, pad: float = CROP_PAD) -> list[int]:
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


#ImageNet's mean colour (0-255): padding that normalises to zero for DINOv2.
FILL = (124, 116, 104)


def fit_square(crop: Image.Image, box, size: int, pad: float = CROP_PAD) -> Image.Image:
    """A square_crop_box crop at size x size, centred on FILL. The scale is
    size over the full square's side (square_crop_box before the photo edge
    clips it), not over the clipped crop, so a hold that fills its photo
    isn't enlarged past one with margin all round."""
    side = max(box[2] - box[0], box[3] - box[1]) * (1 + 2 * pad)
    #A side within 1 px of the full square is that square, rounded to whole
    #pixels by square_crop_box (each end rounds, so up to exactly 1 px off):
    #it fills `size`, leaving no 1 px FILL strip.
    w, h = (size if abs(n - side) <= 1 + 1e-9 else min(size, max(1, round(n * size / side))) for n in crop.size)
    out = Image.new("RGB", (size, size), FILL)
    out.paste(crop.resize((w, h), Image.Resampling.BICUBIC), ((size - w) // 2, (size - h) // 2))
    return out


def square_crop(im: Image.Image, box, size: int, pad: float = CROP_PAD) -> Image.Image:
    """The hold's square crop (square_crop_box) at size x size. Where the photo
    edge clips the square, the rest is padded with FILL, centred, never
    stretched or enlarged, so the hold keeps its shape and scale."""
    return fit_square(im.crop(square_crop_box(box, *im.size, pad)), box, size, pad)


def box_key(image: str, box) -> str:
    """"image#x0,y0,x1,y1": names a crop by its content, so a re-exported or
    re-ordered annotation file can't swap two holds' labels or embeddings."""
    return f"{image}#" + ",".join(f"{v:.1f}" for v in box)


def match_detector_classes(boxes, det_boxes, det_classes, min_iou: float = 0.5) -> list[str]:
    """Each box takes the class of the detection it overlaps most (box IoU),
    or HOLD when none reaches min_iou: the detector found no volume there."""
    if not len(boxes):
        return []
    if not len(det_boxes):
        return ["HOLD"] * len(boxes)
    a = np.asarray(boxes, dtype=float)[:, None, :]
    b = np.asarray(det_boxes, dtype=float)[None, :, :]
    #Intersection over union of every (box, detection) pair: (n, m).
    iw = np.clip(np.minimum(a[..., 2], b[..., 2]) - np.maximum(a[..., 0], b[..., 0]), 0, None)
    ih = np.clip(np.minimum(a[..., 3], b[..., 3]) - np.maximum(a[..., 1], b[..., 1]), 0, None)
    inter = iw * ih
    area = lambda x: (x[..., 2] - x[..., 0]) * (x[..., 3] - x[..., 1])
    iou = inter / (area(a) + area(b) - inter)
    best = iou.argmax(1)
    return [det_classes[j] if iou[i, j] >= min_iou else "HOLD" for i, j in enumerate(best)]


def duplicate_groups(groups: list[str], thumbs: np.ndarray, kept: np.ndarray) -> set[str]:
    """Groups with any photo matching an earlier source's photo (`kept`): the
    whole group goes, since its other photos are augmented copies of it."""
    if not len(kept) or not len(groups):
        return set()
    hit = (thumbs @ kept.T).max(1) >= DUPLICATE_CORRELATION
    return {g for g, h in zip(groups, hit) if h}


def open_flags(review: dict, rid: str) -> list[str]:
    """A hold's flags still to act on: a type flag is closed by a type
    correction, a direction flag by a facing one; an outline flag stays until
    the outline is fixed in CVAT (which changes the hold's id)."""
    c = review.get("corrections", {}).get(rid, {})
    closed = {"type"} if "type" in c else set()
    closed |= {"direction"} if c.get("facing") is not None or c.get("facing_unknown") else set()
    return [f for f in review.get("flags", {}).get(rid, []) if f not in closed]


#Coarse facings (a pinch's axis aside): what the facing head predicts.
COARSE = ("up", "side", "down", "none")
#Facings a correction may store (None = unknown is also allowed).
CORRECTION_FACINGS = (*COARSE, *PINCH_AXES)


def check_review(review: dict, ids: set[str]) -> list[str]:
    """Raises ValueError on an entry training can't use (a typo'd type, facing
    or flag), so it fails at the build, not later in training. Returns the
    reviewed ids no longer in the dataset (e.g. an outline moved in CVAT)."""
    for rid, c in review.get("corrections", {}).items():
        if "type" in c and c["type"] not in (*HOLD_TYPES, "not_a_hold"):
            raise ValueError(f"review.json: {rid}: type {c['type']!r} isn't a hold type")
        if c.get("facing") not in (*CORRECTION_FACINGS, None):
            raise ValueError(f"review.json: {rid}: facing {c['facing']!r} isn't a coarse facing")
    for rid, flags in review.get("flags", {}).items():
        if not set(flags) <= set(FLAGS):
            raise ValueError(f"review.json: {rid}: flags {flags} aren't all from {FLAGS}")
    reviewed = {*review.get("seen", []), *review.get("flags", {}), *review.get("corrections", {})}
    return sorted(reviewed - ids)


def apply_review(records: list[dict], review: dict) -> list[dict]:
    """The human's grid review on the records. A correction's type replaces
    the label and makes it a human one ("not_a_hold" too: training skips
    those, but the record stays so the review sample and its error rate don't
    shift on a rebuild); its facing (None = unknown) replaces the coarse
    facing. `type_original` keeps the label from before the review. `flags`
    is open_flags."""
    seen = set(review.get("seen", []))
    out = []
    for r in records:
        c = review.get("corrections", {}).get(r["id"], {})
        r = {**r, "type_original": r["type"], "reviewed": r["id"] in seen or bool(c),
             "flags": open_flags(review, r["id"])}
        if "type" in c:
            r.update(type=c["type"], type2=None, label_source="human")
        if "facing" in c:
            r.update(facing_coarse=c["facing"], facing_ok=True)
        out.append(r)
    return out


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
# hold is {"box", "status", "type", "type2", "facing", "detector_class",
# "occluded"}, plus "key" for field captures: the detection id, used in the
# record id so the eval can match the human's labels and Haiku's answers.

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
                          "facing": lab.get("facing"), "detector_class": d["class_name"], "occluded": None,
                          "key": d["id"]})
        if any(x["type"] for x in holds):
            yield {"image": image, "group": folder.name, "holds": holds}


def _cvat_detections(names: list[str]) -> dict[str, list[dict]]:
    """The detector's boxes per CVAT photo, in pixels of the upright photo, read
    from CVAT_DETECTIONS. Its "_model" is the hash of the best.pt that found
    them: if best.pt is here and differs (a retrained detector), every photo is
    detected again. Photos missing from the file are detected and added."""
    found = json.loads(CVAT_DETECTIONS.read_text(encoding="utf-8")) if CVAT_DETECTIONS.exists() else {}
    if MODEL_PATH.exists():
        digest = hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()[:16]
        if found.get("_model") != digest:
            if found:
                print(f"{MODEL_PATH.name} isn't the detector that made {CVAT_DETECTIONS.name}: detecting every CVAT photo again")
            found = {"_model": digest}
    todo = [n for n in names if n not in found]
    if not todo:
        return found
    if not MODEL_PATH.exists():
        raise FileNotFoundError(f"{len(todo)} CVAT photos have no saved detections (e.g. {todo[0]}); "
                                f"detecting them needs {MODEL_PATH}")
    print(f"detecting {len(todo)} CVAT photos with {MODEL_PATH.name}")
    #Imported here: ultralytics is slow to load, and only needed to detect.
    from wall_analysis.detection import run_detection
    for name in todo:
        with _open(DATASETS / "cvat" / "images" / name) as im:
            w, h = im.size
            found[name] = [{"box": [round(v, 1) for v in _poly_box([(p["x"] * w, p["y"] * h) for p in d["polygon"]])],
                            "class": d["class_name"]} for d in run_detection(im.convert("RGB"))]
    CVAT_DETECTIONS.write_text(json.dumps(found, indent=0), encoding="utf-8")
    return found


def _cvat_photos():
    root = ET.parse(DATASETS / "cvat" / "annotations.xml").getroot()
    images = [im for im in root.iter("image") if im.get("name") not in CVAT_DUPLICATES]
    detections = _cvat_detections([im.get("name") for im in images])
    for im in images:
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
                          "occluded": shape.get("occluded") == "1"})
        det = detections[im.get("name")]
        classes = match_detector_classes([x["box"] for x in holds], [d["box"] for d in det], [d["class"] for d in det])
        for x, c in zip(holds, classes):
            x["detector_class"] = c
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
                     "facing": None, "detector_class": "HOLD", "occluded": None})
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
                with _open(path) as im:
                    w, h = im.size
                yield {"image": path, "group": f"{source}/{roboflow_stem(path.name)}",
                       "holds": [{"box": [0, 0, w, h], "status": status, "type": our, "type2": None,
                                  "facing": None, "detector_class": "HOLD", "occluded": None}]}


def _photos(source: str):
    if source == "field":
        return _field_photos()
    if source == "cvat":
        return _cvat_photos()
    return _folder_photos(source) if source == "clinbing" else _coco_photos(source)


def _thumbnail(path: Path) -> np.ndarray:
    """32x32 greyscale, zero mean, unit length, so a dot product of two is their
    correlation. Survives resizing, stretching and recompression."""
    with Image.open(path) as raw:
        #draft (a fast JPEG downscale) only works before any other operation.
        raw.draft("L", (128, 128))
        im = ImageOps.exif_transpose(raw)
        a = np.asarray(im.convert("L").resize((32, 32), Image.Resampling.BOX), dtype=np.float32).ravel()
    a -= a.mean()
    return a / (np.linalg.norm(a) or 1.0)


#Same photo in two sources. Different gym photos reached 0.87 (2026-12-11:
#pale wall over a dark floor all look alike to an 8x8 hash, which gave only
#false matches), so 0.97 leaves a wide margin.
DUPLICATE_CORRELATION = 0.97


def build() -> list[dict]:
    records: list[dict] = []
    kept_thumbs = np.zeros((0, 1024), dtype=np.float32)
    for source in SOURCES:
        photos = list(_photos(source))
        if not photos:
            print(f"{source:9s} no photos")
            continue
        thumbs = np.stack([_thumbnail(p["image"]) for p in photos]).astype(np.float32)
        dropped = duplicate_groups([p["group"] for p in photos], thumbs, kept_thumbs)
        kept, left_out = Counter(), Counter()
        for photo in photos:
            if photo["group"] in dropped:
                left_out.update(x["type"] for x in photo["holds"] if x["type"])
                continue
            holds = [x for x in photo["holds"] if x["status"] != "not_a_hold"]
            sizes = [None] * len(holds) if source == "clinbing" else relative_sizes([x["box"] for x in holds])
            image = photo["image"].relative_to(BACKEND).as_posix()
            ids = set()
            for x, size in zip(holds, sizes):
                box = [round(v, 1) for v in x["box"]]
                rid = f"{image}#{x['key']}" if "key" in x else box_key(image, box)
                #Two outlines with the same box in one photo are one hold, kept once.
                if x["status"] not in ("exact", "flagged") or rid in ids:
                    continue
                ids.add(rid)
                facing = x["facing"]
                records.append({
                    "id": rid,
                    "source": source,
                    "image": image,
                    "box": box,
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
                    "occluded": x["occluded"],
                    "rel_size": None if size is None else round(size, 4),
                })
                kept[x["type"]] += 1
        #Cross-source only: within a source, a photo's augmented copies are
        #kept and share a group instead.
        kept_thumbs = np.vstack([kept_thumbs, thumbs[[p["group"] not in dropped for p in photos]]])
        print(f"{source:9s} kept {sum(kept.values()):6d} {dict(sorted(kept.items()))}"
              + (f"\n          left out as duplicates of an earlier source: {dict(left_out)}" if left_out else ""))
    review = json.loads(REVIEW.read_text(encoding="utf-8")) if REVIEW.exists() else {}
    orphans = check_review(review, {r["id"] for r in records})
    if orphans:
        print(f"review.json: {len(orphans)} reviewed holds are no longer in the dataset "
              f"(outline changed in CVAT?), e.g. {orphans[:3]}")
    return apply_review(records, review)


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
