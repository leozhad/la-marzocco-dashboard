"""Grinder data for the dashboard: shot history, grinds, bags, and grind advice.

Called by the collector after it has fetched the La Marzocco data. Two jobs, deliberately
separated by the feature flag:

1. **Always**: persist every espresso shot the machine reports. The La Marzocco cloud
   only ever exposes the five most recent, so without this there is no shot history to
   learn from. It starts accumulating the day this is deployed, before the grinder bridge
   exists, so the advisor has history waiting for it.

2. **Only when GRINDER_FEATURE_ENABLED is true**: read grinds, bags, targets and the
   bridge's status, compute the grind suggestion, and publish a `grinder` section into
   data.json. With the flag off the page shows nothing grinder-related at all.

NOTHING HERE MAY BREAK THE DASHBOARD. Every entry point catches its own failures, logs
them, and degrades: a DynamoDB outage costs the grinder section, never the page.
"""

from __future__ import annotations

import logging
import os
import time
from decimal import Decimal

import advisor

logger = logging.getLogger(__name__)

PK = "espresso"        # bags, targets, grinds, status: written by the API
# Shot history gets its own partition key so IAM can confine the collector's writes to
# it (dynamodb:LeadingKeys). The collector can then never overwrite bags or targets.
SHOTS_PK = "shots"
# Machine state the collector observes rather than the owner authoring: at present
# the scale's dose setting, remembered so it survives the scale sleeping.
#
# Its own partition for the same reason shots have one. The collector's PutItem
# is conditioned on dynamodb:LeadingKeys, and the first version of this cache
# wrote to the espresso partition - which the collector is denied - so every
# write failed with AccessDenied into a swallowed exception and the cache never
# existed. Widening the condition to cover espresso would have "fixed" it by
# letting the collector overwrite bags and targets, which is precisely what that
# condition is there to prevent. A partition the collector already owns is the
# answer, not a wider grant.
MACHINE_PK = "machine"
HISTORY_DAYS = 60
RECENT_GRINDS_SHOWN = 12
BRIDGE_STALE_AFTER_S = 30 * 60
# Hard cap on grind rows pulled into memory on every collector run. The feature
# is a 60-day advisor for a single household's shots, so a few thousand is more
# than any legitimate owner produces; a compromised bridge can write about 250
# grinds/s under the stage throttle, which would otherwise read 1M+ items into
# memory on every later run and kill the Lambda inside attach(). Capping the
# load keeps attach() bounded regardless of what is stored.
MAX_GRINDS_LOADED = 2000


def feature_enabled() -> bool:
    return os.environ.get("GRINDER_FEATURE_ENABLED", "false").strip().lower() == "true"


def plain(value):
    """DynamoDB returns Decimal for every number; turn them back into int/float."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def to_dynamo(value):
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_dynamo(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [to_dynamo(v) for v in value]
    return value


def shot_key(time_ms: int) -> str:
    return f"shot#{int(time_ms):013d}"


class Store:
    """The four operations this module needs, over one DynamoDB table.

    A thin adapter so the logic can be tested against a dict instead of a fake of
    boto3's condition-expression objects.
    """

    def __init__(self, table, pk: str = PK):
        self.table = table
        self.pk = pk

    def get(self, sk: str) -> dict:
        return plain(self.table.get_item(Key={"pk": self.pk, "sk": sk}).get("Item") or {})

    def put(self, item: dict) -> None:
        self.table.put_item(Item=to_dynamo({"pk": self.pk, **item}))

    def newest(self, prefix: str) -> dict | None:
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415 - lazy

        page = self.table.query(
            KeyConditionExpression=Key("pk").eq(self.pk) & Key("sk").begins_with(prefix),
            ScanIndexForward=False, Limit=1)
        items = page.get("Items", [])
        return plain(items[0]) if items else None

    def since(self, prefix: str, since_key: str, *, limit: int | None = None,
              newest_first: bool = False) -> list[dict]:
        """All items under a prefix from since_key onward, oldest first, paginated.

        ``limit`` caps the total number of items returned across pages. Combined
        with ``newest_first=True`` (which asks DynamoDB for the newest items by
        sort key first) the caller gets at most ``limit`` of the most recent
        items; the returned list is still oldest-first so downstream code is
        unchanged. Without those options behaviour is as before.
        """
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415

        cond = Key("pk").eq(self.pk) & Key("sk").between(since_key, f"{prefix}~")
        kwargs: dict = {"KeyConditionExpression": cond}
        if newest_first:
            kwargs["ScanIndexForward"] = False
        items: list = []
        while True:
            remaining = None if limit is None else limit - len(items)
            if remaining is not None:
                if remaining <= 0:
                    break
                kwargs["Limit"] = remaining
            page = self.table.query(**kwargs)
            items.extend(page.get("Items", []))
            if limit is not None and len(items) >= limit:
                items = items[:limit]
                break
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        if newest_first:
            items.reverse()
        return [plain(i) for i in items]


def persist_shots(store, recent_shots: list[dict]) -> int:
    """Write shots not seen before. Returns how many were new.

    Reads the newest stored shot first and writes only shots after it, so the steady
    state is one small Query per collection rather than five writes.
    """
    if not recent_shots:
        return 0
    newest = store.newest("shot#")
    newest_ms = int(newest.get("time", 0)) if newest else 0
    written = 0
    for shot in sorted(recent_shots, key=lambda s: s.get("time") or 0):
        t = shot.get("time")
        if not isinstance(t, (int, float)) or t <= newest_ms:
            continue
        store.put({"sk": shot_key(int(t)), **{k: shot.get(k) for k in (
            "time", "extraction_seconds", "dose_value", "dose_mode", "dose_index",
            "target_temperature_f")}})
        written += 1
    return written


def load(store, shot_store, now: float, machine_store=None) -> dict:
    since_ms = int((now - HISTORY_DAYS * 86400) * 1000)
    # Cap the grind load to the most recent MAX_GRINDS_LOADED. A compromised
    # bridge can plant arbitrarily many rows inside the 60-day window; without
    # this cap load() would read every one into memory (plus plain() copies)
    # and the collector Lambda would OOM or time out inside attach().
    # newest_first asks DynamoDB for the newest items first so we keep the most
    # recent ones under the cap; .since() reverses so callers still get oldest
    # first.
    try:
        grinds = store.since("grind#", f"grind#{since_ms:013d}",
                             limit=MAX_GRINDS_LOADED, newest_first=True)
    except TypeError:
        # A test or alternate Store adapter without the new kwargs: fall back to
        # the plain signature and keep behaviour.
        grinds = store.since("grind#", f"grind#{since_ms:013d}")
        if len(grinds) > MAX_GRINDS_LOADED:
            grinds = grinds[-MAX_GRINDS_LOADED:]
    return {
        "bags": store.get("bags").get("bags", []),
        "targets": store.get("targets"),
        # Last seen scale dose, so the target survives the scale sleeping.
        # From the collector's own partition: see MACHINE_PK.
        "scale_cache": machine_store.get("scale") if machine_store else None,
        "status": store.get("status"),
        "grinds": grinds,
        "shots": shot_store.since("shot#", shot_key(since_ms)),
    }


# The time window the owner dials in to, when they have not said otherwise.
# 30 to 36 seconds for a 1:2, which is what they actually aim for; a window
# rather than a point because anywhere inside it is correct.
DEFAULT_TIME_MIN_S = 30.0
DEFAULT_TIME_MAX_S = 36.0

# Which dose the machine reports as selected, mapped to the field holding it.
# The machine says "Dose1"/"Dose2" in dose_mode and carries both values, so the
# target follows whichever is actually selected rather than being pinned to one.
DOSE_FIELDS = {"Dose1": "dose_1", "Dose2": "dose_2"}


def read_scale_dose(brewing: dict | None, cached: dict | None) -> dict:
    """The yield target from the scale's own dose setting, surviving sleep.

    Returns what the page needs to explain itself: the target, which dose it came
    from, both configured doses, and whether the reading is live or remembered.

    The scale powers down on its own after a few minutes, and when it does the
    machine stops reporting the brewing block - so a target read straight from
    it would vanish several times a day and the advice would silently fall back
    to a ratio guess. The last reading is therefore remembered and reused. That
    is sound rather than a fudge: the dose setting is a configuration the owner
    changes deliberately on the scale, not a measurement that goes stale, so the
    remembered value is still the right target while the scale sleeps.

    Everything is optional. A machine with no scale, a first run with nothing
    cached, or a malformed block all return no target, and the caller falls back
    to the ratio - which is why nothing here raises.
    """
    live = brewing if isinstance(brewing, dict) else {}
    mode = live.get("dose_mode")
    field = DOSE_FIELDS.get(mode) if isinstance(mode, str) else None

    def _positive(value):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        # A zero or negative dose is not a target; it is a reading to ignore.
        return number if number > 0 else None

    doses = {name: _positive(live.get(key)) for name, key in DOSE_FIELDS.items()}
    target = _positive(live.get(field)) if field else None

    if target is not None:
        return {
            "target_yield_g": target,
            "source": "scale",
            "active_dose": mode,
            "doses": {k: v for k, v in doses.items() if v is not None},
            "live": True,
        }

    # Nothing usable live: fall back to what was last seen, if anything.
    remembered = cached if isinstance(cached, dict) else {}
    target = _positive(remembered.get("target_yield_g"))
    if target is None:
        return {"target_yield_g": None, "source": None, "live": False}
    return {
        "target_yield_g": target,
        "source": "scale_cached",
        "active_dose": remembered.get("active_dose"),
        "doses": remembered.get("doses") or {},
        "live": False,
        "cached_utc": remembered.get("cached_utc"),
    }


def remember_scale_dose(store, scale: dict | None, now: float) -> None:
    """Persist a live scale reading so it outlives the scale going to sleep.

    Only a live reading is written. Writing a cached one back would refresh
    cached_utc on every render and make a reading from last week look current,
    which is the one thing the timestamp exists to prevent.

    Writes only on change, because this runs every five minutes and the dose
    setting changes a few times a year. Best-effort by design: the advice is
    already assembled by the time this is called, so a failure here must not
    cost the page - it only means the cache is staler than it could be.
    """
    # No store is a legitimate state, not an error: a caller that passed only the
    # two stores it needed should not produce a logged exception every render.
    if store is None:
        return
    if not scale or not scale.get("live") or not scale.get("target_yield_g"):
        return
    record = {
        "target_yield_g": scale["target_yield_g"],
        "active_dose": scale.get("active_dose"),
        "doses": scale.get("doses") or {},
        "cached_utc": int(now),
    }
    try:
        previous = store.get("scale") or {}
        same = (previous.get("target_yield_g") == record["target_yield_g"]
                and previous.get("active_dose") == record["active_dose"]
                and (previous.get("doses") or {}) == record["doses"])
        if same:
            return
        store.put({"sk": "scale", **record})
        logger.info("remembered the scale dose: %s = %.1f g",
                    record["active_dose"], record["target_yield_g"])
    except Exception:  # noqa: BLE001
        logger.exception("could not remember the scale dose")


def build_section(state: dict, now: float) -> dict:
    """Assemble the public `grinder` section from stored state. Pure; easy to test."""
    bags = state.get("bags") or []
    # These two numbers decide every piece of advice below, so the payload says
    # which of them the owner actually chose.
    #
    # They were indistinguishable before, and that hid a real problem: nobody
    # had ever saved a target, so the advice was measured against a 28 s default
    # written here. Shots were running about 37 s, so the page confidently said
    # "go coarser" - correct arithmetic against a number the owner had never
    # seen, let alone agreed to. A default is a fine starting point; a default
    # that cannot be told apart from a decision is not.
    #
    # Deliberately NOT derived from the shot history, tempting as that is. A
    # target taken from recent measured flow equals the observed flow by
    # construction, so the implied change collapses to zero and the advisor goes
    # quiet for good - it would always report on_target however the grind was
    # set. The target has to be a thing being aimed at, not a mirror of where the
    # grind already is.
    targets = {"ratio": 2.0, "time_s": 28.0,
               "time_min_s": DEFAULT_TIME_MIN_S, "time_max_s": DEFAULT_TIME_MAX_S}
    chosen = {"ratio": False, "time_s": False,
              "time_min_s": False, "time_max_s": False}
    stored = state.get("targets") or {}
    for key in ("ratio", "time_s", "time_min_s", "time_max_s"):
        if stored.get(key):
            targets[key] = float(stored[key])
            chosen[key] = True

    # How much should come out, and where that number came from.
    #
    # The scale is the authority: it is what actually stops the shot, so its dose
    # setting is the target rather than something inferred from a ratio. The
    # ratio becomes a derived display value - yield over the dose the grinder
    # weighed - which is one fewer number to keep in sync with reality.
    #
    # The scale sleeps on its own after a while, and the dashboard has to keep
    # working when it does, so the last reading is remembered. A cached dose is
    # the same dose: it only changes when the owner changes it on the scale, not
    # when the scale powers down.
    scale = read_scale_dose(state.get("brewing"), state.get("scale_cache"))
    if scale.get("target_yield_g"):
        targets["yield_g"] = scale["target_yield_g"]
        targets["yield_source"] = scale["source"]

    grinds = sorted(state.get("grinds") or [], key=lambda g: g["observed_utc"])
    # Stamp the bag that was in the grinder at the time, so the page need not
    # re-derive the timeline.
    for g in grinds:
        bag = advisor.active_bag_at(bags, g["observed_utc"])
        if bag:
            g["bag"] = bag.get("id")
            g["days_off_roast"] = advisor.days_off_roast(bag, g["observed_utc"])

    samples = advisor.join_shots(grinds, state.get("shots") or [],
                                 bag_changes=advisor.bag_change_times(bags))
    advisor.annotate_bags(samples, bags)
    advice = advisor.advise(
        samples,
        target_ratio=targets["ratio"],
        target_time_s=targets["time_s"],
        target_yield_g=targets.get("yield_g"),
        time_min_s=targets["time_min_s"],
        time_max_s=targets["time_max_s"],
        # So a caveat names the coffee rather than its storage key.
        bag_names=advisor.bag_labels(bags),
    )

    weighed = [g for g in grinds if g.get("measured_g") and g.get("target_g")]
    within = sum(1 for g in weighed if abs(g["measured_g"] - g["target_g"]) <= 0.2)

    status = state.get("status") or {}
    seen = status.get("observed_utc")
    section = {
        "available": True,
        "model": status.get("model"),
        "serial": status.get("serial"),
        "sw_version": status.get("sw_version"),
        "hw_version": status.get("hw_version"),
        "shots_total": status.get("shots_total"),
        "kg_ground": status.get("kg_ground"),
        "errors": status.get("errors"),
        "warnings": status.get("warnings"),
        "bridge_last_seen_utc": seen,
        "bridge_online": bool(seen and now - seen < BRIDGE_STALE_AFTER_S),
        "grinder_reachable": status.get("grinder_reachable"),
        "grinds_in_window": len(grinds),
        "window_days": HISTORY_DAYS,
        "dose_within_02g_pct": round(100 * within / len(weighed)) if weighed else None,
        "recent_grinds": list(reversed(grinds))[:RECENT_GRINDS_SHOWN],
        "bags": bags,
        "targets": targets,
        "scale": scale,
        # Which targets are the owner's choice and which are this module's
        # fallback. The page says so rather than presenting both as settled.
        "targets_chosen": chosen,
        "advice": advice.as_dict(),
    }
    return {k: v for k, v in section.items() if v is not None}


def attach(machine_data: dict, store=None, shot_store=None,
           now: float | None = None, machine_store=None) -> dict:
    """Add the grinder section when the flag is on. Never raises.

    With the flag off nothing is added to the published snapshot at all, not even a
    features key: an absent key is how the page knows the feature is off.
    """
    now = now or time.time()
    enabled = feature_enabled()
    if enabled:
        machine_data["features"] = {"grinder": True}

    table_name = os.environ.get("LOG_TABLE_NAME")
    if (store is None or shot_store is None) and table_name:
        try:
            import boto3  # noqa: PLC0415

            table = boto3.resource("dynamodb").Table(table_name)
            store = store or Store(table, PK)
            shot_store = shot_store or Store(table, SHOTS_PK)
            machine_store = machine_store or Store(table, MACHINE_PK)
        except Exception:  # noqa: BLE001
            logger.exception("could not open the espresso log table")
    if store is None or shot_store is None:
        if enabled:
            machine_data["grinder"] = {"available": False}
        return machine_data

    try:
        new = persist_shots(shot_store, machine_data.get("recent_shots") or [])
        if new:
            logger.info("persisted %d new shot(s) to history", new)
    except Exception:  # noqa: BLE001 - history is best-effort; never break the page
        logger.exception("could not persist shot history")

    if not enabled:
        return machine_data

    try:
        state = load(store, shot_store, now, machine_store)
        # The scale's dose setting lives on the machine, not in the log, so it
        # arrives with the rest of the machine data rather than from the store.
        state["brewing"] = machine_data.get("brewing")
        section = build_section(state, now)
        machine_data["grinder"] = section
        remember_scale_dose(machine_store, section.get("scale"), now)
    except Exception:  # noqa: BLE001
        # Log the detail; publish only that it is unavailable. data.json is public.
        logger.exception("could not build the grinder section")
        machine_data["grinder"] = {"available": False}
    return machine_data
