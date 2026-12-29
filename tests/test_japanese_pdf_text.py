import sys
import time

import pymupdf
import pytest

from japanese_pdf_text import Page, Readers, is_unreadable, read_pages, transcribe
from japanese_pdf_text import ocr as ocr_function
from japanese_pdf_text.ocr import DPI, MAX_PIXELS, ocr_dpi
from japanese_pdf_text.pages import TEXT_FLAGS, adobe_japan1, cid_fonts, is_plain, page_text, parse_cid_map
from japanese_pdf_text.readers import memory_share

CMAP = """\
2 beginbfchar
<0001> <0020>
<0010> <4e00>
endbfchar
1 beginbfrange
<0020> <0022> <3042>
endbfrange
"""


def pdf(*texts: str, **options) -> bytes:
    document = pymupdf.open()
    for text in texts:
        document.new_page().insert_text((72, 72), text)
    return document.tobytes(**options)


def test_parse_cid_map():
    assert parse_cid_map(CMAP) == {1: " ", 0x10: "一", 0x20: "あ", 0x21: "ぃ", 0x22: "い"}


def test_bundled_cid_map():
    table = adobe_japan1()
    assert (table[34], table[843]) == ("A", "あ")


@pytest.mark.parametrize(("char", "plain"), [("A", True), ("あ", True), ("※", True), ("ا", False), ("\x05", False)])
def test_is_plain(char, plain):
    assert is_plain(ord(char)) is plain


def test_cid_fonts():
    span = lambda font, text: {"font": font, "chars": [{"c": c} for c in text]}
    assert cid_fonts([[span("ok", "国土交通白書"), span("cid", "ابab")]]) == {"cid"}


def test_images_are_not_extracted():
    page = pymupdf.open().new_page()
    page.insert_text((50, 50), "text")
    page.insert_image((50, 100, 150, 200), pixmap=pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 10, 10)))
    assert [block["type"] for block in page.get_text("rawdict", flags=TEXT_FLAGS)["blocks"]] == [0]
    assert page_text(page, {}) == ("text", 0)


def test_read_pages(tmp_path):
    data = pdf("Page one", "Page two")
    (tmp_path / "file.part").write_bytes(data)
    expected = [Page(1, None, "Page one", 0), Page(2, None, "Page two", 0)]
    assert read_pages(data) == read_pages(tmp_path / "file.part") == expected


def test_repair_can_be_turned_off():
    data = pdf("\xe9\x80\x81")
    assert read_pages(data, repair_cids=False)[0].cid_repaired_chars == 0


def test_pdfs_that_cannot_be_opened():
    locked = pdf("secret", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    assert read_pages(locked) is None
    assert read_pages(b"<html>not a PDF</html>") is None


@pytest.mark.parametrize(
    ("text", "unreadable"),
    [
        ("資料 4", True),
        ("!\"#$%&'()*+ ,-./01 !\"#$%&'()*+", True),
        ("." * 60, True),
        ("我が国の人口は、2008年をピークに減少しています。", False),
        (f"第1章 我が国の人口の動向{'.' * 60} 3\n第2章 地域の取組{'. ' * 60} 12\n第3章 今後の課題{'・' * 60}25", False),
    ],
)
def test_is_unreadable(text, unreadable):
    assert is_unreadable(text) is unreadable


def test_transcribe_reads_only_unreadable_pages():
    pages = [Page(1, "i", "我が国の人口は、2008年をピークに減少しています。", 2), Page(2, None, "", 0), Page(3, None, "", 0)]
    calls = []

    def run(function, jobs):
        calls.append((function, jobs))
        return [{2: "ｽｷｬﾝ"}]

    assert [(row["text"], row["transcription"]) for row in transcribe("a.pdf", pages, run)] == [
        (pages[0].text, "pdf"),
        ("スキャン", "ocr"),
        ("", "pdf"),
    ]
    assert calls == [(ocr_function, [("a.pdf", [2, 3])])]


def test_large_pages_are_drawn_smaller():
    assert ocr_dpi(595, 842) == ocr_dpi(1684, 2384) == DPI
    assert (14400 / 72 * ocr_dpi(14400, 14400)) ** 2 <= MAX_PIXELS


def test_readers_keep_the_order_and_stop_at_the_deadline():
    with Readers() as run:
        assert run(max, [(1, 2), (4, 3)]) == [2, 4]
        run.deadline = time.monotonic()
        with pytest.raises(TimeoutError):
            run(time.sleep, [(1,)])


@pytest.mark.skipif(sys.platform != "linux", reason="RLIMIT_DATA works on Linux only")
def test_a_job_over_the_memory_limit_fails_alone():
    with Readers() as run:
        with pytest.raises(MemoryError):
            run(bytearray, [(2 * memory_share(),)])
        assert run(abs, [(-1,)]) == [1]
