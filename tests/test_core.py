from __future__ import annotations

import io
import math
import re
from pathlib import Path

import pdfplumber
import pypdfium2
import pytest
from PIL import ImageChops
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.pdf_core import (
    Cut,
    HeaderBand,
    PdfError,
    analyze,
    detect_vlines,
    insert_columns,
    load_pdf,
    main,
)

SAMPLE = Path(__file__).with_name("sample.pdf")
REAL = Path(__file__).with_name("tong-hop-kanji-n2.pdf")  # file thật, nếu có
VLINES = [18.1, 48.0, 150.4, 220.2, 315.2, 575.0]
CUTS = [Cut(220.2, 90), Cut(315.2, 90)]
STRIP = re.compile(
    rb"q (\S+) (\S+) (\S+) (\S+) re W n 1 0 0 1 (\S+) 0 cm /Orig Do Q"
)

FILES = [SAMPLE] + ([REAL] if REAL.exists() else [])


@pytest.fixture(scope="module", params=FILES, ids=lambda p: p.stem)
def source(request: pytest.FixtureRequest) -> Path:
    return request.param


@pytest.fixture(scope="module")
def output(source: Path) -> bytes:
    return insert_columns(source, CUTS)


def visible_rows(data: bytes) -> list[list[str]]:
    """Chữ nhìn thấy theo từng hàng của mỗi trang kết quả.

    pdfplumber bỏ qua clip nên mỗi lần vẽ /Orig cho ra một bản sao toàn bộ chữ.
    Bản sao thứ i chỉ được giữ các ký tự nằm trong hình clip thứ i ghi trong file.
    """
    pages = []
    reader = PdfReader(io.BytesIO(data))
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page, raw in zip(pdf.pages, reader.pages):
            clips = [
                tuple(map(float, m)) for m in STRIP.findall(raw.get_contents().get_data())
            ]
            chars = page.chars
            assert len(chars) % len(clips) == 0
            size = len(chars) // len(clips)
            visible = []
            for i, (x, y, w, h, _) in enumerate(clips):
                for c in chars[i * size : (i + 1) * size]:
                    cx = (c["x0"] + c["x1"]) / 2
                    cy = float(page.height) - (c["top"] + c["bottom"]) / 2
                    if x <= cx < x + w and y <= cy < y + h:
                        visible.append(c)
            pages.append(rows_of(visible))
    return pages


def rows_of(chars: list[dict]) -> list[str]:
    rows: list[list[dict]] = []
    for c in sorted(chars, key=lambda c: (c["top"], c["x0"])):
        if rows and abs(c["top"] - rows[-1][0]["top"]) < 2:
            rows[-1].append(c)
        else:
            rows.append([c])
    return [
        "".join(c["text"] for c in sorted(row, key=lambda c: c["x0"]) if c["text"].strip())
        for row in rows
    ]


def original_rows(path: Path) -> list[list[str]]:
    with pdfplumber.open(path) as pdf:
        return [rows_of(page.chars) for page in pdf.pages]


def test_detect_vlines(source: Path) -> None:
    found = detect_vlines(source)
    assert found == pytest.approx(VLINES, abs=0.15)


def test_page_count_and_size(output: bytes) -> None:
    reader = PdfReader(io.BytesIO(output))
    assert len(reader.pages) == 19
    for page in reader.pages:
        assert float(page.mediabox.width) == pytest.approx(775.32, abs=0.01)
        assert float(page.mediabox.height) == pytest.approx(841.92, abs=0.01)


def test_text_preserved(source: Path, output: bytes) -> None:
    assert visible_rows(output) == original_rows(source)


def test_original_content_embedded_once_per_page(source: Path, output: bytes) -> None:
    # Vẽ lại nhiều lần nhưng không nhân bản dữ liệu hay font.
    assert len(output) < source.stat().st_size * 1.5 + 50_000


def _render(data: bytes, index: int, scale: float = 4):
    document = pypdfium2.PdfDocument(data)
    try:
        # PDFium làm tròn số pixel rồi co giãn theo; nới trang cho chiều rộng nguyên
        # để hai ảnh có đúng cùng tỉ lệ.
        width, height = document[index].get_size()
        page = document[index]
        page.set_mediabox(0, 0, math.ceil(width), height)
        page.set_cropbox(0, 0, math.ceil(width), height)
        return page.render(scale=scale).to_pil().convert("L")
    finally:
        document.close()


@pytest.mark.parametrize("index", [1, 18])
def test_pixels_of_old_columns_unchanged(index: int) -> None:
    """So ảnh: mỗi dải cũ chỉ bị dịch ngang, không chồng lên nhau."""
    # Độ rộng là bội của 0.25 pt nên ở scale 4 dải dịch đúng số pixel nguyên.
    scale = 4
    before = _render(SAMPLE.read_bytes(), index)
    after = _render(insert_columns(SAMPLE, CUTS), index)
    for x0, x1, dx in [(0, 220.2, 0), (221.2, 315.2, 90), (316.2, 595, 180)]:
        left, right = int(x0 * scale) + 2, int(x1 * scale) - 2
        a = before.crop((left, 0, right, before.height))
        b = after.crop((left + dx * scale, 0, right + dx * scale, after.height))
        difference = ImageChops.difference(a, b).point(lambda v: 255 if v > 128 else 0)
        assert difference.getbbox() is None


def test_blank_columns_have_borders_and_continuous_lines() -> None:
    scale = 4
    image = _render(insert_columns(SAMPLE, CUTS), 1)
    row_y = int((30 + 40 + 0.45) * scale)  # đường ngang thứ hai của trang 2
    inside_y = int((30 + 20) * scale)  # giữa một ô
    for cut_x, shift in [(220.2, 0), (315.2, 90)]:
        left, right = cut_x + shift, cut_x + shift + 90
        for x in (left, right):  # viền trái và viền phải
            assert image.getpixel((int((x + 0.45) * scale), inside_y)) < 128
        gap = [image.getpixel((x, row_y)) for x in range(int(left * scale) + 1, int(right * scale))]
        assert max(gap) < 160  # đường ngang liền mạch
        blank = image.crop((int((left + 1.5) * scale), int(31.5 * scale),
                            int((right - 0.5) * scale), int(69 * scale)))
        assert blank.getextrema()[0] > 240  # trong ô trống không có gì


def test_borders_drawn_cell_by_cell() -> None:
    """Viền bảng vẽ thành từng đoạn ngắn theo ô vẫn phải được phát hiện và nối liền."""
    page_ops = ["BT /F1 10 Tf 60 800 Td (text) Tj ET"]
    for row in range(10):
        y = 700 - row * 25
        for x0, x1 in [(50, 130), (130, 210)]:
            page_ops.append(f"{x0 + 0.75} {y + 24.25} {x1 - x0 - 0.75} 0.75 re f")
        for x in (50, 130, 210):
            page_ops.append(f"{x} {y} 0.75 25 re f")
    data = _single_page("\n".join(page_ops))
    assert detect_vlines(data) == pytest.approx([50, 130, 210], abs=0.1)

    image = _render(insert_columns(data, [Cut(130, 90)], HeaderBand(enabled=False)), 0)
    line_y = int((842 - 724.6) * 4)  # đường ngang trên cùng
    row = [min(image.getpixel((x, y)) for y in range(line_y - 2, line_y + 3))
           for x in range(52 * 4, 298 * 4)]
    assert max(row) < 160


def _single_page(content: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
    )
    stream = DecodedStreamObject()
    stream.set_data(content.encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_title_and_page_number_centered(output: bytes, source: Path) -> None:
    if source != SAMPLE:
        pytest.skip("vị trí cụ thể chỉ áp dụng cho file mẫu tự sinh")
    reader = PdfReader(io.BytesIO(output))
    clips = [
        tuple(map(float, m)) for m in STRIP.findall(reader.pages[0].get_contents().get_data())
    ]
    title, logo = clips[-2:]
    assert title[4] == 90 and logo[4] == 180
    assert title[0] + title[2] == pytest.approx(logo[0] - 90)
    assert 190 + 200 < title[0] + title[2] - 90 < 500  # ngăn giữa tiêu đề và logo
    assert clips[1][4] == 90  # đoạn giữa chứa số trang dịch đúng G/2


def test_header_can_be_disabled() -> None:
    result = insert_columns(SAMPLE, CUTS, HeaderBand(enabled=False))
    contents = PdfReader(io.BytesIO(result)).pages[0].get_contents().get_data()
    assert len(STRIP.findall(contents)) == 3


def test_fit_a4() -> None:
    page = PdfReader(io.BytesIO(insert_columns(SAMPLE, CUTS, fit_a4=True))).pages[0]
    assert float(page.mediabox.width) == pytest.approx(595.32)
    assert float(page.mediabox.height) == pytest.approx(841.92)


def _variant(change) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(SAMPLE))
    change(writer)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_mixed_page_sizes() -> None:
    data = _variant(lambda w: w.add_blank_page(width=300, height=400))
    pages = PdfReader(io.BytesIO(insert_columns(data, [Cut(220.2, 90), Cut(400, 50)]))).pages
    assert float(pages[0].mediabox.width) == pytest.approx(735.32)
    assert float(pages[-1].mediabox.width) == pytest.approx(390)


def test_rotated_and_offset_page_is_normalized() -> None:
    def change(writer: PdfWriter) -> None:
        for page in writer.pages:
            page.rotate(90)

    info = analyze(load_pdf(_variant(change)))
    assert (info.width, info.height) == pytest.approx((841.92, 595.32))


def test_encrypted_pdf_rejected() -> None:
    data = _variant(lambda w: w.encrypt("secret"))
    with pytest.raises(PdfError, match="mã hóa"):
        load_pdf(data)


def test_scanned_pdf_rejected() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    buffer = io.BytesIO()
    writer.write(buffer)
    with pytest.raises(PdfError, match="OCR"):
        detect_vlines(buffer.getvalue())


@pytest.mark.parametrize("data", [b"hello", b"%PDF-1.7\nbroken"])
def test_invalid_file_rejected(data: bytes) -> None:
    with pytest.raises(PdfError):
        detect_vlines(data)


@pytest.mark.parametrize("cuts", [[], [Cut(-1, 90)], [Cut(900, 90)], [Cut(100, 0)],
                                  [Cut(100, 10), Cut(101, 10)]])
def test_invalid_cuts_rejected(cuts: list[Cut]) -> None:
    with pytest.raises(PdfError):
        insert_columns(SAMPLE, cuts)


def test_cli(tmp_path: Path) -> None:
    target = tmp_path / "out.pdf"
    args = [str(SAMPLE), str(target), "--cut", "220.2:90", "--cut", "315.2:90"]
    assert main(args) == 0
    assert len(PdfReader(target).pages) == 19
