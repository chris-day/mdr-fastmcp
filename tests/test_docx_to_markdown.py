"""Integration coverage for the DOCX image and HTML conversion path."""

import base64
import hashlib
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
import metafile_render
from PIL import Image

from mdr_fastmcp import docx_to_markdown
from mdr_fastmcp.docx_to_markdown import convert_docx_to_markdown, main


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4"
    "//8/AwAI/AL+Xn9sAAAAAElFTkSuQmCC"
)


def _docx(path: Path, *, images: int, image_type: str = "png", image_data: bytes = _PNG) -> None:
    image_run = """<w:p><w:r><w:drawing><wp:inline>
      <wp:extent cx="914400" cy="914400"/>
      <wp:docPr id="1" name="Picture"/>
      <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
      <pic:pic><pic:nvPicPr><pic:cNvPr id="1" name="image.png"/><pic:cNvPicPr/></pic:nvPicPr>
      <pic:blipFill><a:blip r:embed="rId1"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
      <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>
      <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>
      </a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"""
    document = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<w:body><w:p><w:r><w:t>Example document</w:t></w:r></w:p>'
        + image_run * images
        + "</w:body></w:document>"
    )
    image_content_type = {
        "emf": "image/x-emf",
        "wmf": "image/x-wmf",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(image_type, "image/png")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + f'<Default Extension="{image_type}" ContentType="{image_content_type}"/>'
            + '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            + "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>",
        )
        archive.writestr("word/document.xml", document)
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.{image_type}"/>'
            "</Relationships>",
        )
        archive.writestr(f"word/media/image1.{image_type}", image_data)


class FakeVision:
    def __init__(self, replies):
        self.replies = iter(replies)

    def convert(self, path):
        assert Path(path).read_bytes() == _PNG
        return SimpleNamespace(text_content=next(self.replies))


def test_diagram_and_skipped_image(tmp_path):
    source = tmp_path / "source.docx"
    output = tmp_path / "out" / "source.md"
    _docx(source, images=2)
    vision = FakeVision(
        [
            "# Description:\n```plantuml\n@startuml\nAlice -> Bob: hello\n@enduml\n```",
            "# Description:\nSKIP",
        ]
    )

    convert_docx_to_markdown(source, output, md_vision=vision)

    markdown = output.read_text()
    assert "Example document" in markdown
    assert markdown.count("```plantuml") == 1
    assert "Alice -> Bob: hello" in markdown
    assert "# Description:" not in markdown
    assert "MDRPLANTUML" not in markdown


def test_invalid_vision_reply_does_not_write_output(tmp_path):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1)

    with pytest.raises(ValueError, match=r"Image 1 \(image/png\).*model reply: 'unclear'"):
        convert_docx_to_markdown(
            source, output, md_vision=FakeVision(["# Description:\nunclear"])
        )
    assert not output.exists()


@pytest.mark.parametrize(
    "reply",
    [
        "# Description:\n@startuml\nA -> B\n@enduml",
        "# Description:\n```\n  @startuml\nA -> B\n  @enduml\n```",
        "# Description:\n```plantuml\n@startuml\nA -> B\n@enduml\n```",
    ],
)
def test_plantuml_reply_layouts(tmp_path, reply):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1)

    convert_docx_to_markdown(source, output, md_vision=FakeVision([reply]))

    markdown = output.read_text()
    assert "```plantuml\n@startuml\nA -> B\n" in markdown
    assert "@enduml\n```" in markdown


@pytest.mark.parametrize(
    "reply",
    ["SKIP", "# Description:\n```\nSKIP\n```", "```text\nskip\n```"],
)
def test_skip_reply_layouts(tmp_path, reply):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1)

    convert_docx_to_markdown(source, output, md_vision=FakeVision([reply]))

    assert output.read_text().strip() == "Example document"


def test_text_only_docx_needs_no_api_key(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    source = tmp_path / "input_docs" / "plain.docx"
    source.parent.mkdir()
    _docx(source, images=0)

    main(["--input-dir", str(source.parent), "--output-dir", str(tmp_path / "out")])

    assert (tmp_path / "out" / "plain.md").read_text().strip() == "Example document"


@pytest.mark.parametrize("image_type", ["png", "emf", "wmf"])
def test_single_file_cli_can_skip_images_without_api_key(tmp_path, monkeypatch, image_type):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    source = tmp_path / "source.docx"
    output = tmp_path / "result.md"
    _docx(source, images=1, image_type=image_type)

    main([str(source), "--output", str(output), "--skip-images"])

    assert output.read_text().strip() == "Example document"


@pytest.mark.parametrize("image_type", ["emf", "wmf"])
def test_metafile_is_rendered_before_vision(tmp_path, monkeypatch, image_type):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1, image_type=image_type, image_data=b"metafile bytes")

    def fake_render(data, *, output_format):
        assert data == b"metafile bytes"
        assert output_format == "png"
        return SimpleNamespace(data=_PNG, partial=False, diagnostics=[])

    monkeypatch.setattr(metafile_render, "render_metafile", fake_render)
    vision = FakeVision(["# Description:\n```plantuml\n@startuml\nA -> B\n@enduml\n```"])

    convert_docx_to_markdown(source, output, md_vision=vision)

    assert "A -> B" in output.read_text()


def test_invalid_metafile_stops_without_output(tmp_path):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1, image_type="wmf", image_data=b"invalid metafile")

    with pytest.raises(ValueError, match="Could not render image/x-wmf"):
        convert_docx_to_markdown(source, output, md_vision=FakeVision([]))
    assert not output.exists()


def test_metafile_resource_limit_uses_inkscape_fallback(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1, image_type="wmf", image_data=b"complex metafile")

    def limited_renderer(data, *, output_format):
        assert data == b"complex metafile"
        raise metafile_render.MetafileResourceLimitError("max_clip_operations=64")

    def fake_fallback(data, mime_type, docx_path):
        assert data == b"complex metafile"
        assert mime_type == "image/x-wmf"
        assert docx_path == source
        return _PNG

    monkeypatch.setattr(metafile_render, "render_metafile", limited_renderer)
    monkeypatch.setattr(docx_to_markdown, "_rasterize_with_inkscape", fake_fallback)

    convert_docx_to_markdown(
        source,
        output,
        md_vision=FakeVision(["# Description:\n```plantuml\n@startuml\nA -> B\n@enduml\n```"]),
    )

    assert "A -> B" in output.read_text()
    assert "used Inkscape fallback" in capsys.readouterr().err


def test_missing_inkscape_fallback_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(docx_to_markdown.shutil, "which", lambda command: None)

    with pytest.raises(ValueError, match="install Inkscape"):
        docx_to_markdown._rasterize_with_inkscape(
            b"metafile", "image/x-wmf", tmp_path / "source.docx"
        )


def test_tiff_is_converted_to_png_before_vision(tmp_path):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    with io.BytesIO() as buffer:
        Image.new("RGB", (3, 2), "red").save(buffer, format="TIFF")
        _docx(source, images=1, image_type="tif", image_data=buffer.getvalue())

    class TiffVision:
        def convert(self, path):
            assert Path(path).suffix == ".png"
            with Image.open(path) as image:
                assert image.format == "PNG"
                assert image.size == (3, 2)
                assert image.getpixel((0, 0)) == (255, 0, 0)
            return SimpleNamespace(text_content="# Description:\nSKIP")

    convert_docx_to_markdown(source, output, md_vision=TiffVision())

    assert output.read_text().strip() == "Example document"


def test_curated_diagram_is_used_without_api_call(tmp_path, monkeypatch):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    _docx(source, images=1)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setitem(
        docx_to_markdown.CURATED_DIAGRAMS,
        hashlib.sha256(_PNG).hexdigest(),
        "@startuml\nAlice -> Bob: cash\n@enduml",
    )

    convert_docx_to_markdown(source, output)

    assert "Alice -> Bob: cash" in output.read_text()


def test_multiframe_tiff_is_rejected(tmp_path):
    source = tmp_path / "source.docx"
    output = tmp_path / "source.md"
    with io.BytesIO() as buffer:
        Image.new("RGB", (2, 2), "red").save(
            buffer,
            format="TIFF",
            save_all=True,
            append_images=[Image.new("RGB", (2, 2), "blue")],
        )
        _docx(source, images=1, image_type="tiff", image_data=buffer.getvalue())

    with pytest.raises(ValueError, match="Multi-frame TIFF image"):
        convert_docx_to_markdown(source, output, md_vision=FakeVision([]))
    assert not output.exists()


def test_image_conversion_requires_api_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    source = tmp_path / "source.docx"
    _docx(source, images=1)

    with pytest.raises(SystemExit) as exit_info:
        main([str(source), "--output", str(tmp_path / "result.md")])

    assert exit_info.value.code == 1
    assert "OPENAI_API_KEY is required" in capsys.readouterr().err
