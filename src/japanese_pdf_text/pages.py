"""The text embedded in a PDF, page by page.

Some fonts, often those of headings and figures, have no ToUnicode map. PyMuPDF then returns the
Adobe-Japan1 CID of a character in place of its Unicode code point. A font counts as one of these on
a page when more than 5% of its characters there have code points that Japanese documents do not
use. In such a font, characters below U+3000 are taken as CIDs and mapped back with Adobe-Japan1-UCS2.
"""

import gzip
import re
import unicodedata
from collections import defaultdict
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import NamedTuple

import pymupdf

# Code points common in Japanese documents: ASCII, Latin-1, symbols (U+2000 to U+2BFF), U+3000 and up
PLAIN = ((0x20, 0x7F), (0xA0, 0x100), (0x2000, 0x2C00), (0x3000, 0x110000))
CID_FONT_SHARE = 0.05
HEX = re.compile(r"<([0-9a-fA-F]+)>")

# Without images: returning them makes a single page of some PDFs use more than 10 GB of memory
TEXT_FLAGS = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES


class Page(NamedTuple):
    page: int  # 1 for the first page of the PDF
    label: str | None  # the page number printed on the page
    text: str  # normalized with NFKC
    cid_repaired_chars: int  # characters mapped back from a CID


def parse_cid_map(text: str) -> dict[int, str]:
    """CID to character, from the bfchar and bfrange sections of a CMap."""
    table: dict[int, str] = {}
    section = None
    for line in text.splitlines():
        if line.endswith(("beginbfchar", "beginbfrange")):
            section = line.split()[-1]
            continue
        if line.startswith("end"):
            section = None
            continue
        values = HEX.findall(line)
        if section == "beginbfchar" and len(values) == 2:
            table[int(values[0], 16)] = bytes.fromhex(values[1]).decode("utf-16-be")
        elif section == "beginbfrange" and len(values) == 3:
            first, last = int(values[0], 16), int(values[1], 16)
            start = bytes.fromhex(values[2]).decode("utf-16-be")
            for offset in range(last - first + 1):
                table[first + offset] = start[:-1] + chr(ord(start[-1]) + offset)
    table.pop(0, None)
    return table


@cache
def adobe_japan1() -> dict[int, str]:
    packed = files(__package__).joinpath("Adobe-Japan1-UCS2.gz").read_bytes()
    return parse_cid_map(gzip.decompress(packed).decode("ascii"))


def is_plain(code: int) -> bool:
    return code in (9, 10, 13) or any(low <= code < high for low, high in PLAIN)


def cid_fonts(lines: list[list[dict]]) -> set[str]:
    """Names of the fonts whose characters come back as CIDs."""
    codes = defaultdict(list)
    for spans in lines:
        for span in spans:
            codes[span["font"]] += [ord(c["c"]) for c in span["chars"]]
    return {font for font, cs in codes.items() if sum(not is_plain(c) for c in cs) > CID_FONT_SHARE * len(cs)}


def page_text(page: pymupdf.Page, cid_map: dict[int, str]) -> tuple[str, int]:
    """The text of a page, and how many of its characters were mapped back from a CID."""
    lines = [
        line["spans"]
        for block in page.get_text("rawdict", flags=TEXT_FLAGS)["blocks"]
        for line in block.get("lines", [])
    ]
    fonts = cid_fonts(lines) if cid_map else set()

    def is_cid(span: dict, c: dict) -> bool:
        return span["font"] in fonts and ord(c["c"]) < 0x3000

    def char(span: dict, c: dict) -> str:
        return cid_map.get(ord(c["c"]), "") if is_cid(span, c) else c["c"]

    text = "\n".join("".join(char(span, c) for span in spans for c in span["chars"]) for spans in lines)
    repaired = sum(is_cid(span, c) for spans in lines for span in spans for c in span["chars"])
    return unicodedata.normalize("NFKC", text), repaired


def read_pages(source: Path | str | bytes, *, repair_cids: bool = True) -> list[Page] | None:
    """The embedded text of each page. None when it is not a PDF, is broken, or needs a password.

    source is a path or the bytes of the PDF. Pass repair_cids=False for a PDF that is not in
    Japanese: a short run of accented letters can look like CIDs.
    """
    cid_map = adobe_japan1() if repair_cids else {}
    where = {"stream": source} if isinstance(source, bytes) else {"filename": source}
    try:
        with pymupdf.open(**where, filetype="pdf") as document:
            if not document.is_pdf or document.needs_pass:
                return None
            return [
                Page(number, page.get_label() or None, *page_text(page, cid_map))
                for number, page in enumerate(document, 1)
            ]
    except (pymupdf.FileDataError, pymupdf.EmptyFileError):
        return None
