"""Source-local PlantUML extraction, parsing and immutable inventory queries."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import tempfile
import sqlite3
import uuid
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .metadata import release_metadata

EXTRACTION_VERSION = "mdr-diagrams-1.0.0"
PLANTUML_VERSION = "1.2026.2"
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*plantuml\s*$", re.I)
UML_START = re.compile(r"(?im)^\s*@startuml\b")
UML_END = re.compile(r"(?im)^\s*@enduml\b")
PARTICIPANT = re.compile(r'^\s*(actor|participant|boundary|control|entity|database|collections|queue)\s+(?:"([^"]+)"|(\S+))(?:\s+as\s+(\S+))?', re.I)
MESSAGE = re.compile(r'^\s*("[^"]+"|[\w.]+)\s+([-ox*<>#\[\]\\/]+)\s*("[^"]+"|[\w.]+)\s*:\s*(.*)$')
FRAGMENT = re.compile(r'^\s*(alt|else|opt|loop|par|break|critical|group|end)\b\s*(.*)$', re.I)
FORBIDDEN = re.compile(r"(?im)^\s*!(include|includeurl|include_many|import|pragma|function|procedure)\b")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def new_id(kind: str) -> str:
    return f"mdr:{kind}:v2:{uuid.uuid4().hex}"


def publication_release(rel_path: str) -> str | None:
    return release_metadata(rel_path)["value"]


def scan_blocks(text: str) -> list[dict[str, Any]]:
    """Scan source Markdown, excluding quoted fences and reporting malformed fences."""
    blocks: list[dict[str, Any]] = []
    lines = text.splitlines(keepends=True)
    offset = 0
    opened: tuple[str, int, int] | None = None
    body: list[str] = []
    for line_no, line in enumerate(lines, 1):
        stripped = line.rstrip("\r\n")
        if opened is None:
            match = FENCE_OPEN.fullmatch(stripped)
            if match:
                opened = (match.group(1), line_no, offset)
                body = []
        else:
            fence, first_line, first_offset = opened
            if re.fullmatch(rf" {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}\s*", stripped):
                raw = "".join(body)
                blocks.append({"raw": raw, "line_start": first_line + 1,
                               "line_end": line_no - 1, "offset": first_offset,
                               "diagnostic": None})
                opened = None
            else:
                body.append(line)
        offset += len(line)
    if opened is not None:
        fence, first_line, first_offset = opened
        blocks.append({"raw": "".join(body), "line_start": first_line + 1,
                       "line_end": len(lines), "offset": first_offset,
                       "diagnostic": "UNCLOSED_FENCE"})
    return blocks


def classify(raw: str) -> tuple[str, str]:
    kinds = set()
    if re.search(r"(?im)^\s*(actor|participant|boundary|control|entity|database)\s+", raw) or re.search(r"(?m)^\s*\S+\s+[-.]+>\s+\S+\s*:", raw):
        kinds.add("sequence")
    if re.search(r"(?im)^\s*(class|interface|abstract|enum|package)\s+", raw) or re.search(r"(?m)<\|[-.]+", raw):
        kinds.add("structural")
    if re.search(r"(?im)^\s*(state\s+|\[\*\]\s*[-.]+>|\S+\s+[-.]+>\s+\S+\s*:\s*state)", raw):
        kinds.add("state")
    if re.search(r"(?im)^\s*(start|stop|if\s*\(|fork|:.*;)\s*$", raw):
        kinds.add("activity")
    if re.search(r"(?im)^\s*(usecase|component|node|artifact)\s+", raw):
        kinds.add("component")
    if len(kinds) > 1:
        return "mixed", "AMBIGUOUS"
    if kinds:
        return next(iter(kinds)), "CLASSIFIED"
    return "unknown", "UNKNOWN"


def parse(raw: str) -> dict[str, Any]:
    participants: list[dict[str, Any]] = []
    messages: list[dict[str, Any]] = []
    fragments: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    diagnostics: list[str] = []
    diagram_type, classification_status = classify(raw)
    for number, line in enumerate(raw.splitlines(), 1):
        p = PARTICIPANT.match(line)
        if p:
            name = p.group(2) or p.group(3)
            participants.append({"id": p.group(4) or name, "name": name,
                                 "uml_type": p.group(1).lower(), "line": number})
        m = MESSAGE.match(line)
        if m:
            label = m.group(4).strip()
            qualifier = re.search(r"\(([^)]+)\)\s*$", label)
            messages.append({"sequence": len(messages) + 1, "sender": m.group(1).strip('"'),
                             "receiver": m.group(3).strip('"'), "arrow": m.group(2),
                             "label": label, "name": label[:qualifier.start()].strip() if qualifier else label,
                             "qualifier": qualifier.group(1) if qualifier else None, "line": number})
        elif diagram_type in ("sequence", "mixed") and re.search(r"[-.]+>|<[-.]+", line) and ":" in line:
            diagnostics.append(f"UNPARSED_ARROW_LINE_{number}")
        f = FRAGMENT.match(line)
        if f:
            fragments.append({"kind": f.group(1).lower(), "label": f.group(2), "line": number})
        if re.search(r"<\|[-.]+|[-.]+\|>", line):
            relations.append({"raw": line, "line": number, "semantics": "UNVERIFIED"})
    if FORBIDDEN.search(raw):
        diagnostics.append("UNTRUSTED_DIRECTIVE")
    if not UML_START.search(raw) or not UML_END.search(raw):
        diagnostics.append("MISSING_UML_DELIMITER")
    starts, ends = len(UML_START.findall(raw)), len(UML_END.findall(raw))
    if starts != 1 or ends != 1:
        diagnostics.append("MULTIPLE_OR_UNBALANCED_UML_UNITS")
    status = "SUPPORTED" if diagram_type == "sequence" and not diagnostics else "PARTIAL"
    return {"diagram_type": diagram_type, "classification_status": classification_status,
            "classification_method": "syntax-rules-v1", "participants": participants,
            "messages": messages, "relations": relations, "fragments": fragments,
            "diagnostics": diagnostics, "parse_status": status}


def validate(raw: str, fence_diagnostic: str | None = None) -> dict[str, Any]:
    parsed = parse(raw)
    diagnostics = list(parsed["diagnostics"])
    if fence_diagnostic:
        diagnostics.append(fence_diagnostic)
    if "UNTRUSTED_DIRECTIVE" in diagnostics:
        syntax = "UNSUPPORTED"
    elif any(d in diagnostics for d in ("MISSING_UML_DELIMITER", "MULTIPLE_OR_UNBALANCED_UML_UNITS", "UNCLOSED_FENCE")):
        syntax = "INVALID"
    else:
        syntax = "NOT_ASSESSED"  # A renderer is required to assert PlantUML validity.
    return {"syntax_status": syntax, "semantic_status": "NOT_ASSESSED",
            "fidelity_status": "NOT_ASSESSED", "diagnostics": diagnostics,
            "validator": "static-safety-check-v1", "renderer_used": False}


def validate_with_renderer(raw: str, fence_diagnostic: str | None = None) -> dict[str, Any]:
    """Check syntax with the pinned local renderer under PlantUML's sandbox profile."""
    result = validate(raw, fence_diagnostic)
    if result["syntax_status"] in ("INVALID", "UNSUPPORTED"):
        return result
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent",
           "PLANTUML_JAVAOPTS": "-DPLANTUML_SECURITY_PROFILE=SANDBOX",
           "PLANTUML_SECURITY_PROFILE": "SANDBOX"}
    try:
        version = subprocess.run(["plantuml", "--version"], capture_output=True, text=True,
                                 timeout=5, env=env, check=False)
        if f"PlantUML version {PLANTUML_VERSION}" not in version.stdout:
            result["diagnostics"].append("PINNED_RENDERER_UNAVAILABLE")
            return result
        with tempfile.TemporaryDirectory(prefix="mdr-plantuml-") as folder:
            source = Path(folder) / "diagram.puml"
            source.write_text(raw, encoding="utf-8")
            checked = subprocess.run(["plantuml", "--check-syntax", str(source)],
                                     cwd=folder, capture_output=True, text=True,
                                     timeout=10, env=env, check=False)
        result["renderer_used"] = True
        result["validator"] = f"plantuml-{PLANTUML_VERSION}-sandbox"
        result["syntax_status"] = "VALID" if checked.returncode == 0 else "INVALID"
        if checked.returncode != 0:
            result["diagnostics"].append("RENDERER_SYNTAX_ERROR")
    except (OSError, subprocess.TimeoutExpired):
        result["diagnostics"].append("RENDERER_UNAVAILABLE_OR_TIMEOUT")
    return result


def snapshot(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT snapshot_id FROM index_state WHERE singleton=1").fetchone()
    return row[0] if row else "UNINDEXED"


def _cursor_encode(offset: int, snapshot_id: str, filters: dict[str, Any]) -> str:
    return base64.urlsafe_b64encode(json.dumps({"offset": offset, "snapshot": snapshot_id, "filters": filters}, sort_keys=True).encode()).decode().rstrip("=")


def _cursor_decode(value: str, snapshot_id: str, filters: dict[str, Any]) -> int:
    try:
        data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if data["snapshot"] != snapshot_id:
            raise ValueError("STALE_CURSOR")
        if data["filters"] != filters or type(data["offset"]) is not int or data["offset"] < 0:
            raise ValueError("INVALID_CURSOR")
        return data["offset"]
    except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, binascii.Error) as exc:
        raise ValueError("INVALID_CURSOR") from exc


def list_diagrams(conn: sqlite3.Connection, *, document_id: str | None = None,
                  section_id: str | None = None, domain: str | None = None,
                  diagram_type: str | None = None, query: str | None = None,
                  participant: str | None = None, message: str | None = None,
                  cursor: str | None = None, limit: int = 50,
                  snapshot_id: str | None = None, citation_base_url: str | None = None) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    current = snapshot(conn)
    if snapshot_id is not None and snapshot_id != current:
        raise ValueError("STALE_SNAPSHOT")
    filters = {"document_id": document_id, "section_id": section_id, "domain": domain,
               "diagram_type": diagram_type, "query": query, "participant": participant, "message": message}
    offset = _cursor_decode(cursor, current, filters) if cursor else 0
    rows = conn.execute("SELECT d.*, i.status AS identity_status, doc.metadata_json, "
                        "assess.syntax_status AS assessed_syntax_status FROM mdr_diagrams d "
                        "JOIN identity_registry i ON i.logical_id=d.diagram_id "
                        "JOIN mdr_documents doc ON doc.document_id=d.document_id "
                        "LEFT JOIN mdr_diagram_assessments assess ON assess.diagram_id=d.diagram_id "
                        "AND assess.diagram_revision=d.diagram_revision AND assess.validator_version='1.2026.2' "
                        "AND assess.policy_version='SANDBOX-v1' "
                        "ORDER BY d.rel_path, d.line_start, d.diagram_id").fetchall()
    if snapshot(conn) != current:
        raise ValueError("STALE_SNAPSHOT")
    items = [record(row, citation_base_url) for row in rows]
    if document_id:
        items = [i for i in items if i["document_id"] == document_id]
    if section_id:
        items = [i for i in items if i["section_id"] == section_id]
    if domain:
        items = [i for i in items if i["business_domain"] == domain]
    if diagram_type:
        items = [i for i in items if i["diagram_type"] == diagram_type]
    if query:
        items = [i for i in items if query.casefold() in i["raw_plantuml"].casefold()]
    if participant:
        items = [i for i in items if any(participant.casefold() in p["name"].casefold() for p in parse(i["raw_plantuml"])["participants"])]
    if message:
        items = [i for i in items if any(message.casefold() in m["label"].casefold() for m in parse(i["raw_plantuml"])["messages"])]
    total = len(items)
    page = items[offset:offset + limit]
    return {"contract_version": "1.0.0", "snapshot_id": current, "items": page,
            "next_cursor": _cursor_encode(offset + limit, current, filters) if offset + limit < total else None,
            "total": total, "complete": True, "errors": []}


def record(row: sqlite3.Row, citation_base_url: str | None = None) -> dict[str, Any]:
    raw = row["raw_plantuml"]
    parsed = parse(raw)
    assessment = validate(raw, row["diagnostic"])
    if "assessed_syntax_status" in row.keys() and row["assessed_syntax_status"] is not None:
        assessment["syntax_status"] = row["assessed_syntax_status"]
    rel_path = row["rel_path"]
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    locator = f"/diagram/{quote(row['diagram_id'], safe='')}"
    return {"diagram_id": row["diagram_id"], "diagram_revision": row["diagram_revision"],
            "document_id": row["document_id"], "section_id": row["section_id"],
            "observed_section_row_id": row["section_row_id"], "rel_path": rel_path,
            "heading_path": row["heading_path"], "title": row["heading_path"].split(" > ")[-1],
            "block_ordinal": row["block_ordinal"],
            "source_locator": {"line_start": row["line_start"], "line_end": row["line_end"]},
            "citation_url": citation_base_url.rstrip("/") + locator if citation_base_url else locator,
            "raw_plantuml": raw, "plantuml_sha256": row["plantuml_sha256"],
            "publication_release": row["publication_release"], "source_revision": row["source_revision"],
            "release_metadata": metadata,
            "business_domain": metadata.get("business_domain", "UNKNOWN"),
            "domain_assignment_method": metadata.get("domain_assignment_method", "NOT_ASSESSED"),
            "source_asset_id": None, "original_asset_status": "UNAVAILABLE",
            "diagram_type": parsed["diagram_type"], "classification_status": parsed["classification_status"],
            "identity_status": row["identity_status"],
            "classification_method": parsed["classification_method"],
            "syntax_status": assessment["syntax_status"], "semantic_status": assessment["semantic_status"],
            "fidelity_status": assessment["fidelity_status"],
            "participant_count": len(parsed["participants"]) if parsed["parse_status"] == "SUPPORTED" else None,
            "message_count": len(parsed["messages"]) if parsed["parse_status"] == "SUPPORTED" else None,
            "relationship_count": len(parsed["relations"]) if parsed["parse_status"] == "SUPPORTED" else None,
            "provenance": {"source": "MDR Markdown", "extraction_version": EXTRACTION_VERSION,
                           "representation": "derived PlantUML", "curated_variant": False,
                           "original_image_validated": False}}


def get_diagram(conn: sqlite3.Connection, diagram_id: str, revision: str | None = None,
                citation_base_url: str | None = None) -> dict[str, Any]:
    row = conn.execute("SELECT d.*, i.status AS identity_status, doc.metadata_json, "
                       "assess.syntax_status AS assessed_syntax_status FROM mdr_diagrams d "
                       "JOIN identity_registry i ON i.logical_id=d.diagram_id "
                       "JOIN mdr_documents doc ON doc.document_id=d.document_id "
                       "LEFT JOIN mdr_diagram_assessments assess ON assess.diagram_id=d.diagram_id "
                       "AND assess.diagram_revision=d.diagram_revision AND assess.validator_version='1.2026.2' "
                       "AND assess.policy_version='SANDBOX-v1' "
                       "WHERE d.diagram_id=?", (diagram_id,)).fetchone()
    if row is None:
        raise ValueError("DIAGRAM_NOT_FOUND_OR_STALE")
    if revision is not None and revision != row["diagram_revision"]:
        raise ValueError("DIAGRAM_REVISION_UNAVAILABLE")
    return record(row, citation_base_url)


def inventory_summary(conn: sqlite3.Connection, domain: str | None = None,
                      snapshot_id: str | None = None, citation_base_url: str | None = None) -> dict[str, Any]:
    current = snapshot(conn)
    if snapshot_id is not None and snapshot_id != current:
        raise ValueError("STALE_SNAPSHOT")
    documents = [dict(r) for r in conn.execute("SELECT * FROM mdr_documents ORDER BY rel_path")]
    diagrams = [record(r, citation_base_url) for r in conn.execute("SELECT d.*, i.status AS identity_status, doc.metadata_json, "
                                         "assess.syntax_status AS assessed_syntax_status "
                                         "FROM mdr_diagrams d JOIN identity_registry i ON i.logical_id=d.diagram_id "
                                         "JOIN mdr_documents doc ON doc.document_id=d.document_id "
                                         "LEFT JOIN mdr_diagram_assessments assess ON assess.diagram_id=d.diagram_id "
                                         "AND assess.diagram_revision=d.diagram_revision AND assess.validator_version='1.2026.2' "
                                         "AND assess.policy_version='SANDBOX-v1' "
                                         "ORDER BY d.rel_path, d.line_start")]
    if snapshot(conn) != current:
        raise ValueError("STALE_SNAPSHOT")
    if domain:
        diagrams = [d for d in diagrams if d["business_domain"] == domain]
    counts = Counter(d["document_id"] for d in diagrams)
    by_type = Counter(d["diagram_type"] for d in diagrams)
    by_status = Counter(d["syntax_status"] for d in diagrams)
    by_release = Counter(d["publication_release"] or "UNKNOWN" for d in diagrams)
    by_asset = Counter(d["original_asset_status"] for d in diagrams)
    return {"contract_version": "1.0.0", "snapshot_id": current,
            "total_documents": len(documents), "total_diagrams": len(diagrams),
            "documents": [{"document_id": d["document_id"], "rel_path": d["rel_path"],
                           "publication_release": d["publication_release"],
                           "diagram_count": counts[d["document_id"]]} for d in documents],
            "by_type": dict(sorted(by_type.items())), "by_syntax_status": dict(sorted(by_status.items())),
            "by_publication_release": dict(sorted(by_release.items())),
            "by_original_asset_status": dict(sorted(by_asset.items())),
            "by_domain": dict(sorted(Counter(d["business_domain"] for d in diagrams).items())),
            "complete": True, "errors": []}
