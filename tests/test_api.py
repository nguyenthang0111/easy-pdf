from __future__ import annotations

import io
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app import main

SAMPLE = Path(__file__).with_name("sample.pdf")
PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    with TestClient(main.app) as test_client:
        yield test_client


def upload(client: TestClient, data: bytes, name: str = "bảng kanji.pdf"):
    return client.post("/api/upload", files={"file": (name, data, "application/pdf")})


def test_full_flow(client: TestClient) -> None:
    info = upload(client, SAMPLE.read_bytes()).json()
    assert info["pages"] == 19
    assert (info["width"], info["height"]) == (595.32, 841.92)
    assert info["vlines"] == [18.1, 48.0, 150.4, 220.2, 315.2, 575.0]

    assert client.get(f"/api/preview/{info['id']}/1?scale=1.0").content.startswith(PNG)
    assert client.get(f"/api/preview/{info['id']}/99").status_code == 404

    body = {
        "id": info["id"],
        "cuts": [{"x": 220.2, "width": 90}, {"x": 315.2, "width": 90}],
        "header_band": {"enabled": True, "height": info["header_height"]},
    }
    result_id = client.post("/api/process", json=body).json()["result_id"]
    for _ in range(300):
        job = client.get(f"/api/progress/{result_id}").json()
        if job["status"] != "running":
            break
        time.sleep(0.1)
    assert job == {"status": "done", "done": 19, "total": 19, "error": None}

    response = client.get(f"/api/result/{result_id}")
    assert "attachment" in response.headers["content-disposition"]
    assert "them-cot.pdf" in response.headers["content-disposition"]
    assert len(PdfReader(io.BytesIO(response.content)).pages) == 19
    assert client.get(f"/api/result-preview/{result_id}/19").content.startswith(PNG)


def test_errors(client: TestClient) -> None:
    response = upload(client, b"not a pdf")
    assert response.status_code == 400 and "PDF" in response.json()["detail"]
    assert upload(client, b"0" * (main.MAX_UPLOAD + 1)).status_code == 413
    assert client.get(f"/api/result/{'0' * 32}").status_code == 404
    body = {"id": "../../etc", "cuts": [{"x": 10, "width": 10}]}
    assert client.post("/api/process", json=body).status_code == 404


def test_cleanup_removes_expired_files(client: TestClient, tmp_path: Path) -> None:
    key = upload(client, SAMPLE.read_bytes()).json()["id"]
    main.cleanup(now=time.time() + 60)
    assert (tmp_path / key).exists()
    main.cleanup(now=time.time() + main.TTL_SECONDS + 60)
    assert not (tmp_path / key).exists()
