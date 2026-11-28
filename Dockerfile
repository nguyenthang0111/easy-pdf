FROM python:3.12-slim

# poppler-utils cung cấp pdftoppm để tạo ảnh xem trước
RUN apt-get update \
    && apt-get install -y --no-install-recommends poppler-utils \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

RUN useradd --system --no-create-home appuser
USER appuser

ENV PYTHONUNBUFFERED=1
EXPOSE 8000
# Giữ 1 worker: tiến độ xử lý được lưu trong bộ nhớ của tiến trình.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers"]
