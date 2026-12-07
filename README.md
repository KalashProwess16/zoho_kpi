# Zoho Creator checklist -> Snowflake bronze

Pulls Site Inspections, Locations and Users from the Metro Express Zoho Creator `checklist` app
and lands them in `METRO_BRONZE_DB.ZOHO` (raw VARIANT, append-only).

## Setup
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # fill in Zoho credentials
```
Run `sql/01_bronze.sql` once in Snowflake.

## Run
```powershell
python src/zoho_pipeline/extract.py --full --only site_inspections --max-pages 1   # smoke test
python src/zoho_pipeline/extract.py --full
python src/zoho_pipeline/load.py
```
Incremental: `extract.py --since "12-01-2026 00:00:00"` (Pacific time; 1h overlap applied).

Phase 2 report list is in the client's email; add them to `SOURCES` in `extract.py`.
