# japanese-pdf-text

Read the text of Japanese PDFs page by page. Text that comes out garbled because a font has no Unicode map is repaired, and pages without text (scans, outlined slides) are read with OCR.

```bash
pip install "japanese-pdf-text[ocr]"
```

## Use

```python
from japanese_pdf_text import read_pages, transcribe

pages = read_pages("report.pdf")        # embedded text; None if broken or password-protected
rows = transcribe("report.pdf", pages)  # OCR for the pages whose text is unreadable
rows[0]["text"], rows[0]["transcription"]  # transcription is "pdf" or "ocr"
```

Without the `ocr` extra, `read_pages` works and `transcribe` works as long as no page needs OCR.

Each row of `transcribe` has:

- `page`: 1 for the first page of the PDF
- `page_label`: the page number printed on the page
- `text`: normalized with NFKC
- `transcription`: `pdf` for embedded text, `ocr` for text read by OCR
- `cid_repaired_chars`: characters repaired because their font has no Unicode map

Pass `repair_cids=False` to `read_pages` for a PDF that is not in Japanese.

## Many PDFs

PyMuPDF does not work across threads. `Readers` runs the work in one process per CPU, limits the memory of each process on Linux, and starts again when a process dies.

```python
from japanese_pdf_text import Readers, read_pages, transcribe

if __name__ == "__main__":
    with Readers() as run:
        (pages,) = run(read_pages, [("report.pdf",)])
        rows = transcribe("report.pdf", pages, run)
```

`Readers(deadline=time.monotonic() + 3600)` raises `TimeoutError` for work that is not done in an hour.

## Licenses

This package is MIT. It bundles Adobe-Japan1-UCS2 (BSD-3-Clause, Adobe) and depends on:

- PyMuPDF: AGPL-3.0 or a commercial license from Artifex
- NDLOCR-Lite (the `ocr` extra): CC BY 4.0, National Diet Library
