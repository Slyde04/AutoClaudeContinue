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
        self.assertIn('$("permission-meta-strip")', js)
        self.assertIn("metaStrip.hidden =", js)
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

    def test_information_architecture_pages_and_navigation(self):
        html = _html()
        ids = _IdCollector()
        ids.feed(html)
        for page in ("home", "tasks", "settings", "about"):
            self.assertIn(f"page-{page}", ids.ids)
            self.assertIn(f'data-page="{page}"', html)
            self.assertIn(f'id="page-{page}"', html)
        self.assertNotIn('id="page-misc"', html)
        self.assertNotIn('data-page="misc"', html)
        # Home is the overview, Tasks/New task carry the primary workflow.
        for required in (
            "home-new-task",
            "home-open-tasks",
            "home-attention",
            "home-queue-summary",
            "queue-card",
            "queue-form",
            "queue-form-feedback",
            "queue-advanced",
            "settings-grid",
            "font-segmented",
            "page-about",
            "update-card",
        ):
            self.assertIn(required, html)
        js = _js()
        for token in (
            "PAGE_META",
            "showPage",
            'aria-current", "page"',
            "page-${page}",
            "renderQueue()",
            "renderUpdate()",
        ):
            self.assertIn(token, js)
        css = _css()
        for selector in (
            ".home-attention",
            ".home-toolbar",
            ".home-grid",
            ".settings-grid",
            ".quick-send-summary",
            ".queue-form-actions",
            ".activity-summary",
        ):
            self.assertIn(selector, css)

    def test_font_preference_defaults_and_persistence(self):
        html = _html()
        js = _js()
        css = _css()
        config = (ROOT / "autoclaude_continue" / "config.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('data-font="system"', html)
        self.assertIn('data-font="opendyslexic"', html)
        self.assertIn('id="font-segmented"', html)
        self.assertIn('FONT_FAMILIES = ("system", "opendyslexic")', config)
        self.assertIn("font_family", config)
        for token in (
            "function applyFont",
            "normalizeFont",
            "document.documentElement.dataset.font",
            "font_family",
            "saveConfig({ font_family: value }",
            "settingsSaved",
            'button[data-font]',
        ):
            self.assertIn(token, js)
        self.assertRegex(css, r'--font-body:\s*"Segoe UI"')
        self.assertIn('html[data-font="opendyslexic"]', css)
        self.assertIn('"OpenDyslexic3"', css)
        # Logo must be contained, never cropped or given a decorative ring.
        self.assertRegex(
            css,
            r"\.brand-logo\s*\{[^}]*object-fit:\s*contain",
        )
        self.assertNotIn(".creator-ring", css)

    def test_switches_expose_role_checked_state_and_keyboard(self):
        html = _html()
        switches = []
        for match in re.finditer(r"<button\b[^>]*>", html):
            tag = match.group(0)
            if 'role="switch"' in tag or 'class="switch' in tag or 'class="switch-label' in tag:
                switches.append(tag)
        self.assertGreaterEqual(len(switches), 11)
        for tag in switches:
            self.assertIn('role="switch"', tag)
            self.assertRegex(tag, r'aria-checked="(?:true|false)"')
            self.assertIn('type="button"', tag)
        js = _js()
        for token in (
            "bindSwitchKeyboard",
            'event.key !== " " && event.key !== "Enter"',
            "event.preventDefault()",
            "element.click()",
            'setAttribute("aria-checked", state)',
            "isSwitchOn",
        ):
            self.assertIn(token, js)

    def test_segmented_controls_expose_pressed_state(self):
        html = _html()
        js = _js()
        for token in (
            'data-scale="100" class="is-active" aria-pressed="true"',
            'data-scale="125" aria-pressed="false"',
            'data-target="claude" class="is-active" aria-pressed="true"',
            'data-target="auto" aria-pressed="false"',
            'data-font="system" class="is-active" aria-pressed="true"',
            'data-font="opendyslexic" aria-pressed="false"',
        ):
            self.assertIn(token, html)
        for token in (
            'button.setAttribute("aria-pressed", active ? "true" : "false");',
            "applyScale",
            "applyFont",
            'document.querySelectorAll("[data-target]")',
        ):
            self.assertIn(token, js)
        # Every segmented group in the HTML must use buttons carrying a state.
        for group in (
            "target-home",
            "target-settings",
            "scale-segmented",
            "font-segmented",
        ):
            block = re.search(
                rf'id="{group}"[^>]*>(.*?)</div>', html, re.DOTALL
            )
            self.assertIsNotNone(block, group)
            buttons = re.findall(r"<button\b[^>]*>", block.group(1))
            self.assertGreaterEqual(len(buttons), 2, group)
            for tag in buttons:
                self.assertIn('aria-pressed="', tag, f"{group}: {tag}")

    def test_task_actions_are_state_dependent_and_hidden_without_task(self):
        js = _js()
        logic = (DESKTOP / "ui-logic.js").read_text(encoding="utf-8")
        for token in (
            "taskActionsFor",
            "card.hidden = !task",
            "actionArea.hidden = !task || allowed.size === 0",
            "button.hidden = !visible",
            "button.disabled = !visible",
            "taskNextAction",
        ):
            self.assertIn(token, js)
        self.assertIn("taskActionsFor", logic)
        self.assertIn("TASK_ACTIONS_BY_STATUS", logic)
        html = _html()
        self.assertIn("task-actions", html)
        self.assertIn('id="task-card"', html)

    def test_form_text_inputs_are_left_aligned_and_chat_settings_wrap(self):
        css = _css()
        self.assertIn('.queue-field input.text-input[type="text"]', css)
        self.assertIn('.permission-field input.text-input[type="text"]', css)
        self.assertIn("text-align: left;", css)
        self.assertIn(".settings-grid .chat-control", css)
        self.assertIn("flex: 1 1 100%;", css)

    def test_send_now_blocks_dry_run_pause_and_duplicate_actions(self):
        js = _js()
        for token in (
            "sendBlockedReason",
            "send.disabled = Boolean(blocked)",
            "Dry run mode never sends. Turn off Dry run before sending.",
            "Resume automation before sending.",
            "currentSendDestination",
            "It will be submitted once.",
            "Send requested — watch the status panel for the result.",
            "queueActionsPending",
            "setQueueActionButtonsBusy",
            "permissionBusy",
            'if (ui.permissionBusy) return;',
        ):
            self.assertIn(token, js)

    def test_queue_form_labels_inline_errors_and_dirty_handling(self):
        html = _html()
        ids = _IdCollector()
        ids.feed(html)
        for required in (
            "queue-name-error",
            "queue-prompt-error",
            "queue-max-cont-error",
            "queue-max-retries-error",
            "queue-form-feedback",
            "queue-attachment-list",
            "queue-attachment-limits",
        ):
            self.assertIn(required, ids.ids)
        self.assertRegex(html, r'<details id="queue-advanced"[^>]*>')
        advanced_tag = re.search(r'<details id="queue-advanced"[^>]*>', html).group(0)
        self.assertNotIn(" open", advanced_tag)
        self.assertIn('aria-label="Message &amp; image prompt (Markdown supported)"', html)
        self.assertIn('aria-label="Continuation message (optional)"', html)
        self.assertIn("does not create a new chat", html)
        self.assertIn("does not create a new chat", _js())
        js = _js()
        for token in (
            "validateQueueForm",
            "showQueueFormErrors",
            "clearQueueFieldError",
            "clearQueueFormErrors",
            "firstInvalidQueueField",
            "setQueueFormFeedback",
            "queueFormDirty",
            "isQueueFormDirty",
            "aria-invalid",
            "queueFormOpen",
            "queue-advanced",
            "scrollIntoView",
            'nameInput.focus({ preventScroll: true })',
            "queue-form-scroll",
            "scrollArea.scrollTop = 0",
            "Saving…",
            "queueEditMetadata",
            'badge.textContent = "Missing"',
            'badge.textContent = "Unsupported"',
            'badge.textContent = "Manual attach"',
            "Pauses the task so you can attach it in the app.",
        ):
            self.assertIn(token, js)

    def test_permission_observed_never_preselects_and_emergency_watching_only(self):
        html = _html()
        js = _js()
        emergency_tag = re.search(r'<button[^>]*id="permission-emergency"[^>]*>', html).group(0)
        self.assertIn(" hidden", emergency_tag)
        self.assertIn("Never preselect a button label", js)
        self.assertIn('select.value = ""', js)
        self.assertIn("Choose exact button label", js)
        self.assertIn("addButton.disabled = !select.value", js)
        self.assertIn('emergency.hidden = permission.state !== "watching"', js)
        self.assertIn('addButton.disabled = !event.target.value', js)
        for token in (
            "permission-setup",
            "permission-preview-only",
            "permission-observed",
            "permission-rules-section",
            "permission-history-section",
        ):
            self.assertIn(token, html)

    def test_safe_dom_and_lightweight_css_constraints(self):
        js = _js()
        css = _css()
        # Only clearing assignments or static inline SVG icons may use innerHTML.
        for match in re.finditer(r"innerHTML\s*=\s*([^\n]*)", js):
            value = match.group(1).strip()
            if value == '"";':
                continue
            if value == "":
                nxt = js[match.end() : match.end() + 80].lstrip()
                self.assertTrue(nxt.startswith("'<svg"), nxt[:60])
                continue
            self.assertTrue(
                value.startswith("'<svg") or value.startswith('"<svg'),
                value[:80],
            )
        for forbidden in ("outerHTML", "insertAdjacentHTML", "document.write"):
            self.assertNotIn(forbidden, js)
        self.assertNotIn("backdrop-filter", css)
        self.assertNotIn("will-change", css)
        self.assertNotIn("https://cdn", css.lower())
        self.assertIsNone(re.search(r"animation\s*:[^;]*\binfinite\b", css))
        self.assertRegex(css, r"\.btn\s*\{[^}]*min-height:\s*36px")
        # Switches, disclosure rows, attachment remove and check labels keep
        # at least a 36px click target even when the visual is smaller.
        self.assertRegex(
            css, r"\.switch,\s*#detection-switch \.switch\s*\{[^}]*height:\s*36px"
        )
        self.assertRegex(css, r"\.attachment-remove\s*\{[^}]*width:\s*36px")
        self.assertRegex(css, r"\.attachment-remove\s*\{[^}]*height:\s*36px")
        self.assertRegex(
            css,
            r"\.queue-extra-details > summary\s*\{[^}]*min-height:\s*36px",
        )
        self.assertRegex(
            css,
            r"\.queue-details > summary,\s*\.queue-history > summary\s*\{[^}]*min-height:\s*36px",
        )
        self.assertRegex(css, r"\.permission-check\s*\{[^}]*min-height:\s*36px")
        self.assertRegex(css, r"\.queue-check\s*\{[^}]*min-height:\s*36px")
        self.assertRegex(
            css, r"\.queue-form-scroll\s*\{[^}]*overflow-y:\s*auto"
        )
        self.assertRegex(css, r"\.queue-form\s*\{[^}]*max-height:")
        self.assertNotRegex(css, r"\.queue-form-actions\s*\{[^}]*position:\s*sticky")
        self.assertRegex(css, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
        self.assertIn(":focus-visible", css)
        # Task/queue inputs keep 36px+ controls and no heavy blur effects.
        self.assertNotIn("filter: blur", css)


if __name__ == "__main__":
    unittest.main()
