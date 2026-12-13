# Configuration

Copy `config.example.toml` to `config.toml` and edit it. The server selects the explicit `--config` path first, then `MDR_CONFIG`, then `config.toml`. Relative filesystem paths are resolved against the directory containing that file.

| Setting | Meaning |
| --- | --- |
| `mdr.mdr_dir` | Markdown source tree scanned recursively for `*.md`. |
| `mdr.allowed_roots` | Nonempty list of directories allowed for indexing and file reads. A file must also remain under `mdr_dir`. |
| `mdr.db_path` | SQLite database path, created with parent directories if needed. |
| `mdr.source_revision` | Label included in tool results. |
| `server.host`, `server.port` | Bind address and port. The example uses `192.168.1.160:8446`. |
| `server.service_name` | Prefix for Uvicorn startup, error and access logs. Defaults to `mdr-fastmcp`; use 1–64 letters, digits, dots, underscores or hyphens, beginning with a letter or digit. For example: `mdr-fastmcp:INFO:     Started server process [101900]`. |
| `server.mcp_path` | MCP HTTP endpoint path, `/mcp` in the example. |
| `server.citation_base_url` | Public origin for citation URLs, `https://starlord.perdl.com:8446` in the example. |
| `server.startup_heartbeat_seconds` | Optional interval in seconds for startup progress heartbeats. Defaults to `30`; set to `"never"` to disable periodic heartbeats. Startup phase reports still appear. |
| `server.tls.certfile`, `server.tls.keyfile` | Optional TLS certificate and key paths. When omitted, Uvicorn serves plain HTTP. |
| `retrieval.mode` | Only `keyword` is supported. |
| `retrieval.default_limit` | Default search result count. |
| `retrieval.max_chunk_chars` | Maximum characters stored in one section chunk. |

The MCP client URL combines the public origin with `mcp_path`: `https://starlord.perdl.com:8446/mcp` for this instance. Keep the citation origin on port 8446 as well.

Files must be regular `.md` files inside both `mdr_dir` and at least one allowed root after symlinks are resolved. The config file should remain private because TLS key paths and operational details are deployment-specific.
