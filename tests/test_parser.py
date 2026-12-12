from mdr_fastmcp.parser import parse_markdown


def test_headings_ids_and_tables() -> None:
    text = (
        "Preamble pacs.008.001.08\n"
        "# Main title\n"
        "Intro\n"
        "## 2. Scope\n"
        "| A | B |\n|---|---|\n| x | y |\n"
        "### 2.1 Background\n"
        "Also PACS.008.001.08 and camt.053\n"
    )
    sections = parse_markdown(text, "fallback", 1000)
    assert sections[0].heading_path == ""
    assert sections[1].doc_title == "Main title"
    assert sections[2].heading_path == "Main title > 2. Scope"
    assert "| x | y |" in sections[2].content
    assert sections[3].heading_path == "Main title > 2. Scope > 2.1 Background"
    assert all(s.msg_ids == "camt.053,pacs.008.001.08" for s in sections)


def test_chunking_preserves_content_and_limit() -> None:
    text = "# Heading\n" + "| A | B |\n|--|--|\n" + ("x" * 31) + "\nlast\n"
    sections = parse_markdown(text, "fallback", 20)
    assert len(sections) > 1
    assert all(len(s.content) <= 20 for s in sections)
    assert "".join(s.content for s in sections) == text
    assert all(s.heading_path == "Heading" for s in sections)


def test_chunking_keeps_plantuml_fences_together() -> None:
    diagram = "```plantuml\n@startuml\nA -> B: hello\n@enduml\n```\n"
    text = "# Heading\n" + "x" * 30 + "\n" + diagram + "after\n"

    sections = parse_markdown(text, "fallback", 60)

    assert "".join(section.content for section in sections) == text
    assert all(len(section.content) <= 60 for section in sections)
    assert any(diagram in section.content for section in sections)
