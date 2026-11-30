# Linting

A linter reads code without running it and flags mistakes and messy patterns before they reach a phone or the server. We use two:

| | Backend (Python) | App (TypeScript / React Native) |
|---|---|---|
| Tool | [Ruff](https://docs.astral.sh/ruff/) 0.17.6 | [ESLint](https://eslint.org/) 9 with `eslint-config-expo` |
| Config | `[tool.ruff]` in `backend/pyproject.toml` | `mobile/ML-Rock-Climbing-App/eslint.config.js` |
| Covers | all of `backend/` | the whole app (`app/`, `components/`, `hooks/`, `utils/`, `api/`...) |

## Run it locally

```bash
cd backend
uv run ruff check .          # report
uv run ruff check . --fix    # fix what it safely can
```

```bash
cd mobile/ML-Rock-Climbing-App
npm run lint                 # eslint . --max-warnings=0 (warnings fail too)
npx eslint . --fix
```

Both should print nothing to fix before you open a PR.

## What it checks, and what that stops

**Ruff** runs these rule groups (listed in `pyproject.toml`):

| Rules | Catches | Stops |
|---|---|---|
| `F` (Pyflakes) | undefined names, unused imports and variables, f-strings with no `{}` | `NameError` crashes in code paths tests don't hit; dead code that hides real bugs |
| `E4`, `E7`, `E9` | imports in the wrong place, `;`-joined statements, ambiguous names like `l` (looks like `1`), syntax errors | code that's hard to read or breaks at import time |
| `I` (isort) | import order | noisy diffs and merge conflicts from imports shuffled by hand |

Not on (on purpose): line length (`E501`, about 1,000 hits) and `ruff format`. Both would mean a large reformat of existing code. Either can be switched on later in its own issue.

**ESLint** uses Expo's recommended set, which includes:

| Rules | Catches | Stops |
|---|---|---|
| `react-hooks/*` | hooks called conditionally or inside callbacks, refs read during render, impure calls (`Date.now()`) or `setState` during render/effects | screens that don't update, render loops, bugs that only show on a real device |
| TypeScript rules | unused variables and imports | dead code |
| `import/*` | broken or duplicate imports | build failures in Metro |

Type errors are a separate check: `npx tsc --noEmit`.

## On every pull request

The **Lint** workflow (`.github/workflows/lint.yml`) runs on every PR (opened, updated or reopened) and on pushes to `main`:

1. **Lint.** Ruff and ESLint run. If either finds something, the check fails and the job summary lists it.
2. **Auto-fix.** CI runs `ruff check --fix` and `eslint --fix` on its own copy and saves the result.
3. **Claude fix-up.** If anything is still failing, Claude (`claude-sonnet-5-5`) fixes it on CI's copy and writes down what it changed and why. It can only read, edit and run the linters: it can't commit or push.
4. **Fix-up PR.** CI opens a separate PR, `Lint fix-up for #<n>` from `lint-fixup/pr-<n>` **into your PR's branch**, holding the auto-fixes plus Claude's fixes and explanation. Review it, then merge it (the Lint check re-runs) or close it and fix things yourself. A later push updates the same fix-up PR; once lint is clean the fix-up PR closes itself.

Things to know:
- **CI never pushes to your branch.** Your local work is never surprised by a bot commit.
- **The fix-up PR's own checks don't start automatically.** GitHub doesn't trigger workflows for PRs opened by Actions. The Lint check runs on your PR again once you merge the fix-up in.
- **Forks** are linted, but get no fix-up PR (no secrets, read-only token). Run the commands above locally.
- **No `ANTHROPIC_API_KEY` secret:** the `claude-fix` job fails with *"Claude fix-up skipped"*, and the fix-up PR (if any) holds the auto-fixes only and says so.
- **`lint-fixup/pr-<n>` belongs to the bot.** Each run rebuilds it, so don't push your own commits there. Fix on your branch instead.
- **Claude only edits source files.** If its fix touches CI, lint config, dependencies or `CLAUDE.md`, it's dropped and the fix-up PR says so.
- **No loops:** fix-up PRs don't trigger the workflow, and the fix-up jobs skip `lint-fixup/*` branches anyway.

## One-time repo setup
- **Settings → Secrets and variables → Actions:** add `ANTHROPIC_API_KEY`.
- **Settings → Actions → General → Workflow permissions:** tick *Allow GitHub Actions to create and approve pull requests*, or CI can't open fix-up PRs.
- Optional: make **Lint / lint** a required check on `main`.

## Changing the rules
Add a rule group to `select` in `backend/pyproject.toml`, or a rule in `eslint.config.js`. Fix or count what it finds first, and record the choice in `docs/decisions.md`. Don't silence a rule for one line (`# noqa`, `eslint-disable`) unless there's no real fix, and say why in a comment.
