"""Executable response-schema checks for the native 1.0.0 release."""

import json
from pathlib import Path

import pytest
from fastmcp import Client
from jsonschema import Draft202012Validator

from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.server import build_mcp


@pytest.mark.asyncio
async def test_all_native_diagram_responses_match_versioned_schema(cfg):
    source = cfg.mdr.mdr_dir / "sample.md"
    source.write_text("# Sample\nNarrative mentions AccountManagementStatusReport.\n"
                      "```plantuml\n@startuml\nactor A\nactor B\nA -> B: AccountOpeningInstruction\n@enduml\n```\n")
    sync_directory(cfg)
    schema = json.loads((Path(__file__).parents[1] / "contracts/mdr-capability-v1.0.0.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    async with Client(build_mcp(cfg)) as client:
        page = (await client.call_tool("list_diagrams", {})).data
        diagram_id = page["items"][0]["diagram_id"]
        calls = {
            "list_diagrams": page,
            "search_diagrams": (await client.call_tool("search_diagrams", {"query": "AccountOpeningInstruction"})).data,
            "get_diagram": (await client.call_tool("get_diagram", {"diagram_id": diagram_id})).data,
            "parse_diagram": (await client.call_tool("parse_diagram", {"diagram_id": diagram_id})).data,
            "validate_diagram": (await client.call_tool("validate_diagram", {"diagram_id": diagram_id})).data,
            "get_original_diagram": (await client.call_tool("get_original_diagram", {"diagram_id": diagram_id})).data,
            "compare_diagram_narrative": (await client.call_tool("compare_diagram_narrative", {"diagram_id": diagram_id})).data,
            "get_diagram_provenance": (await client.call_tool("get_diagram_provenance", {"diagram_id": diagram_id})).data,
            "get_inventory_summary": (await client.call_tool("get_inventory_summary", {})).data,
        }
    for name, value in calls.items():
        definition = "list_diagrams" if name == "search_diagrams" else name
        Draft202012Validator({"$ref": f"#/$defs/{definition}", "$defs": schema["$defs"]}).validate(value)
