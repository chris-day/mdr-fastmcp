"""Parse MarkItDown Markdown into bounded search sections."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass


MESSAGE_ID = re.compile(r"\b([a-z]{4}\.\d{3}(?:\.\d{3}\.\d{2})?)\b", re.IGNORECASE)
HEADING = re.compile(r"^(#{1,4})[ \t]+(.+?)[ \t]*\r?\n?$")


@dataclass(frozen=True)
class ParsedSection:
    doc_title: str
    msg_ids: str
    heading_path: str
    content: str


def _chunk_units(content: str) -> Iterator[str]:
    """Keep complete PlantUML fences together when chunking Markdown."""
    diagram_lines: list[str] = []
    for line in content.splitlines(keepends=True):
        if diagram_lines:
            diagram_lines.append(line)
            if line.strip() == "```":
                yield "".join(diagram_lines)
                diagram_lines = []
        elif line.strip().casefold() == "```plantuml":
            diagram_lines = [line]
        else:
            yield line
    if diagram_lines:
        yield "".join(diagram_lines)


def _chunks(content: str, maximum: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in _chunk_units(content):
        while line:
            room = maximum - len(current)
            if room == 0:
                chunks.append(current)
                current = ""
                room = maximum
            if len(line) <= room:
                current += line
                break
            if current and len(line) <= maximum:
                chunks.append(current)
                current = ""
                continue
            current += line[:room]
            line = line[room:]
    if current:
        chunks.append(current)
    return chunks


def parse_markdown(text: str, stem: str, max_chunk_chars: int) -> list[ParsedSection]:
    if max_chunk_chars <= 0:
        raise ValueError("max_chunk_chars must be positive")
    ids = ",".join(sorted({match.group(1).lower() for match in MESSAGE_ID.finditer(text)}))
    lines = text.splitlines(keepends=True)
    title = stem
    for line in lines:
        match = HEADING.match(line)
        if match and len(match.group(1)) == 1:
            title = match.group(2).strip().rstrip("#").rstrip()
            break
    sections: list[tuple[str, str]] = []
    stack: list[str] = []
    current_path = ""
    current_lines: list[str] = []
    for line in lines:
        match = HEADING.match(line)
        if match:
            if current_lines and "".join(current_lines).strip():
                sections.append((current_path, "".join(current_lines)))
            level = len(match.group(1))
            heading = match.group(2).strip().rstrip("#").rstrip()
            stack = stack[: level - 1]
            stack.append(heading)
            current_path = " > ".join(stack)
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_lines and "".join(current_lines).strip():
        sections.append((current_path, "".join(current_lines)))
    return [
        ParsedSection(title, ids, heading_path, chunk)
        for heading_path, content in sections
        for chunk in _chunks(content, max_chunk_chars)
    ]
