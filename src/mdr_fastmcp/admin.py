"""Local maintenance commands; no administrative MCP capability is advertised."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from pathlib import Path

from .config import load_config
from .db import open_db
from .diagrams import PLANTUML_VERSION, snapshot
from .indexer import sync_directory


def import_validation(cfg, path: Path) -> dict:
    """Publish a complete offline validation result transactionally, keyed by revision."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("validator") != f"PlantUML {PLANTUML_VERSION} SANDBOX" or not data.get("complete"):
        raise ValueError("VALIDATION_POLICY_MISMATCH_OR_INCOMPLETE")
    with closing(open_db(cfg.mdr.db_path)) as conn:
        try:
            conn.execute("BEGIN IMMEDIATE")
            if data.get("snapshot_id") != snapshot(conn):
                raise ValueError("STALE_VALIDATION_SNAPSHOT")
            rows = {row["diagram_id"]: row["diagram_revision"] for row in conn.execute(
                "SELECT diagram_id,diagram_revision FROM mdr_diagrams")}
            results = data["results"]
            if set(rows) != set(results) or data.get("total") != len(rows):
                raise ValueError("INCOMPLETE_VALIDATION_INVENTORY")
            for diagram_id, result in results.items():
                if result["diagram_revision"] != rows[diagram_id]:
                    raise ValueError("STALE_DIAGRAM_REVISION")
                if result["syntax_status"] not in ("VALID", "INVALID", "UNSUPPORTED", "NOT_ASSESSED"):
                    raise ValueError("INVALID_SYNTAX_STATUS")
                conn.execute("INSERT INTO mdr_diagram_assessments VALUES (?, ?, ?, ?, ?, ?) "
                             "ON CONFLICT(diagram_id,diagram_revision,validator_version,policy_version) "
                             "DO UPDATE SET syntax_status=excluded.syntax_status, diagnostics_json=excluded.diagnostics_json",
                             (diagram_id, rows[diagram_id], PLANTUML_VERSION, "SANDBOX-v1",
                              result["syntax_status"], json.dumps(result["diagnostics"])))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return {"snapshot_id": data["snapshot_id"], "assessed": len(rows)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintain the local MDR index")
    parser.add_argument("--config", default=None)
    parser.add_argument("--import-validation", type=Path, help="Import complete offline syntax results")
    args = parser.parse_args()
    cfg = load_config(args.config)
    result = import_validation(cfg, args.import_validation) if args.import_validation else sync_directory(cfg)
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
