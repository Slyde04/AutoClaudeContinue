"""Persistent multi-job queue, scheduler helpers, and window leases.

Stage B replaces the single global message/target assumption with a queue of
independent jobs.  Each job owns its prompt, attachments, destination chat,
policies, status, and an append-only audit history.  Prompt bodies and file
paths are never written to logs or the run-state store; they live only in the
queue file needed to execute the job.

The queue store validates every status transition and persists atomically with
one backup (``queue.json.bak``), matching the run-state store's guarantees.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Iterable

from .attachments import attachment_metadata, manifest_hash

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_JOBS = 100
MAX_HISTORY_PER_JOB = 500
MAX_PROMPT_LENGTH = 50_000
MAX_NAME_LENGTH = 80
MAX_CHAT_LENGTH = 200
MAX_REASON_LENGTH = 400
PROVIDERS = ("claude", "chatgpt", "terminal")
SCHEDULING_POLICIES = ("when_ready", "manual")
COMPLETION_POLICIES = ("after_response", "after_submit")
ORDER_POLICIES = ("sequential", "eligible_first")

RESPONSE_CONFIRM_CHECKS = 2
CIRCUIT_FAILURE_THRESHOLD = 3
CIRCUIT_COOLDOWN_SECONDS = 120


class QueueError(ValueError):
    """Validation or transition error for queue operations."""


def empty_queue_snapshot() -> dict[str, Any]:
    """Snapshot shape used before any queue store is attached."""

    return {
        "jobs": [],
        "count": 0,
        "awaiting_advance": False,
        "advance_gate_job_id": None,
        "order_policy": None,
        "circuits": {},
    }


class JobStatus(str, Enum):
    DRAFT = "draft"
    QUEUED = "queued"
    WAITING_LIMIT = "waiting_limit"
    WAITING_RESPONSE = "waiting_response"
    READY = "ready"
    SENDING = "sending"
    COMPLETED = "completed"
    PAUSED = "paused"
    CANCELLED = "cancelled"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


ACTIVE_STATUSES = frozenset(
    {
        JobStatus.QUEUED,
        JobStatus.WAITING_LIMIT,
        JobStatus.WAITING_RESPONSE,
        JobStatus.READY,
        JobStatus.SENDING,
    }
)
SENDABLE_STATUSES = frozenset(
    {JobStatus.QUEUED, JobStatus.WAITING_LIMIT, JobStatus.READY}
)
TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.CANCELLED})
STOPPED_STATUSES = frozenset(
    {
        JobStatus.PAUSED,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
    }
)

VALID_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.DRAFT: frozenset(
        {JobStatus.QUEUED, JobStatus.PAUSED, JobStatus.CANCELLED, JobStatus.COMPLETED}
    ),
    JobStatus.QUEUED: frozenset(
        {
            JobStatus.READY,
            JobStatus.WAITING_LIMIT,
            JobStatus.WAITING_RESPONSE,
            JobStatus.SENDING,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
            JobStatus.COMPLETED,
        }
    ),
    JobStatus.READY: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.WAITING_LIMIT,
            JobStatus.WAITING_RESPONSE,
            JobStatus.SENDING,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
            JobStatus.COMPLETED,
        }
    ),
    JobStatus.WAITING_LIMIT: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.READY,
            JobStatus.WAITING_RESPONSE,
            JobStatus.SENDING,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
            JobStatus.COMPLETED,
        }
    ),
    JobStatus.WAITING_RESPONSE: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.READY,
            JobStatus.WAITING_LIMIT,
            JobStatus.COMPLETED,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
        }
    ),
    JobStatus.SENDING: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.READY,
            JobStatus.WAITING_LIMIT,
            JobStatus.WAITING_RESPONSE,
            JobStatus.COMPLETED,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.NEEDS_REVIEW,
            JobStatus.FAILED,
        }
    ),
    JobStatus.NEEDS_REVIEW: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.WAITING_RESPONSE,
            JobStatus.PAUSED,
            JobStatus.CANCELLED,
            JobStatus.COMPLETED,
        }
    ),
    JobStatus.FAILED: frozenset(
        {JobStatus.QUEUED, JobStatus.PAUSED, JobStatus.CANCELLED, JobStatus.COMPLETED}
    ),
    JobStatus.PAUSED: frozenset(
        {
            JobStatus.QUEUED,
            JobStatus.WAITING_RESPONSE,
            JobStatus.CANCELLED,
            JobStatus.COMPLETED,
        }
    ),
    JobStatus.COMPLETED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


def iso_or_none(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone().replace(tzinfo=None)
    return value.isoformat(timespec="seconds")


def retry_delay_seconds(
    attempt: int,
    *,
    base: float = 30.0,
    cap: float = 300.0,
    jitter: float = 0.2,
    seed: str = "",
) -> int:
    """Bounded exponential backoff with deterministic jitter."""

    attempt = max(0, int(attempt))
    raw = min(cap, base * (2 ** min(attempt, 5)))
    if jitter <= 0:
        return max(1, int(round(raw)))
    digest = hashlib.sha256(f"{seed}|{attempt}".encode("utf-8")).digest()
    fraction = int.from_bytes(digest[:4], "big") / 0xFFFFFFFF
    factor = 1.0 + jitter * (2.0 * fraction - 1.0)
    return max(1, int(round(min(cap, raw * factor))))


def reconcile_clock(
    last_wall: datetime | None,
    last_mono: float | None,
    wall: datetime,
    mono: float,
    *,
    tolerance_seconds: float = 5.0,
) -> dict[str, Any]:
    """Detect wall-clock changes or sleep/resume gaps.

    ``monotonic`` keeps ticking during sleep while wall time may be adjusted
    by the user or NTP.  A large divergence between the two deltas means a
    short monotonic deadline can no longer be trusted and persisted wall
    deadlines must be re-read and rechecked live.
    """

    if last_wall is None or last_mono is None:
        return {
            "jumped": False,
            "wall_delta": 0.0,
            "mono_delta": 0.0,
            "slept": False,
        }
    wall_delta = (wall - last_wall).total_seconds()
    mono_delta = float(mono - last_mono)
    jumped = abs(wall_delta - mono_delta) > max(0.0, tolerance_seconds)
    return {
        "jumped": jumped,
        "wall_delta": wall_delta,
        "mono_delta": mono_delta,
        "slept": mono_delta > max(60.0, tolerance_seconds * 4),
        "wall_moved_back": wall_delta < -1.0,
    }


@dataclass
class JobRecord:
    id: str
    name: str
    provider: str
    chat_name: str
    chat_id: str
    prompt: str
    prompt_hash: str
    attachments: list[str]
    attachment_manifest_hash: str
    scheduling_policy: str
    auto_continuation: bool
    completion_policy: str
    max_continuations: int
    max_retries: int
    continuation_prompt: str
    status: str
    created_at: str
    updated_at: str
    last_transition_at: str
    last_reason: str = ""
    retry_count: int = 0
    submissions: int = 0
    last_submitted_at: str | None = None
    last_submitted_message_hash: str = ""
    last_response_state: str = "unknown"
    last_task_id: str = ""
    current_task_id: str = ""
    response_baseline_hash: str = ""
    response_started: bool = False
    response_clear_checks: int = 0
    limit_reset_at: str | None = None
    limit_source: str = ""
    limit_estimated: bool = False
    limit_confidence: float = 0.0
    next_eligible_at: str | None = None
    next_eligible_reason: str = ""
    submission_attempted: bool = False
    manual_send_requested: bool = False
    baseline_captured: bool = False
    baseline_chat_title: str = ""
    baseline_composer_hash: str = ""
    baseline_fingerprint: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["enabled"] = self.is_enabled
        data["continuations_sent"] = max(0, int(self.submissions) - 1)
        return data

    def public_dict(self) -> dict[str, Any]:
        """Snapshot safe for SSE/UI/activity: no prompt body or file paths."""

        return {
            "id": self.id,
            "name": self.name,
            "provider": self.provider,
            "chat_name": self.chat_name,
            "chat_id": self.chat_id,
            "prompt_hash": self.prompt_hash,
            # Never expose prompt text in snapshots/events: show a stable,
            # hash-derived label instead of a prompt excerpt.
            "prompt_label": f"Prompt {self.prompt_hash[:8]}",
            "attachment_manifest_hash": self.attachment_manifest_hash,
            "scheduling_policy": self.scheduling_policy,
            "auto_continuation": self.auto_continuation,
            "completion_policy": self.completion_policy,
            "max_continuations": self.max_continuations,
            "max_retries": self.max_retries,
            "status": self.status,
            "enabled": self.is_enabled,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_transition_at": self.last_transition_at,
            "last_reason": self.last_reason,
            "retry_count": self.retry_count,
            "submissions": self.submissions,
            "continuations_sent": self.continuations_sent,
            "last_submitted_at": self.last_submitted_at,
            "last_submitted_message_hash": self.last_submitted_message_hash,
            "last_response_state": self.last_response_state,
            "last_task_id": self.last_task_id,
            "current_task_id": self.current_task_id,
            "response_started": self.response_started,
            "submission_attempted": self.submission_attempted,
            "manual_send_requested": self.manual_send_requested,
            "limit_reset_at": self.limit_reset_at,
            "limit_source": self.limit_source,
            "limit_estimated": self.limit_estimated,
            "limit_confidence": self.limit_confidence,
            "next_eligible_at": self.next_eligible_at,
            "next_eligible_reason": self.next_eligible_reason,
            "history": [dict(entry) for entry in self.history],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JobRecord":
        known = set(cls.__dataclass_fields__)
        clean = {key: value for key, value in data.items() if key in known}
        if not isinstance(clean.get("attachments"), list):
            clean["attachments"] = []
        if not isinstance(clean.get("history"), list):
            clean["history"] = []
        return cls(**clean)

    @property
    def status_enum(self) -> JobStatus:
        return JobStatus(self.status)

    @property
    def is_enabled(self) -> bool:
        return self.status_enum in ACTIVE_STATUSES

    @property
    def prompt_hash_expected(self) -> str:
        return hashlib.sha256((self.prompt or "").encode("utf-8")).hexdigest()

    @property
    def continuations_sent(self) -> int:
        return max(0, int(self.submissions) - 1)

    def effective_continuation_prompt(self) -> str:
        text = (self.continuation_prompt or "").strip()
        return text or self.prompt


class QueueStore:
    """Atomic, versioned multi-job queue persisted next to ``config.json``."""

    def __init__(self, path: Path | None = None) -> None:
        from .config import default_data_dir

        self.path = path or (default_data_dir() / "queue.json")
        self._lock = threading.RLock()
        self._data = self._load()

    # -- persistence ---------------------------------------------------

    def _empty(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "updated_at": utc_now(),
            "jobs": [],
            "circuits": {},
            "awaiting_advance": False,
            "advance_gate_job_id": None,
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
                    "Ignoring queue with unsupported schema version %r",
                    data.get("schema_version"),
                )
                continue
            jobs = data.get("jobs")
            if not isinstance(jobs, list):
                continue
            clean_jobs: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in jobs:
                if not isinstance(item, dict):
                    continue
                job_id = str(item.get("id") or "").strip()
                if not job_id or job_id in seen:
                    continue
                try:
                    parsed = JobRecord.from_dict(item)
                    if parsed.status_enum not in JobStatus:
                        continue
                except (TypeError, ValueError):
                    continue
                seen.add(job_id)
                clean_jobs.append(parsed.to_dict())
            circuits = data.get("circuits")
            if not isinstance(circuits, dict):
                circuits = {}
            return {
                "schema_version": SCHEMA_VERSION,
                "updated_at": str(data.get("updated_at") or utc_now()),
                "jobs": clean_jobs[-MAX_JOBS:],
                "circuits": {
                    str(key): value
                    for key, value in circuits.items()
                    if isinstance(value, dict)
                },
                "awaiting_advance": bool(data.get("awaiting_advance", False)),
                "advance_gate_job_id": (
                    str(data.get("advance_gate_job_id"))
                    if data.get("advance_gate_job_id")
                    else None
                ),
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
            log.warning("Could not persist job queue", exc_info=True)

    # -- queries -------------------------------------------------------

    def jobs(self) -> list[JobRecord]:
        with self._lock:
            out: list[JobRecord] = []
            for item in self._data.get("jobs", []):
                try:
                    out.append(JobRecord.from_dict(item))
                except (TypeError, ValueError):
                    continue
            return out

    def get(self, job_id: str) -> JobRecord | None:
        with self._lock:
            for item in self._data.get("jobs", []):
                if isinstance(item, dict) and item.get("id") == job_id:
                    try:
                        return JobRecord.from_dict(item)
                    except (TypeError, ValueError):
                        return None
            return None

    def active_jobs(self) -> list[JobRecord]:
        return [job for job in self.jobs() if job.status_enum in ACTIVE_STATUSES]

    def awaiting_advance(self) -> bool:
        with self._lock:
            return bool(self._data.get("awaiting_advance"))

    def advance_gate_job_id(self) -> str | None:
        with self._lock:
            value = self._data.get("advance_gate_job_id")
            return str(value) if value else None

    def clear_advance_gate(self) -> None:
        with self._lock:
            if self._data.get("awaiting_advance") or self._data.get("advance_gate_job_id"):
                self._data["awaiting_advance"] = False
                self._data["advance_gate_job_id"] = None
                self._save_locked()

    def _maybe_set_advance_gate(self, job_id: str) -> None:
        """Hold later jobs after a job finishes when auto-advance is off."""

        with self._lock:
            raw_jobs = self._data.get("jobs", [])
            index = next(
                (
                    i
                    for i, item in enumerate(raw_jobs)
                    if isinstance(item, dict) and item.get("id") == job_id
                ),
                None,
            )
            if index is None:
                return
            active_values = {status.value for status in ACTIVE_STATUSES}
            earlier_active = any(
                isinstance(item, dict)
                and str(item.get("status")) in active_values
                for item in raw_jobs[:index]
            )
            if earlier_active:
                # Another job is still active ahead of this one; finishing or
                # cancelling a non-head job must not hold the active job.
                return
            has_later = any(
                str(item.get("status")) not in ("completed", "cancelled")
                for item in raw_jobs[index + 1 :]
                if isinstance(item, dict)
            )
            if has_later:
                self._data["awaiting_advance"] = True
                self._data["advance_gate_job_id"] = job_id
            else:
                self._data["awaiting_advance"] = False
                self._data["advance_gate_job_id"] = None
            self._save_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            raw = json.loads(json.dumps(self._data))
        jobs: list[dict[str, Any]] = []
        for index, item in enumerate(raw.get("jobs", [])):
            job = JobRecord.from_dict(item)
            attachments = attachment_metadata(
                job.attachments, provider=job.provider
            )
            for meta in attachments:
                meta.pop("path", None)
            data = job.public_dict()
            data["priority_index"] = index
            data["attachment_metadata"] = attachments
            data["attachment_count"] = len(job.attachments)
            jobs.append(data)
        return {
            "jobs": jobs,
            "count": len(jobs),
            "awaiting_advance": bool(raw.get("awaiting_advance")),
            "advance_gate_job_id": raw.get("advance_gate_job_id"),
            "order_policy": None,
            "circuits": {
                key: dict(value)
                for key, value in (raw.get("circuits") or {}).items()
            },
        }

    def job_for_edit(self, job_id: str) -> dict[str, Any] | None:
        """Full job fields for the explicit edit form (never broadcast)."""

        job = self.get(job_id)
        if job is None:
            return None
        return {
            "id": job.id,
            "name": job.name,
            "provider": job.provider,
            "chat_name": job.chat_name,
            "chat_id": job.chat_id,
            "prompt": job.prompt,
            "continuation_prompt": job.continuation_prompt,
            "attachments": list(job.attachments),
            "scheduling_policy": job.scheduling_policy,
            "auto_continuation": job.auto_continuation,
            "completion_policy": job.completion_policy,
            "max_continuations": job.max_continuations,
            "max_retries": job.max_retries,
            "status": job.status,
        }

    # -- audit helpers -------------------------------------------------

    def _append_history(
        self,
        job: JobRecord,
        from_status: str,
        to_status: str,
        reason: str,
    ) -> None:
        job.history.append(
            {
                "at": utc_now(),
                "from": from_status,
                "to": to_status,
                "reason": str(reason or "")[:MAX_REASON_LENGTH],
            }
        )
        if len(job.history) > MAX_HISTORY_PER_JOB:
            job.history = job.history[-MAX_HISTORY_PER_JOB:]

    @staticmethod
    def _clean_reason(reason: str) -> str:
        return str(reason or "").replace("\r", " ").replace("\n", " ")[:MAX_REASON_LENGTH]

    def _validate_fields(self, values: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "name" in values:
            name = str(values.get("name") or "").strip()
            if not name:
                raise QueueError("Job name is required.")
            out["name"] = name[:MAX_NAME_LENGTH]
        if "provider" in values:
            provider = str(values.get("provider") or "").strip().lower()
            if provider not in PROVIDERS:
                raise QueueError("Provider must be claude, chatgpt, or terminal.")
            out["provider"] = provider
        if "chat_name" in values:
            out["chat_name"] = str(values.get("chat_name") or "").strip()[:MAX_CHAT_LENGTH]
        if "chat_id" in values:
            out["chat_id"] = str(values.get("chat_id") or "").strip()[:MAX_CHAT_LENGTH]
        if "prompt" in values:
            prompt = values.get("prompt")
            if not isinstance(prompt, str):
                raise QueueError("Prompt must be text.")
            prompt = prompt.strip()
            if not prompt:
                raise QueueError("Prompt is required.")
            if len(prompt) > MAX_PROMPT_LENGTH:
                raise QueueError("Prompt is too long.")
            out["prompt"] = prompt
        if "continuation_prompt" in values:
            prompt = values.get("continuation_prompt")
            if prompt is None:
                prompt = ""
            if not isinstance(prompt, str):
                raise QueueError("Continuation prompt must be text.")
            prompt = prompt.strip()
            if len(prompt) > MAX_PROMPT_LENGTH:
                raise QueueError("Continuation prompt is too long.")
            out["continuation_prompt"] = prompt
        if "attachments" in values:
            raw = values.get("attachments")
            if raw is None:
                raw = []
            if not isinstance(raw, (list, tuple)):
                raise QueueError("Attachments must be a list.")
            clean: list[str] = []
            seen: set[str] = set()
            for item in raw:
                if not isinstance(item, str):
                    raise QueueError("Attachment paths must be text.")
                text = item.strip()
                if not text or "\x00" in text:
                    raise QueueError("Invalid attachment path.")
                if text in seen:
                    continue
                seen.add(text)
                clean.append(text)
            out["attachments"] = clean
        if "scheduling_policy" in values:
            policy = str(values.get("scheduling_policy") or "").strip().lower()
            if policy not in SCHEDULING_POLICIES:
                raise QueueError("Scheduling policy must be when_ready or manual.")
            out["scheduling_policy"] = policy
        if "auto_continuation" in values:
            if not isinstance(values.get("auto_continuation"), bool):
                raise QueueError("auto_continuation must be a boolean.")
            out["auto_continuation"] = values["auto_continuation"]
        if "completion_policy" in values:
            policy = str(values.get("completion_policy") or "").strip().lower()
            if policy not in COMPLETION_POLICIES:
                raise QueueError("Completion policy must be after_response or after_submit.")
            out["completion_policy"] = policy
        if "max_continuations" in values:
            try:
                number = int(values.get("max_continuations"))
            except (TypeError, ValueError):
                raise QueueError("max_continuations must be an integer.")
            if number < 0 or number > 20:
                raise QueueError("max_continuations must be between 0 and 20.")
            out["max_continuations"] = number
        if "max_retries" in values:
            try:
                number = int(values.get("max_retries"))
            except (TypeError, ValueError):
                raise QueueError("max_retries must be an integer.")
            if number < 0 or number > 10:
                raise QueueError("max_retries must be between 0 and 10.")
            out["max_retries"] = number
        return out

    # -- mutations -----------------------------------------------------

    def add_job(
        self,
        *,
        name: str = "",
        provider: str = "claude",
        chat_name: str = "",
        chat_id: str = "",
        prompt: str = "",
        attachments: Iterable[str] = (),
        scheduling_policy: str = "when_ready",
        auto_continuation: bool = False,
        completion_policy: str = "after_submit",
        max_continuations: int = 1,
        max_retries: int = 3,
        continuation_prompt: str = "",
        enabled: bool = False,
    ) -> JobRecord:
        with self._lock:
            if len(self._data.get("jobs", [])) >= MAX_JOBS:
                raise QueueError(f"Queue is full ({MAX_JOBS} jobs).")
            fields = self._validate_fields(
                {
                    "name": name,
                    "provider": provider,
                    "chat_name": chat_name,
                    "chat_id": chat_id,
                    "prompt": prompt,
                    "attachments": list(attachments or ()),
                    "scheduling_policy": scheduling_policy,
                    "auto_continuation": auto_continuation,
                    "completion_policy": completion_policy,
                    "max_continuations": max_continuations,
                    "max_retries": max_retries,
                    "continuation_prompt": continuation_prompt,
                }
            )
            if not fields.get("name"):
                fields["name"] = f"Job {len(self._data.get('jobs', [])) + 1}"
            prompt = fields.pop("prompt")
            now = utc_now()
            job = JobRecord(
                id=str(uuid.uuid4()),
                prompt=prompt,
                prompt_hash=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                attachments=list(fields.pop("attachments")),
                attachment_manifest_hash=manifest_hash(
                    fields.get("attachments", [])
                ),
                status=JobStatus.QUEUED.value if enabled else JobStatus.DRAFT.value,
                created_at=now,
                updated_at=now,
                last_transition_at=now,
                history=[
                    {
                        "at": now,
                        "from": "",
                        "to": JobStatus.QUEUED.value
                        if enabled
                        else JobStatus.DRAFT.value,
                        "reason": "created",
                    }
                ],
                **fields,
            )
            # The manifest hash must reflect the job attachments, not the
            # already-popped validation dict.
            job.attachment_manifest_hash = manifest_hash(job.attachments)
            raw_jobs = list(self._data.get("jobs", []))
            raw_jobs.append(job.to_dict())
            self._data["jobs"] = raw_jobs
            if enabled:
                self.clear_advance_gate()
            self._save_locked()
            return job

    def update_job(self, job_id: str, **changes: Any) -> JobRecord:
        allowed_key = {
            "name",
            "provider",
            "chat_name",
            "chat_id",
            "prompt",
            "attachments",
            "scheduling_policy",
            "auto_continuation",
            "completion_policy",
            "max_continuations",
            "max_retries",
            "continuation_prompt",
        }
        clean_input = {k: v for k, v in changes.items() if k in allowed_key}
        if not clean_input:
            return self.get(job_id) or self._missing(job_id)
        with self._lock:
            index, job = self._find_locked(job_id)
            if job.status_enum == JobStatus.SENDING:
                raise QueueError("A job cannot be edited while a send is in progress.")
            fields = self._validate_fields(clean_input)
            changed: list[str] = []
            if "prompt" in fields and fields["prompt"] != job.prompt:
                # A new prompt starts a fresh prompt identity; never silently
                # inherit submitted state from the previous prompt.
                if job.status_enum == JobStatus.NEEDS_REVIEW:
                    raise QueueError(
                        "Resume or duplicate this job before changing its prompt."
                    )
                job.submissions = 0
                job.response_started = False
                job.response_clear_checks = 0
                job.last_submitted_message_hash = ""
            if "attachments" in fields:
                fields["attachment_manifest_hash"] = manifest_hash(
                    fields["attachments"]
                )
            for key, value in fields.items():
                if key == "prompt":
                    job.prompt = value
                    job.prompt_hash = hashlib.sha256(value.encode("utf-8")).hexdigest()
                    changed.append("prompt")
                elif key == "attachments":
                    job.attachments = list(value)
                    job.attachment_manifest_hash = fields["attachment_manifest_hash"]
                    changed.append("attachments")
                elif key == "attachment_manifest_hash":
                    continue
                elif getattr(job, key) != value:
                    setattr(job, key, value)
                    changed.append(key)
            if changed:
                job.updated_at = utc_now()
                self._append_history(
                    job,
                    job.status,
                    job.status,
                    "edited: " + ", ".join(sorted(changed)),
                )
                raw_jobs = self._data["jobs"]
                raw_jobs[index] = job.to_dict()
                self._save_locked()
            return job

    def _missing(self, job_id: str) -> JobRecord:
        raise KeyError(f"Unknown job {job_id!r}")

    def _find_locked(self, job_id: str) -> tuple[int, JobRecord]:
        raw_jobs = self._data.get("jobs", [])
        for index, item in enumerate(raw_jobs):
            if isinstance(item, dict) and item.get("id") == job_id:
                return index, JobRecord.from_dict(item)
        raise KeyError(f"Unknown job {job_id!r}")

    def duplicate_job(self, job_id: str) -> JobRecord:
        with self._lock:
            index, source = self._find_locked(job_id)
            if len(self._data.get("jobs", [])) >= MAX_JOBS:
                raise QueueError(f"Queue is full ({MAX_JOBS} jobs).")
            now = utc_now()
            copy = JobRecord.from_dict(source.to_dict())
            copy.id = str(uuid.uuid4())
            copy.name = (f"{source.name} copy")[:MAX_NAME_LENGTH]
            copy.status = JobStatus.DRAFT.value
            copy.created_at = now
            copy.updated_at = now
            copy.last_transition_at = now
            copy.last_reason = "Duplicated; enable to queue."
            copy.retry_count = 0
            copy.submissions = 0
            copy.last_submitted_at = None
            copy.last_submitted_message_hash = ""
            copy.last_response_state = "unknown"
            copy.last_task_id = ""
            copy.current_task_id = ""
            copy.response_baseline_hash = ""
            copy.response_started = False
            copy.response_clear_checks = 0
            copy.limit_reset_at = None
            copy.limit_source = ""
            copy.limit_estimated = False
            copy.limit_confidence = 0.0
            copy.next_eligible_at = None
            copy.next_eligible_reason = ""
            copy.submission_attempted = False
            copy.manual_send_requested = False
            copy.baseline_captured = False
            copy.baseline_chat_title = ""
            copy.baseline_composer_hash = ""
            copy.baseline_fingerprint = ""
            copy.history = [
                {
                    "at": now,
                    "from": "",
                    "to": JobStatus.DRAFT.value,
                    "reason": "duplicated",
                }
            ]
            raw_jobs = list(self._data.get("jobs", []))
            raw_jobs.insert(index + 1, copy.to_dict())
            self._data["jobs"] = raw_jobs
            self._save_locked()
            return copy

    def delete_job(self, job_id: str) -> None:
        with self._lock:
            index, job = self._find_locked(job_id)
            if job.status_enum == JobStatus.SENDING:
                raise QueueError("A job cannot be deleted while a send is in progress.")
            raw_jobs = list(self._data.get("jobs", []))
            raw_jobs.pop(index)
            self._data["jobs"] = raw_jobs
            if self._data.get("advance_gate_job_id") == job_id:
                self._data["awaiting_advance"] = False
                self._data["advance_gate_job_id"] = None
            self._save_locked()

    def reorder_job(self, job_id: str, *, direction: str = "", index: int | None = None) -> JobRecord:
        with self._lock:
            current_index, job = self._find_locked(job_id)
            raw_jobs = list(self._data.get("jobs", []))
            if direction in ("up", "down"):
                target = current_index + (-1 if direction == "up" else 1)
            elif index is not None:
                target = int(index)
            else:
                raise QueueError("Provide a direction or index.")
            if target < 0 or target >= len(raw_jobs):
                return job
            raw_jobs.pop(current_index)
            raw_jobs.insert(target, job.to_dict())
            self._data["jobs"] = raw_jobs
            self._save_locked()
            return job

    def transition(
        self,
        job_id: str,
        new_status: JobStatus | str,
        *,
        reason: str = "",
        **fields: Any,
    ) -> JobRecord:
        target = JobStatus(new_status)
        with self._lock:
            index, job = self._find_locked(job_id)
            current = job.status_enum
            if current is target:
                raise QueueError(f"Job is already in state {target.value}")
            if target not in VALID_TRANSITIONS.get(current, frozenset()):
                raise QueueError(f"Invalid job transition {current.value} -> {target.value}")
            now = utc_now()
            self._append_history(
                job, current.value, target.value, self._clean_reason(reason)
            )
            job.status = target.value
            job.updated_at = now
            job.last_transition_at = now
            if reason:
                job.last_reason = self._clean_reason(reason)
            allowed_fields = set(JobRecord.__dataclass_fields__) - {
                "id",
                "status",
                "created_at",
                "updated_at",
                "history",
                "last_transition_at",
            }
            for key, value in fields.items():
                if key in allowed_fields:
                    setattr(job, key, value)
            raw_jobs = self._data["jobs"]
            raw_jobs[index] = job.to_dict()
            self._save_locked()
            if target in TERMINAL_STATUSES:
                self._maybe_set_advance_gate(job.id)
            return self.get(job.id) or job

    def note(self, job_id: str, reason: str, **fields: Any) -> JobRecord:
        """Append an audit entry and update fields without changing status."""

        with self._lock:
            index, job = self._find_locked(job_id)
            allowed = set(JobRecord.__dataclass_fields__) - {
                "id",
                "status",
                "created_at",
                "history",
            }
            changed = False
            for key, value in fields.items():
                if key in allowed and getattr(job, key) != value:
                    setattr(job, key, value)
                    changed = True
            job.updated_at = utc_now()
            self._append_history(
                job, job.status, job.status, self._clean_reason(reason)
            )
            self._data["jobs"][index] = job.to_dict()
            self._save_locked()
            return job

    def patch_job(self, job_id: str, **fields: Any) -> JobRecord:
        """Update metadata on a job without changing its status."""

        with self._lock:
            index, job = self._find_locked(job_id)
            allowed = set(JobRecord.__dataclass_fields__) - {
                "id",
                "status",
                "created_at",
                "history",
            }
            changed = False
            for key, value in fields.items():
                if key in allowed and getattr(job, key) != value:
                    setattr(job, key, value)
                    changed = True
            if changed:
                job.updated_at = utc_now()
                raw_jobs = self._data["jobs"]
                raw_jobs[index] = job.to_dict()
                self._save_locked()
            return job

    def pause_job(self, job_id: str, reason: str = "Paused by user") -> JobRecord:
        with self._lock:
            _, job = self._find_locked(job_id)
            if job.status_enum in TERMINAL_STATUSES:
                raise QueueError(f"Cannot pause a {job.status_enum.value} job.")
            return self.transition(job_id, JobStatus.PAUSED, reason=reason)

    def resume_job(self, job_id: str, reason: str = "Enabled by user") -> JobRecord:
        """Explicit user authorization to enable/resume a job.

        Completed and cancelled jobs are terminal and cannot be resumed or
        silently advanced; duplicate them into a new draft job instead.
        A job interrupted after a submission only resumes monitoring and never
        resends automatically; an interrupted mid-send outcome stays held.
        """

        with self._lock:
            _, job = self._find_locked(job_id)
            status = job.status_enum
            if status in (JobStatus.COMPLETED, JobStatus.CANCELLED):
                raise QueueError(
                    "Completed or cancelled jobs cannot be resumed; duplicate the job instead."
                )
            if status == JobStatus.SENDING:
                raise QueueError("The job is already sending.")
            if status == JobStatus.NEEDS_REVIEW and job.submission_attempted:
                if job.last_submitted_at:
                    updated = self.transition(
                        job_id,
                        JobStatus.WAITING_RESPONSE,
                        reason="Resumed monitoring after reviewed submission; nothing resent",
                        submission_attempted=True,
                        next_eligible_at=None,
                        next_eligible_reason="",
                    )
                    self.clear_advance_gate()
                    return updated
                raise QueueError(
                    "This job may already have been submitted. It will not be resent "
                    "automatically; duplicate the job to start over."
                )
            target = JobStatus.QUEUED
            extra: dict[str, Any] = {}
            if status == JobStatus.PAUSED and job.last_submitted_at:
                target = JobStatus.WAITING_RESPONSE
                extra["submission_attempted"] = True
            if status in (JobStatus.FAILED, JobStatus.NEEDS_REVIEW, JobStatus.PAUSED):
                extra["retry_count"] = 0
                extra["next_eligible_at"] = None
                extra["next_eligible_reason"] = ""
                extra["manual_send_requested"] = False
            if status in (JobStatus.FAILED, JobStatus.NEEDS_REVIEW):
                extra["submission_attempted"] = False
                extra["response_started"] = False
                extra["response_clear_checks"] = 0
            updated = self.transition(
                job_id,
                target,
                reason=reason,
                **extra,
            )
            self.clear_advance_gate()
            if target == JobStatus.QUEUED:
                self.circuit_record_success(job.provider)
            return updated

    def request_send(self, job_id: str, reason: str = "Manual job send requested") -> JobRecord:
        """Authorize one explicit send for a queued job.

        Used by the per-job Send now action / manual scheduling policy.  The
        scheduler still re-verifies identity, chat, limit, and response state
        before touching the UI.
        """

        with self._lock:
            index, job = self._find_locked(job_id)
            if job.status_enum not in SENDABLE_STATUSES:
                raise QueueError(
                    f"Only queued, ready, or limit-waiting jobs can be sent now "
                    f"(job is {job.status_enum.value})."
                )
            job.manual_send_requested = True
            job.next_eligible_at = None
            job.next_eligible_reason = ""
            job.updated_at = utc_now()
            self._append_history(
                job, job.status, job.status, self._clean_reason(reason)
            )
            self._data["jobs"][index] = job.to_dict()
            self.clear_advance_gate()
            self._save_locked()
            return job

    def cancel_job(self, job_id: str, reason: str = "Cancelled by user") -> JobRecord:
        with self._lock:
            _, job = self._find_locked(job_id)
            if job.status_enum == JobStatus.CANCELLED:
                raise QueueError("Job is already cancelled.")
            if job.status_enum == JobStatus.COMPLETED:
                raise QueueError("Job is already complete.")
            return self.transition(job_id, JobStatus.CANCELLED, reason=reason)

    def complete_job(self, job_id: str, reason: str = "Marked complete by user") -> JobRecord:
        with self._lock:
            _, job = self._find_locked(job_id)
            if job.status_enum == JobStatus.SENDING:
                raise QueueError("Cannot mark a job complete while a send is in progress.")
            if job.status_enum in TERMINAL_STATUSES:
                raise QueueError(f"Job is already {job.status_enum.value}.")
            return self.transition(job_id, JobStatus.COMPLETED, reason=reason)

    # -- provider circuit breaker -------------------------------------

    def _circuits_locked(self) -> dict[str, Any]:
        circuits = self._data.get("circuits")
        if not isinstance(circuits, dict):
            circuits = {}
            self._data["circuits"] = circuits
        return circuits

    def circuit_allow(self, provider: str, now: datetime | None = None) -> tuple[bool, datetime | None]:
        now = now or datetime.now()
        with self._lock:
            circuit = self._circuits_locked().get(provider)
            if not isinstance(circuit, dict):
                return True, None
            open_until = parse_iso(circuit.get("open_until"))
            if open_until is not None and open_until > now:
                return False, open_until
            return True, None

    def circuit_record_failure(
        self,
        provider: str,
        now: datetime | None = None,
        *,
        threshold: int = CIRCUIT_FAILURE_THRESHOLD,
        cooldown_seconds: int = CIRCUIT_COOLDOWN_SECONDS,
    ) -> bool:
        now = now or datetime.now()
        with self._lock:
            circuits = self._circuits_locked()
            entry = dict(circuits.get(provider) or {})
            failures = int(entry.get("failures") or 0) + 1
            opened = False
            open_until = parse_iso(entry.get("open_until"))
            if failures >= threshold or (
                open_until is not None and open_until <= now and failures >= 1
            ):
                open_until = now + timedelta(seconds=cooldown_seconds)
                opened = True
            entry["failures"] = failures
            entry["open_until"] = iso_or_none(open_until)
            entry["updated_at"] = utc_now()
            circuits[provider] = entry
            self._save_locked()
            return opened

    def circuit_record_success(self, provider: str) -> None:
        with self._lock:
            circuits = self._circuits_locked()
            if provider in circuits:
                circuits.pop(provider, None)
                self._save_locked()

    # -- startup reconciliation ---------------------------------------

    def reconcile_startup(self) -> dict[str, Any]:
        """Make interrupted jobs safe after a crash or restart.

        Jobs that may already have submitted a prompt (``sending`` or waiting
        for a response) become ``needs_review`` and are never retried or
        resent automatically.  Pre-submission queued/limit jobs stay queued so
        the scheduler can recheck live state without losing the queue.
        """

        summary: dict[str, Any] = {"review": [], "queued": [], "terminal": []}
        with self._lock:
            for raw in list(self._data.get("jobs", [])):
                if not isinstance(raw, dict):
                    continue
                job_id = str(raw.get("id") or "")
                if not job_id:
                    continue
                try:
                    job = JobRecord.from_dict(raw)
                    status = job.status_enum
                except (TypeError, ValueError):
                    continue
                if job.manual_send_requested:
                    # A manual send request from a previous process must be
                    # renewed explicitly after a crash/restart.
                    job.manual_send_requested = False
                    raw.update(job.to_dict())
                if status == JobStatus.SENDING:
                    try:
                        updated = self.transition(
                            job_id,
                            JobStatus.NEEDS_REVIEW,
                            reason="Interrupted during submission; no automatic retry",
                            submission_attempted=True,
                        )
                        summary["review"].append(updated.to_dict())
                    except QueueError:
                        pass
                elif status == JobStatus.WAITING_RESPONSE:
                    try:
                        updated = self.transition(
                            job_id,
                            JobStatus.NEEDS_REVIEW,
                            reason="Interrupted while waiting for response; review before resuming",
                            submission_attempted=True,
                        )
                        summary["review"].append(updated.to_dict())
                    except QueueError:
                        pass
                elif status == JobStatus.READY:
                    try:
                        updated = self.transition(
                            job_id,
                            JobStatus.QUEUED,
                            reason="Requeued after restart",
                        )
                        summary["queued"].append(updated.to_dict())
                    except QueueError:
                        pass
                elif status in TERMINAL_STATUSES:
                    summary["terminal"].append(job.to_dict())
                else:
                    summary["queued"].append(job.to_dict())
            self._save_locked()
        return summary


# ---------------------------------------------------------------------------
# Window / input leases
# ---------------------------------------------------------------------------


class WindowLeaseManager:
    """Non-blocking per-window leases plus one global input lease.

    UIA focus/input is serialized through a single input lease, while a
    per-window lease keyed by the provider window prevents two jobs aimed at
    the same application window from overlapping.  Leases are in-memory only:
    a crash clears them, which is the desired fail-open-for-restart behavior
    because persisted job state still requires review before any resend.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: dict[str, str] = {}
        self._input_owner: str | None = None

    def acquire_window(self, window_key: str, owner: str) -> bool:
        with self._lock:
            holder = self._windows.get(window_key)
            if holder is not None and holder != owner:
                return False
            self._windows[window_key] = owner
            return True

    def acquire_input(self, owner: str) -> bool:
        with self._lock:
            if self._input_owner is not None and self._input_owner != owner:
                return False
            self._input_owner = owner
            return True

    def acquire(self, window_key: str, owner: str) -> bool:
        if not self.acquire_window(window_key, owner):
            return False
        if not self.acquire_input(owner):
            self.release_window(window_key, owner)
            return False
        return True

    def release_window(self, window_key: str, owner: str) -> None:
        with self._lock:
            if self._windows.get(window_key) == owner:
                self._windows.pop(window_key, None)

    def release_input(self, owner: str) -> None:
        with self._lock:
            if self._input_owner == owner:
                self._input_owner = None

    def release(self, window_key: str, owner: str) -> None:
        self.release_window(window_key, owner)
        self.release_input(owner)

    def window_holder(self, window_key: str) -> str | None:
        with self._lock:
            return self._windows.get(window_key)

    def input_owner(self) -> str | None:
        with self._lock:
            return self._input_owner


# ---------------------------------------------------------------------------
# Ordering / scheduling helpers
# ---------------------------------------------------------------------------


def ordered_candidates(
    jobs: list[JobRecord],
    *,
    order_policy: str = "sequential",
    auto_advance: bool = False,
    awaiting_advance: bool = False,
    advance_gate_job_id: str | None = None,
) -> list[JobRecord]:
    """Return active jobs in the order the scheduler may consider them.

    * ``sequential`` (default): only the first active job may be processed;
      later jobs wait until it completes.
    * ``eligible_first`` with auto-advance enabled: every active job is a
      candidate, in queue order, so a job waiting on one provider cannot
      starve an eligible job on another provider.
    * With auto-advance disabled, only the first active job is a candidate;
      later jobs wait until the current job completes and the user explicitly
      advances the queue.  After a finish, only the gate job itself may
      continue its own continuation; otherwise the queue holds.
    """

    active = [job for job in jobs if job.status_enum in ACTIVE_STATUSES]
    if not active:
        return []
    if awaiting_advance:
        if advance_gate_job_id:
            allowed = [job for job in active if job.id == advance_gate_job_id]
            return allowed
        return []
    if order_policy == "eligible_first" and auto_advance:
        return active
    # Strict sequential head-of-line: find the first runnable/held job in
    # queue order.  Terminal jobs and disabled drafts are skipped; a stopped
    # job (paused, needs review, failed) holds later jobs behind it until the
    # user resolves it explicitly.
    for job in jobs:
        status = job.status_enum
        if status in TERMINAL_STATUSES or status == JobStatus.DRAFT:
            continue
        if status in ACTIVE_STATUSES:
            return [job]
        return []
    return []


def build_dry_run_plan(
    jobs: list[JobRecord],
    *,
    order_policy: str = "sequential",
    auto_advance: bool = False,
    awaiting_advance: bool = False,
    advance_gate_job_id: str | None = None,
    provider_status: dict[str, dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Describe the next planned operation without focusing or submitting."""

    now = now or datetime.now()
    provider_status = provider_status or {}
    candidates = ordered_candidates(
        jobs,
        order_policy=order_policy,
        auto_advance=auto_advance,
        awaiting_advance=awaiting_advance,
        advance_gate_job_id=advance_gate_job_id,
    )
    if not candidates:
        if awaiting_advance:
            return {
                "action": "hold",
                "job_id": None,
                "job_name": "",
                "provider": "",
                "chat_name": "",
                "detail": "Queue is holding after the current job finished; enable auto-advance or resume a job.",
                "at": now.isoformat(timespec="seconds"),
            }
        return {
            "action": "idle",
            "job_id": None,
            "job_name": "",
            "provider": "",
            "chat_name": "",
            "detail": "No active queue jobs.",
            "at": now.isoformat(timespec="seconds"),
        }
    for job in candidates:
        if job.scheduling_policy == "manual":
            continue
        if job.next_eligible_at:
            due = parse_iso(job.next_eligible_at)
            if due is not None and due > now:
                return {
                    "action": "wait",
                    "job_id": job.id,
                    "job_name": job.name,
                    "provider": job.provider,
                    "chat_name": job.chat_name,
                    "detail": f"Not eligible until {due.strftime('%I:%M:%S %p')}.",
                    "at": now.isoformat(timespec="seconds"),
                }
        if job.limit_reset_at:
            reset = parse_iso(job.limit_reset_at)
            if reset is not None and reset > now:
                return {
                    "action": "wait_limit",
                    "job_id": job.id,
                    "job_name": job.name,
                    "provider": job.provider,
                    "chat_name": job.chat_name,
                    "detail": f"Waiting for the {job.provider} limit reset at {reset.strftime('%I:%M %p')}, then a live recheck.",
                    "at": now.isoformat(timespec="seconds"),
                }
        status = provider_status.get(job.provider) or {}
        if status.get("limit_active"):
            return {
                "action": "wait_limit",
                "job_id": job.id,
                "job_name": job.name,
                "provider": job.provider,
                "chat_name": job.chat_name,
                "detail": f"{job.provider} is reporting an active rate limit.",
                "at": now.isoformat(timespec="seconds"),
            }
        if status.get("processing"):
            return {
                "action": "wait_response",
                "job_id": job.id,
                "job_name": job.name,
                "provider": job.provider,
                "chat_name": job.chat_name,
                "detail": f"{job.provider} is still responding.",
                "at": now.isoformat(timespec="seconds"),
            }
        if status.get("available") is False:
            return {
                "action": "blocked",
                "job_id": job.id,
                "job_name": job.name,
                "provider": job.provider,
                "chat_name": job.chat_name,
                "detail": status.get("detail") or "Target window is not available or verified.",
                "at": now.isoformat(timespec="seconds"),
            }
        prompt = job.effective_continuation_prompt() if job.submissions else job.prompt
        return {
            "action": "send",
            "job_id": job.id,
            "job_name": job.name,
            "provider": job.provider,
            "chat_name": job.chat_name,
            "detail": (
                f"Would send prompt ({len(prompt)} chars, hash {job.prompt_hash[:12]}…) "
                f"to {job.provider}"
                + (f' chat "{job.chat_name}"' if job.chat_name else " current chat")
                + f" with {len(job.attachments)} attachment(s)."
            ),
            "at": now.isoformat(timespec="seconds"),
        }
    return {
        "action": "idle",
        "job_id": None,
        "job_name": "",
        "provider": "",
        "chat_name": "",
        "detail": "No automatic job is currently eligible.",
        "at": now.isoformat(timespec="seconds"),
    }


def choose_send_candidate(
    jobs: list[JobRecord],
    *,
    order_policy: str,
    auto_advance: bool,
    awaiting_advance: bool,
    advance_gate_job_id: str | None,
    eligible_ids: set[str],
) -> JobRecord | None:
    for job in ordered_candidates(
        jobs,
        order_policy=order_policy,
        auto_advance=auto_advance,
        awaiting_advance=awaiting_advance,
        advance_gate_job_id=advance_gate_job_id,
    ):
        if job.status_enum not in SENDABLE_STATUSES:
            continue
        if job.id in eligible_ids:
            return job
    return None
