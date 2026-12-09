# Hosted FortiSOAR MCP server: one server, many people, each on their own FortiSOAR roles.
# Build from the repo root:  docker build -f deploy/hosted/Dockerfile -t fsr-mcp-hosted .
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
 && useradd --system --uid 10001 --home-dir /data mcp \
 && mkdir -p /data && chown mcp /data

USER mcp
ENV HOME=/data PYTHONUNBUFFERED=1
EXPOSE 8443
VOLUME ["/data"]
# /config/hosted.toml  the server config (read-only)
# /tls/server.crt,key  the HTTPS certificate agents will see (read-only)
# /data/audit.jsonl    the audit log the admin page reads
CMD ["fsr-agentic-toolkit", "mcp", "--hosted-config", "/config/hosted.toml", "--audit-log", "/data/audit.jsonl", \
     "--host", "0.0.0.0", "--port", "8443", "--certfile", "/tls/server.crt", "--keyfile", "/tls/server.key"]
