"""Durable, versioned automation run state.

The automator used to keep its duplicate-send guards in memory only.  A crash
or restart could therefore forget that a continuation had already been
submitted.  This module persists the active task (and a bounded history) in an
atomic, versioned JSON file, validates every state transition, and reconciles
interrupted work on startup.

Prompt contents are never written here; only hashes and identities are stored.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_TASKS_KEPT = 50
MAX_HISTORY_PER_TASK = 80


class TaskStatus(str, Enum):
    DRAFT = "draft"
    QUEUED = "queued"
    WAITING_FOR_LIMIT = "waiting_for_limit"
    READY = "ready"
    SENDING = "sending"
    SUBMITTED_UNCONFIRMED = "submitted_unconfirmed"
    SUBMITTED_CONFIRMED = "submitted_confirmed"
    WAITING_FOR_RESPONSE = "waiting_for_response"
    RESPONSE_COMPLETE = "response_complete"
    NEEDS_USER_REVIEW = "needs_user_review"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    FAILED = "failed"


# Explicit, directional transition table.  Everything not listed is rejected.
VALID_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.DRAFT: frozenset(
        {
            TaskStatus.QUEUED,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.NEEDS_USER_REVIEW,
        }
    ),
    TaskStatus.QUEUED: frozenset(
        {
            TaskStatus.WAITING_FOR_LIMIT,
            TaskStatus.READY,
            TaskStatus.SENDING,
            TaskStatus.SUBMITTED_UNCONFIRMED,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.WAITING_FOR_LIMIT: frozenset(
        {
            TaskStatus.READY,
            TaskStatus.SENDING,
            TaskStatus.SUBMITTED_UNCONFIRMED,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.READY: frozenset(
        {
            TaskStatus.SENDING,
            TaskStatus.WAITING_FOR_LIMIT,
            TaskStatus.SUBMITTED_UNCONFIRMED,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.SENDING: frozenset(
        {
            TaskStatus.SUBMITTED_CONFIRMED,
            TaskStatus.SUBMITTED_UNCONFIRMED,
            TaskStatus.WAITING_FOR_LIMIT,
            TaskStatus.READY,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.SUBMITTED_UNCONFIRMED: frozenset(
        {
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.PAUSED,
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.SUBMITTED_CONFIRMED: frozenset(
        {
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.WAITING_FOR_RESPONSE: frozenset(
        {
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
            TaskStatus.FAILED,
        }
    ),
    TaskStatus.RESPONSE_COMPLETE: frozenset(),
    TaskStatus.NEEDS_USER_REVIEW: frozenset(
        {
            TaskStatus.QUEUED,
            TaskStatus.READY,
            TaskStatus.WAITING_FOR_LIMIT,
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.SENDING,
            TaskStatus.PAUSED,
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.PAUSED: frozenset(
        {
            TaskStatus.QUEUED,
            TaskStatus.READY,
            TaskStatus.WAITING_FOR_LIMIT,
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.FAILED: frozenset(
        {
            TaskStatus.QUEUED,
            TaskStatus.READY,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.PAUSED,
            TaskStatus.CANCELLED,
        }
    ),
    TaskStatus.CANCELLED: frozenset(),
}

ACTIVE_STATUSES = frozenset(
    {
        TaskStatus.DRAFT,
        TaskStatus.QUEUED,
        TaskStatus.WAITING_FOR_LIMIT,
        TaskStatus.READY,
        TaskStatus.SENDING,
        TaskStatus.SUBMITTED_UNCONFIRMED,
        TaskStatus.SUBMITTED_CONFIRMED,
        TaskStatus.WAITING_FOR_RESPONSE,
        TaskStatus.NEEDS_USER_REVIEW,
    }
)
SUBMITTED_STATUSES = frozenset(
    {
        TaskStatus.SUBMITTED_UNCONFIRMED,
        TaskStatus.SUBMITTED_CONFIRMED,
        TaskStatus.WAITING_FOR_RESPONSE,
        TaskStatus.RESPONSE_COMPLETE,
    }
)
TERMINAL_STATUSES = frozenset(
    {TaskStatus.CANCELLED, TaskStatus.RESPONSE_COMPLETE}
)

# Statuses that were in flight when the process stopped.  None of them may be
# resumed automatically after a restart: the user must review and opt in.
INTERRUPTED_STATUSES = frozenset(
    {
        TaskStatus.QUEUED,
        TaskStatus.WAITING_FOR_LIMIT,
        TaskStatus.READY,
        TaskStatus.SENDING,
        TaskStatus.SUBMITTED_UNCONFIRMED,
        TaskStatus.SUBMITTED_CONFIRMED,
        TaskStatus.WAITING_FOR_RESPONSE,
    }
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_message(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def idempotency_key(
    *,
    provider: str,
    chat_name: str,
    message_hash: str,
    attachment_manifest_hash: str,
    episode: str = "",
) -> str:
    raw = "|".join(
        (
            (provider or "").strip().lower(),
            (chat_name or "").strip().lower(),
            message_hash,
            attachment_manifest_hash,
            (episode or "").strip(),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class TaskRecord:
    id: str
    queue_id: str
    provider: str
    chat_name: str
    chat_id: str
    message_hash: str
    attachment_manifest_hash: str
    status: str
    idempotency_key: str
    created_at: str
    updated_at: str
    attachment_count: int = 0
    episode: str = ""
    last_attempt_at: str | None = None
    confirmed_submission: bool = False
    submission_attempted: bool = False
    observed_response_state: str = "unknown"
    completion_status: str = ""
    cancellation_status: str = ""
    expected_chat_title: str = ""
    composer_fingerprint: str = ""
    response_fingerprint: str = ""
    limit_reset_at: str | None = None
    limit_source: str = ""
    limit_confidence: float = 0.0
    last_reason: str = ""
    resume_requires_opt_in: bool = False
    manual_intervention: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskRecord":
        known = set(cls.__dataclass_fields__)
        clean = {key: value for key, value in data.items() if key in known}
        if not isinstance(clean.get("history"), list):
            clean["history"] = []
        return cls(**clean)

    @property
    def status_enum(self) -> TaskStatus:
        return TaskStatus(self.status)

    @property
    def is_active(self) -> bool:
        return self.status_enum in ACTIVE_STATUSES

    @property
    def is_submitted(self) -> bool:
        return (
            self.status_enum in SUBMITTED_STATUSES
            or bool(self.confirmed_submission)
            or bool(self.submission_attempted)
        )


class TransitionError(ValueError):
    """Raised when a persisted task state transition is not allowed."""


class RunStateStore:
    """Atomic, versioned task state persisted next to ``config.json``."""

    def __init__(self, path: Path | None = None) -> None:
        from .config import default_data_dir

        self.path = path or (default_data_dir() / "run_state.json")
        self._lock = threading.RLock()
        self._data = self._load()
        self._reconciled = False

    # -- persistence ---------------------------------------------------

    def _empty(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": _utc_now(),
            "active_task_id": None,
            "tasks": [],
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
                    "Ignoring run state with unsupported schema version %r",
                    data.get("schema_version"),
                )
                continue
            tasks = data.get("tasks")
            if not isinstance(tasks, list):
                continue
            data["tasks"] = [
                item for item in tasks if isinstance(item, dict)
            ]
            return {
                "schema_version": SCHEMA_VERSION,
                "updated_at": str(data.get("updated_at") or _utc_now()),
                "active_task_id": data.get("active_task_id"),
                "tasks": data["tasks"],
            }
        return self._empty()

    def _save_locked(self) -> None:
        self._data["updated_at"] = _utc_now()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self._data, indent=2, ensure_ascii=False) + "\n"
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self.path)
            # Keep one previous copy for corrupt-file recovery.
            backup = self.path.with_suffix(".json.bak")
            try:
                backup.write_text(payload, encoding="utf-8")
            except OSError:
                pass
        except OSError:
            log.warning("Could not persist run state", exc_info=True)

    # -- queries -------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def tasks(self) -> list[TaskRecord]:
        with self._lock:
            out: list[TaskRecord] = []
            for item in self._data.get("tasks", []):
                try:
                    out.append(TaskRecord.from_dict(item))
                except (TypeError, ValueError):
                    continue
            return out

    def active_task(self) -> TaskRecord | None:
        with self._lock:
            task_id = self._data.get("active_task_id")
            if not task_id:
                return None
            for task in self.tasks():
                if task.id == task_id:
                    return task
            return None

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            for task in self.tasks():
                if task.id == task_id:
                    return task
            return None

    def latest_task(self) -> TaskRecord | None:
        with self._lock:
            tasks = self.tasks()
            return tasks[-1] if tasks else None

    def already_submitted(self, key: str) -> bool:
        """True when *key* already has a submitted or completed record."""

        with self._lock:
            for task in self.tasks():
                if task.idempotency_key == key and task.is_submitted:
                    return True
            return False

    def latest_for_key(self, key: str) -> TaskRecord | None:
        with self._lock:
            for task in reversed(self.tasks()):
                if task.idempotency_key == key:
                    return task
            return None

    # -- mutations -----------------------------------------------------

    def create_task(
        self,
        *,
        provider: str,
        chat_name: str,
        message_hash: str,
        attachment_manifest_hash: str,
        attachment_count: int = 0,
        episode: str = "",
        status: TaskStatus = TaskStatus.QUEUED,
        expected_chat_title: str = "",
        composer_fingerprint: str = "",
        limit_reset_at: str | None = None,
        limit_source: str = "",
        limit_confidence: float = 0.0,
        queue_id: str = "default",
        chat_id: str = "",
        make_active: bool = True,
    ) -> TaskRecord:
        if status not in (TaskStatus.DRAFT, TaskStatus.QUEUED, TaskStatus.WAITING_FOR_LIMIT, TaskStatus.READY):
            raise TransitionError(f"Cannot create a task in state {status.value}")
        key = idempotency_key(
            provider=provider,
            chat_name=chat_name,
            message_hash=message_hash,
            attachment_manifest_hash=attachment_manifest_hash,
            episode=episode,
        )
        now = _utc_now()
        task = TaskRecord(
            id=str(uuid.uuid4()),
            queue_id=queue_id,
            provider=(provider or "").strip().lower(),
            chat_name=(chat_name or "").strip(),
            chat_id=(chat_id or "").strip(),
            message_hash=message_hash,
            attachment_manifest_hash=attachment_manifest_hash,
            attachment_count=max(0, int(attachment_count or 0)),
            status=status.value,
            idempotency_key=key,
            created_at=now,
            updated_at=now,
            episode=episode,
            expected_chat_title=expected_chat_title,
            composer_fingerprint=composer_fingerprint,
            limit_reset_at=limit_reset_at,
            limit_source=limit_source,
            limit_confidence=float(limit_confidence),
            history=[
                {"at": now, "from": "", "to": status.value, "reason": "created"}
            ],
        )
        with self._lock:
            tasks = list(self._data.get("tasks", []))
            tasks.append(task.to_dict())
            self._data["tasks"] = tasks[-MAX_TASKS_KEPT:]
            if make_active:
                self._data["active_task_id"] = task.id
            self._save_locked()
        return task

    def transition(
        self,
        task_id: str,
        new_status: TaskStatus | str,
        *,
        reason: str = "",
        **fields: Any,
    ) -> TaskRecord:
        target = TaskStatus(new_status)
        with self._lock:
            raw_tasks = self._data.get("tasks", [])
            index = next(
                (
                    i
                    for i, item in enumerate(raw_tasks)
                    if isinstance(item, dict) and item.get("id") == task_id
                ),
                None,
            )
            if index is None:
                raise KeyError(f"Unknown task {task_id!r}")
            task = TaskRecord.from_dict(raw_tasks[index])
            current = task.status_enum
            if current is target:
                # Idempotent update of metadata on the same state is allowed
                # only for non-terminal metadata; reject status no-ops so
                # callers do not silently rely on invalid transitions.
                raise TransitionError(
                    f"Task is already in state {target.value}"
                )
            if target not in VALID_TRANSITIONS.get(current, frozenset()):
                raise TransitionError(
                    f"Invalid transition {current.value} -> {target.value}"
                )
            now = _utc_now()
            task.history.append(
                {
                    "at": now,
                    "from": current.value,
                    "to": target.value,
                    "reason": (reason or "")[:200],
                }
            )
            if len(task.history) > MAX_HISTORY_PER_TASK:
                task.history = task.history[-MAX_HISTORY_PER_TASK:]
            task.status = target.value
            task.updated_at = now
            allowed_fields = set(TaskRecord.__dataclass_fields__) - {
                "id",
                "status",
                "created_at",
                "updated_at",
                "history",
            }
            for key, value in fields.items():
                if key in allowed_fields:
                    setattr(task, key, value)
            if target == TaskStatus.SENDING:
                # Entering SENDING means an attempt may already have reached
                # the provider.  If the process crashes here, a restart must
                # treat the task as possibly submitted rather than resending.
                task.submission_attempted = True
                task.last_attempt_at = now
            if target in (TaskStatus.SUBMITTED_CONFIRMED,):
                task.confirmed_submission = True
                task.submission_attempted = True
                task.last_attempt_at = task.last_attempt_at or now
            if target in (TaskStatus.SUBMITTED_UNCONFIRMED,):
                task.confirmed_submission = False
                task.submission_attempted = True
                task.last_attempt_at = task.last_attempt_at or now
            if target == TaskStatus.RESPONSE_COMPLETE:
                task.completion_status = "complete"
                task.observed_response_state = "complete"
            if target == TaskStatus.CANCELLED:
                task.cancellation_status = "cancelled"
            if fields.get("last_reason"):
                task.last_reason = str(fields["last_reason"])[:300]
            elif reason:
                task.last_reason = reason[:300]
            raw_tasks[index] = task.to_dict()
            self._data["tasks"] = raw_tasks
            if target in TERMINAL_STATUSES or target in (
                TaskStatus.FAILED,
            ):
                if self._data.get("active_task_id") == task_id:
                    self._data["active_task_id"] = None
            self._save_locked()
            return task

    def update_active(self, task_id: str | None) -> None:
        with self._lock:
            self._data["active_task_id"] = task_id
            self._save_locked()

    def patch_task(self, task_id: str, **fields: Any) -> TaskRecord:
        """Update non-status metadata on a task without changing its state."""

        with self._lock:
            raw_tasks = self._data.get("tasks", [])
            index = next(
                (
                    i
                    for i, item in enumerate(raw_tasks)
                    if isinstance(item, dict) and item.get("id") == task_id
                ),
                None,
            )
            if index is None:
                raise KeyError(f"Unknown task {task_id!r}")
            task = TaskRecord.from_dict(raw_tasks[index])
            allowed = set(TaskRecord.__dataclass_fields__) - {
                "id",
                "status",
                "created_at",
                "history",
            }
            for key, value in fields.items():
                if key in allowed:
                    setattr(task, key, value)
            task.updated_at = _utc_now()
            raw_tasks[index] = task.to_dict()
            self._save_locked()
            return task

    def resume_reviewed(self, task_id: str | None = None) -> TaskRecord:
        """Explicitly resume an interrupted/reviewed task.

        This is only ever called from a user-triggered action.  A task that
        already has a confirmed (or unconfirmed) submission is never re-sent;
        it resumes only its response observation.
        """

        with self._lock:
            task = self.get(task_id) if task_id else self.active_task()
            if task is None:
                raise KeyError("No task to resume")
            if task.status_enum not in (
                TaskStatus.NEEDS_USER_REVIEW,
                TaskStatus.PAUSED,
                TaskStatus.FAILED,
            ):
                raise TransitionError(
                    f"Task in state {task.status} is not waiting for review"
                )
            if task.is_submitted:
                task = self.transition(
                    task.id,
                    TaskStatus.WAITING_FOR_RESPONSE,
                    reason="Resumed by user; monitoring only (already submitted)",
                    resume_requires_opt_in=False,
                    manual_intervention=False,
                    last_reason="Resumed by user; monitoring only",
                )
                self._data["active_task_id"] = task.id
                self._save_locked()
                return task
            self.transition(
                task.id,
                TaskStatus.QUEUED,
                reason="Resumed by explicit user opt-in",
                resume_requires_opt_in=False,
                manual_intervention=False,
                last_reason="Resumed by user",
            )
            self._data["active_task_id"] = task.id
            self._save_locked()
            return self.get(task.id) or task

    def mark_complete(self, task_id: str | None = None) -> TaskRecord:
        with self._lock:
            task = self.get(task_id) if task_id else self.active_task()
            if task is None:
                raise KeyError("No task to mark complete")
            status = task.status_enum
            if status in (TaskStatus.RESPONSE_COMPLETE, TaskStatus.CANCELLED):
                raise TransitionError(
                    f"Cannot mark a {status.value} task complete"
                )
            # The transition table intentionally forbids skipping straight from
            # queued/ready/waiting to response_complete (a send lifecycle must
            # be explicit).  A user's explicit "mark complete" is allowed to
            # route through needs_user_review, which is a valid predecessor.
            if status in (
                TaskStatus.QUEUED,
                TaskStatus.WAITING_FOR_LIMIT,
                TaskStatus.READY,
                TaskStatus.SENDING,
                TaskStatus.FAILED,
            ):
                self.transition(
                    task.id,
                    TaskStatus.NEEDS_USER_REVIEW,
                    reason="Marked complete by user",
                )
            return self.transition(
                task.id,
                TaskStatus.RESPONSE_COMPLETE,
                reason="Marked complete by user",
            )

    def cancel(self, task_id: str | None = None) -> TaskRecord:
        with self._lock:
            task = self.get(task_id) if task_id else self.active_task()
            if task is None:
                raise KeyError("No task to cancel")
            return self.transition(
                task.id,
                TaskStatus.CANCELLED,
                reason="Cancelled by user",
            )

    def pause_task(self, task_id: str | None = None, reason: str = "Paused by user") -> TaskRecord:
        with self._lock:
            task = self.get(task_id) if task_id else self.active_task()
            if task is None:
                raise KeyError("No task to pause")
            return self.transition(task.id, TaskStatus.PAUSED, reason=reason)

    def summary(self) -> dict[str, Any]:
        """Concise UI-safe view: statuses and labels, no prompt/path data."""

        with self._lock:
            tasks = []
            for task in self.tasks():
                tasks.append(
                    {
                        "id": task.id,
                        "provider": task.provider,
                        "chat_name": task.chat_name,
                        "status": task.status,
                        "last_reason": task.last_reason,
                        "message_hash": task.message_hash,
                        "attachment_count": int(task.attachment_count or 0),
                        "submitted": task.is_submitted,
                        "confirmed_submission": task.confirmed_submission,
                        "observed_response_state": task.observed_response_state,
                        "last_attempt_at": task.last_attempt_at,
                        "resume_requires_opt_in": task.resume_requires_opt_in,
                        "updated_at": task.updated_at,
                    }
                )
            return {
                "active_task_id": self._data.get("active_task_id"),
                "tasks": tasks[-10:],
            }

    def reconcile_startup(self) -> dict[str, Any]:
        """Reconcile persisted state before automation is enabled.

        A task interrupted while sending (or queued/ready/waiting) becomes
        ``needs_user_review`` and requires explicit opt-in.  Already submitted
        tasks are never re-sent; completed/cancelled tasks never resume.
        """

        summary: dict[str, Any] = {
            "review": [],
            "submitted": [],
            "terminal": [],
            "unchanged": [],
        }
        with self._lock:
            for index, raw in enumerate(self._data.get("tasks", [])):
                try:
                    task = TaskRecord.from_dict(raw)
                    status = task.status_enum
                except (TypeError, ValueError):
                    continue
                if status in INTERRUPTED_STATUSES:
                    if status in (
                        TaskStatus.SENDING,
                        TaskStatus.SUBMITTED_UNCONFIRMED,
                    ):
                        reason = (
                            "Interrupted during submission; no automatic retry"
                        )
                    elif status in SUBMITTED_STATUSES:
                        reason = (
                            "Previously submitted; review before monitoring"
                        )
                    else:
                        reason = (
                            "Interrupted by restart/crash; review before resuming"
                        )
                    try:
                        task = self.transition(
                            task.id,
                            TaskStatus.NEEDS_USER_REVIEW,
                            reason=reason,
                            resume_requires_opt_in=True,
                            last_reason=(
                                "Interrupted while "
                                f"{status.value.replace('_', ' ')}; "
                                "review before resuming"
                            ),
                        )
                        summary["review"].append(task.to_dict())
                        if status in SUBMITTED_STATUSES and task.id not in [
                            item.get("id")
                            for item in summary["submitted"]
                        ]:
                            summary["submitted"].append(task.to_dict())
                    except (TransitionError, KeyError):
                        continue
                elif status in (
                    TaskStatus.CANCELLED,
                    TaskStatus.RESPONSE_COMPLETE,
                ):
                    summary["terminal"].append(task.to_dict())
                    if self._data.get("active_task_id") == task.id:
                        self._data["active_task_id"] = None
                elif status in SUBMITTED_STATUSES:
                    summary["submitted"].append(task.to_dict())
                else:
                    summary["unchanged"].append(task.to_dict())
            self._save_locked()
            self._reconciled = True
        return summary


def describe_task(task: TaskRecord | None) -> dict[str, Any] | None:
    if task is None:
        return None
    data = task.to_dict()
    data.pop("history", None)
    return data
