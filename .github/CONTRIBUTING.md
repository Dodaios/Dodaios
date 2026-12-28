# Contributing

Thanks for helping. Small, focused pull requests are easiest to review.

1. For a bug or task, open an [issue](https://github.com/Dodaios/Dodaios/issues/new/choose).
   For a larger idea, start a [discussion](https://github.com/Dodaios/Dodaios/discussions) first.
2. Fork the repository and branch from `main`.
3. Make the change and add a test when you change behaviour.
4. Run the tests for the part you touched:
   - Python: With Python 3.11–3.14 and `uv`, run
     `uv sync --frozen --extra dev --extra telephony --no-editable` from the repository
     root, then `uv run --no-sync python -m pytest tests/unit` (or pass the relevant test
     paths). CI installs the same two extras. On Linux some tests also need the system
     packages `libportaudio2`, `libegl1` and `libopengl0`, and a Python with `tkinter`.
   - Frontend: With Node.js 22 (the CI version), run
     `cd dodaios/ui/web/frontend`, `npm ci`, then `npm test`.
5. Open a pull request and fill in the template. Show a screenshot when the interface changes.

## Run your checkout

`main` does not carry the built web interface, so build it once, and again after
every frontend change. From the repository root:

```bash
uv sync --frozen --extra dev --no-editable
(cd dodaios/ui/web/frontend && npm ci && npm run build)
DODAIOS_DATA_DIR="$PWD/data-dev" DODAIOS_CONFIG="$PWD/data-dev/dodaios.toml" \
  uv run --no-sync python -m dodaios.ui.web.launcher --headless --port 8123
```

In PowerShell, set the two variables with `$env:NAME = "..."` first. Then open
`http://127.0.0.1:8123`. Start it as `python -m` from the repository root:
the `dodaios` command in the environment runs the copy that `uv sync` installed, not
your working tree. The two variables keep it away from the data and settings of a
Dodaios you use. To see it as a desktop app beside your own, read
[the dev instance](../docs/dev-instance.md).

## Good to know

Code, comments, commit messages and docs are written in English.

See [CI and release workflows](../docs/ci-pipeline.md) for test selection and static checks,
[Try a pull request before it merges](../docs/dev-preview.md) for previewing changes,
and the [plugin SDK](../sdk/README.md) for Python plugin contracts. The
[documentation index](../docs/README.md) lists every technical page.

Security problems go through the [security policy](https://github.com/Dodaios/Dodaios/security/policy), not a public issue.
