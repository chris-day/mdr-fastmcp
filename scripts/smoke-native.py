#!/usr/bin/env python3
"""Direct HTTP MCP smoke check against a running MDR upstream."""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import socket
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastmcp import Client
import httpx

EXPECTED = {"list_diagrams", "search_diagrams", "get_diagram", "parse_diagram",
            "validate_diagram", "get_original_diagram", "compare_diagram_narrative",
            "get_diagram_provenance", "get_inventory_summary", "resolve_section",
            "list_business_processes", "search_business_processes", "get_business_process",
            "get_business_process_hierarchy", "get_business_process_activities",
            "get_business_process_transactions", "get_business_process_inventory_summary"}


async def run(url: str) -> dict:
    async with Client(url) as client:
        tools = await client.list_tools()
        names = {tool.name for tool in tools}
        if not EXPECTED <= names or "reindex_mdrs" in names:
            raise RuntimeError(f"Native discovery mismatch: missing={sorted(EXPECTED - names)}")
        summary = (await client.call_tool("get_inventory_summary", {})).data
        page = (await client.call_tool("list_diagrams", {"limit": 1})).data
        if not page["items"] or not page["next_cursor"]:
            raise RuntimeError("Expected paginated diagram inventory")
        item = page["items"][0]
        next_page = (await client.call_tool("list_diagrams", {"limit": 1,
            "cursor": page["next_cursor"], "snapshot_id": page["snapshot_id"]})).data
        if next_page["items"][0]["diagram_id"] == item["diagram_id"]:
            raise RuntimeError("Duplicate item across cursor pages")
        diagram_id = item["diagram_id"]
        fetched = (await client.call_tool("get_diagram", {"diagram_id": diagram_id})).data
        parsed = (await client.call_tool("parse_diagram", {"diagram_id": diagram_id})).data
        assessed = (await client.call_tool("validate_diagram", {"diagram_id": diagram_id})).data
        original = (await client.call_tool("get_original_diagram", {"diagram_id": diagram_id})).data
        compared = (await client.call_tool("compare_diagram_narrative", {"diagram_id": diagram_id})).data
        provenance = (await client.call_tool("get_diagram_provenance", {"diagram_id": diagram_id})).data
        section = (await client.call_tool("resolve_section", {"section_id": item["section_id"]})).data
        searched = (await client.call_tool("search_diagrams", {"query": "@startuml", "limit": 1})).data
        process_summary = (await client.call_tool("get_business_process_inventory_summary", {})).data
        process_page = (await client.call_tool("list_business_processes", {"limit": 1})).data
        process_id = process_page["items"][0]["business_process_id"]
        process = (await client.call_tool("get_business_process", {"business_process_id": process_id})).data
        process_search = (await client.call_tool("search_business_processes", {"query": process["name"], "limit": 1})).data
        hierarchy = (await client.call_tool("get_business_process_hierarchy", {"business_process_id": process_id})).data
        activities = (await client.call_tool("get_business_process_activities", {"business_process_id": process_id})).data
        transactions = (await client.call_tool("get_business_process_transactions", {"business_process_id": process_id})).data
        if (process_summary["snapshot_id"] != summary["snapshot_id"] or
                process["business_process_id"] != process_id or not process_search["items"] or
                hierarchy["business_process_id"] != process_id or
                activities["business_process_id"] != process_id or
                transactions["business_process_id"] != process_id):
            raise RuntimeError("Business Process native responses disagree")
        citation_checked = False
        if urlsplit(process["citation_url"]).netloc == urlsplit(url).netloc:
            async with httpx.AsyncClient(timeout=10) as http:
                cited_process = await http.get(process["citation_url"])
                cited_diagram = await http.get(f"{urlsplit(url).scheme}://{urlsplit(url).netloc}/diagram/{diagram_id}")
            if (cited_process.status_code != 200 or
                    cited_process.json()["business_process_id"] != process_id or
                    cited_diagram.status_code != 200 or
                    cited_diagram.text != fetched["raw_plantuml"]):
                raise RuntimeError("Process or diagram citation route mismatch")
            citation_checked = True
        if fetched["plantuml_sha256"] != compared["raw_plantuml_sha256"]:
            raise RuntimeError("Raw diagram checksum mismatch")
        return {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "endpoint": "local HTTP MCP",
                "tools": sorted(names), "snapshot_id": summary["snapshot_id"],
                "total_documents": summary["total_documents"], "total_diagrams": summary["total_diagrams"],
                "sample_diagram_id": diagram_id, "sample_revision": fetched["diagram_revision"],
                "sample_parse_status": parsed["parse_status"],
                "sample_syntax_status": assessed["syntax_status"],
                "sample_original_status": original["status"],
                "sample_provenance_snapshot_matches": provenance["snapshot_id"] == summary["snapshot_id"],
                "sample_section_resolved": section["section_id"] == item["section_id"],
                "search_total": searched["total"], "pagination_distinct": True,
                "total_process_occurrences": process_summary["total_process_occurrences"],
                "sample_process_id": process_id,
                "local_citation_routes_checked": citation_checked,
                "status": "PASS"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--launch-config", help="Launch and stop a local server within this test process")
    args = parser.parse_args()
    process = None
    if args.launch_config:
        launcher = Path(__file__).resolve().parent / "run-server.ksh"
        process = subprocess.Popen([str(launcher), "--config", args.launch_config],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        endpoint = urlsplit(args.url)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and process.poll() is None:
            try:
                with socket.create_connection((endpoint.hostname, endpoint.port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.2)
        else:
            process.terminate()
            _out, err = process.communicate(timeout=5)
            raise RuntimeError(f"Local MDR listener did not start: {err.decode()[-500:]}")
    try:
        result = asyncio.run(run(args.url))
    finally:
        if process is not None:
            process.send_signal(signal.SIGINT)
            _out, err = process.communicate(timeout=15)
            if process.returncode not in (0, 130):
                raise RuntimeError(f"Local MDR listener did not stop cleanly: {err.decode()[-500:]}")
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"status": result["status"], "tools": len(result["tools"]),
                      "documents": result["total_documents"], "diagrams": result["total_diagrams"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
