# Tools reference

The legacy read tools, diagram tools and Business Process tools are available through the MCP endpoint. `rel_path` uses forward slashes relative to `mdr_dir`. See the [versioned native contract](mdr-capability-release-v1.1.0.md) for schemas and status semantics.

| Tool | Arguments | Return |
| --- | --- | --- |
| `list_mdrs` | `business_area?: str` | File rows with `rel_path`, `doc_title`, comma-separated `msg_ids`, `source_revision`. Business area matches the first path directory, ignoring case. |
| `search_mdr` | `query: str`, `msg_id?: str`, `limit?: int` | Ranked section rows with `section_id`, path/title/ID/heading metadata, `snippet`, `rank`, `source_revision`, `citation_url`. Lower rank is better. |
| `read_section` | `section_id: int` | Full section Markdown in `content` plus metadata and `citation_url`, or a not-found message. |
| `read_mdr` | `rel_path: str` | Full UTF-8 Markdown file or a clear invalid-path/not-found message. |
| `list_diagrams` and `search_diagrams` | Filters and snapshot-bound cursor | Complete paginated diagram inventory. |
| `list_business_processes` and `search_business_processes` | Document, domain, classification, scope, snapshot and cursor filters; search also takes `query` | Paginated source process occurrences with evidence. |
| `get_business_process` | Persistent process ID; optional process revision | Exact record or explicit stale/not-found error. |
| `get_business_process_hierarchy` | Persistent process ID, direction, depth, limit | Bounded source-local nodes and typed raw-arrow edges. |
| `get_business_process_activities` and `get_business_process_transactions` | Persistent process ID, cursor, limit | Evidence-backed linked items. |
| `get_business_process_inventory_summary` | Optional snapshot ID | Assessed documents, occurrence counts, classifications, scopes and domains. |

Search uses SQLite FTS5 query syntax and defaults to `retrieval.default_limit`; at most 100 results are returned. The optional `msg_id` filter matches a full identifier exactly and ignores case. The file list is sorted by relative path.

Index maintenance is performed through the local `mdr-reindex` command. Offline syntax assessments are imported with `.venv/bin/python -m mdr_fastmcp.admin --config <config.toml> --import-validation <results.json>`.

A legacy citation URL looks like `https://starlord.perdl.com:8446/mdr/payments/example.md?section=17`. It returns the cited Markdown chunk. The same route without `section` returns the full file. Numeric section IDs are generation-scoped locators and are never reused after migration; use `persistent_section_id` and `resolve_section` for logical identity. Diagram citations use `/diagram/{diagram_id}`.
