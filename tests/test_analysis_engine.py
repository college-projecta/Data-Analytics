import io
import zipfile

import pandas as pd
import pytest
from werkzeug.datastructures import FileStorage

import analysis_engine as engine


def upload(filename, data):
    return FileStorage(stream=io.BytesIO(data), filename=filename)


def csv_bytes(text="region,sales\nEast,10\nWest,20\n"):
    return text.encode("utf-8")


def xlsx_bytes():
    buf = io.BytesIO()
    pd.DataFrame({"city": ["Pune", "Mumbai"], "score": [91, 85]}).to_excel(buf, index=False)
    return buf.getvalue()


def zip_bytes(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files:
            archive.writestr(name, data)
    return buf.getvalue()


def test_csv_load_and_summarize():
    datasets = engine.load_uploaded_datasets(upload("sales.csv", csv_bytes()))
    assert len(datasets) == 1
    name, df = datasets[0]
    assert name == "sales.csv"
    assert list(df.columns) == ["region", "sales"]
    result = engine.summarize(df, "")
    assert result
    assert any("sales" in title for title, _ in result)


def test_xlsx_load():
    datasets = engine.load_uploaded_datasets(upload("scores.xlsx", xlsx_bytes()))
    assert len(datasets) == 1
    assert datasets[0][0] == "scores.xlsx"
    assert datasets[0][1]["score"].tolist() == [91, 85]


def test_zip_analyzes_every_supported_spreadsheet():
    archive = zip_bytes([
        ("folder/sales.csv", csv_bytes()),
        ("scores.xlsx", xlsx_bytes()),
        ("notes.txt", b"ignored"),
        ("__MACOSX/._hidden.csv", csv_bytes()),
    ])
    datasets = engine.load_uploaded_datasets(upload("all-files.zip", archive))
    assert [name for name, _ in datasets] == ["sales.csv", "scores.xlsx"]
    assert len(datasets) == 2


def test_zip_rejects_no_supported_spreadsheets():
    with pytest.raises(ValueError, match="No supported"):
        engine.load_uploaded_datasets(upload("empty.zip", zip_bytes([("readme.txt", b"hi")])))


def test_zip_rejects_path_traversal():
    malicious = zip_bytes([("../outside.csv", csv_bytes())])
    with pytest.raises(ValueError, match="unsafe file path"):
        engine.load_uploaded_datasets(upload("unsafe.zip", malicious))


def test_zip_rejects_corrupt_archive():
    with pytest.raises(ValueError, match="invalid or damaged"):
        engine.load_uploaded_datasets(upload("broken.zip", b"not a zip archive"))


def test_upload_rejects_wrong_extension():
    with pytest.raises(ValueError, match="Unsupported file type"):
        engine.load_uploaded_datasets(upload("notes.txt", b"hello"))


def test_upload_rejects_empty_file():
    with pytest.raises(ValueError, match="empty"):
        engine.load_uploaded_datasets(upload("empty.csv", b""))


def test_upload_rejects_over_20mb(monkeypatch):
    monkeypatch.setattr(engine, "MAX_UPLOAD_BYTES", 8)
    with pytest.raises(ValueError, match="20 MB"):
        engine.load_uploaded_datasets(upload("large.csv", b"123456789"))


def test_zip_rejects_more_than_configured_spreadsheets(monkeypatch):
    monkeypatch.setattr(engine, "MAX_SPREADSHEETS_IN_ZIP", 1)
    archive = zip_bytes([("a.csv", csv_bytes()), ("b.csv", csv_bytes())])
    with pytest.raises(ValueError, match="more than 1"):
        engine.load_uploaded_datasets(upload("many.zip", archive))


def test_zip_combined_row_limit(monkeypatch):
    monkeypatch.setattr(engine, "MAX_TOTAL_ROWS_IN_ZIP", 2)
    archive = zip_bytes([("a.csv", csv_bytes()), ("b.csv", csv_bytes())])
    with pytest.raises(ValueError, match="total data rows"):
        engine.load_uploaded_datasets(upload("many-rows.zip", archive))


def test_chart_returns_png_or_none():
    df = pd.DataFrame({"value": [2, 3, 4]})
    chart_data = engine.chart(df)
    assert chart_data.startswith(b"\x89PNG")
    assert engine.chart(pd.DataFrame({"label": ["a", "b"]})) is None


def test_combined_pdf_contains_all_datasets():
    datasets = []
    for name, data in [("one.csv", csv_bytes()), ("two.csv", csv_bytes("region,sales\nNorth,7\nSouth,8\n"))]:
        df = engine.load_uploaded_datasets(upload(name, data))[0][1]
        datasets.append((name, df, engine.summarize(df, "")))
    pdf = engine.report_many(datasets, "show overview")
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 500


def test_excel_enforces_row_limit_during_read(monkeypatch):
    monkeypatch.setattr(engine, "MAX_ROWS", 1)
    with pytest.raises(ValueError, match="more than 1 rows"):
        engine.load_uploaded_datasets(upload("scores.xlsx", xlsx_bytes()))


def test_zip_rejects_excessive_compression_ratio():
    highly_compressed = zip_bytes([("large.csv", b"col\n" + b"a" * 2_000_000)])
    with pytest.raises(ValueError, match="compression ratio is too high"):
        engine.load_uploaded_datasets(upload("ratio.zip", highly_compressed))


def test_zip_rejects_symbolic_links():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        info = zipfile.ZipInfo("link.csv")
        info.external_attr = (0o120777 << 16)
        archive.writestr(info, csv_bytes())
    with pytest.raises(ValueError, match="symbolic link"):
        engine.load_uploaded_datasets(upload("symlink.zip", buf.getvalue()))


def test_zip_rejects_too_many_archive_entries(monkeypatch):
    monkeypatch.setattr(engine, "MAX_ZIP_ENTRIES", 2)
    archive = zip_bytes([
        ("one.txt", b"1"),
        ("two.txt", b"2"),
        ("three.txt", b"3"),
    ])
    with pytest.raises(ValueError, match="too many entries"):
        engine.load_uploaded_datasets(upload("entries.zip", archive))


def test_combined_word_report_contains_all_datasets():
    datasets = []
    for name, data in [
        ("one.csv", csv_bytes()),
        ("two.csv", csv_bytes("region,sales\nNorth,7\nSouth,8\n")),
    ]:
        df = engine.load_uploaded_datasets(upload(name, data))[0][1]
        datasets.append((name, df, engine.summarize(df, "")))
    word_bytes = engine.report_many_word(datasets, "show overview")
    assert word_bytes.startswith(b"PK")
    with zipfile.ZipFile(io.BytesIO(word_bytes)) as archive:
        document_xml = archive.read("word/document.xml").decode("utf-8")
        assert "one.csv" in document_xml
        assert "two.csv" in document_xml


def test_analysis_engine_basics_for_report_builder():
    from report_builder import build_dataset_analysis, report_many
    df = pd.DataFrame({
        "record_date": pd.date_range("2026-01-01", periods=60, freq="D"),
        "region": ["North", "South", "West"] * 20,
        "amount": [10, 20, 80, 30, 40, 120] * 10,
        "fraud_flag": [0, 0, 1] * 20,
    })
    analysis = build_dataset_analysis("credit_card_fraud_analysis.csv", df, "")
    assert analysis["target"] == "fraud_flag"
    assert analysis["quality"]["complete_pct"] == 100
    assert analysis["visuals"]["balance"]
    assert analysis["visuals"]["amounts"]
    assert analysis["visuals"]["distributions"]
    pdf = report_many([("credit_card_fraud_analysis.csv", df, analysis)], "")
    assert pdf.startswith(b"%PDF")
    assert len(pdf) > 10000


def test_report_builder_handles_dataset_without_dates_or_target():
    from report_builder import build_dataset_analysis, report_many
    df = pd.DataFrame({
        "department": ["A", "B", "C", "A", "B", "C"] * 15,
        "sales": [10, 25, 33, 17, 29, 41] * 15,
        "cost": [5, 14, 21, 8, 15, 28] * 15,
    })
    analysis = build_dataset_analysis("department_sales.csv", df, "")
    assert analysis["target"] is None
    assert not analysis["visuals"]["trends"]
    assert analysis["visuals"]["relationships"]
    assert report_many([("department_sales.csv", df, analysis)], "").startswith(b"%PDF")
