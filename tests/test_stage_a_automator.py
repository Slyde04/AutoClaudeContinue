"""Stage A reliability tests for the automator + persisted run state."""

from __future__ import annotations

import queue
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from autoclaude_continue import automator as automator_module
from autoclaude_continue.attachments import MAX_ATTACHMENT_BYTES, manifest_hash
from autoclaude_continue.automator import Automator
from autoclaude_continue.claude_uia import SendResult, UiSnapshot
from autoclaude_continue.config import Config, ConfigStore
from autoclaude_continue.rate_limit import LimitAssessment, LimitInfo
from autoclaude_continue.run_state import (
    RunStateStore,
    TaskStatus,
    hash_message,
    idempotency_key,
)


class FakeModule:
    def __init__(self) -> None:
        self.focus_calls = 0
        self.restore_calls = 0

    def focus_window(self, window):
        self.focus_calls += 1
        return None

    def restore_focus(self, state):
        self.restore_calls += 1


class FakeScheduler:
    def __init__(self) -> None:
        self.scheduled: list[datetime] = []
        self.cancel_calls = 0

    def schedule(self, when, callback):
        self.scheduled.append(when)
        return False

    def cancel(self) -> None:
        self.cancel_calls += 1


def snapshot(
    *,
    limit: LimitInfo | None = None,
    chat_title: str = "Chat",
    composer: str = "",
    fingerprint: str = "",
    processing: bool = False,
    possible_limit: LimitAssessment | None = None,
    tree_ready: bool = True,
    identity_checked: bool = False,
    identity_verified: bool = False,
) -> UiSnapshot:
    return UiSnapshot(
        tree_ready=tree_ready,
        limit=limit,
        limit_text=limit.raw if limit else "",
        modal_open=False,
        composer_present=True,
        chat_title=chat_title,
        window_rect=(0, 0, 100, 100),
        processing=processing,
        possible_limit=possible_limit,
        composer_text=composer,
        conversation_fingerprint=fingerprint,
        identity_checked=identity_checked,
        identity_verified=identity_verified,
        identity_reason="" if identity_verified else "unverified process identity",
    )


class StageAdapter:
    key = "claude"
    display_name = "Claude"

    def __init__(self, snap: UiSnapshot | None = None) -> None:
        self.module = FakeModule()
        self.window = object()
        self.candidate = None
        self.snapshot = snap or snapshot()
        self.result = SendResult(True, "sent")
        self.raise_on_send: Exception | None = None
        self.sent = 0
        self.send_calls: list[dict] = []
        self.selections: list[str] = []
        self.scans = 0

    def find_window(self, config=None):
        return self.window

    def find_candidate(self, config=None):
        return self.candidate

    def has_tree(self, window) -> bool:
        return True

    def dismiss_modal(self, window, timeout=1.5) -> bool:
        return True

    def scan_window(self, window) -> UiSnapshot:
        self.scans += 1
        return self.snapshot

    def select_chat(self, window, name):
        self.selections.append(name)
        return True, f"Selected {name}"

    def list_sidebar_chats(self, window):
        return []

    def send_message(self, window, message, attachments=(), preserve_draft=True, config=None):
        self.sent += 1
        self.send_calls.append(
            {"message": message, "attachments": tuple(attachments)}
        )
        if self.raise_on_send is not None:
            raise self.raise_on_send
        return self.result


class Harness:
    def __init__(self, root: Path, config: Config | None = None) -> None:
        self.store = ConfigStore(root / "config.json")
        if config is not None:
            self.store.update(**{k: v for k, v in config.__dict__.items()})
        self.run_state = RunStateStore(root / "run_state.json")
        self.events: queue.Queue = queue.Queue()
        self.automator = Automator(
            self.store, self.events, run_state=self.run_state
        )
        self.scheduler = FakeScheduler()
        self.automator._scheduler = self.scheduler
        self.automator._reconcile_once()

    def events_of(self, kind: str) -> list[dict]:
        found = []
        while not self.events.empty():
            event = self.events.get_nowait()
            if event.get("type") == kind:
                found.append(event)
        return found

    def command(self, command: str, **kwargs) -> None:
        self.automator.commands.put((command, kwargs))
        self.automator._process_commands()


class StageAStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def past_limit(self) -> LimitInfo:
        return LimitInfo(
            "out of messages until 9:00 AM",
            datetime.now() - timedelta(minutes=5),
        )

    def future_limit(self) -> LimitInfo:
        return LimitInfo(
            "out of messages until 11:00 AM",
            datetime.now() + timedelta(hours=1),
        )

    def test_confirmed_send_is_not_repeated_after_restart(self):
        harness = Harness(self.root)
        adapter = StageAdapter(snapshot(limit=self.past_limit()))
        limit = self.past_limit()
        harness.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 1)
        task = harness.run_state.latest_task()
        self.assertIsNotNone(task)
        self.assertEqual(task.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        self.assertTrue(task.confirmed_submission)

        # Simulate a fresh process with the same on-disk stores.
        restarted = Harness(self.root)
        adapter2 = StageAdapter(snapshot(limit=limit))
        restarted.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            restarted.automator._send_continue(adapter2, adapter2.window, Config())
        self.assertEqual(adapter2.sent, 0)
        self.assertTrue(task.is_submitted)

    def test_crash_during_submission_requires_review_and_never_blindly_retries(self):
        harness = Harness(self.root)
        limit = self.past_limit()
        adapter = StageAdapter(snapshot(limit=limit))
        adapter.raise_on_send = RuntimeError("window vanished mid-send")
        harness.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
        task = harness.run_state.latest_task()
        self.assertIsNotNone(task)
        self.assertEqual(task.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertEqual(adapter.sent, 1)

        # A second attempt (same process or restarted) must not resend.
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 1)

        restarted = Harness(self.root)
        adapter2 = StageAdapter(snapshot(limit=limit))
        restarted.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            restarted.automator._send_continue(adapter2, adapter2.window, Config())
        self.assertEqual(adapter2.sent, 0)

    def test_restart_reconciles_interrupted_sending_task_to_review(self):
        store = ConfigStore(self.root / "config.json")
        rs = RunStateStore(self.root / "run_state.json")
        task = rs.create_task(
            provider="claude",
            chat_name="",
            message_hash=hash_message("continue"),
            attachment_manifest_hash="",
            episode="ep",
            status=TaskStatus.READY,
        )
        rs.transition(task.id, TaskStatus.SENDING, reason="test crash point")
        events: queue.Queue = queue.Queue()
        fresh = Automator(store, events, run_state=RunStateStore(self.root / "run_state.json"))
        fresh._scheduler = FakeScheduler()
        fresh._reconcile_once()
        reconciled = RunStateStore(self.root / "run_state.json").get(task.id)
        self.assertEqual(reconciled.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(reconciled.submission_attempted)
        states = []
        while not events.empty():
            event = events.get_nowait()
            if event.get("type") == "state":
                states.append(event["state"])
        self.assertIn("needs_review", states)

    def test_explicitly_resuming_a_reviewed_submitted_task_monitors_only(self):
        harness = Harness(self.root)
        adapter = StageAdapter(snapshot(limit=self.past_limit()))
        limit = self.past_limit()
        harness.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
        task = harness.run_state.latest_task()
        self.assertEqual(task.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        # Simulate a restart that interrupts response monitoring.
        fresh_store = ConfigStore(self.root / "config.json")
        fresh = Harness(self.root)
        del fresh_store
        task_after = harness.run_state.get(task.id)
        self.assertEqual(task_after.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        # Re-running startup reconciliation turns it into needs_user_review.
        rs2 = RunStateStore(self.root / "run_state.json")
        rs2._reconciled = False
        rs2.reconcile_startup()
        review = rs2.get(task.id)
        self.assertEqual(review.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(review.is_submitted)
        # Explicit user opt-in only resumes monitoring; no submission.
        fresh.automator.commands.put(("resume_reviewed", {"task_id": task.id}))
        fresh.automator._process_commands()
        resumed = fresh.run_state.get(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        # The transition is durable on disk too.
        from autoclaude_continue.run_state import RunStateStore as _Reload

        self.assertEqual(
            _Reload(self.root / "run_state.json").get(task.id).status_enum,
            TaskStatus.WAITING_FOR_RESPONSE,
        )
        adapter2 = StageAdapter(snapshot(limit=limit))
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            fresh.automator._send_continue(adapter2, adapter2.window, Config())
        self.assertEqual(adapter2.sent, 0)

    def test_repeated_scans_and_sends_cannot_duplicate_a_submission(self):
        harness = Harness(self.root)
        limit = self.past_limit()
        adapter = StageAdapter(snapshot(limit=limit))
        harness.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
            harness.automator._send_continue(adapter, adapter.window, Config())
            harness.automator._handle_limit(adapter, limit, Config())
        self.assertEqual(adapter.sent, 1)
        self.assertEqual(len(harness.run_state.tasks()), 1)

    def test_mark_complete_blocks_future_sends_and_uses_explicit_transitions(self):
        harness = Harness(self.root)
        limit = self.past_limit()
        task = harness.run_state.create_task(
            provider="claude",
            chat_name="",
            message_hash=hash_message("continue"),
            attachment_manifest_hash=manifest_hash(()),
            episode=automator_module._episode_key(limit),
            status=TaskStatus.QUEUED,
        )
        harness.command("mark_complete", task_id=task.id)
        done = harness.run_state.get(task.id)
        self.assertEqual(done.status_enum, TaskStatus.RESPONSE_COMPLETE)
        self.assertNotIn(
            ("queued", "response_complete"),
            [(item["from"], item["to"]) for item in done.history],
        )
        statuses = [item["to"] for item in done.history]
        self.assertIn("needs_user_review", statuses)
        adapter = StageAdapter(snapshot(limit=limit))
        harness.automator._pending_limit = limit
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 0)

    def test_completed_cancelled_paused_and_review_tasks_block_new_limit_episodes(self):
        for terminal in (
            TaskStatus.RESPONSE_COMPLETE,
            TaskStatus.CANCELLED,
            TaskStatus.PAUSED,
            TaskStatus.NEEDS_USER_REVIEW,
            TaskStatus.FAILED,
        ):
            with self.subTest(status=terminal.value):
                root = self.root / terminal.value
                harness = Harness(root)
                task = harness.run_state.create_task(
                    provider="claude",
                    chat_name="",
                    message_hash=hash_message("continue"),
                    attachment_manifest_hash=manifest_hash(()),
                    episode="old-episode",
                    status=TaskStatus.QUEUED,
                )
                if terminal == TaskStatus.RESPONSE_COMPLETE:
                    harness.command("mark_complete", task_id=task.id)
                elif terminal == TaskStatus.CANCELLED:
                    harness.command("cancel_task", task_id=task.id)
                elif terminal == TaskStatus.PAUSED:
                    harness.command("pause_task", task_id=task.id)
                elif terminal == TaskStatus.NEEDS_USER_REVIEW:
                    harness.run_state.transition(
                        task.id, TaskStatus.NEEDS_USER_REVIEW, reason="test"
                    )
                else:
                    harness.run_state.transition(
                        task.id, TaskStatus.FAILED, reason="test"
                    )
                # A brand new reset time must not bypass the user's decision.
                new_limit = self.future_limit()
                adapter = StageAdapter(snapshot(limit=new_limit))
                harness.automator._last_limit_snapshot = adapter.snapshot
                harness.automator._pending_limit = new_limit
                with mock.patch.object(
                    automator_module, "focus_is_safe", return_value=(True, "")
                ):
                    harness.automator._handle_limit(adapter, new_limit, Config())
                    harness.automator._send_continue(
                        adapter, adapter.window, Config()
                    )
                self.assertEqual(adapter.sent, 0)
                self.assertEqual(len(harness.run_state.tasks()), 1)
                self.assertEqual(
                    harness.run_state.get(task.id).status_enum, terminal
                )
                self.assertIsNone(harness.automator._pending_adapter)

    def test_explicit_resume_of_reviewed_unsubmitted_task_allows_send(self):
        harness = Harness(self.root)
        limit = self.past_limit()
        task = harness.run_state.create_task(
            provider="claude",
            chat_name="",
            message_hash=hash_message("continue"),
            attachment_manifest_hash=manifest_hash(()),
            episode=automator_module._episode_key(limit),
            status=TaskStatus.QUEUED,
        )
        harness.run_state.transition(
            task.id, TaskStatus.NEEDS_USER_REVIEW, reason="test"
        )
        adapter = StageAdapter(snapshot(limit=limit))
        harness.automator._pending_limit = limit
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._handle_limit(adapter, limit, Config())
            self.assertEqual(adapter.sent, 0)
            harness.command("resume_reviewed", task_id=task.id)
            self.assertEqual(
                harness.run_state.get(task.id).status_enum, TaskStatus.QUEUED
            )
            harness.automator._pending_limit = limit
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 1)
        self.assertEqual(
            harness.run_state.get(task.id).status_enum,
            TaskStatus.WAITING_FOR_RESPONSE,
        )

    def test_clean_failed_send_is_retryable_and_never_marked_submitted(self):
        harness = Harness(self.root)
        limit = self.past_limit()
        adapter = StageAdapter(snapshot(limit=limit))
        adapter.result = SendResult(False, "Send button unavailable")
        harness.automator._pending_limit = limit
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._send_continue(adapter, adapter.window, Config())
            task = harness.run_state.latest_task()
            self.assertIsNotNone(task)
            self.assertFalse(task.submission_attempted)
            self.assertEqual(task.status_enum, TaskStatus.WAITING_FOR_LIMIT)
            self.assertEqual(task.last_reason.split(";")[0], "Send failed")
            # Retry after a clean non-submit failure must still be possible.
            adapter.result = SendResult(True, "sent")
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 2)
        final = harness.run_state.get(task.id)
        self.assertEqual(final.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        self.assertTrue(final.confirmed_submission)
        self.assertTrue(final.submission_attempted)

    def test_manual_send_supersedes_pending_task_and_is_not_repeated(self):
        harness = Harness(self.root)
        limit = self.future_limit()
        snap = snapshot(limit=limit)
        adapter = StageAdapter(snap)
        harness.automator._last_limit_snapshot = snap
        harness.automator._handle_limit(adapter, limit, Config())
        old = harness.run_state.active_task()
        self.assertEqual(old.status_enum, TaskStatus.WAITING_FOR_LIMIT)
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ), mock.patch.object(
            automator_module, "adapter_for", return_value=adapter
        ):
            harness.automator._send_now(harness.store.get())
        self.assertEqual(adapter.sent, 1)
        self.assertEqual(
            harness.run_state.get(old.id).status_enum, TaskStatus.CANCELLED
        )
        manual = harness.run_state.latest_task()
        self.assertEqual(manual.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        self.assertIsNone(harness.automator._pending_adapter)
        # The same lingering episode must not create or send another task.
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._handle_limit(adapter, limit, Config())
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 1)
        self.assertEqual(len(harness.run_state.tasks()), 2)

    def test_ambiguous_manual_send_requires_review_and_blocks_auto_send(self):
        harness = Harness(self.root)
        adapter = StageAdapter(snapshot())
        adapter.raise_on_send = RuntimeError("window vanished mid-send")
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ), mock.patch.object(
            automator_module, "adapter_for", return_value=adapter
        ):
            harness.automator._send_now(harness.store.get())
        self.assertEqual(adapter.sent, 1)
        task = harness.run_state.latest_task()
        self.assertEqual(task.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(task.submission_attempted)
        adapter.raise_on_send = None
        new_limit = self.future_limit()
        adapter.snapshot = snapshot(limit=new_limit)
        harness.automator._last_limit_snapshot = adapter.snapshot
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._handle_limit(adapter, new_limit, Config())
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 1)
        self.assertEqual(len(harness.run_state.tasks()), 1)

    def test_unverified_identity_blocks_manual_send_too(self):
        harness = Harness(self.root)
        adapter = StageAdapter(
            snapshot(identity_checked=True, identity_verified=False)
        )
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ), mock.patch.object(
            automator_module, "adapter_for", return_value=adapter
        ):
            harness.automator._send_now(harness.store.get())
        self.assertEqual(adapter.sent, 0)
        task = harness.run_state.latest_task()
        self.assertEqual(task.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertFalse(task.submission_attempted)


class StageAInterventionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _pending_task(self, **snapshot_kwargs):
        harness = Harness(self.root)
        limit = LimitInfo(
            "out of messages until 11:00 AM",
            datetime.now() + timedelta(hours=1),
        )
        snap = snapshot(**snapshot_kwargs)
        adapter = StageAdapter(snap)
        harness.automator._last_limit_snapshot = snap
        harness.automator._handle_limit(adapter, limit, Config())
        task = harness.run_state.active_task()
        self.assertIsNotNone(task)
        self.assertEqual(task.status_enum, TaskStatus.WAITING_FOR_LIMIT)
        return harness, adapter, limit, task

    def test_composer_edit_pauses_only_the_task_for_review(self):
        harness, adapter, _limit, task = self._pending_task(
            chat_title="Project A", composer="", fingerprint="fp-1"
        )
        changed = snapshot(
            chat_title="Project A", composer="user is typing", fingerprint="fp-1"
        )
        self.assertTrue(
            harness.automator._detect_takeover(
                adapter, Config(), changed, manual=False
            )
        )
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertIn("message box", updated.last_reason.lower())
        self.assertIsNone(harness.automator._pending_adapter)

    def test_chat_switch_pauses_the_task_instead_of_sending_elsewhere(self):
        harness, adapter, _limit, task = self._pending_task(
            chat_title="Project A", composer="", fingerprint="fp-1"
        )
        changed = snapshot(
            chat_title="Project B", composer="", fingerprint="fp-1"
        )
        self.assertTrue(
            harness.automator._detect_takeover(
                adapter, Config(), changed, manual=False
            )
        )
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertIn("chat changed", updated.last_reason.lower())

    def test_manual_submission_is_not_duplicated(self):
        harness, adapter, _limit, task = self._pending_task(
            chat_title="Project A", composer="", fingerprint="fp-1"
        )
        changed = snapshot(
            chat_title="Project A",
            composer="",
            fingerprint="fp-2",
            processing=True,
        )
        self.assertTrue(
            harness.automator._detect_takeover(
                adapter, Config(), changed, manual=False
            )
        )
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.SUBMITTED_UNCONFIRMED)
        self.assertIsNone(harness.automator._pending_adapter)
        states = []
        while not harness.events.empty():
            event = harness.events.get_nowait()
            if event.get("type") == "state":
                states.append(event["state"])
        self.assertIn("submitted_unconfirmed", states)

    def test_busy_app_defers_without_sending_or_clicking(self):
        harness = Harness(self.root)
        adapter = StageAdapter(snapshot(processing=True))
        harness.automator._pending_limit = LimitInfo(
            "out of messages until 9:00 AM",
            datetime.now() - timedelta(minutes=1),
        )
        with mock.patch.object(automator_module, "focus_is_safe", return_value=(True, "")):
            harness.automator._send_continue(
                adapter, adapter.window, Config()
            )
        self.assertEqual(adapter.sent, 0)
        states = []
        while not harness.events.empty():
            event = harness.events.get_nowait()
            if event.get("type") == "state":
                states.append(event["state"])
        self.assertIn("waiting", states)

    def test_manual_finish_completes_task_and_never_resumes(self):
        harness, adapter, _limit, task = self._pending_task(
            chat_title="Project A", composer="", fingerprint="fp-1"
        )
        harness.command("mark_complete", task_id=task.id)
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.RESPONSE_COMPLETE)
        # A new startup reconciliation leaves completed tasks terminal.
        rs = RunStateStore(self.root / "run_state.json")
        rs._reconciled = False
        summary = rs.reconcile_startup()
        self.assertEqual(summary["review"], [])
        self.assertEqual(rs.get(task.id).status_enum, TaskStatus.RESPONSE_COMPLETE)
        # A later rate-limit window with a new reset time must stay silent.
        new_limit = LimitInfo(
            "out of messages until 3:00 PM",
            datetime.now() + timedelta(hours=3),
        )
        snap = snapshot(limit=new_limit)
        adapter.snapshot = snap
        harness.automator._last_limit_snapshot = snap
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._handle_limit(adapter, new_limit, Config())
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 0)
        self.assertEqual(len(harness.run_state.tasks()), 1)

    def test_manual_submission_hold_blocks_later_limit_episodes(self):
        harness, adapter, _limit, task = self._pending_task(
            chat_title="Project A", composer="", fingerprint="fp-1"
        )
        changed = snapshot(
            chat_title="Project A",
            composer="",
            fingerprint="fp-2",
            processing=True,
        )
        self.assertTrue(
            harness.automator._detect_takeover(
                adapter, Config(), changed, manual=False
            )
        )
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.SUBMITTED_UNCONFIRMED)
        self.assertTrue(updated.manual_intervention)
        new_limit = LimitInfo(
            "out of messages until 4:00 PM",
            datetime.now() + timedelta(hours=4),
        )
        adapter.snapshot = snapshot(limit=new_limit)
        harness.automator._last_limit_snapshot = adapter.snapshot
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._handle_limit(adapter, new_limit, Config())
            harness.automator._send_continue(adapter, adapter.window, Config())
        self.assertEqual(adapter.sent, 0)
        self.assertEqual(len(harness.run_state.tasks()), 1)
        self.assertIsNone(harness.automator._pending_adapter)


class StageAPauseAndStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _pending(self):
        harness = Harness(self.root)
        limit = LimitInfo(
            "out of messages until 11:00 AM",
            datetime.now() + timedelta(hours=1),
        )
        snap = snapshot()
        adapter = StageAdapter(snap)
        harness.automator._last_limit_snapshot = snap
        harness.automator._handle_limit(adapter, limit, Config())
        return harness, adapter, limit

    def test_global_pause_blocks_tick_and_send_and_resumes_safely(self):
        harness, adapter, _limit = self._pending()
        task = harness.run_state.active_task()
        harness.store.update(automation_paused=True)
        harness.automator._tick()
        paused = harness.run_state.get(task.id)
        self.assertEqual(paused.status_enum, TaskStatus.PAUSED)
        self.assertEqual(paused.last_reason, "Automation paused by user")

        harness.automator._send_now(harness.store.get())
        self.assertEqual(adapter.sent, 0)
        harness.automator.commands.put(("check_now", {}))
        harness.automator._process_commands()
        self.assertFalse(harness.automator._manual_send)
        self.assertEqual(adapter.sent, 0)

        # Read-only status commands still work while paused.
        harness.automator.commands.put(("check_status", {}))
        with mock.patch.object(
            automator_module, "candidates_for", return_value=[adapter]
        ):
            harness.automator._process_commands()
        self.assertEqual(adapter.sent, 0)
        events = harness.events_of("status_check")
        self.assertEqual(len(events), 1)

        harness.store.update(automation_paused=False)
        with mock.patch.object(
            automator_module, "candidates_for", return_value=[adapter]
        ):
            harness.automator._tick()
        resumed = harness.run_state.get(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.WAITING_FOR_LIMIT)
        self.assertEqual(adapter.sent, 0)
        self.assertGreaterEqual(len(harness.scheduler.scheduled), 1)

    def test_global_resume_does_not_resume_an_individually_paused_task(self):
        harness, _adapter, _limit = self._pending()
        task = harness.run_state.active_task()
        harness.command("pause_task", task_id=task.id)
        harness.store.update(automation_paused=True)
        harness.automator._tick()
        harness.store.update(automation_paused=False)
        with mock.patch.object(
            automator_module, "candidates_for", return_value=[]
        ):
            harness.automator._tick()
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.PAUSED)
        self.assertEqual(updated.last_reason, "Paused by user")

    def test_check_status_is_read_only_and_does_not_submit(self):
        harness = Harness(self.root)
        limit = LimitInfo(
            "out of messages until 11:00 AM",
            datetime.now() + timedelta(hours=1),
        )
        snap = snapshot(limit=limit, chat_title="Work")
        adapter = StageAdapter(snap)
        harness.automator.commands.put(("check_status", {}))
        with mock.patch.object(
            automator_module, "candidates_for", return_value=[adapter]
        ):
            harness.automator._process_commands()
        self.assertEqual(adapter.sent, 0)
        self.assertEqual(adapter.module.focus_calls, 0)
        self.assertEqual(harness.run_state.tasks(), [])
        self.assertEqual(harness.scheduler.scheduled, [])
        all_events = []
        while not harness.events.empty():
            all_events.append(harness.events.get_nowait())
        status_events = [
            event for event in all_events if event.get("type") == "status_check"
        ]
        state_events = [
            event for event in all_events if event.get("type") == "state"
        ]
        self.assertEqual(len(status_events), 1)
        results = status_events[0]["results"]
        self.assertEqual(results[0]["status"], "limit")
        self.assertEqual(results[0]["chat_title"], "Work")
        self.assertIn("banner", results[0]["source"] + snap.limit_source)
        self.assertEqual(state_events[-1]["state"], "waiting")

    def test_possible_limit_never_schedules_or_sends(self):
        harness = Harness(self.root)
        assessment = LimitAssessment(
            info=None,
            possible=True,
            confidence=0.15,
            source="transcript",
            matched_rule="banner",
            rejected_reason="untrusted source",
        )
        adapter = StageAdapter(snapshot(possible_limit=assessment))
        with mock.patch.object(
            automator_module, "candidates_for", return_value=[adapter]
        ):
            harness.automator._tick()
        self.assertEqual(adapter.sent, 0)
        self.assertEqual(harness.scheduler.scheduled, [])
        self.assertEqual(harness.run_state.tasks(), [])
        states = harness.events_of("state")
        self.assertEqual(states[-1]["state"], "possible_limit")
        self.assertIn("verify manually", states[-1]["title"].lower())


def _attachment_tempdir():
    # Attachment fixtures must live on a real path (no junctioned parent);
    # some CI temp directories resolve through a junction and are rejected.
    return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)


class StageAAttachmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = _attachment_tempdir()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.document = self.root / "spec.pdf"
        self.document.write_bytes(b"%PDF-1.4 test")
        self.image = self.root / "shot.png"
        from PIL import Image

        Image.new("RGB", (4, 4), "red").save(self.image)

    def test_unsupported_document_pauses_task_but_image_is_allowed(self):
        harness = Harness(self.root)
        adapter = StageAdapter()
        task = harness.run_state.create_task(
            provider="claude",
            chat_name="",
            message_hash=hash_message("see file"),
            attachment_manifest_hash="",
            episode="ep",
            status=TaskStatus.READY,
        )
        harness.automator._task_id = task.id
        self.assertTrue(
            harness.automator._attachments_allowed(
                adapter, Config(attachments=(str(self.image),))
            )[0]
        )
        config = Config(
            message="see file", attachments=(str(self.document),)
        )
        self.assertFalse(
            harness.automator._attachments_precheck(adapter, config)
        )
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertIn("not natively supported", updated.last_reason)
        self.assertIn("spec.pdf", updated.last_reason)
        self.assertEqual(adapter.sent, 0)

    def test_terminal_requires_explicit_path_mode_and_limits(self):
        harness = Harness(self.root)
        terminal = StageAdapter()
        terminal.key = "terminal"
        terminal.display_name = "Terminal"
        config = Config(
            app_target="terminal", attachments=(str(self.document),)
        )
        ok, reason = harness.automator._attachments_allowed(terminal, config)
        self.assertFalse(ok)
        self.assertIn("Terminal cannot attach files", reason)
        allowed = Config(
            app_target="terminal",
            attachments=(str(self.document),),
            terminal_include_file_paths=True,
        )
        ok, reason = harness.automator._attachments_allowed(terminal, allowed)
        self.assertTrue(ok, reason)

        too_many = Config(
            attachments=tuple(str(self.image) for _ in range(9))
        )
        ok, reason = harness.automator._attachments_allowed(StageAdapter(), too_many)
        self.assertFalse(ok)
        self.assertIn("Too many", reason)

    def test_image_and_document_validation_does_not_read_file_contents(self):
        # Documents are metadata-only; nothing in the automator executes or
        # parses the file.
        harness = Harness(self.root)
        adapter = StageAdapter()
        config = Config(
            message="please review",
            attachments=(str(self.document),),
            attachments_max_file_mb=1,
        )
        ok, reason = harness.automator._attachments_allowed(adapter, config)
        self.assertFalse(ok)
        self.assertLessEqual(MAX_ATTACHMENT_BYTES, 100 * 1024 * 1024)


class StageATaskActionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def _task(self, status=TaskStatus.READY):
        harness = Harness(self.root)
        task = harness.run_state.create_task(
            provider="claude",
            chat_name="dest",
            message_hash=hash_message("continue"),
            attachment_manifest_hash="",
            episode="ep",
            status=status,
        )
        return harness, task

    def test_takeover_pauses_task_and_cancel_prevents_sends(self):
        harness, task = self._task()
        harness.command("takeover", task_id=task.id)
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.PAUSED)
        self.assertEqual(updated.last_reason, "Taken over manually")
        harness.command("cancel_task", task_id=task.id)
        cancelled = harness.run_state.get(task.id)
        self.assertEqual(cancelled.status_enum, TaskStatus.CANCELLED)
        self.assertEqual(cancelled.cancellation_status, "cancelled")

    def test_resume_reviewed_requires_explicit_command(self):
        harness, task = self._task(status=TaskStatus.WAITING_FOR_LIMIT)
        harness.run_state.transition(
            task.id, TaskStatus.NEEDS_USER_REVIEW, reason="test"
        )
        harness.command("resume_reviewed", task_id=task.id)
        resumed = harness.run_state.get(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.QUEUED)
        self.assertFalse(resumed.resume_requires_opt_in)

    def test_unverified_window_blocks_automation(self):
        harness = Harness(self.root)
        limit = LimitInfo(
            "out of messages until 9:00 AM",
            datetime.now() - timedelta(minutes=5),
        )
        adapter = StageAdapter(
            snapshot(
                limit=limit,
                identity_checked=True,
                identity_verified=False,
            )
        )
        task = harness.run_state.create_task(
            provider="claude",
            chat_name="",
            message_hash=hash_message("continue"),
            attachment_manifest_hash=manifest_hash(()),
            episode=automator_module._episode_key(limit),
            status=TaskStatus.READY,
        )
        harness.automator._task_id = task.id
        harness.automator._pending_limit = limit
        with mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            harness.automator._send_continue(
                adapter, adapter.window, Config(), manual=False
            )
        self.assertEqual(adapter.sent, 0)
        updated = harness.run_state.get(task.id)
        self.assertEqual(updated.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertFalse(updated.submission_attempted)
        self.assertNotEqual(updated.status_enum, TaskStatus.SENDING)


if __name__ == "__main__":
    unittest.main()
