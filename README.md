# Prism Data Studio

Prism Data Studio analyzes uploaded CSV, Excel, and ZIP files without requiring an account.

## Supported uploads

- CSV (.csv)
- Excel (.xlsx, .xlsm, .xls)
- ZIP (.zip) containing multiple CSV and Excel files

For ZIP uploads, every supported spreadsheet is analyzed separately and presented as its own result section. One combined report contains the results for all supported files. PDF is selected by default; Word (.docx) is also available.

## Upload and ZIP safety limits

- Maximum uploaded archive/file size: 20 MB
- Maximum ZIP entries: 100
- Maximum supported spreadsheets inside one ZIP: 25
- Maximum expanded spreadsheet data inside ZIP: 100 MB
- Maximum rows per spreadsheet: 100,000
- Maximum combined rows in one ZIP: 200,000
- Maximum columns per spreadsheet: 250
- Maximum cells per spreadsheet: 2,000,000
- Maximum combined cells in one ZIP: 3,000,000
- Maximum compression ratio: 200:1 for upload ZIP files; Excel workbooks are validated separately
- ZIPs with unsafe paths, symbolic links, encrypted entries, or malformed content are rejected

Original uploads and generated reports are processed in memory only; no uploaded spreadsheet is saved to persistent disk. A generated report is tied to the browser session and expires after 30 minutes. A server restart clears temporary reports.

## Local development

Install Python 3.11 or newer, then:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export SESSION_SECRET=long-random-secret
gunicorn app:app --bind 127.0.0.1:8000
```

Open http://127.0.0.1:8000.

## Tests

```bash
pip install pytest
pytest -q
```

GitHub Actions runs the test suite on Python 3.11 and 3.14 on pushes to main and pull requests.

## Analysis behavior

Analysis is deterministic and uses the values in the uploaded datasets. Questions can match column names to group or summarize columns; unsupported or unmatched wording falls back to an automatic overview. This is not a general-purpose AI assistant or a trained fraud/sentiment classifier.
