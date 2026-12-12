"""MDR12-001 through MDR12-034: native capability acceptance checks."""

from __future__ import annotations

import asyncio
import csv
import json
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastmcp import Client

from mdr_fastmcp import diagrams
from mdr_fastmcp.db import open_db
from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.server import build_mcp

SOURCE = Path("/var/software/gitrepos/MDR/markdown")
DIRECT = '''@startuml
actor "Account Owner" as AO
actor "Account Servicer" as AS
AO -> AS : AccountOpeningInstruction
AS -> AO : AccountDetailsConfirmation (ACCO)
@enduml
'''


def put(cfg, name="a.md", body=None):
    path = cfg.mdr.mdr_dir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if body is not None else "# Doc\n## Direct\n```plantuml\n" + DIRECT + "```\n")
    return path


def items(cfg):
    with open_db(cfg.mdr.db_path) as conn:
        page = diagrams.list_diagrams(conn, limit=200)
        result = list(page["items"])
        while page["next_cursor"]:
            page = diagrams.list_diagrams(conn, limit=200, cursor=page["next_cursor"])
            result.extend(page["items"])
        return result


@pytest.fixture
def golden(cfg):
    for name in ("ISO20022_MDRPart1_InvestmentFunds_2025_2026_v2.md",
                 "ISO20022_MDRPart1_PaymentsMandates_2023_2024_v2.md",
                 "ISO20022_MDRPart1_CorporateActions_2025_2026_v2.md",
                 "ISO20022_MDRPart1_ESAP_Metadata_Reporting_v2.md",
                 "ISO20022_MDRPart1_FXPostTradeConfirmation_2024_2025_v2.md"):
        shutil.copyfile(SOURCE / name, cfg.mdr.mdr_dir / name)
    sync_directory(cfg)
    return cfg


def find(cfg, filename, heading):
    return [i for i in items(cfg) if filename in i["rel_path"] and heading in i["heading_path"]]


def test_mdr12_001_zero_diagram_document(cfg):
    put(cfg, "empty.md", "# Empty\nNo figure.\n")
    put(cfg, "one.md")
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        summary = diagrams.inventory_summary(conn)
    assert summary["total_documents"] == 2
    assert sorted(d["diagram_count"] for d in summary["documents"]) == [0, 1]


def test_mdr12_002_pagination_over_100(cfg):
    put(cfg, body="# D\n" + ("```plantuml\n" + DIRECT + "```\n") * 205)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        page = diagrams.list_diagrams(conn, limit=37)
        ids = []
        while True:
            ids += [i["diagram_id"] for i in page["items"]]
            if not page["next_cursor"]:
                break
            page = diagrams.list_diagrams(conn, limit=37, cursor=page["next_cursor"])
    assert len(ids) == 205 == len(set(ids))


def test_mdr12_003_multiple_ids(cfg):
    put(cfg, body="# A\n" + ("```plantuml\n" + DIRECT + "```\n") * 2)
    sync_directory(cfg)
    assert len({i["diagram_id"] for i in items(cfg)}) == 2


def test_mdr12_004_fence_diagnostics():
    blocks = diagrams.scan_blocks("# X\n~~~~PLANTUML\n" + DIRECT + "~~~~\n> ```plantuml\n" + DIRECT + "```\n```plantuml\n@startuml\n")
    assert len(blocks) == 2 and blocks[0]["diagnostic"] is None
    assert blocks[1]["diagnostic"] == "UNCLOSED_FENCE"


def test_mdr12_005_multiple_units_unsupported():
    assert "MULTIPLE_OR_UNBALANCED_UML_UNITS" in diagrams.parse(DIRECT + DIRECT)["diagnostics"]


def test_mdr12_006_unknown_and_mixed():
    assert diagrams.classify("@startuml\nfoo\n@enduml")[0] == "unknown"
    assert diagrams.classify("@startuml\nactor A\nclass B\n@enduml")[0] == "mixed"


def test_mdr12_007_deterministic_inventory(cfg):
    put(cfg)
    sync_directory(cfg)
    first = items(cfg)
    sync_directory(cfg)
    assert items(cfg) == first


def test_mdr12_008_unreadable_source_does_not_publish(cfg):
    put(cfg)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        before = diagrams.snapshot(conn)
    (cfg.mdr.mdr_dir / "bad.md").write_bytes(b"# Bad\n\xff")
    with pytest.raises(UnicodeDecodeError):
        sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert diagrams.snapshot(conn) == before


def test_mdr12_009_stale_cursor_after_reindex(cfg):
    put(cfg, body="# A\n" + ("```plantuml\n" + DIRECT + "```\n") * 2)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        cursor = diagrams.list_diagrams(conn, limit=1)["next_cursor"]
    put(cfg, "b.md")
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn, pytest.raises(ValueError, match="STALE_CURSOR"):
        diagrams.list_diagrams(conn, limit=1, cursor=cursor)


def test_mdr12_010_unchanged_reindex_identity(cfg):
    put(cfg)
    sync_directory(cfg)
    first = items(cfg)[0]["diagram_id"]
    sync_directory(cfg)
    assert items(cfg)[0]["diagram_id"] == first


def test_mdr12_011_insert_does_not_reassign(cfg):
    path = put(cfg)
    sync_directory(cfg)
    first = items(cfg)[0]["diagram_id"]
    path.write_text("# New\n```plantuml\n@startuml\nA -> B: X\n@enduml\n```\n" + path.read_text())
    sync_directory(cfg)
    assert first in {i["diagram_id"] for i in items(cfg)}


def test_document_rename_with_identical_content_preserves_ids(cfg):
    path = put(cfg)
    sync_directory(cfg)
    before = items(cfg)[0]
    path.rename(cfg.mdr.mdr_dir / "renamed.md")
    sync_directory(cfg)
    after = items(cfg)[0]
    assert (before["document_id"], before["section_id"], before["diagram_id"]) == (
        after["document_id"], after["section_id"], after["diagram_id"])


def test_mdr12_012_revision_changes(cfg):
    path = put(cfg)
    sync_directory(cfg)
    before = items(cfg)[0]
    path.write_text(path.read_text().replace("ACCO", "PACK"))
    sync_directory(cfg)
    after = items(cfg)[0]
    assert before["diagram_id"] == after["diagram_id"]
    assert before["diagram_revision"] != after["diagram_revision"]


def test_mdr12_013_ambiguous_replacement_gets_new_id(cfg):
    path = put(cfg, body="# X\n" + ("```plantuml\n" + DIRECT + "```\n") * 2)
    sync_directory(cfg)
    old = {i["diagram_id"] for i in items(cfg)}
    path.write_text(path.read_text().replace("ACCO", "PACK", 1))
    sync_directory(cfg)
    assert {i["diagram_id"] for i in items(cfg)}.isdisjoint(old)
    with open_db(cfg.mdr.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM identity_registry WHERE kind='diagram' AND status='AMBIGUOUS'").fetchone()[0] >= 1


def test_mdr12_014_historical_rows_fail_safely(cfg):
    put(cfg)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert conn.execute("SELECT 1 FROM mdr_sections WHERE id IN (1569,1570)").fetchone() is None


def test_mdr12_015_row_reuse_prevented(cfg):
    path = put(cfg)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        first = conn.execute("SELECT id FROM mdr_sections").fetchone()[0]
    path.unlink()
    sync_directory(cfg)
    put(cfg, "other.md")
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert conn.execute("SELECT id FROM mdr_sections").fetchone()[0] > first


def test_mdr12_016_revision_dimensions(cfg):
    put(cfg, "report_2025_2026.md")
    sync_directory(cfg)
    item = items(cfg)[0]
    with open_db(cfg.mdr.db_path) as conn:
        snap = diagrams.snapshot(conn)
    assert item["publication_release"] == "2025-2026"
    assert item["source_revision"] == "test-revision" and snap != item["diagram_revision"]


def test_mdr12_017_direct_parse(golden):
    record = next(i for i in find(golden, "InvestmentFunds", "Account Opening > Direct") if "AccountOpeningInstruction" in i["raw_plantuml"])
    parsed = diagrams.parse(record["raw_plantuml"])
    assert len(parsed["participants"]) == len(parsed["messages"]) == 2
    assert parsed["messages"][1]["qualifier"] == "ACCO"


def test_mdr12_018_intermediary_parse(golden):
    record = next(i for i in find(golden, "InvestmentFunds", "Account Opening > Intermediary") if "AccountOpeningInstruction" in i["raw_plantuml"])
    parsed = diagrams.parse(record["raw_plantuml"])
    assert len(parsed["participants"]) == 3 and len(parsed["messages"]) == 4


def test_mdr12_019_fx_arrow_style():
    raw = '@startuml\nparticipant "FX Trading Member" as FX\nparticipant CMU\nFX -> CMU : Request\nCMU --> FX : StatusAdvice\n@enduml\n'
    parsed = diagrams.parse(raw)
    assert [m["arrow"] for m in parsed["messages"]] == ["->", "-->"]
    assert parsed["participants"][0]["id"] == "FX"


def test_mdr12_020_payments_three_blocks(golden):
    assert len(find(golden, "PaymentsMandates", "Mandate Acceptance Report")) >= 3


def test_mdr12_021_corporate_four_blocks(golden):
    assert any(len([j for j in items(golden) if j["section_id"] == i["section_id"]]) >= 4
               for i in find(golden, "CorporateActions", "Scenario 13"))


def test_mdr12_022_esap_ambiguity(golden):
    matches = find(golden, "ESAP_Metadata", "BusinessRoles and Participants")
    assert len(matches) >= 2 and any(i["diagram_type"] != "sequence" for i in matches)


def test_mdr12_023_fragments():
    parsed = diagrams.parse("@startuml\nalt yes\nA -> B : X\nelse no\npar parallel\nend\nend\n@enduml")
    assert [f["kind"] for f in parsed["fragments"]] == ["alt", "else", "par", "end", "end"]


def test_mdr12_024_validation_statuses():
    assert diagrams.validate_with_renderer("@startuml\nA -> B: x\n@enduml")["syntax_status"] == "VALID"
    assert diagrams.validate_with_renderer("@startuml\nclass {\n@enduml")["syntax_status"] == "INVALID"
    assert diagrams.validate_with_renderer("@startuml\n!include /etc/passwd\n@enduml")["syntax_status"] == "UNSUPPORTED"


def test_mdr12_025_untrusted_include_blocked():
    assert "UNTRUSTED_DIRECTIVE" in diagrams.validate("@startuml\n!includeurl https://example.org/x\n@enduml")["diagnostics"]


@pytest.mark.asyncio
async def test_mdr12_026_asset_unavailable(cfg):
    put(cfg)
    sync_directory(cfg)
    async with Client(build_mcp(cfg)) as client:
        result = (await client.call_tool("get_original_diagram", {"diagram_id": items(cfg)[0]["diagram_id"]})).data
    assert result["status"] == "UNAVAILABLE" and result["sha256"] is None


def test_mdr12_027_fidelity_unassessed(cfg):
    put(cfg)
    sync_directory(cfg)
    assert items(cfg)[0]["fidelity_status"] == "NOT_ASSESSED"


@pytest.mark.asyncio
async def test_mdr12_028_narrative_only(golden):
    record = next(i for i in find(golden, "InvestmentFunds", "Account Opening > Direct") if "AccountOpeningInstruction" in i["raw_plantuml"])
    async with Client(build_mcp(golden)) as client:
        result = (await client.call_tool("compare_diagram_narrative", {"diagram_id": record["diagram_id"]})).data
    assert any(f["label"] == "AccountManagementStatusReport" for f in result["findings"])
    assert result["raw_plantuml_sha256"] == record["plantuml_sha256"]


@pytest.mark.asyncio
async def test_mdr12_029_scenario_b_mismatch(golden):
    record = next(i for i in find(golden, "PaymentsMandates", "Mandate Acceptance Report") if "Creditor -> CreditAgent" in i["raw_plantuml"])
    async with Client(build_mcp(golden)) as client:
        result = (await client.call_tool("compare_diagram_narrative", {"diagram_id": record["diagram_id"]})).data
    assert any(f["kind"] == "INITIATOR_DIRECTION_CONFLICT" for f in result["findings"])


def test_mdr12_030_scoped_ids(cfg):
    put(cfg, body="# D\n## Local\npacs.008.001.06\n```plantuml\n" + DIRECT + "```\n")
    sync_directory(cfg)
    item = items(cfg)[0]
    with open_db(cfg.mdr.db_path) as conn:
        row = conn.execute("SELECT msg_ids FROM mdr_sections WHERE id=?", (item["observed_section_row_id"],)).fetchone()
    assert "pacs.008.001.06" in row[0] and "msg_ids" not in item


def test_mdr12_031_provenance_distinction(cfg):
    put(cfg)
    sync_directory(cfg)
    assert items(cfg)[0]["provenance"]["representation"] == "derived PlantUML"


@pytest.mark.asyncio
async def test_mdr12_032_reads_do_not_reindex(cfg):
    put(cfg)
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        before = diagrams.snapshot(conn)
    async with Client(build_mcp(cfg)) as client:
        await client.call_tool("list_diagrams", {})
        await client.call_tool("get_inventory_summary", {})
    with open_db(cfg.mdr.db_path) as conn:
        assert diagrams.snapshot(conn) == before


@pytest.mark.asyncio
async def test_mdr12_033_admin_not_public(cfg):
    async with Client(build_mcp(cfg)) as client:
        assert "reindex_mdrs" not in {t.name for t in await client.list_tools()}


def test_mdr12_034_export_totals(cfg, tmp_path):
    put(cfg)
    sync_directory(cfg)
    config = tmp_path / "test.toml"
    config.write_text(f'''[mdr]
mdr_dir="{cfg.mdr.mdr_dir}"
allowed_roots=["{cfg.mdr.mdr_dir}"]
db_path="{cfg.mdr.db_path}"
source_revision="test-revision"
[server]
host="127.0.0.1"
port=8446
mcp_path="/mcp"
citation_base_url="https://example.test:8446"
[retrieval]
mode="keyword"
default_limit=8
max_chunk_chars=12000
''')
    folder = tmp_path / "export"
    script = Path(__file__).resolve().parents[1] / "scripts/export-capability.py"
    subprocess.run([sys.executable, str(script), "--config", str(config), "--output", str(folder)], check=True)
    data = json.loads((folder / "mdr-plantuml-inventory-v1.0.0.json").read_text())
    summary = json.loads((folder / "mdr-plantuml-inventory-summary-v1.0.0.json").read_text())
    with (folder / "mdr-plantuml-inventory-v1.0.0.csv").open() as handle:
        rows = list(csv.DictReader(handle))
    assert len(data["items"]) == len(rows) == summary["total_diagrams"] == 1
    assert "| a.md | 1 |" in (folder / "mdr-plantuml-inventory-v1.0.0.md").read_text()
