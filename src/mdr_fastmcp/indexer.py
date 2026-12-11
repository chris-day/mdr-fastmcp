"""Incrementally synchronize Markdown files into SQLite."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from .config import AppConfig
from .db import open_db
from .parser import parse_markdown


def _source_files(cfg: AppConfig) -> dict[str, Path]:
    base = cfg.mdr.mdr_dir.resolve()
    if not base.is_dir():
        raise ValueError(f"mdr.mdr_dir is not a directory: {base}")
    roots = tuple(root.resolve() for root in cfg.mdr.allowed_roots)
    files: dict[str, Path] = {}
    for path in sorted(base.rglob("*.md")):
        target = path.resolve()
        if not target.is_file() or not target.is_relative_to(base):
            continue
        if not any(target.is_relative_to(root) for root in roots):
            continue
        files[path.relative_to(base).as_posix()] = path
    return files


def sync_directory(cfg: AppConfig) -> dict[str, int]:
    files = _source_files(cfg)
    updated = deleted = 0
    with closing(open_db(cfg.mdr.db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            previous = {
                row["rel_path"]: (row["mtime_ns"], row["size"])
                for row in conn.execute("SELECT rel_path, mtime_ns, size FROM indexed_files")
            }
            for rel_path in sorted(previous.keys() - files.keys()):
                conn.execute("DELETE FROM mdr_sections WHERE rel_path = ?", (rel_path,))
                conn.execute("DELETE FROM indexed_files WHERE rel_path = ?", (rel_path,))
                deleted += 1
            for rel_path, path in files.items():
                stat = path.stat()
                if previous.get(rel_path) == (stat.st_mtime_ns, stat.st_size):
                    continue
                text = path.read_text(encoding="utf-8")
                sections = parse_markdown(text, path.stem, cfg.retrieval.max_chunk_chars)
                conn.execute("DELETE FROM mdr_sections WHERE rel_path = ?", (rel_path,))
                conn.executemany(
                    "INSERT INTO mdr_sections(rel_path, doc_title, msg_ids, heading_path, content) "
                    "VALUES (?, ?, ?, ?, ?)",
                    [(rel_path, s.doc_title, s.msg_ids, s.heading_path, s.content) for s in sections],
                )
                conn.execute(
                    "INSERT INTO indexed_files(rel_path, mtime_ns, size) VALUES (?, ?, ?) "
                    "ON CONFLICT(rel_path) DO UPDATE SET mtime_ns=excluded.mtime_ns, size=excluded.size",
                    (rel_path, stat.st_mtime_ns, stat.st_size),
                )
                updated += 1
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {"total_files": len(files), "updated": updated, "deleted": deleted}
