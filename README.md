# Prism Data Studio

Prism Data Studio analyzes uploaded CSV, Excel, and ZIP files without requiring an account.

## Supported uploads

- CSV (.csv)
- Excel (.xlsx, .xlsm, .xls)
- ZIP (.zip) containing multiple CSV and Excel files

For ZIP uploads, every supported spreadsheet is analyzed separately and presented as its own result section. One combined PDF contains the results for all supported files. Unsupported files and hidden OS metadata inside the ZIP are ignored.

## Upload and ZIP safety limits

- Maximum uploaded archive/file size: 20 MB
- Maximum ZIP entries: 100
- Maximum supported spreadsheets inside one ZIP: 25
- Maximum expanded spreadsheet data inside ZIP: 100 MB
- Maximum rows per spreadsheet: 100,000
- Maximum combined rows in one ZIP: 200,000
- Maximum compression ratio: 200:1
- ZIPs with unsafe paths, symbolic links, encrypted entries, or malformed content are rejected

Files are read in memory and not saved to persistent disk. A generated PDF is held temporarily in the running service's memory, is tied to the browser session, and expires after 30 minutes. A server restart clears those temporary reports.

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

GitHub Actions runs tests and compiles the Python modules on pushes to main and pull requests.

## Analysis behavior

Analysis is deterministic and only uses values in the uploaded datasets. Questions can match exact column names to group or summarize columns; unsupported or unmatched wording falls back to an automatic overview. This is not a general-purpose AI assistant or a trained fraud/sentiment classifier.
