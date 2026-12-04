# Dev workflow: hand easy agent tasks to a cheaper model to save usage (#62)

Branch `claude/62-model-routing` (cloud session) · Not part of a milestone (dev tooling; the folder sits under `v0.2/` only because that's the current one, as with #58) · GitHub issue #62

**Main model:** sonnet, tooling and docs only, no numbers change.

## Goal
Cut Claude plan usage in development without losing accuracy. Easy agent tasks (running tests, lookups, doc-only edits, `/checkpoint`) run on a cheaper model; image maths, code, planning, the Tester and the reviewer stay on the strongest.

## Inputs
- The agents in `.claude/agents/` and the skills in `.claude/skills/`.
- Claude Code's `model:` frontmatter: agents take `haiku`, `sonnet`, `opus`, `fable`, a full model ID or `inherit` (default: the calling session's model). A skill's `model` sets the model for the turn when the human runs `/name`. With `context: fork` it is the forked subagent's model instead, and that subagent starts without the conversation.

## Outputs
- A `model:` line in every agent and skill, with a one-line reason on the line above.
- `.claude/agents/test-runner.md` (Sonnet, low effort): runs the commands it is given and reports counts and failures verbatim.
- A *Model routing* section in `docs/Agents.MD` (loaded by `CLAUDE.md`): what counts as an easy task, who takes it, and the escalation rule.

## Acceptance criteria
1. Each agent and skill has a chosen model, with the reason in one line in its own file.
2. A before/after comparison on one normal slice: usage, and whether quality held (the reviewer's findings and the Tester's tests caught the same issues). **Open:** the human measures it locally (steps in `handover.md`).
3. No drop in accuracy: the slice's tests and accuracy checks give the same results. **Open:** measured with criterion 2.

## Reference data
None. The comparison uses the next normal slice of whichever issue is active.

## Slices
| Slice | Scope | Done when |
|---|---|---|
| 1 | Models in frontmatter, `test-runner`, `/handover` and `/checkpoint` changes, routing and escalation rules | AC1 met; the files parse |
| 2 | Before/after comparison on a real slice (human, locally) | AC2 and AC3 recorded in `handover.md` |

## Decisions
- **2026-12-04 · Models (human's guidance; choices per file).** Changed the same day by the next two decisions.
  - Opus: `tester`, `reviewer`, `/start-issue`, `/start-slice`, `/handover`.
  - Haiku: `test-runner`, `/checkpoint`, lookups (`Explore` called with `model: "haiku"`), and moving a finished issue's folder and fixing links to it (`general-purpose` called with `model: "haiku"`). The `milestone.md` row edits stay in the main session: unblocking issues needs judgement.
  - Sonnet: not used. Each cheap task is mechanical with a check after it, so Haiku is enough. Every task that needs judgement stays on Opus.
- **2026-12-04 · Cheap work runs in a fresh subagent, not by switching an in-session skill's model.** A skill's `model` switches the model of the whole turn, which then reads the session's full context again without the prompt cache. On a long session that can cost more than staying on Opus. So `/checkpoint` runs with `context: fork` on Haiku (it needs no chat history), and `/handover` stays on Opus but hands the test runs and doc moves to cheap subagents.
- **2026-12-04 · Lookups use the built-in `Explore` with a per-call `model: "haiku"`, by rule, not a project `Explore` override.** On a subscription the built-in Explore runs on Opus unless the call passes a model. Overriding it with `.claude/agents/explore.md` would be enforced, but it means one more agent prompt to maintain. Revisit if the rule is often missed.
- **2026-12-04 · Escalation is a rule, not automatic.** If a cheap agent's result fails a check or looks wrong, the main session redoes the task on the strong model.
- **2026-12-04 · `/checkpoint` stages only what the newest handover entry's *What changed* names, plus the issue's docs.** The fork has no chat history, so the entry is its record of the slice. Anything else is listed as left out.
- **2026-12-04 · In-session skills say `opus`, not `inherit`.** This follows the human's guidance (strongest model for planning and judging). It assumes the main session runs on the `opus` alias. On any other model, these skills switch the turn's model, with the cache cost above.
- **2026-12-04 · `test-runner` and `/checkpoint` on Sonnet at low effort, not Haiku (human).** Lookups and folder moves stay on Haiku. `test-runner` also skips loading `CLAUDE.md` (`omitClaudeMd`), since its prompt holds all it needs.
- **2026-12-04 · The main session's model is chosen per issue (human asked for more savings).** `/start-issue` writes a **Main model** line in the spec: Opus if the issue touches `backend/wall_analysis/`, the coaching prompt or payload, or any maths; otherwise Sonnet; Opus if unsure. The human starts each slice's session on it. `/start-slice` and `/handover` change to `inherit` so they follow it and keep the prompt cache. This replaces the "in-session skills say `opus`" decision. `/start-issue` stays `opus`: it runs once, early, on a short context.
- **2026-12-04 · Opus or Sonnet is decided by the kind of work, not by file names (human).** Opus if a change alters how a number is worked out or checked, or the coaching prompt; Sonnet if it only moves, stores, shows or runs things; Opus if unsure. A path list was tried and dropped: the repo grows and files get renamed. Example folders point to the *Backend layout* in `CLAUDE.md`, which is already kept up to date, so there's one place to change.
- **2026-12-04 · Writing tests is always Opus; running them is Sonnet (human).** The per-call Sonnet downgrade for the Tester is dropped. The reviewer keeps it, for slices with no Opus work.
- **2026-12-04 · (Superseded for the Tester by the decision above.) Tester and reviewer stay Opus by default; the main session passes `model: "sonnet"` for slices that touch no maths or coaching.** If that's missed, the default is the strong model.
- **2026-12-04 · Fewer tokens per agent.** The Tester and reviewer no longer reread `docs/Agents.MD`, which `CLAUDE.md` already loads. The reviewer reads `docs/decisions.md` (24 KB) by section. `/handover` runs the full suite with `-q --tb=short`.
- **2026-12-04 · The Tester runs only its own test files.** The full suite (~20 min) runs in `/handover` on the `test-runner`.
