# Tools reference

All five tools are available through the MCP endpoint. `rel_path` uses forward slashes relative to `mdr_dir`.

| Tool | Arguments | Return |
| --- | --- | --- |
| `list_mdrs` | `business_area?: str` | File rows with `rel_path`, `doc_title`, comma-separated `msg_ids`, `source_revision`. Business area matches the first path directory, ignoring case. |
| `search_mdr` | `query: str`, `msg_id?: str`, `limit?: int` | Ranked section rows with `section_id`, path/title/ID/heading metadata, `snippet`, `rank`, `source_revision`, `citation_url`. Lower rank is better. |
| `read_section` | `section_id: int` | Full section Markdown in `content` plus metadata and `citation_url`, or a not-found message. |
| `read_mdr` | `rel_path: str` | Full UTF-8 Markdown file or a clear invalid-path/not-found message. |
| `reindex_mdrs` | none | `total_files`, `updated`, and `deleted` counts. |

Search uses SQLite FTS5 query syntax and defaults to `retrieval.default_limit`; at most 100 results are returned. The optional `msg_id` filter matches a full identifier exactly and ignores case. The file list is sorted by relative path.

`reindex_mdrs` runs the directory sync in the single server worker. Other requests may wait until a large sync finishes.

A citation URL looks like `https://starlord.perdl.com:8446/mdr/payments/example.md?section=17`. It returns the cited Markdown chunk. The same route without `section` returns the full file. Section IDs remain stable on an unchanged sync, but changing a file can replace its sections and invalidate old section URLs.
