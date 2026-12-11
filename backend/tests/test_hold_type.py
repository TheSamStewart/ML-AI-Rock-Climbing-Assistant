"""#43 slice 1: wall_analysis/hold_type.py (build_sheets, parse_answer, classify).

Written from the spec's "Contracts (for the Tester): slice 1" only. No real
Claude calls: classify() gets a fake async client whose messages.create
returns objects shaped like Anthropic responses (content with a text block,
stop_reason, usage), or raises real SDK exception types.
"""
import asyncio
import base64
import gc
import io
import json
import math
import random
import re
import subprocess
import sys
import time
import weakref
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import anthropic
import httpx
import pytest
from PIL import Image, ImageDraw

from wall_analysis import hold_type
from wall_analysis.hold_type import HOLD_TYPES, MODEL, HoldTypeError, build_sheets, classify, parse_answer

SPEC_TYPES = ["jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume"]  # slice 4a: no "other"
# Slice 2 orientation: FACINGS, in this order (8 directions clockwise from up,
# then none; changed 2026-12-06 from 4 directions).
SPEC_FACINGS = ["up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left", "none"]
# Slice 4a: a pinch's facing is one of these axes, never one of FACINGS.
SPEC_PINCH_AXES = ["vertical", "horizontal"]
PER_HOLD = 70  # MAX_TOKENS_PER_HOLD (slice 2 orientation; it was 60)
MAX_SIDE = 1568
MAX_CROPS_PER_SHEET = 100
CLASSIFIED = ("HOLD", "VOLUME")
HOLD_TYPES_DOC = Path(__file__).resolve().parents[2] / "docs" / "hold_types.md"
BACKEND_DIR = Path(__file__).resolve().parents[1]
HANG = object()  # FakeMessages: this call never answers


# --- helpers -----------------------------------------------------------------


def _photo(size=(4032, 3024), seed=0):
    # A busy synthetic wall: random coloured blobs on a grey background.
    rng = random.Random(seed)
    image = Image.new("RGB", size, (190, 190, 180))
    draw = ImageDraw.Draw(image)
    r_max = max(3, min(size) // 40)
    for _ in range(300):
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        r = rng.randrange(2, r_max + 1)
        draw.ellipse([x - r, y - r, x + r, y + r], fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    return image


def _det(id_, class_name, cx, cy, half_w=0.008, half_h=0.008, confidence=0.9):
    # Same shape as /detect's detections: normalized polygon and centroid.
    return {
        "id": id_,
        "class_name": class_name,
        "centroid": {"x": cx, "y": cy},
        "polygon": [
            {"x": cx - half_w, "y": cy - half_h},
            {"x": cx + half_w, "y": cy - half_h},
            {"x": cx + half_w, "y": cy + half_h},
            {"x": cx - half_w, "y": cy + half_h},
        ],
        "confidence": confidence,
        "size": 4 * half_w * half_h,
    }


def _grid(n, classes=("HOLD",), half=0.008, id_order=None):
    # n detections on a square grid; class cycles through `classes`. id_order
    # lets a test give ids that aren't positions.
    side = math.ceil(math.sqrt(n))
    step = 1.0 / (side + 1)
    dets = []
    for k in range(n):
        row, col = divmod(k, side)
        id_ = k if id_order is None else id_order[k]
        dets.append(_det(id_, classes[k % len(classes)], step * (col + 1), step * (row + 1), half, half))
    return dets


def _field(sheet, name):
    # Spec: "A Sheet has: ids, jpeg, size". Accept attribute or key access.
    if isinstance(sheet, dict):
        return sheet[name]
    return getattr(sheet, name)


def _classified_ids(dets):
    return [d["id"] for d in dets if d["class_name"] in CLASSIFIED]


def _decode(jpeg):
    image = Image.open(io.BytesIO(jpeg))
    fmt = image.format
    image.load()
    return fmt, image.size


def _assert_valid_sheets(sheets, dets):
    expected = _classified_ids(dets)
    counts = Counter(i for s in sheets for i in _field(s, "ids"))
    assert set(counts) == set(expected), "every HOLD/VOLUME id, and only those, appears"
    assert all(c == 1 for c in counts.values()), f"ids in more than one sheet: {[i for i, c in counts.items() if c > 1]}"
    for s in sheets:
        ids = list(_field(s, "ids"))
        assert 1 <= len(ids) <= MAX_CROPS_PER_SHEET
        assert all(isinstance(i, int) for i in ids)
        w, h = _field(s, "size")
        assert 0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE
        jpeg = _field(s, "jpeg")
        assert isinstance(jpeg, (bytes, bytearray))
        fmt, decoded_size = _decode(bytes(jpeg))
        assert fmt == "JPEG"
        assert decoded_size == (w, h), "size matches the JPEG's real dimensions"


def _text_response(text, stop_reason="end_turn", input_tokens=1200, output_tokens=150, content=None):
    if content is None:
        content = [SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(
        id="msg_test",
        type="message",
        role="assistant",
        model=MODEL,
        content=content,
        stop_reason=stop_reason,
        stop_sequence=None,
        stop_details=None,
        usage=SimpleNamespace(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
        ),
    )


class FakeMessages:
    """messages.create for a fake AsyncAnthropic. `respond(n, kwargs)` returns
    the response for the n-th call (1-based), an exception to raise, or HANG
    for a call that never answers. `delay` is seconds, or a function of n.
    Tracks how many calls are in flight."""

    def __init__(self, respond, delay=0.0):
        self.respond = respond
        self.delay = delay
        self.calls = []
        self.call_times = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def create(self, *args, **kwargs):
        self.calls.append(kwargs)
        self.call_times.append(time.perf_counter())
        n = len(self.calls)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay(n) if callable(self.delay) else self.delay)
            result = self.respond(n, kwargs)
            if result is HANG:
                await asyncio.Event().wait()
        finally:
            self.in_flight -= 1
        if isinstance(result, BaseException):
            raise result
        return result


class FakeAsyncClient:
    def __init__(self, respond, delay=0.0):
        self.messages = FakeMessages(respond, delay)


def _type_for(id_, shift=0):
    # Deterministic answer per id: cycles through the types. `shift` gives
    # a different (retry) answer for the same id.
    return SPEC_TYPES[(id_ + shift) % len(SPEC_TYPES)]


def _facing_for(id_, shift=0):
    # Deterministic facing per id (slice 2 orientation), like _type_for. Cycles
    # through the 9 facings and 2 pinch axes (11) while types cycle through 9,
    # so every type is also answered with facings its rules don't allow.
    values = SPEC_FACINGS + SPEC_PINCH_AXES
    return values[(id_ + shift) % len(values)]


def _expected_facing(id_, shift=0):
    # parse_answer (slice 4a): macro and volume always face "none"; a pinch
    # keeps only an axis; every other type keeps only one of FACINGS.
    type_, facing = _type_for(id_, shift), _facing_for(id_, shift)
    if type_ in ("macro", "volume"):
        return "none"
    allowed = SPEC_PINCH_AXES if type_ == "pinch" else SPEC_FACINGS
    return facing if facing in allowed else None


def _answer_all(dets, shift=0, confidence=0.8, leave_out=(), type_override=None):
    # The fake model answers for every classified id in every call;
    # parse_answer must ignore ids that aren't in that call's sheet.
    # leave_out: ids the answer doesn't mention. type_override: {id: raw type}.
    type_override = type_override or {}
    return {
        "holds": [
            {"id": i, "facing": _facing_for(i, shift), "type": type_override.get(i, _type_for(i, shift)),
             "type2": "none", "confidence": confidence}
            for i in _classified_ids(dets) if i not in leave_out
        ]
    }


def _expected_types(dets, shift=0, confidence=0.8):
    return [
        {"id": i, "type": _type_for(i, shift), "type2": None, "confidence": confidence,
         "facing": _expected_facing(i, shift), "source": "vlm"}
        for i in _classified_ids(dets)
    ]


UNTYPED = {"type": None, "type2": None, "confidence": None, "facing": None, "source": "vlm"}


def _ok_client(dets, delay=0.0):
    text = json.dumps(_answer_all(dets))
    return FakeAsyncClient(lambda n, kw: _text_response(text, input_tokens=1000 + n, output_tokens=100 + n), delay)


class _EveryCall:
    def __contains__(self, n):
        return True


EVERY_CALL = _EveryCall()


def _client_failing_calls(dets, failing_calls, failure, delay=0.0):
    # Calls whose number is in failing_calls get `failure`: an exception, a bad
    # response, HANG, or a function building a bad response from a good answer.
    # The rest answer for every hold.
    good = json.dumps(_answer_all(dets))

    def respond(n, kw):
        if n not in failing_calls:
            return _text_response(good)
        return failure(good) if callable(failure) else failure

    return FakeAsyncClient(respond, delay)


def _strings_outside_images(obj):
    # Every string in the request's messages except inside image blocks (whose
    # base64 data contains digits by chance).
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        if obj.get("type") == "image":
            return
        for v in obj.values():
            yield from _strings_outside_images(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings_outside_images(v)


def _numbers_in_user_text(call):
    nums = set()
    for s in _strings_outside_images(call.get("messages")):
        nums |= {int(m) for m in re.findall(r"\d+", s)}
    return nums


def _image_key(call):
    # Identifies the contact sheet a call carries.
    return tuple(b["source"]["data"] for b in _image_blocks(call.get("messages")))


class SheetClient(FakeAsyncClient):
    """A fake client that knows which sheet each call is for (by its image)
    and whether it's that sheet's first call or its retry.

    plan(attempt, sheet_ids, asked_ids) returns None for the normal answer
    (`good_text`), or a failure (exception, response, HANG, or a function of
    the good text). sheet_ids are the ids asked in the sheet's first call;
    asked_ids are the ids listed in this call's user text. Only ids in
    `all_ids` are counted (distinctive ids keep other numbers out)."""

    def __init__(self, plan, good_text, all_ids, delay=0.0, retry_text=None):
        self.attempts = Counter()
        self.first_ids = {}
        self.by_sheet = {}
        self.retry_calls = []
        all_ids = set(all_ids)

        def respond(n, kw):
            key = _image_key(kw)
            self.attempts[key] += 1
            attempt = self.attempts[key]
            asked = _numbers_in_user_text(kw) & all_ids
            if attempt == 1:
                self.first_ids[key] = asked
            else:
                self.retry_calls.append(kw)
            self.by_sheet.setdefault(key, []).append(kw)
            out = plan(attempt, self.first_ids[key], asked)
            if out is None:
                text = retry_text if (attempt > 1 and retry_text is not None) else good_text
                return _text_response(text, input_tokens=1000 + n, output_tokens=100 + n)
            return out(good_text) if callable(out) else out

        super().__init__(respond, delay)


def _distinct_ids(n, seed=5):
    # Ids that can't be confused with other numbers in the prompt.
    return random.Random(seed).sample(range(1000, 9000), n)


def _usage_none(good_text):
    response = _text_response(good_text)
    response.usage = None
    return response


def _content_none(good_text):
    response = _text_response(good_text)
    response.content = None
    return response


def _assert_failed_sheets_are_untyped(result, image, dets, n_failed):
    # The untyped holds (still None after the retry pass) are exactly the
    # holds of n_failed whole sheets; every other hold keeps its type.
    sheets = [frozenset(_field(s, "ids")) for s in build_sheets(image, dets)]
    expected = {t["id"]: t for t in _expected_types(dets)}
    unsure = {t["id"] for t in result["types"] if t["type"] is None}
    failed = [s for s in sheets if s <= unsure]
    assert len(failed) == n_failed, f"expected {n_failed} whole sheet(s) of '?', got {len(failed)}"
    assert set().union(*failed) == unsure, "only the failed sheets' holds are '?'"
    assert [t["id"] for t in result["types"]] == _classified_ids(dets)
    for t in result["types"]:
        if t["id"] in unsure:
            assert t == {"id": t["id"], **UNTYPED}
        else:
            assert t == expected[t["id"]]


def _hold_item_properties(schema):
    # The properties object of one hold in the answer schema (has type and type2).
    found = []

    def walk(o):
        if isinstance(o, dict):
            props = o.get("properties")
            if isinstance(props, dict) and "type" in props and "type2" in props:
                found.append(props)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(schema)
    assert len(found) == 1, "expected one hold object with type and type2 in the schema"
    return found[0]


def _timeout_seconds(timeout):
    # The request's `timeout` kwarg in seconds: a number, or an httpx.Timeout
    # (then its largest part).
    if isinstance(timeout, httpx.Timeout):
        parts = [t for t in (timeout.connect, timeout.read, timeout.write, timeout.pool) if t is not None]
        assert parts, "httpx.Timeout with no limits"
        return max(parts)
    assert isinstance(timeout, (int, float)) and not isinstance(timeout, bool), f"timeout kwarg: {timeout!r}"
    return float(timeout)


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, (list, tuple)):
        for v in o:
            yield from _strings(v)


def _image_blocks(obj):
    if isinstance(obj, dict):
        if obj.get("type") == "image":
            yield obj
        for v in obj.values():
            yield from _image_blocks(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _image_blocks(v)


_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def _status_error(cls, status, headers=None):
    return cls(f"{status} error", response=httpx.Response(status, headers=headers, request=_REQUEST), body=None)


# Slice 2: a first call failing with one of these isn't retried.
NO_RETRY_STATUSES = (400, 401, 403, 404, 413, 422)


# --- constants -----------------------------------------------------------------


def test_hold_types_are_the_nine_types_in_spec_order():
    assert list(HOLD_TYPES) == SPEC_TYPES


def test_model_is_haiku():
    assert MODEL == "claude-haiku-5-5"


def test_hold_type_error_is_an_exception():
    assert issubclass(HoldTypeError, Exception)


def test_request_and_limit_constants():
    # Spec, "Slice 1 follow-ups" (2026-11-28/29): shorter limits, 16 slots.
    assert hold_type.MAX_TOKENS_PER_HOLD == 70  # slice 2 orientation: it was 60
    assert hold_type.MAX_TOKENS_BASE == 200
    assert hold_type.SHEET_TIMEOUT_S == 10
    assert hold_type.REQUEST_TIMEOUT_S == 10
    assert hold_type.MIN_CALL_SECONDS == 3
    assert hold_type.RETRY_TIMEOUT_S == 6
    assert hold_type.MAX_CONCURRENT_CALLS == 16


def test_hold_type_time_limits_stay_in_order():
    assert hold_type.MIN_CALL_SECONDS < hold_type.RETRY_TIMEOUT_S
    assert hold_type.REQUEST_TIMEOUT_S <= hold_type.SHEET_TIMEOUT_S


def test_get_async_client_returns_one_cached_client_with_sdk_retries_off(monkeypatch):
    monkeypatch.setattr(hold_type, "_async_client", None)
    # Patch the class wherever hold_type looks it up.
    target = "wall_analysis.hold_type.AsyncAnthropic" if hasattr(hold_type, "AsyncAnthropic") else "anthropic.AsyncAnthropic"

    with patch(target) as cls:
        first = hold_type.get_async_client()
        second = hold_type.get_async_client()

    cls.assert_called_once_with(max_retries=0)
    assert first is second is cls.return_value


# --- wall_analysis/hold_type_defs.py (spec, 2026-11-28) -------------------------

HEAVY_MODULES = ["PIL", "anthropic", "cv2", "ultralytics", "torch"]

_DEFS_PROBE = r"""
import json, sys
import wall_analysis.hold_type_defs as defs
print("DEFS_PROBE " + json.dumps({
    "loaded": {m: m in sys.modules for m in json.loads(sys.argv[1])},
    "names": [n for n in ("HOLD_TYPES", "HOLD_TYPE_DEFINITIONS", "MACRO_VS_VOLUME",
                          "FACINGS", "FACING_DEFINITIONS", "AS_MOUNTED", "FACING_BETWEEN", "FACING_VOLUMES",
                          "PINCH_AXES", "PINCH_AXIS_DEFINITIONS", "FACING_PINCHES", "FACING_MACROS",
                          "FACING_DIAGONAL") if hasattr(defs, n)],
}))
"""


def test_hold_type_defs_imports_nothing_heavy():
    # Child process: this test process has already imported PIL and anthropic.
    proc = subprocess.run(
        [sys.executable, "-c", _DEFS_PROBE, json.dumps(HEAVY_MODULES)],
        cwd=BACKEND_DIR, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    [line] = [ln for ln in proc.stdout.splitlines() if ln.startswith("DEFS_PROBE ")]
    probe = json.loads(line[len("DEFS_PROBE "):])

    assert probe["loaded"] == {m: False for m in HEAVY_MODULES}
    assert probe["names"] == ["HOLD_TYPES", "HOLD_TYPE_DEFINITIONS", "MACRO_VS_VOLUME",
                              "FACINGS", "FACING_DEFINITIONS", "AS_MOUNTED", "FACING_BETWEEN", "FACING_VOLUMES",
                              "PINCH_AXES", "PINCH_AXIS_DEFINITIONS", "FACING_PINCHES", "FACING_MACROS"]


def test_hold_type_reexports_the_same_objects_as_hold_type_defs():
    from wall_analysis import hold_type_defs

    assert hold_type.HOLD_TYPES is hold_type_defs.HOLD_TYPES
    assert hold_type.HOLD_TYPE_DEFINITIONS is hold_type_defs.HOLD_TYPE_DEFINITIONS
    assert hold_type.MACRO_VS_VOLUME is hold_type_defs.MACRO_VS_VOLUME
    # Slice 2 orientation.
    assert hold_type.FACINGS is hold_type_defs.FACINGS
    assert hold_type.FACING_DEFINITIONS is hold_type_defs.FACING_DEFINITIONS
    assert hold_type.AS_MOUNTED is hold_type_defs.AS_MOUNTED
    assert hold_type.FACING_BETWEEN is hold_type_defs.FACING_BETWEEN
    assert hold_type.FACING_VOLUMES is hold_type_defs.FACING_VOLUMES


def test_hold_type_definitions_match_the_hold_types_table():
    if not HOLD_TYPES_DOC.exists():
        pytest.skip("docs/hold_types.md not available")
    from wall_analysis import hold_type_defs

    doc = {}
    for line in HOLD_TYPES_DOC.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\|\s*([A-Za-z]+)\s*\|\s*(.+?)\s*\|\s*$", line)
        if m and m.group(1).lower() in SPEC_TYPES:
            doc[m.group(1).lower()] = m.group(2)

    assert dict(hold_type_defs.HOLD_TYPE_DEFINITIONS) == doc
    assert set(doc) == set(SPEC_TYPES)


def test_macro_vs_volume_is_the_rule_from_hold_types_md():
    if not HOLD_TYPES_DOC.exists():
        pytest.skip("docs/hold_types.md not available")
    m = re.search(r"^\*\*Macro vs volume:\*\*\s*(.+?)\s*$", HOLD_TYPES_DOC.read_text(encoding="utf-8"), re.MULTILINE)
    assert m, "docs/hold_types.md has no 'Macro vs volume' rule"

    assert isinstance(hold_type.MACRO_VS_VOLUME, str)
    assert m.group(1) in hold_type.MACRO_VS_VOLUME, "word for word from docs/hold_types.md"


# --- slice 2 orientation: facing in hold_type_defs, the prompt and the schema ------
# Spec, "Contracts (for the Tester): slice 2, orientation" (2026-12-01).


def _doc_text():
    if not HOLD_TYPES_DOC.exists():
        pytest.skip("docs/hold_types.md not available")
    return HOLD_TYPES_DOC.read_text(encoding="utf-8")


def _doc_rule(label):
    # The text after a bold "**<label>:**" rule line in docs/hold_types.md.
    m = re.search(rf"^\*\*{re.escape(label)}:\*\*\s*(.+?)\s*$", _doc_text(), re.MULTILINE)
    assert m, f"docs/hold_types.md has no '{label}' rule"
    return m.group(1)


def _doc_facing_table():
    # {facing: text} from the rows of the doc's Facing table, in doc order.
    text = _doc_text()
    m = re.search(r"^## Facing\s*$(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    assert m, "docs/hold_types.md has no '## Facing' section"
    rows = {}
    for line in m.group(1).splitlines():
        row = re.match(r"^\|\s*([A-Za-z-]+)\s*\|\s*(.+?)\s*\|\s*$", line)
        if row and row.group(1).lower() in SPEC_FACINGS:
            rows[row.group(1).lower()] = row.group(2)
    return rows


def test_facings_are_the_nine_in_spec_order():
    from wall_analysis import hold_type_defs

    assert tuple(hold_type_defs.FACINGS) == (
        "up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left", "none")


def test_facing_definitions_match_the_facing_table_in_facings_order():
    from wall_analysis import hold_type_defs

    doc = _doc_facing_table()
    assert list(doc) == SPEC_FACINGS, "the doc's Facing table has the 8 directions clockwise from Up, then None"
    assert list(hold_type_defs.FACING_DEFINITIONS) == list(hold_type_defs.FACINGS)
    assert dict(hold_type_defs.FACING_DEFINITIONS) == doc


@pytest.mark.parametrize("name, label", [("AS_MOUNTED", "As mounted"), ("FACING_BETWEEN", "In between"),
                                         ("FACING_VOLUMES", "Volumes"), ("FACING_PINCHES", "Pinches"),
                                         ("FACING_MACROS", "Macros")])
def test_as_mounted_and_facing_rules_are_word_for_word_from_hold_types_md(name, label):
    from wall_analysis import hold_type_defs

    value = getattr(hold_type_defs, name)
    assert isinstance(value, str)
    assert _doc_rule(label) in value, f"{name}: word for word from docs/hold_types.md"


def test_pinch_axes_and_definitions_match_the_pinch_axis_table():
    # Slice 4a: {axis: text} from the doc's "| Pinch axis |" table, in PINCH_AXES order.
    from wall_analysis import hold_type_defs

    m = re.search(r"^\|\s*Pinch axis\s*\|.*?$(.*?)(?=^\s*$)", _doc_text(), re.MULTILINE | re.DOTALL)
    assert m, "docs/hold_types.md has no 'Pinch axis' table"
    doc = {}
    for line in m.group(1).splitlines():
        row = re.match(r"^\|\s*([A-Za-z]+)\s*\|\s*(.+?)\s*\|\s*$", line)
        if row:
            doc[row.group(1).lower()] = row.group(2)

    assert tuple(hold_type_defs.PINCH_AXES) == ("vertical", "horizontal")
    assert list(doc) == SPEC_PINCH_AXES
    assert list(hold_type_defs.PINCH_AXIS_DEFINITIONS) == SPEC_PINCH_AXES
    assert dict(hold_type_defs.PINCH_AXIS_DEFINITIONS) == doc


def test_system_prompt_says_crops_are_upright_and_has_the_facing_rules():
    from wall_analysis import hold_type_defs

    prompt = hold_type.SYSTEM_PROMPT

    assert isinstance(prompt, str)
    assert "upright" in prompt.lower(), "the prompt says the crops are upright as on the wall"
    assert hold_type.AS_MOUNTED in prompt
    assert hold_type.FACING_BETWEEN in prompt
    assert hold_type.FACING_VOLUMES in prompt
    for facing in SPEC_FACINGS:
        assert hold_type.FACING_DEFINITIONS[facing] in prompt, facing
    # Slice 4a: the pinch axes and the pinch and macro facing rules.
    for axis in SPEC_PINCH_AXES:
        assert hold_type_defs.PINCH_AXIS_DEFINITIONS[axis] in prompt, axis
    assert hold_type_defs.FACING_PINCHES in prompt
    assert hold_type_defs.FACING_MACROS in prompt


def _hold_item_schema(schema):
    # The schema object of one hold in the answer schema (properties has type
    # and type2), including its "required" list.
    found = []

    def walk(o):
        if isinstance(o, dict):
            props = o.get("properties")
            if isinstance(props, dict) and "type" in props and "type2" in props:
                found.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(schema)
    assert len(found) == 1, "expected one hold object with type and type2 in the schema"
    return found[0]


def _assert_facing_in_schema(schema):
    item = _hold_item_schema(schema)
    props = item["properties"]
    # Facing before type, so the model judges the orientation first.
    assert list(props) == ["id", "facing", "type", "type2", "confidence"], list(props)
    # Slice 4a: [*FACINGS, *PINCH_AXES].
    facing_enum = list(props["facing"]["enum"])
    assert sorted(facing_enum) == sorted(SPEC_FACINGS + SPEC_PINCH_AXES) and len(facing_enum) == 11, facing_enum
    assert "facing" in item.get("required", []), item.get("required")


def test_answer_schema_has_a_required_facing_enum_before_type():
    _assert_facing_in_schema(hold_type.ANSWER_SCHEMA)


# --- build_sheets ----------------------------------------------------------------


def test_build_sheets_no_detections_gives_empty_list():
    assert build_sheets(_photo((800, 600)), []) == []


def test_build_sheets_only_unclassified_classes_gives_empty_list():
    dets = [_det(0, "BOLT", 0.3, 0.3), _det(1, "WALL", 0.6, 0.6)]

    assert build_sheets(_photo((800, 600)), dets) == []


def test_build_sheets_every_hold_and_volume_once_other_classes_left_out():
    dets = _grid(30, classes=("HOLD", "VOLUME", "BOLT"))

    sheets = build_sheets(_photo(), dets)

    _assert_valid_sheets(sheets, dets)
    in_sheets = {i for s in sheets for i in _field(s, "ids")}
    assert not in_sheets & {d["id"] for d in dets if d["class_name"] == "BOLT"}


def test_build_sheets_250_detections_need_at_least_3_sheets_of_at_most_100():
    dets = _grid(250)

    sheets = build_sheets(_photo(), dets)

    assert len(sheets) >= 3
    _assert_valid_sheets(sheets, dets)


def test_build_sheets_exactly_100_and_101_detections():
    image = _photo()
    hundred = _grid(100)
    hundred_one = _grid(101)

    sheets_100 = build_sheets(image, hundred)
    sheets_101 = build_sheets(image, hundred_one)

    _assert_valid_sheets(sheets_100, hundred)
    _assert_valid_sheets(sheets_101, hundred_one)
    assert len(sheets_101) >= 2


@pytest.mark.parametrize("size", [(4032, 3024), (3024, 4032), (6000, 1500), (800, 600)])
def test_build_sheets_any_photo_shape_keeps_sheets_within_1568(size):
    dets = _grid(40, classes=("HOLD", "VOLUME"))

    sheets = build_sheets(_photo(size), dets)

    _assert_valid_sheets(sheets, dets)


def test_build_sheets_ids_are_detection_ids_not_positions():
    rng = random.Random(7)
    ids = rng.sample(range(1000, 5000), 25)
    dets = _grid(25, id_order=ids)

    sheets = build_sheets(_photo(), dets)

    _assert_valid_sheets(sheets, dets)
    assert {i for s in sheets for i in _field(s, "ids")} == set(ids)


def test_build_sheets_edge_huge_and_tiny_polygons_are_all_included():
    # Polygons touching every image edge, one covering most of the photo
    # (a big VOLUME), and one much smaller than a pixel.
    dets = [
        {"id": 0, "class_name": "HOLD", "centroid": {"x": 0.01, "y": 0.01},
         "polygon": [{"x": 0.0, "y": 0.0}, {"x": 0.02, "y": 0.0}, {"x": 0.02, "y": 0.02}, {"x": 0.0, "y": 0.02}]},
        {"id": 1, "class_name": "HOLD", "centroid": {"x": 0.99, "y": 0.99},
         "polygon": [{"x": 0.98, "y": 0.98}, {"x": 1.0, "y": 0.98}, {"x": 1.0, "y": 1.0}, {"x": 0.98, "y": 1.0}]},
        {"id": 2, "class_name": "VOLUME", "centroid": {"x": 0.5, "y": 0.5},
         "polygon": [{"x": 0.05, "y": 0.05}, {"x": 0.95, "y": 0.05}, {"x": 0.95, "y": 0.95}, {"x": 0.05, "y": 0.95}]},
        {"id": 3, "class_name": "HOLD", "centroid": {"x": 0.3, "y": 0.7},
         "polygon": [{"x": 0.3, "y": 0.7}, {"x": 0.30001, "y": 0.7}, {"x": 0.30001, "y": 0.70001}]},
        {"id": 4, "class_name": "HOLD", "centroid": {"x": 0.0, "y": 0.5},
         "polygon": [{"x": 0.0, "y": 0.45}, {"x": 0.03, "y": 0.5}, {"x": 0.0, "y": 0.55}]},
    ]

    sheets = build_sheets(_photo((3000, 2000)), dets)

    _assert_valid_sheets(sheets, dets)


def test_build_sheets_tiny_photo():
    # The 64x48 JPEG the API tests upload: crops are a few pixels across.
    dets = [_det(i, "HOLD" if i != 2 else "VOLUME", x, y, 0.01, 0.01) for i, (x, y) in enumerate([(0.2, 0.9), (0.4, 0.6), (0.5, 0.4), (0.6, 0.1)])]

    sheets = build_sheets(_photo((64, 48)), dets)

    _assert_valid_sheets(sheets, dets)


def test_build_sheets_does_not_modify_the_photo():
    image = _photo((1200, 900))
    before = image.tobytes()

    build_sheets(image, _grid(20))

    assert image.size == (1200, 900)
    assert image.tobytes() == before


# --- parse_answer ------------------------------------------------------------------
# Slice 2 orientation: every entry also has "facing" (a value in FACINGS, else
# None, and always None when type is None).

IDS = [3, 5, 8]
ALL_NONE = {"type": None, "type2": None, "confidence": None, "facing": None}


def _hold(id_, type_="jug", type2="none", confidence=0.9, facing="up"):
    return {"id": id_, "facing": facing, "type": type_, "type2": type2, "confidence": confidence}


def test_parse_answer_valid_answer():
    answer = {"holds": [_hold(3, "jug", "none", 0.9, "up"), _hold(5, "sloper", "pinch", 0.6, "left"),
                        _hold(8, "crimp", "none", 0.75, "down")]}

    assert parse_answer(answer, IDS) == {
        3: {"type": "jug", "type2": None, "confidence": 0.9, "facing": "up"},
        5: {"type": "sloper", "type2": "pinch", "confidence": 0.6, "facing": "left"},
        8: {"type": "crimp", "type2": None, "confidence": 0.75, "facing": "down"},
    }


@pytest.mark.parametrize("type_", SPEC_TYPES)
def test_parse_answer_accepts_every_type(type_):
    result = parse_answer({"holds": [_hold(3, type_, "none", 0.5)]}, [3])

    assert result[3]["type"] == type_


@pytest.mark.parametrize("bad_type", ["unsure", "banana", "", "edge", "foothold", "other", None])
def test_parse_answer_type_not_in_list_becomes_none(bad_type):
    result = parse_answer({"holds": [_hold(3, bad_type, "none", 0.5)]}, [3])

    assert result[3]["type"] is None


@pytest.mark.parametrize("bad_type2", ["none", "unsure", "banana", "", None])
def test_parse_answer_type2_not_in_list_becomes_none(bad_type2):
    result = parse_answer({"holds": [_hold(3, "sloper", bad_type2, 0.5)]}, [3])

    assert result[3] == {"type": "sloper", "type2": None, "confidence": 0.5, "facing": "up"}


@pytest.mark.parametrize("type_", ["jug", "pinch", "volume"])
def test_parse_answer_type2_equal_to_type_becomes_none(type_):
    result = parse_answer({"holds": [_hold(3, type_, type_, 0.5)]}, [3])

    facing = {"volume": "none", "pinch": None}.get(type_, "up")  # a volume faces none; "up" isn't a pinch axis
    assert result[3] == {"type": type_, "type2": None, "confidence": 0.5, "facing": facing}


@pytest.mark.parametrize(
    "type_, type2",
    [("unsure", "pinch"), ("banana", "jug"), (None, "sloper"), ("", "crimp"), ("unsure", "unsure"), ("unsure", "none")],
)
def test_parse_answer_any_type2_becomes_none_when_type_is_none(type_, type2):
    # Spec (2026-11-28): any type2 becomes None when type is None. Slice 2
    # orientation: so does any facing.
    result = parse_answer({"holds": [_hold(3, type_, type2, 0.4, "down")]}, [3])

    assert result[3] == {"type": None, "type2": None, "confidence": 0.4, "facing": None}


def test_parse_answer_type2_without_a_type_key_becomes_none():
    result = parse_answer({"holds": [{"id": 3, "type2": "pinch", "confidence": 0.4, "facing": "left"}]}, [3])

    assert result[3] == {"type": None, "type2": None, "confidence": 0.4, "facing": None}


@pytest.mark.parametrize(
    "raw, expected",
    [(0.5, 0.5), (0.0, 0.0), (1.0, 1.0), (1.5, 1.0), (7, 1.0), (-0.2, 0.0), (-3, 0.0), (0, 0.0), (1, 1.0)],
)
def test_parse_answer_confidence_clamped_to_0_1(raw, expected):
    result = parse_answer({"holds": [_hold(3, "jug", "none", raw)]}, [3])

    assert result[3]["confidence"] == pytest.approx(expected)
    assert 0.0 <= result[3]["confidence"] <= 1.0


@pytest.mark.parametrize("raw", ["high", None, [0.5], {"v": 0.5}])
def test_parse_answer_non_number_confidence_becomes_none(raw):
    result = parse_answer({"holds": [_hold(3, "jug", "none", raw, "right")]}, [3])

    assert result[3] == {"type": "jug", "type2": None, "confidence": None, "facing": "right"}


def test_parse_answer_missing_ids_get_all_none():
    result = parse_answer({"holds": [_hold(5, "pinch", "none", 0.7, "vertical")]}, IDS)

    assert result == {3: ALL_NONE, 5: {"type": "pinch", "type2": None, "confidence": 0.7, "facing": "vertical"}, 8: ALL_NONE}


def test_parse_answer_empty_holds_gives_all_none_for_every_id():
    assert parse_answer({"holds": []}, IDS) == {i: ALL_NONE for i in IDS}


def test_parse_answer_ids_not_asked_for_are_ignored():
    answer = {"holds": [_hold(3, "jug"), _hold(99, "crimp"), _hold(4, "sloper"), _hold(8, "rail")]}

    result = parse_answer(answer, IDS)

    assert set(result) == set(IDS)
    assert result[3]["type"] == "jug"
    assert result[5] == ALL_NONE
    assert result[8]["type"] == "rail"


def test_parse_answer_duplicate_id_first_one_counts():
    answer = {"holds": [_hold(3, "jug", "none", 0.9, "up"), _hold(3, "crimp", "pinch", 0.2, "down"),
                        _hold(5, "macro", "none", 0.4, "none"), _hold(5, "volume", "none", 0.8, "left")]}

    result = parse_answer(answer, [3, 5])

    assert result == {
        3: {"type": "jug", "type2": None, "confidence": 0.9, "facing": "up"},
        5: {"type": "macro", "type2": None, "confidence": 0.4, "facing": "none"},
    }


def test_parse_answer_hold_with_only_an_id_gets_all_none():
    result = parse_answer({"holds": [{"id": 3}]}, [3])

    assert result == {3: ALL_NONE}


def test_parse_answer_no_ids_gives_empty_dict():
    assert parse_answer({"holds": [_hold(3)]}, []) == {}


def test_parse_answer_one_entry_per_id_with_exactly_four_keys():
    result = parse_answer({"holds": [_hold(3), _hold(5, "pocket", "jib", 0.3)]}, IDS)

    assert list(sorted(result)) == sorted(IDS)
    assert all(set(v) == {"type", "type2", "confidence", "facing"} for v in result.values())


@pytest.mark.parametrize("facing", SPEC_FACINGS)
def test_parse_answer_accepts_every_facing(facing):
    result = parse_answer({"holds": [_hold(3, "rail", "none", 0.6, facing)]}, [3])

    assert result[3] == {"type": "rail", "type2": None, "confidence": 0.6, "facing": facing}


@pytest.mark.parametrize("bad_facing", ["north", "", "Up", "UP", "sideways", "undercling", 1, None, ["up"],
                                        "vertical", "horizontal"])  # slice 4a: an axis is only a pinch's
def test_parse_answer_facing_not_in_facings_becomes_none_and_the_type_stands(bad_facing):
    result = parse_answer({"holds": [_hold(3, "jug", "pinch", 0.7, bad_facing)]}, [3])

    assert result[3] == {"type": "jug", "type2": "pinch", "confidence": 0.7, "facing": None}


def test_parse_answer_missing_facing_becomes_none_and_the_type_stands():
    answer = {"holds": [{"id": 3, "type": "sloper", "type2": "none", "confidence": 0.8}]}

    assert parse_answer(answer, [3]) == {3: {"type": "sloper", "type2": None, "confidence": 0.8, "facing": None}}


@pytest.mark.parametrize("facing", SPEC_FACINGS)
def test_parse_answer_facing_is_none_whenever_type_is_none(facing):
    result = parse_answer({"holds": [_hold(3, "unsure", "none", 0.3, facing)]}, [3])

    assert result[3]["type"] is None
    assert result[3]["facing"] is None


@pytest.mark.parametrize("type_, type2", [("volume", "macro"), ("macro", "jug")])
@pytest.mark.parametrize("facing", [*SPEC_FACINGS, *SPEC_PINCH_AXES, "north", None, "missing"])
def test_parse_answer_volume_and_macro_facing_is_always_none(facing, type_, type2):
    # Spec (2026-12-06, slice 4a for macro): facing is "none", whatever the answer said.
    hold = _hold(3, type_, type2, 0.7, facing)
    if facing == "missing":
        del hold["facing"]

    assert parse_answer({"holds": [hold]}, [3]) == {3: {"type": type_, "type2": type2, "confidence": 0.7, "facing": "none"}}


@pytest.mark.parametrize("facing, expected", [
    *((a, a) for a in SPEC_PINCH_AXES),
    *((f, None) for f in SPEC_FACINGS),   # "none" included: a pinch always has an axis
    ("diagonal", None), (None, None),
])
def test_parse_answer_pinch_keeps_only_an_axis_and_the_type_stands(facing, expected):
    # Slice 4a: a pinch's facing is kept only if it's in PINCH_AXES.
    result = parse_answer({"holds": [_hold(3, "pinch", "sloper", 0.6, facing)]}, [3])

    assert result[3] == {"type": "pinch", "type2": "sloper", "confidence": 0.6, "facing": expected}


# --- classify ---------------------------------------------------------------------


@pytest.mark.anyio
async def test_classify_single_sheet_result_shape():
    dets = _grid(12, classes=("HOLD", "VOLUME"))
    client = _ok_client(dets)

    result = await classify(_photo(), dets, client)

    assert {"status", "types", "model", "usage", "cost_usd", "seconds", "retried_sheets", "failed_sheets"} <= set(result)
    assert result["status"] == "done"
    assert result["model"] == MODEL
    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 0
    assert result["failed_sheets"] == 0
    assert len(client.messages.calls) == 1
    json.dumps(result)  # cached in Redis as JSON


@pytest.mark.anyio
async def test_classify_request_settings_per_sheet():
    image = _photo((2000, 1500))
    dets = _grid(250, classes=("HOLD", "VOLUME", "BOLT"))
    client = _ok_client(dets)

    await classify(image, dets, client)

    sheets = build_sheets(image, dets)
    calls = client.messages.calls
    assert len(calls) == len(sheets) >= 2
    per_hold, base = hold_type.MAX_TOKENS_PER_HOLD, hold_type.MAX_TOKENS_BASE
    holds_per_call = []
    for call in calls:
        assert call["model"] == MODEL
        assert call.get("thinking") == {"type": "disabled"}
        timeout = _timeout_seconds(call.get("timeout"))
        assert 0 < timeout <= hold_type.REQUEST_TIMEOUT_S, call.get("timeout")
        fmt = call["output_config"]["format"]
        assert fmt["type"] == "json_schema"
        props = _hold_item_properties(fmt["schema"])
        # Spec (2026-11-28): no "unsure"; the model always gives its best guess.
        type_enum = list(props["type"]["enum"])
        assert sorted(type_enum) == sorted(HOLD_TYPES), type_enum
        assert "unsure" not in type_enum
        type2_enum = list(props["type2"]["enum"])
        assert sorted(type2_enum) == sorted(list(HOLD_TYPES) + ["none"]), type2_enum
        assert any(hold_type.MACRO_VS_VOLUME in s for s in _strings(call)), "the macro vs volume rule is in the prompt"
        # Slice 2 orientation: facing (required, before type) and the facing rules.
        _assert_facing_in_schema(fmt["schema"])
        assert any(hold_type.AS_MOUNTED in s for s in _strings(call)), "the as-mounted rule is in the prompt"
        assert any(hold_type.FACING_BETWEEN in s for s in _strings(call)), "the in-between rule is in the prompt"
        assert any(hold_type.FACING_VOLUMES in s for s in _strings(call)), "the volumes rule is in the prompt"
        # max_tokens = MAX_TOKENS_PER_HOLD x ids asked for + MAX_TOKENS_BASE
        holds, rest = divmod(call["max_tokens"] - base, per_hold)
        assert rest == 0 and 1 <= holds <= MAX_CROPS_PER_SHEET, call["max_tokens"]
        holds_per_call.append(holds)
    assert sorted(holds_per_call) == sorted(len(_field(s, "ids")) for s in sheets)
    assert sum(c["max_tokens"] for c in calls) == per_hold * len(_classified_ids(dets)) + base * len(calls)


@pytest.mark.anyio
async def test_classify_first_pass_user_text_lists_every_id_on_its_sheet():
    image = _photo((2000, 1500))
    ids = _distinct_ids(60)
    dets = _grid(60, classes=("HOLD", "VOLUME"), id_order=ids)
    client = _ok_client(dets)

    await classify(image, dets, client)

    sheets = build_sheets(image, dets)
    asked = [_numbers_in_user_text(c) & set(ids) for c in client.messages.calls]
    assert sorted(sorted(a) for a in asked) == sorted(sorted(_field(s, "ids")) for s in sheets)
    for call, a in zip(client.messages.calls, asked):
        assert call["max_tokens"] == PER_HOLD * len(a) + 200


@pytest.mark.anyio
async def test_classify_max_tokens_for_a_single_sheet_of_5():
    image = _photo((2000, 1500))
    dets = _grid(5)
    if len(build_sheets(image, dets)) != 1:
        pytest.skip("5 holds no longer fit on one sheet")
    client = _ok_client(dets)

    await classify(image, dets, client)

    [call] = client.messages.calls
    assert call["max_tokens"] == PER_HOLD * 5 + 200


@pytest.mark.anyio
async def test_classify_one_call_per_sheet_with_haiku_and_a_sheet_image():
    dets = _grid(250, classes=("HOLD", "VOLUME", "BOLT"))
    image = _photo()
    client = _ok_client(dets)

    result = await classify(image, dets, client)

    assert len(client.messages.calls) == len(build_sheets(image, dets))
    assert len(client.messages.calls) >= 2  # 167 classified holds
    for call in client.messages.calls:
        assert call.get("model") == MODEL
        blocks = list(_image_blocks(call.get("messages")))
        assert blocks, "each call carries its contact sheet"
        for block in blocks:
            assert block["source"]["type"] == "base64"
            assert block["source"]["media_type"] == "image/jpeg"
            fmt, (w, h) = _decode(base64.b64decode(block["source"]["data"]))
            assert fmt == "JPEG" and w <= MAX_SIDE and h <= MAX_SIDE
    assert result["status"] == "done"


@pytest.mark.anyio
async def test_classify_types_in_detection_order_skipping_other_classes():
    rng = random.Random(11)
    ids = rng.sample(range(10_000), 250)
    dets = _grid(250, classes=("HOLD", "BOLT", "VOLUME", "HOLD"), id_order=ids)
    client = _ok_client(dets)

    result = await classify(_photo(), dets, client)

    assert [t["id"] for t in result["types"]] == _classified_ids(dets)
    assert result["types"] == _expected_types(dets)
    assert all(t["source"] == "vlm" for t in result["types"])


@pytest.mark.anyio
async def test_classify_usage_is_summed_across_sheets_and_costed():
    dets = _grid(250)
    client = _ok_client(dets)

    result = await classify(_photo(), dets, client)

    n = len(client.messages.calls)
    assert n >= 3
    assert result["usage"] == {
        "input_tokens": sum(1000 + k for k in range(1, n + 1)),
        "output_tokens": sum(100 + k for k in range(1, n + 1)),
    }
    assert isinstance(result["cost_usd"], (int, float)) and not isinstance(result["cost_usd"], bool)
    assert result["cost_usd"] > 0  # real tokens on a paid model cost something
    assert isinstance(result["seconds"], (int, float)) and result["seconds"] >= 0


@pytest.mark.anyio
async def test_classify_calls_run_in_parallel():
    dets = _grid(250)
    client = _ok_client(dets, delay=0.05)

    await classify(_photo(), dets, client)

    assert len(client.messages.calls) >= 3
    assert client.messages.max_in_flight >= 2, "sheets were sent one after another"


@pytest.mark.anyio
@pytest.mark.parametrize("dets", [[], [_det(0, "BOLT", 0.5, 0.5)]], ids=["no-detections", "no-holds-or-volumes"])
async def test_classify_nothing_to_classify_makes_no_call(dets):
    client = FakeAsyncClient(lambda n, kw: AssertionError("no call expected"))

    result = await classify(_photo((800, 600)), dets, client)

    assert client.messages.calls == []
    assert result["status"] == "done"
    assert result["types"] == []
    assert result["usage"] == {"input_tokens": 0, "output_tokens": 0}
    assert result["cost_usd"] == 0
    assert result["retried_sheets"] == 0
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_makes_no_retry_calls_when_every_hold_is_typed():
    image = _photo((2000, 1500))
    dets = _grid(250, classes=("HOLD", "VOLUME"))
    client = _ok_client(dets)

    result = await classify(image, dets, client)

    assert len(client.messages.calls) == len(build_sheets(image, dets))
    assert result["retried_sheets"] == 0
    assert result["failed_sheets"] == 0
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_classify_untyped_hold_never_keeps_a_type2():
    # The fake gives the same answer to the retry, so ids 0 and 2 stay untyped.
    dets = _grid(3)
    answer = {"holds": [
        {"id": 0, "facing": "up", "type": "unsure", "type2": "pinch", "confidence": 0.3},
        {"id": 1, "facing": "left", "type": "sloper", "type2": "pinch", "confidence": 0.8},
        {"id": 2, "facing": "down", "type": "banana", "type2": "jug", "confidence": 0.5},
    ]}
    client = FakeAsyncClient(lambda n, kw: _text_response(json.dumps(answer)))

    result = await classify(_photo(), dets, client)

    # Slice 2 orientation: an untyped hold never keeps a facing either.
    assert result["types"] == [
        {"id": 0, **UNTYPED},
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8, "facing": "left", "source": "vlm"},
        {"id": 2, **UNTYPED},
    ]
    assert len(client.messages.calls) == 2  # the first pass, then one retry
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1


@pytest.mark.anyio
async def test_classify_hold_left_out_of_both_answers_stays_none():
    ids = _distinct_ids(5)
    dets = _grid(5, id_order=ids)
    answer = {"holds": [{"id": ids[0], "facing": "down", "type": "jug", "type2": "none", "confidence": 0.9}]}
    client = FakeAsyncClient(lambda n, kw: _text_response(json.dumps(answer)))

    result = await classify(_photo(), dets, client)

    assert result["types"][0] == {"id": ids[0], "type": "jug", "type2": None, "confidence": 0.9, "facing": "down", "source": "vlm"}
    for t in result["types"][1:]:
        assert t == {"id": t["id"], **UNTYPED}
    assert len(client.messages.calls) == 2
    retry = client.messages.calls[1]
    assert _numbers_in_user_text(retry) & set(ids) == set(ids[1:]), "the retry lists only the untyped ids"
    assert retry["max_tokens"] == PER_HOLD * 4 + 200
    assert result["failed_sheets"] == 1


# --- classify: the retry pass (spec, "Slice 1 follow-ups", 2026-11-28/29) ----------
# After the first pass, every sheet with an untyped hold is sent once more (same
# image, only its untyped ids). Retry answers fill only the untyped ids. Still
# untyped -> None. HoldTypeError only when every hold is untyped after it.

SHEET_FAILURES = [
    pytest.param(anthropic.APIConnectionError(request=_REQUEST), id="connection"),
    pytest.param(_status_error(anthropic.InternalServerError, 500), id="500"),
    pytest.param(_status_error(anthropic.RateLimitError, 429, {"retry-after": "30"}), id="429"),
    pytest.param(TypeError("Could not resolve authentication method"), id="no-credentials"),
    pytest.param(_text_response("", stop_reason="refusal"), id="refusal"),
    pytest.param(_text_response('{"holds": [{"id": 0, "type": "ju', stop_reason="max_tokens"), id="max_tokens"),
    pytest.param(_text_response("not json"), id="invalid-json"),
    pytest.param(_text_response(None, content=[]), id="no-content"),
    # Any other exception while making or reading the call (spec, 2026-11-28).
    pytest.param(KeyError("boom"), id="KeyError"),
    pytest.param(ValueError("boom"), id="ValueError"),
    pytest.param(_usage_none, id="usage-None"),
    pytest.param(_content_none, id="content-None"),
]


def _retry_setup(n=250, seed=5):
    image = _photo((2000, 1500))
    ids = _distinct_ids(n, seed)
    dets = _grid(n, id_order=ids)
    sheets = [frozenset(_field(s, "ids")) for s in build_sheets(image, dets)]
    assert len(sheets) >= 3
    return image, dets, ids, sheets


def _sheet_of(sheets, id_):
    [sheet] = [s for s in sheets if id_ in s]
    return sheet


def _fail_first_attempt_of(targets, failure):
    # plan for SheetClient: the sheets holding any of `targets` fail their
    # first call; everything else answers normally.
    def plan(attempt, sheet_ids, asked):
        return failure if attempt == 1 and sheet_ids & set(targets) else None
    return plan


def _fail_every_attempt_of(targets, failure):
    def plan(attempt, sheet_ids, asked):
        return failure if sheet_ids & set(targets) else None
    return plan


@pytest.mark.anyio
@pytest.mark.parametrize("failure", SHEET_FAILURES)
async def test_classify_sheet_that_fails_first_is_retried_and_gets_its_types(failure):
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_first_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    assert result["status"] == "done"
    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0
    assert len(client.messages.calls) == len(sheets) + 1
    [retry] = client.retry_calls  # same sheet image as its first call
    failed_sheet = _sheet_of(sheets, target)
    assert _numbers_in_user_text(retry) & set(ids) == failed_sheet, "every id of a failed sheet is untyped"
    assert retry["max_tokens"] == PER_HOLD * len(failed_sheet) + 200
    json.dumps(result)


@pytest.mark.anyio
async def test_classify_retry_sends_the_same_sheet_image():
    image, dets, ids, sheets = _retry_setup()
    target = ids[100]
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = SheetClient(_fail_first_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    [(key, calls)] = [(k, c) for k, c in client.by_sheet.items() if len(c) > 1]
    assert len(calls) == 2
    assert key and _image_key(calls[0]) == _image_key(calls[1])
    assert client.first_ids[key] == _sheet_of(sheets, target)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [
        anthropic.APIConnectionError(request=_REQUEST),
        _text_response("", stop_reason="refusal"),
        _text_response("not json"),
        KeyError("boom"),
        _usage_none,
    ],
    ids=["connection", "refusal", "invalid-json", "KeyError", "usage-None"],
)
async def test_classify_sheet_that_fails_twice_leaves_only_its_holds_none(failure):
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_every_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    assert result["status"] == "done"
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1
    assert len(client.messages.calls) == len(sheets) + 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert {t["id"] for t in result["types"] if t["type"] is None} == _sheet_of(sheets, target)


@pytest.mark.anyio
async def test_classify_two_failed_sheets_one_recovers_on_retry():
    image, dets, ids, sheets = _retry_setup()
    recovers, stays = ids[3], ids[240]
    assert _sheet_of(sheets, recovers) != _sheet_of(sheets, stays)
    failure = _status_error(anthropic.InternalServerError, 500)

    def plan(attempt, sheet_ids, asked):
        if recovers in sheet_ids:
            return failure if attempt == 1 else None
        if stays in sheet_ids:
            return failure
        return None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    assert result["retried_sheets"] == 2
    assert result["failed_sheets"] == 1
    assert len(client.messages.calls) == len(sheets) + 2
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert {t["id"] for t in result["types"] if t["type"] is None} == _sheet_of(sheets, stays)


def _leave_out(dets, leave_out=(), type_override=None):
    # A failure function for SheetClient: a valid answer that leaves out some
    # ids or gives them a type not in HOLD_TYPES.
    text = json.dumps(_answer_all(dets, leave_out=leave_out, type_override=type_override))
    return lambda good_text: _text_response(text, input_tokens=900, output_tokens=90)


@pytest.mark.anyio
async def test_classify_id_left_out_is_retried_alone_and_first_pass_types_are_kept():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    sheet = _sheet_of(sheets, target)
    first = _leave_out(dets, leave_out={target})
    # The retry answers every id with a different type: only the target may take it.
    retry_text = json.dumps(_answer_all(dets, shift=3, confidence=0.55))

    def plan(attempt, sheet_ids, asked):
        return first if attempt == 1 and target in sheet_ids else None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids, retry_text=retry_text)

    result = await classify(image, dets, client)

    expected = _expected_types(dets)
    for t in expected:
        if t["id"] == target:
            # The retry's answer gives the target its type and its facing.
            t.update(type=_type_for(target, 3), confidence=0.55, facing=_expected_facing(target, 3))
    assert result["types"] == expected
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0
    [retry] = client.retry_calls
    asked = _numbers_in_user_text(retry) & set(ids)
    assert asked == {target}, "the retry lists only the untyped id"
    assert not asked & (sheet - {target})
    assert retry["max_tokens"] == PER_HOLD * 1 + 200


@pytest.mark.anyio
@pytest.mark.parametrize("bad_type", ["unsure", "banana", "", None])
async def test_classify_type_not_in_the_list_is_retried(bad_type):
    image, dets, ids, sheets = _retry_setup()
    sheet = sorted(_sheet_of(sheets, ids[37]))
    bad = set(sheet[:2])
    first = _leave_out(dets, type_override={i: bad_type for i in bad})

    def plan(attempt, sheet_ids, asked):
        return first if attempt == 1 and sheet_ids & bad else None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0
    [retry] = client.retry_calls
    assert _numbers_in_user_text(retry) & set(ids) == bad
    assert retry["max_tokens"] == PER_HOLD * 2 + 200


@pytest.mark.anyio
async def test_classify_id_left_out_of_both_answers_is_none_and_the_rest_keep_their_types():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    missing = _leave_out(dets, leave_out={target})
    client = SheetClient(lambda attempt, sheet_ids, asked: missing if target in sheet_ids else None, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    expected = _expected_types(dets)
    for t in expected:
        if t["id"] == target:
            t.update(type=None, type2=None, confidence=None, facing=None)
    assert result["status"] == "done"
    assert result["types"] == expected
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1


@pytest.mark.anyio
async def test_classify_retry_that_fails_keeps_the_first_pass_types_of_its_sheet():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    missing = _leave_out(dets, leave_out={target})
    failure = anthropic.APIConnectionError(request=_REQUEST)

    def plan(attempt, sheet_ids, asked):
        if target not in sheet_ids:
            return None
        return missing if attempt == 1 else failure

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    untyped = {t["id"] for t in result["types"] if t["type"] is None}
    assert untyped == {target}
    assert result["failed_sheets"] == 1
    assert result["retried_sheets"] == 1


@pytest.mark.anyio
async def test_classify_usage_includes_the_retry_calls():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    missing = _leave_out(dets, leave_out={target})  # 900 in / 90 out
    client = SheetClient(_fail_first_attempt_of([target], missing), json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    n = len(client.messages.calls)
    assert n == len(sheets) + 1
    # Every call but the target's first answered with 1000+n / 100+n tokens.
    target_first = next(k for k, kw in enumerate(client.messages.calls, 1) if target in _numbers_in_user_text(kw) and kw is not client.retry_calls[0])
    assert result["usage"] == {
        "input_tokens": 900 + sum(1000 + k for k in range(1, n + 1) if k != target_first),
        "output_tokens": 90 + sum(100 + k for k in range(1, n + 1) if k != target_first),
    }


@pytest.mark.anyio
async def test_classify_every_sheet_failing_first_then_recovering_is_all_typed():
    image, dets, ids, sheets = _retry_setup()
    failure = _text_response("", stop_reason="refusal")
    client = SheetClient(lambda attempt, sheet_ids, asked: failure if attempt == 1 else None, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    assert result["status"] == "done"
    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == len(sheets)
    assert result["failed_sheets"] == 0
    assert len(client.messages.calls) == 2 * len(sheets)


@pytest.mark.anyio
async def test_classify_only_one_sheet_typed_after_the_retry_is_not_an_error():
    image, dets, ids, sheets = _retry_setup()
    survivor = ids[0]
    failure = anthropic.APIConnectionError(request=_REQUEST)

    def plan(attempt, sheet_ids, asked):
        if survivor in sheet_ids and attempt == 2:
            return None
        return failure

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client)

    assert result["status"] == "done"
    assert result["retried_sheets"] == len(sheets)
    assert result["failed_sheets"] == len(sheets) - 1
    assert {t["id"] for t in result["types"] if t["type"] is not None} == _sheet_of(sheets, survivor)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", SHEET_FAILURES)
async def test_classify_every_sheet_failing_both_passes_raises_hold_type_error(failure):
    image = _photo((2000, 1500))
    dets = _grid(250)
    client = _client_failing_calls(dets, EVERY_CALL, failure)
    n = len(build_sheets(image, dets))

    with pytest.raises(HoldTypeError):
        await classify(image, dets, client)
    assert n >= 3
    assert len(client.messages.calls) == 2 * n, "each sheet is sent once more before giving up"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [
        anthropic.APIConnectionError(request=_REQUEST),
        _status_error(anthropic.InternalServerError, 500),
        _status_error(anthropic.RateLimitError, 429, {"retry-after": "30"}),
        _status_error(anthropic.AuthenticationError, 401),
        _status_error(anthropic.BadRequestError, 400),
        TypeError("Could not resolve authentication method"),
        _text_response("", stop_reason="refusal"),
        _text_response("I can't help with that.", stop_reason="refusal"),
        _text_response('{"holds": [{"id": 0, "type": "ju', stop_reason="max_tokens"),
        _text_response("not json"),
        _text_response(""),
        _text_response(None, content=[]),
        _text_response(json.dumps({"holds": []})),
        _text_response(json.dumps({"holds": [{"id": i, "type": "unsure", "type2": "none", "confidence": 0.1} for i in range(10)]})),
        KeyError("boom"),
        _usage_none,
        _content_none,
    ],
    ids=["connection", "500", "429", "401", "400", "no-credentials", "refusal-empty", "refusal-text",
         "max_tokens", "invalid-json", "empty-text", "no-content", "no-holds", "all-unsure", "KeyError",
         "usage-None", "content-None"],
)
async def test_classify_small_photo_whose_sheets_all_fail_raises_hold_type_error(failure):
    image = _photo()
    dets = _grid(10)
    client = _client_failing_calls(dets, EVERY_CALL, failure)

    with pytest.raises(HoldTypeError):
        await classify(image, dets, client)
    # Slice 2: 400/401/403/404/413/422 can't succeed, so they aren't retried.
    no_retry = isinstance(failure, anthropic.APIStatusError) and failure.status_code in NO_RETRY_STATUSES
    per_sheet = 1 if no_retry else 2
    assert len(client.messages.calls) == per_sheet * len(build_sheets(image, dets))


@pytest.mark.anyio
async def test_classify_retry_pass_starts_after_every_first_pass_sheet_has_finished():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    failure = anthropic.APIConnectionError(request=_REQUEST)
    delay = 0.2
    client = SheetClient(_fail_first_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids, delay=delay)

    await classify(image, dets, client)

    n = len(sheets)
    times = client.messages.call_times
    assert len(times) == n + 1
    first_pass_ends = max(times[:n]) + delay
    # Each first-pass call answers `delay` after it starts; the retry starts later.
    assert times[n] >= first_pass_ends - 0.05, (times[n], first_pass_ends)


@pytest.mark.anyio
async def test_classify_retry_pass_shares_the_call_limit(monkeypatch):
    monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", 2)
    image, dets, ids, sheets = _retry_setup()
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = SheetClient(lambda attempt, sheet_ids, asked: failure if attempt == 1 else None, json.dumps(_answer_all(dets)), ids, delay=0.03)

    result = await classify(image, dets, client)

    assert len(client.retry_calls) == len(sheets)
    assert client.messages.max_in_flight == 2
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_two_photos_retrying_at_once_share_the_call_limit(monkeypatch):
    monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", 2)
    ids = _distinct_ids(250)
    dets = _grid(250, id_order=ids)
    failure = _status_error(anthropic.InternalServerError, 500)
    # One fake shared by both photos; sheets are told apart by their image.
    client = SheetClient(lambda attempt, sheet_ids, asked: failure if attempt == 1 else None, json.dumps(_answer_all(dets)), ids, delay=0.03)

    a, b = await asyncio.gather(
        classify(_photo((2000, 1500), seed=1), dets, client),
        classify(_photo((2000, 1500), seed=2), dets, client),
    )

    assert client.messages.max_in_flight <= 2
    assert client.retry_calls
    assert a["types"] == b["types"] == _expected_types(dets)


# --- classify: limits ---------------------------------------------------------------


def _tight_limits(monkeypatch, sheet_s, min_call_s=0.05, request_s=None, retry_s=None, slots=None):
    # Small time limits, kept in the spec's order: MIN_CALL < RETRY,
    # REQUEST <= SHEET.
    monkeypatch.setattr(hold_type, "SHEET_TIMEOUT_S", sheet_s)
    monkeypatch.setattr(hold_type, "MIN_CALL_SECONDS", min_call_s)
    monkeypatch.setattr(hold_type, "REQUEST_TIMEOUT_S", sheet_s if request_s is None else request_s)
    monkeypatch.setattr(hold_type, "RETRY_TIMEOUT_S", sheet_s if retry_s is None else retry_s)
    if slots is not None:
        monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", slots)


@pytest.mark.anyio
async def test_classify_sheet_that_never_answers_fails_at_the_time_limits(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=0.3, retry_s=0.4)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_every_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids)

    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client), timeout=20)
    elapsed = time.perf_counter() - start

    assert result["status"] == "done"
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    [retry] = client.retry_calls
    assert 0 < _timeout_seconds(retry.get("timeout")) <= 0.4 + 1e-6
    # Both limits (0.3 + 0.4 s) plus building the sheets; far below wait_for's 20 s.
    assert elapsed < 8.0, elapsed


@pytest.mark.anyio
async def test_classify_sheet_that_hangs_first_is_typed_by_the_retry(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=0.3, retry_s=2.0)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_first_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=20)

    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_retry_time_counts_from_the_start_of_the_retry_pass(monkeypatch):
    # The first pass waits the full 1.2 s for a hanging sheet; its retry answers
    # 0.5 s later. Counted from the start of classify, 1.5 s would have run out
    # (1.2 + 0.5 > 1.5); counted from the retry pass, there's 1 s to spare.
    _tight_limits(monkeypatch, sheet_s=1.2, retry_s=1.5)
    image, dets, ids, sheets = _retry_setup()
    n = len(sheets)
    target = ids[37]
    client = SheetClient(
        _fail_first_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids,
        delay=lambda k: 0.5 if k > n else 0.0,
    )

    result = await asyncio.wait_for(classify(image, dets, client), timeout=20)

    assert len(client.retry_calls) == 1
    assert result["types"] == _expected_types(dets)
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_photo_whose_only_sheet_never_answers_raises(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=0.3, retry_s=0.3)
    image = _photo((2000, 1500))
    dets = _grid(5)
    client = FakeAsyncClient(lambda n, kw: HANG)

    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(image, dets, client), timeout=10)
    assert len(client.messages.calls) == 2 * len(build_sheets(image, dets))


@pytest.mark.anyio
async def test_classify_time_limit_includes_waiting_for_a_call_slot(monkeypatch):
    # One call slot and every call hangs. If waiting for the slot didn't count
    # towards the limits, the sheets would time out one after another.
    sheet_s, retry_s = 0.5, 0.5
    _tight_limits(monkeypatch, sheet_s=sheet_s, retry_s=retry_s, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    t0 = time.perf_counter()
    n = len(build_sheets(image, dets))
    build_s = time.perf_counter() - t0
    assert n >= 3
    client = FakeAsyncClient(lambda k, kw: HANG)

    start = time.perf_counter()
    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(image, dets, client), timeout=60)
    elapsed = time.perf_counter() - start

    one_after_another = build_s + n * (sheet_s + retry_s)
    together = build_s + sheet_s + retry_s
    assert elapsed < (one_after_another + together) / 2, f"{elapsed:.2f}s for {n} sheets"
    assert client.messages.max_in_flight <= 1


@pytest.mark.anyio
async def test_classify_sheet_with_too_little_time_left_is_not_sent(monkeypatch):
    # One slot, every call hangs. In each pass the first sheet sent holds the
    # slot until its limit (1 s); the others then have less than
    # MIN_CALL_SECONDS (0.5) left, so they're never sent. One call per pass.
    _tight_limits(monkeypatch, sheet_s=1.0, min_call_s=0.5, retry_s=1.0, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    assert len(build_sheets(image, dets)) >= 3
    client = FakeAsyncClient(lambda n, kw: HANG)

    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(image, dets, client), timeout=10)

    assert len(client.messages.calls) == 2


@pytest.mark.anyio
async def test_classify_sheets_not_sent_in_the_first_pass_are_sent_in_the_retry(monkeypatch):
    # One slot; the first call answers after 1.2 s. By then the other sheets
    # have at most 0.8 s left (< MIN_CALL_SECONDS 1.2), so they're not sent in
    # the first pass. The retry pass (3 s, answers at once) sends and types them.
    _tight_limits(monkeypatch, sheet_s=2.0, min_call_s=1.2, retry_s=3.0, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    assert n >= 3
    good = json.dumps(_answer_all(dets))
    client = FakeAsyncClient(lambda k, kw: _text_response(good), delay=lambda k: 1.2 if k == 1 else 0.0)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=20)

    assert len(client.messages.calls) == n  # 1 in the first pass, n - 1 in the retry
    assert result["status"] == "done"
    assert result["retried_sheets"] == n - 1
    assert result["failed_sheets"] == 0
    assert result["types"] == _expected_types(dets)


def _assert_timeouts_within(calls, times, deadline_at, request_s, slack=0.15):
    for call, t in zip(calls, times):
        timeout = _timeout_seconds(call.get("timeout"))
        assert 0 < timeout <= request_s + 1e-6, timeout
        time_left_at_most = deadline_at - t
        assert timeout <= time_left_at_most + slack, (timeout, time_left_at_most)


@pytest.mark.anyio
async def test_classify_request_timeout_is_the_smaller_of_request_timeout_and_time_left(monkeypatch):
    # One slot, each call takes 0.2 s, and the sheet limit lets every sheet be
    # sent: call k starts about 0.2 x (k-1) s in, so the last calls' time left
    # (and their timeout) drops below REQUEST_TIMEOUT_S (0.6).
    image = _photo((2000, 1500))
    dets = _grid(60)
    n = len(build_sheets(image, dets))
    sheet_s, request_s = 0.2 * (n - 1) + 0.45, 0.6
    _tight_limits(monkeypatch, sheet_s=sheet_s, min_call_s=0.05, request_s=request_s, retry_s=1.0, slots=1)
    good = json.dumps(_answer_all(dets))
    client = FakeAsyncClient(lambda k, kw: _text_response(good), delay=0.2)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    calls, times = client.messages.calls, client.messages.call_times
    assert len(calls) == n and result["retried_sheets"] == 0
    # Each sheet's clock started no later than the first call.
    _assert_timeouts_within(calls, times, times[0] + sheet_s, request_s)
    assert _timeout_seconds(calls[-1].get("timeout")) < request_s, "the last call should be capped by its time left"


@pytest.mark.anyio
async def test_classify_retry_request_timeout_is_the_smaller_of_request_timeout_and_retry_time_left(monkeypatch):
    # Every first call fails at once; the retries (one slot, 0.2 s each) share
    # the retry pass's RETRY_TIMEOUT_S, so the last ones get less than
    # REQUEST_TIMEOUT_S (0.6).
    image = _photo((2000, 1500))
    ids = _distinct_ids(60)
    dets = _grid(60, id_order=ids)
    n = len(build_sheets(image, dets))
    retry_s, request_s = 0.2 * (n - 1) + 0.45, 0.6
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=0.05, request_s=request_s, retry_s=retry_s, slots=1)
    # Slice 2: connection errors pause RETRY_PAUSE_S before their retry; this
    # test is about the request timeout, so the pause is turned off.
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = SheetClient(
        lambda attempt, sheet_ids, asked: failure if attempt == 1 else None, json.dumps(_answer_all(dets)), ids,
        delay=lambda k: 0.2 if k > n else 0.0,
    )

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    calls, times = client.messages.calls, client.messages.call_times
    assert len(calls) == 2 * n and result["failed_sheets"] == 0
    # The retry pass started no later than its first call.
    _assert_timeouts_within(calls[n:], times[n:], times[n] + retry_s, request_s)
    assert _timeout_seconds(calls[-1].get("timeout")) < request_s, "the last retry should be capped by its time left"


@pytest.mark.anyio
async def test_classify_never_has_more_than_max_concurrent_calls_in_flight(monkeypatch):
    monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", 2)
    dets = _grid(250)
    client = _ok_client(dets, delay=0.05)

    result = await classify(_photo((2000, 1500)), dets, client)

    assert len(client.messages.calls) >= 3
    assert client.messages.max_in_flight == 2
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_two_photos_at_once_share_the_call_limit(monkeypatch):
    monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", 2)
    dets = _grid(250)
    client = _ok_client(dets, delay=0.05)  # one fake shared by both photos

    a, b = await asyncio.gather(
        classify(_photo((2000, 1500), seed=1), dets, client),
        classify(_photo((2000, 1500), seed=2), dets, client),
    )

    assert client.messages.max_in_flight <= 2
    assert a["types"] == b["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_default_call_limit_holds_across_photos():
    # Unpatched: at most MAX_CONCURRENT_CALLS (16) across three photos at once.
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    client = _ok_client(dets, delay=0.05)

    results = await asyncio.gather(*(classify(image, dets, client) for _ in range(3)))

    assert len(client.messages.calls) == 3 * n
    assert min(16, n) <= client.messages.max_in_flight <= hold_type.MAX_CONCURRENT_CALLS == 16
    assert all(r["types"] == _expected_types(dets) for r in results)


@pytest.mark.anyio
async def test_classify_does_not_keep_the_photo_after_building_sheets():
    image = _photo((2000, 1500))
    ref = weakref.ref(image)
    dets = _grid(20)
    text = json.dumps(_answer_all(dets))
    alive_during_calls = []

    def respond(n, kw):
        gc.collect()
        alive_during_calls.append(ref() is not None)
        return _text_response(text)

    client = FakeAsyncClient(respond)
    pending = classify(image, dets, client)
    del image  # only classify holds the photo now

    result = await pending

    assert result["status"] == "done"
    assert alive_during_calls and not any(alive_during_calls), "the photo is still referenced while the calls run"


# --- classify: overall budget (spec, "Overall budget", human 2026-11-29) ------------
# classify(image, detections, client, budget_s=None). budget_s bounds the whole
# call from when classify starts, building the sheets included. The first pass
# gets min(SHEET_TIMEOUT_S, left); the retry pass min(RETRY_TIMEOUT_S, left),
# skipped (no calls, holds stay untyped) when that's under MIN_CALL_SECONDS.


def _slow_build_sheets(monkeypatch, delay):
    # The spec says classify builds the sheets itself; make that take `delay`
    # longer. Returns a list that records each call, so a test can check the
    # slow version was really used.
    real = hold_type.build_sheets
    used = []

    def slow(*args, **kwargs):
        used.append(time.perf_counter())
        time.sleep(delay)
        return real(*args, **kwargs)

    monkeypatch.setattr(hold_type, "build_sheets", slow)
    return used


def _assert_used(used):
    assert used, "classify didn't call hold_type.build_sheets, so the slow build wasn't exercised"


@pytest.mark.anyio
async def test_classify_budget_includes_building_the_sheets(monkeypatch):
    # Building takes 0.8 s of a 2 s budget; every call hangs. The first pass
    # gets what's left (~1.2 s, not SHEET_TIMEOUT_S 5 s), and nothing is left
    # for the retry pass, so no retry call is made. Enough call slots for every
    # sheet, so none waits for one.
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=0.2, retry_s=5.0, slots=64)
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    assert n >= 3
    budget = 2.0
    used = _slow_build_sheets(monkeypatch, 0.8)
    client = FakeAsyncClient(lambda k, kw: HANG)

    start = time.perf_counter()
    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(image, dets, client, budget_s=budget), timeout=30)
    elapsed = time.perf_counter() - start

    _assert_used(used)
    assert len(client.messages.calls) == n, "first pass only: no time left for the retry pass"
    assert budget - 0.4 <= elapsed <= budget + 0.5, f"{elapsed:.2f}s for a {budget}s budget"
    # Each request's timeout is no more than the budget's time left.
    _assert_timeouts_within(client.messages.calls, client.messages.call_times, start + budget, 5.0)


@pytest.mark.anyio
async def test_classify_budget_used_up_by_building_makes_no_calls(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=0.05, retry_s=5.0)
    image = _photo((2000, 1500))
    dets = _grid(250)
    used = _slow_build_sheets(monkeypatch, 0.8)
    client = _ok_client(dets)

    start = time.perf_counter()
    with pytest.raises(HoldTypeError):  # every hold untyped
        await asyncio.wait_for(classify(image, dets, client, budget_s=0.5), timeout=30)
    elapsed = time.perf_counter() - start

    _assert_used(used)
    assert client.messages.calls == []
    assert elapsed < 0.8 + 1.5, elapsed  # the build, plus nothing like the 5 s limits


@pytest.mark.anyio
async def test_classify_budget_caps_the_retry_pass(monkeypatch):
    # One sheet hangs in both passes. The first pass ends at SHEET_TIMEOUT_S
    # (0.5 s); the retry gets what's left of a 1.6 s budget, not
    # RETRY_TIMEOUT_S (5 s).
    _tight_limits(monkeypatch, sheet_s=0.5, min_call_s=0.2, retry_s=5.0)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_every_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids)
    budget = 1.6

    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client, budget_s=budget), timeout=30)
    elapsed = time.perf_counter() - start

    assert result["status"] == "done"
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert budget - 0.4 <= elapsed <= budget + 0.5, f"{elapsed:.2f}s for a {budget}s budget"
    [retry] = client.retry_calls
    retry_at = client.messages.call_times[client.messages.calls.index(retry)]
    assert _timeout_seconds(retry.get("timeout")) <= start + budget - retry_at + 0.15


@pytest.mark.anyio
async def test_classify_budget_skips_the_retry_when_under_min_call_seconds_is_left(monkeypatch):
    # The first call fails after 2.2 s of a 3 s budget; the others answer at
    # once. Under 0.8 s is left, less than MIN_CALL_SECONDS (1.2), so there's
    # no retry pass: that sheet's holds stay untyped, the rest keep theirs.
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=1.2, retry_s=5.0)
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    assert n >= 3
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = _client_failing_calls(dets, {1}, failure, delay=lambda k: 2.2 if k == 1 else 0.0)

    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client, budget_s=3.0), timeout=30)
    elapsed = time.perf_counter() - start

    assert len(client.messages.calls) == n, "no retry call"
    assert result["status"] == "done"
    assert result["retried_sheets"] == 0
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert elapsed <= 3.0 + 0.5, elapsed


@pytest.mark.anyio
async def test_classify_same_failure_without_a_budget_is_retried(monkeypatch):
    # Control for the test above: with budget_s=None the retry pass runs as
    # before and types the failed sheet.
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=1.2, retry_s=5.0)
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = _client_failing_calls(dets, {1}, failure, delay=lambda k: 2.2 if k == 1 else 0.0)

    result = await asyncio.wait_for(classify(image, dets, client, budget_s=None), timeout=30)

    assert len(client.messages.calls) == n + 1
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_classify_budget_none_does_not_count_the_build_time(monkeypatch):
    # A slow build (0.6 s) with no budget: the first pass still gets its full
    # SHEET_TIMEOUT_S and the retry its full RETRY_TIMEOUT_S, so a sheet that
    # hangs first is typed by its retry.
    _tight_limits(monkeypatch, sheet_s=0.4, retry_s=0.8)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    used = _slow_build_sheets(monkeypatch, 0.6)
    client = SheetClient(_fail_first_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client, budget_s=None), timeout=30)

    _assert_used(used)
    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_budget_none_gives_the_same_result_as_no_budget():
    image = _photo((2000, 1500))
    dets = _grid(250)

    a = await classify(image, dets, _ok_client(dets))
    b = await classify(image, dets, _ok_client(dets), budget_s=None)

    assert a["types"] == b["types"] == _expected_types(dets)
    assert a["retried_sheets"] == b["retried_sheets"] == 0
    assert a["usage"] == b["usage"]


@pytest.mark.anyio
async def test_classify_large_budget_does_not_extend_the_time_limits(monkeypatch):
    # The budget only ever shortens: with 30 s to spare, a sheet that hangs in
    # both passes still fails at SHEET_TIMEOUT_S + RETRY_TIMEOUT_S.
    _tight_limits(monkeypatch, sheet_s=0.3, retry_s=0.4)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_every_attempt_of([target], HANG), json.dumps(_answer_all(dets)), ids)

    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client, budget_s=30), timeout=30)
    elapsed = time.perf_counter() - start

    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert elapsed < 0.3 + 0.4 + 2.0, elapsed  # far below the 30 s budget


@pytest.mark.anyio
async def test_classify_ample_budget_types_everything_as_before():
    image = _photo((2000, 1500))
    dets = _grid(250)

    result = await classify(image, dets, _ok_client(dets), budget_s=17)

    assert result["status"] == "done"
    assert result["types"] == _expected_types(dets)
    assert result["retried_sheets"] == 0 and result["failed_sheets"] == 0


# --- slice 2: which failures are retried, the pause, and failure logging ------------
# Spec, "Retry pass" (slice 2, human 2026-11-29) and "Overall budget" (final
# review concern 3).

import logging  # noqa: E402

HOLD_TYPE_LOGGER = "wall_analysis.hold_type"


def test_retry_pause_constants():
    assert hold_type.RETRY_PAUSE_S == 0.75
    assert hold_type.RETRY_PAUSE_MAX_S == 2
    assert hold_type.PAUSE_MARGIN_S == 0.1
    assert hold_type.RETRY_PAUSE_S <= hold_type.RETRY_PAUSE_MAX_S


_NO_RETRY_FAILURES = [
    pytest.param(_status_error(anthropic.BadRequestError, 400), id="400"),
    pytest.param(_status_error(anthropic.AuthenticationError, 401), id="401"),
    pytest.param(_status_error(anthropic.PermissionDeniedError, 403), id="403"),
    pytest.param(_status_error(anthropic.NotFoundError, 404), id="404"),
    pytest.param(_status_error(anthropic.RequestTooLargeError, 413), id="413"),
    pytest.param(_status_error(anthropic.UnprocessableEntityError, 422), id="422"),
    # The rule is on status_code, not the subclass.
    pytest.param(_status_error(anthropic.APIStatusError, 401), id="401-generic"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("failure", _NO_RETRY_FAILURES)
async def test_classify_errors_that_cant_succeed_are_not_retried(failure):
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_every_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    assert result["status"] == "done"
    assert len(client.messages.calls) == len(sheets), "the failed sheet isn't sent again"
    assert client.retry_calls == []
    assert result["retried_sheets"] == 0
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_untyped(result, image, dets, 1)
    assert {t["id"] for t in result["types"] if t["type"] is None} == _sheet_of(sheets, target)


@pytest.mark.anyio
async def test_classify_non_retryable_and_retryable_sheets_together(monkeypatch):
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    image, dets, ids, sheets = _retry_setup()
    dead, flaky = ids[0], ids[-1]
    assert _sheet_of(sheets, dead) != _sheet_of(sheets, flaky)
    auth = _status_error(anthropic.AuthenticationError, 401)
    server = _status_error(anthropic.InternalServerError, 500)

    def plan(attempt, sheet_ids, asked):
        if dead in sheet_ids:
            return auth
        if flaky in sheet_ids and attempt == 1:
            return server
        return None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)
    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    assert len(client.messages.calls) == len(sheets) + 1
    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 1
    assert {t["id"] for t in result["types"] if t["type"] is None} == _sheet_of(sheets, dead)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [
    pytest.param(_status_error(anthropic.ConflictError, 409), id="409"),
    pytest.param(_status_error(anthropic.APIStatusError, 408), id="408"),
    pytest.param(_status_error(anthropic.APIStatusError, 418), id="418"),
    pytest.param(_status_error(anthropic.InternalServerError, 500), id="500"),
    pytest.param(_status_error(anthropic.OverloadedError, 529), id="529"),
])
async def test_classify_other_status_codes_are_still_retried(monkeypatch, failure):
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_first_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    assert result["retried_sheets"] == 1
    assert result["failed_sheets"] == 0
    assert result["types"] == _expected_types(dets)


# ---- the pause before a retry --------------------------------------------------


async def _retry_gap(monkeypatch, failure, pause_s=0.3, pause_max_s=0.6, retry_s=3.0, min_call_s=0.05):
    """One sheet fails its first call with `failure`; the rest answer at once.
    Returns (gap, result, client): gap is the time from the last first-pass
    call to that sheet's retry call, i.e. about the pause."""
    _tight_limits(monkeypatch, sheet_s=3.0, min_call_s=min_call_s, retry_s=retry_s, slots=64)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", pause_s)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_MAX_S", pause_max_s)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_first_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    times = client.messages.call_times
    n = len(sheets)
    assert len(times) == n + 1, "one retry call"
    return times[n] - max(times[:n]), result, client


_PAUSED_FAILURES = [
    pytest.param(anthropic.APIConnectionError(request=_REQUEST), id="connection"),
    pytest.param(anthropic.APITimeoutError(request=_REQUEST), id="timeout"),
    pytest.param(_status_error(anthropic.RateLimitError, 429), id="429"),
    pytest.param(_status_error(anthropic.OverloadedError, 529), id="529"),
    pytest.param(_status_error(anthropic.InternalServerError, 500), id="500"),
    pytest.param(_status_error(anthropic.ServiceUnavailableError, 503), id="503"),
    pytest.param(_status_error(anthropic.APIStatusError, 502), id="502-generic"),
]


@pytest.mark.anyio
@pytest.mark.parametrize("failure", _PAUSED_FAILURES)
async def test_classify_overload_and_connection_errors_wait_the_default_pause(monkeypatch, failure):
    gap, result, _ = await _retry_gap(monkeypatch, failure, pause_s=0.3, pause_max_s=0.6)
    assert 0.25 <= gap <= 0.3 + 0.35, f"waited {gap:.3f}s, expected about RETRY_PAUSE_S (0.3)"
    assert result["failed_sheets"] == 0 and result["retried_sheets"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("status, cls", [(429, anthropic.RateLimitError), (529, anthropic.OverloadedError),
                                         (503, anthropic.ServiceUnavailableError)])
async def test_classify_retry_after_header_sets_the_pause(monkeypatch, status, cls):
    failure = _status_error(cls, status, {"retry-after": "0.5"})
    gap, result, _ = await _retry_gap(monkeypatch, failure, pause_s=0.05, pause_max_s=1.5)
    assert 0.45 <= gap <= 0.5 + 0.35, f"waited {gap:.3f}s, expected about retry-after (0.5)"
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_retry_after_is_capped_at_the_max_pause(monkeypatch):
    failure = _status_error(anthropic.RateLimitError, 429, {"retry-after": "30"})
    gap, result, _ = await _retry_gap(monkeypatch, failure, pause_s=0.05, pause_max_s=0.4, retry_s=3.0)
    assert 0.35 <= gap <= 0.4 + 0.35, f"waited {gap:.3f}s, expected RETRY_PAUSE_MAX_S (0.4)"
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_default_pause_is_capped_at_the_max_pause(monkeypatch):
    gap, _, _ = await _retry_gap(monkeypatch, anthropic.APIConnectionError(request=_REQUEST),
                                 pause_s=1.0, pause_max_s=0.3)
    assert 0.25 <= gap <= 0.3 + 0.35, gap


@pytest.mark.anyio
@pytest.mark.parametrize("value", ["soon", "", "-5", "nan", "inf"])
async def test_classify_invalid_retry_after_uses_the_default_pause(monkeypatch, value):
    failure = _status_error(anthropic.RateLimitError, 429, {"retry-after": value})
    gap, result, _ = await _retry_gap(monkeypatch, failure, pause_s=0.3, pause_max_s=0.6)
    assert 0.25 <= gap <= 0.3 + 0.35, f"retry-after {value!r}: waited {gap:.3f}s, expected the default 0.3"
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_pause_leaves_min_call_seconds_of_the_retry_time(monkeypatch):
    # retry window 1.0 s, MIN_CALL 0.7 s, PAUSE_MARGIN 0.1 s: the 2 s
    # retry-after (within the 2 s cap) is cut to at most 0.2 s, so the retry
    # is still sent, with at least MIN_CALL_SECONDS left, and succeeds.
    monkeypatch.setattr(hold_type, "PAUSE_MARGIN_S", 0.1)
    failure = _status_error(anthropic.RateLimitError, 429, {"retry-after": "2"})
    gap, result, client = await _retry_gap(monkeypatch, failure, pause_s=0.05, pause_max_s=2.0,
                                           retry_s=1.0, min_call_s=0.7)
    assert gap <= 0.2 + 0.15, f"waited {gap:.3f}s; at most retry time - MIN_CALL - margin (0.2) expected"
    assert result["failed_sheets"] == 0
    assert result["retried_sheets"] == 1
    [retry] = client.retry_calls
    assert _timeout_seconds(retry.get("timeout")) >= 0.7, "the retry had at least MIN_CALL_SECONDS left"


@pytest.mark.anyio
async def test_classify_default_pause_also_leaves_min_call_seconds(monkeypatch):
    # Both caps apply to the default pause: a 0.9 s default in a 1.0 s window
    # with MIN_CALL 0.5 + margin 0.1 waits at most 0.4 s and is still sent.
    monkeypatch.setattr(hold_type, "PAUSE_MARGIN_S", 0.1)
    gap, result, client = await _retry_gap(monkeypatch, anthropic.APIConnectionError(request=_REQUEST),
                                           pause_s=0.9, pause_max_s=2.0, retry_s=1.0, min_call_s=0.5)
    assert gap <= 0.4 + 0.15, gap
    assert result["failed_sheets"] == 0
    [retry] = client.retry_calls
    assert _timeout_seconds(retry.get("timeout")) >= 0.5


@pytest.mark.anyio
async def test_classify_pause_counts_within_the_retry_time(monkeypatch):
    # The retry waits 0.5 s (retry-after) and then hangs. The sheet still ends
    # at RETRY_TIMEOUT_S (1.0 s) from the start of the retry pass, not 1.5 s,
    # and the retry's request timeout is no more than what's left after the wait.
    _tight_limits(monkeypatch, sheet_s=3.0, min_call_s=0.2, retry_s=1.0, slots=64)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0.05)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_MAX_S", 2.0)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    failure = _status_error(anthropic.RateLimitError, 429, {"retry-after": "0.5"})

    def plan(attempt, sheet_ids, asked):
        if target in sheet_ids:
            return failure if attempt == 1 else HANG
        return None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)
    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)
    elapsed = time.perf_counter() - start

    times = client.messages.call_times
    n = len(sheets)
    retry_pass_start = max(times[:n])
    assert len(times) == n + 1
    assert times[n] - retry_pass_start >= 0.45, "the retry waited for retry-after"
    assert elapsed <= (retry_pass_start - start) + 1.0 + 0.4, f"{elapsed:.2f}s: the wait went on top of the retry time"
    [retry] = client.retry_calls
    assert _timeout_seconds(retry.get("timeout")) <= 1.0 - 0.45 + 0.15
    assert result["failed_sheets"] == 1


@pytest.mark.anyio
async def test_classify_pause_counts_within_the_budget(monkeypatch):
    # Budget-limited retry: the wait never pushes classify past budget_s.
    _tight_limits(monkeypatch, sheet_s=3.0, min_call_s=0.2, retry_s=3.0, slots=64)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0.05)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_MAX_S", 2.0)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    failure = _status_error(anthropic.RateLimitError, 429, {"retry-after": "2"})

    def plan(attempt, sheet_ids, asked):
        if target in sheet_ids:
            return failure if attempt == 1 else HANG
        return None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)
    budget = 2.0
    start = time.perf_counter()
    result = await asyncio.wait_for(classify(image, dets, client, budget_s=budget), timeout=30)
    elapsed = time.perf_counter() - start

    assert elapsed <= budget + 0.5, f"{elapsed:.2f}s for a {budget}s budget"
    assert result["failed_sheets"] == 1


@pytest.mark.anyio
@pytest.mark.parametrize("failure", [
    pytest.param(_text_response("", stop_reason="refusal"), id="refusal"),
    pytest.param(_text_response("not json"), id="invalid-json"),
    pytest.param(KeyError("boom"), id="KeyError"),
    pytest.param(TypeError("Could not resolve authentication method"), id="no-credentials"),
    pytest.param(_status_error(anthropic.ConflictError, 409), id="409"),
    pytest.param(_status_error(anthropic.APIStatusError, 408), id="408"),
])
async def test_classify_other_failures_retry_with_no_wait(monkeypatch, failure):
    # With a 1 s default pause, any wait would be obvious.
    gap, result, _ = await _retry_gap(monkeypatch, failure, pause_s=1.0, pause_max_s=1.0)
    assert gap < 0.2, f"waited {gap:.3f}s before retrying {failure!r}"
    assert result["failed_sheets"] == 0


@pytest.mark.anyio
async def test_classify_untyped_holds_from_a_good_answer_retry_with_no_wait(monkeypatch):
    # The answer leaves holds out: no failed call, so no pause.
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 1.0)
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_MAX_S", 1.0)
    image, dets, ids, sheets = _retry_setup()
    left_out = ids[37]
    first = json.dumps(_answer_all(dets, leave_out={left_out}))
    good = json.dumps(_answer_all(dets))
    client = SheetClient(lambda attempt, sheet_ids, asked: None, first, ids, retry_text=good)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=30)

    times = client.messages.call_times
    n = len(sheets)
    assert len(times) == n + 1
    assert times[n] - max(times[:n]) < 0.2
    assert result["types"] == _expected_types(dets)


# ---- failure logging -------------------------------------------------------------


def _warnings(caplog):
    return [r for r in caplog.records if r.name == HOLD_TYPE_LOGGER and r.levelno == logging.WARNING]


@pytest.mark.anyio
async def test_classify_logs_nothing_when_every_sheet_succeeds(caplog):
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    client = SheetClient(lambda a, s, q: None, json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    assert _warnings(caplog) == []


def _first_id(image, dets, target):
    [sheet] = [s for s in build_sheets(image, dets) if target in _field(s, "ids")]
    return list(_field(sheet, "ids"))[0]


@pytest.mark.anyio
async def test_classify_logs_one_warning_per_failed_call_naming_the_pass(monkeypatch, caplog):
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    failure = anthropic.APIConnectionError(request=_REQUEST)
    client = SheetClient(_fail_every_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    warnings = [r.getMessage() for r in _warnings(caplog)]
    assert len(warnings) == 2, warnings
    first_id = str(_first_id(image, dets, target))
    retry_msgs = [m for m in warnings if re.search(r"\bretry\b", m, re.I)]
    first_msgs = [m for m in warnings if re.search(r"\bfirst\b", m, re.I) and m not in retry_msgs]
    assert len(retry_msgs) == 1 and len(first_msgs) == 1, warnings
    for m in warnings:
        assert re.search(rf"\b{first_id}\b", m), f"sheet's first id {first_id} not in {m!r}"
        assert "APIConnectionError" in m or "onnection" in m, f"error not named in {m!r}"
    # The number of holds sent: the whole sheet in both calls (every hold of a
    # failed sheet is untyped, so the retry sends them all).
    n_sent = len(_sheet_of(sheets, target))
    for m in warnings:
        assert re.search(rf"(?<!\d){n_sent}(?!\d)", m), f"hold count {n_sent} not in {m!r}"


@pytest.mark.anyio
async def test_classify_logs_only_the_first_pass_when_the_retry_succeeds(monkeypatch, caplog):
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    client = SheetClient(_fail_first_attempt_of([target], KeyError("boom")), json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    [m] = [r.getMessage() for r in _warnings(caplog)]
    assert re.search(r"\bfirst\b", m, re.I) and not re.search(r"\bretry\b", m, re.I), m
    assert re.search(rf"\b{_first_id(image, dets, target)}\b", m)
    assert "KeyError" in m or "boom" in m


@pytest.mark.anyio
async def test_classify_logs_one_warning_for_a_sheet_that_isnt_retried(caplog):
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    failure = _status_error(anthropic.AuthenticationError, 401)
    client = SheetClient(_fail_every_attempt_of([target], failure), json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    [m] = [r.getMessage() for r in _warnings(caplog)]
    assert re.search(r"\bfirst\b", m, re.I), m


@pytest.mark.anyio
async def test_classify_logs_one_warning_per_failed_sheet(monkeypatch, caplog):
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    targets = [ids[0], ids[-1]]
    assert _sheet_of(sheets, targets[0]) != _sheet_of(sheets, targets[1])
    client = SheetClient(_fail_first_attempt_of(targets, _text_response("not json")),
                         json.dumps(_answer_all(dets)), ids)

    await classify(image, dets, client)

    warnings = [r.getMessage() for r in _warnings(caplog)]
    assert len(warnings) == 2, warnings
    for t in targets:
        fid = _first_id(image, dets, t)
        assert sum(bool(re.search(rf"\b{fid}\b", m)) for m in warnings) == 1


# ---- the budget used up by building the sheets ------------------------------------------


@pytest.mark.anyio
async def test_classify_budget_used_up_by_building_says_so(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=5.0, min_call_s=0.05, retry_s=5.0)
    image = _photo((2000, 1500))
    dets = _grid(250)
    used = _slow_build_sheets(monkeypatch, 0.8)
    client = _ok_client(dets)

    with pytest.raises(HoldTypeError) as excinfo:
        await asyncio.wait_for(classify(image, dets, client, budget_s=0.5), timeout=30)

    _assert_used(used)
    assert client.messages.calls == []
    message = str(excinfo.value)
    low = message.lower()
    assert "build" in low and "budget" in low, message
    assert "every hold type sheet failed" not in low, message
    numbers = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", message)]
    assert any(abs(x - 0.5) < 1e-9 for x in numbers), f"budget 0.5 not in {message!r}"
    assert any(0.75 <= x <= 3.0 for x in numbers), f"build seconds (~0.8) not in {message!r}"


@pytest.mark.anyio
async def test_classify_failing_sheets_within_the_budget_keep_the_old_message(monkeypatch):
    # Only a used-up budget gets the build message; sheets that all fail get
    # the usual error, not one about building.
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    image = _photo()
    dets = _grid(10)
    client = _client_failing_calls(dets, EVERY_CALL, KeyError("boom"))

    with pytest.raises(HoldTypeError) as excinfo:
        await classify(image, dets, client, budget_s=30)
    assert "budget" not in str(excinfo.value).lower(), str(excinfo.value)


@pytest.mark.anyio
async def test_classify_retry_warning_counts_only_the_holds_sent(monkeypatch, caplog):
    # The first answer leaves out two ids of one sheet (no failed call, no
    # warning); their retry fails, and its warning gives 2 holds sent.
    monkeypatch.setattr(hold_type, "RETRY_PAUSE_S", 0)
    caplog.set_level(logging.DEBUG, logger=HOLD_TYPE_LOGGER)
    image, dets, ids, sheets = _retry_setup()
    sheet = sorted(_sheet_of(sheets, ids[37]))
    left_out = set(sheet[:2])
    assert len(sheet) != 2
    first_text = json.dumps(_answer_all(dets, leave_out=left_out))

    def plan(attempt, sheet_ids, asked):
        return KeyError("boom") if attempt > 1 else None

    client = SheetClient(plan, first_text, ids)
    await classify(image, dets, client)

    [m] = [r.getMessage() for r in _warnings(caplog)]
    assert re.search(r"\bretry\b", m, re.I), m
    assert re.search(r"\b2\b", m), f"2 holds sent, not in {m!r}"
    assert not re.search(rf"\b{len(sheet)}\b", m), f"the whole sheet's count in {m!r}"


# --- slice 2 orientation: facing and the wall angle in classify ----------------------
# Spec, "Contracts (for the Tester): slice 2, orientation" (2026-12-01):
# classify(image, detections, client, budget_s=None, angles_deg=None). angles_deg
# is in detection order (as scale["angles_deg"]), each a number or None. When at
# least one id in a request has a finite angle, its user text has the line
# "Wall angle at each hold (degrees from vertical, + overhang, - slab): <id>: <angle>, ..."
# for those ids only, each rounded to a signed whole number (+25, -5, +0).

ANGLE_PREFIX = "Wall angle at each hold (degrees from vertical, + overhang, - slab):"


def _angle_map(call):
    """{id: "<signed angle>"} from the request's wall-angle line, or None when
    it has none. Checks the line's format strictly."""
    lines = [
        line[line.index(ANGLE_PREFIX):]
        for s in _strings_outside_images(call.get("messages"))
        for line in s.splitlines()
        if ANGLE_PREFIX in line
    ]
    if not lines:
        return None
    assert len(lines) == 1, f"more than one wall-angle line: {lines}"
    rest = lines[0][len(ANGLE_PREFIX):].strip()
    out = {}
    for part in rest.split(", "):
        m = re.fullmatch(r"(\d+): ([+-]\d+)", part)
        assert m, f"{part!r} in {lines[0]!r} isn't '<id>: <signed angle>'"
        id_ = int(m.group(1))
        assert id_ not in out, f"id {id_} twice in {lines[0]!r}"
        out[id_] = m.group(2)
    return out


def _signed(a):
    return f"{int(round(a)):+d}"


def _expected_angle_map(dets, angles, asked):
    by_id = {d["id"]: a for d, a in zip(dets, angles)}
    return {
        i: _signed(by_id[i]) for i in asked
        if isinstance(by_id[i], (int, float)) and math.isfinite(by_id[i])
    }


def _asked(call, ids):
    return _numbers_in_user_text(call) & set(ids)


@pytest.mark.anyio
async def test_classify_sends_each_holds_wall_angle_in_detection_order():
    # Ids aren't positions, and a BOLT sits among them, so the angles must be
    # matched to holds by their place in the detection list.
    ids = _distinct_ids(7, seed=21)
    dets = _grid(7, classes=("HOLD", "VOLUME", "HOLD", "BOLT"), id_order=ids)
    angles = [25.3, -5.2, None, 12.0, 0.4, float("nan"), -30.7]
    image = _photo((2000, 1500))
    if len(build_sheets(image, dets)) != 1:
        pytest.skip("6 holds no longer fit on one sheet")
    client = _ok_client(dets)

    result = await classify(image, dets, client, angles_deg=angles)

    [call] = client.messages.calls
    # ids[3] is the BOLT (12.0): not classified, so not listed; ids[2] (None)
    # and ids[5] (NaN) have no finite angle.
    assert _angle_map(call) == {ids[0]: "+25", ids[1]: "-5", ids[4]: "+0", ids[6]: "-31"}
    assert _asked(call, ids) == set(_classified_ids(dets)), "the ids are still listed as before"
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
@pytest.mark.parametrize("angle, text", [
    (25.3, "+25"), (24.6, "+25"), (-5.2, "-5"), (-4.6, "-5"), (0.0, "+0"), (0.4, "+0"),
    (-0.4, "+0"), (7, "+7"), (-12, "-12"), (89.9, "+90"),
])
async def test_classify_wall_angle_is_a_signed_whole_number(angle, text):
    ids = _distinct_ids(2, seed=22)
    dets = _grid(2, id_order=ids)
    client = _ok_client(dets)

    await classify(_photo((2000, 1500)), dets, client, angles_deg=[angle, None])

    [call] = client.messages.calls
    assert _angle_map(call) == {ids[0]: text}


@pytest.mark.anyio
async def test_classify_each_request_lists_only_its_own_holds_angles():
    image, dets, ids, sheets = _retry_setup()
    angles = [((k * 7) % 120) - 60 + 0.3 for k in range(len(dets))]
    client = _ok_client(dets)

    await classify(image, dets, client, angles_deg=angles)

    calls = client.messages.calls
    assert len(calls) == len(sheets)
    for call in calls:
        asked = _asked(call, ids)
        assert _angle_map(call) == _expected_angle_map(dets, angles, asked)
    assert sorted(sorted(_asked(c, ids)) for c in calls) == sorted(sorted(s) for s in sheets)


@pytest.mark.anyio
async def test_classify_request_with_no_finite_angle_for_its_holds_has_no_angle_line():
    # Only one sheet's holds have angles: only its request gets the line.
    image, dets, ids, sheets = _retry_setup()
    target_sheet = _sheet_of(sheets, ids[37])
    angles = [12.2 if d["id"] in target_sheet else None for d in dets]
    client = _ok_client(dets)

    await classify(image, dets, client, angles_deg=angles)

    with_line = [c for c in client.messages.calls if _angle_map(c) is not None]
    assert len(with_line) == 1
    assert _asked(with_line[0], ids) == target_sheet
    assert _angle_map(with_line[0]) == {i: "+12" for i in target_sheet}


@pytest.mark.anyio
async def test_classify_retry_request_lists_only_the_retried_holds_angles():
    image, dets, ids, sheets = _retry_setup()
    target = ids[37]
    angles = [-8.3 for _ in dets]
    first = _leave_out(dets, leave_out={target})

    def plan(attempt, sheet_ids, asked):
        return first if attempt == 1 and target in sheet_ids else None

    client = SheetClient(plan, json.dumps(_answer_all(dets)), ids)

    result = await classify(image, dets, client, angles_deg=angles)

    [retry] = client.retry_calls
    assert _asked(retry, ids) == {target}
    assert _angle_map(retry) == {target: "-8"}
    assert result["types"] == _expected_types(dets)


_N_NO_ANGLE = 6  # _grid(6, classes=("HOLD", "VOLUME", "BOLT")): 4 classified


@pytest.mark.anyio
@pytest.mark.parametrize("angles", [
    pytest.param(None, id="None"),
    pytest.param([None] * _N_NO_ANGLE, id="all-None"),
    pytest.param([float("nan"), float("inf"), float("-inf"), None, float("nan"), None], id="none-finite"),
    pytest.param([10.0] * (_N_NO_ANGLE - 1), id="one-short"),
    pytest.param([10.0] * (_N_NO_ANGLE + 1), id="one-long"),
    pytest.param([10.0] * 4, id="classified-count-not-detection-count"),
    pytest.param([], id="empty"),
])
async def test_classify_without_usable_angles_sends_no_angle_line_and_is_not_an_error(angles):
    dets = _grid(_N_NO_ANGLE, classes=("HOLD", "VOLUME", "BOLT"))
    client = _ok_client(dets)

    result = await classify(_photo((2000, 1500)), dets, client, angles_deg=angles)

    assert client.messages.calls
    for call in client.messages.calls:
        assert _angle_map(call) is None
        assert not any(ANGLE_PREFIX in s for s in _strings(call))
    assert result["status"] == "done"
    assert result["types"] == _expected_types(dets)


@pytest.mark.anyio
async def test_classify_without_angles_deg_sends_no_angle_line():
    dets = _grid(_N_NO_ANGLE, classes=("HOLD", "VOLUME", "BOLT"))
    client = _ok_client(dets)

    await classify(_photo((2000, 1500)), dets, client)

    assert all(_angle_map(c) is None for c in client.messages.calls)


@pytest.mark.anyio
async def test_classify_types_entries_have_exactly_the_spec_keys():
    dets = _grid(12, classes=("HOLD", "VOLUME"))
    client = _ok_client(dets)

    result = await classify(_photo(), dets, client, angles_deg=[5.0] * 12)

    assert result["types"]
    for t in result["types"]:
        assert set(t) == {"id", "type", "type2", "confidence", "facing", "source"}
        assert t["facing"] == _expected_facing(t["id"])  # slice 4a: rules by type


@pytest.mark.anyio
@pytest.mark.parametrize("bad_facing", ["sideways", "", None, "missing"])
async def test_classify_bad_or_missing_facing_keeps_the_type_and_is_not_retried(bad_facing):
    image, dets, ids, sheets = _retry_setup()
    bad = set(sorted(_sheet_of(sheets, ids[37]))[:3])
    answer = _answer_all(dets)
    for h in answer["holds"]:
        if h["id"] in bad:
            if bad_facing == "missing":
                del h["facing"]
            else:
                h["facing"] = bad_facing
    client = SheetClient(lambda attempt, sheet_ids, asked: None, json.dumps(answer), ids)

    result = await classify(image, dets, client)

    assert len(client.messages.calls) == len(sheets), "a bad facing isn't retried"
    assert client.retry_calls == []
    assert result["retried_sheets"] == 0 and result["failed_sheets"] == 0
    expected = _expected_types(dets)
    for t in expected:
        if t["id"] in bad and t["type"] != "volume":  # a volume's facing is "none" regardless
            t["facing"] = None
    assert result["types"] == expected
