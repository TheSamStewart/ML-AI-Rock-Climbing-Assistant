# Overhaul linting for frontend and backend (#58)

Branch `claude/gifted-curie-rq646n` (cloud session; the human approved this name in place of `chore/58-linting`) · Not part of a milestone (repo tooling; the folder sits under `v0.2/` only because that's the current one) · GitHub issue #58

## Goal
Lint both halves of the project automatically on every pull request, fix what can be fixed mechanically, and hand anything left over to a Claude agent that proposes the fix in a separate PR. Repo tooling, not a milestone criterion. The user-facing documentation is `docs/Linting.md`.

## Inputs
- A pull request (opened, updated or reopened) on this repo, or a push to `main`.
- Backend Python in `backend/`; app TypeScript/JavaScript in `mobile/ML-Rock-Climbing-App/`.
- Repo secret `ANTHROPIC_API_KEY` (added by the human) for the Claude fix-up.

## Outputs
- A **Lint** check on the PR: pass, or fail with the Ruff/ESLint problems listed in the job summary.
- When the PR has lint problems, a separate **fix-up PR** (branch `lint-fixup/pr-<n>`, base = the PR's branch) containing the `ruff --fix` / `eslint --fix` changes, plus Claude's fixes for the rest, with a body explaining what changed and why.

## Acceptance criteria
1. ESLint (app) and Ruff (backend) are configured, and both pass on this branch: `cd backend && uv run ruff check .`, `cd mobile/ML-Rock-Climbing-App && npm run lint` (now `eslint .`, the whole app).
2. Lint runs automatically on every PR (opened, synchronize, reopened) and on pushes to `main`.
3. Auto-fixable problems are fixed by `ruff check --fix` and `eslint --fix`, and the result reaches the PR author as a fix-up PR.
4. If problems remain after auto-fix, a Claude agent (`anthropics/claude-code-action@v1`, model `claude-sonnet-5-5`) fixes them, and a separate PR explains what changed and why. With no `ANTHROPIC_API_KEY`, the Claude step fails visibly with a clear message (not silently skipped), and the fix-up PR still carries the auto-fixes.
5. Tested with a PR containing a deliberate lint error (one auto-fixable, one not); runs and outcomes recorded in `handover.md`.
6. Still passing: `uv run python -m pytest -m "not slow"`, `npx tsc --noEmit`.

## Reference data
- Baseline on `main` at 58fbeb7, before this issue: Ruff (`E4,E7,E9,F,I`, final config) 27 problems; ESLint on the whole app 5 problems (4 errors, 1 warning). Breakdown in `handover.md`, slice 1.

## Slices
| Slice | Scope | Done when |
|---|---|---|
| 1 | Ruff + ESLint config; fix every existing problem | Both linters clean; fast tests and `tsc` pass |
| 2 | `.github/workflows/lint.yml`: lint, auto-fix patch, Claude fix-up, fix-up PR | Workflow runs on this branch's PR; lint job green |
| 3 | Test PR with deliberate errors; `docs/Linting.md`; held docs | AC5 recorded; docs updated |

## Decisions
- **2026-11-30 · Rules.** Ruff `select = ["E4","E7","E9","F","I"]`, listed explicitly because Ruff 0.17's built-in default set is wider (93 hits on main) and moves between versions. Off: E501 line length (~1,000 hits) and `ruff format` (33 files). ESLint: the existing `eslint-config-expo` flat config, unchanged.
  - Rejected: a wider set (`B`, `UP`, `SIM`...) for now; line length; enforcing `ruff format`.
- **2026-11-30 · Fix the existing problems now, not baseline them.** The human chose to fix all 27 Ruff and 5 ESLint problems in this branch, accepting conflicts with uncommitted work (import sorting touches `volume_scan.py`, `api/main.py`, `test_volume_scan.py`...).
  - Rejected: a CI-only "known problems" baseline; failing every PR until someone fixes them.
- **2026-11-30 · Lint the whole app.** `npm run lint` changed from `expo lint` (only `app/`, `components/`, `src/`) to `eslint .`, which also covers `hooks/`, `utils/`, `api/`. That surfaced 2 errors `expo lint` never reported.
- **2026-11-30 · Ruff is pinned** (`ruff==0.17.6`) in its own `lint` dependency group, included in `dev`, so CI can install only Ruff (`uv sync --only-group lint`) instead of the whole backend.
- **2026-11-30 · Auto-fixes go in a separate fix-up PR, never pushed to the PR's branch.**
  - Why: the PR branch belongs to the human (pushing to it would surprise local work); commits pushed with `GITHUB_TOKEN` don't trigger workflows, so a pushed fix commit would sit with no checks; fork PRs get a read-only token anyway.
  - Rejected: committing back to the PR branch; report-only (a patch artifact with no PR).
- **2026-11-30 · Fix-up workflow shape and security.**
  - Triggered by `pull_request`, not `pull_request_target`, so a PR never runs with secrets it shouldn't have.
  - Three jobs, least privilege: `lint` (read-only, no secrets); `claude-fix` (read-only token, API key; git add/commit/push denied to Claude); `open-fixup-pr` (the only job with write access; applies a patch and runs no PR code).
  - Same-repo PRs only for the fix-up jobs; forks are linted but skipped for fix-ups, with a note.
  - No loops: PRs opened with `GITHUB_TOKEN` don't trigger workflows, and fix-up jobs skip `lint-fixup/*` branches.
  - One run at a time per PR (`concurrency`, cancel in progress); a re-run updates the same fix-up branch and PR.
  - Claude's patch may touch source files only: a patch that changes `.github/`, `.claude/`, `CLAUDE.md`, `eslint.config.js`, `pyproject.toml`, `uv.lock` or `package*.json` is dropped (only the auto-fixes are proposed). Its input is PR-controlled, so the prompt alone isn't relied on.
  - Accepted risk: in `claude-fix`, `npx eslint` runs the PR's ESLint config and `node_modules` in a process that has `ANTHROPIC_API_KEY`. Only same-repo PRs reach this job, and their authors can already read secrets via a `pull_request` workflow edit, so it isn't an escalation.
  - Cancelled runs (a newer push) don't touch the fix-up PR (`!cancelled()`, not `always()`); a run with nothing to propose closes a stale fix-up PR.
  - Rejected: `workflow_run` with secrets (runs in base context and would need to handle untrusted code); letting `claude-code-action` push to the PR branch.
