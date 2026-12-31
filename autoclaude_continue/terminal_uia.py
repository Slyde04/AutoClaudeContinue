"""UI Automation adapter for terminal-based coding agents.

Terminal agents such as opencode, Claude Code, and Codex CLI expose their
interface as ordinary terminal text.  Windows Terminal publishes that text
through the UI Automation Text pattern, so the adapter can read the buffer
without taking focus.  Sending still needs real keyboard input, which is done
with a guarded clipboard paste.

Two continuation modes are supported:

* **Current tab** - focus the terminal and type the configured message
  (normally ``continue``) into the agent that is already running.
* **Session ID** - restore a specific agent session first.  If the terminal is
  sitting at a shell prompt the restore command is pasted there; otherwise a
  fresh Windows Terminal window is opened, the command runs, and the message is
  sent once the agent UI appears.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shlex
import subprocess
import time
from datetime import datetime
from pathlib import Path

import uiautomation as auto

from .claude_uia import (
    SendResult,
    UiSnapshot,
    _control_rect,
    _walk,
    focus_window,
    get_window_rect,
    restore_focus,
)
from .config import DEFAULT_TERMINAL_RESTORE_COMMAND
from .input_safety import (
    get_clipboard_text,
    release_modifiers,
    set_clipboard_text,
)
from .attachments import build_terminal_message
from .process_info import (
    is_window_identity_confirmed,
    is_window_minimized,
    window_process_name,
)
from .rate_limit import (
    LimitInfo,
    assess_limit,
    limit_info,
    looks_like_limit,
    parse_reset_time,
)

log = logging.getLogger(__name__)

auto.SetGlobalSearchTimeout(1.5)

WINDOW_CLASSES = (
    "CASCADIA_HOSTING_WINDOW_CLASS",  # Windows Terminal
    "ConsoleWindowClass",  # conhost (PowerShell / cmd)
    "PseudoConsoleWindow",
    "mintty",
    "VirtualConsoleClass",
)

# Only terminals with a readable UIA text buffer can be scanned for limits.
READABLE_CLASSES = ("CASCADIA_HOSTING_WINDOW_CLASS",)

PROCESSING_MARKERS = (
    "esc interrupt",
    "esc to interrupt",
    "press esc to interrupt",
    "ctrl+c to interrupt",
    "esc to cancel",
    "esc to stop",
)

AGENT_READY_MARKERS = (
    "ctrl+p commands",
    "esc interrupt",
    "esc to interrupt",
    "build \u00b7",
    "opencode",
    "ask anything",
    "type your message",
    "press up to edit",
)

_LIMIT_429_RE = re.compile(
    r"\b429\b.{0,60}\b(?:too many|rate limit|retry|quota|requests?)\b",
    re.IGNORECASE,
)
_LIMIT_QUOTA_RE = re.compile(
    r"\b(?:quota|credit|usage)\s+(?:exceeded|exhausted|reached|limit)\b",
    re.IGNORECASE,
)
_LIMIT_RATE_RE = re.compile(
    r"\b(?:rate|usage)\s+limit\s+(?:exceeded|reached|hit)\b",
    re.IGNORECASE,
)
_TOO_MANY_RE = re.compile(r"\btoo many requests\b", re.IGNORECASE)

_SHELL_PROMPT_RE = re.compile(
    r"(?:"
    r"^PS\s+[^\n>]*>\s*$"
    r"|^[A-Za-z]:\\[^\n>]*>\s*$"
    r"|^[^\n]{0,160}?[$#\u276f\u03bb]\s*$"
    r"|^>\s*$"
    r")"
)
_BOX_PREFIX_RE = re.compile(r"^[\s\u2502\u2503\u250f\u2517>]+")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

TERMINAL_MIN_WIDTH = 300
TERMINAL_MIN_HEIGHT = 180


# ---------------------------------------------------------------------------
# Window discovery
# ---------------------------------------------------------------------------


def find_window(
    config=None,
    *,
    exclude_hwnds: set[int] | tuple[int, ...] = (),
    ignore_title: bool = False,
) -> auto.Control | None:
    """Return the best terminal window, optionally filtered by its title."""

    title_filter = ""
    if config is not None and not ignore_title:
        title_filter = (getattr(config, "terminal_title", "") or "").strip().lower()
    excluded = {int(hwnd) for hwnd in (exclude_hwnds or ())}

    candidates: list[tuple[int, auto.Control]] = []
    try:
        root = auto.GetRootControl()
        for window in root.GetChildren():
            try:
                if (window.ClassName or "") not in WINDOW_CLASSES:
                    continue
                title = (window.Name or "").strip()
                if not title:
                    continue
                if title_filter and title_filter not in title.lower():
                    continue
                hwnd = int(window.NativeWindowHandle or 0)
                if not hwnd or hwnd in excluded:
                    continue
                rect = get_window_rect(window)
                width = max(0, rect[2] - rect[0])
                height = max(0, rect[3] - rect[1])
                if width < 200 or height < 120:
                    continue
                area = width * height
                if window.IsOffscreen:
                    area = max(1, area // 2)
                # Prefer a window that looks like a coding agent when several
                # terminals are open.
                low = title.lower()
                if "opencode" in low or "claude code" in low or "codex" in low:
                    area += 1_000_000
                candidates.append((area, window))
            except Exception:
                continue
    except Exception:
        log.debug("Terminal window enumeration failed", exc_info=True)
        return None
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def find_candidate_window(config=None) -> auto.Control | None:
    """Terminal windows are user-selected; identity is labelled in the snapshot."""

    return find_window(config)


def terminal_windows(config=None) -> list[auto.Control]:
    """Return every matching terminal window (used by the live tests)."""

    title_filter = ""
    if config is not None:
        title_filter = (getattr(config, "terminal_title", "") or "").strip().lower()
    found: list[auto.Control] = []
    try:
        for window in auto.GetRootControl().GetChildren():
            try:
                if (window.ClassName or "") not in WINDOW_CLASSES:
                    continue
                title = (window.Name or "").strip()
                if not title:
                    continue
                if title_filter and title_filter not in title.lower():
                    continue
                found.append(window)
            except Exception:
                continue
    except Exception:
        log.debug("Could not enumerate terminal windows", exc_info=True)
    return found


def has_tree(window: auto.Control) -> bool:
    """Terminals are usable even when their text buffer is not exposed."""

    return window is not None


def warm_up(window: auto.Control, timeout: float = 3.0) -> bool:
    if _read_terminal_text(window):
        return True
    state = focus_window(window)
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _read_terminal_text(window):
                return True
            time.sleep(0.15)
        return bool(_read_terminal_text(window))
    finally:
        restore_focus(state)


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------


def scan_window(window: auto.Control, now: datetime | None = None) -> UiSnapshot:
    now = now or datetime.now()
    rect = get_window_rect(window)
    text = _read_terminal_text(window)
    lines = _active_lines(text)
    limit_text = _choose_limit_text(lines)
    info = _limit_info_for_text(limit_text, now) if limit_text else None
    assessment = assess_limit(limit_text, now=now, source="terminal_error") if limit_text else None
    possible = None
    if info is not None and assessment is not None and assessment.info is None:
        from .rate_limit import LimitAssessment

        assessment = LimitAssessment(
            info=info,
            possible=False,
            confidence=info.confidence,
            source="terminal_error",
            matched_rule=info.matched_rule,
        )
    elif info is None and limit_text:
        from .rate_limit import LimitAssessment

        possible = LimitAssessment(
            info=None,
            possible=True,
            confidence=0.4,
            source="transcript",
            rejected_reason="terminal output was not a scoped error",
        )
    processing = _looks_processing(lines)
    active_text = "\n".join(lines)
    fingerprint = hashlib.sha256(
        active_text[-4000:].encode("utf-8", errors="replace")
    ).hexdigest()[:16]

    try:
        hwnd = int(window.NativeWindowHandle or 0)
    except Exception:
        hwnd = 0
    identity_checked = False
    identity_verified = False
    identity_reason = ""
    minimized = False
    if hwnd:
        identity_checked = True
        try:
            minimized = bool(is_window_minimized(hwnd))
        except Exception:
            minimized = False
        confirmed = is_window_identity_confirmed(hwnd)
        process = window_process_name(hwnd)
        terminal_processes = {
            "windowsterminal.exe",
            "openconsole.exe",
            "cmd.exe",
            "powershell.exe",
            "pwsh.exe",
            "conhost.exe",
            "mintty.exe",
            "wezterm-gui.exe",
            "alacritty.exe",
        }
        if confirmed:
            identity_verified = True
            identity_reason = "confirmed by user"
        elif process in terminal_processes:
            identity_verified = True
            identity_reason = "verified"
        elif not process:
            identity_reason = "unverified process identity"
        else:
            identity_reason = f"owned by {process}, not a known terminal"

    return UiSnapshot(
        tree_ready=True,
        limit=info,
        limit_text=limit_text or "",
        modal_open=False,
        composer_present=True,
        chat_title=_window_title(window),
        window_rect=rect,
        text_nodes=[],
        button_rects={},
        processing=processing,
        raw_text=text[-16000:],
        limit_assessment=assessment,
        possible_limit=possible,
        limit_source=info.source if info else "",
        conversation_fingerprint=fingerprint,
        identity_verified=identity_verified,
        identity_reason=identity_reason,
        identity_checked=identity_checked,
        minimized=minimized,
    )


def _window_title(window: auto.Control) -> str:
    try:
        return re.sub(r"\s+", " ", (window.Name or "")).strip()
    except Exception:
        return ""


def _read_terminal_text(window: auto.Control) -> str:
    """Return the active terminal buffer, or "" when it is not exposed."""

    try:
        window_rect = get_window_rect(window)
    except Exception:
        window_rect = (0, 0, 0, 0)

    best: tuple[int, int, str] | None = None
    for control in _walk(window, max_depth=30, max_nodes=4000):
        try:
            if control.ControlType != auto.ControlType.TextControl:
                continue
            rect = _control_rect(control)
            width = rect[2] - rect[0]
            height = rect[3] - rect[1]
            if width < TERMINAL_MIN_WIDTH or height < TERMINAL_MIN_HEIGHT:
                continue
            if window_rect[3] > window_rect[1] and rect[1] < window_rect[1] + 30:
                continue
            try:
                pattern = control.GetTextPattern()
                raw = pattern.DocumentRange.GetText(-1)
            except Exception:
                continue
            if not raw or not raw.strip():
                continue
            text = _ANSI_RE.sub("", raw).replace("\x00", "").replace("\r\n", "\n")
            score = width * height
            try:
                if control.HasKeyboardFocus:
                    score += 1_000_000
            except Exception:
                pass
            if best is None or score > best[0]:
                best = (score, width * height, text)
        except Exception:
            continue
    return best[2] if best is not None else ""


def _recent_lines(text: str, limit: int = 55) -> list[str]:
    if not text:
        return []
    cleaned: list[str] = []
    for raw in text.splitlines():
        line = raw.replace("\u00a0", " ").replace("\u202f", " ").strip()
        if not line:
            continue
        cleaned.append(line)
    return cleaned[-limit:]


def _clean_line(line: str) -> str:
    line = _BOX_PREFIX_RE.sub("", line or "")
    line = line.replace("\u2502", " ").replace("\u2503", " ")
    return re.sub(r"\s+", " ", line).strip()


def _active_lines(text: str, limit: int = 32) -> list[str]:
    """Return the current agent/status tail, not the whole scrollback.

    When a shell prompt is visible the region after the most recent prompt is
    the only output that belongs to the current command.  Otherwise the last
    ``limit`` non-empty lines are used.
    """

    lines = _recent_lines(text, limit=120)
    if not lines:
        return []
    for index in range(len(lines) - 1, -1, -1):
        if _SHELL_PROMPT_RE.match(_clean_line(lines[index])):
            tail = lines[index + 1 :]
            return tail[-limit:] if tail else []
    return lines[-limit:]


def _looks_like_terminal_limit(text: str) -> bool:
    if not text:
        return False
    if looks_like_limit(text):
        return True
    return bool(
        _LIMIT_429_RE.search(text)
        or _LIMIT_QUOTA_RE.search(text)
        or _LIMIT_RATE_RE.search(text)
        or _TOO_MANY_RE.search(text)
    )


def _choose_limit_text(lines: list[str]) -> str | None:
    candidates: list[tuple[int, str]] = []
    for index, raw in enumerate(lines):
        line = _clean_line(raw)
        if not line or len(line) < 8:
            continue
        if not _looks_like_terminal_limit(line):
            continue
        context = " ".join(
            _clean_line(lines[pos])
            for pos in range(max(0, index - 1), min(len(lines), index + 2))
            if _clean_line(lines[pos])
        )
        candidates.append((index, context or line))
    if not candidates:
        return None
    timed = [item for item in candidates if parse_reset_time(item[1]) is not None]
    if timed:
        # The last matching error is the one that belongs to the current turn.
        return timed[-1][1][:4000]
    return candidates[-1][1][:4000]


def _limit_info_for_text(text: str, now: datetime) -> LimitInfo | None:
    """Build a limit record for terminal-specific errors.

    ``limit_info`` only accepts the Claude/ChatGPT banner wording.  Terminal
    agents report limits as plain HTTP errors (``429 Too Many Requests``), so
    those get a LimitInfo here while still reusing the shared reset parser.
    """

    if not text:
        return None
    assessment = assess_limit(text, now=now, source="terminal_error")
    if assessment.info is not None:
        return assessment.info
    info = limit_info(text, now, source="terminal_error")
    if info is not None:
        return info
    reset_at = parse_reset_time(text, now)
    rule = "terminal-429"
    if _LIMIT_QUOTA_RE.search(text):
        rule = "terminal-quota"
    elif _LIMIT_RATE_RE.search(text):
        rule = "terminal-rate-limit"
    elif _TOO_MANY_RE.search(text):
        rule = "terminal-too-many-requests"
    return LimitInfo(
        raw=text,
        reset_at=reset_at,
        estimated=reset_at is None,
        source="terminal_error",
        confidence=0.85,
        matched_rule=rule,
    )


def _looks_processing(lines: list[str]) -> bool:
    tail = " ".join(_clean_line(line).lower() for line in lines[-10:])
    return any(marker in tail for marker in PROCESSING_MARKERS)


# ---------------------------------------------------------------------------
# Tabs (the terminal equivalent of chats)
# ---------------------------------------------------------------------------


def _tabs(window: auto.Control) -> list[auto.Control]:
    tabs: list[auto.Control] = []
    for control in _walk(window, max_depth=12, max_nodes=600):
        try:
            if control.ControlType != auto.ControlType.TabItemControl:
                continue
            if not (control.Name or "").strip():
                continue
            tabs.append(control)
        except Exception:
            continue
    return tabs


def list_sidebar_chats(window: auto.Control) -> list[str]:
    names: list[str] = []
    for tab in _tabs(window):
        try:
            name = re.sub(r"\s+", " ", (tab.Name or "")).strip()
        except Exception:
            continue
        if name and name not in names:
            names.append(name)
    return names[:30]


def select_chat(window: auto.Control, chat_name: str) -> tuple[bool, str]:
    chat_name = (chat_name or "").strip()
    if not chat_name:
        return True, "Using the current terminal tab"

    tabs = _tabs(window)
    match = None
    for tab in tabs:
        try:
            name = re.sub(r"\s+", " ", (tab.Name or "")).strip()
        except Exception:
            continue
        if name.lower() == chat_name.lower():
            match = tab
            break
    if match is None:
        for tab in tabs:
            try:
                name = re.sub(r"\s+", " ", (tab.Name or "")).strip()
            except Exception:
                continue
            if name.lower().startswith(chat_name.lower()) or chat_name.lower() in name.lower():
                match = tab
                break
    if match is None:
        # A stale chat name from another target should not block the send.
        if _window_title(window).lower().startswith(chat_name.lower()):
            return True, f"Using terminal {chat_name!r}"
        return True, f"Terminal tab {chat_name!r} was not found; using the current tab"

    try:
        selection = match.GetSelectionItemPattern()
        selection.Select()
    except Exception:
        try:
            match.Click(simulateMove=False)
        except Exception:
            return False, f"Could not activate terminal tab {chat_name!r}"

    deadline = time.monotonic() + 3.0
    target = chat_name.lower()
    while time.monotonic() < deadline:
        title = _window_title(window).lower()
        if target in title or _tab_selected(match):
            return True, f"Selected terminal tab {chat_name!r}"
        time.sleep(0.15)
    return False, f"Clicked terminal tab {chat_name!r}, but it did not activate"


def _tab_selected(tab: auto.Control) -> bool:
    try:
        return bool(tab.GetSelectionItemPattern().IsSelected)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def dismiss_modal(window: auto.Control, timeout: float = 2.0) -> bool:
    return True


def send_message(
    window: auto.Control,
    message: str,
    attachments: tuple[str, ...] = (),
    preserve_draft: bool = True,
    config=None,
) -> SendResult:
    """Send *message* to a terminal agent.

    Images cannot be pasted into a terminal agent, so attachments are ignored
    with a warning instead of failing the send forever.
    """

    message = (message or "").strip() or "continue"
    include_paths = bool(
        config is not None
        and getattr(config, "terminal_include_file_paths", False)
    )
    if attachments:
        message, error = build_terminal_message(
            message, attachments, include_paths
        )
        if error:
            return SendResult(False, error)

    snapshot = scan_window(window)
    if snapshot.limit is not None:
        from .rate_limit import limit_is_active

        if limit_is_active(snapshot.limit):
            return SendResult(
                False,
                f"Terminal is still rate limited: {snapshot.limit.raw}",
                rate_limited=True,
            )
    if snapshot.processing:
        return SendResult(
            False,
            "The terminal agent is still responding; waiting instead of interrupting it",
            processing=True,
        )

    session_id = ""
    timeout = 12.0
    if config is not None:
        session_id = (getattr(config, "terminal_session_id", "") or "").strip()
        try:
            timeout = max(3.0, float(getattr(config, "terminal_ready_seconds", 12) or 12))
        except (TypeError, ValueError):
            timeout = 12.0

    target = window
    restore_first = bool(session_id)
    if restore_first:
        command = _build_restore_command(config, session_id)
        if _at_shell_prompt(window):
            log.info("Pasting terminal restore command into the current window")
            if not _paste_and_enter(window, command):
                return SendResult(False, "Could not paste the session restore command")
            if not _wait_for_agent(window, timeout):
                log.info("The restored session did not expose its agent UI in time")
        else:
            log.info("Opening a new terminal window to restore session %s", session_id)
            new_window = _launch_restore(config, command)
            if new_window is None:
                return SendResult(
                    False,
                    "Could not open a terminal window for the requested session",
                )
            target = new_window
            _wait_for_agent(target, timeout)

    baseline = _count_text(target, message)
    if not _paste_and_enter(target, message):
        return SendResult(False, "Could not type the message into the terminal")

    if _wait_for_sent(target, message, baseline, 8.0):
        return SendResult(True, "Message sent to the terminal agent")

    # The paste was delivered, so retrying could duplicate the message.
    return SendResult(
        True,
        "Message submitted (terminal confirmation not readable yet)",
        submitted=True,
    )


def _at_shell_prompt(window: auto.Control) -> bool:
    text = _read_terminal_text(window)
    if not text:
        return False
    lines = _recent_lines(text, limit=12)
    if _looks_processing(lines):
        return False
    for line in reversed(lines):
        cleaned = _clean_line(line)
        if not cleaned:
            continue
        if _SHELL_PROMPT_RE.match(cleaned):
            return True
        if len(cleaned) > 4:
            return False
    return False


def _wait_for_agent(window: auto.Control, timeout: float) -> bool:
    started = time.monotonic()
    soft_deadline = started + max(3.0, timeout)
    hard_deadline = started + max(20.0, timeout * 2.5)
    while time.monotonic() < hard_deadline:
        text = _read_terminal_text(window)
        low = text.lower()
        if any(marker in low for marker in AGENT_READY_MARKERS):
            time.sleep(0.6)
            return True
        if time.monotonic() >= soft_deadline:
            # Other agents may not use a recognisable status line.  Send the
            # continuation after the configured grace period instead of
            # blocking the session forever.
            log.info("No known agent banner found; continuing after the grace period")
            return True
        time.sleep(0.4)
    return False


def _count_text(window: auto.Control, text: str) -> int:
    wanted = re.sub(r"\s+", " ", text or "").strip().lower()
    if not wanted:
        return 0
    haystack = re.sub(r"\s+", " ", _read_terminal_text(window)).strip().lower()
    return haystack.count(wanted)


def _wait_for_sent(
    window: auto.Control,
    message: str,
    baseline: int,
    timeout: float,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _count_text(window, message) > baseline:
            return True
        time.sleep(0.25)
    return False


def _paste_and_enter(window: auto.Control, text: str) -> bool:
    saved = get_clipboard_text()
    try:
        if not set_clipboard_text(text):
            return False
        state = focus_window(window)
        try:
            _focus_terminal_content(window)
            auto.SendKeys("{Ctrl}v", interval=0.1, waitTime=0.35)
            auto.SendKeys("{Enter}", interval=0.1, waitTime=0.45)
            return True
        finally:
            restore_focus(state)
    except Exception:
        log.debug("Could not paste into the terminal", exc_info=True)
        return False
    finally:
        release_modifiers()
        if saved:
            set_clipboard_text(saved)


def _focus_terminal_content(window: auto.Control) -> None:
    for control in _walk(window, max_depth=20, max_nodes=1500):
        try:
            if control.ControlType != auto.ControlType.TextControl:
                continue
            rect = _control_rect(control)
            if rect[2] - rect[0] < TERMINAL_MIN_WIDTH:
                continue
            if rect[3] - rect[1] < TERMINAL_MIN_HEIGHT:
                continue
            if control.HasKeyboardFocus:
                return
            control.SetFocus()
            time.sleep(0.15)
            if control.HasKeyboardFocus:
                return
            control.Click(simulateMove=False)
            time.sleep(0.2)
            return
        except Exception:
            continue


# ---------------------------------------------------------------------------
# Launching / restoring
# ---------------------------------------------------------------------------


def launch(config) -> bool:
    """Open Windows Terminal (with a session restore when one is configured)."""

    session_id = (getattr(config, "terminal_session_id", "") or "").strip()
    if session_id:
        command = _build_restore_command(config, session_id)
        return _launch_restore(config, command, wait=False) is not None
    try:
        subprocess.Popen(["wt.exe"], close_fds=True)
        log.info("Launching Windows Terminal")
        return True
    except Exception:
        log.exception("Could not launch Windows Terminal")
        return False


def _launch_restore(config, command: str, *, wait: bool = True):
    """Start Windows Terminal running *command* and return the new window."""

    before = {
        int(window.NativeWindowHandle or 0)
        for window in terminal_windows(ignore_title_config(config))
        if int(window.NativeWindowHandle or 0)
    }
    cwd = (getattr(config, "terminal_working_dir", "") or "").strip() or None
    if cwd and not Path(cwd).is_dir():
        log.warning("Terminal working directory does not exist: %s", cwd)
        cwd = None

    args = [
        "wt.exe",
        "-w",
        "new",
        "powershell.exe",
        "-NoExit",
        "-Command",
        command,
    ]
    try:
        subprocess.Popen(args, cwd=cwd, close_fds=True)
    except Exception:
        log.exception("Could not launch the terminal restore command")
        return None
    if not wait:
        return True

    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        candidate = find_window(
            ignore_title_config(config),
            exclude_hwnds=before,
            ignore_title=True,
        )
        if candidate is not None:
            return candidate
        time.sleep(0.4)
    log.warning("The restored terminal window did not appear")
    return None


def ignore_title_config(config):
    """Return a shallow copy of *config* without the terminal title filter."""

    if config is None:
        return None
    try:
        from dataclasses import replace

        return replace(config, terminal_title="")
    except Exception:
        return config


def _build_restore_command(config, session_id: str) -> str:
    template = (
        getattr(config, "terminal_restore_command", "")
        or DEFAULT_TERMINAL_RESTORE_COMMAND
    )
    return template.replace("{session_id}", session_id.strip())
