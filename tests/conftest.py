from pathlib import Path

import pytest

from mdr_fastmcp.config import AppConfig, MdrConfig, RetrievalConfig, ServerConfig


@pytest.fixture
def cfg(tmp_path: Path) -> AppConfig:
    mdr_dir = tmp_path / "markdown"
    mdr_dir.mkdir()
    return AppConfig(
        mdr=MdrConfig(mdr_dir, (mdr_dir,), tmp_path / "data" / "mdr.db", "test-revision"),
        server=ServerConfig("127.0.0.1", 8446, "/mcp", "https://example.test:8446", None),
        retrieval=RetrievalConfig("keyword", 8, 12000),
    )
