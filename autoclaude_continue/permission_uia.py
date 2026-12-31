"""Native window discovery and UIA helpers for the permission assistant.

Only windows owned by the confirmed, verified target window/process are ever
inspected.  Interaction is limited to invoking a uniquely matching button via
UI Automation's InvokePattern after re-verifying dialog ownership; this module
never clicks by screen coordinates.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from typing import Any

from . import process_info

log = logging.getLogger(__name__)

CLAUDE_EXE = "claude.exe"
CHATGPT_EXE = "chatgpt.exe"
TERMINAL_EXES = frozenset(
    {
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
)
TERMINAL_CLASSES = frozenset(
    {
        "cascadia_hosting_window_class",
        "consolewindowclass",
        "pseudoconsolewindow",
        "mintty",
        "virtualconsoleclass",
    }
)

_APP_EXECUTABLES = {
    "claude": CLAUDE_EXE,
    "chatgpt": CHATGPT_EXE,
}

_MAX_DIALOGS = 3
_MAX_UIA_NODES = 160
_MAX_UIA_DEPTH = 8
_MAX_PROMPT_CHARS = 2000


def _dialog_value(dialog: Any, key: str, default: Any = None) -> Any:
    if isinstance(dialog, dict):
        return dialog.get(key, default)
    return getattr(dialog, key, default)


_user32 = ctypes.WinDLL("user32", use_last_error=True)

_ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

_user32.EnumWindows.argtypes = [_ENUM_WINDOWS_PROC, wintypes.LPARAM]
_user32.EnumWindows.restype = wintypes.BOOL
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND

_GA_ROOTOWNER = 3


def _window_title(hwnd: int) -> str:
    try:
        length = int(_user32.GetWindowTextLengthW(int(hwnd)) or 0)
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(min(length + 1, 512))
        _user32.GetWindowTextW(int(hwnd), buffer, len(buffer))
        return " ".join(buffer.value.split())
    except Exception:
        return ""


def _window_class(hwnd: int) -> str:
    try:
        buffer = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(int(hwnd), buffer, len(buffer))
        return buffer.value.strip().lower()
    except Exception:
        return ""


def _window_pid(hwnd: int) -> int:
    try:
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def _root_owner(hwnd: int) -> int:
    try:
        return int(_user32.GetAncestor(int(hwnd), _GA_ROOTOWNER) or 0)
    except Exception:
        return 0


def _enumerate_windows() -> list[int]:
    handles: list[int] = []

    def callback(hwnd, _lparam):
        try:
            value = int(hwnd or 0)
            if value:
                handles.append(value)
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(_ENUM_WINDOWS_PROC(callback), 0)
    except Exception:
        log.debug("Window enumeration failed", exc_info=True)
    return handles


def _classify_window(hwnd: int) -> tuple[str, str]:
    """Return ``(app, executable)`` for a verified target window, else ('','')."""

    executable = (process_info.window_process_name(hwnd) or "").strip().lower()
    if not executable:
        return "", ""
    if executable == CLAUDE_EXE:
        return "claude", executable
    if executable == CHATGPT_EXE:
        return "chatgpt", executable
    if executable in TERMINAL_EXES and _window_class(hwnd) in TERMINAL_CLASSES:
        return "terminal", executable
    return "", ""


def list_target_windows() -> list[dict[str, Any]]:
    """List visible, verified windows the user may select as the target."""

    found: list[dict[str, Any]] = []
    for hwnd in _enumerate_windows():
        try:
            if not _user32.IsWindowVisible(hwnd):
                continue
            title = _window_title(hwnd)
            if not title:
                continue
            app, executable = _classify_window(hwnd)
            if not app:
                continue
            pid = _window_pid(hwnd)
            if pid <= 0:
                continue
            found.append(
                {
                    "app": app,
                    "title": title,
                    "window_handle": hwnd,
                    "process_id": pid,
                    "process_name": executable,
                    "verified": True,
                }
            )
        except Exception:
            continue
    found.sort(key=lambda item: (item["app"], item["title"].lower()))
    return found


def verify_target_window(app: str, window_handle: Any) -> dict[str, Any]:
    """Re-verify one explicit target window; fail closed with ValueError."""

    clean_app = str(app or "").strip().lower()
    if clean_app not in ("claude", "chatgpt", "terminal"):
        raise ValueError("Unsupported target app.")
    try:
        hwnd = int(window_handle)
    except (TypeError, ValueError):
        raise ValueError("Invalid window handle.") from None
    if hwnd <= 0 or not _user32.IsWindow(hwnd):
        raise ValueError("The selected window no longer exists.")
    if not _user32.IsWindowVisible(hwnd):
        raise ValueError("The selected window is not visible.")
    title = _window_title(hwnd)
    if not title:
        raise ValueError("The selected window has no readable title.")
    executable = (process_info.window_process_name(hwnd) or "").strip().lower()
    if not executable:
        raise ValueError("The selected window's process identity could not be verified.")
    if clean_app in _APP_EXECUTABLES:
        if executable != _APP_EXECUTABLES[clean_app]:
            raise ValueError(
                f"The selected window belongs to {executable}, not {clean_app}."
            )
    else:
        if executable not in TERMINAL_EXES or _window_class(hwnd) not in TERMINAL_CLASSES:
            raise ValueError("The selected window is not a verified terminal window.")
    pid = _window_pid(hwnd)
    if pid <= 0:
        raise ValueError("The selected window's process could not be verified.")
    identity = process_info.window_identity(hwnd, executable)
    if not identity.verified:
        raise ValueError("The selected window's process identity is unverified.")
    return {
        "app": clean_app,
        "title": title,
        "window_handle": hwnd,
        "process_id": pid,
        "process_name": executable,
        "verified": True,
    }


def target_still_valid(target: dict[str, Any]) -> bool:
    try:
        hwnd = int(target.get("window_handle") or 0)
        pid = int(target.get("process_id") or 0)
        process_name = str(target.get("process_name") or "").strip().lower()
        app = str(target.get("app") or "").strip().lower()
        if hwnd <= 0 or pid <= 0 or not process_name:
            return False
        if not _user32.IsWindow(hwnd):
            return False
        if _window_pid(hwnd) != pid:
            return False
        current = (process_info.window_process_name(hwnd) or "").strip().lower()
        if current != process_name:
            return False
        if app in _APP_EXECUTABLES and process_name != _APP_EXECUTABLES[app]:
            return False
        return True
    except Exception:
        return False


def _owned_dialog_handles(target: dict[str, Any]) -> list[int]:
    if not target_still_valid(target):
        return []
    target_hwnd = int(target.get("window_handle") or 0)
    target_pid = int(target.get("process_id") or 0)
    target_exe = str(target.get("process_name") or "").strip().lower()
    handles: list[int] = []
    for hwnd in _enumerate_windows():
        try:
            if hwnd == target_hwnd or not _user32.IsWindowVisible(hwnd):
                continue
            if _root_owner(hwnd) != target_hwnd:
                continue
            if _window_pid(hwnd) != target_pid:
                continue
            exe = (process_info.window_process_name(hwnd) or "").strip().lower()
            if exe != target_exe:
                continue
            if not _window_title(hwnd):
                continue
            handles.append(hwnd)
        except Exception:
            continue
    return handles[:16]


def _read_dialog_uia(hwnd: int) -> tuple[str, list[str], list[str]]:
    """Read bounded text/button labels from one UIA dialog window."""

    try:
        import uiautomation as auto
    except Exception:
        log.debug("UI Automation is unavailable", exc_info=True)
        return "", [], []
    try:
        root = auto.ControlFromHandle(int(hwnd))
    except Exception:
        return "", [], []
    if root is None:
        return "", [], []
    texts: list[str] = []
    seen_texts: set[str] = set()
    buttons: list[str] = []
    control_ids: list[str] = []
    queue: list[tuple[Any, int]] = [(root, 1)]
    visited = 0
    while queue and visited < _MAX_UIA_NODES:
        control, depth = queue.pop(0)
        visited += 1
        try:
            type_name = str(getattr(control, "ControlTypeName", "") or "")
            name = " ".join(str(getattr(control, "Name", "") or "").split())
            if type_name == "TextControl" and name:
                if name not in seen_texts:
                    seen_texts.add(name)
                    texts.append(name)
            elif type_name == "ButtonControl" and name:
                buttons.append(name)
                automation_id = str(getattr(control, "AutomationId", "") or "").strip()
                control_ids.append(automation_id[:120])
            if depth < _MAX_UIA_DEPTH:
                for child in control.GetChildren() or []:
                    queue.append((child, depth + 1))
                    if visited + len(queue) >= _MAX_UIA_NODES:
                        break
        except Exception:
            continue
    prompt = " ".join(texts)[:_MAX_PROMPT_CHARS].strip()
    return prompt, buttons, control_ids


def scan_dialogs(target: dict[str, Any]) -> list[dict[str, Any]]:
    """Return dialogs owned by the verified target window/process."""

    if not target_still_valid(target):
        return []
    dialogs: list[dict[str, Any]] = []
    for hwnd in _owned_dialog_handles(target):
        try:
            title = _window_title(hwnd)
            prompt, buttons, control_ids = _read_dialog_uia(hwnd)
            if not prompt or not buttons:
                continue
            dialogs.append(
                {
                    "app": str(target.get("app") or ""),
                    "process_id": int(target.get("process_id") or 0),
                    "process_name": str(target.get("process_name") or ""),
                    "window_handle": hwnd,
                    "parent_window_handle": int(target.get("window_handle") or 0),
                    "title": title,
                    "prompt_text": prompt,
                    "buttons": buttons,
                    "control_ids": control_ids,
                    "project": str(target.get("project") or ""),
                }
            )
            if len(dialogs) >= _MAX_DIALOGS:
                break
        except Exception:
            continue
    return dialogs


def _dialog_ownership_valid(dialog: Any) -> bool:
    try:
        hwnd = int(_dialog_value(dialog, "window_handle", 0) or 0)
        parent = int(_dialog_value(dialog, "parent_window_handle", 0) or 0)
        pid = int(_dialog_value(dialog, "process_id", 0) or 0)
        process_name = str(_dialog_value(dialog, "process_name", "") or "").strip().lower()
        if hwnd <= 0 or parent <= 0 or pid <= 0 or not process_name:
            return False
        if hwnd == parent or not _user32.IsWindow(hwnd) or not _user32.IsWindow(parent):
            return False
        if not _user32.IsWindowVisible(hwnd):
            return False
        if _root_owner(hwnd) != parent:
            return False
        if _window_pid(hwnd) != pid:
            return False
        if _window_pid(parent) != pid:
            return False
        if (process_info.window_process_name(hwnd) or "").strip().lower() != process_name:
            return False
        return True
    except Exception:
        return False


def click_dialog_button(dialog: Any, button_label: str) -> bool:
    """Invoke one uniquely matching UIA button after re-verifying ownership.

    Never falls back to mouse/screen coordinates; returns False when the
    ownership check fails, the button is missing/duplicated, or no
    InvokePattern is available (the assistant then asks the user).
    """

    wanted = " ".join(str(button_label or "").split())
    if not wanted or not _dialog_ownership_valid(dialog):
        return False
    try:
        import uiautomation as auto
    except Exception:
        return False
    hwnd = int(_dialog_value(dialog, "window_handle", 0) or 0)
    try:
        root = auto.ControlFromHandle(hwnd)
    except Exception:
        return False
    if root is None:
        return False
    matches: list[Any] = []
    queue: list[tuple[Any, int]] = [(root, 1)]
    visited = 0
    while queue and visited < _MAX_UIA_NODES:
        control, depth = queue.pop(0)
        visited += 1
        try:
            type_name = str(getattr(control, "ControlTypeName", "") or "")
            name = " ".join(str(getattr(control, "Name", "") or "").split())
            if type_name == "ButtonControl" and name == wanted:
                matches.append(control)
            if depth < _MAX_UIA_DEPTH:
                for child in control.GetChildren() or []:
                    queue.append((child, depth + 1))
                    if visited + len(queue) >= _MAX_UIA_NODES:
                        break
        except Exception:
            continue
    if len(matches) != 1:
        return False
    if not _dialog_ownership_valid(dialog):
        return False
    try:
        pattern = matches[0].GetInvokePattern()
        if pattern is None:
            return False
        pattern.Invoke()
        return True
    except Exception:
        log.debug("Could not invoke the permission dialog button", exc_info=True)
        return False


def recheck_dialog(target: dict[str, Any], window_handle: int) -> dict[str, Any] | None:
    """Re-read the same owned dialog immediately before interaction."""

    for dialog in scan_dialogs(target):
        if int(dialog.get("window_handle") or 0) == int(window_handle or 0):
            return dialog
    return None
