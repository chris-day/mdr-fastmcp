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
.venv/bin/mdr-fastmcp --config config.toml
```

Startup scans the Markdown tree and indexes new or changed files. Later, call `reindex_mdrs` to synchronize changes. The example binds `192.168.1.160:8446` with direct TLS. Configure the MCP client URL as `https://starlord.perdl.com:8446/mcp` when DNS and the certificate match this host. `MDR_CONFIG=/path/to/config.toml` also selects a config file; `--config` takes precedence.

For local verification, run:

```bash
.venv/bin/pytest
.venv/bin/zensical build --clean
```

TLS encrypts traffic but does not authorize callers. Restrict access to the MCP endpoint and its `reindex_mdrs` tool to trusted clients, or provide authentication at an upstream gateway.
