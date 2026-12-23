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
import json, os, smtplib, sys
from datetime import datetime, timezone
from html import escape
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


# ------------------------------------------------------------ HTML email (same theme as the Mystery Shopper pipeline) ----
GREEN, AMBER, RED, GREY = "#1e7e34", "#b26a00", "#b3261e", "#5f6368"
BANNER = {  # status -> (text colour, background)
    "SUCCESS": (GREEN, "#e6f4ea"),
    "WARN": (AMBER, "#fff4e0"),
    "FAILED": (RED, "#fdecea"),
}
TH = "padding:8px 10px;background:#f1f3f4;border-bottom:2px solid #d0d4d9;font-size:12px;color:#444;text-align:{a};"
TD = "padding:8px 10px;border-bottom:1px solid #e3e6ea;font-size:13px;color:#202124;text-align:{a};"
SOURCE_NAMES = {"site_inspections": ("Site Inspections", "Site_Inspections_Report"),
                "locations": ("Locations", "All_Locations_List"),
                "users": ("Users", "All_Users_List")}


def _table(headers, rows, aligns):
    """rows hold ready-made HTML (already escaped)."""
    head = "".join(f'<th style="{TH.format(a=a)}">{h}</th>' for h, a in zip(headers, aligns))
    body = "".join("<tr>" + "".join(f'<td style="{TD.format(a=a)}">{c}</td>' for c, a in zip(row, aligns)) + "</tr>" for row in rows)
    return ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border-collapse:collapse;border:1px solid #e3e6ea;"><tr>{head}</tr>{body}</table>')


def _section(title, inner):
    return f'<h3 style="margin:26px 0 8px;font-size:15px;color:#202124;">{escape(title)}</h3>{inner}'


def _stat(label, value, color="#202124"):
    return (f'<td align="center" style="padding:14px 6px;border:1px solid #e3e6ea;background:#fafbfc;">'
            f'<div style="font-size:24px;font-weight:bold;color:{color};">{value}</div>'
            f'<div style="font-size:12px;color:{GREY};margin-top:2px;">{escape(label)}</div></td>')


def _finished(s):
    try:
        t = datetime.fromisoformat(str(s["finished_utc"]).replace("Z", "+00:00"))
    except Exception:
        t = datetime.now(timezone.utc)
    return t.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC"), t.astimezone(timezone.utc).strftime("%Y-%m-%d")


def compose(s):
    """Return (subject, plain text, html) in the same layout as the Mystery Shopper pipeline email."""
    url = E("RUN_URL")
    finished, day = _finished(s)
    ok = s["status"] == "success"
    parts, text = [], []
    if ok:
        src = s["sources"]
        c = s["checks"]
        missed = sum(int(v["missed"] or 0) for v in src.values())
        loaded = sum(int(v["loaded"]) for v in src.values())
        problems = []
        if missed:
            problems.append(f"{missed} record(s) fetched from Zoho did not land in bronze (no ID, duplicate ID, or rejected rows).")
        if c.get("inspections_without_score"):
            problems.append(f"{c['inspections_without_score']} inspection(s) have no score in silver.")
        if c.get("inspections_without_store"):
            problems.append(f"{c['inspections_without_store']} inspection(s) do not match a store in DIM_LOCATIONS.")
        if c.get("bronze_vs_silver_inspections_gap"):
            problems.append(f"Silver has {c['bronze_vs_silver_inspections_gap']} fewer inspections than bronze.")
        kind, label, subj_status = ("WARN", "SUCCESS - some records were missed or need attention", "SUCCESS (some rows missed)") if problems \
            else ("SUCCESS", "SUCCESS", "SUCCESS")
    else:
        src, c, problems = {}, {}, []
        missed = loaded = 0
        kind, label, subj_status = "FAILED", "FAILED", "FAILED"
    fg, bg = BANNER[kind]
    subject = f"[{subj_status}] Zoho pipeline - {day}"

    parts.append(
        f'<div style="background:{bg};border-left:6px solid {fg};padding:16px 20px;">'
        f'<div style="font-size:12px;letter-spacing:1px;color:{GREY};">METRO EXPRESS</div>'
        f'<div style="font-size:22px;font-weight:bold;color:#202124;margin:2px 0;">Zoho Pipeline</div>'
        f'<div style="font-size:16px;font-weight:bold;color:{fg};">{escape(label)}</div>'
        f'<div style="font-size:12px;color:{GREY};margin-top:4px;">Finished {escape(finished)}</div></div>')
    text += [f"Zoho pipeline: {subj_status}", f"Finished: {finished}", ""]

    if ok:
        parts.append(
            '<table role="presentation" width="100%" cellpadding="0" cellspacing="8" style="border-collapse:separate;margin-top:14px;"><tr>'
            + _stat("Sources processed", len(src)) + _stat("Rows loaded", f"{loaded:,}", GREEN)
            + _stat("Rows missed", f"{missed:,}", AMBER if missed else "#202124") + _stat("Sources failed", 0)
            + "</tr></table>")
        rows = []
        for k, v in src.items():
            name, report = SOURCE_NAMES.get(k, (k, ""))
            bad = int(v["missed"] or 0)
            rows.append([f"<b>{escape(name)}</b><div style=\"font-size:11px;color:{GREY};word-break:break-all;\">{escape(report)}</div>",
                         f'<span style="color:{AMBER if bad else GREEN};font-weight:bold;">{"Loaded with missed rows" if bad else "Loaded"}</span>',
                         f"{int(v['fetched'] or 0):,}", f"{int(v['loaded']):,}",
                         f'<span style="color:{AMBER if bad else "#202124"};">{bad:,}</span>',
                         f"{int(v['removed']):,}", f"{int(v['bronze_total']):,}"])
            text.append(f"  {name}: fetched {v['fetched']}, loaded {v['loaded']}, missed {v['missed']}, removed {v['removed']}, bronze total {v['bronze_total']}")
        parts.append(_section("Bronze load - per source", _table(
            ["Source", "Status", "Fetched", "Loaded", "Missed", "Removed*", "Bronze total"], rows,
            ["left", "left", "right", "right", "right", "right", "right"])))
        parts.append(f'<p style="font-size:12px;color:{GREY};margin:6px 0 0;">*Removed = records deleted in Zoho and removed from bronze.</p>')

        rows = [[escape(k.replace("_", " ").title()), "Full", f"{int(n):,}"] for k, n in s["silver"].items()]
        parts.append(_section("Silver build", _table(["Table", "Load", "Rows"], rows, ["left", "left", "right"])))
        text += ["", "Silver: " + ", ".join(f"{k} {n}" for k, n in s["silver"].items())]

        items = "".join(
            f'<p style="font-size:13px;margin:4px 0;color:{AMBER};">&#9888; {escape(p)}</p>' for p in problems) if problems else \
            f'<p style="font-size:13px;margin:4px 0;color:{GREEN};">&#10003; No data issues found.</p>'
        items += f'<p style="font-size:12px;color:{GREY};margin:6px 0 0;">Latest inspection in silver: {escape(str(c.get("latest_inspection_utc")))} UTC</p>'
        parts.append(_section("Checks", items))
        text += [""] + ([f"* {p}" for p in problems] or ["No data issues found."])
    else:
        step = str(s.get("failed_step") or "unknown")
        err = str(s.get("error") or "")
        inner = (f'<p style="font-size:13px;color:{RED};"><b>Failed step</b>: {escape(step)}</p>'
                 "<p style=\"font-size:13px;\">No new data was loaded and silver was not refreshed, so yesterday's data is still in place.</p>"
                 + (f'<pre style="background:#f6f8fa;padding:10px;font-size:11px;white-space:pre-wrap;border:1px solid #e3e6ea;">{escape(err[-2000:])}</pre>' if err else ""))
        parts.append(_section("Error", inner))
        text += [f"Failed step: {step}", "No new data was loaded. Yesterday's data is still in place.", err]

    if url:
        parts.append(f'<p style="font-size:12px;color:{GREY};margin-top:20px;">Run log: <a href="{escape(url)}" style="color:#1a73e8;">{escape(url)}</a></p>')
        text.append(f"Run log: {url}")
    parts.append(f'<p style="font-size:11px;color:{GREY};margin-top:24px;border-top:1px solid #e3e6ea;padding-top:10px;">'
                 "Automated message from the Zoho pipeline.</p>")
    h = ('<div style="padding:16px;background:#ffffff;font-family:Segoe UI,Arial,sans-serif;color:#202124;">'
         '<div style="max-width:760px;margin:0 auto;">' + "".join(parts) + "</div></div>")
    return subject, "\n".join(text), h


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


# def send_email(subject, text, body, to):
#     if not (E("SMTP_HOST") and to):
#         print(f"Email not sent: SMTP_HOST or recipients not configured. Subject would be: {subject}")
#         return
#     msg = EmailMessage()
#     msg["Subject"], msg["From"], msg["To"] = subject, E("SMTP_FROM") or E("SMTP_USER"), ", ".join(to)
#     msg.set_content(text)
#     msg.add_alternative(f"<html><body>{body}</body></html>", subtype="html")
#     port = int(E("SMTP_PORT", "587"))
#     try:
#         if port == 465:
#             srv = smtplib.SMTP_SSL(E("SMTP_HOST"), port, timeout=30)
#         else:
#             srv = smtplib.SMTP(E("SMTP_HOST"), port, timeout=30)
#             srv.starttls()
#         if E("SMTP_USER"):
#             srv.login(E("SMTP_USER"), E("SMTP_PASSWORD"))
#         srv.send_message(msg)
#         srv.quit()
#         print(f"Notification sent to {', '.join(to)}: {subject}")
#     except Exception as e:   # a failed email must never hide or fail the data load
#         print(f"WARNING: notification email failed: {e}")


def main():
    s = load_summary()
    subject, text, body = compose(s)
    to = recipients(s["status"] == "success")
    if "--preview" in sys.argv:   # write the email body to an HTML file to look at it in a browser
        out = Path(sys.argv[sys.argv.index("--preview") + 1])
        out.write_text(f"<html><body style='margin:0'>{body}</body></html>", encoding="utf-8")
        print("Preview written to", out)
        return
    if "--dry-run" in sys.argv:
        print("To:", to or "(none configured)", "\nSubject:", subject, "\n\n" + text)
        return
    send_email(subject, text, body, to)
    send_snowflake(s["status"], subject, body)
    send_webhook(subject, text + (f"\nRun log: {E('RUN_URL')}" if E("RUN_URL") and "Run log:" not in text else ""))


if __name__ == "__main__":
    main()
