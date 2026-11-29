# Hold classification: handover (#43)

Slice status and the slice log for this issue. The contract is in `spec.md`; the milestone's order and status are in `../milestone.md`.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Plan 3 end to end: Haiku classifies every hold in the background; types reach the prompt | ✅ Done 2026-11-29 with follow-ups (every hold typed; burst p90 7.6 s, 100% coverage; final review's concerns open, see newest entry) |
| 2 | The eval set (human labels) and `eval_hold_type.py`; Plan 3 baseline | ☐ To do |
| 3 | Plan 4b: Roboflow/Kaggle crops, train YOLO-cls and a DINOv2 linear classifier on Colab | ☐ To do |
| 4 | Local classifier in the backend; fine-tune on our labels; choose or combine | ☐ To do |
| 5 | App: show each hold's type | ☐ To do |
| 6 | Coaching check (AC 7) and docs | ☐ To do |

**Needs from the human:**
0. Next session: re-run the tests first (see "Not yet confirmed by a full-suite run" in the newest entry), then `/start-slice 2`.
1. Approve the spec, and confirm the "proposed" decisions in spec Decisions.
2. Before slice 2: label the hold types on about 10 captures (sheets generated for you), and 2–3 of them twice, a few days apart.
3. Before slice 3: check the Roboflow/Kaggle licences in a browser, and choose: download the datasets yourself, or let the agent add the `roboflow` package (a new dependency).
4. Before slice 3: approve `torch.hub` (or `timm`) for DINOv2.

## Rules for agents
1. At the start of a session, read Status and the newest log entry.
2. At the end of each slice (`/handover`), update Status and add an entry at the **top** of the Slice log using the template below.
3. Don't rewrite past entries. If one was wrong, correct it in the new entry.
4. Be specific: file paths, function names, exact test output. Write what the next session needs, not a diary.

<details>
<summary>Entry template</summary>

```markdown
### YYYY-MM-DD · Slice <n>: <title>

**Status:** Complete / Partial / Blocked

**What changed**
- `path/to/file`: what and why

**Results**
- Tests: `<command>` → `<X passed, Y failed>`
- Against the done-when: met / not met, with numbers

**Decisions** (recorded in spec: yes/no)

**Questions for the human**

**Known issues / context for the next session**

**Human:** Reviewed: <yes/no> · Notes:
```
</details>

## Slice log (newest first)

### 2026-11-29 · Slice 1 follow-ups: every hold typed, retry pass, shorter limits

**Status:** Complete. The follow-ups from the entry below are done, with the human's answers:
- No "?" on **every** hold.
- A retry pass. The `/analysis` safety net (c) was **dropped** by the human, so the "(a) + (c)" note below is out of date.
- "unsure" removed from the schema.
- Limits of 10 s per sheet, 6 s for the retry and an 18 s maximum wait.
- 16 calls at once.
- 3e was accepted with no change.
- 3d was done as a global `max_retries=0`, because the retry pass replaces the SDK's retries.

**What changed**
- `backend/wall_analysis/hold_type.py`:
  - **Retry pass:** after the first pass, each sheet with an untyped hold is re-sent once, with only its untyped ids. A retry never overwrites a first-pass type, and a hold still untyped after it is all `None`. The result has `retried_sheets` and `failed_sheets`, and `HoldTypeError` is raised only if every hold is untyped.
  - **Budget:** `classify(..., budget_s=None)` takes an overall budget that includes building the sheets. Each pass gets min(its limit, time left), and the retry is skipped if less than `MIN_CALL_SECONDS` is left.
  - **Answer schema:** `type` enum = `HOLD_TYPES` only. The prompt asks for a best guess with a low confidence.
  - **Limits:** `SHEET_TIMEOUT_S` 10, `REQUEST_TIMEOUT_S` 10, `RETRY_TIMEOUT_S` 6, `MIN_CALL_SECONDS` 3, `MAX_CONCURRENT_CALLS` 16, `AsyncAnthropic(max_retries=0)`.
- `backend/wall_analysis/hold_type_defs.py` + `docs/hold_types.md`:
  - "Other" no longer says "or unclear".
  - The "? (unsure)" row is now "? (failed)".
  - The "unsure" rule is now a "Low confidence" rule.
- `backend/api/main.py`:
  - `HOLD_TYPES_MAX_WAIT_SECONDS` 30 → 18.
  - `HOLD_TYPES_JOB_BUDGET_SECONDS` = 17, passed to `classify`.
  - The wait stops when `_stale_pending`.
  - A client disconnect logs "disconnected".
  - `type_confidence` is attached to picked holds.
  - The job's log line shows retried and failed sheets.
- `backend/coaching/worker.py`: `LOW_TYPE_CONFIDENCE` 0.5 → `type_low_confidence: true` on the hold. The guidance says to treat those types as a guess.
- `backend/accuracy_checks/eval_hold_type.py` (`--parallel` fix):
  - photos are decoded and their sheets built in threads
  - each photo is dropped before the calls
  - `return_exceptions`
  - prints retried sheets; coverage target 100%
- **Tests** (Tester, from the spec): `test_hold_type.py` (classify section rewritten for the retry pass, plus budget tests), `test_main_hold_types.py` (the 18 s wait, stopping on a stale record, `type_confidence`, the "disconnected" log, the job budget, the lifespan test patches `_warm_model`, timing headroom widened), `test_worker.py` (low-confidence flag), `conftest.py` (the sync `messages.create` guard too).
- `spec.md`: Outputs, the contract (Retry pass, Overall budget, limits, the wait), AC 1, 3, 5 and 6, and Decisions "Slice 1 follow-ups". The superseded decisions are struck through.

**Results**
- Tests:
  - `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_worker.py tests/test_main.py -x` → **505 passed**
  - `uv run python -m pytest` → **1119 passed, 1 skipped, 2 xfailed** (16 min 52 s). Nothing changed between this run and the entry.
- Accuracy checks: not run (scale, angle, bolts and detection are unchanged). App: unchanged.
- **Burst re-measure,** `--parallel 5` on 174447, 174346, 173154, 174142 and 173344 (real Haiku, 16 slots; run before the budget and "Other" changes):

  | | 8 slots (before) | 16 slots (now) |
  |---|---|---|
  | p90 / median | 9.6 s / 6.4 s | **7.6 s / 5.3 s** |
  | Coverage | 98.7% | **100%** |
  | Retried / failed sheets | – | 0 / 0 |
  | Cost mean | 0.150p | 0.151p |
- **Against the follow-ups:** met. Every hold is typed in the real run. A burst of five big photos still misses the 5 s p90; a single photo met it in slice 1.

**Decisions** (recorded in spec: yes, Decisions → "Slice 1 follow-ups")
- No "?" on every hold, a retry pass, no "unsure", the shorter limits and the safety net dropped: all the human's.
- AC 3 is counted over all holds (agent's choice, delegated).
- Review: the budget fix (1) and the "Other" change (4) were made. Not chosen for now:
  - a pause before retrying 429/529 errors
  - logging each sheet's failure
  - not retrying refusals

**Questions for the human**
1. **The final review's concerns** (below; none fixed): which should be fixed? Concern 1 is the one that matters most.
2. Should the three declined review items (429 pause, failure logging, no retry of refusals) be done in slice 2, when the eval runs more bursts?

*Final review fixes (human, 2026-11-29: 1, 2, 4, 5 and 6; 3 in slice 2)*
- `hold_type_defs.py` + `docs/hold_types.md`: "Other" = "Anything that isn't one of the types above (e.g. a feature with no clear grip type)." The "not for hard-to-tell holds" rule moved into `hold_type.SYSTEM_PROMPT` only.
- `api/main.py`: `/detect` passes its `started_at` to `run_hold_type_job(..., started_at)`, which passes classify 17 s less the time since then, clamped to 0–17 s. Stale comments fixed.
- `hold_type.py`: the retry budget is worked out once; the order comment mentions the job budget.
- `eval_hold_type.py`: `DEFAULT_BUDGET_S` 17 and `--budget` (0 = none).
- Tests (Tester): 6 tests in `test_main_hold_types.py` (budget from `started_at`, clamping, `/detect` passes the record's `started_at`, the eval default equals the job budget) → the four files **511 passed**.
- **Not yet confirmed by a full-suite run** (2026-11-29): the run after these fixes, which also covers the "Other" prompt change, was stopped when the laptop was turned off. Committed in `19f5db6` before it finished. **First thing next session, before `/start-slice 2`:** from `backend/`, run `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_worker.py tests/test_main.py -x`, then `uv run python -m pytest` (about 17 min). The last full run, before the final-review fixes, was 1119 passed, 1 skipped, 2 xfailed.

**Final review's concerns** (most severe first; nothing blocking. Fixed above, except 3)
1. **The new "Other" text reaches coaching and the labellers.** "Not for a hold that's just hard to tell: give that its most likely type" is an instruction to the classifier. But `HOLD_TYPE_DEFINITIONS` also goes into the coaching payload, where it contradicts "Holds without a type couldn't be classified - don't guess their type". It's also in the labelling table, which pushes labellers to guess. *Fix:* make the definition descriptive only, and keep the rule in `SYSTEM_PROMPT` and the "Low confidence" paragraph.
2. **The 1 s margin doesn't cover the gap between `started_at` and the start of `classify`:** the Redis write, task scheduling, and the first client build after a restart. *Fix:* pass `started_at` to the job and count the budget from it.
3. **The error is misleading when building the sheets uses up the budget:** it says "every hold type sheet failed (N sheets, retried 0)". *Fix:* its own message.
4. **The eval doesn't use the production budget** (`budget_s=None`), so slow-build photos look better than in production. *Fix:* pass `HOLD_TYPES_JOB_BUDGET_SECONDS` or add `--budget`.
5. **Stale comments** in `api/main.py` (lines 90–99, "SHEET + RETRY plus building the sheets") and the order comment in `hold_type.py`.
6. **Nit:** `_budget(RETRY_TIMEOUT_S)` is worked out twice in `classify`.

**Known issues / context for the next session**
- Slice 2 is next. It needs the human's labels on about 10 captures (2–3 of them twice) and should report accuracy by confidence band, the `other` rate, and run-to-run agreement.
- **Do in slice 2** (human, 2026-11-29):
  - **Log each sheet's failure reason:** pass, sheet and error, at warning level.
  - **Pause before retrying 429/529 errors and connection errors:** honour `retry-after`, or about 0.5–1 s, within the retry budget. Don't retry errors that can't succeed (400, 401, 403).
  - **Give the case where building the sheets uses up the budget its own error message** (final review, concern 3).
  - **Refusals stay retried:** they're rare, and the extra cost is about 0.01p.
- `backend/field_captures_scans.zip` is still untracked. Keep it out of `/checkpoint`.
- The burst numbers above predate the budget; re-run the eval once concern 4 is settled.

**Human:** Reviewed: no · Notes:

### 2026-11-28 · Slice 1: Haiku classifies every hold, end to end

**Status:** Complete.
- The human approved fixes for the first review's concerns 1–7, 9 and 10 (listed to the human as 1–9). They're done; see "Review fixes".
- The human then asked for coaching to wait for the types, plus the tidy-ups. Also done; see "Wait and tidy-ups".
- A second review followed. The human approved fixing all of it, and it's done; see "Second review fixes".
- A third review found no blocking bugs; its new concerns are below, and none are fixed yet.

**What changed**
- `backend/wall_analysis/hold_type.py` (new):
  - `HOLD_TYPES` and `HOLD_TYPE_DEFINITIONS` (match `docs/hold_types.md` exactly; tested).
  - `build_sheets`: each HOLD/VOLUME crop from the full-res photo, padded 25%, outline in magenta, id label, 150 px cells, **15 per sheet**.
  - `parse_answer`, and `classify`: one `claude-haiku-5-5` call per sheet in parallel; thinking off, effort low, json_schema output.
  - `HoldTypeError`, `get_async_client`.
- `backend/api/main.py`:
  - `HOLD_TYPES_ENABLED` (env, default on).
  - `/detect` writes `hold_types:{id}` = pending in the same transaction, then starts `run_hold_type_job` with `asyncio.create_task`, holding strong refs in `_hold_type_tasks`.
  - `GET /hold-types/{detection_id}`.
  - `_attach_hold_types` adds `type`/`type2` to the picked holds in `/analysis` when the job is done.
- `backend/coaching/worker.py` `build_route_data`: per-hold `type`/`type2`, and a `hold_types` block (guidance + definitions) only when a hold has a type. Without types, the payload is unchanged.
- `backend/accuracy_checks/eval_hold_type.py` (new): real Haiku run on `field_captures/`; prints time, cost and coverage, and saves sheets and answers to `%TEMP%/eval_hold_type`. Slice 2 adds accuracy.
- `docker-compose.yml`: `ANTHROPIC_API_KEY` is passed to the `api` service.
- Tests (Tester, written from the spec):
  - `tests/test_hold_type.py` and `tests/test_main_hold_types.py` (new); additions to `tests/test_worker.py`.
  - `tests/conftest.py` gets two autouse guards: the flag is off by default, and async `messages.create` is patched to raise, so no test can spend money.
  - `tests/test_main.py`: one mget test loosened.
- `spec.md`: the slice 1 contracts, the slice 1 decisions, and the answers to the Tester's questions (type2 dropped when type is unsure; flag values; no job after a 503; no types on `/analysis` with the flag off).

*Review fixes (same slice, after the human's OK)*
- **Partial failure** (human decision): a failed sheet gives "?" for just its holds; `classify` raises only if every sheet fails, and the result has `failed_sheets`.
- `hold_type.py`:
  - **Time limits:** `max_retries=1`, `REQUEST_TIMEOUT_S` 15, and `SHEET_TIMEOUT_S` 20 per sheet (retries and waiting for a slot included).
  - **Call limit:** `MAX_CONCURRENT_CALLS` 8 per process (one semaphore per event loop).
  - **Token cap:** `max_tokens` = 60 × holds + 200.
  - **Memory:** the photo is freed once the sheets are built (`del image`, and `run_hold_type_job` hands it over without keeping a reference).
  - `MACRO_VS_VOLUME` is taken word for word from the doc; stale comments fixed.
- `api/main.py`:
  - The pending record has `started_at`. GET reports pending older than `HOLD_TYPES_STALE_SECONDS` (60) as `failed`, and a non-object record as `failed` instead of a 500.
  - The job's final write is `xx=True, keepttl=True`.
  - Cancellation is passed on.
- `docker-compose.yml`: `HOLD_TYPES_ENABLED: ${HOLD_TYPES_ENABLED:-1}`, so the off switch works in Docker.
- `docs/hold_types.md`: "Second type" and "? (unsure)" rules added.
- `eval_hold_type.py`: prints failed sheets.
- Tests (Tester):
  - partial failure, the request settings pinned, time and call limits, the photo freed, the stale/corrupt GET cases, the TTL kept, cancellation
  - `/analysis` with a failing `hold_types:` read
  - the `_async_client` reset; `create=True` removed from conftest.
- `spec.md`:
  - the contract updated for all of the above
  - candidate added for slices 3–4: reuse types across photos by appearance (nearest neighbour on DINOv2 embeddings)

*Wait and tidy-ups (human, same slice)*
- `api/main.py`: **`/analysis` waits for pending hold types before starting coaching.**
  - `_read_hold_types` polls every `HOLD_TYPES_POLL_SECONDS` (0.25) until done or failed, a gone key, or `started_at + HOLD_TYPES_MAX_WAIT_SECONDS` (30).
  - The wait happens before the idempotency key is reserved, so duplicates can't start two tasks.
  - It logs the status it ended with and how many picked holds got a type.
- `backend/wall_analysis/hold_type_defs.py` (new): `HOLD_TYPES`, `HOLD_TYPE_DEFINITIONS` and `MACRO_VS_VOLUME`, with no heavy imports. `hold_type` re-exports them, and `coaching/worker.py` imports from here (no more PIL or anthropic import in the worker for a dict).
- `eval_hold_type.py`: `.env` reading handles `export`, quotes and inline comments, and the script stops with a clear error if there's no key.
- Tests (Tester): waits until done / failed / gone / time limit; no wait without `started_at`, with the flag off, or on a Redis error; duplicate requests start one task; the wait happens before the key is reserved; the log line; `hold_type_defs` imports nothing heavy and is re-exported.
- `spec.md`: the wait and `hold_type_defs` written into the contract.

*Second review fixes (human: "fix them all")*
- `hold_type.py`:
  - `MIN_CALL_SECONDS` (5): a sheet that gets its call slot with less than that left isn't sent ("?"), and the request `timeout` is min(`REQUEST_TIMEOUT_S`, time left).
  - Any exception while making or reading a sheet's call fails only that sheet.
- `api/main.py`:
  - **Shutdown:** the lifespan cancels running jobs and waits `HOLD_TYPES_SHUTDOWN_SECONDS` (3). A cancelled job writes failed/"cancelled" (best effort, `HOLD_TYPES_CANCEL_WRITE_SECONDS` 1), then re-raises.
  - `_write_hold_types`; `_stale_pending` (a `started_at` more than 60 s in the future, or not finite, counts as stale).
  - **The wait:** a local monotonic cap; a client disconnect ends it, and `/analysis` then returns 499 with no task and no key. It logs ok / missing / unreadable.
  - Malformed `done` records are skipped (no 500), and GET guards `types`.
- `docker-compose.yml`: `${HOLD_TYPES_ENABLED-1}` (so empty = off; replaces the `:-1` above), with a comment saying to use `docker compose up -d api`.
- `eval_hold_type.py`: uses `hold_type.get_async_client()` (the production retries), plus `--parallel N`.
- Tests (Tester):
  - late sheets not sent; request timeout; any exception fails one sheet
  - the time-limit order
  - cancel writes and lifespan cleanup
  - the local cap; the 499 on disconnect (raw ASGI); malformed `done` records
  - the log outcomes; bad `started_at` in GET
  - `/analysis` right after `/detect` while the real job runs
  - looser timing asserts; docker-compose pinned
- `spec.md`: the contract and "Second review fixes" in Decisions.

**Results**
- Tests:
  - before the review fixes:
    - the four hold-type files → **328 passed**
    - full suite → **942 passed, 1 skipped, 2 xfailed** (7 min 52 s)
  - after the review fixes:
    - the four hold-type files → **373 passed**
    - full suite → **987 passed, 1 skipped, 2 xfailed** (7 min 38 s)
  - after the wait and tidy-ups:
    - the four hold-type files → **391 passed**
    - full suite → **1005 passed, 1 skipped, 2 xfailed** (480 s)
  - **after the second review fixes (final):**
    - `uv run python -m pytest tests/test_hold_type.py tests/test_main_hold_types.py tests/test_main.py tests/test_worker.py` → **433 passed**
    - `uv run python -m pytest` → **1047 passed, 1 skipped, 2 xfailed** (18 min, on a machine busy with the reviewer)
- Accuracy checks: not run (scale, angle, bolts and detection are unchanged). App: unchanged.
- **Real Haiku run, 15 field captures, 713 holds, 15 per sheet:**

  | | Result | Target |
  |---|---|---|
  | Time (median / p90) | 3.21 s / 4.09 s | 5 s (AC 1) ✅ |
  | Cost (mean per photo) | $0.00122 ≈ 0.097p; largest photo, 115 holds: ≈ 0.23p | 0.3p (AC 4) ✅ |
  | Coverage | 98.9% | 95% ✅ |

  Types: jug 281, sloper 175, rail 97, crimp 55, volume 34, pocket 23, pinch 19, jib 12, ? 8, macro 6, other 3.
- **Sheet size vs time** (four slowest photos): 100 per sheet gave p90 8.7 s; 30 gave 6.0 s; 15 gave 3.7 s. The time is set by the longest answer (about 28 output tokens per hold). Cost rises a little because the system prompt repeats per call.
- **After the review fixes** (real Haiku, 3 captures incl. the 115-hold one): p90 3.68 s, 0.154p mean, 98.7% coverage, 0 failed sheets.
- **Burst of uploads** (`--parallel 5`, five of the largest captures at once, 379 holds, 27 sheets, real Haiku): p90 9.6 s, median 6.4 s, 0 failed sheets, 0.150p mean. The 8-call limit queues the sheets, so a burst misses the 5 s target. These times are also inflated by the eval decoding photos on the event loop (third review, item 3).
- **Accuracy: not measured yet** (slice 2).
- **Against the done-when:** met. A real photo gets types for all its holds; types reach the coaching prompt (tested with a fake model; the real-photo run stopped at `classify`). AC 2, 6 and 8 hold.

**Decisions** (recorded in spec: yes)
- A background job in the API, not Celery; no type restriction by class; no spend cap yet.
- 15 per sheet for speed.
- A failed sheet gives "?" for just its holds.
- Coaching waits for the types, up to 30 s from `/detect` (AC 6 amended to allow it).

**Questions for the human**
1. **Labels aren't stable between runs.** On the same photos, volumes went from 54 to 34 and macros from 13 to 6 when the sheet size changed. Slice 2's eval will show how much this costs in accuracy. It's a warning sign for the 95% target.
2. **The third review's concerns** (below): which should be fixed? The same-photo cache (offered, not approved) is still open too.
3. **Call limit:** 8 calls at once keeps a burst of uploads under the API's rate limit, but 5 big photos at once took 9.6 s (p90). Raise it (e.g. to 16), if your API tier's rate limit allows?

**Third review's concerns** (most severe first; the second review's 2–10 are confirmed resolved, and 1 is fixed in this entry)
1. **This handover was out of date:** fixed in this entry. The 83 MB zip must stay out of `/checkpoint`.
2. **The lifespan test loads the real YOLO model in a background thread** (`tests/test_main_hold_types.py`). A different test order could make `test_detection.py`'s "loads once" test fail, and in cloud sessions it logs a warm-up error. *Fix:* patch `api.main._warm_model` in that test.
3. **`--parallel` in the eval decodes photos on the event loop** and keeps them decoded through the calls. Times are inflated, sheets can falsely get "?", and memory is high; one bad capture aborts the batch. *Fix:* use threads, drop the photo early, and `return_exceptions`.
4. **`/analysis` waits on a record GET already calls failed** (a `started_at` more than 60 s in the future). *Fix:* stop waiting when `_stale_pending` is true.
5. **An SDK retry after a 15 s timeout isn't covered by `MIN_CALL_SECONDS`;** it would probably be cut off and might be billed (rare). *Fix:* no retry when too little time is left.
6. **The cancel cleanup only runs on a graceful shutdown;** `docker compose stop` sends SIGKILL after 10 s if an `/analysis` is still waiting. The 60 s stale rule covers it. *Fix:* accept it, or raise `stop_grace_period`.
7. **Log:** a disconnect logs "pending", the same as a wait that ran out. *Fix:* log "disconnected".
8. **The new time-limit tests have about 0.25 s of headroom** and could flake on a busy machine. *Fix:* widen them.

**Second review's concerns** (all fixed above; listed for the record)
1. **Docs out of date** (this entry, and AC 6 vs the wait). Fixed in this entry and spec AC 6. The zip must stay out of `/checkpoint`.
2. **A request the client abandoned mid-wait still starts coaching.** Starlette doesn't cancel the handler on disconnect, and the app uses a new key per press. If the app is killed during "Submitting…" and the user resubmits, they pay for two coaching runs. *Fix:* check `request.is_disconnected()` on each poll.
3. **The wait is bounded only by the stored `started_at` against the wall clock.** A clock step back (sleep / Docker Desktop resync) or a bad `started_at` could hold `/analysis` for up to an hour. *Fix:* also stop at a local `time.monotonic()` deadline; GET treats a future `started_at` as stale.
4. **A sheet that gets its call slot late still sends a request it can't finish** (billed, then cut off at 20 s); a retry after a 15 s timeout rarely fits either. *Fix:* skip the call, or shrink the request timeout, when too little time is left.
5. **An unexpected error while reading a successful response** (not an `HoldTypeError`) fails the whole photo instead of one sheet, and the other sheets run on unattended. *Fix:* catch `Exception` per sheet.
6. **docker-compose off switch:** `${HOLD_TYPES_ENABLED:-1}` turns an empty value **on** (the spec says empty = off), and the comment's "restart the api" doesn't re-read `.env` (it needs `docker compose up -d api`). *Fix:* `${HOLD_TYPES_ENABLED-1}` and the right command.
7. **Cancellation (`--reload` on every save) still writes nothing,** so the app sees "pending" for 60 s and `/analysis` waits up to 30 s. *Fix (needs a spec change):* a best-effort `failed` write on cancel.
8. **`/analysis` could 500 on a malformed `done` record** (`"types": null`); GET was hardened but this path wasn't. The log also calls a Redis error "missing". *Fix:* check `types` is a list.
9. **Test gaps:**
   - `/analysis` posted while the real job is still running
   - the log for a wait that ran out, and for a Redis error
   - no check that `MAX_WAIT > SHEET_TIMEOUT` and `STALE > MAX_WAIT`
   - a few tight timing asserts that may flake on a busy machine
10. **The eval builds its own client (2 retries) instead of the production one (1),** and runs photos one at a time, so it doesn't measure competition for call slots.


**First review's concerns** (most severe first, summarised; 1–7, 9 and 10 fixed above; 8 by the wait; 12 by the tidy-ups)
1. **A dead job leaves "pending" for the whole hour.** An API restart (`--reload` on every save), cancellation, or a Redis blip on the final write means the app can't tell slow from dead. *Fix:* store a start time; GET reports stale pending as `failed`; best-effort `failed` on cancel.
2. **The 30 s timeout is per attempt, and the SDK retries twice** (honouring up to 60 s `retry-after`), so one sheet can take about 3.5 min. *Fix:* `max_retries` 0–1, a 10–15 s timeout, and an overall `asyncio.timeout` per photo.
3. **The full-res photo (37–146 MB decoded) stays in memory until all calls finish.** *Fix:* build the sheets, then drop the image before the network calls.
4. **`gather` doesn't cancel the other sheets when one fails** (they're billed and discarded), and nothing limits concurrent calls across photos. *Fix:* `TaskGroup` plus a semaphore. *Question:* should one failed sheet give "?" for its holds instead of failing the whole photo? That's a spec change.
5. **`HOLD_TYPES_ENABLED` isn't passed through docker-compose,** so the off switch doesn't work in Docker. *Fix:* one line.
6. **`max_tokens` 4096 per sheet:** a runaway answer could cost about 3p per photo. *Fix:* scale with the hold count (about 60 per hold). Also record that "skip tiny/low-confidence detections" is deferred.
7. **The prompt's type2 / unsure rule isn't in `docs/hold_types.md`** (the same-change rule). *Fix:* add a line.
8. **Race:** if `/analysis` runs while the job is still running, coaching has no types but the app shows them later. *Fix:* log what `/analysis` saw; optionally wait 1–2 s.
9. **Small gaps:** GET 500s on non-dict JSON; the final write resets the TTL (use `xx=True, keepttl=True`).
10. **Test gaps:**
    - request kwargs (schema, thinking, max_tokens) aren't pinned
    - no `/analysis` Redis-failure test for `hold_types:`
    - no stale-job tests
    - `_async_client` is left set to a mock across tests
    - `create=True` in conftest could hide a flag rename
11. **Prompt injection: low risk.** The output is enum-limited and no free text is passed on.
12. **Nits:** stale comments (sheet size, "both keys"); the worker imports PIL just for a dict; the eval's `.env` parsing.

**Slice 1 follow-ups (human, 2026-11-28: record now, do in the next session, before slice 2)**
1. **No "?" from late sheets.** The human: "it is not acceptable for a hold to show ?, we need to classify for coaching output."
   - Today a sheet that gets its call slot with under `MIN_CALL_SECONDS` left isn't sent, and its holds get "?" (`hold_type._classify_sheet`).
   - Replace this so the sheet is still classified. Options to propose at the start of the session:
     - (a) re-queue late or failed sheets for a second pass with a fresh time budget
     - (b) give each sheet its own deadline from when it gets its slot, not from when the photo started
     - (c) before coaching, `/analysis` classifies any picked hold that's still "?" in one small call.
   - Likely (a) + (c): every picked hold reaching coaching has a type.
   - **Spec changes needed:** the contract's partial-failure rule ("a failed sheet gives \"?\"") and the `MIN_CALL_SECONDS` rule; AC 1 / AC 3 coverage (the human also said coverage ≥ 95% earlier). Ask the human whether "no ?" applies to every hold or only to the picked holds that go to coaching, and whether the model's own "unsure" answers are covered too.
   - **Human's answers (2026-11-28):**
     - "No ?" applies to **every hold**, not only the picked ones.
     - Approach **(a) + (c)**: re-queue late or failed sheets once with a fresh time budget, and `/analysis` classifies any picked hold still without a type in one small call before coaching.
     - **Remove "?" from the answer schema:** Haiku always gives its best guess plus a confidence. Ids it leaves out go through the re-queue. `docs/hold_types.md`'s "? (unsure)" rule becomes "low confidence" in the same change.
     - The human runs `/checkpoint` on slice 1 first, so the follow-ups are their own diff.
2. **Raise `MAX_CONCURRENT_CALLS` from 8 to 16.** Re-measure with `uv run python -m accuracy_checks.eval_hold_type --parallel 5 174447 174346 173154 174142 173344`, after the eval fix in item 3b below. Baseline at 8: p90 9.6 s. Watch for 429s against the account's rate limit.
3. **Fix all of the third review's concerns** (listed above in this entry), including the optional one:
   - a. The lifespan test loads the real YOLO model: patch `api.main._warm_model` in that test.
   - b. Eval `--parallel`: decode and build sheets in threads, drop the photo before the calls, `return_exceptions` in the batch.
   - c. `/analysis` stops waiting when `_stale_pending(record)` is true.
   - d. **(item 4, included)** No SDK retry when too little time is left for one: e.g. `with_options(max_retries=0)` when under `REQUEST_TIMEOUT_S + MIN_CALL_SECONDS` remains. Revisit together with follow-up 1.
   - e. The cancel cleanup on a hard kill: accept the 60 s stale rule, or raise `stop_grace_period` for the api in docker-compose. Propose one. **Human (2026-11-28): accept the 60 s stale rule; no change.**
   - f. Log "disconnected" instead of "pending" when the client leaves mid-wait.
   - g. Widen the headroom in the tight time-limit tests (Tester).
4. Then re-run the four hold-type test files, the full suite and the reviewer, and update this entry.

**Known issues / context for the next session**
- **Disconnect limit:** `/analysis` only notices a client that has gone if the TCP close reaches uvicorn. A killed app is noticed; a dropped network isn't until TCP times out. The reviewer judged this acceptable.
- **Label stability:** the same holds got different types between runs (volumes 54 → 34, macros 13 → 6 when the sheet size changed). Slice 2 must measure run-to-run agreement as well as accuracy.
- **Contact-sheet detail:** the crops are shrunk to 150 px cells. Slice 2 should compare sheet crops with full-size crops on the labelled holds (a small crimp vs an edge could lose detail).
- `backend/field_captures_scans.zip` (83 MB) is untracked and not gitignored (only the folder `backend/field_captures_scans/` is). Keep it out of every `/checkpoint`, or ask the human to add it to `.gitignore`.
- Slice 2 needs the human's labels: about 10 captures, 2–3 of them twice. The eval script exists; slice 2 adds a labelling helper and the accuracy scoring.
- The sheets in `%TEMP%/eval_hold_type/<capture>/` show what Haiku sees.
- Haiku 5.5 pricing used for cost: $0.10 / $0.50 per million tokens. Pence use 0.79 GBP/USD.

**Human:** Reviewed: no · Notes:

**Docs to update when #43 is done:**
- `architecture.md`: the hold-type stage and the `/hold-types` endpoint.
- `decisions.md`: detect then classify; the VLM vs local choice and the eval numbers; the cost controls.
- `testing.md`: `eval_hold_type.py` and the labelled captures.
