"""#38 slice 9b: can Claude judge which volume faces a climber can stand on?
Run from backend/: uv run python experiments/volume_faces/standable_test.py <out_dir> [runs]

Each volume crop, with the human's numbered markers (taps.json), goes to Opus 5.5 and Sonnet 5.5
`runs` times (default 3). Scored against the human's answers (standable.json) and, for the band,
the level readings. Writes <out_dir>/results.json and the marked crops sent. Costs about $2-4."""
import base64
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic
import cv2

from cases import cases, crop_box

MODELS = ["claude-opus-5-5", "claude-sonnet-5-5"]
TAPS = Path("field_captures_volumes/taps.json")
ANSWERS = Path("field_captures_volumes/standable.json")
MAX_SIDE = 1568  # Claude's vision works at up to about 1568 px on the long side; larger is downscaled anyway

# Bands of the spec's redesign decision: angle from vertical, + overhang (face points down) / - slab (points up)
BANDS = [(-45, "steep slab"), (-15, "slab"), (15, "vertical"), (45, "overhang"), (999, "roof")]

SYSTEM = """You judge climbing volumes (large bolt-on shapes on an indoor climbing wall) for a climbing coach.

You get a photo crop of one volume. Yellow numbered dots mark faces of the volume; each dot sits on the face it asks about.
For each marked face, judge how a climber can use it with a FOOT in normal use:
- "stand": you can stand on it, weight through the foot. Needs a face that points up enough that rubber doesn't slip, and at least about 7 cm of depth for the front of the foot (about 15 cm for a solid two-foot stand).
- "smear": you can use it with a foot but not stand on it: friction on a slope that is too steep to stand on, or pressing a foot against it (this includes pressing against faces that point sideways or down). About 2 cm of surface and a forefoot's width (8-10 cm) is enough.
- "no": not usable with a foot in normal use.
Judge the face itself. Don't credit nearby holds; the coach decides that separately.

Also give the face's band, its angle from vertical (+ = the face points down, overhanging; - = the face points up, slab):
- "steep slab": tilted more than 45 degrees back from vertical, pointing up (ledge-like)
- "slab": 15-45 degrees back, pointing up
- "vertical": within 15 degrees of vertical
- "overhang": 15-45 degrees forward, pointing down
- "roof": more than 45 degrees forward, pointing down (underside)
Gravity is straight down in the photo unless the wall angle says otherwise. Faces in shadow under the volume usually point down.

Also give the face's rough width in cm (bolt holes on climbing walls are typically 20-25 cm apart), your confidence, and a one-line reason."""

SCHEMA = {
    "type": "object",
    "properties": {"faces": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "marker": {"type": "integer"},
            "standable": {"type": "string", "enum": ["stand", "smear", "no"]},
            "band": {"type": "string", "enum": [b for _, b in BANDS]},
            "width_cm": {"type": "number"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "reason": {"type": "string"},
        },
        "required": ["marker", "standable", "band", "width_cm", "confidence", "reason"],
        "additionalProperties": False,
    }}},
    "required": ["faces"],
    "additionalProperties": False,
}


def band(angle_deg):
    return next(name for top, name in BANDS if angle_deg < top or top == 999)


def load_key():
    """The repo-root .env (it may start with a byte-order mark), unless the key is already set."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    for line in Path("../.env").read_text(encoding="utf-8-sig").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "ANTHROPIC_API_KEY":
            os.environ["ANTHROPIC_API_KEY"] = value.strip().strip('"')


def marked_crops(out):
    """Per volume: the marked crop (JPEG bytes), its markers and the truth per marker."""
    taps = json.loads(TAPS.read_text())["taps"]
    answers = json.loads(ANSWERS.read_text())["answers"]
    vols = []
    for c in cases():
        key = next((k for k in taps if c["name"] in (k, k[11:17])), None)
        if key is None:
            continue
        H, W = c["mask"].shape
        x0, y0, x1, y1 = crop_box(c["mask"], pad=0.3)
        img = cv2.cvtColor(c["rgb"][y0:y1, x0:x1], cv2.COLOR_RGB2BGR)
        s = min(1.0, MAX_SIDE / max(img.shape[:2]))
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        r = max(6, int(max(img.shape[:2]) / 120))
        for k, m in enumerate(taps[key]):
            p = (int((m["x"] * W - x0) * s), int((m["y"] * H - y0) * s))
            cv2.circle(img, p, r + 3, (0, 0, 0), -1)
            cv2.circle(img, p, r, (0, 255, 255), -1)
            for col, w in (((0, 0, 0), r // 2 + 3), ((0, 255, 255), max(2, r // 4))):
                cv2.putText(img, str(k + 1), (p[0] + r + 4, p[1] + r), 0, r / 10, col, w)
        cv2.imwrite(str(out / f"{key}.jpg"), img, [cv2.IMWRITE_JPEG_QUALITY, 90])
        angle = {f["name"]: f["angle_deg"] for f in c["faces"]}
        truth = [{"face": a["face"], "standable": {"yes": "stand"}.get(a["standable"], a["standable"]),
                  "angle_deg": angle.get(a["face"])} for a in answers[key]]
        vols.append({"key": key, "jpeg": cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes(),
                     "wall_deg": c["wall_deg"], "truth": truth})
    return vols


def ask(client, model, vol):
    wall = ("unknown (assume vertical)" if vol["wall_deg"] is None
            else f"{vol['wall_deg']:+} degrees from vertical (+ overhang / - slab)")
    text = f"Wall angle beside the volume: {wall}. Markers: 1 to {len(vol['truth'])}. Judge every marker."
    try:
        r = client.messages.create(
            model=model, max_tokens=16000, system=SYSTEM,
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.standard_b64encode(vol["jpeg"]).decode()}},
                {"type": "text", "text": text}]}])
    except anthropic.APIError as e:
        return {"error": f"{type(e).__name__}: {e}"}
    usage = {"in": r.usage.input_tokens, "out": r.usage.output_tokens}
    if r.stop_reason != "end_turn":
        return {"error": f"stop_reason {r.stop_reason}", "usage": usage}
    faces = {f["marker"]: f for f in json.loads(next(b.text for b in r.content if b.type == "text"))["faces"]}
    return {"faces": faces, "usage": usage}


def score(vols, runs):
    """Per model: stand-vs-not, three-way and band accuracy per run, stand-on-downward count, run agreement."""
    for model in MODELS:
        two, three, bands, down, agree, errors, n_face = [], [], [], 0, 0, 0, 0
        lines = []
        for v in vols:
            for k, t in enumerate(v["truth"]):
                got = [r["faces"].get(k + 1) for r in v["runs"][model] if "faces" in r]
                errors += runs - len(got)
                got = [g for g in got if g]
                if not got:
                    continue
                n_face += 1
                calls = [g["standable"] for g in got]
                two += [(c == "stand") == (t["standable"] == "stand") for c in calls]
                three += [c == t["standable"] for c in calls]
                down += sum(c == "stand" and (t["angle_deg"] or 0) > 0 for c in calls)
                agree += len(set(calls)) == 1
                if t["angle_deg"] is not None:
                    bands += [g["band"] == band(t["angle_deg"]) for g in got]
                maj = Counter(calls).most_common(1)[0][0]
                if maj != t["standable"]:
                    ang = "?" if t["angle_deg"] is None else f"{t['angle_deg']:+}"
                    lines.append(f"    {v['key'][:17]} #{k + 1} {t['face']} ({ang}): human {t['standable']}, "
                                 f"model {'/'.join(calls)} [{got[0]['reason']}]")
        pct = lambda xs: f"{100 * sum(xs) / len(xs):.0f}% ({sum(xs)}/{len(xs)})" if xs else "n/a"
        print(f"\n{model}: {n_face} faces, {errors} failed answers")
        print(f"  stand vs not: {pct(two)}   (pass >= 85%)")
        print(f"  'stand' on a downward face: {down}   (pass = 0)")
        print(f"  stand/smear/no: {pct(three)}   band: {pct(bands)}   all runs agree: {agree}/{n_face}")
        print("  majority answer differs from the human's:")
        print("\n".join(lines) or "    none")


def main():
    out = Path(sys.argv[1])
    runs = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    out.mkdir(parents=True, exist_ok=True)
    load_key()
    client = anthropic.Anthropic()
    vols = marked_crops(out)
    jobs = [(m, v) for m in MODELS for v in vols for _ in range(runs)]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(lambda j: ask(client, *j), jobs))
    for v in vols:
        v["runs"] = {m: [] for m in MODELS}
    for (m, v), r in zip(jobs, results):
        v["runs"][m].append(r)
    tokens = {m: [sum(r.get("usage", {}).get(x, 0) for (mm, _), r in zip(jobs, results) if mm == m)
                  for x in ("in", "out")] for m in MODELS}
    (out / "results.json").write_text(json.dumps(
        {"tokens": tokens, "volumes": [{k: v[k] for k in ("key", "wall_deg", "truth", "runs")} for v in vols]}, indent=1))
    score(vols, runs)
    print("\ntokens (in, out):", tokens)


if __name__ == "__main__":
    main()
