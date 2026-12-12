#!/usr/bin/env python3
"""Turn pytest JUnit evidence into a downstream-readable MDR release report."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--artifacts", required=True)
    args = parser.parse_args()
    folder = Path(args.artifacts)
    xml = ET.parse(folder / "pytest-results-v1.0.0.xml")
    tests = []
    for case in xml.iter("testcase"):
        name = case.attrib["name"]
        test_id = name.replace("test_mdr12_", "MDR12-")[:9] if name.startswith("test_mdr12_") else name
        status = "FAIL" if case.find("failure") is not None or case.find("error") is not None else (
            "SKIP" if case.find("skipped") is not None else "PASS")
        tests.append({"test_id": test_id, "name": name, "repository": "mdr-fastmcp",
                      "test_level": "local_fixture_process" if "ksh_launcher" in name else "local_fixture",
                      "input_fixture": "local fixture and selected MDR corpus files" if test_id.startswith("MDR12-") else "existing regression fixture",
                      "expected": "pass", "actual": status.lower(), "status": status,
                      "evidence_path": "pytest-results-v1.0.0.xml"})
    ids = {r["test_id"] for r in tests if r["test_id"].startswith("MDR12-")}
    expected_ids = {f"MDR12-{n:03d}" for n in range(1, 35)}
    if ids != expected_ids:
        raise RuntimeError(f"MDR12 coverage mismatch: missing={sorted(expected_ids - ids)}")
    summary = json.loads((folder / "mdr-plantuml-inventory-summary-v1.0.0.json").read_text())
    validation_path = folder / "syntax-validation-v1.0.0.json"
    validation = json.loads(validation_path.read_text()) if validation_path.exists() else None
    smoke_path = folder / "live-upstream-smoke-v1.0.0.json"
    smoke = json.loads(smoke_path.read_text()) if smoke_path.exists() else None
    checksums = {name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
                 for name in ("proxy-remediation-v1.0.0.md", "proxy-remediation-v1.1.0.md")}
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    report = {"release": "mdr-capability-v1.0.0", "software_version": "1.0.0",
              "repository": "mdr-fastmcp", "base_commit": commit,
              "source_state_at_test": "release changes relative to base commit",
              "timestamp_utc": datetime.now(timezone.utc).isoformat(),
              "dependencies": {name: version(name) for name in ("fastmcp", "pytest", "pytest-asyncio", "jsonschema")},
              "baseline_sha256": checksums, "snapshot_id": summary["snapshot_id"],
              "inventory": {"documents": summary["total_documents"], "diagrams": summary["total_diagrams"],
                            "by_type": summary["by_type"], "by_domain": summary["by_domain"]},
              "syntax_validation": {"status": "COMPLETE" if validation else "NOT_EXECUTED",
                                    "by_status": validation["by_status"] if validation else None,
                                    "evidence_path": validation_path.name if validation else None},
              "original_assets": {"status": "UNAVAILABLE", "linked_assets": 0,
                                  "fidelity_status": "NOT_ASSESSED"},
              "test_totals": dict(Counter(t["status"] for t in tests)),
              "mdr12_count": len(ids), "tests": tests,
              "integration_scope": {"local_upstream": "verified" if smoke and smoke["status"] == "PASS" else "not_executed",
                                    "local_upstream_evidence": smoke_path.name if smoke else None,
                                    "live_proxy": "not_executed",
                                    "live_connector": "not_executed"},
              "readiness": "CONNECTOR_VERIFICATION_REQUIRED"}
    (folder / "verification-v1.0.0.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"tests": len(tests), "mdr12": len(ids), "status": report["test_totals"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
