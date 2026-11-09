"""Tests for the espresso log write API.

This is the only writable path on an otherwise static public site, so the tests that
matter are the rejections: bad tokens, unknown fields, out-of-range values and
oversized bodies must not reach the table.

boto3 is stubbed before import so these run without AWS credentials or network.
"""
import importlib
import json
import os
import sys
import time
import unittest
from unittest import mock

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
sys.path.insert(0, SRC)

TOKEN = "test-token-abcdefghijklmnop"


class FakeTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item):  # noqa: N803 - boto3 casing
        self.items[(Item["pk"], Item["sk"])] = Item

    def get_item(self, Key):  # noqa: N803
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}


def load_module():
    """Import log_api with boto3 replaced by stubs."""
    table = FakeTable()
    fake_resource = mock.Mock()
    fake_resource.Table.return_value = table
    fake_secrets = mock.Mock()
    fake_secrets.get_secret_value.return_value = {
        "SecretString": json.dumps({"token": TOKEN})
    }
    fake_boto3 = mock.Mock()
    fake_boto3.resource.return_value = fake_resource
    fake_boto3.client.return_value = fake_secrets

    with mock.patch.dict(sys.modules, {"boto3": fake_boto3}), \
         mock.patch.dict(os.environ, {"TABLE_NAME": "t", "TOKEN_SECRET_NAME": "s"}):
        sys.modules.pop("log_api", None)
        module = importlib.import_module("log_api")
    return module, table


def request(method, body=None, token: str | None = TOKEN):
    event = {"requestContext": {"http": {"method": method}}, "headers": {}}
    if token is not None:
        event["headers"]["authorization"] = f"Bearer {token}"
    if body is not None:
        event["body"] = body if isinstance(body, str) else json.dumps(body)
    return event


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
                 "headers": {"authorization": TOKEN}}
        self.assertEqual(self.api.handler(event)["statusCode"], 200)

    def test_header_casing_is_ignored(self):
        event = {"requestContext": {"http": {"method": "GET"}},
                 "headers": {"Authorization": f"Bearer {TOKEN}"}}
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
        self.assertEqual(self.table.items[("espresso", "targets")]["ratio"], 2.2)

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
        self.assertEqual(body["targets"], {"ratio": 2.1, "time_s": 29.0})

    def test_responses_are_not_cacheable(self):
        r = self.post([{"name": "x"}])
        self.assertEqual(r["headers"]["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main(verbosity=2)
