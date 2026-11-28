# PDF Column Inserter

Chèn cột trống vào bảng trong PDF. Chữ, font và đường kẻ vẫn là vector: không render lại thành ảnh, không OCR.
Đặc tả đầy đủ nằm trong [SPEC.md](SPEC.md).

## Viết và ghi chú

Cách học trực tiếp: tải PDF lên, chọn vạch cần chèn, bấm **Tạo cột và viết luôn**, rồi viết ngay vào cột trống.
Không cần tải file về.

- **Chỉ tạo PDF để tải/in:** tạo file có cột trống mà không mở trang viết.
- **Không thêm cột, viết trên file gốc:** viết thẳng lên PDF đã tải lên.

### Trên tablet và điện thoại

- **Hai ngón:** chụm để phóng to, kéo để cuộn. Thao tác này không để lại nét.
- **Một ngón:** dùng công cụ đang chọn. Chọn **Cuộn** (✋) nếu chỉ muốn lướt trang.
- **Bút cảm ứng:** khi nhận ra bút, app tự tắt **Vẽ bằng ngón tay** để tránh lỗi tì tay. Ngón tay vẫn cuộn,
  gõ chữ và chọn đối tượng được. Có thể bật lại trong **Tùy chỉnh**.
- **Tùy chỉnh:** màu, độ dày nét, cỡ chữ, **Xóa cả trang**.
- Chạm hai lần vào chữ hoặc ghi chú (khi đang chọn công cụ **Chọn**) để sửa.
  Khi có đối tượng đang được chọn, nút **Xóa** hiện ở cuối vùng trang.
- Điện thoại mở sẵn ở cột trống đầu tiên. Chạm vào số phần trăm (trên tablet) để xem vừa chiều rộng.

Mở từ thiết bị khác trong cùng mạng Wi-Fi: chạy uvicorn với `--host 0.0.0.0`, rồi mở `http://<IP máy tính>:8000`.
Chỉ làm vậy trên mạng tin cậy, vì app không có đăng nhập. Bài viết lưu riêng trên từng thiết bị.

### Danh sách công cụ

| Công cụ | Phím | Cách dùng |
|---|---|---|
| Chọn | V | Kéo để di chuyển, kéo nút góc dưới phải để đổi cỡ. Bấm đúp vào chữ/ghi chú để sửa |
| Chữ | T | Bấm lên trang rồi gõ. Bấm ra ngoài, `Esc` hoặc `Ctrl+Enter` để xong |
| Ghi chú | N | Ô nền vàng, tự xuống dòng |
| Bút, Dạ quang | P, H | Viết tay bằng chuột, ngón tay hoặc bút cảm ứng |
| Đường, Khung, Elip | L, R, O | Kéo để vẽ |
| Ảnh | | Chèn ảnh vào giữa vùng đang xem |
| Tẩy | E | Chạm hoặc quét qua để xóa **cả đối tượng** (cả nét bút) |

Xóa đối tượng đang chọn bằng `Delete`. Hoàn tác và làm lại bằng `Ctrl+Z`, `Ctrl+Y`.
Đổi màu, cỡ chữ hoặc nét khi đang chọn sẽ áp dụng cho đối tượng đó.

**Lưu trữ:** nội dung được tự lưu trong trình duyệt (IndexedDB), không lưu lâu dài trên máy chủ.

- Để viết tiếp, tải lại **đúng file PDF đó** (nếu có thêm cột thì dùng cùng vị trí, độ rộng và tùy chọn),
  rồi mở lại trang viết. Nội dung vẫn xóa và sửa được.
- Đổi trình duyệt, đổi máy, đổi địa chỉ web hoặc xóa dữ liệu trình duyệt thì mất bản đang viết.
- Nút **Tải PDF** ghi nội dung vào file. Trong file đã tải về, nội dung đó không còn xóa được bằng app,
  nên hãy giữ file gốc.
- Chữ và nét vẽ trong PDF là vector. Font dùng là Noto Sans và Noto Sans JP
  (giấy phép [OFL](app/static/fonts/OFL.txt)); biểu tượng cảm xúc (emoji) không được hỗ trợ.

## Chạy trên máy cá nhân

Cần Python 3.11 trở lên.

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Linux/macOS:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8000
```

Sau đó mở <http://127.0.0.1:8000>.

Ảnh xem trước được tạo bằng `pdftoppm` (gói `poppler-utils`) nếu máy có; nếu không thì dùng PDFium
(`pypdfium2`), nên trên Windows không cần cài thêm gì.

## Chạy bằng Docker (server Linux)

```bash
docker build -t pdf-column-inserter .
docker run -d --name pdfci --restart unless-stopped -p 127.0.0.1:8000:8000 pdf-column-inserter
```

Đặt nginx phía trước theo mẫu [nginx.conf.example](nginx.conf.example): đổi `server_name`, chép vào
`/etc/nginx/conf.d/`, rồi chạy `nginx -t && systemctl reload nginx`. Nên bật HTTPS (ví dụ bằng certbot).

Lưu ý khi triển khai:

- **Chỉ chạy 1 worker uvicorn**, vì tiến độ xử lý được lưu trong bộ nhớ. Khi khởi động lại, các tác vụ cũ bị mất.
- Ứng dụng **không có đăng nhập và không giới hạn tần suất**. Nếu mở ra Internet, hãy thêm `auth_basic`
  hoặc `limit_req` trong nginx.
- File tạm nằm trong `<thư mục tạm>/pdf-column-inserter` (đổi bằng biến môi trường `PDFCI_DATA_DIR`).
  File không được dùng quá 1 giờ sẽ bị xóa tự động (trang viết đang mở sẽ gia hạn); việc dọn chạy mỗi 5 phút.

## Dùng bằng dòng lệnh

```bash
python -m app.pdf_core in.pdf --detect                     # xem tọa độ các đường kẻ dọc
python -m app.pdf_core in.pdf out.pdf --cut 220.2:90 --cut 315.2:90
```

| Tùy chọn | Ý nghĩa |
|---|---|
| `--cut X:RỘNG` | Điểm chèn và độ rộng cột trống, đơn vị pt (1 mm ≈ 2.835 pt) |
| `--header-height H` | Chiều cao dải tiêu đề trang 1 (mặc định: tự suy từ đỉnh bảng) |
| `--header-split X` | Vị trí ngăn giữa tiêu đề và logo (mặc định: tự phát hiện) |
| `--no-header` | Cắt cả dải tiêu đề theo cột |
| `--fit-a4` | Co trang kết quả về khổ A4 |

## API

| Phương thức | Đường dẫn | Mô tả |
|---|---|---|
| POST | `/api/upload` | multipart `file` → `{id, pages, width, height, vlines, header_height}` |
| GET | `/api/preview/{id}/{page}?scale=1.0` | PNG trang gốc |
| POST | `/api/process` | `{id, cuts: [{x, width}], header_band: {enabled, height, split?}, fit_a4}` → `{result_id}` |
| GET | `/api/progress/{result_id}` | `{status: running\|done\|error, done, total, error}` |
| GET | `/api/result/{result_id}` | File PDF (409 nếu chưa xong) |
| GET | `/api/result-preview/{result_id}/{page}` | PNG trang kết quả |

API của trang viết:

| Phương thức | Đường dẫn | Mô tả (`key` là `id` hoặc `result_id`) |
|---|---|---|
| GET | `/api/doc/{key}` | `{pages: [{width, height}], filename, fingerprint}`, đồng thời gia hạn file tạm |
| GET | `/api/doc/{key}/preview/{page}` | PNG của trang |
| POST | `/api/annotate/{key}` | `{pages: {"1": [đối tượng]}}` → file PDF; cấu trúc đối tượng xem `app/annotate.py` |

`/api/process` chạy ở nền để giao diện hiển thị được tiến độ từng trang qua `/api/progress`.

## Kiểm thử

```bash
pip install -r requirements-dev.txt
pytest
```

`tests/sample.pdf` là file tự sinh (`python -m tests.make_sample`), mô phỏng bố cục file mẫu và chỉ dùng chữ ASCII.
Nếu đặt file thật vào `tests/tong-hop-kanji-n2.pdf`, các test phát hiện vạch, kích thước, số trang và
bảo toàn chữ sẽ chạy thêm trên file đó.

## Hạn chế đã biết

- **Tìm kiếm và sao chép chữ:** mỗi trang kết quả vẽ lại trang gốc nhiều lần rồi cắt (clip). Một số phần mềm đọc
  hoặc trích xuất chữ bỏ qua vùng cắt, nên có thể thấy chữ lặp lại hoặc kết quả tìm kiếm ở vị trí không nhìn thấy.
  Hiển thị và in không bị ảnh hưởng.
- Liên kết, chú thích, trường biểu mẫu và mục lục (bookmark) của PDF gốc không được chép sang.
- Đường ngang được nối qua cột trống luôn tô **màu đen**. Màu nền của hàng (nếu có) không được tô vào cột trống.
- Tiêu đề và logo được tách tại khoảng trống lớn nhất ở phía phải dải tiêu đề. Nếu tách sai, hãy tắt tùy chọn
  giữ tiêu đề, hoặc dùng `--header-split`.
- Không hỗ trợ PDF mã hóa và PDF scan.
- Trang viết không sửa hay xóa được chữ có sẵn trong PDF.
