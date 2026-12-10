"""DEV ONLY - run the hold type classifier (#43) on the real-phone field
captures and report time, cost and coverage per photo. Not used by the API.
Slice 2 adds accuracy against the human's labels (hold_types.json per capture).

Each capture's photo and the exact detections /detect saw on the day go
through wall_analysis.hold_type.classify, so this is the same work the API's
background job does (no YOLO). It makes real Claude calls and costs money:
about 0.1p per photo with Haiku.

Writes each capture's contact sheets and result to --out (default: a temp
folder) so the sheets and answers can be checked by eye.

Uses the API's own client (hold_type.get_async_client: no SDK retries;
classify's retry pass re-sends what failed) and call limit. --parallel N classifies N photos at once, as a burst of uploads
would, so competition for call slots shows in the times. Photos are decoded
and the sheets saved in threads, off the event loop, so they don't inflate
the other photos' times; a capture that can't be read is reported and
skipped.

Slice 2 adds:
- Accuracy against the human's labels (field_captures/<capture>/hold_types.json,
  written with accuracy_checks.label_hold_types), printed after every run, or
  on saved answers with --score-only (no API calls). See hold_type_metrics.py.
  If blind second labels exist (hold_types_2.json), it also prints the human's
  agreement with themselves and the model against the blind labels.
- --config, to score other set-ups on the same labels (spec AC 3):
    haiku-sheets  production: classify() with contact sheets (the default)
    haiku-crops   Haiku, one 400 px crop per hold, 15 holds per call
    sonnet-crops  Sonnet 5.5, the same crops (about 20x Haiku's price)
  Each config saves to its own folder, so the answers can be re-scored.
- --compare DIR: how often this run's types agree with another saved run's
  (run-to-run agreement).

Usage (from backend/):
  uv run python -m accuracy_checks.eval_hold_type                 # every capture
  uv run python -m accuracy_checks.eval_hold_type 173933 174933   # only folders containing these
  uv run python -m accuracy_checks.eval_hold_type --parallel 5    # 5 photos at once
  uv run python -m accuracy_checks.eval_hold_type --config sonnet-crops --parallel 5
  uv run python -m accuracy_checks.eval_hold_type --score-only    # re-score saved answers
"""

import argparse
import asyncio
import base64
import io
import json
import math
import os
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from accuracy_checks import hold_type_metrics as metrics
from wall_analysis import hold_type

ROOT = Path(__file__).resolve().parents[2]
CAPTURES = ROOT / "backend" / "field_captures"
LABEL_FILES = {1: "hold_types.json", 2: "hold_types_2.json"}

#Set-ups scored on the same labels (spec AC 3). "sheets" is production's
#classify(); "crops" sends each hold as its own bigger image.
CONFIGS = {
    "haiku-sheets": {"model": hold_type.MODEL, "layout": "sheets"},
    "haiku-crops": {"model": "claude-haiku-5-5", "layout": "crops"},
    "sonnet-crops": {"model": "claude-sonnet-5-5", "layout": "crops"},
}
#USD per token (input, output), list prices for prompts under 100K tokens.
PRICES = {
    "claude-haiku-5-5": (0.10 / 1_000_000, 0.50 / 1_000_000),
    "claude-sonnet-5-5": (2.00 / 1_000_000, 10.00 / 1_000_000),
}
CROP_PX = 400
CROPS_PER_CALL = 15
CROP_CALLS_AT_ONCE = 8
CROP_REQUEST_TIMEOUT_S = 90.0
_SHEET_TEXT = (
    "You are shown a contact sheet: a grid of close-up crops, one per detected hold. "
    "Each crop has its id in the top-left corner and the hold's detected outline drawn in magenta. "
)
_CROP_TEXT = (
    "You are shown close-up crops, one per detected hold, each after a line giving its id. "
    "The hold's detected outline is drawn in magenta. "
)
assert _SHEET_TEXT in hold_type.SYSTEM_PROMPT, "hold_type.SYSTEM_PROMPT changed: update _SHEET_TEXT"
CROPS_SYSTEM_PROMPT = hold_type.SYSTEM_PROMPT.replace(_SHEET_TEXT, _CROP_TEXT)
#The API job's budget (api.main.HOLD_TYPES_JOB_BUDGET_SECONDS; not imported,
#to keep Redis/Celery/YOLO out of this script), so slow-to-build photos are
#cut off here as they would be in production.
DEFAULT_BUDGET_S = 17.0
#Rough exchange rate, only for printing pence next to the USD figure.
GBP_PER_USD = 0.79


def _load_env_key() -> None:
    """Use the repo's .env key when the shell has none (docker-compose reads
    the same file). The key is never printed."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.strip().partition("=")
        name = name.strip().removeprefix("export ").strip()
        if not sep or name != "ANTHROPIC_API_KEY":
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):
            #Quoted: everything up to the closing quote.
            value = value[1:].split(value[0], 1)[0]
        else:
            #Unquoted: an inline " # comment" isn't part of the value.
            value = value.split(" #", 1)[0].strip()
        if value:
            os.environ["ANTHROPIC_API_KEY"] = value


def load(folder: Path) -> tuple[Image.Image, list[dict], list | None]:
    """The photo, the detections /detect saw, and the scale's wall angle per
    detection (what the API job passes to classify)."""
    capture = json.loads((folder / "capture.json").read_text())
    image = ImageOps.exif_transpose(Image.open(folder / capture["photo"]["file"]))
    image.load()
    return image, capture["detections"], (capture.get("scale") or {}).get("angles_deg")


def _save_sheets(image: Image.Image, detections: list[dict], dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for k, sheet in enumerate(hold_type.build_sheets(image, detections)):
        (dest / f"sheet_{k}.jpg").write_bytes(sheet.jpeg)


def _crop_jpeg(image: Image.Image, det: dict) -> bytes:
    """One hold's square crop (the same 25% padding as the sheets), scaled to
    CROP_PX with its outline drawn: the sheets' cell, bigger and without the id."""
    w, h = image.size
    pts = [(p["x"] * w, p["y"] * h) for p in det.get("polygon") or []] or [
        (det["centroid"]["x"] * w, det["centroid"]["y"] * h)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    side = max(max(xs) - min(xs), max(ys) - min(ys))
    side += 2 * max(hold_type.PAD_FRAC * side, hold_type.MIN_PAD_PX)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    left, top = int(max(0, math.floor(cx - side / 2))), int(max(0, math.floor(cy - side / 2)))
    right = int(min(w, max(left + 1, math.ceil(cx + side / 2))))
    bottom = int(min(h, max(top + 1, math.ceil(cy + side / 2))))
    crop = image.crop((left, top, right, bottom)).convert("RGB")
    scale = CROP_PX / max(crop.size)
    crop = crop.resize((max(1, round(crop.size[0] * scale)), max(1, round(crop.size[1] * scale))), Image.LANCZOS)
    if len(pts) >= 3:
        outline = [((x - left) * scale, (y - top) * scale) for x, y in pts]
        ImageDraw.Draw(crop).line(outline + [outline[0]], fill=hold_type.OUTLINE_RGB, width=2)
    buf = io.BytesIO()
    crop.save(buf, format="JPEG", quality=hold_type.JPEG_QUALITY)
    return buf.getvalue()


async def _crop_call(client, model: str, batch: list[tuple[int, bytes]], slots: asyncio.Semaphore,
                     angles: dict[int, float]):
    content = []
    for hold_id, jpeg in batch:
        content.append({"type": "text", "text": f"Hold id {hold_id}:"})
        content.append({"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(jpeg).decode("ascii")}})
    ids = [i for i, _ in batch]
    content.append({"type": "text", "text": hold_type.request_text(ids, angles)})
    #Thinking off for speed and a like-for-like comparison: Haiku 5.5 takes
    #"disabled"; Sonnet 5.5 rejects that (400) and takes "between_tools".
    thinking = {"type": "between_tools"} if "sonnet" in model else {"type": "disabled"}
    async with slots:
        response = await client.messages.create(
            model=model,
            max_tokens=hold_type.MAX_TOKENS_PER_HOLD * len(ids) + hold_type.MAX_TOKENS_BASE,
            system=CROPS_SYSTEM_PROMPT,
            thinking=thinking,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": hold_type.ANSWER_SCHEMA}},
            messages=[{"role": "user", "content": content}],
            timeout=CROP_REQUEST_TIMEOUT_S,
        )
    if response.stop_reason in ("refusal", "max_tokens"):
        raise hold_type.HoldTypeError(f"crop call ended with {response.stop_reason}")
    text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
    return hold_type.parse_answer(json.loads(text), ids), response.usage.input_tokens, response.usage.output_tokens


async def classify_crops(image: Image.Image, detections: list[dict], client, model: str,
                         slots: asyncio.Semaphore, angles_deg: list | None = None) -> dict:
    """Eval-only: like classify(), but each hold is its own CROP_PX image,
    CROPS_PER_CALL holds per call, with one retry for a failed call. No time
    budget: this measures accuracy, not latency. Same result shape."""
    started = time.perf_counter()
    dets = [d for d in detections if d.get("class_name") in hold_type.CLASSIFIED_CLASSES]
    crops = await asyncio.to_thread(lambda: [(d["id"], _crop_jpeg(image, d)) for d in dets])
    batches = [crops[k:k + CROPS_PER_CALL] for k in range(0, len(crops), CROPS_PER_CALL)]
    angles = hold_type.angles_by_id(detections, angles_deg)
    by_id = {d["id"]: {"type": None, "type2": None, "confidence": None, "facing": None} for d in dets}
    tokens = [0, 0]
    retried = failed = 0

    async def one(batch):
        nonlocal retried, failed
        for attempt in (1, 2):
            try:
                parsed, t_in, t_out = await _crop_call(client, model, batch, slots, angles)
            except Exception as e:  #any failure: one retry, then its holds stay untyped
                print(f"  crop call failed (attempt {attempt}, ids from {batch[0][0]}): {type(e).__name__}: {e}")
                if attempt == 1:
                    retried += 1
                    continue
                failed += 1
                return
            tokens[0] += t_in
            tokens[1] += t_out
            by_id.update({i: v for i, v in parsed.items() if v["type"] is not None})
            return

    await asyncio.gather(*(one(b) for b in batches))
    price_in, price_out = PRICES[model]
    return {
        "status": "done",
        "types": [{"id": d["id"], **by_id[d["id"]], "source": "vlm"} for d in dets],
        "model": model,
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
        "cost_usd": tokens[0] * price_in + tokens[1] * price_out,
        "seconds": round(time.perf_counter() - started, 3),
        "retried_sheets": retried,
        "failed_sheets": failed,
    }


async def _one(folder: Path, out: Path, client, budget_s: float | None, config: str = "haiku-sheets",
               slots: asyncio.Semaphore | None = None) -> dict | None:
    #Decoding (37-146 MB) and the sheets run in threads, as in the API, so a
    #burst doesn't stall the other photos' calls on the event loop.
    image, detections, angles_deg = await asyncio.to_thread(load, folder)
    dest = out / folder.name
    if CONFIGS[config]["layout"] == "crops":
        dest.mkdir(parents=True, exist_ok=True)
        result = await classify_crops(image, detections, client, CONFIGS[config]["model"], slots, angles_deg)
        del image
        return _record(folder, dest, result)
    await asyncio.to_thread(_save_sheets, image, detections, dest)
    #Hand the photo to classify() without keeping a reference here (it frees
    #it once its sheets are built), as run_hold_type_job does.
    photo = [image]
    del image
    try:
        result = await hold_type.classify(photo.pop(), detections, client, budget_s=budget_s, angles_deg=angles_deg)
    except hold_type.HoldTypeError as e:
        print(f"{folder.name}: FAILED - {e}")
        return None
    return _record(folder, dest, result)


def _record(folder: Path, dest: Path, result: dict) -> dict:
    (dest / "result.json").write_text(json.dumps(result, indent=1))
    types = result["types"]
    typed = [t for t in types if t["type"] is not None]
    r = {
        "name": folder.name,
        "holds": len(types),
        "coverage": len(typed) / len(types) if types else 1.0,
        "seconds": result["seconds"],
        "cost_usd": result["cost_usd"],
        "tokens_in": result["usage"]["input_tokens"],
        "tokens_out": result["usage"]["output_tokens"],
        "counts": Counter(t["type"] or "?" for t in types),
        "failed_sheets": result.get("failed_sheets", 0),
        "retried_sheets": result.get("retried_sheets", 0),
    }
    print(
        f"{r['name']}: {r['holds']:3d} holds  {r['seconds']:5.2f}s  "
        f"{r['tokens_in']:5d} in / {r['tokens_out']:5d} out  "
        f"${r['cost_usd']:.5f} ({r['cost_usd'] * GBP_PER_USD * 100:.3f}p)  "
        f"coverage {r['coverage']:.0%}  retried sheets {r['retried_sheets']}  failed sheets {r['failed_sheets']}  {dict(r['counts'].most_common())}"
    )
    return r


async def run(folders: list[Path], out: Path, parallel: int = 1, budget_s: float | None = DEFAULT_BUDGET_S,
              config: str = "haiku-sheets") -> None:
    client = hold_type.get_async_client()
    slots = asyncio.Semaphore(CROP_CALLS_AT_ONCE)
    rows = []
    for start in range(0, len(folders), max(1, parallel)):
        batch = folders[start:start + max(1, parallel)]
        results = await asyncio.gather(*(_one(f, out, client, budget_s, config, slots) for f in batch),
                                       return_exceptions=True)
        for folder, r in zip(batch, results):
            if isinstance(r, BaseException):
                #One unreadable capture doesn't abort the batch.
                print(f"{folder.name}: ERROR - {type(r).__name__}: {r}")
            elif r is not None:
                rows.append(r)
        if any(isinstance(r, (KeyboardInterrupt, asyncio.CancelledError)) for r in results):
            raise KeyboardInterrupt

    if not rows:
        return
    secs = sorted(r["seconds"] for r in rows)
    p90 = secs[min(len(secs) - 1, round(0.9 * (len(secs) - 1)))]
    costs = [r["cost_usd"] for r in rows]
    total = Counter()
    for r in rows:
        total.update(r["counts"])
    holds = sum(r["holds"] for r in rows)
    print(
        f"\n{len(rows)} photos, {holds} holds | time median {statistics.median(secs):.2f}s, "
        f"p90 {p90:.2f}s (target 5 s) | cost mean ${statistics.mean(costs):.5f} "
        f"({statistics.mean(costs) * GBP_PER_USD * 100:.3f}p, target 0.3p) | "
        f"coverage {sum(r['coverage'] * r['holds'] for r in rows) / holds:.1%} (target 100%) | "
        f"retried sheets {sum(r['retried_sheets'] for r in rows)}, failed {sum(r['failed_sheets'] for r in rows)}"
    )
    print(f"types: {dict(total.most_common())}")
    print(f"sheets and answers: {out}")


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _types(pred: dict[int, dict]) -> dict[int, str | None]:
    return {i: p["type"] for i, p in pred.items()}


def report(folders: list[Path], out: Path, compare: Path | None = None) -> None:
    """Scores the saved answers in `out` against the human's labels (pass 1,
    and the blind pass 2 where it exists) and prints the tables."""
    truth1: dict[tuple[str, int], tuple] = {}
    truth2: dict[tuple[str, int], tuple] = {}
    pred: dict[tuple[str, int], dict] = {}
    facing_truth: dict[tuple[str, int], str] = {}
    facing_pred: dict[tuple[str, int], str | None] = {}
    turned: set[tuple[str, int]] = set()
    prefill1: dict[tuple[str, int], str | None] = {}
    flags = Counter()
    other: dict[tuple[str, int], str | None] = {}
    labelled = 0
    for folder in folders:
        result = _read_json(out / folder.name / "result.json")
        if result:
            pred.update({(folder.name, i): p for i, p in metrics.predictions_from_result(result).items()})
            facing_pred.update({(folder.name, i): f for i, f in metrics.facings_from_result(result).items()})
        if compare:
            prev = _read_json(compare / folder.name / "result.json")
            if prev:
                other.update({(folder.name, i): p["type"]
                              for i, p in metrics.predictions_from_result(prev).items()})
        file1 = _read_json(folder / LABEL_FILES[1])
        if file1:
            labelled += 1
            t, f = metrics.truth_from_labels(file1)
            truth1.update({(folder.name, i): v for i, v in t.items()})
            flags.update(f)
            facings, turned_ids = metrics.orientation_from_labels(file1)
            facing_truth.update({(folder.name, i): v for i, v in facings.items()})
            turned.update((folder.name, i) for i in turned_ids)
            prefill1.update({(folder.name, int(k)): h.get("prefill") for k, h in file1["holds"].items()})
        file2 = _read_json(folder / LABEL_FILES[2])
        if file2:
            t, _ = metrics.truth_from_labels(file2)
            truth2.update({(folder.name, i): v for i, v in t.items()})

    print(f"\n=== accuracy ({out}) ===")
    if not truth1:
        print("no labels yet: label with  uv run python -m accuracy_checks.label_hold_types")
    else:
        print(f"{labelled} labelled captures; left out: {dict(flags) or 'none'}")
        print(metrics.format_score(metrics.score(truth1, pred), "vs your labels (pass 1)"))
        changed = metrics.agreement({k: v[0] for k, v in truth1.items()}, prefill1)
        if changed["n"]:
            print(f"you kept Haiku's pre-filled type on {changed['rate']:.1%} of {changed['n']} holds")
        print(metrics.format_facing(metrics.score_facing(facing_truth, facing_pred), "facing vs your labels (pass 1)"))
        on_turned = metrics.score({k: v for k, v in truth1.items() if k in turned}, pred)
        on_rest = metrics.score({k: v for k, v in truth1.items() if k not in turned}, pred)
        print(f"type accuracy on holds you ticked turned: {metrics.pct(on_turned['accuracy'])} of {on_turned['n']} | "
              f"on the other holds: {metrics.pct(on_rest['accuracy'])} of {on_rest['n']}")
    if truth2:
        print(metrics.format_score(metrics.score(truth2, pred), "vs your blind labels (pass 2)"))
        own = metrics.agreement({k: v[0] for k, v in truth1.items()}, {k: v[0] for k, v in truth2.items()})
        if own["n"]:
            print(f"your pass 1 vs blind pass 2: {own['rate']:.1%} the same on {own['n']} holds "
                  "(the most accuracy the labels can show)")
            same_holds = {k: v for k, v in pred.items() if k in truth2 and k in truth1}
            a1 = metrics.score({k: truth1[k] for k in same_holds}, same_holds)["accuracy"]
            a2 = metrics.score({k: truth2[k] for k in same_holds}, same_holds)["accuracy"]
            if a1 is not None and a2 is not None:
                print(f"on those captures the model scores {a1:.1%} vs pass 1 and {a2:.1%} vs blind pass 2 "
                      "(a big gap means the pre-fill swayed pass 1)")
    if compare:
        agree = metrics.agreement(_types(pred), other)
        if agree["n"]:
            print(f"run-to-run: {agree['rate']:.1%} of {agree['n']} holds got the same type as in {compare}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("only", nargs="*", help="only capture folders whose name contains one of these")
    parser.add_argument("--config", choices=list(CONFIGS), default="haiku-sheets")
    parser.add_argument("--out", type=Path, default=None,
                        help="where answers are saved (default: a temp folder per config)")
    parser.add_argument("--parallel", type=int, default=1, help="photos classified at once (default 1)")
    parser.add_argument("--budget", type=float, default=DEFAULT_BUDGET_S,
                        help=f"seconds per photo, building the sheets included, as the API job (default {DEFAULT_BUDGET_S:g}; 0 = none). haiku-sheets only")
    parser.add_argument("--score-only", action="store_true", help="score the saved answers; no API calls")
    parser.add_argument("--compare", type=Path, default=None,
                        help="another run's folder: print how often the types agree (run-to-run)")
    args = parser.parse_args()
    if args.out is None:
        name = "eval_hold_type" if args.config == "haiku-sheets" else f"eval_hold_type_{args.config}"
        args.out = Path(tempfile.gettempdir()) / name
    folders = sorted(
        f for f in CAPTURES.iterdir()
        if (f / "capture.json").exists() and (not args.only or any(o in f.name for o in args.only))
    )
    if not args.score_only:
        _load_env_key()
        if not os.environ.get("ANTHROPIC_API_KEY"):
            parser.error("no ANTHROPIC_API_KEY: set it in the shell or in the repo's .env")
        print(f"config: {args.config} ({CONFIGS[args.config]['model']})")
        if args.config == "haiku-sheets":
            print(f"budget per photo: {args.budget:g} s" if args.budget > 0 else "budget per photo: none")
        asyncio.run(run(folders, args.out, args.parallel, args.budget if args.budget > 0 else None, args.config))
    report(folders, args.out, args.compare)


if __name__ == "__main__":
    main()
