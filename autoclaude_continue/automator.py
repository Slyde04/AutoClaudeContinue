"""Background worker: detect rate limits, wait, and send the chosen message.

Polling never focuses, warms up, or launches either app; it only reads the
accessibility tree.  Focus is taken only at an explicitly authorized send
time, and is refused while the PC is locked, the user is active, a target
window is unverified, the global pause switch is on, or a task is paused,
cancelled, completed, or waiting for review.

Stage A behavior:
* No unsolicited Claude developer-mode probe.  Developer-mode status is
  reported as unknown until a send is attempted by the user.
* Durable task state (``run_state.py``) with idempotency keys, explicit
  transitions, pre-send verification, and crash/restart reconciliation.
* Passive manual-intervention detection (composer edits, chat switches,
  manual submission, processing) that pauses only the affected task.
* Global pause / kill switch, read-only status checks, separate task actions,
  chat verification, and explicit one-session window confirmation.
* Possible-limit evidence never schedules or sends automatically.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import queue
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import uiautomation as auto

from . import process_info
from .apps import AppAdapter, adapter_for, candidates_for, target_label
from .attachments import (
    build_terminal_message,
    is_image,
    manifest_hash as attachment_manifest_hash,
    provider_capability,
    validate_attachment,
)
from .config import Config, ConfigStore
from .input_safety import focus_is_safe, release_modifiers, user_idle_seconds
from .queue import (
    ACTIVE_STATUSES as QUEUE_ACTIVE_STATUSES,
    RESPONSE_CONFIRM_CHECKS,
    SENDABLE_STATUSES as QUEUE_SENDABLE_STATUSES,
    JobRecord,
    JobStatus,
    QueueError,
    QueueStore,
    WindowLeaseManager,
    build_dry_run_plan,
    choose_send_candidate,
    iso_or_none,
    ordered_candidates,
    parse_iso,
    reconcile_clock,
    retry_delay_seconds,
)
from .rate_limit import (
    LimitInfo,
    describe_assessment,
    format_duration,
    format_reset_time,
    limit_is_active as _limit_is_active,
)
from .run_state import (
    RunStateStore,
    TaskRecord,
    TaskStatus,
    TransitionError,
    hash_message,
    idempotency_key,
)
from .wake import WakeScheduler

log = logging.getLogger(__name__)

MAX_SEND_FAILURES = 3
STALE_RETRY_SECONDS = 300.0
POST_SEND_RECHECK_SECONDS = 30.0
NO_RESET_EPISODE = "no-reset"
INTERVENTION_SCAN_SECONDS = 60.0
POSSIBLE_LIMIT_RECHECK_SECONDS = 120.0
KILL_SWITCH_REASON = "Automation paused by user"
QUEUE_SEND_JOB_NONE = ""


def _episode_key(info: LimitInfo | None) -> str:
    """Identify one rate-limit episode by its reset time.

    A banner with no readable reset is treated as a single episode that lasts
    until the banner disappears.
    """

    if info is None or info.reset_at is None:
        return NO_RESET_EPISODE
    return info.reset_at.replace(microsecond=0).isoformat()


def _safe_hash(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="replace")).hexdigest()[:32]


def _normalize_chat_name(value: str) -> str:
    text = " ".join((value or "").strip().lower().split())
    for suffix in (" — claude", " - claude", " — chatgpt", " - chatgpt", " | chatgpt"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


class Automator(threading.Thread):
    """Owns all UI Automation calls and the wait/send state machine."""

    def __init__(
        self,
        store: ConfigStore,
        events: queue.Queue,
        run_state: RunStateStore | None = None,
        queue_store: QueueStore | None = None,
    ) -> None:
        super().__init__(name="AutoClaudeContinue", daemon=True)
        self.store = store
        self.events = events
        self.commands: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._stop_event = threading.Event()
        self._wake = threading.Event()
        self._scheduler = WakeScheduler()
        self._scheduled_for: datetime | None = None
        self._using_wake_timer = False

        if run_state is None:
            base = getattr(store, "path", None)
            state_path = (Path(base).parent / "run_state.json") if base else None
            run_state = RunStateStore(state_path)
        self._run_state = run_state
        if queue_store is None:
            base = getattr(store, "path", None)
            queue_path = (Path(base).parent / "queue.json") if base else None
            queue_store = QueueStore(queue_path)
        self._queue = queue_store
        self._queue_leases = WindowLeaseManager()
        self._queue_mono_deadlines: dict[str, float] = {}
        self._queue_clock_wall: datetime | None = None
        self._queue_clock_mono: float | None = None
        self._global_paused_queue_ids: set[str] = set()
        self._queue_send_job_id: str | None = None
        self._queue_reconciled = False
        self._reconciled = False
        self._task_id: str | None = None
        self._global_paused_task_id: str | None = None
        self._task_baseline_set = False
        self._task_chat_baseline = ""
        self._task_composer_baseline = ""
        self._task_fingerprint_baseline = ""
        self._task_last_composer = ""
        self._manual_task_id: str | None = None
        self._next_intervention_scan = 0.0
        self._last_phase_timings: dict[str, float] = {}
        self._last_blocked_window_reason = ""

        self._pending_adapter: AppAdapter | None = None
        self._pending_limit: LimitInfo | None = None
        self._send_retry_at: datetime | None = None
        self._send_failures = 0
        self._last_sent: dict[str, tuple[datetime | None, datetime]] = {}
        self._reset_retries: dict[str, int] = {}
        # App key -> episode key already answered; persists until the banner clears.
        self._answered: dict[str, str] = {}

        self._last_launch_at = 0.0
        self._next_timeout = 1.0
        self._settle_until = 0.0
        self._manual_send = False

    # ------------------------------------------------------------------
    # Public API (called from the GUI thread)
    # ------------------------------------------------------------------

    def submit(self, command: str, **kwargs: Any) -> None:
        self.commands.put((command, kwargs))
        self._wake.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake.set()
        self._scheduler.cancel()

    # ------------------------------------------------------------------
    # Thread loop
    # ------------------------------------------------------------------

    def run(self) -> None:
        with auto.UIAutomationInitializerInThread():
            self._reconcile_once()
            self._event_log("Monitoring started")
            while not self._stop_event.is_set():
                try:
                    self._process_commands()
                    if self._stop_event.is_set():
                        break
                    self._tick()
                except Exception as exc:
                    log.exception("Automator tick failed")
                    self._emit_state(
                        "error",
                        "Unexpected error",
                        str(exc),
                        color="red",
                    )
                    self._next_timeout = 15.0

                timeout = max(0.5, float(self._next_timeout))
                self._wake.wait(timeout)
                self._wake.clear()

            self._cancel_schedule()
            release_modifiers()
            self._emit_state("stopped", "Stopped", "Monitoring stopped.", color="gray")
            log.info("Automator stopped")

    # ------------------------------------------------------------------
    # Durable run-state helpers
    # ------------------------------------------------------------------

    def _rs(self) -> RunStateStore | None:
        return getattr(self, "_run_state", None)

    def _publish_run_state(self) -> None:
        rs = self._rs()
        if rs is None:
            return
        try:
            self.events.put({"type": "run_state", "run_state": rs.summary()})
        except Exception:
            log.debug("Could not publish run state", exc_info=True)

    def _reconcile_once(self) -> None:
        queue = getattr(self, "_queue", None)
        if queue is not None and not getattr(self, "_queue_reconciled", False):
            self._queue_reconciled = True
            try:
                queue_summary = queue.reconcile_startup()
            except Exception:
                queue_summary = {}
                log.exception("Could not reconcile persisted job queue")
            if queue_summary.get("review"):
                self._event_log(
                    f"Recovered {len(queue_summary['review'])} interrupted queue "
                    "job(s); review before resuming."
                )
            self._queue_publish()

        rs = self._rs()
        if rs is None or getattr(self, "_reconciled", False):
            return
        self._reconciled = True
        try:
            summary = rs.reconcile_startup()
        except Exception:
            log.exception("Could not reconcile persisted run state")
            return
        self._publish_run_state()
        review = summary.get("review") or []
        if review:
            latest = review[-1]
            try:
                rs.update_active(latest.get("id"))
            except Exception:
                pass
            self._event_log(
                f"Recovered {len(review)} interrupted task(s); no automatic retry."
            )
            provider = str(latest.get("provider") or "")
            self._emit_state(
                "needs_review",
                "Task needs review",
                "A previous task was interrupted. Review it before resuming; "
                "nothing will be retried automatically.",
                color="orange",
                app=provider or None,
            )
            self._publish_run_state()

    def _task_transition(
        self,
        task_id: str | None,
        status: TaskStatus,
        reason: str = "",
        **fields: Any,
    ) -> TaskRecord | None:
        rs = self._rs()
        if rs is None or not task_id:
            return None
        try:
            task = rs.transition(task_id, status, reason=reason, **fields)
        except (TransitionError, KeyError, ValueError):
            log.debug(
                "Skipped task transition to %s (%s)",
                status.value,
                reason,
            )
            return None
        self._publish_run_state()
        return task

    def _patch_task(self, task_id: str | None, **fields: Any) -> TaskRecord | None:
        rs = self._rs()
        if rs is None or not task_id:
            return None
        try:
            task = rs.patch_task(task_id, **fields)
        except (KeyError, ValueError):
            return None
        self._publish_run_state()
        return task

    def _current_task(self) -> TaskRecord | None:
        rs = self._rs()
        if rs is None:
            return None
        task_id = getattr(self, "_task_id", None)
        if task_id:
            task = rs.get(task_id)
            if task is not None:
                return task
        try:
            return rs.active_task()
        except Exception:
            return None

    @staticmethod
    def _is_submitted_status(status: TaskStatus) -> bool:
        return status in (
            TaskStatus.SUBMITTED_UNCONFIRMED,
            TaskStatus.SUBMITTED_CONFIRMED,
            TaskStatus.WAITING_FOR_RESPONSE,
            TaskStatus.RESPONSE_COMPLETE,
        )

    def _task_episode(self, manual: bool) -> str:
        if manual:
            return f"manual:{uuid.uuid4().hex}"
        limit = getattr(self, "_pending_limit", None)
        return _episode_key(limit)

    def _reset_baseline(self) -> None:
        self._task_baseline_set = False
        self._task_chat_baseline = ""
        self._task_composer_baseline = ""
        self._task_fingerprint_baseline = ""
        self._task_last_composer = ""

    def _remember_baseline(self, snapshot: Any) -> None:
        if snapshot is None:
            return
        self._task_baseline_set = True
        self._task_chat_baseline = str(getattr(snapshot, "chat_title", "") or "")
        self._task_composer_baseline = str(getattr(snapshot, "composer_text", "") or "")
        self._task_fingerprint_baseline = str(
            getattr(snapshot, "conversation_fingerprint", "") or ""
        )
        self._task_last_composer = self._task_composer_baseline

    def _latest_base_task(
        self,
        provider: str,
        chat_name: str,
        msg_hash: str,
        files_hash: str,
    ) -> TaskRecord | None:
        """Latest persisted task for the same target/prompt/files.

        Episode is deliberately ignored: a completed, cancelled, paused, or
        review-held task must not become sendable again just because the
        provider moved on to a new rate-limit window.
        """

        rs = self._rs()
        if rs is None:
            return None
        provider_n = (provider or "").strip().lower()
        chat_n = (chat_name or "").strip().lower()
        for task in reversed(rs.tasks()):
            if (
                task.provider == provider_n
                and task.chat_name.strip().lower() == chat_n
                and task.message_hash == msg_hash
                and task.attachment_manifest_hash == files_hash
            ):
                return task
        return None

    _AUTO_BLOCK_REASONS = {
        TaskStatus.RESPONSE_COMPLETE: "complete",
        TaskStatus.CANCELLED: "cancelled",
        TaskStatus.PAUSED: "paused",
        TaskStatus.NEEDS_USER_REVIEW: "review",
        TaskStatus.FAILED: "failed",
        TaskStatus.SENDING: "already sending",
    }

    def _supersede_other_tasks(self, submitted: TaskRecord) -> None:
        """Cancel other still-active tasks for the same target/prompt/files.

        A confirmed (or unconfirmed) submission answers that target for this
        point in time; any older queued/waiting task for the same message must
        not fire later and duplicate it.
        """

        rs = self._rs()
        if rs is None:
            return
        for other in rs.tasks():
            if other.id == submitted.id:
                continue
            if (
                other.provider == submitted.provider
                and other.chat_name.strip().lower()
                == submitted.chat_name.strip().lower()
                and other.message_hash == submitted.message_hash
                and other.attachment_manifest_hash
                == submitted.attachment_manifest_hash
                and other.status_enum
                in (
                    TaskStatus.DRAFT,
                    TaskStatus.QUEUED,
                    TaskStatus.WAITING_FOR_LIMIT,
                    TaskStatus.READY,
                )
            ):
                self._task_transition(
                    other.id,
                    TaskStatus.CANCELLED,
                    reason="Superseded by an already submitted task",
                )

    def _ensure_task(
        self,
        adapter: AppAdapter,
        config: Config,
        *,
        episode: str,
        status: TaskStatus,
        snapshot: Any = None,
        manual: bool = False,
        info: LimitInfo | None = None,
        make_active: bool = True,
    ) -> tuple[TaskRecord | None, str]:
        """Create or reuse the persisted task for one episode.

        Returns ``(task, blocked_reason)``.  A blocked task (paused, cancelled,
        completed, already submitted, or needing review) must not be sent.
        """

        rs = self._rs()
        if rs is None:
            return None, ""
        provider = adapter.key
        chat_name = self._chat_name(adapter, config)
        msg_hash = hash_message(config.message)
        files_hash = attachment_manifest_hash(config.attachments)
        key = idempotency_key(
            provider=provider,
            chat_name=chat_name,
            message_hash=msg_hash,
            attachment_manifest_hash=files_hash,
            episode=episode,
        )
        latest = self._latest_base_task(provider, chat_name, msg_hash, files_hash)
        if latest is not None:
            status_enum = latest.status_enum
            blocked_reason = self._AUTO_BLOCK_REASONS.get(status_enum, "")
            if blocked_reason:
                return latest, blocked_reason
            if latest.manual_intervention:
                # The user manually submitted/took over this task.  Do not
                # continue it automatically in a later limit window either.
                return latest, "submitted"
            if latest.is_submitted:
                if latest.idempotency_key == key:
                    return latest, "submitted"
                # A different episode after a normal automatic submission is a
                # new continuation; fall through and create a fresh task.
            elif status_enum in (
                TaskStatus.DRAFT,
                TaskStatus.QUEUED,
                TaskStatus.WAITING_FOR_LIMIT,
                TaskStatus.READY,
            ):
                # One active task per target/prompt/files.  If the banner's
                # reset time was corrected, keep the same task and re-key it
                # to the current episode instead of creating duplicates.
                self._task_id = latest.id
                if make_active:
                    try:
                        rs.update_active(latest.id)
                    except Exception:
                        pass
                if latest.episode != episode or latest.idempotency_key != key:
                    self._patch_task(
                        latest.id,
                        episode=episode,
                        idempotency_key=key,
                    )
                    latest = rs.get(latest.id) or latest
                if snapshot is not None and not getattr(
                    self, "_task_baseline_set", False
                ):
                    self._remember_baseline(snapshot)
                if (
                    status == TaskStatus.WAITING_FOR_LIMIT
                    and status_enum in (TaskStatus.QUEUED, TaskStatus.READY)
                ):
                    self._task_transition(
                        latest.id,
                        TaskStatus.WAITING_FOR_LIMIT,
                        reason="Waiting for rate-limit reset",
                    )
                return latest, ""
            else:
                # Unknown/unsupported state: fail closed rather than create a
                # second task that could submit a duplicate.
                return latest, "review"

        try:
            task = rs.create_task(
                provider=provider,
                chat_name=chat_name,
                message_hash=msg_hash,
                attachment_manifest_hash=files_hash,
                attachment_count=len(config.attachments),
                episode=episode,
                status=status,
                expected_chat_title=str(getattr(snapshot, "chat_title", "") or "")
                if snapshot is not None
                else "",
                composer_fingerprint=_safe_hash(
                    str(getattr(snapshot, "composer_text", "") or "")
                )
                if snapshot is not None
                else "",
                limit_reset_at=(
                    info.reset_at.isoformat()
                    if info is not None and info.reset_at is not None
                    else None
                ),
                limit_source=(info.source if info is not None else ""),
                limit_confidence=float(info.confidence if info is not None else 0.0),
                chat_id=str(getattr(snapshot, "chat_id", "") or "")
                if snapshot is not None
                else "",
                make_active=make_active,
            )
        except Exception:
            log.exception("Could not create a task record")
            return None, ""
        self._task_id = task.id
        if snapshot is not None:
            self._remember_baseline(snapshot)
        self._publish_run_state()
        return task, ""

    # ------------------------------------------------------------------
    # Main state machine
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        self._reconcile_once()
        settle = self._settle_until - time.monotonic()
        if settle > 0:
            # Give Windows a moment to restore input and the desktop after a
            # wake-from-sleep before touching UI Automation.
            self._next_timeout = max(0.5, settle)
            return

        config = self.store.get()

        if getattr(config, "automation_paused", False):
            self._handle_global_pause(config)
            return
        self._resume_after_global_pause(config)

        # A manual "Send now" always wins over detection being paused; it must
        # not wait for a banner scan or a scheduled reset.  The global kill
        # switch above still blocks it.
        if getattr(self, "_manual_send", False):
            self._manual_send = False
            if config.dry_run:
                self._emit_state(
                    "dry_run",
                    "Dry run preview",
                    "Preview only - nothing is focused or sent.",
                    color="blue",
                )
                self._next_timeout = min(float(config.poll_seconds), 5.0)
                return
            self._send_now(config)
            return

        if not config.detection_enabled:
            self._reset_pending()
            self._cancel_schedule()
            self._emit_state(
                "disabled",
                "Detection is off",
                "Turn it on to watch for rate limits and send automatically.",
                color="gray",
            )
            self._next_timeout = 3.0
            return

        queue_store = getattr(self, "_queue", None)
        if queue_store is not None and queue_store.jobs():
            self._queue_tick(config)
            return

        now = datetime.now()

        # A due send for the app we already detected has priority over another
        # app's banner.  This keeps a real reset from being postponed because
        # the second app happens to be limited too.
        if self._pending_adapter is not None:
            adapter = self._pending_adapter
            pending = self._pending_limit
            if self._send_retry_at is not None and now < self._send_retry_at:
                self._handle_pending_send(config)
                return
            due = (
                self._scheduled_for is None
                or now >= self._scheduled_for - timedelta(seconds=5)
            )
            if not due:
                self._handle_pending_send(config)
                return

            reset_passed = (
                pending is not None
                and pending.reset_at is not None
                and pending.reset_at <= now
            )
            if reset_passed:
                # Do not scan first: right after a reset the old banner is
                # normally still on screen, and treating it as a fresh limit is
                # what caused endless retries without a send.
                log.info(
                    "Reset passed for %s; attempting the send now",
                    adapter.display_name,
                )
                window = self._window_for_send(adapter, config)
                if window is None:
                    self._emit_not_found(adapter, config)
                    return
                self._send_continue(adapter, window, config)
                return

            result = self._scan_one(adapter, config)
            if result.unverified_reason:
                self._emit_unverified(adapter, result.unverified_reason)
                self._next_timeout = min(60.0, float(config.poll_seconds))
                return
            if result.snapshot is not None and result.snapshot.limit is not None:
                self._last_limit_snapshot = result.snapshot
                self._handle_limit(adapter, result.snapshot.limit, config)
                return
            if result.window is not None:
                self._send_continue(adapter, result.window, config)
                return
            if config.launch_if_missing:
                self._handle_pending_send(config)
                return
            self._emit_not_found(adapter, config)
            return

        scans = self._scan_all(config)
        self._clear_answered(scans)
        limited = [item for item in scans if item.snapshot is not None and item.snapshot.limit]

        if limited:
            self._handle_limited(scans=limited, config=config)
            return

        if self._pending_adapter is not None:
            self._handle_pending_send(config)
            return

        possible = [
            item
            for item in scans
            if item.snapshot is not None
            and item.snapshot.limit is None
            and getattr(item.snapshot, "possible_limit", None) is not None
        ]
        if possible:
            chosen = possible[0]
            assessment = chosen.snapshot.possible_limit
            detail = describe_assessment(assessment)
            self._emit_state(
                "possible_limit",
                "Possible limit — verify manually",
                detail,
                color="orange",
                app=chosen.adapter.key,
            )
            self._event_log(
                f"{chosen.adapter.display_name}: possible limit evidence "
                f"({detail}); nothing scheduled."
            )
            self._next_timeout = min(
                float(config.poll_seconds), POSSIBLE_LIMIT_RECHECK_SECONDS
            )
            return

        self._cancel_schedule()
        self._emit_idle(scans, config)

    # ------------------------------------------------------------------
    # Stage B queue scheduler
    # ------------------------------------------------------------------

    def _queue_publish(self) -> None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return
        try:
            self.events.put({"type": "queue", "queue": queue_store.snapshot()})
        except Exception:
            log.debug("Could not publish queue snapshot", exc_info=True)

    def _queue_pause_for_kill_switch(self) -> bool:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return False
        changed = False
        for job in queue_store.jobs():
            if job.status_enum == JobStatus.PAUSED:
                if job.last_reason == KILL_SWITCH_REASON:
                    self._global_paused_queue_ids.add(job.id)
                continue
            if job.status_enum not in QUEUE_ACTIVE_STATUSES:
                continue
            try:
                queue_store.transition(
                    job.id, JobStatus.PAUSED, reason=KILL_SWITCH_REASON
                )
            except (QueueError, KeyError):
                continue
            self._global_paused_queue_ids.add(job.id)
            self._queue_mono_deadlines.pop(job.id, None)
            changed = True
        if changed:
            self._queue_publish()
        return changed

    def _queue_resume_after_kill_switch(self) -> None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return
        paused_ids = set(getattr(self, "_global_paused_queue_ids", set()))
        if not paused_ids:
            # After a restart the in-memory set is empty; jobs persisted as
            # kill-switch-paused can still resume when the user clears the
            # kill switch, unless they were individually paused later.
            paused_ids = {
                job.id
                for job in queue_store.jobs()
                if job.status_enum == JobStatus.PAUSED
                and job.last_reason == KILL_SWITCH_REASON
            }
        changed = False
        for job_id in list(paused_ids):
            job = queue_store.get(job_id)
            if (
                job is None
                or job.status_enum != JobStatus.PAUSED
                or job.last_reason != KILL_SWITCH_REASON
            ):
                self._global_paused_queue_ids.discard(job_id)
                continue
            submitted = bool(job.last_submitted_at and job.submission_attempted)
            target = JobStatus.WAITING_RESPONSE if submitted else JobStatus.QUEUED
            try:
                queue_store.transition(
                    job_id, target, reason="Automation resumed by user"
                )
                changed = True
            except (QueueError, KeyError):
                log.debug("Could not resume queue job after kill switch", exc_info=True)
            self._global_paused_queue_ids.discard(job_id)
        if changed:
            self._queue_publish()

    def _queue_get(self, job_id: str | None) -> JobRecord | None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None or not job_id:
            return None
        return queue_store.get(job_id)

    def _queue_transition_job(
        self,
        job_id: str,
        status: JobStatus,
        reason: str = "",
        **fields: Any,
    ) -> JobRecord | None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return None
        try:
            updated = queue_store.transition(job_id, status, reason=reason, **fields)
        except (QueueError, KeyError, ValueError):
            log.debug("Queue transition skipped for %s", job_id, exc_info=True)
            return None
        if updated.status_enum not in QUEUE_ACTIVE_STATUSES:
            self._queue_mono_deadlines.pop(job_id, None)
        self._queue_publish()
        return updated

    @staticmethod
    def _queue_effective_config(config: Config, job: JobRecord) -> Config:
        continuation = job.submissions > 0
        if continuation:
            message = job.effective_continuation_prompt()
            attachments: tuple[str, ...] = ()
        else:
            message = job.prompt
            attachments = tuple(job.attachments)
        changes: dict[str, Any] = {
            "message": message,
            "attachments": attachments,
            "app_target": job.provider,
            "dry_run": False,
        }
        if job.provider == "terminal":
            changes["terminal_tab"] = job.chat_name
        else:
            changes["chat_name"] = job.chat_name
        return dataclasses.replace(config, **changes)

    def _queue_ensure_task(
        self,
        job: JobRecord,
        adapter: AppAdapter,
        config: Config,
        *,
        snapshot: Any = None,
    ) -> TaskRecord | None:
        rs = self._rs()
        if rs is None:
            return None
        msg_hash = hash_message(config.message)
        files_hash = attachment_manifest_hash(config.attachments)
        chat_name = self._chat_name(adapter, config)
        if job.current_task_id:
            existing = rs.get(job.current_task_id)
            if (
                existing is not None
                and existing.queue_id == job.id
                and existing.message_hash == msg_hash
                and existing.attachment_manifest_hash == files_hash
                and not existing.is_submitted
                and existing.status_enum
                in (
                    TaskStatus.DRAFT,
                    TaskStatus.QUEUED,
                    TaskStatus.WAITING_FOR_LIMIT,
                    TaskStatus.READY,
                )
            ):
                self._task_id = existing.id
                try:
                    rs.update_active(existing.id)
                except Exception:
                    pass
                return existing
        try:
            task = rs.create_task(
                provider=adapter.key,
                chat_name=chat_name,
                message_hash=msg_hash,
                attachment_manifest_hash=files_hash,
                attachment_count=len(config.attachments),
                episode=f"queue:{job.id}:{job.submissions}:{uuid.uuid4().hex}",
                status=TaskStatus.READY,
                expected_chat_title=job.chat_name,
                composer_fingerprint=_safe_hash(
                    str(getattr(snapshot, "composer_text", "") or "")
                ),
                chat_id=job.chat_id,
                queue_id=job.id,
                make_active=True,
            )
        except Exception:
            log.exception("Could not create a queue task record")
            return None
        self._task_id = task.id
        try:
            self._queue.patch_job(
                job.id, current_task_id=task.id, last_task_id=task.id
            )
        except Exception:
            log.debug("Could not link queue job to run-state task", exc_info=True)
        self._publish_run_state()
        return task

    def _queue_after_send_ok(
        self,
        job_id: str,
        adapter: AppAdapter,
        config: Config,
        snapshot: Any,
        result: Any,
    ) -> None:
        queue_store = getattr(self, "_queue", None)
        job = self._queue_get(job_id)
        if queue_store is None or job is None:
            return
        now = datetime.now()
        fingerprint = str(getattr(snapshot, "conversation_fingerprint", "") or "")
        chat_title = str(getattr(snapshot, "chat_title", "") or "") or job.chat_name
        fields: dict[str, Any] = {
            "submissions": int(job.submissions) + 1,
            "last_submitted_at": now.isoformat(timespec="seconds"),
            "last_submitted_message_hash": hash_message(config.message),
            "last_task_id": getattr(self, "_task_id", "") or job.last_task_id,
            "submission_attempted": True,
            "manual_send_requested": False,
            "retry_count": 0,
            "limit_reset_at": None,
            "limit_source": "",
            "limit_estimated": False,
            "limit_confidence": 0.0,
            "next_eligible_at": None,
            "next_eligible_reason": "",
            "response_baseline_hash": fingerprint,
            "response_started": False,
            "response_clear_checks": 0,
            "baseline_captured": True,
            "baseline_chat_title": chat_title,
            "baseline_composer_hash": _safe_hash(
                str(getattr(snapshot, "composer_text", "") or "")
            ),
            "baseline_fingerprint": fingerprint,
        }
        queue_store.circuit_record_success(adapter.key)
        unconfirmed = bool(getattr(result, "submitted", False))
        if job.completion_policy == "after_submit":
            fields["last_response_state"] = "not_tracked"
            reason = (
                "Submitted (confirmation not readable); completion policy after_submit"
                if unconfirmed
                else "Submitted; completion policy after_submit"
            )
            target = JobStatus.COMPLETED
        else:
            fields["last_response_state"] = "awaiting_response"
            reason = (
                "Prompt submitted (confirmation not readable); waiting for response"
                if unconfirmed
                else "Prompt submitted; waiting for response"
            )
            target = JobStatus.WAITING_RESPONSE
        if job.status_enum != JobStatus.SENDING:
            # A confirmed send must never be lost because of a bookkeeping
            # state mismatch; move through SENDING if the table allows it.
            if job.status_enum in QUEUE_SENDABLE_STATUSES:
                self._queue_transition_job(
                    job.id, JobStatus.SENDING, "Send confirmed"
                )
                job = self._queue_get(job.id) or job
        if job.status_enum != JobStatus.SENDING:
            log.warning("Queue job %s was not in sending state after submit", job.id)
            self._queue_publish()
            return
        self._queue_transition_job(job.id, target, reason, **fields)
        self._queue_mono_deadlines.pop(job.id, None)
        self._queue_publish()

    @staticmethod
    def _queue_limit_deadline(
        info: LimitInfo, now: datetime, config: Config
    ) -> tuple[datetime, datetime, bool]:
        estimated = bool(getattr(info, "estimated", False))
        reset_at = info.reset_at
        if reset_at is None or reset_at - now > timedelta(days=7):
            reset_at = now + timedelta(minutes=5)
            estimated = True
        recheck = max(0, int(getattr(config, "post_reset_recheck_seconds", 15) or 0))
        if reset_at <= now:
            next_at = now + timedelta(seconds=max(10, recheck))
            estimated = True
        else:
            next_at = reset_at + timedelta(seconds=recheck)
        return reset_at, next_at, estimated

    def _queue_apply_limit(
        self,
        job_id: str,
        adapter: AppAdapter,
        info: LimitInfo,
        config: Config,
    ) -> JobRecord | None:
        queue_store = getattr(self, "_queue", None)
        job = self._queue_get(job_id)
        if queue_store is None or job is None:
            return None
        now = datetime.now()
        mono = time.monotonic()
        reset_at, next_at, estimated = self._queue_limit_deadline(info, now, config)
        fields: dict[str, Any] = {
            "limit_reset_at": reset_at.isoformat(timespec="seconds"),
            "limit_source": str(getattr(info, "source", "") or ""),
            "limit_estimated": estimated,
            "limit_confidence": float(getattr(info, "confidence", 0.0) or 0.0),
            "next_eligible_at": next_at.isoformat(timespec="seconds"),
            "next_eligible_reason": "Post-reset live recheck",
            "manual_send_requested": False,
        }
        if job.status_enum in (
            JobStatus.QUEUED,
            JobStatus.READY,
            JobStatus.SENDING,
        ):
            fields["submission_attempted"] = False
        if job.status_enum != JobStatus.WAITING_LIMIT:
            reason = (
                f"Rate limit active on {adapter.display_name}; "
                "waiting for reset and live recheck"
            )
            updated = self._queue_transition_job(
                job_id, JobStatus.WAITING_LIMIT, reason, **fields
            )
        else:
            changed = any(getattr(job, key) != value for key, value in fields.items())
            if changed:
                updated = queue_store.note(job_id, "Rate limit wait updated", **fields)
                self._queue_publish()
            else:
                updated = job
        self._queue_mono_deadlines[job_id] = mono + max(
            0.0, (next_at - now).total_seconds()
        )
        return updated

    def _queue_handle_send_failure(
        self,
        job_id: str,
        adapter: AppAdapter,
        message: str,
        config: Config,
    ) -> None:
        queue_store = getattr(self, "_queue", None)
        job = self._queue_get(job_id)
        if queue_store is None or job is None:
            return
        now = datetime.now()
        mono = time.monotonic()
        opened = queue_store.circuit_record_failure(adapter.key, now)
        job = queue_store.get(job_id) or job
        safe_message = str(message or "Send failed").replace("\n", " ")[:200]
        task_id = job.current_task_id or (getattr(self, "_task_id", None) or "")
        max_retries = max(0, int(job.max_retries))
        attempts = int(job.retry_count) + 1
        if int(job.retry_count) >= max_retries:
            fields = {
                "retry_count": attempts,
                "next_eligible_at": None,
                "next_eligible_reason": "",
                "submission_attempted": False,
                "manual_send_requested": False,
            }
            reason = f"Send failed after {attempts} attempt(s): {safe_message}"
            if job.status_enum != JobStatus.FAILED:
                self._queue_transition_job(job_id, JobStatus.FAILED, reason, **fields)
            self._queue_mono_deadlines.pop(job_id, None)
            self._task_transition(
                task_id,
                TaskStatus.FAILED,
                reason="Queue send failed",
                submission_attempted=False,
            )
            self._event_log(f"{adapter.display_name}: queue job failed: {safe_message}")
            self._emit_state(
                "error",
                "Could not send",
                f"{safe_message} (queue job failed)",
                color="red",
                app=adapter.key,
            )
            self._next_timeout = max(1.0, min(60.0, float(config.poll_seconds)))
            self._queue_publish()
            return
        retry_count = attempts
        delay = retry_delay_seconds(int(job.retry_count), seed=f"{job.id}:{retry_count}")
        next_at = now + timedelta(seconds=delay)
        allowed, open_until = queue_store.circuit_allow(adapter.key, now)
        if not allowed and open_until is not None and open_until > next_at:
            next_at = open_until
        fields = {
            "retry_count": retry_count,
            "next_eligible_at": next_at.isoformat(timespec="seconds"),
            "next_eligible_reason": "Retry after send failure",
            "submission_attempted": False,
            "manual_send_requested": False,
        }
        reason = f"Send failed; retry {retry_count}/{max_retries} scheduled"
        if job.status_enum == JobStatus.SENDING:
            self._queue_transition_job(job_id, JobStatus.QUEUED, reason, **fields)
        elif job.status_enum in (
            JobStatus.QUEUED,
            JobStatus.READY,
            JobStatus.WAITING_LIMIT,
        ):
            queue_store.note(job_id, reason, **fields)
            self._queue_publish()
        self._queue_mono_deadlines[job_id] = mono + max(
            0.0, (next_at - now).total_seconds()
        )
        self._task_transition(
            task_id,
            TaskStatus.READY,
            reason="Queue send failed; retry scheduled",
            submission_attempted=False,
        )
        if opened:
            self._event_log(
                f"{adapter.display_name}: circuit breaker opened after repeated "
                "send failures."
            )
        self._emit_state(
            "error",
            "Could not send",
            f"{safe_message} Retrying in {format_duration(delay)}.",
            color="red",
            app=adapter.key,
        )
        self._next_timeout = max(1.0, min(float(config.poll_seconds), float(delay)))

    def _queue_mark_unknown(self, job_id: str | None) -> None:
        job = self._queue_get(job_id)
        if job is None:
            return
        if job.status_enum == JobStatus.SENDING:
            self._queue_transition_job(
                job_id or job.id,
                JobStatus.NEEDS_REVIEW,
                "Send outcome unknown; manual review required",
                submission_attempted=True,
                manual_send_requested=False,
            )
        self._queue_mono_deadlines.pop(job.id, None)
        self._queue_publish()

    def _queue_mark_review(self, job_id: str | None, reason: str) -> None:
        job = self._queue_get(job_id)
        if job is None:
            return
        if job.status_enum in QUEUE_ACTIVE_STATUSES:
            self._queue_transition_job(
                job.id, JobStatus.NEEDS_REVIEW, reason or "Needs review"
            )
        self._queue_mono_deadlines.pop(job.id, None)

    def _queue_restore_after_defer(self, job_id: str | None) -> None:
        job = self._queue_get(job_id)
        if job is None or job.status_enum != JobStatus.SENDING:
            return
        self._queue_transition_job(
            job.id,
            JobStatus.WAITING_LIMIT if self._pending_limit is not None else JobStatus.QUEUED,
            "Deferred while response is running",
            submission_attempted=False,
        )

    def _queue_job_due(self, job: JobRecord, now: datetime, mono: float) -> bool:
        due_wall = parse_iso(job.next_eligible_at)
        if due_wall is not None and due_wall > now:
            return False
        deadline = getattr(self, "_queue_mono_deadlines", {}).get(job.id)
        if deadline is not None and mono < deadline:
            return False
        return True

    def _queue_observe_response(
        self, job: JobRecord, scan: "_ScanResult | None", config: Config
    ) -> str:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return ""
        snapshot = scan.snapshot if scan is not None else None
        if snapshot is None or not getattr(snapshot, "tree_ready", True):
            return ""
        fingerprint = str(getattr(snapshot, "conversation_fingerprint", "") or "")
        processing = bool(getattr(snapshot, "processing", False))
        baseline = str(job.response_baseline_hash or "")
        if processing:
            changed = False
            fields: dict[str, Any] = {}
            if not job.response_started:
                fields["response_started"] = True
                changed = True
            if job.response_clear_checks != 0:
                fields["response_clear_checks"] = 0
                changed = True
            if job.last_response_state != "responding":
                fields["last_response_state"] = "responding"
                changed = True
            if changed:
                queue_store.patch_job(job.id, **fields)
            return ""
        changed_fp = bool(fingerprint and baseline and fingerprint != baseline)
        if not job.response_started and not changed_fp:
            return ""
        if not changed_fp and baseline:
            return ""
        checks = int(job.response_clear_checks) + 1
        if checks < RESPONSE_CONFIRM_CHECKS:
            queue_store.patch_job(
                job.id, response_clear_checks=checks, last_response_state="finishing"
            )
            return ""
        submissions = int(job.submissions)
        if job.auto_continuation and (submissions - 1) < max(
            0, int(job.max_continuations)
        ):
            try:
                queue_store.transition(
                    job.id,
                    JobStatus.QUEUED,
                    reason="Response complete; continuation queued",
                    response_started=False,
                    response_clear_checks=0,
                    response_baseline_hash="",
                    baseline_captured=False,
                    baseline_fingerprint="",
                    last_response_state="complete",
                    next_eligible_at=None,
                    next_eligible_reason="",
                )
            except (QueueError, KeyError):
                log.debug("Could not queue continuation", exc_info=True)
            self._queue_publish()
            return "completed"
        try:
            queue_store.transition(
                job.id,
                JobStatus.COMPLETED,
                reason="Response complete; job finished",
                response_started=False,
                response_clear_checks=0,
                last_response_state="complete",
            )
        except (QueueError, KeyError):
            log.debug("Could not complete job after response", exc_info=True)
        self._queue_mono_deadlines.pop(job.id, None)
        self._queue_publish()
        return "completed"

    def _queue_send_candidate(
        self,
        job: JobRecord,
        adapter: AppAdapter | None,
        scan: "_ScanResult | None",
        config: Config,
    ) -> None:
        if adapter is None:
            return
        window = scan.window if scan is not None else None
        if window is None:
            return
        owner = f"queue:{job.id}"
        window_key = adapter.key
        if not self._queue_leases.acquire(window_key, owner):
            return
        effective = self._queue_effective_config(config, job)
        previous = getattr(self, "_queue_send_job_id", None)
        self._queue_send_job_id = job.id
        try:
            self._send_continue(
                adapter, window, effective, manual=False, queue_job_id=job.id
            )
        finally:
            self._queue_send_job_id = previous
            self._queue_leases.release(window_key, owner)

    def _schedule_queue_wake(self, target: datetime) -> None:
        same = (
            self._scheduled_for is not None
            and abs((self._scheduled_for - target).total_seconds()) < 1.0
        )
        if same:
            return
        used_wake = self._scheduler.schedule(target, self._on_wake_timer)
        self._scheduled_for = target
        self._using_wake_timer = used_wake
        if used_wake:
            self._event_log(
                f"Queue wake timer set for {target.strftime('%Y-%m-%d %I:%M:%S %p')}"
            )
        else:
            self._event_log(
                "Could not set a queue wake timer; using a normal timer "
                "(the PC must stay awake)"
            )

    def _queue_schedule_wake(
        self, queue_store: QueueStore, config: Config, now: datetime
    ) -> None:
        active = [
            job
            for job in queue_store.jobs()
            if job.status_enum in QUEUE_ACTIVE_STATUSES
        ]
        candidates = ordered_candidates(
            queue_store.jobs(),
            order_policy=config.queue_order,
            auto_advance=config.queue_auto_advance,
            awaiting_advance=queue_store.awaiting_advance(),
            advance_gate_job_id=queue_store.advance_gate_job_id(),
        )
        deadlines: list[datetime] = []
        for job in candidates:
            if job.scheduling_policy == "manual" and not job.manual_send_requested:
                continue
            due = parse_iso(job.next_eligible_at)
            if due is not None and due > now:
                deadlines.append(due)
        if not deadlines:
            if self._scheduled_for is not None:
                self._cancel_schedule()
            return
        deadline = min(deadlines)
        lead = max(5, int(getattr(config, "wake_early_seconds", 10) or 0))
        target = deadline - timedelta(seconds=lead)
        if target < now:
            target = now + timedelta(seconds=1)
        self._schedule_queue_wake(target)
        remaining = max(1.0, (target - now).total_seconds())
        self._next_timeout = min(
            max(1.0, float(config.poll_seconds)), remaining + 60.0
        )

    def _queue_tick(self, config: Config) -> None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return
        jobs = queue_store.jobs()
        if not jobs:
            self._cancel_schedule()
            return
        now = datetime.now()
        mono = time.monotonic()
        clock = reconcile_clock(
            getattr(self, "_queue_clock_wall", None),
            getattr(self, "_queue_clock_mono", None),
            now,
            mono,
        )
        self._queue_clock_wall = now
        self._queue_clock_mono = mono
        if clock.get("jumped") or clock.get("slept"):
            # Short monotonic deadlines cannot be trusted after a wall-clock
            # adjustment or sleep/resume; re-evaluate persisted deadlines.
            self._queue_mono_deadlines.clear()
            self._event_log(
                "Clock change or resume detected; rechecking queue deadlines live."
            )
        if config.queue_auto_advance and queue_store.awaiting_advance():
            queue_store.clear_advance_gate()
            jobs = queue_store.jobs()
        if config.dry_run:
            plan = build_dry_run_plan(
                jobs,
                order_policy=config.queue_order,
                auto_advance=config.queue_auto_advance,
                awaiting_advance=queue_store.awaiting_advance(),
                advance_gate_job_id=queue_store.advance_gate_job_id(),
                provider_status={},
                now=now,
            )
            self._emit_state(
                "dry_run",
                "Dry run preview",
                "Preview only — nothing is focused or sent.",
                color="blue",
            )
            self.events.put({"type": "queue_plan", "plan": plan})
            self._queue_publish()
            self._next_timeout = min(float(config.poll_seconds), 5.0)
            return
        active = [
            job
            for job in queue_store.jobs()
            if job.status_enum in QUEUE_ACTIVE_STATUSES
        ]
        if not active:
            self._cancel_schedule()
            self._queue_publish()
            self._next_timeout = min(float(config.poll_seconds), 30.0)
            return

        # Passive driver captures, deduplicated per provider.  No focus here.
        providers: list[str] = []
        for job in active:
            if job.provider not in providers:
                providers.append(job.provider)
        adapters: dict[str, AppAdapter] = {}
        scans: dict[str, _ScanResult] = {}
        for provider in providers:
            try:
                adapter = adapter_for(provider)
            except Exception:
                log.debug("Queue: no adapter for %r", provider, exc_info=True)
                continue
            adapters[provider] = adapter
            try:
                scans[provider] = self._scan_one(adapter, config)
            except Exception:
                log.debug("Queue: scan failed for %s", provider, exc_info=True)
                scans[provider] = _ScanResult(adapter, None, None)

        eligible_ids: set[str] = set()
        completed_response_ids: set[str] = set()
        for job in active:
            refreshed = queue_store.get(job.id)
            if (
                refreshed is None
                or refreshed.status_enum not in QUEUE_ACTIVE_STATUSES
            ):
                continue
            job = refreshed
            scan = scans.get(job.provider)
            snapshot = scan.snapshot if scan is not None else None
            if job.status_enum == JobStatus.WAITING_RESPONSE:
                if self._queue_observe_response(job, scan, config) == "completed":
                    completed_response_ids.add(job.id)
                continue
            if job.status_enum == JobStatus.SENDING:
                continue
            if job.status_enum == JobStatus.WAITING_LIMIT:
                if not self._queue_job_due(job, now, mono):
                    continue
                if (
                    snapshot is not None
                    and snapshot.limit is not None
                    and _limit_is_active(snapshot.limit)
                ):
                    adapter = adapters.get(job.provider)
                    if adapter is not None:
                        self._queue_apply_limit(
                            job.id, adapter, snapshot.limit, config
                        )
                    continue
                if snapshot is None or not getattr(snapshot, "tree_ready", True):
                    continue
                updated = self._queue_transition_job(
                    job.id,
                    JobStatus.READY,
                    "Rate limit cleared; live recheck passed",
                )
                if updated is not None:
                    job = updated
                    eligible_ids.add(job.id)
                continue
            if (
                snapshot is not None
                and snapshot.limit is not None
                and _limit_is_active(snapshot.limit)
            ):
                adapter = adapters.get(job.provider)
                if adapter is not None:
                    self._queue_apply_limit(job.id, adapter, snapshot.limit, config)
                continue
            if job.scheduling_policy == "manual" and not job.manual_send_requested:
                continue
            if not self._queue_job_due(job, now, mono):
                continue
            if snapshot is None or not getattr(snapshot, "tree_ready", True):
                continue
            if getattr(snapshot, "identity_checked", False) and not getattr(
                snapshot, "identity_verified", False
            ):
                continue
            allowed, _until = queue_store.circuit_allow(job.provider, now)
            if not allowed:
                continue
            if getattr(snapshot, "processing", False):
                continue
            if any(
                other.id != job.id
                and other.provider == job.provider
                and other.status_enum
                in (JobStatus.WAITING_RESPONSE, JobStatus.SENDING)
                for other in active
            ):
                continue
            adapter = adapters.get(job.provider)
            if adapter is None:
                continue
            effective = self._queue_effective_config(config, job)
            ok, reason = self._attachments_allowed(adapter, effective)
            if not ok:
                self._queue_transition_job(
                    job.id, JobStatus.NEEDS_REVIEW, reason[:300]
                )
                continue
            eligible_ids.add(job.id)

        candidate = choose_send_candidate(
            queue_store.jobs(),
            order_policy=config.queue_order,
            auto_advance=config.queue_auto_advance,
            awaiting_advance=queue_store.awaiting_advance(),
            advance_gate_job_id=queue_store.advance_gate_job_id(),
            eligible_ids=eligible_ids - completed_response_ids,
        )
        if candidate is not None and candidate.id not in completed_response_ids:
            adapter = adapters.get(candidate.provider)
            scan = scans.get(candidate.provider)
            self._queue_send_candidate(candidate, adapter, scan, config)
        self._queue_schedule_wake(queue_store, config, now)
        self._queue_publish()

    def _handle_global_pause(self, config: Config) -> None:
        queue_changed = self._queue_pause_for_kill_switch()
        task = self._current_task()
        if task is not None and task.status_enum == TaskStatus.PAUSED:
            # Only remember tasks paused by the kill switch itself; a task the
            # user paused individually must stay paused when automation resumes.
            if (
                task.last_reason == KILL_SWITCH_REASON
                and not self._global_paused_task_id
            ):
                self._global_paused_task_id = task.id
        elif task is not None and task.status_enum not in (
            TaskStatus.CANCELLED,
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.NEEDS_USER_REVIEW,
        ):
            paused = self._task_transition(
                task.id,
                TaskStatus.PAUSED,
                reason=KILL_SWITCH_REASON,
            )
            if paused is not None:
                self._global_paused_task_id = paused.id
                self._cancel_schedule()
                self._event_log("Automation paused; pending task saved as paused.")
        if queue_changed:
            self._cancel_schedule()
            self._event_log("Automation paused; queue jobs saved as paused.")
        self._manual_send = False
        self._cancel_schedule()
        self._emit_state(
            "paused",
            "Automation paused",
            "All automation is paused (kill switch). Use Resume automation to continue. "
            "Status checks are still available.",
            color="orange",
        )
        self._next_timeout = 5.0

    def _resume_after_global_pause(self, config: Config) -> None:
        self._queue_resume_after_kill_switch()
        task_id = getattr(self, "_global_paused_task_id", None)
        if not task_id:
            return
        self._global_paused_task_id = None
        task = self._current_task()
        if task is None or task.id != task_id or task.status_enum != TaskStatus.PAUSED:
            return
        if task.last_reason != KILL_SWITCH_REASON:
            # Individually paused or otherwise changed; never auto-resume it.
            return
        if task.is_submitted:
            target = TaskStatus.WAITING_FOR_RESPONSE
        elif self._pending_adapter is not None:
            target = TaskStatus.WAITING_FOR_LIMIT
        else:
            target = TaskStatus.READY
        resumed = self._task_transition(
            task.id, target, reason="Automation resumed by user"
        )
        if resumed is None and not task.is_submitted:
            # Fall back to queued if the persisted state moved concurrently.
            self._task_transition(
                task.id, TaskStatus.QUEUED, reason="Automation resumed by user"
            )
        if task.is_submitted:
            self._event_log(
                "Automation resumed; monitoring the already submitted task only."
            )
            self._emit_state(
                "waiting_for_response",
                "Monitoring submitted task",
                "This task was already submitted. Monitoring only; nothing was resent.",
                color="blue",
                app=task.provider or None,
            )
            self._next_timeout = 1.0
            return
        if self._pending_adapter is not None and self._pending_limit is not None:
            limit = self._pending_limit
            if limit.reset_at is not None and limit.reset_at > datetime.now():
                self._schedule_wait(
                    self._pending_adapter,
                    limit.reset_at,
                    limit.estimated,
                    config,
                )
            self._next_timeout = 1.0
        else:
            self._next_timeout = 1.0

    def _handle_limited(
        self,
        scans: list["_ScanResult"],
        config: Config,
    ) -> None:
        unhandled = [
            item
            for item in scans
            if item.adapter is not None
            and item.snapshot is not None
            and item.snapshot.limit is not None
            and not self._recently_sent(item.adapter.key, item.snapshot.limit)
        ]
        chosen = unhandled[0] if unhandled else scans[0]
        adapter = chosen.adapter
        snapshot = chosen.snapshot
        if adapter is None or snapshot is None or snapshot.limit is None:
            return

        info = snapshot.limit
        if self._recently_sent(adapter.key, info):
            self._pending_adapter = None
            self._pending_limit = None
            self._send_retry_at = None
            self._cancel_schedule()
            self._emit_state(
                "waiting",
                "Continue already sent",
                f"{adapter.display_name} is still showing the old limit banner. "
                "Waiting for it to clear.",
                reset_at=info.reset_at.isoformat() if info.reset_at else None,
                color="orange",
                app=adapter.key,
                estimated=info.estimated,
            )
            self._next_timeout = 30.0
            return

        self._last_limit_snapshot = snapshot
        self._handle_limit(adapter, info, config)

    def _handle_limit(
        self,
        adapter: AppAdapter,
        info: LimitInfo,
        config: Config,
    ) -> None:
        queue_job_id = getattr(self, "_queue_send_job_id", None)
        if queue_job_id:
            self._queue_apply_limit(queue_job_id, adapter, info, config)
            return
        snapshot = getattr(self, "_last_limit_snapshot", None)
        self._last_limit_snapshot = None
        now = datetime.now()
        log.info(
            "Handling a limit for %s: reset_at=%s, estimated=%s",
            adapter.display_name,
            info.reset_at.isoformat() if info.reset_at else "unknown",
            info.estimated,
        )

        if self._recently_sent(adapter.key, info):
            self._pending_adapter = None
            self._pending_limit = None
            self._send_retry_at = None
            self._cancel_schedule()
            self._emit_state(
                "waiting",
                "Continue already sent",
                f"A continuation for this {adapter.display_name} episode was "
                "already submitted. Waiting for the banner to clear.",
                reset_at=info.reset_at.isoformat() if info.reset_at else None,
                color="orange",
                app=adapter.key,
                estimated=info.estimated,
            )
            self._next_timeout = 30.0
            return

        # Never reschedule a task the user paused, cancelled, completed, or
        # already submitted.  The durable store check covers the same episode
        # and later rate-limit windows alike.
        rs = self._rs()
        episode = _episode_key(info)
        task: TaskRecord | None = None
        if rs is not None:
            task, blocked = self._ensure_task(
                adapter,
                config,
                episode=episode,
                status=TaskStatus.WAITING_FOR_LIMIT,
                snapshot=snapshot,
                info=info,
            )
            if blocked:
                self._block_send_for_task(adapter, task, blocked, config)
                self._next_timeout = min(float(config.poll_seconds), 30.0)
                return

        self._send_retry_at = None
        self._send_failures = 0
        self._pending_adapter = adapter
        self._pending_limit = info

        reset_at = info.reset_at
        estimated = info.estimated
        if reset_at is None:
            reset_at = now + timedelta(minutes=5)
            estimated = True

        # A parser mistake must not put the app to sleep for a week.
        if reset_at - now > timedelta(days=7):
            log.warning("Ignoring implausible reset time %s", reset_at)
            reset_at = now + timedelta(minutes=5)
            estimated = True

        retry_at = None
        if reset_at <= now:
            retries = self._reset_retries.get(adapter.key, 0)
            delay = min(STALE_RETRY_SECONDS, 10 * (2 ** min(retries, 5)))
            retry_at = now + timedelta(seconds=delay)
            estimated = True
            self._reset_retries[adapter.key] = retries + 1
            self._event_log(
                f"{adapter.display_name}'s reset time has passed; "
                f"retrying in {delay} seconds"
            )
        else:
            self._reset_retries[adapter.key] = 0

        if rs is not None and task is not None:
            self._patch_task(
                task.id,
                limit_reset_at=reset_at.isoformat(),
                limit_source=str(info.source or ""),
                limit_confidence=float(info.confidence or 0.0),
            )

        self._schedule_wait(
            adapter,
            reset_at,
            estimated,
            config,
            retry_at=retry_at,
        )

    def _schedule_wait(
        self,
        adapter: AppAdapter,
        reset_at: datetime,
        estimated: bool,
        config: Config,
        *,
        retry_at: datetime | None = None,
    ) -> None:
        now = datetime.now()
        target = (retry_at or reset_at) + timedelta(seconds=config.wake_early_seconds)
        if target <= now:
            target = now + timedelta(seconds=2)

        same = (
            self._scheduled_for is not None
            and abs((self._scheduled_for - target).total_seconds()) < 1.0
        )
        if not same:
            used_wake = self._scheduler.schedule(target, self._on_wake_timer)
            self._scheduled_for = target
            self._using_wake_timer = used_wake
            if used_wake:
                self._event_log(
                    f"Wake timer set for {target.strftime('%Y-%m-%d %I:%M:%S %p')}"
                )
            else:
                self._event_log(
                    "Could not set a wake timer; using a normal timer "
                    "(the PC must stay awake)"
                )

        if retry_at is not None:
            detail = (
                f"{adapter.display_name}'s reset time has passed. "
                f"Retrying at {retry_at.strftime('%I:%M:%S %p')}."
            )
        else:
            detail = f"{adapter.display_name} resets {format_reset_time(reset_at, now)}."
            if estimated:
                detail += " Estimated — will re-check."
        self._emit_state(
            "waiting",
            "Waiting for rate limit reset",
            detail,
            reset_at=reset_at.isoformat(),
            color="orange",
            app=adapter.key,
            estimated=estimated,
            retry_at=retry_at.isoformat() if retry_at is not None else None,
        )
        # Safety net in case the waitable timer never signals.  The scheduler
        # normally wakes us exactly at the target time.
        self._next_timeout = max(1.0, (target - now).total_seconds() + 60.0)

    def _handle_pending_send(self, config: Config) -> None:
        adapter = self._pending_adapter
        if adapter is None:
            self._reset_pending()
            return

        now = datetime.now()
        if self._scheduled_for is not None and now < self._scheduled_for - timedelta(seconds=5):
            remaining = max(0.0, (self._scheduled_for - now).total_seconds())
            reset_at = (
                self._pending_limit.reset_at if self._pending_limit else None
            )
            stale = reset_at is not None and reset_at <= now
            if stale:
                detail = (
                    f"{adapter.display_name}'s reset time has passed. "
                    f"Retrying in {format_duration(remaining)}."
                )
            else:
                detail = f"{adapter.display_name} resets in {format_duration(remaining)}."
            self._emit_state(
                "waiting",
                "Waiting for rate limit reset",
                detail,
                reset_at=reset_at.isoformat()
                if reset_at is not None
                else self._scheduled_for.isoformat(),
                retry_at=self._scheduled_for.isoformat() if stale else None,
                color="orange",
                app=adapter.key,
                estimated=bool(self._pending_limit and self._pending_limit.estimated),
            )
            # Moderate passive checks while waiting so user intervention is
            # noticed, but stay slow and never focus or send.
            timeout = max(2.0, min(remaining, float(config.poll_seconds)))
            if self._rs() is not None and remaining > INTERVENTION_SCAN_SECONDS:
                mono = time.monotonic()
                if mono >= getattr(self, "_next_intervention_scan", 0.0):
                    self._next_intervention_scan = mono + INTERVENTION_SCAN_SECONDS
                    result = self._scan_one(adapter, config)
                    if result.snapshot is not None and self._detect_takeover(
                        adapter, config, result.snapshot, manual=False
                    ):
                        self._reset_pending()
                        return
                    timeout = min(timeout, INTERVENTION_SCAN_SECONDS)
            self._next_timeout = timeout
            return

        if self._send_retry_at is not None and now < self._send_retry_at:
            remaining = (self._send_retry_at - now).total_seconds()
            self._emit_state(
                "error",
                "Could not send",
                f"{adapter.display_name} retrying in {format_duration(remaining)}.",
                reset_at=self._pending_limit.reset_at.isoformat()
                if self._pending_limit and self._pending_limit.reset_at
                else None,
                color="red",
                app=adapter.key,
            )
            self._next_timeout = min(float(config.poll_seconds), max(5.0, remaining))
            return

        window = self._window_for_send(adapter, config)
        if window is None:
            self._emit_not_found(adapter, config)
            return

        self._send_continue(adapter, window, config)

    # ------------------------------------------------------------------
    # Intervention / identity / attachment checks
    # ------------------------------------------------------------------

    def _emit_unverified(self, adapter: AppAdapter, reason: str) -> None:
        detail = (
            f"{reason or 'Process identity is unreadable'}. Automation is blocked "
            "until you confirm this window for this session."
        )
        self._emit_state(
            "unverified",
            f"{adapter.display_name} identity unverified",
            detail,
            color="orange",
            app=adapter.key,
        )

    def _emit_not_found(self, adapter: AppAdapter, config: Config) -> None:
        if getattr(self, "_last_blocked_window_reason", ""):
            reason = self._last_blocked_window_reason
            self._last_blocked_window_reason = ""
            self._emit_unverified(adapter, reason)
            self._next_timeout = min(60.0, float(config.poll_seconds))
            return
        self._emit_state(
            "not_found",
            f"{adapter.display_name} not found",
            "Open the app, or enable 'Launch the app if it isn't running'.",
            color="red",
            app=adapter.key,
        )
        self._next_timeout = min(60.0, float(config.poll_seconds))

    def _identity_allowed(self, adapter: AppAdapter, window: Any, snapshot: Any) -> tuple[bool, str]:
        if snapshot is not None and getattr(snapshot, "identity_checked", False):
            if getattr(snapshot, "identity_verified", False):
                return True, ""
            reason = str(getattr(snapshot, "identity_reason", "") or "")
            return False, reason or "unverified process identity"
        try:
            hwnd = int(getattr(window, "NativeWindowHandle", 0) or 0)
        except Exception:
            hwnd = 0
        executable = {"claude": "claude.exe", "chatgpt": "chatgpt.exe"}.get(
            adapter.key, ""
        )
        if hwnd and executable:
            if process_info.window_identity_allowed(hwnd, executable):
                return True, ""
            identity = process_info.window_identity(hwnd, executable)
            return False, identity.reason
        # Test doubles / terminal fixtures without a real HWND.
        return True, ""

    def _pause_task_for_review(
        self,
        adapter: AppAdapter,
        reason: str,
        title: str = "Needs review",
        *,
        status: TaskStatus = TaskStatus.NEEDS_USER_REVIEW,
        clear_pending: bool = True,
    ) -> None:
        task = self._current_task()
        if task is not None:
            if task.status_enum != status:
                updated = self._task_transition(task.id, status, reason=reason)
                if updated is not None:
                    self._patch_task(task.id, last_reason=reason[:300])
        if clear_pending:
            self._reset_pending()
            self._cancel_schedule()
        queue_job_id = getattr(self, "_queue_send_job_id", None)
        if queue_job_id:
            self._queue_mark_review(queue_job_id, reason)
        self._event_log(f"{adapter.display_name}: {reason}")
        self._emit_state(
            "needs_review" if status == TaskStatus.NEEDS_USER_REVIEW else status.value,
            title,
            reason,
            color="orange",
            app=adapter.key,
        )
        self._next_timeout = 5.0

    def _detect_takeover(
        self,
        adapter: AppAdapter,
        config: Config,
        snapshot: Any,
        *,
        manual: bool,
    ) -> bool:
        """Pause the task when the user has changed the target or taken over.

        Returns True when the current send must be abandoned.  Only the
        affected task is paused; global monitoring continues.
        """

        if manual or snapshot is None or self._rs() is None:
            return False
        if not getattr(self, "_task_baseline_set", False):
            return False

        title = str(getattr(snapshot, "chat_title", "") or "")
        composer = str(getattr(snapshot, "composer_text", "") or "")
        fingerprint = str(getattr(snapshot, "conversation_fingerprint", "") or "")
        baseline_title = getattr(self, "_task_chat_baseline", "")
        baseline_composer = getattr(self, "_task_composer_baseline", "")
        baseline_fp = getattr(self, "_task_fingerprint_baseline", "")
        last_composer = getattr(self, "_task_last_composer", baseline_composer)

        if (
            baseline_title
            and title
            and _normalize_chat_name(title) != _normalize_chat_name(baseline_title)
        ):
            self._pause_task_for_review(
                adapter,
                "The active chat changed while waiting; the task was paused "
                "instead of sending into whichever chat is open.",
                "Chat changed — needs review",
            )
            return True

        processing = bool(getattr(snapshot, "processing", False))
        conversation_changed = bool(
            fingerprint and baseline_fp and fingerprint != baseline_fp
        )
        composer_cleared = bool(
            (baseline_composer or last_composer)
            and last_composer
            and not composer.strip()
        )
        # A manual send leaves two independent traces: the conversation
        # fingerprint moves (new turn) and either a response starts running or
        # the draft we last saw in the composer is gone.  Require both kinds
        # of evidence instead of matching any single substring.
        manual_submit = bool(
            conversation_changed and (processing or composer_cleared)
        )

        # Track the last observed non-empty composer so a fast type+send
        # between passive scans can still be recognized as a manual submit.
        if composer.strip():
            self._task_last_composer = composer

        if not manual_submit and composer != baseline_composer:
            self._pause_task_for_review(
                adapter,
                "The message box was edited while waiting; review the task before "
                "sending.",
                "Composer changed — needs review",
            )
            return True

        if not manual_submit and conversation_changed:
            self._pause_task_for_review(
                adapter,
                "The conversation changed while waiting; review the task before "
                "sending another continuation.",
                "Conversation changed — needs review",
            )
            return True

        if manual_submit:
            task = self._current_task()
            if task is not None:
                status_enum = task.status_enum
                if status_enum in (
                    TaskStatus.QUEUED,
                    TaskStatus.WAITING_FOR_LIMIT,
                    TaskStatus.READY,
                ):
                    self._task_transition(
                        task.id,
                        TaskStatus.SUBMITTED_UNCONFIRMED,
                        reason="Manual submission detected; not resending",
                        manual_intervention=True,
                    )
            if getattr(self, "_pending_limit", None) is not None:
                self._answered[adapter.key] = _episode_key(self._pending_limit)
            self._reset_pending()
            self._cancel_schedule()
            self._event_log(
                f"{adapter.display_name}: manual submission detected; waiting for "
                "the user's response instead of sending another continuation."
            )
            self._emit_state(
                "submitted_unconfirmed",
                "Manual send detected",
                "A response is already running or was submitted manually. "
                "Automation will not send another continuation for this task.",
                color="blue",
                app=adapter.key,
            )
            self._next_timeout = min(float(config.poll_seconds), 30.0)
            return True

        return False

    def _attachments_allowed(self, adapter: AppAdapter, config: Config) -> tuple[bool, str]:
        attachments = tuple(getattr(config, "attachments", ()) or ())
        if not attachments:
            return True, ""
        if self._rs() is None:
            # Legacy unit-test harnesses do not exercise file validation here.
            return True, ""
        max_files = getattr(config, "attachments_max_files", 8)
        if len(attachments) > max_files:
            return False, f"Too many attachments ({len(attachments)}; limit {max_files})."
        max_bytes = getattr(config, "attachments_max_file_mb", 25) * 1024 * 1024
        provider = "terminal" if adapter.key == "terminal" else adapter.key
        if adapter.key == "terminal":
            if not getattr(config, "terminal_include_file_paths", False):
                return (
                    False,
                    "Terminal cannot attach files. Remove the attachments or enable "
                    "'Include file paths in prompt' in Settings.",
                )
            _message, error = build_terminal_message(
                config.message, attachments, True
            )
            if error:
                return False, error
            return True, ""
        for raw in attachments:
            info, reason = validate_attachment(
                raw,
                provider=provider,
                max_bytes=max_bytes,
                require_provider_support=False,
            )
            if info is None:
                return False, reason or "An attachment is not valid."
            if not info.supported:
                capability = provider_capability(provider)
                return (
                    False,
                    f"{info.name} is not natively supported by {adapter.display_name}: "
                    f"{capability.get('note', 'unsupported file type')}",
                )
            if not is_image(info.path):
                return (
                    False,
                    f"{info.name} cannot be uploaded automatically yet. Attach it in "
                    f"{adapter.display_name}, then resume the task (or use Terminal's "
                    "explicit path mode).",
                )
        return True, ""

    def _attachments_precheck(self, adapter: AppAdapter, config: Config) -> bool:
        ok, reason = self._attachments_allowed(adapter, config)
        if ok:
            return True
        self._pause_task_for_review(
            adapter,
            reason,
            "Attachment needs attention",
        )
        return False

    def _chat_already_selected(
        self, adapter: AppAdapter, chat_name: str, snapshot: Any
    ) -> bool:
        if adapter.key == "terminal" or snapshot is None:
            return False
        open_title = str(getattr(snapshot, "chat_title", "") or "")
        if not open_title or not chat_name:
            return False
        return _normalize_chat_name(open_title) == _normalize_chat_name(chat_name)

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------

    def _send_now(self, config: Config) -> None:
        """Send the configured message immediately (the 'Send now' button)."""

        if getattr(config, "automation_paused", False):
            self._emit_state(
                "paused",
                "Automation paused",
                "Resume automation before sending a message.",
                color="orange",
            )
            self._next_timeout = 5.0
            return

        target = (config.app_target or "claude").strip().lower()
        if target != "auto":
            adapter = adapter_for(target)
        else:
            adapter = self._pending_adapter
            if adapter is None:
                choices = candidates_for(config)
                adapter = choices[0]
                for candidate in choices:
                    try:
                        if candidate.find_window(config) is not None:
                            adapter = candidate
                            break
                    except Exception:
                        log.debug(
                            "Manual send: could not find %s",
                            candidate.display_name,
                            exc_info=True,
                        )

        log.info(
            "Manual send requested via %s (chat=%r, attachments=%d)",
            adapter.display_name,
            self._chat_name(adapter, config) or "<open chat>",
            len(config.attachments),
        )
        self._event_log(f"Manual send requested via {adapter.display_name}")

        window = self._window_for_send(adapter, config)
        if window is None:
            self._emit_not_found(adapter, config)
            return

        manual_task_id: str | None = None
        rs = self._rs()
        if rs is not None:
            try:
                task = rs.create_task(
                    provider=adapter.key,
                    chat_name=self._chat_name(adapter, config),
                    message_hash=hash_message(config.message),
                    attachment_manifest_hash=attachment_manifest_hash(
                        config.attachments
                    ),
                    attachment_count=len(config.attachments),
                    episode=f"manual:{uuid.uuid4().hex}",
                    status=TaskStatus.READY,
                    expected_chat_title=str(getattr(self, "_manual_chat_hint", "") or ""),
                )
                manual_task_id = task.id
                self._manual_task_id = task.id
                self._task_id = task.id
                self._reset_baseline()
                self._publish_run_state()
            except Exception:
                log.exception("Could not create a manual-send task record")

        self._send_continue(adapter, window, config, manual=True)
        if manual_task_id:
            if rs is not None:
                fresh = rs.get(manual_task_id)
                if fresh is not None and fresh.status_enum in (
                    TaskStatus.DRAFT,
                    TaskStatus.QUEUED,
                    TaskStatus.READY,
                    TaskStatus.WAITING_FOR_LIMIT,
                ):
                    # A manual send that did not submit must be reviewed rather
                    # than left active for a later automatic path to reuse.
                    self._task_transition(
                        fresh.id,
                        TaskStatus.NEEDS_USER_REVIEW,
                        reason="Manual send did not complete; review before retrying.",
                    )
            if getattr(self, "_manual_task_id", None) == manual_task_id:
                self._manual_task_id = None

    def _ensure_send_task(
        self,
        adapter: AppAdapter,
        config: Config,
        *,
        manual: bool,
        queue_job_id: str | None = None,
    ) -> tuple[TaskRecord | None, str]:
        rs = self._rs()
        if rs is None:
            return None, ""
        if queue_job_id is not None:
            job = self._queue_get(queue_job_id)
            if job is None:
                return None, "missing"
            return self._queue_ensure_task(job, adapter, config), ""
        if manual:
            task_id = getattr(self, "_manual_task_id", None)
            task = rs.get(task_id) if task_id else None
            if task is None:
                task, blocked = self._ensure_task(
                    adapter,
                    config,
                    episode=f"manual:{uuid.uuid4().hex}",
                    status=TaskStatus.READY,
                    manual=True,
                )
                if task is not None:
                    self._manual_task_id = task.id
                    self._task_id = task.id
                return task, blocked
            return task, ""
        episode = _episode_key(getattr(self, "_pending_limit", None))
        task, blocked = self._ensure_task(
            adapter,
            config,
            episode=episode,
            status=TaskStatus.READY,
            manual=False,
        )
        return task, blocked

    def _send_continue(
        self,
        adapter: AppAdapter,
        window: auto.Control,
        config: Config,
        *,
        manual: bool = False,
        queue_job_id: str | None = None,
    ) -> None:
        previous = getattr(self, "_queue_send_job_id", None)
        if queue_job_id is not None:
            self._queue_send_job_id = queue_job_id
        try:
            self._send_continue_impl(
                adapter, window, config, manual=manual, queue_job_id=queue_job_id
            )
        finally:
            if queue_job_id is not None:
                self._queue_send_job_id = previous

    def _send_continue_impl(
        self,
        adapter: AppAdapter,
        window: auto.Control,
        config: Config,
        *,
        manual: bool = False,
        queue_job_id: str | None = None,
    ) -> None:
        if getattr(config, "automation_paused", False):
            self._emit_state(
                "paused",
                "Automation paused",
                "Resume automation before sending.",
                color="orange",
            )
            self._next_timeout = 5.0
            return

        # A scheduled send only exists because a detected rate-limit episode is
        # pending.  If pending state was cleared (for example after an
        # ambiguous send outcome), a stale scheduled call must never open a new
        # task/episode and submit a duplicate.  Legacy unit-test harnesses have
        # no durable store and are unaffected.
        if (
            not manual
            and queue_job_id is None
            and self._rs() is not None
            and self._pending_limit is None
        ):
            current = self._current_task()
            reason = (
                "review"
                if current is not None
                and current.status_enum == TaskStatus.NEEDS_USER_REVIEW
                else "no pending target"
            )
            self._block_send_for_task(adapter, current, reason, config)
            return

        chat_name = self._chat_name(adapter, config)
        log.info(
            "Send attempt via %s (chat=%r, attachments=%d, manual=%s)",
            adapter.display_name,
            chat_name or "<open chat>",
            len(config.attachments),
            manual,
        )
        safe, reason = focus_is_safe(
            pause_when_locked=config.pause_when_locked,
            defer_when_active=config.defer_when_active,
            active_grace_seconds=config.active_grace_seconds,
        )
        if not safe:
            self._emit_state(
                "deferred",
                f"Waiting to send to {adapter.display_name}",
                f"{reason}. Will try again when it is safe.",
                reset_at=self._pending_limit.reset_at.isoformat()
                if self._pending_limit and self._pending_limit.reset_at
                else None,
                color="orange",
                app=adapter.key,
            )
            self._next_timeout = 20.0
            return

        if not self._attachments_precheck(adapter, config):
            return

        task, blocked = self._ensure_send_task(
            adapter, config, manual=manual, queue_job_id=queue_job_id
        )
        if blocked:
            self._block_send_for_task(adapter, task, blocked, config)
            return
        if task is not None:
            if task.is_submitted:
                self._block_send_for_task(adapter, task, "submitted", config)
                return
            if task.status_enum in (
                TaskStatus.PAUSED,
                TaskStatus.CANCELLED,
                TaskStatus.RESPONSE_COMPLETE,
                TaskStatus.NEEDS_USER_REVIEW,
                TaskStatus.FAILED,
            ):
                self._block_send_for_task(
                    adapter, task, task.status_enum.value, config
                )
                return
            if task.status_enum == TaskStatus.DRAFT:
                self._task_transition(task.id, TaskStatus.QUEUED, reason="Preparing send")

        # Passive pre-send check before focus: processing, takeover, identity.
        if not manual:
            try:
                pre = adapter.scan_window(window)
            except Exception:
                pre = None
            if pre is not None:
                if not getattr(pre, "tree_ready", True):
                    self._emit_state(
                        "not_ready",
                        f"{adapter.display_name} is not readable",
                        "The app is open but its UI tree is temporarily unreadable; "
                        "retrying passive reads instead of clicking.",
                        color="red",
                        app=adapter.key,
                    )
                    self._next_timeout = min(60.0, float(config.poll_seconds))
                    return
                ok_identity, id_reason = self._identity_allowed(
                    adapter, window, pre
                )
                if not ok_identity:
                    self._pause_task_for_review(
                        adapter,
                        f"Process identity unverified ({id_reason}). Automation is blocked "
                        "until you confirm this window for this session.",
                        f"{adapter.display_name} identity unverified",
                    )
                    return
                if getattr(pre, "processing", False):
                    self._defer_while_processing(adapter, config)
                    self._restore_task_after_defer(task, pending=True)
                    return
                if self._detect_takeover(adapter, config, pre, manual=False):
                    return

        # Final pre-send verification against durable state: active, not
        # cancelled, not already submitted, matching destination chat.
        if task is not None:
            fresh = self._rs().get(task.id) if self._rs() is not None else None
            if fresh is None or fresh.is_submitted or fresh.status_enum in (
                TaskStatus.PAUSED,
                TaskStatus.CANCELLED,
                TaskStatus.RESPONSE_COMPLETE,
                TaskStatus.NEEDS_USER_REVIEW,
                TaskStatus.FAILED,
            ):
                self._block_send_for_task(
                    adapter,
                    fresh,
                    fresh.status_enum.value if fresh is not None else "missing",
                    config,
                )
                return
            expected_provider = adapter.key
            if fresh.provider and fresh.provider != expected_provider:
                self._block_send_for_task(adapter, fresh, "provider mismatch", config)
                return
            if task.status_enum == TaskStatus.SENDING:
                # Already attempted/in-flight; never start a blind second send.
                self._block_send_for_task(adapter, fresh, "already sending", config)
                return
            if fresh.status_enum == TaskStatus.SENDING:
                self._block_send_for_task(adapter, fresh, "already sending", config)
                return
            if task.status_enum not in (
                TaskStatus.QUEUED,
                TaskStatus.WAITING_FOR_LIMIT,
                TaskStatus.READY,
            ):
                self._block_send_for_task(
                    adapter, fresh, task.status_enum.value, config
                )
                return
            task = fresh

        self._emit_state(
            "sending",
            f"Sending to {adapter.display_name}",
            "Manual send requested." if manual else "The limit appears to be over.",
            color="blue",
            app=adapter.key,
        )
        focus_state = None
        phases: dict[str, float] = {}
        phase_t0 = time.perf_counter()
        send_invoked = False
        send_task = task
        try:
            t0 = time.perf_counter()
            focus_state = adapter.module.focus_window(window)
            phases["focus_ms"] = (time.perf_counter() - t0) * 1000.0
            # A stale upgrade modal can keep showing the old reset text after
            # the limit has actually lifted.  Clear it before judging the
            # window, or the worker would wait forever.
            adapter.dismiss_modal(window, timeout=1.5)
            t0 = time.perf_counter()
            snapshot = adapter.scan_window(window)
            phases["scan_ms"] = (time.perf_counter() - t0) * 1000.0

            if not getattr(snapshot, "tree_ready", True):
                self._emit_state(
                    "not_ready",
                    f"{adapter.display_name} is not readable",
                    "The app is open but its UI tree is temporarily unreadable; "
                    "retrying passive reads instead of clicking.",
                    color="red",
                    app=adapter.key,
                )
                self._restore_task_after_defer(task, pending=bool(self._pending_limit))
                self._next_timeout = min(60.0, float(config.poll_seconds))
                return

            ok_identity, id_reason = self._identity_allowed(adapter, window, snapshot)
            if not ok_identity:
                self._pause_task_for_review(
                    adapter,
                    f"Process identity unverified ({id_reason}). Automation is blocked "
                    "until you confirm this window for this session.",
                    f"{adapter.display_name} identity unverified",
                )
                return

            limit = snapshot.limit
            if limit is not None and _limit_is_active(limit):
                if manual:
                    log.info(
                        "Manual send: ignoring the active rate-limit banner on %s",
                        adapter.display_name,
                    )
                else:
                    log.info(
                        "Limit still active before sending to %s",
                        adapter.display_name,
                    )
                    self._restore_task_waiting(task)
                    self._last_limit_snapshot = snapshot
                    self._handle_limit(adapter, limit, config)
                    return
            elif limit is not None:
                log.info(
                    "Ignoring past-due limit banner before sending to %s",
                    adapter.display_name,
                )

            if snapshot.processing:
                self._defer_while_processing(adapter, config)
                self._restore_task_after_defer(task, pending=bool(self._pending_limit))
                return

            if not manual and self._detect_takeover(adapter, config, snapshot, manual=False):
                return

            if chat_name and not self._chat_already_selected(
                adapter, chat_name, snapshot
            ):
                t0 = time.perf_counter()
                ok, message = adapter.select_chat(window, chat_name)
                phases["select_chat_ms"] = (time.perf_counter() - t0) * 1000.0
                if not ok:
                    self._send_failed(adapter, message, config)
                    return
                self._event_log(message)
                adapter.dismiss_modal(window)
                t0 = time.perf_counter()
                snapshot = adapter.scan_window(window)
                phases["scan_ms"] = phases.get("scan_ms", 0.0) + (
                    time.perf_counter() - t0
                ) * 1000.0
                if not manual and self._detect_takeover(
                    adapter, config, snapshot, manual=False
                ):
                    return
                if snapshot.limit is not None and _limit_is_active(snapshot.limit):
                    if manual:
                        log.info(
                            "Manual send: limit banner reappeared after selecting "
                            "the chat; attempting the send anyway"
                        )
                    else:
                        self._restore_task_waiting(task)
                        self._last_limit_snapshot = snapshot
                        self._handle_limit(adapter, snapshot.limit, config)
                        return

            # The kill switch is checked again right before the irreversible
            # step; configuration may have changed while focus/selection ran.
            if getattr(self.store.get(), "automation_paused", False):
                self._emit_state(
                    "paused",
                    "Automation paused",
                    "Resume automation before sending a message.",
                    color="orange",
                    app=adapter.key,
                )
                self._next_timeout = 5.0
                return

            # Enter SENDING only immediately before invoking Send.  This marks
            # the attempt as possibly submitted for crash recovery, while
            # pre-send failures (identity, processing, limit, selection) leave
            # the task safely queued/waiting instead of looking submitted.
            if queue_job_id:
                current_job = self._queue_get(queue_job_id)
                if (
                    current_job is None
                    or current_job.status_enum not in QUEUE_SENDABLE_STATUSES
                ):
                    self._block_send_for_task(
                        adapter,
                        self._current_task(),
                        "queue job is no longer sendable",
                        config,
                    )
                    return
                sending_job = self._queue_transition_job(
                    queue_job_id, JobStatus.SENDING, "Scheduled send (queue)"
                )
                if sending_job is None:
                    self._block_send_for_task(
                        adapter,
                        self._current_task(),
                        "could not start queue send",
                        config,
                    )
                    return
            if task is not None and self._rs() is not None:
                fresh = self._rs().get(task.id)
                if (
                    fresh is None
                    or fresh.is_submitted
                    or fresh.status_enum
                    not in (
                        TaskStatus.QUEUED,
                        TaskStatus.WAITING_FOR_LIMIT,
                        TaskStatus.READY,
                    )
                ):
                    self._block_send_for_task(
                        adapter,
                        fresh,
                        fresh.status_enum.value if fresh is not None else "missing",
                        config,
                    )
                    return
                sending = self._task_transition(
                    fresh.id,
                    TaskStatus.SENDING,
                    reason="Manual send" if manual else "Scheduled send",
                )
                if sending is None:
                    self._block_send_for_task(
                        adapter, fresh, "could not start sending", config
                    )
                    return
                task = sending
                send_task = sending

            send_invoked = True
            t0 = time.perf_counter()
            result = adapter.send_message(
                window,
                config.message,
                attachments=config.attachments,
                preserve_draft=config.preserve_drafts,
                config=config,
            )
            phases["send_verify_ms"] = (time.perf_counter() - t0) * 1000.0
            phases["total_ms"] = (time.perf_counter() - phase_t0) * 1000.0
            self._last_phase_timings = phases
            log.info(
                "Send timing: %s",
                "; ".join(f"{key}={value:.0f}" for key, value in phases.items()),
            )
            if result.ok:
                self._mark_answered(adapter, window)
                self._last_sent[adapter.key] = (
                    self._pending_limit.reset_at if self._pending_limit else None,
                    datetime.now(),
                )
                self._reset_retries[adapter.key] = 0
                where = (
                    f' in "{chat_name}"'
                    if chat_name
                    else " in the open chat"
                )
                if result.submitted:
                    self._event_log(
                        f"Message submitted{where} via {adapter.display_name}; "
                        "the UI did not confirm it, so it will not be retried."
                    )
                else:
                    self._event_log(
                        f"Message sent{where} via {adapter.display_name}"
                    )
                if task is not None:
                    if result.submitted:
                        self._task_transition(
                            task.id,
                            TaskStatus.SUBMITTED_UNCONFIRMED,
                            reason="Submitted; confirmation not readable",
                        )
                    else:
                        confirmed = self._task_transition(
                            task.id,
                            TaskStatus.SUBMITTED_CONFIRMED,
                            reason="Confirmed by UI",
                        )
                        if confirmed is not None:
                            self._task_transition(
                                task.id,
                                TaskStatus.WAITING_FOR_RESPONSE,
                                reason="Waiting for the agent response",
                                observed_response_state="responding",
                            )
                    if not queue_job_id:
                        self._supersede_other_tasks(task)
                if queue_job_id:
                    self._queue_after_send_ok(
                        queue_job_id, adapter, config, snapshot, result
                    )
                else:
                    try:
                        self._reset_draft_after_send(config)
                    except Exception:
                        # Never let post-send bookkeeping turn a delivered message
                        # into a "failed" send that gets retried.
                        log.exception("Could not save the preset or reset the draft")
                        self._event_log(
                            "Message sent, but the draft could not be reset; see the log."
                        )
                self._reset_pending()
                self._cancel_schedule()
                self._emit_state(
                    "sent",
                    "Message submitted" if result.submitted else "Message sent",
                    f"Sent a message{where} via {adapter.display_name}.",
                    color="green",
                    app=adapter.key,
                )
                # Check again soon for a post-send limit instead of disappearing
                # for the full slow poll interval.
                self._next_timeout = min(
                    POST_SEND_RECHECK_SECONDS,
                    float(config.poll_seconds),
                )
                return

            if result.processing:
                self._defer_while_processing(adapter, config)
                self._restore_task_after_defer(task, pending=bool(self._pending_limit))
                if queue_job_id:
                    self._queue_restore_after_defer(queue_job_id)
                return

            if result.rate_limited:
                log.info("Still rate limited while sending: %s", result.message)
            # A side pop can appear just after submit even when the adapter only
            # saw a generic failure.  Trust an active limit before retrying.
            snapshot = adapter.scan_window(window)
            if snapshot.limit is not None and _limit_is_active(snapshot.limit):
                self._restore_task_waiting(task)
                self._last_limit_snapshot = snapshot
                self._handle_limit(adapter, snapshot.limit, config)
                return
            self._send_failed(adapter, result.message, config)
        except Exception as exc:
            log.exception("Send failed")
            if send_invoked and queue_job_id:
                self._queue_mark_unknown(queue_job_id)
            if send_invoked and send_task is not None and self._rs() is not None:
                fresh = self._rs().get(send_task.id)
                if fresh is not None and fresh.status_enum == TaskStatus.SENDING:
                    self._task_transition(
                        fresh.id,
                        TaskStatus.NEEDS_USER_REVIEW,
                        reason="Send outcome unknown; manual review required",
                    )
                    self._reset_pending()
                    self._cancel_schedule()
                    self._event_log(
                        f"{adapter.display_name}: send outcome unknown; "
                        "task needs review before any retry."
                    )
                    self._emit_state(
                        "needs_review",
                        "Send outcome unknown",
                        "The send attempt failed unexpectedly after it may have "
                        "started. Review the task before retrying.",
                        color="orange",
                        app=adapter.key,
                    )
                    self._next_timeout = min(float(config.poll_seconds), 30.0)
                    return
                if fresh is not None and fresh.is_submitted:
                    # The send already reached a submitted state; surface the
                    # error without risking a duplicate submission.
                    self._reset_pending()
                    self._cancel_schedule()
                    self._emit_state(
                        "error",
                        "Error after submission",
                        "The message was submitted, but a later step failed. "
                        "It will not be resent automatically.",
                        color="orange",
                        app=adapter.key,
                    )
                    self._next_timeout = min(float(config.poll_seconds), 30.0)
                    return
            self._send_failed(adapter, f"Unexpected error: {exc}", config)
        finally:
            if focus_state is not None:
                adapter.module.restore_focus(focus_state)
            release_modifiers()

    def _block_send_for_task(
        self,
        adapter: AppAdapter,
        task: TaskRecord | None,
        reason: str,
        config: Config,
    ) -> None:
        self._reset_pending()
        self._cancel_schedule()
        if reason == "submitted":
            self._emit_state(
                "waiting",
                "Already submitted",
                "This task was already submitted. It will not be sent again automatically.",
                color="blue",
                app=adapter.key,
            )
        elif reason == "cancelled":
            self._emit_state(
                "cancelled",
                "Task cancelled",
                "This task was cancelled and will not be sent.",
                color="gray",
                app=adapter.key,
            )
        elif reason == "paused":
            self._emit_state(
                "paused",
                "Task paused",
                "This task is paused. Resume it from the task card when ready.",
                color="orange",
                app=adapter.key,
            )
        elif reason == "complete":
            self._emit_state(
                "complete",
                "Task complete",
                "This task is already marked complete.",
                color="green",
                app=adapter.key,
            )
        elif reason == "review":
            self._emit_state(
                "needs_review",
                "Task needs review",
                "Review this task before resuming it.",
                color="orange",
                app=adapter.key,
            )
        elif reason == "failed":
            self._emit_state(
                "error",
                "Task failed",
                "This task failed after repeated attempts. Review it from the task "
                "card before retrying.",
                color="red",
                app=adapter.key,
            )
        elif reason in ("already sending", "sending"):
            self._emit_state(
                "needs_review",
                "Send already in progress",
                "A send attempt for this task may already be in progress. "
                "Review the task instead of sending again.",
                color="orange",
                app=adapter.key,
            )
        else:
            self._emit_state(
                "needs_review",
                "Send blocked",
                f"This task cannot be sent ({reason}).",
                color="orange",
                app=adapter.key,
            )
        self._next_timeout = min(float(config.poll_seconds), 30.0)

    def _restore_task_waiting(self, task: TaskRecord | None) -> None:
        if task is None or self._rs() is None:
            return
        fresh = self._rs().get(task.id)
        if fresh is not None and fresh.status_enum in (
            TaskStatus.SENDING,
            TaskStatus.READY,
            TaskStatus.QUEUED,
        ):
            self._task_transition(
                fresh.id,
                TaskStatus.WAITING_FOR_LIMIT,
                reason="Rate limit still active",
                submission_attempted=False,
            )

    def _restore_task_after_defer(
        self, task: TaskRecord | None, *, pending: bool
    ) -> None:
        if task is None or self._rs() is None:
            return
        fresh = self._rs().get(task.id)
        if fresh is None or fresh.status_enum != TaskStatus.SENDING:
            return
        target = (
            TaskStatus.WAITING_FOR_LIMIT if pending else TaskStatus.READY
        )
        self._task_transition(
            fresh.id,
            target,
            reason="Deferred while response is running",
            submission_attempted=False,
        )

    @staticmethod
    def _chat_name(adapter: AppAdapter, config: Config) -> str:
        """Return the destination chat (or terminal tab) for this adapter."""

        if adapter.key == "terminal":
            return (config.terminal_tab or "").strip()
        return (config.chat_name or "").strip()

    def _defer_while_processing(
        self,
        adapter: AppAdapter,
        config: Config,
    ) -> None:
        """Refuse to send while a response is streaming.

        Clicking Send at that moment becomes a click on Stop and cancels the
        answer Claude is already writing.
        """

        log.info(
            "%s is still responding; deferring the send",
            adapter.display_name,
        )
        self._emit_state(
            "waiting",
            f"Waiting for {adapter.display_name}",
            "A response is still streaming, so no message was sent. "
            "Sending now would interrupt it.",
            reset_at=self._pending_limit.reset_at.isoformat()
            if self._pending_limit and self._pending_limit.reset_at
            else None,
            color="orange",
            app=adapter.key,
        )
        self._next_timeout = 45.0

    def _mark_answered(self, adapter: AppAdapter, window: auto.Control) -> None:
        """Remember which limit episode this send answered.

        The banner usually lingers after the reset.  Keying the guard by the
        reset time (and keeping it until the banner clears) means a poll an
        hour later cannot send the same message again.
        """

        key: str | None = None
        if self._pending_limit is not None:
            # The reset we deliberately waited for.  Do not adopt a brand-new
            # future banner here: that reset still needs its own send.
            key = _episode_key(self._pending_limit)
        else:
            # A manual send.  Only a stale banner is treated as answered; a
            # fresh future banner is a new episode that must still be handled.
            try:
                snapshot = adapter.scan_window(window)
                limit = snapshot.limit if snapshot is not None else None
                if limit is not None and not _limit_is_active(limit):
                    key = _episode_key(limit)
            except Exception:
                log.debug(
                    "Could not read the limit banner after sending to %s",
                    adapter.display_name,
                    exc_info=True,
                )
        self._answered[adapter.key] = key or NO_RESET_EPISODE

    def _clear_answered(self, scans: list["_ScanResult"]) -> None:
        for item in scans:
            if item.snapshot is not None and item.snapshot.limit is None:
                self._answered.pop(item.adapter.key, None)

    def _reset_draft_after_send(self, config: Config) -> None:
        """Save a sent custom message as a preset and restore ``continue``.

        This is deliberately tied to a successful send, not to typing, so
        ordinary drafts never pollute the preset list.
        """

        message = (config.message or "").strip() or "continue"
        if message == "continue" and not config.attachments:
            return
        saved = tuple(self.store.get().saved_messages)
        if message not in saved:
            saved = saved + (message,)
        updated = self.store.update(
            message="continue",
            attachments=(),
            saved_messages=saved,
        )
        if message == "continue":
            self._event_log('Cleared the sent attachments; the draft is back to "continue"')
        else:
            self._event_log(
                'Saved the sent message as a preset; the draft is back to "continue"'
            )
        self.events.put(
            {
                "type": "draft_reset",
                "message": updated.message,
                "saved_messages": list(updated.saved_messages),
                "attachments": list(updated.attachments),
            }
        )

    def _send_failed(
        self,
        adapter: AppAdapter,
        message: str,
        config: Config,
    ) -> None:
        queue_job_id = getattr(self, "_queue_send_job_id", None)
        if queue_job_id:
            job = self._queue_get(queue_job_id)
            if job is not None and (
                job.status_enum in QUEUE_SENDABLE_STATUSES
                or job.status_enum == JobStatus.SENDING
            ):
                self._queue_handle_send_failure(
                    queue_job_id, adapter, message, config
                )
            return
        self._send_failures += 1
        log.warning(
            "Send attempt %d/%d to %s failed: %s",
            self._send_failures,
            MAX_SEND_FAILURES,
            adapter.display_name,
            message,
        )
        stale_reset = bool(
            self._pending_limit
            and self._pending_limit.reset_at is not None
            and self._pending_limit.reset_at <= datetime.now()
        )
        task = self._current_task()
        if self._send_failures >= MAX_SEND_FAILURES:
            self._send_failures = 0
            self._send_retry_at = None
            if task is not None and task.status_enum == TaskStatus.SENDING:
                self._task_transition(
                    task.id,
                    TaskStatus.FAILED,
                    reason=f"Send failed after {MAX_SEND_FAILURES} attempts: {message}",
                    submission_attempted=False,
                )
            self._event_log(
                f"Gave up sending to {adapter.display_name} after "
                f"{MAX_SEND_FAILURES} attempts: {message}"
            )
            self._emit_state(
                "error",
                "Could not send",
                f"{message} (gave up after {MAX_SEND_FAILURES} attempts)",
                color="red",
                app=adapter.key,
            )
            self._reset_pending()
            self._cancel_schedule()
            # A past-due reset means the next scan can retry soon; do not
            # disappear for a full polling hour after a stale-banner failure.
            self._next_timeout = (
                STALE_RETRY_SECONDS if stale_reset else float(config.poll_seconds)
            )
            return

        delay = min(300, 30 * (2 ** (self._send_failures - 1)))
        self._send_retry_at = datetime.now() + timedelta(seconds=delay)
        if task is not None and task.status_enum == TaskStatus.SENDING:
            fresh = self._rs().get(task.id) if self._rs() is not None else None
            if fresh is not None and fresh.status_enum == TaskStatus.SENDING:
                self._task_transition(
                    fresh.id,
                    TaskStatus.WAITING_FOR_LIMIT
                    if self._pending_limit is not None
                    else TaskStatus.READY,
                    reason=f"Send failed; retry in {delay}s",
                    submission_attempted=False,
                )
        self._emit_state(
            "error",
            "Could not send",
            f"{message} Retrying in {format_duration(delay)}.",
            color="red",
            app=adapter.key,
        )
        self._next_timeout = float(delay)

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------

    def _scan_all(self, config: Config) -> list["_ScanResult"]:
        results: list[_ScanResult] = []
        for adapter in candidates_for(config):
            results.append(self._scan_one(adapter, config))
        return results

    def _scan_one(self, adapter: AppAdapter, config: Config) -> "_ScanResult":
        try:
            window = adapter.find_window(config)
        except Exception:
            log.debug("Could not find %s", adapter.display_name, exc_info=True)
            return _ScanResult(adapter, None, None)
        if window is None:
            candidate = None
            find_candidate = getattr(adapter, "find_candidate", None)
            if callable(find_candidate):
                candidate = find_candidate(config)
            if candidate is not None:
                reason = "unverified process identity"
                try:
                    hwnd = int(candidate.NativeWindowHandle or 0)
                except Exception:
                    hwnd = 0
                if hwnd:
                    executable = {
                        "claude": "claude.exe",
                        "chatgpt": "chatgpt.exe",
                    }.get(adapter.key)
                    if executable:
                        identity = process_info.window_identity(hwnd, executable)
                        reason = identity.reason or reason
                return _ScanResult(
                    adapter, None, None, unverified_reason=reason
                )
            return _ScanResult(adapter, None, None)

        try:
            snapshot = adapter.scan_window(window)
        except Exception:
            log.debug("Could not scan %s", adapter.display_name, exc_info=True)
            return _ScanResult(adapter, window, None)

        # The tree can be blank until the app has been focused once.  Do not
        # warm it up here: polling must never steal focus.
        return _ScanResult(adapter, window, snapshot)

    def _emit_idle(self, scans: list["_ScanResult"], config: Config) -> None:
        found = [item for item in scans if item.window is not None and item.snapshot is not None]
        broken = [item for item in scans if item.window is not None and item.snapshot is None]
        unverified = [item for item in scans if getattr(item, "unverified_reason", "")]
        if found:
            names = ", ".join(item.adapter.display_name for item in found)
            ready = [item for item in found if item.snapshot and item.snapshot.tree_ready]
            if not ready:
                self._emit_state(
                    "not_ready",
                    f"{names} is not readable yet",
                    "Open the app and focus it once so Windows can expose its UI.",
                    color="red",
                    app=found[0].adapter.key,
                )
                self._next_timeout = float(config.poll_seconds)
                return
            titles = [
                f'{item.adapter.display_name}: {item.snapshot.chat_title}'
                for item in ready
                if item.snapshot and item.snapshot.chat_title
            ]
            detail = "No active rate limit."
            if titles:
                detail = "No active rate limit. " + " · ".join(titles)
            if any(item.adapter.key == "claude" for item in ready) and getattr(
                config, "claude_dev_mode", False
            ):
                detail += " Limit status unknown until a send is attempted."
            self._emit_state(
                "idle",
                f"Monitoring {names}",
                detail,
                color="green",
                app=ready[0].adapter.key,
            )
            self._next_timeout = float(config.poll_seconds)
            return

        if broken:
            self._emit_state(
                "not_ready",
                f"{broken[0].adapter.display_name} is not readable",
                "Open the app and focus it once so Windows can expose its UI.",
                color="red",
                app=broken[0].adapter.key,
            )
            self._next_timeout = float(config.poll_seconds)
            return

        if unverified:
            item = unverified[0]
            self._emit_unverified(item.adapter, item.unverified_reason)
            self._next_timeout = min(60.0, float(config.poll_seconds))
            return

        targets = ", ".join(adapter.display_name for adapter in candidates_for(config))
        self._emit_state(
            "not_found",
            f"{targets} not found",
            "Open the app, or enable 'Launch the app if it isn't running'.",
            color="red",
            app=config.app_target if config.app_target != "auto" else None,
        )
        self._next_timeout = float(config.poll_seconds)

    # ------------------------------------------------------------------
    # Window / launch helpers
    # ------------------------------------------------------------------

    def _window_for_send(
        self,
        adapter: AppAdapter,
        config: Config,
    ) -> auto.Control | None:
        window = adapter.find_window(config)
        if window is not None:
            self._last_blocked_window_reason = ""
            return window

        # A visible window whose process identity is unverified must never
        # trigger a duplicate launch.  Report the unverified state instead.
        candidate = None
        find_candidate = getattr(adapter, "find_candidate", None)
        if callable(find_candidate):
            candidate = find_candidate(config)
        if candidate is not None:
            reason = "unverified process identity"
            try:
                hwnd = int(candidate.NativeWindowHandle or 0)
            except Exception:
                hwnd = 0
            if hwnd:
                executable = {"claude": "claude.exe", "chatgpt": "chatgpt.exe"}.get(
                    adapter.key
                )
                if executable:
                    reason = process_info.window_identity(hwnd, executable).reason or reason
            self._last_blocked_window_reason = reason
            log.info(
                "%s window exists but is not usable (%s); not launching a duplicate",
                adapter.display_name,
                reason,
            )
            return None

        self._last_blocked_window_reason = ""
        if not config.launch_if_missing:
            return None

        now = time.monotonic()
        if now - self._last_launch_at < 60.0:
            return None
        self._last_launch_at = now
        self._event_log(f"Launching {adapter.display_name}")
        if not adapter.launch(config):
            return None

        deadline = time.monotonic() + 30.0
        stop_event = getattr(self, "_stop_event", None)
        while time.monotonic() < deadline:
            if stop_event is not None:
                if stop_event.wait(1.0):
                    return None
            else:
                time.sleep(1.0)
            window = adapter.find_window(config)
            if window is not None:
                return window
        self._event_log(f"{adapter.display_name} did not open in time")
        return None

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    def _process_commands(self) -> None:
        while True:
            try:
                command, kwargs = self.commands.get_nowait()
            except queue.Empty:
                return

            if command == "stop":
                self._stop_event.set()
                return
            if command == "refresh_chats":
                self._refresh_chats()
            elif command == "check_now":
                config = self.store.get()
                if getattr(config, "automation_paused", False):
                    self._event_log(
                        "Manual send blocked while automation is paused."
                    )
                    self._emit_state(
                        "paused",
                        "Automation paused",
                        "Resume automation before sending a message.",
                        color="orange",
                    )
                    continue
                self._send_retry_at = None
                self._send_failures = 0
                self._manual_send = True
                log.info("Manual send requested from the UI")
                self._event_log("Manual send requested")
                self._next_timeout = 0.5
            elif command == "check_status":
                self._check_status()
            elif command == "config_changed":
                log.info("Configuration changed")
                self._next_timeout = min(self._next_timeout, 2.0)
            elif command == "queue_changed":
                self._queue_publish()
                self._next_timeout = min(self._next_timeout, 0.5)
            elif command == "verify_chat":
                self._verify_chat()
            elif command == "confirm_identity":
                self._confirm_identity()
            elif command == "pause_task":
                self._pause_task_command(kwargs.get("task_id"), reason="Paused by user")
            elif command == "takeover":
                self._pause_task_command(
                    kwargs.get("task_id"), reason="Taken over manually"
                )
            elif command == "cancel_task":
                self._cancel_task_command(kwargs.get("task_id"))
            elif command == "mark_complete":
                self._mark_complete_command(kwargs.get("task_id"))
            elif command == "resume_reviewed":
                self._resume_reviewed_command(kwargs.get("task_id"))
            else:
                log.debug("Unknown command %r", command)

    def _check_status(self) -> None:
        """Read-only passive scan.  Never focuses, sends, or reschedules."""

        config = self.store.get()
        results: list[dict[str, Any]] = []
        for adapter in candidates_for(config):
            result = self._scan_one(adapter, config)
            item: dict[str, Any] = {
                "app": adapter.key,
                "label": adapter.display_name,
                "status": "not_found",
                "chat_title": "",
                "detail": "",
                "reset_at": None,
                "estimated": False,
                "confidence": 0.0,
                "source": "",
                "rule": "",
            }
            if result.unverified_reason:
                item["status"] = "unverified"
                item["detail"] = result.unverified_reason
            elif result.snapshot is not None:
                snapshot = result.snapshot
                item["chat_title"] = str(getattr(snapshot, "chat_title", "") or "")
                if snapshot.limit is not None:
                    info = snapshot.limit
                    item["status"] = "limit"
                    item["reset_at"] = (
                        info.reset_at.isoformat() if info.reset_at else None
                    )
                    item["estimated"] = bool(info.estimated)
                    item["confidence"] = float(info.confidence)
                    item["source"] = str(info.source)
                    item["rule"] = str(info.matched_rule)
                    item["detail"] = (
                        f"Rate limit active ({info.source}, confidence "
                        f"{float(info.confidence):.2f})"
                    )
                    if info.reset_at is not None:
                        item["detail"] += f"; resets {format_reset_time(info.reset_at, datetime.now())}"
                    if info.estimated:
                        item["detail"] += " (estimated)"
                elif getattr(snapshot, "possible_limit", None) is not None:
                    assessment = snapshot.possible_limit
                    item["status"] = "possible_limit"
                    item["confidence"] = float(assessment.confidence)
                    item["source"] = str(assessment.source)
                    item["rule"] = str(assessment.matched_rule)
                    item["detail"] = describe_assessment(assessment)
                elif snapshot.processing:
                    item["status"] = "responding"
                    item["detail"] = "A response is currently running."
                elif not snapshot.tree_ready:
                    item["status"] = "not_ready"
                    item["detail"] = "The app is open but its UI is not readable yet."
                else:
                    item["status"] = "ready"
                    item["detail"] = "No active rate limit detected."
                    if adapter.key == "claude" and getattr(
                        config, "claude_dev_mode", False
                    ):
                        item["detail"] += (
                            " Limit status unknown until a send is attempted."
                        )
            elif result.window is not None:
                item["status"] = "not_ready"
                item["detail"] = "The app is open but its UI could not be read."
            results.append(item)

        by_status = {item["status"]: item for item in results}
        if "limit" in by_status:
            hit = by_status["limit"]
            state, title = "waiting", "Status checked — rate limit active"
            detail = f"{hit['label']}: {hit['detail']}"
            reset_at = hit["reset_at"]
            estimated = hit["estimated"]
            color = "orange"
        elif "possible_limit" in by_status:
            hit = by_status["possible_limit"]
            state, title = "possible_limit", "Possible limit — verify manually"
            detail = f"{hit['label']}: {hit['detail']}"
            reset_at = None
            estimated = False
            color = "orange"
        elif "unverified" in by_status:
            hit = by_status["unverified"]
            state, title = "unverified", f"{hit['label']} identity unverified"
            detail = hit["detail"]
            reset_at = None
            estimated = False
            color = "orange"
        elif "responding" in by_status:
            hit = by_status["responding"]
            state, title = "responding", f"{hit['label']} is responding"
            detail = hit["detail"]
            reset_at = None
            estimated = False
            color = "blue"
        elif "ready" in by_status:
            hit = by_status["ready"]
            state, title = "ready", "Status checked — ready"
            detail = f"{hit['label']}: {hit['detail']}"
            reset_at = None
            estimated = False
            color = "green"
        elif "not_ready" in by_status:
            hit = by_status["not_ready"]
            state, title = "not_ready", f"{hit['label']} is not readable"
            detail = hit["detail"]
            reset_at = None
            estimated = False
            color = "red"
        else:
            state, title = "not_found", "Status checked — app not found"
            detail = "Open the app, or enable 'Launch the app if it isn't running'."
            reset_at = None
            estimated = False
            color = "red"

        self._event_log("Status checked (read-only).")
        self._emit_state(
            state,
            title,
            detail,
            reset_at=reset_at,
            color=color,
            estimated=estimated,
            app=next(
                (item["app"] for item in results if item["status"] in (
                    "limit", "possible_limit", "unverified", "responding", "ready"
                )),
                None,
            ),
        )
        self.events.put({"type": "status_check", "results": results})

    def _verify_chat(self) -> None:
        config = self.store.get()
        desired = ""
        adapter: AppAdapter | None = None
        target = (config.app_target or "claude").strip().lower()
        if target == "terminal":
            adapter = adapter_for("terminal")
            desired = (config.terminal_tab or "").strip()
        elif target == "chatgpt":
            adapter = adapter_for("chatgpt")
            desired = (config.chat_name or "").strip()
        elif target == "claude":
            adapter = adapter_for("claude")
            desired = (config.chat_name or "").strip()
        else:
            desired = (config.chat_name or "").strip()
            for candidate in candidates_for(config):
                try:
                    if candidate.find_window(config) is not None:
                        adapter = candidate
                        break
                except Exception:
                    continue
            if adapter is None:
                adapter = candidates_for(config)[0]

        ok = False
        open_title = ""
        message = ""
        if not desired:
            message = "No destination chat is configured."
        else:
            result = self._scan_one(adapter, config)
            if result.unverified_reason:
                message = f"{adapter.display_name} window identity is unverified."
            elif result.snapshot is None:
                message = f"{adapter.display_name} window not found or not readable."
            else:
                open_title = str(result.snapshot.chat_title or "")
                if adapter.key == "terminal":
                    ok = desired.lower() in open_title.lower()
                else:
                    ok = _normalize_chat_name(open_title) == _normalize_chat_name(desired)
                message = (
                    f'Selected chat matches "{desired}".'
                    if ok
                    else f'Selected chat is "{open_title or "unknown"}", not "{desired}".'
                )
        self._event_log(f"Chat verification: {message}")
        self.events.put(
            {
                "type": "chat_verification",
                "ok": ok,
                "message": message,
                "app": adapter.key if adapter else None,
                "chat_title": open_title,
            }
        )

    def _confirm_identity(self) -> None:
        config = self.store.get()
        for adapter in candidates_for(config):
            find_candidate = getattr(adapter, "find_candidate", None)
            if not callable(find_candidate):
                continue
            candidate = find_candidate(config)
            if candidate is None:
                continue
            try:
                hwnd = int(candidate.NativeWindowHandle or 0)
            except Exception:
                hwnd = 0
            if not hwnd:
                continue
            executable = {"claude": "claude.exe", "chatgpt": "chatgpt.exe"}.get(
                adapter.key, ""
            )
            if executable:
                identity = process_info.window_identity(hwnd, executable)
                if identity.verified:
                    self.events.put(
                        {
                            "type": "identity_confirmed",
                            "ok": True,
                            "app": adapter.key,
                            "label": adapter.display_name,
                        }
                    )
                    return
                if identity.executable and not identity.confirmed:
                    # A readable process that is clearly another app (for
                    # example a browser tab) is never confirmable.
                    continue
            confirmed = process_info.confirm_window_identity(hwnd, executable)
            if confirmed:
                self._event_log(
                    f"Window identity confirmed by user for {adapter.display_name} "
                    "(this session only)."
                )
                self.events.put(
                    {
                        "type": "identity_confirmed",
                        "ok": True,
                        "app": adapter.key,
                        "label": adapter.display_name,
                    }
                )
                self._last_blocked_window_reason = ""
                self._next_timeout = 0.5
                return
            self._event_log(
                f"Could not confirm {adapter.display_name} window identity."
            )
        self.events.put({"type": "identity_confirmed", "ok": False, "app": None})
        self._event_log("No app window was available to confirm.")

    def _resolve_task(self, task_id: str | None) -> TaskRecord | None:
        rs = self._rs()
        if rs is None:
            return None
        if task_id:
            return rs.get(str(task_id))
        task = self._current_task()
        if task is not None:
            return task
        try:
            return rs.latest_task()
        except Exception:
            return None

    def _queue_apply_task_command(
        self, task: TaskRecord, status: JobStatus, reason: str
    ) -> None:
        queue_store = getattr(self, "_queue", None)
        if queue_store is None:
            return
        for job in queue_store.jobs():
            if job.current_task_id != task.id:
                continue
            if job.status_enum == status:
                continue
            try:
                queue_store.transition(job.id, status, reason=reason)
            except (QueueError, KeyError):
                log.debug(
                    "Could not map task action to queue job %s", job.id, exc_info=True
                )
                continue
            if status not in QUEUE_ACTIVE_STATUSES:
                self._queue_mono_deadlines.pop(job.id, None)
            self._queue_publish()

    def _pause_task_command(self, task_id: str | None, *, reason: str) -> None:
        rs = self._rs()
        task = self._resolve_task(task_id)
        if rs is None or task is None:
            self._event_log("No task is available to pause.")
            return
        try:
            updated = rs.transition(task.id, TaskStatus.PAUSED, reason=reason)
        except (TransitionError, KeyError) as exc:
            self._event_log(f"Could not pause task: {exc}")
            return
        self._queue_apply_task_command(updated, JobStatus.PAUSED, reason)
        self._publish_run_state()
        if getattr(self, "_task_id", None) == updated.id or (
            self._pending_adapter is not None and not task_id
        ):
            self._reset_pending()
            self._cancel_schedule()
        self._event_log(
            "Task paused" if reason == "Paused by user" else "Task taken over manually"
        )
        self._emit_state(
            "paused",
            "Task paused" if reason == "Paused by user" else "Taken over manually",
            "Automation will not send this task. Resume it from the task card when ready.",
            color="orange",
            app=updated.provider or None,
        )
        self._next_timeout = min(float(self.store.get().poll_seconds), 30.0)

    def _cancel_task_command(self, task_id: str | None) -> None:
        rs = self._rs()
        task = self._resolve_task(task_id)
        if rs is None or task is None:
            self._event_log("No task is available to cancel.")
            return
        try:
            updated = rs.cancel(task.id)
        except (TransitionError, KeyError) as exc:
            self._event_log(f"Could not cancel task: {exc}")
            return
        self._publish_run_state()
        if getattr(self, "_task_id", None) == updated.id or self._pending_adapter is not None:
            self._reset_pending()
            self._cancel_schedule()
        self._event_log("Task cancelled.")
        self._emit_state(
            "cancelled",
            "Task cancelled",
            "This task will not be sent or resumed automatically.",
            color="gray",
            app=updated.provider or None,
        )

    def _mark_complete_command(self, task_id: str | None) -> None:
        rs = self._rs()
        task = self._resolve_task(task_id)
        if rs is None or task is None:
            self._event_log("No task is available to mark complete.")
            return
        try:
            updated = rs.mark_complete(task.id)
        except (TransitionError, KeyError) as exc:
            self._event_log(f"Could not mark task complete: {exc}")
            return
        self._publish_run_state()
        if getattr(self, "_task_id", None) == updated.id or self._pending_adapter is not None:
            self._reset_pending()
            self._cancel_schedule()
        self._event_log("Task marked complete.")
        self._emit_state(
            "complete",
            "Task complete",
            "Marked complete by user.",
            color="green",
            app=updated.provider or None,
        )

    def _resume_reviewed_command(self, task_id: str | None) -> None:
        rs = self._rs()
        task = self._resolve_task(task_id)
        if rs is None or task is None:
            self._event_log("No reviewed task is available to resume.")
            return
        try:
            updated = rs.resume_reviewed(task.id)
        except (TransitionError, KeyError) as exc:
            self._event_log(f"Could not resume task: {exc}")
            return
        self._publish_run_state()
        self._task_id = updated.id
        if updated.is_submitted:
            self._event_log(
                "Resumed monitoring for a previously submitted task; nothing was resent."
            )
            self._emit_state(
                "waiting_for_response",
                "Monitoring submitted task",
                "This task was already submitted. Monitoring only; nothing was resent.",
                color="blue",
                app=updated.provider or None,
            )
            return
        self._answered.pop(updated.provider, None)
        self._reset_pending()
        self._cancel_schedule()
        self._event_log("Task resumed by explicit user opt-in.")
        self._emit_state(
            "ready",
            "Task resumed",
            "The task is queued again. Normal limit detection will decide when to send.",
            color="blue",
            app=updated.provider or None,
        )
        self._next_timeout = 0.5

    def _refresh_chats(self) -> None:
        config = self.store.get()
        for adapter in candidates_for(config):
            try:
                window = adapter.find_window(config)
                if window is None:
                    continue
                if not adapter.has_tree(window):
                    continue
                chats = adapter.list_sidebar_chats(window)
                self.events.put(
                    {
                        "type": "chats",
                        "chats": chats,
                        "app": adapter.key,
                        "app_label": adapter.display_name,
                    }
                )
                return
            except Exception:
                log.exception("Could not list %s chats", adapter.display_name)
        self.events.put(
            {
                "type": "chats",
                "chats": [],
                "app": None,
                "app_label": "",
            }
        )

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def _emit_state(
        self,
        state: str,
        title: str,
        detail: str,
        reset_at: str | None = None,
        color: str = "gray",
        estimated: bool = False,
        app: str | None = None,
        retry_at: str | None = None,
    ) -> None:
        self.events.put(
            {
                "type": "state",
                "state": state,
                "title": title,
                "detail": detail,
                "reset_at": reset_at,
                "retry_at": retry_at,
                "color": color,
                "estimated": estimated,
                "app": app,
                "app_label": target_label(app) if app else "",
            }
        )

    def _event_log(self, message: str) -> None:
        log.info(message)
        self.events.put({"type": "log", "message": message, "level": "info"})

    def _recently_sent(self, app_key: str, info: LimitInfo) -> bool:
        # Persistent episode guard: once this reset has been answered, never
        # answer it again until the banner actually disappears.
        return self._answered.get(app_key) == _episode_key(info)

    def _on_wake_timer(self) -> None:
        self._settle_until = time.monotonic() + 5.0
        log.info("Wake timer fired; settling for 5 seconds")
        self._wake.set()

    def _reset_pending(self) -> None:
        self._pending_adapter = None
        self._pending_limit = None
        self._send_retry_at = None
        self._send_failures = 0
        if hasattr(self, "_task_baseline_set"):
            self._reset_baseline()

    def _cancel_schedule(self) -> None:
        self._scheduler.cancel()
        self._scheduled_for = None
        self._using_wake_timer = False


class _ScanResult:
    __slots__ = ("adapter", "window", "snapshot", "unverified_reason")

    def __init__(
        self,
        adapter: AppAdapter,
        window,
        snapshot,
        unverified_reason: str = "",
    ) -> None:
        self.adapter = adapter
        self.window = window
        self.snapshot = snapshot
        self.unverified_reason = unverified_reason
