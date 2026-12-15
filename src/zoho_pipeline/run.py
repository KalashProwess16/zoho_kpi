"""One command (Phase 1): pull from Zoho -> bronze (MERGE on ID, no duplicates) -> refresh silver.
  python src/zoho_pipeline/run.py                              # full refresh of all Phase 1 sources
  python src/zoho_pipeline/run.py --only site_inspections
  python src/zoho_pipeline/run.py --since "12-01-2026 00:00:00"  # incremental (needs Modified_Time in the report)
  python src/zoho_pipeline/run.py --max-pages 1                # quick test
Add --no-silver to load.py directly if you only want bronze.

Writes run_summary.json in the project root (counts on success, the failed step on failure).
notify.py turns that file into the email.
"""
import json, os, shutil, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

here = Path(__file__).resolve().parent
root = here.parents[1]
summary_path = root / "run_summary.json"
run_dir = root / "bronze" / datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ")
extra = sys.argv[1:]
if "--since" not in extra and "--full" not in extra:
    extra.append("--full")

summary_path.unlink(missing_ok=True)   # never report a previous run's numbers


def step(name, cmd):
    """Run a step, echo its output, and on failure record which step failed and the last error lines."""
    p = subprocess.run(cmd, stdout=sys.stdout, stderr=subprocess.PIPE, text=True)
    if p.stderr:
        sys.stderr.write(p.stderr)
    if p.returncode:
        tail = [l for l in p.stderr.strip().splitlines() if l.strip()][-8:]
        summary_path.write_text(json.dumps({
            "status": "failure", "failed_step": name, "error": "\n".join(tail),
            "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=2), encoding="utf-8")
        sys.exit(p.returncode)


if os.environ.get("SIMULATE_FAILURE", "").lower() == "true":
    # Test switch (workflow "Run workflow" > simulate_failure): fail before touching any data, to test the failure email.
    summary_path.write_text(json.dumps({
        "status": "failure", "failed_step": "simulated failure (test run - no data was changed)",
        "error": "SIMULATE_FAILURE was set on this run to test the failure notification.",
        "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}, indent=2), encoding="utf-8")
    sys.exit("Simulated failure (SIMULATE_FAILURE=true)")

step("extract (Zoho)", [sys.executable, str(here / "extract.py"), "--out", str(run_dir), *extra])
full = "--since" not in extra and "--max-pages" not in extra and "--only" not in extra
step("load (Snowflake bronze/silver)",
     [sys.executable, str(here / "load.py"), str(run_dir), *(["--prune"] if full else [])])
shutil.rmtree(run_dir)   # loaded successfully; remove the local copy
print("---------------Done.---------------")
