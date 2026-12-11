from pathlib import Path

import pytest

from mdr_fastmcp.config import load_config


def _write_config(path: Path, port: int = 8446) -> None:
    path.write_text(
        f'''[mdr]
mdr_dir = "markdown"
allowed_roots = ["markdown"]
db_path = "data/index.db"
source_revision = "revision"
[server]
host = "127.0.0.1"
port = {port}
mcp_path = "/mcp"
citation_base_url = "https://example.test:8446/"
[retrieval]
mode = "keyword"
default_limit = 8
max_chunk_chars = 32
''',
        encoding="utf-8",
    )


def test_relative_paths_and_env_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = tmp_path / "first.toml"
    second = tmp_path / "second.toml"
    _write_config(first)
    _write_config(second, 9446)
    monkeypatch.chdir(tmp_path.parent)
    monkeypatch.setenv("MDR_CONFIG", str(second))
    selected = load_config()
    assert selected.server.port == 9446
    explicit = load_config(first)
    assert explicit.server.port == 8446
    assert explicit.mdr.mdr_dir == tmp_path / "markdown"
    assert explicit.mdr.db_path == tmp_path / "data" / "index.db"
    assert explicit.server.citation_base_url == "https://example.test:8446"


def test_invalid_mode_and_port(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    _write_config(path, 0)
    with pytest.raises(ValueError, match="server.port"):
        load_config(path)
    _write_config(path)
    path.write_text(path.read_text().replace('mode = "keyword"', 'mode = "semantic"'))
    with pytest.raises(ValueError, match="retrieval.mode"):
        load_config(path)
