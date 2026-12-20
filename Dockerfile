# Build only this independent repository. uv.lock fixes all runtime versions.
FROM python:3.13.18-slim@sha256:8a7c3cd378e4e6dfa5d0ea4f6ca1a11068c951e3de3146ebc484eadf4b05a2be AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md /app/
COPY src/ /app/src/
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13.18-slim@sha256:8a7c3cd378e4e6dfa5d0ea4f6ca1a11068c951e3de3146ebc484eadf4b05a2be
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    SPAVIK_MCP_BIND=0.0.0.0 \
    PORT=8080 \
    SPAVIK_MCP_TRUSTED_PROXIES=*
EXPOSE 8080
USER nobody
CMD ["spavik-mcp-http"]
