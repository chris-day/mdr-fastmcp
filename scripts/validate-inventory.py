#!/usr/bin/env python3
"""Assess an exported inventory with pinned offline PlantUML syntax checks."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from mdr_fastmcp.diagrams import PLANTUML_VERSION, validate


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inventory", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    inventory = json.loads(Path(args.inventory).read_text())
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": "/nonexistent",
           "PLANTUML_JAVAOPTS": "-DPLANTUML_SECURITY_PROFILE=SANDBOX",
           "PLANTUML_SECURITY_PROFILE": "SANDBOX"}
    version = subprocess.run(["plantuml", "--version"], capture_output=True, text=True, timeout=5, env=env)
    if f"PlantUML version {PLANTUML_VERSION}" not in version.stdout:
        raise RuntimeError(f"Pinned PlantUML {PLANTUML_VERSION} unavailable")
    results = {}
    pending = []
    for item in inventory["items"]:
        static = validate(item["raw_plantuml"])
        key = item["diagram_id"]
        if static["syntax_status"] == "NOT_ASSESSED":
            pending.append(item)
        else:
            results[key] = {"diagram_revision": item["diagram_revision"],
                            "syntax_status": static["syntax_status"], "diagnostics": static["diagnostics"]}
    with tempfile.TemporaryDirectory(prefix="mdr-validation-") as folder:
        root = Path(folder)
        paths = {}
        for number, item in enumerate(pending):
            path = root / f"{number:05d}.puml"
            path.write_text(item["raw_plantuml"], encoding="utf-8")
            paths[item["diagram_id"]] = path

        def check(group):
            command = ["plantuml", "--check-syntax", *[str(paths[i["diagram_id"]]) for i in group]]
            try:
                run = subprocess.run(command, cwd=root, capture_output=True, text=True,
                                     timeout=60, env=env)
            except subprocess.TimeoutExpired:
                for item in group:
                    results[item["diagram_id"]] = {"diagram_revision": item["diagram_revision"],
                                                    "syntax_status": "NOT_ASSESSED",
                                                    "diagnostics": ["RENDERER_TIMEOUT"]}
                return
            if run.returncode == 0 or len(group) == 1:
                status = "VALID" if run.returncode == 0 else "INVALID"
                for item in group:
                    results[item["diagram_id"]] = {"diagram_revision": item["diagram_revision"],
                                                    "syntax_status": status,
                                                    "diagnostics": [] if status == "VALID" else ["RENDERER_SYNTAX_ERROR"]}
            else:
                midpoint = len(group) // 2
                check(group[:midpoint])
                check(group[midpoint:])

        for start in range(0, len(pending), 32):
            check(pending[start:start + 32])
            print(f"Validated {min(start + 32, len(pending))}/{len(pending)} renderer candidates", flush=True)
    if len(results) != len(inventory["items"]):
        raise RuntimeError("Validation results do not reconcile with inventory")
    counts = dict(sorted(Counter(r["syntax_status"] for r in results.values()).items()))
    output = {"contract_version": "1.0.0", "snapshot_id": inventory["snapshot_id"],
              "validator": f"PlantUML {PLANTUML_VERSION} SANDBOX", "total": len(results),
              "by_status": counts, "results": results, "complete": True}
    Path(args.output).write_text(json.dumps(output, indent=2) + "\n")
    print(json.dumps({"total": len(results), "by_status": counts}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
