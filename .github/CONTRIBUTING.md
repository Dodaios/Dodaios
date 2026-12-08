# Contributing

Thanks for helping. Small, focused pull requests are easiest to review.

1. For a bug or task, open an [issue](https://github.com/Dodaios/Dodaios/issues/new/choose).
   For a larger idea, start a [discussion](https://github.com/Dodaios/Dodaios/discussions) first.
2. Fork the repository and branch from `main`.
3. Make the change and add a test when you change behaviour.
4. Run the tests for the part you touched:
   - Python: With Python 3.11–3.14 and `uv`, run
     `uv sync --frozen --extra dev --no-editable` from the repository root,
     then `uv run --no-sync python -m pytest tests/unit` (or pass the relevant test paths).
   - Frontend: With Node.js 22 (the CI version), run
     `cd dodaios/ui/web/frontend`, `npm ci`, then `npm test`.
5. Open a pull request and fill in the template. Show a screenshot when the interface changes.

Code, comments, commit messages and docs are written in English.

See [CI and release workflows](../docs/ci-pipeline.md) for test selection and static checks,
[Try a pull request before it merges](../docs/dev-preview.md) for previewing changes,
and the [plugin SDK](../sdk/README.md) for Python plugin contracts.

Security problems go through the [security policy](https://github.com/Dodaios/Dodaios/security/policy), not a public issue.
