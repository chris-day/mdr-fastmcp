"""Incrementally synchronize Markdown files into SQLite."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

from .config import AppConfig
from .db import open_db
from .parser import parse_markdown
from .diagrams import EXTRACTION_VERSION, digest, new_id, publication_release, scan_blocks


def _identity(conn, kind: str, rel_path: str, parent_id: str | None,
              heading: str, content_hash: str, used: set[str]) -> str:
    rows = conn.execute(
        "SELECT logical_id, parent_id, heading_path, content_sha256 FROM identity_registry "
        "WHERE kind=? AND rel_path=?", (kind, rel_path)
    ).fetchall()
    available = [r for r in rows if r["logical_id"] not in used]
    exact = [r for r in available if r["content_sha256"] == content_hash and r["parent_id"] == parent_id]
    heading_matches = [r for r in available if r["heading_path"] == heading and r["parent_id"] == parent_id]
    candidates = exact if exact else heading_matches
    if len(candidates) == 1:
        logical_id = candidates[0]["logical_id"]
        status = "CURRENT"
    else:
        logical_id = new_id(kind)
        status = "AMBIGUOUS" if len(candidates) > 1 else "CURRENT"
    used.add(logical_id)
    conn.execute(
        "INSERT INTO identity_registry(kind, logical_id, rel_path, parent_id, heading_path, content_sha256, revision, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(logical_id) DO UPDATE SET "
        "heading_path=excluded.heading_path, content_sha256=excluded.content_sha256, "
        "revision=excluded.revision, status=excluded.status",
        (kind, logical_id, rel_path, parent_id, heading, content_hash, content_hash, status),
    )
    return logical_id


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
            columns = {r[1] for r in conn.execute("PRAGMA table_info(indexed_files)")}
            if "sha256" not in columns:
                conn.execute("ALTER TABLE indexed_files ADD COLUMN sha256 TEXT")
            previous = {
                row["rel_path"]: row["sha256"]
                for row in conn.execute("SELECT rel_path, sha256 FROM indexed_files")
            }
            for rel_path in sorted(previous.keys() - files.keys()):
                conn.execute("DELETE FROM mdr_section_identity WHERE row_id IN "
                             "(SELECT id FROM mdr_sections WHERE rel_path=?)", (rel_path,))
                conn.execute("DELETE FROM mdr_sections WHERE rel_path = ?", (rel_path,))
                conn.execute("DELETE FROM mdr_diagrams WHERE rel_path = ?", (rel_path,))
                conn.execute("DELETE FROM mdr_documents WHERE rel_path = ?", (rel_path,))
                conn.execute("UPDATE identity_registry SET status='STALE' WHERE rel_path=?", (rel_path,))
                conn.execute("DELETE FROM indexed_files WHERE rel_path = ?", (rel_path,))
                deleted += 1
            sequence = conn.execute("SELECT last_id FROM row_sequence WHERE singleton=1").fetchone()
            last_id = sequence[0] if sequence else conn.execute("SELECT COALESCE(MAX(id),0) FROM mdr_sections").fetchone()[0]
            for rel_path, path in files.items():
                stat = path.stat()
                text = path.read_bytes().decode("utf-8")
                file_hash = digest(text)
                if previous.get(rel_path) == file_hash:
                    continue
                sections = parse_markdown(text, path.stem, cfg.retrieval.max_chunk_chars)
                used: set[str] = set()
                existing_doc = conn.execute("SELECT document_id FROM mdr_documents WHERE rel_path=?", (rel_path,)).fetchone()
                if existing_doc is None:
                    moved = conn.execute(
                        "SELECT logical_id, rel_path FROM identity_registry WHERE kind='document' "
                        "AND content_sha256=? AND status='STALE'", (file_hash,)
                    ).fetchall()
                    if len(moved) == 1:
                        conn.execute("UPDATE identity_registry SET rel_path=? WHERE rel_path=?",
                                     (rel_path, moved[0]["rel_path"]))
                document_id = existing_doc[0] if existing_doc else _identity(conn, "document", rel_path, None, rel_path, file_hash, used)
                if existing_doc:
                    _identity(conn, "document", rel_path, None, rel_path, file_hash, used)
                elif len(moved) > 1:
                    conn.execute("UPDATE identity_registry SET status='AMBIGUOUS' WHERE logical_id=?", (document_id,))
                conn.execute("INSERT INTO mdr_documents VALUES (?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT(document_id) DO UPDATE SET title=excluded.title, "
                             "content_sha256=excluded.content_sha256, source_revision=excluded.source_revision",
                             (document_id, rel_path, sections[0].doc_title if sections else path.stem,
                              file_hash, publication_release(rel_path), cfg.mdr.source_revision))
                conn.execute("DELETE FROM mdr_section_identity WHERE row_id IN "
                             "(SELECT id FROM mdr_sections WHERE rel_path=?)", (rel_path,))
                conn.execute("DELETE FROM mdr_sections WHERE rel_path = ?", (rel_path,))
                conn.execute("DELETE FROM mdr_diagrams WHERE rel_path = ?", (rel_path,))
                section_ranges: list[tuple[int, int, int, str, str]] = []
                offset = 0
                for section in sections:
                    section_id = _identity(conn, "section", rel_path, document_id,
                                           section.heading_path, digest(section.content), used)
                    last_id += 1
                    conn.execute("INSERT INTO mdr_sections(id, rel_path, doc_title, msg_ids, heading_path, content) "
                                 "VALUES (?, ?, ?, ?, ?, ?)",
                                 (last_id, rel_path, section.doc_title, section.msg_ids,
                                  section.heading_path, section.content))
                    conn.execute("INSERT INTO mdr_section_identity(row_id, section_id) VALUES (?, ?)",
                                 (last_id, section_id))
                    section_ranges.append((offset, offset + len(section.content), last_id,
                                           section_id, section.heading_path))
                    offset += len(section.content)
                ordinal_by_section: dict[str, int] = {}
                for block in scan_blocks(text):
                    section_match = next((r for r in section_ranges if r[0] <= block["offset"] < r[1]), None)
                    if section_match is None:
                        raise ValueError(f"PlantUML block has no indexed section: {rel_path}:{block['line_start']}")
                    _, _, row_id, section_id, heading = section_match
                    ordinal_by_section[section_id] = ordinal_by_section.get(section_id, 0) + 1
                    raw = block["raw"]
                    diagram_hash = digest(raw)
                    diagram_id = _identity(conn, "diagram", rel_path, section_id,
                                           heading, diagram_hash, used)
                    conn.execute("INSERT INTO mdr_diagrams VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                 (diagram_id, diagram_hash, document_id, section_id, row_id, rel_path,
                                  heading, ordinal_by_section[section_id], block["line_start"],
                                  block["line_end"], raw, diagram_hash, block["diagnostic"],
                                  publication_release(rel_path), cfg.mdr.source_revision))
                if len(text) != offset:
                    raise ValueError(f"Indexed section offset mismatch: {rel_path}")
                conn.execute(
                    "INSERT INTO indexed_files(rel_path, mtime_ns, size, sha256) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(rel_path) DO UPDATE SET mtime_ns=excluded.mtime_ns, size=excluded.size, sha256=excluded.sha256",
                    (rel_path, stat.st_mtime_ns, stat.st_size, file_hash),
                )
                updated += 1
            conn.execute("INSERT INTO row_sequence VALUES (1, ?) ON CONFLICT(singleton) DO UPDATE SET last_id=excluded.last_id", (last_id,))
            if updated or deleted or conn.execute("SELECT 1 FROM index_state").fetchone() is None:
                manifest = "\n".join(f"{r[0]}:{r[1]}" for r in conn.execute(
                    "SELECT rel_path, content_sha256 FROM mdr_documents ORDER BY rel_path"))
                snapshot_id = digest(manifest + "\n" + EXTRACTION_VERSION)
                old = conn.execute("SELECT generation FROM index_state WHERE singleton=1").fetchone()
                conn.execute("INSERT INTO index_state VALUES (1, ?, ?, ?) "
                             "ON CONFLICT(singleton) DO UPDATE SET snapshot_id=excluded.snapshot_id, "
                             "generation=excluded.generation, extraction_version=excluded.extraction_version",
                             (snapshot_id, (old[0] + 1) if old else 1, EXTRACTION_VERSION))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {"total_files": len(files), "updated": updated, "deleted": deleted}
