# Dev workflow: hand easy agent tasks to a cheaper model to save usage: handover (#62)

Slice status and log. The contract is in `spec.md`. #62 is not part of a milestone.

## Status

| Slice | Scope | Status |
|---|---|---|
| 1 | Models, new agents, skill changes, routing rules | ✅ Done 2026-12-04 (cloud; not yet run locally) |
| 2 | Before/after comparison | ☐ To do (human, locally) |

**Needs from the human:**
1. Review and merge.
2. Run the comparison below on your next normal slice.
3. After #38, add the `decisions.md` lines below.
4. Optional: run [Token Optimizer](https://github.com/alexgreensh/token-optimizer) once to audit context overhead (unused MCP servers, skills, CLAUDE.md size). It's a user-level plugin, not part of the repo.

## Slice 2: how to run the comparison
1. Finish a normal, not-last slice up to `/handover`, with #62 not merged into that branch.
2. **Before:** in a fresh Opus session, run `/handover`, then `/usage`. Record the per-model token lines, the pytest counts, the accuracy numbers and the reviewer's concerns.
3. Save the new handover entry elsewhere, then `git checkout -- <issue>/handover.md`.
4. `git checkout origin/claude/62-model-routing -- .claude docs/Agents.MD`, then repeat step 2 in a fresh session.
5. Compare: Opus tokens should fall, and the counts, accuracy numbers and concerns should match.
6. Undo step 4 (`git checkout HEAD -- .claude docs/Agents.MD`, and delete the new agent files), then `/checkpoint` as usual.

## Notes for the held docs
- `decisions.md`: "Model routing (#62): Opus for work that changes how a number is worked out or checked, the coaching prompt, writing tests and review; Sonnet for plumbing, UI, tooling, running tests and `/checkpoint`; Haiku for searches and folder moves; Opus if unsure. Each agent and skill states its model and reason in its frontmatter. Escalation to Opus is a manual rule."
- `testing.md`: the full suite and accuracy checks run on the `test-runner` from `/handover`; the Tester runs only its own files.

## Slice log (newest first)

### 2026-12-04 · Slice 1: models, new agents, routing rules

**Status:** Complete. Written in a cloud session; not yet loaded by a local Claude Code.

**What changed**
- `.claude/agents/`:
  - `tester` is `opus`, and runs only its own files.
  - `reviewer` is `opus`, and reads `decisions.md` by section.
  - New `test-runner`: Sonnet, low effort, background. It runs commands and reports verbatim.
  - New `explore`: Haiku, read-only. It replaces the built-in Explore.
- `.claude/skills/`:
  - `start-issue`: `opus`. It sets the spec's Main model.
  - `start-slice` and `handover`: `inherit`.
  - `handover` hands test runs to the test-runner and folder moves to Haiku.
  - `checkpoint`: Sonnet, forked. It stages only what *What changed* lists.
- `docs/Agents.MD`: Test-runner role, *Model routing* table, the Opus-or-Sonnet rule, a save-context rule, and escalation.
- `docs/milestones/_templates/spec.md`: a Main model line.

**Results:** the frontmatter of all 8 files parses. No code changed, so no tests were run. The reviewer subagent raised 11 concerns; the fixes are in this diff.

**Questions for the human**
- `/checkpoint` runs on Sonnet but the commit trailer still says `Claude Opus 5.5`. Keep it?
- A background test-runner can't ask for permission. Check that the allow list in `.claude/settings.json` matches a bare `uv run python -m pytest` and `eval_field` with no arguments.

**Human:** Reviewed: no · Notes:
