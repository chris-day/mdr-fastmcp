"""MDR13-001..040: native process release regressions."""

from __future__ import annotations

import asyncio
import csv
import json
import shutil
from dataclasses import replace
from pathlib import Path

import jsonschema
import pytest
from fastmcp import Client

from mdr_fastmcp import business_processes as bp, diagrams
from mdr_fastmcp.admin import import_validation
from mdr_fastmcp.config import AppConfig, MdrConfig, RetrievalConfig, ServerConfig
from mdr_fastmcp.db import open_db
from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.metadata import release_metadata
from mdr_fastmcp.server import build_mcp, resolve_mdr_file

SOURCE = Path("/var/software/gitrepos/MDR/markdown")
ARTIFACT = Path(__file__).resolve().parents[1] / "artifacts/mdr-capability-v1.1.0"


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("mdr13")
    cfg = AppConfig(MdrConfig(SOURCE, (SOURCE,), root / "corpus.db", "fixture-revision"),
                    ServerConfig("127.0.0.1", 18446, "/mcp", "https://example.test:8446", None),
                    RetrievalConfig("keyword", 8, 12000))
    sync_directory(cfg)
    return cfg


def records(cfg, fragment):
    with open_db(cfg.mdr.db_path) as conn:
        return [r for r in bp.list_processes(conn, limit=200, citation_base_url=cfg.server.citation_base_url)["items"]
                + bp.list_processes(conn, limit=200, cursor=bp.list_processes(conn, limit=200)["next_cursor"],
                                    citation_base_url=cfg.server.citation_base_url)["items"]
                if fragment.casefold() in r["rel_path"].casefold()]


def simple(cfg, name="a.md", body="# Example\n## BusinessProcess Description\n### Account opening Process\n"):
    path = cfg.mdr.mdr_dir / name
    path.write_text(body, encoding="utf-8")
    sync_directory(cfg)
    return path


def test_mdr13_001_manifest_and_zero_documents(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        s = bp.summary(conn)
    assert s["total_documents"] == len(list(SOURCE.glob("*.md")))
    assert any(d["process_count"] == 0 for d in s["documents"])
    assert {d["rel_path"] for d in s["documents"]} == {p.name for p in SOURCE.glob("*.md")}
    assert any(d["rel_path"].startswith("ISO20022_MDRPart1_BankToCustomerCashManagement_") and
               d["process_count"] >= 4 for d in s["documents"])


def test_mdr13_002_pagination_over_100(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        page = bp.list_processes(conn, limit=17)
        ids = []
        while True:
            ids.extend(x["business_process_id"] for x in page["items"])
            if not page["next_cursor"]:
                break
            page = bp.list_processes(conn, cursor=page["next_cursor"], limit=17)
        assert len(ids) == bp.summary(conn)["total_process_occurrences"] > 100
        assert len(ids) == len(set(ids))


def test_mdr13_003_stale_cursor_and_filter(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        page = bp.list_processes(conn, limit=1)
        with pytest.raises(ValueError, match="STALE_SNAPSHOT"):
            bp.list_processes(conn, snapshot_id="old")
        with pytest.raises(ValueError, match="INVALID_CURSOR"):
            bp.list_processes(conn, cursor=page["next_cursor"], limit=1, domain="UNKNOWN")


def test_mdr13_004_unreadable_source_blocks_publication(cfg):
    simple(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        before = bp.summary(conn)["snapshot_id"]
    (cfg.mdr.mdr_dir / "bad.md").write_bytes(b"\xff")
    with pytest.raises(UnicodeDecodeError):
        sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert bp.summary(conn)["snapshot_id"] == before


def test_mdr13_005_heading_variants(cfg):
    simple(cfg, body="# X\n## BusinessProcess Description\n### Payment Process\n### Business Process – Account opening\n### Settlement Processes\n```plantuml\n@startuml\nusecase Report as \"«BusinessProcess»\\nReport\"\n@enduml\n```\n## 4. Business Process Description\n### 4.1 Business Process – Demand Presentation\n")
    with open_db(cfg.mdr.db_path) as conn:
        names = {r["name"] for r in bp.list_processes(conn)["items"]}
    assert {"Payment Process", "Account opening", "Report", "Demand Presentation"} <= names


def test_mdr13_006_payment_activation_twelve(corpus):
    rows = records(corpus, "CreditorPaymentActivationRequest")
    assert len([r for r in rows if r["classification"] == "BUSINESS_PROCESS" and r["classification_status"] == "DOCUMENTED"]) == 12
    assert all(r["evidence"][0]["locator"]["line_start"] > 0 for r in rows)


def test_mdr13_007_bank_account_four(corpus):
    rows = records(corpus, "BankAccountManagement")
    assert {r["name"] for r in rows if r["classification"] == "BUSINESS_PROCESS"} == {
        "Account opening", "Account closing", "Account maintenance", "Account reporting"}


def test_mdr13_008_cash_six(corpus):
    rows = records(corpus, "_CashManagement_")
    assert len([r for r in rows if r["classification"] == "BUSINESS_PROCESS" and r["classification_status"] == "DOCUMENTED"]) == 6
    assert any(r["classification"] == "PROCESS_GROUP" for r in rows)


def test_mdr13_009_ssi_fields_are_scoped(corpus):
    rows = [r for r in records(corpus, "_SSI_") if r["classification"] == "BUSINESS_PROCESS"]
    assert {r["name"] for r in rows} == {"Create", "Delete", "Share", "Update"}
    assert len({r["definition"] for r in rows}) == 4
    assert all(r["trigger"] and r["roles"] and r["preconditions"] and r["postconditions"] for r in rows)


def test_mdr13_010_factoring_seven(corpus):
    rows = records(corpus, "Factoring")
    assert len([r for r in rows if r["classification"] == "BUSINESS_PROCESS"]) == 7
    assert any(len(r["evidence"]) > 1 for r in rows)


def test_mdr13_011_fx_scope(corpus):
    rows = records(corpus, "FXPostTradeConfirmation")
    assert any(r["scope_status"] == "OUT_OF_SCOPE" for r in rows)
    assert any(r["scope_status"] == "IN_SCOPE" for r in rows)


def test_mdr13_012_matching_local_central(corpus):
    names = {r["name"] for r in records(corpus, "PostTradeMatching")}
    assert {"Local Matching", "Central Matching"} <= names


def test_mdr13_013_invoice_activity_not_promoted(corpus):
    rows = records(corpus, "InvoiceTax")
    assert not any(r["name"] == "Generate Invoice tax report" and r["classification"] == "BUSINESS_PROCESS" for r in rows)


def test_mdr13_014_investment_scenario_not_process(corpus):
    rows = records(corpus, "InvestmentFunds")
    assert not any(r["name"] in ("Direct Account Opening", "Intermediary Account Opening") and
                   r["classification_status"] == "DOCUMENTED" for r in rows)


def test_mdr13_015_cape_group_ambiguity(corpus):
    rows = records(corpus, "CAPE")
    assert all(r["classification"] == "PROCESS_GROUP" and r["classification_status"] == "AMBIGUOUS"
               for r in rows if r["name"] in ("Administrative Services", "System Services") and
               r["context"] == "BusinessProcess Description")


def test_mdr13_016_same_name_distinct(cfg):
    simple(cfg, "bank.md", "# Bank\n## BusinessProcess Description\n### Account opening Process\n")
    simple(cfg, "investment.md", "# Investment\n## BusinessProcess Description\n### Account opening Process\n")
    with open_db(cfg.mdr.db_path) as conn:
        opening = bp.list_processes(conn)["items"]
    assert len(opening) == 2
    assert len({r["document_id"] for r in opening}) == 2
    assert len({r["business_process_id"] for r in opening}) == 2


def test_mdr13_017_repeated_evidence_merged(corpus):
    rows = records(corpus, "Factoring")
    assert len({(r["context"], r["normalised_name"]) for r in rows}) == len(rows)
    assert any(len(r["evidence"]) > 1 for r in rows)


def test_mdr13_018_raw_and_normalised(corpus):
    row = next(r for r in records(corpus, "CreditorPaymentActivationRequest") if r["source_name"].startswith("<<"))
    assert row["source_name"] != row["name"]
    assert row["normalised_name"] == row["name"].casefold()


def test_mdr13_019_ssi_table_fields(corpus, cfg):
    rows = records(corpus, "_SSI_")
    assert all(any(a["field"] == "definition" for a in r["field_assertions"]) for r in rows if r["name"] in ("Create", "Delete", "Share", "Update"))
    simple(cfg, body="# X\n## BusinessProcess Description\nBank Services Billing\n\n|  |  |\n| --- | --- |\n| Item | Description |\n| Definition | Documented billing process |\n| Trigger | End of period |\n")
    with open_db(cfg.mdr.db_path) as conn:
        billing = bp.list_processes(conn)["items"][0]
    assert billing["name"] == "Bank Services Billing"
    assert billing["definition"] == "Documented billing process"
    assert billing["trigger"] == "End of period"
    cash = records(corpus, "CashDepositOrWithdrawalRequest")
    assert not {"Cash Receiver", "Cash Sender", "CashDepositRequest"} & {r["name"] for r in cash}


def test_mdr13_020_missing_distinct(corpus):
    row = records(corpus, "CreditorPaymentActivationRequest")[0]
    assert row["field_status"]["definition"] == "NOT_DOCUMENTED_IN_EXAMINED_EVIDENCE"
    assert row["definition"] is None


def test_mdr13_021_include_extend_raw(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        edges = [json.loads(r[0]) for r in conn.execute("SELECT edge_json FROM mdr_process_edges")]
    assert any(e["predicate"] == "EXTEND" and e["raw_arrow"] for e in edges)
    assert any(e["predicate"] == "INCLUDE" and e["raw_stereotype"] for e in edges)


def test_mdr13_022_undirected_not_ordering(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        edges = [json.loads(r[0]) for r in conn.execute("SELECT edge_json FROM mdr_process_edges")]
    assert all(e["predicate"] != "PRECEDES" for e in edges)
    assert all(e["predicate"] == "ASSOCIATED_WITH" for e in edges if e["raw_arrow"] == "--")


def test_mdr13_023_bounded_hierarchy(corpus):
    row = records(corpus, "CreditorPaymentActivationRequest")[0]
    with open_db(corpus.mdr.db_path) as conn:
        h = bp.hierarchy(conn, row["business_process_id"], depth=10, limit=1)
    assert len(h["edges"]) <= 1 and len({n["business_process_id"] for n in h["nodes"]}) == len(h["nodes"])


def test_mdr13_024_activities_evidenced(corpus):
    rows = records(corpus, "CAPE")
    assert all(a["evidence"]["locator"]["line_start"] > 0 for r in rows for a in r["activities"])


def test_mdr13_025_transactions_classified(corpus):
    rows = records(corpus, "CAPE")
    assert all(t["classification"] in ("BUSINESS_TRANSACTION", "SCENARIO") for r in rows for t in r["transactions"])


def test_mdr13_026_identity_stable(cfg):
    simple(cfg, body="# X\n## BusinessProcess Description\n### Account opening Process\n"
          "```plantuml\n@startuml\nusecase Opening as \"«BusinessProcess»\\nAccount opening\"\n@enduml\n```\n")
    with open_db(cfg.mdr.db_path) as conn:
        first = bp.list_processes(conn)["items"][0]["business_process_id"]
        first_diagram = diagrams.list_diagrams(conn)["items"][0]["diagram_id"]
    simple(cfg, "unrelated.md", "# Unrelated\n")
    with open_db(cfg.mdr.db_path) as conn:
        assert bp.list_processes(conn)["items"][0]["business_process_id"] == first
        conn.execute("UPDATE index_state SET extraction_version='prior' WHERE singleton=1")
        conn.commit()
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert bp.list_processes(conn)["items"][0]["business_process_id"] == first
        assert diagrams.list_diagrams(conn)["items"][0]["diagram_id"] == first_diagram


def test_mdr13_027_changed_definition_revision(cfg):
    path = simple(cfg, body="# X\n## BusinessProcess Description\nAccount opening:\n* Definition: One\n")
    with open_db(cfg.mdr.db_path) as conn:
        first = bp.list_processes(conn)["items"][0]
    path.write_text(path.read_text().replace("One", "Two"))
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        second = bp.list_processes(conn)["items"][0]
    assert first["business_process_id"] == second["business_process_id"]
    assert first["process_revision"] != second["process_revision"]


def test_mdr13_028_historical_id_fails(cfg):
    path = simple(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        old = bp.list_processes(conn)["items"][0]["business_process_id"]
    path.unlink()
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn, pytest.raises(ValueError, match="NOT_FOUND_OR_STALE"):
        bp.get_process(conn, old)


def test_mdr13_029_iso_prefix_not_year():
    assert release_metadata("ISO20022_MDRPart1_Foo_v1.md")["value"] is None


def test_mdr13_030_release_dates_and_conflict():
    assert release_metadata("ISO20022_Foo_2015_04_24.md")["value"] == "2015-04-24"
    assert release_metadata("Foo_2025_2026.md")["value"] == "2025-2026"
    assert release_metadata("Foo_March2026.md")["value"] == "March 2026"
    assert release_metadata("Foo.md")["status"] == "UNKNOWN"
    assert release_metadata("Foo_2025_2026.md", "# Foo Maintenance 2023-2024")["status"] == "CONFLICTING"
    guarantees = SOURCE / "Guarantees_Final_MDR_Part1_March2013.md"
    assert release_metadata(guarantees.name, guarantees.read_text())["value"] == "March 2013"


def test_mdr13_031_domain_evidence():
    assert release_metadata("Foo.md")["business_domain"] == "UNKNOWN"
    m = release_metadata("Foo.md", "| Business areas | Securities |\n")
    assert m["business_domain"] == "Securities" and m["domain_assignment_method"] == "business_areas_table"


def test_mdr13_032_absolute_encoded_citation(corpus):
    row = records(corpus, "BankAccountManagement")[0]
    assert row["citation_url"].startswith("https://example.test:8446/process/mdr%3A")
    assert row["evidence"][0]["citation_url"] == row["citation_url"]


def test_mdr13_033_traversal_rejected(cfg):
    with pytest.raises(ValueError):
        resolve_mdr_file(cfg, "../outside.md")
    with pytest.raises(ValueError):
        resolve_mdr_file(cfg, "https://evil.test/a.md")


def test_mdr13_034_revision_keyed_validation(cfg, tmp_path):
    simple(cfg, body="# X\n```plantuml\n@startuml\nA -> B: X\n@enduml\n```\n")
    with open_db(cfg.mdr.db_path) as conn:
        d = diagrams.list_diagrams(conn)["items"][0]
    with open_db(cfg.mdr.db_path) as conn:
        snap = diagrams.snapshot(conn)
    sidecar = {"snapshot_id": snap, "validator": f"PlantUML {diagrams.PLANTUML_VERSION} SANDBOX",
               "complete": True, "total": 1, "results": {d["diagram_id"]: {
                   "diagram_revision": d["diagram_revision"], "syntax_status": "VALID", "diagnostics": []}}}
    path = tmp_path / "validation.json"
    path.write_text(json.dumps(sidecar))
    assert import_validation(cfg, path)["assessed"] == 1
    with open_db(cfg.mdr.db_path) as conn:
        assert diagrams.list_diagrams(conn)["items"][0]["syntax_status"] == "VALID"


def test_mdr13_035_changed_diagram_invalidates(cfg, tmp_path):
    path = simple(cfg, body="# X\n```plantuml\n@startuml\nA -> B: X\n@enduml\n```\n")
    with open_db(cfg.mdr.db_path) as conn:
        first = diagrams.list_diagrams(conn)["items"][0]
    with open_db(cfg.mdr.db_path) as conn:
        snap = diagrams.snapshot(conn)
    sidecar = {"snapshot_id": snap, "validator": f"PlantUML {diagrams.PLANTUML_VERSION} SANDBOX",
               "complete": True, "total": 1, "results": {first["diagram_id"]: {
                   "diagram_revision": first["diagram_revision"], "syntax_status": "VALID", "diagnostics": []}}}
    result = tmp_path / "validation.json"
    result.write_text(json.dumps(sidecar))
    import_validation(cfg, result)
    path.write_text(path.read_text().replace("B: X", "B: Y"))
    sync_directory(cfg)
    with open_db(cfg.mdr.db_path) as conn:
        assert diagrams.list_diagrams(conn)["items"][0]["syntax_status"] == "NOT_ASSESSED"
    with pytest.raises(ValueError, match="STALE_VALIDATION_SNAPSHOT"):
        import_validation(cfg, result)


def test_mdr13_036_unknown_and_mixed():
    assert diagrams.classify("@startuml\nfoo\n@enduml")[0] == "unknown"
    assert diagrams.classify("@startuml\nactor A\nclass B\n@enduml")[0] == "mixed"


def test_mdr13_037_original_and_fidelity_distinct(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        d = diagrams.list_diagrams(conn)["items"][0]
    assert d["original_asset_status"] == "UNAVAILABLE"
    assert d["fidelity_status"] == "NOT_ASSESSED"


def test_mdr13_038_reads_do_not_mutate(corpus):
    with open_db(corpus.mdr.db_path) as conn:
        before = conn.total_changes
        page = bp.list_processes(conn)
        bp.get_process(conn, page["items"][0]["business_process_id"])
        bp.summary(conn)
        diagrams.list_diagrams(conn)
        assert conn.total_changes == before


def test_mdr13_039_inventory_reconciles(corpus):
    inventory = json.loads((ARTIFACT / "business-process-inventory-v1.1.0.json").read_text())
    summary = json.loads((ARTIFACT / "business-process-summary-v1.1.0.json").read_text())
    manifest = json.loads((ARTIFACT / "source-manifest-v1.1.0.json").read_text())
    with (ARTIFACT / "business-process-inventory-v1.1.0.csv").open(newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert len(inventory["items"]) == len(csv_rows) == summary["total_process_occurrences"]
    assert len(manifest["documents"]) == summary["total_documents"]
    assert manifest["snapshot_id"] == inventory["snapshot_id"] == summary["snapshot_id"]


def test_mdr13_040_native_schema_and_provenance(corpus):
    schema = json.loads((ARTIFACT / "mdr-capability-v1.1.0.schema.json").read_text())
    interface = json.loads((ARTIFACT / "mcp-interface-v1.1.0.json").read_text())
    tools = {t["name"]: t for t in interface["tools"]}
    assert len([name for name in tools if "business_process" in name]) == 7
    assert tools["get_business_process_hierarchy"]["input_schema"]["properties"]["depth"]["maximum"] == 10
    with open_db(corpus.mdr.db_path) as conn:
        page = bp.list_processes(conn, citation_base_url=corpus.server.citation_base_url)
    jsonschema.validate(page, {"$ref": "#/$defs/process_page", "$defs": schema["$defs"]})

    async def exercise():
        async with Client(build_mcp(corpus)) as client:
            listed = (await client.call_tool("list_business_processes", {"limit": 2})).data
            found = (await client.call_tool("search_business_processes", {"query": "process", "limit": 2})).data
            process_id = listed["items"][0]["business_process_id"]
            process = (await client.call_tool("get_business_process", {"business_process_id": process_id})).data
            tree = (await client.call_tool("get_business_process_hierarchy", {"business_process_id": process_id})).data
            activities = (await client.call_tool("get_business_process_activities", {"business_process_id": process_id})).data
            transactions = (await client.call_tool("get_business_process_transactions", {"business_process_id": process_id})).data
            population = (await client.call_tool("get_business_process_inventory_summary", {})).data
        return (("process_page", listed), ("process_page", found), ("process", process),
                ("hierarchy", tree), ("linked_page", activities), ("linked_page", transactions),
                ("summary", population))

    for definition, value in asyncio.run(exercise()):
        jsonschema.validate(value, {"$ref": f"#/$defs/{definition}", "$defs": schema["$defs"]})
