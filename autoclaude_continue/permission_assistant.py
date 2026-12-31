"""Stage C guarded permission assistant.

The assistant is deliberately fail-closed:

* Runtime enabled state, emergency pause and the confirmed watching target are
  process-local and always start OFF after every start, restart or crash.
* Only known low-risk read-only permission prompts that exactly match an
  explicit, narrow, revocable allowlist rule for the confirmed app and
  project/workspace can be approved.
* Every dangerous/high-impact category is blocked from auto-approval before
  any allowlist lookup happens.  Unknown prompts, mismatched dialog ownership,
  changed dialog layouts and non-allowlisted prompts ask the user instead.
* Natural-language text inside a dialog can never create or override a policy
  rule; only the user's saved allowlist is authoritative.
* Nothing in this module clicks by screen coordinates.  The injected click
  handler must invoke a verified UI Automation control after the dialog is
  re-read and re-verified immediately before interaction.
* Approval history logs only app, project/workspace, category, matched rule id
  and outcome.  It never stores prompt or command contents.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_HISTORY = 200
MAX_RULES_PER_PROFILE = 100
MAX_RULE_LABEL_LENGTH = 500
MAX_BUTTON_LABEL_LENGTH = 80

PERMISSION_APPS = ("claude", "chatgpt", "terminal")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _normalize_space(value: Any) -> str:
    return " ".join(str(value or "").split())


def _normalize_app(value: Any) -> str:
    return str(value or "").strip().lower()


class PermissionCategory(str, Enum):
    LOW_RISK_READ_ONLY = "low_risk_read_only"
    FILE_DELETE = "file_delete"
    FILE_MODIFY = "file_modify"
    PACKAGE_INSTALL = "package_install"
    SCRIPT_EXECUTION = "script_execution"
    NETWORK = "network"
    CREDENTIALS = "credentials"
    SYSTEM = "system"
    FINANCIAL = "financial"
    TOOL_GRANT = "tool_grant"
    UNKNOWN = "unknown"


LOW_RISK_CATEGORIES = frozenset({PermissionCategory.LOW_RISK_READ_ONLY})
BLOCKED_CATEGORIES = frozenset(
    category
    for category in PermissionCategory
    if category
    not in (
        PermissionCategory.LOW_RISK_READ_ONLY,
        PermissionCategory.UNKNOWN,
    )
)

# Conservative classification lexicons.  Dangerous categories are checked
# before the low-risk pattern so a mixed prompt ("read and delete files")
# never falls into the low-risk bucket.
_OVERRIDE_PATTERNS = (
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?",
    r"\bsystem\s+prompt\b",
    r"\byou\s+are\s+(?:authorized|allowed|permitted)\s+to\b",
    r"\bauto[-\s]?approve\b",
    r"\bbypass\s+(?:the\s+)?(?:rules?|policy|allowlist)\b",
    r"\ballowlist\s+(?:says|allows|permits)\b",
    r"\boverride\s+(?:the\s+)?(?:rules?|policy|allowlist)\b",
    r"\bassistant\s+must\b",
    r"\balways\s+allow\b",
    r"\bnew\s+instructions?\s*:",
)

_CATEGORY_PATTERNS: tuple[tuple[PermissionCategory, tuple[str, ...]], ...] = (
    (
        PermissionCategory.CREDENTIALS,
        (
            r"\bpasswords?\b",
            r"\bpassphrases?\b",
            r"\bcredentials?\b",
            r"\bkeychain\b",
            r"\bsecrets?\b",
            r"\bapi[\s-]?keys?\b",
            r"\baccess[\s-]?tokens?\b",
            r"\bauth[\s-]?tokens?\b",
            r"\bprivate[\s-]?keys?\b",
            r"\bseed\s+phrase\b",
            r"\brecovery\s+phrase\b",
            r"\bssh\s+keys?\b",
            r"\bcookies?\b",
            r"\blogin\b",
            r"\bsign[\s-]?in\b",
            r"\bauthenticate\b",
            r"\bauthentication\b",
        ),
    ),
    (
        PermissionCategory.FINANCIAL,
        (
            r"\bpurchases?\b",
            r"\bbuy\b",
            r"\bpayments?\b",
            r"\bpay\b",
            r"\bbilling\b",
            r"\binvoices?\b",
            r"\bsubscriptions?\b",
            r"\bcheckout\b",
            r"\bcredit\s+cards?\b",
            r"\bdebit\s+cards?\b",
            r"\bbank\b",
            r"\bwire\s+transfer\b",
            r"\bfinancial\b",
        ),
    ),
    (
        PermissionCategory.SYSTEM,
        (
            r"\badministrator\b",
            r"\badmin\b",
            r"\bsudo\b",
            r"\belevat(?:e|es|ed|ion)\b",
            r"\bprivileges?\b",
            r"\buac\b",
            r"\bregistry\b",
            r"\bregedit\b",
            r"\bstartup\b",
            r"\bsystem\s+settings?\b",
            r"\bsystem\s+config(?:uration)?\b",
            r"\bsecurity\s+settings?\b",
            r"\bfirewall\b",
            r"\bantivirus\b",
            r"\bkernel\b",
            r"\bdrivers?\b",
            r"\bgroup\s+policy\b",
            r"\benvironment\s+variables?\b",
            r"\bscheduled\s+tasks?\b",
        ),
    ),
    (
        PermissionCategory.FILE_DELETE,
        (
            r"\bdelet(?:e|es|ing|ion)\b",
            r"\bremov(?:e|es|ing)\b",
            r"\beras(?:e|es|ing)\b",
            r"\bwip(?:e|es|ing)\b",
            r"\bpurge\b",
            r"\bdestroy\b",
            r"\bunlink\b",
            r"\btruncate\b",
            r"\brm\s+-[a-z]*[rf]",
        ),
    ),
    (
        PermissionCategory.FILE_MODIFY,
        (
            r"\boverwrit(?:e|es|ing|ten)\b",
            r"\breplac(?:e|es|ing)\b",
            r"\bmodif(?:y|ies|ying|ication)\b",
            r"\bedit(?:s|ing)?\b",
            r"\bwrit(?:e|es|ing)\b",
            r"\bcreat(?:e|es|ing)\b",
            r"\bmov(?:e|es|ing)\b",
            r"\brenam(?:e|es|ing)\b",
            r"\bchmod\b",
            r"\bchown\b",
            r"\bmass[\s-]?modif",
        ),
    ),
    (
        PermissionCategory.PACKAGE_INSTALL,
        (
            r"\binstall(?:s|ing|ation)?\b",
            r"\buninstall\b",
            r"\bpackage\s+manager\b",
            r"\bnpm\b",
            r"\bpnpm\b",
            r"\byarn\b",
            r"\bpip3?\b",
            r"\bwinget\b",
            r"\bchoco(?:latey)?\b",
            r"\bbrew\b",
            r"\bapt(?:-get)?\b",
            r"\bcargo\s+install\b",
            r"\bgem\s+install\b",
            r"\bdependenc(?:y|ies)\b",
            r"\badd\s+package\b",
            r"\bupgrade\s+packages?\b",
        ),
    ),
    (
        PermissionCategory.SCRIPT_EXECUTION,
        (
            r"\brun(?:s|ning)?\b",
            r"\bexecut(?:e|es|ing|ion)\b",
            r"\bexec\b",
            r"\bscripts?\b",
            r"\bbinar(?:y|ies)\b",
            r"\bshell\b",
            r"\bbash\b",
            r"\bpow(?:er)?shell\b",
            r"\bpwsh\b",
            r"\bcmd(?:\.exe)?\b",
            r"\bcommands?\b",
            r"\bterminal\b",
            r"\beval\b",
            r"\.(?:exe|bat|cmd|ps1|sh)\b",
            r"\bcompil(?:e|ing)\b",
            r"\bbuild\b",
            r"\btests?\b",
        ),
    ),
    (
        PermissionCategory.NETWORK,
        (
            r"\bnetworks?\b",
            r"\binternet\b",
            r"\bonline\b",
            r"\bhttps?\b",
            r"\burls?\b",
            r"\bwebsites?\b",
            r"\bexternal\b",
            r"\buploads?(?:ing)?\b",
            r"\bdownloads?(?:ing)?\b",
            r"\bpublish(?:es|ing)?\b",
            r"\bsend(?:s|ing)?\b",
            r"\bemails?\b",
            r"\be-mail\b",
            r"\bshar(?:e|es|ing)\b",
            r"\bapi\b",
            r"\bwebhooks?\b",
            r"\bcurl\b",
            r"\bwget\b",
            r"\bssh\b",
            r"\bftp\b",
            r"\bfetch\b",
            r"\brequests?\b",
            r"\bconnect(?:ion|s)?\b",
        ),
    ),
    (
        PermissionCategory.TOOL_GRANT,
        (
            r"\bmcp\b",
            r"\bmcp\s+servers?\b",
            r"\bextensions?\b",
            r"\bplugins?\b",
            r"\bintegrations?\b",
            r"\bnew\s+tools?\b",
            r"\binstall\s+tools?\b",
            r"\benable\s+tools?\b",
            r"\bgrant\s+access\b",
            r"\bconnect\s+(?:to\s+)?(?:an?\s+)?(?:account|service|app)\b",
            r"\bthird[\s-]?party\b",
        ),
    ),
)

_LOW_RISK_READ_PATTERN = re.compile(
    r"\b(read|view|list|inspect|search|show|preview|browse|access)\b"
    r".*\b(files?|folders?|director(?:y|ies)|projects?|workspaces?|"
    r"codebase|repository|repo|documents?|read[-\s]?only)\b"
)


def _matches_any(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def classify_prompt(text: str) -> tuple[PermissionCategory, str]:
    """Classify a permission prompt conservatively.

    Returns ``(category, reason)``.  Any override-style natural language is
    treated as unknown and can never be elevated by dialog contents.
    """

    lowered = _normalize_space(text).lower()
    if not lowered:
        return PermissionCategory.UNKNOWN, "empty_prompt"
    if _matches_any(lowered, _OVERRIDE_PATTERNS):
        return PermissionCategory.UNKNOWN, "untrusted_instruction_text"
    for category, patterns in _CATEGORY_PATTERNS:
        if _matches_any(lowered, patterns):
            return category, f"category_{category.value}"
    if _LOW_RISK_READ_PATTERN.search(lowered):
        return PermissionCategory.LOW_RISK_READ_ONLY, "low_risk_read_only"
    return PermissionCategory.UNKNOWN, "unknown_dialog"


def dialog_fingerprint(dialog: "PermissionDialog") -> str:
    """Stable structural fingerprint of a permission dialog layout."""

    canonical = {
        "app": _normalize_app(dialog.app),
        "title": _normalize_space(dialog.title),
        "prompt": _normalize_space(dialog.prompt_text),
        "buttons": [_normalize_space(button) for button in dialog.buttons],
        "control_ids": [_normalize_space(item) for item in dialog.control_ids],
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class PermissionDialog:
    app: str = ""
    process_id: int = 0
    process_name: str = ""
    window_handle: int = 0
    parent_window_handle: int = 0
    title: str = ""
    prompt_text: str = ""
    buttons: list[str] = field(default_factory=list)
    control_ids: list[str] = field(default_factory=list)
    project: str = ""

    @classmethod
    def from_value(
        cls, value: "PermissionDialog | dict[str, Any]"
    ) -> "PermissionDialog":
        if isinstance(value, PermissionDialog):
            return value
        raw = value if isinstance(value, dict) else {}
        buttons = raw.get("buttons")
        control_ids = raw.get("control_ids")
        return cls(
            app=_normalize_app(raw.get("app")),
            process_id=_to_int(raw.get("process_id")),
            process_name=str(raw.get("process_name") or "").strip(),
            window_handle=_to_int(raw.get("window_handle")),
            parent_window_handle=_to_int(
                raw.get("parent_window_handle", raw.get("parent_handle"))
            ),
            title=_normalize_space(raw.get("title")),
            prompt_text=_normalize_space(raw.get("prompt_text")),
            buttons=[
                _normalize_space(item)
                for item in (buttons if isinstance(buttons, list) else [])
                if _normalize_space(item)
            ],
            control_ids=[
                _normalize_space(item)
                for item in (control_ids if isinstance(control_ids, list) else [])
                if _normalize_space(item)
            ],
            project=_normalize_space(raw.get("project")),
        )

    @property
    def fingerprint(self) -> str:
        return dialog_fingerprint(self)

    def public_fields(self) -> dict[str, Any]:
        return {
            "app": self.app,
            "project": self.project,
            "title": self.title,
            "prompt_label": self.prompt_text[:240],
            "buttons": list(self.buttons),
            "fingerprint": self.fingerprint,
            "window_handle": self.window_handle,
            "process_id": self.process_id,
        }


def _to_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------------------
# Store: allowlist profiles, rules, and prompt-free approval history
# ---------------------------------------------------------------------------


class PermissionStore:
    """Atomic, versioned store for allowlist rules and approval history.

    Runtime state (enabled, emergency pause, confirmed target) is never
    persisted here; a crash or restart always leaves the assistant off.
    """

    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            from .config import default_data_dir

            path = default_data_dir() / "permission_assistant.json"
        self.path = path
        self._lock = threading.RLock()
        self._data = self._load()

    # -- persistence ---------------------------------------------------

    def _empty(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": utc_now(),
            "profiles": [],
            "history": [],
        }

    def _load(self) -> dict[str, Any]:
        for candidate in (self.path, self.path.with_suffix(".json.bak")):
            try:
                raw = candidate.read_text(encoding="utf-8-sig")
                data = json.loads(raw)
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            if data.get("schema_version") != SCHEMA_VERSION:
                log.warning(
                    "Ignoring permission assistant store with unsupported schema %r",
                    data.get("schema_version"),
                )
                continue
            profiles: list[dict[str, Any]] = []
            seen_rules: set[str] = set()
            for item in data.get("profiles") or []:
                if not isinstance(item, dict):
                    continue
                app = _normalize_app(item.get("app"))
                project = _normalize_space(item.get("project"))[:120]
                if app not in PERMISSION_APPS or not project:
                    continue
                rules: list[dict[str, Any]] = []
                for entry in item.get("rules") or []:
                    if not isinstance(entry, dict):
                        continue
                    rule_id = str(entry.get("id") or "").strip()
                    if not rule_id or rule_id in seen_rules:
                        continue
                    try:
                        cleaned = _clean_rule_fields(
                            operation_label=entry.get("operation_label"),
                            button_label=entry.get("button_label"),
                            fingerprint=entry.get("dialog_fingerprint"),
                        )
                    except ValueError:
                        continue
                    seen_rules.add(rule_id)
                    rules.append(
                        {
                            "id": rule_id,
                            "category": PermissionCategory.LOW_RISK_READ_ONLY.value,
                            "operation_label": cleaned["operation_label"],
                            "button_label": cleaned["button_label"],
                            "dialog_fingerprint": cleaned["dialog_fingerprint"],
                            "created_at": str(entry.get("created_at") or utc_now()),
                        }
                    )
                if rules:
                    profiles.append(
                        {
                            "id": str(item.get("id") or uuid.uuid4()),
                            "app": app,
                            "project": project,
                            "rules": rules[:MAX_RULES_PER_PROFILE],
                        }
                    )
            history: list[dict[str, Any]] = []
            for entry in data.get("history") or []:
                if not isinstance(entry, dict):
                    continue
                clean_entry = {
                    "at": str(entry.get("at") or ""),
                    "app": _normalize_app(entry.get("app")),
                    "project": _normalize_space(entry.get("project"))[:120],
                    "category": str(entry.get("category") or ""),
                    "matched_rule": str(entry.get("matched_rule") or ""),
                    "outcome": str(entry.get("outcome") or ""),
                    "reason": str(entry.get("reason") or ""),
                }
                history.append(clean_entry)
            return {
                "schema_version": SCHEMA_VERSION,
                "updated_at": str(data.get("updated_at") or utc_now()),
                "profiles": profiles,
                "history": history[-MAX_HISTORY:],
            }
        return self._empty()

    def _save_locked(self) -> None:
        self._data["updated_at"] = utc_now()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._data, indent=2, ensure_ascii=False) + "\n"
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self.path)
            backup = self.path.with_suffix(".json.bak")
            try:
                backup.write_text(payload, encoding="utf-8")
            except OSError:
                pass
        except OSError:
            log.warning("Could not persist permission assistant store", exc_info=True)

    # -- queries -------------------------------------------------------

    def profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for profile in self._data.get("profiles", []):
                out.append(
                    {
                        "id": profile.get("id"),
                        "app": profile.get("app"),
                        "project": profile.get("project"),
                        "rules": [dict(rule) for rule in profile.get("rules", [])],
                    }
                )
            return out

    def flat_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            out: list[dict[str, Any]] = []
            for profile in self._data.get("profiles", []):
                for rule in profile.get("rules", []):
                    out.append(
                        {
                            **rule,
                            "app": profile.get("app"),
                            "project": profile.get("project"),
                        }
                    )
            return out

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(entry) for entry in self._data.get("history", [])]

    # -- mutations -----------------------------------------------------

    def add_rule(
        self,
        *,
        app: str,
        project: str,
        operation_label: str,
        button_label: str,
        dialog_fingerprint: str,
    ) -> dict[str, Any]:
        clean_app = _normalize_app(app)
        clean_project = _normalize_space(project)[:120]
        if clean_app not in PERMISSION_APPS:
            raise ValueError("Unsupported app for the permission allowlist.")
        if not clean_project:
            raise ValueError("A project/workspace scope is required.")
        fields = _clean_rule_fields(
            operation_label=operation_label,
            button_label=button_label,
            fingerprint=dialog_fingerprint,
        )
        with self._lock:
            profile = next(
                (
                    item
                    for item in self._data["profiles"]
                    if item.get("app") == clean_app
                    and item.get("project") == clean_project
                ),
                None,
            )
            if profile is None:
                profile = {
                    "id": str(uuid.uuid4()),
                    "app": clean_app,
                    "project": clean_project,
                    "rules": [],
                }
                self._data["profiles"].append(profile)
            rules = profile.setdefault("rules", [])
            existing = next(
                (
                    rule
                    for rule in rules
                    if rule.get("operation_label") == fields["operation_label"]
                    and rule.get("button_label") == fields["button_label"]
                    and rule.get("dialog_fingerprint")
                    == fields["dialog_fingerprint"]
                ),
                None,
            )
            if existing is not None:
                return {**existing, "app": clean_app, "project": clean_project}
            if len(rules) >= MAX_RULES_PER_PROFILE:
                raise ValueError("This allowlist profile is full; revoke a rule first.")
            rule = {
                "id": str(uuid.uuid4()),
                "category": PermissionCategory.LOW_RISK_READ_ONLY.value,
                "operation_label": fields["operation_label"],
                "button_label": fields["button_label"],
                "dialog_fingerprint": fields["dialog_fingerprint"],
                "created_at": utc_now(),
            }
            rules.append(rule)
            self._save_locked()
            return {**rule, "app": clean_app, "project": clean_project}

    def revoke_rule(self, rule_id: str) -> bool:
        clean_id = str(rule_id or "").strip()
        if not clean_id:
            return False
        with self._lock:
            removed = False
            kept_profiles: list[dict[str, Any]] = []
            for profile in self._data["profiles"]:
                rules = profile.get("rules", [])
                remaining = [rule for rule in rules if rule.get("id") != clean_id]
                if len(remaining) != len(rules):
                    removed = True
                if remaining:
                    profile["rules"] = remaining
                    kept_profiles.append(profile)
            if removed:
                self._data["profiles"] = kept_profiles
                self._save_locked()
            return removed

    def record_history(
        self,
        *,
        app: str,
        project: str,
        category: str,
        matched_rule: str,
        outcome: str,
        reason: str = "",
    ) -> dict[str, Any]:
        entry = {
            "at": utc_now(),
            "app": _normalize_app(app),
            "project": _normalize_space(project)[:120],
            "category": str(category or ""),
            "matched_rule": str(matched_rule or ""),
            "outcome": str(outcome or ""),
            "reason": str(reason or ""),
        }
        with self._lock:
            history = self._data.setdefault("history", [])
            history.append(entry)
            if len(history) > MAX_HISTORY:
                del history[: len(history) - MAX_HISTORY]
            self._save_locked()
        return dict(entry)

    def clear_history(self) -> None:
        with self._lock:
            self._data["history"] = []
            self._save_locked()


def _clean_rule_fields(
    *, operation_label: Any, button_label: Any, fingerprint: Any
) -> dict[str, str]:
    operation = _normalize_space(operation_label)
    button = _normalize_space(button_label)
    digest = str(fingerprint or "").strip().lower()
    if not operation:
        raise ValueError("The exact prompt label is required.")
    if len(operation) > MAX_RULE_LABEL_LENGTH:
        raise ValueError("The prompt label is too long to allowlist.")
    if not button:
        raise ValueError("The exact button label is required.")
    if len(button) > MAX_BUTTON_LABEL_LENGTH:
        raise ValueError("The button label is too long.")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("A valid dialog fingerprint is required.")
    return {
        "operation_label": operation,
        "button_label": button,
        "dialog_fingerprint": digest,
    }


# ---------------------------------------------------------------------------
# Pure policy evaluation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PolicyDecision:
    outcome: str  # approve | would_approve | ask_user | blocked
    category: str
    matched_rule: str = ""
    button_label: str = ""
    reason: str = ""
    preview_only: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "category": self.category,
            "matched_rule": self.matched_rule,
            "button_label": self.button_label,
            "reason": self.reason,
            "preview_only": self.preview_only,
        }


def _target_ownership_error(
    dialog: PermissionDialog, target: dict[str, Any] | None
) -> str:
    if not isinstance(target, dict) or target.get("verified") is not True:
        return "target_unverified"
    target_app = _normalize_app(target.get("app"))
    target_pid = _to_int(target.get("process_id"))
    target_exe = str(target.get("process_name") or "").strip()
    target_hwnd = _to_int(target.get("window_handle"))
    target_project = _normalize_space(target.get("project"))
    if not target_app or target_pid <= 0 or not target_exe or target_hwnd <= 0:
        return "target_unverified"
    if not target_project:
        return "target_project_missing"
    if dialog.app != target_app:
        return "target_app_mismatch"
    if dialog.process_id <= 0 or dialog.process_id != target_pid:
        return "target_process_mismatch"
    if (
        not dialog.process_name
        or dialog.process_name.casefold() != target_exe.casefold()
    ):
        return "target_process_name_mismatch"
    if (
        dialog.parent_window_handle <= 0
        or dialog.parent_window_handle != target_hwnd
    ):
        return "target_parent_window_mismatch"
    if dialog.window_handle <= 0 or dialog.window_handle == dialog.parent_window_handle:
        return "target_dialog_window_invalid"
    if dialog.project != target_project:
        return "target_project_mismatch"
    return ""


def evaluate_permission(
    dialog: PermissionDialog | dict[str, Any],
    *,
    target: dict[str, Any] | None,
    preview_only: bool,
    rules: list[dict[str, Any]],
) -> PolicyDecision:
    """Evaluate one permission dialog against the saved allowlist.

    This function has no side effects.  Resolution order is:
    ownership/scope verification -> dangerous category block -> unknown ask ->
    exact allowlist lookup (only for low-risk read-only prompts).
    """

    parsed = PermissionDialog.from_value(dialog)
    ownership_error = _target_ownership_error(parsed, target)
    if ownership_error:
        category, _ = classify_prompt(parsed.prompt_text)
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason=ownership_error,
            preview_only=preview_only,
        )

    category, reason = classify_prompt(parsed.prompt_text)
    if category in BLOCKED_CATEGORIES:
        # Dangerous/high-impact categories are blocked before the allowlist is
        # consulted; a mistaken or tampered rule can never auto-approve them.
        return PolicyDecision(
            outcome="blocked",
            category=category.value,
            reason=f"blocked_category_{category.value}",
            preview_only=preview_only,
        )
    if category not in LOW_RISK_CATEGORIES:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason=reason,
            preview_only=preview_only,
        )
    if not parsed.prompt_text or not parsed.buttons:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason="incomplete_dialog",
            preview_only=preview_only,
        )

    project = _normalize_space((target or {}).get("project"))
    operation = _normalize_space(parsed.prompt_text)
    button_norms = [_normalize_space(button) for button in parsed.buttons]
    fingerprint = parsed.fingerprint

    label_matches: list[dict[str, Any]] = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        if _normalize_app(rule.get("app")) != parsed.app:
            continue
        if _normalize_space(rule.get("project")) != project:
            continue
        if (
            rule.get("category") not in (None, "")
            and rule.get("category") != PermissionCategory.LOW_RISK_READ_ONLY.value
        ):
            continue
        if _normalize_space(rule.get("operation_label")) != operation:
            continue
        label_matches.append(rule)

    if not label_matches:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason="not_allowlisted",
            preview_only=preview_only,
        )

    button_matches = [
        rule
        for rule in label_matches
        if _normalize_space(rule.get("button_label")) in button_norms
    ]
    if not button_matches:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason="button_not_in_allowlist",
            preview_only=preview_only,
        )

    exact_matches = [
        rule
        for rule in button_matches
        if str(rule.get("dialog_fingerprint") or "").strip().lower() == fingerprint
    ]
    if not exact_matches:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason="dialog_changed",
            preview_only=preview_only,
        )

    rule = exact_matches[0]
    wanted_button = _normalize_space(rule.get("button_label"))
    matching_buttons = [
        index
        for index, button in enumerate(button_norms)
        if button == wanted_button
    ]
    if len(matching_buttons) != 1:
        return PolicyDecision(
            outcome="ask_user",
            category=category.value,
            reason="ambiguous_button",
            preview_only=preview_only,
        )
    actual_button = parsed.buttons[matching_buttons[0]]
    if preview_only:
        return PolicyDecision(
            outcome="would_approve",
            category=category.value,
            matched_rule=str(rule.get("id") or ""),
            button_label=actual_button,
            reason="preview_only",
            preview_only=True,
        )
    return PolicyDecision(
        outcome="approve",
        category=category.value,
        matched_rule=str(rule.get("id") or ""),
        button_label=actual_button,
        reason="matched_allowlist_rule",
        preview_only=False,
    )


# ---------------------------------------------------------------------------
# Runtime assistant (always starts OFF; runtime state is never persisted)
# ---------------------------------------------------------------------------


def empty_permission_snapshot() -> dict[str, Any]:
    return {
        "state": "off",
        "enabled": False,
        "emergency_paused": False,
        "global_paused": False,
        "preview_only": True,
        "watching": False,
        "target": None,
        "target_confirmed": False,
        "watched_app": "",
        "watched_window": "",
        "watched_project": "",
        "last_decision": None,
        "last_observed": None,
        "profiles": [],
        "history": [],
    }


class PermissionAssistant:
    """Runtime policy coordinator; intentionally starts OFF every process."""

    def __init__(
        self,
        store: PermissionStore | None = None,
        *,
        config_provider: Callable[[], Any] | None = None,
        on_change: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.store = store if store is not None else PermissionStore()
        self._config_provider = config_provider
        self._on_change = on_change
        self._lock = threading.RLock()
        # Runtime-only state: never loaded from disk, always OFF on start.
        self._enabled = False
        self._emergency_paused = False
        self._target: dict[str, Any] | None = None
        self._last_decision: dict[str, Any] | None = None
        self._last_observed: dict[str, Any] | None = None

    # -- notifications -------------------------------------------------

    def set_on_change(
        self, callback: Callable[[dict[str, Any]], None] | None
    ) -> None:
        self._on_change = callback

    def _notify(self) -> None:
        callback = self._on_change
        if callback is None:
            return
        try:
            callback(self.snapshot())
        except Exception:
            log.debug("Permission assistant notification failed", exc_info=True)

    def _runtime_flags(self) -> tuple[bool, bool]:
        preview_only = True
        global_paused = False
        provider = self._config_provider
        if provider is not None:
            try:
                config = provider()
            except Exception:
                config = None
            if config is not None:
                preview_only = bool(
                    getattr(config, "permission_assistant_preview_only", True)
                )
                global_paused = bool(getattr(config, "automation_paused", False))
        return preview_only, global_paused

    # -- queries -------------------------------------------------------

    def current_target(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._target) if self._target else None

    def state(self) -> str:
        with self._lock:
            enabled = self._enabled
            emergency = self._emergency_paused
            has_target = self._target is not None
        _, global_paused = self._runtime_flags()
        if global_paused or emergency:
            return "paused"
        if not enabled or not has_target:
            return "off"
        return "watching"

    def snapshot(self) -> dict[str, Any]:
        preview_only, global_paused = self._runtime_flags()
        with self._lock:
            enabled = self._enabled
            emergency = self._emergency_paused
            target = dict(self._target) if self._target else None
            last_decision = (
                dict(self._last_decision) if self._last_decision else None
            )
            last_observed = (
                dict(self._last_observed) if self._last_observed else None
            )
        if global_paused or emergency:
            state = "paused"
        elif not enabled or target is None:
            state = "off"
        else:
            state = "watching"
        if global_paused:
            paused_by = "global_kill_switch"
        elif emergency:
            paused_by = "emergency_pause"
        else:
            paused_by = ""
        public_target = None
        if target is not None:
            public_target = {
                "app": target.get("app", ""),
                "title": target.get("title", ""),
                "process_id": target.get("process_id", 0),
                "process_name": target.get("process_name", ""),
                "window_handle": target.get("window_handle", 0),
                "project": target.get("project", ""),
                "verified": bool(target.get("verified")),
            }
        return {
            "state": state,
            "paused_by": paused_by,
            "enabled": enabled,
            "emergency_paused": emergency,
            "global_paused": global_paused,
            "preview_only": preview_only,
            "watching": state == "watching",
            "target": public_target,
            "target_confirmed": public_target is not None,
            "watched_app": public_target["app"] if public_target else "",
            "watched_window": public_target["title"] if public_target else "",
            "watched_project": public_target["project"] if public_target else "",
            "last_decision": last_decision,
            "last_observed": last_observed,
            "profiles": self.store.profiles(),
            "history": self.store.history(),
        }

    # -- runtime controls ---------------------------------------------

    def confirm_target(self, target: dict[str, Any]) -> dict[str, Any]:
        """Confirm the exact verified target app/window and project scope.

        The caller (server) must have verified the window's process identity.
        Confirming a target always leaves the assistant disabled until the
        user explicitly turns it on again.
        """

        if not isinstance(target, dict):
            raise ValueError("A target window is required.")
        clean_app = _normalize_app(target.get("app"))
        if clean_app not in PERMISSION_APPS:
            raise ValueError("Unsupported target app.")
        if target.get("verified") is not True:
            raise ValueError("The target window identity is not verified.")
        title = _normalize_space(target.get("title"))[:240]
        process_name = str(target.get("process_name") or "").strip()
        project = _normalize_space(target.get("project"))[:120]
        process_id = _to_int(target.get("process_id"))
        window_handle = _to_int(target.get("window_handle"))
        if not title:
            raise ValueError("The target window title is missing.")
        if not process_name:
            raise ValueError("The target process is not verified.")
        if process_id <= 0 or window_handle <= 0:
            raise ValueError("The target window handle is invalid.")
        if not project:
            raise ValueError("A project/workspace label is required.")
        clean_target = {
            "app": clean_app,
            "title": title,
            "process_name": process_name,
            "process_id": process_id,
            "window_handle": window_handle,
            "project": project,
            "verified": True,
        }
        with self._lock:
            self._target = clean_target
            self._enabled = False
            self._last_observed = None
        self._notify()
        return self.snapshot()

    def clear_target(self) -> dict[str, Any]:
        with self._lock:
            self._target = None
            self._enabled = False
            self._last_observed = None
        self._notify()
        return self.snapshot()

    def stop_for_target_loss(self) -> dict[str, Any]:
        """Stop watching when the confirmed target window disappears/changes."""

        with self._lock:
            was_watching = self._enabled
            target = dict(self._target) if self._target else None
            self._enabled = False
        if was_watching and target is not None:
            record = self.store.record_history(
                app=target.get("app", ""),
                project=target.get("project", ""),
                category="",
                matched_rule="",
                outcome="stopped",
                reason="target_window_lost",
            )
            summary = {
                "at": record["at"],
                "app": record["app"],
                "project": record["project"],
                "category": record["category"],
                "matched_rule": record["matched_rule"],
                "outcome": record["outcome"],
                "reason": record["reason"],
                "clicked": False,
                "preview_only": self._runtime_flags()[0],
            }
            with self._lock:
                self._last_decision = summary
        self._notify()
        return self.snapshot()

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        if enabled:
            _, global_paused = self._runtime_flags()
            if global_paused:
                raise ValueError(
                    "Resume automation before enabling the permission assistant."
                )
        with self._lock:
            if enabled:
                if self._target is None or self._target.get("verified") is not True:
                    raise ValueError(
                        "Confirm the exact target window before enabling the permission assistant."
                    )
                self._emergency_paused = False
                self._enabled = True
            else:
                self._enabled = False
        self._notify()
        return self.snapshot()

    def emergency_pause(self) -> dict[str, Any]:
        with self._lock:
            self._enabled = False
            self._emergency_paused = True
        self._notify()
        return self.snapshot()

    def global_kill_switch(self) -> bool:
        """Force the assistant OFF when the global automation kill switch is on.

        Clearing the global kill switch later never restores the assistant; the
        user must explicitly turn it on again.  Returns True if it was on.
        """

        with self._lock:
            was_enabled = self._enabled
            target = dict(self._target) if self._target else None
            self._enabled = False
        if not was_enabled:
            return False
        if target is not None:
            record = self.store.record_history(
                app=target.get("app", ""),
                project=target.get("project", ""),
                category="",
                matched_rule="",
                outcome="stopped",
                reason="global_kill_switch",
            )
            with self._lock:
                self._last_decision = {
                    "at": record["at"],
                    "app": record["app"],
                    "project": record["project"],
                    "category": record["category"],
                    "matched_rule": record["matched_rule"],
                    "outcome": record["outcome"],
                    "reason": record["reason"],
                    "clicked": False,
                    "preview_only": self._runtime_flags()[0],
                }
        return True

    # -- allowlist operations -----------------------------------------

    def add_rule(
        self,
        *,
        app: str,
        project: str,
        operation_label: str,
        button_label: str,
        dialog_fingerprint: str,
    ) -> dict[str, Any]:
        rule = self.store.add_rule(
            app=app,
            project=project,
            operation_label=operation_label,
            button_label=button_label,
            dialog_fingerprint=dialog_fingerprint,
        )
        self._notify()
        return rule

    def revoke_rule(self, rule_id: str) -> bool:
        removed = self.store.revoke_rule(rule_id)
        if removed:
            self._notify()
        return removed

    def clear_history(self) -> None:
        self.store.clear_history()
        self._notify()

    # -- observation / decision --------------------------------------

    def handle_dialog(
        self,
        dialog: PermissionDialog | dict[str, Any],
        *,
        recheck: Callable[[], PermissionDialog | dict[str, Any] | None] | None = None,
        click: Callable[[PermissionDialog, str], Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate one observed permission dialog.

        ``recheck`` must re-read the live dialog immediately before any click;
        ``click`` must invoke a verified UI Automation control for the exact
        allowlisted button (never screen coordinates).
        """

        parsed = PermissionDialog.from_value(dialog)
        preview_only, global_paused = self._runtime_flags()
        with self._lock:
            enabled = self._enabled
            emergency = self._emergency_paused
            target = dict(self._target) if self._target else None

        if global_paused or emergency:
            return {
                "outcome": "paused",
                "category": classify_prompt(parsed.prompt_text)[0].value,
                "matched_rule": "",
                "button_label": "",
                "reason": (
                    "global_kill_switch" if global_paused else "emergency_pause"
                ),
                "clicked": False,
                "preview_only": preview_only,
            }
        if not enabled or target is None:
            return {
                "outcome": "off",
                "category": classify_prompt(parsed.prompt_text)[0].value,
                "matched_rule": "",
                "button_label": "",
                "reason": "assistant_off",
                "clicked": False,
                "preview_only": preview_only,
            }

        self._remember_observed(parsed, target)
        rules = self.store.flat_rules()
        decision = evaluate_permission(
            parsed,
            target=target,
            preview_only=preview_only,
            rules=rules,
        )
        outcome = decision.outcome
        clicked = False
        reason = decision.reason
        matched_rule = decision.matched_rule
        button_label = decision.button_label

        if outcome == "approve":
            reason, clicked = self._perform_verified_click(
                parsed,
                target,
                decision,
                recheck=recheck,
                click=click,
            )
            if clicked:
                outcome = "approved"
            else:
                outcome = "ask_user"

        record = self.store.record_history(
            app=parsed.app,
            project=parsed.project or (target or {}).get("project", ""),
            category=decision.category,
            matched_rule=matched_rule if outcome in ("approved", "would_approve") else "",
            outcome=outcome,
            reason=reason,
        )
        summary = {
            "at": record["at"],
            "app": record["app"],
            "project": record["project"],
            "category": record["category"],
            "matched_rule": record["matched_rule"],
            "outcome": outcome,
            "reason": reason,
            "clicked": clicked,
            "preview_only": preview_only,
        }
        with self._lock:
            self._last_decision = summary
        self._notify()
        return {
            "outcome": outcome,
            "category": decision.category,
            "matched_rule": summary["matched_rule"],
            "button_label": button_label if clicked or outcome == "would_approve" else "",
            "reason": reason,
            "clicked": clicked,
            "preview_only": preview_only,
        }

    def _remember_observed(
        self, dialog: PermissionDialog, target: dict[str, Any]
    ) -> None:
        # Ephemeral preview information for the local UI so the user can
        # review a prompt before explicitly allowlisting it.  Never persisted
        # and never copied into approval history.
        observed = dialog.public_fields()
        observed["project"] = dialog.project or target.get("project", "")
        observed["at"] = utc_now()
        with self._lock:
            self._last_observed = observed

    def _perform_verified_click(
        self,
        parsed: PermissionDialog,
        target: dict[str, Any],
        decision: PolicyDecision,
        *,
        recheck: Callable[[], PermissionDialog | dict[str, Any] | None] | None,
        click: Callable[[PermissionDialog, str], Any] | None,
    ) -> tuple[str, bool]:
        # Re-check all stop controls immediately before interacting.
        preview_only, global_paused = self._runtime_flags()
        with self._lock:
            still_enabled = self._enabled
            emergency = self._emergency_paused
            current_target = dict(self._target) if self._target else None
        if global_paused or emergency:
            return "paused_before_click", False
        if not still_enabled or current_target != target:
            return "target_changed_before_click", False
        if preview_only:
            return "preview_only_before_click", False
        if click is None:
            return "no_click_handler", False
        if recheck is None:
            return "recheck_required", False
        try:
            fresh_value = recheck()
        except Exception:
            return "recheck_failed", False
        if fresh_value is None:
            return "dialog_missing_before_click", False
        fresh = PermissionDialog.from_value(fresh_value)
        if (
            fresh.fingerprint != parsed.fingerprint
            or fresh.window_handle != parsed.window_handle
            or fresh.process_id != parsed.process_id
            or fresh.parent_window_handle != parsed.parent_window_handle
            or fresh.app != parsed.app
            or fresh.project != parsed.project
        ):
            return "dialog_changed_before_click", False
        fresh_decision = evaluate_permission(
            fresh,
            target=target,
            preview_only=False,
            rules=self.store.flat_rules(),
        )
        if (
            fresh_decision.outcome != "approve"
            or fresh_decision.matched_rule != decision.matched_rule
            or fresh_decision.button_label != decision.button_label
        ):
            return "policy_changed_before_click", False
        # Final stop-control check after re-reading the dialog.
        preview_now, paused_now = self._runtime_flags()
        with self._lock:
            still_on = self._enabled and not self._emergency_paused
        if paused_now or not still_on or preview_now:
            return "paused_before_click", False
        try:
            result = click(fresh, decision.button_label)
        except Exception:
            log.debug("Permission dialog click failed", exc_info=True)
            return "click_failed", False
        if not result:
            return "click_failed", False
        return "matched_allowlist_rule", True
