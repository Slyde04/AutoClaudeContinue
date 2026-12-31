from __future__ import annotations

import unittest
from datetime import datetime

from autoclaude_continue.chatgpt_uia import _with_reset_context
from autoclaude_continue.claude_uia import (
    TextNode,
    _choose_limit_text,
    _recent_possible_limit,
)
from autoclaude_continue.rate_limit import limit_info


WINDOW = (0, 0, 1280, 900)


class SidePopupDetectionTests(unittest.TestCase):
    def test_split_side_pop_is_joined_and_keeps_the_reset_time(self):
        nodes = [
            TextNode("You've hit your limit for", 520, 700, 720, 720),
            TextNode("Claude messages.", 725, 700, 860, 720),
            TextNode("Limits will reset at 9:30 AM.", 520, 726, 750, 746),
        ]

        text = _choose_limit_text(nodes, False, WINDOW, {})

        self.assertIsNotNone(text)
        assert text is not None
        self.assertIn("Claude messages", text)
        self.assertIn("9:30 AM", text)
        info = limit_info(text, datetime(2026, 11, 15, 8, 0))
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.reset_at, datetime(2026, 11, 15, 9, 30))
        self.assertFalse(info.estimated)

    def test_normal_chat_paragraph_is_not_treated_as_a_side_pop(self):
        nodes = [
            TextNode("The message limit is described", 300, 300, 600, 320),
            TextNode("in the documentation.", 605, 300, 760, 320),
        ]

        self.assertIsNone(_choose_limit_text(nodes, False, WINDOW, {}))

    def test_composer_banner_split_across_spans_is_joined(self):
        nodes = [
            TextNode("You are out of free", 406, 731, 555, 750, in_overlay=True),
            TextNode("messages", 554, 731, 628, 750),
            TextNode(" until 6:10 PM", 627, 731, 728, 750, in_overlay=True),
            TextNode("Upgrade", 994, 731, 1055, 750, in_overlay=True),
            # Sidebar labels share the vertical band but must not be joined.
            TextNode("AI Data Entry Workflow", 78, 683, 300, 707),
            TextNode("TTK to Tauri migration", 114, 721, 300, 745),
            TextNode("Custom fields and retry settings", 114, 751, 300, 775),
        ]

        text = _choose_limit_text(nodes, False, WINDOW, {})

        self.assertIsNotNone(text)
        assert text is not None
        self.assertIn("out of free messages", text)
        self.assertIn("6:10 PM", text)
        info = limit_info(text, datetime(2026, 12, 5, 15, 0))
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.reset_at, datetime(2026, 12, 5, 18, 10))
        self.assertFalse(info.estimated)

    def test_toast_container_text_is_trusted(self):
        nodes = [
            TextNode(
                "Message limit reached.",
                980,
                180,
                1260,
                220,
                in_overlay=True,
            )
        ]

        text = _choose_limit_text(nodes, False, WINDOW, {})

        self.assertEqual(text, "Message limit reached.")


class RecentMentionWindowTests(unittest.TestCase):
    def test_possible_mention_only_scans_the_recent_window(self):
        now = datetime(2026, 12, 28, 12, 0)
        old = TextNode(
            "My API said rate limit exceeded when I tested it", 0, 0, 100, 20
        )
        neutral = [
            TextNode(f"Status line {index}", 0, index, 100, index + 10)
            for index in range(150)
        ]

        self.assertIsNone(_recent_possible_limit([old, *neutral], now))

        recent = _recent_possible_limit(
            [
                old,
                *neutral,
                TextNode("It said rate limit exceeded again", 0, 200, 100, 220),
            ],
            now,
        )
        self.assertIsNotNone(recent)
        assert recent is not None
        self.assertTrue(recent.possible)
        self.assertIsNone(recent.info)
        self.assertEqual(recent.source, "transcript")


class ChatGPTBannerTests(unittest.TestCase):
    def test_reset_headline_is_joined_to_the_longer_limit_text(self):
        explanation = (
            "You've reached the limit for chats that include files or images. "
            "Start a new text-only chat or upgrade to continue now."
        )
        reset = "Chat paused until usage resets tomorrow at 1:22 AM"
        nodes = [
            TextNode(reset, 465, 829, 909, 847),
            TextNode(explanation, 465, 860, 1100, 890),
        ]

        text = _with_reset_context(explanation, nodes)

        self.assertIn("Chat paused", text)
        self.assertIn("files or images", text)
        info = limit_info(text, datetime(2026, 11, 20, 12, 0))
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.reset_at, datetime(2026, 11, 21, 1, 22))
        self.assertFalse(info.estimated)

    def test_unrelated_text_does_not_add_a_reset_time(self):
        explanation = "You've reached the limit for chats that include files."
        nodes = [
            TextNode("Resets at 9:00 AM", 500, 400, 700, 420),
            TextNode(explanation, 500, 800, 900, 830),
        ]

        self.assertEqual(_with_reset_context(explanation, nodes), explanation)


if __name__ == "__main__":
    unittest.main()
