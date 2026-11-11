# oss-docs-mcp: streamable-HTTP MCP server on :8765/mcp
#   podman build -t oss-docs-mcp -f Containerfile .
#   podman run -p 8765:8765 -v oss-docs-data:/data oss-docs-mcp
FROM docker.io/library/python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv \
    OSS_DOCS_HOME=/data OSS_DOCS_SOURCES=/app/sources PATH=/app/.venv/bin:$PATH
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
COPY sources ./sources
RUN uv sync --locked --no-dev

COPY deploy/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh && useradd -r -u 10001 -m app && mkdir -p /data && chown app /data
USER app
VOLUME /data
EXPOSE 8765
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["oss-docs-mcp", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8765"]
