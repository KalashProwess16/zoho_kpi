"""One command (Phase 1): pull from Zoho -> bronze (MERGE on ID, no duplicates) -> refresh silver.
  python src/zoho_pipeline/run.py                              # full refresh of all Phase 1 sources
  python src/zoho_pipeline/run.py --only site_inspections
  python src/zoho_pipeline/run.py --since "12-01-2026 00:00:00"  # incremental (needs Modified_Time in the report)
  python src/zoho_pipeline/run.py --max-pages 1                # quick test
Add --no-silver to load.py directly if you only want bronze.
"""
import shutil, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

here = Path(__file__).resolve().parent
run_dir = here.parents[1] / "bronze" / datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ")
extra = sys.argv[1:]
if "--since" not in extra and "--full" not in extra:
    extra.append("--full")

subprocess.run([sys.executable, str(here / "extract.py"), "--out", str(run_dir), *extra], check=True)
full = "--since" not in extra and "--max-pages" not in extra and "--only" not in extra
subprocess.run([sys.executable, str(here / "load.py"), str(run_dir), *(["--prune"] if full else [])], check=True)
shutil.rmtree(run_dir)   # loaded successfully; remove the local copy
print("Done.")
