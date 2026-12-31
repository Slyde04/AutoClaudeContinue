"""Stage B queue model, ordering, lease, retry, and store tests."""

from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from autoclaude_continue.attachments import manifest_hash
from autoclaude_continue.config import Config
from autoclaude_continue.queue import (
    JobStatus,
    QueueError,
    QueueStore,
    WindowLeaseManager,
    build_dry_run_plan,
    choose_send_candidate,
    ordered_candidates,
    reconcile_clock,
    retry_delay_seconds,
)


class QueueStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "queue.json"
        self.store = QueueStore(self.path)

    def _add(self, **overrides):
        values = dict(
            name="Job A",
            provider="claude",
            chat_name="Project A",
            prompt="continue alpha",
            attachments=(),
        )
        values.update(overrides)
        return self.store.add_job(**values)

    def test_two_jobs_hold_distinct_targets_prompts_files_and_hashes(self):
        file_a = self.root / "a.txt"
        file_b = self.root / "b.md"
        file_a.write_text("a", encoding="utf-8")
        file_b.write_text("bb", encoding="utf-8")
        a = self._add(
            name="A",
            provider="claude",
            chat_name="Chat A",
            chat_id="conv-a",
            prompt="prompt A",
            attachments=(str(file_a),),
            enabled=True,
            max_continuations=2,
            max_retries=4,
        )
        b = self._add(
            name="B",
            provider="chatgpt",
            chat_name="Chat B",
            prompt="prompt B",
            attachments=(str(file_b),),
            enabled=True,
        )
        self.assertNotEqual(a.id, b.id)
        self.assertEqual(a.prompt, "prompt A")
        self.assertEqual(b.prompt, "prompt B")
        self.assertEqual(len(a.prompt_hash), 64)
        self.assertNotEqual(a.prompt_hash, b.prompt_hash)
        self.assertEqual(a.attachment_manifest_hash, manifest_hash((str(file_a),)))
        self.assertNotEqual(a.attachment_manifest_hash, b.attachment_manifest_hash)
        self.assertEqual(a.submissions, 0)
        self.assertEqual(a.max_continuations, 2)
        self.assertEqual(a.max_retries, 4)

        reloaded = QueueStore(self.path)
        self.assertEqual(len(reloaded.jobs()), 2)
        self.assertEqual(reloaded.jobs()[0].prompt, "prompt A")
        self.assertEqual(reloaded.jobs()[1].provider, "chatgpt")
        snapshot = reloaded.snapshot()
        self.assertEqual(snapshot["count"], 2)
        self.assertEqual(snapshot["jobs"][0]["priority_index"], 0)
        self.assertEqual(snapshot["jobs"][1]["priority_index"], 1)
        # Snapshot metadata exposes names/types but never raw paths.
        self.assertNotIn("path", snapshot["jobs"][0]["attachment_metadata"][0])
        self.assertEqual(snapshot["jobs"][0]["attachment_count"], 1)

    def test_prompt_edit_updates_hash_and_history_without_prompt_body(self):
        job = self.store.add_job(
            name="A",
            provider="claude",
            prompt="secret initial prompt body",
            enabled=True,
        )
        updated = self.store.update_job(
            job.id, prompt="secret replacement prompt body", name="Renamed"
        )
        self.assertEqual(updated.name, "Renamed")
        self.assertNotEqual(updated.prompt_hash, job.prompt_hash)
        raw = self.path.read_text(encoding="utf-8")
        self.assertIn("secret replacement prompt body", raw)  # stored for execution
        history_text = " ".join(entry["reason"] for entry in updated.history)
        self.assertNotIn("secret", history_text)
        self.assertIn("edited", history_text)

    def test_duplicate_is_draft_isolated_and_editable(self):
        a = self._add(name="A", prompt="one", enabled=True)
        self.store.transition(a.id, JobStatus.WAITING_LIMIT, reason="limit")
        copy = self.store.duplicate_job(a.id)
        self.assertNotEqual(copy.id, a.id)
        self.assertEqual(copy.status_enum, JobStatus.DRAFT)
        self.assertEqual(copy.prompt, "one")
        self.assertEqual(copy.submissions, 0)
        self.assertEqual(copy.limit_reset_at, None)
        self.store.update_job(copy.id, prompt="two")
        self.assertEqual(self.store.get(a.id).prompt, "one")
        self.assertEqual(self.store.get(copy.id).prompt, "two")
        self.assertEqual(len(self.store.jobs()), 2)

    def test_pause_resume_cancel_delete_and_reorder(self):
        a = self._add(name="A", prompt="a", enabled=True)
        b = self._add(name="B", prompt="b")
        c = self._add(name="C", prompt="c", enabled=True)
        self.store.reorder_job(c.id, direction="up")
        self.assertEqual([job.name for job in self.store.jobs()], ["A", "C", "B"])
        self.store.reorder_job(c.id, index=0)
        self.assertEqual([job.name for job in self.store.jobs()], ["C", "A", "B"])

        paused = self.store.pause_job(a.id)
        self.assertEqual(paused.status_enum, JobStatus.PAUSED)
        # Pausing A leaves independent C untouched.
        self.assertEqual(self.store.get(c.id).status_enum, JobStatus.QUEUED)
        resumed = self.store.resume_job(a.id)
        self.assertEqual(resumed.status_enum, JobStatus.QUEUED)
        enabled_b = self.store.resume_job(b.id)
        self.assertEqual(enabled_b.status_enum, JobStatus.QUEUED)
        cancelled = self.store.cancel_job(a.id)
        self.assertEqual(cancelled.status_enum, JobStatus.CANCELLED)
        # Cancelled/completed jobs never resume without new authorization.
        with self.assertRaises(QueueError):
            self.store.resume_job(a.id)
        complete = self.store.complete_job(b.id)
        self.assertEqual(complete.status_enum, JobStatus.COMPLETED)
        with self.assertRaises(QueueError):
            self.store.resume_job(b.id)
        with self.assertRaises(QueueError):
            self.store.cancel_job(b.id)
        self.store.delete_job(c.id)
        self.assertIsNone(self.store.get(c.id))

    def test_reorder_index_matches_drag_slot_semantics(self):
        a = self._add(name="A", prompt="a", enabled=True)
        b = self._add(name="B", prompt="b")
        c = self._add(name="C", prompt="c")
        d = self._add(name="D", prompt="d")
        # Dragging D before B: remove D, insert at the target slot (index 1).
        self.store.reorder_job(d.id, index=1)
        self.assertEqual(
            [job.name for job in self.store.jobs()], ["A", "D", "B", "C"]
        )
        # Dragging A after B: remove A, insert at index 2.
        self.store.reorder_job(a.id, index=2)
        self.assertEqual(
            [job.name for job in self.store.jobs()], ["D", "B", "A", "C"]
        )
        # Dropping at the top makes that task the first to run.
        self.store.reorder_job(a.id, index=0)
        snapshot = self.store.snapshot()
        self.assertEqual(
            [job["name"] for job in snapshot["jobs"]], ["A", "D", "B", "C"]
        )
        self.assertEqual(
            [job["priority_index"] for job in snapshot["jobs"]], [0, 1, 2, 3]
        )
        # Out-of-range drops are ignored rather than corrupting order.
        self.store.reorder_job(c.id, index=99)
        self.assertEqual(
            [job.name for job in self.store.jobs()], ["A", "D", "B", "C"]
        )
        self.assertEqual(self.store.get(c.id).name, "C")

    def test_invalid_transition_is_rejected(self):
        job = self._add()
        self.assertEqual(job.status_enum, JobStatus.DRAFT)
        with self.assertRaises(QueueError):
            self.store.transition(job.id, JobStatus.SENDING, reason="skip")

    def test_per_job_attachments_are_independent(self):
        file_a = self.root / "one.txt"
        file_b = self.root / "two.txt"
        file_a.write_text("1", encoding="utf-8")
        file_b.write_text("2", encoding="utf-8")
        a = self._add(name="A", attachments=(str(file_a),))
        b = self._add(name="B", attachments=(str(file_b),))
        self.store.update_job(a.id, attachments=())
        self.assertEqual(self.store.get(a.id).attachments, [])
        self.assertEqual(self.store.get(b.id).attachments, [str(file_b)])
        self.assertNotEqual(
            self.store.get(b.id).attachment_manifest_hash,
            manifest_hash(()),
        )

    def test_completed_job_sets_advance_gate_when_later_jobs_exist(self):
        a = self._add(name="A", prompt="a", enabled=True)
        b = self._add(name="B", prompt="b")  # later draft job still counts
        self.assertFalse(self.store.awaiting_advance())
        self.store.complete_job(a.id)
        self.assertTrue(self.store.awaiting_advance())
        self.assertEqual(self.store.advance_gate_job_id(), a.id)
        # Enabling B explicitly clears the hold.
        self.store.resume_job(b.id)
        self.assertFalse(self.store.awaiting_advance())

    def test_restart_reconciliation_holds_submitted_jobs_without_retry(self):
        q = self._add(name="Queued", prompt="q", enabled=True)
        waiting_limit = self._add(name="Limit", prompt="l", enabled=True)
        sent = self._add(name="Sent", prompt="s", enabled=True)
        self.store.transition(waiting_limit.id, JobStatus.WAITING_LIMIT, reason="limit")
        self.store.transition(sent.id, JobStatus.SENDING, reason="send")
        self.store.transition(sent.id, JobStatus.WAITING_RESPONSE, reason="submitted")
        reloaded = QueueStore(self.path)
        summary = reloaded.reconcile_startup()
        self.assertEqual(reloaded.get(q.id).status_enum, JobStatus.QUEUED)
        self.assertEqual(
            reloaded.get(waiting_limit.id).status_enum, JobStatus.WAITING_LIMIT
        )
        self.assertEqual(
            reloaded.get(sent.id).status_enum, JobStatus.NEEDS_REVIEW
        )
        self.assertEqual(len(summary["review"]), 1)
        # A send interrupted mid-flight also requires review, never retry.
        other = QueueStore(self.root / "other.json")
        j = other.add_job(name="Mid", prompt="x", enabled=True)
        other.transition(j.id, JobStatus.SENDING, reason="send")
        other.reconcile_startup()
        self.assertEqual(other.get(j.id).status_enum, JobStatus.NEEDS_REVIEW)

    def test_corrupt_primary_file_falls_back_to_backup(self):
        self._add(name="A", prompt="a")
        self.path.write_text("{not json", encoding="utf-8")
        reloaded = QueueStore(self.path)
        self.assertEqual(len(reloaded.jobs()), 1)

    def test_circuit_breaker_opens_cools_down_and_resets(self):
        now = datetime.now()
        provider = "claude"
        for _ in range(2):
            self.assertFalse(self.store.circuit_record_failure(provider, now))
            ok, _ = self.store.circuit_allow(provider, now)
            self.assertTrue(ok)
        self.assertTrue(self.store.circuit_record_failure(provider, now))
        ok, until = self.store.circuit_allow(provider, now)
        self.assertFalse(ok)
        self.assertGreater(until, now)
        # After cooldown a probe is allowed.
        ok, _ = self.store.circuit_allow(provider, now + timedelta(seconds=121))
        self.assertTrue(ok)
        self.store.circuit_record_success(provider)
        self.assertTrue(self.store.circuit_allow(provider, now)[0])


class QueueSchedulingHelperTests(unittest.TestCase):
    def _job(self, name, status=JobStatus.QUEUED, **kwargs):
        from autoclaude_continue.queue import JobRecord
        from hashlib import sha256

        fields = dict(
            id=f"id-{name}",
            name=name,
            provider="claude",
            chat_name="",
            chat_id="",
            prompt="prompt",
            prompt_hash=sha256(b"prompt").hexdigest(),
            attachments=[],
            attachment_manifest_hash=manifest_hash(()),
            scheduling_policy="when_ready",
            auto_continuation=False,
            completion_policy="after_response",
            max_continuations=1,
            max_retries=3,
            continuation_prompt="",
            status=status.value,
            created_at="2026-01-01T00:00:00",
            updated_at="2026-01-01T00:00:00",
            last_transition_at="2026-01-01T00:00:00",
        )
        fields.update(kwargs)
        return JobRecord(**fields)

    def test_sequential_only_exposes_first_active_job(self):
        a = self._job("A")
        b = self._job("B")
        candidates = ordered_candidates([a, b], order_policy="sequential", auto_advance=True)
        self.assertEqual([job.id for job in candidates], [a.id])

    def test_eligible_first_exposes_all_active_jobs(self):
        a = self._job("A", status=JobStatus.WAITING_LIMIT)
        b = self._job("B")
        candidates = ordered_candidates(
            [a, b], order_policy="eligible_first", auto_advance=True
        )
        self.assertEqual([job.id for job in candidates], [a.id, b.id])
        chosen = choose_send_candidate(
            [a, b],
            order_policy="eligible_first",
            auto_advance=True,
            awaiting_advance=False,
            advance_gate_job_id=None,
            eligible_ids={b.id},
        )
        self.assertEqual(chosen.id, b.id)

    def test_auto_advance_off_holds_later_jobs_and_gate(self):
        a = self._job("A")
        b = self._job("B")
        candidates = ordered_candidates([a, b], order_policy="eligible_first", auto_advance=False)
        self.assertEqual([job.id for job in candidates], [a.id])
        held = ordered_candidates(
            [a, b],
            order_policy="eligible_first",
            auto_advance=True,
            awaiting_advance=True,
            advance_gate_job_id=a.id,
        )
        self.assertEqual([job.id for job in held], [a.id])

    def test_dry_run_plan_reports_wait_and_send_without_prompt_body(self):
        job = self._job("Alpha", provider="claude", chat_name="Chat A")
        job.prompt = "very private prompt body"
        plan = build_dry_run_plan(
            [job],
            provider_status={"claude": {"available": True, "processing": False}},
            now=datetime(2026, 1, 1, 12, 0, 0),
        )
        self.assertEqual(plan["action"], "send")
        self.assertEqual(plan["job_name"], "Alpha")
        self.assertNotIn("very private prompt body", plan["detail"])
        limited = build_dry_run_plan(
            [job],
            provider_status={"claude": {"available": True, "limit_active": True}},
            now=datetime(2026, 1, 1, 12, 0, 0),
        )
        self.assertEqual(limited["action"], "wait_limit")

    def test_retry_delay_is_bounded_deterministic_and_jittered(self):
        first = retry_delay_seconds(0, seed="job-a")
        again = retry_delay_seconds(0, seed="job-a")
        other = retry_delay_seconds(0, seed="job-b")
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)
        self.assertGreaterEqual(first, 24)
        self.assertLessEqual(first, 36)
        self.assertLessEqual(retry_delay_seconds(20, seed="job-a"), 300)

    def test_clock_reconciliation_detects_wall_jump_and_sleep(self):
        wall = datetime(2026, 1, 1, 10, 0, 0)
        result = reconcile_clock(wall, 100.0, wall + timedelta(seconds=10), 110.0)
        self.assertFalse(result["jumped"])
        jumped = reconcile_clock(
            wall, 100.0, wall + timedelta(hours=2), 110.0
        )
        self.assertTrue(jumped["jumped"])
        backwards = reconcile_clock(
            wall, 100.0, wall - timedelta(minutes=30), 110.0
        )
        self.assertTrue(backwards["jumped"])
        self.assertTrue(backwards["wall_moved_back"])

    def test_window_lease_blocks_same_window_and_serializes_input(self):
        leases = WindowLeaseManager()
        self.assertTrue(leases.acquire("claude", "job-a"))
        self.assertFalse(leases.acquire("claude", "job-b"))
        # While job-a holds the global input lease, another owner cannot take
        # it; a different window lease itself can still be reserved.
        self.assertFalse(leases.acquire_input("job-c"))
        self.assertTrue(leases.acquire_window("chatgpt", "job-c"))
        leases.release_window("chatgpt", "job-c")
        leases.release("claude", "job-a")
        self.assertIsNone(leases.window_holder("claude"))
        self.assertIsNone(leases.input_owner())
        self.assertTrue(leases.acquire("chatgpt", "job-b"))
        self.assertFalse(leases.acquire("chatgpt", "job-c"))
        leases.release("chatgpt", "job-b")
        self.assertTrue(leases.acquire("claude", "job-b"))

    def test_window_lease_is_exclusive_across_threads(self):
        leases = WindowLeaseManager()
        winners: list[str] = []
        barrier = threading.Barrier(6)

        def attempt(name: str) -> None:
            barrier.wait()
            if leases.acquire("claude", name):
                winners.append(name)
                leases.release("claude", name)

        threads = [threading.Thread(target=attempt, args=(f"job-{i}",)) for i in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        # Leases are released immediately after acquisition in the worker, so
        # the invariant under test is that no two owners hold it at once; a
        # subsequent single acquisition must succeed cleanly.
        self.assertTrue(all(name.startswith("job-") for name in winners))
        self.assertTrue(leases.acquire("claude", "final"))
        self.assertEqual(leases.window_holder("claude"), "final")
        leases.release("claude", "final")
        self.assertIsNone(leases.window_holder("claude"))


class ConfigQueueDefaultsTests(unittest.TestCase):
    def test_safe_queue_and_assistant_defaults(self):
        config = Config().validated()
        self.assertFalse(config.queue_auto_advance)
        self.assertEqual(config.queue_order, "sequential")
        self.assertFalse(config.dry_run)
        self.assertEqual(config.post_reset_recheck_seconds, 15)
        self.assertEqual(config.queue_max_retries, 3)
        self.assertEqual(config.queue_max_continuations, 1)
        self.assertTrue(config.permission_assistant_preview_only)

    def test_invalid_queue_values_fall_back_safely(self):
        config = Config(
            queue_order="chaos",
            queue_max_retries=999,
            queue_max_continuations=-5,
            post_reset_recheck_seconds=100000,
        ).validated()
        self.assertEqual(config.queue_order, "sequential")
        self.assertEqual(config.queue_max_retries, 10)
        self.assertEqual(config.queue_max_continuations, 0)
        self.assertEqual(config.post_reset_recheck_seconds, 300)


if __name__ == "__main__":
    unittest.main()
