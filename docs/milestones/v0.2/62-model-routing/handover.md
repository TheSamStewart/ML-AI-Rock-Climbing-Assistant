# Dev workflow: hand easy agent tasks to a cheaper model to save usage: handover (#62)

Slice status and the slice log for this issue. The contract is in `spec.md`. #62 is not part of a milestone.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Models in frontmatter, `test-runner`, skill changes, routing and escalation rules | ✅ Done 2026-12-04, follow-up the same day (cloud session; not yet run in a local session) |
| 2 | Before/after comparison on a real slice | ☐ To do (human, locally) |

**Needs from the human:**
1. Review and merge the PR.
2. Run the comparison below on your next normal slice (AC2–3).
3. After #38 is done, add the lines under *Notes for the held docs* to `docs/decisions.md`.
4. Optional: try the Caveman plugin ([JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)) for a week. Compare `/usage` with and without it. It's a user-level install on your machine, not part of the repo (see the slice log, follow-up 5).

## Rules for agents
1. At the start of a session, read Status and the newest log entry.
2. At the end of each slice (`/handover`), update Status and add an entry at the **top** of the Slice log, using the template in `docs/milestones/_templates/handover.md`.
3. Don't rewrite past entries. If one was wrong, correct it in the new entry.
4. Be specific: file paths, function names, exact test output.

## Slice 2: how to run the comparison (AC2–3)
Where the routing changes cost: `/handover` (test runs, doc moves) and `/checkpoint`. Planning, code and the Tester run on Opus before and after, so compare `/handover` on the same slice, run once with the old setup and once with the new.

1. Finish a normal, **not last**, slice of any issue, up to the point of running `/handover`. Don't merge #62's PR into that branch yet.
2. **Before.** Start a fresh session (`claude`, or `/clear`) on Opus. Run `/handover`. Then run `/usage` and record:
   - the *Usage by model* lines (input, output, cache read, cache write per model)
   - the pytest summary line, the accuracy numbers and the reviewer's concerns from the handover entry
3. Put the new handover entry aside: copy it to a scratch file, then run `git checkout -- docs/milestones/<version>/<n>-<slug>/handover.md`.
4. Bring in the new setup without merging: `git checkout origin/claude/62-model-routing -- .claude docs/Agents.MD`.
5. **After.** Start a fresh session and repeat step 2. Check that the test-runner and reviewer subagents ran (`/tasks` lists them).
6. Compare and write it up as the slice 2 entry here:
   - Usage: total tokens per model, before vs after. Opus tokens should fall; the new Sonnet line is the test runs and the review on non-maths slices. The `/usage` figures are approximate and local to this machine.
   - Quality: the same pytest counts and accuracy numbers (AC3), and the reviewer raised the same concerns (AC2). The Tester is unchanged (Opus in both), so its tests need no rerun.
   - Anything the test-runner got wrong, such as a missing summary line or misreported counts. Under the escalation rule, that task moves back to Opus.
7. Undo step 4 (`git checkout HEAD -- .claude docs/Agents.MD`, and delete `.claude/agents/test-runner.md`). Keep whichever handover entry you prefer. `/checkpoint` as usual.
8. Later, on the first `/checkpoint` after the merge, run `/usage` and record the Sonnet line. That shows `/checkpoint` ran on Sonnet.

## Notes for the held docs (last slice)
- `docs/decisions.md`, lines to add (held by #38 until it's done):
  - **Model routing (#62, 2026-12-04).** Each issue's spec names a main model, by the kind of work (*Opus or Sonnet* in `docs/Agents.MD`): Opus if it changes how a number is worked out or checked, or the coaching prompt; Opus if unsure; otherwise Sonnet. Writing tests is always Opus; running them is Sonnet. The reviewer is Opus, or Sonnet for slices with no Opus work. Test runs and `/checkpoint` run on Sonnet at low effort; lookups (project `Explore` agent) and folder moves on Haiku. Each agent and skill states its model and the reason in its own frontmatter.
  - **Cheap work goes in a fresh subagent (#62).** Switching an in-session skill's model makes the turn reread the whole context without the prompt cache, which can cost more than it saves. So `/checkpoint` runs forked (`context: fork`), and `/handover` stays on Opus and delegates.
  - **Escalation is manual (#62).** If a cheap agent's result fails a check or looks wrong, the main session redoes the task on Opus. Nothing escalates automatically.
- `docs/testing.md`: the full suite and accuracy checks run on the `test-runner` agent from `/handover`; the Tester runs only its own files.
- `docs/architecture.md`: no change (dev tooling only).

## Slice log (newest first)

### 2026-12-04 · Slice 1 follow-up 5: Caveman plugin, recorded as an optional trial

**Status:** Complete (docs only).

**What changed**
- `handover.md`: "Needs from the human" item 4, an optional trial of [JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman).
  - It's a Claude Code plugin that makes Claude reply in short, clipped sentences.
  - It claims ~75% fewer *output* tokens.

**Decisions**
- Not added to the repo's `.claude/settings.json`. It's a user-level plugin that applies to every project, and Agents.MD says no new dependencies without asking. Install it yourself:
  ```bash
  claude plugin marketplace add JuliusBrussee/caveman && claude plugin install caveman@caveman
  ```
- Expect less than the headline figure:
  - It cuts replies, and most usage is the context re-read each turn.
  - Its rules add input tokens to every turn.
- Use it for mechanical sessions, not `/start-slice` options or handover entries, which you need to read clearly.
- `drona23/claude-token-efficient` was looked at and not recommended: its aggressive profile drops the guards against making things up, and accuracy comes first here.

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 1 follow-up 4: project Explore agent on Haiku

**Status:** Complete (cloud session).

**What changed**
- `.claude/agents/explore.md` (new): `name: Explore`, so it replaces the built-in. Haiku at low effort, read-only (Read, Glob, Grep and read-only Bash). It reports `path:line` with excerpts and judges nothing.
- `docs/Agents.MD`: the lookups row now points to it; no per-call model needed.
- `spec.md`: this decision replaces "Explore with a per-call model, by rule".

**Results:** frontmatter parses. No code changed.

**Known issues**
- Main-model switching isn't automatic. Claude Code can't change the window's own model mid-session. The human chooses it with `/model`, or it's done by delegating (see the PR discussion).

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 1 follow-up 3: Opus or Sonnet by kind of work, not file names

**Status:** Complete (cloud session).

**What changed**
- `docs/Agents.MD`: the path tables are replaced by a rule about the kind of work. Opus = changes how a number is worked out or checked, or the coaching prompt; Sonnet = moves, stores, shows or runs things; unsure = Opus. Example folders refer to the *Backend layout* in `CLAUDE.md` so they don't go stale in two places. The Tester row now says Opus, always.
- `.claude/agents/tester.md`: Opus always; the Sonnet downgrade is gone.
- `.claude/agents/reviewer.md`, `.claude/skills/handover`, `start-issue`, `docs/milestones/_templates/spec.md`: use the kind-of-work rule. The Main model line gives a reason, not paths.
- `spec.md`: new decisions (kind of work, not paths; writing tests is always Opus).

**Staleness:** the rule names no files, so renames can't break it. The only examples sit in `CLAUDE.md`'s Backend layout, which is already updated when folders move.

**Results:** frontmatter still parses. No code changed.

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 1 follow-up 2: Opus vs Sonnet by an explicit path list

**Status:** Complete (cloud session).

**What changed**
- `docs/Agents.MD`: new *Opus or Sonnet* subsection under *Model routing*. It has two tables of this repo's paths:
  - Opus: `wall_analysis/`, `coaching/worker.py`, `accuracy_checks/`, the maths tests, `known_measurements/`, the app's unit, limit, geometry and angle files, and the limit and unit parts of `api/main.py`.
  - Sonnet: API plumbing, app screens, tooling and docs.
  - A path in neither list means Opus. The routing table points to it.
- `.claude/skills/start-issue`: the Main model comes from that list, and the spec names the deciding paths.
- `.claude/skills/handover` step 4, `start-slice`, `tester.md`, `reviewer.md`: point to the list instead of "maths or coaching".
- `docs/milestones/_templates/spec.md`, `spec.md`: the Main model line names the deciding paths, and a new decision records the list.

**Results**
- The app files listed as Opus were chosen by looking for maths (`Math.hypot`, unit factors) and the sync points named in CLAUDE.md.
- No code changed; no tests run.

**Questions for the human**
- Check the two tables, especially `components/PhotoPreview.tsx` and `components/SettingsModal.tsx`. Both are listed as Sonnet, but they do small display maths (rounding the angle, converting the bolt-spacing range for display).

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 1 follow-up: Sonnet for cheap agents, main model per issue, fewer tokens

**Status:** Complete (cloud session; not yet run locally).

**What changed**
- `.claude/agents/test-runner.md`: `model: sonnet`, `effort: low`, `omitClaudeMd: true`.
- `.claude/skills/checkpoint/SKILL.md`: `model: sonnet`, `effort: low`.
- `.claude/agents/tester.md`, `reviewer.md`: still Opus by default, with the reason updated: the main session passes `model: "sonnet"` for slices that touch no maths or coaching. Neither rereads `docs/Agents.MD` now, and the reviewer reads `docs/decisions.md` by section.
- `.claude/skills/start-slice`, `handover`: `model: inherit`, so they follow the issue's main model.
- `.claude/skills/handover/SKILL.md`: the full suite runs with `-q --tb=short`, and step 4 passes `model: "sonnet"` to the reviewer on slices with no maths or coaching.
- `.claude/skills/start-issue/SKILL.md`: sets and presents the spec's **Main model** line.
- `docs/milestones/_templates/spec.md`: new **Main model** line.
- `docs/Agents.MD`: the routing table matches the above, plus a *Save context* rule (don't reread Agents.MD; read long docs by section; one slice per session; `/compact`).
- `spec.md`: Main model line for #62, plus the decisions above.

**Results**
- Frontmatter of all 7 files parses with PyYAML: start-issue, tester and reviewer are `opus`; test-runner and checkpoint are `sonnet` / `low`; start-slice and handover are `inherit`.
- No code changed; no tests run.

**Decisions** (recorded in spec: yes)

**Questions for the human**
- The open questions in the slice 1 entry still apply. The `/checkpoint` trailer now matters more, since Sonnet makes the commit.

**Known issues / context for the next session**
- The main-model choice relies on you starting the session with `/model`. Nothing switches it automatically.
- Explore and the folder move stay on Haiku. Say if you want them on Sonnet too.

**Human:** Reviewed: no · Notes:

### 2026-12-04 · Slice 1: models, test-runner and routing rules

**Status:** Complete. Written in a cloud session; the new frontmatter hasn't been loaded by a local Claude Code yet.

**What changed**
- `.claude/agents/reviewer.md`, `.claude/agents/tester.md`: `model: opus`, each with a reason line. The Tester's *Running tests* now covers only its own files; the full suite runs in `/handover`. It marks criteria that need the full suite or accuracy checks as "measured in `/handover`".
- `.claude/agents/test-runner.md` (new): Haiku, `background: true`, with tools `Bash` and `Read`. It runs the given commands with `run_in_background` and ends its turn until they finish. It reports exit codes, the pytest summary and failures verbatim, and accuracy output in full. It never edits or interprets.
- `.claude/skills/start-issue`, `start-slice`, `handover`: `model: opus` with reasons.
- `.claude/skills/checkpoint`: `model: haiku`, `context: fork`, `agent: general-purpose`, `background: false`. Step 3 stages only files named in the newest entry's *What changed*, plus the issue's docs folder.
- `.claude/skills/handover/SKILL.md`:
  - Steps 1–3: the test-runner runs the tests, accuracy and app checks while the reviewer runs. Each command is written out in full, and the full suite runs even if the touched files fail. The main session checks the report is complete, then judges the results.
  - Step 6: only the folder move and the link fixes go to `general-purpose` on Haiku, and the main session checks them after. The milestone row stays in the main session, and an issue with no row gets none.
- `docs/Agents.MD`:
  - Test-runner role, and the Developer line points to it. *Source Control* names the `/checkpoint` subagent as the one agent allowed to commit.
  - New *Model routing* section: a table of tasks to agents and models, what counts as easy, the iterate-on-one-file exception, and the escalation rule.

**Results**
- Frontmatter of all 7 files parses with PyYAML. Models: tester, reviewer, start-issue, start-slice and handover are `opus`; test-runner and checkpoint are `haiku`. Checkpoint is `fork` / `general-purpose` / `background: false`.
- No code changed, so no tests or accuracy checks were run.
- Reviewer subagent: 11 concerns. Fixed:
  - `/checkpoint` staging without the slice's file list
  - how the test-runner waits for the suite
  - "these doc-only edits" was ambiguous
  - milestone edits given to Haiku
  - no Source Control exception for the `/checkpoint` subagent
  - commands not written out in full
  - whether the suite runs after a failed `-x` run
  - long output getting cut
  - the Tester's report on accuracy criteria
- Still open (below): the trailer in the fork, the background permissions, and `opus` vs `inherit`.

**Decisions** (recorded in spec: yes)

**Questions for the human**
- `/checkpoint` on Haiku: the commit trailer still reads `Co-Authored-By: Claude Opus 5.5`. Keep it (the slice's work was Opus), or change it?
- The doc-only edits at the end of `/handover` happen once per issue, so they save little. Keep them on Haiku, or fold them back into the main session?

**Known issues / context for the next session**
- `test-runner` relies on a documented behaviour: a background subagent is told when its background Bash command ends. If a local run shows it hands back no pytest summary, raise `BASH_MAX_TIMEOUT_MS` in settings and run in the foreground.
- A background subagent can't ask for permission, so each command must match `.claude/settings.json`'s allow list. It's unchecked whether `Bash(uv run python -m pytest *)` matches a bare `uv run python -m pytest`, or `eval_field` with no arguments. Check this in slice 2. If one is denied, add the exact form to the allow list (human's call; I didn't edit permissions).
- The in-session skills say `opus`. If the main session runs on another model (another Opus version, a 1M variant), each one switches the turn's model and loses the prompt cache. Check this in slice 2 too.
- The test-runner and the reviewer run at the same time. Scratch output from the test runs can show up as untracked in the reviewer's `git status`, so ignore concerns about it.
- The Explore-on-Haiku rule depends on the main session passing `model: "haiku"`. If it's often missed, add a project `.claude/agents/explore.md` (see spec *Decisions*).

**Human:** Reviewed: no · Notes:
