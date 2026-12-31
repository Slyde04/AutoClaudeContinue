from __future__ import annotations

import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT / "desktop"
MAIN_RS = ROOT / "src-tauri" / "src" / "main.rs"


class _IdCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.all_ids: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        for name, value in attrs:
            if name == "id" and value:
                self.ids.add(value)
                self.all_ids.append(value)


def _html() -> str:
    return (DESKTOP / "index.html").read_text(encoding="utf-8")


def _js() -> str:
    return (DESKTOP / "app.js").read_text(encoding="utf-8")


def _css() -> str:
    return (DESKTOP / "styles.css").read_text(encoding="utf-8")


def _rust() -> str:
    return MAIN_RS.read_text(encoding="utf-8")


class DesktopContractTests(unittest.TestCase):
    """Static contracts for the Stage A frontend and shell fixes."""

    def test_required_stage_a_controls_exist(self):
        ids = _IdCollector()
        ids.feed(_html())
        required = {
            "detection-switch",
            "send-now",
            "countdown",
            "message-box",
            "preset-select",
            "attachment-list",
            "attachment-hint",
            "add-images",
            "paste-images",
            "refresh-chats",
            "chat-select",
            "dev-mode-switch",
            "startup-switch",
            # Stage A controls
            "check-status",
            "pause-automation",
            "paused-banner",
            "paused-resume",
            "task-card",
            "task-card-status",
            "task-action-pause",
            "task-action-takeover",
            "task-action-complete",
            "task-action-cancel",
            "task-action-resume",
            "verify-chat",
            "identity-confirm",
            "status-check-results",
            "attachment-provider-note",
            "terminal-paths-switch",
            "attachments-files-input",
            "attachments-mb-input",
            "update-banner",
            "update-banner-version",
            "update-banner-message",
            "update-install",
            "update-card",
            "update-current",
            "update-latest",
            "update-status",
            "update-check",
            "update-install-card",
        }
        self.assertTrue(required.issubset(ids.ids), required - ids.ids)

    def test_dev_mode_text_does_not_claim_a_probe(self):
        html = _html()
        self.assertNotIn("Send one probe after launch", html)
        self.assertIn("Limit status unknown until a send is attempted", html)

    def test_sse_uses_header_authenticated_fetch_stream(self):
        js = _js()
        self.assertNotIn("EventSource", js)
        self.assertIn("/api/events", js)
        self.assertIn("getReader()", js)
        self.assertIn('headers["X-ACC-Token"]', js)
        # No token in query strings for API calls, thumbnails, or license.
        self.assertNotIn("?token=", js)
        self.assertNotIn("token=${encodeURIComponent", js)

    def test_countdown_is_visibility_aware(self):
        js = _js()
        self.assertNotIn("setInterval(tickCountdown, 1000)", js)
        self.assertIn("visibilitychange", js)
        self.assertIn("scheduleCountdown", js)

    def test_startup_sync_treats_config_as_source_of_truth(self):
        js = _js()
        self.assertNotIn("config.start_with_windows = true", js)
        self.assertIn("syncStartup", js)

    def test_state_labels_cover_stage_a_states(self):
        js = _js()
        for label in (
            "Monitoring",
            "Possible limit",
            "Waiting",
            "Ready",
            "Sending",
            "Submitted",
            "Agent responding",
            "Complete",
            "Paused",
            "Needs review",
            "Unverified",
        ):
            self.assertIn(label, js)

    def test_stage_a_events_and_routes_are_wired(self):
        js = _js()
        for token in (
            "run_state",
            "status_check",
            "chat_verification",
            "identity_confirmed",
            "/api/automation",
            "/api/check-status",
            "/api/tasks/action",
            "/api/chats/verify",
            "/api/identity/confirm",
            "/api/chats/refresh",
        ):
            self.assertIn(token, js)

    def test_thumbnail_loading_is_authenticated_and_cached(self):
        js = _js()
        self.assertIn("/api/attachment-thumb?", js)
        self.assertIn("URL.createObjectURL", js)
        self.assertIn("thumbCache", js)

    def test_file_picker_and_mixed_attachment_ui(self):
        js = _js()
        rust = _rust()
        self.assertIn("pick_files", js)
        self.assertIn("fn pick_files", rust)
        self.assertIn("fn pick_images", rust)
        self.assertIn("attachment_metadata", js)
        self.assertIn("terminal_include_file_paths", js)

    def test_update_check_and_install_are_wired(self):
        js = _js()
        rust = _rust()
        css = _css()
        self.assertIn("/api/update/check", js)
        self.assertIn("/api/update/download", js)
        self.assertIn('invoke("install_update"', js)
        self.assertIn('kind === "update"', js)
        self.assertIn("fn install_update", rust)
        self.assertIn("install_update", rust)
        self.assertIn('"/S"', rust)
        self.assertIn('"/R"', rust)
        self.assertIn(".update-banner", css)
        self.assertIn(".update-card", css)
        self.assertNotIn("https://cdn", _html().lower())
        self.assertNotIn("https://cdn", css.lower())

    def test_no_continuous_css_animations_while_idle(self):
        css = _css()
        self.assertNotIn("drift-a", css)
        self.assertNotIn("drift-b", css)
        self.assertNotIn("dot-breathe", css)
        self.assertIsNone(re.search(r"animation\s*:[^;]*\binfinite\b", css))

    def test_pause_controls_have_styles(self):
        css = _css()
        for selector in (
            ".paused-banner",
            ".task-card",
            ".status-actions",
            ".attachment-badge",
            ".status-check-results",
        ):
            self.assertIn(selector, css)

    def test_html_ids_are_unique(self):
        ids = _IdCollector()
        ids.feed(_html())
        duplicates = sorted(
            value for value in set(ids.all_ids) if ids.all_ids.count(value) > 1
        )
        self.assertEqual(duplicates, [])

    def test_stage_b_queue_controls_exist(self):
        ids = _IdCollector()
        ids.feed(_html())
        required = {
            "queue-card",
            "queue-summary",
            "queue-status-pill",
            "queue-dry-run",
            "queue-add-toggle",
            "queue-active-job",
            "queue-next-eligible",
            "queue-last-transition",
            "queue-plan",
            "queue-list",
            "queue-form",
            "queue-edit-id",
            "queue-name",
            "queue-provider",
            "queue-chat",
            "queue-chat-id",
            "queue-scheduling",
            "queue-completion",
            "queue-max-cont",
            "queue-max-retries",
            "queue-auto-cont",
            "queue-enabled",
            "queue-prompt",
            "queue-cont-prompt",
            "queue-attachments-label",
            "queue-attach-current",
            "queue-pick-files",
            "queue-clear-attachments",
            "queue-cancel-edit",
            "queue-save",
            "queue-auto-advance-switch",
            "queue-order",
            "queue-dry-mode-switch",
        }
        self.assertTrue(required.issubset(ids.ids), required - ids.ids)

    def test_stage_b_queue_frontend_wiring_and_privacy(self):
        js = _js()
        for token in (
            "/api/queue",
            "/api/queue/action",
            "/api/queue/dry-run",
            "/api/queue/job?job_id=",
            "queue_auto_advance",
            "queue_order",
            "eligible_first",
            "sequential",
            "dry_run",
            "normalizeQueue",
            "renderQueue",
            "renderQueuePlan",
            "queue_plan",
            "window.confirm",
            "prompt_label",
            "attachment_metadata",
        ):
            self.assertIn(token, js)
        css = _css()
        for selector in (
            ".queue-card",
            ".queue-meta-strip",
            ".queue-plan",
            ".queue-item",
            ".queue-form",
            ".queue-history",
            ".queue-foot",
        ):
            self.assertIn(selector, css)

    def test_task_tray_cards_new_chat_and_image_controls_exist(self):
        ids = _IdCollector()
        ids.feed(_html())
        required = {
            "queue-priority-hint",
            "queue-form-title",
            "queue-use-current-chat",
            "queue-chat-hint",
            "queue-pick-images",
            "queue-prompt",
            "queue-cont-prompt",
            "message-box",
        }
        self.assertTrue(required.issubset(ids.ids), required - ids.ids)
        html = _html()
        self.assertIn("Task tray", html)
        self.assertIn(">New</button>", html)
        self.assertIn("Message &amp; image prompt (Markdown supported)", html)
        self.assertIn('data-markdown-composer', html)
        self.assertIn('data-md-action="bullet"', html)
        self.assertIn('data-md-action="preview"', html)
        self.assertIn("Shift+Enter", html)

    def test_task_tray_drag_reorder_and_markdown_wiring(self):
        js = _js()
        for token in (
            "queueDragJobId",
            "clearQueueDropMarkers",
            "finishQueueDrag",
            "queueDragOver",
            "queueDrop",
            "dragstart",
            "dragover",
            "drop",
            "draggable",
            "is-drop-before",
            "is-drop-after",
            "reorder",
            "index: nextIndex",
            "pick_images",
            "useCurrentChatForQueue",
            "setupMarkdownComposers",
            "setupMarkdownComposer",
            "renderMarkdownInto",
            "appendInlineMarkdown",
            "refreshMarkdownPreview",
            "handleMarkdownKeydown",
            "applyMarkdownAction",
            "prefixMarkdownLines",
            "wrapMarkdownSelection",
            "createTextNode",
            "textContent",
            "Shift+Enter",
        ):
            self.assertIn(token, js)
        # Markdown preview must never inject HTML from prompt text.
        start = js.index("Markdown composer (safe DOM rendering")
        end = js.index("API\n", start)
        markdown_slice = js[start:end]
        self.assertNotIn("innerHTML", markdown_slice)
        self.assertNotIn("outerHTML", markdown_slice)
        self.assertNotIn("insertAdjacentHTML", markdown_slice)
        self.assertNotIn("document.write", markdown_slice)
        self.assertIn("https?://", markdown_slice.replace("\\/", "/"))
        css = _css()
        for selector in (
            ".markdown-composer",
            ".markdown-toolbar",
            ".md-tool",
            ".markdown-preview",
            ".markdown-hint",
            ".queue-drag-handle",
            ".queue-first-badge",
            ".queue-item.is-dragging",
            ".queue-item.is-drop-before",
            ".queue-item.is-drop-after",
            ".queue-form-head",
            ".queue-chat-row",
        ):
            self.assertIn(selector, css)

    def test_stage_c_permission_assistant_controls_exist(self):
        ids = _IdCollector()
        ids.feed(_html())
        required = {
            "permission-card",
            "permission-summary",
            "permission-state-pill",
            "permission-toggle",
            "permission-emergency",
            "permission-watching",
            "permission-watching-text",
            "permission-watched-app",
            "permission-watched-window",
            "permission-watched-project",
            "permission-last-decision",
            "permission-target-window",
            "permission-project",
            "permission-refresh-targets",
            "permission-confirm-target",
            "permission-clear-target",
            "permission-preview-only",
            "permission-observed",
            "permission-observed-meta",
            "permission-observed-text",
            "permission-rule-button",
            "permission-add-rule",
            "permission-observed-fingerprint",
            "permission-rules",
            "permission-history",
            "permission-clear-history",
        }
        self.assertTrue(required.issubset(ids.ids), required - ids.ids)
        html = _html()
        self.assertIn("Preview only", html)
        self.assertIn("Always OFF after every restart or crash", html)
        self.assertIn("Never clicks by screen coordinates", html)
        self.assertIn("Agent text cannot change these rules", html)

    def test_stage_c_permission_frontend_wiring(self):
        js = _js()
        for token in (
            "/api/permission/action",
            "permission_assistant",
            "permission_assistant_preview_only",
            "normalizePermission",
            "renderPermissionAssistant",
            "permissionAction",
            "scanPermissionTargets",
            "confirmPermissionTarget",
            "togglePermissionAssistant",
            "emergencyPausePermission",
            "addPermissionRuleFromObserved",
            "revokePermissionRule",
            "clearPermissionHistory",
        ):
            self.assertIn(token, js)
        self.assertIn("renderPermissionAssistant();", js)
        css = _css()
        for selector in (
            ".permission-card",
            ".permission-head-actions",
            ".permission-watching",
            ".permission-target-row",
            ".permission-observed",
            ".permission-section",
            ".permission-item",
            ".permission-history-row",
            ".permission-foot",
        ):
            self.assertIn(selector, css)


if __name__ == "__main__":
    unittest.main()
