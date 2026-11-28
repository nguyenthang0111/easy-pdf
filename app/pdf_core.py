"""Thuật toán lõi: phát hiện đường kẻ dọc và chèn cột trống vào bảng trong PDF.

Chạy bằng dòng lệnh::

    python -m app.pdf_core in.pdf out.pdf --cut 220.2:90 --cut 315.2:90

Trang gốc được nhúng nguyên vẹn dưới dạng Form XObject rồi vẽ lại nhiều lần,
mỗi lần cắt (clip) một dải dọc, nên chữ, font và đường kẻ vẫn là vector.
"""

from __future__ import annotations

import argparse
import io
import math
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import pdfplumber
from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    RectangleObject,
)

THIN = 2.5  # bề dày tối đa của một đường kẻ
MIN_LENGTH = 100.0  # chiều dài tối thiểu của một đường kẻ
CLUSTER_TOL = 1.0  # gom các x cách nhau dưới mức này
A4 = (595.32, 841.92)

HEADER_MIN_TOP = 20.0  # bảng phải cách mép trên ít nhất chừng này mới tách tiêu đề
LOGO_MIN_GAP = 10.0  # khoảng hở tối thiểu giữa tiêu đề và logo
LOGO_MIN_START = 0.6  # logo phải bắt đầu từ tỉ lệ này của chiều rộng trang

ProgressCallback = Callable[[int, int], None]


class PdfError(ValueError):
    """Lỗi do dữ liệu đầu vào, thông báo bằng tiếng Việt để hiển thị cho người dùng."""


@dataclass(frozen=True)
class Cut:
    x: float
    width: float


@dataclass(frozen=True)
class HeaderBand:
    """Dải tiêu đề ở đầu trang 1, không bị cắt theo cột."""

    enabled: bool = True
    height: float | None = None  # None: tự suy ra từ đỉnh bảng
    split: float | None = None  # x ngăn giữa tiêu đề và logo; None: tự phát hiện


@dataclass(frozen=True)
class DocumentInfo:
    pages: int
    width: float  # kích thước trang 1
    height: float
    vlines: list[float]
    table_top: float | None  # đỉnh bảng trên trang 1, tính từ mép trên

    @property
    def header_height(self) -> float:
        """Chiều cao dải tiêu đề gợi ý (0 nếu trang 1 không có tiêu đề)."""
        if self.table_top is None or self.table_top < HEADER_MIN_TOP:
            return 0.0
        return round(self.table_top - 1.0, 1)


@dataclass(frozen=True)
class _VSegment:
    x0: float  # mép trái của nét
    x1: float  # mép phải của nét
    top: float


@dataclass(frozen=True)
class _HSegment:
    x0: float
    x1: float
    top: float
    bottom: float


# --------------------------------------------------------------------------- #
# Nạp và chuẩn hóa tài liệu
# --------------------------------------------------------------------------- #


def _needs_normalizing(page: PageObject) -> bool:
    media, crop = page.mediabox, page.cropbox
    return bool(
        page.rotation % 360
        or abs(float(crop.left)) > 0.01
        or abs(float(crop.bottom)) > 0.01
        or any(abs(float(a) - float(b)) > 0.01 for a, b in zip(media, crop))
    )


def _normalize_page(page: PageObject) -> None:
    """Đưa trang về dạng không xoay, vùng hiển thị bắt đầu tại gốc (0, 0)."""
    if page.rotation % 360:
        page.transfer_rotation_to_content()
    crop = page.cropbox
    left, bottom = float(crop.left), float(crop.bottom)
    width, height = float(crop.width), float(crop.height)
    page.add_transformation(Transformation().translate(-left, -bottom))
    page.mediabox = RectangleObject((0, 0, width, height))
    page.cropbox = RectangleObject((0, 0, width, height))
    for key in ("/TrimBox", "/BleedBox", "/ArtBox"):
        if key in page:
            del page[key]


def load_pdf(source: str | Path | bytes) -> bytes:
    """Đọc, kiểm tra và chuẩn hóa PDF. Trả về dữ liệu PDF đã sẵn sàng xử lý.

    Mọi tọa độ (phát hiện vạch, ảnh xem trước, dựng trang) đều tính trên dữ liệu này.
    """
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    if b"%PDF-" not in data[:1024]:
        raise PdfError("Tệp tải lên không phải là PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfError("PDF đã được mã hóa. Hãy gỡ mật khẩu/bảo vệ rồi tải lên lại.")
        if not reader.pages:
            raise PdfError("PDF không có trang nào.")
        if any(_needs_normalizing(page) for page in reader.pages):
            writer = PdfWriter(clone_from=reader)
            for page in writer.pages:
                if _needs_normalizing(page):
                    _normalize_page(page)
            buffer = io.BytesIO()
            writer.write(buffer)
            data = buffer.getvalue()
    except PdfError:
        raise
    except Exception as exc:  # pypdf ném nhiều loại lỗi khác nhau với tệp hỏng
        raise PdfError("Không đọc được PDF. Tệp có thể bị hỏng.") from exc
    return data


# --------------------------------------------------------------------------- #
# Phát hiện đường kẻ
# --------------------------------------------------------------------------- #


def _is_invisible(obj: dict[str, Any]) -> bool:
    """Hình chữ nhật tô trắng không viền (thường là nền che), không coi là đường kẻ."""
    if obj.get("stroke") or not obj.get("fill"):
        return False
    color = obj.get("non_stroking_color")
    if isinstance(color, (int, float)):
        color = (color,)
    if not color or not all(isinstance(c, (int, float)) for c in color):
        return False
    if len(color) in (1, 3):
        return all(c >= 0.99 for c in color)
    return len(color) == 4 and all(c <= 0.01 for c in color)


_Piece = tuple[float, float, float, float]


def _join_pieces(pieces: Iterable[_Piece]) -> list[_Piece]:
    """Nối các mảnh thẳng hàng và liền nhau thành một nét dài.

    Mỗi mảnh là (cạnh bề dày 0, cạnh bề dày 1, đầu, cuối). Nhiều phần mềm vẽ viền
    bảng thành từng đoạn ngắn theo ô, nên phải nối lại trước khi lọc theo chiều dài.
    """
    joined: list[_Piece] = []
    groups: list[list[_Piece]] = []
    for piece in sorted(pieces):
        if groups and piece[0] - groups[-1][0][0] < 0.5 and abs(piece[1] - groups[-1][0][1]) < 0.5:
            groups[-1].append(piece)
        else:
            groups.append([piece])
    for group in groups:
        group.sort(key=lambda p: p[2])
        current = group[0]
        for piece in group[1:]:
            # Khe nhỏ hơn bề dày một đường kẻ: chỗ giao với đường kẻ vuông góc.
            if piece[2] - current[3] < THIN:
                current = (current[0], current[1], current[2], max(current[3], piece[3]))
            else:
                joined.append(current)
                current = piece
        joined.append(current)
    return joined


def _vertical_segments(page: Any) -> list[_VSegment]:
    pieces: list[_Piece] = []
    for r in page.rects:
        if r["width"] < THIN and r["height"] >= THIN and not _is_invisible(r):
            pieces.append((r["x0"], r["x1"], r["top"], r["bottom"]))
    for line in page.lines:
        if line["width"] < 0.5 and line["height"] >= THIN:
            half = float(line.get("linewidth") or 0) / 2
            pieces.append((line["x0"] - half, line["x0"] + half, line["top"], line["bottom"]))
    # Cạnh của khung có viền và của đường cong thẳng đứng. Hình chữ nhật mỏng
    # và line đã xét ở trên.
    thin_xs = [x for piece in pieces for x in piece[:2]]
    for edge in page.edges:
        if edge.get("orientation") != "v" or edge["height"] < THIN:
            continue
        kind = edge.get("object_type")
        if kind == "line" or (kind == "rect_edge" and not edge.get("stroke")):
            continue
        if any(abs(edge["x0"] - x) < THIN for x in thin_xs):
            continue
        half = float(edge.get("linewidth") or 0) / 2 if edge.get("stroke") else 0.0
        pieces.append((edge["x0"] - half, edge["x0"] + half, edge["top"], edge["bottom"]))
    return [
        _VSegment(x0, x1, top)
        for x0, x1, top, bottom in _join_pieces(pieces)
        if bottom - top > MIN_LENGTH
    ]


def _horizontal_segments(page: Any) -> list[_HSegment]:
    pieces: list[_Piece] = []
    for r in page.rects:
        if r["height"] < THIN and r["width"] >= THIN / 5 and not _is_invisible(r):
            pieces.append((r["top"], r["bottom"], r["x0"], r["x1"]))
    for line in page.lines:
        if line["height"] < 0.5 and line["width"] >= THIN:
            thickness = float(line.get("linewidth") or 0) or 0.5
            top = line["top"] - thickness / 2
            pieces.append((top, top + thickness, line["x0"], line["x1"]))
    return [
        _HSegment(x0, x1, top, bottom)
        for top, bottom, x0, x1 in _join_pieces(pieces)
        if x1 - x0 > MIN_LENGTH
    ]


def _cluster(items: Iterable[tuple[float, int, float]]) -> list[list[tuple[float, int, float]]]:
    """Gom các bộ (x, số trang, top) có x gần nhau."""
    clusters: list[list[tuple[float, int, float]]] = []
    for item in sorted(items):
        if clusters and item[0] - clusters[-1][-1][0] < CLUSTER_TOL:
            clusters[-1].append(item)
        else:
            clusters.append([item])
    return clusters


def analyze(data: bytes) -> DocumentInfo:
    """Phân tích tài liệu đã chuẩn hóa bằng `load_pdf`."""
    items: list[tuple[float, int, float]] = []
    has_text = False
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        page_count = len(pdf.pages)
        width, height = float(pdf.pages[0].width), float(pdf.pages[0].height)
        for index, page in enumerate(pdf.pages):
            has_text = has_text or any(c["text"].strip() for c in page.chars)
            # Tọa độ đại diện của nét dọc là mép trái (khớp với `rect.x0`).
            items.extend((s.x0, index, s.top) for s in _vertical_segments(page))
            page.close()
    if not has_text:
        raise PdfError(
            "PDF không có lớp chữ (có thể là bản scan hoặc ảnh). Ứng dụng không hỗ trợ OCR."
        )

    required = math.ceil(page_count / 2)
    vlines: list[float] = []
    first_page_tops: list[float] = []
    for cluster in _cluster(items):
        if len({page for _, page, _ in cluster}) < required:
            continue
        vlines.append(round(statistics.median(x for x, _, _ in cluster), 1))
        first_page_tops.extend(top for _, page, top in cluster if page == 0)

    return DocumentInfo(
        pages=page_count,
        width=round(width, 2),
        height=round(height, 2),
        vlines=vlines,
        table_top=round(min(first_page_tops), 2) if first_page_tops else None,
    )


def detect_vlines(source: str | Path | bytes) -> list[float]:
    """Trả về tọa độ x (pt) của các đường kẻ dọc xuất hiện trên đa số trang."""
    return analyze(load_pdf(source)).vlines


def detect_header_split(page: Any, header_height: float) -> float:
    """Tìm x ngăn giữa tiêu đề và logo trong dải tiêu đề.

    Trả về chiều rộng trang nếu không thấy cụm riêng nào ở bên phải.
    """
    page_width = float(page.width)
    objects = [c for c in page.chars if c["text"].strip()]
    objects += page.images + page.rects + page.lines + page.curves
    intervals = sorted(
        (max(0.0, o["x0"]), min(page_width, o["x1"]))
        for o in objects
        if o["top"] < header_height and o["x1"] - o["x0"] < 0.8 * page_width
    )
    best_gap, split, reach = 0.0, page_width, None
    for x0, x1 in intervals:
        if reach is not None:
            gap = x0 - reach
            if gap >= LOGO_MIN_GAP and x0 >= LOGO_MIN_START * page_width and gap > best_gap:
                best_gap, split = gap, reach + gap / 2
        reach = x1 if reach is None else max(reach, x1)
    return split


# --------------------------------------------------------------------------- #
# Dựng PDF mới
# --------------------------------------------------------------------------- #


def _num(value: float) -> str:
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _draw_strip(
    clip_x: float, clip_y: float, clip_w: float, clip_h: float, dx: float
) -> str:
    # `re W n` đứng trước `cm`, nên hình cắt phải viết theo tọa độ ĐÃ dịch.
    return (
        f"q {_num(clip_x)} {_num(clip_y)} {_num(clip_w)} {_num(clip_h)} re W n "
        f"1 0 0 1 {_num(dx)} 0 cm /Orig Do Q"
    )


def _make_form(writer: PdfWriter, page: PageObject, width: float, height: float) -> Any:
    contents = page.get_contents()
    stream = DecodedStreamObject()
    stream.set_data(contents.get_data() if contents is not None else b"")
    resources = (
        page.raw_get("/Resources").clone(writer)
        if "/Resources" in page
        else DictionaryObject()
    )
    stream.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/FormType"): NumberObject(1),
            NameObject("/BBox"): ArrayObject(
                [FloatObject(0), FloatObject(0), FloatObject(width), FloatObject(height)]
            ),
            NameObject("/Resources"): resources,
        }
    )
    if "/Group" in page:  # giữ nhóm trong suốt của trang
        stream[NameObject("/Group")] = page.raw_get("/Group").clone(writer)
    return writer._add_object(stream.flate_encode())


def _line_edges(segments: Sequence[_VSegment], x: float) -> tuple[float, float]:
    """(mép trái, mép phải) của đường kẻ tại x; trả về (x, x) nếu không có đường kẻ."""
    near = [s for s in segments if abs(s.x0 - x) < CLUSTER_TOL]
    if not near:
        return x, x
    return min(s.x0 for s in near), max(s.x1 for s in near)


def _build_content(
    plumber_page: Any,
    cuts: Sequence[Cut],
    width: float,
    height: float,
    header: tuple[float, float] | None,
) -> str:
    """Content stream của trang mới. `header` là (chiều cao, x ngăn) hoặc None."""
    total = sum(c.width for c in cuts)
    header_height, split = header if header else (0.0, width)
    body_height = height - header_height
    vsegments = _vertical_segments(plumber_page)
    edges = [_line_edges(vsegments, c.x) for c in cuts]
    ops: list[str] = []

    # Đoạn trái kết thúc ở hết bề dày vạch, đoạn phải bắt đầu ở đầu vạch,
    # nhờ vậy vạch biên xuất hiện ở cả hai mép của cột trống.
    starts = [0.0] + [left for left, _ in edges]
    ends = [right for _, right in edges] + [width]
    dx = 0.0
    for index, (x0, x1) in enumerate(zip(starts, ends)):
        ops.append(_draw_strip(x0 + dx, 0, x1 - x0, body_height, dx))
        if index < len(cuts):
            dx += cuts[index].width

    if header:
        y = height - header_height
        ops.append(_draw_strip(total / 2, y, split, header_height, total / 2))
        if split < width:
            ops.append(_draw_strip(split + total, y, width - split, header_height, total))

    # Nối liền đường kẻ ngang qua các cột trống.
    horizontals = _horizontal_segments(plumber_page)
    dx = 0.0
    fills: list[str] = []
    for cut, (left, right) in zip(cuts, edges):
        for h in horizontals:
            if header and h.bottom <= header_height:
                continue
            if h.x0 <= cut.x and h.x1 >= cut.x + 1:
                fills.append(
                    f"{_num(left + dx)} {_num(height - h.bottom)} "
                    f"{_num(cut.width + right - left)} {_num(h.bottom - h.top)} re"
                )
        dx += cut.width
    if fills:
        ops.append("q 0 g " + " ".join(fills) + " f Q")

    return "\n".join(ops) + "\n"


def _fit_to_a4(page: PageObject) -> None:
    """Thu nhỏ trang cho vừa khổ A4 (chọn chiều giấy cho tỉ lệ lớn nhất), căn giữa."""
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    scale, paper_w, paper_h = max(
        (min(w / width, h / height), w, h) for w, h in (A4, A4[::-1])
    )
    scale = min(scale, 1.0)
    tx = (paper_w - width * scale) / 2
    ty = (paper_h - height * scale) / 2
    page.add_transformation(Transformation().scale(scale).translate(tx, ty))
    page.mediabox = RectangleObject((0, 0, paper_w, paper_h))
    page.cropbox = RectangleObject((0, 0, paper_w, paper_h))


def validate_cuts(cuts: Sequence[Cut], page_width: float) -> list[Cut]:
    """Kiểm tra và sắp xếp các điểm chèn theo x."""
    if not cuts:
        raise PdfError("Hãy chọn ít nhất một điểm chèn.")
    ordered = sorted(cuts, key=lambda c: c.x)
    for cut in ordered:
        if not (math.isfinite(cut.x) and 0 < cut.x < page_width):
            raise PdfError(f"Vị trí chèn x = {cut.x:g} nằm ngoài trang.")
        if not (math.isfinite(cut.width) and 0 < cut.width <= 2000):
            raise PdfError("Độ rộng cột trống phải lớn hơn 0 và không quá 2000 pt.")
    for previous, current in zip(ordered, ordered[1:]):
        if current.x - previous.x < THIN:
            raise PdfError(f"Hai điểm chèn quá gần nhau (x = {previous.x:g} và {current.x:g}).")
    return ordered


def insert_columns(
    source: str | Path | bytes,
    cuts: Sequence[Cut],
    header_band: HeaderBand = HeaderBand(),
    fit_a4: bool = False,
    progress: ProgressCallback | None = None,
) -> bytes:
    """Chèn cột trống vào mọi trang và trả về dữ liệu PDF mới."""
    data = load_pdf(source)
    info = analyze(data)
    reader = PdfReader(io.BytesIO(data))
    widest = max(float(p.mediabox.width) for p in reader.pages)
    ordered = validate_cuts(cuts, widest)

    header_height = header_band.height if header_band.height is not None else info.header_height
    use_header = header_band.enabled and header_height > 0
    if use_header and header_height >= info.height:
        raise PdfError("Chiều cao dải tiêu đề phải nhỏ hơn chiều cao trang.")

    writer = PdfWriter()
    total_pages = len(reader.pages)
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for index, (page, plumber_page) in enumerate(zip(reader.pages, pdf.pages)):
            width, height = float(page.mediabox.width), float(page.mediabox.height)
            # Trang có thể khác kích thước: chỉ áp dụng điểm chèn nằm trong trang.
            page_cuts = [c for c in ordered if c.x < width]
            header = None
            if index == 0 and use_header:
                split = header_band.split
                if split is None:
                    split = detect_header_split(plumber_page, header_height)
                header = (header_height, min(max(split, 0.0), width))

            content = DecodedStreamObject()
            content.set_data(
                _build_content(plumber_page, page_cuts, width, height, header).encode("ascii")
            )
            form = _make_form(writer, page, width, height)
            new_page = writer.add_blank_page(
                width=width + sum(c.width for c in page_cuts), height=height
            )
            new_page[NameObject("/Resources")] = DictionaryObject(
                {NameObject("/XObject"): DictionaryObject({NameObject("/Orig"): form})}
            )
            new_page[NameObject("/Contents")] = writer._add_object(content.flate_encode())
            if fit_a4:
                _fit_to_a4(new_page)
            plumber_page.close()
            if progress:
                progress(index + 1, total_pages)

    if reader.metadata:
        writer.add_metadata(
            {k: v for k, v in reader.metadata.items() if isinstance(v, str)}
        )
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Dòng lệnh
# --------------------------------------------------------------------------- #


def _parse_cut(text: str) -> Cut:
    try:
        x, width = text.split(":")
        return Cut(float(x), float(width))
    except ValueError:
        raise argparse.ArgumentTypeError(f"Sai định dạng '{text}', cần X:ĐỘ_RỘNG") from None


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # console Windows mặc định không phải UTF-8
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        prog="python -m app.pdf_core", description="Chèn cột trống vào bảng trong PDF."
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument(
        "--cut", type=_parse_cut, action="append", default=[], metavar="X:RỘNG",
        help="điểm chèn và độ rộng cột trống (pt), dùng nhiều lần được",
    )
    parser.add_argument("--header-height", type=float, help="chiều cao dải tiêu đề trang 1 (pt)")
    parser.add_argument("--header-split", type=float, help="x ngăn giữa tiêu đề và logo (pt)")
    parser.add_argument("--no-header", action="store_true", help="không tách dải tiêu đề")
    parser.add_argument("--fit-a4", action="store_true", help="co trang kết quả về khổ A4")
    parser.add_argument("--detect", action="store_true", help="chỉ in các đường kẻ dọc")
    args = parser.parse_args(argv)

    try:
        if args.detect:
            info = analyze(load_pdf(args.input))
            print("Đường kẻ dọc:", ", ".join(map(str, info.vlines)) or "(không tìm thấy)")
            return 0
        if args.output is None:
            parser.error("thiếu tên tệp đầu ra")
        if args.output.resolve() == args.input.resolve():
            parser.error("tệp đầu ra phải khác tệp đầu vào")
        band = HeaderBand(not args.no_header, args.header_height, args.header_split)
        args.output.write_bytes(insert_columns(args.input, args.cut, band, args.fit_a4))
    except (PdfError, OSError) as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1
    print(f"Đã ghi {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
