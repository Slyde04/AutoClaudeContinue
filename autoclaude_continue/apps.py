"""Application adapters for Claude, ChatGPT, and terminal agents."""

from __future__ import annotations

import logging
import subprocess
from dataclasses import dataclass
from types import ModuleType

import uiautomation as auto

from . import chatgpt_uia, claude_uia, terminal_uia
from .config import APP_TARGETS, Config

log = logging.getLogger(__name__)

_TARGET_LABELS = {
    "claude": "Claude",
    "chatgpt": "ChatGPT",
    "terminal": "Terminal",
    "auto": "Automatic",
}


@dataclass(frozen=True)
class AppAdapter:
    key: str
    display_name: str
    module: ModuleType
    aumid_field: str = ""
    accepts_config: bool = False

    def find_window(self, config: Config | None = None) -> auto.Control | None:
        if self.accepts_config:
            return self.module.find_window(config)
        return self.module.find_window()

    def find_candidate(self, config: Config | None = None) -> auto.Control | None:
        """Best app-shaped window even when process identity is unverified.

        Used only to report the unverified state without launching a duplicate
        and to support explicit user confirmation; never for automation.
        """

        finder = getattr(self.module, "find_candidate_window", None)
        if finder is None:
            return None
        try:
            if self.accepts_config:
                return finder(config)
            return finder()
        except Exception:
            log.debug("Could not find a candidate %s window", self.display_name, exc_info=True)
            return None

    def has_tree(self, window: auto.Control) -> bool:
        return self.module.has_tree(window)

    def warm_up(self, window: auto.Control, timeout: float = 3.0) -> bool:
        return self.module.warm_up(window, timeout)

    def scan_window(self, window: auto.Control):
        return self.module.scan_window(window)

    def list_sidebar_chats(self, window: auto.Control) -> list[str]:
        return self.module.list_sidebar_chats(window)

    def select_chat(self, window: auto.Control, chat_name: str) -> tuple[bool, str]:
        return self.module.select_chat(window, chat_name)

    def send_message(
        self,
        window: auto.Control,
        message: str,
        attachments: tuple[str, ...] = (),
        preserve_draft: bool = True,
        config: Config | None = None,
    ):
        if self.accepts_config:
            return self.module.send_message(
                window,
                message,
                attachments=attachments,
                preserve_draft=preserve_draft,
                config=config,
            )
        return self.module.send_message(
            window,
            message,
            attachments=attachments,
            preserve_draft=preserve_draft,
        )

    def dismiss_modal(self, window: auto.Control, timeout: float = 2.0) -> bool:
        return self.module.dismiss_modal(window, timeout=timeout)

    def launch(self, config: Config) -> bool:
        if not self.aumid_field:
            try:
                return bool(self.module.launch(config))
            except Exception:
                log.exception("Could not launch %s", self.display_name)
                return False
        aumid = getattr(config, self.aumid_field, "") or ""
        if not aumid:
            return False
        try:
            subprocess.Popen(
                ["explorer.exe", rf"shell:AppsFolder\{aumid}"],
                close_fds=True,
            )
            log.info("Launching %s (%s)", self.display_name, aumid)
            return True
        except Exception:
            log.exception("Could not launch %s", self.display_name)
            return False


CLAUDE = AppAdapter("claude", "Claude", claude_uia, "claude_aumid")
CHATGPT = AppAdapter("chatgpt", "ChatGPT", chatgpt_uia, "chatgpt_aumid")
TERMINAL = AppAdapter(
    "terminal",
    "Terminal",
    terminal_uia,
    "",
    accepts_config=True,
)

# Automatic mode deliberately stays limited to Claude and ChatGPT.  Terminal
# text often contains the word "limit", so watching it automatically would
# produce false sends.
ALL_ADAPTERS = (CLAUDE, CHATGPT)


def adapter_for(key: str) -> AppAdapter:
    key = (key or "claude").strip().lower()
    if key == "chatgpt":
        return CHATGPT
    if key == "terminal":
        return TERMINAL
    return CLAUDE


def candidates_for(config: Config) -> tuple[AppAdapter, ...]:
    """Return the adapters to inspect, in priority order."""

    target = (config.app_target or "claude").strip().lower()
    if target == "chatgpt":
        return (CHATGPT,)
    if target == "terminal":
        return (TERMINAL,)
    if target == "auto":
        return ALL_ADAPTERS
    return (CLAUDE,)


def target_label(key: str) -> str:
    return _TARGET_LABELS.get((key or "").strip().lower(), "Claude")
