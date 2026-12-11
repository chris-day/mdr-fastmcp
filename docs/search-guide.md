# FTS5 search guide

`search_mdr` accepts SQLite FTS5 `MATCH` expressions. Query text is passed as a parameter; it is not escaped into SQL. The tokenizer keeps dots and hyphens inside terms, but FTS5 query syntax still treats punctuation specially. Quote identifiers and phrases.

Because dots and hyphens are token characters, a word immediately followed by punctuation can be indexed with that punctuation (for example `settlement.`). A plain `settlement` query may not match that token; use a prefix query such as `settlement*` when appropriate.

| Query | Effect |
| --- | --- |
| `"pacs.008.001.08"` | Find the exact message identifier token. |
| `"financial institution"` | Search a phrase. |
| `payment AND settlement` | Require both terms. |
| `payment OR settlement` | Allow either term. |
| `payment NOT settlement` | Require `payment` while excluding `settlement`. |
| `settle*` | Prefix search. |

Use the separate `msg_id` argument when you want an exact document identifier filter. A malformed expression, such as an unmatched quote or parenthesis, produces FTS5 syntax guidance. Blank queries are rejected. Results are ordered by weighted BM25 rank (lower is better), then section ID. The returned snippet highlights matching terms with square brackets; use `read_section` for the full Markdown and tables.
