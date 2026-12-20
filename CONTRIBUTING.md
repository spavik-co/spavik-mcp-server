# Contributing

Open pull requests against `dev`. Describe the problem, the behavior that
changes for MCP clients and how you verified it. Use synthetic data; never
include API keys or customer datasets. Security reports go through
[SECURITY.md](SECURITY.md).

The server stays a thin layer over the Spavik REST API v1: no business logic,
no database, no credential storage. Everything the model reads (tool
descriptions, instructions, messages) is in English. Each release changes the
package version and adds an entry to [CHANGELOG.md](CHANGELOG.md).

## Local checks

Requires Python 3.11 or newer and uv 0.13.6. Run from the repository root:

```sh
uv sync --locked --all-extras
uv pip check
uv run --locked --all-extras pip-audit --skip-editable
uv run --locked --all-extras python -m pytest -q
```

The tests use a simulated API and need no key or network access.
