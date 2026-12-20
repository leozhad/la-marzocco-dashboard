"""Unit tests for the feed watchdog: transitions, diagnosis, and the e-mail."""

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("EXPLAIN_MODEL_ID", "")  # keep Bedrock out of unit tests

import feed_watchdog as wd  # noqa: E402
import watchdog_email  # noqa: E402

NOW = datetime(2026, 11, 1, 7, 30, tzinfo=timezone.utc)


class DecideTest(unittest.TestCase):
    def test_fresh_feed_and_ok_state_sends_nothing(self):
        self.assertIsNone(wd.decide(False, {"status": "ok"}, NOW))

    def test_first_stall_sends_stopped(self):
        self.assertEqual("stale", wd.decide(True, {"status": "ok"}, NOW))

    def test_continuing_stall_waits_for_reminder_window(self):
        recent = {"status": "stale", "last_email": (NOW - timedelta(hours=3)).isoformat()}
        self.assertIsNone(wd.decide(True, recent, NOW, remind_every_hours=24))
        old = {"status": "stale", "last_email": (NOW - timedelta(hours=25)).isoformat()}
        self.assertEqual("stale", wd.decide(True, old, NOW, remind_every_hours=24))

    def test_recovery_sends_resumed_once(self):
        self.assertEqual("recovered", wd.decide(False, {"status": "stale", "last_email": NOW.isoformat()}, NOW))
        self.assertIsNone(wd.decide(False, {"status": "ok"}, NOW))


class DiagnoseTest(unittest.TestCase):
    def test_policy_error_maps_to_app_instruction(self):
        cause, fix, detail = wd.diagnose(True, 'failed with status code 403. {"code":"USER_MUST_ACCEPT_POLICY"}', None)
        self.assertIn("new terms", cause)
        self.assertIn("La Marzocco Home app", fix)
        self.assertIn("USER_MUST_ACCEPT_POLICY", detail)

    def test_login_failure_points_at_secret(self):
        cause, fix, _ = wd.diagnose(True, "Request failed with status code 401", None)
        self.assertIn("rejected the login", cause)
        self.assertIn("Secrets Manager", fix)

    def test_site_down_wins_over_collector_state(self):
        cause, _, detail = wd.diagnose(False, None, "URLError: timed out")
        self.assertIn("site itself", cause)
        self.assertEqual("URLError: timed out", detail)

    def test_silent_collector_names_the_rule(self):
        cause, fix, _ = wd.diagnose(False, None, None)
        self.assertIn("not running", cause)
        self.assertIn(wd.COLLECTOR_RULE_NAME, fix)

    def test_success_but_stale_blames_publication(self):
        cause, _, _ = wd.diagnose(True, None, None)
        self.assertIn("reports success", cause)

    def test_unknown_error_uses_model_when_available(self):
        with mock.patch.object(wd, "explain_with_model", return_value=("Disk full.", "Free space.")):
            cause, fix, detail = wd.diagnose(True, "OSError: [Errno 28] No space left on device", None)
        self.assertEqual("Disk full.", cause)
        self.assertTrue(fix.startswith("Free space."))
        self.assertIn("Errno 28", detail)

    def test_unknown_error_without_model_is_quoted(self):
        with mock.patch.object(wd, "explain_with_model", return_value=None):
            cause, _, detail = wd.diagnose(True, "SomethingNew: boom", None)
        self.assertIn("does not recognise", cause)
        self.assertEqual("SomethingNew: boom", detail)


class ExplainWithModelTest(unittest.TestCase):
    """The reply shape Claude Haiku 5.5 actually returns through Converse."""

    def _explain(self, content):
        fake = mock.Mock()
        fake.converse.return_value = {"output": {"message": {"content": content}}}
        with mock.patch.object(wd, "EXPLAIN_MODEL_ID", "global.anthropic.claude-haiku-5-5"), \
                mock.patch.object(wd, "_bedrock", fake):
            result = wd.explain_with_model("status code 418: I am a teapot")
        return result, fake.converse.call_args.kwargs

    def test_a_reasoning_block_before_the_answer_is_skipped(self):
        result, _ = self._explain([
            {"reasoningContent": {"reasoningText": {"text": "", "signature": "x"}}},
            {"text": '{"cause": "The API answered 418.", "fix": "Check pylamarzocco."}'}])
        self.assertEqual(result, ("The API answered 418.", "Check pylamarzocco."))

    def test_no_temperature_is_sent_and_there_is_room_to_reason(self):
        # Haiku 5.5 rejects temperature outright, and its reasoning counts
        # against maxTokens: at 300 the answer was cut off before it parsed.
        _, call = self._explain([{"text": '{"cause": "a", "fix": "b"}'}])
        self.assertNotIn("temperature", call["inferenceConfig"])
        self.assertGreaterEqual(call["inferenceConfig"]["maxTokens"], 1024)

    def test_a_reply_with_no_text_is_no_explanation(self):
        result, _ = self._explain([{"reasoningContent": {"reasoningText": {"text": ""}}}])
        self.assertIsNone(result)


class FormatTest(unittest.TestCase):
    def test_age_formats(self):
        self.assertEqual("5 min", wd.format_age(timedelta(minutes=5)))
        self.assertEqual("3 h 12 min", wd.format_age(timedelta(hours=3, minutes=12)))
        self.assertEqual("3 days 13 h", wd.format_age(timedelta(days=3, hours=13)))


def _context(kind, **overrides):
    base = {
        "kind": kind, "is_test": False, "machine": "Espresso Replicator",
        "last_reading_local": "Wed Oct 28, 6:44 AM PDT", "age": "3 days 13 h",
        "stalled_since_local": "Wed Oct 28, 6:44 AM PDT", "checked_local": "Sun Nov 1, 12:30 AM PDT",
        "cause": "La Marzocco published new terms.", "fix": "Accept them in the app.",
        "detail": 'status code 403 <script>alert(1)</script>', "collector_ran": True,
        "total_shots": 5766, "boiler": 203.0, "steam": "Ready",
        "dashboard_url": "https://espresso.leozh.net/", "logs_url": "https://example.invalid/logs",
        "stale_after_minutes": 30, "remind_every_hours": 24,
    }
    base.update(overrides)
    return base


class EmailTest(unittest.TestCase):
    def test_stopped_email_carries_cause_fix_and_escapes_detail(self):
        subject, html, text = watchdog_email.render(_context("stale"))
        self.assertEqual("Espresso readings stopped 3 days 13 h ago", subject)
        self.assertIn("Readings stopped", html)
        self.assertIn("La Marzocco published new terms.", html)
        self.assertIn("Accept them in the app.", html)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("What to do   : Accept them in the app.", text)

    def test_resumed_email_omits_fix_block_and_shows_machine(self):
        subject, html, text = watchdog_email.render(_context("recovered", cause=None, fix=None, detail=None, age="4 min"))
        self.assertEqual("Espresso readings resumed", subject)
        self.assertIn("Readings resumed", html)
        self.assertNotIn("What to do", html)
        self.assertIn("5,766", html)
        self.assertIn("203°F", html)
        self.assertIn("READINGS RESUMED", text)

    def test_test_messages_are_labelled(self):
        subject, html, _ = watchdog_email.render(_context("stale", is_test=True))
        self.assertTrue(subject.endswith("[test]"))
        self.assertIn("no state was changed", html)

    def test_house_palette_is_used(self):
        _, html, _ = watchdog_email.render(_context("stale"))
        for colour in ("#111d20", "#172428", "#304044", "#e3b47e"):
            self.assertIn(colour, html)


if __name__ == "__main__":
    unittest.main()
