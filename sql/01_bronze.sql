-- BRONZE layer - Zoho Creator "checklist" app (Phase 1: Site Inspections, Locations, Users).
-- Raw and untyped on purpose: ID is the primary key, the full record sits in RAW, so report changes never break loads.
-- Typing and field extraction happen in silver (02_silver.sql).
-- NOTE: Snowflake records but does not enforce PRIMARY KEY. load.py MERGEs on ID, which keeps each ID unique.

USE ROLE DATA_ENGINEER;
USE WAREHOUSE WH_DATA_ENGINEER;
USE DATABASE METRO_BRONZE_DB;
CREATE SCHEMA IF NOT EXISTS ZOHO_DESK;
USE SCHEMA METRO_BRONZE_DB.ZOHO_DESK;

CREATE FILE FORMAT IF NOT EXISTS FF_JSONL TYPE = JSON STRIP_OUTER_ARRAY = FALSE;
CREATE STAGE IF NOT EXISTS STG_ZOHO FILE_FORMAT = FF_JSONL;

-- ONE-TIME: if you still have the earlier tables with a RECORD_ID column, drop them first (data reloads from Zoho):
-- DROP VIEW  IF EXISTS V_SITE_INSPECTIONS_LATEST;
-- DROP TABLE IF EXISTS ZOHO_SITE_INSPECTIONS;
-- DROP TABLE IF EXISTS ZOHO_LOCATIONS;
-- DROP TABLE IF EXISTS ZOHO_USERS;
-- DROP TABLE IF EXISTS ZOHO_FIELD_DEFS;

CREATE TABLE IF NOT EXISTS ZOHO_SITE_INSPECTIONS (
    ID                STRING NOT NULL,       -- Zoho Creator record ID (primary key)
    MODIFIED_TIME_UTC TIMESTAMP_NTZ,         -- from Modified_Time, converted from America/Los_Angeles
    RAW               VARIANT,               -- full record as returned by API
    _SOURCE_REPORT    STRING,
    _SOURCE_FILE      STRING,
    _INGESTED_AT      TIMESTAMP_NTZ DEFAULT SYSDATE(),
    CONSTRAINT PK_SITE_INSPECTIONS PRIMARY KEY (ID)
);

CREATE TABLE IF NOT EXISTS ZOHO_LOCATIONS (
    ID                STRING NOT NULL,       -- Zoho Creator record ID (primary key)
    MODIFIED_TIME_UTC TIMESTAMP_NTZ,         -- from Modified_Time, converted from America/Los_Angeles
    RAW               VARIANT,               -- full record as returned by API
    _SOURCE_REPORT    STRING,
    _SOURCE_FILE      STRING,
    _INGESTED_AT      TIMESTAMP_NTZ DEFAULT SYSDATE(),
    CONSTRAINT PK_LOCATIONS PRIMARY KEY (ID)
);

CREATE TABLE IF NOT EXISTS ZOHO_USERS (
    ID                STRING NOT NULL,       -- Zoho Creator record ID (primary key)
    MODIFIED_TIME_UTC TIMESTAMP_NTZ,         -- from Modified_Time, converted from America/Los_Angeles
    RAW               VARIANT,               -- full record as returned by API
    _SOURCE_REPORT    STRING,
    _SOURCE_FILE      STRING,
    _INGESTED_AT      TIMESTAMP_NTZ DEFAULT SYSDATE(),
    CONSTRAINT PK_USERS PRIMARY KEY (ID)
);

-- Lookup of field definitions (question text for site_01..site_77). Replaced per form on every load.
CREATE TABLE IF NOT EXISTS ZOHO_FIELD_DEFS (
    FORM_LINK_NAME STRING NOT NULL,
    LINK_NAME      STRING NOT NULL,
    DISPLAY_NAME   STRING,
    FIELD_TYPE     STRING,
    _SOURCE_FILE   STRING,
    _INGESTED_AT   TIMESTAMP_NTZ DEFAULT SYSDATE(),
    CONSTRAINT PK_FIELD_DEFS PRIMARY KEY (FORM_LINK_NAME, LINK_NAME)
);
