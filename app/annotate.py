"""Ghi chữ, ghi chú, nét vẽ và ảnh của người dùng lên PDF.

Mọi tọa độ tính bằng pt, gốc ở góc TRÊN bên trái trang (giống trình soạn thảo trên web).
Nội dung được vẽ thành một lớp vector riêng rồi chồng lên trang, trang gốc không đổi.
"""

from __future__ import annotations

import base64
import binascii
import io
from pathlib import Path
from typing import Annotated, Literal, Union

from fpdf import FPDF
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field
from pypdf import PdfReader, PdfWriter

from .pdf_core import PdfError

FONT_DIR = Path(__file__).parent / "static" / "fonts"

# Các hằng số bố cục chữ phải khớp với app/static/editor.js
LINE_HEIGHT = 1.35
BASELINE = 1.05
NOTE_PADDING = 5.0
NOTE_FILL = "#fff3a8"
NOTE_BORDER = "#d9b400"

MAX_ITEMS = 5000
MAX_IMAGE_PIXELS = 20_000_000

Coord = Annotated[float, Field(ge=-20_000, le=20_000, allow_inf_nan=False)]
Size = Annotated[float, Field(gt=0, le=20_000, allow_inf_nan=False)]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
FontSize = Annotated[float, Field(ge=4, le=300)]
StrokeWidth = Annotated[float, Field(gt=0, le=100)]
Lines = Annotated[list[Annotated[str, Field(max_length=2000)]], Field(max_length=500)]


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")  # trình soạn thảo gửi kèm id, text gốc...


class TextItem(_Item):
    type: Literal["text"]
    x: Coord
    y: Coord
    size: FontSize
    color: Color
    lines: Lines


class NoteItem(_Item):
    type: Literal["note"]
    x: Coord
    y: Coord
    w: Size
    size: FontSize
    color: Color
    lines: Lines  # đã được ngắt dòng ở trình duyệt


class PenItem(_Item):
    type: Literal["pen"]
    points: Annotated[list[tuple[Coord, Coord]], Field(min_length=1, max_length=20_000)]
    color: Color
    width: StrokeWidth
    opacity: Annotated[float, Field(gt=0, le=1)] = 1.0


class ShapeItem(_Item):
    type: Literal["line", "rect", "ellipse"]
    x1: Coord
    y1: Coord
    x2: Coord
    y2: Coord
    color: Color
    width: StrokeWidth


class ImageItem(_Item):
    type: Literal["image"]
    x: Coord
    y: Coord
    w: Size
    h: Size
    data: Annotated[str, Field(max_length=15_000_000)]  # data:image/png|jpeg;base64,...


Item = Annotated[
    Union[TextItem, NoteItem, PenItem, ShapeItem, ImageItem], Field(discriminator="type")
]


def _decode_image(data: str) -> Image.Image:
    header, _, payload = data.partition(",")
    if header not in ("data:image/png;base64", "data:image/jpeg;base64"):
        raise PdfError("Ảnh chèn vào phải là PNG hoặc JPEG.")
    try:
        image = Image.open(io.BytesIO(base64.b64decode(payload, validate=True)),
                           formats=("PNG", "JPEG"))
        if image.width * image.height > MAX_IMAGE_PIXELS:
            raise PdfError("Ảnh chèn vào quá lớn.")
        image.load()
    except (binascii.Error, OSError, Image.DecompressionBombError) as exc:
        raise PdfError("Không đọc được ảnh chèn vào.") from exc
    return image


def _new_overlay() -> FPDF:
    pdf = FPDF(unit="pt")
    pdf.set_auto_page_break(False)
    pdf.set_margin(0)
    pdf.c_margin = 0  # không chèn lề trong ô chữ
    pdf.add_font("notosans", fname=FONT_DIR / "NotoSans-Regular.ttf")
    pdf.add_font("notojp", fname=FONT_DIR / "NotoSansJP-Regular.ttf")
    pdf.set_fallback_fonts(["notojp"])  # chữ Nhật
    return pdf


def _draw_lines(pdf: FPDF, lines: list[str], x: float, y: float, size: float, color: str) -> None:
    for index, line in enumerate(lines):
        line = line.replace("\t", "    ").replace("\r", "")
        if not line:
            continue
        baseline = y + size * (BASELINE + index * LINE_HEIGHT)
        # Mỗi dòng một local_context để fpdf2 chọn lại font. Nếu không, khi một dòng
        # bắt đầu bằng chữ Nhật, lệnh chọn font chính bị nhốt trong khối q…Q và
        # chữ Latin của các dòng sau biến mất.
        with pdf.local_context():
            pdf.set_font("notosans", size=size)
            pdf.set_text_color(color)
            # Phải dùng cell(): text() không chuyển sang font dự phòng nên mất chữ Nhật.
            # cell() cao `size` đặt chân chữ ở 0.8 * size tính từ mép trên của ô.
            pdf.set_xy(x, baseline - 0.8 * size)
            pdf.cell(w=1, h=size, text=line)


def _draw(pdf: FPDF, item: Item) -> None:
    if isinstance(item, TextItem):
        _draw_lines(pdf, item.lines, item.x, item.y, item.size, item.color)
    elif isinstance(item, NoteItem):
        height = max(1, len(item.lines)) * item.size * LINE_HEIGHT + 2 * NOTE_PADDING
        with pdf.local_context(line_width=0.8):
            pdf.set_fill_color(NOTE_FILL)
            pdf.set_draw_color(NOTE_BORDER)
            pdf.rect(item.x, item.y, item.w, height, style="DF")
        _draw_lines(pdf, item.lines, item.x + NOTE_PADDING, item.y + NOTE_PADDING,
                    item.size, item.color)
    elif isinstance(item, ImageItem):
        pdf.image(_decode_image(item.data), x=item.x, y=item.y, w=item.w, h=item.h)
    else:
        with pdf.local_context(
            line_width=item.width,
            stroke_cap_style="ROUND",
            stroke_join_style="ROUND",
            stroke_opacity=item.opacity if isinstance(item, PenItem) else 1.0,
        ):
            pdf.set_draw_color(item.color)
            if isinstance(item, PenItem):
                points = list(item.points)
                if len(points) == 1:  # một chấm
                    points.append((points[0][0] + 0.01, points[0][1]))
                pdf.polyline(points)
            elif item.type == "line":
                pdf.line(item.x1, item.y1, item.x2, item.y2)
            else:
                x, y = min(item.x1, item.x2), min(item.y1, item.y2)
                w, h = abs(item.x2 - item.x1), abs(item.y2 - item.y1)
                draw = pdf.rect if item.type == "rect" else pdf.ellipse
                draw(x, y, w, h, style="D")


def apply_annotations(data: bytes, pages: dict[int, list[Item]]) -> bytes:
    """Chồng nội dung người dùng lên PDF. `pages` đánh số trang từ 1.

    `data` phải là PDF đã chuẩn hóa (không xoay, gốc tại (0, 0)).
    """
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    used = {number: items for number, items in pages.items() if items}
    if any(not 1 <= number <= len(writer.pages) for number in used):
        raise PdfError("Số trang không hợp lệ.")
    if sum(map(len, used.values())) > MAX_ITEMS:
        raise PdfError(f"Quá nhiều đối tượng (tối đa {MAX_ITEMS}).")

    if used:
        overlay = _new_overlay()
        numbers = sorted(used)
        for number in numbers:
            box = writer.pages[number - 1].mediabox
            overlay.add_page(format=(float(box.width), float(box.height)))
            for item in used[number]:
                _draw(overlay, item)
        layer = PdfReader(io.BytesIO(bytes(overlay.output())))
        for number, layer_page in zip(numbers, layer.pages):
            writer.pages[number - 1].merge_page(layer_page)
            writer.pages[number - 1].compress_content_streams()

    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()
