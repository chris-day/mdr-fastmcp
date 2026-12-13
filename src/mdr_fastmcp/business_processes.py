"""Conservative source-local Business Process extraction and inventory queries."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from typing import Any
from urllib.parse import quote

from .diagrams import _cursor_decode, _cursor_encode, digest, scan_blocks, snapshot

EXTRACTION_VERSION = "mdr-business-processes-1.1.7"
CLASSIFICATIONS = ("BUSINESS_PROCESS", "PROCESS_GROUP", "BUSINESS_ACTIVITY", "BUSINESS_TRANSACTION",
                   "SCENARIO", "USE_CASE_UNCLASSIFIED", "OTHER", "UNKNOWN")
SCOPES = ("IN_SCOPE", "OUT_OF_SCOPE", "CONTEXT_ONLY", "MIXED", "UNKNOWN")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*$")
USECASE = re.compile(r'^\s*usecase\s+(?:(?:"([^"]+)"|\(([^)]+)\))\s*(?:as\s+([\w.]+))?|([\w.]+)\s+as\s+"([^"]+)")', re.I)
NODE = re.compile(r'^\s*(?:node|component|rectangle)\s+"([^"]+)"|^\s*\[([^]]+)\]', re.I)
ACTIVITY = re.compile(r'^\s*:(.+?);\s*$')
PAREN_NODE = re.compile(r'^\s*\(([^)]+)\)\s*(?:[-.]+>|<[-.]+|--)', re.I)
EDGE = re.compile(r'^\s*("[^"]+"|\([^)]*\)|\[[^]]*\]|[\w.]+)\s+([-.<>|]+)\s*("[^"]+"|\([^)]*\)|\[[^]]*\]|[\w.]+)(?:\s*:\s*(.*))?$')
FIELD = re.compile(r'^\s*(?:[-+*]\s*)?(?:\*\*)?(Definition|Trigger|Pre[- ]?conditions?|Post[- ]?conditions?|Roles?)\s*(?:\*\*)?\s*:\s*(.+?)\s*$', re.I)
TABLE_FIELD = re.compile(r'^\|\s*(Definition|Trigger|Pre[- ]?conditions?|Post[- ]?conditions?|Roles?)\s*\|\s*(.*?)\s*\|', re.I)
PROCESS_HEADING = re.compile(r"(?i)\b(?:business\s*process|process(?:es)?)\b")
GENERIC = re.compile(r"(?i)^(?:business\s*process(?:es)?(?: description| diagram)?|description of business\s*activities|business\s*transactions?|scope|introduction|references|terms and definitions|glossary)$")
STEREOTYPE = re.compile(r"(?i)(?:<<\s*Business\s*Process\s*>>|«\s*Business\s*Process\s*»)")


def clean_label(value: str) -> str:
    value = STEREOTYPE.sub("", value)
    value = value.replace("\\n", " ").replace("\n", " ").strip("*`_ <>:.;")
    return re.sub(r"\s+", " ", value).strip()


def normalised_key(value: str, *, ssi: bool = False) -> str:
    value = clean_label(value).casefold()
    value = re.sub(r"\bprocess\b$", "", value).strip()
    if ssi:
        value = re.sub(r"\bssi\b$", "", value).strip()
    return re.sub(r"[^\w]+", " ", value).strip()


def _field_name(value: str) -> str:
    key = re.sub(r"[^a-z]", "", value.casefold())
    return {"definition": "definition", "trigger": "trigger", "precondition": "preconditions",
            "preconditions": "preconditions", "postcondition": "postconditions",
            "postconditions": "postconditions", "role": "roles", "roles": "roles"}[key]


def _line_index(text: str) -> list[tuple[int, int, str]]:
    result = []
    offset = 0
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        result.append((number, offset, line.rstrip("\r\n")))
        offset += len(line)
    return result


def extract_document(text: str, rel_path: str, document_id: str,
                     section_ranges: list[tuple[int, int, int, str, str]],
                     diagram_rows: list[dict[str, Any]]) -> tuple[list[dict], list[dict], str]:
    """Return process occurrences, relationship candidates and assessment status."""
    lines = _line_index(text)
    if not lines:
        return [], [], "NO_PROCESSES_FOUND_AFTER_ASSESSMENT"
    is_ssi = bool(re.search(r"(?i)(?:^|[_-])SSI(?:[_-]|$)", rel_path))
    line_to_section = {}
    for number, offset, _ in lines:
        match = next((r for r in section_ranges if r[0] <= offset < r[1]), None)
        if match:
            line_to_section[number] = match[3]
    diagram_by_line = {d["line_start"]: d for d in diagram_rows}
    blocks = scan_blocks(text)
    block_ranges = [(b["line_start"], b["line_end"]) for b in blocks]

    def in_diagram(number: int) -> bool:
        return any(a <= number <= b for a, b in block_ranges)

    records: dict[tuple[str, str], dict] = {}
    edge_candidates: list[dict] = []
    linked_heading_candidates: list[tuple[str, str, int, str]] = []
    overview_bullets: list[tuple[str, int, str]] = []
    phases: list[tuple[int, str]] = []
    phase = "OTHER"
    context = "BusinessProcess Description"
    heading_path = ""
    out_scope_labels: set[str] = set()
    last_field_line = 0
    current_field_record: dict | None = None
    for _, _, line in lines:
        if re.search(r"(?i)\|\s*out of scope\s*\|", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) > 1:
                out_scope_labels.update(normalised_key(x) for x in re.split(r"\s{2,}|,\s*", cells[1]) if x.strip())

    def evidence(number: int, method: str, raw: str, diagram_id: str | None = None) -> dict:
        return {"document_id": document_id, "section_id": line_to_section.get(number),
                "diagram_id": diagram_id, "method": method, "assertion_status": "SOURCE_DOCUMENTED",
                "source_language": "en", "raw": raw,
                "locator": {"line_start": number, "line_end": number}}

    def add(label: str, number: int, method: str, classification: str,
            status: str, scope: str = "UNKNOWN", diagram_id: str | None = None,
            group: str = "BusinessProcess Description") -> dict | None:
        raw = label.strip()
        unnumbered = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", raw)
        name = clean_label(re.sub(r"(?i)^business\s*process\s*[–-]\s*", "", unnumbered))
        if not name or GENERIC.fullmatch(name) or len(name) > 130:
            return None
        key_name = normalised_key(name, ssi=is_ssi)
        if not key_name or key_name in {"business", "process", "business process"}:
            return None
        if any(key_name == x or key_name.startswith(x + " ") or x.startswith(key_name + " ")
               for x in out_scope_labels if x):
            scope = "OUT_OF_SCOPE"
        key = (group, key_name)
        rec = records.get(key)
        if rec is None:
            rec = {"source_name": raw, "name": name, "normalised_name": key_name,
                   "context": group, "classification": classification,
                   "classification_status": status, "scope_status": scope,
                   "definition": None, "trigger": None, "preconditions": [],
                   "postconditions": [], "roles": [], "field_assertions": [], "evidence": [],
                   "activities": [], "transactions": [], "diagnostics": []}
            records[key] = rec
        elif rec["classification"] != classification and rec["classification_status"] == "DOCUMENTED":
            rec["classification_status"] = "AMBIGUOUS"
            rec["diagnostics"].append("CONFLICTING_CLASSIFICATION_EVIDENCE")
        elif status == "AMBIGUOUS":
            rec["classification_status"] = "AMBIGUOUS"
            rec["diagnostics"].append("GROUP_OR_PROCESS_AMBIGUITY")
        elif status == "DOCUMENTED" and rec["classification_status"] != "DOCUMENTED":
            rec["classification"] = classification
            rec["classification_status"] = status
        if scope == "OUT_OF_SCOPE":
            rec["scope_status"] = scope if rec["scope_status"] in ("UNKNOWN", "OUT_OF_SCOPE") else "MIXED"
        elif scope == "IN_SCOPE" and rec["scope_status"] == "UNKNOWN":
            rec["scope_status"] = scope
        ev = evidence(number, method, raw, diagram_id)
        if ev not in rec["evidence"]:
            rec["evidence"].append(ev)
        return rec

    def current_group() -> str:
        return context if context.startswith("BusinessProcess Diagram:") else "BusinessProcess Description"

    for index, (number, offset, line) in enumerate(lines):
        match = HEADING.match(line)
        if match:
            level = len(match[1])
            raw_heading = match[2].strip()
            heading = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", clean_label(raw_heading).replace("*", ""))
            phases = [(l, h) for l, h in phases if l < level] + [(level, heading)]
            heading_path = " > ".join(h for _, h in phases)
            major = next((h for _, h in phases if re.search(r"(?i)business\s*process(?:es)?(?:\s*description|\s*/\s*use cases)", h)), None)
            if re.search(r"(?i)^description of business\s*activities", heading):
                phase = "ACTIVITY"
            elif re.search(r"(?i)^business\s*transactions?", heading):
                phase = "TRANSACTION"
            elif re.search(r"(?i)^business\s*process(?:es)?(?:\s*description|\s*/\s*use cases)", heading):
                phase = "PROCESS"
                context = "BusinessProcess Description"
            elif level == 1 and not major:
                phase = "OTHER"
            if phase == "PROCESS":
                if re.search(r"(?i)business\s*process\s*diagram\s*:", heading):
                    context = heading
                elif PROCESS_HEADING.search(heading) and not GENERIC.fullmatch(heading) and not heading.lower().endswith("activity diagram") and not re.search(r"(?i)^(?:business\s*process(?:\s+process)?\s+flows?|examples?\b)", heading):
                    named = re.sub(r"(?i)^business\s*process\s*[–-]\s*", "", heading)
                    grouping = named.casefold().endswith("services") or named.casefold() == "device management"
                    rec = add(named if grouping else raw_heading, number, "explicit_process_heading",
                        "PROCESS_GROUP" if grouping else "BUSINESS_PROCESS",
                        "AMBIGUOUS" if grouping else "DOCUMENTED",
                        "CONTEXT_ONLY" if grouping else "IN_SCOPE", group=current_group())
                    if rec and grouping:
                        rec["evidence"][-1]["raw"] = raw_heading
                elif level >= 2 and major and "/ use cases" in major.casefold() and not re.search(r"(?i)diagram|scenario|example|scope|overview", heading):
                    is_group = heading.casefold().endswith("services") or heading.casefold() == "device management"
                    add(raw_heading, number, "process_section_heading",
                        "PROCESS_GROUP" if is_group else "BUSINESS_PROCESS",
                        "CANDIDATE" if is_group else "DOCUMENTED",
                        "CONTEXT_ONLY" if is_group else "IN_SCOPE", group=current_group())
            elif phase == "ACTIVITY" and re.search(r"(?i)^business\s*process\s*[–-]", heading):
                label = re.sub(r"(?i)^business\s*process\s*[–-]\s*", "", heading)
                grouping = label.casefold().endswith("services") or label.casefold() == "device management"
                add(label, number, "explicit_process_heading",
                    "PROCESS_GROUP" if grouping else "BUSINESS_PROCESS",
                    "AMBIGUOUS" if grouping else "DOCUMENTED",
                    "CONTEXT_ONLY" if grouping else "IN_SCOPE", group="BusinessProcess Description")
            elif phase in ("ACTIVITY", "TRANSACTION") and level >= 2 and not GENERIC.fullmatch(heading):
                linked_heading_candidates.append((phase, raw_heading, number, heading_path))
            continue
        if phase != "PROCESS":
            continue
        if in_diagram(number):
            continue
        # Scope claims are retained as documentary evidence, not inferred from diagram position.
        if line.strip().startswith("*") and re.search(r"(?i)(Financial|Administrative|System) Services|Device Management", line) and "allowing" in line:
            label = line.strip().lstrip("* ").split(",", 1)[0]
            add(label, number, "process_group_bullet", "PROCESS_GROUP", "CANDIDATE", "CONTEXT_ONLY")
        if line.startswith("* ") and any("executed in the following order" in l[2]
                                              for l in lines[max(0, index - 7):index]):
            overview_bullets.append((line[2:].strip(), number, line))
        bullet = re.match(r"^\s*\*\s*([\w][\w /&-]+?\s+Process)\s*[–-]\s*(.+)$", line, re.I)
        if bullet:
            rec = add(bullet[1], number, "named_process_bullet", "BUSINESS_PROCESS", "DOCUMENTED",
                      "OUT_OF_SCOPE" if re.search(r"(?i)out of scope", bullet[2]) else "IN_SCOPE")
            if rec:
                rec["definition"] = bullet[2]
                rec["field_assertions"].append({"field": "definition", "raw": bullet[2],
                    "value": clean_label(bullet[2]), "status": "SOURCE_DOCUMENTED",
                    "evidence": evidence(number, "named_process_bullet", line)})
        if re.fullmatch(r"\s*<?\s*[\w][\w /&(),-]{1,90}\s*>?:?\s*", line) and not line.strip().startswith(("|", "*")):
            nearby = "\n".join(lines[j][2] for j in range(index + 1, min(index + 26, len(lines))))
            if re.search(r"(?i)(?:\*\s*Definition\s*:|\|\s*Definition\s*\|)", nearby):
                scope = "OUT_OF_SCOPE" if re.search(r"(?i)out of scope", nearby[:400]) else "IN_SCOPE"
                add(line.strip(), number, "named_definition", "BUSINESS_PROCESS", "DOCUMENTED", scope)
        # Labelled definition/condition fields attach only to the nearest named process block.
        field_match = FIELD.match(line) or TABLE_FIELD.match(line)
        if field_match:
            field = _field_name(field_match[1])
            if field == "definition":
                prior = [r for r in records.values() if last_field_line < r.get("_definition_start", -1) <= number
                         and r.get("_definition_start", -1) >= number - 30]
                current_field_record = min(prior, key=lambda r: r["_definition_start"]) if prior else None
            elif current_field_record is None:
                prior = [r for r in records.values() if r.get("_definition_start", -1) <= number
                         and r.get("_definition_start", -1) >= number - 30]
                current_field_record = max(prior, key=lambda r: r["_definition_start"]) if prior else None
            if current_field_record is not None:
                rec = current_field_record
                raw_value = field_match[2].strip().strip("|").strip()
                assertion = {"field": field, "raw": raw_value, "value": clean_label(raw_value),
                             "status": "EMPTY_DOCUMENTED" if raw_value.casefold().rstrip(".") in ("", "none", "n/a") else "SOURCE_DOCUMENTED",
                             "evidence": evidence(number, "labelled_field", line)}
                rec["field_assertions"].append(assertion)
                if field in ("definition", "trigger") and rec[field] is None:
                    rec[field] = raw_value
                elif field in ("preconditions", "postconditions", "roles"):
                    rec[field].append(raw_value)
                if field == "definition" and re.search(r"(?i)out of scope", raw_value):
                    rec["scope_status"] = "OUT_OF_SCOPE"
            last_field_line = number
        if records:
            # A named plain-text block immediately preceding its first field defines the field scope.
            next_lines = "\n".join(lines[j][2] for j in range(index + 1, min(index + 26, len(lines))))
            if re.search(r"(?i)(?:\*\s*Definition\s*:|\|\s*Definition\s*\|)", next_lines):
                name = clean_label(line)
                key = ("BusinessProcess Description", normalised_key(name, ssi=is_ssi))
                if key in records:
                    records[key]["_definition_start"] = number

    # Diagrams are parsed separately so their aliases, source lines and raw arrows remain intact.
    for block in blocks:
        start = block["line_start"]
        before = [l for l in lines if l[0] < start]
        nearest_heading = next((l[2] for l in reversed(before) if HEADING.match(l[2])), "").replace("*", "")
        if not re.search(r"(?i)business\s*process", nearest_heading) and not any(
            re.search(r"(?i)business\s*process(?:es)?(?:\s*description|\s*/\s*use cases)", l[2].replace("*", "")) for l in before[-35:]):
            continue
        if re.search(r"(?i)business\s*transactions?|description of business\s*activities", nearest_heading):
            continue
        diagram_row = next((d for d in diagram_rows if d["line_start"] == start), None)
        diagram_id = diagram_row["diagram_id"] if diagram_row else None
        group = clean_label(nearest_heading) if "Diagram:" in nearest_heading else "BusinessProcess Description"
        context_excerpt = "\n".join(l[2] for l in before[-12:])
        overview_documented = bool(re.search(r"(?i)(?:represents|pictures|presents)\s+the\s+(?:high.level\s+)?business\s*process", context_excerpt))
        alias: dict[str, tuple[str, str]] = {}
        for relative, line in enumerate(block["raw"].splitlines(), 0):
            source_line = start + relative
            m = USECASE.match(line)
            if m:
                label = m[1] or m[2] or m[5]
                documented = bool(STEREOTYPE.search(label))
                cleaned = clean_label(label)
                is_group = cleaned.casefold().endswith("management") and not documented
                rec = add(label, source_line, "stereotyped_usecase" if documented else "overview_usecase",
                          "PROCESS_GROUP" if is_group else ("BUSINESS_PROCESS" if documented or overview_documented else "USE_CASE_UNCLASSIFIED"),
                          "DOCUMENTED" if documented or (overview_documented and not is_group) else "CANDIDATE", "IN_SCOPE" if documented or (overview_documented and not is_group) else "UNKNOWN",
                          diagram_id, group)
                if rec:
                    alias[m[3] or m[4] or cleaned] = (rec["context"], rec["normalised_name"])
                continue
            m = NODE.match(line)
            node_labels = ([m[1]] if m and m[1] else []) + re.findall(r"\[([^]]+)\]", line)
            if node_labels:
                for label in node_labels:
                    if label and re.search(r"(?i)(management|process|services|capture|matching|confirmation|allocation|execution)", label):
                        cleaned = clean_label(label)
                        is_group = cleaned.casefold().startswith("cash management") or cleaned.casefold().endswith("services")
                        rec = add(label, source_line, "overview_node",
                                  "PROCESS_GROUP" if is_group else "BUSINESS_PROCESS",
                                  "DOCUMENTED" if overview_documented and not is_group else "CANDIDATE",
                                  "CONTEXT_ONLY" if is_group else ("IN_SCOPE" if overview_documented else "UNKNOWN"), diagram_id, group)
                        if rec:
                            alias[cleaned] = (rec["context"], rec["normalised_name"])
                continue
            m = ACTIVITY.match(line)
            if m:
                label = clean_label(m[1])
                if overview_documented or re.search(r"(?i)(?:\bprocess$|^generate\b)", label):
                    classification = "BUSINESS_ACTIVITY" if re.search(r"(?i)^generate\b", label) else "BUSINESS_PROCESS"
                    rec = add(label, source_line, "process_diagram_activity", classification, "CANDIDATE",
                              "UNKNOWN", diagram_id, group)
                    if rec:
                        alias[label] = (rec["context"], rec["normalised_name"])
                continue
            m = PAREN_NODE.match(line)
            if m:
                label = clean_label(m[1])
                if label:
                    is_group = bool(re.search(r"(?i)standing settlement instruction", label))
                    rec = add(label, source_line, "overview_usecase",
                              "PROCESS_GROUP" if is_group else "BUSINESS_PROCESS", "CANDIDATE",
                              "CONTEXT_ONLY" if is_group else "UNKNOWN", diagram_id, group)
                    if rec:
                        alias[label] = (rec["context"], rec["normalised_name"])
        for relative, line in enumerate(block["raw"].splitlines(), 0):
            m = EDGE.match(line)
            if not m:
                continue
            left, arrow, right, label = m.groups()
            source = alias.get(clean_label(left.strip('"()[]')))
            target = alias.get(clean_label(right.strip('"()[]')))
            if source is None or target is None:
                continue
            stereotype = re.search(r"<<\s*(include|extend)\s*>>", label or "", re.I)
            predicate = stereotype[1].upper() if stereotype else ("ASSOCIATED_WITH" if ">" not in arrow and "<" not in arrow else "SOURCE_DIAGRAM_RELATION")
            edge_candidates.append({"source_key": source, "target_key": target,
                                    "raw_arrow": arrow, "raw_label": label, "raw_stereotype": stereotype.group(0) if stereotype else None,
                                    "predicate": predicate, "assertion_status": "SOURCE_DOCUMENTED" if stereotype else "UNINTERPRETED",
                                    "evidence": evidence(start + relative, "diagram_relation", line, diagram_id)})

    for label, number, raw in overview_bullets:
        key = normalised_key(label, ssi=is_ssi)
        for rec in records.values():
            if rec["normalised_name"] == key:
                rec["evidence"].append(evidence(number, "overview_order_list", raw))

    for phase, raw_heading, number, path in linked_heading_candidates:
        key = normalised_key(raw_heading, ssi=is_ssi)
        for rec in records.values():
            if key == rec["normalised_name"] or key.startswith(rec["normalised_name"] + " "):
                field = "activities" if phase == "ACTIVITY" else "transactions"
                kind = "BUSINESS_ACTIVITY" if phase == "ACTIVITY" else (
                    "SCENARIO" if "scenario" in path.casefold() else "BUSINESS_TRANSACTION")
                rec[field].append({"source_name": raw_heading, "classification": kind,
                                   "evidence": evidence(number, f"{phase.lower()}_heading", raw_heading)})

    output = []
    for rec in records.values():
        if not rec["field_assertions"] and all(e["method"] == "named_definition" for e in rec["evidence"]):
            continue
        rec.pop("_definition_start", None)
        for field in ("definition", "trigger", "preconditions", "postconditions", "roles"):
            assertions = [a for a in rec["field_assertions"] if a["field"] == field]
            rec.setdefault("field_status", {})[field] = (
                "NOT_DOCUMENTED_IN_EXAMINED_EVIDENCE" if not assertions else
                "EMPTY_DOCUMENTED" if all(a["status"] == "EMPTY_DOCUMENTED" for a in assertions) else "SOURCE_DOCUMENTED")
        rec["source_revision"] = None
        rec["extraction_version"] = EXTRACTION_VERSION
        rec["document_id"] = document_id
        rec["rel_path"] = rel_path
        rec["section_id"] = rec["evidence"][0]["section_id"]
        rec["process_revision"] = digest(json.dumps({"name": rec["normalised_name"],
            "classification": rec["classification"], "scope": rec["scope_status"],
            "fields": [(a["field"], clean_label(a["raw"])) for a in rec["field_assertions"]]}, sort_keys=True))
        output.append(rec)
    return output, edge_candidates, "ASSESSED" if output else "NO_PROCESSES_FOUND_AFTER_ASSESSMENT"


def _record(row: sqlite3.Row) -> dict:
    return json.loads(row["record_json"])


def decorate(record: dict, citation_base_url: str | None) -> dict:
    """Attach trusted configured public evidence URLs at read time."""
    if citation_base_url is None:
        return record
    result = dict(record)
    url = citation_base_url.rstrip("/") + "/process/" + quote(record["business_process_id"], safe="")
    result["citation_url"] = url
    result["evidence"] = [{**e, "citation_url": url} for e in record["evidence"]]
    result["field_assertions"] = [{**a, "evidence": {**a["evidence"], "citation_url": url}}
                                  for a in record["field_assertions"]]
    for field in ("activities", "transactions"):
        result[field] = [{**a, "evidence": {**a["evidence"], "citation_url": url}}
                         for a in record[field]]
    return result


def get_process(conn: sqlite3.Connection, business_process_id: str, revision: str | None = None,
                citation_base_url: str | None = None) -> dict:
    row = conn.execute("SELECT * FROM mdr_processes WHERE business_process_id=?", (business_process_id,)).fetchone()
    if row is None:
        raise ValueError("BUSINESS_PROCESS_NOT_FOUND_OR_STALE")
    if revision is not None and revision != row["process_revision"]:
        raise ValueError("BUSINESS_PROCESS_REVISION_UNAVAILABLE")
    result = decorate(_record(row), citation_base_url)
    result["snapshot_id"] = snapshot(conn)
    return result


def list_processes(conn: sqlite3.Connection, *, document_id: str | None = None,
                   domain: str | None = None, classification: str | None = None,
                   scope: str | None = None, query: str | None = None,
                   cursor: str | None = None, limit: int = 50,
                   snapshot_id: str | None = None, citation_base_url: str | None = None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    if classification is not None and classification not in CLASSIFICATIONS:
        raise ValueError("INVALID_CLASSIFICATION")
    if scope is not None and scope not in SCOPES:
        raise ValueError("INVALID_SCOPE")
    current = snapshot(conn)
    if snapshot_id is not None and snapshot_id != current:
        raise ValueError("STALE_SNAPSHOT")
    filters = {"document_id": document_id, "domain": domain, "classification": classification,
               "scope": scope, "query": query}
    offset = _cursor_decode(cursor, current, filters) if cursor else 0
    rows = conn.execute("SELECT record_json FROM mdr_processes ORDER BY rel_path, name, business_process_id").fetchall()
    if snapshot(conn) != current:
        raise ValueError("STALE_SNAPSHOT")
    items = [decorate(_record(row), citation_base_url) for row in rows]
    for item in items:
        item["snapshot_id"] = current
    if document_id:
        items = [r for r in items if r["document_id"] == document_id]
    if domain:
        items = [r for r in items if r["business_domain"] == domain]
    if classification:
        items = [r for r in items if r["classification"] == classification]
    if scope:
        items = [r for r in items if r["scope_status"] == scope]
    if query:
        q = query.casefold()
        items = [r for r in items if q in r["source_name"].casefold() or q in r["name"].casefold()
                 or q in r["normalised_name"]
                 or any(q in a["raw"].casefold() for a in r["field_assertions"])]
    total = len(items)
    return {"contract_version": "1.1.0", "snapshot_id": current, "items": items[offset:offset + limit],
            "total": total, "next_cursor": _cursor_encode(offset + limit, current, filters) if offset + limit < total else None,
            "complete": True, "errors": []}


def summary(conn: sqlite3.Connection, snapshot_id: str | None = None) -> dict:
    current = snapshot(conn)
    if snapshot_id is not None and snapshot_id != current:
        raise ValueError("STALE_SNAPSHOT")
    documents = [dict(r) for r in conn.execute("SELECT * FROM mdr_process_documents ORDER BY rel_path")]
    rows = [json.loads(r[0]) for r in conn.execute("SELECT record_json FROM mdr_processes")]
    if snapshot(conn) != current:
        raise ValueError("STALE_SNAPSHOT")
    by_doc = Counter(r["document_id"] for r in rows)
    return {"contract_version": "1.1.0", "snapshot_id": current, "total_documents": len(documents),
            "total_process_occurrences": len(rows), "documented": sum(r["classification_status"] == "DOCUMENTED" for r in rows),
            "candidate": sum(r["classification_status"] == "CANDIDATE" for r in rows),
            "ambiguous": sum(r["classification_status"] == "AMBIGUOUS" for r in rows),
            "by_classification": dict(sorted(Counter(r["classification"] for r in rows).items())),
            "by_scope": dict(sorted(Counter(r["scope_status"] for r in rows).items())),
            "by_domain": dict(sorted(Counter(r["business_domain"] for r in rows).items())),
            "by_assessment_status": dict(sorted(Counter(d["assessment_status"] for d in documents).items())),
            "missing_fields": {f: sum(r["field_status"][f] == "NOT_DOCUMENTED_IN_EXAMINED_EVIDENCE" for r in rows)
                               for f in ("definition", "trigger", "preconditions", "postconditions", "roles")},
            "documents": [{"document_id": d["document_id"], "rel_path": d["rel_path"],
                           "assessment_status": d["assessment_status"], "process_count": by_doc[d["document_id"]],
                           "diagnostic": d["diagnostic"]} for d in documents],
            "complete": all(d["assessment_status"] in ("ASSESSED", "NO_PROCESSES_FOUND_AFTER_ASSESSMENT") for d in documents),
            "errors": [d["diagnostic"] for d in documents if d["diagnostic"]]}


def hierarchy(conn: sqlite3.Connection, business_process_id: str, direction: str = "both",
              depth: int = 2, limit: int = 100, citation_base_url: str | None = None) -> dict:
    if direction not in ("both", "in", "out"):
        raise ValueError("INVALID_DIRECTION")
    if not 0 <= depth <= 10 or not 1 <= limit <= 500:
        raise ValueError("INVALID_RANGE")
    root = get_process(conn, business_process_id, citation_base_url=citation_base_url)
    all_edges = [json.loads(r[0]) for r in conn.execute("SELECT edge_json FROM mdr_process_edges WHERE rel_path=?", (root["rel_path"],))]
    nodes = {business_process_id: root}
    edges = []
    seen_edge_ids = set()
    frontier = {business_process_id}
    truncated = False
    for _ in range(depth):
        next_frontier = set()
        for edge in all_edges:
            if edge["edge_id"] in seen_edge_ids:
                continue
            if (direction in ("both", "out") and edge["source_id"] in frontier) or (
                    direction in ("both", "in") and edge["target_id"] in frontier):
                if len(edges) >= limit:
                    truncated = True
                    break
                if citation_base_url:
                    edge = {**edge, "evidence": {**edge["evidence"], "citation_url":
                        citation_base_url.rstrip("/") + "/process/" + quote(edge["source_id"], safe="")}}
                edges.append(edge)
                seen_edge_ids.add(edge["edge_id"])
                for node_id in (edge["source_id"], edge["target_id"]):
                    if node_id not in nodes:
                        nodes[node_id] = get_process(conn, node_id, citation_base_url=citation_base_url)
                        next_frontier.add(node_id)
        frontier = next_frontier
        if not frontier or truncated:
            break
    return {"business_process_id": business_process_id, "snapshot_id": snapshot(conn),
            "nodes": list(nodes.values()), "edges": edges, "complete": not truncated,
            "truncated": truncated, "errors": []}


def linked_items(conn: sqlite3.Connection, business_process_id: str, field: str,
                 cursor: str | None = None, limit: int = 50,
                 citation_base_url: str | None = None) -> dict:
    if field not in ("activities", "transactions"):
        raise ValueError("INVALID_RELATION_TYPE")
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    rec = get_process(conn, business_process_id, citation_base_url=citation_base_url)
    current = snapshot(conn)
    filters = {"business_process_id": business_process_id, "field": field}
    offset = _cursor_decode(cursor, current, filters) if cursor else 0
    items = rec[field]
    return {"business_process_id": business_process_id, "snapshot_id": current,
            "items": items[offset:offset + limit], "total": len(items),
            "next_cursor": _cursor_encode(offset + limit, current, filters) if offset + limit < len(items) else None,
            "complete": True, "errors": []}
