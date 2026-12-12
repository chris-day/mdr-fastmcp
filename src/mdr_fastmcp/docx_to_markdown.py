"""Convert DOCX files to Markdown, translating diagram images to PlantUML."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from .curated_diagrams import CURATED_DIAGRAMS


PLANTUML_PROMPT = """Analyze this image.
- If it communicates a relationship, direction, transfer, or process between labeled roles or entities, treat it as a diagram even if it uses pictograms or looks like an infographic. Also convert sequence, class, activity, flowchart, architecture, component, state, ER, and use-case diagrams. Preserve the labels and arrow direction; do not invent extra steps.
- For a diagram, output ONLY a fenced ```plantuml code block starting with @startuml and ending with @enduml.
- For a standalone logo, decorative icon, photo, or blank image with no meaningful relationships, output ONLY the word: SKIP.
"""

_PLANTUML_BODY = re.compile(
    r"(?im)^[ \t]*@startuml\b[^\n]*\n[\s\S]*?^[ \t]*@enduml\b",
)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_METAFILE_MIME_TYPES = {"image/x-emf", "image/emf", "image/x-wmf", "image/wmf"}


def _rasterize_tiff(data: bytes, docx_path: Path) -> bytes:
    """Convert a single-frame TIFF to a PNG accepted by vision models."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.n_frames != 1:
                raise ValueError(
                    f"Multi-frame TIFF image in {docx_path} has {image.n_frames} frames"
                )
            frame = ImageOps.exif_transpose(image)
            mode = "RGBA" if "A" in frame.getbands() or "transparency" in frame.info else "RGB"
            with io.BytesIO() as output:
                frame.convert(mode).save(output, format="PNG")
                return output.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"Could not decode TIFF image in {docx_path}: {exc}") from exc


def _rasterize_with_inkscape(data: bytes, mime_type: str, docx_path: Path) -> bytes:
    """Use Inkscape when the portable metafile renderer rejects an image."""
    inkscape = shutil.which("inkscape")
    if inkscape is None:
        raise ValueError(
            f"Cannot render {mime_type} image in {docx_path}: "
            "install Inkscape for the fallback renderer"
        )

    suffix = ".wmf" if "wmf" in mime_type else ".emf"
    with tempfile.TemporaryDirectory(prefix="mdr-metafile-") as temp_dir:
        directory = Path(temp_dir)
        source = directory / f"image{suffix}"
        output = directory / "image.png"
        source.write_bytes(data)
        environment = os.environ.copy()
        environment.pop("OPENAI_API_KEY", None)
        environment["XDG_CONFIG_HOME"] = temp_dir
        environment["XDG_CACHE_HOME"] = temp_dir
        try:
            result = subprocess.run(
                [
                    inkscape,
                    str(source),
                    "--export-dpi=200",
                    "--export-background=white",
                    "--export-background-opacity=255",
                    f"--export-filename={output}",
                ],
                env=environment,
                capture_output=True,
                text=True,
                timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError(f"Inkscape failed to render {mime_type} in {docx_path}: {exc}") from exc
        if result.returncode != 0 or not output.is_file():
            details = (result.stderr or result.stdout).strip()[-400:]
            raise ValueError(
                f"Inkscape failed to render {mime_type} in {docx_path}"
                + (f": {details}" if details else "")
            )
        png = output.read_bytes()
        if not png.startswith(_PNG_SIGNATURE):
            raise ValueError(f"Inkscape did not produce PNG for {mime_type} in {docx_path}")
        return png


def _rasterize_metafile(data: bytes, mime_type: str, docx_path: Path) -> bytes:
    """Render an EMF or WMF into PNG bytes for the vision model."""
    from metafile_render import MetafileError, render_metafile

    try:
        result = render_metafile(data, output_format="png")
    except MetafileError as exc:
        try:
            png = _rasterize_with_inkscape(data, mime_type, docx_path)
        except ValueError as fallback_error:
            raise ValueError(
                f"Could not render {mime_type} image in {docx_path}: "
                f"metafile-render: {exc}; {fallback_error}"
            ) from fallback_error
        print(
            f"Warning: metafile-render rejected {mime_type} in {docx_path} "
            f"({exc}); used Inkscape fallback",
            file=sys.stderr,
        )
        return png
    if not result.data.startswith(_PNG_SIGNATURE):
        raise ValueError(f"Metafile renderer did not produce PNG for {docx_path}")
    if result.partial:
        codes = ", ".join(item.code for item in result.diagnostics)
        print(
            f"Warning: partial {mime_type} rendering in {docx_path}"
            + (f" ({codes})" if codes else ""),
            file=sys.stderr,
        )
    return result.data


def _diagram_block(description: str, source: Path, image_number: int, mime_type: str) -> str:
    """Return the fenced diagram, or an empty string for an explicit SKIP."""
    # MarkItDown prefixes the model reply with '# Description:'.
    reply = description.split("# Description:", 1)[-1].strip()
    fence = re.fullmatch(r"```[^\n]*\n(?P<body>[\s\S]*?)\n?```", reply)
    if fence is not None:
        reply = fence.group("body").strip()
    if re.fullmatch(r"SKIP\.?", reply, re.IGNORECASE):
        return ""
    body = _PLANTUML_BODY.search(reply)
    if body is None:
        excerpt = repr(reply[:300]) + ("..." if len(reply) > 300 else "")
        raise ValueError(
            f"Image {image_number} ({mime_type}) in {source} produced neither "
            f"SKIP nor a PlantUML block; model reply: {excerpt}"
        )
    lines = body.group(0).strip().splitlines()
    lines[0] = lines[0].lstrip()
    lines[-1] = lines[-1].lstrip()
    plantuml = "\n".join(lines)
    return f"```plantuml\n{plantuml}\n```"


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
        if mime_type not in {"image/png", "image/jpeg", "image/tiff", *_METAFILE_MIME_TYPES}:
            raise ValueError(f"Unsupported image type {mime_type!r} in {docx_path}")
        with image.open() as image_stream:
            image_bytes = image_stream.read()
        curated = CURATED_DIAGRAMS.get(hashlib.sha256(image_bytes).hexdigest())
        if curated is not None:
            blocks[token] = _diagram_block(curated, docx_path, len(blocks) + 1, mime_type)
            return {"alt": token}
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

        if mime_type in _METAFILE_MIME_TYPES:
            image_bytes = _rasterize_metafile(image_bytes, mime_type, docx_path)
            suffix = ".png"
        elif mime_type == "image/tiff":
            image_bytes = _rasterize_tiff(image_bytes, docx_path)
            suffix = ".png"
        else:
            suffix = ".jpg" if mime_type == "image/jpeg" else ".png"
        with tempfile.TemporaryDirectory(prefix="mdr-image-") as temp_dir:
            image_path = Path(temp_dir) / f"image{suffix}"
            image_path.write_bytes(image_bytes)
            description = md_vision.convert(str(image_path)).text_content

        blocks[token] = _diagram_block(
            description, docx_path, len(blocks) + 1, mime_type
        )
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
