-- Bronze layer for Zoho Creator "checklist" app. Adjust DB/schema/warehouse names to your standards.
-- Design: append-only, raw record kept as VARIANT so report/field changes never break loads.
-- Typing, dedup (latest per ID) and Pacific->UTC logic belong in silver.

USE ROLE DATA_ENGINEER;
USE WAREHOUSE WH_DATA_ENGINEER;
USE DATABASE METRO_BRONZE_DB;   -- assumed to exist already
CREATE SCHEMA IF NOT EXISTS ZOHO_DESK;
USE SCHEMA METRO_BRONZE_DB.ZOHO_DESK;

CREATE FILE FORMAT IF NOT EXISTS FF_JSONL TYPE = JSON STRIP_OUTER_ARRAY = FALSE;
CREATE STAGE IF NOT EXISTS STG_ZOHO FILE_FORMAT = FF_JSONL;

-- One table per source; identical shape.
CREATE TABLE IF NOT EXISTS ZOHO_SITE_INSPECTIONS (
    RECORD_ID         STRING,                -- Creator ID (primary key within a version)
    MODIFIED_TIME_UTC TIMESTAMP_NTZ,         -- from Modified_Time, converted from America/Los_Angeles
    RAW               VARIANT,               -- full record as returned by API
    _SOURCE_REPORT    STRING,
    _SOURCE_FILE      STRING,
    _INGESTED_AT      TIMESTAMP_NTZ DEFAULT SYSDATE()
);
CREATE TABLE IF NOT EXISTS ZOHO_LOCATIONS LIKE ZOHO_SITE_INSPECTIONS;
CREATE TABLE IF NOT EXISTS ZOHO_USERS     LIKE ZOHO_SITE_INSPECTIONS;

-- Lookup of field definitions (question text for site_01..site_77). Latest snapshot per form wins in silver.
CREATE TABLE IF NOT EXISTS ZOHO_FIELD_DEFS (
    FORM_LINK_NAME STRING,
    LINK_NAME      STRING,
    DISPLAY_NAME   STRING,
    FIELD_TYPE     STRING,
    _SOURCE_FILE   STRING,
    _INGESTED_AT   TIMESTAMP_NTZ DEFAULT SYSDATE()
);

-- Example load (the Python loader runs the equivalent after PUT):
-- COPY INTO ZOHO_SITE_INSPECTIONS (RECORD_ID, MODIFIED_TIME_UTC, RAW, _SOURCE_REPORT, _SOURCE_FILE)
-- FROM (SELECT $1:ID::STRING, $1:Modified_Time_utc::TIMESTAMP_NTZ, $1, $1:_source_report::STRING, METADATA$FILENAME
--       FROM @STG_ZOHO/site_inspections/)
-- FILE_FORMAT = (FORMAT_NAME = FF_JSONL);  -- COPY skips already-loaded files for 64 days

-- Latest-version view, handy for validating the first pull
CREATE OR REPLACE VIEW V_SITE_INSPECTIONS_LATEST AS
SELECT * FROM ZOHO_SITE_INSPECTIONS
QUALIFY ROW_NUMBER() OVER (PARTITION BY RECORD_ID ORDER BY MODIFIED_TIME_UTC DESC NULLS LAST, _INGESTED_AT DESC) = 1;

-- OPTIONAL (needs a role allowed to create roles): least-privilege service role for scheduled loads
-- CREATE ROLE IF NOT EXISTS ROLE_ZOHO_LOADER;
-- GRANT USAGE ON DATABASE METRO_BRONZE_DB TO ROLE ROLE_ZOHO_LOADER;
-- GRANT USAGE ON SCHEMA METRO_BRONZE_DB.ZOHO TO ROLE ROLE_ZOHO_LOADER;
-- GRANT INSERT, SELECT ON ALL TABLES IN SCHEMA METRO_BRONZE_DB.ZOHO TO ROLE ROLE_ZOHO_LOADER;
-- GRANT READ, WRITE ON STAGE METRO_BRONZE_DB.ZOHO.STG_ZOHO TO ROLE ROLE_ZOHO_LOADER;
