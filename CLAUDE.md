# cocode — Coding Rules

cocode is an AI-powered codebase analysis CLI built on Pipelex (repo→text extraction, changelog generation, doc updates, doc/code drift proofreading).

## Commands

> Ensure the Python virtual environment is set up before running any of these. For standard installations the venv is `.venv` — activate it (or use the `.venv/bin/...` entry points) so `pipelex`, `pytest`, `ruff`, etc. resolve correctly.

### Linting

After making code changes, always lint with `make agent-check`.

```bash
make agent-check
# If `make` is unavailable, run the "agent-check" target's commands one by one
# (targets: fix-unused-imports format lint pyright mypy).
```

This fixes unused imports, formats and lints with Ruff, and type-checks with Pyright and Mypy. Fix any issues it reports before proceeding.

### Cleaning Derived Files

If the linters or pytest collection get confused after you erase or move files, clean the derived caches:

```bash
make cleanderived
```

### Running Tests

In this public repository an agent does not run the full test suite locally (`make test`, `make agent-test`, `make run-all-tests`). The pull request's CI runs it: push the branch, open the pull request as a draft, and the green CI on that draft is the validation for the landing. `tests-check.yml` runs `make gha-tests` on every supported Python, which is `make agent-test`'s selection without inference (the `dry_runnable` inference tests dry-run, with no provider key) minus the tests marked `gha_disabled`.

Locally, run `make agent-check` and `make local-test` before every push, and a focused run of the tests you are writing or debugging while you work:

```bash
.venv/bin/pytest --disable-inference -x -q tests/path/to/test_module.py
.venv/bin/pytest --disable-inference -x -q -m dry_runnable tests/integration/test_hello_world.py
make t TEST=TestClassName   # boots Pipelex with inference, so it needs OPENAI_API_KEY
```

The default marker filter in `pyproject.toml` deselects every inference test, so a `dry_runnable` one runs only when `-m` selects it, as the second line does.

The tests marked `gha_disabled` (the GitHub integration tests in `tests/integration/test_github_integration.py` and `tests/integration/test_github_wrapper_integration.py`) never run in CI, so `make local-test` runs them, and only them, before every push: `make agent-test`'s selection marked `gha_disabled`, without inference. They need network access; the ones that call the GitHub API also need a `GITHUB_PAT` or a signed-in `gh`, and without either they skip with a reason that `make local-test` prints.
