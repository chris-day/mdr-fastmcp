# mdr-fastmcp

`mdr-fastmcp` indexes MarkItDown-converted ISO 20022 MDR Markdown into SQLite FTS5 and serves keyword search through FastMCP. It also serves cited Markdown sections over HTTPS. The local default `python3` is Python 3.14.4; the package supports Python 3.11 and newer.

## Quick start

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev,docs]'
cp config.example.toml config.toml
# Edit config.toml to match the MDR directory and TLS certificate paths.
scripts/run-server.ksh --config config.toml
```

The launcher runs the server from the repository root. It reports configuration, indexing, file counts, and the listener address to standard error, with a heartbeat every 15 seconds during long startup phases. Press Ctrl-C to stop it; startup interruption exits with status 130 without a traceback, and Uvicorn shuts down a running listener gracefully.

The example instance listens on `192.168.1.160:8446` with TLS. Connect an MCP client to `https://starlord.perdl.com:8446/mcp` when that hostname resolves to this server and its certificate is valid. The server indexes on startup and exposes `reindex_mdrs` for later changes.

Run local checks with `.venv/bin/pytest` and `.venv/bin/zensical build --clean`. See the [documentation](docs/index.md) for configuration, tools, and query syntax.

TLS encrypts connections; it does not restrict who can call MCP tools. Restrict the endpoint to trusted clients or put it behind an authentication gateway before exposing it publicly.
