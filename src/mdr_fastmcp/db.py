"""SQLite schema and connection helpers."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            conn.execute("CREATE VIRTUAL TABLE temp.mdr_fts_probe USING fts5(text)")
            conn.execute("DROP TABLE temp.mdr_fts_probe")
        except sqlite3.OperationalError as exc:
            options = ", ".join(row[0] for row in conn.execute("PRAGMA compile_options"))
            raise RuntimeError(f"SQLite FTS5 is unavailable ({exc}); compile options: {options}") from exc
        _create_schema(conn)
        return conn
    except BaseException:
        conn.close()
        raise


def _create_schema(conn: sqlite3.Connection) -> None:
    existing = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")
    }
    triggers = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
    }
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS indexed_files (
            rel_path TEXT PRIMARY KEY,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS mdr_sections (
            id INTEGER PRIMARY KEY,
            rel_path TEXT NOT NULL,
            doc_title TEXT NOT NULL,
            msg_ids TEXT NOT NULL,
            heading_path TEXT NOT NULL,
            content TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS mdr_sections_rel_path ON mdr_sections(rel_path);
        CREATE VIRTUAL TABLE IF NOT EXISTS mdr_fts USING fts5(
            doc_title, msg_ids, heading_path, content,
            content='mdr_sections', content_rowid='id',
            tokenize="unicode61 tokenchars '._-'"
        );
        CREATE TRIGGER IF NOT EXISTS mdr_sections_ai AFTER INSERT ON mdr_sections BEGIN
            INSERT INTO mdr_fts(rowid, doc_title, msg_ids, heading_path, content)
            VALUES (new.id, new.doc_title, new.msg_ids, new.heading_path, new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS mdr_sections_ad AFTER DELETE ON mdr_sections BEGIN
            INSERT INTO mdr_fts(mdr_fts, rowid, doc_title, msg_ids, heading_path, content)
            VALUES ('delete', old.id, old.doc_title, old.msg_ids, old.heading_path, old.content);
        END;
        CREATE TRIGGER IF NOT EXISTS mdr_sections_au AFTER UPDATE ON mdr_sections BEGIN
            INSERT INTO mdr_fts(mdr_fts, rowid, doc_title, msg_ids, heading_path, content)
            VALUES ('delete', old.id, old.doc_title, old.msg_ids, old.heading_path, old.content);
            INSERT INTO mdr_fts(rowid, doc_title, msg_ids, heading_path, content)
            VALUES (new.id, new.doc_title, new.msg_ids, new.heading_path, new.content);
        END;
        """
    )
    required_triggers = {"mdr_sections_ai", "mdr_sections_ad", "mdr_sections_au"}
    if "mdr_fts" not in existing or not required_triggers.issubset(triggers):
        if conn.execute("SELECT 1 FROM mdr_sections LIMIT 1").fetchone():
            conn.execute("INSERT INTO mdr_fts(mdr_fts) VALUES ('rebuild')")
    conn.commit()
