"""Tests for the owner's bag-label reader, POST /api/scan.

The model is replaced by a fake Bedrock client, so these run without AWS. What
matters most here is what must NOT happen: a scan never writes a bag, the bridge
can never reach it, the photo never lands in a log, and nothing the model says
gets past the limits clean_bag applies.
"""
import base64
import datetime as dt
import json
import os
import sys
import unittest
from unittest import mock

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from log_api_test import SCAN_MODEL, request, load_module  # noqa: E402

TODAY = dt.datetime.now(dt.timezone.utc).date()
JPEG = b"\xff\xd8\xff\xe0" + bytes(range(256)) * 8
JPEG_B64 = base64.b64encode(JPEG).decode("ascii")
SCAN = "POST /api/scan"

GOOD = {"roaster": "Intelligentsia", "name": "Black Cat Classic Espresso",
        "roast_date": (TODAY - dt.timedelta(days=6)).isoformat(),
        "notes": "dark chocolate, molasses, cherry",
        "unsure": []}
# Where the coffee is from: its own field, so it stays out of the tasting notes.
ORIGIN = "Brazil, Colombia, Ethiopia blend"


class FakeClientError(Exception):
    """The shape of botocore's ClientError that log_api reads."""

    def __init__(self, code, message="fake"):
        super().__init__(f"An error occurred ({code}): {message}")
        self.response = {"Error": {"Code": code, "Message": message}}


class ReadTimeoutError(Exception):
    """Named like botocore's, which is all log_api looks at."""


class FakeBedrock:
    def __init__(self, reading=None, error=None, content=None):
        self.reading, self.error, self.content = reading, error, content
        self.calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        content = self.content if self.content is not None else [
            {"toolUse": {"toolUseId": "t1", "name": "record_bag", "input": self.reading}}]
        return {"output": {"message": {"role": "assistant", "content": content}},
                "stopReason": "tool_use",
                "usage": {"inputTokens": 2700, "outputTokens": 200}}


def scan(api, body=None, **kwargs):
    kwargs.setdefault("route", SCAN)
    return api.handler(request("POST", {"image": JPEG_B64} if body is None else body, **kwargs))


def loaded(reading=None, **fake):
    api, table = load_module()
    api._bedrock = FakeBedrock(reading if reading is not None else dict(GOOD), **fake)
    return api, table


class ScanHappyPathTests(unittest.TestCase):
    def test_a_label_becomes_a_draft_and_nothing_is_written(self):
        api, table = loaded()
        r = scan(api)
        self.assertEqual(r["statusCode"], 200)
        body = json.loads(r["body"])
        self.assertEqual(body["draft"], {k: v for k, v in GOOD.items() if k != "unsure"})
        self.assertEqual(body["unsure"], [])
        self.assertEqual(table.items, {}, "a scan must never write a bag")
        self.assertEqual(r["headers"]["cache-control"], "no-store")

    def test_the_model_call_is_one_forced_tool_call_on_the_configured_model(self):
        api, _ = loaded()
        scan(api)
        [call] = api._bedrock.calls
        self.assertEqual(call["modelId"], SCAN_MODEL)
        self.assertEqual(call["toolConfig"]["toolChoice"], {"tool": {"name": "record_bag"}})
        image, text = call["messages"][0]["content"]
        self.assertEqual(image["image"], {"format": "jpeg", "source": {"bytes": JPEG}})
        # Haiku 5.5 refuses the whole request if temperature is set.
        self.assertNotIn("temperature", call["inferenceConfig"])
        prompt = text["text"]
        self.assertIn(f"Today is {TODAY.isoformat()}", prompt)
        self.assertIn("month/day", prompt)
        self.assertIn("best by", prompt)

    def test_the_origin_gets_its_own_field_apart_from_the_notes(self):
        # Leo's first real scan, 2026-12-21: "Ethiopia, Guatemala, Kenya, blend"
        # landed in the tasting notes. The origin now has its own field.
        api, _ = loaded(dict(GOOD, origin=ORIGIN))
        body = json.loads(scan(api)["body"])
        self.assertEqual(body["draft"]["origin"], ORIGIN)
        self.assertEqual(body["draft"]["notes"], "dark chocolate, molasses, cherry")

    def test_an_overlong_origin_is_cut_at_a_comma_and_flagged(self):
        api, _ = loaded()
        origin = ", ".join(["Some Country"] * 20)
        draft, unsure = api.clean_draft(dict(GOOD, origin=origin), TODAY)
        self.assertLessEqual(len(draft["origin"]), 120)
        self.assertTrue(draft["origin"].endswith("Some Country"))
        self.assertIn("origin", unsure)

    def test_the_schema_keeps_tasting_notes_and_origin_apart(self):
        api, _ = loaded()
        props = api.SCAN_TOOL["toolSpec"]["inputSchema"]["json"]["properties"]
        self.assertIn("origin", props)
        self.assertIn("tasting notes only", props["notes"]["description"])
        self.assertIn("Never the origin", props["notes"]["description"])
        self.assertIn("origin", api.SCAN_FIELDS)

    def test_a_product_line_printed_apart_is_part_of_the_name(self):
        # The same scan read "Sugar Glider Espresso" off a bag that also says
        # BLACK CAT; Leo corrected it to "Black Cat Sugar Glider Espresso".
        api, _ = loaded()
        props = api.SCAN_TOOL["toolSpec"]["inputSchema"]["json"]["properties"]
        self.assertIn("Black Cat Sugar Glider Espresso", props["name"]["description"])
        self.assertIn("part of the name", api.scan_prompt(TODAY))

    def test_the_model_s_doubts_are_passed_on_in_field_order(self):
        api, _ = loaded(dict(GOOD, unsure=["notes", "roast_date", "price", 7]))
        body = json.loads(scan(api)["body"])
        self.assertEqual(body["unsure"], ["roast_date", "notes"])

    def test_a_raw_base64_encoded_body_is_accepted(self):
        api, _ = loaded()
        event = request("POST", {"image": JPEG_B64}, route=SCAN)
        event["body"] = base64.b64encode(event["body"].encode()).decode()
        event["isBase64Encoded"] = True
        self.assertEqual(api.handler(event)["statusCode"], 200)


class ScanDateTests(unittest.TestCase):
    def test_a_best_by_date_read_as_the_roast_date_is_dropped_and_flagged(self):
        # The classic misread: "BEST BY 03/15/27" taken for the roast. It is in
        # the future, which no roast date can be, so it never reaches the form.
        best_by = (TODAY + dt.timedelta(days=90)).isoformat()
        api, _ = loaded(dict(GOOD, roast_date=best_by))
        body = json.loads(scan(api)["body"])
        self.assertNotIn("roast_date", body["draft"])
        self.assertIn("roast_date", body["unsure"])

    def test_a_label_with_only_a_best_by_date_has_no_roast_date(self):
        api, _ = loaded(dict(GOOD, roast_date=None))
        body = json.loads(scan(api)["body"])
        self.assertNotIn("roast_date", body["draft"])
        self.assertEqual(body["unsure"], [])

    def test_tomorrow_is_rejected_and_today_is_accepted(self):
        api, _ = loaded()
        draft, unsure = api.clean_draft(
            dict(GOOD, roast_date=(TODAY + dt.timedelta(days=1)).isoformat()), TODAY)
        self.assertNotIn("roast_date", draft)
        self.assertEqual(unsure, ["roast_date"])
        draft, unsure = api.clean_draft(dict(GOOD, roast_date=TODAY.isoformat()), TODAY)
        self.assertEqual(draft["roast_date"], TODAY.isoformat())
        self.assertEqual(unsure, [])

    def test_dates_that_are_not_real_iso_dates_are_dropped_and_flagged(self):
        api, _ = loaded()
        for bad in ("2026-02-30", "12/14/26", "2026-12-1", "Dec 14", "2026-13-01", 20261214):
            draft, unsure = api.clean_draft(dict(GOOD, roast_date=bad), TODAY)
            self.assertNotIn("roast_date", draft, bad)
            if isinstance(bad, str):
                self.assertIn("roast_date", unsure, bad)


class ScanOutputLimitTests(unittest.TestCase):
    """The model's output is untrusted input, held to clean_bag's limits."""

    def setUp(self):
        self.api, _ = loaded()

    def test_an_overlong_name_or_roaster_is_dropped_not_truncated(self):
        draft, unsure = self.api.clean_draft(dict(GOOD, name="x" * 81, roaster="y" * 61), TODAY)
        self.assertNotIn("name", draft)
        self.assertNotIn("roaster", draft)
        self.assertEqual(unsure, ["name", "roaster"])

    def test_overlong_notes_are_cut_at_a_comma_and_flagged(self):
        notes = ", ".join(["tasting note"] * 30)
        draft, unsure = self.api.clean_draft(dict(GOOD, notes=notes), TODAY)
        self.assertLessEqual(len(draft["notes"]), 200)
        self.assertTrue(draft["notes"].endswith("tasting note"))
        self.assertIn("notes", unsure)

    def test_every_value_in_a_draft_would_pass_clean_bag(self):
        draft, _ = self.api.clean_draft(dict(GOOD, notes="z " * 150), TODAY)
        self.api.clean_bag(dict(draft))  # raises on any limit

    def test_control_characters_and_line_breaks_are_flattened(self):
        draft, _ = self.api.clean_draft(dict(GOOD, name="Black\nCat\x00  Espresso\t"), TODAY)
        self.assertEqual(draft["name"], "Black Cat Espresso")

    def test_values_that_are_not_text_are_dropped_and_flagged(self):
        draft, unsure = self.api.clean_draft(
            dict(GOOD, name={"text": "x"}, roaster=["a"], notes=5), TODAY)
        self.assertNotIn("name", draft)
        self.assertNotIn("roaster", draft)
        self.assertNotIn("notes", draft)
        self.assertEqual(unsure, ["name", "roaster"])

    def test_placeholder_words_count_as_not_printed(self):
        draft, unsure = self.api.clean_draft(dict(GOOD, roaster="null", notes="N/A"), TODAY)
        self.assertNotIn("roaster", draft)
        self.assertNotIn("notes", draft)
        self.assertEqual(unsure, [])

    def test_a_reading_that_is_not_an_object_is_an_empty_draft(self):
        self.assertEqual(self.api.clean_draft("Black Cat", TODAY), ({}, []))

    def test_an_unreadable_label_is_a_422_not_an_empty_draft(self):
        api, table = loaded({"roaster": None, "name": None, "roast_date": None,
                             "notes": None, "unsure": ["name"]})
        r = scan(api)
        self.assertEqual(r["statusCode"], 422)
        self.assertIn("error", json.loads(r["body"]))
        self.assertEqual(table.items, {})


class ScanInputTests(unittest.TestCase):
    def test_an_oversize_image_is_refused_before_the_model_is_called(self):
        api, _ = loaded()
        big = base64.b64encode(b"\xff\xd8\xff" + b"\0" * api.MAX_SCAN_IMAGE_BYTES).decode()
        r = scan(api, {"image": big})
        self.assertEqual(r["statusCode"], 413)
        self.assertEqual(api._bedrock.calls, [])

    def test_an_oversize_body_is_refused_before_it_is_parsed(self):
        api, _ = loaded()
        r = scan(api, "x" * (api.MAX_SCAN_BODY_BYTES + 1))
        self.assertEqual(r["statusCode"], 413)
        self.assertEqual(api._bedrock.calls, [])

    def test_the_largest_allowed_image_is_accepted(self):
        api, _ = loaded()
        image = b"\xff\xd8\xff" + b"\0" * (api.MAX_SCAN_IMAGE_BYTES - 3)
        r = scan(api, {"image": base64.b64encode(image).decode()})
        self.assertEqual(r["statusCode"], 200)

    def test_malformed_requests_are_refused(self):
        api, _ = loaded()
        for body in ("not json", [], {}, {"image": 5}, {"image": JPEG_B64, "extra": 1},
                     {"image": "not base64!"}, {"photo": JPEG_B64},
                     {"image": base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 50).decode()}):
            r = scan(api, body if isinstance(body, str) else body)
            self.assertEqual(r["statusCode"], 400, body)
        self.assertEqual(api._bedrock.calls, [])

    def test_scanning_switched_off_is_a_clear_refusal(self):
        api, _ = loaded()
        api.SCAN_MODEL_ID = ""
        self.assertEqual(scan(api)["statusCode"], 503)
        self.assertEqual(api._bedrock.calls, [])


class ScanAuthorisationTests(unittest.TestCase):
    """The same gate as /api/log, and nothing the bridge can reach."""

    def assertNotCalled(self, api):
        self.assertEqual(api._bedrock.calls, [], "the model must not be called")

    def test_no_token_is_refused(self):
        api, _ = loaded()
        self.assertEqual(scan(api, token=None)["statusCode"], 401)
        self.assertEqual(scan(api, token="guess")["statusCode"], 401)
        self.assertNotCalled(api)

    def test_a_direct_call_without_the_origin_secret_is_refused(self):
        api, _ = loaded()
        self.assertEqual(scan(api, origin=None)["statusCode"], 403)
        self.assertNotCalled(api)

    def test_the_device_route_cannot_scan(self):
        # A signed bridge request resolves to the device route whatever path or
        # body it carries, and its scope holds only grinds and status.
        api, table = loaded()
        for body in ({"image": JPEG_B64}, {"scan": {"image": JPEG_B64}}):
            r = scan(api, body, token=None, origin=None, route="POST /api/device")
            self.assertIn(r["statusCode"], (400, 403))
        self.assertNotCalled(api)
        self.assertEqual(table.items, {})

    def test_a_caller_without_the_scan_scope_is_refused(self):
        api, _ = loaded()
        with mock.patch.dict(api.SCOPES, {api.OWNER: {"bags", "targets"}}):
            r = scan(api)
        self.assertEqual(r["statusCode"], 403)
        self.assertNotCalled(api)

    def test_scan_is_not_a_field_of_the_log_route(self):
        api, table = loaded()
        r = api.handler(request("POST", {"scan": {"image": JPEG_B64}}))
        self.assertEqual(r["statusCode"], 400)
        self.assertNotCalled(api)
        self.assertEqual(table.items, {})

    def test_scan_is_owner_only_in_the_scope_table(self):
        api, _ = loaded()
        self.assertIn("scan", api.SCOPES[api.OWNER])
        self.assertNotIn("scan", api.SCOPES[api.BRIDGE])


class ScanModelErrorTests(unittest.TestCase):
    def status_for(self, error):
        api, table = loaded(error=error)
        r = scan(api)
        self.assertIn("error", json.loads(r["body"]))
        self.assertEqual(table.items, {})
        return r["statusCode"]

    def test_model_failures_become_replies_the_form_can_show(self):
        self.assertEqual(self.status_for(FakeClientError("ThrottlingException")), 503)
        self.assertEqual(self.status_for(FakeClientError("AccessDeniedException")), 502)
        # Bedrock's own words for a photo it cannot decode: the owner's
        # problem, not a fault, so not a 5xx that would page anyone.
        self.assertEqual(self.status_for(FakeClientError(
            "ValidationException",
            "The model returned the following errors: Could not process image")), 422)
        # Any other ValidationException is a request this code built wrongly,
        # which the 5xx alarm should hear about.
        self.assertEqual(self.status_for(FakeClientError(
            "ValidationException",
            "The model returned the following errors: `temperature` is deprecated")), 502)
        self.assertEqual(self.status_for(ReadTimeoutError("read timed out")), 504)
        self.assertEqual(self.status_for(RuntimeError("anything else")), 502)

    def test_a_reply_with_no_tool_call_is_a_502(self):
        api, _ = loaded(content=[{"text": "I think this is coffee."}])
        self.assertEqual(scan(api)["statusCode"], 502)


class ScanPrivacyTests(unittest.TestCase):
    def test_neither_the_photo_nor_the_reading_is_logged(self):
        api, _ = loaded()
        with self.assertLogs(api.logger, level="INFO") as logs:
            scan(api)
            api._bedrock.error = FakeClientError("ThrottlingException")
            scan(api)
        text = "\n".join(logs.output)
        self.assertNotIn(JPEG_B64[:40], text)
        for value in ("Intelligentsia", "Black Cat", "molasses"):
            self.assertNotIn(value, text)
        self.assertIn("scanned a label", text)


class ScanTemplateTests(unittest.TestCase):
    """The route and the IAM grant, read from the template the pipeline deploys."""

    @classmethod
    def setUpClass(cls):
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "cloudformation", "main.yaml")) as handle:
            cls.body = handle.read()

        class Loader(yaml.SafeLoader):
            pass

        Loader.add_multi_constructor("", lambda loader, suffix, node: (
            loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode)
            else loader.construct_sequence(node, deep=True)
            if isinstance(node, yaml.SequenceNode)
            else loader.construct_mapping(node, deep=True)))
        cls.template = yaml.load(cls.body, Loader=Loader)

    def test_the_route_constant_matches_the_cloudformation_route_key(self):
        api, _ = loaded()
        self.assertEqual(api.SCAN_ROUTE, SCAN)
        route = self.template["Resources"]["EspressoScanRoute"]["Properties"]
        self.assertEqual(route["RouteKey"], SCAN)

    def test_the_default_model_is_the_one_the_function_is_tested_with(self):
        self.assertEqual(self.template["Parameters"]["BagScanModelId"]["Default"], SCAN_MODEL)

    def _bedrock_resources(self, role):
        policies = self.template["Resources"][role]["Properties"]["Policies"]
        found = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("Action") == "bedrock:InvokeModel":
                    found.append(json.dumps(node.get("Resource")))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(policies)
        return found

    def test_bedrock_grants_name_one_model_and_no_wildcard(self):
        for role in ("EspressoLogFunctionRole", "WatchdogExecutionRole"):
            resources = self._bedrock_resources(role)
            self.assertEqual(len(resources), 2, role)
            for resource in resources:
                self.assertNotIn("*", resource, f"{role} grants a wildcard: {resource}")
            joined = " ".join(resources)
            self.assertIn("inference-profile/", joined)
            self.assertIn("arn:aws:bedrock:::foundation-model/", joined,
                          f"{role} lacks the region-less model ARN a global profile needs")


if __name__ == "__main__":
    unittest.main()
