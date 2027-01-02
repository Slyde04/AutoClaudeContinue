from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from autoclaude_continue.config import (
    DEFAULT_TERMINAL_RESTORE_COMMAND,
    ConfigStore,
)


class ConfigStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "config.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, data: dict) -> None:
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_old_poll_interval_migrates_to_one_hour(self):
        self.write({"poll_seconds": 20, "message": "continue"})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().poll_seconds, 900)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["poll_seconds"], 900)

    def test_valid_poll_interval_is_kept(self):
        self.write({"poll_seconds": 1800})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().poll_seconds, 1800)

    def test_unknown_old_keys_are_ignored(self):
        self.write({"auto_continue": False, "poll_seconds": 3600})
        store = ConfigStore(self.path)
        self.assertFalse(hasattr(store.get(), "auto_continue"))
        self.assertTrue(store.get().detection_enabled)

    def test_invalid_target_falls_back_to_claude(self):
        self.write({"app_target": "gemini"})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().app_target, "claude")

    def test_theme_defaults_to_dark(self):
        store = ConfigStore(self.path)
        self.assertEqual(store.get().theme, "dark")

    def test_theme_is_persisted(self):
        store = ConfigStore(self.path)
        store.update(theme="light")
        again = ConfigStore(self.path).get()
        self.assertEqual(again.theme, "light")

    def test_invalid_theme_falls_back_to_dark(self):
        self.write({"theme": "solarized"})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().theme, "dark")

    def test_ui_scale_defaults_to_100(self):
        store = ConfigStore(self.path)
        self.assertEqual(store.get().ui_scale, 100)

    def test_ui_scale_is_persisted(self):
        store = ConfigStore(self.path)
        store.update(ui_scale=110)
        again = ConfigStore(self.path).get()
        self.assertEqual(again.ui_scale, 110)

    def test_invalid_ui_scale_falls_back_to_100(self):
        self.write({"ui_scale": 137})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().ui_scale, 100)

    def test_font_family_defaults_to_system_for_old_configs(self):
        self.write({"theme": "light"})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().font_family, "system")

    def test_font_family_is_persisted_and_restored(self):
        store = ConfigStore(self.path)
        store.update(font_family="opendyslexic")
        again = ConfigStore(self.path).get()
        self.assertEqual(again.font_family, "opendyslexic")

    def test_invalid_font_family_falls_back_to_system(self):
        self.write({"font_family": "comic-sans"})
        store = ConfigStore(self.path)
        self.assertEqual(store.get().font_family, "system")
        store.update(font_family=42)
        self.assertEqual(store.get().font_family, "system")

    def test_list_fields_are_tuples_and_legacy_message_becomes_preset(self):
        self.write({"message": "try again", "attachments": ["C:/tmp/a.png"]})
        store = ConfigStore(self.path)
        config = store.get()
        self.assertEqual(config.message, "try again")
        self.assertIn("try again", config.saved_messages)
        self.assertEqual(config.attachments, ("C:/tmp/a.png",))
        self.assertIsInstance(config.saved_messages, tuple)

    def test_update_is_persisted(self):
        store = ConfigStore(self.path)
        store.update(app_target="chatgpt", poll_seconds=120)
        again = ConfigStore(self.path).get()
        self.assertEqual(again.app_target, "chatgpt")
        self.assertEqual(again.poll_seconds, 120)

    def test_terminal_target_and_settings_are_validated(self):
        self.write(
            {
                "app_target": "terminal",
                "terminal_title": "  OC |  ",
                "terminal_tab": "  OC | Project  ",
                "terminal_session_id": "  ses_123  ",
                "terminal_restore_command": "   ",
                "terminal_working_dir": "  D:\\Projects\\App  ",
                "terminal_ready_seconds": 500,
            }
        )
        config = ConfigStore(self.path).get()
        self.assertEqual(config.app_target, "terminal")
        self.assertEqual(config.terminal_title, "OC |")
        self.assertEqual(config.terminal_tab, "OC | Project")
        self.assertEqual(config.terminal_session_id, "ses_123")
        self.assertEqual(
            config.terminal_restore_command,
            DEFAULT_TERMINAL_RESTORE_COMMAND,
        )
        self.assertEqual(config.terminal_working_dir, "D:\\Projects\\App")
        self.assertEqual(config.terminal_ready_seconds, 120)

    def test_terminal_ready_seconds_has_a_safe_minimum(self):
        self.write({"terminal_ready_seconds": 0})
        self.assertEqual(ConfigStore(self.path).get().terminal_ready_seconds, 3)

    def test_config_with_a_utf8_bom_is_read(self):
        self.path.write_text(
            json.dumps({"app_target": "terminal", "terminal_title": "OC |"}),
            encoding="utf-8-sig",
        )
        config = ConfigStore(self.path).get()
        self.assertEqual(config.app_target, "terminal")
        self.assertEqual(config.terminal_title, "OC |")

    def test_editing_the_draft_does_not_add_presets(self):
        self.write({"message": "continue", "saved_messages": ["continue"]})
        store = ConfigStore(self.path)
        store.update(message="please continue with the UI work")
        store.update(message="please continue with the UI work and test it")
        self.assertEqual(store.get().saved_messages, ("continue",))

    def test_schema_version_and_attachment_limits_are_persisted(self):
        store = ConfigStore(self.path)
        self.assertEqual(store.get().schema_version, 2)
        store.update(
            attachments_max_files=999,
            attachments_max_file_mb=-5,
        )
        config = store.get()
        self.assertEqual(config.attachments_max_files, 8)
        self.assertEqual(config.attachments_max_file_mb, 1)
        store.update(attachments_max_files=4, attachments_max_file_mb=12)
        again = ConfigStore(self.path).get()
        self.assertEqual(again.attachments_max_files, 4)
        self.assertEqual(again.attachments_max_file_mb, 12)

    def test_malformed_types_and_extreme_attachment_paths_are_rejected(self):
        self.write(
            {
                "poll_seconds": "abc",
                "detection_enabled": "yes",
                "automation_paused": "no",
                "ui_scale": True,
                "attachments": [
                    "C:/ok.png",
                    "C:/ok.png",
                    "C:/" + "x" * 5000 + ".png",
                    "C:/bad\u0000.png",
                    42,
                    "",
                    "C:/second.txt",
                ],
            }
        )
        config = ConfigStore(self.path).get()
        self.assertEqual(config.poll_seconds, 900)
        self.assertTrue(config.detection_enabled)
        self.assertFalse(config.automation_paused)
        self.assertEqual(config.ui_scale, 100)
        self.assertEqual(
            config.attachments, ("C:/ok.png", "C:/second.txt")
        )
        self.assertIsInstance(config.saved_messages, tuple)

    def test_normal_attachment_paths_are_kept(self):
        paths = [f"C:/tmp/{index}.png" for index in range(12)]
        self.write({"attachments": paths})
        config = ConfigStore(self.path).get()
        self.assertEqual(len(config.attachments), 8)
        self.assertEqual(config.attachments[0], "C:/tmp/0.png")

    def test_autosaved_prefix_chain_is_pruned_on_load(self):
        full = "continue also please remember to make use of the new UI and revamp it."
        self.write(
            {
                "message": full,
                "saved_messages": [
                    "continue",
                    "continue also please remember to make use",
                    "continue also please remember to make use of the galaxy repo",
                    "continue also please remember to make use of the new UI",
                    "continue also please remember to make use of the new UI and revamp",
                    full,
                ],
            }
        )
        saved = ConfigStore(self.path).get().saved_messages
        self.assertIn("continue", saved)
        self.assertIn(full, saved)
        self.assertNotIn("continue also please remember to make use", saved)
        self.assertNotIn("continue also please remember to make use of the galaxy repo", saved)
        self.assertNotIn(
            "continue also please remember to make use of the new UI", saved
        )
        self.assertLessEqual(len(saved), 2)


if __name__ == "__main__":
    unittest.main()
