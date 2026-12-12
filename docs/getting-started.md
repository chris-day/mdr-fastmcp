# Getting started

Use Python 3.11 or newer. From the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev,docs]'
cp config.example.toml config.toml
```

Edit `config.toml`: set `mdr_dir` to the directory of MarkItDown-converted `.md` files, set `allowed_roots` to permitted source directories, and set TLS paths to files readable by the server process. The database is created automatically. See [Configuration](configuration.md).

Start the server:

```bash
scripts/run-server.ksh --config config.toml
```

Startup scans the Markdown tree and indexes new or changed files. Later, run `.venv/bin/python -m mdr_fastmcp.admin --config config.toml` to synchronize changes. The example binds `192.168.1.160:8446` with direct TLS. Configure the MCP client URL as `https://starlord.perdl.com:8446/mcp` when DNS and the certificate match this host. `MDR_CONFIG=/path/to/config.toml` also selects a config file; `--config` takes precedence.

The launcher changes to the repository root and runs the Python module in `.venv`. Startup messages on standard error show the current phase, elapsed time, index file counts, and the listener address. During a long startup phase, a heartbeat appears every 30 seconds by default. Set `server.startup_heartbeat_seconds = "never"` to disable it. Uvicorn reports when the listener is accepting connections. Press Ctrl-C to stop: an interruption during startup exits with status 130 without a traceback, while a running listener receives Uvicorn's graceful shutdown.

For local verification, run:

```bash
.venv/bin/pytest
.venv/bin/zensical build --clean
```

TLS encrypts traffic but does not authorize callers. Restrict access to the MCP endpoint to trusted clients or provide authentication at an upstream gateway. Index maintenance uses the local administrative command.
