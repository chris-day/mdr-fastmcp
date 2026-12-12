# MDR native capability release 1.0.0

This is an upstream `mdr-fastmcp` interface release for downstream integration. It does not change `proxy-fastmcp`. The release is represented by the source tree and [versioned artifacts](../artifacts/mdr-capability-v1.0.0/mcp-interface-v1.0.0.json); no Git tag, deployment or external publication is implied.

## Native interface

`list_diagrams`, `search_diagrams`, `get_diagram`, `parse_diagram`, `validate_diagram`, `get_original_diagram`, `compare_diagram_narrative`, `get_diagram_provenance`, and `get_inventory_summary` are read-only MCP tools. `resolve_section` resolves new persistent section IDs. The expected proxy names are the native names prefixed with `mdr_`; proxy routing remains downstream work. [MCP discovery](../artifacts/mdr-capability-v1.0.0/mcp-interface-v1.0.0.json) contains input and generated output schemas; [the response schema](../contracts/mdr-capability-v1.0.0.schema.json) constrains the richer result records.

`list_diagrams` and `search_diagrams` use a default page size of 50 and maximum 200. The cursor binds the current snapshot and all filters. `next_cursor: null` means the requested result set is exhausted; `complete: true` means the index returned a consistent full result set. `STALE_SNAPSHOT`, `STALE_CURSOR`, and `INVALID_CURSOR` are errors. Consumers should restart pagination after a stale cursor. `DIAGRAM_NOT_FOUND_OR_STALE` and `DIAGRAM_REVISION_UNAVAILABLE` never substitute another diagram or revision.

`diagram_id`, `section_id`, and `document_id` are persistent UUID-backed logical IDs held in the SQLite identity registry. `diagram_revision` is a SHA-256 of exact raw PlantUML. `snapshot_id` is a SHA-256 of the sorted document content manifest and extraction version. `source_revision` is the configured collection label and may remain constant while content changes. `publication_release` is a best-effort filename-derived label and is nullable. `observed_section_row_id` is a generation-scoped locator, not logical identity. Historical row IDs 1569 and 1570 were not recoverable from the available index and have no fabricated aliases. New row IDs never reuse deleted values after migration. Existing `mdr:v1` source-qualified IDs are owned by the proxy; this upstream does not decode or assert them.

Original images are **UNAVAILABLE** from this Markdown index because DOCX-to-Markdown conversion did not retain an image-to-diagram asset manifest. `get_original_diagram` returns an explicit descriptor with no bytes or checksum. Raw PlantUML is derived documentary evidence. Fidelity and semantic correctness remain `NOT_ASSESSED` unless separate evidence is recorded. `parse_diagram` conservatively extracts sequence actors, participants, arrows and fragments. Unsupported syntax is marked partial. `compare_diagram_narrative` returns source-local lexical candidates and a narrow documented initiator-direction conflict; it does not assert Ecore identity.

`validate_diagram` invokes local PlantUML **1.2026.2** under `PLANTUML_SECURITY_PROFILE=SANDBOX` with a ten-second timeout after rejecting untrusted directives. If this pinned renderer is absent, the result remains `NOT_ASSESSED`. `VALID` indicates syntax accepted by that renderer only. The inventory export retains static `NOT_ASSESSED` statuses; the separate [exhaustive syntax validation result](../artifacts/mdr-capability-v1.0.0/syntax-validation-v1.0.0.json) records renderer findings against the same immutable snapshot: **937 valid, 186 invalid, 1 unsupported**. Consumers can join the sidecar by `diagram_id` and verify `diagram_revision`; the source inventory and sidecar share the same snapshot ID.

## Compatibility and migration

The four prior MDR read tools remain: `list_mdrs`, `search_mdr`, `read_section`, `read_mdr`, and their existing arguments and return types. Their outputs add `document_id`, `persistent_section_id`, `snapshot_id`, or `msg_ids_scope` where applicable. `msg_ids_scope: DOCUMENT` prevents document-wide IDs from being read as exact section assertions. `reindex_mdrs` is removed from the public MCP inventory because it mutates the index; local operators use `.venv/bin/python -m mdr_fastmcp.admin --config config-mdr.toml`. Downstream consumers must not advertise or route the retired public administrative tool. This is an intentional management interface break for access control.

Before migrating an existing index, stop the server and copy the SQLite database and any `-wal`/`-shm` siblings while quiescent. Run the local reindex command. The schema migration and reindex are transactional; a failure leaves the prior committed snapshot. For rollback, stop the server and restore the saved SQLite files as a set. New logical IDs require preserving the migrated DB registry across deployments. A fresh database creates a new identity universe; it must not be substituted while consumers retain the old IDs. Do not treat old row IDs as aliases unless historical evidence can be verified.

## Reproduction

```bash
.venv/bin/python -m mdr_fastmcp.admin --config config-mdr.toml
.venv/bin/python scripts/export-capability.py --config config-mdr.toml --output artifacts/mdr-capability-v1.0.0
.venv/bin/python scripts/validate-inventory.py --inventory artifacts/mdr-capability-v1.0.0/mdr-plantuml-inventory-v1.0.0.json --output artifacts/mdr-capability-v1.0.0/syntax-validation-v1.0.0.json
.venv/bin/pytest -q tests/test_mdr12.py
.venv/bin/pytest -q
```

For an isolated rebuild, add `--db /tmp/mdr-capability-index.db` to the export command and point the local admin command at a configuration whose `mdr.db_path` is that isolated database. The export refuses source/index manifest disagreement. The JSON inventory retains exact raw blocks; CSV is a flattened index; Markdown includes every indexed document, including documents with zero diagrams.

## Design decisions

These decisions are implemented locally and are not recorded as owner-approved. MDR owns extraction and logical identity; the proxy consumes the versioned interface. Persistent registry IDs provide continuity for exact content and unambiguous edits; competing same-heading/same-content matches receive explicit `AMBIGUOUS` registry status and new IDs. No speculative alias is minted for historical numeric IDs. Content revision, configured collection label, publication label and snapshot digest are separate fields. Cursor pagination binds snapshot and filters. A pinned local PlantUML renderer checks syntax; source fidelity is assessed separately. Original assets remain unavailable until conversion records verified asset linkage. Public MCP methods are read-only; local CLI owns index mutation.

Known limits: the domain is `UNKNOWN` where no source-backed mapping exists; no original image comparison is possible; type classification is rule-based and ambiguous cases stay `mixed` or `unknown`; full PlantUML AST coverage is not claimed. The release is suitable for downstream contract integration with these explicit states. Proxy forwarding, connector discovery and end-to-end compatibility still require verification in their owning repository.
