"""#38 slice 9b: the human checks the numbered face markers and gives the right answers.
Run from backend/: uv run python experiments/volume_faces/check_markers.py [V04 V05 104222 ...]
(name volumes to see only those; none = all of them; run again any time to change answers)

For each measured face, in turn: click to move its marker onto the face if it's wrong,
then press y (you can stand on it), s (smear: you can use it with a foot, but not stand on it)
or n (no). a / d = previous / next face without answering, r = put the marker back,
x = remove the marker (and its answer), q = save and quit. Every change is saved at once.
Writes field_captures_volumes/taps.json (marker positions, `checked`) and standable.json."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

from cases import cases, crop_box

TAPS = Path("field_captures_volumes/taps.json")
ANSWERS = Path("field_captures_volumes/standable.json")
KEYS = {ord("y"): "yes", ord("s"): "smear", ord("n"): "no"}
VIEW_H, PANEL_W = 900, 560


def main():
    taps_doc = json.loads(TAPS.read_text())
    taps = taps_doc["taps"]
    answers = json.loads(ANSWERS.read_text()) if ANSWERS.exists() else {
        "_help": "#38 slice 9b right answers, from the human (check_markers.py). One entry per marker in taps.json, "
                 "same order. standable: yes = you can stand on it, smear = you can use it with a foot (press or "
                 "friction) but not stand on it, no = can't use it with a foot.",
        "min_foot_depth_cm": None, "answers": {}}
    got = input(f"Smallest face depth you'd stand on, cm (Enter keeps {answers['min_foot_depth_cm']}): ").strip()
    if got:
        answers["min_foot_depth_cm"] = float(got)

    def save():
        TAPS.write_text(json.dumps(taps_doc, indent=1))
        ANSWERS.write_text(json.dumps(answers, indent=1))

    cv2.namedWindow("markers")
    for c in cases():
        key = next((k for k in taps if c["name"] in (k, k[11:17])), None)
        if key is None or (sys.argv[1:] and not any(a in key for a in sys.argv[1:])):
            continue
        marks, original = taps[key], [dict(t) for t in taps[key]]
        ans = answers["answers"].setdefault(key, [{"face": t["face"], "standable": None} for t in marks])
        truth = {f["name"]: f["angle_deg"] for f in c["faces"]}
        H, W = c["mask"].shape
        x0, y0, x1, y1 = crop_box(c["mask"], pad=0.4)
        s = VIEW_H / (y1 - y0)
        crop = cv2.resize(cv2.cvtColor(c["rgb"][y0:y1, x0:x1], cv2.COLOR_RGB2BGR), None, fx=s, fy=s)
        outline, _ = cv2.findContours(c["mask"][y0:y1, x0:x1].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        outline = [(o * s).astype(np.int32) for o in outline]
        state = {"i": 0}

        def click(event, x, y, *_):
            if event == cv2.EVENT_LBUTTONDOWN and x < crop.shape[1]:
                m = marks[state["i"]]
                m["x"], m["y"] = round((x0 + x / s) / W, 5), round((y0 + y / s) / H, 5)
                save()

        cv2.setMouseCallback("markers", click)
        while state["i"] < len(marks):
            i = state["i"]
            view = crop.copy()
            cv2.drawContours(view, outline, -1, (255, 255, 255), 2)
            for k, m in enumerate(marks):
                p = (int((m["x"] * W - x0) * s), int((m["y"] * H - y0) * s))
                cur = k == i
                cv2.circle(view, p, 16 if cur else 10, (0, 0, 0), -1)
                cv2.circle(view, p, 12 if cur else 7, (0, 0, 255) if cur else (0, 255, 255), -1)
                for col, w in (((0, 0, 0), 6), ((0, 0, 255) if cur else (0, 255, 255), 2)):
                    cv2.putText(view, str(k + 1), (p[0] + 16, p[1] + 10), 0, 1.1, col, w)
            panel = np.full((VIEW_H, PANEL_W, 3), 255, np.uint8)
            lines = [f"{key}", "wall beside: " + ("unknown" if c["wall_deg"] is None else f"{c['wall_deg']:+} deg (+ overhang / - slab)"), ""]
            for k, m in enumerate(marks):
                a = truth.get(m["face"])
                lines.append(f"{'>' if k == i else ' '} {k + 1}. {m['face']}  [{'?' if a is None else f'{a:+} deg'}]"
                             f"  -> {ans[k]['standable'] or '-'}")
            lines += ["", f"Marker {i + 1}: is it on '{marks[i]['face']}'?",
                      "  click = move it there", "Can you stand on that face?",
                      "  y = stand   s = smear   n = no", "a / d = prev / next   r = reset", "x = remove this marker   q = quit"]
            for k, line in enumerate(lines):
                cv2.putText(panel, line, (10, 30 + 30 * k), 0, 0.6, (0, 0, 0), 1 + (line.startswith(">")))
            cv2.imshow("markers", np.hstack([view, panel]))
            k = cv2.waitKey(50) & 0xFF
            if k == ord("q") or cv2.getWindowProperty("markers", cv2.WND_PROP_VISIBLE) < 1:
                save()
                return
            if k in KEYS:
                ans[i]["standable"], marks[i]["checked"] = KEYS[k], True
                save()
                state["i"] += 1
            elif k == ord("d"):
                state["i"] += 1
            elif k == ord("a"):
                state["i"] = max(i - 1, 0)
            elif k == ord("r"):
                marks[i].update(x=original[i]["x"], y=original[i]["y"])
                save()
            elif k == ord("x"):
                del marks[i], ans[i], original[i]
                save()
    cv2.destroyAllWindows()
    left = [f"{k} {a['face']}" for k, v in answers["answers"].items() for a in v if a["standable"] is None]
    print("All faces answered." if not left else "Still to answer: " + "; ".join(left))


if __name__ == "__main__":
    main()
