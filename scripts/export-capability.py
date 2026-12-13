#!/usr/bin/env python3
"""Export a consistency-checked MDR inventory and native MCP contract."""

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

from fastmcp import Client
from mdr_fastmcp.config import load_config
from mdr_fastmcp.db import open_db
from mdr_fastmcp.diagrams import digest, inventory_summary, list_diagrams
from mdr_fastmcp.server import build_mcp


async def export_contract(cfg, folder: Path) -> None:
    async with Client(build_mcp(cfg)) as client:
        tools = await client.list_tools()
    data = {"contract_version": "1.0.0", "native_server": "mdr-fastmcp",
            "tools": [{"name": t.name, "description": t.description,
                       "input_schema": t.input_schema,
                       "output_schema": getattr(t, "output_schema", None)} for t in tools]}
    (folder / "mcp-interface-v1.0.0.json").write_text(json.dumps(data, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--db", help="Override configured index path (for an isolated snapshot)")
    args = parser.parse_args()
    cfg = load_config(args.config)
    if args.db:
        cfg = replace(cfg, mdr=replace(cfg.mdr, db_path=Path(args.db)))
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    with closing(open_db(cfg.mdr.db_path)) as conn:
        summary = inventory_summary(conn)
        extraction_version = conn.execute("SELECT extraction_version FROM index_state WHERE singleton=1").fetchone()[0]
        page = list_diagrams(conn, limit=200)
        items = list(page["items"])
        while page["next_cursor"]:
            page = list_diagrams(conn, limit=200, cursor=page["next_cursor"],
                                 snapshot_id=summary["snapshot_id"])
            items.extend(page["items"])
        if len(items) != summary["total_diagrams"] or len({i["diagram_id"] for i in items}) != len(items):
            raise RuntimeError("Inventory pagination did not reconcile")
        indexed = {r["rel_path"]: r["content_sha256"] for r in conn.execute(
            "SELECT rel_path,content_sha256 FROM mdr_documents")}
    source = {}
    for path in sorted(cfg.mdr.mdr_dir.rglob("*.md")):
        target = path.resolve()
        if target.is_file() and any(target.is_relative_to(root.resolve()) for root in cfg.mdr.allowed_roots):
            source[path.relative_to(cfg.mdr.mdr_dir).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if source != indexed:
        raise RuntimeError("Source manifest differs from indexed snapshot; reindex first")
    computed_snapshot = digest("\n".join(f"{key}:{value}" for key, value in sorted(source.items()))
                               + "\n" + extraction_version.replace(";", "\n"))
    if computed_snapshot != summary["snapshot_id"]:
        raise RuntimeError("Index snapshot digest does not match source manifest")
    manifest = {"snapshot_id": summary["snapshot_id"], "source_revision": cfg.mdr.source_revision,
                "documents": [{"rel_path": key, "sha256": value} for key, value in sorted(source.items())],
                "complete": True}
    (folder / "snapshot-manifest-v1.0.0.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (folder / "mdr-plantuml-inventory-v1.0.0.json").write_text(
        json.dumps({"snapshot_id": summary["snapshot_id"], "items": items,
                    "complete": True}, indent=2, ensure_ascii=False) + "\n")
    (folder / "mdr-plantuml-inventory-summary-v1.0.0.json").write_text(
        json.dumps(summary, indent=2) + "\n")
    with (folder / "mdr-plantuml-inventory-v1.0.0.csv").open("w", newline="") as handle:
        fields = ["diagram_id", "diagram_revision", "document_id", "section_id", "rel_path",
                  "heading_path", "block_ordinal", "diagram_type", "syntax_status", "plantuml_sha256"]
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: item[key] for key in fields} for item in items)
    lines = ["# MDR PlantUML inventory v1.0.0", "", f"Snapshot: `{summary['snapshot_id']}`", "",
             f"Documents: {summary['total_documents']}; diagrams: {summary['total_diagrams']}", "",
             "| Document | Diagrams |", "|---|---:|"]
    lines += [f"| {d['rel_path']} | {d['diagram_count']} |" for d in summary["documents"]]
    (folder / "mdr-plantuml-inventory-v1.0.0.md").write_text("\n".join(lines) + "\n")
    shutil.copyfile(Path(__file__).resolve().parents[1] / "contracts/mdr-capability-v1.0.0.schema.json",
                    folder / "mdr-capability-v1.0.0.schema.json")
    asyncio.run(export_contract(cfg, folder))
    print(json.dumps({"snapshot_id": summary["snapshot_id"], "documents": len(source), "diagrams": len(items)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
