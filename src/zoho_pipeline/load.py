"""Load the JSONL files produced by zoho_extract.py into Snowflake bronze (PUT + COPY INTO).

Env (all optional, defaults below): SF_ACCOUNT, SF_USER, SF_ROLE, SF_WAREHOUSE, SF_DATABASE, SF_SCHEMA.
Auth: SF_TOKEN (programmatic access token) if set, else SF_PASSWORD, else browser SSO (externalbrowser).
Usage: python snowflake_load.py [bronze_dir]
"""
import os, sys
from pathlib import Path
import snowflake.connector
from dotenv import load_dotenv

load_dotenv()  # reads .env from the current folder

TABLES = {"site_inspections": "ZOHO_SITE_INSPECTIONS", "locations": "ZOHO_LOCATIONS", "users": "ZOHO_USERS"}
FORMS = {"site_inspections": "Site_Inspection", "locations": "Location_Master", "users": "Users"}

root = Path(sys.argv[1] if len(sys.argv) > 1 else "bronze")
E = os.environ.get
kw = dict(account=E("SF_ACCOUNT", "ZFWHITR-MC64001"), user=E("SF_USER", "KALASH.SHAH"),
          role=E("SF_ROLE", "DATA_ENGINEER"), warehouse=E("SF_WAREHOUSE", "WH_DATA_ENGINEER"),
          database=E("SF_DATABASE", "METRO_BRONZE_DB"), schema=E("SF_SCHEMA", "ZOHO"))
if E("SF_TOKEN"):  # programmatic access token - no browser needed
    kw["authenticator"] = "PROGRAMMATIC_ACCESS_TOKEN"
    kw["token"] = E("SF_TOKEN")
elif E("SF_PASSWORD"):
    kw["password"] = E("SF_PASSWORD")
else:
    kw["authenticator"] = "externalbrowser"
con = snowflake.connector.connect(**kw)
cur = con.cursor()
cur.execute("SELECT CURRENT_ROLE(), CURRENT_DATABASE(), CURRENT_SCHEMA()")
print("Connected as:", cur.fetchone())


def put(local_glob, stage):
    # quotes needed: the project path contains a space ("Metro Express")
    cur.execute(f"PUT 'file://{local_glob}' {stage} AUTO_COMPRESS=TRUE OVERWRITE=TRUE")
    rows = cur.fetchall()
    print("PUT", stage, [(r[0], r[6]) for r in rows])  # file, status
    if not rows:
        sys.exit(f"No files uploaded from {local_glob}")

for name, table in TABLES.items():
    d = root / name
    if not d.exists():
        continue
    # data files
    put(f"{d.resolve().as_posix()}/*.jsonl", f"@STG_ZOHO/{name}/")
    cur.execute(f"""
        COPY INTO {table} (RECORD_ID, MODIFIED_TIME_UTC, RAW, _SOURCE_REPORT, _SOURCE_FILE)
        FROM (SELECT $1:ID::STRING, TRY_TO_TIMESTAMP_NTZ($1:Modified_Time_utc::STRING), $1,
                     $1:_source_report::STRING, METADATA$FILENAME
              FROM @STG_ZOHO/{name}/)
        FILE_FORMAT = (FORMAT_NAME = FF_JSONL)""")
    print(name, cur.fetchall())

    # field definitions
    fd = root / f"{name}_field_defs"
    if fd.exists():
        put(f"{fd.resolve().as_posix()}/*.jsonl", f"@STG_ZOHO/{name}_field_defs/")
        cur.execute(f"""
            COPY INTO ZOHO_FIELD_DEFS (FORM_LINK_NAME, LINK_NAME, DISPLAY_NAME, FIELD_TYPE, _SOURCE_FILE)
            FROM (SELECT '{FORMS[name]}', $1:link_name::STRING, $1:display_name::STRING, $1:type::STRING, METADATA$FILENAME
                  FROM @STG_ZOHO/{name}_field_defs/)
            FILE_FORMAT = (FORMAT_NAME = FF_JSONL)""")
        print(name + "_field_defs", cur.fetchall())
con.close()
