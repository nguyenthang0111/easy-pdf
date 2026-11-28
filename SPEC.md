# SPEC: App "PDF Column Inserter" – chèn cột trống vào bảng trong PDF

## 1. Mục tiêu

Web app cho phép người dùng tải lên một file PDF có bảng, chọn vị trí giữa các cột cần chèn cột trống, nhập độ rộng, rồi tải về PDF mới. Chữ, font và đường kẻ của PDF gốc phải được giữ nguyên (không render lại bằng ảnh, không dùng OCR).

Bối cảnh: người dùng học tiếng Nhật (JLPT N2) và cần thêm cột trống vào bảng kanji để tự viết/ôn tập. File mẫu: bảng 4 cột `番号 | 漢字 | 読みかた | 意味`, 19 trang A4 dọc, chữ Nhật + Việt. Yêu cầu gốc: chèn 1 cột trống giữa `漢字|読みかた` và 1 cột trống giữa `読みかた|意味`.

## 2. Phạm vi

Trong phạm vi:
- Upload PDF (tối đa 50 MB), xem trước trang, tự động phát hiện đường kẻ dọc.
- Người dùng chọn một hoặc nhiều đường kẻ dọc làm điểm chèn, nhập độ rộng từng cột trống (pt hoặc mm).
- Sinh PDF mới, tải về.
- Giao diện tiếng Việt.

Ngoài phạm vi (không làm ở bản đầu): OCR, PDF scan, chỉnh sửa chữ, xóa cột, gộp/tách file, đăng nhập tài khoản.

## 3. Công nghệ

- Backend: Python 3.11+, FastAPI. Thư viện: `pdfplumber` (đọc tọa độ), `pypdf` (dựng PDF mới), `pdf2image`/`pdftoppm` (ảnh xem trước).
- Frontend: HTML + JavaScript thuần (hoặc Alpine.js), không cần framework build.
- Chạy trên server Linux của người dùng (uvicorn + nginx reverse proxy). Cung cấp `Dockerfile` và `README.md` hướng dẫn chạy.
- File tạm lưu trong thư mục tạm, tự xóa sau 1 giờ. Không lưu file người dùng lâu dài.

## 4. Luồng người dùng

1. Mở trang, kéo thả PDF vào.
2. App hiển thị trang 1 dưới dạng ảnh, vẽ các đường kẻ dọc được phát hiện bằng vạch màu, đánh số 1..N.
3. Người dùng bấm vào vạch để chọn làm điểm chèn. Mỗi điểm chọn hiện ô nhập độ rộng (mặc định 90 pt). Có thể thêm vạch thủ công bằng cách bấm vào chỗ bất kỳ trên ảnh (lấy tọa độ x).
4. Bấm "Tạo PDF". App xử lý, hiện tiến độ theo trang.
5. Hiện ảnh xem trước trang 1 của kết quả và nút "Tải về".

## 5. API

- `POST /api/upload` (multipart `file`) → `{id, pages, width, height, vlines: [x...]}`
- `GET /api/preview/{id}/{page}?scale=1.0` → ảnh PNG của trang gốc
- `POST /api/process` body `{id, cuts: [{x, width}], header_band: {enabled, height}}` → `{result_id}`
- `GET /api/result/{result_id}` → file PDF
- `GET /api/result-preview/{result_id}/{page}` → PNG xem trước kết quả

## 6. Thuật toán cốt lõi (đã chạy thành công với file mẫu)

### 6.1 Phát hiện đường kẻ dọc

Trong file mẫu, đường kẻ dọc không phải `line` mà là hình chữ nhật mỏng. Dùng `pdfplumber`:

```python
for r in page.rects:
    if r["width"] < 2.5 and r["height"] > 100:   # đường dọc
        xs.append(round(r["x0"], 1))
```

Cũng phải xét `page.lines` (nét thẳng đứng) và `page.edges`. Gom các x gần nhau (sai số < 1 pt) thành một. Chỉ giữ x xuất hiện trên đa số trang. Ở file mẫu các biên cột là x = 18.1, 48.0, 150.4, 220.2, 315.2, 575.0 (chiều rộng trang 595.32 pt).

Đường kẻ ngang cũng là hình chữ nhật mỏng (`height < 2.5`, `width > 100`), tô đen.

### 6.2 Dựng trang mới

Cho trang gốc rộng `W`, cao `H`; các điểm chèn `x_1 < x_2 < ...` (tọa độ biên cột), độ rộng cột trống `G_k`.

1. Nạp mọi trang gốc vào `PdfWriter`. Với mỗi trang, tạo một Form XObject `/Orig` từ nội dung trang: `BBox [0 0 W H]`, `Resources` lấy từ trang, dữ liệu là content stream đã giải mã (`page.get_contents().get_data()`).
2. Tạo trang trống mới, rộng `W + sum(G_k)`, cao `H`. Resources chỉ chứa `/Orig`.
3. Chia chiều ngang trang gốc thành các đoạn tại mỗi `x_k`. Mỗi đoạn dịch sang phải một lượng `dx = tổng G của các cột trống nằm bên trái đoạn đó`. Content stream của trang mới cho mỗi đoạn:

```
q <x0+dx> 0 <x1-x0> H re W n 1 0 0 1 <dx> 0 cm /Orig Do Q
```

Lưu ý quan trọng: hình chữ nhật cắt (clip) phải viết trong tọa độ ĐÃ dịch (`x0+dx`), vì lệnh `re W n` đứng trước `cm`. Viết sai thì các cột chồng lên nhau (đã gặp lỗi này).

4. Các đoạn kề nhau phải chồng lên nhau một chút ở đường kẻ dọc: đoạn trái kết thúc tại `x_k + 0.9` (hết bề dày vạch), đoạn phải bắt đầu tại `x_k` (đầu vạch). Nhờ vậy vạch biên cột xuất hiện ở cả hai mép của cột trống, bảng vẫn khép kín.
5. Đường kẻ ngang: với mỗi hình chữ nhật mỏng nằm ngang cắt qua điểm chèn (`x0 <= x_k` và `x1 >= x_k + 1`), vẽ thêm một hình chữ nhật tô đen cùng tung độ và bề dày, phủ kín khoảng trống của cột trống mới. Tung độ PDF = `H - bottom` (pdfplumber dùng gốc tọa độ ở trên).
6. Dải tiêu đề trên cùng của trang 1 (tiêu đề + logo nằm phía trên bảng, tung độ nhỏ hơn đỉnh bảng): không cắt theo cột. Tách riêng: nửa trái dịch `+G_total/2`, nửa phải (logo) dịch `+G_total`, để tiêu đề vẫn ở giữa trang mới. Số trang ở chân trang nằm gần giữa nên chạy qua đoạn giữa là tự nhiên căn giữa lại.
7. Xóa các trang gốc khỏi writer, ghi file.

### 6.3 Các cạnh tranh cần xử lý

- Ký tự có ô bao (bbox) vượt quá đường kẻ 0.1 pt (ví dụ "う", "ん" cuối ô): không sao vì glyph thực nằm trong ô; kiểm tra `x0 < b < x1` chỉ để cảnh báo, không lỗi.
- Dòng bảng tràn xuống đáy trang (cột kanji của dòng kế tiếp nằm ngoài khung): không được coi là chân trang; vẫn chia theo cột như phần thân.
- Một số trang có đường kẻ ngang bắt đầu ở x khác nhau (19.0 hoặc 151.2): vẫn xử lý đúng nhờ điều kiện cắt qua điểm chèn.
- Trang có kích thước khác nhau trong cùng file: xử lý theo từng trang.
- PDF mã hóa hoặc scan (không có text): báo lỗi rõ ràng bằng tiếng Việt, không xử lý.

## 7. Giao diện

- Một trang duy nhất, nền sáng, bố cục hai cột: trái là ảnh xem trước có vạch chọn, phải là danh sách điểm chèn với ô độ rộng.
- Nút "Tải PDF lên", "Tạo PDF", "Tải về".
- Hiện kích thước trang kết quả và nhắc: "Trang rộng hơn A4; khi in hãy chọn Vừa trang".
- Nút tùy chọn "Co về khổ A4": thu nhỏ trang kết quả bằng `Transformation().scale(...)` của pypdf (mặc định tắt).

## 8. Kiểm thử và tiêu chí hoàn thành

- Dùng file mẫu `tong-hop-kanji-n2.pdf` (19 trang), điểm chèn x = 220.2 và x = 315.2, độ rộng 90 pt mỗi cột:
  - Kết quả 19 trang, kích thước 775.32 × 841.92 pt.
  - Nội dung chữ ở các cột cũ giữ nguyên (so sánh text trích bằng `pdfplumber` trước/sau, sau khi gộp theo hàng).
  - Đường kẻ ngang chạy liền qua cột trống, hai cột trống có viền trái và phải.
  - Tiêu đề trang 1 và số trang ở giữa.
- Test tự động bằng `pytest`: phát hiện vạch, kích thước trang kết quả, số trang, và bảo toàn text.
- Test thủ công: render PNG các trang 1, 2 và trang cuối để xem bằng mắt.

## 9. Cấu trúc dự án đề xuất

```
pdf-column-inserter/
  app/main.py          # FastAPI
  app/pdf_core.py      # detect_vlines(), insert_columns()
  app/static/index.html, app.js, style.css
  tests/test_core.py, tests/sample.pdf
  Dockerfile, requirements.txt, README.md
```

Yêu cầu khi làm: tách thuật toán ra `pdf_core.py` để dùng được cả bằng dòng lệnh (`python -m app.pdf_core in.pdf out.pdf --cut 220.2:90 --cut 315.2:90`), có type hint, không dùng thư viện cần cài thêm ngoài `requirements.txt`.
