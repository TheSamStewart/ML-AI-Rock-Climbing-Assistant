# AGENTS.md

Guidance for AI coding agents working on this repository. Read this file in full before planning or writing code. It applies to every feature.

## Project

| Item | Definition |
|---|---|
| Project | AI rock climbing coach/route analysis |
| Platform | IOS/Android |
| Test command | cd backend && uv run python -m pytest |
| App check | cd mobile/ML-Rock-Climbing-App && npx tsc --noEmit && npm run lint |

> Agents must not guess values marked `<placeholder>`. Ask the human instead.

## Source Control: Human Only

The human handles **all** source control. Agents must never:

- commit, amend, rebase, merge, or push
- create, switch, or delete branches
- open, update, or comment on pull requests
- tag releases or change remote settings

Agents may run read-only commands such as `git status`, `git diff`, and `git log` to understand the current state.

At the end of each slice, the agent stops and hands over a summary for the human to review (see *Handover*). Each reviewed slice ends with the human running `/checkpoint`, which commits the slice and pushes the feature branch. `/checkpoint` runs in its own subagent (see *Model routing*), which is the one agent allowed to commit and push. Agents never commit on their own initiative.

Cloud sessions (claude.ai/code) may push only their own `claude/*` branch and open a pull request. They never merge and never push to main or the human's branches. The human reviews and merges.

**Branches and issues.**
- Each GitHub issue gets one branch, named `<type>/<issue#>-<slug>`. The human creates it.
- `.claude/hooks/branch_guard.mjs` blocks agents from editing files on `main` or on a branch with no issue number.
- Agents create or edit GitHub issues only when the human asks.

## Roles

The human is the **lead**. They approve plans, choose between alternatives, review all changes, and handle source control. There is no separate leader agent.

### Developer (main session)
- Implements features in thin slices.
- Works from the issue spec and this file.
- Runs the tests after every change and iterates on failures. The full suite and the accuracy checks go to the Test-runner (see *Model routing*).
- Does **not** edit tests written by the Tester to make them pass. If a test seems wrong, flag it to the human.

### Tester (subagent)
- Writes tests **from the issue spec and reference data only**.
- Must **not** read the implementation when designing tests, so tests stay independent and don't just confirm the code's own bugs.
- Owns the test files for each feature.
- Reports results against the feature's acceptance criteria.

### Reviewer (subagent, every slice)
- Reviews the changes since the last checkpoint commit (`git diff HEAD` plus untracked files), cross-checked with the slice's *What changed* list in handover.md.
- Focuses on edge cases, error handling, and consistency with *Decisions* and *Conventions*.
- Produces a list of concerns; does not rewrite code.

### Test-runner (subagent, cheap)
- Runs the test and check commands it is given and reports pass/fail/skip counts and failures verbatim.
- Never edits code or tests and never interprets results. The main session judges them.
- Added for #62 (usage cost of test runs on the strongest model).

> In Claude Code, subagent definitions live as Markdown files in `.claude/agents/` (e.g. `tester.md`, `reviewer.md`, `test-runner.md`).

## Model routing

Easy tasks go to a cheaper model to save usage. Each agent and skill sets its `model:` in its frontmatter, with the reason on the line above. Accuracy comes first: when in doubt, use the stronger model.

| Task | Who | Model |
|---|---|---|
| Drafting the spec and choosing the issue's main model | `/start-issue` | Opus |
| Code changes, planning, judging results | main session, `/start-slice`, `/handover` | the spec's **Main model** (see *Opus or Sonnet* below) |
| Designing tests | `tester` | Opus; pass `model: "sonnet"` only if the slice touches no Opus path |
| Review | `reviewer` | Opus; pass `model: "sonnet"` only if the slice touches no Opus path |
| Full test suite, accuracy checks, `tsc`, lint | `test-runner` | Sonnet, low effort |
| Lookups: finding files, code or facts in the repo or docs | `Explore`, called with `model: "haiku"` (it runs on Opus otherwise) | Haiku |
| Doc-only moves: a finished issue's folder into `completed/`, and the links to it | `general-purpose`, called with `model: "haiku"` | Haiku |
| `/checkpoint`: staging, commit message, push | its own forked subagent | Sonnet, low effort |

### Opus or Sonnet: decide by the files touched

Opus if the issue (for the Main model) or the slice (for the Tester and reviewer) touches **any** Opus path. Mistakes there give wrong numbers that can still pass tests. Sonnet only if every file touched is a Sonnet path. A file in neither list, or a doubt, means Opus.

| Opus paths | Why |
|---|---|
| `backend/wall_analysis/` (`scale.py`, `angle.py`, `bolts.py`, `detection.py`, `volume.py`, `volume_scan.py`) | The image maths: grid units, angle sign, bolt fitting, scale |
| `backend/coaching/worker.py` | The coaching prompt, grid → cm conversion, margins, `COACHING_OUTPUT_SCHEMA` |
| `backend/accuracy_checks/` | The measuring stick for accuracy, including the synthetic walls in `fakewall.py` |
| `backend/tests/` for the above: `test_scale*.py`, `test_angle.py`, `test_bolts.py`, `test_detection.py`, `test_volume*.py`, `test_panels_reference.py`, `test_worker.py`, `tests/data/` | Tests that guard the maths |
| `mobile/ML-Rock-Climbing-App/assets/known_measurements/` | Reference measurements |
| App: `utils/boltSpacing.ts`, `utils/climberStats.ts`, `utils/boltPattern.ts`, `utils/holdMatching.ts`, `hooks/useGravityReading.tsx`, `api/getClimbAnalysis.tsx` | Unit conversion, limits kept in sync with `main.py`, hold geometry, the phone's angle reading and its sign, the coaching types kept in sync with `worker.py` |
| `backend/api/main.py`, only where it changes the bolt-spacing or climber limits, or what is passed to `wall_analysis` or the worker | Limits and units shared with the app |

| Sonnet paths | Examples |
|---|---|
| `backend/api/` plumbing: routes, request handling, errors, `redis_client.py` | Job queue, status endpoints |
| `backend/tests/test_main*.py`, `test_redis_client.py`, `test_concurrency.py`, `tests/load/` | API and load tests |
| App screens and plumbing: `components/`, `app/`, other `hooks/`, other `api/` | Camera, settings UI, mode slider, layout, fetch hooks. Never remove the wall-angle readout (CLAUDE.md). |
| Tooling and docs: `.claude/`, `.github/workflows/`, `docs/`, Dockerfiles, `pyproject.toml`, `package.json` | Issues like #58 and #62 |

- **Easy** means one right answer that a check can confirm: running a command, finding where something is, a mechanical doc edit. Anything that needs judgement about maths, code or results is not easy.
- One test file while iterating on a fix can stay in the main session, which needs the failure trace anyway.
- **Save context:** `docs/Agents.MD` is loaded through `CLAUDE.md`; don't read it again. Read long docs (`decisions.md`, `architecture.md`, `testing.md`, handovers) by section, not whole. Keep one slice per session, and `/compact` if a session gets long.
- **Escalation is a rule, not automatic:** if a cheap agent's result fails a check or looks wrong (missing output, counts that don't add up, a lookup that contradicts what you've read), the main session redoes the task on the strong model.

## Milestones, issues and specs

Work is split into a milestone, then GitHub issues (one per success criterion, one branch each), then slices. The human-facing overview is `docs/docs.md`.

- `docs/milestones/<version>/milestone.md` holds the criteria, the issue table (status, order, dependencies), cross-issue decisions and needs-from-human.
- `docs/milestones/<version>/<n>-<slug>/spec.md` is the issue's contract. It must exist before any code is written. `/start-issue` creates it from `docs/milestones/_templates/spec.md` (goal, inputs, outputs, acceptance criteria, reference data, slices, decisions).
- `docs/milestones/<version>/<n>-<slug>/handover.md` holds the issue's slice status and slice log. The Tester never reads it.
- When an issue is done, `/handover` moves its folder to `docs/milestones/<version>/completed/<n>-<slug>/`.

## Workflow

1. **Spec first.** On a new issue branch, run `/start-issue`. Ask about gaps in goal, inputs, outputs, or acceptance criteria before planning.
2. **Plan, then review.** Start with `/start-slice <n>`. Propose an approach and list alternatives with trade-offs. Wait for the human to choose. Do not write code before a plan is approved.
3. **Record the decision** in the issue spec's *Decisions* section.
4. **Build in thin slices** (see below).
5. **Test** after every change, against the acceptance criteria.
6. **Hand over** at the end of each slice with `/handover` and stop. The human then reviews and runs `/checkpoint`.

## Thin Slices

Build a crude version of every stage first so input goes in and output comes out end to end. Then improve one stage at a time.

- Slice 1 may hardcode or stub anything, as long as the whole path runs.
- Each later slice replaces one stub or improves one stage.
- Each slice must leave the feature working end to end.
- One slice per session where possible.
- Stop at the end of each slice so the human can review and work can continue.

## Handover

At the end of each slice, the agent runs `/handover`, which posts the entry in the issue's `handover.md`. On an issue's last slice, it also marks the issue done in `milestone.md`.

## Decisions (project-wide)

Record cross-feature decisions here so later sessions don't relitigate them. Issue-specific decisions go in the issue spec; cross-issue ones in `milestone.md`.

- **Architecture:** FastAPI + Redis + Celery backend, Expo React Native app; see docs/architecture.md.
- **Key libraries:** Ultralytics YOLO26-seg, OpenCV, NumPy, Anthropic SDK, TanStack Query, expo-camera, expo-sensors; see docs/decisions.md.
- **Units & conventions:** the backend works in bolt spacings (grid units); only the app and `worker.py` convert to cm. Angles are degrees from vertical, + overhang / − slab, with the same sign in angle.py, volume.py, worker.py and the app.

If an agent believes a decision is wrong, it raises this with the human. It does not silently change course.


## Session Hygiene

- Keep each session focused on one feature slice or stage.
- Start a fresh session when the context gets cluttered.
- Handoffs between agents lose context, so put anything important in this file or the issue spec, not just in chat.

## Guardrails

- Do not refrain from suggesting alternatives which could be better to the user
- Never touch source control beyond read-only commands.
- Don't let agents approve each other's work. Agreement between agents is not a substitute for human review.
- Don't add more agents unless a specific, recurring problem calls for one.
- Don't change units, conventions, libraries, or recorded decisions without human approval.
- Don't install new dependencies without asking.
- When unsure, ask.