# ADR-MDR-001: Native documentary identity and diagram capability

**Status:** Implemented locally; not formally owner approved. **Version:** 1.0.0. **Evidence:** `tests/test_mdr12.py`, `tests/test_contract_v1.py`, and `artifacts/mdr-capability-v1.0.0/verification-v1.0.0.json`.

## Ownership and persistent identity

MDR owns document, section and diagram records. The alternative was to derive IDs in the proxy or use SQLite row IDs. A persistent SQLite registry with UUID-backed logical IDs was chosen so the proxy can forward stable source identity without duplicating parsing. Exact content matches and unambiguous edits preserve IDs. Competing matches are marked `AMBIGUOUS` and receive new IDs. This needs the migrated registry to be backed up and moved with the index. Historical row IDs without verified evidence have no invented aliases. No registered URN namespace is claimed.

## Revision and completeness

Content SHA-256, configured collection label, filename-derived publication label, extraction version and index snapshot digest are distinct. The alternative was to rely on the configured `source_revision`, which remained unchanged across observed row-ID drift. A sorted content manifest digest binds pagination and exported evidence to the actual corpus. Cursors include filters and snapshot; stale cursors fail. The indexer commits file, section, diagram, registry and snapshot changes in one transaction. Source/index mismatches abort export.

## Extraction, classification and validation

A Markdown fence scanner preserves exact raw PlantUML and flags unclosed fences and multi-unit blocks. A conservative rule parser extracts supported sequence structures and retains unknown, mixed, and partial states. Full AST or inferred business semantics were rejected because neither is established by the installed tooling. PlantUML 1.2026.2 checks syntax under its `SANDBOX` security profile after untrusted directive prechecks. Syntax validity does not imply semantic correctness or original-image fidelity. The corpus syntax sidecar records 937 valid, 186 invalid and 1 unsupported block; source files were left unchanged.

## Original assets and provenance

The Markdown index has no verified link from converted PlantUML to original DOCX images. The alternative was to infer an image from nearby position or filename. `get_original_diagram` therefore returns `UNAVAILABLE` with no fabricated bytes or checksum. Provenance distinguishes source Markdown, derived PlantUML, configured source label and extraction version. Curated variants are not asserted as original source. Future asset support requires a converter-produced manifest with media type, checksum, document and diagram linkage and an access policy.

## Public capability and administration

New native diagram tools are read-only. The old public `reindex_mdrs` tool was removed because it could mutate the index for any MCP caller; local CLI maintenance replaces it. This is an intentional public management break. The proxy must remove any stale advertised administrative route and forward only the documented read tools with the `mdr_` prefix. Local contract tests and direct upstream smoke tests verify the native inventory; proxy and connector compatibility remain downstream gates.
