---
name: handover
description: Close the current slice. Runs the tests and accuracy checks, has the reviewer subagent review the changes since the last commit, writes the handover entry and updates the Overview. Use at the end of every slice.
# inherit: writes the log from this session's work on the session model the spec chose, keeping the prompt cache; test runs and doc moves go to cheaper agents below (#62).
model: inherit
---

Close the current slice. Report results faithfully: if something fails, say so with the output.

1. **Run the checks on the `test-runner` agent.** It runs the commands, then reports counts and failures verbatim and judges nothing. Launch it with every command that applies, each written out in full with its folder (it runs exactly what it's given). It runs in the background: start the review (step 4) while it runs, and do steps 2–3 when its report arrives.
   - **Tests**, from `backend/`: the test files touched this slice, `uv run python -m pytest <files> -x`, then the full suite, `uv run python -m pytest -q --tb=short`, even if the first run fails. Rerun one failing test with full output yourself if the short traceback isn't enough.
   - **Accuracy**, only if scale, angle, bolts or detection changed (`wall_analysis/scale.py`, `angle.py`, `bolts.py`, `detection.py`, or what they call), from `backend/`: `uv run python -m accuracy_checks.eval_field` and `uv run python -m accuracy_checks.eval_scale --accuracy ../mobile/ML-Rock-Climbing-App/assets/known_measurements/reference/*.jp*g`, plus `uv run python -m accuracy_checks.eval_angle` with the same photos if angles changed.
   - **App**, only if files under `mobile/ML-Rock-Climbing-App/` changed, from that folder: `npx tsc --noEmit` and `npm run lint`.
2. **Check the report.** Every command must be there, with a pytest summary line or the full check output. If one is missing or the numbers don't add up, run that command yourself, in the background if it may pass 10 minutes (see *Model routing* in `docs/Agents.MD`).
3. **Judge the results yourself.** Record the pass/fail/skip counts. Compare the accuracy numbers with the previous handover entry and say plainly whether anything got worse. Report any `tsc` or lint problem (lint is clean since #58).
4. **Review.** Launch the `reviewer` subagent (with `model: "sonnet"` only if every changed file is a Sonnet path in *Opus or Sonnet*, `docs/Agents.MD`) on the changes since the last commit (`git diff HEAD` plus untracked files), with this slice's file list. List its concerns for the human. Fix one only with the human's OK.
5. **Write the entry** at the **top** of the Slice log in the issue's `handover.md`. The issue comes from the branch: `git branch --show-current` gives `<type>/<n>-<slug>`, and the docs are in `docs/milestones/*/<n>-<slug>/` (or `docs/milestones/*/completed/<n>-<slug>/` once the issue is done).
   - Use the entry template in `docs/milestones/_templates/handover.md`: Status, What changed, Results, Decisions, Questions for the human, Known issues, `**Human:** Reviewed: <yes/no>`.
   - Keep it short and specific: file paths, function names, exact test output.
6. **Update status.**
   - In the issue's `handover.md`: the Status table row for this slice, and "Needs from the human" if it changed.
   - If this was the issue's last slice and its acceptance criteria are met:
     - Bring the held docs up to date from the notes in the issue's handover: `docs/architecture.md`, `docs/testing.md`, `docs/decisions.md`, and `notes/measurements.md` if measurements changed. Project-wide decisions from the spec go into `decisions.md`.
     - If the issue has a row in `milestone.md`, set it to ✅ Done. Update "Needs from you" there, and unblock (⏸ → ☐) any issue that was waiting only on this one. An issue with no row (one outside the milestone) gets none.
     - Hand the folder move and the link fixes, and nothing else, to the `general-purpose` agent with `model: "haiku"`, giving it the issue number, slug and version: move the issue's folder into the milestone's `completed/` folder with a plain `mv`, not `git mv` (`docs/milestones/<version>/<n>-<slug>/` → `docs/milestones/<version>/completed/<n>-<slug>/`), then fix links to it in `milestone.md` and in other issues' docs (Grep for `<n>-<slug>`). Then check its work: `git status` shows the move, and Grep finds no link to the old path. Fix anything wrong yourself.
7. **Remind the human** to review and then run `/checkpoint`. After the last slice, also remind them to open a PR to `main` with `Closes #<n>`. Then stop.
