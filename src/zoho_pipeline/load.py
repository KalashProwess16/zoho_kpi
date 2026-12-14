"""Load JSONL files from extract.py into Snowflake BRONZE (MERGE on ID, no duplicates), then refresh SILVER.

Per source: PUT files -> COPY raw JSON into a temp table -> MERGE into the bronze table on ID -> clean the stage.
Re-running is safe: existing IDs are updated, new IDs inserted. Silver (sql/02_silver.sql) is rebuilt from bronze.

Env (defaults in code): SF_ACCOUNT, SF_USER, SF_ROLE, SF_WAREHOUSE, SF_DATABASE, SF_SCHEMA.
Auth (first match wins): SF_PRIVATE_KEY (PEM text) or SF_PRIVATE_KEY_PATH (key-pair, for unattended runs),
SF_TOKEN (programmatic access token), SF_PASSWORD, else browser SSO (externalbrowser, interactive only).
Usage: python load.py [run_dir] [--no-silver] [--prune]
  --prune  full refresh: after loading, delete bronze rows that were not in this run (removed in Zoho).
"""
import json, os, re, sys
from datetime import datetime, timezone
from pathlib import Path
import snowflake.connector
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

TABLES = {"site_inspections": "ZOHO_SITE_INSPECTIONS", "locations": "ZOHO_LOCATIONS", "users": "ZOHO_USERS"}
FORMS = {"site_inspections": "Site_Inspection", "locations": "Location_Master", "users": "Users"}
COLS = "ID, MODIFIED_TIME_UTC, RAW, _SOURCE_REPORT, _SOURCE_FILE"


def connect():
    E = lambda k, d=None: os.environ.get(k) or d   # empty values fall back to the default
    kw = dict(account=E("SF_ACCOUNT", "ZFWHITR-MC64001"), user=E("SF_USER", "KALASH.SHAH"),
              role=E("SF_ROLE", "DATA_ENGINEER"), warehouse=E("SF_WAREHOUSE", "WH_DATA_ENGINEER"),
              database=E("SF_DATABASE", "METRO_BRONZE_DB"), schema=E("SF_SCHEMA", "ZOHO_DESK"))
    if E("SF_PRIVATE_KEY") or E("SF_PRIVATE_KEY_PATH"):
        from cryptography.hazmat.primitives import serialization
        pem = E("SF_PRIVATE_KEY") or Path(E("SF_PRIVATE_KEY_PATH")).read_text()
        pem = pem.replace("\\n", "\n").encode()   # tolerate keys stored with literal \n
        pw = E("SF_PRIVATE_KEY_PASSPHRASE")
        key = serialization.load_pem_private_key(pem, password=pw.encode() if pw else None)
        kw["private_key"] = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption())
    elif E("SF_TOKEN"):
        kw.update(authenticator="PROGRAMMATIC_ACCESS_TOKEN", token=E("SF_TOKEN"))
    elif E("SF_PASSWORD"):
        kw["password"] = E("SF_PASSWORD")
    else:
        kw["authenticator"] = "externalbrowser"
    return snowflake.connector.connect(**kw)


def load_bronze(cur, run_dir, prune=False):
    results = {}   # per source: rows merged, removed, bronze total (for the run report)

    def put(folder, stage):
        cur.execute(f"REMOVE {stage}")   # stage holds only this run's files
        # quotes needed: the project path may contain spaces
        cur.execute(f"PUT 'file://{folder.resolve().as_posix()}/*.jsonl' {stage} AUTO_COMPRESS=TRUE OVERWRITE=TRUE")
        if not cur.fetchall():
            sys.exit(f"No files uploaded from {folder}")

    for name, table in TABLES.items():
        d = run_dir / name
        if not d.exists():
            continue
        stage, tmp = f"@STG_ZOHO/{name}/", f"{table}_TMP"
        put(d, stage)
        cur.execute("SELECT SYSDATE()")
        started = cur.fetchone()[0]
        cur.execute(f"CREATE OR REPLACE TEMPORARY TABLE {tmp} LIKE {table}")
        cur.execute(f"""
            COPY INTO {tmp} ({COLS})
            FROM (SELECT $1:ID::STRING, TRY_TO_TIMESTAMP_NTZ($1:Modified_Time_utc::STRING), $1,
                         $1:_source_report::STRING, METADATA$FILENAME FROM {stage})
            FILE_FORMAT = (FORMAT_NAME = FF_JSONL)""")
        cur.execute(f"""
            MERGE INTO {table} t
            USING (SELECT {COLS} FROM {tmp}
                   QUALIFY ROW_NUMBER() OVER (PARTITION BY ID ORDER BY MODIFIED_TIME_UTC DESC NULLS LAST) = 1) s
            ON t.ID = s.ID
            WHEN MATCHED THEN UPDATE SET MODIFIED_TIME_UTC = s.MODIFIED_TIME_UTC, RAW = s.RAW,
                 _SOURCE_REPORT = s._SOURCE_REPORT, _SOURCE_FILE = s._SOURCE_FILE, _INGESTED_AT = SYSDATE()
            WHEN NOT MATCHED THEN INSERT ({COLS})
                 VALUES (s.ID, s.MODIFIED_TIME_UTC, s.RAW, s._SOURCE_REPORT, s._SOURCE_FILE)""")
        ins, upd = cur.fetchone()
        print(f"bronze {table}: {ins} inserted, {upd} updated")
        removed = 0
        if prune and ins + upd > 0:   # full refresh: rows not touched by this run no longer exist in Zoho
            cur.execute(f"DELETE FROM {table} WHERE _INGESTED_AT < %s", (started,))
            removed = cur.fetchone()[0]
            print(f"bronze {table}: {removed} removed (no longer in Zoho)")
        cur.execute(f"SELECT COUNT(*) FROM {table}")
        results[name] = {"table": table, "inserted": ins, "updated": upd, "removed": removed,
                         "bronze_total": cur.fetchone()[0]}
        cur.execute(f"REMOVE {stage}")

        fd = run_dir / f"{name}_field_defs"
        if fd.exists():   # field definitions: replace this form's definitions
            fstage = f"@STG_ZOHO/{name}_field_defs/"
            put(fd, fstage)
            cur.execute(f"DELETE FROM ZOHO_FIELD_DEFS WHERE FORM_LINK_NAME = '{FORMS[name]}'")
            cur.execute(f"""
                COPY INTO ZOHO_FIELD_DEFS (FORM_LINK_NAME, LINK_NAME, DISPLAY_NAME, FIELD_TYPE, _SOURCE_FILE)
                FROM (SELECT '{FORMS[name]}', $1:link_name::STRING, $1:display_name::STRING, $1:type::STRING,
                             METADATA$FILENAME FROM {fstage})
                FILE_FORMAT = (FORMAT_NAME = FF_JSONL)""")
            cur.execute(f"REMOVE {fstage}")
    return results


def refresh_silver(cur):
    text = (ROOT / "sql" / "02_silver.sql").read_text(encoding="utf-8")
    text = re.sub(r"^\s*--.*$", "", text, flags=re.M)       # drop comment lines
    stmts = [x.strip() for x in text.split(";") if x.strip()]
    for st in stmts:
        cur.execute(st)
    print(f"silver refreshed ({len(stmts)} statements)")


SUMMARY_PATH = ROOT / "run_summary.json"   # read by notify.py; run.py rewrites it on failure

SILVER_COUNTS = ["DIM_LOCATIONS", "DIM_USERS", "DIM_INSPECTION_QUESTIONS", "FACT_SITE_INSPECTIONS", "FACT_SITE_INSPECTION_ITEMS"]


def build_summary(cur, run_dir, bronze):
    """Fetched (from Zoho) vs loaded (into bronze) vs missed, plus silver row counts and data-quality checks."""
    ext_file = run_dir / "_extract_summary.json"
    ext = json.loads(ext_file.read_text(encoding="utf-8")) if ext_file.exists() else {}
    sources = {}
    for name, b in bronze.items():
        fetched = ext.get(name, {}).get("fetched")
        loaded = b["inserted"] + b["updated"]
        sources[name] = {**b, "fetched": fetched, "loaded": loaded,
                         "missed": None if fetched is None else fetched - loaded}
    silver = {}
    for t in SILVER_COUNTS:
        cur.execute(f"SELECT COUNT(*) FROM METRO_SILVER_DB.ZOHO_DESK.{t}")
        silver[t] = cur.fetchone()[0]
    cur.execute("""SELECT COUNT_IF(SCORE_PCT IS NULL),
                          COUNT_IF(LOCATION_REF_ID NOT IN (SELECT ID FROM METRO_SILVER_DB.ZOHO_DESK.DIM_LOCATIONS)),
                          MAX(INSPECTION_DATE_TIME_UTC)
                   FROM METRO_SILVER_DB.ZOHO_DESK.FACT_SITE_INSPECTIONS""")
    no_score, no_store, latest = cur.fetchone()
    checks = {"inspections_without_score": no_score, "inspections_without_store": no_store,
              "latest_inspection_utc": str(latest)}
    bronze_insp = bronze.get("site_inspections", {}).get("bronze_total")
    if bronze_insp is not None:
        checks["bronze_vs_silver_inspections_gap"] = bronze_insp - silver["FACT_SITE_INSPECTIONS"]
    return {"status": "success", "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sources": sources, "silver": silver, "checks": checks}


def write_summary(summary):
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    for name, s in summary.get("sources", {}).items():
        print(f"{name}: fetched {s['fetched']}, loaded {s['loaded']}, missed {s['missed']}, removed {s['removed']}, bronze total {s['bronze_total']}")
    print("silver:", summary.get("silver"))
    print("checks:", summary.get("checks"))
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        lines = ["### Zoho load - counts", "| Source | Fetched | Loaded | Missed | Removed | Bronze total |", "|---|---|---|---|---|---|"]
        for name, s in summary.get("sources", {}).items():
            lines.append(f"| {name} | {s['fetched']} | {s['loaded']} | {s['missed']} | {s['removed']} | {s['bronze_total']} |")
        lines += ["", "| Silver table | Rows |", "|---|---|"] + [f"| {k} | {v} |" for k, v in summary["silver"].items()]
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    run_dir = Path(args[0]) if args else ROOT / "bronze"
    con = connect()
    cur = con.cursor()
    cur.execute("SELECT CURRENT_ROLE(), CURRENT_DATABASE(), CURRENT_SCHEMA()")
    print("Connected as:", cur.fetchone())
    bronze = load_bronze(cur, run_dir, prune="--prune" in sys.argv)
    if "--no-silver" not in sys.argv:
        refresh_silver(cur)
    write_summary(build_summary(cur, run_dir, bronze))
    con.close()
