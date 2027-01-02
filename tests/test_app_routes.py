import io
import re
import zipfile

import pandas as pd
import pytest
from werkzeug.test import EnvironBuilder

import app as webapp


@pytest.fixture()
def client():
    webapp.app.config.update(TESTING=True, SECRET_KEY="test-secret-key-at-least-32-bytes-long")
    webapp.REPORT_CACHE.clear()
    with webapp.app.test_client() as test_client:
        test_client.environ_base["wsgi.url_scheme"] = "https"
        yield test_client
    webapp.REPORT_CACHE.clear()


def csrf(client):
    page = client.get("/")
    assert page.status_code == 200
    match = re.search(rb'name="csrf_token" id="csrfToken" value="([^"]+)"', page.data)
    assert match, "Home page must render a CSRF token"
    return match.group(1).decode()


def test_home_page_and_security_headers(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"Prism Data Studio" in response.data
    assert b".zip" in response.data
    assert response.headers["Cache-Control"].startswith("no-store")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_health_endpoint(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.data == b"ok"


def test_analyze_csv_and_download_private_pdf(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "question": "",
            "file": (io.BytesIO(b"region,sales\nEast,10\nWest,20\n"), "sales.csv"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert len(payload["datasets"]) == 1
    assert payload["datasets"][0]["rows"] == 2
    download = client.get(payload["download_url"])
    assert download.status_code == 200
    assert download.mimetype == "application/pdf"
    assert download.data.startswith(b"%PDF")


def test_analyze_multiple_spreadsheets_in_zip(client):
    csv = b"region,sales\nEast,10\nWest,20\n"
    xlsx_buffer = io.BytesIO()
    pd.DataFrame({"city": ["Pune", "Mumbai"], "score": [91, 85]}).to_excel(xlsx_buffer, index=False)
    archive_buffer = io.BytesIO()
    with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("sales.csv", csv)
        archive.writestr("scores.xlsx", xlsx_buffer.getvalue())
        archive.writestr("ignore.txt", "not a spreadsheet")

    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "question": "",
            "file": (io.BytesIO(archive_buffer.getvalue()), "multiple.zip"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert {item["name"] for item in payload["datasets"]} == {"sales.csv", "scores.xlsx"}
    assert len(payload["datasets"]) == 2
    assert client.get(payload["download_url"]).data.startswith(b"%PDF")


def test_rejects_missing_csrf(client):
    response = client.post(
        "/analyze",
        data={"file": (io.BytesIO(b"a,b\n1,2\n"), "a.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert "session expired" in response.get_json()["error"].lower()


def test_private_pdf_not_accessible_from_another_browser(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"a,b\n1,2\n"), "private.csv"),
        },
        content_type="multipart/form-data",
    )
    url = response.get_json()["download_url"]
    other_browser = webapp.app.test_client()
    assert other_browser.get(url).status_code == 404


def test_failed_new_analysis_invalidates_previous_pdf(client):
    token = csrf(client)
    ok = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"a,b\n1,2\n"), "first.csv"),
        },
        content_type="multipart/form-data",
    )
    old_url = ok.get_json()["download_url"]
    fail = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"bad file"), "wrong.txt"),
        },
        content_type="multipart/form-data",
    )
    assert fail.status_code == 400
    assert client.get(old_url).status_code == 404


def test_upload_stream_stays_in_memory():
    request_obj = webapp.MemoryOnlyRequest(EnvironBuilder().get_environ())
    stream = request_obj._get_file_stream(1024, "text/csv", "test.csv", 1024)
    assert isinstance(stream, io.BytesIO)
    stream.close()


def test_analyze_and_download_word_report(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "report_format": "docx",
            "file": (io.BytesIO(b"region,sales\nEast,10\nWest,20\n"), "sales.csv"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["download_name"].endswith(".docx")
    download = client.get(payload["download_url"])
    assert download.status_code == 200
    assert download.mimetype == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert download.data.startswith(b"PK")
    with zipfile.ZipFile(io.BytesIO(download.data)) as docx:
        assert "word/document.xml" in docx.namelist()


def test_invalid_report_format_is_rejected(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "report_format": "html",
            "file": (io.BytesIO(b"a,b\n1,2\n"), "data.csv"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert "choose pdf or word" in response.get_json()["error"].lower()


def test_word_report_is_private_to_browser(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "report_format": "docx",
            "file": (io.BytesIO(b"a,b\n1,2\n"), "private.csv"),
        },
        content_type="multipart/form-data",
    )
    url = response.get_json()["download_url"]
    other_browser = webapp.app.test_client()
    assert other_browser.get(url).status_code == 404


def test_clear_session_invalidates_report(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "file": (io.BytesIO(b"a,b\n1,2\n"), "data.csv"),
        },
        content_type="multipart/form-data",
    )
    report_url = response.get_json()["download_url"]
    assert client.get(report_url).status_code == 200
    clear = client.post("/clear", headers={"X-CSRF-Token": token})
    assert clear.status_code == 200
    assert clear.get_json()["ok"] is True
    assert client.get(report_url).status_code == 404


def test_clear_session_requires_csrf(client):
    csrf(client)
    response = client.post("/clear")
    assert response.status_code == 400


def test_analyze_upload_ui_has_progress_and_size_guard(client):
    page = client.get("/")
    assert page.status_code == 200
    assert b"uploadProgress" in page.data
    assert b"XMLHttpRequest" in page.data
    assert b"20 * 1024 * 1024" in page.data
    assert b"115000" in page.data
    assert b"fetch('/analyze'" not in page.data


def test_structured_report_sections_are_returned_for_csv(client):
    token = csrf(client)
    response = client.post(
        "/analyze",
        data={
            "csrf_token": token,
            "question": "",
            "file": (io.BytesIO(b"region,amount,fee\nNorth,10,1\nSouth,20,2\nEast,30,3\nWest,40,4\n"), "transactions.csv"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 200
    dataset = response.get_json()["datasets"][0]
    assert dataset["executive_summary"]
    assert len(dataset["metrics"]) == 4
    assert dataset["findings"]
    assert "<table" in dataset["profile_html"]
    assert dataset["visuals"]
    assert dataset["quality"]["missing_cells"] == 0
