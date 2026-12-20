"""Feed watchdog for the La Marzocco dashboard.

Runs every 15 minutes from EventBridge. Reads the published ``/data.json``,
compares its ``timestamp`` to now, and emails the owner when the snapshot
stops refreshing and again when it resumes. It watches the *published*
artifact rather than the collector, so it catches every failure mode the
reader would notice: collector exceptions, a disabled schedule, a stuck
publisher, or CloudFront serving a stale object.

Alert policy (state kept in one SSM parameter):
  ok -> stale          one "readings stopped" email
  stale (continuing)   one reminder every REMIND_EVERY_HOURS
  stale -> ok          one "readings resumed" email

Diagnosis: the collector log is inspected for the newest error. Known
failures map to a plain-English cause and fix; anything else is explained by
a Bedrock model when available and otherwise quoted verbatim.
"""

import json
import logging
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import boto3

from watchdog_email import render

logger = logging.getLogger()
logger.setLevel(logging.INFO)

FEED_URL = os.environ.get("FEED_URL", "https://espresso.leozh.net/data.json")
STALE_AFTER_MINUTES = int(os.environ.get("STALE_AFTER_MINUTES", "30"))
REMIND_EVERY_HOURS = int(os.environ.get("REMIND_EVERY_HOURS", "24"))
STATE_PARAMETER = os.environ.get("STATE_PARAMETER", "/la-marzocco/feed-watchdog/state")
ALERT_SENDER = os.environ.get("ALERT_SENDER", "")
ALERT_RECIPIENT = os.environ.get("ALERT_RECIPIENT", "")
COLLECTOR_LOG_GROUP = os.environ.get("COLLECTOR_LOG_GROUP", "/aws/lambda/la-marzocco-dashboard-updater")
COLLECTOR_RULE_NAME = os.environ.get("COLLECTOR_RULE_NAME", "la-marzocco-dashboard-schedule")
EXPLAIN_MODEL_ID = os.environ.get("EXPLAIN_MODEL_ID", "")  # empty disables Bedrock explanations
DISPLAY_TZ = ZoneInfo(os.environ.get("DISPLAY_TZ", "America/Los_Angeles"))

# Known collector failures -> (cause, fix). First match wins.
KNOWN_CAUSES = [
    ("USER_MUST_ACCEPT_POLICY",
     "La Marzocco published new terms, and the cloud blocks the account until they are accepted.",
     "Open the La Marzocco Home app on your phone and accept the new policy. "
     "The collector recovers on its next 5-minute run; nothing to deploy."),
    ("status code 401",
     "The La Marzocco cloud rejected the login.",
     "Update the password in the Secrets Manager secret the collector reads "
     "(LAMARZOCCO_SECRET_NAME), then delete the cached installation key under .cache/ in the site bucket."),
    ("status code 429",
     "The La Marzocco cloud is rate-limiting the collector.",
     "Wait; the schedule retries every 5 minutes. If it persists for hours, lengthen the collection interval."),
    ("status code 5",
     "The La Marzocco cloud is returning server errors.",
     "Nothing to fix locally. Check the La Marzocco Home app; the collector recovers when their service does."),
    ("Task timed out",
     "The collector ran past its 5-minute Lambda limit.",
     "Read the collector log for the step that hung; the La Marzocco cloud may be slow or the account may list extra machines."),
    ("AccessDenied",
     "The collector's IAM role was denied an AWS call.",
     "Compare the collector role policy with the S3 bucket, Secrets Manager secret, and CloudFront distribution it uses."),
    ("No machines found",
     "The La Marzocco account lists no machines.",
     "Open the La Marzocco Home app and confirm the Linea Mini is still linked to this account."),
]

_ssm = _ses = _logs = _bedrock = None


def _clients():
    global _ssm, _ses, _logs, _bedrock
    if _ssm is None:
        _ssm = boto3.client("ssm")
        _ses = boto3.client("sesv2")
        _logs = boto3.client("logs")
    return _ssm, _ses, _logs


def _now():
    return datetime.now(timezone.utc)


def format_local(dt):
    return dt.astimezone(DISPLAY_TZ).strftime("%a %b %-d, %-I:%M %p %Z")


def format_age(delta):
    minutes = int(delta.total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes:02d} min"
    return f"{hours // 24} days {hours % 24} h"


def fetch_feed(url=FEED_URL):
    """Return (timestamp, snapshot, error). error is None on success."""
    try:
        request = urllib.request.Request(
            url, headers={"User-Agent": "la-marzocco-feed-watchdog/1.0", "Cache-Control": "no-cache"})
        with urllib.request.urlopen(request, timeout=20) as response:
            snapshot = json.loads(response.read().decode("utf-8"))
        timestamp = datetime.fromisoformat(snapshot["timestamp"].replace("Z", "+00:00"))
        return timestamp, snapshot, None
    except Exception as exc:  # noqa: BLE001 - any failure is a stall from the reader's view
        logger.warning("feed fetch failed: %s", exc)
        return None, None, f"{type(exc).__name__}: {exc}"


def collector_status(window_minutes=35):
    """Return (ran, last_error) from the collector's CloudWatch log."""
    _, _, logs = _clients()
    start = int((_now() - timedelta(minutes=window_minutes)).timestamp() * 1000)
    ran, last_error = False, None
    try:
        response = logs.filter_log_events(
            logGroupName=COLLECTOR_LOG_GROUP, startTime=start,
            filterPattern='?"Starting La Marzocco" ?"[ERROR]"', limit=200)
        for event in response.get("events", []):
            message = event["message"]
            if "Starting La Marzocco" in message:
                ran = True
            if "[ERROR]" in message and "Dashboard update failed" in message:
                last_error = message.split("Dashboard update failed:", 1)[-1].strip()
    except Exception as exc:  # noqa: BLE001
        logger.warning("collector log inspection failed: %s", exc)
    return ran, last_error


def explain_with_model(error_text):
    """Ask Bedrock for a two-sentence cause and fix. Returns (cause, fix) or None."""
    if not EXPLAIN_MODEL_ID:
        return None
    global _bedrock
    try:
        if _bedrock is None:
            _bedrock = boto3.client("bedrock-runtime")
        prompt = (
            "You maintain a small AWS Lambda that polls the La Marzocco cloud API (pylamarzocco) "
            "every 5 minutes and publishes a JSON snapshot to S3/CloudFront for a personal espresso dashboard. "
            "It has failed every run with the error below. Reply with JSON only: "
            '{"cause": "<one plain sentence, what happened>", "fix": "<one or two plain sentences, what the owner should do>"}. '
            "Be specific to the error; do not speculate beyond it.\n\nERROR:\n" + error_text[:1500]
        )
        response = _bedrock.converse(
            modelId=EXPLAIN_MODEL_ID,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            # No temperature: Claude Haiku 5.5 rejects the parameter outright
            # ("temperature is deprecated for this model"), which this function
            # would swallow, silently turning every explanation off.
            # Room for Haiku 5.5's own reasoning as well as the answer. It
            # reasons before replying and that counts against maxTokens: at the
            # old 300 the JSON was cut off mid-sentence, so nothing parsed.
            inferenceConfig={"maxTokens": 1024})
        # The answer is the first text block. Haiku 5.5 puts a reasoningContent
        # block ahead of it, so content[0] is no longer the reply.
        blocks = response["output"]["message"]["content"]
        text = next(block["text"] for block in blocks if "text" in block).strip()
        text = text[text.find("{"): text.rfind("}") + 1]
        parsed = json.loads(text)
        cause, fix = str(parsed.get("cause", "")).strip(), str(parsed.get("fix", "")).strip()
        if cause and fix:
            return cause, fix
    except Exception as exc:  # noqa: BLE001 - explanation is best-effort
        logger.warning("model explanation unavailable: %s", exc)
    return None


def diagnose(ran, last_error, fetch_error, feed_url=FEED_URL):
    """Return (cause, fix, detail) for a stall."""
    if fetch_error:
        return ("The site itself did not answer.",
                f"Fetching {feed_url} failed. Check the CloudFront distribution and the site bucket.",
                fetch_error)
    if not ran:
        return ("The collector is not running.",
                f"Check the EventBridge rule {COLLECTOR_RULE_NAME} and the collector Lambda; "
                "both should be enabled and in the same region.",
                "No collector invocations in the last 35 minutes")
    if last_error:
        for needle, cause, fix in KNOWN_CAUSES:
            if needle in last_error:
                return cause, fix, last_error
        explained = explain_with_model(last_error)
        if explained:
            return explained[0], explained[1] + " (explanation generated from the error text)", last_error
        return ("The collector is running, but every run fails with an error this watchdog does not recognise.",
                "Read the error below and the collector log.", last_error)
    return ("The collector runs and reports success, yet the published snapshot is old.",
            "Check the publisher's S3 writes and the CloudFront cache behaviour for /data.json.",
            "No error logged")


def load_state():
    ssm, _, _ = _clients()
    try:
        return json.loads(ssm.get_parameter(Name=STATE_PARAMETER)["Parameter"]["Value"])
    except ssm.exceptions.ParameterNotFound:
        return {"status": "ok", "last_email": None, "stalled_since": None}


def save_state(state):
    ssm, _, _ = _clients()
    ssm.put_parameter(Name=STATE_PARAMETER, Value=json.dumps(state), Type="String", Overwrite=True)


def decide(stale, state, now, remind_every_hours=REMIND_EVERY_HOURS):
    """Pure transition logic: which email, if any, to send."""
    if stale and state["status"] == "ok":
        return "stale"
    if stale and state["status"] == "stale":
        last = datetime.fromisoformat(state["last_email"]) if state.get("last_email") else None
        if last is None or now - last >= timedelta(hours=remind_every_hours):
            return "stale"
        return None
    if not stale and state["status"] == "stale":
        return "recovered"
    return None


def send_email(subject, html, text):
    _, ses, _ = _clients()
    response = ses.send_email(
        FromEmailAddress=ALERT_SENDER,
        Destination={"ToAddresses": [ALERT_RECIPIENT]},
        Content={"Simple": {
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {"Html": {"Data": html, "Charset": "UTF-8"},
                     "Text": {"Data": text, "Charset": "UTF-8"}}}})
    logger.info("sent '%s' MessageId=%s", subject, response["MessageId"])
    return response["MessageId"]


def build_context(kind, ts, snapshot, age, now, state, cause, fix, detail, ran, is_test):
    stalled_since = state.get("stalled_since") or (ts.isoformat() if ts else now.isoformat())
    snapshot = snapshot or {}
    return {
        "kind": kind,
        "is_test": is_test,
        "machine": snapshot.get("machine_info", {}).get("name", "Espresso Replicator"),
        "last_reading_local": format_local(ts) if ts else "unknown",
        "age": format_age(age) if age is not None else "unknown",
        "stalled_since_local": format_local(datetime.fromisoformat(stalled_since)),
        "checked_local": format_local(now),
        "cause": cause, "fix": fix, "detail": detail,
        "collector_ran": ran,
        "total_shots": snapshot.get("statistics", {}).get("total_shots"),
        "boiler": snapshot.get("status", {}).get("coffee_boiler_temp"),
        "steam": snapshot.get("status", {}).get("steam_boiler_status"),
        "dashboard_url": FEED_URL.rsplit("/", 1)[0] + "/",
        "logs_url": ("https://console.aws.amazon.com/cloudwatch/home#logsV2:log-groups/log-group/"
                     + COLLECTOR_LOG_GROUP.replace("/", "$252F")),
        "stale_after_minutes": STALE_AFTER_MINUTES,
        "remind_every_hours": REMIND_EVERY_HOURS,
    }, stalled_since


def handler(event, context):
    """Lambda entry point.

    event = {} on the schedule. For a sample message without touching state:
    {"test": "stale"} or {"test": "recovered"}; add "simulate_error": "<text>"
    to exercise the diagnosis path for an arbitrary collector error.
    """
    event = event or {}
    force = event.get("test") if event.get("test") in ("stale", "recovered") else None
    now = _now()

    timestamp, snapshot, fetch_error = fetch_feed()
    age = (now - timestamp) if timestamp else None
    stale = fetch_error is not None or age > timedelta(minutes=STALE_AFTER_MINUTES)
    state = load_state()
    logger.info("feed timestamp=%s age=%s stale=%s state=%s", timestamp, age, stale, state["status"])

    kind = force or decide(stale, state, now)
    if kind is None:
        return {"status": state["status"], "age_minutes": round(age.total_seconds() / 60, 1) if age else None,
                "sent": False}

    cause = fix = detail = None
    ran = True
    if kind == "stale":
        ran, last_error = collector_status()
        if event.get("simulate_error"):
            ran, last_error = True, str(event["simulate_error"])
        cause, fix, detail = diagnose(ran, last_error, fetch_error)

    ctx, stalled_since = build_context(kind, timestamp, snapshot, age, now, state, cause, fix, detail, ran, bool(force))
    subject, html, text = render(ctx)
    message_id = send_email(subject, html, text)

    if not force:
        if kind == "stale":
            state = {"status": "stale", "last_email": now.isoformat(), "stalled_since": stalled_since}
        else:
            state = {"status": "ok", "last_email": now.isoformat(), "stalled_since": None}
        save_state(state)

    return {"status": state["status"], "sent": kind, "message_id": message_id, "test": bool(force)}
