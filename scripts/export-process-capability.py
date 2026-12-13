#!/usr/bin/env python3
"""Export the complete, snapshot-checked MDR process and diagram handoff."""

from __future__ import annotations

import argparse
import asyncio
import csv
import hashlib
import json
import shutil
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote

from fastmcp import Client

from mdr_fastmcp import business_processes as processes, diagrams
from mdr_fastmcp.config import load_config
from mdr_fastmcp.db import open_db
from mdr_fastmcp.server import build_mcp


async def export_contract(cfg, folder: Path) -> None:
    async with Client(build_mcp(cfg)) as client:
        tools = await client.list_tools()
    data = {"contract_version": "1.1.0", "software_version": "1.1.0", "native_server": "mdr-fastmcp",
            "compatible_with": "1.0.0 read methods; publication metadata and citation URLs are additive corrections",
            "tools": [{"name": t.name, "description": t.description,
                       "input_schema": t.input_schema,
                       "output_schema": getattr(t, "output_schema", None)} for t in tools]}
    (folder / "mcp-interface-v1.1.0.json").write_text(json.dumps(data, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--db", help="Use an isolated index database")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    cfg = load_config(args.config)
    if args.db:
        cfg = replace(cfg, mdr=replace(cfg.mdr, db_path=Path(args.db)))
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    with closing(open_db(cfg.mdr.db_path)) as conn:
        process_summary = processes.summary(conn)
        diagram_summary = diagrams.inventory_summary(conn, citation_base_url=cfg.server.citation_base_url)
        process_page = processes.list_processes(conn, limit=200, citation_base_url=cfg.server.citation_base_url)
        records = list(process_page["items"])
        while process_page["next_cursor"]:
            process_page = processes.list_processes(conn, limit=200, cursor=process_page["next_cursor"],
                                                   snapshot_id=process_summary["snapshot_id"],
                                                   citation_base_url=cfg.server.citation_base_url)
            records.extend(process_page["items"])
        diagram_page = diagrams.list_diagrams(conn, limit=200, citation_base_url=cfg.server.citation_base_url)
        diagram_records = list(diagram_page["items"])
        while diagram_page["next_cursor"]:
            diagram_page = diagrams.list_diagrams(conn, limit=200, cursor=diagram_page["next_cursor"],
                                                 snapshot_id=process_summary["snapshot_id"],
                                                 citation_base_url=cfg.server.citation_base_url)
            diagram_records.extend(diagram_page["items"])
        edges = [json.loads(r[0]) for r in conn.execute("SELECT edge_json FROM mdr_process_edges ORDER BY rel_path,edge_id")]
        for edge in edges:
            edge["evidence"]["citation_url"] = cfg.server.citation_base_url.rstrip("/") + "/process/" + quote(edge["source_id"], safe="")
        documents = [dict(r) for r in conn.execute("SELECT * FROM mdr_documents ORDER BY rel_path")]
        extraction_version = conn.execute("SELECT extraction_version FROM index_state WHERE singleton=1").fetchone()[0]
    if process_summary["snapshot_id"] != diagram_summary["snapshot_id"]:
        raise RuntimeError("Process and diagram snapshots disagree")
    if len(records) != process_summary["total_process_occurrences"] or len({r["business_process_id"] for r in records}) != len(records):
        raise RuntimeError("Process inventory pagination did not reconcile")
    if len(diagram_records) != diagram_summary["total_diagrams"] or len({r["diagram_id"] for r in diagram_records}) != len(diagram_records):
        raise RuntimeError("Diagram inventory pagination did not reconcile")
    source = {}
    for path in sorted(cfg.mdr.mdr_dir.rglob("*.md")):
        target = path.resolve()
        if target.is_file() and any(target.is_relative_to(root.resolve()) for root in cfg.mdr.allowed_roots):
            source[path.relative_to(cfg.mdr.mdr_dir).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    indexed = {d["rel_path"]: d["content_sha256"] for d in documents}
    if source != indexed:
        raise RuntimeError("Source manifest differs from indexed snapshot")
    computed = diagrams.digest("\n".join(f"{key}:{value}" for key, value in sorted(source.items()))
                               + "\n" + extraction_version.replace(";", "\n"))
    if computed != process_summary["snapshot_id"]:
        raise RuntimeError("Snapshot digest differs from source manifest")
    manifest = {"snapshot_id": computed, "extraction_version": extraction_version,
                "documents": [{"document_id": d["document_id"], "rel_path": d["rel_path"],
                               "sha256": d["content_sha256"],
                               "release_metadata": json.loads(d["metadata_json"]) if d["metadata_json"] else None}
                              for d in documents], "complete": True}
    (folder / "source-manifest-v1.1.0.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (folder / "business-process-inventory-v1.1.0.json").write_text(
        json.dumps({"snapshot_id": computed, "items": records, "edges": edges, "complete": True},
                   ensure_ascii=False, indent=2) + "\n")
    (folder / "business-process-summary-v1.1.0.json").write_text(json.dumps(process_summary, indent=2) + "\n")
    (folder / "diagram-inventory-v1.1.0.json").write_text(
        json.dumps({"snapshot_id": computed, "items": diagram_records, "complete": True},
                   ensure_ascii=False, indent=2) + "\n")
    (folder / "diagram-summary-v1.1.0.json").write_text(json.dumps(diagram_summary, indent=2) + "\n")
    with (folder / "business-process-inventory-v1.1.0.csv").open("w", newline="") as handle:
        fields = ["business_process_id", "process_revision", "document_id", "section_id", "rel_path",
                  "source_name", "name", "classification", "classification_status", "scope_status",
                  "definition", "trigger", "business_domain", "citation_url"]
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: record.get(key) for key in fields} for record in records)
    lines = ["# MDR Business Process inventory v1.1.0", "", f"Snapshot: `{computed}`", "",
             f"Documents: {len(documents)}; process occurrences: {len(records)}; edges: {len(edges)}", "",
             "| Document | Assessment | Processes |", "|---|---|---:|"]
    lines += [f"| {d['rel_path']} | {d['assessment_status']} | {d['process_count']} |"
              for d in process_summary["documents"]]
    (folder / "business-process-inventory-v1.1.0.md").write_text("\n".join(lines) + "\n")
    previous = Path(__file__).resolve().parents[1] / "artifacts/mdr-capability-v1.0.0/mdr-plantuml-inventory-summary-v1.0.0.json"
    old_values = {}
    if previous.exists():
        old_values = {d["rel_path"]: d["publication_release"] for d in json.loads(previous.read_text())["documents"]}
    changes = [{"rel_path": d["rel_path"], "previous_value": old_values.get(d["rel_path"]),
                "current": json.loads(d["metadata_json"]) if d["metadata_json"] else None}
               for d in documents if d["rel_path"] in old_values and
               old_values[d["rel_path"]] != (json.loads(d["metadata_json"])["value"] if d["metadata_json"] else None)]
    (folder / "release-metadata-migration-v1.1.0.json").write_text(
        json.dumps({"snapshot_id": computed, "changes": changes}, indent=2) + "\n")
    root = Path(__file__).resolve().parents[1]
    for name in ("mdr-capability-v1.1.0.schema.json", "mdr-capability-v1.0.0.schema.json",
                 "proxy-compatibility-v1.1.0.json"):
        shutil.copyfile(root / "contracts" / name, folder / name)
    asyncio.run(export_contract(cfg, folder))
    print(json.dumps({"snapshot_id": computed, "documents": len(documents),
                      "process_occurrences": len(records), "relationships": len(edges),
                      "diagrams": len(diagram_records)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
