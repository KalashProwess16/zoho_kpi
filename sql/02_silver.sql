-- SILVER layer - typed tables extracted from the bronze RAW column (Phase 1).
-- Rebuilt in full from bronze on every refresh (CREATE OR REPLACE), so it can never hold duplicates.
-- Bronze: METRO_BRONZE_DB.ZOHO_DESK   Silver: METRO_SILVER_DB.ZOHO_DESK  (change the names here if your standards differ)
-- Date-times come from the *_utc fields written by extract.py (Pacific converted to UTC).
-- Keep ';' out of comments and strings: load.py splits this file on ';' to run it.

CREATE SCHEMA IF NOT EXISTS METRO_SILVER_DB.ZOHO_DESK;

-- 1) Locations -------------------------------------------------------------------------------------------
CREATE OR REPLACE TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_LOCATIONS AS
SELECT ID,
       RAW:Location_code2::STRING                              AS LOCATION_CODE,
       RAW:Location_name::STRING                               AS LOCATION_NAME,
       RAW:Region2::STRING                                     AS REGION,
       RAW:Status2::STRING                                     AS STATUS,
       COALESCE(RAW:Master_location_Id_Ref:ID::STRING,
                IFF(IS_OBJECT(RAW:Master_location_Id_Ref), NULL, RAW:Master_location_Id_Ref::STRING)) AS MASTER_LOCATION_ID_REF,
       RAW:Location_Email2::STRING                             AS LOCATION_EMAIL,
       TRY_TO_TIMESTAMP_NTZ(RAW:Added_Time_utc::STRING)        AS ADDED_TIME_UTC,
       MODIFIED_TIME_UTC
FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_LOCATIONS;

ALTER TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_LOCATIONS ADD PRIMARY KEY (ID);

-- 2) Users -------------------------------------------------------------------------------------------------
CREATE OR REPLACE TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_USERS AS
SELECT ID,
       COALESCE(RAW:Name:first_name::STRING, RAW:"Name.first_name"::STRING) AS FIRST_NAME,
       COALESCE(RAW:Name:last_name::STRING, RAW:"Name.last_name"::STRING)   AS LAST_NAME,
       RAW:Email::STRING                                       AS EMAIL,
       LOWER(TRIM(RAW:Email::STRING))                          AS EMAIL_KEY,
       RAW:Status::STRING                                      AS STATUS,
       TRY_TO_TIMESTAMP_NTZ(RAW:Added_Time_utc::STRING)        AS ADDED_TIME_UTC,
       MODIFIED_TIME_UTC
FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_USERS;

ALTER TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_USERS ADD PRIMARY KEY (ID);

-- 3) Question lookup (text comes from the field definitions, never hard-coded) -------------------------
CREATE OR REPLACE TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_INSPECTION_QUESTIONS AS
SELECT LINK_NAME                                  AS ITEM_ID,
       TO_NUMBER(SUBSTR(LINK_NAME, 6))            AS ITEM_NO,
       CASE WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 1  AND 13 THEN 'Exterior Appearance'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 14 AND 26 THEN 'Tunnel Appearance'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 27 AND 36 THEN 'Restroom Appearance'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 37 AND 47 THEN 'Office Appearance'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 48 AND 53 THEN 'Team Members'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 54 AND 73 THEN 'Equipment Room Appearance'
            WHEN TO_NUMBER(SUBSTR(LINK_NAME, 6)) BETWEEN 74 AND 77 THEN 'Break Room' END AS SECTION,
       DISPLAY_NAME                               AS QUESTION_TEXT
FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_FIELD_DEFS
WHERE FORM_LINK_NAME = 'Site_Inspection'
  AND REGEXP_LIKE(LINK_NAME, 'site_[0-9]{2}');

ALTER TABLE METRO_SILVER_DB.ZOHO_DESK.DIM_INSPECTION_QUESTIONS ADD PRIMARY KEY (ITEM_ID);

-- 4) Site inspections - one row per inspection (header + scoring) -----------------------------------------
CREATE OR REPLACE TABLE METRO_SILVER_DB.ZOHO_DESK.FACT_SITE_INSPECTIONS AS
SELECT s.ID,
       TRY_TO_TIMESTAMP_NTZ(s.RAW:Inspection_Date_Time_utc::STRING) AS INSPECTION_DATE_TIME_UTC,
       TRY_TO_TIMESTAMP_NTZ(s.RAW:Start_Date_Time_utc::STRING)      AS START_DATE_TIME_UTC,
       TRY_TO_TIMESTAMP_NTZ(s.RAW:Due_Date_Time_utc::STRING)        AS DUE_DATE_TIME_UTC,
       s.RAW:Inspected_by::STRING                                   AS INSPECTED_BY,
       u.ID                                                         AS INSPECTOR_USER_ID,
       COALESCE(s.RAW:Location_Ref_ID:ID::STRING,
                IFF(IS_OBJECT(s.RAW:Location_Ref_ID), NULL, s.RAW:Location_Ref_ID::STRING)) AS LOCATION_REF_ID,
       COALESCE(s.RAW:Location_Ref_ID:zc_display_value::STRING,
                s.RAW:Location_Ref_ID:display_value::STRING)        AS LOCATION_DISPLAY,
       COALESCE(s.RAW:Task_Record_ID:ID::STRING, s.RAW:"Task_Record_ID.ID"::STRING,
                IFF(IS_OBJECT(s.RAW:Task_Record_ID), NULL, s.RAW:Task_Record_ID::STRING)) AS TASK_RECORD_ID,
       -- Scores are not in the report as fields; they come from Deviation_List, e.g. "Actual score: 379 | Expected score: 385".
       -- If the client later adds Actual_Score / Expected_Score to the report, those fields are used instead.
       COALESCE(TRY_TO_NUMBER(s.RAW:Actual_Score::STRING, 18, 4),
                TRY_TO_NUMBER(REGEXP_SUBSTR(s.RAW:Deviation_List::STRING, 'Actual score:\\s*([0-9.]+)', 1, 1, 'ie', 1), 18, 4))   AS ACTUAL_SCORE,
       COALESCE(TRY_TO_NUMBER(s.RAW:Expected_Score::STRING, 18, 4),
                TRY_TO_NUMBER(REGEXP_SUBSTR(s.RAW:Deviation_List::STRING, 'Expected score:\\s*([0-9.]+)', 1, 1, 'ie', 1), 18, 4)) AS EXPECTED_SCORE,
       -- Score % = actual / expected * 100 (e.g. 379 / 385 = 98.4416)
       ROUND(100 * COALESCE(TRY_TO_NUMBER(s.RAW:Actual_Score::STRING, 18, 4),
                            TRY_TO_NUMBER(REGEXP_SUBSTR(s.RAW:Deviation_List::STRING, 'Actual score:\\s*([0-9.]+)', 1, 1, 'ie', 1), 18, 4))
             / NULLIF(COALESCE(TRY_TO_NUMBER(s.RAW:Expected_Score::STRING, 18, 4),
                               TRY_TO_NUMBER(REGEXP_SUBSTR(s.RAW:Deviation_List::STRING, 'Expected score:\\s*([0-9.]+)', 1, 1, 'ie', 1), 18, 4)), 0), 4) AS SCORE_PCT,
       s.RAW:Discrepancy_Status::STRING                             AS DISCREPANCY_STATUS,
       TRY_TO_NUMBER(s.RAW:Deviations::STRING, 18, 0)               AS DEVIATIONS,
       s.RAW:Deviation_List::STRING                                 AS DEVIATION_LIST,
       s.RAW:Notes::STRING                                          AS NOTES_EXTERIOR,
       s.RAW:Notes1::STRING                                         AS NOTES_TUNNEL,
       s.RAW:Notes2::STRING                                         AS NOTES_RESTROOM,
       s.RAW:Notes3::STRING                                         AS NOTES_OFFICE,
       s.RAW:Notes4::STRING                                         AS NOTES_TEAM_MEMBERS,
       s.RAW:Notes5::STRING                                         AS NOTES_EQUIPMENT_ROOM,
       s.RAW:Notes6::STRING                                         AS NOTES_BREAK_ROOM,
       TRY_TO_TIMESTAMP_NTZ(s.RAW:Added_Time_utc::STRING)           AS ADDED_TIME_UTC,
       s.MODIFIED_TIME_UTC
FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_SITE_INSPECTIONS s
LEFT JOIN METRO_SILVER_DB.ZOHO_DESK.DIM_USERS u
       ON u.EMAIL_KEY = LOWER(TRIM(s.RAW:Inspected_by::STRING));

ALTER TABLE METRO_SILVER_DB.ZOHO_DESK.FACT_SITE_INSPECTIONS ADD PRIMARY KEY (ID);

-- 5) Inspection items - one row per inspection per question (site_01..site_77, rating 1-5) ---------------
CREATE OR REPLACE TABLE METRO_SILVER_DB.ZOHO_DESK.FACT_SITE_INSPECTION_ITEMS AS
WITH items AS (
    SELECT s.ID                              AS INSPECTION_ID,
           f.key                             AS ITEM_ID,
           TO_NUMBER(SUBSTR(f.key, 6))       AS ITEM_NO,
           f.value::STRING                   AS RATING_RAW,
           s.RAW                             AS RAW
    FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_SITE_INSPECTIONS s,
         LATERAL FLATTEN(input => s.RAW) f
    WHERE REGEXP_LIKE(f.key, 'site_[0-9]{2}')
)
SELECT i.INSPECTION_ID,
       i.ITEM_ID,
       i.ITEM_NO,
       CASE WHEN i.ITEM_NO BETWEEN 1  AND 13 THEN 'Exterior Appearance'
            WHEN i.ITEM_NO BETWEEN 14 AND 26 THEN 'Tunnel Appearance'
            WHEN i.ITEM_NO BETWEEN 27 AND 36 THEN 'Restroom Appearance'
            WHEN i.ITEM_NO BETWEEN 37 AND 47 THEN 'Office Appearance'
            WHEN i.ITEM_NO BETWEEN 48 AND 53 THEN 'Team Members'
            WHEN i.ITEM_NO BETWEEN 54 AND 73 THEN 'Equipment Room Appearance'
            WHEN i.ITEM_NO BETWEEN 74 AND 77 THEN 'Break Room' END AS SECTION,
       q.QUESTION_TEXT,
       TRY_TO_NUMBER(i.RATING_RAW)           AS RATING,
       i.RATING_RAW
FROM items i
LEFT JOIN METRO_SILVER_DB.ZOHO_DESK.DIM_INSPECTION_QUESTIONS q ON q.ITEM_ID = i.ITEM_ID;

ALTER TABLE METRO_SILVER_DB.ZOHO_DESK.FACT_SITE_INSPECTION_ITEMS ADD PRIMARY KEY (INSPECTION_ID, ITEM_ID);
