"""Hold type classification (#43, plan 3): name every detected hold.

YOLO finds the holds; this names them. Each HOLD / VOLUME detection is cropped
from the full-resolution photo, the crops are packed into numbered contact
sheets, and Claude Haiku labels every crop on a sheet in one call (one call
per sheet, run in parallel).

The type list and the one-line identifications are in hold_type_defs.py
(docs/hold_types.md, word for word).

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 1".
"""

import asyncio
import base64
import io
import json
import math
import time
import weakref
from dataclasses import dataclass

import anthropic
from PIL import Image, ImageDraw, ImageFont

#The types and their definitions (docs/hold_types.md), re-exported here.
from wall_analysis.hold_type_defs import HOLD_TYPE_DEFINITIONS, HOLD_TYPES, MACRO_VS_VOLUME  # noqa: F401

MODEL = "claude-haiku-5-5"

#Claude Haiku 5.5 list prices, USD per token (prompts under 100K tokens).
#Used only to report cost; the bill is the source of truth.
INPUT_USD_PER_TOKEN = 0.10 / 1_000_000
OUTPUT_USD_PER_TOKEN = 0.50 / 1_000_000

CLASSIFIED_CLASSES = ("HOLD", "VOLUME")

#Sheet layout: 150 px cells, at most 10 across, so even a full grid
#(1500 px) stays under the 1568 px long side above which the API shrinks
#images (which would blur small holds). At 15 per sheet a sheet is 4 x 4.
CELL_PX = 150
MAX_COLS = 10
#Smaller sheets, run in parallel, answer faster: the time is set by the
#longest answer (about 28 output tokens per hold). Measured on the 15 field
#captures, 2026-11-28: 100 per sheet gave p90 8.7 s, 30 gave 6.0 s, 15 gave
#3.7 s (cost rises with the system prompt repeated per call); see the handover.
MAX_PER_SHEET = 15
MAX_SHEET_SIDE = 1568
#Context around each hold, as a fraction of its bounding box's larger side.
PAD_FRAC = 0.25
MIN_PAD_PX = 8
OUTLINE_RGB = (255, 0, 255)
BACKGROUND_RGB = (40, 40, 40)
JPEG_QUALITY = 85

#Output budget per sheet. An answer is about 28 tokens per hold (measured);
#the cap stops a runaway answer being billed far past that.
MAX_TOKENS_PER_HOLD = 60
MAX_TOKENS_BASE = 200

#Time limits. Calls normally take 2-4 s (spec AC 1: 5 s target). One SDK
#retry (get_async_client) at most; each attempt is cut at REQUEST_TIMEOUT_S,
#and the whole sheet - retries and waiting for a call slot included - at
#SHEET_TIMEOUT_S, after which its holds get "?" (spec: partial failure).
REQUEST_TIMEOUT_S = 15.0
SHEET_TIMEOUT_S = 20.0
#A sheet that only gets its call slot with less than this left of its
#SHEET_TIMEOUT_S isn't sent: it couldn't finish, and a started call may be billed.
MIN_CALL_SECONDS = 5.0
#These must stay in order: MIN_CALL_SECONDS < REQUEST_TIMEOUT_S <=
#SHEET_TIMEOUT_S < api.main.HOLD_TYPES_MAX_WAIT_SECONDS < HOLD_TYPES_STALE_SECONDS.
#Requests in flight at once, across every photo this process is classifying,
#so a burst of uploads can't run into the API's rate limit all at once.
MAX_CONCURRENT_CALLS = 8


SYSTEM_PROMPT = (
    "You classify climbing holds on an indoor bouldering wall.\n\n"
    "You are shown a contact sheet: a grid of close-up crops, one per detected hold. "
    "Each crop has its id in the top-left corner and the hold's detected outline drawn in magenta. "
    "Classify the hold inside the outline, not its neighbours.\n\n"
    "Hold types (pick the best one for each hold):\n"
    + "\n".join(f"- {name}: {text}" for name, text in HOLD_TYPE_DEFINITIONS.items())
    + f"\n\nMacro vs volume: {MACRO_VS_VOLUME}\n\n"
    "For each hold give: type (one of the types above, or \"unsure\" only if you really can't tell), "
    "type2 (a second type when the hold is genuinely both, e.g. a sloping pinch, otherwise \"none\"), "
    "and confidence (0 to 1, how likely your type is right). Answer for every id on the sheet."
)

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "holds": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "type": {"type": "string", "enum": [*HOLD_TYPES, "unsure"]},
                    "type2": {"type": "string", "enum": [*HOLD_TYPES, "none"]},
                    "confidence": {"type": "number"},
                },
                "required": ["id", "type", "type2", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["holds"],
    "additionalProperties": False,
}


class HoldTypeError(RuntimeError):
    """A classification call failed (API error, refusal, truncated or
    unparseable answer, time limit). classify() raises it only when every
    sheet of a photo failed; otherwise the failed sheets' holds get "?"."""


@dataclass
class Sheet:
    ids: list[int]
    jpeg: bytes
    size: tuple[int, int]


#Created lazily (tests patch this), like coaching/worker.py's client.
_async_client = None


def get_async_client():
    global _async_client
    if _async_client is None:
        #One retry, not the SDK's default two: a slow retry only delays the
        #"?" the sheet would get anyway (SHEET_TIMEOUT_S).
        _async_client = anthropic.AsyncAnthropic(max_retries=1)
    return _async_client


#One call-slot semaphore per event loop (an asyncio primitive can't be shared
#across loops; tests run each on its own). Rebuilt if the limit changes.
_call_slots = weakref.WeakKeyDictionary()


def _slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    entry = _call_slots.get(loop)
    if entry is None or entry[0] != MAX_CONCURRENT_CALLS:
        entry = (MAX_CONCURRENT_CALLS, asyncio.Semaphore(MAX_CONCURRENT_CALLS))
        _call_slots[loop] = entry
    return entry[1]


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  #Pillow < 10.1 has no sized default font
        return ImageFont.load_default()


_LABEL_FONT = _font(22)


def _cell(image: Image.Image, det: dict) -> Image.Image:
    """One hold's crop, fitted into a CELL_PX square with its outline and id."""
    w, h = image.size
    pts = [(p["x"] * w, p["y"] * h) for p in det.get("polygon") or []]
    if not pts:
        c = det["centroid"]
        pts = [(c["x"] * w, c["y"] * h)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    side = max(x1 - x0, y1 - y0)
    side += 2 * max(PAD_FRAC * side, MIN_PAD_PX)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    #Square crop so nothing is stretched; clamped to the photo.
    left = int(max(0, math.floor(cx - side / 2)))
    top = int(max(0, math.floor(cy - side / 2)))
    right = int(min(w, math.ceil(cx + side / 2)))
    bottom = int(min(h, math.ceil(cy + side / 2)))
    if right <= left:
        right = min(w, left + 1)
    if bottom <= top:
        bottom = min(h, top + 1)

    crop = image.crop((left, top, right, bottom)).convert("RGB")
    scale = CELL_PX / max(crop.size)
    new_size = (max(1, round(crop.size[0] * scale)), max(1, round(crop.size[1] * scale)))
    crop = crop.resize(new_size, Image.LANCZOS)

    cell = Image.new("RGB", (CELL_PX, CELL_PX), BACKGROUND_RGB)
    ox, oy = (CELL_PX - new_size[0]) // 2, (CELL_PX - new_size[1]) // 2
    cell.paste(crop, (ox, oy))

    draw = ImageDraw.Draw(cell)
    if len(pts) >= 3:
        outline = [(ox + (x - left) * scale, oy + (y - top) * scale) for x, y in pts]
        draw.line(outline + [outline[0]], fill=OUTLINE_RGB, width=2)
    label = str(det["id"])
    bbox = draw.textbbox((0, 0), label, font=_LABEL_FONT)
    draw.rectangle((0, 0, bbox[2] + 6, bbox[3] + 4), fill=(0, 0, 0))
    draw.text((3, 1), label, fill=(255, 255, 255), font=_LABEL_FONT)
    return cell


def build_sheets(image: Image.Image, detections: list[dict]) -> list[Sheet]:
    """Pack every HOLD / VOLUME detection into numbered contact sheets of at
    most MAX_PER_SHEET crops each. `image` is the full-resolution upright photo
    the detections' normalized polygons refer to."""
    dets = [d for d in detections if d.get("class_name") in CLASSIFIED_CLASSES]
    sheets: list[Sheet] = []
    for start in range(0, len(dets), MAX_PER_SHEET):
        chunk = dets[start:start + MAX_PER_SHEET]
        cols = min(MAX_COLS, math.ceil(math.sqrt(len(chunk))))
        rows = math.ceil(len(chunk) / cols)
        sheet = Image.new("RGB", (cols * CELL_PX, rows * CELL_PX), BACKGROUND_RGB)
        for k, det in enumerate(chunk):
            sheet.paste(_cell(image, det), ((k % cols) * CELL_PX, (k // cols) * CELL_PX))
        buf = io.BytesIO()
        sheet.save(buf, format="JPEG", quality=JPEG_QUALITY)
        sheets.append(Sheet(ids=[d["id"] for d in chunk], jpeg=buf.getvalue(), size=sheet.size))
    return sheets


def _confidence(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return min(1.0, max(0.0, float(value)))


def parse_answer(answer: dict, ids: list[int]) -> dict[int, dict]:
    """One sheet's answer -> {id: {type, type2, confidence}} for every id in
    `ids`. Unknown types ("unsure" included) become None; ids the model
    skipped get all None; ids not on the sheet are ignored; the first answer
    for a repeated id wins."""
    wanted = set(ids)
    found: dict[int, dict] = {}
    items = answer.get("holds") if isinstance(answer, dict) else None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        hold_id = item.get("id")
        if isinstance(hold_id, bool) or not isinstance(hold_id, int) or hold_id not in wanted or hold_id in found:
            continue
        t = item.get("type")
        t = t if t in HOLD_TYPES else None
        t2 = item.get("type2")
        #A second type only makes sense alongside a first one.
        t2 = t2 if t is not None and t2 in HOLD_TYPES and t2 != t else None
        found[hold_id] = {"type": t, "type2": t2, "confidence": _confidence(item.get("confidence"))}
    empty = {"type": None, "type2": None, "confidence": None}
    return {i: found.get(i, dict(empty)) for i in ids}


async def _classify_sheet(client, sheet: Sheet, deadline: float) -> tuple[dict[int, dict], int, int]:
    """One sheet's call and answer. Any failure is raised as HoldTypeError.
    `deadline` is the event-loop time by which the sheet must be done."""
    try:
        async with _slots():
            left = deadline - asyncio.get_running_loop().time()
            if left < MIN_CALL_SECONDS:
                raise HoldTypeError(f"hold type sheet got a call slot with only {max(left, 0):.1f} s left; not sent")
            response = await _request(client, sheet, timeout=min(REQUEST_TIMEOUT_S, left))
        if response.stop_reason == "refusal":
            raise HoldTypeError("hold type call was refused")
        if response.stop_reason == "max_tokens":
            raise HoldTypeError("hold type answer was cut off (max_tokens)")
        text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
        try:
            answer = json.loads(text)
        except (TypeError, ValueError) as e:
            raise HoldTypeError("hold type answer wasn't valid JSON") from e
        usage = response.usage
        return parse_answer(answer, sheet.ids), int(usage.input_tokens or 0), int(usage.output_tokens or 0)
    except HoldTypeError:
        raise
    except Exception as e:
        #Anything else (an API error, a response missing a field): this sheet
        #fails and its holds get "?"; the photo's other sheets carry on.
        raise HoldTypeError(f"hold type call failed: {type(e).__name__}: {e}") from e


async def _request(client, sheet: Sheet, timeout: float):
    return await client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS_PER_HOLD * len(sheet.ids) + MAX_TOKENS_BASE,
        system=SYSTEM_PROMPT,
        #Speed (spec AC 1): no thinking, low effort. Haiku 5.5 accepts
        #disabled thinking at effort high or below.
        thinking={"type": "disabled"},
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": ANSWER_SCHEMA},
        },
        messages=[{
            "role": "user",
            "content": [
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": base64.standard_b64encode(sheet.jpeg).decode("ascii"),
                    },
                },
                {"type": "text", "text": f"Classify every hold on this sheet. Ids: {sheet.ids}"},
            ],
        }],
        timeout=timeout,
    )


async def _sheet_or_error(client, sheet: Sheet):
    """A sheet's result, or the HoldTypeError it failed with (time limit included)."""
    deadline = asyncio.get_running_loop().time() + SHEET_TIMEOUT_S
    try:
        return await asyncio.wait_for(_classify_sheet(client, sheet, deadline), SHEET_TIMEOUT_S)
    except HoldTypeError as e:
        return e
    except TimeoutError:
        return HoldTypeError(f"hold type sheet took over {SHEET_TIMEOUT_S:g} s")
    except Exception as e:  #defensive: _classify_sheet wraps its own errors
        return HoldTypeError(f"hold type sheet failed: {type(e).__name__}: {e}")


async def classify(image: Image.Image, detections: list[dict], client) -> dict:
    """Classify every HOLD / VOLUME detection. A sheet that fails gives its
    holds "?" and the rest keep their types; raises HoldTypeError only if
    every sheet failed."""
    started = time.perf_counter()
    sheets = await asyncio.to_thread(build_sheets, image, detections)
    #The decoded photo (37-146 MB) isn't needed once the sheets exist; don't
    #hold it through the network calls. The caller drops its own reference.
    del image
    results = await asyncio.gather(*(_sheet_or_error(client, sh) for sh in sheets))

    errors = [r for r in results if isinstance(r, HoldTypeError)]
    if sheets and len(errors) == len(sheets):
        raise HoldTypeError(f"every hold type sheet failed: {errors[0]}") from errors[0]

    empty = {"type": None, "type2": None, "confidence": None}
    by_id: dict[int, dict] = {}
    input_tokens = output_tokens = 0
    for sheet, result in zip(sheets, results):
        if isinstance(result, HoldTypeError):
            by_id.update({i: dict(empty) for i in sheet.ids})
            continue
        parsed, tokens_in, tokens_out = result
        by_id.update(parsed)
        input_tokens += tokens_in
        output_tokens += tokens_out

    types = [
        {"id": d["id"], **by_id[d["id"]], "source": "vlm"}
        for d in detections
        if d.get("class_name") in CLASSIFIED_CLASSES and d["id"] in by_id
    ]
    return {
        "status": "done",
        "types": types,
        "model": MODEL,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
        "cost_usd": input_tokens * INPUT_USD_PER_TOKEN + output_tokens * OUTPUT_USD_PER_TOKEN,
        "seconds": round(time.perf_counter() - started, 3),
        "failed_sheets": len(errors),
    }
