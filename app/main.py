"""Web API của PDF Column Inserter.

Trạng thái tiến độ được giữ trong bộ nhớ, nên chỉ chạy MỘT tiến trình uvicorn.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import quote

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from pypdf import PdfReader

from .annotate import Item, apply_annotations
from .pdf_core import Cut, HeaderBand, PdfError, analyze, insert_columns, load_pdf, validate_cuts

MAX_UPLOAD = 50 * 1024 * 1024
TTL_SECONDS = 3600
CLEANUP_INTERVAL = 300
MAX_PREVIEW_PIXELS = 5000  # cạnh dài nhất của ảnh xem trước

DATA_DIR = Path(
    os.environ.get("PDFCI_DATA_DIR") or Path(tempfile.gettempdir()) / "pdf-column-inserter"
)
STATIC_DIR = Path(__file__).parent / "static"
ID_PATTERN = re.compile(r"[0-9a-f]{32}")

log = logging.getLogger("pdf-column-inserter")


@dataclass
class Job:
    total: int
    done: int = 0
    status: str = "running"  # running | done | error
    error: str | None = None


jobs: dict[str, Job] = {}
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="pdf-job")
pdfium_lock = threading.Lock()  # PDFium không an toàn khi chạy đa luồng


class CutIn(BaseModel):
    x: float
    width: float


class HeaderBandIn(BaseModel):
    enabled: bool = True
    height: float | None = Field(default=None, ge=0)
    split: float | None = Field(default=None, ge=0)


class ProcessIn(BaseModel):
    id: str
    cuts: list[CutIn] = Field(min_length=1, max_length=20)
    header_band: HeaderBandIn = HeaderBandIn()
    fit_a4: bool = False


class AnnotateIn(BaseModel):
    pages: dict[int, list[Item]]


# --------------------------------------------------------------------------- #
# Tệp tạm
# --------------------------------------------------------------------------- #


def cleanup(now: float | None = None) -> None:
    """Xóa các thư mục tạm đã quá hạn."""
    now = time.time() if now is None else now
    if not DATA_DIR.is_dir():
        return
    for folder in DATA_DIR.iterdir():
        if not (folder.is_dir() and ID_PATTERN.fullmatch(folder.name)):
            continue
        job = jobs.get(folder.name)
        if job and job.status == "running":
            continue
        try:
            expired = now - folder.stat().st_mtime > TTL_SECONDS
        except FileNotFoundError:
            continue
        if expired:
            shutil.rmtree(folder, ignore_errors=True)
            jobs.pop(folder.name, None)


async def _cleanup_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(cleanup)
        except Exception:
            log.exception("Lỗi khi dọn tệp tạm")
        await asyncio.sleep(CLEANUP_INTERVAL)


def _new_folder() -> tuple[str, Path]:
    key = uuid.uuid4().hex
    folder = DATA_DIR / key
    folder.mkdir(parents=True)
    return key, folder


def _stored_file(key: str, name: str) -> Path:
    path = DATA_DIR / key / name
    if not ID_PATTERN.fullmatch(key) or not path.is_file():
        raise HTTPException(404, "Không tìm thấy tệp (có thể đã bị xóa sau 1 giờ). Hãy tải lên lại.")
    return path


def _read_meta(folder: Path) -> dict[str, str]:
    return json.loads((folder / "meta.json").read_text(encoding="utf-8"))


def _write_meta(folder: Path, filename: str, fingerprint: str) -> None:
    meta = {"filename": filename, "fingerprint": fingerprint}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def _document(key: str) -> Path:
    """PDF để soạn thảo: file kết quả nếu key là kết quả, nếu không là file tải lên.

    Mỗi lần dùng sẽ gia hạn thời gian giữ tệp.
    """
    job = jobs.get(key)
    if job and job.status != "done":
        path = _result_file(key)
    elif ID_PATTERN.fullmatch(key) and (DATA_DIR / key / "result.pdf").is_file():
        path = DATA_DIR / key / "result.pdf"
    else:
        path = _stored_file(key, "source.pdf")
    os.utime(path.parent)
    return path


# --------------------------------------------------------------------------- #
# Ảnh xem trước
# --------------------------------------------------------------------------- #


def render_png(path: Path, page: int, scale: float) -> bytes:
    """Render một trang (đánh số từ 1) thành PNG, scale 1.0 = 72 dpi.

    Ưu tiên pdftoppm (Poppler); nếu máy không có thì dùng PDFium đi kèm pdfplumber.
    """
    import pypdfium2

    with pdfium_lock:
        document = pypdfium2.PdfDocument(str(path))
        try:
            if not 1 <= page <= len(document):
                raise HTTPException(404, "Số trang không hợp lệ.")
            width, height = document[page - 1].get_size()
            scale = min(scale, MAX_PREVIEW_PIXELS / max(width, height))
            if not shutil.which("pdftoppm"):
                image = document[page - 1].render(scale=scale).to_pil()
                buffer = io.BytesIO()
                image.save(buffer, "PNG")
                return buffer.getvalue()
        finally:
            document.close()

    try:
        result = subprocess.run(
            ["pdftoppm", "-png", "-r", f"{72 * scale:.3f}", "-f", str(page), "-l", str(page),
             "-singlefile", str(path)],
            capture_output=True, check=True, timeout=60,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        log.exception("pdftoppm thất bại")
        raise HTTPException(500, "Không tạo được ảnh xem trước.") from exc
    return result.stdout


def _png_response(data: bytes) -> Response:
    return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


# --------------------------------------------------------------------------- #
# Ứng dụng
# --------------------------------------------------------------------------- #


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    task = asyncio.create_task(_cleanup_loop())
    yield
    task.cancel()


app = FastAPI(title="PDF Column Inserter", lifespan=lifespan)


@app.middleware("http")
async def limit_body_size(request: Request, call_next):  # type: ignore[no-untyped-def]
    # Từ chối sớm theo Content-Length; nginx và /api/upload kiểm tra thêm lần nữa.
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_UPLOAD + 64 * 1024:
        return JSONResponse({"detail": "Tệp vượt quá giới hạn 50 MB."}, status_code=413)
    return await call_next(request)


@app.exception_handler(PdfError)
async def pdf_error_handler(_: Request, exc: PdfError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.post("/api/upload")
def upload(file: UploadFile = File(...)) -> dict[str, object]:
    raw = file.file.read(MAX_UPLOAD + 1)
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "Tệp vượt quá giới hạn 50 MB.")
    data = load_pdf(raw)
    try:
        info = analyze(data)
    except PdfError:
        raise
    except Exception as exc:
        log.exception("Không phân tích được PDF")
        raise PdfError("Không phân tích được PDF. Tệp có thể bị hỏng.") from exc

    key, folder = _new_folder()
    (folder / "source.pdf").write_bytes(data)
    name = Path((file.filename or "tai-lieu.pdf").replace("\\", "/")).name
    _write_meta(folder, name, hashlib.sha256(raw).hexdigest())
    return {
        "id": key,
        "pages": info.pages,
        "width": info.width,
        "height": info.height,
        "vlines": info.vlines,
        "header_height": info.header_height,
    }


@app.get("/api/preview/{key}/{page}")
def preview(key: str, page: int, scale: float = Query(1.0, ge=0.1, le=4.0)) -> Response:
    return _png_response(render_png(_stored_file(key, "source.pdf"), page, scale))


def _run_job(
    result_id: str, source: Path, folder: Path, cuts: list[Cut], band: HeaderBand, fit_a4: bool
) -> None:
    job = jobs[result_id]

    def progress(done: int, total: int) -> None:
        job.done, job.total = done, total

    try:
        output = insert_columns(source.read_bytes(), cuts, band, fit_a4, progress)
        partial = folder / "result.part"
        partial.write_bytes(output)
        partial.replace(folder / "result.pdf")
        job.status = "done"
    except PdfError as exc:
        job.error, job.status = str(exc), "error"
    except Exception:
        log.exception("Xử lý PDF thất bại")
        job.error, job.status = "Có lỗi khi xử lý PDF.", "error"


@app.post("/api/process")
def process(body: ProcessIn) -> dict[str, str]:
    """Bắt đầu xử lý ở nền; theo dõi bằng /api/progress/{result_id}."""
    source = _stored_file(body.id, "source.pdf")
    meta = _read_meta(source.parent)
    cuts = [Cut(c.x, c.width) for c in body.cuts]
    # Báo lỗi dữ liệu ngay; giới hạn chính xác theo từng trang kiểm tra khi xử lý.
    validate_cuts(cuts, float("inf"))
    band = HeaderBand(body.header_band.enabled, body.header_band.height, body.header_band.split)

    result_id, folder = _new_folder()
    stem = Path(meta["filename"]).stem or "tai-lieu"
    # Cùng file gốc + cùng thiết lập thì cùng dấu vân tay, để trình duyệt tìm lại ghi chú.
    settings = body.model_dump_json(exclude={"id"})
    fingerprint = hashlib.sha256((meta["fingerprint"] + settings).encode()).hexdigest()
    _write_meta(folder, f"{stem}-them-cot.pdf", fingerprint)
    jobs[result_id] = Job(total=0)
    executor.submit(_run_job, result_id, source, folder, cuts, band, body.fit_a4)
    return {"result_id": result_id}


@app.get("/api/progress/{result_id}")
def progress_status(result_id: str) -> dict[str, object]:
    job = jobs.get(result_id)
    if job is None:
        raise HTTPException(404, "Không tìm thấy tác vụ. Hãy tạo PDF lại.")
    return {"status": job.status, "done": job.done, "total": job.total, "error": job.error}


def _result_file(result_id: str) -> Path:
    job = jobs.get(result_id)
    if job and job.status == "running":
        raise HTTPException(409, "PDF đang được tạo, vui lòng chờ.")
    if job and job.status == "error":
        raise HTTPException(400, job.error or "Có lỗi khi xử lý PDF.")
    return _stored_file(result_id, "result.pdf")


def _attachment(filename: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"}


@app.get("/api/result/{result_id}")
def result(result_id: str) -> FileResponse:
    path = _result_file(result_id)
    return FileResponse(
        path,
        media_type="application/pdf",
        headers=_attachment(_read_meta(path.parent)["filename"]),
    )


@app.get("/api/result-preview/{result_id}/{page}")
def result_preview(result_id: str, page: int, scale: float = Query(1.0, ge=0.1, le=4.0)) -> Response:
    return _png_response(render_png(_result_file(result_id), page, scale))


@app.get("/api/doc/{key}")
def document_info(key: str) -> dict[str, object]:
    """Thông tin cho trình soạn thảo; gọi định kỳ cũng để giữ tệp không bị xóa."""
    path = _document(key)
    pages = [
        {"width": float(p.mediabox.width), "height": float(p.mediabox.height)}
        for p in PdfReader(path).pages
    ]
    return {"pages": pages, **_read_meta(path.parent)}


@app.get("/api/doc/{key}/preview/{page}")
def document_preview(key: str, page: int, scale: float = Query(1.0, ge=0.1, le=4.0)) -> Response:
    return _png_response(render_png(_document(key), page, scale))


@app.post("/api/annotate/{key}")
def annotate(key: str, body: AnnotateIn) -> Response:
    """Trả về PDF đã ghi thêm nội dung của người dùng (tệp trên máy chủ không đổi)."""
    path = _document(key)
    try:
        output = apply_annotations(path.read_bytes(), body.pages)
    except PdfError:
        raise
    except Exception as exc:
        log.exception("Không ghi được nội dung vào PDF")
        raise HTTPException(500, "Có lỗi khi tạo PDF.") from exc
    stem = Path(_read_meta(path.parent)["filename"]).stem or "tai-lieu"
    return Response(output, media_type="application/pdf",
                    headers=_attachment(f"{stem}-ghi-chu.pdf"))


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
