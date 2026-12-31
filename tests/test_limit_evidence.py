from __future__ import annotations

import unittest
from datetime import datetime, timedelta

from autoclaude_continue import rate_limit, terminal_uia


NOW = datetime(2026, 12, 28, 12, 0)


class LimitEvidenceTests(unittest.TestCase):
    def test_trusted_banner_is_actionable_with_explicit_reset(self):
        result = rate_limit.assess_limit(
            "You hit your 5-hour message limit. It resets at 2:30 PM.",
            now=NOW,
            source="banner",
        )
        self.assertFalse(result.possible)
        assert result.info is not None
        self.assertEqual(result.info.reset_at, NOW.replace(hour=14, minute=30))
        self.assertFalse(result.info.estimated)
        self.assertTrue(result.info.actionable)
        self.assertEqual(result.info.source, "banner")
        self.assertEqual(result.info.matched_rule, "message-limit")
        line = rate_limit.describe_assessment(result)
        self.assertIn("source=banner", line)
        self.assertIn("rule=message-limit", line)
        self.assertIn("reset_kind=explicit", line)
        self.assertNotIn("You hit", line)

    def test_transcript_mentions_are_possible_but_never_actionable(self):
        result = rate_limit.assess_limit(
            "My API said rate limit exceeded when I tested it",
            now=NOW,
            source="transcript",
        )
        self.assertIsNone(result.info)
        self.assertTrue(result.possible)
        self.assertIn("untrusted", result.rejected_reason)
        self.assertIn("action=none", rate_limit.describe_assessment(result))
        self.assertIn("rejected=", rate_limit.describe_assessment(result))

    def test_sidebar_and_settings_are_untrusted(self):
        for source in ("sidebar", "settings", "documentation", "generic"):
            result = rate_limit.assess_limit(
                "You are out of free messages until tomorrow at 2:30 AM",
                now=NOW,
                source=source,
            )
            self.assertIsNone(result.info, source)
            self.assertTrue(result.possible, source)

    def test_unrelated_limit_words_are_rejected(self):
        result = rate_limit.assess_limit(
            "The speed limit is 60 and the word limit appears here",
            now=NOW,
            source="banner",
        )
        self.assertIsNone(result.info)
        self.assertFalse(result.possible)
        self.assertEqual(result.confidence, 0.0)
        self.assertIn("no limit phrase", result.rejected_reason)

    def test_ambiguous_clock_time_is_not_marked_explicit(self):
        result = rate_limit.assess_limit(
            "You are out of free messages until 2:30",
            now=NOW,
            source="banner",
        )
        assert result.info is not None
        self.assertTrue(result.info.estimated)
        self.assertFalse(result.info.reset_is_explicit)
        self.assertIn("reset_kind=estimated", rate_limit.describe_assessment(result))

    def test_no_reset_time_is_estimated_not_invented(self):
        result = rate_limit.assess_limit(
            "You are out of free messages for now.",
            now=NOW,
            source="banner",
        )
        assert result.info is not None
        self.assertIsNone(result.info.reset_at)
        self.assertTrue(result.info.estimated)
        self.assertIn("reset=unknown", rate_limit.describe_assessment(result))

    def test_split_banner_text_with_reset_is_actionable(self):
        result = rate_limit.assess_limit(
            "You are out of free messages until 6:10 PM",
            now=NOW,
            source="banner",
        )
        assert result.info is not None
        self.assertEqual(result.info.reset_at, NOW.replace(hour=18, minute=10))

    def test_low_confidence_source_cannot_become_actionable(self):
        result = rate_limit.assess_limit(
            "You are out of free messages until 6:10 PM",
            now=NOW,
            source="toast",
        )
        # Toast has high base confidence; generic low-confidence text must not.
        self.assertIsNotNone(result.info)
        low = rate_limit.assess_limit(
            "rate limit exceeded",
            now=NOW,
            source="generic",
        )
        self.assertIsNone(low.info)
        self.assertTrue(low.possible)


class TerminalScopedEvidenceTests(unittest.TestCase):
    def test_old_historical_429_above_shell_prompt_is_ignored(self):
        text = "\n".join(
            [
                "PS C:\\Projects> opencode",
                "Error: 429 Too Many Requests",
                "Please try again in 30 minutes.",
                "PS C:\\Projects> echo done",
                "done",
                "PS C:\\Projects> ",
            ]
        )
        lines = terminal_uia._active_lines(text)
        self.assertIsNone(terminal_uia._choose_limit_text(lines))

    def test_current_429_after_prompt_is_detected_with_source(self):
        text = "\n".join(
            [
                "PS C:\\Projects> opencode",
                "Error: 429 Too Many Requests",
                "Please try again in 30 minutes.",
            ]
        )
        lines = terminal_uia._active_lines(text)
        limit_text = terminal_uia._choose_limit_text(lines)
        assert limit_text is not None
        info = terminal_uia._limit_info_for_text(limit_text, NOW)
        assert info is not None
        self.assertEqual(info.source, "terminal_error")
        self.assertEqual(info.reset_at, NOW + timedelta(minutes=30))
        self.assertTrue(info.actionable)

    def test_quota_error_has_distinct_rule(self):
        info = terminal_uia._limit_info_for_text(
            "Error: quota exceeded for this billing period", NOW
        )
        assert info is not None
        self.assertEqual(info.matched_rule, "terminal-quota")
        self.assertFalse(info.actionable is False)

    def test_generic_application_error_is_not_a_limit(self):
        lines = ["Error: something failed to compile"]
        self.assertIsNone(terminal_uia._choose_limit_text(lines))

    def test_raw_429_without_limit_words_gets_terminal_source(self):
        info = terminal_uia._limit_info_for_text(
            "429 Too Many Requests. Retry after 30 seconds.", NOW
        )
        assert info is not None
        self.assertEqual(info.source, "terminal_error")
        self.assertGreaterEqual(info.confidence, 0.75)
        self.assertEqual(info.reset_at, NOW + timedelta(seconds=30))


if __name__ == "__main__":
    unittest.main()
