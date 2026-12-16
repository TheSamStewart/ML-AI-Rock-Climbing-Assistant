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
  - `facing` (slice 2, human 2026-12-01): which way the hold's usable side faces as mounted: one of 8 directions, `up` (pulled down), `up-right`, `right`, `down-right`, `down` (undercling), `down-left`, `left`, `up-left`, or `none` (no single direction: most pinches, macros and jibs, and always volumes; 8 directions: human, 2026-12-06). See Decisions → "Type as mounted, then facing".
- **Fixed list** (human, 2026-11-28; the definitions are in `docs/hold_types.md`): `jug`, `crimp`, `rail`, `sloper`, `pinch`, `pocket`, `macro`, `jib`, `volume`, `other`.
  - **The type is how the hold climbs as mounted,** not the shape of the plastic (human, 2026-12-01).
  - Foothold vs handhold depends on the route, not the hold, so it's left to #47. Incut is #45, size #46. Orientation's labels and classifier output are here (slice 2). #44 scores it and decides how coaching uses it.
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
  - **Errors that can't succeed aren't retried** (slice 2, human 2026-11-29). A sheet whose first call failed with HTTP **400, 401, 403, 404, 413 or 422** (`anthropic.APIStatusError` with that `status_code`) is not sent again. Its holds stay untyped, and it counts in `failed_sheets` but not in `retried_sheets`. Every other failure is retried as before, including refusals, other 4xx/5xx codes, connection errors and exceptions that aren't API errors.
  - **A pause before retrying overload and connection errors** (slice 2, human 2026-11-29). A sheet whose first call failed with **429, 529 or any 5xx**, or with `anthropic.APIConnectionError` (which includes `APITimeoutError`), waits before its retry call:
    - The wait is the `retry-after` header in seconds when present and valid, otherwise `RETRY_PAUSE_S` (**0.75 s**). It's capped at `RETRY_PAUSE_MAX_S` (**2 s**).
    - It's also capped so that `MIN_CALL_SECONDS` plus `PAUSE_MARGIN_S` (**0.1 s**) of the sheet's retry time is still left, so the retry is still sent. Both caps apply to the default pause too.
    - The wait counts against that sheet's `RETRY_TIMEOUT_S` and the overall budget, never on top of them.
    - Other failures are retried with no wait.
  - **Each sheet's failure is logged** (slice 2, human 2026-11-29): one `WARNING` on the `wall_analysis.hold_type` logger per failed call. It names the pass (`first` or `retry`), the sheet's first id, the number of holds sent, and the error. Nothing is logged for a sheet that succeeds.

  **Overall budget** (review of the follow-ups, human 2026-11-29): `classify(image, detections, client, budget_s=None)`. When `budget_s` is given, it bounds the whole call from when `classify` starts, building the sheets included:
  - the first pass gets the smaller of `SHEET_TIMEOUT_S` and what's left of the budget. If nothing is left after building the sheets, no call is made, and `classify` raises `HoldTypeError` with a message saying that **building the sheets used up the budget**, with the seconds taken and the budget, instead of "every hold type sheet failed" (slice 2, final review concern 3).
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

### Contracts (for the Tester): slice 2, labelling
**`accuracy_checks/label_hold_types.py`** (dev only). It's a local labelling page served by Python's standard-library HTTP server on `127.0.0.1` (no new dependencies). The human labels one hold at a time with the keyboard.
- **Two passes:**
  - **Pass 1** is pre-filled with Haiku's answers, and the human corrects them. It writes `field_captures/<capture>/hold_types.json`.
  - **Pass 2** is blind: the page is sent no pre-fill. It writes `hold_types_2.json`.
  - Saving one pass never changes the other pass's file.
- **The label file:**
  ```json
  {"capture": "<folder name>", "pass": 1, "prefilled": true, "prefill_model": "claude-haiku-5-5",
   "updated_at": "<ISO 8601 UTC>", "complete": false,
   "holds": {"<id>": {"type": null, "type2": null, "flag": null, "prefill": "jug"}}}
  ```
  - `holds` has one key per `HOLD` / `VOLUME` detection id in `capture.json` (ids as strings), and no others. A hold not yet labelled has `type`, `type2` and `flag` all `null`.
  - `type` is one of `HOLD_TYPES` or `null`. `type2` is one of `HOLD_TYPES` other than `type`, or `null`. `type2` is `null` whenever `type` is.
  - `flag` is `null`, `"unclear"` (the human can't tell from the photo) or `"not_a_hold"` (a detection error). A flagged hold has `type` and `type2` `null`. Flagged holds are left out of accuracy and counted separately.
  - `prefill` is Haiku's `type` as shown in pass 1, kept so the eval can count how often the human changed it. In pass 2 it's always `null`, and `prefilled` is `false`.
  - `complete` is `true` when every hold has a `type` or a `flag`.
  - The pre-fill is copied into the file's `prefill` fields when the file is created, with `type` left `null`. The page shows the pre-fill as a suggestion, and `type` is set only when the human confirms it (Enter) or picks a type. Reopening a capture resumes from the file.
- `PASS_FILES = {1: "hold_types.json", 2: "hold_types_2.json"}`.
- `validate_holds(holds: dict, ids: list[int]) -> dict` normalises the page's answers to `{"<id>": {"type", "type2", "flag"}}`. There's no `prefill` key: the server keeps its own copy of the pre-fill, so the page can't change it.
  - Missing ids come back unlabelled, and so do missing keys in an entry: `{"type": "jug"}` gives `type2` and `flag` `null`.
  - Keys may be ints or strings.
  - It raises `ValueError` for:
    - an id not in `ids`
    - a `type` or `type2` not in `HOLD_TYPES`, or a `type2` equal to `type` or set without a `type`
    - an unknown `flag`, or a flag together with a type
- `load_prefill(result_path, ids) -> dict[int, str | None]` reads an `eval_hold_type` `result.json`. It always returns a dict with every id in `ids`, and never raises. A type not in `HOLD_TYPES`, a missing id, or a missing, unreadable or wrongly shaped file maps that id (or every id) to `None`.
- **The server** (answers to the Tester's questions, 2026-11-29):
  - `capture_folders(root: Path) -> dict[str, Path]` maps each folder name in `root` that has a `capture.json` to its path. This dict is the only set of capture names the server accepts.
  - `make_handler(captures: dict[str, Path], prefill_dir: Path, cache_dir: Path)` returns a handler class for `http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)`.
    - `prefill_dir/<capture>/result.json` is where pass 1's pre-fill comes from.
    - `cache_dir` holds the generated crops.
  - `GET /api/capture/<name>?pass=1|2` creates the pass's label file if it's missing, and returns `{"file": <the label file>, "ids": [...], "boxes": {"<id>": [x0, y0, x1, y1]}, "classes": {...}, "types": [...], "definitions": {...}, "macro_vs_volume": str}`. In pass 2, every `prefill` in `file` is `null`.
  - `POST /api/save/<name>?pass=1|2` with the body `{"holds": {...}}` (as for `validate_holds`):
    - On success it writes the file and returns 200 with `{"done", "total", "complete"}`. `done` counts holds with a type or a flag.
    - Invalid answers return 400 and leave the file unchanged.
    - A save before the file exists returns 409.
  - An unknown capture, a pass other than 1 or 2, or a path like `../x` returns 404.
  - `GET /api/captures` returns `{"captures": [{"name", "holds", "pass1", "pass2", "suggested_pass2", "has_prefill"}]}`. `pass1` and `pass2` are `null` when that file doesn't exist, and otherwise `{"done", "total", "complete"}`.
- **Saving:** every answer is saved at once, so closing the page loses nothing. The file is written atomically (a temp file, then a replace).

### Contracts (for the Tester): slice 2, scoring
**`accuracy_checks/hold_type_metrics.py`** (pure functions):
- `truth_from_labels(label_file: dict) -> (truth, other)`
  - `truth` is `{int id: (type, type2)}` for each hold with a `type` in `HOLD_TYPES`. A `type2` that isn't in the list, or that equals `type`, becomes `None`.
  - `other` is a `Counter` of the holds left out: `"unclear"`, `"not_a_hold"` and `"unlabelled"`.
- `predictions_from_result(result: dict) -> {int id: {"type", "confidence"}}`, from a `classify()` result. A type not in `HOLD_TYPES` becomes `None`.
- `score(truth, pred) -> dict` covers only the holds in `truth`:
  - **`accuracy`** (the headline): a prediction is correct when it equals the human's `type` **or** `type2`. **`accuracy_strict`**: it must equal `type`.
  - A missing prediction, or a `None` type, counts as wrong and lowers **`coverage`** (the share of holds with a predicted type).
  - **`other_rate`**: the share of holds predicted `other`.
  - **`per_class`**: for each type that appears in the human labels or the predictions, `{precision, recall, f1, support, predicted}`. **`macro_f1`** is the mean F1 over those types.
    - These use the human type the prediction matched. A prediction of the human's `type2` counts as a hit on `type2`; a prediction that matched neither counts against `type`.
    - Precision is `None` when the type was never predicted, and recall is `None` when it never occurs in the labels. When either is missing, F1 is 0.
  - **`confusion`**: `{human type the prediction matched (as in per_class): {predicted type or "?": count}}`. A `type2` that's never matched doesn't appear, and gets no `per_class` row.
  - **`bands`**: accuracy by confidence (lenient, as `accuracy`), `{band: {"n", "accuracy"}}`. The bands are `0-0.5`, `0.5-0.8` and `0.8-1` (low end included). A missing confidence, or no prediction, goes in `"none"`. Only bands with at least one hold appear.
  - `accuracy`, `coverage` and `other_rate` are `None` when `truth` is empty.
- `agreement(a: {id: type or None}, b: {id: type or None}) -> {"n", "agree", "rate"}` covers the ids whose type isn't `None` in both. `rate` is `None` when there are none. Ids in only one of the two are ignored.

**`accuracy_checks/eval_hold_type.py`:**
- `--config`:
  - `haiku-sheets`: production `classify`, the default
  - `haiku-crops`: Haiku 5.5, one 400 px crop per hold, 15 per call
  - `sonnet-crops`: Sonnet 5.5, with the same crops; it uses `thinking: {"type": "between_tools"}`, because Sonnet 5.5 rejects `disabled`
- Each config saves to its own temp folder.
- `--score-only` re-scores saved answers with no API calls.
- `--compare DIR` reports run-to-run agreement.
- After each run, the eval prints:
  - the score against pass 1
  - how often the human kept Haiku's pre-fill
  - ~~where pass 2 exists: the score against the blind pass 2, the human's agreement between pass 1 and pass 2, and the model's accuracy against each pass on those captures (the anchoring check)~~ Removed in slice 3 with pass 2 (dropped 2026-12-10). The eval skips the re-shots 173256 and 173344, and counts a capture as labelled only when it has a typed hold.

### Contracts (for the Tester): slice 2, facing and turned scoring
Added 2026-12-10 (AC 3: turned holds reported separately; facing reported, its target set in #44).

**`accuracy_checks/hold_type_metrics.py`** (pure functions; `truth_from_labels`, `predictions_from_result` and `score` are unchanged):
- `orientation_from_labels(label_file: dict) -> (facings, turned)`
  - `facings` is `{int id: facing}` for each hold with a `type` in `HOLD_TYPES` other than `volume`, and a `facing` in `FACINGS`. Volumes are left out because their facing is always `none` by rule, so scoring them would inflate the result.
  - `turned` is the `set` of int ids with a `type` in `HOLD_TYPES` and `turned` true.
  - Flagged and untyped holds appear in neither. A typed hold with no facing (an older file, or half-labelled) is left out of `facings`, but is in `turned` if ticked, because the type split doesn't need a facing (agent's choice, 2026-12-10, after the Tester's question).
- `facings_from_result(result: dict) -> {int id: facing or None}`, from a `classify()` result's `types`: one key per entry with an int id, untyped ones included. A facing not in `FACINGS`, or a missing one, becomes `None`.
- `score_facing(truth: {id: facing}, pred: {id: facing or None}) -> dict` covers only the holds in `truth`:
  - **`accuracy`**: the prediction equals the human's facing.
  - **`within_45`**: exact, or both are directions (not `none`) one 45° step apart round the circle. `up` and `up-left` are one step apart (the circle wraps). `none` only matches `none`.
  - A missing or `None` prediction is wrong for both.
  - **`confusion`**: `{human facing: {predicted facing or "?": count}}`.
  - `n`; `accuracy` and `within_45` are `None` when `truth` is empty.

**`accuracy_checks/eval_hold_type.py`:** after the pass 1 type score, it also prints:
- the facing score against pass 1 (exact, within 45°, and the confusion table);
- the type accuracy (lenient, as `score`) on the holds the human ticked "turned", and on all the other typed holds.

### Contracts (for the Tester): slice 3, label mapping
Added 2026-12-10; see Decisions → "Slice 3 labelling plan". Slice 4's merge script maps each source's classes with this table. Matching is case-insensitive. **Status:** `exact` = used as is; `flagged` = used, and a sample goes to the human to check; `dropped` = not used for type training.

| Source | Source class | Our type | Status |
|---|---|---|---|
| CVAT (`Hold` → `Grip-Type`) | Jug, Crimp, Sloper, Pinch, Pocket, Jib | same name | exact |
| CVAT (`Hold` → `Grip-Type`) | Edge | rail | exact (human, 2026-12-11; was flagged) |
| CVAT (label) | Macro | macro | exact |
| CVAT (label) | Volume | volume | exact |
| CVAT (label) | Unknown | none | dropped (like "can't tell") |
| CVAT (label) | start_tag, Downclimb, Skip | none | dropped (not holds) |
| university-of-maine/rock-climbing | Jug, Crimp, Sloper, Pinch, Pocket | same name | exact |
| university-of-maine/rock-climbing | Edges | rail | flagged |
| university-of-maine/rock-climbing | Foothold, Hand-holds | none | dropped |
| capstone hold-classification | jug, crimp, sloper, pinch, pocket | same name | exact |
| capstone hold-classification | foot | none | dropped |
| patrick climbingholddetection | Jug, Crimp, Sloper, Pinch, Pocket | same name | exact |
| personal clinbingholdtype | Jug, Crimp, Sloper, Pinch, Pocket | same name | exact |
| personal clinbingholdtype | Foothold, Other | none | dropped |
| field captures (`hold_types.json`) | the human's `type` / `type2` | same | exact |
| every Roboflow COCO file | category 0 (named after the dataset: `climbing-holds`, `climbing-holds-Eg3x`, Maine's first `Hand-holds`) | none | dropped (not a type) |

A source class not in this table is an error: the merge script stops rather than guess (added 2026-12-11).

**Left out of the dataset** (2026-12-11), so leave-one-wall-out doesn't leak: the re-shots 173256 and 173344 (same wall as 173154), and `training_8` (= `training_17`).

**Facing:**
- **Fine scale** (field captures): the 9 `FACINGS`.
- **Coarse scale:** `up`, `side`, `down`, `none`. From the fine scale: `up-left`, `up`, `up-right` → `up`; `left`, `right` → `side`; `down-left`, `down`, `down-right` → `down`; `none` → `none`.
- **CVAT `Orientation`:** `Upward` → `up`; `Side (opens left or right)` → `side`; `Downward (under cling)` → `down`; `Wrapped (Gaston)` → `side` (2026-12-11; was `none`). A CVAT `Volume` is always `none`; a CVAT hold with no `Orientation` has no facing.
- **Public sources have no facing.** Images from rotated or flipped copies (the train splits of patrick and clinbingholdtype) are never used for facing.

### Contracts (for the Tester): slice 4a, definitions, dataset and first classifier
Added 2026-12-11; see Decisions → "Slice 3 follow-ups" and "Slice 4 plan". Where this differs from the slice 2 contracts, this one wins.

**`wall_analysis/hold_type_defs.py`** (word for word from `docs/hold_types.md`, as before):
- `HOLD_TYPES = ("jug", "crimp", "rail", "sloper", "pinch", "pocket", "macro", "jib", "volume")`: `other` is gone, from the doc's table too.
- `FACINGS` is unchanged (8 directions clockwise from up, then `none`).
- `PINCH_AXES = ("vertical", "horizontal")` and `PINCH_AXIS_DEFINITIONS = {axis: text}`, the rows of the doc's "Pinch axis" table (`Vertical`, `Horizontal`). A pinch's facing is one of `PINCH_AXES`, never one of `FACINGS`.
- `FACING_PINCHES`, `FACING_MACROS`: the doc's **Pinches:** and **Macros:** rules (a macro's facing is always `none`, like a volume's).

**Facing rules by type** (the labeller, `parse_answer` and the scoring all follow these):
- `pinch`: one of `PINCH_AXES`.
- `macro` and `volume`: always `"none"`.
- every other type, `jib` included: one of `FACINGS`.

**`wall_analysis/hold_type.py`:**
- `ANSWER_SCHEMA`'s facing enum is `[*FACINGS, *PINCH_AXES]`.
- `SYSTEM_PROMPT` contains each pinch axis's definition, `FACING_PINCHES` and `FACING_MACROS`.
- `parse_answer`: a pinch's facing is kept only if it's in `PINCH_AXES`, and any other type's only if it's in `FACINGS`; otherwise `None` (the type stands). `macro` and `volume` always get `"none"`.

**`accuracy_checks/hold_type_metrics.py`:**
- `score` no longer has `other_rate`.
- `orientation_from_labels`: `facings` leaves out `volume`, `macro` and `jib` (jib facings stay in the label files but aren't scored, human 2026-12-11). A pinch is included only with a facing in `PINCH_AXES`; other types only with one in `FACINGS`.
- `facings_from_result` accepts `FACINGS` and `PINCH_AXES`; anything else becomes `None`.
- `score_facing`: an axis matches only the same axis; `within_45` for an axis is exact only.

**`accuracy_checks/label_hold_types.py`:**
- `validate_holds` raises `ValueError` for a pinch whose facing isn't `null` or in `PINCH_AXES`, a non-pinch whose facing is in `PINCH_AXES`, and a `macro` whose facing isn't `null` or `"none"` (like a volume).
- A hold with a type and a facing that breaks these rules counts as not done (it needs relabelling).
- The page has V (vertical) and H (horizontal) for pinches, and sets a macro's facing to none, as it does for a volume.
- `capture_folders` leaves out the re-shots (`2026-11-18_173256_39de9e4b`, `2026-11-18_173344_*`).
- **Pass 2 is gone** (human, 2026-12-11, moved forward from the 4b rebuild). There's one label file, `hold_types.json` (`LABEL_FILE`); new files have no `"pass"` key. `new_label_file(capture, ids, prefill)`, `open_label_file(folder, prefill_dir)`, `progress(folder, only=None)`. The `?pass=` query is gone from `GET /api/capture/<name>` and `POST /api/save/<name>`. `GET /api/captures` rows are `{"name", "holds", "progress", "relabel", "has_prefill"}`.
- **The relabel list** (human, 2026-12-11: "only the holds I need to label"): `field_captures/relabel.json` is `{"<capture>": [ids]}`. `relabel_ids(root)` reads it (`{}` when missing). `make_handler(captures, prefill_dir, cache_dir, root=CAPTURES)` reads the list from `root`. `progress(folder, only=ids)` counts just those holds. `GET /api/captures` gives each capture's `relabel` progress (`null` when it has none listed), and `GET /api/capture/<name>` adds `"relabel_ids"`. The page offers a "Relabel them" button that steps through only the listed holds, capture by capture; saving still sends every hold, so the rest of the file is unchanged.

**`accuracy_checks/eval_hold_type.py`:** `RESHOTS` holds full folder names, and the eval prints which folders it skipped.

**`training/hold_dataset.py`** (new, dev only; pure functions plus a `main`):
- `map_class(source: str, name: str) -> (type | None, status)` follows the "slice 3, label mapping" table. `source` is one of `"cvat"`, `"maine"`, `"capstone"`, `"patrick"`, `"clinbing"`; `name` is matched case-insensitively. `status` is `"exact"`, `"flagged"`, `"dropped_hold"` (a hold with no usable type: Unknown, Foothold, foot, Other, Maine's `Hand-holds`) or `"not_a_hold"` (start_tag, Downclimb, Skip, a COCO category 0). An unlisted name raises `ValueError`.
  - The full signature is `map_class(source, name, category_id=None)`. For a COCO file the caller passes the category id: id 0 is always `"not_a_hold"`, whatever its name. Maine's `Hand-holds` with any other id (or none) is `"dropped_hold"`.
- `coarse_facing(facing: str | None) -> str | None`: the fine → coarse table in "slice 3, label mapping"; a pinch axis stays itself; `None` and unknown values give `None`.
- `cvat_facing(orientation: str | None, our_type: str) -> str | None`: `Upward` → `up`, `Side (opens left or right)` → `side`, `Downward (under cling)` → `down`, `Wrapped (Gaston)` → `side`; `volume` and `macro` → `none` whatever the orientation; `pinch` → `None` (CVAT orientations don't say the axis); a missing or unknown orientation → `None`.
- `relative_sizes(boxes: list[[x0, y0, x1, y1]]) -> list[float]`: each box's size `sqrt(w·h)` divided by the median size of all the boxes in the photo. A single box gives `1.0`. A box with zero or negative width or height raises `ValueError`. The caller passes every box in the photo that is a hold (`exact`, `flagged` or `dropped_hold`), not `not_a_hold` ones.
- `square_crop_box(box, width, height, pad=0.15) -> [x0, y0, x1, y1]` (ints): a square centred on the box, side `max(w, h) · (1 + 2·pad)`, shifted to stay inside the image where it fits, and clipped where it doesn't (so it stays inside `0..width`, `0..height`).
- `roboflow_stem(filename: str) -> str`: the original image name before Roboflow's `.rf.<hash>` suffix (`"IMG_12_jpg.rf.abc.jpg"` → `"IMG_12_jpg"`); a name without the suffix is returned without its extension.
- `group_folds(groups: list[str], k: int) -> list[int]`: a fold number in `0..k-1` per item, the same for every item in a group; with at least `k` groups, every fold is used. Deterministic.
- **The merged dataset** (`main`, run as `uv run python -m training.hold_dataset`) writes `datasets/merged/holds.jsonl`, one record per hold with a usable type (`exact` or `flagged`):
  `{"id", "source", "image", "box", "group", "licence", "type", "type2", "facing", "facing_coarse", "facing_ok", "label_source", "detector_class", "rel_size"}`
  - `id` is unique; `image` is relative to `backend/`; `box` is in pixels.
  - `group` is the photo a hold must be tested with: the capture folder, the CVAT image name, or `<source>/<roboflow_stem>` (so a public image's rotated and flipped copies share a group).
  - `label_source` is `"human"` (field captures, and CVAT `exact`) , `"mapped"` (public `exact`) or `"flagged"`.
  - `facing_ok` is false for public sources, so facing is only trained on human facings.
  - `detector_class`: the detection's `class_name` for field captures; `VOLUME` for a CVAT `Volume`, otherwise `HOLD`.
  - `rel_size` is `null` for `clinbing`, whose images are already crops (no photo to compare with).
  - Left out: the re-shots, `training_8`, and any image whose 32×32 greyscale thumbnail correlates at 0.97 or more with an image already kept from an earlier source (an 8×8 hash gave only false matches; the closest different photos reached 0.87) (order: field, cvat, maine, patrick, capstone, clinbing). The counts kept and left out are printed per source and type.

**`training/dino.py`** (new, dev only): DINOv2 ViT-S/14 (`torch.hub`, approved 2026-11-28) embeds each record's `square_crop_box` crop at 224 px (cached by record id), then a linear layer on [embedding, log `rel_size`, `detector_class`] predicts `type` and `facing_coarse`.
- Trained on CVAT `human` labels only (v1). Scored with `group_folds` (5 folds by photo) on CVAT, and on the 11 labelled field captures with `hold_type_metrics.score` (type) and coarse facing, next to Haiku's saved answers on the same holds, coarsened the same way.
- Writes `datasets/merged/prelabels_v1.jsonl`: per record `{"id", "type", "type_p", "facing_coarse", "facing_p", "disagrees"}`, using out-of-fold predictions for CVAT so `disagrees` isn't memorised. Weights go to `backend/models/` (gitignored).
- Tests use made-up embeddings; anything needing the downloaded model is marked `slow`.

### Contracts (for the Tester): slice 4b, review fixes and the grid review page
Added 2026-12-11; see Decisions → "Slice 4b/4c plan" and the slice 4a entry's reviewer concerns. Where this differs from the slice 4a contract, this one wins.

**`training/hold_dataset.py`:**
- **Record ids name the crop, not its position** (fix 1). `box_key(image, box) -> str` is `"<image>#x0,y0,x1,y1"`, each value with one decimal (`"cvat/a.jpg#1.0,2.5,30.0,40.0"`). A CVAT or public record's `id` is `box_key(image, box)`, so adding, removing or reordering other outlines in the photo doesn't change it. A field record's `id` stays `"<image>#<detection id>"`. Two outlines with the same box in one photo are one hold: the first is kept.
- `square_crop(im, box, size, pad=0.15) -> PIL.Image` (fix 12): the `square_crop_box` region at `size × size`. When the photo edge clips the square (it isn't square), the rest is padded with `FILL` (`(124, 116, 104)`, ImageNet's mean colour), centred, never stretched: the hold keeps its aspect ratio.
- `match_detector_classes(boxes, det_boxes, det_classes, min_iou=0.5) -> list[str]` (fix 5): per box, the class of the detection box with the highest box IoU, or `"HOLD"` when that IoU is below `min_iou`, or there are no detections. An empty `boxes` gives `[]`.
- **CVAT `detector_class`** comes from the detector, not the label: `datasets/cvat/detections.json` (tracked; `{image name: [{"box": [x0, y0, x1, y1], "class": "HOLD" | "VOLUME"}]}`, pixels of the upright photo) is made once with `best.pt` and read after that, so the build runs without the weights.
- `duplicate_groups(groups, thumbs, kept) -> set[str]` (fix 6): `thumbs` is `(n, 1024)` unit thumbnails, one per photo, `kept` `(m, 1024)` from earlier sources. A group is returned when **any** of its photos correlates (dot product) at `DUPLICATE_CORRELATION` (0.97) or more with any kept photo, and then all of that group's photos are left out. Empty `kept` gives an empty set.
- **`occluded`** (fix 13) is a new record field: CVAT's flag as a bool; `null` for other sources.
- `open_flags(review, id) -> list[str]`: the hold's flags still to act on, in stored order. A `"type"` flag is closed by a correction with a `"type"` key; a `"direction"` flag by a correction whose `"facing"` is not `null`; an `"outline"` flag is never closed here (fixing the outline in CVAT changes the box, so the id).
- `apply_review(records, review) -> list[dict]`: `review` is `{"seen": [ids], "flags": {id: [flags]}, "corrections": {id: {"type"?, "facing"?}}}` (any key may be missing). Per record:
  - a correction with type `"not_a_hold"` removes the record;
  - a correction's `"type"` replaces `type`, sets `type2` to `null` and `label_source` to `"human"`;
  - a correction's `"facing"` (may be `null`, meaning unknown) replaces `facing_coarse` and sets `facing_ok` true;
  - `flags` is `open_flags`; `reviewed` is true when the id is in `seen` or has a correction.
  - Records with no review entry are unchanged apart from `flags: []` and `reviewed: false`. The input list isn't modified.
- `build()` applies `datasets/review/review.json` (when present) with `apply_review`.
- Fix 14: a `clinbing` image's size is read from the EXIF-upright image.

**`training/dino.py`** (fixes 2, 7, 8, 9, 10). `COARSE = ("up", "side", "down", "none")`, `NO_FACING = ("jib", "macro", "volume", "pinch")`.
- `train_linear(x, y, n_classes, steps=300, seed=0) -> head` (a dict with `"mean"`, `"std"`, `"layer"`): softmax regression on standardised features, each class weighted by `len(y) / (n_classes · its count)` (0 for an absent class). Seeded: two calls with the same inputs give the same predictions. A feature whose training standard deviation is 0 gets std 1 (so a constant feature can't blow up at prediction).
- `predict(head, x) -> (n, n_classes)` probabilities; each row sums to 1.
- `apply_rules(types, facings) -> facings`: `macro` and `volume` → `"none"`, `pinch` → `None`, others unchanged.
- `facing_mask(types, facings) -> bool array`: true where the type isn't in `NO_FACING` and the facing is in `COARSE`.
- `fit(x, types, facings) -> (type head, facing head)`: the type head on every row; the facing head only on `facing_mask` rows.
- `run(heads, x) -> [{"type", "type_p", "facing_coarse", "facing_p"}]`: `type_p` is the top type probability; `facing_coarse` follows `apply_rules`; `facing_p` is `None` for `macro`, `volume` and `pinch` (a rule, not the head, set it).
- `out_of_fold(x, types, facings, groups, k=5) -> list`: `run`'s output per row, each from heads fitted on the rows of the other `k − 1` folds (`group_folds`), so no row is predicted by a model trained on its group.
- `features(records, emb)`: `[emb, log rel_size (0 when null), detector_class == "VOLUME"]`.
- Embeddings are cached by `box_key` in a file whose name carries the crop settings (`embeddings_dinov2_vits14_sq224.npz`).
- `main` trains on CVAT `human` records without an open `"type"` or `"outline"` flag, and treats an open `"direction"` flag's facing as unknown. It scores Haiku only on captures with saved answers, labelled as the slice 2 prompt, next to DINOv2 on the same captures.

**`training/review_grid.py`** (new, dev only; stdlib server on 127.0.0.1, default port 8770). `FLAGS = ("type", "direction", "outline")`, `FIX_LISTS = ("type", "direction", "pinch_axis")`, `PUBLIC = ("maine", "patrick", "capstone", "clinbing")`, `SAMPLE = 250`, `SCREEN = 50`.
- `review_set(records, n=250, seed=0) -> list`: every `cvat` record, plus `min(n, available)` random records from each public source. The same inputs give the same sample, and one source's sample doesn't change when another source's records change. `field` records are never included (they're the test set).
- `empty_review()`, `load_review(path)`: a missing file gives `{"seen": [], "flags": {}, "corrections": {}}`; missing keys are filled.
- `current(record, review) -> (type, facing)`: the correction's `"type"` / `"facing"` where present, else the record's `type` / `facing_coarse`.
- `facing_ok(type, facing) -> bool` (the coarse rules): `None` always passes; `pinch` takes only `PINCH_AXES`; `macro` and `volume` only `"none"`; others only `COARSE`.
- `screen(holds, prelabels, review, source, type, size=50) -> list`: unseen holds of that source whose `current` type is `type`. Ordered: holds whose pre-label type differs first, highest `type_p` first; then the rest by `image`, then `id`. At most `size`. `prelabels` is `{id: {"type", "type_p", ...}}`; a hold with no pre-label counts as agreeing.
- `submit_screen(review, ids, flags, allowed)`: adds `ids` to `seen` (no duplicates) and sets each id's flags to its entry in `flags` (deduplicated, in `FLAGS` order), removing the entry for an id with none. `ValueError` when an id isn't in `allowed`, a `flags` key isn't in `ids`, or a flag isn't in `FLAGS`.
- `correct(review, record, hold_type=None, facing=None)`: stores the hold's correction (merged with any earlier one).
  - `hold_type == "not_a_hold"` replaces the correction with `{"type": "not_a_hold"}`.
  - Otherwise, a type not in `HOLD_TYPES`, or neither argument, raises `ValueError`; so does a facing that fails `facing_ok` for the new (or current) type.
  - With no facing given: a new `macro` / `volume` gets `"none"`; a current facing the type's rules don't allow becomes `None` (unknown), e.g. a jug facing `up` corrected to `pinch`.
- `fix_list(holds, review, name) -> list`, ordered by `image`, then `id`: `"type"` and `"direction"` are holds with that open flag; `"pinch_axis"` is `cvat` holds whose `current` type is `pinch` and facing isn't in `PINCH_AXES`. Another name raises `ValueError`.
- `export(holds, review, out, tiles) -> {flag: count}`: per flag, `out/<flag>/` is emptied and refilled with each hold with that open flag: its crop (`tile_name(id)`) and `list.json` = `{"flag", "photos": {image: count}, "holds": [{"file", "id", "source", "image", "box", "type", "facing_coarse"}]}`.
- `summary(holds, review)`: per source (`cvat`, then `PUBLIC`), `total`, `seen`, the count per flag, `type_flag_rate` (type flags / seen, `null` when none seen) and per type `{type, total, unseen}`; plus `fix`: the length of each fix list.
- `make_handler(holds, prelabels, review_path, tiles)`: `GET /api/summary`, `GET /api/screen?source=&type=`, `GET /api/fix?list=`, `GET /tile/<name>` (only names inside `tiles`), `POST /api/screen {"ids", "flags"}`, `POST /api/correct {"id", "type"?, "facing"?}`. A bad request is a 400 with `{"error"}`, and nothing is saved. Every successful POST writes `review_path` straight away.

### Contracts (for the Tester): slice 4b, reviewer fixes
Added 2026-12-16 (human: fix all 12 of the 4b reviewer's concerns). Where this differs from the "slice 4b" contract above, this one wins.

**`training/hold_dataset.py`:**
- `FLAGS = ("type", "direction", "outline")` and `CROP_PAD = 0.15` live here (`review_grid.FLAGS` is the same tuple). `square_crop_box`'s and `square_crop`'s default `pad` is `CROP_PAD`.
- `fit_square(crop, box, size, pad=CROP_PAD) -> PIL.Image` (concern 3): `crop` is a `square_crop_box` crop, possibly clipped by the photo edge. It's scaled by `size / side`, where `side = max(box w, box h) · (1 + 2·pad)` is the **full** square's side before clipping. It's centred on a `size × size` `FILL` RGB image, each side capped at `size` (at least 1 px). So a hold whose box fills its photo has the same scale as one with margin all round, and isn't enlarged: e.g. a 100×60 photo with box `[0, 0, 100, 60]` at size 130 gives the photo 100×60 px in the middle, `FILL` round it.
- `square_crop(im, box, size, pad)` is `fit_square(im.crop(square_crop_box(box, *im.size, pad)), box, size, pad)`.
- `FACINGS = ("up", "side", "down", "none", "vertical", "horizontal")`.
- `check_review(review, ids: set[str]) -> list[str]` (concern 7): `ValueError` when a correction's `"type"` isn't in `HOLD_TYPES` or `"not_a_hold"`, a correction's `"facing"` isn't in `FACINGS` or `null`, or a hold's flags aren't all in `FLAGS`. Returns, sorted, the ids in `seen`, `flags` or `corrections` that aren't in `ids` (orphans, e.g. an outline moved in CVAT). Any key of `review` may be missing. `build()` calls it before `apply_review` and prints the orphans' count.
- `datasets/cvat/detections.json` has a `"_model"` key (concern 4): the first 16 hex digits of the SHA-256 of the `best.pt` that made it. When `best.pt` is present and its hash differs, every CVAT photo is detected again. Photos missing from the file are detected and added; without `best.pt` that raises `FileNotFoundError` naming the count. Without `best.pt` and with every photo present, the file is used as it is.
- `build()` skips a source with no photos (concern 9).

**`training/dino.py`:**
- `train_linear`: a feature whose training standard deviation is `≤ 1e-6` gets std 1 (concern 8; was exactly 0).
- `EMBEDDINGS` is `embeddings_dinov2_vits14_fit224_pad0.15.npz` (concern 11). After `embed(records)`, the cache file holds only those records' crops.
- `VERSION = "v1b"`; `PRELABELS` is `datasets/merged/prelabels_v1b.jsonl`, `WEIGHTS` `models/hold_head_v1b.pt` (concern 12). Each later version gets its own names.

**`training/review_grid.py`:**
- `review_set` (concern 1): from each public source, the `min(n, available)` records with the lowest `sha1(f"{seed}:{id}")` hex digest. So removing one record from a source changes at most one of that source's `n` (the next-lowest takes its place), and adding one changes at most one. The other "slice 4b" properties still hold.
- `correct` (concerns 2, 6), on top of the "slice 4b" rules:
  - With no facing given, a hold whose `current` type was `macro` or `volume` corrected to another type gets facing `None` (unknown): its `"none"` came from the type, not the hold.
  - `facing="unknown"` stores `"facing": null` and removes the hold's `"direction"` flag (its other flags stay; an empty list removes the entry). It's allowed for every type.
- `unflag(review, id, flag)`: removes `flag` from the hold's flags; an empty list removes the entry; a hold without that flag is unchanged. A flag not in `FLAGS` raises `ValueError`.
- `FIX_LISTS = ("type", "direction", "pinch_axis", "outline")`. `fix_list(..., "outline")` is holds with an open `"outline"` flag, by `image` then `id`.
- `summary`'s `type_flag_rate` (concern 10): holds seen with a `"type"` flag, **less** those whose correction's `"type"` equals the record's own `type` (a mis-click, confirmed right), over holds seen. `flags` still counts every flag.
- `TILES` is `datasets/merged/tiles_fit`; tiles are made with `fit_square` (concern 3). `main` deletes tiles of holds no longer under review (concern 11).
- Server (concern 5):
  - `POST /api/unflag {"id", "flag"}`, answered like `/api/correct` (the hold's view).
  - A request body whose ids aren't strings (a `TypeError`) is a 400.
  - A change is applied to a copy and kept only once `review_path` is written. If the write fails (`OSError`), the answer is a 500 with `{"error"}` and the page's state is unchanged.
  - If `review_path` changed on disk since this handler last read or wrote it (another review page), a POST is refused with 409 `{"error"}`, and nothing is saved.
- Page: a failed request or no answer shows an alert; the fix view's `U` stores facing unknown; the end of a fix list returns to the index; the outline list's `O` removes the flag.

### Contracts (for the Tester): slice 4b, reviewer fixes round 2
Added 2026-12-16 (human: "fix all" of the second review's 10 concerns). Where this differs from the two sections above, this one wins.

**`training/hold_dataset.py`:**
- `apply_review` (concern 1): every output record gets `type_original`, its `type` before the review. A `"not_a_hold"` correction **no longer removes the record**: it becomes `type: "not_a_hold"`, `type2: null`, `label_source: "human"`, like any type correction. So the review sample and its error rate don't shift when the dataset is rebuilt. Training leaves those records out (`dino.main` trains only on types in `HOLD_TYPES`).
- `open_flags`: a `"direction"` flag is also closed by a correction with `"facing_unknown": true`.
- `COARSE = ("up", "side", "down", "none")` lives here (`dino.COARSE` is the same tuple). `FACINGS` is renamed `CORRECTION_FACINGS = (*COARSE, *PINCH_AXES)` (concern 8; `hold_type_defs.FACINGS` is a different list). `check_review` uses it.
- `fit_square` (concern 3): a crop side within 1 px (inclusive: each end of `square_crop_box` rounds) of the full square's side (`max(box w, box h) · (1 + 2·pad)`) is scaled to exactly `size`. So an unclipped crop fills the output with no `FILL` strip. Other sides are as before.
- `MODEL_PATH` (concern 4): `Path(os.getenv("MODEL_PATH", BACKEND / "models" / "best.pt"))`, the same file `wall_analysis.detection` uses. `_cvat_detections` uses it without importing that module, unless it has photos to detect. It prints a line when it re-detects every photo (the model changed) or detects missing ones.

**`training/dino.py`:**
- `train_linear` (concern 5): a feature's std is replaced by 1 when it is `≤ 1e-6 · max(1, |mean|)` (the column's training mean). So a constant column of 123.456 (float32 std ~2e-5) gets std 1, and a real feature keeps its std.
- `embed` deletes other `embeddings_dinov2_vits14_*.npz` files beside `EMBEDDINGS` (caches made with other crop settings).

**`training/review_grid.py`:**
- `correct` (concern 2):
  - `facing="unknown"` stores `"facing": null, "facing_unknown": true` and **no longer removes the direction flag** from `flags`; `open_flags` treats it as closed. Any later facing correction or rule-set facing removes `facing_unknown`.
  - With no facing given, a hold whose `current` type was `macro` or `volume`, corrected to a type not in `dino.NO_FACING`, also gets a `"direction"` flag added (in `FLAGS` order, once). So the direction pass asks for its facing.
- `fix_list(..., "pinch_axis")` leaves out holds whose correction has `"facing_unknown": true`.
- `summary`'s `type_flag_rate` compares a correction's type with the record's `type_original` (its `type` when there's no `type_original`).
- Server (concern 6):
  - Only an `OSError` from the save itself gives the 500.
  - The handler takes the file's mtime **before** reading it.
- Page: the pre-label is labelled "model:" (concern 7). The response keys `v1` and `v1_p` are unchanged.

### Contracts (for the Tester): slice 2, orientation
Added 2026-12-01; see Decisions → "Type as mounted, then facing" and "Slice 2 orientation: how".

**`wall_analysis/hold_type_defs.py`** (re-exported by `hold_type`), word for word from `docs/hold_types.md`:
- `FACINGS = ("up", "up-right", "right", "down-right", "down", "down-left", "left", "up-left", "none")`, in that order: the 8 directions clockwise from up in 45° steps, then `none` (changed 2026-12-06 from 4 directions; see Decisions → "Facing: 8 directions").
- `FACING_DEFINITIONS`: `{facing: text}`, the rows of the doc's Facing table (`Up`, `Up-right`, `Right`, `Down-right`, `Down`, `Down-left`, `Left`, `Up-left`, `None`), in `FACINGS` order.
- `AS_MOUNTED`: the doc's **As mounted:** rule. `FACING_BETWEEN`: the doc's **In between:** rule. `FACING_VOLUMES`: the doc's **Volumes:** rule. (`FACING_DIAGONAL` is gone.)

**`wall_analysis/hold_type.py`:**
- `SYSTEM_PROMPT` says the crops are upright as on the wall, and contains `AS_MOUNTED`, each facing's definition, `FACING_BETWEEN` and `FACING_VOLUMES`.
- `ANSWER_SCHEMA`: each hold has `facing`, an enum of `FACINGS`, and it's required. The properties are, in order, `id`, `facing`, `type`, `type2`, `confidence`, so the model gives the facing before the type.
- `parse_answer`: each entry also has `"facing"`. It's a value in `FACINGS`, otherwise `None`, and always `None` when `type` is `None`. When `type` is `volume`, `facing` is always `"none"`, whatever the answer said. A bad or missing facing doesn't make a hold untyped: its type stands, and it isn't retried.
- `classify(image, detections, client, budget_s=None, angles_deg=None)`:
  - `angles_deg` is a list in detection order, as `scale["angles_deg"]`. Each item is a number or `None`.
  - Each request's user text lists the ids, as before. When at least one of those ids has a finite angle, it adds the line `Wall angle at each hold (degrees from vertical, + overhang, - slab): <id>: <angle>, ...`, with each angle rounded to a signed whole number (`+25`, `-5`, `+0`), for those ids only.
  - `angles_deg=None`, or a list whose length isn't the number of detections, sends no angle line and isn't an error.
  - Each item in `types` is `{"id", "type", "type2", "confidence", "facing", "source"}`. A hold still untyped after the retry pass has `facing` `None`.
- `MAX_TOKENS_PER_HOLD = 70` (it was 60).

**`api/main.py`:** `/detect` starts `run_hold_type_job(detection_id, image, detections, started_at, angles_deg)`, where `angles_deg` is the scale's `"angles_deg"` (`None` when the scale has none). The job passes it on to `classify` as `angles_deg`.

**`accuracy_checks/eval_hold_type.py`:** all three configs send the capture's `scale.angles_deg` from `capture.json`, in the same format. The crop configs ask for facing in the same way, through `hold_type.ANSWER_SCHEMA` and the same prompt.

**`accuracy_checks/label_hold_types.py`** (changes to "slice 2, labelling"):
- **The label file:** each hold is `{"type", "type2", "facing", "turned", "flag", "prefill"}`.
  - `facing` is one of `FACINGS` or `null`, and `null` whenever `type` is. A `volume`'s facing is `"none"` (or `null` while unlabelled).
  - `turned` is `true` or `false` (default `false`), and `false` whenever `type` is `null`.
- `validate_holds` returns `{"type", "type2", "facing", "turned", "flag"}` per id:
  - A missing `facing` gives `null`, and a missing `turned` gives `false`.
  - It also raises `ValueError` for: an unknown facing; a facing without a type; a `turned` that isn't a boolean; `turned` true without a type; a flag together with a facing or `turned` true; a `volume` whose facing isn't `null` or `"none"`.
- **Done:** a hold is done when it has a type **and** a facing, or a flag. `complete` and the progress `done` count use this rule. Progress works `complete` out from the holds, not from the file's stored `complete`.
- **Older files** (written before facing existed, with no `facing` or `turned` keys) open with their types kept. Their holds count as not done until they get a facing.
- **Pre-fill:** pass 1 pre-fills the type only. `facing` and `turned` are never pre-filled.
- `GET /api/capture/<name>` also returns `"facings"`, `"facing_definitions"`, `"as_mounted"`, `"facing_between"` and `"facing_volumes"`.
- **Tests:** keep to 1–2 new tests (the human trimmed this file's tests to what protects the labels).

**Answers to the Tester's questions** (agent's choices, 2026-12-01):
- **Angles are rounded with Python's `round`,** so .5 goes to the even number (2.5 → `+2`). A value that rounds to zero is `+0`.
- **`"turned": null` is not a boolean,** so it raises `ValueError`. Only a missing key defaults to `false`. The page always sends `true` or `false`.
- **`GET /api/capture` returns an older file's holds as stored,** with no `facing` or `turned` keys added. The page treats them as missing.
- **The facing enum's order in `ANSWER_SCHEMA` doesn't matter;** only the property order does.
- **Facing in `/analysis` and the worker** gets its contract when it's built, later in slice 2. The end-to-end test is updated then.

## Acceptance criteria
1. **Every hold gets a type.** Each `HOLD` and `VOLUME` detection on a photo gets a type, in the first pass within **5 s** (p90) of `/detect` returning (human, 2026-11-28). The retry pass, when it's needed, adds at most `RETRY_TIMEOUT_S` (6 s).
2. **Types reach coaching.** The picked holds' types are in the worker payload and the prompt. `COACHING_OUTPUT_SCHEMA` and `api/getClimbAnalysis.tsx` stay in sync.
3. **Accuracy on the human labels** (`accuracy_checks/eval_hold_type.py`):
   - Report per-class precision and recall, the confusion matrix, macro-F1, coverage, and accuracy by confidence band.
   - Each configuration is scored on the same labels: Haiku with contact sheets, Haiku with full crops, Sonnet with full crops, and the local classifier(s).
   - **Target: at least 95% of all holds' types are correct** (2026-11-28. There's no "?" any more, so every hold counts; it was "excluding ?". To be revisited with the slice-2 numbers by confidence band.)
   - **Coverage: 100% of holds get a type** (human, 2026-11-28; it was 95%). The only exception is a hold whose sheet failed in both passes (e.g. an API outage).
   - **Turned holds reported separately** (human, 2026-12-01): accuracy on holds the human ticked "turned" (type as mounted differs from the shape) and on all other holds. Facing accuracy and its confusion matrix are reported too; the facing target is set in #44.
4. **Cost:** the all-holds pass costs **≤ 0.3p** per photo on average, measured from `usage` (human, 2026-11-28; Haiku is estimated at about 0.2p).
5. **App:** each hold's type shows on the photo, and holds still pending (or, rarely, failed) show nothing or "?". `npx tsc --noEmit` is clean, and lint has no new problems. The wall-angle degree readout stays.
6. **Never breaks the normal flow:** if classification fails, times out or is turned off, `/detect`, `/analysis` and coaching work as before (with no types). `/detect`'s response time doesn't change, because classification runs in the background. Exception (human, 2026-11-28): `/analysis` may wait for types that are still being classified, at most until `HOLD_TYPES_MAX_WAIT_SECONDS` (18 s; it was 30) after `/detect`. Normally it doesn't wait. The app slice (5) should show that wait as part of "Submitting…".
7. **The coaching eval score doesn't drop.** This needs #41. Until #41 exists, the human compares coaching with and without types on 3 captures.
8. The full test suite passes.

## Reference data
- **Eval:** `backend/field_captures/*/` (15 captures with full photos and detections; 13 distinct walls, as 173256 and 173344 re-shoot 173154). The human's labels go in `backend/field_captures/<capture>/hold_types.json`. (The blind second labelling, `hold_types_2.json`, was dropped.) The format is in "Contracts: slice 2, labelling".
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
| 2 | **The eval set and the eval script.** A labelling helper writes numbered crop sheets per capture for the human to label, plus `accuracy_checks/eval_hold_type.py`. Plan 3 is scored: Haiku with sheets vs full crops, plus Sonnet. **Orientation (human, 2026-12-01; see Decisions → "Type as mounted, then facing"):** the "label as mounted" rule and the facing values in `docs/hold_types.md` + `hold_type_defs.py`; `facing` buttons and a "turned" tick box in the labeller (the 3 captures already labelled get facing and turned added, and their types re-checked); `facing` in `ANSWER_SCHEMA`; the prompt says crops are upright as on the wall, includes a turned-hold example and passes the wall angle; the eval scores facing and splits turned holds; the worker passes `facing` to coaching | Labels (type, facing, turned) exist for about 10 captures (~~2–3 labelled twice~~: pass 2 dropped 2026-12-10). Baseline numbers for AC 3 and 4, with turned holds and facing reported separately. The target is agreed |
| 3 | **Labelling strategy** (added 2026-12-10, human; see Decisions → "Labelling strategy slice"). Decide from the slice 2 baseline, Sonnet's included, what a hold's label should be: the type list and its definitions (jib and macro as the human described them), and whether a type alone is enough or each hold also needs measured size and shape, or grip surfaces. Re-label where the decision changes the labels | A recorded decision on the labels and what the classifier is given, `docs/hold_types.md` and the prompt updated to match, and the labels consistent with it. What slice 4 builds and labels |
| 4 | **The dataset and corrected labels** (human, 2026-12-10; order and grid review tool set 2026-12-11, see Decisions → "Slice 3 follow-ups": DINOv2 on CVAT first, it pre-labels the rest, the human corrects in a grid, train again). A merge script puts the field captures, the CVAT set (the detector's ~56 annotated wall photos, `training_1`…) and the public datasets that pass the licence check into one format under `backend/datasets/` (image, box, source, licence, label, who labelled it), with duplicates removed. Automatic labels: public class names mapped to ours, volume from the detector's class, size measured, and (later) confident classifier answers. The labelling tool opens any source; the human corrects the uncertain and rare-type holds, pre-filled by a quick first classifier on the slice 2 labels | One merged, de-duplicated dataset with consistent labels and enough of each type (about 100+ where possible) |
| 5 | **Plan 4b: train the local classifier, type and facing** (after the dataset slice, human 2026-12-10; see Decisions → "Detector, then classifier"). A dataset script turns the Roboflow / Kaggle boxes into crops with our label map. A Colab notebook trains the candidates (see Decisions: classifier models). Each is scored by the slice-2 eval | Each candidate's AC 3 numbers on the same labels. Weights stored where the backend can load them (`models/`, gitignored like `best.pt`) |
| 6 | **The local classifier in the backend,** behind the same interface as Plan 3 (a setting chooses `vlm` / `local` / `local+vlm`). Fine-tune on our own labelled holds and on the corrected Plan 3 labels. Try the **appearance-reuse candidate** (nearest neighbour over holds already classified; see Decisions). Choose between them or combine them using the eval | One configuration chosen on AC 1, 3 and 4. Latency on CPU measured |
| 7 | **App:** poll `/hold-types`, and show each hold's type on the photo (a label or icon per hold, "?" when unsure) | AC 5 |
| 8 | **Coaching check and docs.** The coaching comparison (AC 7), then `architecture.md`, `decisions.md` and `testing.md`. **Remove the labelling tool** (see Decisions → "Slice 2 labelling") | AC 7. The labelling tool is gone. Issue done |

If slices 5 and 6 can't beat the target: **fallback** to Roboflow Train on a Roboflow dataset (see Goal). If Plan 3 already meets the target cheaply, slice 6 may be cut to a recorded decision.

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
- **Label list** (human, 2026-11-28): jug, crimp, rail, sloper, pinch, pocket, macro, jib, volume, other (`other` removed 2026-12-11, see "Slice 3 follow-ups"). Rail covers "edge" (a long edge, like a roof's). Crimp stays separate (small, hand-sized).
- **`docs/hold_types.md` is the hold identification table** (human, 2026-11-28). Any change to hold classification updates it in the same change (rule added to `CLAUDE.md`).
- **Classify volumes too, and separate macro from volume** (human, 2026-11-28). Macro face angles and what the coaching AI is told about macros are **#57**, not #43.
- ~~**Accuracy is measured on the shown types only:** ≥ 95% correct, excluding "?"~~ (human, 2026-11-28). *Replaced by "Slice 1 follow-ups": measured over all holds.*
- ~~**Coverage: at least 95% of holds get a type**, so no more than 5% are "?"~~ (human, 2026-11-28). *Replaced by "Slice 1 follow-ups": 100%.*
- ~~**Double labelling**~~ (human, 2026-11-28; **dropped** 2026-12-10, see "Slice 2 labelling"): the human labels about 10 captures, then 2–3 of them again a few days later without looking. Their agreement with themselves is the most the eval can show. Below 95%, tighten `docs/hold_types.md`, merge types that keep getting confused, or revisit the target.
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
- **The 95% target vs the labels:** a model can't be shown to be more accurate than the labels it's checked against. Borderline holds (small jug vs big crimp, sloper vs pinch) make some disagreement unavoidable, hence the double labelling (since dropped, so the labels' own consistency is unmeasured). Note: 95% coverage together with 95% precision means about 90% of all holds correctly typed.
- **Same-photo cache (offered, not approved yet):** store the result under a fingerprint of the photo bytes plus its detections (and the classifier model), so a retried or repeated upload reuses the types with no API call and gives the same answer. About 20 lines.
- **Candidate for slices 5–6: reuse types across photos by appearance** (human, 2026-11-28). Embed each crop (DINOv2, as in Plan 4b) and reuse the type of a very close match among holds already classified or labelled. This is in effect a nearest-neighbour classifier. Measure it on the eval before using it. Risks:
  - similar-looking holds of different types
  - wall resets make old entries stale
  - privacy of a shared crop store (no user accounts yet)

  Matching by wall position (lining photos up, as in #38) isn't planned: it's heavy and fragile.
- **Classifier models for Plan 4b (proposed):**
  - **YOLO-cls** (Ultralytics, already a dependency; ImageNet-pretrained): the simplest to train on Colab and fast on CPU.
  - **DINOv2 ViT-S/14, frozen, plus a linear classifier:** the strongest choice on small datasets and the most robust to a change of gym. Loading it needs `torch.hub` (no new pip package; it downloads code from GitHub) or `timm` (a new dependency): to ask.
  - **Possibly later, a fine-tuned ConvNeXt-Tiny or EfficientNetV2 via `timm`,** if there's enough labelled data (new dependency: to ask).
  - Not recommended: CLIP / SigLIP zero-shot (weak on fine-grained classes), and multi-class YOLO detection (see above).
- **Slice 2 labelling** (human, 2026-11-29):
  - **A local click-to-label page** (option C). The human presses a key per hold. Rejected: sheets plus a hand-typed JSON (option A as first proposed), and all-blind labelling (option B: 3–4 times slower).
  - **All 15 field captures** (713 holds): "use whatever you can find in the project". The 7 volume scans in `field_captures_scans.zip` have no detection lists, so they aren't used.
    - **Duplicates are labelled once** (human, 2026-12-10): 173256 and 173344 are re-shots of the same wall as 173154 (different photo files, same holds). Only 173154 is labelled, so the set is 13 distinct walls. Labelling the re-shots would count the same holds two or three times in accuracy.
  - **Pass 1 is pre-filled with Haiku's answers.** They come from the run of 2026-11-29 with the current prompt and the 17 s budget: p90 4.50 s, 0.098p mean, 100% coverage, no retries. The human corrects them.
  - **Pass 2 is blind** (agent's recommendation, accepted): about 3 captures, a few days later. Suggested: 173154, 174106 (no volumes) and 174447 (the busiest). ~~Comparing the passes gives the human's agreement with themselves and shows whether the pre-fill swayed pass 1.~~ **Dropped** (human, 2026-12-10): the issue is behind schedule. With no blind pass there's no measure of the human's agreement with themselves or of the pre-fill's sway; the human kept Haiku's type on only 31% of holds, so the sway looks small.
  - **"Can't tell" and "not a hold" flags** (agent's choice): left out of accuracy and reported separately.
  - **Spend approved:** the eval runs, including Sonnet with one crop per hold (about 50p–£1.50 in total).
  - **The labelling tool is temporary** (human, 2026-11-29). Remove it once it's no longer needed: at the latest in slice 8, or earlier, once slices 4–6 need no more labels. Remove:
    - `backend/accuracy_checks/label_hold_types.py`
    - its tests (`backend/tests/test_label_hold_types.py`)
    - its crop cache, `%TEMP%/label_hold_types/`

    The label files (`field_captures/*/hold_types*.json`) **stay**: they're the eval set.
  - **The labelling tool's tests were trimmed** (human, 2026-11-29). They went from 129 cases to 5 tests (12 cases), keeping only what protects the labels:
    - a save writes the file, and `complete` flips
    - an invalid save is refused and leaves the file unchanged
    - the two passes never change each other's file
    - reopening resumes from the file
    - pass 2 is blind

    A temporary dev tool doesn't need more.
- **Type as mounted, then facing** (human, 2026-12-01, after the orientation comment on issue #43). The same plastic can be a different hold once it's turned, so:
  - **`type` is how the hold climbs where it's bolted,** judged by the labeller standing at the wall, not the shape of the plastic. A pinch turned so it climbs like a jug is `jug`, with `pinch` as `type2` if it can still be pinched. There's no fixed rule like "horizontal pinch → jug": it depends on depth and wall angle, so the labeller judges each hold.
  - **Undercling and sidepull are not types.** Only a change of *grip* changes the type; a change of *pull direction* goes in `facing`. An upside-down jug is `jug` + `facing: down`.
  - ~~**`facing`: 4 directions + `none`**~~ (agent's pick, 2026-12-01). Replaced by "Facing: 8 directions" (human, 2026-12-06).
  - **Gaston vs sidepull is left to coaching:** the same right-facing edge is a sidepull for one hand and a gaston for the other, so it depends on the route, not the hold.
  - **A "turned" tick box** in the labeller marks holds whose type as mounted differs from their shape. The eval reports those holds separately, so a weakness on them isn't hidden in the overall accuracy. If turned holds score badly, fix just those (prompt examples, more labels).
  - **The classifier sees the hold as on the wall:** crops stay unrotated (they already are; `/detect` applies the EXIF rotation), the prompt says so, and the wall angle is passed. Phone roll isn't corrected; only use the app's gravity reading for it if the eval shows facing errors on tilted photos.
  - **Facing data is done in #43, in the same call and label pass** (agent's pick, accepted with the plan), because re-labelling later is the expensive part. #44 keeps the facing accuracy target and how coaching uses it.
  - **For Plan 4b (slices 5–6):** the public datasets are labelled by shape and have no facing, so they're only a head start. No large-rotation augmentation (it would teach that orientation doesn't matter), and a horizontal flip must swap `left` and `right`. Fine-tune on our labels. If the local model still gets turned holds wrong, Haiku handles those.
- **Facing: 8 directions** (human, 2026-12-06, before any facing was labelled). A 4-way facing loses diagonal pulls (a jug facing 2 o'clock is pulled down and left), which matter for body position. Options offered: 8 directions + none (chosen), ticking several sides (slower, fuzzier to score), a 12-hour clock (finer than a photo shows reliably, mouse-only), or keep 4.
  - `FACINGS` is the 8 compass directions clockwise from up, then `none`. "In between" a pair gets the nearest.
  - **Volumes are always `none`** (human, 2026-12-06: "hard to give a volume a direction"). The holds bolted onto a volume carry the direction, and `volume.py` already measures a volume face's angle from geometry. The labeller fills it in, and `parse_answer` forces it, so a volume never counts as a facing error.
  - **Scoring (to build later in slice 2):** exact facing accuracy, plus "within one step" (45°) for the 8 directions, the way lenient type accuracy accepts `type2`. `none` only matches `none`.
  - **Labels reset** (human, 2026-12-06): the 3 pass-1 files (171333, 171935, 172513) were deleted, so every capture starts fresh with the refreshed "as mounted" type pre-fill. The old files are in git at `a481ba4`.
  - **Keys:** Q W E / A S D / Z X C as a 3×3 grid of the directions, S (the centre) = none. Picking volume sets `none`; changing a volume to another type clears it, so the hold waits for a real facing.
- **Slice 2 orientation: how** (2026-12-01; the human said "go" to the plan, and the technical choices were the agent's, per CLAUDE.md "How to work with me"):
  - **Order:** the labeller and the classifier first, then the human labels, then `/analysis`, the worker and the scoring are built while the human labels.
  - **The type pre-fill is refreshed:** Haiku is re-run on the 15 captures with the new prompt (about 1.5p), so pass 1's type suggestions follow "as mounted". Label files already created keep the pre-fill they were made with.
  - **Facing is never pre-filled,** so facing accuracy isn't inflated by the human confirming Haiku's guesses.
  - **A typed hold needs a facing to count as done** (`none` is an answer).
  - **Keys:** ~~W/A/S/D, O = none~~; now Q W E / A S D / Z X C laid out like the 8 directions, S = none (2026-12-06). T = turned. A hold moves on once it has both a type and a facing, in either order.
  - **Facing comes before type in the answer schema,** so the model judges the orientation first (the human's pipeline: facing, then type).
  - **The wall angle goes in the request text,** per hold, not drawn on the sheet. It's read from the scale `/detect` already works out.
  - **Facing has no confidence of its own:** the hold's `type_low_confidence` already tells coaching to hedge.
  - **CLAUDE.md asks for notable decisions in `DECISIONS.md`,** but its product rules keep `docs/decisions.md` closed until the issue is done. They're recorded here, and copied over in slice 8.
- **Labelling strategy slice** (human, 2026-12-10). Added after the slice 2 baseline (Haiku sheets, Haiku crops, Sonnet crops); later slices were renumbered. On 2026-12-10 the human settled the order: slice 3 labelling plan, slice 4 dataset and corrected labels, slice 5 training. Haiku's saved pre-fill answers scored 31% on the 217 holds labelled when first checked (2026-12-10, part-way through labelling) (jib 0/20, crimp 1/23, pinch 0/13, volume 10/50), and a single type can't describe holds like a macro whose usable part is a dish in its middle. Inputs for the slice:
  - **Jib** (human): a type, not just a size. It's small, generally has no grip surface, and is used by pushing against it with body position.
  - **Macro** (human): less about size than about having no single use or grip; an ambiguous hold, and also big.
  - **Found while checking the baseline:** every crop is scaled to the same size on the sheet and the request carries no size, so the model can't tell a jib from a jug by size. Measured size and shape from the outline and the bolt grid (cm, no AI) is a candidate input (#46 is size and shape).
  - **Grip surfaces** (each hold as one or more surfaces with position, facing, width, positive or sloping) were discussed as a richer label. A cheap Sonnet test on ~20 crops would show whether a vision model can find them.
  - **The detector's VOLUME class** matched the human's `volume` on 34 of 34 holds; Haiku got 10 of 50 volumes. Trusting it is a candidate fix.
- **Facing is tried with the local classifier, not sent to coaching from Haiku** (human, 2026-12-10). Haiku's facing scored 38.6% exact (sheets) on 251 holds, so coaching keeps getting types only. The slice 5 classifier predicts facing as well as type; whether facing reaches coaching is decided once it's accurate enough (or by #44).
- **Detector, then classifier** (agent's recommendation, accepted by the human 2026-12-10). The existing segmentation model (HOLD / VOLUME) keeps finding the holds; a separate classifier types each crop (type and facing). Rejected: one multi-class YOLO model, because every hold in every image would need our types (unlabelled holds become background), rare types and facing fit badly as detector classes, and the detector is being reconsidered for volumes (#38), which would force a type retrain each time.
  - **Crops are padded boxes with no drawn outline,** for every source: the public datasets only have boxes, and training must match production. Our outlines become boxes by their extent.
  - **Candidates for slice 5:** DINOv2 ViT-S/14 frozen with a type head and a facing head, and YOLO-cls (fine-tuned; type only). Measured size in cm is an extra input where a bolt grid gives it; public crops are marked size-unknown.
- **Automatic labels where possible, human labels as the test set** (human, 2026-12-10). Public class names are mapped to ours, volume comes from the detector, size is measured, and confident classifier answers may be added (pseudo-labelling). Each automatic source must improve the leave-one-wall-out score on human labels, or it's dropped. Human labels are never replaced by automatic ones in the test set.
- **Datasets** (human, 2026-12-10): organised under `backend/datasets/<source>/` (images gitignored); no gym or date metadata needed. The agent does the licence checks. Roboflow and Kaggle downloads need a logged-in account.
- **Sources found and their labels** (2026-12-10; details in `backend/datasets/README.md`):
  - **The human's CVAT set:** 46 training photos + 7 "negative" photos (53, not 56; `training_8` = `training_17`). 48 are labelled: 3,289 `Hold` polygons with `Grip-Type` (Jug 1147, Crimp 970, Jib 641, Sloper 210, Pinch 130, Edge 119, Pocket 72) and `Orientation` (Upward 2401, Side 807, Downward 79, Wrapped 2), plus Macro 224, Volume 174, Unknown 348.
  - **Public, licences read from the Roboflow API:** university-of-maine/rock-climbing v8 (MIT), capstone hold-classification v1, patrick climbingholddetection v1, personal clinbingholdtype v1 (all CC BY 4.0: credit the authors). The patrick and clinbingholdtype train splits contain rotated/flipped copies, so only their valid/test images are used for facing. The Kaggle set (CC BY-SA 4.0) isn't downloaded yet.
  - **The human's own Roboflow workspaces:** Hold / Volume / Marker outlines only (no types); the 840-image volume retrain set belongs to #38.
- **CVAT label mapping** (human and agent, 2026-12-10; for slice 3 to confirm in the labelling plan):
  - **CVAT types are treated as "as mounted"** (human: "I think CVAT was as mounted").
  - **`Edge` → `rail` by default, flagged for review** (human: edge and rail overlap): some edges are crimps, so the 119 CVAT edges (and the public "Edges") are checked in slice 4.
  - **Orientation** (agent's choice): `Upward` → up, `Downward` → down, `Wrapped` → none. `Side` is split into left or right automatically (which way the hold opens). `Upward` can't be split into up-left / up / up-right, so facing trained on CVAT labels uses a coarse scale (up / side / down / none); the 8-direction labels from slice 2 stay the test for the fine scale.
  - `Macro` → macro, `Volume` → volume, `Unknown` → left out (like "can't tell"); `start_tag` and `Downclimb` aren't holds.
- **Labels are tracked in git, images aren't** (human, 2026-12-10): `.gitignore` keeps `backend/datasets/**` local except `.xml`, `.json`, `.yaml` and the README. The detector's polygon `.txt` labels (169 MB) stay local; the Roboflow workspaces hold them.
- **Slice 3 labelling plan** (human, 2026-12-10; approach A of three: B, labels by property with the type from rules, deferred until slice 5's scores are known; C, fewer types, rejected):
  - **The 10 types stay.** Definitions changed in `docs/hold_types.md` / `hold_type_defs.py`: jib (small, generally no grip surface, pushed against with body position), macro (no single use or grip, ambiguous, also big), and the crimp / rail line (a short edge is a crimp, a long one you can move along is a rail).
  - **Source classes** are mapped by the contract "slice 3, label mapping". **Footholds and "Other" are dropped:** a sample of 40 from each source (agent, 2026-12-10) showed Maine's "Foothold" about half jib-like, capstone's "foot" mostly small crimps and edges, and ClinbingHoldType's "Foothold" and "Other" mid-size holds, volumes and macros. The human's 641 CVAT jibs are enough.
  - **Facing has two scales:** fine (8 directions + none, field captures) and coarse (up / side / down / none, CVAT). Side is split into left / right automatically where possible (a mirrored crop swaps them), with the human checking the unsure ones.
  - **Every label records its source:** human, mapped, flagged, or pseudo (a confident classifier answer). The test sets are human labels only: the field captures (full rules) and the CVAT labels (coarse scale, leave-one-photo-out).
  - **Classifier inputs, not labels:** the crop (padded box, no outline); size in cm where a bolt grid gives it; size relative to the other holds in the same photo, for every full-wall source; the detector's class. Grip surfaces are out of #43.
  - **Pass 2 is removed** from the eval now and from the labelling tool when slice 4 rebuilds it, so the tool isn't changed twice.

- **Slice 3 follow-ups** (human, 2026-12-11, answering slice 3's questions and review). Built in slice 4; these supersede the older macro wording above and in "Slice 3 labelling plan":
  - **Pinch facing is an axis:** `vertical` (squeezed top and bottom) or `horizontal` (squeezed left and right), nearest one for a diagonal pinch. The 15 field-capture pinches are relabelled; CVAT pinches go into the human's check.
  - **Jib facing:** the human's labels stay, but jibs are left out of facing training and scoring (a classifier can't read it reliably).
  - **Macro facing is always `none`,** like a volume. Macro = a big hold whose use is ambiguous: gripped in several places, mounted, or moved round using all its faces. Too ambiguous for one grip or a direction. Sending a macro's image to coaching is #57's call.
  - **`other` is removed from the type list.** Used once in 332 labels and never in CVAT, so no classifier could learn it. That hold is relabelled.
  - **CVAT defaults stay `exact`:** the human is confident and will do a quick check anyway.
  - **Review fixes 3, 4, 6, 7, 8, 9 approved:** Gaston → side; Roboflow category 0 dropped and unlisted classes are an error; re-shots matched by full folder name and printed; the leak exclusions above; the labeller skips re-shots and loses pass 2 when slice 4 rebuilds it; the small tidy-ups.
  - **Review tool: grid mode.** One type and source at a time, about 50 crops per screen; click a wrong one to fix its type, Enter accepts the screen; holds where the classifier disagrees with the label come first. Two flags per hold: **direction** (facing needs fixing) and **re-annotate** (outline needs fixing). The one-hold view stays for flagged and unsure holds.
  - **Order of work:** train DINOv2 on the CVAT labels first; it pre-labels the rest (public sets, flagged holds); the human corrects them in the grid; then train again on everything.
  - **Final pass, before the last eval (not now):** label 174346 and 174447, and the 25 holds on 173154 with no facing.
- **Slice 4 plan** (human, 2026-12-11; option A of three: B, pre-label with Haiku or Sonnet, rejected at 33–37%; C, grid first with no model, rejected as slower and out of order):
  - **4a:** the follow-ups above in code; the merged dataset (`training/hold_dataset.py`); DINOv2 v1 trained on CVAT, scored on CVAT (by photo) and the field captures; pre-labels for every hold. Contract: "slice 4a".
  - **4b:** the grid review tool, the human's pass, and v2 trained on the corrected data.
  - **The grid only flags** (human, 2026-12-11): three flags per hold, wrong type, wrong direction, outline needs re-annotating; corrections happen in later passes. Flagged holds are collected per flag under `backend/datasets/flagged/<flag>/` (crops, plus a list naming each hold's source, photo and current label), so each correction pass, or CVAT for outlines, works from that folder.
  - **Clock wording** (human, 2026-12-11): up-left is "about 10 o'clock" and up-right "about 2 o'clock" (were 10:30 and 1:30). Jib loses "usually as a foot".
  - **Agent's choices:** dev-only code in `backend/training/` (`backend/datasets/` only keeps label files in git); the merged list is rebuilt by the script and not tracked (`.jsonl`); ViT-S/14 on CPU first (about 10–20 minutes for ~23k crops, cached), the bigger model in slice 5; a plain linear layer in torch (no scikit-learn); square padded crops so a hold's shape isn't stretched; Roboflow file stems keep a public image's augmented copies in one group; a 32×32 thumbnail correlation (≥ 0.97) catches the same photo in two sources; none were found (2026-12-11).
  - **Size in bolt spacings is deferred to slice 6:** only the field captures (the test set) have a bolt grid, so no training source has it. Relative size is used for every source.
  - **CVAT pinch facing is unknown** (its orientations don't give the axis); the human labels pinch axes in a later pass. Left/right for CVAT `Side` is also a later pass: the only fine left/right labels are the field captures, which are the test set.
  - **Privacy:** the CVAT username and email are stripped from `annotations.xml` (the repo is public). Earlier commits still have them; rewriting history is the human's call.
- **CVAT `Edge` is a rail, unchecked** (human, 2026-12-11, after v1 predicted no rails because the flagged edges were left out of training): `exact`, so the 119 are trained on. Maine's `Edges` stay `flagged` (someone else's labels).
- **Slice 4a review answers** (human, 2026-12-11): no CVAT photo shows a field-capture wall, and no two CVAT photos share a wall, so grouping by photo is grouping by wall (no leakage between the CVAT folds or into the field-capture test). All 14 reviewer concerns are to be fixed at the start of 4b.
- **Slice 4b/4c plan** (human, 2026-12-11; approach A of three: B, grid and fix views inside `label_hold_types.py`, rejected as too coupled to the field-capture label format; C, review every public hold, rejected as many hours when a sample shows whether a source is worth keeping):
  - **4b:** the 14 reviewer fixes; a new dev-only review page `training/review_grid.py` (grid view that only flags, plus a fix view for the correction passes); flags and corrections in tracked files under `backend/datasets/review/`, applied by `hold_dataset`; flagged holds exported to `backend/datasets/flagged/<flag>/`. Contract: "slice 4b".
  - **The human's pass, between 4b and 4c:** all of CVAT in the grid; the 130 CVAT pinch axes and the "wrong type" flags in the fix view; a random 250 per public source in the grid, which also gives each source's label error rate.
  - **4c:** v2 on the corrected CVAT, then each public source added one at a time and kept only if it raises both the field-capture and the CVAT scores.
- **Slice 4b reviewer fixes** (human, 2026-12-16: "fix all"): all 12 of the 4b reviewer's concerns fixed before the review pass, including the two the agent proposed to defer or skip (4: detections tied to `best.pt`; 11: cache and tile names, pruning). Contract: "slice 4b, reviewer fixes". Agent's calls: hash-picked sample (sha1 of seed and id); `fit_square` scales by the full square's side; outline flags get their own fix list for undoing; the pre-cropped clinbing scale change means v1 is retrained as `v1b`.
  - **Real detector classes for CVAT** (fix 5): `best.pt` is copied from the main checkout into this worktree's `backend/models/` (gitignored), the detector is run on the CVAT photos, and each outline takes the class of the detection it overlaps most (IoU ≥ 0.5), else `HOLD`.
  - **CVAT `Side` left/right waits for slice 5** (agent's recommendation, not objected to): facing isn't usable yet and 4b is about types.
