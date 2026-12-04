# Dev workflow: hand easy agent tasks to a cheaper model to save usage (#62)

Branch `claude/62-model-routing` (cloud session) · Not part of a milestone (dev tooling; under `v0.2/` only because it's the current version, as with #58) · GitHub issue #62

**Main model:** sonnet, tooling and docs only, no numbers change.

## Goal
Cut Claude plan usage without losing accuracy. Easy agent tasks run on cheaper models. Work that changes how a number is worked out, and writing tests, stays on Opus.

## Outputs
- A `model:` line in every agent and skill, with a one-line reason above it.
- New agents: `test-runner` (Sonnet) and `Explore` (Haiku, replaces the built-in).
- *Model routing* in `docs/Agents.MD`: who runs what, the Opus-or-Sonnet rule, and escalation.

## Acceptance criteria
1. Each agent and skill has a chosen model, with the reason in one line in its own file.
2. **Open:** a before/after usage comparison on one normal slice, with the same reviewer findings and Tester tests. The human runs it locally (steps in `handover.md`).
3. **Open:** the same test and accuracy results on that slice.

## Slices
| Slice | Scope | Done when |
|---|---|---|
| 1 | Models, new agents, skill changes, routing rules | AC1 met; the files parse |
| 2 | Before/after comparison (human, locally) | AC2–3 recorded |

## Decisions (2026-12-04, human's guidance)
- **Opus or Sonnet by kind of work, not file names.** Opus if a change alters how a number is worked out or checked, or the coaching prompt; Sonnet if it only moves, stores, shows or runs things; Opus if unsure. File names change as the repo grows.
- **Writing tests: Opus. Running tests and `/checkpoint`: Sonnet at low effort. Searches and folder moves: Haiku.** The reviewer is Opus, or Sonnet for slices with no Opus work.
- **The window's model is chosen per issue** (the spec's Main model) and set by the human with `/model`. Claude Code can't switch it automatically. Opus is the safe default. `/start-slice` and `/handover` use `inherit`, so they follow the window and keep the prompt cache.
- **Cheap work runs in fresh subagents** (`context: fork` for `/checkpoint`). Switching a skill's model inside a long session rereads the whole context without the cache.
- **Escalation is a rule, not automatic:** if a cheap agent's result fails a check or looks wrong, the main session redoes it on the strong model.
- **No developer subagent:** it would save maybe 5–10% more, but you couldn't talk to it mid-task.
