"""Convert DOCX files to Markdown, translating diagram images to PlantUML."""

from __future__ import annotations

import argparse
import io
import os
import re
import tempfile
import uuid
from pathlib import Path


PLANTUML_PROMPT = """Analyze this image.
- If it is a diagram (sequence, class, activity, flowchart, architecture, component, state, ER, or use case), convert it into valid PlantUML code. Output ONLY a fenced ```plantuml code block starting with @startuml and ending with @enduml.
- If it is NOT a diagram (e.g., a company logo, decorative icon, or photo), output ONLY the word: SKIP
"""

_PLANTUML_BLOCK = re.compile(
    r"```plantuml\s*\n@startuml\b[\s\S]*?\n@enduml\s*\n?```",
    re.IGNORECASE,
)


def _diagram_block(description: str, source: Path) -> str:
    """Return the fenced diagram, or an empty string for an explicit SKIP."""
    # MarkItDown prefixes the model reply with '# Description:'.
    reply = description.split("# Description:", 1)[-1].strip()
    if reply == "SKIP":
        return ""
    block = _PLANTUML_BLOCK.search(reply)
    if block is None:
        raise ValueError(f"Image in {source} produced neither SKIP nor a PlantUML block")
    return block.group(0)


def convert_docx_to_markdown(
    docx_path: Path,
    output_path: Path,
    *,
    model: str = "gpt-4o",
    skip_images: bool = False,
    md_vision=None,
    md_html=None,
) -> None:
    """Convert a DOCX file, replacing diagram images with PlantUML blocks."""
    import mammoth
    from markitdown import MarkItDown, StreamInfo

    md_html = md_html or MarkItDown()
    blocks: dict[str, str] = {}

    def handle_image(image):
        nonlocal md_vision
        token = f"MDRPLANTUML{uuid.uuid4().hex}"
        if skip_images:
            blocks[token] = ""
            return {"alt": token}

        mime_type = image.content_type.lower()
        if mime_type not in {"image/png", "image/jpeg"}:
            raise ValueError(f"Unsupported image type {mime_type!r} in {docx_path}")
        if md_vision is None:
            from openai import OpenAI

            if not os.environ.get("OPENAI_API_KEY"):
                raise ValueError(
                    "OPENAI_API_KEY is required for image conversion; "
                    "set it or use --skip-images"
                )
            md_vision = MarkItDown(
                llm_client=OpenAI(), llm_model=model, llm_prompt=PLANTUML_PROMPT
            )

        suffix = ".jpg" if mime_type == "image/jpeg" else ".png"
        with image.open() as image_stream, tempfile.NamedTemporaryFile(suffix=suffix) as temp:
            temp.write(image_stream.read())
            temp.flush()
            description = md_vision.convert(temp.name).text_content

        blocks[token] = _diagram_block(description, docx_path)
        return {"alt": token}

    with docx_path.open("rb") as docx_file:
        html = mammoth.convert_to_html(
            docx_file, convert_image=mammoth.images.img_element(handle_image)
        ).value

    # Mammoth emits images without a src. Convert each to plain text before
    # MarkItDown sees the HTML, since HTML-to-Markdown may discard empty images.
    for token in blocks:
        pattern = rf'<img\b[^>]*\balt="{token}"[^>]*>'
        html, count = re.subn(pattern, token, html)
        if count != 1:
            raise ValueError(f"Could not locate image placeholder in {docx_path}: {token}")

    markdown = md_html.convert_stream(
        io.BytesIO(html.encode("utf-8")), stream_info=StreamInfo(extension=".html")
    ).text_content
    for token, block in blocks.items():
        if token not in markdown:
            raise ValueError(f"Image placeholder lost during HTML conversion: {token}")
        markdown = markdown.replace(token, f"\n\n{block}\n\n" if block else "")

    markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip() + "\n"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Set OPENAI_API_KEY for image conversion. OPENAI_BASE_URL is supported "
        "for OpenAI-compatible services. Use --skip-images to work without a key.",
    )
    parser.add_argument(
        "source", nargs="?", type=Path, help="DOCX file or directory (default: input_docs)"
    )
    parser.add_argument("--input-dir", type=Path, help="Input directory (legacy option)")
    parser.add_argument("--output-dir", type=Path, default=Path("output_md"))
    parser.add_argument("--output", type=Path, help="Markdown output path for one DOCX file")
    parser.add_argument("--model", default="gpt-4o", help="Vision-capable OpenAI model")
    parser.add_argument(
        "--skip-images", action="store_true", help="Remove all images without calling an API"
    )
    args = parser.parse_args(argv)

    if args.source is not None and args.input_dir is not None:
        parser.error("choose a source or --input-dir, not both")
    source = args.source or args.input_dir or Path("input_docs")
    if source.is_file():
        if source.suffix.lower() != ".docx":
            parser.error(f"input file must be a .docx file: {source}")
        docx_files = [source]
    elif source.is_dir():
        if args.output is not None:
            parser.error("--output requires a single DOCX file")
        docx_files = sorted(
            path for path in source.glob("*.docx") if not path.name.startswith("~$")
        )
    else:
        parser.error(f"input file or directory does not exist: {source}")

    if not docx_files:
        print(f"No .docx files found in {source.resolve()}")
        return

    for docx_path in docx_files:
        output_path = args.output or args.output_dir / f"{docx_path.stem}.md"
        print(f"Converting: {docx_path.name} -> {output_path.name}", flush=True)
        try:
            convert_docx_to_markdown(
                docx_path, output_path, model=args.model, skip_images=args.skip_images
            )
        except ValueError as exc:
            parser.exit(1, f"error: {exc}\n")
    print("Done.")


if __name__ == "__main__":
    main()
