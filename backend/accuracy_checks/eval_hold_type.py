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

Usage (from backend/):
  uv run python -m accuracy_checks.eval_hold_type                 # every capture
  uv run python -m accuracy_checks.eval_hold_type 173933 174933   # only folders containing these
  uv run python -m accuracy_checks.eval_hold_type --parallel 5    # 5 photos at once
"""

import argparse
import asyncio
import json
import os
import statistics
import tempfile
from collections import Counter
from pathlib import Path

from PIL import Image, ImageOps

from wall_analysis import hold_type

ROOT = Path(__file__).resolve().parents[2]
CAPTURES = ROOT / "backend" / "field_captures"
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


def load(folder: Path) -> tuple[Image.Image, list[dict]]:
    capture = json.loads((folder / "capture.json").read_text())
    image = ImageOps.exif_transpose(Image.open(folder / capture["photo"]["file"]))
    image.load()
    return image, capture["detections"]


def _save_sheets(image: Image.Image, detections: list[dict], dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for k, sheet in enumerate(hold_type.build_sheets(image, detections)):
        (dest / f"sheet_{k}.jpg").write_bytes(sheet.jpeg)


async def _one(folder: Path, out: Path, client, budget_s: float | None) -> dict | None:
    #Decoding (37-146 MB) and the sheets run in threads, as in the API, so a
    #burst doesn't stall the other photos' calls on the event loop.
    image, detections = await asyncio.to_thread(load, folder)
    dest = out / folder.name
    await asyncio.to_thread(_save_sheets, image, detections, dest)
    #Hand the photo to classify() without keeping a reference here (it frees
    #it once its sheets are built), as run_hold_type_job does.
    photo = [image]
    del image
    try:
        result = await hold_type.classify(photo.pop(), detections, client, budget_s=budget_s)
    except hold_type.HoldTypeError as e:
        print(f"{folder.name}: FAILED - {e}")
        return None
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


async def run(folders: list[Path], out: Path, parallel: int = 1, budget_s: float | None = DEFAULT_BUDGET_S) -> None:
    client = hold_type.get_async_client()
    rows = []
    for start in range(0, len(folders), max(1, parallel)):
        batch = folders[start:start + max(1, parallel)]
        results = await asyncio.gather(*(_one(f, out, client, budget_s) for f in batch), return_exceptions=True)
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("only", nargs="*", help="only capture folders whose name contains one of these")
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "eval_hold_type")
    parser.add_argument("--parallel", type=int, default=1, help="photos classified at once (default 1)")
    parser.add_argument("--budget", type=float, default=DEFAULT_BUDGET_S,
                        help=f"seconds per photo, building the sheets included, as the API job (default {DEFAULT_BUDGET_S:g}; 0 = none)")
    args = parser.parse_args()
    folders = sorted(
        f for f in CAPTURES.iterdir()
        if (f / "capture.json").exists() and (not args.only or any(o in f.name for o in args.only))
    )
    _load_env_key()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        parser.error("no ANTHROPIC_API_KEY: set it in the shell or in the repo's .env")
    print(f"budget per photo: {args.budget:g} s" if args.budget > 0 else "budget per photo: none")
    asyncio.run(run(folders, args.out, args.parallel, args.budget if args.budget > 0 else None))


if __name__ == "__main__":
    main()
