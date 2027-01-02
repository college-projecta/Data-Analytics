import re
import zipfile
from io import BytesIO
from pathlib import PurePosixPath
from xml.sax.saxutils import escape

import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, PageBreak
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from docx import Document
from docx.shared import Inches

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_UNZIPPED_BYTES = 200 * 1024 * 1024
MAX_ZIP_ENTRIES = 100
MAX_SPREADSHEETS_IN_ZIP = 25
MAX_SINGLE_FILE_BYTES = 200 * 1024 * 1024
MAX_ROWS = 300_000
MAX_TOTAL_ROWS_IN_ZIP = 300_000
MAX_COLUMNS_PER_FILE = 250
MAX_CELLS_PER_FILE = 10_000_000
MAX_TOTAL_CELLS_IN_ZIP = 10_000_000
MAX_EXCEL_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_EXCEL_ARCHIVE_ENTRIES = 1000
MAX_EXCEL_COMPRESSION_RATIO = 500
SUPPORTED_EXTENSIONS = {".csv", ".xlsx", ".xls", ".xlsm"}


def _validate_excel_archive(filename, data):
    """Validate the ZIP container used by XLSX/XLSM before a spreadsheet parser opens it."""
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError(f"'{PurePosixPath(filename).name}' is not a valid XLSX/XLSM workbook.") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_EXCEL_ARCHIVE_ENTRIES:
            raise ValueError(f"'{PurePosixPath(filename).name}' contains too many internal workbook entries.")
        total_size = 0
        for info in infos:
            normalized = info.filename.replace("\\", "/")
            path = PurePosixPath(normalized)
            if normalized.startswith("/") or ".." in path.parts:
                raise ValueError(f"'{PurePosixPath(filename).name}' contains an unsafe internal workbook path.")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"'{PurePosixPath(filename).name}' contains a symbolic link.")
            if info.flag_bits & 0x1:
                raise ValueError(f"'{PurePosixPath(filename).name}' is password-protected.")
            if info.file_size and info.compress_size == 0:
                raise ValueError(f"'{PurePosixPath(filename).name}' contains a suspicious compressed entry.")
            if info.compress_size and info.file_size / info.compress_size > MAX_EXCEL_COMPRESSION_RATIO:
                raise ValueError(f"'{PurePosixPath(filename).name}' has an unsafe internal compression ratio.")
            total_size += info.file_size
            if total_size > MAX_EXCEL_ARCHIVE_BYTES:
                raise ValueError(f"'{PurePosixPath(filename).name}' expands beyond the 100 MB workbook safety limit.")


def _read_table(filename, data):
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported spreadsheet type in upload: {suffix or 'unknown'}.")

    try:
        if suffix == ".csv":
            try:
                df = pd.read_csv(BytesIO(data), nrows=MAX_ROWS + 1, encoding="utf-8-sig", low_memory=False)
            except UnicodeDecodeError:
                df = pd.read_csv(BytesIO(data), nrows=MAX_ROWS + 1, encoding="cp1252", low_memory=False)
        else:
            if suffix in {".xlsx", ".xlsm"}:
                _validate_excel_archive(filename, data)
            df = pd.read_excel(BytesIO(data), nrows=MAX_ROWS + 1)
    except (pd.errors.EmptyDataError, zipfile.BadZipFile, ValueError, ImportError) as exc:
        raise ValueError(f"Could not read '{PurePosixPath(filename).name}'. Make sure it is a valid CSV or Excel file.") from exc
    except Exception as exc:
        raise ValueError(f"Could not read '{PurePosixPath(filename).name}'. Check that this spreadsheet is not damaged or password-protected.") from exc

    if df.empty:
        raise ValueError(f"'{PurePosixPath(filename).name}' has no data rows.")
    if len(df) > MAX_ROWS:
        raise ValueError(f"'{PurePosixPath(filename).name}' has more than {MAX_ROWS:,} rows. Please split it into smaller files.")
    if len(df.columns) == 0:
        raise ValueError(f"'{PurePosixPath(filename).name}' has no usable columns.")
    if len(df.columns) > MAX_COLUMNS_PER_FILE:
        raise ValueError(f"'{PurePosixPath(filename).name}' has more than {MAX_COLUMNS_PER_FILE} columns.")
    if df.size > MAX_CELLS_PER_FILE:
        raise ValueError(f"'{PurePosixPath(filename).name}' has more than {MAX_CELLS_PER_FILE:,} data cells.")
    return df


def _read_zip(data):
    datasets = []
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ValueError("This ZIP file is invalid or damaged.") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"The ZIP contains too many entries (maximum {MAX_ZIP_ENTRIES}).")
        total_size = 0
        candidates = []

        for info in infos:
            if info.is_dir():
                continue
            normalized = info.filename.replace("\\", "/")
            path = PurePosixPath(normalized)
            if normalized.startswith("/") or ".." in path.parts or (len(normalized) > 1 and normalized[1] == ":"):
                raise ValueError("The ZIP contains an unsafe file path and was rejected.")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError("The ZIP contains a symbolic link and was rejected.")
            if info.flag_bits & 0x1:
                raise ValueError("Password-protected ZIP entries are not supported.")
            suffix = path.suffix.lower()
            if suffix not in SUPPORTED_EXTENSIONS:
                continue
            if any(part.startswith(".") for part in path.parts) or "__MACOSX" in path.parts:
                continue
            if info.file_size > MAX_SINGLE_FILE_BYTES:
                raise ValueError(f"'{path.name}' is larger than the allowed uncompressed size.")
            total_size += info.file_size
            if total_size > MAX_UNZIPPED_BYTES:
                raise ValueError("The ZIP expands beyond the 200 MB safety limit.")
            if info.file_size and info.compress_size == 0:
                raise ValueError("The ZIP contains a suspicious compressed entry.")
            if info.compress_size and info.file_size / info.compress_size > 200:
                raise ValueError("The ZIP compression ratio is too high and was rejected.")
            candidates.append(info)

        if not candidates:
            raise ValueError("No supported CSV or Excel spreadsheets were found inside this ZIP.")
        if len(candidates) > MAX_SPREADSHEETS_IN_ZIP:
            raise ValueError(f"The ZIP contains more than {MAX_SPREADSHEETS_IN_ZIP} supported spreadsheets.")

        # Nothing is extracted to disk. Each member is read directly into memory.
        total_rows = 0
        total_cells = 0
        for info in candidates:
            try:
                member_data = archive.read(info)
            except (RuntimeError, zipfile.BadZipFile, OSError) as exc:
                raise ValueError(f"Could not safely read '{PurePosixPath(info.filename).name}' from the ZIP.") from exc
            if len(member_data) != info.file_size:
                raise ValueError(f"'{PurePosixPath(info.filename).name}' is incomplete.")
            df = _read_table(info.filename, member_data)
            total_rows += len(df)
            total_cells += int(df.size)
            if total_rows > MAX_TOTAL_ROWS_IN_ZIP:
                raise ValueError(f"The ZIP contains more than {MAX_TOTAL_ROWS_IN_ZIP:,} total data rows.")
            if total_cells > MAX_TOTAL_CELLS_IN_ZIP:
                raise ValueError(f"The ZIP contains more than {MAX_TOTAL_CELLS_IN_ZIP:,} total data cells.")
            display_name = PurePosixPath(info.filename.replace("\\", "/")).name
            datasets.append((display_name, df))

    return datasets


def load_uploaded_datasets(upload):
    """Read one CSV/Excel file or every supported spreadsheet in a ZIP, entirely in memory."""
    data = upload.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Maximum upload size is 100 MB.")
    if not data:
        raise ValueError("The selected file is empty.")

    filename = upload.filename or "uploaded-data"
    suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
    if suffix == ".zip":
        return _read_zip(data)
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError("Unsupported file type. Upload CSV, XLSX, XLSM, XLS, or ZIP.")
    return [(PurePosixPath(filename.replace("\\", "/")).name, _read_table(filename, data))]


def summarize(df, question):
    """Deterministic analysis over the uploaded data; never invents records or labels."""
    q = (question or "").strip().casefold()
    normalized_question = re.sub(r"[^a-z0-9]+", " ", q).strip()
    matched = []
    if normalized_question:
        for col in df.columns:
            normalized_col = re.sub(r"[^a-z0-9]+", " ", str(col).casefold()).strip()
            if normalized_col and (normalized_col in normalized_question or normalized_col.replace(" ", "") in normalized_question.replace(" ", "")):
                matched.append(col)

    use_automatic = not q or not matched
    result = []
    if use_automatic:
        if q:
            result.append(("Question note", pd.DataFrame({
                "Details": ["No exact column name was found in the question. Showing an automatic overview of this file instead."]
            })))
        for col in df.columns:
            series = df[col]
            if pd.api.types.is_numeric_dtype(series):
                stats = series.describe().to_frame("value")
                result.append((f"{col} · numeric summary", stats))
            else:
                counts = series.fillna("(missing)").astype(str).value_counts().head(15).to_frame("count")
                result.append((f"{col} · most common values", counts))
        if not result:
            raise ValueError("No columns with analyzable data were found.")
        return result

    numeric = [c for c in matched if pd.api.types.is_numeric_dtype(df[c])]
    groups = [c for c in matched if c not in numeric]
    wants_mean = any(w in normalized_question.split() for w in ["average", "mean", "avg"])
    wants_sum = any(w in normalized_question.split() for w in ["sum", "total"])
    if groups:
        if numeric and (wants_sum or wants_mean):
            agg = "mean" if wants_mean else "sum"
            table = df.groupby(groups, dropna=False)[numeric].agg(agg).reset_index()
            result.append((f"{agg.title()} by " + ", ".join(map(str, groups)), table.head(100)))
        else:
            table = df.groupby(groups, dropna=False).size().reset_index(name="count")
            result.append(("Record count by " + ", ".join(map(str, groups)), table.head(100)))
    if numeric and not (groups and (wants_sum or wants_mean)):
        for col in numeric:
            result.append((f"{col} · numeric summary", df[col].describe().to_frame("value")))
    if not result:
        raise ValueError("The selected columns could not be analyzed.")
    return result


def chart(table):
    numeric = table.select_dtypes(include="number")
    if numeric.empty or table.empty:
        return None
    fig, ax = plt.subplots(figsize=(7, 3.5))
    try:
        numeric.iloc[:15, :3].plot(kind="bar", ax=ax)
        ax.set_xlabel("Record / category index")
        fig.tight_layout()
        buf = BytesIO()
        fig.savefig(buf, format="png", dpi=140)
        return buf.getvalue()
    finally:
        plt.close(fig)


def report_many(datasets, question):
    """Build one PDF with a separate section for every analyzed uploaded spreadsheet."""
    out = BytesIO()
    styles = getSampleStyleSheet()
    story = [
        Paragraph("Prism Data Analysis Report", styles["Title"]),
        Paragraph(f"{len(datasets)} spreadsheet file(s) analyzed", styles["Normal"]),
        Paragraph("Requested analysis: " + escape(question or "Automatic analysis"), styles["Normal"]),
        Spacer(1, 12),
    ]
    chart_count = 0
    for index, (filename, df, results) in enumerate(datasets):
        if index:
            story.append(PageBreak())
        overview = f"{filename} | {len(df):,} rows | {len(df.columns)} columns | {int(df.isna().sum().sum()):,} missing cells"
        story.append(Paragraph(escape(filename), styles["Heading1"]))
        story.append(Paragraph(escape(overview), styles["Normal"]))
        story.append(Paragraph("Dataset preview (first 5 rows, up to 8 columns)", styles["Heading2"]))
        for _, row in df.iloc[:5, :8].iterrows():
            preview_line = " | ".join(f"{k}: {v}" for k, v in row.items())
            story.append(Paragraph(escape(preview_line)[:1500], styles["Normal"]))
        story.append(Spacer(1, 8))
        for title, table in results:
            story.append(Paragraph(escape(str(title)), styles["Heading2"]))
            for line in table.head(30).to_string().splitlines():
                story.append(Paragraph(escape(line)[:180], styles["Code"]))
            img = chart(table) if chart_count < 40 else None
            if img:
                chart_count += 1
                story.append(Image(BytesIO(img), width=6.2 * inch, height=3.1 * inch))
    SimpleDocTemplate(out, pagesize=(8.5 * inch, 11 * inch), title="Prism Data Analysis Report").build(story)
    return out.getvalue()


def report_many_word(datasets, question):
    """Build one Word report with a separate section for every analyzed spreadsheet."""
    document = Document()
    document.add_heading("Prism Data Analysis Report", 0)
    document.add_paragraph(f"{len(datasets)} spreadsheet file(s) analyzed")
    document.add_paragraph("Requested analysis: " + (question or "Automatic analysis"))
    chart_count = 0

    for index, (filename, df, results) in enumerate(datasets):
        if index:
            document.add_page_break()
        document.add_heading(str(filename), level=1)
        document.add_paragraph(
            f"{len(df):,} rows | {len(df.columns)} columns | "
            f"{int(df.isna().sum().sum()):,} missing cells"
        )

        document.add_heading("Dataset preview — first 5 rows", level=2)
        preview = df.iloc[:5, :8]
        if not preview.empty:
            preview_table = document.add_table(rows=1, cols=len(preview.columns))
            preview_table.style = "Light Shading Accent 1"
            for col_index, column in enumerate(preview.columns):
                preview_table.rows[0].cells[col_index].text = str(column)[:80]
            for _, row in preview.iterrows():
                cells = preview_table.add_row().cells
                for col_index, value in enumerate(row.tolist()):
                    cells[col_index].text = str(value)[:120]

        for title, result_table in results:
            document.add_heading(str(title), level=2)
            display = result_table.head(30).iloc[:, :10]
            if not display.empty:
                result_doc_table = document.add_table(rows=1, cols=len(display.columns))
                result_doc_table.style = "Light Shading Accent 1"
                for col_index, column in enumerate(display.columns):
                    result_doc_table.rows[0].cells[col_index].text = str(column)[:80]
                for _, row in display.iterrows():
                    cells = result_doc_table.add_row().cells
                    for col_index, value in enumerate(row.tolist()):
                        cells[col_index].text = str(value)[:120]

            image_bytes = chart(result_table) if chart_count < 40 else None
            if image_bytes:
                chart_count += 1
                document.add_picture(BytesIO(image_bytes), width=Inches(6.2))

    output = BytesIO()
    document.save(output)
    return output.getvalue()
