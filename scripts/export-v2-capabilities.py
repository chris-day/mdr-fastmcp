#!/usr/bin/env python3
"""Validate and export the v2 MDR capability bundle without starting a server."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import subprocess
import tempfile
import tomllib
import uuid
from pathlib import Path

import jsonschema
from fastmcp import Client

from mdr_fastmcp.config import AppConfig, MdrConfig, RetrievalConfig, ServerConfig
from mdr_fastmcp.server import build_mcp


ROOT = Path(__file__).resolve().parents[1]


def validate_records(records: object, schema: dict, native_names: set[str]) -> None:
    if not isinstance(records, list):
        raise ValueError("capabilities.json must be an array")
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    ids: set[str] = set()
    names: set[str] = set()
    for record in records:
        validator.validate(record)
        if record["owner"] != "mdr" or record["authority"] != "documentary":
            raise ValueError("MDR bundle has an incorrect owner or authority")
        if record["dependencies"]:
            raise ValueError("Native MDR evidence must not claim cross-provider dependencies")
        if str(uuid.UUID(record["id"].removeprefix("urn:uuid:"))) != record["id"].removeprefix("urn:uuid:"):
            raise ValueError("Capability ID must be a canonical UUID URN")
        if record["id"] in ids or record["native"] in names:
            raise ValueError("Duplicate capability ID or native tool name")
        ids.add(record["id"])
        names.add(record["native"])
    if names != native_names or len(names) != 21:
        raise ValueError(f"Capability/registration mismatch: missing={native_names - names}; extra={names - native_names}")
    if any(name.startswith("mdr_") for name in names):
        raise ValueError("Native tools must not carry the proxy mdr_ prefix")
    if any(record["exposure"] != "public" for record in records):
        raise ValueError("This bundle describes the 21 public tools only")


async def registered_names() -> set[str]:
    with tempfile.TemporaryDirectory(prefix="mdr-capability-") as folder:
        root = Path(folder)
        cfg = AppConfig(
            MdrConfig(root, (root,), root / "index.db", "manifest-validation"),
            ServerConfig("127.0.0.1", 0, "/mcp", "https://example.invalid", None),
            RetrievalConfig("keyword", 8, 12000),
        )
        async with Client(build_mcp(cfg)) as client:
            return {tool.name for tool in await client.list_tools()}


def export(output_dir: Path) -> dict:
    records_path = ROOT / "capabilities.json"
    schema_path = ROOT / "capability.schema.json"
    records = json.loads(records_path.read_text(encoding="utf-8"))
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validate_records(records, schema, asyncio.run(registered_names()))
    output_dir.mkdir(parents=True, exist_ok=True)
    bundle = json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    bundle_path = output_dir / "capabilities.json"
    bundle_path.write_bytes(bundle)
    bundle_sha256 = hashlib.sha256(bundle).hexdigest()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip())
    manifest = {
        "contract_version": "2.0.0",
        "owner": "mdr",
        "package_version": tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"],
        "git_revision": revision,
        "worktree_dirty": dirty,
        "capability_count": len(records),
        "capabilities_sha256": bundle_sha256,
        "schema_sha256": hashlib.sha256(schema_path.read_bytes()).hexdigest(),
    }
    manifest_path = output_dir / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (output_dir / "SHA256SUMS").write_text(
        f"{bundle_sha256}  capabilities.json\n"
        f"{hashlib.sha256(manifest_path.read_bytes()).hexdigest()}  release-manifest.json\n",
        encoding="ascii",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(export(args.output_dir), indent=2))


if __name__ == "__main__":
    main()
