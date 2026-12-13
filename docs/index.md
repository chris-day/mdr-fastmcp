# mdr-fastmcp

`mdr-fastmcp` makes ISO 20022 MDR Part 1 Markdown searchable through a FastMCP server. It converts files already produced by MarkItDown into sections, indexes them with SQLite FTS5, and returns direct links to cited Markdown sections.

Start with [Getting Started](getting-started.md), then consult [DOCX Conversion](docx-conversion.md), [Configuration](configuration.md), [Tools Reference](tools-reference.md), the [FTS5 Search Guide](search-guide.md), and the [Business Process capability release](mdr-capability-release-v1.1.0.md).

The example server uses HTTPS on port **8446**. The MCP URL is `https://starlord.perdl.com:8446/mcp`.
