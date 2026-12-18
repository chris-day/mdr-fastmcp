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

The launcher runs the server from the repository root. It reports configuration, indexing, file counts, and the listener address to standard error, with a heartbeat every 30 seconds during long startup phases by default. Set `server.startup_heartbeat_seconds = "never"` to disable the heartbeat. Press Ctrl-C to stop it; startup interruption exits with status 130 without a traceback, and Uvicorn shuts down a running listener gracefully.

Set `server.service_name` in the TOML file to prefix Uvicorn startup, error and access logs. It defaults to `mdr-fastmcp` for existing configuration files.

The example instance listens on `192.168.1.160:8446` with TLS. Connect an MCP client to `https://starlord.perdl.com:8446/mcp` when that hostname resolves to this server and its certificate is valid. The server indexes on startup. For later changes, run the local `mdr-reindex --config config.toml` maintenance command. See the [native capability release](docs/mdr-capability-release-v1.1.0.md) for Business Process and diagram inventories, persistent IDs, and the downstream interface contract.

Run local checks with `.venv/bin/pytest` and `.venv/bin/zensical build --clean`. See the [documentation](docs/index.md) for configuration, tools, and query syntax.

## Convert DOCX to Markdown

Install the converter into the existing virtual environment:

```bash
.venv/bin/python -m pip install -e '.[convert]'
```

Put `.docx` files in `input_docs/`, set `OPENAI_API_KEY`, then run:

```bash
.venv/bin/mdr-docx-to-md
```

Markdown files are written to `output_md/`. You can also convert one file and choose its output path:

```bash
.venv/bin/mdr-docx-to-md document.docx --output document.md
```

Use `--output-dir` and `--model` to change the defaults. The default model is `gpt-4o`; it must support image input. Set `OPENAI_BASE_URL` if you use an OpenAI-compatible service. PNG and JPEG images are sent directly to the model. Single-frame TIFF images are converted to PNG with Pillow. EMF and WMF images are rendered to PNG with `metafile-render`; if it rejects a metafile, the converter uses Inkscape when installed and prints a warning. Install Inkscape to enable this fallback for complex MDR diagrams. Diagrams become fenced PlantUML blocks, while images classified as `SKIP` are removed. Unsupported image types, multi-frame TIFFs, and unrecognized model replies stop conversion with an error. Partial EMF or WMF rendering prints a warning.

An API key is required for images without a curated override. Text-only documents work without one. To remove all images without calling an API, run `.venv/bin/mdr-docx-to-md --skip-images`. The full CLI reference is available with `.venv/bin/mdr-docx-to-md --help`.

The Cash Deposit and Cash Withdrawal role illustrations in the Cash Deposit or Withdrawal Request MDR have reviewed PlantUML overrides keyed to their exact image hashes. This preserves those two diagrams on subsequent conversions even if the vision model would classify the pictograms as decorative.

See [DOCX conversion](docs/docx-conversion.md) for the image-type inventory of the known MDR documents and the server indexing step.

TLS encrypts connections; it does not restrict who can call MCP tools. Restrict the endpoint to trusted clients or put it behind an authentication gateway before exposing it publicly.

## Optional systemd integration

Use `Type=notify` and `NotifyAccess=main` with the foreground server command.
Allow enough `TimeoutStartSec` for a cold start. Startup phases appear in
`systemctl --user status mcp-mdr.service`. Readiness follows ASGI startup
and listener binding. Shutdown reports draining before Uvicorn closes
connections.
Use `journalctl --user -u mcp-mdr.service -f` for logs.
Without `NOTIFY_SOCKET` the normal standalone launch path is unchanged.
