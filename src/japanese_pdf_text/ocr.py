"""OCR with NDLOCR-Lite of the National Diet Library, for the pages whose text cannot be read.

Needs the extra: japanese-pdf-text[ocr]
"""

import contextlib
import io
import json
import math
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from functools import cache
from itertools import batched, chain
from pathlib import Path

import pymupdf

from .pages import Page
from .readers import Run, run_here

MIN_CHARS = 20  # a page with fewer characters than this goes to OCR
DPI = 200
MAX_PIXELS = 32_000_000  # A1 at DPI. Larger pages are drawn at a lower resolution
PAGES_PER_JOB = 4  # a page with many tables takes about 20 seconds
LEADERS = re.compile(r"([\W_])\1{2,}")


@cache
def _ndlocr_main() -> Callable[[], object]:
    """The ndlocr-lite command, keeping its models loaded: loading them takes about 10 seconds."""
    import cli
    import ocr as engine

    load_detector, load_recognizer = engine.get_detector, engine.get_recognizer
    detectors, recognizers = {}, {}

    def detector(args):
        if args.det_weights not in detectors:
            detectors[args.det_weights] = load_detector(args)
        return detectors[args.det_weights]

    def recognizer(args, weights_path=None):
        key = weights_path or args.rec_weights
        if key not in recognizers:
            recognizers[key] = load_recognizer(args, weights_path)
        return recognizers[key]

    engine.get_detector, engine.get_recognizer = detector, recognizer
    return cli.main


def _ndlocr(*options: str) -> None:
    main, argv = _ndlocr_main(), sys.argv
    sys.argv = ["ndlocr-lite", *options]
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            main()
    finally:
        sys.argv = argv


def ocr_dpi(width: float, height: float) -> int:
    """The resolution to draw a page of this size (in points) at.

    The image grows with the area of the page, and a page several meters wide would not fit in memory.
    """
    return max(1, min(DPI, int(72 * math.sqrt(MAX_PIXELS / (width * height)))))


def ocr(path: Path | str, numbers: Sequence[int]) -> dict[int, str]:
    """Page number to the text NDLOCR-Lite reads on it."""
    if not numbers:
        return {}
    with tempfile.TemporaryDirectory() as folder:
        images, texts = Path(folder, "images"), Path(folder, "texts")
        images.mkdir()
        texts.mkdir()
        with pymupdf.open(path, filetype="pdf") as document:
            for number in numbers:
                page = document[number - 1]
                page.get_pixmap(dpi=ocr_dpi(page.rect.width, page.rect.height)).save(images / f"{number}.png")
        _ndlocr("--sourcedir", str(images), "--output", str(texts), "--json-only")
        return {
            number: "\n".join(
                line["text"] for block in json.loads((texts / f"{number}.json").read_text())["contents"] for line in block
            )
            for number in numbers
            if (texts / f"{number}.json").exists()
        }


def is_unreadable(text: str) -> bool:
    """Whether a page has almost no text, or text garbled into symbols.

    Repeated symbols, such as the dot leaders of a table of contents, do not count.
    """
    text = LEADERS.sub("", re.sub(r"\s", "", text))
    return len(text) < MIN_CHARS or sum(map(str.isalnum, text)) < len(text) / 2


def transcribe(path: Path | str, pages: Iterable[Page], run: Run = run_here) -> list[dict]:
    """One dict per page: the embedded text, or the text OCR reads when the embedded one is unreadable.

    Pass a Readers as run to use one process per CPU.
    """
    pages = list(pages)
    jobs = [(path, list(part)) for part in batched((p.page for p in pages if is_unreadable(p.text)), PAGES_PER_JOB)]
    read = dict(chain.from_iterable(part.items() for part in run(ocr, jobs)))
    return [
        {
            "page": page.page,
            "page_label": page.label,
            "text": unicodedata.normalize("NFKC", read[page.page]) if read.get(page.page) else page.text,
            "transcription": "ocr" if read.get(page.page) else "pdf",
            "cid_repaired_chars": page.cid_repaired_chars,
        }
        for page in pages
    ]
