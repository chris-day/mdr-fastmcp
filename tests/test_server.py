from pathlib import Path

import httpx
import pytest
from fastmcp import Client

from mdr_fastmcp.config import AppConfig
from mdr_fastmcp.indexer import sync_directory
from mdr_fastmcp.server import build_mcp, citation_url, resolve_mdr_file


@pytest.mark.asyncio
async def test_all_tools_and_citation_route(cfg: AppConfig) -> None:
    folder = cfg.mdr.mdr_dir / "Payments"
    folder.mkdir()
    file = folder / "a b.md"
    file.write_text("# Payment guide\nUse pacs.008.001.08 for settlement.\n", encoding="utf-8")
    sync_directory(cfg)
    mcp = build_mcp(cfg)
    async with Client(mcp) as client:
        listed = (await client.call_tool("list_mdrs", {})).data
        assert listed[0]["rel_path"] == "Payments/a b.md"
        assert (await client.call_tool("list_mdrs", {"business_area": "payments"})).data == listed
        hits = (await client.call_tool("search_mdr", {"query": '"pacs.008.001.08"'})).data
        assert len(hits) == 1
        assert "[pacs.008.001.08]" in hits[0]["snippet"]
        assert hits[0]["citation_url"] == "https://example.test:8446/mdr/Payments/a%20b.md?section=1"
        assert (await client.call_tool("search_mdr", {"query": "payment", "msg_id": "PACS.008.001.08"})).data
        assert (await client.call_tool("search_mdr", {"query": "payment", "msg_id": "pacs.008"})).data == []
        section = (await client.call_tool("read_section", {"section_id": 1})).data
        assert section["content"].startswith("# Payment guide")
        assert (await client.call_tool("read_mdr", {"rel_path": "Payments/a b.md"})).data == file.read_text()
        assert (await client.call_tool("reindex_mdrs", {})).data["updated"] == 0

    app = mcp.http_app(path=cfg.server.mcp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="https://example.test:8446") as client:
        response = await client.get("/mdr/Payments/a%20b.md?section=1")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert response.text == file.read_text()
        assert (await client.get("/mdr/Payments/a%20b.md?section=999")).status_code == 404


def test_traversal_and_symlink_escape(cfg: AppConfig, tmp_path: Path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("private", encoding="utf-8")
    (cfg.mdr.mdr_dir / "escape.md").symlink_to(outside)
    for bad in ("../outside.md", str(outside), "escape.md"):
        with pytest.raises(ValueError):
            resolve_mdr_file(cfg, bad)
    assert citation_url(cfg, "Payments/a b.md", 4).endswith("/Payments/a%20b.md?section=4")
