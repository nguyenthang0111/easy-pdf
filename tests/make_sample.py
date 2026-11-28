"""Sinh `tests/sample.pdf`: mô phỏng bố cục file kanji mẫu (chỉ dùng chữ ASCII).

    python -m tests.make_sample
"""

from __future__ import annotations

import io
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

W, H = 595.32, 841.92
PAGES = 19
VLINES = [18.1, 48.0, 150.4, 220.2, 315.2, 575.0]
THICK = 0.9
ROW = 40.0


def _rect(x0: float, top: float, w: float, h: float) -> str:
    """Hình chữ nhật tô đen, tung độ tính từ mép trên như pdfplumber."""
    return f"{x0:.2f} {H - top - h:.2f} {w:.2f} {h:.2f} re f"


def _text(x: float, top: float, text: str, size: float = 10) -> str:
    return f"BT /F1 {size} Tf {x:.2f} {H - top:.2f} Td ({text}) Tj ET"


def _page_content(number: int) -> str:
    ops = ["0 g"]
    table_top = 90.0 if number == 1 else 30.0
    if number == 1:
        ops.append(_text(190, 55, "KANJI N2 SUMMARY TABLE", 16))  # tiêu đề ở giữa
        ops.append("0.8 0.1 0.1 rg " + _rect(500, 25, 60, 45) + " 0 g")  # logo bên phải
    rows = int((800 - table_top) // ROW)
    bottom = table_top + rows * ROW
    for x in VLINES:
        ops.append(_rect(x, table_top, THICK, bottom - table_top))
    for r in range(rows + 1):
        # Một số đường ngang chỉ bắt đầu từ cột thứ ba (ô gộp).
        start = 151.2 if 0 < r < rows and r % 5 == 3 else 19.0
        ops.append(_rect(start, table_top + r * ROW, VLINES[-1] + THICK - start, THICK))
    for r in range(rows):
        base = table_top + r * ROW + 24
        key = f"{number}-{r + 1}"
        ops += [
            _text(22, base, str(r + 1)),
            _text(80, base, f"K{key}", 18),
            _text(154, base, f"yomi {key}"),
            _text(225, base, f"reading {key}"),
            _text(320, base, f"meaning of word {key}, a longer description"),
        ]
    ops.append(_text(80, bottom + 16, f"X{number}", 18))  # dòng tràn xuống đáy trang
    ops.append(_text(294, 825, str(number)))  # số trang
    return "\n".join(ops)


def build() -> bytes:
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for number in range(1, PAGES + 1):
        page = writer.add_blank_page(width=W, height=H)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(_page_content(number).encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream.flate_encode())
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


if __name__ == "__main__":
    target = Path(__file__).with_name("sample.pdf")
    target.write_bytes(build())
    print(f"OK: {target}")
