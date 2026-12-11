"""Hold type classification (#43, plan 3): name every detected hold.

YOLO finds the holds; this names them. Each HOLD / VOLUME detection is cropped
from the full-resolution photo, the crops are packed into numbered contact
sheets, and Claude Haiku labels every crop on a sheet in one call (one call
per sheet, run in parallel).

The type list and the one-line identifications are in hold_type_defs.py
(docs/hold_types.md, word for word).

Contract: docs/milestones/v0.2/43-hold-type/spec.md, "Contracts: slice 1" and
"Contracts: slice 2, orientation".
"""

import asyncio
import base64
import io
import json
import logging
import math
import time
import weakref
from dataclasses import dataclass

import anthropic
from PIL import Image, ImageDraw, ImageFont

#The types and their definitions (docs/hold_types.md), re-exported here.
from wall_analysis.hold_type_defs import (  # noqa: F401
    AS_MOUNTED, FACING_BETWEEN, FACING_DEFINITIONS, FACING_MACROS, FACING_PINCHES, FACING_VOLUMES, FACINGS,
    HOLD_TYPE_DEFINITIONS, HOLD_TYPES, MACRO_VS_VOLUME, PINCH_AXES, PINCH_AXIS_DEFINITIONS, facing_allowed,
)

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

#Output budget per sheet. An answer was about 28 tokens per hold (measured)
#before facing added a few more; the cap stops a runaway answer being billed
#far past that.
MAX_TOKENS_PER_HOLD = 70
MAX_TOKENS_BASE = 200

#Time limits. Calls normally take 2-4 s (spec AC 1: 5 s target). The SDK
#doesn't retry (get_async_client); the retry pass does instead. In the first
#pass each sheet - waiting for a call slot included - is cut at
#SHEET_TIMEOUT_S; any hold still untyped then gets one retry pass, whose
#sheets each have RETRY_TIMEOUT_S from the start of that pass.
REQUEST_TIMEOUT_S = 10.0
SHEET_TIMEOUT_S = 10.0
RETRY_TIMEOUT_S = 6.0
#A sheet that only gets its call slot with less than this left isn't sent:
#it couldn't finish, and a started call may be billed.
MIN_CALL_SECONDS = 3.0
#These must stay in order: MIN_CALL_SECONDS < RETRY_TIMEOUT_S,
#REQUEST_TIMEOUT_S <= SHEET_TIMEOUT_S, and SHEET_TIMEOUT_S + RETRY_TIMEOUT_S
#< api.main.HOLD_TYPES_MAX_WAIT_SECONDS < HOLD_TYPES_STALE_SECONDS. The API
#also caps the whole job (build included) with classify's budget_s:
#api.main.HOLD_TYPES_JOB_BUDGET_SECONDS = HOLD_TYPES_MAX_WAIT_SECONDS - 1.
#Requests in flight at once, across every photo this process is classifying
#(both passes), so a burst of uploads can't run into the API's rate limit.
MAX_CONCURRENT_CALLS = 16

#Retrying (slice 2). A sheet that failed with one of these can't succeed on a
#second try, so it isn't sent again.
NO_RETRY_STATUS = frozenset({400, 401, 403, 404, 413, 422})
#Overload (429, 529, other 5xx) and connection errors wait before their retry:
#the retry-after header if given, else RETRY_PAUSE_S, never more than
#RETRY_PAUSE_MAX_S, and always leaving MIN_CALL_SECONDS of the retry's time.
RETRY_PAUSE_S = 0.75
RETRY_PAUSE_MAX_S = 2.0
PAUSE_MARGIN_S = 0.1

log = logging.getLogger(__name__)


SYSTEM_PROMPT = (
    "You classify climbing holds on an indoor bouldering wall.\n\n"
    "You are shown a contact sheet: a grid of close-up crops, one per detected hold. "
    "Each crop has its id in the top-left corner and the hold's detected outline drawn in magenta. "
    "Classify the hold inside the outline, not its neighbours. "
    "The crops are upright, as the holds sit on the wall: up in a crop is up on the wall. "
    "When the wall angle at a hold is given, take it into account.\n\n"
    "Facing (which way the hold's usable side faces, as mounted):\n"
    + "\n".join(f"- {name}: {text}" for name, text in FACING_DEFINITIONS.items())
    + f"\nIn between: {FACING_BETWEEN}\nVolumes: {FACING_VOLUMES}\nMacros: {FACING_MACROS}\nPinches: {FACING_PINCHES}\n"
    + "\n".join(f"- {name}: {text}" for name, text in PINCH_AXIS_DEFINITIONS.items())
    + "\n\n"
    "Hold types (pick the best one for each hold):\n"
    + "\n".join(f"- {name}: {text}" for name, text in HOLD_TYPE_DEFINITIONS.items())
    + f"\n\nAs mounted: {AS_MOUNTED}\n\n"
    f"Macro vs volume: {MACRO_VS_VOLUME}\n\n"
    "For each hold give: facing (one of the facings above, or a pinch's axis), "
    "type (one of the types above; always give your best guess, even when it's hard to tell), "
    "type2 (a second type when the hold is genuinely both, e.g. a sloping pinch, otherwise \"none\"), "
    "and confidence (0 to 1, how likely your type is right; use a low confidence when you're guessing). "
    "Answer for every id you are asked about."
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
                    #Before the type, so the orientation is judged first.
                    "facing": {"type": "string", "enum": [*FACINGS, *PINCH_AXES]},
                    #No "unsure": every hold gets a best guess (spec, 2026-11-28).
                    "type": {"type": "string", "enum": list(HOLD_TYPES)},
                    "type2": {"type": "string", "enum": [*HOLD_TYPES, "none"]},
                    "confidence": {"type": "number"},
                },
                "required": ["id", "facing", "type", "type2", "confidence"],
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
    hold is still untyped after the retry pass.

    `retryable` is False for an error a second call can't fix (NO_RETRY_STATUS);
    `pause_s` is how long to wait before retrying (overload, connection)."""

    def __init__(self, message: str, *, retryable: bool = True, pause_s: float = 0.0):
        super().__init__(message)
        self.retryable = retryable
        self.pause_s = pause_s


def _retry_after(e: anthropic.APIStatusError) -> float | None:
    try:
        value = float(e.response.headers.get("retry-after"))
    except (AttributeError, TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value >= 0 else None


def _api_error(e: Exception) -> HoldTypeError:
    """A failed call's exception as a HoldTypeError that says whether, and
    after how long, the sheet should be retried."""
    message = f"hold type call failed: {type(e).__name__}: {e}"
    if isinstance(e, anthropic.APIStatusError):
        status = e.status_code
        if status in NO_RETRY_STATUS:
            return HoldTypeError(message, retryable=False)
        if status == 429 or status >= 500:
            after = _retry_after(e)
            return HoldTypeError(message, pause_s=min(RETRY_PAUSE_MAX_S, RETRY_PAUSE_S if after is None else after))
        return HoldTypeError(message)
    if isinstance(e, anthropic.APIConnectionError):  #includes APITimeoutError
        return HoldTypeError(message, pause_s=RETRY_PAUSE_S)
    return HoldTypeError(message)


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
        #No SDK retries: classify()'s retry pass re-sends whatever failed,
        #within its own time budget (an SDK retry would rarely fit).
        _async_client = anthropic.AsyncAnthropic(max_retries=0)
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
    """One sheet's answer -> {id: {type, type2, confidence, facing}} for every id in
    `ids`. Unknown types (e.g. "unsure", which the schema no longer allows; kept as a defensive path) become None; ids the model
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
        #A macro or volume has no single facing (docs/hold_types.md), whatever the model said.
        facing = "none" if t in ("macro", "volume") else item.get("facing")
        facing = facing if t is not None and facing_allowed(t, facing) else None
        found[hold_id] = {"type": t, "type2": t2, "confidence": _confidence(item.get("confidence")), "facing": facing}
    empty = {"type": None, "type2": None, "confidence": None, "facing": None}
    return {i: found.get(i, dict(empty)) for i in ids}


def request_text(ids: list[int], angles: dict[int, float]) -> str:
    """The user text for one call: the ids, plus the wall angle at each of
    them that has one (degrees from vertical, + overhang / - slab)."""
    text = f"Classify these holds. Ids: {ids}"
    known = [f"{i}: {round(angles[i]):+d}" for i in ids if i in angles]
    if known:
        text += "\nWall angle at each hold (degrees from vertical, + overhang, - slab): " + ", ".join(known)
    return text


def angles_by_id(detections: list[dict], angles_deg: list | None) -> dict[int, float]:
    """{id: angle} for the detections with a finite angle. `angles_deg` is in
    detection order (scale["angles_deg"]); a list that doesn't line up gives {}."""
    if not isinstance(angles_deg, list) or len(angles_deg) != len(detections):
        return {}
    return {
        d["id"]: float(a) for d, a in zip(detections, angles_deg)
        if isinstance(a, (int, float)) and not isinstance(a, bool) and math.isfinite(a)
    }


async def _classify_sheet(client, sheet: Sheet, ids: list[int], deadline: float,
                          angles: dict[int, float]) -> tuple[dict[int, dict], int, int]:
    """One call for `ids` (some or all of the sheet's holds) and its answer.
    Any failure is raised as HoldTypeError. `deadline` is the event-loop
    time by which the call must be done."""
    try:
        async with _slots():
            left = deadline - asyncio.get_running_loop().time()
            if left < MIN_CALL_SECONDS:
                raise HoldTypeError(f"hold type sheet got a call slot with only {max(left, 0):.1f} s left; not sent")
            response = await _request(client, sheet, ids, angles, timeout=min(REQUEST_TIMEOUT_S, left))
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
        return parse_answer(answer, ids), int(usage.input_tokens or 0), int(usage.output_tokens or 0)
    except HoldTypeError:
        raise
    except Exception as e:
        #Anything else (an API error, a response missing a field): this
        #sheet fails and, unless it can't succeed, goes to the retry pass;
        #the other sheets carry on.
        raise _api_error(e) from e


async def _request(client, sheet: Sheet, ids: list[int], angles: dict[int, float], timeout: float):
    return await client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS_PER_HOLD * len(ids) + MAX_TOKENS_BASE,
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
                {"type": "text", "text": request_text(ids, angles)},
            ],
        }],
        timeout=timeout,
    )


async def _sheet_or_error(client, sheet: Sheet, ids: list[int], budget_s: float, pause_s: float = 0.0,
                         angles: dict[int, float] | None = None):
    """A call's result, or the HoldTypeError it failed with (time limit included).
    `budget_s` counts from now and includes `pause_s` (a wait before the call,
    for a retry after overload) and waiting for a call slot."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s
    try:
        if pause_s > 0:
            await asyncio.sleep(pause_s)
        left = max(0.0, deadline - loop.time())
        return await asyncio.wait_for(_classify_sheet(client, sheet, ids, deadline, angles or {}), left)
    except HoldTypeError as e:
        return e
    except TimeoutError:
        return HoldTypeError(f"hold type sheet took over {budget_s:g} s")
    except Exception as e:  #defensive: _classify_sheet wraps its own errors
        return HoldTypeError(f"hold type sheet failed: {type(e).__name__}: {e}")


async def _run_pass(
    client, jobs: list[tuple[Sheet, list[int], float]], budget_s: float, by_id: dict[int, dict], pass_name: str,
    angles: dict[int, float],
) -> tuple[int, int, list[HoldTypeError | None]]:
    """Send each (sheet, ids, pause_s) in parallel and fill `by_id` with the
    types that came back. Returns the tokens used (input, output) and each
    job's error (None if its call succeeded), in job order."""
    results = await asyncio.gather(
        *(_sheet_or_error(client, sh, ids, budget_s, pause, angles) for sh, ids, pause in jobs))
    tokens_in = tokens_out = 0
    errors: list[HoldTypeError | None] = []
    for (sheet, ids, _), result in zip(jobs, results):
        if isinstance(result, HoldTypeError):
            log.warning("hold types: %s pass, sheet from id %s (%d holds) failed: %s",
                        pass_name, ids[0] if ids else "-", len(ids), result)
            errors.append(result)
            continue
        errors.append(None)
        parsed, t_in, t_out = result
        #Only fill holds still untyped: a retry never overwrites a first-pass type.
        by_id.update({i: v for i, v in parsed.items() if by_id.get(i, {}).get("type") is None})
        tokens_in += t_in
        tokens_out += t_out
    return tokens_in, tokens_out, errors


def _untyped(sheet: Sheet, by_id: dict[int, dict]) -> list[int]:
    return [i for i in sheet.ids if by_id.get(i, {}).get("type") is None]


async def classify(image: Image.Image, detections: list[dict], client, budget_s: float | None = None,
                   angles_deg: list | None = None) -> dict:
    """Classify every HOLD / VOLUME detection: a first pass over every sheet,
    then one retry pass for the sheets with holds still untyped (a failed or
    late call, an id left out). Holds untyped after both get None; raises
    HoldTypeError only if every hold is untyped.

    `budget_s`, if given, bounds the whole call from now - building the sheets
    included - so the result is ready before /analysis stops waiting: each
    pass gets the smaller of its own limit and what's left, and the retry
    pass is skipped when less than MIN_CALL_SECONDS is left.

    `angles_deg` (scale["angles_deg"], in detection order) adds the wall angle
    at each hold to the request text."""
    started = time.perf_counter()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s if budget_s is not None else None

    def _budget(limit: float) -> float:
        return limit if deadline is None else min(limit, deadline - loop.time())

    sheets = await asyncio.to_thread(build_sheets, image, detections)
    #The decoded photo (37-146 MB) isn't needed once the sheets exist; don't
    #hold it through the network calls. The caller drops its own reference.
    del image

    angles = angles_by_id(detections, angles_deg)
    empty = {"type": None, "type2": None, "confidence": None, "facing": None}
    by_id: dict[int, dict] = {i: dict(empty) for sh in sheets for i in sh.ids}
    first = _budget(SHEET_TIMEOUT_S)
    if by_id and first <= 0:
        #Its own message: no call failed, the photo was just too slow to cut up.
        raise HoldTypeError(
            f"building the hold type sheets used up the budget ({time.perf_counter() - started:.1f} s "
            f"of {budget_s:g} s); no calls made"
        )
    input_tokens, output_tokens, first_errors = await _run_pass(
        client, [(sh, sh.ids, 0.0) for sh in sheets], first, by_id, "first", angles)

    retry_budget = _budget(RETRY_TIMEOUT_S)
    retry = []
    for sh, error in zip(sheets, first_errors):
        ids = _untyped(sh, by_id)
        if not ids or (error is not None and not error.retryable):
            continue
        #The pause comes out of this sheet's retry time, never past the point
        #where a call could still be made (with a margin: a pause that left
        #exactly MIN_CALL_SECONDS would arrive a moment short and not be sent).
        pause = min(error.pause_s if error else 0.0, RETRY_PAUSE_MAX_S,
                    max(0.0, retry_budget - MIN_CALL_SECONDS - PAUSE_MARGIN_S))
        retry.append((sh, ids, pause))
    #Not worth starting a retry that couldn't finish within the budget.
    if retry and retry_budget < MIN_CALL_SECONDS:
        retry = []
    if retry:
        t_in, t_out, _ = await _run_pass(client, retry, retry_budget, by_id, "retry", angles)
        input_tokens += t_in
        output_tokens += t_out

    #Still untyped (e.g. a type not in the list, twice): no type2,
    #confidence or facing either, so nothing hints at a type that wasn't given.
    for i, v in by_id.items():
        if v["type"] is None:
            by_id[i] = dict(empty)
    failed = [sh for sh in sheets if _untyped(sh, by_id)]
    if by_id and all(v["type"] is None for v in by_id.values()):
        raise HoldTypeError(f"every hold type sheet failed ({len(sheets)} sheets, retried {len(retry)})")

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
        "retried_sheets": len(retry),
        "failed_sheets": len(failed),
    }
