# CLAUDE.md

@docs/Agents.MD

## Start here
- The workflow is milestone → GitHub issue → slices (`docs/docs.md`). One issue = one branch named `<type>/<n>-<slug>` (e.g. `feat/43-hold-type`). The branch name tells you the active issue; the SessionStart hook prints it.
- Read the issue's docs in `docs/milestones/<version>/<n>-<slug>/`. A finished issue's folder moves to `docs/milestones/<version>/completed/<n>-<slug>/`. In `handover.md`, read Status and the newest Slice log entry; `spec.md` is the contract.
- Read the milestone's order, blockers and needs-from-human in `docs/milestones/<version>/milestone.md`.
- Read by section, not whole files.
- Finished features from before this workflow are in `docs/features_deprecated/`: the `wall_size_hold_distance.md` spec and its archived `*_handover.md`.
- Architecture: `docs/architecture.md`. Why things are the way they are: `docs/decisions.md`.
- Slash commands:
  - `/start-issue`: draft the issue's spec and handover
  - `/start-slice <n>`: plan a slice
  - `/handover`: close a slice
  - `/checkpoint`: commit and push (human only)
- `.claude/hooks/branch_guard.mjs` blocks Edit/Write on `main` or on a branch with no issue number. Don't get round it with Bash. Ask the human to create or rename the branch.

## Commands
From `backend/`:
- Full suite: `uv run python -m pytest`
- One file: `uv run python -m pytest tests/test_scale.py -x`
- Fast only: `uv run python -m pytest -m "not slow"`
- Accuracy (run before and after any change to scale, angle, bolts or detection): `uv run python -m accuracy_checks.eval_field`, `uv run python -m accuracy_checks.eval_scale --accuracy ../mobile/ML-Rock-Climbing-App/assets/known_measurements/reference/*.jp*g`, `uv run python -m accuracy_checks.eval_angle ../mobile/ML-Rock-Climbing-App/assets/known_measurements/reference/*.jp*g`. The scale and angle checks need the photos passed in; the `*.jp*g` glob needs Git Bash (in PowerShell, name the photos)
- Backend layout: `api/` (FastAPI app + Redis client), `coaching/` (Celery worker + coaching prompt), `wall_analysis/` (detection, bolts, scale, angle, volumes), `accuracy_checks/` (dev-only eval scripts and synthetic walls, run with `-m` from `backend/`), `tests/` (pytest; `tests/load/` is the load-test script)

From `mobile/ML-Rock-Climbing-App/`:
- `npx tsc --noEmit`
- `npm run lint` (3 lint problems pre-exist)

## Conventions
- The backend works in bolt spacings (grid units). Only the app and `worker.py` convert to cm.
- Angles are degrees from vertical, + overhang / − slab, with the same sign in `angle.py`, `volume.py`, `worker.py` and the app.
- Photos reach `/detect` at full resolution (bolt detection needs ~3200 px).
- Backend and app types are kept in sync by hand: `COACHING_OUTPUT_SCHEMA` (`worker.py`) <-> `ClimbStep`/`ClimbAnalysis` in `api/getClimbAnalysis.tsx`; limits in `utils/boltSpacing.ts` and `utils/climberStats.ts` <-> `main.py`.

## Product rules
- Never remove the wall-angle degree readout in the app. If a change would, remind the human.
- Until the current issue is complete, don't edit `docs/architecture.md`, `docs/testing.md`, `docs/decisions.md` or `mobile/ML-Rock-Climbing-App/assets/known_measurements/notes/measurements.md`. Spec edits and per-slice handover entries are fine. Keep notes of what they'll need in the issue's handover, and update them in the issue's last slice (`/handover` does this).
- Remind the human to commit (`/checkpoint`) at the end of each slice, and whenever uncommitted work spans more than one slice.

## Cloud sessions (claude.ai/code)
- `backend/models/best.pt` is deliberately not in the repo, so the YOLO slow tests skip. Don't try to fetch it.
- Work on your own `claude/*` branch and open a pull request. Never merge, never push to `main` or the human's branches.

## Anti-slop rules
Every line must earn its place.
- Build only what the current task needs. No speculative features, options,
  config flags or "future-proofing".
- No unnecessary abstractions: no base classes, wrappers, factories or helper
  layers with only one user. Prefer a plain function.
- Reuse existing code before writing new code. Prefer editing or deleting over
  adding.
- No new dependencies unless they clearly beat a few lines of our own code.
- No dead code, commented-out code, placeholder TODOs or unused imports.
- No defensive checks for things that can't happen. Validate at boundaries
  (user input, image loading, model output), not everywhere.
- Comments explain *why* or *the maths*, not what obvious code does.
- No logging/print noise left in. No verbose docstrings on trivial functions.
- Keep changes minimal and focused. Don't reformat or refactor unrelated code.
- Before finishing a task, review your own diff and remove anything that
  isn't required.

  ## How to work with me
- I own the product goals and priorities. You own the technical implementation.
- Make low-level decisions yourself (libraries, structure, naming, algorithms,
  error handling). Choose the option that best fits the priorities below and
  follows existing patterns in the codebase. Don't ask me to pick between
  technical options. Pick one, then state the choice and reason in one line.
- Only stop and ask me when a decision:
  - changes what the climber sees or the coaching advice they get
  - adds a paid service, new external dependency, or ongoing cost
  - affects user data, privacy or security
  - is hard to undo later
- When you do ask, explain in plain, non-technical terms what each option means
  for the product, and give your recommendation.
- Log notable decisions in DECISIONS.md (one or two lines each: what, why).

## Project priorities
Goal: give climbers accurate coaching feedback as quickly as possible.
Most current features derive measurements from images using maths.

1. **Accuracy first.** A wrong measurement means wrong coaching. Never trade
   correctness for speed.
2. **Speed second, but it still matters.** Once results are correct, make them
   fast. Don't accept a large slowdown for a marginal accuracy gain. If a
   meaningful trade-off exists, flag it to me with rough numbers
   (e.g. "+2% accuracy, +400ms per image").

   ### Image maths rules
- Be explicit about units, coordinate systems and image orientation. Comment
  each formula with what it computes and where it comes from.
- Vectorise numeric work (e.g. NumPy) instead of Python loops. Don't compute the
  same value twice. Cache or reuse intermediate results.
- Every maths function gets tests with known inputs and expected outputs,
  including edge cases (missing/low-confidence detections, extreme angles,
  partial occlusion, odd image sizes).
- When input data is too poor for a reliable result, say so. Don't return a
  confident-looking number. Low-confidence output must be marked as such.
- Don't swap a validated formula or model for a "simpler" one without showing
  it gives the same results on the existing tests.