-- Snowflake email notification for the Zoho pipeline. Run ONCE (not part of the daily run).
-- notify.py calls ZOHO_NOTIFY at the end of every pipeline run; Snowflake then sends the email.
-- Snowflake only delivers to people whose email is VERIFIED on their Snowflake user.
-- To add a person: add the address to ALLOWED_RECIPIENTS (ALTER NOTIFICATION INTEGRATION below) and insert a row into ZOHO_NOTIFY_RECIPIENTS.

USE ROLE DATA_ENGINEER;
USE WAREHOUSE WH_DATA_ENGINEER;
USE SCHEMA METRO_BRONZE_DB.ZOHO_DESK;

-- 1) Email integration for this pipeline
CREATE NOTIFICATION INTEGRATION IF NOT EXISTS ZOHO_EMAIL_INT
  TYPE = EMAIL
  ENABLED = TRUE
  ALLOWED_RECIPIENTS = ('kalash.shah@prowessconsulting.com', 'ronish.shah@prowessconsulting.com');

-- To allow more people, list everyone (this replaces the list):
-- ALTER NOTIFICATION INTEGRATION ZOHO_EMAIL_INT SET ALLOWED_RECIPIENTS = ('a@x.com', 'b@x.com');

-- 2) Who gets which email (success vs failure)
CREATE TABLE IF NOT EXISTS ZOHO_NOTIFY_RECIPIENTS (
    EMAIL      STRING  NOT NULL,
    ON_SUCCESS BOOLEAN DEFAULT TRUE,
    ON_FAILURE BOOLEAN DEFAULT TRUE,
    ACTIVE     BOOLEAN DEFAULT TRUE,
    CONSTRAINT PK_ZOHO_NOTIFY_RECIPIENTS PRIMARY KEY (EMAIL)
);

MERGE INTO ZOHO_NOTIFY_RECIPIENTS t
USING (SELECT 'kalash.shah@prowessconsulting.com' AS EMAIL) s ON t.EMAIL = s.EMAIL
WHEN NOT MATCHED THEN INSERT (EMAIL, ON_SUCCESS, ON_FAILURE, ACTIVE) VALUES (s.EMAIL, TRUE, TRUE, TRUE);

-- Examples:
-- INSERT INTO ZOHO_NOTIFY_RECIPIENTS (EMAIL, ON_SUCCESS, ON_FAILURE) VALUES ('someone@x.com', FALSE, TRUE);   -- failures only
-- UPDATE ZOHO_NOTIFY_RECIPIENTS SET ACTIVE = FALSE WHERE EMAIL = 'someone@x.com';                              -- pause

-- 3) Log of every notification attempt
CREATE TABLE IF NOT EXISTS ZOHO_RUN_LOG (
    LOGGED_AT  TIMESTAMP_NTZ DEFAULT SYSDATE(),
    STATUS     STRING,
    SUBJECT    STRING,
    RECIPIENTS STRING,
    EMAIL_SENT BOOLEAN,
    DETAIL     STRING
);

-- 4) The procedure: picks recipients by status, sends the email, logs the result
CREATE OR REPLACE PROCEDURE ZOHO_NOTIFY(STATUS STRING, SUBJECT STRING, BODY_HTML STRING)
RETURNS STRING
LANGUAGE SQL
AS
$$
DECLARE
  to_list STRING;
BEGIN
  SELECT LISTAGG(EMAIL, ',') INTO :to_list
  FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_NOTIFY_RECIPIENTS
  WHERE ACTIVE AND IFF(:STATUS = 'success', ON_SUCCESS, ON_FAILURE);

  IF (:to_list IS NULL) THEN
    INSERT INTO METRO_BRONZE_DB.ZOHO_DESK.ZOHO_RUN_LOG (STATUS, SUBJECT, RECIPIENTS, EMAIL_SENT, DETAIL)
      VALUES (:STATUS, :SUBJECT, NULL, FALSE, 'no active recipients for this status');
    RETURN 'no recipients';
  END IF;

  CALL SYSTEM$SEND_EMAIL('ZOHO_EMAIL_INT', :to_list, :SUBJECT, :BODY_HTML, 'text/html');
  INSERT INTO METRO_BRONZE_DB.ZOHO_DESK.ZOHO_RUN_LOG (STATUS, SUBJECT, RECIPIENTS, EMAIL_SENT, DETAIL)
    VALUES (:STATUS, :SUBJECT, :to_list, TRUE, NULL);
  RETURN 'sent to ' || :to_list;
EXCEPTION
  WHEN OTHER THEN
    INSERT INTO METRO_BRONZE_DB.ZOHO_DESK.ZOHO_RUN_LOG (STATUS, SUBJECT, RECIPIENTS, EMAIL_SENT, DETAIL)
      VALUES (:STATUS, :SUBJECT, :to_list, FALSE, :SQLERRM);
    RETURN 'email failed: ' || :SQLERRM;
END;
$$;

-- Test (sends a real email to the recipients above):
-- CALL METRO_BRONZE_DB.ZOHO_DESK.ZOHO_NOTIFY('success', '[Zoho load] TEST', '<p>Test message from Snowflake</p>');
-- SELECT * FROM METRO_BRONZE_DB.ZOHO_DESK.ZOHO_RUN_LOG ORDER BY LOGGED_AT DESC;
