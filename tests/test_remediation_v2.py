"""MDR-01..05 release gates for the v2 documentary capability bundle."""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
from pathlib import Path

import jsonschema
import pytest
from fastmcp import Client

from mdr_fastmcp import business_processes, diagrams
from mdr_fastmcp.db import open_db
from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.server import build_mcp

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("export_v2_capabilities", ROOT / "scripts/export-v2-capabilities.py")
assert spec and spec.loader
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


def write(cfg, name: str, body: str) -> Path:
    path = cfg.mdr.mdr_dir / name
    path.write_text(body, encoding="utf-8")
    return path


def test_mdr_01_frozen_native_contracts_and_uuids(cfg, tmp_path):
    baseline = json.loads((ROOT / "tests/fixtures/mdr_tools_baseline.json").read_text())
    records = json.loads((ROOT / "capabilities.json").read_text())
    schema = json.loads((ROOT / "capability.schema.json").read_text())

    async def inspect():
        async with Client(build_mcp(cfg)) as client:
            return [tool.model_dump(exclude_none=True) for tool in await client.list_tools()]

    observed = asyncio.run(inspect())
    assert {x["name"] for x in observed} == {x["name"] for x in baseline}
    assert len(observed) == 21
    assert all(not x["name"].startswith("mdr_") for x in observed)
    assert {x["name"]: x for x in observed} == {x["name"]: x for x in baseline}
    for record in records:
        jsonschema.Draft202012Validator(schema).validate(record)
    exporter.validate_records(records, schema, {x["name"] for x in observed})
    ids = {x["native"]: x["id"] for x in records}
    assert hashlib.sha256(json.dumps(ids, sort_keys=True, separators=(",", ":")).encode()).hexdigest() == (
        "270036921c032b0dfd43f6bf97fcee3271e9d760d92d4d63a1006153105a4122"
    )
    manifest = exporter.export(tmp_path)
    assert manifest["capability_count"] == 21
    assert json.loads((tmp_path / "capabilities.json").read_text()) == records


def test_mdr_01_reject_malformed_and_duplicate(cfg):
    records = json.loads((ROOT / "capabilities.json").read_text())
    schema = json.loads((ROOT / "capability.schema.json").read_text())
    native = {record["native"] for record in records}
    with pytest.raises((jsonschema.ValidationError, ValueError)):
        exporter.validate_records([*records, records[0]], schema, native)
    malformed = [dict(records[0], authority="derived"), *records[1:]]
    with pytest.raises((jsonschema.ValidationError, ValueError)):
        exporter.validate_records(malformed, schema, native)
    prefixed = [dict(records[0], native="mdr_" + records[0]["native"]), *records[1:]]
    with pytest.raises(ValueError):
        exporter.validate_records(prefixed, schema, native)


def test_mdr_02_reindex_identity_revision_and_citation(cfg):
    source = write(cfg, "example.md", "# Example\n## Process\n```plantuml\n@startuml\nAlice -> Bob: Pay\n@enduml\n```\n")
    sync_directory(cfg)

    def capture():
        with open_db(cfg.mdr.db_path) as conn:
            diagram = diagrams.list_diagrams(conn)["items"][0]
            return {key: diagram[key] for key in (
                "document_id", "section_id", "diagram_id", "diagram_revision", "source_revision",
                "citation_url", "source_locator", "provenance")}

    first = capture()
    sync_directory(cfg)
    assert capture() == first
    source.write_text(source.read_text().replace("Pay", "Settle"), encoding="utf-8")
    sync_directory(cfg)
    changed = capture()
    assert changed["document_id"] == first["document_id"]
    assert changed["diagram_id"] == first["diagram_id"]
    assert changed["diagram_revision"] != first["diagram_revision"]
    assert changed["citation_url"] == first["citation_url"]
    assert changed["provenance"] == first["provenance"]


def test_mdr_03_raw_source_parse_status_and_unavailable_original(cfg):
    raw = "@startuml\nAlice -> Bob: Pay\n@enduml\n"
    unsupported = "@startuml\n!include remote.puml\n@enduml\n"
    source = write(cfg, "example.md", "# Example\n```plantuml\n" + raw + "```\n```plantuml\n" + unsupported + "```\n")
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        page = diagrams.list_diagrams(conn)
        items = [diagrams.get_diagram(conn, item["diagram_id"]) for item in page["items"]]
    assert [item["raw_plantuml"] for item in items] == [raw, unsupported]
    assert raw.encode() in source.read_bytes() and unsupported.encode() in source.read_bytes()
    assert items[0]["provenance"]["representation"] == "derived PlantUML"
    assert diagrams.parse(raw)["parse_status"] == "SUPPORTED"
    assert diagrams.parse(unsupported)["parse_status"] == "PARTIAL"
    assert diagrams.validate(unsupported)["syntax_status"] == "UNSUPPORTED"
    assert items[1]["original_asset_status"] == "UNAVAILABLE"
    assert items[1]["source_asset_id"] is None


def test_mdr_04_duplicate_names_and_no_inferred_binding(cfg):
    body = "# Example\n## BusinessProcess Description\n### Account opening Process\nThe sender and receiver are unspecified.\n"
    write(cfg, "bank.md", body)
    write(cfg, "investment.md", body)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        rows = business_processes.list_processes(conn)["items"]
    assert len(rows) == 2
    assert len({row["business_process_id"] for row in rows}) == 2
    assert len({row["document_id"] for row in rows}) == 2
    assert all(not row.get("ecore_binding") and not row.get("plantuml_dependency") for row in rows)
    assert all(row["evidence"] for row in rows)


def test_mdr_05_internal_operations_absent(cfg):
    async def names():
        async with Client(build_mcp(cfg)) as client:
            return {tool.name for tool in await client.list_tools()}

    exposed = asyncio.run(names())
    assert {"reindex_mdrs", "import_validation", "generate_mappings"}.isdisjoint(exposed)
    assert all(record["exposure"] == "public" for record in json.loads((ROOT / "capabilities.json").read_text()))
