"""JSON configuration for Auto Continue."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path


APP_NAME = "AutoClaudeContinue"
DEFAULT_AUMID = "Claude_pzs8sxrjxfjjc!Claude"
DEFAULT_CHATGPT_AUMID = "OpenAI.Codex_2p2nqsd0c76g0!App"
DEFAULT_TERMINAL_RESTORE_COMMAND = "opencode --session {session_id}"

APP_TARGETS = ("claude", "chatgpt", "terminal", "auto")
THEMES = ("dark", "light")
UI_SCALES = (90, 100, 110, 125)
FONT_FAMILIES = ("system", "opendyslexic")


def default_data_dir() -> Path:
    base = os.environ.get("APPDATA")
    if base:
        return Path(base) / APP_NAME
    return Path.home() / "AppData" / "Roaming" / APP_NAME


SCHEMA_VERSION = 2
MAX_ATTACHMENT_FILES = 8
MAX_ATTACHMENT_FILE_MB = 25
MAX_ATTACHMENT_PATH_LENGTH = 1024


@dataclass(frozen=True)
class Config:
    schema_version: int = SCHEMA_VERSION
    detection_enabled: bool = True
    automation_paused: bool = False
    app_target: str = "claude"
    claude_dev_mode: bool = True
    theme: str = "dark"
    ui_scale: int = 100
    font_family: str = "system"
    chat_name: str = ""
    poll_seconds: int = 900
    wake_early_seconds: int = 10
    start_with_windows: bool = False
    minimize_to_tray: bool = True
    launch_if_missing: bool = False
    message: str = "continue"
    saved_messages: tuple[str, ...] = ("continue",)
    attachments: tuple[str, ...] = ()
    attachments_max_files: int = MAX_ATTACHMENT_FILES
    attachments_max_file_mb: int = MAX_ATTACHMENT_FILE_MB
    preserve_drafts: bool = True
    defer_when_active: bool = True
    active_grace_seconds: int = 20
    pause_when_locked: bool = True
    claude_aumid: str = DEFAULT_AUMID
    chatgpt_aumid: str = DEFAULT_CHATGPT_AUMID
    terminal_title: str = ""
    terminal_tab: str = ""
    terminal_session_id: str = ""
    terminal_restore_command: str = DEFAULT_TERMINAL_RESTORE_COMMAND
    terminal_working_dir: str = ""
    terminal_ready_seconds: int = 12
    terminal_include_file_paths: bool = False
    # Stage B queue scheduler settings.  Defaults stay conservative and
    # visible: no auto-advance, strict sequential order, live sending (not
    # dry run), bounded retries/continuations, short post-reset recheck.
    queue_auto_advance: bool = False
    queue_order: str = "sequential"
    dry_run: bool = False
    post_reset_recheck_seconds: int = 15
    queue_max_retries: int = 3
    queue_max_continuations: int = 1
    # Stage C permission assistant.  The enabled/watching state is runtime
    # only and always starts OFF; only preview mode and allowlist data persist.
    permission_assistant_preview_only: bool = True

    def validated(self) -> "Config":
        poll = _clamp(_as_int(self.poll_seconds, 900), 60, 86400)
        wake = _clamp(_as_int(self.wake_early_seconds, 10), 0, 300)
        grace = _clamp(_as_int(self.active_grace_seconds, 20), 0, 3600)
        max_files = _clamp(
            _as_int(self.attachments_max_files, MAX_ATTACHMENT_FILES),
            1,
            MAX_ATTACHMENT_FILES,
        )
        max_mb = _clamp(
            _as_int(self.attachments_max_file_mb, MAX_ATTACHMENT_FILE_MB),
            1,
            200,
        )
        message = _as_str(self.message, "continue").strip() or "continue"
        chat = _as_str(self.chat_name, "").strip()
        terminal_title = _as_str(self.terminal_title, "").strip()
        terminal_tab = _as_str(self.terminal_tab, "").strip()
        terminal_session_id = _as_str(self.terminal_session_id, "").strip()
        terminal_restore_command = (
            _as_str(self.terminal_restore_command, "").strip()
            or DEFAULT_TERMINAL_RESTORE_COMMAND
        )
        terminal_working_dir = _as_str(self.terminal_working_dir, "").strip()
        terminal_ready_seconds = _clamp(
            _as_int(self.terminal_ready_seconds, 12), 3, 120
        )
        post_reset_recheck = _clamp(
            _as_int(self.post_reset_recheck_seconds, 15), 0, 300
        )
        queue_max_retries = _clamp(_as_int(self.queue_max_retries, 3), 0, 10)
        queue_max_continuations = _clamp(
            _as_int(self.queue_max_continuations, 1), 0, 20
        )
        queue_order = _as_str(self.queue_order, "sequential").strip().lower()
        if queue_order not in ("sequential", "eligible_first"):
            queue_order = "sequential"
        target = _as_str(self.app_target, "claude").strip().lower()
        if target not in APP_TARGETS:
            target = "claude"
        theme = _as_str(self.theme, "dark").strip().lower()
        if theme not in THEMES:
            theme = "dark"
        ui_scale = _as_int(self.ui_scale, 100)
        if ui_scale not in UI_SCALES:
            ui_scale = 100
        font_family = _as_str(self.font_family, "system").strip().lower()
        if font_family not in FONT_FAMILIES:
            font_family = "system"
        raw_saved = self.saved_messages
        if not isinstance(raw_saved, (list, tuple)):
            raw_saved = ()
        saved = tuple(
            dict.fromkeys(
                text.strip()
                for text in (_as_str(item, "") for item in raw_saved)
                if text.strip()
            )
        )
        if not saved:
            saved = ("continue",)
        raw_attachments = self.attachments
        if not isinstance(raw_attachments, (list, tuple)):
            raw_attachments = ()
        clean_attachments: list[str] = []
        seen: set[str] = set()
        for item in raw_attachments:
            if not isinstance(item, str):
                continue
            text = item.strip()
            if (
                not text
                or "\x00" in text
                or len(text) > MAX_ATTACHMENT_PATH_LENGTH
            ):
                continue
            if text in seen:
                continue
            seen.add(text)
            clean_attachments.append(text)
            if len(clean_attachments) >= max_files:
                break
        attachments = tuple(clean_attachments)
        return replace(
            self,
            schema_version=SCHEMA_VERSION,
            detection_enabled=_as_bool(self.detection_enabled, True),
            automation_paused=_as_bool(self.automation_paused, False),
            app_target=target,
            claude_dev_mode=_as_bool(self.claude_dev_mode, True),
            theme=theme,
            ui_scale=ui_scale,
            font_family=font_family,
            chat_name=chat,
            poll_seconds=poll,
            wake_early_seconds=wake,
            start_with_windows=_as_bool(self.start_with_windows, False),
            minimize_to_tray=_as_bool(self.minimize_to_tray, True),
            launch_if_missing=_as_bool(self.launch_if_missing, False),
            message=message,
            saved_messages=saved,
            attachments=attachments,
            attachments_max_files=max_files,
            attachments_max_file_mb=max_mb,
            preserve_drafts=_as_bool(self.preserve_drafts, True),
            defer_when_active=_as_bool(self.defer_when_active, True),
            active_grace_seconds=grace,
            pause_when_locked=_as_bool(self.pause_when_locked, True),
            claude_aumid=_as_str(self.claude_aumid, "").strip() or DEFAULT_AUMID,
            chatgpt_aumid=_as_str(self.chatgpt_aumid, "").strip()
            or DEFAULT_CHATGPT_AUMID,
            terminal_title=terminal_title,
            terminal_tab=terminal_tab,
            terminal_session_id=terminal_session_id,
            terminal_restore_command=terminal_restore_command,
            terminal_working_dir=terminal_working_dir,
            terminal_ready_seconds=terminal_ready_seconds,
            terminal_include_file_paths=_as_bool(
                self.terminal_include_file_paths, False
            ),
            queue_auto_advance=_as_bool(self.queue_auto_advance, False),
            queue_order=queue_order,
            dry_run=_as_bool(self.dry_run, False),
            post_reset_recheck_seconds=post_reset_recheck,
            queue_max_retries=queue_max_retries,
            queue_max_continuations=queue_max_continuations,
            permission_assistant_preview_only=_as_bool(
                self.permission_assistant_preview_only, True
            ),
        )


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _as_int(value, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return default


def _as_str(value, default: str) -> str:
    return value if isinstance(value, str) else default


def _prune_autosaved_presets(
    saved: tuple[str, ...],
    message: str,
) -> tuple[str, ...]:
    """Drop the partial messages left by the old autosave behaviour.

    The previous build appended the composer contents to ``saved_messages`` on
    every debounced keystroke, producing a chain of ever-longer variants that
    all share the beginning of the same draft.  Collapse each such chain to
    its longest entry (or the exact current message) and keep short presets
    such as ``continue`` untouched.
    """

    unique = list(
        dict.fromkeys(
            str(item).strip() for item in saved if str(item).strip()
        )
    )
    if len(unique) < 3:
        return tuple(unique)

    groups: dict[str, list[str]] = {}
    for text in unique:
        if len(text) <= 30:
            continue
        groups.setdefault(text.lower()[:40], []).append(text)

    drop: set[str] = set()
    for group in groups.values():
        if len(group) < 2:
            continue
        keep = message if message in group else max(group, key=len)
        drop.update(text for text in group if text != keep)

    kept = [text for text in unique if text not in drop]
    return tuple(kept) or ((message,) if message else ("continue",))


class ConfigStore:
    """Thread-safe config store backed by a JSON file."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (default_data_dir() / "config.json")
        self._lock = threading.RLock()
        self._config = self._load()

    def get(self) -> Config:
        with self._lock:
            return self._config

    def update(self, **changes) -> Config:
        with self._lock:
            current = asdict(self._config)
            current.update({k: v for k, v in changes.items() if k in current})
            new_config = Config(**current).validated()
            self._config = new_config
            self._save(new_config)
            return new_config

    def reload(self) -> Config:
        with self._lock:
            self._config = self._load()
            return self._config

    def _load(self) -> Config:
        try:
            raw = self.path.read_text(encoding="utf-8-sig")
            data = json.loads(raw)
        except (OSError, ValueError):
            return Config().validated()

        if not isinstance(data, dict):
            return Config().validated()

        known = {f.name for f in fields(Config)}
        values = {k: v for k, v in data.items() if k in known}
        changed = False
        for key in ("saved_messages", "attachments"):
            value = values.get(key)
            if isinstance(value, list):
                values[key] = tuple(
                    item for item in value if isinstance(item, str)
                )
            elif value is not None and not isinstance(value, tuple):
                values.pop(key, None)
        # Migrate the old single-message config.
        if "saved_messages" not in values and "message" in values:
            values["saved_messages"] = (str(values["message"]),)
            changed = True
        # Remove the partial-message chain created by the old autosave bug.
        saved_values = values.get("saved_messages")
        if isinstance(saved_values, tuple):
            prefix_counts: dict[str, int] = {}
            for item in saved_values:
                text = str(item).strip()
                if len(text) > 30:
                    key = text.lower()[:40]
                    prefix_counts[key] = prefix_counts.get(key, 0) + 1
            if len(saved_values) >= 5 and any(
                count >= 3 for count in prefix_counts.values()
            ):
                pruned = _prune_autosaved_presets(
                    saved_values, str(values.get("message", "")).strip()
                )
                if pruned != saved_values:
                    values["saved_messages"] = pruned
                    changed = True
        # The old default was a 20-second check.  Values below the new
        # one-minute minimum were never intentional, so restore the current
        # fifteen-minute default instead of clamping them to 60 seconds.
        try:
            if int(values.get("poll_seconds", 900)) < 60:
                values["poll_seconds"] = 900
                changed = True
        except (TypeError, ValueError):
            pass
        try:
            config = Config(**values).validated()
        except (TypeError, ValueError):
            return Config().validated()
        if changed:
            self._save(config)
        return config

    def _save(self, config: Config) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(asdict(config), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except OSError:
            # A read-only profile or full disk should not crash the app.
            pass
