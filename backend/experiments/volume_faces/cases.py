"""The 12 local volume photos for the 7c-2b pretrained-model trials, with truth.
Run scripts from backend/ (they import accuracy_checks and wall_analysis)."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")
from accuracy_checks.eval_volume_scan import open_upright  # noqa: E402
from wall_analysis import volume_scan as vs  # noqa: E402

TRUTH = Path("field_captures_volumes/scan_trial_2026-11-27/truth.json")


def cases():
    """Yield dicts: name, rgb (upright, HxWx3 uint8), mask (volume, bool), gravity
    (device frame: x right, y up the screen, z out of it, in G), faces (truth:
    angle_deg, name, points, polygon in px or None), wall_deg (or None)."""
    truth = json.loads(TRUTH.read_text())["scans"]
    for folder in sorted(Path("field_captures_scans").glob("2026-11-27_*")):
        rec = json.loads((folder / "scan.json").read_text())
        photo, _ = open_upright(folder / "photo.jpg")
        W, H = photo.size
        t = truth.get(folder.name, {})
        faces = [{"angle_deg": f["angle_deg"], "name": f["name"], "points": f.get("points"),
                  "polygon": np.array(f["polygon"], float) * [W, H] if f.get("polygon") else None}
                 for f in t.get("faces", [])]
        yield {"name": folder.name[11:17], "rgb": np.asarray(photo), "mask": vs._polygon_mask(rec["volume_polygon"], photo.size),
               "gravity": np.array(rec["gravity"]), "faces": faces, "wall_deg": t.get("wall_angle_deg")}
    for v in ["V01", "V02", "V03", "V04", "V05"]:
        d = Path("field_captures_volumes") / v
        cap = json.loads((d / "capture.json").read_text())
        vol = json.loads((d / "volume.json").read_text())
        p = next(p for p in cap["photos"] if p["role"] == "B")
        photo, _ = open_upright(d / p["file"])
        det = next(x for x in p["detect"]["detections"] if x["id"] == vol["detection_ids"]["B"])
        faces = [{"angle_deg": f["angle_deg"], "name": f["name"], "points": f.get("points"), "polygon": None}
                 for f in vol["faces"] if f.get("score", True) and f["angle_deg"] is not None]
        yield {"name": f"{v}_B", "rgb": np.asarray(photo), "mask": vs._polygon_mask(det["polygon"], photo.size),
               "gravity": np.array(p["sensor"]["gravity_sent"]), "faces": faces, "wall_deg": vol["wall_angle_beside_deg"]}


def crop_box(mask, pad=0.15):
    """The volume's bounding box grown by `pad` of its larger side, clipped: x0, y0, x1, y1."""
    ys, xs = np.nonzero(mask)
    p = int(pad * max(np.ptp(xs), np.ptp(ys)))
    H, W = mask.shape
    return max(xs.min() - p, 0), max(ys.min() - p, 0), min(xs.max() + p + 1, W), min(ys.max() + p + 1, H)


COLOURS = [(230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180),
           (70, 240, 240), (240, 50, 230), (210, 245, 60), (250, 190, 212), (0, 128, 128), (170, 110, 40)]


def sheet_tile(rgb_crop, mask_crop, labels, title, extra=None):
    """Plain crop | crop with each face label (1..n, 0 = none) tinted, volume outline white."""
    over = rgb_crop.copy()
    for i in range(1, labels.max() + 1):
        sel = labels == i
        over[sel] = (0.45 * over[sel] + 0.55 * np.array(COLOURS[(i - 1) % len(COLOURS)])).astype(np.uint8)
    th = max(2, int(max(mask_crop.shape) / 400))
    cs, _ = cv2.findContours(mask_crop.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(over, cs, -1, (255, 255, 255), th)
    for i in range(1, labels.max() + 1):
        cs, _ = cv2.findContours((labels == i).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        cv2.drawContours(over, cs, -1, (0, 0, 0), max(1, th // 2))
    if extra is not None:
        extra(over)
    tile = np.hstack([rgb_crop, np.full((rgb_crop.shape[0], 12, 3), 255, np.uint8), over])
    s = min(1.0, 1400 / max(tile.shape[:2]))
    tile = cv2.resize(tile, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    for col, w in (((0, 0, 0), 4), ((255, 255, 255), 2)):
        cv2.putText(tile, title, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, col, w)
    return tile


def save_tile(path, tile):
    cv2.imwrite(str(path), cv2.cvtColor(tile, cv2.COLOR_RGB2BGR))


def sheets(tiles, out, per=6, width=1400):
    """Contact sheets: tiles resized to `width`/2 wide, 2 per row."""
    cell = width // 2
    for s in range(0, len(tiles), per):
        rows = []
        group = [cv2.resize(t, (cell, int(t.shape[0] * cell / t.shape[1]))) for t in tiles[s:s + per]]
        for r in range(0, len(group), 2):
            pair = group[r:r + 2] + ([np.full_like(group[r], 255)] if r + 1 >= len(group) else [])
            h = max(p.shape[0] for p in pair)
            rows.append(np.hstack([np.pad(p, ((0, h - p.shape[0]), (0, 0), (0, 0)), constant_values=255) for p in pair]))
        save_tile(out / f"_sheet_{s // per + 1}.jpg", np.vstack(rows))
