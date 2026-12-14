"""Phase 1 extractor: Zoho Creator "checklist" app -> bronze landing (JSONL).

Credentials come from environment variables only (never commit them):
  ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET, ZOHO_REFRESH_TOKEN

Usage:
  python zoho_extract.py --full                       # full pull of all Phase 1 sources
  python zoho_extract.py --since "12-01-2026 00:00:00" # incremental (Pacific time, 1h overlap applied)
  python zoho_extract.py --only site_inspections --max-pages 1   # smoke test
"""
import argparse, json, os, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")   # project .env, wherever the script is started from

API = "https://www.zohoapis.com"
TOKEN_URL = "https://accounts.zoho.com/oauth/v2/token"
OWNER, APP = "metroexpresscarwash_byteninjas", "checklist"
FMT = "%m-%d-%Y %H:%M:%S"
PT = ZoneInfo("America/Los_Angeles")

# name -> (report link name, form link name, datetime fields, fields to drop)
SOURCES = {
    "site_inspections": ("Site_Inspections_Report", "Site_Inspection",
                         ["Inspection_Date_Time", "Start_Date_Time", "Due_Date_Time",
                          "Added_Time", "Modified_Time"], []),
    "locations": ("All_Locations_List", "Location_Master",
                  ["Added_Time", "Modified_Time"], ["Edit_Log"]),
    "users": ("All_Users_List", "Users",
              ["Added_Time", "Modified_Time"], ["Edit_Log"]),
}


def to_utc(s):
    """'MM-dd-yyyy HH:mm:ss' (America/Los_Angeles) -> ISO-8601 UTC string."""
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.strptime(s, FMT).replace(tzinfo=PT).astimezone(timezone.utc).isoformat()
    except ValueError:
        return None  # raw value is still kept in the original column


class Zoho:
    def __init__(self):
        self.s = requests.Session()
        self.token, self.exp = None, 0

    def _auth(self):
        if time.time() < self.exp - 60:
            return
        r = requests.post(TOKEN_URL, data={
            "grant_type": "refresh_token",
            "client_id": os.environ["ZOHO_CLIENT_ID"],
            "client_secret": os.environ["ZOHO_CLIENT_SECRET"],
            "refresh_token": os.environ["ZOHO_REFRESH_TOKEN"],
        }, timeout=30)
        r.raise_for_status()
        j = r.json()
        if "access_token" not in j:
            raise RuntimeError(f"Token refresh failed: {j.get('error')}")
        self.token, self.exp = j["access_token"], time.time() + int(j.get("expires_in", 3600))

    def get(self, path, params=None, headers=None, retries=6):
        for attempt in range(retries):
            self._auth()
            h = {"Authorization": f"Zoho-oauthtoken {self.token}", **(headers or {})}
            r = self.s.get(API + path, params=params, headers=h, timeout=60)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(min(2 ** attempt * 2, 60))
                continue
            if r.status_code == 401:
                self.exp = 0
                continue
            if r.status_code == 204:  # no records
                return r
            r.raise_for_status()
            return r
        raise RuntimeError(f"Gave up after {retries} attempts: {path}")

    def records(self, report, criteria=None, max_pages=None):
        path = f"/creator/v2.1/data/{OWNER}/{APP}/report/{report}"
        params = {"field_config": "all", "max_records": 1000}
        if criteria:
            params["criteria"] = criteria
        cursor, pages = None, 0
        while True:
            r = self.get(path, params, {"record_cursor": cursor} if cursor else None)
            if r.status_code != 204:
                yield from r.json().get("data", [])
            pages += 1
            cursor = r.headers.get("record_cursor")
            if not cursor or (max_pages and pages >= max_pages):
                return
            time.sleep(1.3)  # stay well under 50 req/min

    def fields(self, form):
        r = self.get(f"/creator/v2.1/meta/{OWNER}/{APP}/form/{form}/fields")
        return r.json().get("fields", [])


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=SOURCES)
    ap.add_argument("--since", help="Modified_Time watermark, Pacific, 'MM-dd-yyyy HH:mm:ss'")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--max-pages", type=int)
    ap.add_argument("--out", default="bronze")
    a = ap.parse_args()
    if not a.full and not a.since:
        sys.exit("Specify --full or --since")

    criteria = None
    if a.since:  # 1 hour overlap per client guidance
        since = (datetime.strptime(a.since, FMT) - timedelta(hours=1)).strftime(FMT)
        criteria = f"Modified_Time > '{since}'"

    z, run = Zoho(), datetime.now(timezone.utc)
    stamp = run.strftime("%Y%m%dT%H%M%SZ")
    out = Path(a.out)
    summary = {}   # per-source counts, read by load.py for the run report / notification

    for name, (report, form, dt_fields, drop) in SOURCES.items():
        if a.only and a.only != name:
            continue
        # Field definitions -> lookup table (question text etc.), not hard-coded
        defs = [{"link_name": f.get("link_name"), "display_name": f.get("display_name"),
                 "type": f.get("type"), "_ingested_at": run.isoformat()}
                for f in z.fields(form)]
        write_jsonl(out / f"{name}_field_defs" / f"{stamp}.jsonl", defs)

        missing = {"ID": 0, "Added_Time": 0, "Modified_Time": 0}   # the client asked to be told if these are absent

        def rows():
            for rec in z.records(report, criteria, a.max_pages):
                for d in drop:
                    rec.pop(d, None)
                for d in dt_fields:
                    if d in rec:
                        rec[d + "_utc"] = to_utc(rec[d])
                for k in missing:
                    missing[k] += k not in rec
                rec["_ingested_at"], rec["_source_report"] = run.isoformat(), report
                yield rec

        n = write_jsonl(out / name / f"{stamp}.jsonl", rows())
        print(f"{name}: {n} records, {len(defs)} field defs")
        for k, c in missing.items():
            if n and c:
                print(f"  WARNING: {k} missing from {c} of {n} records in {report} - ask client to add it to the report")
        summary[name] = {"report": report, "fetched": n, "field_defs": len(defs), "missing_fields": missing}

    out.mkdir(parents=True, exist_ok=True)
    (out / "_extract_summary.json").write_text(json.dumps(summary), encoding="utf-8")


if __name__ == "__main__":
    main()
