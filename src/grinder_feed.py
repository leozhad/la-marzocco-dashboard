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
HISTORY_DAYS = 60
RECENT_GRINDS_SHOWN = 12
BRIDGE_STALE_AFTER_S = 30 * 60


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

    def since(self, prefix: str, since_key: str) -> list[dict]:
        """All items under a prefix from since_key onward, oldest first, paginated."""
        from boto3.dynamodb.conditions import Key  # noqa: PLC0415

        cond = Key("pk").eq(self.pk) & Key("sk").between(since_key, f"{prefix}~")
        items, kwargs = [], {"KeyConditionExpression": cond}
        while True:
            page = self.table.query(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return [plain(i) for i in items]
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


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


def load(store, shot_store, now: float) -> dict:
    since_ms = int((now - HISTORY_DAYS * 86400) * 1000)
    return {
        "bags": store.get("bags").get("bags", []),
        "targets": store.get("targets"),
        "status": store.get("status"),
        "grinds": store.since("grind#", f"grind#{since_ms:013d}"),
        "shots": shot_store.since("shot#", shot_key(since_ms)),
    }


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
    targets = {"ratio": 2.0, "time_s": 28.0}
    chosen = {"ratio": False, "time_s": False}
    stored = state.get("targets") or {}
    for key in ("ratio", "time_s"):
        if stored.get(key):
            targets[key] = float(stored[key])
            chosen[key] = True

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
    advice = advisor.advise(samples, target_ratio=targets["ratio"],
                            target_time_s=targets["time_s"])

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
        # Which targets are the owner's choice and which are this module's
        # fallback. The page says so rather than presenting both as settled.
        "targets_chosen": chosen,
        "advice": advice.as_dict(),
    }
    return {k: v for k, v in section.items() if v is not None}


def attach(machine_data: dict, store=None, shot_store=None,
           now: float | None = None) -> dict:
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
        machine_data["grinder"] = build_section(load(store, shot_store, now), now)
    except Exception:  # noqa: BLE001
        # Log the detail; publish only that it is unavailable. data.json is public.
        logger.exception("could not build the grinder section")
        machine_data["grinder"] = {"available": False}
    return machine_data
