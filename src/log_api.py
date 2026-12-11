"""Write API for the espresso log: coffee bags, dial-in targets, and grinds.

Fronted by API Gateway behind the site's own CloudFront distribution, so callers reach
it same-origin at /api/log and no CORS is involved.

TWO CALLERS, TWO SCOPES, TWO KINDS OF CREDENTIAL
------------------------------------------------
* The **owner** enters a token once in the browser, and it arrives on /api/log
  behind CloudFront. It may read and write bags and targets.
* The **bridge** on the Raspberry Pi holds no token at all. It signs each request
  with a device certificate, through IAM Roles Anywhere, and arrives on
  /api/device - a route declared AuthorizationType AWS_IAM, so API Gateway has
  verified the signature before this code runs. It may only write grind records
  and the status heartbeat.

So a compromised Pi can inject grind data but cannot touch bags or targets, and a
leaked browser token cannot forge grinds. Neither reaches anything else in the
account: the function's IAM role is limited to this one table.

The bridge used to hold a second bearer token here, which was the weakest thing
in this file: it never expired, the API could not distinguish it from a copy of
itself, and revoking it meant rotating a secret and redeploying. Its credential
now lasts fifteen minutes and is derived from a private key that has never left
the Pi. The token is gone rather than merely unused, because a token that still
worked would be a way to write grinds without a certificate - which is precisely
what the migration was for.

SECURITY POSTURE
----------------
* Tokens are compared in constant time against Secrets Manager values.
* Every field is allow-listed, typed, range-checked and length-capped. Unknown top-level
  fields are rejected; unknown fields inside a record are dropped. The table cannot be
  used as general storage.
* No deletes. Writes are size-capped and the API stage is rate-limited.
* The read path for the public site is untouched: the browser still reads the published
  data.json, so nothing here is in the critical path for the page rendering.

It deliberately does NOT compute advice. The collector does that from the full history,
so there is one implementation of the model.
"""

from __future__ import annotations

import datetime as dt
import hmac
import json
import logging
import os
import re
import time
import uuid
from decimal import Decimal

import boto3

# Matches the sibling modules. The only thing logged here is that a lookup
# failed or a decision was taken, never a token, a secret, or a request body.
#
# setLevel is load bearing: Lambda leaves the root logger at WARNING, so an
# INFO record from a module logger that only inherits is discarded. The
# accepted-write audit line is INFO, so without this the successful-mutation
# half of the audit trail silently never appears - and a test using
# assertLogs(level="INFO") would still pass, because that forces the level.
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

TABLE_NAME = os.environ["TABLE_NAME"]
TOKEN_SECRET_NAME = os.environ["TOKEN_SECRET_NAME"]
# Shared value CloudFront adds as a custom origin header. Requests without it did not
# come through the site's distribution -- someone calling the execute-api URL directly
# -- and are refused before any token is examined. Unset means "refuse everything",
# so a misconfiguration fails closed rather than open.
#
# The name of a secret, not the value. The value used to be passed in directly,
# but Lambda decrypts environment variables at init under the execution role,
# before any function code runs, so the permissions boundary cannot keep a
# principal holding that role outside Lambda from reading them. It can keep that
# principal out of Secrets Manager.
ORIGIN_VERIFY_SECRET_NAME = os.environ.get("ORIGIN_VERIFY_SECRET_NAME", "")
ORIGIN_HEADER = "x-origin-verify"

# The owner client posts the whole bag list, so the payload grows with history. At one
# bag a week, 300 bags is about six years; at ~200 bytes each that is ~60 KB, so the body
# cap sits above it deliberately. A body cap below the count cap would make the count cap
# dead code and start rejecting legitimate writes once the list grew.
MAX_BODY_BYTES = 96 * 1024
MAX_BAGS = 300
MAX_GRINDS_PER_REQUEST = 50

PK = "espresso"
BAG_STATES = ("on_deck", "active", "finished")
GRIND_SOURCES = ("shotlog", "delta", "laststat")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

OWNER = "owner"
BRIDGE = "bridge"
SCOPES = {OWNER: {"bags", "targets"}, BRIDGE: {"grinds", "status"}}

# The route API Gateway resolves a signed device request to. Must match the
# RouteKey of EspressoDevicePostRoute in cloudformation/main.yaml exactly: that
# route carries AuthorizationType AWS_IAM, and this string is how the handler
# recognises that the signature was already checked. A mismatch fails closed -
# the request falls through to the token path and is rejected as unauthorised.
DEVICE_ROUTE = "POST /api/device"

_dynamo = boto3.resource("dynamodb")
_table = _dynamo.Table(TABLE_NAME)
_secrets = boto3.client("secretsmanager")
# Cached Secrets Manager values with a short TTL, so a rotated owner token or
# origin-verify value takes effect in a warm Lambda execution environment
# within SECRET_CACHE_TTL_S seconds, instead of surviving for the life of the
# container. Entries are (value, expires_at_monotonic). On a comparison
# mismatch the entry is also invalidated and refetched once before rejecting,
# so a rotation is picked up immediately for the request that first sees the
# new value. Immediate revocation still needs a forced cold start (for example
# by updating the Lambda function configuration).
SECRET_CACHE_TTL_S = 60.0
_token_cache: dict[str, tuple[str, float]] = {}


# --- helpers ------------------------------------------------------------------------

def to_dynamo(value):
    """boto3's DynamoDB resource refuses Python floats; convert them to Decimal."""
    return json.loads(json.dumps(value), parse_float=Decimal)


def _secret(name: str) -> str:
    if not name:
        return ""
    entry = _token_cache.get(name)
    if entry is None or entry[1] <= time.monotonic():
        raw = _secrets.get_secret_value(SecretId=name)["SecretString"]
        try:
            value = json.loads(raw).get("token", raw)
        except (json.JSONDecodeError, AttributeError):
            value = raw
        _token_cache[name] = (value, time.monotonic() + SECRET_CACHE_TTL_S)
        return value
    return entry[0]


def _compare_secret(supplied: str, name: str) -> bool:
    """Constant-time compare against a Secrets Manager value, with a one-shot
    refresh on mismatch.

    The cache has a TTL already, so a rotated secret is picked up within the
    TTL window. A mismatch here is the other signal rotation has happened -
    the right token being compared against a stale cached value - so the entry
    is invalidated and refetched once before we reject. That lets the first
    request after a rotation succeed even inside the TTL window, and keeps a
    leaked old value from working any longer than one such failed request.
    """
    if _same(supplied, _secret(name)):
        return True
    # Drop whatever is cached, refetch, and retry once. Only one refresh per
    # call so a storm of bad guesses cannot turn into a storm of Secrets
    # Manager calls.
    _token_cache.pop(name, None)
    return _same(supplied, _secret(name))


def _reply(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "content-type": "application/json",
            "cache-control": "no-store",
            "x-content-type-options": "nosniff",
        },
        "body": json.dumps(body, default=_json_default),
    }


def _json_default(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(f"not serialisable: {type(value)!r}")


def _same(supplied: str, expected: str) -> bool:
    """Constant-time equality for two caller-influenced strings.

    Compares bytes, not str: hmac.compare_digest refuses str operands with
    non-ASCII characters and raises TypeError, which would surface as a 500.
    surrogateescape keeps any undecodable input comparable rather than throwing.
    """
    if not supplied or not expected:
        return False
    return hmac.compare_digest(supplied.encode("utf-8", "surrogateescape"),
                               expected.encode("utf-8", "surrogateescape"))


def via_cloudfront(event: dict) -> bool:
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get(ORIGIN_HEADER, "")
    if not supplied:
        return False
    try:
        return _compare_secret(supplied, ORIGIN_VERIFY_SECRET_NAME)
    except Exception:  # noqa: BLE001
        # Unreadable is treated the same as unset: refuse. This is the gate that
        # keeps the execute-api URL from being callable directly, so it must not
        # open just because Secrets Manager is unavailable.
        logger.warning("could not read the origin verify secret; refusing")
        return False


def who(event: dict) -> str | None:
    """Return OWNER, or None. There is no longer a bridge token.

    The bridge used to authenticate here with a second bearer token. It now signs
    with a device certificate and arrives on /api/device, where API Gateway has
    already verified the signature, so nothing reaches this function as the
    bridge any more - and a token that still worked would be a way to write
    grinds without a certificate, which is the whole thing the migration removed.

    BRIDGE itself stays, because the device route still resolves to that caller
    and its scope still governs what the device may write. What is gone is the
    way to become it by presenting a string.
    """
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    supplied = headers.get("authorization", "")
    if supplied.lower().startswith("bearer "):
        supplied = supplied[7:]
    if not supplied:
        return None
    if _compare_secret(supplied, TOKEN_SECRET_NAME):
        return OWNER
    return None


def _text(value, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) > limit:
        raise ValueError(f"value longer than {limit} characters")
    return text


def _number(raw, key: str, lo: float, hi: float, *, integer: bool = False,
            optional: bool = True):
    value = raw.get(key)
    if value is None or value == "":
        if optional:
            return None
        raise ValueError(f"{key} is required")
    if isinstance(value, bool):
        raise ValueError(f"{key} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} must be a number") from exc
    if not (lo <= number <= hi):
        raise ValueError(f"{key} is out of range")
    return int(number) if integer else number


def _epoch(raw, key: str, *, optional: bool = True):
    # Reject nonsense timestamps: they would silently corrupt bag attribution and
    # shot matching, which everything downstream depends on.
    return _number(raw, key, 1_500_000_000, time.time() + 86400, optional=optional)


# --- record validation ---------------------------------------------------------------

def clean_bag(raw: dict) -> dict:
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
        moment = _epoch(raw, key)
        if moment is not None:
            bag[key] = int(moment)
    if status == "active" and "opened_utc" not in bag:
        bag["opened_utc"] = int(time.time())
    return {k: v for k, v in bag.items() if v is not None}


# Every field a targets item may hold. Named once so the cleaner, the merge in
# write() and the reader in read_owner_state cannot drift apart - a field missing
# from this list is silently dropped on the next save.
TARGET_FIELDS = ("ratio", "time_s", "time_min_s", "time_max_s")


def clean_targets(raw: dict) -> dict:
    """The dial-in targets: a time window, and a ratio that is now a fallback.

    The window is the shape dialling in actually has - anywhere between the two
    bounds is right - so time_min_s and time_max_s are what the owner sets.

    Both the old single time_s and the ratio stay accepted, and for different
    reasons. time_s is accepted so a request written against the previous
    contract is not silently rejected, and is stored as a window of zero width,
    which means exactly what it used to. The ratio is accepted because it is
    still the fallback for working out a yield when the scale has never been
    seen; when the scale is reporting, the yield comes from its dose setting and
    the ratio is derived for display instead.

    Every field is optional individually, but the object may not be empty: a
    request that sets nothing is a mistake worth reporting rather than a
    successful no-op.
    """
    if not isinstance(raw, dict):
        raise ValueError("targets must be an object")

    ratio = _number(raw, "ratio", 0.5, 6)
    time_s = _number(raw, "time_s", 5, 120)
    time_min_s = _number(raw, "time_min_s", 5, 120)
    time_max_s = _number(raw, "time_max_s", 5, 120)

    if time_s is not None and (time_min_s is None and time_max_s is None):
        # The legacy single target: a window with no width.
        time_min_s = time_max_s = time_s

    if (time_min_s is None) != (time_max_s is None):
        raise ValueError("time_min_s and time_max_s must be set together")

    cleaned: dict = {}
    if ratio is not None:
        cleaned["ratio"] = round(ratio, 3)
    if time_min_s is not None and time_max_s is not None:
        if time_min_s > time_max_s:
            # Refused rather than silently swapped. Unlike the advisor, which has
            # to cope with whatever it is handed, this is the point where a person
            # can still be told they got it the wrong way round.
            raise ValueError("time_min_s must not be greater than time_max_s")
        cleaned["time_min_s"] = round(time_min_s, 1)
        cleaned["time_max_s"] = round(time_max_s, 1)
        # Kept in step so anything still reading time_s sees the middle of the
        # window rather than a stale number from before it was widened.
        cleaned["time_s"] = round((time_min_s + time_max_s) / 2, 1)
    if not cleaned:
        raise ValueError(
            "targets must set a ratio, a time_s, or time_min_s and time_max_s")
    return cleaned


def clean_grind(raw: dict) -> dict:
    """A grind record as posted by the bridge. Unknown fields are dropped."""
    if not isinstance(raw, dict):
        raise ValueError("a grind must be an object")
    source = str(raw.get("source") or "")
    if source not in GRIND_SOURCES:
        raise ValueError(f"source must be one of {', '.join(GRIND_SOURCES)}")
    grind = {
        "observed_utc": _epoch(raw, "observed_utc", optional=False),
        "source": source,
        "shots_total": _number(raw, "shots_total", 0, 10_000_000, integer=True,
                               optional=False),
        "recipe": _number(raw, "recipe", 1, 6, integer=True),
        "target_g": _number(raw, "target_g", 0, 100),
        "measured_g": _number(raw, "measured_g", 0, 100),
        "grind_s": _number(raw, "grind_s", 0, 120),
        "disc_mm": _number(raw, "disc_mm", 0, 5),
        "grinds_in_interval": _number(raw, "grinds_in_interval", 0, 1000, integer=True),
        "missed_grinds": _number(raw, "missed_grinds", 0, 1000, integer=True),
        "serial": _text(raw.get("serial"), 16),
        "status": _text(raw.get("status"), 16),
        "grinder_time": _text(raw.get("grinder_time"), 32),
    }
    if raw.get("aborted") is not None:
        grind["aborted"] = bool(raw.get("aborted"))
    return {k: v for k, v in grind.items() if v is not None}


def clean_status(raw: dict) -> dict:
    """The bridge's heartbeat: the grinder's identity and lifetime counters."""
    if not isinstance(raw, dict):
        raise ValueError("status must be an object")
    status = {
        "observed_utc": _epoch(raw, "observed_utc", optional=False),
        "serial": _text(raw.get("serial"), 16),
        "model": _text(raw.get("model"), 32),
        "wifi_version": _text(raw.get("wifi_version"), 16),
        "sw_version": _number(raw, "sw_version", 0, 100000, integer=True),
        "hw_version": _number(raw, "hw_version", 0, 1000, integer=True),
        "shots_total": _number(raw, "shots_total", 0, 10_000_000, integer=True),
        "kg_ground": _number(raw, "kg_ground", 0, 1_000_000),
        "errors": _number(raw, "errors", 0, 10_000_000, integer=True),
        "warnings": _number(raw, "warnings", 0, 10_000_000, integer=True),
        "restarts": _number(raw, "restarts", 0, 10_000_000, integer=True),
        "module_uptime_s": _number(raw, "module_uptime_s", 0, 10**9),
    }
    if raw.get("grinder_reachable") is not None:
        # Lets the page tell "bridge down" apart from "grinder switched off".
        status["grinder_reachable"] = bool(raw.get("grinder_reachable"))
    return {k: v for k, v in status.items() if v is not None}


def grind_key(grind: dict) -> str:
    """Idempotent: a re-sent grind overwrites itself rather than duplicating."""
    return f"grind#{int(grind['observed_utc'] * 1000):013d}#{grind['shots_total']}"


# --- storage ------------------------------------------------------------------------
#
# Validation and writing are separate passes: every field in a request is cleaned
# first, and only then is anything written, so a bad field cannot leave a half-applied
# request behind.

def clean_bag_list(bags) -> list[dict]:
    if not isinstance(bags, list):
        raise ValueError("bags must be a list")
    if len(bags) > MAX_BAGS:
        raise ValueError(f"at most {MAX_BAGS} bags")
    cleaned = [clean_bag(b) for b in bags]
    ids = [b["id"] for b in cleaned]
    if len(ids) != len(set(ids)):
        raise ValueError("bag ids must be unique")
    # At most one active bag; the newest opened_utc wins so a stale client cannot leave
    # two bags claiming the same shots.
    active = [b for b in cleaned if b.get("status") == "active"]
    if len(active) > 1:
        newest = max(active, key=lambda b: b.get("opened_utc", 0))
        for bag in active:
            if bag is not newest:
                bag["status"] = "finished"
                bag.setdefault("finished_utc", int(time.time()))
    return cleaned


def clean_grind_list(grinds) -> list[dict]:
    if not isinstance(grinds, list):
        raise ValueError("grinds must be a list")
    if len(grinds) > MAX_GRINDS_PER_REQUEST:
        raise ValueError(f"at most {MAX_GRINDS_PER_REQUEST} grinds per request")
    return [clean_grind(g) for g in grinds]


CLEANERS = {"bags": clean_bag_list, "targets": clean_targets,
            "grinds": clean_grind_list, "status": clean_status}


def write(kind: str, cleaned) -> dict:
    now = int(time.time())
    if kind == "bags":
        _table.put_item(Item=to_dynamo({"pk": PK, "sk": "bags", "bags": cleaned,
                                        "updated_utc": now}))
        return {"bags": cleaned}
    if kind == "targets":
        # Merged over what is stored, not written over it.
        #
        # Every field became optional when the time window arrived, and the page
        # now posts only the two bounds - so a full-item put silently deleted the
        # stored ratio on every single save. The advisor then fell back to a
        # hard-coded 2.0 that the owner had never chosen, which is the same class
        # of bug as the 28 second default: arithmetic against a number nobody
        # picked. A partial update has to merge or it is a delete in disguise.
        # Only the known target fields are carried forward, by name. A blanket
        # merge would also carry pk, sk, updated_utc and anything else that ever
        # landed on the item, and would hand DynamoDB's Decimals back to
        # to_dynamo, which JSON-encodes and cannot serialise them.
        stored = _table.get_item(Key={"pk": PK, "sk": "targets"}).get("Item") or {}
        merged = {}
        for field in TARGET_FIELDS:
            if field in cleaned:
                merged[field] = cleaned[field]
            elif stored.get(field) is not None:
                merged[field] = float(stored[field])
        _table.put_item(Item=to_dynamo({"pk": PK, "sk": "targets", **merged,
                                        "updated_utc": now}))
        return {"targets": merged}
    if kind == "grinds":
        for grind in cleaned:
            _table.put_item(Item=to_dynamo({"pk": PK, "sk": grind_key(grind), **grind}))
        return {"grinds_written": len(cleaned)}
    if kind == "status":
        _table.put_item(Item=to_dynamo({"pk": PK, "sk": "status", **cleaned,
                                        "received_utc": now}))
        return {"status": "ok"}
    raise ValueError(f"unknown kind {kind}")


def read_owner_state() -> dict:
    out: dict = {"bags": [], "targets": None}
    bags = _table.get_item(Key={"pk": PK, "sk": "bags"}).get("Item")
    if bags:
        out["bags"] = bags.get("bags", [])
    targets = _table.get_item(Key={"pk": PK, "sk": "targets"}).get("Item")
    if targets:
        # Whatever is actually stored, rather than a fixed pair of keys: the
        # window was invisible to a GET while this returned only ratio and
        # time_s, so the page could not show what it had just saved.
        out["targets"] = {field: float(targets[field]) for field in TARGET_FIELDS
                          if targets.get(field) is not None}
    return out


# --- entry point --------------------------------------------------------------------

def on_device_route(event) -> bool:
    """True when API Gateway matched the IAM-authorised device route.

    requestContext.routeKey is written by API Gateway after it matches a route,
    not by the caller, and that route is declared AuthorizationType: AWS_IAM. So
    arriving here at all is proof that API Gateway verified a SigV4 signature
    from a principal allowed execute-api:Invoke on this exact path, before any
    of this code ran. Nothing in the request body or headers can produce this.

    Checked on the route rather than on the path: rawPath is whatever the caller
    asked for, while routeKey is what the API resolved it to.
    """
    route = event.get("requestContext", {}).get("routeKey") or ""
    return route == DEVICE_ROUTE


def handler(event, _context=None):
    method = (event.get("requestContext", {}).get("http", {}).get("method")
              or event.get("httpMethod") or "").upper()

    if on_device_route(event):
        # No token and no distribution check on this path, and both omissions
        # are deliberate.
        #
        # The device cannot come through CloudFront: the /api/* origin request
        # policy forwards only Authorization and Content-Type, so x-amz-date and
        # x-amz-content-sha256 never reach the origin and the signature cannot
        # be reconstructed there. (SigV4 does also sign Host, and a distribution
        # may present the origin's domain - but that part is configuration, not
        # law, which is why the dropped headers are the reason given here.) It
        # calls execute-api directly instead. The origin
        # secret that keeps the owner's route behind the distribution therefore
        # cannot apply here - and nothing is weakened by that, because AWS_IAM
        # is a strictly stronger check than a shared secret in a header: the
        # signature is per request, derived from credentials that expire in
        # fifteen minutes, and cannot be replayed against the owner's route.
        #
        # The scope check below still applies unchanged, so a device that is
        # fully authenticated still cannot write bags or targets.
        caller = BRIDGE
        logger.info("accepted %s on the device route", method or "?")
    else:
        if not via_cloudfront(event):
            # Same opaque answer as a bad token: a direct caller learns nothing.
            # Logged because a run of these means someone found the execute-api URL.
            logger.warning("rejected %s: not via the distribution", method or "?")
            return _reply(403, {"error": "forbidden"})

        caller = who(event)
        if caller is None:
            # No detail to the caller: an unauthenticated one learns nothing about
            # what exists. Recorded here, though, since repeated failures are the
            # signature of someone guessing the token.
            logger.warning("rejected %s: no valid token", method or "?")
            return _reply(401, {"error": "unauthorised"})

    if method == "GET":
        if caller != OWNER:
            logger.warning("denied GET to %s: owner scope required", caller)
            return _reply(403, {"error": "forbidden"})
        return _reply(200, read_owner_state())

    if method != "POST":
        return _reply(405, {"error": "method not allowed"})

    body = event.get("body") or ""
    if len(body.encode("utf-8", "ignore")) > MAX_BODY_BYTES:
        return _reply(413, {"error": "body too large"})
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        return _reply(400, {"error": "body must be JSON"})
    if not isinstance(payload, dict) or not payload:
        return _reply(400, {"error": "body must be a non-empty JSON object"})

    unknown = set(payload) - set(CLEANERS)
    if unknown:
        return _reply(400, {"error": f"unexpected field(s): {', '.join(sorted(unknown))}"})
    outside = set(payload) - SCOPES[caller]
    if outside:
        # A caller reaching outside its scope is the interesting case: the
        # bridge trying to write bags or targets means its token was taken.
        logger.warning("denied %s by %s: outside scope: %s",
                       method, caller, ",".join(sorted(outside)))
        return _reply(403, {"error": f"not permitted: {', '.join(sorted(outside))}"})

    try:
        cleaned = {kind: CLEANERS[kind](payload[kind]) for kind in payload}
    except ValueError as exc:
        return _reply(400, {"error": str(exc)})

    result: dict = {}
    for kind in ("bags", "targets", "grinds", "status"):
        if kind in cleaned:
            result.update(write(kind, cleaned[kind]))
    # The attributable record of a mutation: who, and which collections. Counts
    # rather than contents, so nothing sensitive lands in the log.
    logger.info("accepted POST by %s: %s", caller,
                ",".join(f"{k}={len(cleaned[k]) if isinstance(cleaned[k], list) else 1}"
                         for k in sorted(cleaned)))
    return _reply(200, result)
