# Overhaul linting for frontend and backend: handover (#58)

Slice status and the slice log for this issue. The contract is in `spec.md`; the milestone's order and status are in `../milestone.md`.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Ruff + ESLint config; fix every existing problem | ✅ Done 2026-11-30 |
| 2 | `lint.yml`: lint, auto-fix patch, Claude fix-up, fix-up PR | ☐ To do |
| 3 | Test PR; `docs/Linting.md`; held docs | ☐ To do |

**Needs from the human:**
1. Add #58 to `docs/milestones/v0.2/milestone.md` (left alone here: #38 has uncommitted edits to it).
2. Run `uv run python -m accuracy_checks.eval_scale --accuracy ../mobile/ML-Rock-Climbing-App/assets/known_measurements/reference/*.jp*g` locally (needs `models/best.pt`): `wall_analysis/bolts.py` had a variable rename.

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
- Accuracy: `eval_field` output identical on main and this branch (angles median 1.2 / p90 3.5 / max 5.2, n=29; distances 9/9). `eval_scale` can't run in the cloud (no `models/best.pt`), so the human should run it locally.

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
