# Prism Data Studio

Spreadsheet analytics and PDF/Word reports. Upload CSV or Excel, optionally request grouping using exact column names. Automatic summaries and grouped counts are deterministic; this is not a general natural-language AI engine or trained fraud classifier.

## Run locally

Install Python 3.11, then `pip install -r requirements.txt` and `streamlit run app.py`.

## Authentication

Configure Streamlit OIDC in `.streamlit/secrets.toml` using your identity provider. Never commit secrets. Set redirect URI to your deployment URL plus `/oauth2callback`. See Streamlit authentication documentation for provider-specific configuration. The app requires login and will not analyze files without it.

## Deployment

Deploy app.py on Streamlit Community Cloud or another Python host and configure OIDC secrets in its secret manager. Files are processed in memory; do not upload sensitive data without reviewing hosting and privacy requirements. Limits: 20 MB, 100,000 rows; first Excel sheet only.

## Analysis

Automatic mode summarizes each column. Specific mode matches exact column names in the question and groups or aggregates them; unsupported requests should be clarified. Charts and reports use uploaded data only.
