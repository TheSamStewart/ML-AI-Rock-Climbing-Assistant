---
name: checkpoint
description: Commit the reviewed slice and push the current branch. Human-triggered only.
disable-model-invocation: true
# Sonnet, low effort, in a fresh subagent: staging named files, copying the handover entry into the message and pushing need no deep reasoning or chat history (human's choice over Haiku, #62).
model: sonnet
effort: low
context: fork
agent: general-purpose
background: false
---

The human has asked to commit the reviewed slice and push it. This is the one case where an agent commits; never run it on your own initiative.

1. **Branch.** Run `git branch --show-current`. If it is `main` (or `master`), refuse and stop: say the human should switch to the feature branch first.
2. **Show the state.** Run `git status` and `git diff --stat HEAD`, and list what will be committed.
3. **Stage carefully.** You run without the chat, so the newest Slice log entry in the issue's `handover.md` says what the slice changed (finding it: step 4). Stage only:
   - files in `git status` that its *What changed* list names (a folder named there covers the files in it)
   - the issue's own docs folder, including its move into `completed/`

   List every other changed file as "left out: not in What changed". Stage files by name (`git add <paths>`), never `git add -A` or `git add .`. Even if listed, never stage:
   - `.env` or `.env.*` (except `.env.example`)
   - `.claude/settings.local.json`
   - `backend/models/*.pt`
   - scratch output such as `backend/final.txt`, `backend/fakewall_out/`, `backend/field_captures_scans/`
   - anything that looks like a secret or a large binary not already tracked. If unsure about a file, leave it out and say so.
4. **Commit.**
   - **Subject:** `#<n> ` followed by the newest Slice log entry's title in the issue's `handover.md`, i.e. the text after `### `. The branch gives `<type>/<n>-<slug>`, and the docs are in `docs/milestones/*/<n>-<slug>/` (or `docs/milestones/*/completed/<n>-<slug>/` once the issue is done).
   - **Body:** that entry's *What changed* bullets.
   - End the message with a blank line and:
   `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
   Use a heredoc so the formatting survives.
5. **Push** the current branch: `git push -u origin <branch>`. No force, ever. If the push is rejected, stop and report; don't pull, rebase or force.
6. **Report** the commit hash (`git log --oneline -1`), the files committed, anything left unstaged and why, and the push result.
