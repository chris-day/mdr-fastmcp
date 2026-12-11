from pathlib import Path

from mdr_fastmcp.config import AppConfig
from mdr_fastmcp.db import open_db
from mdr_fastmcp.indexer import sync_directory


def test_recursive_incremental_sync_and_fts(cfg: AppConfig) -> None:
    folder = cfg.mdr.mdr_dir / "Payments"
    folder.mkdir()
    file = folder / "one.md"
    file.write_text("# Payments\nMessage pacs.008.001.08\n", encoding="utf-8")
    assert sync_directory(cfg) == {"total_files": 1, "updated": 1, "deleted": 0}
    assert sync_directory(cfg) == {"total_files": 1, "updated": 0, "deleted": 0}
    with open_db(cfg.mdr.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mdr_fts WHERE mdr_fts MATCH ?", ('"pacs.008.001.08"',)).fetchone()[0] == 1
    file.write_text("# Payments\nMessage camt.053\n", encoding="utf-8")
    assert sync_directory(cfg)["updated"] == 1
    with open_db(cfg.mdr.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM mdr_fts WHERE mdr_fts MATCH ?", ('"pacs.008.001.08"',)).fetchone()[0] == 0
    file.unlink()
    assert sync_directory(cfg) == {"total_files": 0, "updated": 0, "deleted": 1}


def test_skips_symlink_escape(cfg: AppConfig, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\nprivate", encoding="utf-8")
    (cfg.mdr.mdr_dir / "escape.md").symlink_to(outside)
    assert sync_directory(cfg) == {"total_files": 0, "updated": 0, "deleted": 0}
