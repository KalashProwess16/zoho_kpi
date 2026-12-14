"""Email the result of a pipeline run: counts fetched / loaded / missed on success, the failed step on failure.

Reads run_summary.json (written by run.py / load.py). Sends over SMTP. Never fails the job itself.

Env:
  SMTP_HOST, SMTP_PORT (default 587; 465 = SSL), SMTP_USER, SMTP_PASSWORD, SMTP_FROM (default SMTP_USER)
  NOTIFY_SUCCESS_TO   comma-separated recipients for successful runs
  NOTIFY_FAILURE_TO   comma-separated recipients for failed runs
  NOTIFY_TO           fallback for either of the two above
  NOTIFY_WEBHOOK_URL  optional Teams (Workflows) or Slack webhook; gets the same summary as a channel message
  NOTIFY_SNOWFLAKE=1  also have Snowflake send the email (CALL ZOHO_NOTIFY, see sql/05_email_notify.sql); needs SF_* login vars
  RUN_URL             link to the GitHub Actions run (set by the workflow)
  JOB_STATUS          job status from the workflow (success / failure / cancelled)
  python notify.py --dry-run   prints the email instead of sending it
"""
import html, json, os, smtplib, sys
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
E = lambda k, d="": os.environ.get(k) or d


def load_summary():
    p = ROOT / "run_summary.json"
    s = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if E("JOB_STATUS") in ("failure", "cancelled") and s.get("status") != "failure":
        s = {**s, "status": "failure", "failed_step": s.get("failed_step", "unknown (no summary was written)"),
             "error": s.get("error", "")}
    if not s:
        s = {"status": "failure", "failed_step": "unknown (no summary was written)", "error": ""}
    return s


def table(headers, rows):
    th = "".join(f"<th style='text-align:left;padding:4px 12px;border-bottom:1px solid #ccc'>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td style='padding:4px 12px'>{html.escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table style='border-collapse:collapse;font-family:Segoe UI,Arial;font-size:13px'><tr>{th}</tr>{body}</table>"


def compose(s):
    url = E("RUN_URL")
    ok = s["status"] == "success"
    if ok:
        src = s["sources"]
        names = {"site_inspections": "inspections", "locations": "locations", "users": "users"}
        loaded = ", ".join(f"{v['loaded']} {names.get(k, k)}" for k, v in src.items())
        missed = sum(v["missed"] or 0 for v in src.values())
        subject = f"[Zoho load] SUCCESS - {loaded}, {missed} missed"
        rows = [(names.get(k, k), v["fetched"], v["loaded"], v["missed"], v["removed"], v["bronze_total"]) for k, v in src.items()]
        c = s["checks"]
        notes = []
        if missed:
            notes.append(f"{missed} record(s) fetched from Zoho did not land in bronze (no ID, duplicate ID, or rejected rows).")
        if c.get("inspections_without_score"):
            notes.append(f"{c['inspections_without_score']} inspection(s) have no score in silver.")
        if c.get("inspections_without_store"):
            notes.append(f"{c['inspections_without_store']} inspection(s) do not match a store in DIM_LOCATIONS.")
        if c.get("bronze_vs_silver_inspections_gap"):
            notes.append(f"Silver has {c['bronze_vs_silver_inspections_gap']} fewer inspections than bronze.")
        if not notes:
            notes.append("No data issues found.")
        h = (f"<p><b>Zoho daily load succeeded</b> ({s['finished_utc']} UTC)</p>"
             + table(["Source", "Fetched from Zoho", "Loaded to bronze", "Missed", "Removed (deleted in Zoho)", "Bronze total"], rows)
             + "<p><b>Silver tables</b></p>" + table(["Table", "Rows"], list(s["silver"].items()))
             + f"<p>Latest inspection: {html.escape(c['latest_inspection_utc'])} UTC</p>"
             + "<p><b>Checks</b></p><ul>" + "".join(f"<li>{html.escape(n)}</li>" for n in notes) + "</ul>")
        t = [f"Zoho daily load succeeded ({s['finished_utc']} UTC)"] + [
            f"- {names.get(k, k)}: fetched {v['fetched']}, loaded {v['loaded']}, missed {v['missed']}, removed {v['removed']}, bronze total {v['bronze_total']}"
            for k, v in src.items()] + ["Silver: " + ", ".join(f"{k} {v}" for k, v in s["silver"].items())] + [f"* {n}" for n in notes]
    else:
        subject = f"[Zoho load] FAILED at step: {s.get('failed_step')}"
        err = s.get("error", "")
        h = (f"<p><b>Zoho daily load FAILED</b> at step: {html.escape(str(s.get('failed_step')))}</p>"
             "<p>No new data was loaded, and silver was not refreshed. Yesterday's data is still in place.</p>"
             + (f"<pre style='background:#f6f6f6;padding:8px'>{html.escape(err)}</pre>" if err else ""))
        t = [f"Zoho daily load FAILED at step: {s.get('failed_step')}", "No new data was loaded. Yesterday's data is still in place.", err]
    if url:
        h += f"<p><a href='{url}'>Open the run log</a></p>"
        t.append(f"Run log: {url}")
    return subject, "\n".join(t), h


def recipients(ok):
    r = E("NOTIFY_SUCCESS_TO") if ok else E("NOTIFY_FAILURE_TO")
    return [x.strip() for x in (r or E("NOTIFY_TO")).split(",") if x.strip()]


def send_webhook(subject, text):
    """Post the same summary to a Teams (Workflows webhook) or Slack channel. Optional; needs NOTIFY_WEBHOOK_URL."""
    import urllib.request
    url = E("NOTIFY_WEBHOOK_URL")
    if not url:
        return
    if "slack.com" in url:
        payload = {"text": subject + "\n" + text}
    else:   # Microsoft Teams "Workflows" webhook: expects an Adaptive Card message
        payload = {"type": "message", "attachments": [{
            "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None,
            "content": {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4",
                        "body": [{"type": "TextBlock", "text": subject, "weight": "Bolder", "wrap": True},
                                 {"type": "TextBlock", "text": text.replace("\n", "\n\n"), "wrap": True}]}}]}
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"Channel message posted (HTTP {r.status}): {subject}")
    except Exception as e:   # never fail the data load because a message could not be posted
        print(f"WARNING: channel message failed: {e}")


def send_snowflake(status, subject, body):
    """Have Snowflake send the email: CALL ZOHO_NOTIFY (recipients come from the ZOHO_NOTIFY_RECIPIENTS table)."""
    if E("NOTIFY_SNOWFLAKE") != "1":
        return
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from load import connect
        con = connect()
        cur = con.cursor()
        cur.execute("USE ROLE " + E("SF_ROLE", "DATA_ENGINEER"))
        cur.execute("CALL METRO_BRONZE_DB.ZOHO_DESK.ZOHO_NOTIFY(%s, %s, %s)",
                    ("success" if status == "success" else "failure", subject, f"<html><body>{body}</body></html>"))
        print("Snowflake email:", cur.fetchone()[0])
        con.close()
    except Exception as e:   # never fail the data load because of a notification
        print(f"WARNING: Snowflake email failed: {e}")


def send_email(subject, text, body, to):
    if not (E("SMTP_HOST") and to):
        print(f"Email not sent: SMTP_HOST or recipients not configured. Subject would be: {subject}")
        return
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, E("SMTP_FROM") or E("SMTP_USER"), ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(f"<html><body>{body}</body></html>", subtype="html")
    port = int(E("SMTP_PORT", "587"))
    try:
        if port == 465:
            srv = smtplib.SMTP_SSL(E("SMTP_HOST"), port, timeout=30)
        else:
            srv = smtplib.SMTP(E("SMTP_HOST"), port, timeout=30)
            srv.starttls()
        if E("SMTP_USER"):
            srv.login(E("SMTP_USER"), E("SMTP_PASSWORD"))
        srv.send_message(msg)
        srv.quit()
        print(f"Notification sent to {', '.join(to)}: {subject}")
    except Exception as e:   # a failed email must never hide or fail the data load
        print(f"WARNING: notification email failed: {e}")


def main():
    s = load_summary()
    subject, text, body = compose(s)
    to = recipients(s["status"] == "success")
    if "--dry-run" in sys.argv:
        print("To:", to or "(none configured)", "\nSubject:", subject, "\n\n" + text)
        return
    send_email(subject, text, body, to)
    send_snowflake(s["status"], subject, body)
    send_webhook(subject, text + (f"\nRun log: {E('RUN_URL')}" if E("RUN_URL") and "Run log:" not in text else ""))


if __name__ == "__main__":
    main()
