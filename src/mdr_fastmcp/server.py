"""FastMCP tools, citation route, and HTTPS entrypoint."""

from __future__ import annotations

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import uvicorn
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from .config import AppConfig, load_config
from .db import open_db
from .indexer import sync_directory


def citation_url(cfg: AppConfig, rel_path: str, section_id: int) -> str:
    encoded = "/".join(quote(part, safe="") for part in rel_path.split("/"))
    return f"{cfg.server.citation_base_url}/mdr/{encoded}?section={section_id}"


def resolve_mdr_file(cfg: AppConfig, rel_path: str) -> Path:
    path = PurePosixPath(rel_path)
    if not rel_path or path.is_absolute() or any(part in (".", "..") for part in rel_path.split("/")):
        raise ValueError("rel_path must be a relative Markdown path without traversal")
    if "\\" in rel_path or path.suffix != ".md":
        raise ValueError("rel_path must name a .md file using forward slashes")
    base = cfg.mdr.mdr_dir.resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base) or not any(
        target.is_relative_to(root.resolve()) for root in cfg.mdr.allowed_roots
    ):
        raise ValueError("rel_path is outside mdr_dir or allowed_roots")
    if not target.is_file():
        raise FileNotFoundError(f"MDR file not found: {rel_path}")
    return target


def _section(conn: sqlite3.Connection, section_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT id, rel_path, doc_title, msg_ids, heading_path, content "
        "FROM mdr_sections WHERE id = ?",
        (section_id,),
    ).fetchone()


def build_mcp(cfg: AppConfig) -> FastMCP:
    mcp = FastMCP("ISO 20022 MDR")

    @mcp.tool
    async def list_mdrs(business_area: str | None = None) -> list[dict]:
        """List indexed MDR files, optionally filtered by first directory name."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            rows = conn.execute(
                "SELECT s.rel_path, s.doc_title, s.msg_ids FROM mdr_sections s "
                "WHERE s.id = (SELECT MIN(id) FROM mdr_sections WHERE rel_path = s.rel_path) "
                "ORDER BY s.rel_path"
            ).fetchall()
        area = business_area.casefold() if business_area is not None else None
        return [
            {
                "rel_path": row["rel_path"],
                "doc_title": row["doc_title"],
                "msg_ids": row["msg_ids"],
                "source_revision": cfg.mdr.source_revision,
            }
            for row in rows
            if area is None
            or ("/" in row["rel_path"] and row["rel_path"].split("/", 1)[0].casefold() == area)
        ]

    @mcp.tool
    async def search_mdr(query: str, msg_id: str | None = None, limit: int | None = None) -> list[dict]:
        """Search MDR sections using SQLite FTS5 syntax, with optional exact message ID."""
        if cfg.retrieval.mode != "keyword":
            raise ValueError("Only keyword retrieval is supported")
        if not query.strip():
            raise ValueError("query must not be blank")
        count = cfg.retrieval.default_limit if limit is None else limit
        if count <= 0:
            raise ValueError("limit must be positive")
        count = min(count, 100)
        sql = (
            "SELECT s.id AS section_id, s.rel_path, s.doc_title, s.msg_ids, s.heading_path, "
            "snippet(mdr_fts, 3, '[', ']', '…', 32) AS snippet, "
            "bm25(mdr_fts, 5.0, 8.0, 3.0, 1.0) AS rank "
            "FROM mdr_fts JOIN mdr_sections s ON s.id = mdr_fts.rowid "
            "WHERE mdr_fts MATCH ?"
        )
        params: list[str | int] = [query]
        if msg_id is not None:
            sql += " AND instr(',' || s.msg_ids || ',', ',' || ? || ',') > 0"
            params.append(msg_id.strip().lower())
        sql += " ORDER BY rank ASC, s.id ASC LIMIT ?"
        params.append(count)
        try:
            with closing(open_db(cfg.mdr.db_path)) as conn:
                rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError as exc:
            message = str(exc).lower()
            if any(marker in message for marker in ("fts5: syntax error", "unterminated string", "no such column")):
                raise ValueError(
                    'Invalid FTS5 query. Quote message IDs, for example "pacs.008.001.08"; '
                    "check quotes, operators, and parentheses."
                ) from exc
            raise
        return [
            {
                **dict(row),
                "source_revision": cfg.mdr.source_revision,
                "citation_url": citation_url(cfg, row["rel_path"], row["section_id"]),
            }
            for row in rows
        ]

    @mcp.tool
    async def read_section(section_id: int) -> dict | str:
        """Read a complete indexed Markdown section by its current section ID."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            row = _section(conn, section_id)
        if row is None:
            return f"Section {section_id} not found"
        return {
            "section_id": row["id"],
            "rel_path": row["rel_path"],
            "doc_title": row["doc_title"],
            "msg_ids": row["msg_ids"],
            "heading_path": row["heading_path"],
            "content": row["content"],
            "source_revision": cfg.mdr.source_revision,
            "citation_url": citation_url(cfg, row["rel_path"], section_id),
        }

    @mcp.tool
    async def read_mdr(rel_path: str) -> str:
        """Read a complete Markdown MDR file within the configured allowed roots."""
        try:
            return resolve_mdr_file(cfg, rel_path).read_text(encoding="utf-8")
        except (ValueError, FileNotFoundError) as exc:
            return str(exc)

    @mcp.tool
    async def reindex_mdrs() -> dict[str, int]:
        """Synchronize changed, added, and removed Markdown files into the index."""
        return sync_directory(cfg)

    @mcp.custom_route("/mdr/{rel_path:path}", methods=["GET"])
    async def get_mdr(request: Request) -> Response:
        rel_path = request.path_params["rel_path"]
        try:
            target = resolve_mdr_file(cfg, rel_path)
        except ValueError as exc:
            return PlainTextResponse(str(exc), status_code=400)
        except FileNotFoundError as exc:
            return PlainTextResponse(str(exc), status_code=404)
        section_value = request.query_params.get("section")
        if section_value is None:
            content = target.read_text(encoding="utf-8")
        else:
            try:
                section_id = int(section_value)
            except ValueError:
                return PlainTextResponse("section must be an integer", status_code=400)
            if section_id <= 0:
                return PlainTextResponse("section must be positive", status_code=400)
            with closing(open_db(cfg.mdr.db_path)) as conn:
                row = _section(conn, section_id)
            if row is None or row["rel_path"] != rel_path:
                return PlainTextResponse("Section not found for this file", status_code=404)
            content = row["content"]
        return Response(content, media_type="text/markdown; charset=utf-8")

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve ISO 20022 MDRs over MCP")
    parser.add_argument("--config", default=None, help="TOML config path (overrides MDR_CONFIG)")
    args = parser.parse_args()
    cfg = load_config(args.config)
    sync_directory(cfg)
    mcp = build_mcp(cfg)
    app = mcp.http_app(path=cfg.server.mcp_path)
    ssl_args = {}
    if cfg.server.tls is not None:
        ssl_args = {
            "ssl_certfile": str(cfg.server.tls.certfile),
            "ssl_keyfile": str(cfg.server.tls.keyfile),
        }
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, **ssl_args)


if __name__ == "__main__":
    main()
