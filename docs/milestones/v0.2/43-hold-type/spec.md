# Hold classification (#43)

Branch `feat/43-hold-type` · Milestone `v0.2` · GitHub issue #43

## Goal
Give every detected hold a type (jug, crimp, sloper, pinch and so on), show it to the user on the photo, and pass the picked holds' types to the coaching prompt.

Milestone criterion (issue #43): *"Each picked hold gets a type from a fixed list, and that type reaches the coaching prompt. Accuracy is measured against holds the human labelled on about 10 captures, with the target set at /start-issue. The coaching eval score doesn't drop."*

Added by the human (2026-11-28): **show the type of every hold in the app**, not only the picked ones, without the cost getting out of hand.

Two approaches are built and compared on the same labelled holds (human, 2026-11-28):
- **Plan 3, a vision-language model:** Claude classifies the crops of every hold, once per photo, in the background.
- **Plan 4b, our own classifier:** trained on public Roboflow hold-type datasets, then on our own labelled holds, and run on the server for free.

**Fallback if both fail:** train on a Roboflow dataset using Roboflow's own training (Roboflow Train), and run that model through their API or download its weights where the plan allows.

## Inputs
- The full-resolution photo (`/detect` already receives it) and its detections: polygon, bounding box, `class_name` (`HOLD` / `VOLUME`), confidence.
- `HOLD` and `VOLUME` detections are both classified, because YOLO mixes up macros and volumes. A `VOLUME` detection comes out as `volume` or `macro`, and a `HOLD` detection can also come out as `macro`.
- For the eval: the 15 field captures in `backend/field_captures/*/` (`photo.jpg` + `capture.json` with `detections`), plus the human's hold-type labels for about 10 of them.
- For Plan 4b: public Roboflow / Kaggle hold-type datasets with a clear licence (see Reference data).

## Outputs
- **Per hold:** `{id, type, type2, confidence, source}`
  - `type`: one of the fixed list. The classifier always gives its best guess; `null` only when classification failed after the retry pass (the app shows "?"). (Human, 2026-11-28: no hold may show "?"; it was `null` when unsure.)
  - `type2`: an optional second type (for example a sloping pinch), or `null`.
  - `confidence`: 0–1.
  - `source`: `"vlm"` or `"local"` (which classifier produced it).
- **Fixed list** (human, 2026-11-28; the definitions are in `docs/hold_types.md`): `jug`, `crimp`, `rail`, `sloper`, `pinch`, `pocket`, `macro`, `jib`, `volume`, `other`.
  - Foothold vs handhold depends on the route, not the hold, so it's left to #47. Orientation is #44, incut #45, size #46.
- **Cached in Redis** as `hold_types:{detection_id}`, with the same 1 h TTL as `detections:`.
- **App:** a new endpoint, `GET /hold-types/{detection_id}`, returns the types, or "pending" while the background job runs. The app polls it after `/detect` and shows each hold's type on the photo.
- **Coaching:** the worker adds each picked hold's `type` (and `type2` if set) to the route data and explains them in the prompt. If there are no types (pending, failed, unsure), coaching runs as before.

### Contracts (for the Tester): slice 1
**`wall_analysis/hold_type.py`**
- `HOLD_TYPES`: the ten types, in this order: `jug`, `crimp`, `rail`, `sloper`, `pinch`, `pocket`, `macro`, `jib`, `volume`, `other`.
- `MODEL = "claude-haiku-5-5"`.
- `build_sheets(image, detections) -> list[Sheet]`
  - `image` is the full-resolution, upright PIL photo.
  - `detections` is `/detect`'s list. Each detection has `id`, `class_name`, a `polygon` of normalized `{x, y}` points, and `centroid`.
  - Every `HOLD` and `VOLUME` detection appears in exactly one sheet, labelled with its `id`. Other classes are left out.
  - A `Sheet` has:
    - `ids`: the detection ids in that sheet
    - `jpeg`: the JPEG bytes
    - `size`: `(width, height)`, each side ≤ 1568 px
  - A sheet holds at most 100 crops. No detections gives `[]`.
- `parse_answer(answer: dict, ids: list[int]) -> dict[int, dict]` turns one sheet's model answer into `{id: {"type", "type2", "confidence"}}` for every id in `ids`:
  - `answer` is `{"holds": [{"id": int, "type": str, "type2": str, "confidence": number}, ...]}`.
  - A `type` not in `HOLD_TYPES` (including `"unsure"`) becomes `None`.
  - A `type2` not in `HOLD_TYPES` (including `"none"`), or equal to `type`, becomes `None`. So does any `type2` when `type` is `None` (added 2026-11-28 after the Tester's question).
  - `confidence` is clamped to 0–1, or `None` if it isn't a number.
  - An id in `ids` that the answer doesn't mention gets all `None`. Ids not in `ids` are ignored. If an id appears twice, the first one counts.
- `async classify(image, detections, client) -> dict` makes one call per sheet, run in parallel (the first pass), then the retry pass (below), and returns:
  - `status`: `"done"`
  - `types`: `[{"id", "type", "type2", "confidence", "source": "vlm"}]`, one per classified detection, in detection order
  - `model`
  - `usage`: `{"input_tokens", "output_tokens"}`, summed across sheets
  - `cost_usd`
  - `seconds`

  **Request settings** (one request per sheet):
  - `model` is `MODEL`, with thinking disabled.
  - `output_config.format` is a `json_schema`:
    - `type` is an enum of `HOLD_TYPES` only: there's no `"unsure"`; the model always gives its best guess plus a `confidence` (human, 2026-11-28)
    - `type2` is an enum of `HOLD_TYPES` + `"none"`
  - The user text lists the ids to classify. In the first pass, that's every id on the sheet.
  - `max_tokens` is `MAX_TOKENS_PER_HOLD` (60) × the ids asked for + `MAX_TOKENS_BASE` (200).

  **Limits** (review fixes, 2026-11-28; tightened by the human the same day so the user never waits long):
  - First pass: each sheet must finish within `SHEET_TIMEOUT_S` (**10 s**), counting the wait for a call slot. A sheet over the limit counts as failed.
  - Once a sheet has its call slot:
    - if less than `MIN_CALL_SECONDS` (**3**) of its time is left, it isn't sent (it goes to the retry pass)
    - otherwise the request's `timeout` is the smaller of `REQUEST_TIMEOUT_S` (**10**) and the time left.
  - The SDK doesn't retry (`max_retries=0`): the retry pass takes its place.
  - At most `MAX_CONCURRENT_CALLS` (**16**) requests are in flight at once, across all photos in the process (shared by both passes).
  - `classify` doesn't keep the photo after the sheets are built.

  **Retry pass** (human, 2026-11-28: no hold may show "?"). It starts after every first-pass sheet has finished or failed:
  - A hold is **untyped** if its `type` is `None` after the first pass. That happens when its sheet failed (an API error, a refusal, a truncated or unparseable answer, the time limit, not sent because it was late, or **any other exception**), when the answer left it out, or when the answer gave a type not in `HOLD_TYPES`.
  - Each sheet with at least one untyped hold is sent once more: the same sheet image, with the user text listing **only its untyped ids**. Each retried sheet has `RETRY_TIMEOUT_S` (**6 s**) from the start of the retry pass, with the same `MIN_CALL_SECONDS` and request-timeout rules.
  - The retry's answer fills in only the untyped ids. Holds that got a type in the first pass keep it.
  - A hold still untyped after the retry pass gets `type`, `type2` and `confidence` all `None`. The other holds keep their types.
  - No retry pass happens if nothing is untyped, so the normal case makes no extra calls.

  **Overall budget** (review of the follow-ups, human 2026-11-29): `classify(image, detections, client, budget_s=None)`. When `budget_s` is given, it bounds the whole call from when `classify` starts, building the sheets included:
  - the first pass gets the smaller of `SHEET_TIMEOUT_S` and what's left of the budget (if nothing is left, no call is made)
  - the retry pass gets the smaller of `RETRY_TIMEOUT_S` and what's left, and is skipped (its holds stay untyped, no calls) when that's under `MIN_CALL_SECONDS`
  - `budget_s=None` behaves as before.
  
  `run_hold_type_job(detection_id, image, detections, started_at=None)` passes `budget_s` = `api.main.HOLD_TYPES_JOB_BUDGET_SECONDS` (`HOLD_TYPES_MAX_WAIT_SECONDS − 1` = 17) **less the time since `started_at`** (the same unix time `/detect` writes in the pending record and passes to the job), clamped to 0…17 s, so a big photo's types land before `/analysis` stops waiting. Without `started_at` it passes the full 17 s. Its log line includes `retried_sheets`. (Final review, human 2026-11-29: the Redis write, task scheduling and the first client build come out of the budget too.)
  
  `accuracy_checks/eval_hold_type.py` uses the same budget by default (`DEFAULT_BUDGET_S` = 17, equal to `HOLD_TYPES_JOB_BUDGET_SECONDS`; `--budget 0` = none).

  The result also has:
  - `"retried_sheets"`: the number of sheets sent in the retry pass
  - `"failed_sheets"`: the number of sheets that still have an untyped hold after the retry pass.

  It raises `HoldTypeError` only if **every** hold is still untyped after the retry pass. (Changed 2026-11-28 by the human. It was all-or-nothing, then "a failed sheet gives ?".)
- `get_async_client()`: the lazily created `anthropic.AsyncAnthropic(max_retries=0)`. Tests patch it.
- **The time limits must stay in this order** (otherwise the race or a stuck "pending" comes back): `MIN_CALL_SECONDS < RETRY_TIMEOUT_S`, `REQUEST_TIMEOUT_S ≤ SHEET_TIMEOUT_S`, and `SHEET_TIMEOUT_S + RETRY_TIMEOUT_S < api.main.HOLD_TYPES_MAX_WAIT_SECONDS < api.main.HOLD_TYPES_STALE_SECONDS`.
- `HOLD_TYPES`, `HOLD_TYPE_DEFINITIONS` and `MACRO_VS_VOLUME` live in `wall_analysis/hold_type_defs.py`, which imports nothing heavy (no PIL or anthropic), so the worker can use the definitions alone. `hold_type` re-exports the same objects.
- `MACRO_VS_VOLUME`: the "Macro vs volume" rule, word for word from `docs/hold_types.md`, used in the classifier prompt.

**Redis:** key `hold_types:{detection_id}`, with TTL `DETECTIONS_TTL_SECONDS` (1 h). The value is JSON:
- `{"status": "pending", "started_at": <unix seconds>}`, written by `/detect` in the same transaction as `detections:` and `scale:`
- then `classify`'s dict when it's done
- or `{"status": "failed", "error": str}`

The job's final write only replaces an existing key and keeps its TTL (`xx`, `keepttl`). If the key has gone (expired or flushed), nothing is written.

**`api/main.py`:**
- `HOLD_TYPES_ENABLED` (module-level bool, from the env var of the same name, default on; `0`, `false`, `no`, `off` or empty turn it off). When it's off, `/detect` writes no `hold_types:` key and starts no job, and `/analysis` attaches no types even if a key exists.
- `/detect`'s response body and status codes are unchanged. If the cache write fails (503), no job starts. When enabled, it starts `run_hold_type_job(detection_id, image, detections)` in the background (`asyncio.create_task`) and returns without waiting for it.
- `async run_hold_type_job(detection_id, image, detections)` calls `hold_type.classify` and writes the result (see Redis above). Any exception is written as `failed`. It never raises, except for cancellation (an API shutdown):
  - it first tries to write `{"status": "failed", "error": "cancelled"}` (same `xx`/`keepttl` rule), giving up after `HOLD_TYPES_CANCEL_WRITE_SECONDS` (1)
  - then it passes the cancellation on.
- **API shutdown** (lifespan): cancels the hold-type jobs still running and waits up to `HOLD_TYPES_SHUTDOWN_SECONDS` (3) for them to finish, so they can record `failed`.
- `GET /hold-types/{detection_id}`:
  - disabled: 200 `{"status": "disabled", "types": []}`
  - key missing (unknown or expired): 404 `{"detail": ...}`
  - otherwise: 200 `{"status", "types"}`, where `types` is `[]` unless the status is `done`
  - reported as `failed`:
    - a `pending` record whose `started_at` is more than `HOLD_TYPES_STALE_SECONDS` (60) ago (the job died, e.g. an API restart)
    - a `pending` record whose `started_at` is more than `HOLD_TYPES_STALE_SECONDS` in the future (a clock step or a bad value)
    - a `pending` record whose `started_at` isn't a finite number (`NaN`, `Infinity`)
    - a record that isn't a JSON object
  - a `pending` record with no `started_at` stays `pending`
  - Redis error: 503
- `/analysis`: if `hold_types:` has status `done`, each picked hold in `route["holds"]` gets `"type"` (and `"type2"`, when not `None`, and `"type_confidence"`, when it's a number) for a non-`None` type. Otherwise the holds are exactly as before.
- **`/analysis` waits for the types before starting coaching** (human, 2026-11-28):
  - It waits only while the record is `pending` with a `started_at`. It re-reads every `HOLD_TYPES_POLL_SECONDS` (0.25) and stops on `done`, `failed`, a gone key, once `started_at + HOLD_TYPES_MAX_WAIT_SECONDS` (**18**; it was 30) has passed, or as soon as GET would report the record as stale (see GET above). Then it attaches as above, so a wait that runs out means no types.
  - Normally there's no wait: the types are done about 4 s after `/detect`, before the user has finished picking holds.
  - A `pending` record without `started_at` isn't waited for, and with the flag off there's no wait.
  - A Redis error while waiting ends the wait, with no types.
  - The wait also ends `HOLD_TYPES_MAX_WAIT_SECONDS` after `/analysis` itself started waiting (a local clock), whatever `started_at` says. So a clock step or a bad `started_at` can't hold the request longer.
  - **Client gone:** if the client disconnects during the wait, `/analysis` starts no task and reserves no key. It returns status 499 (nobody receives it).
  - The wait happens before the idempotency key is reserved, so a duplicate request can't start a second task.
  - `/analysis` logs the status it ended with and how long it waited, and tells "missing" (no key) apart from "unreadable" (a Redis error, invalid JSON, or a non-object). A wait ended by the client disconnecting logs "disconnected", not "pending".
  - A `done` record whose `types` isn't a list, or whose entries aren't objects with an integer `id`, attaches nothing for those entries and never causes a 500.

**`coaching/worker.py` `build_route_data`:**
- A hold with `type` gets `"type"` (and `"type2"`, if present) in its entry.
- A hold whose `type_confidence` is below `LOW_TYPE_CONFIDENCE` (0.5) also gets `"type_low_confidence": true` (human, 2026-11-28). The `guidance` string tells coaching to treat those types as a guess. A hold with no `type_confidence`, or 0.5 or more, gets no flag.
- When at least one hold has a type, the data gets a `"hold_types"` block: a `guidance` string, plus `definitions`, which maps each type to its one-line identification from `docs/hold_types.md`.
- With no types, the output is exactly as before.

## Acceptance criteria
1. **Every hold gets a type.** Each `HOLD` and `VOLUME` detection on a photo gets a type, in the first pass within **5 s** (p90) of `/detect` returning (human, 2026-11-28). The retry pass, when it's needed, adds at most `RETRY_TIMEOUT_S` (6 s).
2. **Types reach coaching.** The picked holds' types are in the worker payload and the prompt. `COACHING_OUTPUT_SCHEMA` and `api/getClimbAnalysis.tsx` stay in sync.
3. **Accuracy on the human labels** (`accuracy_checks/eval_hold_type.py`):
   - Report per-class precision and recall, the confusion matrix, macro-F1, coverage, and accuracy by confidence band.
   - Each configuration is scored on the same labels: Haiku with contact sheets, Haiku with full crops, Sonnet with full crops, and the local classifier(s).
   - **Target: at least 95% of all holds' types are correct** (2026-11-28. There's no "?" any more, so every hold counts; it was "excluding ?". To be revisited with the slice-2 numbers by confidence band.)
   - **Coverage: 100% of holds get a type** (human, 2026-11-28; it was 95%). The only exception is a hold whose sheet failed in both passes (e.g. an API outage).
4. **Cost:** the all-holds pass costs **≤ 0.3p** per photo on average, measured from `usage` (human, 2026-11-28; Haiku is estimated at about 0.2p).
5. **App:** each hold's type shows on the photo, and holds still pending (or, rarely, failed) show nothing or "?". `npx tsc --noEmit` is clean, and lint has no new problems. The wall-angle degree readout stays.
6. **Never breaks the normal flow:** if classification fails, times out or is turned off, `/detect`, `/analysis` and coaching work as before (with no types). `/detect`'s response time doesn't change, because classification runs in the background. Exception (human, 2026-11-28): `/analysis` may wait for types that are still being classified, at most until `HOLD_TYPES_MAX_WAIT_SECONDS` (18 s; it was 30) after `/detect`. Normally it doesn't wait. The app slice (5) should show that wait as part of "Submitting…".
7. **The coaching eval score doesn't drop.** This needs #41. Until #41 exists, the human compares coaching with and without types on 3 captures.
8. The full test suite passes.

## Reference data
- **Eval:** `backend/field_captures/*/` (15 captures with full photos and detections). The human's labels will go in `backend/field_captures/<capture>/hold_types.json`. The format is set in slice 2.
- **Plan 4b training data** (licences to be confirmed in a browser; automated fetches of these pages were refused, 2026-11-28):
  - [Rock climbing, University of Maine](https://universe.roboflow.com/university-of-maine/rock-climbing): Crimp, Edges, Foothold, Jug, Pinch, Pocket, Sloper; MIT according to its image metadata.
  - [Climbing Replica Test](https://universe.roboflow.com/loboflow-go1lj/climbing-replica-test): about 3,100 images, crimp / jug / pinch / pocket / sloper; licence unknown.
  - [ClinbingHoldType](https://universe.roboflow.com/personal-9wu84/clinbingholdtype): 7 classes, including Foothold and Other; licence unknown.
  - [Kaggle hold classification](https://www.kaggle.com/datasets/diegospaziani/indoor-climbing-gym-hold-classification-dataset): Jug, Crimp, Pinch, Slope, Pocket, Volume, with some synthetic images; licence unknown.
  - These are **detection** datasets (boxes labelled with a type). Each box is cropped out to make a classification dataset. Universe *models* can't be downloaded, only run through Roboflow's API, so we train our own.

## Slices
| Slice | Scope | Done when |
|---|---|---|
| 1 | **Plan 3 end to end.** `wall_analysis/hold_type.py`: crop each `HOLD` from the full photo (padded, outline drawn), pack the crops into numbered contact sheets, and make one Claude Haiku call with a structured-output schema. It runs in the background after `/detect`, the result is cached in Redis, `GET /hold-types/{id}` serves it, and the worker passes the picked holds' types to the prompt. Unit tests with a mocked client | A real photo gets types for all its holds, and they appear in the coaching prompt. AC 2, 6 and 8 hold. Token count and cost per photo measured |
| 2 | **The eval set and the eval script.** A labelling helper writes numbered crop sheets per capture for the human to label, plus `accuracy_checks/eval_hold_type.py`. Plan 3 is scored: Haiku with sheets vs full crops, plus Sonnet | Labels exist for about 10 captures (2–3 labelled twice). Baseline numbers for AC 3 and 4. The target is agreed |
| 3 | **Plan 4b: train the local classifier.** A dataset script turns the Roboflow / Kaggle boxes into crops with our label map. A Colab notebook trains the candidates (see Decisions: classifier models). Each is scored by the slice-2 eval | Each candidate's AC 3 numbers on the same labels. Weights stored where the backend can load them (`models/`, gitignored like `best.pt`) |
| 4 | **The local classifier in the backend,** behind the same interface as Plan 3 (a setting chooses `vlm` / `local` / `local+vlm`). Fine-tune on our own labelled holds and on the corrected Plan 3 labels. Try the **appearance-reuse candidate** (nearest neighbour over holds already classified; see Decisions). Choose between them or combine them using the eval | One configuration chosen on AC 1, 3 and 4. Latency on CPU measured |
| 5 | **App:** poll `/hold-types`, and show each hold's type on the photo (a label or icon per hold, "?" when unsure) | AC 5 |
| 6 | **Coaching check and docs.** The coaching comparison (AC 7), then `architecture.md`, `decisions.md` and `testing.md` | AC 7. Issue done |

If slices 3–4 can't beat the target: **fallback** to Roboflow Train on a Roboflow dataset (see Goal). If Plan 3 already meets the target cheaply, slice 4 may be cut to a recorded decision.

## Decisions
- **Detect, then classify: don't retrain YOLO with hold types** (2026-11-24, parked plan): the multi-class YOLO got confused. YOLO keeps finding holds, and a second stage names them from close-up crops.
- **Start before #41** (human, 2026-11-28): accuracy is measured within this issue (slice 2) against the human's labels. The coaching-eval criterion (AC 7) waits for #41, with a manual check until then.
- **Classify every hold, not only the picked ones** (human, 2026-11-28): the app shows types for every hold. Cost is kept down by: classifying once per photo in the background, contact sheets, Haiku first, skipping tiny or low-confidence detections, caching by photo, and a daily spend cap.
- **Build both Plan 3 and Plan 4b and compare them on the same labels** (human, 2026-11-28). Fallback: Roboflow Train.
- **Confirmed by the human (2026-11-28):**
  - All holds, in the background. Haiku first; Sonnet only for the picked holds, if the eval shows it's needed.
  - Latency target: types within **5 s** of `/detect` returning (AC 1).
  - Cost target: **≤ 0.3p per photo** if possible (AC 4).
  - Accuracy target: **at least 95% of shown types correct, excluding "?"** (AC 3). *Now over all holds; see "Slice 1 follow-ups".*
  - Dependencies approved: `roboflow` (dataset download), `torch.hub` / `timm` (DINOv2, ConvNeXt).
  - A **`macro`** type must exist: a very large hold that is still a hold, gripped directly. (The full list is below.)
- **Label list** (human, 2026-11-28): jug, crimp, rail, sloper, pinch, pocket, macro, jib, volume, other. Rail covers "edge" (a long edge, like a roof's). Crimp stays separate (small, hand-sized).
- **`docs/hold_types.md` is the hold identification table** (human, 2026-11-28). Any change to hold classification updates it in the same change (rule added to `CLAUDE.md`).
- **Classify volumes too, and separate macro from volume** (human, 2026-11-28). Macro face angles and what the coaching AI is told about macros are **#57**, not #43.
- ~~**Accuracy is measured on the shown types only:** ≥ 95% correct, excluding "?"~~ (human, 2026-11-28). *Replaced by "Slice 1 follow-ups": measured over all holds.*
- ~~**Coverage: at least 95% of holds get a type**, so no more than 5% are "?"~~ (human, 2026-11-28). *Replaced by "Slice 1 follow-ups": 100%.*
- **Double labelling** (human, 2026-11-28): the human labels about 10 captures, then 2–3 of them again a few days later without looking. Their agreement with themselves is the most the eval can show. Below 95%, tighten `docs/hold_types.md`, merge types that keep getting confused, or revisit the target.
- **Slice 1 choices** (human, 2026-11-28):
  - **A background job in the API** (`asyncio.create_task` after `/detect`, with the async Anthropic client). If it slows the API, it moves to a Celery task on its own queue.
  - `ANTHROPIC_API_KEY` is added to the `api` service in `docker-compose.yml`.
  - **No type restriction by detection class for now** (a VOLUME detection may come out as any type). We'll see how it goes in the slice-2 eval.
  - Approved: running the 15 field captures through Haiku to measure time and cost (estimated < 2p in total).
  - No daily spend cap yet; there's an on/off setting (`HOLD_TYPES_ENABLED`).
  - Speed: low effort and no thinking, a compact answer, one call per sheet in parallel. Cells are labelled with the detection `id`.
  - ~~**A failed sheet gives "?" for just its holds**~~ (human, 2026-11-28). *Replaced by "Slice 1 follow-ups": failed sheets get a retry pass.*
  - **15 holds per sheet** (measured 2026-11-28 on the 15 field captures: 100 per sheet gave p90 8.7 s, 30 gave 6.0 s, 15 gave 3.7 s). It stays within the contract's "at most 100".
  - **Skipping tiny or low-confidence detections is deferred:** every HOLD and VOLUME is classified (AC 1 coverage).
- **Slice 1 review fixes** (human, 2026-11-28: the reviewer's concerns 1–9): stale-pending → failed, bounded time per sheet, a call limit, a token limit per sheet, the photo freed after the sheets are built, the off switch passed through docker-compose, type2/unsure rules added to `docs/hold_types.md`, robust GET, and a TTL-keeping final write. The same-photo cache wasn't approved; it stays a suggestion.
- **Second review fixes** (human, 2026-11-28: all of them):
  - client disconnect ends the wait
  - a local cap on the wait
  - future or non-finite `started_at` reported as stale
  - late sheets skipped
  - any per-sheet exception gives "?"
  - docker-compose: `${HOLD_TYPES_ENABLED-1}` (so empty = off) and the `up -d` command
  - a best-effort `failed` on cancel, plus shutdown cleanup
  - a malformed `done` record can't 500 `/analysis`
  - test gaps
  - the eval uses the production client and can run photos in parallel (`--parallel`).
- **Slice 1 follow-ups** (human, 2026-11-28/29):
  - **No hold may show "?"**, on every hold, not only the picked ones: "we need to classify for coaching output." This replaces "a failed sheet gives ?", the 95% coverage target, and "abstain when unsure" (below).
  - **A retry pass** re-sends the sheets with untyped holds once. It costs extra only for retried sheets (about 0.01p each), and the normal case makes no extra calls.
  - **"unsure" is removed from the schema:** Haiku always gives its best guess plus a confidence, and coaching is told when a type's confidence is low (< 0.5).
  - **Shorter limits so the user never waits long:** 10 s per sheet in the first pass, 6 s for the retry, and `/analysis` waits at most 18 s after `/detect` (it was 20 s, no retry, and 30 s). The SDK's own retry is off. If Haiku can't keep within these limits, that's evidence for the local classifier (slices 3–4).
  - **The safety net in `/analysis` was dropped** (human): re-classifying untyped picked holds just before coaching would add to the user's wait and mean storing crops in Redis, for a rare case.
  - `MAX_CONCURRENT_CALLS` goes from 8 to 16.
  - A hard kill (`docker compose stop` after 10 s) is covered by the 60 s stale rule; no `stop_grace_period` change.
  - AC 3 is measured over all holds (agent's choice, delegated by the human), with accuracy by confidence band reported in slice 2.
  - **Review of the follow-ups** (human, 2026-11-29):
    - Fixed: an overall budget for the job (17 s, building the sheets included), because a 48 MP photo can take 2–9 s just to build its sheets.
    - Fixed: "Other" no longer says "or unclear", so it can't be used as a hidden "unsure". After the final review (human, 2026-11-29), its definition is descriptive only: "Anything that isn't one of the types above (e.g. a feature with no clear grip type)." The rule "use other only for a hold that really isn't another type, not one that's hard to tell" is in the classifier's `SYSTEM_PROMPT` only, because the definitions also go to coaching and to the labellers.
    - Fixed after the final review (human, 2026-11-29): the job's budget counts from `/detect`'s `started_at`; the eval uses the same 17 s budget by default; stale comments; the retry budget is worked out once. Concern 3 (its own message when building the sheets uses up the budget) is for slice 2.
    - Not chosen for now: a pause before retrying 429/529 errors, and not retrying errors that can't succeed; logging each sheet's failure reason; not retrying refusals.
- **Research and options considered** (2026-11-28; the human asked what a top professional would do):
  - **How specialists do it:**
    - Detect, then classify crops.
    - Define the labels (and their overlaps) before choosing a model.
    - Use model-assisted labelling (the model proposes, the human corrects).
    - Try options cheapest first: zero-shot vision model → frozen features + a linear classifier → fine-tuned classifier, and let the eval choose.
    - Abstain when unsure.
    - Report a per-class confusion matrix and macro-F1, holding out whole walls or sessions, not random holds.
  - **Option A (rejected):** ask the coaching call itself for the types. Cheapest, and it has the route context, but the types can't be shown in the app or measured, so it can't meet the done-when.
  - **Retraining YOLO with type classes (rejected):** it failed before; see the first decision.
  - **Option 4a (not for production):** run a Roboflow Universe model through Roboflow's hosted API.
    - Universe models' weights can't be downloaded (only datasets can), so the app would depend on Roboflow's service.
    - It's a multi-class detector, with the same weakness as above; its pricing and the model licences weren't found.
    - At most a baseline in the eval.
  - **CLIP / SigLIP zero-shot (rejected):** weak on fine-grained classes.
  - **The public datasets** are detection datasets from other gyms. Their labels don't match our list and their quality is unchecked, so they're a head start for Plan 4b, not the main data.
  - **How Plan 3 and 4b fit:** every corrected Haiku label becomes training data for Plan 4b. If the local classifier reaches the target, it can type every hold for free, with Haiku kept for the picked holds or dropped.
  - **Classifying every hold on demand** (only when the user opens a "show types" view) was rejected: the first look is slow, and coaching would need its own call; at about 0.1p per photo the saving isn't worth it.
  - **Cost estimate behind "every hold":** contact sheets of crops make ~200 holds about 8k input + 3k output tokens, about 0.2p on Haiku vs about 4p on Sonnet (Haiku 5.5 $0.10/$0.50, Sonnet 5.5 $2/$10 per million tokens). Measured: 0.097p mean.
- **The 95% target vs the labels:** a model can't be shown to be more accurate than the labels it's checked against. Borderline holds (small jug vs big crimp, sloper vs pinch) make some disagreement unavoidable, hence the double labelling. Note: 95% coverage together with 95% precision means about 90% of all holds correctly typed.
- **Same-photo cache (offered, not approved yet):** store the result under a fingerprint of the photo bytes plus its detections (and the classifier model), so a retried or repeated upload reuses the types with no API call and gives the same answer. About 20 lines.
- **Candidate for slices 3–4: reuse types across photos by appearance** (human, 2026-11-28). Embed each crop (DINOv2, as in Plan 4b) and reuse the type of a very close match among holds already classified or labelled. This is in effect a nearest-neighbour classifier. Measure it on the eval before using it. Risks:
  - similar-looking holds of different types
  - wall resets make old entries stale
  - privacy of a shared crop store (no user accounts yet)

  Matching by wall position (lining photos up, as in #38) isn't planned: it's heavy and fragile.
- **Classifier models for Plan 4b (proposed):**
  - **YOLO-cls** (Ultralytics, already a dependency; ImageNet-pretrained): the simplest to train on Colab and fast on CPU.
  - **DINOv2 ViT-S/14, frozen, plus a linear classifier:** the strongest choice on small datasets and the most robust to a change of gym. Loading it needs `torch.hub` (no new pip package; it downloads code from GitHub) or `timm` (a new dependency): to ask.
  - **Possibly later, a fine-tuned ConvNeXt-Tiny or EfficientNetV2 via `timm`,** if there's enough labelled data (new dependency: to ask).
  - Not recommended: CLIP / SigLIP zero-shot (weak on fine-grained classes), and multi-class YOLO detection (see above).
