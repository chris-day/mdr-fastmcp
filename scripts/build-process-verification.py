#!/usr/bin/env python3
"""Build a traceable MDR13 release-gate report from JUnit and inventory evidence."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--spec", required=True)
    parser.add_argument("--artifacts", required=True)
    args = parser.parse_args()
    folder = Path(args.artifacts)
    spec = Path(args.spec).read_text(encoding="utf-8")
    section = spec.split("### 14.1 `mdr-fastmcp`", 1)[1].split("### 14.2 `proxy-fastmcp`", 1)[0]
    expected = dict(re.findall(r"\|\s*(MDR13-\d{3})\s*\|\s*([^|]+?)\s*\|", section))
    if len(expected) != 40:
        raise RuntimeError(f"Expected 40 MDR13 tests, found {len(expected)}")
    suite = ET.parse(folder / "pytest-results-v1.1.0.xml")
    launcher = ET.parse(folder / "launcher-test-v1.1.0.xml")
    cases = list(suite.iter("testcase"))
    launcher_cases = list(launcher.iter("testcase"))
    by_id = {}
    for case in cases:
        match = re.search(r"test_mdr13_(\d{3})", case.get("name", ""))
        if match:
            by_id["MDR13-" + match[1]] = case
    if set(by_id) != set(expected):
        raise RuntimeError(f"MDR13 JUnit mismatch: {sorted(set(expected) ^ set(by_id))}")
    if any(case.find("failure") is not None or case.find("error") is not None or
           case.find("skipped") is not None for case in cases + launcher_cases):
        raise RuntimeError("JUnit suite contains failure, error or skip")
    smoke = json.loads((folder / "live-upstream-smoke-v1.1.0.json").read_text())
    if smoke["status"] != "PASS":
        raise RuntimeError("Native HTTP smoke did not pass")
    manifest = json.loads((folder / "source-manifest-v1.1.0.json").read_text())
    summary = json.loads((folder / "business-process-summary-v1.1.0.json").read_text())
    diagrams = json.loads((folder / "diagram-summary-v1.1.0.json").read_text())
    validation = json.loads((folder / "syntax-validation-v1.1.0.json").read_text())
    if len(manifest["documents"]) != summary["total_documents"] or not (
            manifest["snapshot_id"] == summary["snapshot_id"] == diagrams["snapshot_id"] ==
            validation["snapshot_id"] == smoke["snapshot_id"]):
        raise RuntimeError("Release evidence snapshots disagree")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                            check=True).stdout.strip()
    results = [{"test_id": test_id, "repository": "mdr-fastmcp", "source_commit": commit,
                "fixture_snapshot": manifest["snapshot_id"], "expected": expected[test_id].strip(),
                "actual": "passed", "status": "PASS", "skip_reason": None,
                "evidence": "pytest-results-v1.1.0.xml#" + by_id[test_id].get("name", "")}
               for test_id in sorted(expected)]
    report = {"contract_version": "1.1.0", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
              "source_commit": commit, "release_ref": "mdr-capability-v1.1.0",
              "source_tree_state": "tested source and artifacts committed; verification evidence committed separately",
              "snapshot_id": manifest["snapshot_id"],
              "regression_tests": {"MDR13": 40, "applicable_previous": len(cases) - 40 + len(launcher_cases),
                                   "total": len(cases) + len(launcher_cases), "failed": 0},
              "native_http_smoke": smoke, "syntax_validation": validation["by_status"],
              "documents": summary["total_documents"],
              "business_process_occurrences": summary["total_process_occurrences"],
              "diagrams": diagrams["total_diagrams"], "tests": results,
              "status": "PASS", "limitations": [
                  "Original DOCX image assets have no verified diagram linkage and remain UNAVAILABLE.",
                  "Semantic correctness and image fidelity remain NOT_ASSESSED.",
                  "Public citation reachability and downstream proxy compatibility require separate deployment checks."]}
    (folder / "verification-v1.1.0.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"status": report["status"], "MDR13": 40,
                      "previous": report["regression_tests"]["applicable_previous"],
                      "snapshot_id": report["snapshot_id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
