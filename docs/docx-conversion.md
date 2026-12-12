# DOCX conversion

The `mdr-docx-to-md` command converts Word documents to Markdown. Mammoth reads the DOCX, MarkItDown converts its HTML to Markdown, and a vision-capable model turns diagrams into fenced PlantUML blocks. Images classified as `SKIP` are removed. Reviewed Cash Deposit and Cash Withdrawal illustrations have exact-image overrides so they remain PlantUML on later conversions.

Install the converter in the project virtual environment, set an API key for images without a curated override, and run:

```bash
.venv/bin/python -m pip install -e '.[convert]'
export OPENAI_API_KEY=your-key
.venv/bin/mdr-docx-to-md /path/to/document.docx --output-dir /path/to/markdown
```

Without a source argument, the command converts the `.docx` files in `input_docs/` and writes to `output_md/`. Use `--model` to select another vision-capable model, or `--skip-images` to remove images without calling an API. To make converted files searchable through the server, write them inside the configured `mdr.mdr_dir` and `mdr.allowed_roots`, then run `.venv/bin/python -m mdr_fastmcp.admin --config config.toml` or restart the server. The server returns PlantUML as Markdown code blocks; visual rendering depends on the viewer.

## Image types in the MDR corpus

The following inventory covers the 65 DOCX files under `/var/software/gitrepos/MDR/docx/` on 12 December 2026. Counts are embedded media entries, including alternatives that Mammoth does not select; they are not counts of model calls or successful diagram conversions.

| Type | Count | Converter path |
| --- | ---: | --- |
| PNG | 846 | Direct, including 7 `.tmp` files confirmed to contain PNG data |
| JPEG | 75 | Direct |
| EMF | 451 | `metafile-render`, with Inkscape fallback |
| WMF | 70 | `metafile-render`, with Inkscape fallback |
| TIFF | 6 | Pillow to PNG; all six are single-frame |
| JPEG XR (`.wdp`) | 3 | Not selected by Mammoth; PNG alternatives are used |
| SVG | 1 | Not selected by Mammoth; a PNG alternative is used |

The JPEG XR and SVG entries are embedded alternatives in the current files. If a future DOCX exposes either type without a PNG alternative, the converter will report an unsupported image type. Multi-frame TIFFs also stop conversion rather than silently dropping frames.
