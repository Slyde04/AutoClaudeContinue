from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from autoclaude_continue import terminal_uia
from autoclaude_continue.claude_uia import UiSnapshot
from autoclaude_continue.rate_limit import LimitInfo

NOW = datetime(2026, 11, 20, 12, 0)


def _snapshot(limit: LimitInfo | None = None, processing: bool = False) -> UiSnapshot:
    return UiSnapshot(
        tree_ready=True,
        limit=limit,
        limit_text=limit.raw if limit else "",
        modal_open=False,
        composer_present=True,
        chat_title="OC | Project",
        window_rect=(0, 0, 900, 600),
        processing=processing,
    )


def _config(**overrides):
    values = {
        "terminal_title": "",
        "terminal_tab": "",
        "terminal_session_id": "",
        "terminal_restore_command": "opencode --session {session_id}",
        "terminal_working_dir": "",
        "terminal_ready_seconds": 12,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class TerminalTextTests(unittest.TestCase):
    def test_esc_interrupt_means_the_agent_is_processing(self):
        lines = [
            "Build · DeepSeek V4.1 Flash Free OpenCode · max",
            "⬝⬝⬝■■ esc interrupt",
            "↓ 1 shell · 89.9K (45%) ctrl+p commands",
        ]
        self.assertTrue(terminal_uia._looks_processing(lines))

    def test_idle_status_line_is_not_processing(self):
        lines = [
            "Build · DeepSeek V4.1 Flash Free OpenCode · max",
            "ctrl+p commands",
        ]
        self.assertFalse(terminal_uia._looks_processing(lines))

    def test_429_error_is_detected_with_its_retry_window(self):
        lines = [
            "Build · Claude",
            "Error: 429 Too Many Requests",
            "Please try again in 30 minutes.",
        ]

        text = terminal_uia._choose_limit_text(lines)

        self.assertIsNotNone(text)
        assert text is not None
        info = terminal_uia._limit_info_for_text(text, NOW)
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.reset_at, NOW + timedelta(minutes=30))
        self.assertFalse(info.estimated)

    def test_rate_limit_mention_in_normal_output_is_not_a_limit(self):
        lines = [
            "The documentation explains how the API rate limit works.",
            "It resets at 2:30 AM in the example.",
        ]
        self.assertIsNone(terminal_uia._choose_limit_text(lines))

    def test_powershell_prompt_is_recognised(self):
        with mock.patch.object(
            terminal_uia,
            "_read_terminal_text",
            return_value="PS D:\\Projects\\App> ",
        ):
            self.assertTrue(terminal_uia._at_shell_prompt(object()))

    def test_running_agent_is_not_a_shell_prompt(self):
        text = (
            "Build · DeepSeek V4.1 Flash Free OpenCode · max\n"
            "ctrl+p commands\n"
        )
        with mock.patch.object(
            terminal_uia, "_read_terminal_text", return_value=text
        ):
            self.assertFalse(terminal_uia._at_shell_prompt(object()))

    def test_restore_command_replaces_the_session_placeholder(self):
        config = _config(
            terminal_restore_command="opencode --session {session_id}"
        )
        self.assertEqual(
            terminal_uia._build_restore_command(config, "ses_123"),
            "opencode --session ses_123",
        )

    def test_empty_restore_command_uses_the_default(self):
        config = _config(terminal_restore_command="")
        self.assertEqual(
            terminal_uia._build_restore_command(config, "ses_123"),
            "opencode --session ses_123",
        )


class TerminalTabTests(unittest.TestCase):
    def test_tabs_are_listed_once_and_keep_their_order(self):
        tabs = [
            SimpleNamespace(Name="OC | Project"),
            SimpleNamespace(Name="Windows PowerShell"),
            SimpleNamespace(Name="OC | Project"),
        ]
        with mock.patch.object(terminal_uia, "_tabs", return_value=tabs):
            self.assertEqual(
                terminal_uia.list_sidebar_chats(object()),
                ["OC | Project", "Windows PowerShell"],
            )

    def test_matching_tab_is_selected(self):
        tab = mock.Mock()
        tab.Name = "OC | Project"
        pattern = mock.Mock()
        tab.GetSelectionItemPattern.return_value = pattern
        with mock.patch.object(terminal_uia, "_tabs", return_value=[tab]), mock.patch.object(
            terminal_uia, "_tab_selected", return_value=True
        ):
            ok, message = terminal_uia.select_chat(object(), "OC | Project")

        self.assertTrue(ok)
        self.assertIn("Selected", message)
        pattern.Select.assert_called_once()

    def test_missing_tab_does_not_block_the_send(self):
        with mock.patch.object(
            terminal_uia, "_tabs", return_value=[]
        ), mock.patch.object(
            terminal_uia, "_window_title", return_value="Other terminal"
        ):
            ok, message = terminal_uia.select_chat(object(), "No such tab")

        self.assertTrue(ok)
        self.assertIn("not found", message)

    def test_tab_name_matches_a_window_title_prefix(self):
        with mock.patch.object(
            terminal_uia, "_tabs", return_value=[]
        ), mock.patch.object(
            terminal_uia,
            "_window_title",
            return_value="OC | Project — opencode",
        ):
            ok, message = terminal_uia.select_chat(object(), "OC | Project")

        self.assertTrue(ok)
        self.assertIn("Using terminal", message)


class TerminalSendTests(unittest.TestCase):
    def _send(self, config=None, snapshot=None, **patches):
        window = patches.pop("window", object())
        with mock.patch.object(
            terminal_uia, "scan_window", return_value=snapshot or _snapshot()
        ), mock.patch.object(
            terminal_uia, "_paste_and_enter", return_value=True
        ) as paste, mock.patch.object(
            terminal_uia, "_count_text", return_value=0
        ), mock.patch.object(
            terminal_uia, "_wait_for_sent", return_value=True
        ), mock.patch.object(
            terminal_uia, "_at_shell_prompt", return_value=patches.pop("at_shell", False)
        ), mock.patch.object(
            terminal_uia, "_wait_for_agent", return_value=True
        ), mock.patch.object(
            terminal_uia, "_launch_restore", return_value=patches.pop("new_window", None)
        ):
            result = terminal_uia.send_message(
                window,
                patches.pop("message", "continue"),
                config=config or _config(),
            )
        return result, paste

    def test_message_is_pasted_into_the_current_tab(self):
        window = object()
        result, paste = self._send(window=window)

        self.assertTrue(result.ok)
        paste.assert_called_once_with(window, "continue")

    def test_empty_message_falls_back_to_continue(self):
        window = object()
        result, paste = self._send(window=window, message="   ")

        self.assertTrue(result.ok)
        paste.assert_called_once_with(window, "continue")

    def test_processing_agent_is_not_interrupted(self):
        result, paste = self._send(snapshot=_snapshot(processing=True))

        self.assertFalse(result.ok)
        self.assertTrue(result.processing)
        paste.assert_not_called()

    def test_active_limit_blocks_the_send(self):
        limit = LimitInfo(
            "Error: 429 Too Many Requests",
            datetime.now() + timedelta(hours=1),
        )
        result, paste = self._send(snapshot=_snapshot(limit=limit))

        self.assertFalse(result.ok)
        self.assertTrue(result.rate_limited)
        paste.assert_not_called()

    def test_session_is_restored_at_a_shell_prompt_then_continued(self):
        window = object()
        config = _config(terminal_session_id="ses_123")
        result, paste = self._send(
            config=config,
            window=window,
            at_shell=True,
        )

        self.assertTrue(result.ok)
        self.assertEqual(
            paste.call_args_list,
            [
                mock.call(window, "opencode --session ses_123"),
                mock.call(window, "continue"),
            ],
        )

    def test_session_restore_opens_a_new_window_when_the_agent_is_running(self):
        current = object()
        new_window = object()
        config = _config(terminal_session_id="ses_123")
        result, paste = self._send(
            config=config,
            window=current,
            at_shell=False,
            new_window=new_window,
        )

        self.assertTrue(result.ok)
        paste.assert_called_once_with(new_window, "continue")

    def test_new_window_failure_is_reported(self):
        config = _config(terminal_session_id="ses_123")
        result, paste = self._send(
            config=config,
            at_shell=False,
            new_window=None,
        )

        self.assertFalse(result.ok)
        self.assertIn("Could not open a terminal window", result.message)
        paste.assert_not_called()


if __name__ == "__main__":
    unittest.main()
