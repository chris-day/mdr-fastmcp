"""FastMCP tools, citation route, and HTTPS entrypoint."""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal
from urllib.parse import quote

import uvicorn
from uvicorn.config import LOGGING_CONFIG
from fastmcp import FastMCP
from pydantic import Field
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response

from . import service
from .config import AppConfig, load_config
from .db import open_db
from .indexer import sync_directory
from . import diagrams, business_processes as processes


class StartupProgress:
    """Report startup phases and a heartbeat while the index is loading."""

    def __init__(self, heartbeat_seconds: float | None = 30):
        self.started = time.monotonic()
        self.heartbeat_seconds = heartbeat_seconds
        self.phase = "starting"
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.thread: threading.Thread | None = None

    def __enter__(self) -> StartupProgress:
        self.start_heartbeat(self.heartbeat_seconds)
        return self

    def __exit__(self, _exc_type: object, _exc_value: object, _traceback: object) -> None:
        self.stopped.set()
        if self.thread is not None:
            self.thread.join()

    def start_heartbeat(self, seconds: float | None) -> None:
        """Start periodic reporting once the configuration has been loaded."""
        if seconds is None:
            return
        self.heartbeat_seconds = seconds
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()

    def report(self, message: str) -> None:
        with self.lock:
            self.phase = message
            service.notify(message)
            print(f"[startup +{time.monotonic() - self.started:.0f}s] {message}", file=sys.stderr, flush=True)

    def _heartbeat(self) -> None:
        assert self.heartbeat_seconds is not None
        while not self.stopped.wait(self.heartbeat_seconds):
            with self.lock:
                print(
                    f"[startup +{time.monotonic() - self.started:.0f}s] Still working: {self.phase}",
                    file=sys.stderr,
                    flush=True,
                )


def uvicorn_log_config(service_name: str) -> dict:
    """Prefix Uvicorn messages while retaining its default formatters and handlers."""
    config = copy.deepcopy(LOGGING_CONFIG)
    for formatter in ("default", "access"):
        config["formatters"][formatter]["fmt"] = (
            f"{service_name}:" + config["formatters"][formatter]["fmt"]
        )
    return config


def citation_url(cfg: AppConfig, rel_path: str, section_id: int) -> str:
    encoded = "/".join(quote(part, safe="") for part in rel_path.split("/"))
    return f"{cfg.server.citation_base_url}/mdr/{encoded}?section={section_id}"


def resolve_mdr_file(cfg: AppConfig, rel_path: str) -> Path:
    path = PurePosixPath(rel_path)
    if not rel_path or "://" in rel_path or path.is_absolute() or any(part in (".", "..") for part in rel_path.split("/")):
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
                "SELECT s.rel_path, s.doc_title, s.msg_ids, d.document_id FROM mdr_sections s "
                "JOIN mdr_documents d ON d.rel_path=s.rel_path "
                "WHERE s.id = (SELECT MIN(id) FROM mdr_sections WHERE rel_path = s.rel_path) "
                "ORDER BY s.rel_path"
            ).fetchall()
        area = business_area.casefold() if business_area is not None else None
        return [
            {
                "rel_path": row["rel_path"],
                "doc_title": row["doc_title"],
                "msg_ids": row["msg_ids"],
                "msg_ids_scope": "DOCUMENT",
                "document_id": row["document_id"],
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
            "SELECT s.id AS section_id, i.section_id AS persistent_section_id, "
            "s.rel_path, s.doc_title, s.msg_ids, s.heading_path, "
            "snippet(mdr_fts, 3, '[', ']', '…', 32) AS snippet, "
            "bm25(mdr_fts, 5.0, 8.0, 3.0, 1.0) AS rank "
            "FROM mdr_fts JOIN mdr_sections s ON s.id = mdr_fts.rowid "
            "LEFT JOIN mdr_section_identity i ON i.row_id=s.id "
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
                "msg_ids_scope": "DOCUMENT",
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
            identity = conn.execute("SELECT section_id FROM mdr_section_identity WHERE row_id=?", (section_id,)).fetchone()
            snapshot_id = diagrams.snapshot(conn)
        if row is None:
            return f"Section {section_id} not found"
        return {
            "section_id": row["id"],
            "rel_path": row["rel_path"],
            "doc_title": row["doc_title"],
            "msg_ids": row["msg_ids"],
            "msg_ids_scope": "DOCUMENT",
            "persistent_section_id": identity[0] if identity else None,
            "snapshot_id": snapshot_id,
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
    async def list_diagrams(document_id: str | None = None, section_id: str | None = None,
                            domain: str | None = None, diagram_type: str | None = None,
                            cursor: str | None = None, limit: Annotated[int, Field(ge=1, le=200)] = 50,
                            snapshot_id: str | None = None) -> dict:
        """List indexed PlantUML evidence with stable IDs and snapshot-bound cursor pagination (limit 1–200)."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return diagrams.list_diagrams(conn, document_id=document_id, section_id=section_id,
                                          domain=domain, diagram_type=diagram_type, cursor=cursor,
                                          limit=limit, snapshot_id=snapshot_id,
                                          citation_base_url=cfg.server.citation_base_url)

    @mcp.tool
    async def search_diagrams(query: str, participant: str | None = None, message: str | None = None,
                              diagram_type: str | None = None, domain: str | None = None,
                              cursor: str | None = None, limit: Annotated[int, Field(ge=1, le=200)] = 50,
                              snapshot_id: str | None = None) -> dict:
        """Search raw indexed PlantUML and optionally filter extracted participants or messages."""
        if not query.strip():
            raise ValueError("query must not be blank")
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return diagrams.list_diagrams(conn, query=query, participant=participant, message=message,
                                          diagram_type=diagram_type, domain=domain, cursor=cursor,
                                          limit=limit, snapshot_id=snapshot_id,
                                          citation_base_url=cfg.server.citation_base_url)

    @mcp.tool
    async def get_diagram(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Return a diagram's exact raw PlantUML and documentary source locator."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return diagrams.get_diagram(conn, diagram_id, diagram_revision, cfg.server.citation_base_url)

    @mcp.tool
    async def parse_diagram(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Return a conservative typed parse with unsupported constructs marked partial."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            item = diagrams.get_diagram(conn, diagram_id, diagram_revision)
        return {"diagram_id": diagram_id, "diagram_revision": item["diagram_revision"],
                **diagrams.parse(item["raw_plantuml"]), "provenance": item["provenance"]}

    @mcp.tool
    async def validate_diagram(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Check indexed PlantUML syntax with pinned local sandboxed renderer; fidelity remains unassessed."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            item = diagrams.get_diagram(conn, diagram_id, diagram_revision)
            row = conn.execute("SELECT diagnostic FROM mdr_diagrams WHERE diagram_id=?", (diagram_id,)).fetchone()
        return {"diagram_id": diagram_id, "diagram_revision": item["diagram_revision"],
                **diagrams.validate_with_renderer(item["raw_plantuml"], row[0])}

    @mcp.tool
    async def get_original_diagram(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Report original image availability; source DOCX assets are not retained in this index."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            item = diagrams.get_diagram(conn, diagram_id, diagram_revision)
        return {"diagram_id": diagram_id, "diagram_revision": item["diagram_revision"],
                "status": "UNAVAILABLE", "source_asset_id": None, "media_type": None,
                "sha256": None, "reason": "Original DOCX image linkage is not recorded by the Markdown index"}

    @mcp.tool
    async def compare_diagram_narrative(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Compare local diagram labels with same-section narrative; findings are lexical and not fidelity claims."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            item = diagrams.get_diagram(conn, diagram_id, diagram_revision)
            row = conn.execute("SELECT content FROM mdr_sections WHERE id=?", (item["observed_section_row_id"],)).fetchone()
        narrative = row[0] if row else ""
        narrative = narrative.replace(item["raw_plantuml"], "")
        parsed = diagrams.parse(item["raw_plantuml"])
        names = {m.group(0) for m in re.finditer(r"\b[A-Z][a-zA-Z]+(?:Instruction|Confirmation|Report|Request|Response|Advice)\b", narrative)}
        labels = {m["name"] for m in parsed["messages"]}
        findings = [{"kind": "NARRATIVE_ONLY_MENTION", "label": name,
                     "assertion_status": "LEXICAL_CANDIDATE", "source_scope": "same_section",
                     "narrative_span": {"start": narrative.find(name), "end": narrative.find(name) + len(name)}}
                    for name in sorted(names - labels)]
        before = row[0].split(item["raw_plantuml"], 1)[0] if row else ""
        local = re.split(r"(?im)^Scenario\s+[A-Z]\s*$", before)[-1]
        initiator = re.search(r"MandateInitiationRequest message from the (debtor|creditor)", local, re.I)
        if initiator and parsed["messages"]:
            first = parsed["messages"][0]
            if first["sender"].casefold() != initiator.group(1).casefold():
                findings.append({"kind": "INITIATOR_DIRECTION_CONFLICT",
                                 "narrative_claim": initiator.group(0),
                                 "narrative_span": {"start": before.rfind(local) + initiator.start(),
                                                    "end": before.rfind(local) + initiator.end()},
                                 "diagram_sender": first["sender"], "diagram_line": first["line"],
                                 "assertion_status": "SOURCE_LOCAL_CONFLICT"})
        return {"diagram_id": diagram_id, "diagram_revision": item["diagram_revision"],
                "status": "PARTIAL", "findings": findings,
                "raw_plantuml_sha256": item["plantuml_sha256"], "fidelity_status": "NOT_ASSESSED"}

    @mcp.tool
    async def get_diagram_provenance(diagram_id: str, diagram_revision: str | None = None) -> dict:
        """Return source-local extraction lineage and separate publication, index and content revisions."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            item = diagrams.get_diagram(conn, diagram_id, diagram_revision)
            snap = diagrams.snapshot(conn)
        return {"diagram_id": diagram_id, "diagram_revision": item["diagram_revision"],
                "document_id": item["document_id"], "section_id": item["section_id"],
                "source_revision": item["source_revision"], "publication_release": item["publication_release"],
                "snapshot_id": snap, "plantuml_sha256": item["plantuml_sha256"],
                "source_locator": item["source_locator"], "rel_path": item["rel_path"],
                **item["provenance"]}

    @mcp.tool
    async def get_inventory_summary(snapshot_id: str | None = None, domain: str | None = None) -> dict:
        """Count all indexed documents, including zero-diagram documents, and diagram statuses."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return diagrams.inventory_summary(conn, domain, snapshot_id, cfg.server.citation_base_url)

    @mcp.tool
    async def list_business_processes(
        document_id: str | None = None, domain: str | None = None,
        classification: Literal["BUSINESS_PROCESS", "PROCESS_GROUP", "BUSINESS_ACTIVITY", "BUSINESS_TRANSACTION",
                                "SCENARIO", "USE_CASE_UNCLASSIFIED", "OTHER", "UNKNOWN"] | None = None,
        scope: Literal["IN_SCOPE", "OUT_OF_SCOPE", "CONTEXT_ONLY", "MIXED", "UNKNOWN"] | None = None,
        cursor: str | None = None, limit: Annotated[int, Field(ge=1, le=200)] = 50,
        snapshot_id: str | None = None) -> dict:
        """List persistent MDR process occurrences with snapshot-bound cursor pagination."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.list_processes(conn, document_id=document_id, domain=domain,
                                            classification=classification, scope=scope, cursor=cursor,
                                            limit=limit, snapshot_id=snapshot_id,
                                            citation_base_url=cfg.server.citation_base_url)

    @mcp.tool
    async def search_business_processes(
        query: str, document_id: str | None = None, domain: str | None = None,
        classification: Literal["BUSINESS_PROCESS", "PROCESS_GROUP", "BUSINESS_ACTIVITY", "BUSINESS_TRANSACTION",
                                "SCENARIO", "USE_CASE_UNCLASSIFIED", "OTHER", "UNKNOWN"] | None = None,
        scope: Literal["IN_SCOPE", "OUT_OF_SCOPE", "CONTEXT_ONLY", "MIXED", "UNKNOWN"] | None = None,
        cursor: str | None = None, limit: Annotated[int, Field(ge=1, le=200)] = 50,
        snapshot_id: str | None = None) -> dict:
        """Search source labels, normalised labels and scoped definition assertions."""
        if not query.strip():
            raise ValueError("query must not be blank")
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.list_processes(conn, query=query, document_id=document_id, domain=domain,
                                            classification=classification, scope=scope, cursor=cursor,
                                            limit=limit, snapshot_id=snapshot_id,
                                            citation_base_url=cfg.server.citation_base_url)

    @mcp.tool
    async def get_business_process(business_process_id: str, process_revision: str | None = None) -> dict:
        """Read an exact persistent MDR process occurrence and its documentary evidence."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.get_process(conn, business_process_id, process_revision,
                                         cfg.server.citation_base_url)

    @mcp.tool
    async def get_business_process_hierarchy(
        business_process_id: str, direction: Literal["both", "in", "out"] = "both",
        depth: Annotated[int, Field(ge=0, le=10)] = 2,
        limit: Annotated[int, Field(ge=1, le=500)] = 100) -> dict:
        """Traverse source-local typed process relations with cycle and result bounds."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.hierarchy(conn, business_process_id, direction, depth, limit,
                                       cfg.server.citation_base_url)

    @mcp.tool
    async def get_business_process_activities(
        business_process_id: str, cursor: str | None = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50) -> dict:
        """List explicitly associated documentary activity headings and their evidence."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.linked_items(conn, business_process_id, "activities", cursor, limit,
                                          cfg.server.citation_base_url)

    @mcp.tool
    async def get_business_process_transactions(
        business_process_id: str, cursor: str | None = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50) -> dict:
        """List explicitly associated documentary transaction headings and their evidence."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.linked_items(conn, business_process_id, "transactions", cursor, limit,
                                          cfg.server.citation_base_url)

    @mcp.tool
    async def get_business_process_inventory_summary(snapshot_id: str | None = None) -> dict:
        """Count process occurrences and assessed documents, including zero-process documents."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            return processes.summary(conn, snapshot_id)

    @mcp.tool
    async def resolve_section(section_id: str) -> dict:
        """Resolve a persistent section identity; stale identities fail explicitly."""
        with closing(open_db(cfg.mdr.db_path)) as conn:
            row = conn.execute(
                "SELECT s.id, s.rel_path, s.heading_path, s.content, i.section_id "
                "FROM mdr_section_identity i JOIN mdr_sections s ON s.id=i.row_id "
                "WHERE i.section_id=?", (section_id,)
            ).fetchone()
            if row is None:
                raise ValueError("SECTION_NOT_FOUND_OR_STALE")
            return {"section_id": row["section_id"], "observed_section_row_id": row["id"],
                    "rel_path": row["rel_path"], "heading_path": row["heading_path"],
                    "content": row["content"], "source_revision": cfg.mdr.source_revision,
                    "snapshot_id": diagrams.snapshot(conn)}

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

    @mcp.custom_route("/diagram/{diagram_id:path}", methods=["GET"])
    async def get_diagram_citation(request: Request) -> Response:
        try:
            with closing(open_db(cfg.mdr.db_path)) as conn:
                item = diagrams.get_diagram(conn, request.path_params["diagram_id"])
        except ValueError:
            return PlainTextResponse("Diagram not found or stale", status_code=404)
        return Response(item["raw_plantuml"], media_type="text/plain; charset=utf-8",
                        headers={"ETag": item["plantuml_sha256"]})

    @mcp.custom_route("/process/{business_process_id:path}", methods=["GET"])
    async def get_process_citation(request: Request) -> Response:
        try:
            with closing(open_db(cfg.mdr.db_path)) as conn:
                item = processes.get_process(conn, request.path_params["business_process_id"],
                                             citation_base_url=cfg.server.citation_base_url)
        except ValueError:
            return PlainTextResponse("Business Process not found or stale", status_code=404)
        return Response(json.dumps(item, ensure_ascii=False), media_type="application/json")

    return mcp


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve ISO 20022 MDRs over MCP")
    parser.add_argument("--config", default=None, help="TOML config path (overrides MDR_CONFIG)")
    args = parser.parse_args()
    try:
        with StartupProgress(heartbeat_seconds=None) as progress:
            selected = args.config or os.environ.get("MDR_CONFIG", "config.toml")
            progress.report(f"Reading configuration {selected}")
            cfg = load_config(args.config)
            progress.start_heartbeat(cfg.server.startup_heartbeat_seconds)
            progress.report(f"Scanning and indexing MDR Markdown under {cfg.mdr.mdr_dir}")
            counts = sync_directory(cfg)
            total_files = counts["total_files"]
            progress.report(
                f"Index ready: {total_files} file{'s' if total_files != 1 else ''}; "
                f"{counts['updated']} updated; {counts['deleted']} deleted"
            )
            mcp = build_mcp(cfg)
            app = mcp.http_app(path=cfg.server.mcp_path)
            scheme = "HTTPS" if cfg.server.tls is not None else "HTTP"
            progress.report(
                f"Starting {scheme} listener on "
                f"{cfg.server.host}:{cfg.server.port}{cfg.server.mcp_path}"
            )
        ssl_args = {}
        if cfg.server.tls is not None:
            ssl_args = {
                "ssl_certfile": str(cfg.server.tls.certfile),
                "ssl_keyfile": str(cfg.server.tls.keyfile),
            }
        service.run(app, status=f"Serving MCP, indexed files={total_files}",
                    host=cfg.server.host, port=cfg.server.port,
                    log_config=uvicorn_log_config(cfg.server.service_name), **ssl_args)
    except KeyboardInterrupt:
        print("Interrupted; MCP server stopped.", file=sys.stderr, flush=True)
        return 130
    print("MCP server stopped.", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
