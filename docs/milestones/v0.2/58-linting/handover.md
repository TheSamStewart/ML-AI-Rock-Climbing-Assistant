# Overhaul linting for frontend and backend: handover (#58)

Slice status and the slice log for this issue. The contract is in `spec.md`; the milestone's order and status are in `../milestone.md`.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Ruff + ESLint config; fix every existing problem | ✅ Done 2026-11-30 |
| 2 | `lint.yml`: lint, auto-fix patch, Claude fix-up, fix-up PR | ✅ Done 2026-11-30 (Claude step unverified: no API key yet) |
| 3 | Test PR; `docs/Linting.md`; held docs | ✅ Done 2026-11-30 |
| 4 | End-to-end test with the API key; fix found by it | ✅ Done 2026-11-30 |

**Needs from the human:**
1. ~~Add the `ANTHROPIC_API_KEY` secret and allow Actions to create PRs~~ (done 2026-11-30).
2. Make **lint** a required check on `main` (Settings → Rules → Rulesets). The cloud session can't change repo settings.
3. Check the mode slider and the 120 s analysis timeout on a phone.
4. After review: close test PR #60 and its fix-up PR, delete branches `claude/58-lint-test` and `lint-fixup/pr-60`.
5. ~~Add #58 to `milestone.md`~~: not needed, #58 isn't part of a milestone.
6. ~~Run `eval_scale` locally~~ (done 2026-11-30, no change: see slice 3).

## Rules for agents
1. At the start of a session, read Status and the newest log entry.
2. At the end of each slice (`/handover`), update Status and add an entry at the **top** of the Slice log, using the template in `docs/milestones/_templates/handover.md`.
3. Don't rewrite past entries. If one was wrong, correct it in the new entry.
4. Be specific: file paths, function names, exact test output.

## Notes for the held docs (last slice)
- `docs/testing.md`: lint commands; `npm run lint` is now `eslint .` and clean (no more "3 pre-existing problems").
- `docs/architecture.md`: CI now has `lint.yml` alongside `pytest.yml` and `load-test.yml`.
- `docs/decisions.md`: Ruff rule set and pin; whole-app ESLint; fix-up PR rather than pushing to PR branches.
- `CLAUDE.md`: its "3 lint problems pre-exist" line is out of date.

## Slice log (newest first)

### 2026-11-30 · Slice 4: end-to-end test with the API key

**Status:** Complete. All acceptance criteria met.

**What changed**
- `.github/workflows/lint.yml`: the first real Claude run (re-run of 46475707915) reported success but changed nothing. Both of its edits were denied, because the action loads `.claude/settings.json`, and the branch guard hook blocks edits on CI's detached HEAD. Fixes:
  - Claude now works on a local `claude/lint-fixup-pr-<n>` branch (never pushed), which the guard allows.
  - A new step reports any denied tool calls in the job summary and the fix-up PR.
  - `uv run -q` keeps uv's venv/download messages out of the lint output.
- `spec.md`: #58 isn't part of a milestone (the human's call); `docs/Linting.md` is its documentation.

**Results** (run 46480714379 on test PR #60)
- `lint` ❌ as intended (I001, F401, F841); auto-fix cleared I001 and F401.
- `claude-fix` ✅: Claude removed `unused_result = os.getcwd()`, and Ruff then passed. No denied tool calls.
- `open-fixup-pr` ✅: opened **#61** (`lint-fixup/pr-60` → `claude/58-lint-test`). The body lists the auto-fix and Claude's per-fix explanation (file, rule, what and why), and says nothing was left unfixed.
- AC: 1–6 all ✅. AC4 and AC5 are now seen end to end.
- `eval_scale` (human, locally): unchanged, see slice 3.

**Known issues / context for the next session**
- Making `lint` a required check on `main` must be done by the human (Settings → Rules → Rulesets); the cloud session can't write repo settings.
- Close #60 and #61 and delete their branches once #59 is reviewed.

**Human:** Reviewed: no · Notes:

### 2026-11-30 · Slice 3: test PR, docs/Linting.md, held docs

**Status:** Complete for what CI can show without the API key and the Actions PR setting (AC5: partly met, see Results).

**What changed**
- New `docs/Linting.md`: what Ruff and ESLint check and what they stop, how to run them locally, the PR fix-up flow, one-time repo setup.
- Held docs (lint/CI facts only): `docs/architecture.md` (`lint.yml`, `Linting.md` in the directory map), `docs/testing.md` (status row, `ruff check` and `npm run lint` under Running locally), `docs/decisions.md` (new "Linting: Ruff, ESLint and fix-up PRs" entry).
- `CLAUDE.md` and `.claude/skills/handover/SKILL.md`: `npm run lint` is clean now (was "3 lint problems pre-exist").
- `.github/workflows/lint.yml`, from the test: "Save/Upload Claude's patch" only run once Claude has run (they ran after the key check and failed with "Not a git repository"); a refused `gh pr create` now names the setting to turn on and puts the would-be PR body in the job summary.
- Test PR #60 (`claude/58-lint-test` → this branch, "DO NOT MERGE: #58 lint test"): `backend/api/lint_test_58.py` with F401 + I001 (auto-fixable) and F841 (not).

**Results** (run 46475707915, the second run on #60; the first, 46475377451, behaved the same apart from the two bugs fixed above)
- `lint`: ❌ as intended. Reported `I001`, `F401` and `F841` in `api/lint_test_58.py`; auto-fix cleared I001 and F401; F841 left.
- `claude-fix`: ❌ as intended, at the first step: `ANTHROPIC_API_KEY repo secret is not set, so the Claude fix-up was skipped...`. Claude itself has **not** run yet (the action's inputs, model id and permissions are unverified).
- `open-fixup-pr`: committed the auto-fix to `lint-fixup/pr-60` (diff: removes `import json` only) and pushed it ✅. Opening the PR failed: `GitHub Actions is not permitted to create or approve pull requests`. The job now says: "Turn on Settings > Actions > General > Workflow permissions > 'Allow GitHub Actions to create and approve pull requests', then re-run this job."
- `close-stale-fixup`: skipped (lint had problems) ✅.
- Main PR #59: Lint ✅ on every push (e.g. run 46475704292); Pytest ✅ on df10e7d (run 46474720489), which already held all of slice 1's code changes.
- `eval_scale --accuracy` (run by the human, 2026-11-30): in-panel reach-range p95 1.0 / 1.7 / 2.7 / 2.9% on IMG_7500 / 7502 / 7503 / 7504, worst photo 2.9%, pooled 1.9%. Identical per photo to #35's run (pooled 2.0% there; the pooled figure varies with the fold draw). The `bolts.py` rename changed nothing.
- AC status at the end of this slice: 1 ✅, 2 ✅, 3 ✅ (fixes pushed to the fix-up branch; the PR was waiting on the setting), 4 and 5 partly (completed in slice 4), 6 ✅.

**Decisions** (recorded in spec: yes)

**Questions for the human:** none.

**Known issues / context for the next session**
- With the key and setting in place, re-run the Lint workflow on #60. Check that Claude removes `unused_result` (keeping `os.getcwd()` or the variable as it sees fit), writes `SUMMARY.md`, and that the fix-up PR body reads well. If claude-code-action complains about the token, try dropping `github_token` (it then needs the Claude GitHub App and `id-token: write`).
- Fix-up PRs opened by `GITHUB_TOKEN` don't run checks themselves (documented in `Linting.md`).
- Cosmetic: setup-uv prints a `VIRTUAL_ENV ... does not match` warning before Ruff output; harmless.
- The issue folder stays here (not `completed/`), and `milestone.md` is untouched: #58 isn't in it yet, and AC4/5 wait on the human.

**Human:** Reviewed: no · Notes:

### 2026-11-30 · Slice 2: Lint workflow

**Status:** Complete

**What changed**
- New `.github/workflows/lint.yml`: jobs `lint`, `claude-fix`, `open-fixup-pr`, `close-stale-fixup`; design and security in spec.md Decisions.
- Reviewer findings fixed in commit 6bfe814: `!cancelled()` instead of `always()`; Claude patches touching `.github/`, `.claude/`, `CLAUDE.md`, lint config, `pyproject.toml`, `uv.lock` or `package*.json` are dropped; `overwrite: true` on artifacts; a run with nothing to propose closes a stale fix-up PR; a failed Claude-artifact download is reported; PR body capped under GitHub's 65,536 chars; `persist-credentials: false` with an explicit token on the push.
- Accepted (spec): `npx eslint` in `claude-fix` runs PR-controlled config with the API key in the environment. Same-repo authors only, so no escalation.

**Results:** Lint ✅ on #59. YAML parses; actionlint couldn't be run in the cloud session (downloading and running its binary was blocked), so GitHub's own run is the validation.

**Decisions** (recorded in spec: yes)

**Human:** Reviewed: no · Notes:

### 2026-11-30 · Slice 1: Ruff + ESLint config, existing problems fixed

**Status:** Complete

**What changed**
- `backend/pyproject.toml`: `[tool.ruff]` (`src = [".", "tests"]`, so sibling test modules sort as first-party), `[tool.ruff.lint] select = ["E4","E7","E9","F","I"]`; new `lint` dependency group (`ruff==0.17.6`), included in `dev`.
- `backend/uv.lock`: adds Ruff only (31 lines). Regenerated with uv 0.10.12: this container's uv 0.11.32 also rewrote unrelated nvidia platform markers.
- `ruff check --fix` (20 fixes): import sorting in 19 files (`accuracy_checks/{draw_volume_corners,eval_angle,eval_field,eval_scale,eval_volume,eval_volume_field}.py`, `api/{main,redis_client}.py`, `coaching/worker.py`, `wall_analysis/{angle,volume,volume_scan}.py`, `tests/{conftest,test_main,test_main_angle,test_scale_panels,test_volume_scan,test_worker}.py`) and one f-string with no placeholders in `eval_volume.py`.
- Fixed by hand (7):
  - E741 ambiguous name `l`: `wall_analysis/bolts.py` (`_line_hits`, `l` → `ln`), `accuracy_checks/fakewall.py` (`_base_wall`, → `ln`), `tests/test_scale_panels.py` (`_purity`, → `lab`).
  - E702 semicolons: `accuracy_checks/draw_volume_corners.py` (`on_mouse`), split onto two lines.
  - F841: `accuracy_checks/eval_volume.py`, unused `fsum = summarise(frows)` removed (`summarise` has no side effects).
  - E402: `tests/test_angle.py`, `from types import SimpleNamespace` moved to the top.
- App:
  - `package.json`: `"lint": "eslint . --max-warnings=0"` (was `expo lint`, which skips `hooks/`, `utils/`, `api/`; warnings now fail too, matching CI).
  - `app/_layout.tsx`: unused `StrictMode` import removed (no-unused-vars warning).
  - `components/CameraScreen.tsx`: `useTestPhoto` → `loadTestPhoto`. It isn't a hook, so the name tripped `rules-of-hooks`; no behaviour change.
  - `components/ModeSlider.tsx`: the "position changed?" check moved into the gesture's `onEnd` worklet using a `selectedIndex` shared value, replacing `selectedRef` (fixes `react-hooks/refs`). `onModeChange` still fires only on a real change.
  - `hooks/useGetClimbAnalysis.tsx`: the 120 s timer now starts in `queryFn` (the first GET), keyed by `task_id`; `timedOut` is derived from a `timedOutTaskId` state, so it resets for a new task without an effect (fixes `react-hooks/purity` and `set-state-in-effect`). Timeout length unchanged; the wall-angle readout is untouched.

**Results**
- Baseline on main (58fbeb7), Ruff `E4,E7,E9,F,I` with the final config: 27 problems (I001 19, E741 3, E702 2, F541 1, E402 1, F841 1). Now: `uv run ruff check .` → `All checks passed!`
- Baseline ESLint, whole app: 5 problems (4 errors: `react-hooks/rules-of-hooks`, `react-hooks/refs`, `react-hooks/purity`, `react-hooks/set-state-in-effect`; 1 warning: `@typescript-eslint/no-unused-vars`). `expo lint` reported only 3 of them. Now: `npm run lint` → clean.
- `npx tsc --noEmit` → no errors.
- `uv run python -m pytest -m "not slow"` → 760 passed, 4 failed, 1 skipped, 36 deselected, 1 xfailed. The 4 failures (`test_main.py::test_detect_non_image_is_422`, `test_detect_truncated_image_is_422`, `test_volume_scan.py::test_unreadable_photo_422`, `test_unreadable_frame_422`) are `ModuleNotFoundError: No module named 'pi_heif'`, raised by ultralytics in this container. `test_volume_scan.py` fails the same way on unchanged main here, and main's CI is green (run 46466099990), so it's an environment issue, not this change.
- Accuracy: `eval_field` output identical on main and this branch (angles median 1.2 / p90 3.5 / max 5.2, n=29; distances 9/9). `eval_scale` can't run in the cloud (no `models/best.pt`); the human ran it later (see slice 3).

**Decisions** (recorded in spec: yes): rules, fix-now, whole-app ESLint, Ruff pin.

**Review** (reviewer subagent), all handled in this slice:
- Ruff baseline was miscounted as 28 / 20 files (measured before `src = [".", "tests"]`); corrected to 27 / 19 here and in the spec.
- `eslint .` would also lint generated folders locally: added `.expo`, `.expo-shared`, `web-build`, `android`, `ios`, `expo-env.d.ts` to the `ignores` in `eslint.config.js` (same list as `.prettierignore`).
- Ruff wrapped two commented local imports awkwardly (`wall_analysis/angle.py` `bolt_candidates`, `wall_analysis/volume.py` `wall_plane`): moved each comment onto the line above.
- `useGetClimbAnalysis`: the timer now starts at the first GET, not at mount. If TanStack ever pauses that fetch (offline, once NetInfo is wired into `onlineManager`), the timeout waits for it. Latent today; comment added.
- Left as is: `accuracy_checks/eval_volume.py` still builds `frows` and never reads it (Ruff doesn't flag `+=`). Harmless; not a lint problem.

**Questions for the human:** none.

**Known issues / context for the next session:** no app unit tests exist for `ModeSlider` / `useGetClimbAnalysis`; check the mode slider and the 120 s analysis timeout on a device.

**Human:** Reviewed: no · Notes:
