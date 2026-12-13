#!/usr/bin/env python3
"""Carry exact-content offline syntax assessments to a new extractor snapshot."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--validated-inventory", required=True)
    parser.add_argument("--validation", required=True)
    parser.add_argument("--current-inventory", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    old = json.loads(Path(args.validated_inventory).read_text())
    new = json.loads(Path(args.current_inventory).read_text())
    assessment = json.loads(Path(args.validation).read_text())
    if not assessment.get("complete") or assessment["snapshot_id"] != old["snapshot_id"]:
        raise ValueError("OLD_VALIDATION_INCOMPLETE_OR_STALE")
    old_by_id = {d["diagram_id"]: d for d in old["items"]}
    new_by_id = {d["diagram_id"]: d for d in new["items"]}
    if len(old_by_id) != len(new_by_id) or set(old_by_id) != set(assessment["results"]):
        raise ValueError("DIAGRAM_POPULATION_CHANGED")
    old_by_content = {}
    for previous in old["items"]:
        old_by_content.setdefault((previous["diagram_revision"], previous["plantuml_sha256"],
                                   previous["raw_plantuml"]), []).append(previous["diagram_id"])
    results = {}
    remapped = 0
    for diagram_id, current in new_by_id.items():
        key = (current["diagram_revision"], current["plantuml_sha256"], current["raw_plantuml"])
        candidates = old_by_content.get(key)
        if not candidates:
            raise ValueError(f"DIAGRAM_CONTENT_CHANGED:{diagram_id}")
        if diagram_id in old_by_id and old_by_id[diagram_id]["diagram_revision"] != current["diagram_revision"]:
            raise ValueError(f"DIAGRAM_ID_REUSED_WITH_CHANGED_CONTENT:{diagram_id}")
        old_results = [assessment["results"][candidate] for candidate in candidates]
        if any(value != old_results[0] for value in old_results):
            raise ValueError(f"CONFLICTING_ASSESSMENTS_FOR_IDENTICAL_CONTENT:{diagram_id}")
        results[diagram_id] = old_results[0]
        remapped += diagram_id not in old_by_id
    if sorted((d["diagram_revision"], d["plantuml_sha256"], d["raw_plantuml"]) for d in old["items"]) != sorted(
            (d["diagram_revision"], d["plantuml_sha256"], d["raw_plantuml"]) for d in new["items"]):
        raise ValueError("DIAGRAM_CONTENT_MULTISET_CHANGED")
    result = dict(assessment)
    result["snapshot_id"] = new["snapshot_id"]
    result["results"] = results
    result["reused_from_snapshot"] = old["snapshot_id"]
    result["remapped_diagram_ids"] = remapped
    result["reuse_rule"] = "Every diagram revision, PlantUML SHA-256 and raw block matched exactly; duplicate-content results agreed"
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"total": len(new_by_id), "remapped_diagram_ids": remapped,
                      "snapshot_id": new["snapshot_id"], "reused_from_snapshot": old["snapshot_id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
