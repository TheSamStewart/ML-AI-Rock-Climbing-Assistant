---
name: continue
description: Pick up work on the current issue in a fresh session. Finds the issue from the branch name, reads CLAUDE.md, docs/architecture.md and the issue's docs, checks git state, and comes back with a plan of where to pick up and what is needed from the human. Writes no code.
---

Find where work on this branch left off and propose how to pick up. Write no code and edit no files in this skill.

1. **Find the issue.** Run `git branch --show-current`. It must match `<type>/<n>-<slug>`; the issue's docs are in `docs/milestones/*/<n>-<slug>/` (or `docs/milestones/*/completed/<n>-<slug>/`).
   - If the branch doesn't match, stop and ask the human to rename it.
   - If the folder has no `spec.md`, stop and suggest `/start-issue`.
2. **Read the rules.** `CLAUDE.md` and `docs/Agents.MD` are already loaded; re-read only if they aren't in context. Read `docs/architecture.md` by section: the parts the issue touches.
3. **Read the issue, by section, not whole files.** Find sections with Grep for `^## ` / `^### `, then Read with offset/limit.
   - `handover.md`: Status, the newest Slice log entry, and anything it says is in progress, blocked or parked.
   - `spec.md`: Goal, Acceptance criteria, the *Slices* row for the current or next slice, and the *Decisions* that apply.
   - `milestone.md` in the same version folder: this issue's row, blockers, cross-issue *Decisions* and *Needs from human*.
4. **Check git.** Run `git status`, `git log --oneline -5` and `git status -sb`. Note uncommitted or untracked work and unpushed commits. If uncommitted work spans more than one slice, remind the human to run `/checkpoint`.
5. **Report, then stop.** Give, briefly:
   - Where things stand: the current slice, what was last done, and what is unfinished.
   - Where you'll pick up: the next concrete step(s), and whether that is finishing an in-progress slice or `/start-slice <n>` for a new one.
   - What you need from the human: open questions, decisions, data or photos, approvals. Mark each as blocking or not.
   - Anything in the docs that looks stale or contradictory.

Then wait for the human to confirm before doing any work.
