# Python Quality Harness (Repowise-first)

## Entry point

All quality checks run through a single cross-platform CLI:

```bash
python -m tools.quality <command>
```

| Command | Purpose |
|---|---|
| `fix` | Auto-fix safe Ruff lint issues and format changed `.py` files |
| `check-fast` | Ruff lint/format on changed `.py` files, BasedPyright, `repowise impacted-tests`, and `tests/architecture` |
| `check` | Repo-wide Ruff correctness (`E4,E9,F821,TID251,TID252`), strict Ruff on changed files, BasedPyright, Import Linter + AST checks, `repowise health check`, `repowise security check` |
| `test` | Full `pytest` suite |
| `coverage` | `pytest --cov --cov-branch --cov-context=test --cov-report=xml:coverage.xml` + `repowise coverage add coverage.xml` |
| `security` | `repowise security check` + `pip-audit` |
| `verify` | `check` + `test` (required before merging) |
| `audit` | `verify` + `coverage` + `security` + `repowise doc-drift --check` |

## Tool responsibilities

- **Repowise**: primary codebase index, dependency/impact analysis, dead code, duplication, code health, change risk, coverage intelligence, secret/security signals, and post-commit auto-sync (`repowise hook install`).
- **Ruff**: linting (`pyproject.toml` `[tool.ruff]`) and formatting.
- **BasedPyright**: static type checking (`standard` mode with `.basedpyright/baseline.json` for pre-existing debt; new errors are blocked).
- **Import Linter + `tools.architecture_check`**: formal Python import layer/forbidden/independence/protected contracts.
- **pytest + Coverage.py + Hypothesis**: functional, property-based, and branch-coverage verification.
- **pip-audit**: dependency CVE scanning.

## Policy & exceptions

- Do not weaken `pyproject.toml` rules, expand `.basedpyright/baseline.json`, or add `# noqa` / `# type: ignore` without justification.
- Changes to `pyproject.toml`, `.basedpyright/baseline.json`, `tools/quality.py`, or `.github/workflows/` require explicit review.
