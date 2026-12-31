"""Identify the executable that owns a top-level window.

Both Claude Desktop and the ChatGPT desktop app use Chromium's window class
``Chrome_WidgetWin_1``, which browsers also use.  Matching only on the window
class and title lets an Opera or Chrome tab called "Claude Just Got a HUGE
Upgrade" masquerade as the Claude app.  The owning process name is the
reliable discriminator.

Verification fails closed: when the process identity cannot be read the
window is reported as *unverified* and is not used for automation.
"""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAX_PATH = 1024
_IDENTITY_CACHE_TTL = 30.0

_user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND,
    ctypes.POINTER(wintypes.DWORD),
]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.IsWindow.argtypes = [wintypes.HWND]
_user32.IsWindow.restype = wintypes.BOOL
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.GetForegroundWindow.argtypes = []
_user32.GetForegroundWindow.restype = wintypes.HWND

_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE

_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
_kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

# hwnd -> (pid, executable name, timestamp)
_identity_cache: dict[int, tuple[int, str, float]] = {}
_identity_lock = threading.Lock()
# hwnd -> pid explicitly confirmed by the user for this process session.
_confirmed_identities: dict[int, int] = {}


@dataclass(frozen=True)
class WindowIdentity:
    hwnd: int
    pid: int
    executable: str
    verified: bool
    reason: str = ""
    confirmed: bool = False

    @property
    def unverified(self) -> bool:
        return not (self.verified or self.confirmed)

    @property
    def allowed(self) -> bool:
        return bool(self.verified or self.confirmed)


def confirm_window_identity(hwnd: int, executable: str = "") -> bool:
    """Record explicit one-session user confirmation for a window.

    The confirmation is bound to the window's current PID, so if the process
    restarts or the handle is reused the confirmation no longer applies.
    When *executable* is supplied, a window whose process is readable and
    clearly a *different* executable is refused: confirmation only covers an
    unreadable process identity, never a known browser or other app.
    """

    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    try:
        if not _user32.IsWindow(hwnd):
            return False
    except Exception:
        return False
    pid = _window_pid(hwnd)
    if not pid:
        return False
    expected = Path(str(executable or "")).name.lower()
    if expected:
        name = window_process_name(hwnd)
        if name and name != expected:
            return False
    with _identity_lock:
        _confirmed_identities[hwnd] = pid
    return True


def clear_confirmed_identity(hwnd: int | None = None) -> None:
    with _identity_lock:
        if hwnd is None:
            _confirmed_identities.clear()
        else:
            _confirmed_identities.pop(int(hwnd), None)


def is_window_identity_confirmed(hwnd: int) -> bool:
    hwnd = int(hwnd or 0)
    if not hwnd:
        return False
    with _identity_lock:
        confirmed_pid = _confirmed_identities.get(hwnd)
    if not confirmed_pid:
        return False
    try:
        if not _user32.IsWindow(hwnd):
            return False
    except Exception:
        return False
    return _window_pid(hwnd) == confirmed_pid


def window_identity_allowed(hwnd: int, executable: str) -> bool:
    """True for a verified process match or an explicit user confirmation."""

    return window_belongs_to(hwnd, executable) or is_window_identity_confirmed(hwnd)


def invalidate_window_identity(hwnd: int | None = None) -> None:
    """Drop cached process identity (all windows or just *hwnd*)."""

    with _identity_lock:
        if hwnd is None:
            _identity_cache.clear()
        else:
            _identity_cache.pop(int(hwnd), None)


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    try:
        _user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
    except Exception:
        return 0
    return int(pid.value or 0)


def _query_process_name(pid: int) -> str:
    if not pid:
        return ""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(_MAX_PATH)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(
            handle, 0, buffer, ctypes.byref(size)
        ):
            return ""
        return Path(buffer.value).name.lower()
    except Exception:
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def window_process_name(hwnd: int) -> str:
    """Return the lower-case executable name owning *hwnd*, or ``""``.

    Verified identities are cached briefly, keyed by window and checked
    against the current owning PID so a restarted process is never reused.
    """

    if not hwnd:
        return ""
    hwnd = int(hwnd)
    try:
        if not _user32.IsWindow(hwnd):
            invalidate_window_identity(hwnd)
            return ""
    except Exception:
        pass
    pid = _window_pid(hwnd)
    if not pid:
        return ""
    now = time.monotonic()
    with _identity_lock:
        cached = _identity_cache.get(hwnd)
        if cached is not None:
            cached_pid, cached_name, cached_at = cached
            if (
                cached_pid == pid
                and cached_name
                and now - cached_at < _IDENTITY_CACHE_TTL
            ):
                return cached_name
            if cached_pid != pid or now - cached_at >= _IDENTITY_CACHE_TTL:
                _identity_cache.pop(hwnd, None)
    name = _query_process_name(pid)
    if name:
        with _identity_lock:
            _identity_cache[hwnd] = (pid, name, now)
    return name


def window_identity(hwnd: int, executable: str) -> WindowIdentity:
    """Return a verified/unverified identity for *hwnd*."""

    hwnd = int(hwnd or 0)
    expected = Path(str(executable or "")).name.lower()
    pid = _window_pid(hwnd) if hwnd else 0
    name = window_process_name(hwnd) if hwnd else ""
    if not expected:
        return WindowIdentity(hwnd, pid, name, False, "no expected executable")
    if not name:
        confirmed = is_window_identity_confirmed(hwnd)
        return WindowIdentity(
            hwnd,
            pid,
            "",
            False,
            "confirmed by user (process unreadable)" if confirmed else "unverified process identity",
            confirmed=confirmed,
        )
    if name != expected:
        return WindowIdentity(
            hwnd, pid, name, False, f"owned by {name}, not {expected}"
        )
    return WindowIdentity(hwnd, pid, name, True, "verified")


def window_belongs_to(hwnd: int, executable: str) -> bool:
    """True only when *hwnd* is verified to belong to *executable*.

    An unreadable process name (permissions, a closing window) fails closed;
    callers must not automate an unverified window.
    """

    name = window_process_name(hwnd)
    if not name:
        return False
    expected = Path(str(executable or "")).name.lower()
    return bool(expected) and name == expected


def is_window_minimized(hwnd: int) -> bool:
    try:
        return bool(_user32.IsIconic(int(hwnd)))
    except Exception:
        return False


def foreground_hwnd() -> int:
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:
        return 0
