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
    assert explicit.server.startup_heartbeat_seconds == 30
    assert explicit.server.service_name == "mdr-fastmcp"


def test_custom_service_name(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    _write_config(path)
    path.write_text(path.read_text().replace('mcp_path = "/mcp"',
                                              'mcp_path = "/mcp"\nservice_name = "mdr.api_1"'))
    assert load_config(path).server.service_name == "mdr.api_1"


@pytest.mark.parametrize("value", ['""', '"bad:name"', '"bad name"', '"-bad"',
                                    '"' + "x" * 65 + '"', "99"])
def test_invalid_service_name(tmp_path: Path, value: str) -> None:
    path = tmp_path / "config.toml"
    _write_config(path)
    path.write_text(path.read_text().replace('mcp_path = "/mcp"',
                                              f'mcp_path = "/mcp"\nservice_name = {value}'))
    with pytest.raises(ValueError, match="server.service_name"):
        load_config(path)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("5", 5), ("0.5", 0.5), ('"never"', None)],
)
def test_startup_heartbeat_setting(tmp_path: Path, value: str, expected: float | None) -> None:
    path = tmp_path / "config.toml"
    _write_config(path)
    path.write_text(path.read_text().replace('mcp_path = "/mcp"', f'mcp_path = "/mcp"\nstartup_heartbeat_seconds = {value}'))
    assert load_config(path).server.startup_heartbeat_seconds == expected


@pytest.mark.parametrize("value", ["0", "-1", '"30"', "true", '"Never"'])
def test_invalid_startup_heartbeat(tmp_path: Path, value: str) -> None:
    path = tmp_path / "config.toml"
    _write_config(path)
    path.write_text(path.read_text().replace('mcp_path = "/mcp"', f'mcp_path = "/mcp"\nstartup_heartbeat_seconds = {value}'))
    with pytest.raises(ValueError, match="server.startup_heartbeat_seconds"):
        load_config(path)


def test_invalid_mode_and_port(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    _write_config(path, 0)
    with pytest.raises(ValueError, match="server.port"):
        load_config(path)
    _write_config(path)
    path.write_text(path.read_text().replace('mode = "keyword"', 'mode = "semantic"'))
    with pytest.raises(ValueError, match="retrieval.mode"):
        load_config(path)
