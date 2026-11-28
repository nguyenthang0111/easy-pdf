from __future__ import annotations

import base64
import io
from pathlib import Path

import pdfplumber
import pypdfium2
import pytest
from PIL import Image
from pydantic import TypeAdapter
from pypdf import PdfReader, PdfWriter

from app.annotate import Item, apply_annotations
from app.pdf_core import PdfError

from tests.test_api import client, upload  # noqa: F401  (fixture dùng chung)

SAMPLE = Path(__file__).with_name("sample.pdf")
ITEMS = TypeAdapter(list[Item])
RED = "#ff0000"


def png_data_url(color: str = "#00ff00") -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (20, 10), color).save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def render(data: bytes, index: int = 0) -> Image.Image:
    document = pypdfium2.PdfDocument(data)
    try:
        return document[index].render(scale=1).to_pil().convert("RGB")
    finally:
        document.close()


def is_color(pixel: tuple[int, ...], rgb: tuple[int, int, int]) -> bool:
    return all(abs(a - b) < 40 for a, b in zip(pixel, rgb))


def annotate(items: list[dict], data: bytes | None = None, page: int = 1) -> bytes:
    data = SAMPLE.read_bytes() if data is None else data
    return apply_annotations(data, {page: ITEMS.validate_python(items)})


def test_japanese_and_vietnamese_text() -> None:
    text = "漢字を勉強する – Tiếng Việt: ôn tập đầy đủ"
    out = annotate([{"type": "text", "x": 100, "y": 810, "size": 12, "color": RED,
                     "lines": [text]}], page=2)
    with pdfplumber.open(io.BytesIO(out)) as pdf:
        red = [c for c in pdf.pages[1].chars if c["non_stroking_color"] == (1.0, 0.0, 0.0)]
        assert "".join(c["text"] for c in red) == text
        assert red[0]["x0"] == pytest.approx(100, abs=0.1)
        assert 810 < red[0]["bottom"] < 830
        assert not any(c["non_stroking_color"] == (1.0, 0.0, 0.0) for c in pdf.pages[0].chars)


def test_original_text_kept_and_page_count_unchanged() -> None:
    out = annotate([{"type": "text", "x": 5, "y": 5, "size": 10, "color": RED, "lines": ["abc"]}])
    with pdfplumber.open(io.BytesIO(out)) as after, pdfplumber.open(SAMPLE) as before:
        assert len(after.pages) == len(before.pages)
        black = [c["text"] for c in after.pages[0].chars if c["non_stroking_color"] != (1.0, 0.0, 0.0)]
        assert black == [c["text"] for c in before.pages[0].chars]


def test_shapes_note_and_image_positions() -> None:
    out = annotate([
        {"type": "rect", "x1": 300, "y1": 850, "x2": 200, "y2": 800, "color": RED, "width": 4},
        {"type": "line", "x1": 20, "y1": 5, "x2": 120, "y2": 5, "color": RED, "width": 4},
        {"type": "ellipse", "x1": 400, "y1": 800, "x2": 460, "y2": 830, "color": RED, "width": 4},
        {"type": "pen", "points": [[20, 15], [120, 15]], "color": "#0000ff", "width": 4},
        {"type": "pen", "points": [[140, 15]], "color": "#0000ff", "width": 6},
        {"type": "note", "x": 450, "y": 3, "w": 100, "size": 10, "color": "#000000",
         "lines": ["ghi chú", "メモ"]},
        {"type": "image", "x": 300, "y": 3, "w": 40, "h": 20, "data": png_data_url()},
    ])
    image = render(out)
    assert is_color(image.getpixel((200, 820)), (255, 0, 0))  # cạnh trái khung
    assert is_color(image.getpixel((70, 5)), (255, 0, 0))
    assert is_color(image.getpixel((400, 815)), (255, 0, 0))
    assert is_color(image.getpixel((70, 15)), (0, 0, 255))
    assert is_color(image.getpixel((140, 15)), (0, 0, 255))
    assert is_color(image.getpixel((547, 5)), (255, 243, 168))  # nền ghi chú
    assert is_color(image.getpixel((320, 13)), (0, 255, 0))


def test_marker_is_translucent() -> None:
    out = annotate([{"type": "pen", "points": [[20, 15], [120, 15]], "color": RED,
                     "width": 10, "opacity": 0.35}])
    red, green, blue = render(out).getpixel((70, 15))
    assert red > 240 and 130 < green < 200 and 130 < blue < 200


def test_landscape_page() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=800, height=400)
    buffer = io.BytesIO()
    writer.write(buffer)
    out = annotate([{"type": "line", "x1": 700, "y1": 350, "x2": 780, "y2": 350,
                     "color": RED, "width": 4}], buffer.getvalue())
    assert is_color(render(out).getpixel((740, 350)), (255, 0, 0))
    assert float(PdfReader(io.BytesIO(out)).pages[0].mediabox.width) == 800


@pytest.mark.parametrize("data", ["data:image/gif;base64,AAAA", "data:image/png;base64,###",
                                  "data:image/png;base64,aGVsbG8=", "file:///etc/passwd",
                                  "https://example.com/a.png"])
def test_bad_image_rejected(data: str) -> None:
    with pytest.raises(PdfError):
        annotate([{"type": "image", "x": 0, "y": 0, "w": 10, "h": 10, "data": data}])


def test_bad_page_rejected() -> None:
    with pytest.raises(PdfError):
        annotate([{"type": "text", "x": 0, "y": 0, "size": 10, "color": RED, "lines": ["a"]}],
                 page=99)


def test_editor_api(client) -> None:  # noqa: F811
    key = upload(client, SAMPLE.read_bytes()).json()["id"]
    info = client.get(f"/api/doc/{key}").json()
    assert len(info["pages"]) == 19 and len(info["fingerprint"]) == 64
    # Tải lại cùng file thì cùng dấu vân tay, trình duyệt tìm lại được ghi chú.
    again = upload(client, SAMPLE.read_bytes()).json()["id"]
    assert client.get(f"/api/doc/{again}").json()["fingerprint"] == info["fingerprint"]
    assert client.get(f"/api/doc/{key}/preview/2").status_code == 200

    body = {"pages": {"1": [{"id": "a", "type": "text", "text": "漢", "x": 1, "y": 1, "size": 12,
                             "color": RED, "lines": ["漢"]}]}}
    response = client.post(f"/api/annotate/{key}", json=body)
    assert response.status_code == 200
    assert "ghi-chu.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(io.BytesIO(response.content)).pages) == 19

    body["pages"]["1"][0]["color"] = "red"
    assert client.post(f"/api/annotate/{key}", json=body).status_code == 422
    assert client.get(f"/api/doc/{'0' * 32}").status_code == 404


def test_mixed_scripts_across_many_items_keep_every_character() -> None:
    """Hồi quy: dòng bắt đầu bằng chữ Nhật từng làm mất chữ Latin ở các dòng sau."""
    lines = ["かんじ ôn tập", "Ghi chú: cần ôn lại", "chữ này 漢", "字の読み方", "xong rồi"]
    items = [
        {"type": "text", "x": 10, "y": 10, "size": 14, "color": RED, "lines": [lines[0]]},
        {"type": "note", "x": 10, "y": 100, "w": 200, "size": 14, "color": RED, "lines": lines[1:3]},
        {"type": "line", "x1": 0, "y1": 0, "x2": 5, "y2": 5, "color": RED, "width": 1},
        {"type": "text", "x": 10, "y": 200, "size": 14, "color": RED, "lines": [lines[3]]},
        {"type": "text", "x": 10, "y": 300, "size": 20, "color": "#000000", "lines": [lines[4]]},
    ]
    writer = PdfWriter()
    writer.add_blank_page(width=400, height=400)
    writer.add_blank_page(width=400, height=400)
    buffer = io.BytesIO()
    writer.write(buffer)
    out = apply_annotations(buffer.getvalue(), {
        1: ITEMS.validate_python(items), 2: ITEMS.validate_python(items),
    })
    with pdfplumber.open(io.BytesIO(out)) as pdf:
        for page in pdf.pages:
            assert page.extract_text().split("\n") == lines
    # Chữ phải thực sự được vẽ ra, không chỉ trích xuất được.
    for index in (0, 1):
        for item_top in (10, 105, 122, 200, 300):
            area = render(out, index).crop((10, item_top, 200, item_top + 18)).convert("L")
            dark = sum(1 for value in area.tobytes() if value < 180)
            assert dark > 40, (index, item_top)
