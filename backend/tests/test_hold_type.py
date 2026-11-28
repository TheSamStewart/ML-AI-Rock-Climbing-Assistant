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

SPEC_TYPES = ["jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume", "other"]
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
    for a call that never answers. Tracks how many calls are in flight."""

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
            await asyncio.sleep(self.delay)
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


def _type_for(id_, with_unsure=True):
    # Deterministic answer per id: cycles through the ten types, with every
    # 11th id "unsure" (so it must come back as None) unless with_unsure=False.
    return "unsure" if with_unsure and id_ % 11 == 10 else SPEC_TYPES[id_ % 10]


def _answer_all(dets, with_unsure=True):
    # The fake model answers for every classified id in every call;
    # parse_answer must ignore ids that aren't in that call's sheet.
    return {
        "holds": [
            {"id": i, "type": _type_for(i, with_unsure), "type2": "none", "confidence": 0.8}
            for i in _classified_ids(dets)
        ]
    }


def _expected_types(dets, with_unsure=True):
    out = []
    for i in _classified_ids(dets):
        t = _type_for(i, with_unsure)
        out.append({"id": i, "type": None if t == "unsure" else t, "type2": None, "confidence": 0.8, "source": "vlm"})
    return out


def _ok_client(dets, delay=0.0):
    text = json.dumps(_answer_all(dets))
    return FakeAsyncClient(lambda n, kw: _text_response(text, input_tokens=1000 + n, output_tokens=100 + n), delay)


class _EveryCall:
    def __contains__(self, n):
        return True


EVERY_CALL = _EveryCall()


def _client_failing_calls(dets, failing_calls, failure):
    # Calls whose number is in failing_calls get `failure`: an exception, a bad
    # response, HANG, or a function building a bad response from a good answer.
    # The rest answer for every hold, none unsure.
    good = json.dumps(_answer_all(dets, with_unsure=False))

    def respond(n, kw):
        if n not in failing_calls:
            return _text_response(good)
        return failure(good) if callable(failure) else failure

    return FakeAsyncClient(respond)


def _usage_none(good_text):
    response = _text_response(good_text)
    response.usage = None
    return response


def _content_none(good_text):
    response = _text_response(good_text)
    response.content = None
    return response


def _assert_failed_sheets_are_unsure(result, image, dets, n_failed):
    # The "?" holds are exactly the holds of n_failed whole sheets; every other
    # hold keeps its type. Answers here have no "unsure", so None = failed.
    sheets = [frozenset(_field(s, "ids")) for s in build_sheets(image, dets)]
    expected = {t["id"]: t for t in _expected_types(dets, with_unsure=False)}
    unsure = {t["id"] for t in result["types"] if t["type"] is None}
    failed = [s for s in sheets if s <= unsure]
    assert len(failed) == n_failed, f"expected {n_failed} whole sheet(s) of '?', got {len(failed)}"
    assert set().union(*failed) == unsure, "only the failed sheets' holds are '?'"
    assert [t["id"] for t in result["types"]] == _classified_ids(dets)
    for t in result["types"]:
        if t["id"] in unsure:
            assert t == {"id": t["id"], "type": None, "type2": None, "confidence": None, "source": "vlm"}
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


# --- constants -----------------------------------------------------------------


def test_hold_types_are_the_ten_types_in_spec_order():
    assert list(HOLD_TYPES) == SPEC_TYPES


def test_model_is_haiku():
    assert MODEL == "claude-haiku-5-5"


def test_hold_type_error_is_an_exception():
    assert issubclass(HoldTypeError, Exception)


def test_request_and_limit_constants():
    assert hold_type.MAX_TOKENS_PER_HOLD == 60
    assert hold_type.MAX_TOKENS_BASE == 200
    assert hold_type.SHEET_TIMEOUT_S == 20
    assert hold_type.MAX_CONCURRENT_CALLS == 8
    assert hold_type.MIN_CALL_SECONDS == 5


def test_get_async_client_returns_one_cached_client_with_one_retry(monkeypatch):
    monkeypatch.setattr(hold_type, "_async_client", None)
    # Patch the class wherever hold_type looks it up.
    target = "wall_analysis.hold_type.AsyncAnthropic" if hasattr(hold_type, "AsyncAnthropic") else "anthropic.AsyncAnthropic"

    with patch(target) as cls:
        first = hold_type.get_async_client()
        second = hold_type.get_async_client()

    cls.assert_called_once_with(max_retries=1)
    assert first is second is cls.return_value


# --- wall_analysis/hold_type_defs.py (spec, 2026-11-28) -------------------------

HEAVY_MODULES = ["PIL", "anthropic", "cv2", "ultralytics", "torch"]

_DEFS_PROBE = r"""
import json, sys
import wall_analysis.hold_type_defs as defs
print("DEFS_PROBE " + json.dumps({
    "loaded": {m: m in sys.modules for m in json.loads(sys.argv[1])},
    "names": [n for n in ("HOLD_TYPES", "HOLD_TYPE_DEFINITIONS", "MACRO_VS_VOLUME") if hasattr(defs, n)],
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
    assert probe["names"] == ["HOLD_TYPES", "HOLD_TYPE_DEFINITIONS", "MACRO_VS_VOLUME"]


def test_hold_type_reexports_the_same_objects_as_hold_type_defs():
    from wall_analysis import hold_type_defs

    assert hold_type.HOLD_TYPES is hold_type_defs.HOLD_TYPES
    assert hold_type.HOLD_TYPE_DEFINITIONS is hold_type_defs.HOLD_TYPE_DEFINITIONS
    assert hold_type.MACRO_VS_VOLUME is hold_type_defs.MACRO_VS_VOLUME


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

IDS = [3, 5, 8]
ALL_NONE = {"type": None, "type2": None, "confidence": None}


def _hold(id_, type_="jug", type2="none", confidence=0.9):
    return {"id": id_, "type": type_, "type2": type2, "confidence": confidence}


def test_parse_answer_valid_answer():
    answer = {"holds": [_hold(3, "jug", "none", 0.9), _hold(5, "sloper", "pinch", 0.6), _hold(8, "crimp", "none", 0.75)]}

    assert parse_answer(answer, IDS) == {
        3: {"type": "jug", "type2": None, "confidence": 0.9},
        5: {"type": "sloper", "type2": "pinch", "confidence": 0.6},
        8: {"type": "crimp", "type2": None, "confidence": 0.75},
    }


@pytest.mark.parametrize("type_", SPEC_TYPES)
def test_parse_answer_accepts_every_type(type_):
    result = parse_answer({"holds": [_hold(3, type_, "none", 0.5)]}, [3])

    assert result[3]["type"] == type_


@pytest.mark.parametrize("bad_type", ["unsure", "banana", "", "edge", "foothold", None])
def test_parse_answer_type_not_in_list_becomes_none(bad_type):
    result = parse_answer({"holds": [_hold(3, bad_type, "none", 0.5)]}, [3])

    assert result[3]["type"] is None


@pytest.mark.parametrize("bad_type2", ["none", "unsure", "banana", "", None])
def test_parse_answer_type2_not_in_list_becomes_none(bad_type2):
    result = parse_answer({"holds": [_hold(3, "sloper", bad_type2, 0.5)]}, [3])

    assert result[3] == {"type": "sloper", "type2": None, "confidence": 0.5}


@pytest.mark.parametrize("type_", ["jug", "pinch", "volume"])
def test_parse_answer_type2_equal_to_type_becomes_none(type_):
    result = parse_answer({"holds": [_hold(3, type_, type_, 0.5)]}, [3])

    assert result[3] == {"type": type_, "type2": None, "confidence": 0.5}


@pytest.mark.parametrize(
    "type_, type2",
    [("unsure", "pinch"), ("banana", "jug"), (None, "sloper"), ("", "crimp"), ("unsure", "unsure"), ("unsure", "none")],
)
def test_parse_answer_any_type2_becomes_none_when_type_is_none(type_, type2):
    # Spec (2026-11-28): any type2 becomes None when type is None.
    result = parse_answer({"holds": [_hold(3, type_, type2, 0.4)]}, [3])

    assert result[3] == {"type": None, "type2": None, "confidence": 0.4}


def test_parse_answer_type2_without_a_type_key_becomes_none():
    result = parse_answer({"holds": [{"id": 3, "type2": "pinch", "confidence": 0.4}]}, [3])

    assert result[3] == {"type": None, "type2": None, "confidence": 0.4}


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
    result = parse_answer({"holds": [_hold(3, "jug", "none", raw)]}, [3])

    assert result[3] == {"type": "jug", "type2": None, "confidence": None}


def test_parse_answer_missing_ids_get_all_none():
    result = parse_answer({"holds": [_hold(5, "pinch", "none", 0.7)]}, IDS)

    assert result == {3: ALL_NONE, 5: {"type": "pinch", "type2": None, "confidence": 0.7}, 8: ALL_NONE}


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
    answer = {"holds": [_hold(3, "jug", "none", 0.9), _hold(3, "crimp", "pinch", 0.2), _hold(5, "macro", "none", 0.4), _hold(5, "volume", "none", 0.8)]}

    result = parse_answer(answer, [3, 5])

    assert result == {
        3: {"type": "jug", "type2": None, "confidence": 0.9},
        5: {"type": "macro", "type2": None, "confidence": 0.4},
    }


def test_parse_answer_hold_with_only_an_id_gets_all_none():
    result = parse_answer({"holds": [{"id": 3}]}, [3])

    assert result == {3: ALL_NONE}


def test_parse_answer_no_ids_gives_empty_dict():
    assert parse_answer({"holds": [_hold(3)]}, []) == {}


def test_parse_answer_one_entry_per_id_with_exactly_three_keys():
    result = parse_answer({"holds": [_hold(3), _hold(5, "pocket", "jib", 0.3)]}, IDS)

    assert list(sorted(result)) == sorted(IDS)
    assert all(set(v) == {"type", "type2", "confidence"} for v in result.values())


# --- classify ---------------------------------------------------------------------


@pytest.mark.anyio
async def test_classify_single_sheet_result_shape():
    dets = _grid(12, classes=("HOLD", "VOLUME"))
    client = _ok_client(dets)

    result = await classify(_photo(), dets, client)

    assert {"status", "types", "model", "usage", "cost_usd", "seconds"} <= set(result)
    assert result["status"] == "done"
    assert result["model"] == MODEL
    assert result["types"] == _expected_types(dets)
    assert result.get("failed_sheets", 0) == 0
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
        assert set(props["type"]["enum"]) == set(HOLD_TYPES) | {"unsure"}
        assert set(props["type2"]["enum"]) == set(HOLD_TYPES) | {"none"}
        assert any(hold_type.MACRO_VS_VOLUME in s for s in _strings(call)), "the macro vs volume rule is in the prompt"
        # max_tokens = MAX_TOKENS_PER_HOLD x holds on the sheet + MAX_TOKENS_BASE
        holds, rest = divmod(call["max_tokens"] - base, per_hold)
        assert rest == 0 and 1 <= holds <= MAX_CROPS_PER_SHEET, call["max_tokens"]
        holds_per_call.append(holds)
    assert sorted(holds_per_call) == sorted(len(_field(s, "ids")) for s in sheets)
    assert sum(c["max_tokens"] for c in calls) == per_hold * len(_classified_ids(dets)) + base * len(calls)


@pytest.mark.anyio
async def test_classify_max_tokens_for_a_single_sheet_of_5():
    image = _photo((2000, 1500))
    dets = _grid(5)
    if len(build_sheets(image, dets)) != 1:
        pytest.skip("5 holds no longer fit on one sheet")
    client = _ok_client(dets)

    await classify(image, dets, client)

    [call] = client.messages.calls
    assert call["max_tokens"] == 60 * 5 + 200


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
    assert result["cost_usd"] >= 0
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
    assert result.get("failed_sheets", 0) == 0


@pytest.mark.anyio
async def test_classify_unsure_hold_never_keeps_a_type2():
    dets = _grid(3)
    answer = {"holds": [
        {"id": 0, "type": "unsure", "type2": "pinch", "confidence": 0.3},
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8},
        {"id": 2, "type": "banana", "type2": "jug", "confidence": 0.5},
    ]}
    client = FakeAsyncClient(lambda n, kw: _text_response(json.dumps(answer)))

    result = await classify(_photo(), dets, client)

    assert result["types"] == [
        {"id": 0, "type": None, "type2": None, "confidence": 0.3, "source": "vlm"},
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8, "source": "vlm"},
        {"id": 2, "type": None, "type2": None, "confidence": 0.5, "source": "vlm"},
    ]


@pytest.mark.anyio
async def test_classify_unmentioned_hold_comes_back_unsure():
    dets = _grid(5)
    answer = {"holds": [{"id": 0, "type": "jug", "type2": "none", "confidence": 0.9}]}
    client = FakeAsyncClient(lambda n, kw: _text_response(json.dumps(answer)))

    result = await classify(_photo(), dets, client)

    assert result["types"][0] == {"id": 0, "type": "jug", "type2": None, "confidence": 0.9, "source": "vlm"}
    for t in result["types"][1:]:
        assert t == {"id": t["id"], "type": None, "type2": None, "confidence": None, "source": "vlm"}


# Partial failure (spec, 2026-11-28): a failing sheet makes its holds "?",
# the other sheets keep their types, the result counts "failed_sheets", and
# HoldTypeError is raised only when every sheet fails.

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


@pytest.mark.anyio
@pytest.mark.parametrize("failure", SHEET_FAILURES)
async def test_classify_one_failing_sheet_makes_only_its_holds_unsure(failure):
    image = _photo((2000, 1500))
    dets = _grid(250)
    client = _client_failing_calls(dets, {2}, failure)

    result = await classify(image, dets, client)

    assert len(client.messages.calls) >= 3
    assert result["status"] == "done"
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_unsure(result, image, dets, 1)
    json.dumps(result)


@pytest.mark.anyio
async def test_classify_two_failing_sheets_are_counted():
    image = _photo((2000, 1500))
    dets = _grid(250)
    client = _client_failing_calls(dets, {1, 3}, _text_response("", stop_reason="refusal"))

    result = await classify(image, dets, client)

    assert result["status"] == "done"
    assert result["failed_sheets"] == 2
    _assert_failed_sheets_are_unsure(result, image, dets, 2)


@pytest.mark.anyio
@pytest.mark.parametrize("failure", SHEET_FAILURES)
async def test_classify_every_sheet_failing_raises_hold_type_error(failure):
    dets = _grid(250)
    client = _client_failing_calls(dets, EVERY_CALL, failure)

    with pytest.raises(HoldTypeError):
        await classify(_photo((2000, 1500)), dets, client)
    assert len(client.messages.calls) >= 3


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
        KeyError("boom"),
        _usage_none,
        _content_none,
    ],
    ids=["connection", "500", "429", "401", "400", "no-credentials", "refusal-empty", "refusal-text",
         "max_tokens", "invalid-json", "empty-text", "no-content", "KeyError", "usage-None", "content-None"],
)
async def test_classify_small_photo_whose_sheets_all_fail_raises_hold_type_error(failure):
    dets = _grid(10)
    client = _client_failing_calls(dets, EVERY_CALL, failure)

    with pytest.raises(HoldTypeError):
        await classify(_photo(), dets, client)


# --- classify: limits ---------------------------------------------------------------


def _tight_limits(monkeypatch, sheet_s, min_call_s=0.05, request_s=None, slots=None):
    # Small time limits, kept in the spec's order: MIN_CALL < REQUEST <= SHEET.
    monkeypatch.setattr(hold_type, "SHEET_TIMEOUT_S", sheet_s)
    monkeypatch.setattr(hold_type, "MIN_CALL_SECONDS", min_call_s)
    monkeypatch.setattr(hold_type, "REQUEST_TIMEOUT_S", sheet_s if request_s is None else request_s)
    if slots is not None:
        monkeypatch.setattr(hold_type, "MAX_CONCURRENT_CALLS", slots)


@pytest.mark.anyio
async def test_classify_sheet_that_never_answers_fails_at_the_time_limit(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=0.3)
    image = _photo((2000, 1500))
    dets = _grid(250)
    client = _client_failing_calls(dets, {2}, HANG)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=10)

    assert result["status"] == "done"
    assert result["failed_sheets"] == 1
    _assert_failed_sheets_are_unsure(result, image, dets, 1)


@pytest.mark.anyio
async def test_classify_photo_whose_only_sheet_never_answers_raises(monkeypatch):
    _tight_limits(monkeypatch, sheet_s=0.3)
    client = FakeAsyncClient(lambda n, kw: HANG)

    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(_photo((2000, 1500)), _grid(5), client), timeout=10)


@pytest.mark.anyio
async def test_classify_time_limit_includes_waiting_for_a_call_slot(monkeypatch):
    # One call slot and every call hangs. If waiting for the slot didn't count
    # towards SHEET_TIMEOUT_S, the sheets would time out one after another.
    timeout = 0.3
    _tight_limits(monkeypatch, sheet_s=timeout, slots=1)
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

    one_after_another = build_s + n * timeout
    together = build_s + timeout
    assert elapsed < (one_after_another + together) / 2, f"{elapsed:.2f}s for {n} sheets"
    assert client.messages.max_in_flight <= 1


@pytest.mark.anyio
async def test_classify_sheet_with_too_little_time_left_is_not_sent(monkeypatch):
    # One slot, the first call hangs. The other sheets get the slot only when
    # the first times out at 0.5 s, with less than MIN_CALL_SECONDS (0.3) left,
    # so they're never sent. Every sheet fails.
    _tight_limits(monkeypatch, sheet_s=0.5, min_call_s=0.3, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    assert len(build_sheets(image, dets)) >= 3
    client = FakeAsyncClient(lambda n, kw: HANG)

    with pytest.raises(HoldTypeError):
        await asyncio.wait_for(classify(image, dets, client), timeout=10)

    assert len(client.messages.calls) == 1


@pytest.mark.anyio
async def test_classify_unsent_sheets_get_unsure_and_the_sent_one_keeps_its_types(monkeypatch):
    # One slot; the first call answers after 0.25 s. By then the other sheets
    # have 0.25 s left (< MIN_CALL_SECONDS 0.3), so they're not sent: "?".
    _tight_limits(monkeypatch, sheet_s=0.5, min_call_s=0.3, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    assert n >= 3
    good = json.dumps(_answer_all(dets, with_unsure=False))
    client = FakeAsyncClient(lambda k, kw: _text_response(good), delay=0.25)

    result = await asyncio.wait_for(classify(image, dets, client), timeout=10)

    assert len(client.messages.calls) == 1
    assert result["status"] == "done"
    assert result["failed_sheets"] == n - 1
    _assert_failed_sheets_are_unsure(result, image, dets, n - 1)


@pytest.mark.anyio
async def test_classify_request_timeout_is_the_smaller_of_request_timeout_and_time_left(monkeypatch):
    # One slot, each call takes 0.3 s: call k starts about 0.3 x (k-1) s in, so
    # its time left (and its timeout) shrinks below REQUEST_TIMEOUT_S (0.8).
    sheet_s, request_s = 1.0, 0.8
    _tight_limits(monkeypatch, sheet_s=sheet_s, min_call_s=0.1, request_s=request_s, slots=1)
    image = _photo((2000, 1500))
    dets = _grid(250)
    good = json.dumps(_answer_all(dets, with_unsure=False))
    client = FakeAsyncClient(lambda k, kw: _text_response(good), delay=0.3)

    await asyncio.wait_for(classify(image, dets, client), timeout=10)

    calls, times = client.messages.calls, client.messages.call_times
    assert len(calls) >= 2
    first = times[0]  # each sheet's clock started no later than the first call
    for call, t in zip(calls, times):
        timeout = _timeout_seconds(call.get("timeout"))
        assert 0 < timeout <= request_s + 1e-6, timeout
        time_left_at_most = first + sheet_s - t
        assert timeout <= time_left_at_most + 0.05, (timeout, time_left_at_most)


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
    # Unpatched: at most MAX_CONCURRENT_CALLS (8) across three photos at once.
    image = _photo((2000, 1500))
    dets = _grid(250)
    n = len(build_sheets(image, dets))
    client = _ok_client(dets, delay=0.05)

    results = await asyncio.gather(*(classify(image, dets, client) for _ in range(3)))

    assert len(client.messages.calls) == 3 * n
    assert min(8, n) <= client.messages.max_in_flight <= hold_type.MAX_CONCURRENT_CALLS == 8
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
