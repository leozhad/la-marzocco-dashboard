"""Tests for the espresso log write API.

This is the only writable path on an otherwise static public site, so the tests that
matter are the rejections: bad tokens, unknown fields, out-of-range values and
oversized bodies must not reach the table.

boto3 is stubbed before import so these run without AWS credentials or network.
"""
import importlib
import json
import logging
import os
import sys
import time
import unittest
from decimal import Decimal
from unittest import mock

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
sys.path.insert(0, SRC)

TOKEN = "test-token-abcdefghijklmnop"
BRIDGE_TOKEN = "bridge-token-qrstuvwxyz0123"
ORIGIN = "origin-verify-value-0987654321"


def _reject_floats(value, path="Item"):
    """Mirror boto3: the DynamoDB resource raises TypeError on any Python float."""
    if isinstance(value, float):
        raise TypeError(f"Float types are not supported. Use Decimal types instead. ({path})")
    if isinstance(value, dict):
        for k, v in value.items():
            _reject_floats(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _reject_floats(v, f"{path}[{i}]")


class FakeTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item):  # noqa: N803 - boto3 casing
        _reject_floats(Item)
        self.items[(Item["pk"], Item["sk"])] = Item

    def get_item(self, Key):  # noqa: N803
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}


ORIGIN_SECRET_NAME = "o"


def load_module(origin=ORIGIN, origin_secret_raises=False):
    """Import log_api with boto3 replaced by stubs."""
    table = FakeTable()
    fake_resource = mock.Mock()
    fake_resource.Table.return_value = table
    fake_secrets = mock.Mock()

    def _get_secret_value(SecretId):  # noqa: N803
        if SecretId == ORIGIN_SECRET_NAME:
            if origin_secret_raises:
                raise RuntimeError("secrets manager is unavailable")
            # The real secret holds the value on its own, not wrapped in the
            # JSON envelope the tokens use.
            return {"SecretString": origin}
        return {"SecretString": json.dumps(
            {"token": BRIDGE_TOKEN if SecretId == "b" else TOKEN})}

    fake_secrets.get_secret_value.side_effect = _get_secret_value
    fake_boto3 = mock.Mock()
    fake_boto3.resource.return_value = fake_resource
    fake_boto3.client.return_value = fake_secrets

    # An empty name is what the template renders while the grinder feature flag
    # is off, so it has to behave like an unconfigured deploy: refuse.
    env = {"TABLE_NAME": "t", "TOKEN_SECRET_NAME": "s", "BRIDGE_TOKEN_SECRET_NAME": "b",
           "ORIGIN_VERIFY_SECRET_NAME": ORIGIN_SECRET_NAME if origin else ""}
    with mock.patch.dict(sys.modules, {"boto3": fake_boto3}), \
         mock.patch.dict(os.environ, env):
        sys.modules.pop("log_api", None)
        module = importlib.import_module("log_api")
    return module, table


def request(method, body=None, token: str | None = TOKEN, origin: str | None = ORIGIN,
            route: str | None = None):
    event = {"requestContext": {"http": {"method": method}}, "headers": {}}
    if route is not None:
        event["requestContext"]["routeKey"] = route
    if origin is not None:
        event["headers"]["x-origin-verify"] = origin
    if token is not None:
        event["headers"]["authorization"] = f"Bearer {token}"
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    return event


def device_request(method, body=None):
    """A request as the bridge now makes one: signed, so no token and no origin.

    The bridge had a bearer token until the device certificate replaced it. These
    tests used to send that token; they now arrive on the IAM-authorised route
    instead, which is the only way to be the bridge. Deliberately passing neither
    a token nor an origin header, because a signed request has neither - it goes
    straight to execute-api, since the /api/* origin request policy forwards only
    Authorization and Content-Type and so strips the x-amz-* headers a signature
    needs.
    """
    return request(method, body, token=None, origin=None,
                   route="POST /api/device")


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def test_missing_token_is_rejected(self):
        r = self.api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}, token=None))
        self.assertEqual(r["statusCode"], 401)
        self.assertEqual(self.table.items, {})

    def test_wrong_token_is_rejected(self):
        r = self.api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}, token="nope"))
        self.assertEqual(r["statusCode"], 401)
        self.assertEqual(self.table.items, {})

    def test_rejection_leaks_nothing(self):
        body = json.loads(self.api.handler(request("GET", token="nope"))["body"])
        self.assertEqual(body, {"error": "unauthorised"})

    def test_bare_token_without_bearer_prefix_works(self):
        event = {"requestContext": {"http": {"method": "GET"}},
                 "headers": {"authorization": TOKEN, "x-origin-verify": ORIGIN}}
        self.assertEqual(self.api.handler(event)["statusCode"], 200)

    def test_header_casing_is_ignored(self):
        event = {"requestContext": {"http": {"method": "GET"}},
                 "headers": {"Authorization": f"Bearer {TOKEN}", "X-Origin-Verify": ORIGIN}}
        self.assertEqual(self.api.handler(event)["statusCode"], 200)

    def test_other_methods_are_refused(self):
        self.assertEqual(self.api.handler(request("DELETE"))["statusCode"], 405)


class BodyTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def test_oversized_body_is_refused_before_parsing(self):
        # Checked on raw length, so a huge payload never reaches the JSON parser.
        r = self.api.handler(request("POST", "x" * (200 * 1024)))
        self.assertEqual(r["statusCode"], 413)

    def test_non_json_is_refused(self):
        self.assertEqual(self.api.handler(request("POST", "not json"))["statusCode"], 400)

    def test_json_array_is_refused(self):
        self.assertEqual(self.api.handler(request("POST", "[1,2,3]"))["statusCode"], 400)

    def test_unknown_fields_are_refused_not_stored(self):
        # The table must not become general-purpose storage.
        r = self.api.handler(request("POST", {"bags": [], "evil": {"a": 1}}))
        self.assertEqual(r["statusCode"], 400)
        self.assertIn("evil", json.loads(r["body"])["error"])
        self.assertEqual(self.table.items, {})

    def test_empty_body_is_refused(self):
        self.assertEqual(self.api.handler(request("POST", {}))["statusCode"], 400)


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def test_valid_targets_are_stored(self):
        r = self.api.handler(request("POST", {"targets": {"ratio": 2.2, "time_s": 30}}))
        self.assertEqual(r["statusCode"], 200)
        # Stored as Decimal, which is what DynamoDB requires.
        self.assertEqual(self.table.items[("espresso", "targets")]["ratio"], Decimal("2.2"))

    def test_absurd_ratio_is_refused(self):
        for ratio in (0, 0.1, 99, -2):
            r = self.api.handler(request("POST", {"targets": {"ratio": ratio, "time_s": 28}}))
            self.assertEqual(r["statusCode"], 400, ratio)

    def test_absurd_time_is_refused(self):
        for seconds in (0, 1, 500, -10):
            r = self.api.handler(request("POST", {"targets": {"ratio": 2, "time_s": seconds}}))
            self.assertEqual(r["statusCode"], 400, seconds)

    def test_non_numeric_is_refused(self):
        r = self.api.handler(request("POST", {"targets": {"ratio": "two", "time_s": 28}}))
        self.assertEqual(r["statusCode"], 400)


class BagTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def post(self, bags):
        return self.api.handler(request("POST", {"bags": bags}))

    def test_a_bag_is_stored_and_given_an_id(self):
        r = self.post([{"name": "Sey Ethiopia"}])
        self.assertEqual(r["statusCode"], 200)
        stored = json.loads(r["body"])["bags"][0]
        self.assertTrue(stored["id"].startswith("bag-"))
        self.assertEqual(stored["status"], "on_deck")

    def test_nameless_bag_is_refused(self):
        self.assertEqual(self.post([{"roaster": "Sey"}])["statusCode"], 400)

    def test_unknown_fields_are_dropped_not_stored(self):
        r = self.post([{"name": "x", "tracking_pixel": "http://evil"}])
        self.assertEqual(r["statusCode"], 200)
        self.assertNotIn("tracking_pixel", json.loads(r["body"])["bags"][0])

    def test_overlong_values_are_refused(self):
        self.assertEqual(self.post([{"name": "x" * 500}])["statusCode"], 400)

    def test_bad_status_is_refused(self):
        self.assertEqual(self.post([{"name": "x", "status": "drinking"}])["statusCode"], 400)

    def test_malformed_roast_date_is_refused(self):
        for bad in ("5/11/2026", "2026-13-01", "yesterday", "2026-02-30"):
            self.assertEqual(self.post([{"name": "x", "roast_date": bad}])["statusCode"],
                             400, bad)

    def test_nonsense_timestamp_is_refused(self):
        # A bad opened_utc silently corrupts bag attribution, which everything
        # downstream depends on.
        for bad in (0, 1, 99999999999, time.time() + 86400 * 30):
            self.assertEqual(
                self.post([{"name": "x", "opened_utc": bad}])["statusCode"], 400, bad)

    def test_active_bag_gets_an_opened_time(self):
        r = self.post([{"name": "x", "status": "active"}])
        self.assertIn("opened_utc", json.loads(r["body"])["bags"][0])

    def test_only_one_bag_can_be_active(self):
        now = int(time.time())
        r = self.post([
            {"name": "older", "status": "active", "opened_utc": now - 1000},
            {"name": "newer", "status": "active", "opened_utc": now - 10},
        ])
        bags = json.loads(r["body"])["bags"]
        active = [b for b in bags if b["status"] == "active"]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["name"], "newer")

    def test_too_many_bags_is_refused_on_count(self):
        # Many SMALL bags must hit the count cap, not the size cap: the body limit is
        # set above the count limit on purpose, so that a growing bag list fails with
        # a clear error rather than silently becoming unwritable.
        r = self.post([{"name": f"bag {i}"} for i in range(400)])
        self.assertEqual(r["statusCode"], 400)
        self.assertIn("at most", json.loads(r["body"])["error"])

    def test_a_realistic_multi_year_bag_list_still_fits(self):
        # One bag a week for three years, with full metadata.
        bags = [{"name": f"Some Roaster Single Origin {i}", "roaster": "Some Roaster",
                 "roast_date": "2026-11-05", "notes": "washed, floral, stone fruit"}
                for i in range(156)]
        r = self.post(bags)
        self.assertEqual(r["statusCode"], 200)
        self.assertEqual(len(json.loads(r["body"])["bags"]), 156)

    def test_bags_must_be_a_list(self):
        self.assertEqual(self.api.handler(
            request("POST", {"bags": {"name": "x"}}))["statusCode"], 400)

    def test_round_trip_through_get(self):
        self.post([{"name": "Sey Ethiopia", "roast_date": "2026-11-05"}])
        self.api.handler(request("POST", {"targets": {"ratio": 2.1, "time_s": 29}}))
        body = json.loads(self.api.handler(request("GET"))["body"])
        self.assertEqual(body["bags"][0]["name"], "Sey Ethiopia")
        self.assertEqual(body["targets"], {"ratio": 2.1, "time_s": 29.0,
                                           "time_min_s": 29.0, "time_max_s": 29.0})

    def test_responses_are_not_cacheable(self):
        r = self.post([{"name": "x"}])
        self.assertEqual(r["headers"]["cache-control"], "no-store")



GRIND = {"observed_utc": 1794194655.2, "source": "shotlog", "shots_total": 2229,
         "recipe": 1, "target_g": 18.0, "measured_g": 17.48, "grind_s": 3.706,
         "disc_mm": 0.026, "serial": "240207042"}


class FloatTests(unittest.TestCase):
    """boto3 refuses floats. Every write path must convert them."""

    def setUp(self):
        self.api, self.table = load_module()

    def test_targets_with_floats_are_storable(self):
        r = self.api.handler(request("POST", {"targets": {"ratio": 2.15, "time_s": 28.5}}))
        self.assertEqual(r["statusCode"], 200)

    def test_grinds_with_floats_are_storable(self):
        r = self.api.handler(device_request("POST", {"grinds": [GRIND]}))
        self.assertEqual(r["statusCode"], 200)

    def test_get_returns_plain_numbers(self):
        self.api.handler(request("POST", {"targets": {"ratio": 2.15, "time_s": 28.5}}))
        body = json.loads(self.api.handler(request("GET"))["body"])
        self.assertEqual(body["targets"], {"ratio": 2.15, "time_s": 28.5,
                                           "time_min_s": 28.5, "time_max_s": 28.5})


class ScopeTests(unittest.TestCase):
    """The bridge token and the owner token can each do only their own job."""

    def setUp(self):
        self.api, self.table = load_module()

    def test_bridge_can_write_grinds(self):
        r = self.api.handler(device_request("POST", {"grinds": [GRIND]}))
        self.assertEqual(r["statusCode"], 200)
        self.assertEqual(json.loads(r["body"])["grinds_written"], 1)

    def test_bridge_cannot_touch_bags_or_targets(self):
        for body in ({"bags": [{"name": "x"}]}, {"targets": {"ratio": 2, "time_s": 28}}):
            r = self.api.handler(device_request("POST", body))
            self.assertEqual(r["statusCode"], 403, body)
        self.assertEqual(self.table.items, {})

    def test_bridge_cannot_read_owner_state(self):
        self.assertEqual(self.api.handler(device_request("GET"))["statusCode"], 403)

    def test_owner_cannot_forge_grinds(self):
        r = self.api.handler(request("POST", {"grinds": [GRIND]}))
        self.assertEqual(r["statusCode"], 403)
        self.assertEqual(self.table.items, {})

    def test_mixed_request_is_refused_entirely(self):
        # One permitted and one forbidden field: nothing at all may be written.
        r = self.api.handler(device_request("POST", {"grinds": [GRIND], "bags": [{"name": "x"}]}))
        self.assertEqual(r["statusCode"], 403)
        self.assertEqual(self.table.items, {})


class GrindTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def post(self, grinds):
        return self.api.handler(device_request("POST", {"grinds": grinds}))

    def test_resending_a_grind_overwrites_rather_than_duplicates(self):
        self.post([GRIND]); self.post([GRIND])
        keys = [k for k in self.table.items if k[1].startswith("grind#")]
        self.assertEqual(len(keys), 1)

    def test_grind_keys_sort_chronologically(self):
        early = dict(GRIND, observed_utc=1794000000.0, shots_total=2000)
        late = dict(GRIND, observed_utc=1794194655.2, shots_total=2229)
        self.post([late, early])
        keys = sorted(k[1] for k in self.table.items)
        self.assertTrue(keys[0].startswith("grind#1794000000000"))

    def test_unknown_fields_inside_a_grind_are_dropped(self):
        self.post([dict(GRIND, injected="<script>")])
        stored = next(v for k, v in self.table.items.items() if k[1].startswith("grind#"))
        self.assertNotIn("injected", stored)

    def test_out_of_range_values_are_refused(self):
        for bad in ({"measured_g": 500}, {"disc_mm": -1}, {"recipe": 9},
                    {"source": "made-up"}, {"observed_utc": 5}, {"shots_total": -3}):
            r = self.post([dict(GRIND, **bad)])
            self.assertEqual(r["statusCode"], 400, bad)
        self.assertEqual(self.table.items, {})

    def test_one_bad_grind_writes_none_of_the_batch(self):
        r = self.post([GRIND, dict(GRIND, measured_g="heavy")])
        self.assertEqual(r["statusCode"], 400)
        self.assertEqual(self.table.items, {})

    def test_batch_size_is_capped(self):
        many = [dict(GRIND, shots_total=i) for i in range(60)]
        self.assertEqual(self.post(many)["statusCode"], 400)

    def test_unweighed_grind_is_accepted(self):
        # ~7% of real grinds never settle a weight; that is data, not an error.
        g = {k: v for k, v in GRIND.items() if k != "measured_g"}
        self.assertEqual(self.post([g])["statusCode"], 200)

    def test_booleans_are_not_numbers(self):
        self.assertEqual(self.post([dict(GRIND, recipe=True)])["statusCode"], 400)


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.api, self.table = load_module()

    def test_heartbeat_is_stored(self):
        status = {"observed_utc": time.time(), "serial": "240207042", "model": "E65S GbW",
                  "sw_version": 300, "hw_version": 4, "shots_total": 2229,
                  "kg_ground": 42.58, "errors": 0, "warnings": 0, "restarts": 87}
        r = self.api.handler(device_request("POST", {"status": status}))
        self.assertEqual(r["statusCode"], 200)
        self.assertIn(("espresso", "status"), self.table.items)

    def test_heartbeat_needs_a_time(self):
        r = self.api.handler(device_request("POST", {"status": {"serial": "x"}}))
        self.assertEqual(r["statusCode"], 400)


class DuplicateIdTests(unittest.TestCase):
    def test_duplicate_bag_ids_are_refused(self):
        api, table = load_module()
        r = api.handler(request("POST", {"bags": [{"id": "a", "name": "x"},
                                                   {"id": "a", "name": "y"}]}))
        self.assertEqual(r["statusCode"], 400)
        self.assertEqual(table.items, {})



class OriginTests(unittest.TestCase):
    """Only requests that came through CloudFront are served at all."""

    def test_direct_call_without_the_header_is_refused_even_with_a_valid_token(self):
        api, table = load_module()
        r = api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}, origin=None))
        self.assertEqual(r["statusCode"], 403)
        self.assertEqual(table.items, {})

    def test_wrong_header_is_refused(self):
        api, _ = load_module()
        self.assertEqual(api.handler(request("GET", origin="guess"))["statusCode"], 403)

    def test_unconfigured_origin_value_fails_closed(self):
        # The template renders an empty secret name while the grinder feature
        # flag is off, so nothing is served in that state.
        api, _ = load_module(origin="")
        self.assertEqual(api.handler(request("GET", origin=""))["statusCode"], 403)
        self.assertEqual(api.handler(request("GET"))["statusCode"], 403)

    def test_unreadable_origin_secret_fails_closed(self):
        # The value moved out of an environment variable and into Secrets
        # Manager, which introduces a way for the lookup to fail. This gate is
        # what keeps the execute-api URL from being callable directly, so it
        # must refuse rather than open when the secret cannot be read.
        api, table = load_module(origin_secret_raises=True)
        self.assertEqual(api.handler(request("GET"))["statusCode"], 403)
        self.assertEqual(
            api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}))["statusCode"],
            403)
        self.assertEqual(table.items, {})

    def test_the_module_reads_a_secret_name_not_a_value(self):
        # The point of the change: this function is handed the name of a secret,
        # never the value. Asserted against the imported module rather than
        # os.environ, because load_module's patch.dict has already been undone
        # by the time a test body runs - checking os.environ here would pass no
        # matter what the module did.
        api, _ = load_module()
        self.assertEqual(ORIGIN_SECRET_NAME, api.ORIGIN_VERIFY_SECRET_NAME)
        self.assertFalse(
            hasattr(api, "ORIGIN_VERIFY"),
            "log_api still reads the origin value from an environment "
            "variable. Lambda decrypts those at init under the execution role, "
            "so the permissions boundary cannot protect anything kept there.")

    def test_non_ascii_headers_are_refused_not_crashed(self):
        # hmac.compare_digest raises TypeError for str operands containing
        # non-ASCII characters, and both sides come from caller-supplied
        # headers. One accented character turned the intentionally opaque 403
        # into an unhandled 500: alarm noise, a cheap way to hammer the only
        # writable endpoint, and an oracle revealing the comparison was reached.
        api, table = load_module()
        for bad in ("\u00e9", "\u00e9" * 64, "caf\u00e9", "\U0001f600",
                    "\u0441\u0435\u043a\u0440\u0435\u0442"):
            r = api.handler(request("GET", origin=bad))
            self.assertEqual(r["statusCode"], 403, f"origin {bad!r} should be refused")
            r = api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}},
                                    token=bad))
            self.assertIn(r["statusCode"], (401, 403), f"token {bad!r} should be refused")
        self.assertEqual(table.items, {})

    def test_a_correct_token_still_matches_after_the_byte_comparison(self):
        # The hardening must not break the normal path.
        api, table = load_module()
        r = api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}))
        self.assertEqual(r["statusCode"], 200)
        self.assertTrue(table.items)

    def test_the_logger_actually_emits_info_in_production(self):
        # assertLogs forces the level, so every other logging test here would
        # pass even if INFO records were discarded at runtime. Lambda leaves the
        # root logger at WARNING, so the module logger has to set its own level
        # or the accepted-write audit line never appears. This asserts the
        # level itself rather than going through assertLogs.
        api, _ = load_module()
        self.assertTrue(
            api.logger.isEnabledFor(logging.INFO),
            "log_api's logger drops INFO, so successful mutations would not be "
            "audited in production even though the assertLogs tests pass")

    def test_every_decision_path_is_logged(self):
        # This is the only mutating endpoint on the site, and it used to record
        # nothing: a rejected token, a brute-force attempt and a successful
        # write were indistinguishable afterwards.
        api, _ = load_module()
        with self.assertLogs(api.logger, level="INFO") as caught:
            api.handler(request("GET", origin="wrong"))
        self.assertTrue(any("not via the distribution" in m for m in caught.output))

        with self.assertLogs(api.logger, level="INFO") as caught:
            api.handler(request("GET", token="wrong"))
        self.assertTrue(any("no valid token" in m for m in caught.output))

        with self.assertLogs(api.logger, level="INFO") as caught:
            api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}}))
        self.assertTrue(any("accepted POST by owner" in m for m in caught.output))

        with self.assertLogs(api.logger, level="INFO") as caught:
            api.handler(device_request("POST", {"bags": []}))
        self.assertTrue(any("outside scope" in m for m in caught.output))

    def test_logs_never_contain_a_token_or_a_secret(self):
        api, _ = load_module()
        secrets = (TOKEN, BRIDGE_TOKEN, ORIGIN)
        calls = [
            lambda: api.handler(request("GET", origin="wrong")),
            lambda: api.handler(request("GET", token="wrong")),
            lambda: api.handler(request("POST", {"targets": {"ratio": 2, "time_s": 28}})),
            lambda: api.handler(device_request("POST", {"bags": []})),
        ]
        for call in calls:
            with self.assertLogs(api.logger, level="INFO") as caught:
                call()
            for line in caught.output:
                for secret in secrets:
                    self.assertNotIn(secret, line,
                                     "a log that leaks the credential it audits "
                                     "is worse than no log")

    def test_refusal_is_as_opaque_as_a_bad_token(self):
        api, _ = load_module()
        body = json.loads(api.handler(request("GET", origin=None))["body"])
        self.assertEqual(body, {"error": "forbidden"})


if __name__ == "__main__":
    unittest.main(verbosity=2)


class RetiredBridgeTokenTest(unittest.TestCase):
    """The bridge's bearer token is gone, and must not come back.

    It was the weakest credential in the system: 48 characters that never
    expired, indistinguishable from a copy of itself, revocable only by rotating
    a secret and redeploying. The bridge now signs with a device certificate and
    arrives on an IAM-authorised route.

    The failure this guards is quiet. Re-adding BRIDGE_TOKEN_SECRET_NAME to the
    function's environment, or restoring the second comparison in who(), would
    make the old token work again - and nothing else would look different. That
    would reinstate a way to write grinds with no certificate at all.
    """

    def setUp(self):
        self.api, self.table = load_module()

    def test_the_old_bridge_token_no_longer_authenticates(self):
        r = self.api.handler(request("POST", {"grinds": [GRIND]}, token=BRIDGE_TOKEN))
        self.assertEqual(r["statusCode"], 401,
                         "the retired bridge token was accepted")

    def test_no_token_at_all_identifies_the_bridge(self):
        """who() may only ever return OWNER or None now."""
        for token in (BRIDGE_TOKEN, "", "guess", TOKEN + "x", "Bearer " + BRIDGE_TOKEN):
            caller = self.api.who(request("POST", token=token))
            self.assertIn(caller, (self.api.OWNER, None))
            self.assertNotEqual(caller, self.api.BRIDGE,
                                "%r was taken for the bridge" % token)

    def test_the_owner_token_still_works(self):
        self.assertEqual(self.api.who(request("GET", token=TOKEN)), self.api.OWNER)

    def test_the_handler_reads_no_bridge_token_secret(self):
        """A leftover env var read is how the old path would creep back."""
        self.assertFalse(hasattr(self.api, "BRIDGE_TOKEN_SECRET_NAME"),
                         "log_api still reads BRIDGE_TOKEN_SECRET_NAME")

    def test_the_bridge_scope_survives_even_though_its_token_did_not(self):
        """BRIDGE is still the caller the device route resolves to, and its
        scope is still what stops the device writing bags or targets."""
        self.assertEqual(self.api.SCOPES[self.api.BRIDGE], {"grinds", "status"})
        self.assertNotIn("bags", self.api.SCOPES[self.api.BRIDGE])
        self.assertNotIn("targets", self.api.SCOPES[self.api.BRIDGE])


class TargetWindowContractTest(unittest.TestCase):
    """Targets accept a time window, and still accept what came before it.

    The window is the shape dialling in has: anywhere between the bounds is
    right. The single time_s stays accepted so a request written against the
    old contract is not silently rejected, and the ratio stays accepted because
    it is still the fallback for a yield when the scale has never been seen.
    """

    def setUp(self):
        self.api, self.table = load_module()

    def test_a_window_is_stored_with_its_midpoint(self):
        out = self.api.clean_targets({"time_min_s": 30, "time_max_s": 36})
        self.assertEqual(out["time_min_s"], 30.0)
        self.assertEqual(out["time_max_s"], 36.0)
        self.assertEqual(out["time_s"], 33.0,
                         "time_s should track the middle of the window")

    def test_the_old_single_time_still_works(self):
        out = self.api.clean_targets({"ratio": 2.0, "time_s": 36})
        self.assertEqual(out["time_s"], 36.0)
        self.assertEqual((out["time_min_s"], out["time_max_s"]), (36.0, 36.0),
                         "a point target is a window of zero width")

    def test_an_explicit_window_wins_over_a_legacy_time(self):
        out = self.api.clean_targets({"time_s": 28, "time_min_s": 30,
                                      "time_max_s": 36})
        self.assertEqual((out["time_min_s"], out["time_max_s"]), (30.0, 36.0))
        self.assertEqual(out["time_s"], 33.0)

    def test_the_bounds_must_be_set_together(self):
        for half in ({"time_min_s": 30}, {"time_max_s": 36}):
            with self.assertRaises(ValueError) as caught:
                self.api.clean_targets(half)
            self.assertIn("together", str(caught.exception))

    def test_bounds_the_wrong_way_round_are_refused_not_swapped(self):
        """A person can still be told; the advisor cannot, so it copes instead."""
        with self.assertRaises(ValueError) as caught:
            self.api.clean_targets({"time_min_s": 36, "time_max_s": 30})
        self.assertIn("greater", str(caught.exception))

    def test_a_ratio_alone_is_accepted(self):
        out = self.api.clean_targets({"ratio": 2.5})
        self.assertEqual(out, {"ratio": 2.5})

    def test_an_empty_object_is_refused_rather_than_a_silent_no_op(self):
        for empty in ({}, {"ratio": None}):
            with self.assertRaises(ValueError):
                self.api.clean_targets(empty)

    def test_out_of_range_bounds_are_refused(self):
        for bad in ({"time_min_s": 1, "time_max_s": 36},
                    {"time_min_s": 30, "time_max_s": 500}):
            with self.assertRaises(ValueError):
                self.api.clean_targets(bad)

    def test_unknown_fields_inside_targets_are_dropped_not_refused(self):
        """This records the contract rather than endorsing it.

        The module's stated policy is that unknown top-level fields are rejected
        while unknown fields inside a record are dropped, and targets is a
        record. The consequence is worth knowing: a typo in a hand-entered
        target - time_mins_s for time_min_s - is accepted and ignored, so the
        owner believes they set something they did not. That is a fair trade for
        bulk device data, which is what the policy was written for, and a poorer
        one for two numbers typed into a form. Changing it is a contract change
        for every record type, so it is left alone and written down here.
        """
        out = self.api.clean_targets({"time_min_s": 30, "time_max_s": 36,
                                      "time_perfect_s": 33})
        self.assertEqual(out["time_min_s"], 30.0)
        self.assertNotIn("time_perfect_s", out)

    def test_a_window_round_trips_through_the_handler(self):
        r = self.api.handler(request("POST", {"targets": {"time_min_s": 30,
                                                          "time_max_s": 36}}))
        self.assertEqual(r["statusCode"], 200, r.get("body"))
        stored = json.loads(r["body"])["targets"]
        self.assertEqual((stored["time_min_s"], stored["time_max_s"]), (30.0, 36.0))

    def test_the_bridge_still_cannot_set_targets(self):
        """Widening the contract must not widen who may use it."""
        r = self.api.handler(device_request("POST", {"targets": {"time_min_s": 30,
                                                                 "time_max_s": 36}}))
        self.assertEqual(r["statusCode"], 403)


class TargetMergeTest(unittest.TestCase):
    """A partial target save must merge, not replace.

    Every field became optional when the time window arrived, and the page posts
    only the two bounds - so a full-item put deleted the stored ratio on every
    save, and the advisor fell back to a hard-coded 2.0 the owner never chose.
    That is the same class of bug as the 28 second default it was meant to
    replace: arithmetic against a number nobody picked.
    """

    def setUp(self):
        self.api, self.table = load_module()

    def _save(self, targets):
        r = self.api.handler(request("POST", {"targets": targets}))
        self.assertEqual(r["statusCode"], 200, r.get("body"))
        return json.loads(r["body"])["targets"]

    def test_saving_a_window_keeps_a_previously_stored_ratio(self):
        self._save({"ratio": 2.4, "time_s": 30})
        after = self._save({"time_min_s": 30, "time_max_s": 36})
        self.assertEqual(after["ratio"], 2.4, "the stored ratio was deleted")
        self.assertEqual((after["time_min_s"], after["time_max_s"]), (30.0, 36.0))

    def test_saving_a_ratio_keeps_a_previously_stored_window(self):
        self._save({"time_min_s": 30, "time_max_s": 36})
        after = self._save({"ratio": 2.4})
        self.assertEqual((after["time_min_s"], after["time_max_s"]), (30.0, 36.0))
        self.assertEqual(after["ratio"], 2.4)

    def test_a_supplied_field_overwrites_the_stored_one(self):
        self._save({"ratio": 2.4, "time_min_s": 30, "time_max_s": 36})
        after = self._save({"time_min_s": 28, "time_max_s": 34})
        self.assertEqual((after["time_min_s"], after["time_max_s"]), (28.0, 34.0))
        self.assertEqual(after["ratio"], 2.4)

    def test_a_get_shows_the_window_it_just_saved(self):
        self._save({"time_min_s": 30, "time_max_s": 36})
        body = json.loads(self.api.handler(request("GET"))["body"])
        self.assertEqual((body["targets"]["time_min_s"],
                          body["targets"]["time_max_s"]), (30.0, 36.0))

    def test_the_merge_does_not_carry_housekeeping_attributes_back(self):
        """A blanket merge would also carry pk, sk and updated_utc."""
        self._save({"ratio": 2.4, "time_min_s": 30, "time_max_s": 36})
        after = self._save({"time_min_s": 31, "time_max_s": 35})
        for junk in ("pk", "sk", "updated_utc"):
            self.assertNotIn(junk, after)

    def test_every_target_field_survives_a_save_that_omits_it(self):
        """Stated over TARGET_FIELDS so a new field cannot be forgotten here."""
        self._save({"ratio": 2.4, "time_min_s": 30, "time_max_s": 36})
        before = json.loads(self.api.handler(request("GET"))["body"])["targets"]
        after = self._save({"ratio": 2.5})
        for field in self.api.TARGET_FIELDS:
            if field == "ratio":
                continue
            if field in before:
                self.assertIn(field, after, "%s was dropped by a partial save" % field)
                self.assertEqual(after[field], before[field])


class SecretCacheRotationTest(unittest.TestCase):
    """The owner token secret can be rotated without a function redeploy.

    The warm Lambda used to cache the Secrets Manager value for the life of the
    execution environment. When the owner rotated the token because the old one
    leaked, the warm env kept accepting the old value until AWS recycled it -
    so the leaked token still wrote bags and targets. The cache now has a short
    TTL: the first call after it expires reads the current secret, so the
    rotated-away value stops being accepted within that window.
    """

    def _load_with_rotating_secret(self, ttl="60"):
        """load_module variant that lets a test change the stored token mid-run."""
        table = FakeTable()
        fake_resource = mock.Mock()
        fake_resource.Table.return_value = table
        fake_secrets = mock.Mock()

        state = {"token": "T1", "calls": 0}

        def _get_secret_value(SecretId):  # noqa: N803
            state["calls"] += 1
            if SecretId == ORIGIN_SECRET_NAME:
                return {"SecretString": ORIGIN}
            return {"SecretString": json.dumps({"token": state["token"]})}

        fake_secrets.get_secret_value.side_effect = _get_secret_value
        fake_boto3 = mock.Mock()
        fake_boto3.resource.return_value = fake_resource
        fake_boto3.client.return_value = fake_secrets

        env = {"TABLE_NAME": "t", "TOKEN_SECRET_NAME": "s",
               "ORIGIN_VERIFY_SECRET_NAME": ORIGIN_SECRET_NAME,
               "SECRET_CACHE_TTL_SECONDS": ttl}
        with mock.patch.dict(sys.modules, {"boto3": fake_boto3}), \
             mock.patch.dict(os.environ, env):
            sys.modules.pop("log_api", None)
            module = importlib.import_module("log_api")
        return module, table, state, fake_secrets

    def test_rotated_token_is_honoured_after_the_cache_ttl(self):
        # Warm the cache so T1 is memoised, then rotate to T2. On a monotonic
        # clock advanced past the TTL, the next request must re-read Secrets
        # Manager - a request with the OLD leaked token is rejected and nothing
        # is written, and a request with the NEW token is accepted.
        api, table, state, _ = self._load_with_rotating_secret(ttl="60")
        self.assertEqual(api.handler(request("GET", token="T1"))["statusCode"], 200)
        state["token"] = "T2"  # owner rotates the secret in Secrets Manager
        base = time.monotonic()
        with mock.patch.object(api.time, "monotonic", return_value=base + 61):
            r_old = api.handler(request("POST",
                                        {"targets": {"ratio": 2, "time_s": 28}},
                                        token="T1"))
            self.assertEqual(r_old["statusCode"], 401,
                             "the rotated-away leaked token was still accepted")
            self.assertNotIn(("espresso", "targets"), table.items,
                             "the leaked token wrote through the stale cache")
            r_new = api.handler(request("POST",
                                        {"targets": {"ratio": 2, "time_s": 28}},
                                        token="T2"))
            self.assertEqual(r_new["statusCode"], 200,
                             "the rotated-in token was refused by a stale cache")

    def test_cache_still_absorbs_bursts_within_the_ttl(self):
        # The TTL only bounds the rotation window - within it, repeated valid
        # requests must not call Secrets Manager every time, or steady traffic
        # would hammer it and multiply cost.
        api, _table, state, fake_secrets = self._load_with_rotating_secret(ttl="60")
        api.handler(request("GET", token="T1"))
        calls_after_warmup = fake_secrets.get_secret_value.call_count
        for _ in range(5):
            self.assertEqual(
                api.handler(request("GET", token="T1"))["statusCode"], 200)
        self.assertEqual(fake_secrets.get_secret_value.call_count,
                         calls_after_warmup,
                         "Secrets Manager was called on every request within the TTL")

    def test_secrets_manager_outage_serves_last_known_value(self):
        # A transient Secrets Manager failure after warm-up must not make every
        # authenticated request fail: the cache falls back to the last-known
        # value. The original code behaved the same for the token path (it
        # simply never refreshed), so this preserves that resilience.
        api, _table, state, fake_secrets = self._load_with_rotating_secret(ttl="0")
        self.assertEqual(api.handler(request("GET", token="T1"))["statusCode"], 200)

        def _boom(SecretId):  # noqa: N803
            if SecretId == ORIGIN_SECRET_NAME:
                return {"SecretString": ORIGIN}
            raise RuntimeError("secrets manager is unavailable")

        fake_secrets.get_secret_value.side_effect = _boom
        self.assertEqual(api.handler(request("GET", token="T1"))["statusCode"], 200)
