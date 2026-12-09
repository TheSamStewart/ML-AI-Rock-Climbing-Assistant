"""#38 check B2 (face-model plan): the human marks each measured face's corners in the photo and a few burst photos
of the two measured trial scans, so the angle code can be tried on perfect outlines before any face model exists.
Run from backend/: uv run python experiments/volume_faces/mark_corners.py [104222 | 110448]

Per photo, per face: click the face's TRUE corners in order around it, as if the holds weren't there.
Right-click places a corner you have to guess (behind a hold, or out of the picture: the grey margin round
each photo takes corners beyond its edge). u = undo a corner   c = clear the face   n = face done, next
s = face not visible here, skip   b = back one face. It starts at the first face not yet marked.
mouse wheel = zoom at the cursor   o = whole photo   q = save and quit. Every change is saved at once.
Writes field_captures_volumes/face_corners.json: per scan, per photo, per face, corners as [x, y, guessed]
normalised on the upright image."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, ".")
from accuracy_checks.eval_volume_scan import open_upright  # noqa: E402

SCANS = Path("field_captures_scans")
TRUTH = Path("field_captures_volumes/scan_trial_2026-11-27/truth.json")
OUT = Path("field_captures_volumes/face_corners.json")
#Burst photos the replay lined up on 2026-12-08, spread over the step (baseline 116-211 cm and 70-293 cm).
IMAGES = {"2026-11-27_104222_ab74269e": ["photo", "frame_03", "frame_04", "frame_05"],
          "2026-11-27_110448_f0775720": ["photo", "frame_02", "frame_04", "frame_06", "frame_08"]}
VIEW_W, VIEW_H, PANEL_W = 1250, 950, 520
MARGIN = 0.25    # grey margin round each photo, of its longer side, for corners beyond the edge
COLOURS = [(0, 0, 255), (0, 200, 0), (255, 120, 0), (0, 200, 255)]


def main():
    truth = json.loads(TRUTH.read_text())["scans"]
    doc = json.loads(OUT.read_text()) if OUT.exists() else {
        "_help": "#38 check B2: face corners marked by the human (mark_corners.py). Per scan, per image "
                 "(photo or frame_NN, upright), per face (truth.json's names): corners in order round the face, "
                 "[x, y, guessed], normalised; guessed = hidden behind a hold or out of the picture.",
        "scans": {}}

    def save():
        OUT.write_text(json.dumps(doc, indent=1))

    cv2.namedWindow("corners")
    for scan, images in IMAGES.items():
        if sys.argv[1:] and not any(a in scan for a in sys.argv[1:]):
            continue
        names = [f["name"] for f in truth[scan]["faces"]]
        hints = [np.array(f["polygon"], float) for f in truth[scan]["faces"]]
        marked = doc["scans"].setdefault(scan, {})
        steps = [(im, f) for im in images for f in range(len(names))]
        photo = np.asarray(open_upright(SCANS / scan / "photo.jpg")[0])[:, :, ::-1]
        ph, pw = photo.shape[:2]
        allh = np.vstack(hints) * [pw, ph]
        x0, y0 = np.maximum(allh.min(0) - 0.6 * np.ptp(allh, 0), 0).astype(int)
        x1, y1 = np.minimum(allh.max(0) + 0.6 * np.ptp(allh, 0), [pw, ph]).astype(int)
        ref_crop = photo[y0:y1, x0:x1]
        s_ref = min(PANEL_W / ref_crop.shape[1], 420 / ref_crop.shape[0])
        todo = [k for k, (im, f) in enumerate(steps) if names[f] not in marked.get(im, {})]
        st = {"i": todo[0] if todo else 0, "img": None, "view": None}

        def load(im):
            #View coordinates are in the padded image; corners are saved normalised on the photo itself.
            img = np.asarray(open_upright(SCANS / scan / f"{im}.jpg")[0])[:, :, ::-1]
            st["H"], st["W"] = img.shape[:2]
            st["m"] = m = int(MARGIN * max(img.shape[:2]))
            st["img"] = cv2.copyMakeBorder(img, m, m, m, m, cv2.BORDER_CONSTANT, value=(90, 90, 90))
            cv2.rectangle(st["img"], (m - 1, m - 1), (m + st["W"], m + st["H"]), (255, 255, 255), 2)
            #The photo opens on the volume; burst photos whole (the volume moves between them).
            st["view"] = [x0 + m, y0 + m, x1 - x0, y1 - y0] if im == "photo" else [0, 0, img.shape[1] + 2 * m, img.shape[0] + 2 * m]

        def scale():
            return min(VIEW_H / st["view"][3], VIEW_W / st["view"][2])

        def to_img(x, y):
            return st["view"][0] + x / scale(), st["view"][1] + y / scale()

        def click(event, x, y, flags, _):
            im, f = steps[st["i"]]
            H, W = st["img"].shape[:2]
            if x >= st["view"][2] * scale() or y >= st["view"][3] * scale():
                return
            if event in (cv2.EVENT_LBUTTONDOWN, cv2.EVENT_RBUTTONDOWN):
                ix, iy = to_img(x, y)
                marked.setdefault(im, {}).setdefault(names[f], []).append(
                    [round((ix - st["m"]) / st["W"], 5), round((iy - st["m"]) / st["H"], 5),
                     event == cv2.EVENT_RBUTTONDOWN])
                save()
            elif event == cv2.EVENT_MOUSEWHEEL:
                ix, iy = to_img(x, y)
                vx, vy, vw, vh = st["view"]
                z = 0.7 if flags > 0 else 1 / 0.7
                r = min(z, W / vw, H / vh)  # keep the view's shape, inside the padded photo
                nw, nh = vw * r, vh * r
                nx = float(np.clip(ix - (ix - vx) * nw / vw, 0, W - nw))
                ny = float(np.clip(iy - (iy - vy) * nh / vh, 0, H - nh))
                st["view"] = [nx, ny, nw, nh]

        cv2.setMouseCallback("corners", click)
        current = None
        while st["i"] < len(steps):
            im, f = steps[st["i"]]
            if im != current:
                load(im)
                current = im
            m, H, W = st["m"], st["H"], st["W"]
            vx, vy, vw, vh = st["view"]
            s = scale()
            view = np.full((VIEW_H, int(vw * s), 3), 255, np.uint8)
            view[:int(vh * s)] = cv2.resize(st["img"][int(vy):int(vy + vh), int(vx):int(vx + vw)], (int(vw * s), int(vh * s)))
            for k, name in enumerate(names):
                pts = marked.get(im, {}).get(name, [])
                if not pts:
                    continue
                p = np.array([((x * W + m - vx) * s, (y * H + m - vy) * s) for x, y, _ in pts], np.int32)
                col = COLOURS[k % len(COLOURS)]
                cv2.polylines(view, [p], k != f or len(p) > 2, col, 3 if k == f else 1)
                for (px, py), (_, _, guessed) in zip(p, pts):
                    cv2.circle(view, (int(px), int(py)), 7, (0, 0, 0), -1)
                    cv2.circle(view, (int(px), int(py)), 5, (255, 255, 255) if guessed else col, -1)
            panel = np.full((VIEW_H, PANEL_W, 3), 255, np.uint8)
            ref = cv2.resize(ref_crop, None, fx=s_ref, fy=s_ref)
            hint = ((hints[f] * [pw, ph] - [x0, y0]) * s_ref).astype(np.int32)
            cv2.polylines(ref, [hint], True, COLOURS[f % len(COLOURS)], 3)
            panel[:ref.shape[0], :ref.shape[1]] = ref
            n_done = sum(len(marked.get(i, {}).get(n, [])) >= 3 for i in images for n in names)
            lines = [f"{scan[11:17]}  {im}  ({images.index(im) + 1}/{len(images)})",
                     f"Face: {names[f].upper()} (outlined above, roughly)", f"faces marked: {n_done}/{len(steps)}", "",
                     "Click its TRUE corners in order round it,", "  through the holds.",
                     "Right-click = a corner you have to guess", "  (hidden, or out of the picture:",
                     "  click it in the grey margin).",
                     "u = undo corner   c = clear face", "n = done, next face", "s = not visible here, skip",
                     "b = back one face",
                     "wheel = zoom   o = whole photo + margin   q = quit"]
            for k, line in enumerate(lines):
                cv2.putText(panel, line, (10, ref.shape[0] + 30 + 28 * k), 0, 0.6, (0, 0, 0), 2 if k < 2 else 1)
            cv2.imshow("corners", np.hstack([view, panel]))
            key = cv2.waitKey(30) & 0xFF
            pts = marked.get(im, {}).get(names[f], [])
            if key == ord("q") or cv2.getWindowProperty("corners", cv2.WND_PROP_VISIBLE) < 1:
                save()
                return
            if key == ord("u") and pts:
                pts.pop()
                save()
            elif key == ord("c") and pts:
                pts.clear()
                save()
            elif key == ord("n") and len(pts) >= 3:
                st["i"] += 1
            elif key == ord("s"):
                marked.setdefault(im, {})[names[f]] = []
                save()
                st["i"] += 1
            elif key == ord("b"):
                st["i"] = max(st["i"] - 1, 0)
            elif key == ord("o"):
                st["view"] = [0, 0, W + 2 * m, H + 2 * m]
    cv2.destroyAllWindows()
    print(f"Saved to {OUT}")


if __name__ == "__main__":
    main()
