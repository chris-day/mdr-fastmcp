# MDR capability metadata contract 2.0.0

The [capability records](../capabilities.json) describe the 21 public native MCP tools owned by `mdr-fastmcp`. Their immutable UUID URNs come from the v2.0.0 remediation seed. The [Draft 2020-12 schema](../capability.schema.json) validates each record. `native` is the exact name advertised by MDR `tools/list`; the `mdr_` prefix belongs to proxy routes and is not part of this server's tool names. All records have documentary authority and no cross-provider dependency. Administrative index and validation operations remain local commands, outside MCP.

The records are metadata for discovery. Native MCP input and output schemas, descriptions and annotations remain the source of truth for invocation. The release exporter compares record names with local registrations, rejects malformed or duplicate IDs and writes `capabilities.json`, `release-manifest.json` and `SHA256SUMS` to the chosen output directory. The manifest records the package version, source Git revision, dirty-worktree flag and SHA-256 digests. A downstream proxy should pin a reviewed bundle digest and join it to its own observed `tools/list` by owner and exact native name; a manifest alone does not prove a live server runs that revision.

```bash
.venv/bin/python scripts/export-v2-capabilities.py --output-dir /path/to/evidence/mdr
sha256sum --check /path/to/evidence/mdr/SHA256SUMS
.venv/bin/python -m pytest -q
.venv/bin/zensical build --clean
```

`validate_diagram` checks indexed PlantUML syntax and reports documentary assessment status. It does not establish semantic correctness or fidelity to the original Word image. The parser reports unsupported or partial constructs explicitly. Raw extracted PlantUML, document and section occurrence IDs, revisions, source line spans and citations remain available. This Markdown index has no verified DOCX image-to-diagram linkage, so `get_original_diagram` reports `UNAVAILABLE` rather than substituting derived PlantUML bytes. A separate verified asset manifest would be needed before original image retrieval could be claimed. Unsupported PlantUML includes, imports and unsafe directives are blocked from renderer validation. Image formats not converted into Markdown PlantUML remain outside the diagram inventory.

The v1.1.0 process and diagram inventory contract still describes evidence fields and pagination. This metadata release does not change those tool responses or create a service. Roll back this metadata by restoring the previously approved bundle and digest in the consumer; preserve the SQLite identity registry when rolling back a server revision so persistent occurrence IDs remain valid.
