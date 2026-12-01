"""#43 slice 1: hold types in api/main.py.

/detect (pending key + background job), run_hold_type_job, GET /hold-types and
the types /analysis attaches to the picked holds. Written from the spec's
"Contracts (for the Tester): slice 1".

conftest.py turns HOLD_TYPES_ENABLED off for every test; the `enabled`
fixture here turns it on. No real Claude calls: run_hold_type_job,
hold_type.classify or hold_type.get_async_client are patched.
"""
import asyncio
import io
import json
import logging
import os
import re
from contextlib import ExitStack
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlencode

import fakeredis
import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from redis.exceptions import RedisError
from unittest.mock import AsyncMock, patch

from api import main as api_main
from api.main import DETECTIONS_TTL_SECONDS, app
from wall_analysis import detection
from wall_analysis import hold_type

pytestmark = pytest.mark.anyio

# Read at collection time, before conftest's autouse fixture patches it off.
ENABLED_AT_IMPORT = getattr(api_main, "HOLD_TYPES_ENABLED", "<missing>")

SPEC_TYPES = ["jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume", "other"]
BACKEND_DIR = Path(__file__).resolve().parents[1]


# --- fixtures and helpers --------------------------------------------------------


@pytest.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.fixture
def enabled():
    with patch("api.main.HOLD_TYPES_ENABLED", True):
        yield


@pytest.fixture
def mock_job():
    with patch("api.main.run_hold_type_job", new_callable=AsyncMock) as job:
        yield job


@pytest.fixture
def no_bolts():
    # The real bolt detector isn't under test here.
    with patch("api.main.bolts.detect_bolt_holes", return_value=[]) as mock_detect:
        yield mock_detect


@pytest.fixture
def broken_redis():
    # Every command raises redis.exceptions.ConnectionError (a RedisError).
    server = fakeredis.FakeServer()
    server.connected = False
    broken = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    with patch("api.main.redis_client", broken):
        yield broken


FAKE_CLIENT = SimpleNamespace(name="fake async anthropic client")


@pytest.fixture
def fake_client():
    with patch("wall_analysis.hold_type.get_async_client", return_value=FAKE_CLIENT) as get_client:
        yield get_client


def _jpeg(size=(64, 48)):
    buf = io.BytesIO()
    Image.new("RGB", size, color=(120, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _jpeg_with_orientation(size, orientation):
    image = Image.new("RGB", size, color=(0, 0, 255))
    image.paste((255, 0, 0), (0, 0, size[0] // 3, size[1]))
    exif = Image.Exif()
    exif[0x0112] = orientation
    buf = io.BytesIO()
    image.save(buf, format="JPEG", exif=exif.tobytes(), quality=95)
    return buf.getvalue()


async def _post_detect(client, contents):
    return await client.post("/detect", files={"photo": ("wall.jpg", contents, "image/jpeg")})


async def _post_analysis(client, key, detection_id, selected):
    return await client.post(
        "/analysis",
        headers={"Idempotency-Key": key},
        data={"detection_id": detection_id, "selected_hold_ids": json.dumps(selected)},
    )


def _job_args(job):
    # run_hold_type_job(detection_id, image, detections), positional or keyword.
    args, kwargs = job.call_args
    names = ["detection_id", "image", "detections"]
    values = dict(zip(names, args))
    values.update({k: v for k, v in kwargs.items() if k in names})
    return values["detection_id"], values["image"], values["detections"]


def _done(types):
    return {
        "status": "done",
        "types": types,
        "model": "claude-haiku-5-5",
        "usage": {"input_tokens": 1500, "output_tokens": 120},
        "cost_usd": 0.0021,
        "seconds": 2.4,
    }


# Detection order (conftest sample_detections: ids 0-3, id 2 is the VOLUME).
SAMPLE_TYPES = [
    {"id": 0, "type": "jug", "type2": None, "confidence": 0.92, "source": "vlm"},
    {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.81, "source": "vlm"},
    {"id": 2, "type": "volume", "type2": None, "confidence": 0.7, "source": "vlm"},
    {"id": 3, "type": None, "type2": "pinch", "confidence": 0.3, "source": "vlm"},
]


async def _wait_until_not_pending(redis, key, timeout=5.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        raw = await redis.get(key)
        if raw is not None and json.loads(raw).get("status") != "pending":
            return json.loads(raw)
        await asyncio.sleep(0.01)
    raise AssertionError(f"{key} still pending (or missing) after {timeout}s")


async def _let_background_tasks_run():
    for _ in range(5):
        await asyncio.sleep(0)


def _assert_unix_seconds_between(value, before, after):
    # "unix seconds": int or float; allow a second either side for int rounding.
    assert isinstance(value, (int, float)) and not isinstance(value, bool), value
    assert before - 1 <= value <= after + 1, (before, value, after)


# --- HOLD_TYPES_ENABLED --------------------------------------------------------------


def test_hold_types_enabled_is_a_bool_that_defaults_on():
    if "HOLD_TYPES_ENABLED" in os.environ:
        pytest.skip("HOLD_TYPES_ENABLED is set in this environment")

    assert ENABLED_AT_IMPORT is True


OFF_VALUES = ["0", "false", "no", "off", ""]
ON_VALUES = ["1", "true", "yes", "on", "enabled", "2"]

# Run in a child process: imports api.main with HOLD_TYPES_ENABLED unset, then
# reloads it once per value. Reloading inside this test process would replace
# api.main's app, clients and Celery task under every other test.
_ENV_PROBE = r"""
import importlib, json, os, sys
os.environ.pop("HOLD_TYPES_ENABLED", None)
import api.main as m
results = {"<unset>": m.HOLD_TYPES_ENABLED}
for value in json.loads(sys.argv[1]):
    os.environ["HOLD_TYPES_ENABLED"] = value
    m = importlib.reload(m)
    results[value] = m.HOLD_TYPES_ENABLED
print("HOLD_TYPES_PROBE " + json.dumps(results))
"""


def test_hold_types_enabled_env_values():
    # Spec (2026-11-28): read at import, default on; 0, false, no, off or
    # empty turn it off; anything else is on.
    env = {k: v for k, v in os.environ.items() if k != "HOLD_TYPES_ENABLED"}
    proc = subprocess.run(
        [sys.executable, "-c", _ENV_PROBE, json.dumps(OFF_VALUES + ON_VALUES)],
        cwd=BACKEND_DIR, env=env, capture_output=True, text=True, timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    [line] = [ln for ln in proc.stdout.splitlines() if ln.startswith("HOLD_TYPES_PROBE ")]
    results = json.loads(line[len("HOLD_TYPES_PROBE "):])

    assert results["<unset>"] is True
    assert {v: results[v] for v in OFF_VALUES} == {v: False for v in OFF_VALUES}
    assert {v: results[v] for v in ON_VALUES} == {v: True for v in ON_VALUES}


# --- POST /detect, enabled ---------------------------------------------------------


async def test_detect_enabled_writes_pending_with_started_at_and_the_detections_ttl(
    client, enabled, mock_job, jpeg_bytes, mock_run_detection, mock_redis_client
):
    before = time.time()
    response = await _post_detect(client, jpeg_bytes)
    after = time.time()

    assert response.status_code == 200
    detection_id = response.json()["detection_id"]
    key = f"hold_types:{detection_id}"
    stored = json.loads(await mock_redis_client.get(key))
    assert set(stored) == {"status", "started_at"}
    assert stored["status"] == "pending"
    _assert_unix_seconds_between(stored["started_at"], before, after)
    assert 0 < await mock_redis_client.ttl(key) <= DETECTIONS_TTL_SECONDS


async def test_detect_enabled_queues_pending_in_the_same_transaction(client, enabled, mock_job, jpeg_bytes, mock_run_detection, mock_redis_client):
    pipeline_class = type(mock_redis_client.pipeline(transaction=True))
    original = pipeline_class.execute_command
    queued = []

    def recording(self, *args, **kwargs):
        queued.append(args)
        return original(self, *args, **kwargs)

    with patch.object(mock_redis_client, "pipeline", wraps=mock_redis_client.pipeline) as spy_pipeline, \
            patch.object(pipeline_class, "execute_command", recording):
        response = await _post_detect(client, jpeg_bytes)

    assert response.status_code == 200
    detection_id = response.json()["detection_id"]
    spy_pipeline.assert_called_once()
    in_pipeline = {str(a) for args in queued for a in args}
    assert {f"detections:{detection_id}", f"scale:{detection_id}", f"hold_types:{detection_id}"} <= in_pipeline


async def test_detect_enabled_starts_the_job_with_id_image_and_detections(client, enabled, mock_job, mock_run_detection, no_bolts, sample_detections):
    response = await _post_detect(client, _jpeg((300, 100)))
    await _let_background_tasks_run()

    assert response.status_code == 200
    mock_job.assert_called_once()
    mock_job.assert_awaited_once()  # actually scheduled, not just called
    detection_id, image, dets = _job_args(mock_job)
    assert detection_id == response.json()["detection_id"]
    assert isinstance(image, Image.Image)
    assert image.size == (300, 100)  # full resolution
    assert dets == sample_detections


async def test_detect_enabled_job_gets_the_upright_photo(client, enabled, mock_job, mock_run_detection, no_bolts):
    # Stored 300x100 with EXIF Orientation 6: displayed (and seen by YOLO) as 100x300.
    response = await _post_detect(client, _jpeg_with_orientation((300, 100), 6))
    await _let_background_tasks_run()

    assert response.status_code == 200
    _, image, _ = _job_args(mock_job)
    yolo_args, yolo_kwargs = mock_run_detection.call_args
    yolo_image = yolo_args[0] if yolo_args else next(iter(yolo_kwargs.values()))
    assert image.size == (100, 300) == yolo_image.size


async def test_detect_returns_without_waiting_for_the_job(client, enabled, jpeg_bytes, mock_run_detection, mock_redis_client):
    release = asyncio.Event()
    finished = []

    async def slow_job(*args, **kwargs):
        await release.wait()
        finished.append(True)

    with patch("api.main.run_hold_type_job", new=AsyncMock(side_effect=slow_job)) as job:
        response = await asyncio.wait_for(_post_detect(client, jpeg_bytes), timeout=5)
        await _let_background_tasks_run()

        assert response.status_code == 200
        job.assert_called_once()
        assert finished == []  # still running in the background
        detection_id = response.json()["detection_id"]
        assert json.loads(await mock_redis_client.get(f"hold_types:{detection_id}"))["status"] == "pending"

        release.set()
        await _let_background_tasks_run()
    assert finished == [True]


async def test_detect_response_body_is_the_same_with_hold_types_on_or_off(client, jpeg_bytes, mock_run_detection, sample_detections):
    off = await _post_detect(client, jpeg_bytes)
    with patch("api.main.HOLD_TYPES_ENABLED", True), patch("api.main.run_hold_type_job", new_callable=AsyncMock):
        on = await _post_detect(client, jpeg_bytes)
        await _let_background_tasks_run()

    assert off.status_code == on.status_code == 200
    off_body, on_body = off.json(), on.json()
    assert set(on_body) == set(off_body)
    off_body.pop("detection_id")
    on_body.pop("detection_id")
    assert on_body == off_body
    assert on_body["detections"] == sample_detections


async def test_detect_enabled_cache_write_failure_is_still_503_and_starts_no_job(
    client, enabled, mock_job, jpeg_bytes, mock_run_detection, mock_redis_client
):
    pipeline_class = type(mock_redis_client.pipeline(transaction=True))
    with patch.object(pipeline_class, "execute", side_effect=RedisError("down")):
        response = await _post_detect(client, jpeg_bytes)
    await _let_background_tasks_run()

    assert response.status_code == 503
    assert response.json() == {"detail": "Couldn't save detection results - try again."}
    assert await mock_redis_client.keys("hold_types:*") == []
    mock_job.assert_not_called()  # spec (2026-11-28): no job when the cache write fails


async def test_detect_enabled_unreadable_image_is_still_422_with_no_job(client, enabled, mock_job, mock_run_detection, mock_redis_client):
    response = await _post_detect(client, b"definitely not an image")

    assert response.status_code == 422
    assert response.json() == {"detail": "Uploaded file isn't a readable image."}
    mock_job.assert_not_called()
    assert await mock_redis_client.keys("hold_types:*") == []


async def test_detect_enabled_inference_failure_is_still_500_with_no_job(client, enabled, mock_job, jpeg_bytes, mock_redis_client):
    with patch("api.main.detection.run_detection", side_effect=RuntimeError("CUDA on fire")):
        response = await _post_detect(client, jpeg_bytes)

    assert response.status_code == 500
    assert response.json() == {"detail": "Hold detection failed - try again."}
    mock_job.assert_not_called()
    assert await mock_redis_client.keys("hold_types:*") == []


# --- POST /detect, disabled ----------------------------------------------------------


async def test_detect_disabled_writes_no_key_and_starts_no_job(client, mock_job, jpeg_bytes, mock_run_detection, mock_redis_client):
    with patch("wall_analysis.hold_type.classify", new_callable=AsyncMock) as classify:
        response = await _post_detect(client, jpeg_bytes)
        await _let_background_tasks_run()

    assert response.status_code == 200
    assert await mock_redis_client.keys("hold_types:*") == []
    mock_job.assert_not_called()
    classify.assert_not_called()


# --- run_hold_type_job -------------------------------------------------------------


# A TTL /detect would never write, so a test can tell "kept the pending key's
# TTL" (keepttl) from "set a fresh one".
SEEDED_TTL = 1234


async def _seed_pending(redis, detection_id, ttl=SEEDED_TTL):
    value = {"status": "pending", "started_at": time.time()}
    await redis.set(f"hold_types:{detection_id}", json.dumps(value), ex=ttl)


async def _assert_kept_seeded_ttl(redis, key):
    ttl = await redis.ttl(key)
    assert SEEDED_TTL - 30 < ttl <= SEEDED_TTL, f"TTL {ttl}: the final write should keep the pending key's TTL"


async def test_job_writes_classify_result_and_keeps_the_pending_ttl(mock_redis_client, fake_client, sample_detections):
    detection_id = "ab" * 16
    image = Image.new("RGB", (640, 480))
    result = _done(SAMPLE_TYPES)
    await _seed_pending(mock_redis_client, detection_id)

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=result)) as classify:
        returned = await api_main.run_hold_type_job(detection_id, image, sample_detections)

    assert returned is None
    classify.assert_awaited_once()
    args, kwargs = classify.call_args
    passed = list(args) + [kwargs[k] for k in ("image", "detections", "client") if k in kwargs]
    assert passed[0] is image
    assert passed[1] == sample_detections
    assert passed[2] is FAKE_CLIENT
    key = f"hold_types:{detection_id}"
    assert json.loads(await mock_redis_client.get(key)) == result
    await _assert_kept_seeded_ttl(mock_redis_client, key)


# --- the job's overall budget (spec, "Overall budget", human 2026-11-29) ------------


def test_job_budget_is_one_second_under_the_analysis_wait():
    assert api_main.HOLD_TYPES_JOB_BUDGET_SECONDS == api_main.HOLD_TYPES_MAX_WAIT_SECONDS - 1 == 17


def _budget_passed(classify_mock):
    # budget_s=..., by keyword or as the fourth positional argument.
    args, kwargs = classify_mock.call_args
    if "budget_s" in kwargs:
        return kwargs["budget_s"]
    assert len(args) >= 4, f"classify wasn't given a budget: {classify_mock.call_args}"
    return args[3]


async def test_job_passes_the_job_budget_to_classify(mock_redis_client, fake_client, sample_detections):
    detection_id = "b1" * 16
    await _seed_pending(mock_redis_client, detection_id)

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done(SAMPLE_TYPES))) as classify:
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    classify.assert_awaited_once()
    assert _budget_passed(classify) == api_main.HOLD_TYPES_JOB_BUDGET_SECONDS == 17


async def test_job_reads_the_budget_constant_when_it_runs(mock_redis_client, fake_client, sample_detections):
    detection_id = "b2" * 16
    await _seed_pending(mock_redis_client, detection_id)

    with patch("api.main.HOLD_TYPES_JOB_BUDGET_SECONDS", 12.5), \
            patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done(SAMPLE_TYPES))) as classify:
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    assert _budget_passed(classify) == 12.5


# run_hold_type_job(detection_id, image, detections, started_at=None): the budget
# is HOLD_TYPES_JOB_BUDGET_SECONDS less the time since started_at, clamped to 0..17.


async def _budget_for_started_at(redis, detection_id, sample_detections, started_at):
    await _seed_pending(redis, detection_id)
    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done(SAMPLE_TYPES))) as classify:
        await api_main.run_hold_type_job(
            detection_id, Image.new("RGB", (64, 48)), sample_detections, started_at=started_at
        )
    classify.assert_awaited_once()
    return _budget_passed(classify)


async def test_job_budget_is_reduced_by_the_time_since_started_at(mock_redis_client, fake_client, sample_detections):
    budget = await _budget_for_started_at(mock_redis_client, "b5" * 16, sample_detections, time.time() - 5)

    expected = api_main.HOLD_TYPES_JOB_BUDGET_SECONDS - 5
    assert expected - 0.5 <= budget <= expected, budget


async def test_job_budget_with_started_at_long_ago_is_clamped_to_zero(mock_redis_client, fake_client, sample_detections):
    budget = await _budget_for_started_at(mock_redis_client, "b6" * 16, sample_detections, time.time() - 100)

    assert budget == 0, budget  # clamped, not negative


async def test_job_budget_with_started_at_in_the_future_is_the_full_budget(mock_redis_client, fake_client, sample_detections):
    budget = await _budget_for_started_at(mock_redis_client, "b7" * 16, sample_detections, time.time() + 30)

    assert budget == api_main.HOLD_TYPES_JOB_BUDGET_SECONDS == 17, budget  # not more


async def test_job_budget_with_started_at_none_is_the_full_budget(mock_redis_client, fake_client, sample_detections):
    budget = await _budget_for_started_at(mock_redis_client, "b8" * 16, sample_detections, None)

    assert budget == api_main.HOLD_TYPES_JOB_BUDGET_SECONDS == 17, budget


def _job_started_at(job):
    # started_at=..., by keyword or as the fourth positional argument.
    args, kwargs = job.call_args
    if "started_at" in kwargs:
        return kwargs["started_at"]
    assert len(args) >= 4, f"the job wasn't given started_at: {job.call_args}"
    return args[3]


async def test_detect_passes_the_pending_records_started_at_to_the_job(
    client, enabled, mock_job, jpeg_bytes, mock_run_detection, mock_redis_client
):
    response = await _post_detect(client, jpeg_bytes)
    await _let_background_tasks_run()

    assert response.status_code == 200
    detection_id = response.json()["detection_id"]
    stored = json.loads(await mock_redis_client.get(f"hold_types:{detection_id}"))
    mock_job.assert_called_once()
    assert _job_started_at(mock_job) == stored["started_at"]


def test_eval_default_budget_equals_the_job_budget():
    from accuracy_checks import eval_hold_type

    assert eval_hold_type.DEFAULT_BUDGET_S == api_main.HOLD_TYPES_JOB_BUDGET_SECONDS == 17


async def test_job_log_line_includes_retried_sheets(mock_redis_client, fake_client, sample_detections, caplog):
    detection_id = "b3" * 16
    await _seed_pending(mock_redis_client, detection_id)
    result = {**_done(SAMPLE_TYPES), "retried_sheets": 7, "failed_sheets": 0}
    caplog.set_level(logging.DEBUG)

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=result)):
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    messages = [r.getMessage() for r in caplog.records]
    # The spec doesn't fix the wording: the retried-sheet count (7) must be in
    # the job's log line, next to "retried".
    assert any(re.search(r"retried\w*\W{0,3}7\b|\b7\W{0,3}retried", m) for m in messages), messages


async def test_job_with_a_hanging_model_records_failed_within_its_budget(mock_redis_client, sample_detections):
    # Real run_hold_type_job and classify; the fake model never answers. With
    # the budget patched to 1 s, the job ends and records failed in about 1 s,
    # not after SHEET_TIMEOUT_S + RETRY_TIMEOUT_S.
    detection_id = "b4" * 16
    await _seed_pending(mock_redis_client, detection_id)

    class Messages:
        async def create(self, *args, **kwargs):
            await asyncio.Event().wait()

    fake = SimpleNamespace(messages=Messages())
    start = time.perf_counter()
    with patch("api.main.HOLD_TYPES_JOB_BUDGET_SECONDS", 1.0), \
            patch("wall_analysis.hold_type.get_async_client", return_value=fake):
        await asyncio.wait_for(
            api_main.run_hold_type_job(detection_id, Image.new("RGB", (640, 480)), sample_detections), timeout=20
        )
    elapsed = time.perf_counter() - start

    stored = json.loads(await mock_redis_client.get(f"hold_types:{detection_id}"))
    assert stored["status"] == "failed", stored
    assert elapsed < 1.0 + 1.5, elapsed


@pytest.mark.parametrize(
    "error",
    [hold_type.HoldTypeError("model refused") if hasattr(hold_type, "HoldTypeError") else RuntimeError("model refused"),
     RuntimeError("boom"), ValueError("bad"), KeyError("holds")],
    ids=["HoldTypeError", "RuntimeError", "ValueError", "KeyError"],
)
async def test_job_writes_failed_on_any_classify_exception_and_does_not_raise(mock_redis_client, fake_client, sample_detections, error):
    detection_id = "cd" * 16
    await _seed_pending(mock_redis_client, detection_id)

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(side_effect=error)):
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    key = f"hold_types:{detection_id}"
    stored = json.loads(await mock_redis_client.get(key))
    assert set(stored) == {"status", "error"}
    assert stored["status"] == "failed"
    assert isinstance(stored["error"], str)
    await _assert_kept_seeded_ttl(mock_redis_client, key)


@pytest.mark.parametrize("classify_ok", [True, False], ids=["classify-ok", "classify-fails"])
async def test_job_writes_nothing_when_the_key_has_gone(mock_redis_client, fake_client, sample_detections, classify_ok):
    # Spec: the final write only replaces an existing key (xx); expired or
    # flushed means nothing is written.
    detection_id = "9a" * 16
    mock = AsyncMock(return_value=_done(SAMPLE_TYPES)) if classify_ok else AsyncMock(side_effect=RuntimeError("boom"))

    with patch("wall_analysis.hold_type.classify", new=mock):
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    assert await mock_redis_client.get(f"hold_types:{detection_id}") is None
    assert await mock_redis_client.keys("hold_types:*") == []


async def _start_job_hanging_in_classify(detection_id, sample_detections):
    # Returns (task, started) with classify patched to hang; the caller must
    # keep the patch active (it's entered here and exited by the returned stack).
    started = asyncio.Event()

    async def hang(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    stack = ExitStack()
    stack.enter_context(patch("wall_analysis.hold_type.classify", new=AsyncMock(side_effect=hang)))
    task = asyncio.create_task(api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections))
    await asyncio.wait_for(started.wait(), timeout=5)
    return task, stack


async def test_job_cancelled_mid_classify_writes_failed_cancelled_then_passes_it_on(mock_redis_client, fake_client, sample_detections):
    # Spec: on cancellation it first writes {"status": "failed", "error":
    # "cancelled"} (xx / keepttl), then passes the cancellation on.
    detection_id = "ca" * 16
    await _seed_pending(mock_redis_client, detection_id)

    task, stack = await _start_job_hanging_in_classify(detection_id, sample_detections)
    with stack:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)

    assert task.cancelled(), "the job swallowed the cancellation"
    key = f"hold_types:{detection_id}"
    assert json.loads(await mock_redis_client.get(key)) == {"status": "failed", "error": "cancelled"}
    await _assert_kept_seeded_ttl(mock_redis_client, key)


async def test_job_cancelled_after_the_key_has_gone_writes_nothing(mock_redis_client, fake_client, sample_detections):
    detection_id = "cb" * 16

    task, stack = await _start_job_hanging_in_classify(detection_id, sample_detections)
    with stack:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=5)

    assert task.cancelled()
    assert await mock_redis_client.keys("hold_types:*") == []


class _HangingPipeline:
    def __getattr__(self, name):
        if name == "execute":
            async def hang(*args, **kwargs):
                await asyncio.Event().wait()
            return hang
        return lambda *args, **kwargs: self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _HangingRedis:
    """Every command (and pipeline execute) waits forever."""

    def __getattr__(self, name):
        if name == "pipeline":
            return lambda *args, **kwargs: _HangingPipeline()

        async def hang(*args, **kwargs):
            await asyncio.Event().wait()
        return hang


async def test_job_cancelled_with_a_hanging_redis_write_still_ends_promptly(fake_client, sample_detections):
    # Spec: the "cancelled" write gives up after HOLD_TYPES_CANCEL_WRITE_SECONDS.
    detection_id = "cc" * 16
    with patch("api.main.HOLD_TYPES_CANCEL_WRITE_SECONDS", 0.2), patch("api.main.redis_client", _HangingRedis()):
        task, stack = await _start_job_hanging_in_classify(detection_id, sample_detections)
        with stack:
            start = time.perf_counter()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=5)
            elapsed = time.perf_counter() - start

    assert task.cancelled()
    # Gave up on the write (0.2 s) rather than hanging until wait_for's 5 s.
    assert elapsed < 3.0, elapsed


async def test_job_writes_failed_when_the_client_cannot_be_created(mock_redis_client, sample_detections):
    detection_id = "ef" * 16
    await _seed_pending(mock_redis_client, detection_id)

    with patch("wall_analysis.hold_type.get_async_client", side_effect=TypeError("no credentials")), \
            patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done([]))):
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    stored = json.loads(await mock_redis_client.get(f"hold_types:{detection_id}"))
    assert stored["status"] == "failed"
    assert isinstance(stored["error"], str)


@pytest.mark.parametrize("classify_ok", [True, False], ids=["classify-ok", "classify-fails"])
async def test_job_never_raises_when_redis_is_down(broken_redis, fake_client, sample_detections, classify_ok):
    mock = AsyncMock(return_value=_done(SAMPLE_TYPES)) if classify_ok else AsyncMock(side_effect=RuntimeError("boom"))

    with patch("wall_analysis.hold_type.classify", new=mock):
        await api_main.run_hold_type_job("12" * 16, Image.new("RGB", (64, 48)), sample_detections)


# --- /detect -> job -> Redis, end to end (classify or the client faked) -------------


async def test_detect_then_background_job_stores_types_and_get_serves_them(client, enabled, fake_client, jpeg_bytes, mock_run_detection, mock_redis_client):
    result = _done(SAMPLE_TYPES)
    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=result)):
        detection_id = (await _post_detect(client, jpeg_bytes)).json()["detection_id"]
        stored = await _wait_until_not_pending(mock_redis_client, f"hold_types:{detection_id}")

    assert stored == result
    assert 0 < await mock_redis_client.ttl(f"hold_types:{detection_id}") <= DETECTIONS_TTL_SECONDS
    response = await client.get(f"/hold-types/{detection_id}")
    assert response.status_code == 200
    assert response.json() == {"status": "done", "types": SAMPLE_TYPES}


async def test_failed_classification_leaves_detect_and_analysis_working(
    client, enabled, fake_client, jpeg_bytes, mock_run_detection, mock_redis_client, mock_celery_task, sample_detections
):
    # AC 6: classification failing changes nothing for /detect or /analysis.
    with patch("wall_analysis.hold_type.classify", new=AsyncMock(side_effect=hold_type.HoldTypeError("refused"))):
        detect = await _post_detect(client, jpeg_bytes)
        detection_id = detect.json()["detection_id"]
        stored = await _wait_until_not_pending(mock_redis_client, f"hold_types:{detection_id}")

    assert detect.status_code == 200
    assert stored["status"] == "failed"
    got = await client.get(f"/hold-types/{detection_id}")
    assert got.status_code == 200
    assert got.json() == {"status": "failed", "types": []}

    analysis = await _post_analysis(client, "key-after-failed", detection_id, [3, 0, 2])
    assert analysis.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, [3, 0, 2])


def _fake_response(answer, input_tokens=1400, output_tokens=90):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(answer))],
        stop_reason="end_turn",
        stop_details=None,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens, cache_creation_input_tokens=0, cache_read_input_tokens=0),
    )


async def test_slice_1_end_to_end_with_a_fake_model(client, enabled, mock_run_detection, no_bolts, mock_redis_client, mock_celery_task, sample_detections):
    # Real run_hold_type_job and classify; only the Anthropic client is fake.
    # The first answer leaves hold 3 untyped ("unsure", as an older model
    # might); the retry pass types it, so every hold ends up with a type.
    first = {"holds": [
        {"id": 0, "facing": "up", "type": "jug", "type2": "none", "confidence": 0.9},
        {"id": 1, "facing": "left", "type": "sloper", "type2": "pinch", "confidence": 0.8},
        {"id": 2, "facing": "none", "type": "volume", "type2": "none", "confidence": 0.7},
        {"id": 3, "facing": "down", "type": "unsure", "type2": "none", "confidence": 0.2},
    ]}
    retry = {"holds": [{"id": 3, "facing": "right", "type": "crimp", "type2": "none", "confidence": 0.4}]}
    calls = []

    class Messages:
        async def create(self, *args, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                return _fake_response(first, 1400, 90)
            return _fake_response(retry, 1300, 30)

    fake = SimpleNamespace(messages=Messages())
    with patch("wall_analysis.hold_type.get_async_client", return_value=fake):
        detection_id = (await _post_detect(client, _jpeg((800, 600)))).json()["detection_id"]
        stored = await _wait_until_not_pending(mock_redis_client, f"hold_types:{detection_id}")

    assert stored["status"] == "done", stored
    assert len(calls) == 2  # one sheet, retried once for hold 3
    # Slice 2 orientation: each entry has a facing; hold 3's comes from the retry.
    assert stored["types"] == [
        {"id": 0, "type": "jug", "type2": None, "confidence": 0.9, "facing": "up", "source": "vlm"},
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8, "facing": "left", "source": "vlm"},
        {"id": 2, "type": "volume", "type2": None, "confidence": 0.7, "facing": "none", "source": "vlm"},
        {"id": 3, "type": "crimp", "type2": None, "confidence": 0.4, "facing": "right", "source": "vlm"},
    ]
    assert stored["retried_sheets"] == 1
    assert stored["failed_sheets"] == 0
    assert stored["usage"] == {"input_tokens": 2700, "output_tokens": 120}

    response = await _post_analysis(client, "key-e2e", detection_id, [3, 0, 1])
    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, [3, 0, 1])
    assert route["holds"] == [
        {**base[0], "type": "crimp", "type_confidence": 0.4},
        {**base[1], "type": "jug", "type_confidence": 0.9},
        {**base[2], "type": "sloper", "type2": "pinch", "type_confidence": 0.8},
    ]


# --- GET /hold-types/{detection_id} ------------------------------------------------


@pytest.mark.parametrize("seeded", [None, {"status": "pending"}, _done(SAMPLE_TYPES)], ids=["no-key", "pending", "done"])
async def test_get_hold_types_disabled(client, mock_redis_client, seeded):
    detection_id = "aa" * 16
    if seeded is not None:
        await mock_redis_client.set(f"hold_types:{detection_id}", json.dumps(seeded))

    response = await client.get(f"/hold-types/{detection_id}")

    assert response.status_code == 200
    assert response.json() == {"status": "disabled", "types": []}


async def test_get_hold_types_unknown_or_expired_is_404(client, enabled):
    response = await client.get("/hold-types/no-such-detection")

    assert response.status_code == 404
    assert "detail" in response.json()


def test_hold_types_stale_seconds_is_60():
    assert api_main.HOLD_TYPES_STALE_SECONDS == 60


async def test_get_hold_types_pending_without_started_at_stays_pending(client, enabled, mock_redis_client):
    await mock_redis_client.set("hold_types:p1", json.dumps({"status": "pending"}))

    response = await client.get("/hold-types/p1")

    assert response.status_code == 200
    assert response.json() == {"status": "pending", "types": []}


@pytest.mark.parametrize("age_s", [0, 5, 50], ids=["just-started", "5s", "50s"])
async def test_get_hold_types_recent_pending_is_pending(client, enabled, mock_redis_client, age_s):
    await mock_redis_client.set("hold_types:p2", json.dumps({"status": "pending", "started_at": time.time() - age_s}))

    response = await client.get("/hold-types/p2")

    assert response.status_code == 200
    assert response.json() == {"status": "pending", "types": []}


@pytest.mark.parametrize("extra_s", [5, 600, 3000], ids=["stale+5s", "stale+10min", "stale+50min"])
async def test_get_hold_types_stale_pending_is_reported_failed(client, enabled, mock_redis_client, extra_s):
    # The job died (e.g. an API restart): pending for more than HOLD_TYPES_STALE_SECONDS.
    started_at = time.time() - api_main.HOLD_TYPES_STALE_SECONDS - extra_s
    await mock_redis_client.set("hold_types:s1", json.dumps({"status": "pending", "started_at": started_at}))

    response = await client.get("/hold-types/s1")

    assert response.status_code == 200
    assert response.json() == {"status": "failed", "types": []}


async def test_get_hold_types_stale_pending_with_int_started_at_is_failed(client, enabled, mock_redis_client):
    started_at = int(time.time()) - 120
    await mock_redis_client.set("hold_types:s2", json.dumps({"status": "pending", "started_at": started_at}))

    response = await client.get("/hold-types/s2")

    assert response.json() == {"status": "failed", "types": []}


@pytest.mark.parametrize(
    "raw",
    [json.dumps([1, 2]), json.dumps([]), json.dumps("done"), json.dumps(42), json.dumps(None), "not json", "{\"status\": "],
    ids=["list", "empty-list", "string", "number", "null", "invalid-json", "truncated-json"],
)
async def test_get_hold_types_record_that_is_not_a_json_object_is_failed(client, enabled, mock_redis_client, raw):
    await mock_redis_client.set("hold_types:bad", raw)

    response = await client.get("/hold-types/bad")

    assert response.status_code == 200
    assert response.json() == {"status": "failed", "types": []}


async def test_get_hold_types_done_returns_the_types(client, enabled, mock_redis_client):
    await mock_redis_client.set("hold_types:d1", json.dumps(_done(SAMPLE_TYPES)))

    response = await client.get("/hold-types/d1")

    assert response.status_code == 200
    assert response.json() == {"status": "done", "types": SAMPLE_TYPES}


async def test_get_hold_types_failed_has_no_types(client, enabled, mock_redis_client):
    await mock_redis_client.set("hold_types:f1", json.dumps({"status": "failed", "error": "model refused"}))

    response = await client.get("/hold-types/f1")

    assert response.status_code == 200
    assert response.json() == {"status": "failed", "types": []}


async def test_get_hold_types_redis_error_is_503(client, enabled, broken_redis):
    response = await client.get("/hold-types/anything")

    assert response.status_code == 503


async def test_get_hold_types_for_a_fresh_detect_is_pending(client, enabled, mock_job, jpeg_bytes, mock_run_detection):
    detection_id = (await _post_detect(client, jpeg_bytes)).json()["detection_id"]

    response = await client.get(f"/hold-types/{detection_id}")

    assert response.status_code == 200
    assert response.json() == {"status": "pending", "types": []}


# --- POST /analysis: types on the picked holds -----------------------------------------


async def _seed_types(redis, detection_id, value):
    await redis.set(f"hold_types:{detection_id}", json.dumps(value))


async def test_analysis_attaches_type_and_type2_to_picked_holds_when_done(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    await _seed_types(mock_redis_client, cached_detection_id, _done(SAMPLE_TYPES))
    selected = [3, 0, 2, 1]

    response = await _post_analysis(client, "key-types-done", cached_detection_id, selected)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, selected)
    assert route["holds"] == [
        base[0],                                                                     # id 3: type None, so nothing
        {**base[1], "type": "jug", "type_confidence": 0.92},                         # id 0: type2 None is left out
        {**base[2], "type": "volume", "type_confidence": 0.7},                       # id 2
        {**base[3], "type": "sloper", "type2": "pinch", "type_confidence": 0.81},    # id 1
    ]
    json.dumps(route)


async def test_analysis_matches_types_by_id_not_position(client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections):
    # No entry for id 1: hold 1 stays as it was, hold 2 still gets id 2's type.
    types = [t for t in SAMPLE_TYPES if t["id"] != 1]
    await _seed_types(mock_redis_client, cached_detection_id, _done(types))

    await _post_analysis(client, "key-types-by-id", cached_detection_id, [1, 2, 0])

    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, [1, 2, 0])
    assert route["holds"] == [base[0], {**base[1], "type": "volume", "type_confidence": 0.7}, {**base[2], "type": "jug", "type_confidence": 0.92}]


@pytest.mark.parametrize(
    "confidence, expected",
    [(0.3, 0.3), (0, 0), (0.0, 0.0), (1, 1), (0.49, 0.49), (None, "<absent>"), ("high", "<absent>"), ([0.5], "<absent>")],
    ids=["0.3", "int-0", "float-0", "int-1", "0.49", "None", "string", "list"],
)
async def test_analysis_attaches_type_confidence_only_when_it_is_a_number(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, confidence, expected
):
    # Spec (2026-11-28): "type_confidence" goes with a non-None type when it's a number.
    types = [{"id": 0, "type": "pinch", "type2": None, "confidence": confidence, "source": "vlm"}]
    await _seed_types(mock_redis_client, cached_detection_id, _done(types))

    response = await _post_analysis(client, f"key-conf-{abs(hash(repr(confidence)))}", cached_detection_id, [0, 1, 2])

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, [0, 1, 2])
    want = {**base[0], "type": "pinch"}
    if expected != "<absent>":
        want["type_confidence"] = expected
    assert route["holds"] == [want, base[1], base[2]]


async def test_analysis_no_type_confidence_without_a_type(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    types = [{"id": 0, "type": None, "type2": None, "confidence": 0.4, "source": "vlm"}]
    await _seed_types(mock_redis_client, cached_detection_id, _done(types))

    response = await _post_analysis(client, "key-conf-no-type", cached_detection_id, [0, 1, 2])

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, [0, 1, 2])


@pytest.mark.parametrize(
    "stored",
    [None, {"status": "pending"}, {"status": "failed", "error": "model refused"}],
    ids=["missing", "pending", "failed"],
)
async def test_analysis_holds_unchanged_unless_types_are_done(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, stored
):
    if stored is not None:
        await _seed_types(mock_redis_client, cached_detection_id, stored)
    selected = [3, 0, 2]

    response = await _post_analysis(client, f"key-types-{stored and stored['status']}", cached_detection_id, selected)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, selected)


async def test_analysis_flag_off_attaches_no_types_even_when_done(
    client, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    # HOLD_TYPES_ENABLED is off (conftest default). Spec (2026-11-28): no
    # types on /analysis even if a done key exists.
    assert api_main.HOLD_TYPES_ENABLED is False
    await _seed_types(mock_redis_client, cached_detection_id, _done(SAMPLE_TYPES))
    selected = [3, 0, 2, 1]

    response = await _post_analysis(client, "key-types-flag-off", cached_detection_id, selected)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, selected)


async def test_analysis_done_but_every_type_unsure_leaves_holds_unchanged(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    unsure = [{"id": i, "type": None, "type2": None, "confidence": None, "source": "vlm"} for i in range(4)]
    await _seed_types(mock_redis_client, cached_detection_id, _done(unsure))

    await _post_analysis(client, "key-types-unsure", cached_detection_id, [3, 0, 2])

    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, [3, 0, 2])


async def test_analysis_with_types_done_keeps_the_rest_of_the_route(client, enabled, cached_detection_id, mock_redis_client, mock_celery_task):
    await mock_redis_client.delete(f"hold_types:{cached_detection_id}")
    await _post_analysis(client, "key-route-plain", cached_detection_id, [3, 0, 2])
    plain = mock_celery_task.call_args.args[0]

    await _seed_types(mock_redis_client, cached_detection_id, _done(SAMPLE_TYPES))
    await _post_analysis(client, "key-route-typed", cached_detection_id, [3, 0, 2])
    typed = mock_celery_task.call_args.args[0]

    assert set(typed) == set(plain)
    assert {k: v for k, v in typed.items() if k != "holds"} == {k: v for k, v in plain.items() if k != "holds"}


def _flat_keys(keys, args):
    first = list(keys) if isinstance(keys, (list, tuple)) else [keys]
    return [str(k) for k in first + list(args)]


async def test_analysis_when_only_the_hold_types_read_fails_holds_are_unchanged(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    # AC 6: a failing hold_types: read must not break /analysis (still 202, no types).
    await _seed_types(mock_redis_client, cached_detection_id, _done(SAMPLE_TYPES))
    real_get, real_mget = mock_redis_client.get, mock_redis_client.mget
    combined_read = []

    async def get(name, *args, **kwargs):
        if str(name).startswith("hold_types:"):
            raise RedisError("hold_types read failed")
        return await real_get(name, *args, **kwargs)

    async def mget(keys, *args, **kwargs):
        flat = _flat_keys(keys, args)
        if any(k.startswith("hold_types:") for k in flat):
            if len(flat) == 1:
                raise RedisError("hold_types read failed")
            combined_read.append(flat)
        return await real_mget(keys, *args, **kwargs)

    selected = [3, 0, 2, 1]
    with patch.object(mock_redis_client, "get", get), patch.object(mock_redis_client, "mget", mget):
        response = await _post_analysis(client, "key-types-read-fails", cached_detection_id, selected)

    if combined_read:
        pytest.skip("hold_types: is read in the same MGET as detections:/scale:, so it can't fail on its own")
    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, selected)


# --- POST /analysis: waiting for pending types (spec, 2026-11-28) -------------------
# /analysis waits only while the record is pending with a started_at, re-reading
# every HOLD_TYPES_POLL_SECONDS, until done / failed / gone or
# started_at + HOLD_TYPES_MAX_WAIT_SECONDS. The constants are patched small so
# every test here finishes in well under a second.


def test_wait_constants():
    assert api_main.HOLD_TYPES_POLL_SECONDS == 0.25
    assert api_main.HOLD_TYPES_MAX_WAIT_SECONDS == 18  # "Slice 1 follow-ups": it was 30


@pytest.fixture
def fast_wait():
    with ExitStack() as stack:
        def configure(max_wait=2.0, poll=0.02):
            stack.enter_context(patch("api.main.HOLD_TYPES_MAX_WAIT_SECONDS", max_wait))
            stack.enter_context(patch("api.main.HOLD_TYPES_POLL_SECONDS", poll))
        yield configure


async def _seed_pending_at(redis, detection_id, started_at):
    value = {"status": "pending"} if started_at is None else {"status": "pending", "started_at": started_at}
    await redis.set(f"hold_types:{detection_id}", json.dumps(value), ex=DETECTIONS_TTL_SECONDS)


def _later(delay, action):
    # Runs `await action()` after `delay` seconds, as a background task.
    async def run():
        await asyncio.sleep(delay)
        await action()
    return asyncio.create_task(run())


async def _timed_analysis(client, key, detection_id, selected):
    start = time.perf_counter()
    response = await asyncio.wait_for(_post_analysis(client, key, detection_id, selected), timeout=10)
    return response, time.perf_counter() - start


WAIT_SELECTED = [3, 0, 2, 1]


def _typed_holds(sample_detections):
    base = detection.select_holds(sample_detections, WAIT_SELECTED)
    return [
        base[0],
        {**base[1], "type": "jug", "type_confidence": 0.92},
        {**base[2], "type": "volume", "type_confidence": 0.7},
        {**base[3], "type": "sloper", "type2": "pinch", "type_confidence": 0.81},
    ]


async def test_analysis_waits_for_pending_types_that_become_done(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    flip = _later(0.2, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    response, elapsed = await _timed_analysis(client, "key-wait-done", cached_detection_id, WAIT_SELECTED)
    await flip

    assert response.status_code == 202
    mock_celery_task.assert_called_once()
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == _typed_holds(sample_detections)
    assert 0.15 <= elapsed < 4.5, elapsed


@pytest.mark.parametrize("change", ["failed", "deleted"])
async def test_analysis_wait_stops_on_failed_or_a_gone_key_with_no_types(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, change
):
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    if change == "failed":
        flip = _later(0.2, lambda: mock_redis_client.set(key, json.dumps({"status": "failed", "error": "refused"}), keepttl=True))
    else:
        flip = _later(0.2, lambda: mock_redis_client.delete(key))

    response, elapsed = await _timed_analysis(client, f"key-wait-{change}", cached_detection_id, WAIT_SELECTED)
    await flip

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    # Waited until the change (0.2 s), then stopped before the 5 s limit.
    assert 0.15 <= elapsed < 4.5, elapsed


async def test_analysis_wait_gives_up_at_started_at_plus_max_wait(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    fast_wait(max_wait=0.5)
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())

    response, elapsed = await _timed_analysis(client, "key-wait-forever", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert 0.35 <= elapsed < 3.0, elapsed


async def test_analysis_wait_limit_counts_from_started_at_not_from_the_request(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    # Started 1.5 s ago with a 2 s limit: about 0.5 s of waiting is left, not 2 s.
    # A done flip at 1.5 s would only be seen by a wait counted from the request
    # (1 s of headroom for a busy machine).
    fast_wait(max_wait=2.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time() - 1.5)
    flip = _later(1.5, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    response, elapsed = await _timed_analysis(client, "key-wait-partial", cached_detection_id, WAIT_SELECTED)
    flip.cancel()

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert elapsed >= 0.25, elapsed  # it did wait


async def test_analysis_no_wait_when_started_at_is_already_past_the_limit(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    # started_at + 3 s passed 7 s ago (not yet stale). A wait with only the
    # local 3 s cap would see the done flip at 1.5 s.
    fast_wait(max_wait=3.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time() - 10.0)
    flip = _later(1.5, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    response, elapsed = await _timed_analysis(client, "key-wait-old", cached_detection_id, WAIT_SELECTED)
    flip.cancel()

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert elapsed < 1.5, elapsed  # no types above: it didn't see the 1.5 s flip


async def test_analysis_no_wait_for_pending_without_started_at(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, None)
    flip = _later(1.5, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    response, elapsed = await _timed_analysis(client, "key-wait-no-started-at", cached_detection_id, WAIT_SELECTED)
    flip.cancel()

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert elapsed < 1.5, elapsed  # no types above: it didn't see the 1.5 s flip


async def test_analysis_no_wait_with_the_flag_off(
    client, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    assert api_main.HOLD_TYPES_ENABLED is False  # conftest default
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    flip = _later(1.5, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    response, elapsed = await _timed_analysis(client, "key-wait-flag-off", cached_detection_id, WAIT_SELECTED)
    flip.cancel()

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert elapsed < 1.5, elapsed  # no types above: it didn't see the 1.5 s flip


async def test_analysis_redis_error_while_waiting_ends_the_wait_with_no_types(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    fast_wait(max_wait=5.0)
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    real_get, real_mget = mock_redis_client.get, mock_redis_client.mget
    broken = []

    async def get(name, *args, **kwargs):
        if broken and str(name).startswith("hold_types:"):
            raise RedisError("down mid-wait")
        return await real_get(name, *args, **kwargs)

    async def mget(keys, *args, **kwargs):
        if broken and any(k.startswith("hold_types:") for k in _flat_keys(keys, args)):
            raise RedisError("down mid-wait")
        return await real_mget(keys, *args, **kwargs)

    async def break_redis():
        broken.append(True)

    with patch.object(mock_redis_client, "get", get), patch.object(mock_redis_client, "mget", mget):
        flip = _later(0.1, break_redis)
        response, elapsed = await _timed_analysis(client, "key-wait-redis-error", cached_detection_id, WAIT_SELECTED)
        await flip

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    # Waited until Redis broke (0.1 s), then stopped before the 5 s limit.
    assert 0.08 <= elapsed < 4.5, elapsed


async def test_analysis_waits_before_reserving_the_idempotency_key(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task
):
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())

    request = asyncio.create_task(_post_analysis(client, "key-wait-reserve", cached_detection_id, WAIT_SELECTED))
    await asyncio.sleep(0.15)
    assert not request.done(), "expected /analysis to still be waiting"
    assert await mock_redis_client.get("idempotency:key-wait-reserve") is None
    await mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True)
    response = await asyncio.wait_for(request, timeout=5)

    assert response.status_code == 202
    assert await mock_redis_client.get("idempotency:key-wait-reserve") == "test-task-id-1234"
    mock_celery_task.assert_called_once()


async def test_concurrent_duplicate_requests_while_pending_start_exactly_one_task(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    fast_wait(max_wait=5.0)
    key = f"hold_types:{cached_detection_id}"
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    flip = _later(0.2, lambda: mock_redis_client.set(key, json.dumps(_done(SAMPLE_TYPES)), keepttl=True))

    first, second = await asyncio.wait_for(
        asyncio.gather(
            _post_analysis(client, "key-wait-dup", cached_detection_id, WAIT_SELECTED),
            _post_analysis(client, "key-wait-dup", cached_detection_id, WAIT_SELECTED),
        ),
        timeout=10,
    )
    await flip

    assert mock_celery_task.call_count == 1
    assert sorted([first.status_code, second.status_code]) in ([202, 202], [202, 409])
    for r in (first, second):
        if r.status_code == 202:
            assert r.json() == {"task_id": "test-task-id-1234"}
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == _typed_holds(sample_detections)


@pytest.mark.parametrize("final", ["done", "failed"])
async def test_analysis_logs_the_hold_types_status_it_ended_with(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, caplog, final
):
    fast_wait(max_wait=5.0)
    record = _done(SAMPLE_TYPES) if final == "done" else {"status": "failed", "error": "refused"}
    await _seed_types(mock_redis_client, cached_detection_id, record)
    caplog.set_level(logging.DEBUG)

    response = await _post_analysis(client, f"key-log-{final}", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    found, messages = _hold_type_logs(caplog, final)
    assert found, messages
    assert any(re.search(r"\d", m) for m in found), found  # how long it waited


# --- time limits, cancellation and shutdown (spec, 2026-11-28) ----------------------


def test_time_limits_stay_in_order():
    # Spec: otherwise the race or a stuck "pending" comes back.
    assert hold_type.MIN_CALL_SECONDS < hold_type.RETRY_TIMEOUT_S
    assert hold_type.REQUEST_TIMEOUT_S <= hold_type.SHEET_TIMEOUT_S
    assert (
        hold_type.SHEET_TIMEOUT_S + hold_type.RETRY_TIMEOUT_S
        < api_main.HOLD_TYPES_MAX_WAIT_SECONDS
        < api_main.HOLD_TYPES_STALE_SECONDS
    )


def test_cancel_and_shutdown_constants():
    assert api_main.HOLD_TYPES_CANCEL_WRITE_SECONDS == 1
    assert api_main.HOLD_TYPES_SHUTDOWN_SECONDS == 3


async def test_lifespan_shutdown_cancels_a_running_job_and_records_failed(
    client, enabled, fake_client, jpeg_bytes, mock_run_detection, mock_redis_client
):
    # Leaving the app's lifespan (API shutdown) cancels the job hanging in
    # classify, which records failed, within HOLD_TYPES_SHUTDOWN_SECONDS.
    started = asyncio.Event()

    async def hang(*args, **kwargs):
        started.set()
        await asyncio.Event().wait()

    timings = {}

    async def run():
        async with app.router.lifespan_context(app):
            detection_id = (await _post_detect(client, jpeg_bytes)).json()["detection_id"]
            await asyncio.wait_for(started.wait(), timeout=5)
            timings["shutdown_started"] = time.perf_counter()
        timings["shutdown_s"] = time.perf_counter() - timings["shutdown_started"]
        return detection_id

    # Third review, item 2: the lifespan must not load the real YOLO model here.
    with patch("wall_analysis.hold_type.classify", new=AsyncMock(side_effect=hang)), patch("api.main._warm_model"):
        detection_id = await asyncio.wait_for(run(), timeout=15)

    key = f"hold_types:{detection_id}"
    assert json.loads(await mock_redis_client.get(key)) == {"status": "failed", "error": "cancelled"}
    assert 0 < await mock_redis_client.ttl(key) <= DETECTIONS_TTL_SECONDS
    assert timings["shutdown_s"] < api_main.HOLD_TYPES_SHUTDOWN_SECONDS + 1.0, timings


# --- /analysis: more waiting cases (spec, 2026-11-28) -----------------------------------


@pytest.mark.parametrize("ahead_s", [20, 50], ids=["20s-ahead", "50s-ahead"])
async def test_analysis_wait_ends_at_the_local_cap_whatever_started_at_says(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, ahead_s
):
    # started_at a little in the future (not stale, so GET says pending):
    # started_at + max_wait is far off, so only the local cap ends the wait.
    fast_wait(max_wait=0.5)
    record = json.dumps({"status": "pending", "started_at": time.time() + ahead_s})
    await mock_redis_client.set(f"hold_types:{cached_detection_id}", record, ex=DETECTIONS_TTL_SECONDS)

    response, elapsed = await _timed_analysis(client, "key-wait-local-cap", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert 0.35 <= elapsed < 3.0, elapsed  # the 0.5 s local cap, not started_at


@pytest.mark.parametrize(
    "raw_record",
    [
        lambda: json.dumps({"status": "pending", "started_at": time.time() + 1000}),
        lambda: json.dumps({"status": "pending", "started_at": time.time() + api_main.HOLD_TYPES_STALE_SECONDS + 30}),
        lambda: json.dumps({"status": "pending", "started_at": time.time() - api_main.HOLD_TYPES_STALE_SECONDS - 30}),
        lambda: '{"status": "pending", "started_at": NaN}',
        lambda: '{"status": "pending", "started_at": Infinity}',
        lambda: '{"status": "pending", "started_at": -Infinity}',
    ],
    ids=["far-future", "future-past-stale", "past-stale", "NaN", "Infinity", "-Infinity"],
)
async def test_analysis_wait_stops_at_once_for_a_record_get_reports_stale(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, raw_record
):
    # Spec (follow-ups): the wait stops as soon as GET would report the record
    # as stale, not at the (patched, 5 s) local cap.
    fast_wait(max_wait=5.0)
    await mock_redis_client.set(f"hold_types:{cached_detection_id}", raw_record(), ex=DETECTIONS_TTL_SECONDS)

    response, elapsed = await _timed_analysis(client, "key-wait-stale", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    assert elapsed < 2.5, elapsed  # well before the 5 s cap


async def _raw_analysis_with_disconnect(detection_id, idempotency_key, selected, disconnect_after):
    # A raw ASGI call: receive() hands over the form body, then reports
    # http.disconnect once `disconnect_after` seconds have passed.
    body = urlencode({"detection_id": detection_id, "selected_hold_ids": json.dumps(selected)}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/analysis",
        "raw_path": b"/analysis",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"host", b"test"),
            (b"content-type", b"application/x-www-form-urlencoded"),
            (b"content-length", str(len(body)).encode()),
            (b"idempotency-key", idempotency_key.encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("test", 80),
    }
    loop = asyncio.get_running_loop()
    state = {"body_sent": False, "disconnect_at": None}

    async def receive():
        if not state["body_sent"]:
            state["body_sent"] = True
            state["disconnect_at"] = loop.time() + disconnect_after
            return {"type": "http.request", "body": body, "more_body": False}
        remaining = state["disconnect_at"] - loop.time()
        if remaining > 0:
            await asyncio.sleep(remaining)
        return {"type": "http.disconnect"}

    sent = []

    async def send(message):
        sent.append(message)

    await asyncio.wait_for(app(scope, receive, send), timeout=10)
    return sent


async def test_analysis_client_disconnect_mid_wait_starts_no_task_and_returns_499(
    enabled, fast_wait, cached_detection_id, mock_redis_client, mock_celery_task, caplog
):
    fast_wait(max_wait=5.0)
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    caplog.set_level(logging.DEBUG)

    start = time.perf_counter()
    sent = await _raw_analysis_with_disconnect(cached_detection_id, "key-gone", WAIT_SELECTED, disconnect_after=0.2)
    elapsed = time.perf_counter() - start

    starts = [m for m in sent if m["type"] == "http.response.start"]
    assert starts, f"no response sent: {sent}"
    assert starts[0]["status"] == 499
    mock_celery_task.assert_not_called()
    assert await mock_redis_client.keys("idempotency:*") == []
    assert 0.15 <= elapsed < 4.5, elapsed  # noticed during the wait, not at its 5 s end
    # Spec (follow-ups): logged as "disconnected", not "pending", with how long it waited.
    found, messages = _hold_type_logs(caplog, "disconnected")
    assert found, messages
    assert not _hold_type_logs(caplog, "pending")[0], messages
    assert any(re.search(r"\d", m) for m in found), found


@pytest.mark.parametrize("types", [None, "jug", 42, {"0": {"type": "jug"}}], ids=["null", "string", "number", "object"])
async def test_analysis_done_with_types_not_a_list_attaches_nothing(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, types
):
    await _seed_types(mock_redis_client, cached_detection_id, _done(types))

    response = await _post_analysis(client, "key-bad-types", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)


async def test_analysis_done_with_bad_entries_attaches_only_the_good_ones(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections
):
    types = [
        {"id": 0, "type": "jug", "type2": None, "confidence": 0.9, "source": "vlm"},  # good
        [2, "volume"],                                                               # a list, not an object
        {"id": "2", "type": "volume", "type2": None},                                # string id
        {"id": [3], "type": "crimp", "type2": None},                                 # list id
        {"id": {"n": 3}, "type": "crimp", "type2": None},                            # object id
        {"id": None, "type": "rail", "type2": None},
        {"type": "macro", "type2": None},                                            # no id
        "pocket",
        None,
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8, "source": "vlm"},  # good
    ]
    await _seed_types(mock_redis_client, cached_detection_id, _done(types))

    response = await _post_analysis(client, "key-bad-entries", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, WAIT_SELECTED)  # ids 3, 0, 2, 1
    assert route["holds"] == [
        base[0],
        {**base[1], "type": "jug", "type_confidence": 0.9},
        base[2],
        {**base[3], "type": "sloper", "type2": "pinch", "type_confidence": 0.8},
    ]


def _hold_type_logs(caplog, word):
    messages = [r.getMessage() for r in caplog.records]
    return [m for m in messages if word in m and "hold" in m.lower()], messages


async def test_analysis_log_says_pending_when_the_wait_ran_out(
    client, enabled, fast_wait, cached_detection_id, mock_redis_client, caplog
):
    fast_wait(max_wait=0.3)
    await _seed_pending_at(mock_redis_client, cached_detection_id, time.time())
    caplog.set_level(logging.DEBUG)

    response = await asyncio.wait_for(_post_analysis(client, "key-log-pending", cached_detection_id, WAIT_SELECTED), timeout=10)

    assert response.status_code == 202
    found, messages = _hold_type_logs(caplog, "pending")
    assert found, messages
    # ...and how long it waited (the detection id and key here have no digits).
    assert any(re.search(r"\d", m) for m in found), found


async def test_analysis_log_says_missing_when_there_is_no_key(client, enabled, cached_detection_id, mock_redis_client, caplog):
    caplog.set_level(logging.DEBUG)

    response = await _post_analysis(client, "key-log-missing", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    found, messages = _hold_type_logs(caplog, "missing")
    assert found, messages
    assert not _hold_type_logs(caplog, "unreadable")[0]


@pytest.mark.parametrize("cause", ["redis-error", "invalid-json", "not-an-object"])
async def test_analysis_log_says_unreadable(
    client, enabled, cached_detection_id, mock_redis_client, mock_celery_task, sample_detections, caplog, cause
):
    key = f"hold_types:{cached_detection_id}"
    real_get, real_mget = mock_redis_client.get, mock_redis_client.mget

    async def get(name, *args, **kwargs):
        if str(name).startswith("hold_types:"):
            raise RedisError("hold_types read failed")
        return await real_get(name, *args, **kwargs)

    async def mget(keys, *args, **kwargs):
        if any(k.startswith("hold_types:") for k in _flat_keys(keys, args)):
            raise RedisError("hold_types read failed")
        return await real_mget(keys, *args, **kwargs)

    caplog.set_level(logging.DEBUG)
    with ExitStack() as stack:
        if cause == "redis-error":
            await _seed_types(mock_redis_client, cached_detection_id, _done(SAMPLE_TYPES))
            stack.enter_context(patch.object(mock_redis_client, "get", get))
            stack.enter_context(patch.object(mock_redis_client, "mget", mget))
        else:
            await mock_redis_client.set(key, "not json" if cause == "invalid-json" else json.dumps([1, 2]))
        response = await _post_analysis(client, f"key-log-{cause}", cached_detection_id, WAIT_SELECTED)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    assert route["holds"] == detection.select_holds(sample_detections, WAIT_SELECTED)
    found, messages = _hold_type_logs(caplog, "unreadable")
    assert found, messages


async def test_analysis_right_after_detect_waits_for_the_running_job(
    client, enabled, fast_wait, mock_run_detection, no_bolts, mock_redis_client, mock_celery_task, sample_detections
):
    # The real run_hold_type_job and classify are still running (the fake
    # model takes 0.3 s) when /analysis arrives: it waits and gets the types.
    fast_wait(max_wait=5.0)
    answer = {"holds": [
        {"id": 0, "type": "jug", "type2": "none", "confidence": 0.9},
        {"id": 1, "type": "sloper", "type2": "pinch", "confidence": 0.8},
        {"id": 2, "type": "volume", "type2": "none", "confidence": 0.7},
        {"id": 3, "type": "crimp", "type2": "none", "confidence": 0.2},
    ]}

    class SlowMessages:
        async def create(self, *args, **kwargs):
            await asyncio.sleep(0.3)
            return _fake_response(answer)

    with patch("wall_analysis.hold_type.get_async_client", return_value=SimpleNamespace(messages=SlowMessages())):
        detection_id = (await _post_detect(client, _jpeg((800, 600)))).json()["detection_id"]
        response = await asyncio.wait_for(_post_analysis(client, "key-race", detection_id, [3, 0, 1]), timeout=10)

    assert response.status_code == 202
    [route] = mock_celery_task.call_args.args
    base = detection.select_holds(sample_detections, [3, 0, 1])
    assert route["holds"] == [
        {**base[0], "type": "crimp", "type_confidence": 0.2},
        {**base[1], "type": "jug", "type_confidence": 0.9},
        {**base[2], "type": "sloper", "type2": "pinch", "type_confidence": 0.8},
    ]


# --- GET /hold-types: bad started_at (spec, 2026-11-28) ---------------------------------


@pytest.mark.parametrize(
    "raw_record",
    [
        lambda: json.dumps({"status": "pending", "started_at": time.time() + api_main.HOLD_TYPES_STALE_SECONDS + 30}),
        lambda: '{"status": "pending", "started_at": NaN}',
        lambda: '{"status": "pending", "started_at": Infinity}',
        lambda: '{"status": "pending", "started_at": -Infinity}',
        lambda: json.dumps({"status": "pending", "started_at": "yesterday"}),
    ],
    ids=["future-past-stale", "NaN", "Infinity", "-Infinity", "string"],
)
async def test_get_hold_types_bad_started_at_is_failed(client, enabled, mock_redis_client, raw_record):
    await mock_redis_client.set("hold_types:bad-start", raw_record())

    response = await client.get("/hold-types/bad-start")

    assert response.status_code == 200
    assert response.json() == {"status": "failed", "types": []}


async def test_get_hold_types_started_at_a_little_in_the_future_is_pending(client, enabled, mock_redis_client):
    await mock_redis_client.set("hold_types:soon", json.dumps({"status": "pending", "started_at": time.time() + 10}))

    response = await client.get("/hold-types/soon")

    assert response.json() == {"status": "pending", "types": []}


# --- docker-compose.yml (config) ---------------------------------------------------


def test_docker_compose_api_service_has_the_hold_type_settings():
    yaml = pytest.importorskip("yaml")
    path = BACKEND_DIR.parent / "docker-compose.yml"
    if not path.exists():
        pytest.skip("docker-compose.yml not available")
    env = yaml.safe_load(path.read_text(encoding="utf-8"))["services"]["api"]["environment"]
    if isinstance(env, list):
        env = dict((e.split("=", 1) + [None])[:2] for e in env)

    # No colon: an empty HOLD_TYPES_ENABLED stays empty (= off, per the spec)
    # instead of falling back to 1.
    assert env["HOLD_TYPES_ENABLED"] == "${HOLD_TYPES_ENABLED-1}"
    assert "ANTHROPIC_API_KEY" in env


# --- slice 2 orientation: the scale's angles_deg reaches classify --------------------
# Spec, "Contracts (for the Tester): slice 2, orientation" (2026-12-01): /detect
# starts run_hold_type_job(detection_id, image, detections, started_at, angles_deg),
# angles_deg being the scale's "angles_deg" (None when the scale has none); the
# job passes it on to classify as angles_deg.

import math  # noqa: E402

GRAVITY_14 = json.dumps([0.0, 9.81 * math.cos(math.radians(14)), -9.81 * math.sin(math.radians(14))])
ANGLE_PREFIX = "Wall angle at each hold (degrees from vertical, + overhang, - slab):"


def _lattice_bolts(image_size, s):
    # Centred-square bolt lattice (as in test_main_angle.py), normalized dicts,
    # so compute_scale finds a scale and angles on the 64x48 test photo.
    w, h = image_size
    pts = []
    ys = [s / 2 + j * s for j in range(int((h - s / 2) // s) + 1)]
    xs = [s / 2 + i * s for i in range(int((w - s / 2) // s) + 1)]
    for y in ys:
        for x in xs:
            pts.append((x, y))
            if x + s < w and y + s < h:
                pts.append((x + s / 2, y + s / 2))
    return [{"x": x / w, "y": y / h, "diameter": s / 8} for x, y in pts]


@pytest.fixture
def lattice_bolts():
    with patch("api.main.bolts.detect_bolt_holes", return_value=_lattice_bolts((64, 48), 8.0)) as mock_detect:
        yield mock_detect


async def _post_detect_with_gravity(client, contents):
    return await client.post(
        "/detect", files={"photo": ("wall.jpg", contents, "image/jpeg")}, data={"gravity": GRAVITY_14}
    )


def _arg(mock, name, position, required=True):
    # A call argument by keyword or position; (False, None) when not given.
    args, kwargs = mock.call_args
    if name in kwargs:
        return kwargs[name]
    if len(args) > position:
        return args[position]
    assert not required, f"{name} wasn't passed: {mock.call_args}"
    return None


async def test_detect_passes_the_scales_angles_deg_to_the_job(
    client, enabled, mock_job, jpeg_bytes, mock_run_detection, lattice_bolts
):
    response = await _post_detect_with_gravity(client, jpeg_bytes)
    await _let_background_tasks_run()

    assert response.status_code == 200
    angles = response.json()["scale"]["angles_deg"]
    assert isinstance(angles, list) and any(a is not None for a in angles), angles
    mock_job.assert_called_once()
    assert _arg(mock_job, "angles_deg", 4) == angles


async def test_detect_passes_no_angles_to_the_job_when_the_scale_has_none(
    client, enabled, mock_job, jpeg_bytes, mock_run_detection, no_bolts
):
    response = await _post_detect_with_gravity(client, jpeg_bytes)
    await _let_background_tasks_run()

    assert response.status_code == 200
    assert response.json()["scale"].get("angles_deg") is None
    mock_job.assert_called_once()
    assert _arg(mock_job, "angles_deg", 4, required=False) is None


async def test_job_passes_angles_deg_on_to_classify(mock_redis_client, fake_client, sample_detections):
    detection_id = "c1" * 16
    await _seed_pending(mock_redis_client, detection_id)
    angles = [14.2, None, -3.0, 27.9]

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done(SAMPLE_TYPES))) as classify:
        await api_main.run_hold_type_job(
            detection_id, Image.new("RGB", (64, 48)), sample_detections, started_at=None, angles_deg=angles
        )

    classify.assert_awaited_once()
    assert _arg(classify, "angles_deg", 4) == angles
    assert _budget_passed(classify) == api_main.HOLD_TYPES_JOB_BUDGET_SECONDS  # unchanged


async def test_job_without_angles_gives_classify_none(mock_redis_client, fake_client, sample_detections):
    detection_id = "c2" * 16
    await _seed_pending(mock_redis_client, detection_id)

    with patch("wall_analysis.hold_type.classify", new=AsyncMock(return_value=_done(SAMPLE_TYPES))) as classify:
        await api_main.run_hold_type_job(detection_id, Image.new("RGB", (64, 48)), sample_detections)

    classify.assert_awaited_once()
    assert _arg(classify, "angles_deg", 4, required=False) is None


def _texts_outside_images(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        if obj.get("type") == "image":
            return
        for v in obj.values():
            yield from _texts_outside_images(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _texts_outside_images(v)


def _angle_line_map(call):
    # {id: "<signed angle>"} from the request's wall-angle line, or None.
    lines = [
        line[line.index(ANGLE_PREFIX):]
        for s in _texts_outside_images(call.get("messages"))
        for line in s.splitlines() if ANGLE_PREFIX in line
    ]
    if not lines:
        return None
    [line] = lines
    out = {}
    for part in line[len(ANGLE_PREFIX):].strip().split(", "):
        m = re.fullmatch(r"(\d+): ([+-]\d+)", part)
        assert m, f"{part!r} in {line!r}"
        out[int(m.group(1))] = m.group(2)
    return out


async def test_detect_to_classify_request_carries_the_scales_wall_angles(
    client, enabled, jpeg_bytes, mock_run_detection, lattice_bolts, mock_redis_client, sample_detections
):
    # Real run_hold_type_job and classify; only the Anthropic client is fake.
    answer = {"holds": [
        {"id": d["id"], "facing": "up", "type": "jug", "type2": "none", "confidence": 0.9} for d in sample_detections
    ]}
    calls = []

    class Messages:
        async def create(self, *args, **kwargs):
            calls.append(kwargs)
            return _fake_response(answer)

    with patch("wall_analysis.hold_type.get_async_client", return_value=SimpleNamespace(messages=Messages())):
        response = await _post_detect_with_gravity(client, jpeg_bytes)
        detection_id = response.json()["detection_id"]
        stored = await _wait_until_not_pending(mock_redis_client, f"hold_types:{detection_id}")

    assert stored["status"] == "done", stored
    angles = response.json()["scale"]["angles_deg"]
    expected = {
        d["id"]: f"{int(round(a)):+d}" for d, a in zip(sample_detections, angles) if a is not None
    }
    assert expected, "expected at least one numeric angle on the fake lattice"
    [call] = calls
    assert _angle_line_map(call) == expected
    assert all(t["facing"] == "up" for t in stored["types"])
