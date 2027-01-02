"""Stage B queue scheduler integration tests with deterministic fixtures."""

from __future__ import annotations

import queue
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from autoclaude_continue import automator as automator_module
from autoclaude_continue.automator import Automator
from autoclaude_continue.claude_uia import SendResult, UiSnapshot
from autoclaude_continue.config import Config, ConfigStore
from autoclaude_continue.queue import (
    JobStatus,
    QueueStore,
    iso_or_none,
)
from autoclaude_continue.rate_limit import LimitInfo
from autoclaude_continue.run_state import RunStateStore, TaskStatus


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


def make_snapshot(
    *,
    limit: LimitInfo | None = None,
    chat_title: str = "Chat",
    chat_id: str = "",
    composer: str = "",
    fingerprint: str = "",
    processing: bool = False,
    tree_ready: bool = True,
    identity_verified: bool = True,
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
        composer_text=composer,
        conversation_fingerprint=fingerprint,
        chat_id=chat_id,
        identity_checked=True,
        identity_verified=identity_verified,
        identity_reason="" if identity_verified else "unverified process identity",
    )


class FixtureAdapter:
    def __init__(self, key: str, display_name: str, snap: UiSnapshot | None = None) -> None:
        self.key = key
        self.display_name = display_name
        self.module = FakeModule()
        self.window = object()
        self.snapshot = snap or make_snapshot()
        self.result = SendResult(True, "sent")
        self.raise_on_send: Exception | None = None
        self.sent = 0
        self.send_calls: list[dict] = []
        self.selections: list[str] = []
        self.scans = 0

    def find_window(self, config=None):
        return self.window

    def find_candidate(self, config=None):
        return None

    def has_tree(self, window) -> bool:
        return True

    def dismiss_modal(self, window, timeout=1.5) -> bool:
        return True

    def scan_window(self, window) -> UiSnapshot:
        self.scans += 1
        return self.snapshot

    def select_chat(self, window, name):
        self.selections.append(name)
        # Selecting a chat changes the visible window; reflect that so the
        # scheduler's post-selection verification can see the new chat.
        self.snapshot.chat_title = name
        return True, f"Selected {name}"

    def list_sidebar_chats(self, window):
        return []

    def send_message(
        self, window, message, attachments=(), preserve_draft=True, config=None
    ):
        self.sent += 1
        self.send_calls.append(
            {
                "message": message,
                "attachments": tuple(attachments),
                "config_chat": getattr(config, "chat_name", "") if config else "",
            }
        )
        if self.raise_on_send is not None:
            raise self.raise_on_send
        return self.result


class QueueHarness:
    def __init__(self, root: Path, config: Config | None = None) -> None:
        self.root = root
        self.store = ConfigStore(root / "config.json")
        if config is not None:
            self.store.update(**{k: v for k, v in config.__dict__.items()})
        self.run_state = RunStateStore(root / "run_state.json")
        self.queue = QueueStore(root / "queue.json")
        self.events: queue.Queue = queue.Queue()
        self.automator = Automator(
            self.store,
            self.events,
            run_state=self.run_state,
            queue_store=self.queue,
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

    def make_due(self, job_id: str) -> None:
        past = iso_or_none(datetime.now() - timedelta(seconds=2))
        self.queue.patch_job(job_id, next_eligible_at=past)
        deadlines = getattr(self.automator, "_queue_mono_deadlines", None)
        if isinstance(deadlines, dict):
            deadlines.pop(job_id, None)

    def tick(self, adapters: dict[str, FixtureAdapter]) -> None:
        with mock.patch.object(
            automator_module, "adapter_for", side_effect=lambda key: adapters[key]
        ), mock.patch.object(
            automator_module, "focus_is_safe", return_value=(True, "")
        ):
            self.automator._tick()


def _attachment_tempdir():
    # Attachment fixtures must live on a real path (no junctioned parent);
    # some CI temp directories resolve through a junction and are rejected.
    return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)


class StageBQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = _attachment_tempdir()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image_a = self.root / "a.png"
        self.image_b = self.root / "b.png"
        self.image_a.write_bytes(b"\x89PNG\r\n\x1a\n" + b"A" * 24)
        self.image_b.write_bytes(b"\x89PNG\r\n\x1a\n" + b"B" * 24)

    def _adapters(self, claude_snap=None, chatgpt_snap=None):
        claude = FixtureAdapter("claude", "Claude", claude_snap)
        chatgpt = FixtureAdapter("chatgpt", "ChatGPT", chatgpt_snap)
        return {"claude": claude, "chatgpt": chatgpt, "terminal": claude}, claude, chatgpt

    def test_two_jobs_send_distinct_prompts_chats_and_attachments(self):
        harness = QueueHarness(
            self.root, Config(queue_auto_advance=True, queue_order="sequential")
        )
        a = harness.queue.add_job(
            name="Alpha",
            provider="claude",
            chat_name="Chat A",
            prompt="prompt alpha",
            attachments=(str(self.image_a),),
            completion_policy="after_submit",
            enabled=True,
        )
        b = harness.queue.add_job(
            name="Beta",
            provider="chatgpt",
            chat_name="Chat B",
            prompt="prompt beta",
            attachments=(str(self.image_b),),
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, chatgpt = self._adapters(
            make_snapshot(chat_title="Other chat"),
            make_snapshot(chat_title="Other chat"),
        )
        harness.tick(adapters)
        # Sequential default: only Alpha is sent on the first tick.
        self.assertEqual(claude.sent, 1)
        self.assertEqual(chatgpt.sent, 0)
        self.assertEqual(claude.send_calls[0]["message"], "prompt alpha")
        self.assertEqual(claude.send_calls[0]["attachments"], (str(self.image_a),))
        self.assertEqual(claude.selections, ["Chat A"])
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.COMPLETED)
        # The job prompt must never replace the global draft or become a preset.
        self.assertEqual(harness.store.get().message, "continue")
        self.assertNotIn("prompt alpha", harness.store.get().saved_messages)

        harness.tick(adapters)
        self.assertEqual(chatgpt.sent, 1)
        self.assertEqual(chatgpt.send_calls[0]["message"], "prompt beta")
        self.assertEqual(chatgpt.send_calls[0]["attachments"], (str(self.image_b),))
        self.assertEqual(chatgpt.selections, ["Chat B"])
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)
        self.assertEqual(len(harness.run_state.tasks()), 2)

    def test_rate_limited_a_does_not_starve_eligible_b_when_enabled(self):
        harness = QueueHarness(
            self.root, Config(queue_auto_advance=True, queue_order="eligible_first")
        )
        future = datetime.now() + timedelta(minutes=30)
        limit = LimitInfo("out of messages until later", future, source="banner")
        a = harness.queue.add_job(
            name="A", provider="claude", chat_name="Chat A", prompt="a", enabled=True
        )
        b = harness.queue.add_job(
            name="B",
            provider="chatgpt",
            chat_name="Chat B",
            prompt="b",
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, chatgpt = self._adapters(
            make_snapshot(limit=limit, chat_title="Chat A"),
            make_snapshot(chat_title="Chat B"),
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(chatgpt.sent, 1)
        saved_a = harness.queue.get(a.id)
        self.assertEqual(saved_a.status_enum, JobStatus.WAITING_LIMIT)
        self.assertIsNotNone(saved_a.limit_reset_at)
        self.assertEqual(saved_a.limit_source, "banner")
        self.assertTrue(saved_a.next_eligible_at)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)
        # A is retained, not lost, and does not advance B twice.
        harness.tick(adapters)
        self.assertEqual(chatgpt.sent, 1)

    def test_sequential_policy_keeps_b_waiting_while_a_is_limited(self):
        harness = QueueHarness(
            self.root, Config(queue_auto_advance=True, queue_order="sequential")
        )
        future = datetime.now() + timedelta(minutes=30)
        limit = LimitInfo("out of messages until later", future, source="banner")
        a = harness.queue.add_job(
            name="A", provider="claude", chat_name="Chat A", prompt="a", enabled=True
        )
        b = harness.queue.add_job(
            name="B",
            provider="chatgpt",
            chat_name="Chat B",
            prompt="b",
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, chatgpt = self._adapters(
            make_snapshot(limit=limit, chat_title="Chat A"),
            make_snapshot(chat_title="Chat B"),
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(chatgpt.sent, 0)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.WAITING_LIMIT)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.QUEUED)

    def test_same_provider_jobs_never_overlap_or_send_concurrently(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        a = harness.queue.add_job(
            name="A",
            provider="claude",
            chat_name="Chat A",
            prompt="first",
            completion_policy="after_response",
            enabled=True,
        )
        b = harness.queue.add_job(
            name="B",
            provider="claude",
            chat_name="Chat B",
            prompt="second",
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, _chatgpt = self._adapters(
            make_snapshot(chat_title="Chat A", processing=False, fingerprint="fp-1")
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.WAITING_RESPONSE)
        # While A's response is streaming on Claude, B must wait even if B's
        # own chat would be idle.
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=True, fingerprint="fp-1"
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.QUEUED)
        # Response finishes with new transcript fingerprint; two clear checks.
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=False, fingerprint="fp-2"
        )
        harness.tick(adapters)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.WAITING_RESPONSE)
        harness.tick(adapters)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.COMPLETED)
        # Now B can send sequentially on the same window.
        claude.snapshot = make_snapshot(chat_title="Chat B", processing=False)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 2)
        self.assertEqual(claude.send_calls[1]["message"], "second")
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)

    def test_window_lease_held_elsewhere_skips_send(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        harness.queue.add_job(name="A", provider="claude", prompt="a", enabled=True)
        adapters, claude, _ = self._adapters()
        leases = getattr(harness.automator, "_queue_leases", None)
        self.assertIsNotNone(leases)
        self.assertTrue(leases.acquire("claude", "other-job"))
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(claude.module.focus_calls, 0)
        leases.release("claude", "other-job")
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)

    def test_restart_preserves_queue_and_never_repeats_sent_prompt(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        sent = harness.queue.add_job(
            name="Sent",
            provider="claude",
            prompt="already sent",
            completion_policy="after_response",
            enabled=True,
        )
        queued = harness.queue.add_job(
            name="Queued",
            provider="chatgpt",
            prompt="not yet",
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, chatgpt = self._adapters(
            make_snapshot(processing=False, fingerprint="fp-1")
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(sent.id).status_enum, JobStatus.WAITING_RESPONSE)

        # Fresh process/stores over the same files.
        restarted = QueueHarness(self.root, Config(queue_auto_advance=True))
        saved_sent = restarted.queue.get(sent.id)
        self.assertEqual(saved_sent.status_enum, JobStatus.NEEDS_REVIEW)
        self.assertTrue(saved_sent.submission_attempted)
        self.assertEqual(restarted.queue.get(queued.id).status_enum, JobStatus.QUEUED)
        adapters2, claude2, chatgpt2 = self._adapters(
            make_snapshot(processing=True, fingerprint="fp-1")
        )
        restarted.tick(adapters2)
        self.assertEqual(claude2.sent, 0)
        # The queued job is still preserved in the queue.
        self.assertEqual(restarted.queue.get(queued.id).status_enum, JobStatus.QUEUED)

        # Resuming the reviewed submitted job only monitors; nothing is resent.
        restarted.queue.resume_job(sent.id)
        self.assertEqual(
            restarted.queue.get(sent.id).status_enum, JobStatus.WAITING_RESPONSE
        )
        restarted.tick(adapters2)
        self.assertEqual(claude2.sent, 0)

    def test_completed_and_cancelled_jobs_never_advance_or_resume(self):
        harness = QueueHarness(
            self.root, Config(queue_auto_advance=True, queue_order="sequential")
        )
        a = harness.queue.add_job(name="A", provider="claude", prompt="a", enabled=True)
        b = harness.queue.add_job(name="B", provider="claude", prompt="b", enabled=True)
        c = harness.queue.add_job(name="C", provider="claude", prompt="c", enabled=True)
        harness.queue.cancel_job(a.id)
        harness.queue.complete_job(b.id)
        adapters, claude, _ = self._adapters()
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(claude.send_calls[0]["message"], "c")
        self.assertEqual(harness.queue.get(c.id).status_enum, JobStatus.COMPLETED)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.CANCELLED)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)
        from autoclaude_continue.queue import QueueError

        with self.assertRaises(QueueError):
            harness.queue.resume_job(a.id)
        with self.assertRaises(QueueError):
            harness.queue.resume_job(b.id)

    def test_auto_advance_off_holds_next_job_until_enabled(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=False))
        a = harness.queue.add_job(
            name="A",
            provider="claude",
            prompt="a",
            completion_policy="after_submit",
            enabled=True,
        )
        b = harness.queue.add_job(
            name="B",
            provider="claude",
            prompt="b",
            completion_policy="after_submit",
            enabled=True,
        )
        adapters, claude, _ = self._adapters()
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.COMPLETED)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.QUEUED)
        self.assertTrue(harness.queue.awaiting_advance())
        # Still held after another tick.
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        # Explicit enable of queue auto-advance releases the hold and verifies
        # B's target before sending.
        harness.store.update(queue_auto_advance=True)
        claude.snapshot = make_snapshot(chat_title="Chat B")
        harness.tick(adapters)
        self.assertEqual(claude.sent, 2)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)

    def test_dry_run_never_focuses_or_sends_and_hides_prompt_body(self):
        harness = QueueHarness(self.root, Config(dry_run=True))
        secret = "very secret prompt body 123"
        job = harness.queue.add_job(
            name="Preview", provider="claude", chat_name="Chat A", prompt=secret, enabled=True
        )
        adapters, claude, _ = self._adapters()
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(claude.module.focus_calls, 0)
        self.assertEqual(claude.selections, [])
        self.assertEqual(harness.queue.get(job.id).status_enum, JobStatus.QUEUED)
        collected: list[dict] = []
        while not harness.events.empty():
            collected.append(harness.events.get_nowait())
        plans = [event for event in collected if event.get("type") == "queue_plan"]
        self.assertTrue(plans)
        self.assertEqual(plans[-1]["plan"]["action"], "send")
        self.assertNotIn(secret, str(plans[-1]["plan"]))
        queue_events = [event for event in collected if event.get("type") == "queue"]
        self.assertTrue(queue_events)
        self.assertNotIn(f'"{secret}"', str(queue_events[-1]))
        states = [event for event in collected if event.get("type") == "state"]
        self.assertTrue(states)
        self.assertEqual(states[-1]["state"], "dry_run")
        self.assertIn("Preview only", states[-1]["detail"])

    def test_dry_run_blocks_manual_send_request(self):
        harness = QueueHarness(self.root, Config(dry_run=True))
        adapters, claude, _ = self._adapters()
        harness.automator._manual_send = True
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(claude.module.focus_calls, 0)
        self.assertEqual(claude.selections, [])
        collected: list[dict] = []
        while not harness.events.empty():
            collected.append(harness.events.get_nowait())
        states = [event for event in collected if event.get("type") == "state"]
        self.assertTrue(states)
        self.assertEqual(states[-1]["state"], "dry_run")
        self.assertIn("Preview only", states[-1]["detail"])

    def test_bounded_retries_with_circuit_breaker(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        job = harness.queue.add_job(
            name="Retry",
            provider="claude",
            prompt="retry me",
            max_retries=1,
            enabled=True,
        )
        adapters, claude, _ = self._adapters()
        claude.result = SendResult(False, "Send button unavailable")
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        first = harness.queue.get(job.id)
        self.assertEqual(first.status_enum, JobStatus.QUEUED)
        self.assertEqual(first.retry_count, 1)
        self.assertIsNotNone(first.next_eligible_at)
        self.assertGreaterEqual(first.retry_count, 1)
        # Retry still failing exhausts the job's configured retry budget.
        harness.make_due(job.id)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 2)
        exhausted = harness.queue.get(job.id)
        self.assertEqual(exhausted.status_enum, JobStatus.FAILED)
        # Failure history never leaks the prompt body.
        history_text = " ".join(entry["reason"] for entry in exhausted.history)
        self.assertNotIn("retry me", history_text)

    def test_circuit_breaker_blocks_provider_after_repeated_failures(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        job = harness.queue.add_job(
            name="Circuit", provider="claude", prompt="x", max_retries=5, enabled=True
        )
        adapters, claude, _ = self._adapters()
        claude.result = SendResult(False, "UIA failure")
        now = datetime.now()
        harness.queue.circuit_record_failure("claude", now)
        harness.queue.circuit_record_failure("claude", now)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        opened, until = harness.queue.circuit_allow("claude", now)
        self.assertFalse(opened)
        self.assertIsNotNone(until)
        saved = harness.queue.get(job.id)
        self.assertEqual(saved.status_enum, JobStatus.QUEUED)
        self.assertIsNotNone(saved.next_eligible_at)
        # While the circuit is open, no send is attempted even if made due.
        harness.make_due(job.id)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)

    def test_continuation_policy_and_response_completion(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        job = harness.queue.add_job(
            name="Loop",
            provider="claude",
            chat_name="Chat A",
            prompt="first prompt",
            continuation_prompt="second prompt",
            auto_continuation=True,
            max_continuations=1,
            completion_policy="after_response",
            enabled=True,
        )
        adapters, claude, _ = self._adapters(
            make_snapshot(chat_title="Chat A", processing=False, fingerprint="fp-0")
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(claude.send_calls[0]["message"], "first prompt")
        self.assertEqual(
            harness.queue.get(job.id).status_enum, JobStatus.WAITING_RESPONSE
        )
        # Response begins, then completes after two clear observations.
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=True, fingerprint="fp-1"
        )
        harness.tick(adapters)
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=False, fingerprint="fp-1"
        )
        harness.tick(adapters)
        harness.tick(adapters)
        continuation = harness.queue.get(job.id)
        self.assertEqual(continuation.status_enum, JobStatus.QUEUED)
        self.assertEqual(continuation.submissions, 1)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 2)
        self.assertEqual(claude.send_calls[1]["message"], "second prompt")
        self.assertEqual(claude.send_calls[1]["attachments"], ())
        # Second response completes; continuation budget is exhausted.
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=True, fingerprint="fp-2"
        )
        harness.tick(adapters)
        claude.snapshot = make_snapshot(
            chat_title="Chat A", processing=False, fingerprint="fp-2"
        )
        harness.tick(adapters)
        harness.tick(adapters)
        done = harness.queue.get(job.id)
        self.assertEqual(done.status_enum, JobStatus.COMPLETED)
        self.assertEqual(done.submissions, 2)
        self.assertEqual(done.continuations_sent, 1)

    def test_takeover_of_a_does_not_corrupt_or_duplicate_b(self):
        harness = QueueHarness(
            self.root, Config(queue_auto_advance=True, queue_order="eligible_first")
        )
        a = harness.queue.add_job(
            name="A", provider="claude", prompt="a", completion_policy="after_response", enabled=True
        )
        b = harness.queue.add_job(
            name="B", provider="chatgpt", prompt="b", completion_policy="after_submit", enabled=True
        )
        adapters, claude, chatgpt = self._adapters(
            make_snapshot(processing=False, fingerprint="fp-1")
        )
        harness.tick(adapters)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.WAITING_RESPONSE)
        # Takeover only A through the mapped task action.
        task_a = harness.queue.get(a.id).current_task_id
        self.assertTrue(task_a)
        harness.automator._pause_task_command(task_a, reason="Taken over manually")
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.PAUSED)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.QUEUED)
        # B can still be sent and A is not sent again.
        harness.tick(adapters)
        self.assertEqual(chatgpt.sent, 1)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.COMPLETED)
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.PAUSED)

    def test_wake_timer_only_for_eligible_jobs_and_post_reset_recheck(self):
        harness = QueueHarness(self.root, Config(post_reset_recheck_seconds=15))
        future = datetime.now() + timedelta(hours=1)
        limit = LimitInfo("out of messages until later", future, source="banner")
        a = harness.queue.add_job(
            name="A", provider="claude", prompt="a", enabled=True
        )
        b = harness.queue.add_job(name="B", provider="claude", prompt="b", enabled=True)
        c = harness.queue.add_job(name="C", provider="claude", prompt="c", enabled=True)
        harness.queue.pause_job(c.id)
        harness.queue.cancel_job(b.id)
        adapters, claude, _ = self._adapters(make_snapshot(limit=limit))
        harness.tick(adapters)
        saved = harness.queue.get(a.id)
        self.assertEqual(saved.status_enum, JobStatus.WAITING_LIMIT)
        reset = datetime.fromisoformat(saved.limit_reset_at)
        next_eligible = datetime.fromisoformat(saved.next_eligible_at)
        self.assertGreaterEqual(
            (next_eligible - reset).total_seconds(), 15 - 1
        )
        self.assertTrue(harness.scheduler.scheduled)
        scheduled = harness.scheduler.scheduled[-1]
        self.assertGreaterEqual(scheduled, reset)
        self.assertLessEqual(scheduled, next_eligible - timedelta(seconds=5))
        # Paused and cancelled jobs never schedule wake timers; cancelling the
        # last active job stops wake scheduling.
        harness.queue.cancel_job(a.id)
        before = len(harness.scheduler.scheduled)
        harness.tick(adapters)
        self.assertEqual(len(harness.scheduler.scheduled), before)

    def test_global_kill_switch_pauses_queue_and_blocks_all_sends(self):
        harness = QueueHarness(self.root, Config(queue_auto_advance=True))
        a = harness.queue.add_job(
            name="A", provider="claude", prompt="a", completion_policy="after_submit", enabled=True
        )
        b = harness.queue.add_job(
            name="B", provider="chatgpt", prompt="b", completion_policy="after_submit", enabled=True
        )
        adapters, claude, chatgpt = self._adapters()
        harness.store.update(automation_paused=True)
        harness.tick(adapters)
        self.assertEqual(claude.sent, 0)
        self.assertEqual(chatgpt.sent, 0)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.PAUSED)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.PAUSED)
        # Clearing the kill switch restores only jobs the kill switch paused.
        harness.store.update(automation_paused=False)
        harness.tick(adapters)
        # Sequential: only A sends first; B is restored queued and waits.
        self.assertEqual(claude.sent, 1)
        self.assertEqual(harness.queue.get(a.id).status_enum, JobStatus.COMPLETED)
        self.assertEqual(harness.queue.get(b.id).status_enum, JobStatus.QUEUED)
        self.assertTrue(harness.queue.awaiting_advance())


if __name__ == "__main__":
    unittest.main()
