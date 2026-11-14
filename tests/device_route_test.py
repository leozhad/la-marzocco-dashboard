"""The device route authenticates by signature, not by token.

POST /api/device is declared AuthorizationType: AWS_IAM, so API Gateway verifies
a SigV4 signature from a principal holding execute-api:Invoke on that path before
the handler runs. The handler therefore treats arrival on that route as proof of
authentication, and skips both the bearer token and the "came via CloudFront"
check - the latter because the /api/* origin request policy forwards only
Authorization and Content-Type, so the x-amz-* headers a signature needs are
stripped before the origin sees them and a signed request cannot usefully come
through the distribution at all.

That makes one question load-bearing: can a caller reach the device branch
without having been authorised? These tests are mostly about that. The branch is
chosen on requestContext.routeKey, which API Gateway writes after matching a
route, so the cases below check that nothing a caller controls - the path it
asked for, headers, the body - can reach it, and that a near-miss route name
fails closed into the token path rather than open.
"""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Reuse the loader the token tests already use: it stubs boto3 and supplies the
# environment log_api requires at import time. Duplicating it here would mean two
# fixtures drifting apart, and the one that drifts is the one that stops testing.
from log_api_test import BRIDGE_TOKEN, ORIGIN, TOKEN, load_module  # noqa: E402

log_api, _table = load_module()

GRIND = {
    "observed_utc": 1794531257,
    "source": "shotlog",
    "shots_total": 2240,
    "target_g": 18.0,
    "disc_mm": 0.058,
}


def _event(route_key, *, path="/api/device", headers=None, body=None):
    return {
        "requestContext": {
            "routeKey": route_key,
            "http": {"method": "POST", "path": path},
        },
        "rawPath": path,
        "headers": headers or {},
        "body": json.dumps(body if body is not None else {"grinds": [GRIND]}),
    }


class DeviceRouteRecognitionTest(unittest.TestCase):
    def test_the_declared_route_key_is_recognised(self):
        self.assertTrue(log_api.on_device_route(_event("POST /api/device")))

    def test_the_route_key_must_match_the_template_exactly(self):
        """Fails closed: an unrecognised route goes to the token path."""
        for route in ("POST /api/log", "GET /api/device", "post /api/device",
                      "POST /api/device/", "POST  /api/device", "POST /api/devices",
                      "$default", "", None):
            self.assertFalse(
                log_api.on_device_route(_event(route)),
                "%r must not be taken for the device route" % route,
            )

    def test_a_caller_controlled_path_cannot_reach_the_device_branch(self):
        """rawPath is what was asked for; routeKey is what the API resolved."""
        event = _event("POST /api/log", path="/api/device")
        self.assertFalse(log_api.on_device_route(event))

    def test_a_missing_request_context_is_not_the_device_route(self):
        for event in ({}, {"requestContext": {}}, {"requestContext": {"routeKey": None}}):
            self.assertFalse(log_api.on_device_route(event))

    def test_the_route_constant_matches_the_cloudformation_route_key(self):
        """A drifting string fails closed, but it still fails. Pin them together."""
        here = os.path.dirname(os.path.abspath(__file__))
        template = os.path.join(here, "..", "cloudformation", "main.yaml")
        with open(template) as handle:
            body = handle.read()
        self.assertIn("RouteKey: 'POST /api/device'", body)
        self.assertEqual(log_api.DEVICE_ROUTE, "POST /api/device")
        self.assertIn("AuthorizationType: AWS_IAM", body,
                      "the device route must stay IAM-authorised; this handler "
                      "trusts the route precisely because API Gateway checks it")


class DeviceRouteAuthorisationTest(unittest.TestCase):
    """What the device branch is and is not allowed to do once admitted."""

    def setUp(self):
        self.written = []
        patcher = mock.patch.object(
            log_api, "write",
            side_effect=lambda kind, cleaned: self.written.append(kind) or {kind: "ok"})
        self.write = patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_signed_device_request_needs_no_token_and_no_distribution(self):
        # No origin-verify header and no Authorization header at all.
        with mock.patch.object(log_api, "via_cloudfront", return_value=False), \
             mock.patch.object(log_api, "who", return_value=None):
            reply = log_api.handler(_event("POST /api/device"))
        self.assertEqual(reply["statusCode"], 200, reply.get("body"))
        self.assertEqual(len(self.written), 1)

    def test_the_same_body_without_the_device_route_is_rejected(self):
        """The only difference is the route, and it is the whole difference."""
        with mock.patch.object(log_api, "via_cloudfront", return_value=False), \
             mock.patch.object(log_api, "who", return_value=None):
            reply = log_api.handler(_event("POST /api/log"))
        self.assertEqual(reply["statusCode"], 403)
        self.assertEqual(self.written, [])

    def test_the_device_still_cannot_write_owner_scoped_fields(self):
        """Authentication is not authorisation: the scope check still runs."""
        for field, value in (("bags", []), ("targets", {"ratio": 2.0, "time_s": 28})):
            self.written.clear()
            with mock.patch.object(log_api, "via_cloudfront", return_value=False), \
                 mock.patch.object(log_api, "who", return_value=None):
                reply = log_api.handler(_event("POST /api/device", body={field: value}))
            self.assertEqual(reply["statusCode"], 403,
                             "device wrote %s: %s" % (field, reply.get("body")))
            self.assertEqual(self.written, [])

    def test_a_get_cannot_read_owner_state_through_the_device_route(self):
        event = _event("POST /api/device")
        event["requestContext"]["http"]["method"] = "GET"
        with mock.patch.object(log_api, "via_cloudfront", return_value=False), \
             mock.patch.object(log_api, "who", return_value=None), \
             mock.patch.object(log_api, "read_owner_state", return_value={"secret": 1}) as read:
            reply = log_api.handler(event)
        self.assertNotEqual(reply["statusCode"], 200)
        read.assert_not_called()

    def test_the_owner_path_is_unchanged_by_this(self):
        with mock.patch.object(log_api, "via_cloudfront", return_value=True), \
             mock.patch.object(log_api, "who", return_value=log_api.OWNER), \
             mock.patch.object(log_api, "read_owner_state", return_value={"bags": []}):
            event = _event("GET /api/log")
            event["requestContext"]["http"]["method"] = "GET"
            reply = log_api.handler(event)
        self.assertEqual(reply["statusCode"], 200)


if __name__ == "__main__":
    unittest.main()
