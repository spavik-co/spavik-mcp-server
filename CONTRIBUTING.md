# Contributing

This repository publishes the source of the Spavik MCP server. The Spavik team
develops and operates it: the hosted server at `https://mcp.spavik.co/mcp` runs
the tagged source on `main`. We do not accept pull requests.

Issues are welcome: bug reports, feature requests, tool descriptions that
mislead an agent, documentation fixes. We read every issue and ship the fixes
in a release. When you open one, include the server version (`/health`), the
MCP client you use, the tool and arguments with synthetic data, and the error
code and request ID if there is one. Never include API keys or customer
datasets. Security vulnerabilities go through [SECURITY.md](SECURITY.md), not
public issues.

## How the code is maintained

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
