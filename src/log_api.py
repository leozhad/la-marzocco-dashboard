"""Write API for the espresso log: coffee bags and dial-in targets.

Fronted by API Gateway behind the site's own CloudFront distribution, so the browser
calls it same-origin at /api/* and no CORS is involved.

SECURITY POSTURE
----------------
This is the only writable path on an otherwise static, public site, so it is kept
deliberately small:

* **Bearer token**, compared against a Secrets Manager value in constant time. The
  token is the whole of the authorisation; there are no user accounts.
* **Strict schema.** Every field is allow-listed, typed, length-capped and coerced.
  Anything unrecognised is rejected rather than stored, so the table cannot be used
  as free storage.
* **Two item kinds only** (`bag`, `targets`) under one partition key, so a compromised
  token cannot reach anything else in the account.
* **No deletes**, and writes are size-capped.
* The read path is untouched: the browser still reads the published `data.json`, so
  nothing here is in the critical path for the site rendering.

It deliberately does NOT compute advice. The collector does that from the full
history, so there is one implementation of the model.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import os
import re
import time
import uuid

import boto3

TABLE_NAME = os.environ["TABLE_NAME"]
TOKEN_SECRET_NAME = os.environ["TOKEN_SECRET_NAME"]
# The client posts the whole bag list, so the payload grows with history. At one bag
# a week, 300 bags is about six years; at roughly 200 bytes each that is ~60 KB, so
# the body cap is set above it deliberately. Sizing the body cap below the count cap
# would make the count cap dead code and start rejecting legitimate writes once the
# list grew -- which an earlier 4 KB limit would have done within months.
MAX_BODY_BYTES = 96 * 1024
MAX_BAGS = 300

PK = "espresso"
BAG_STATES = ("on_deck", "active", "finished")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_dynamo = boto3.resource("dynamodb")
_table = _dynamo.Table(TABLE_NAME)
_secrets = boto3.client("secretsmanager")
_token_cache: dict[str, str] = {}


def _expected_token() -> str:
    if "value" not in _token_cache:
        raw = _secrets.get_secret_value(SecretId=TOKEN_SECRET_NAME)["SecretString"]
        try:
            _token_cache["value"] = json.loads(raw).get("token", raw)
        except json.JSONDecodeError:
            _token_cache["value"] = raw
    return _token_cache["value"]


def _reply(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "content-type": "application/json",
            "cache-control": "no-store",
            # Same-origin via CloudFront, so no CORS headers are needed or wanted.
            "x-content-type-options": "nosniff",
        },
        "body": json.dumps(body),
    }


def _authorised(event: dict) -> bool:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get("authorization", "")
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:]
    expected = _expected_token()
    if not expected or not supplied:
        return False
    return hmac.compare_digest(supplied, expected)


def _text(value, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit:
        raise ValueError(f"value longer than {limit} characters")
    return text


def clean_bag(raw: dict) -> dict:
    """Allow-list, type and bound every field of a bag."""
    if not isinstance(raw, dict):
        raise ValueError("a bag must be an object")

    name = _text(raw.get("name"), 80)
    if not name:
        raise ValueError("a bag needs a name")

    status = str(raw.get("status") or "on_deck")
    if status not in BAG_STATES:
        raise ValueError(f"status must be one of {', '.join(BAG_STATES)}")

    roast_date = _text(raw.get("roast_date"), 10)
    if roast_date:
        if not ISO_DATE.match(roast_date):
            raise ValueError("roast_date must be YYYY-MM-DD")
        try:
            dt.date.fromisoformat(roast_date)
        except ValueError as exc:
            raise ValueError("roast_date is not a real date") from exc

    bag = {
        "id": _text(raw.get("id"), 64) or f"bag-{uuid.uuid4().hex[:12]}",
        "name": name,
        "status": status,
        "roaster": _text(raw.get("roaster"), 60),
        "roast_date": roast_date,
        "notes": _text(raw.get("notes"), 200),
    }
    for key in ("acquired_utc", "opened_utc", "finished_utc"):
        value = raw.get(key)
        if value is None:
            continue
        try:
            moment = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key} must be a number") from exc
        # Reject nonsense timestamps: they would silently corrupt bag attribution,
        # which is what the whole advisor depends on.
        if not (1_500_000_000 < moment < time.time() + 86400):
            raise ValueError(f"{key} is out of range")
        bag[key] = int(moment)

    if status == "active" and "opened_utc" not in bag:
        bag["opened_utc"] = int(time.time())
    return {k: v for k, v in bag.items() if v is not None}


def clean_targets(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("targets must be an object")
    try:
        ratio = float(raw.get("ratio"))
        time_s = float(raw.get("time_s"))
    except (TypeError, ValueError) as exc:
        raise ValueError("ratio and time_s must be numbers") from exc
    if not (0.5 <= ratio <= 6):
        raise ValueError("ratio must be between 0.5 and 6")
    if not (5 <= time_s <= 120):
        raise ValueError("time_s must be between 5 and 120 seconds")
    return {"ratio": round(ratio, 3), "time_s": round(time_s, 1)}


def _put_bags(bags: list) -> dict:
    if not isinstance(bags, list):
        raise ValueError("bags must be a list")
    if len(bags) > MAX_BAGS:
        raise ValueError(f"at most {MAX_BAGS} bags")
    cleaned = [clean_bag(b) for b in bags]
    # At most one active bag; the newest opened_utc wins so a stale client cannot
    # leave two bags claiming the same shots.
    active = [b for b in cleaned if b.get("status") == "active"]
    if len(active) > 1:
        newest = max(active, key=lambda b: b.get("opened_utc", 0))
        for bag in active:
            if bag is not newest:
                bag["status"] = "finished"
                bag.setdefault("finished_utc", int(time.time()))
    _table.put_item(Item={"pk": PK, "sk": "bags", "bags": cleaned,
                          "updated_utc": int(time.time())})
    return {"bags": cleaned}


def _put_targets(targets: dict) -> dict:
    cleaned = clean_targets(targets)
    _table.put_item(Item={"pk": PK, "sk": "targets", **cleaned,
                          "updated_utc": int(time.time())})
    return {"targets": cleaned}


def read_all() -> dict:
    """Used by the collector as well as the GET route."""
    out: dict = {"bags": [], "targets": None}
    for sk, key in (("bags", "bags"), ("targets", "targets")):
        item = _table.get_item(Key={"pk": PK, "sk": sk}).get("Item")
        if not item:
            continue
        if key == "bags":
            out["bags"] = item.get("bags", [])
        else:
            out["targets"] = {"ratio": float(item.get("ratio", 2)),
                              "time_s": float(item.get("time_s", 28))}
    return out


def handler(event, _context=None):
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod") or "").upper()

    if not _authorised(event):
        # No detail: an unauthenticated caller learns nothing about what exists.
        return _reply(401, {"error": "unauthorised"})

    if method == "GET":
        return _reply(200, read_all())

    if method != "POST":
        return _reply(405, {"error": "method not allowed"})

    body = event.get("body") or ""
    if len(body.encode("utf-8", "ignore")) > MAX_BODY_BYTES:
        return _reply(413, {"error": "body too large"})
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return _reply(400, {"error": "body must be JSON"})
    if not isinstance(payload, dict):
        return _reply(400, {"error": "body must be a JSON object"})

    unknown = set(payload) - {"bags", "targets"}
    if unknown:
        return _reply(400, {"error": f"unexpected field(s): {', '.join(sorted(unknown))}"})
    if not payload:
        return _reply(400, {"error": "nothing to write"})

    result: dict = {}
    try:
        if "bags" in payload:
            result.update(_put_bags(payload["bags"]))
        if "targets" in payload:
            result.update(_put_targets(payload["targets"]))
    except ValueError as exc:
        return _reply(400, {"error": str(exc)})

    return _reply(200, result)
