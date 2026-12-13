import logging
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastmcp import Client
from uvicorn.logging import AccessFormatter, DefaultFormatter

from mdr_fastmcp.config import AppConfig
from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.server import build_mcp, citation_url, resolve_mdr_file
from mdr_fastmcp import server as entry


@pytest.mark.asyncio
async def test_all_tools_and_citation_route(cfg: AppConfig) -> None:
    folder = cfg.mdr.mdr_dir / "Payments"
    folder.mkdir()
    file = folder / "a b.md"
    file.write_text("# Payment guide\nUse pacs.008.001.08 for settlement.\n", encoding="utf-8")
    sync_directory(cfg)
    mcp = build_mcp(cfg)
    async with Client(mcp) as client:
        listed = (await client.call_tool("list_mdrs", {})).data
        assert listed[0]["rel_path"] == "Payments/a b.md"
        assert (await client.call_tool("list_mdrs", {"business_area": "payments"})).data == listed
        hits = (await client.call_tool("search_mdr", {"query": '"pacs.008.001.08"'})).data
        assert len(hits) == 1
        assert "[pacs.008.001.08]" in hits[0]["snippet"]
        assert hits[0]["citation_url"] == "https://example.test:8446/mdr/Payments/a%20b.md?section=1"
        assert (await client.call_tool("search_mdr", {"query": "payment", "msg_id": "PACS.008.001.08"})).data
        assert (await client.call_tool("search_mdr", {"query": "payment", "msg_id": "pacs.008"})).data == []
        section = (await client.call_tool("read_section", {"section_id": 1})).data
        assert section["content"].startswith("# Payment guide")
        assert (await client.call_tool("read_mdr", {"rel_path": "Payments/a b.md"})).data == file.read_text()
        assert "reindex_mdrs" not in {tool.name for tool in await client.list_tools()}

    app = mcp.http_app(path=cfg.server.mcp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://example.test:8446") as client:
        response = await client.get("/mdr/Payments/a%20b.md?section=1")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert response.text == file.read_text()
        assert (await client.get("/mdr/Payments/a%20b.md?section=999")).status_code == 404


def test_traversal_and_symlink_escape(cfg: AppConfig, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("private", encoding="utf-8")
    (cfg.mdr.mdr_dir / "escape.md").symlink_to(outside)
    for bad in ("../outside.md", str(outside), "escape.md"):
        with pytest.raises(ValueError):
            resolve_mdr_file(cfg, bad)
    assert citation_url(cfg, "Payments/a b.md", 4).endswith("/Payments/a%20b.md?section=4")


@pytest.mark.parametrize("phase", ["indexing", "serving"])
def test_control_c_during_startup_or_serving(
    cfg: AppConfig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], phase: str
) -> None:
    monkeypatch.setattr(sys, "argv", ["mdr-fastmcp", "--config", "config.toml"])
    monkeypatch.setattr(entry, "load_config", lambda _path: cfg)

    def interrupted() -> None:
        raise KeyboardInterrupt

    if phase == "indexing":
        monkeypatch.setattr(entry, "sync_directory", lambda _cfg: interrupted())
    else:
        monkeypatch.setattr(entry, "sync_directory", lambda _cfg: {"total_files": 1, "updated": 1, "deleted": 0})
        monkeypatch.setattr(entry, "build_mcp", lambda _cfg: SimpleNamespace(http_app=lambda **_kw: object()))
        monkeypatch.setattr(entry.uvicorn, "run", lambda *_args, **_kwargs: interrupted())
    assert entry.main() == 130
    output = capsys.readouterr().err
    assert "Reading configuration config.toml" in output
    assert "Interrupted; MCP server stopped." in output
    assert "Traceback" not in output


def test_startup_report_and_graceful_listener_return(
    cfg: AppConfig, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["mdr-fastmcp"])
    monkeypatch.setattr(entry, "load_config", lambda _path: cfg)
    monkeypatch.setattr(entry, "sync_directory", lambda _cfg: {"total_files": 2, "updated": 1, "deleted": 0})
    monkeypatch.setattr(entry, "build_mcp", lambda _cfg: SimpleNamespace(http_app=lambda **_kw: object()))
    calls = []
    monkeypatch.setattr(entry.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    assert entry.main() == 0
    output = capsys.readouterr().err
    assert "Index ready: 2 files; 1 updated; 0 deleted" in output
    assert "Starting HTTP listener on 127.0.0.1:8446/mcp" in output
    assert "MCP server stopped." in output
    assert calls[0][1]["port"] == 8446
    assert calls[0][1]["log_config"]["formatters"]["default"]["fmt"].startswith("mdr-fastmcp:")


def test_uvicorn_startup_log_exact_format() -> None:
    config = entry.uvicorn_log_config("mdr-fastmcp")
    startup = logging.LogRecord("uvicorn.error", logging.INFO, "", 0,
                                "Started server process [%d]", (101900,), None)
    default = DefaultFormatter(fmt=config["formatters"]["default"]["fmt"], use_colors=False)
    assert default.format(startup) == "mdr-fastmcp:INFO:     Started server process [101900]"
    error = logging.LogRecord("uvicorn.error", logging.ERROR, "", 0, "Startup failed", (), None)
    assert default.format(error).startswith("mdr-fastmcp:ERROR:")
    access = AccessFormatter(fmt=config["formatters"]["access"]["fmt"], use_colors=False)
    request = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                ("127.0.0.1:5000", "GET", "/mcp", "1.1", 200), None)
    assert access.format(request).startswith("mdr-fastmcp:INFO:     127.0.0.1:5000")


def test_startup_heartbeat_can_be_disabled(capsys: pytest.CaptureFixture[str]) -> None:
    with entry.StartupProgress(heartbeat_seconds=None) as progress:
        progress.report("Indexing")
        assert progress.thread is None
    output = capsys.readouterr().err
    assert "Indexing" in output
    assert "Still working" not in output


def test_startup_heartbeat_reports_current_phase(capsys: pytest.CaptureFixture[str]) -> None:
    with entry.StartupProgress(heartbeat_seconds=0.01) as progress:
        progress.report("Indexing")
        time.sleep(0.05)
    assert "Still working: Indexing" in capsys.readouterr().err


def test_ksh_launcher_stops_cleanly_on_sigint(tmp_path: Path) -> None:
    source = tmp_path / "markdown"
    source.mkdir()
    (source / "sample.md").write_text("# Sample\nHello\n", encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = tmp_path / "config.toml"
    config.write_text(
        f'''[mdr]
mdr_dir = "{source}"
allowed_roots = ["{source}"]
db_path = "index.db"
source_revision = "test"
[server]
service_name = "mdr-fastmcp"
host = "127.0.0.1"
port = {port}
mcp_path = "/mcp"
citation_base_url = "http://127.0.0.1:{port}"
[retrieval]
mode = "keyword"
default_limit = 8
max_chunk_chars = 12000
''', encoding="utf-8")
    script = Path(__file__).resolve().parents[1] / "scripts" / "run-server.ksh"
    proc = subprocess.Popen(
        [str(script), "--config", str(config)], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and proc.poll() is None:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise AssertionError("launcher did not start an HTTP listener")
        proc.send_signal(signal.SIGINT)
        _stdout, stderr_bytes = proc.communicate(timeout=10)
        stderr = stderr_bytes.decode()
        assert proc.returncode in (0, 130)
        assert "Index ready: 1 file; 1 updated; 0 deleted" in stderr
        assert "Starting HTTP listener" in stderr
        assert any(re.fullmatch(r"mdr-fastmcp:INFO:     Started server process \[\d+\]", line)
                   for line in stderr.splitlines())
        assert "Traceback" not in stderr
        assert "MCP server stopped." in stderr or "Interrupted; MCP server stopped." in stderr
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
