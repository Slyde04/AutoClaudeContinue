from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from autoclaude_continue.run_state import (
    RunStateStore,
    TaskStatus,
    TransitionError,
    hash_message,
    idempotency_key,
)


class RunStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "run_state.json"
        self.store = RunStateStore(self.path)

    def _create(self, **overrides):
        values = dict(
            provider="claude",
            chat_name="Project",
            message_hash=hash_message("continue"),
            attachment_manifest_hash="empty",
            episode="2026-12-28T10:00",
        )
        values.update(overrides)
        return self.store.create_task(**values)

    def test_persists_versioned_state_without_prompt_content(self):
        task = self._create()
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("continue", raw)
        data = json.loads(raw)
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["active_task_id"], task.id)
        self.assertEqual(data["tasks"][0]["message_hash"], hash_message("continue"))

    def test_invalid_transition_is_rejected(self):
        task = self._create(status=TaskStatus.QUEUED)
        with self.assertRaises(TransitionError):
            self.store.transition(task.id, TaskStatus.RESPONSE_COMPLETE)
        with self.assertRaises(TransitionError):
            self.store.transition(task.id, TaskStatus.SENDING)
            self.store.transition(task.id, TaskStatus.SENDING)

    def test_send_lifecycle_and_idempotency_key(self):
        task = self._create(status=TaskStatus.READY)
        self.store.transition(task.id, TaskStatus.SENDING, reason="attempt")
        unconfirmed = self.store.transition(
            task.id, TaskStatus.SUBMITTED_UNCONFIRMED, reason="unconfirmed"
        )
        self.assertTrue(unconfirmed.is_submitted)
        self.assertFalse(unconfirmed.confirmed_submission)
        self.assertTrue(self.store.already_submitted(task.idempotency_key))
        waiting = self.store.transition(
            task.id, TaskStatus.WAITING_FOR_RESPONSE, reason="observing"
        )
        self.assertEqual(waiting.observed_response_state, "unknown")
        done = self.store.transition(
            task.id, TaskStatus.NEEDS_USER_REVIEW, reason="test?"
        )
        self.assertEqual(done.status, TaskStatus.NEEDS_USER_REVIEW.value)

    def test_idempotency_key_is_case_and_space_insensitive(self):
        left = idempotency_key(
            provider="Claude",
            chat_name=" My Chat ",
            message_hash="a",
            attachment_manifest_hash="b",
            episode="e",
        )
        right = idempotency_key(
            provider="claude",
            chat_name="my chat",
            message_hash="a",
            attachment_manifest_hash="b",
            episode="e",
        )
        self.assertEqual(left, right)

    def test_confirmed_send_survives_restart_and_is_not_resent(self):
        task = self._create(status=TaskStatus.READY)
        self.store.transition(task.id, TaskStatus.SENDING)
        self.store.transition(task.id, TaskStatus.SUBMITTED_CONFIRMED)
        self.store.transition(task.id, TaskStatus.WAITING_FOR_RESPONSE)
        again = RunStateStore(self.path)
        summary = again.reconcile_startup()
        reconciled = again.get(task.id)
        assert reconciled is not None
        self.assertEqual(reconciled.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(reconciled.resume_requires_opt_in)
        self.assertTrue(again.already_submitted(task.idempotency_key))
        self.assertIn(task.id, [item["id"] for item in summary["review"]])
        resumed = again.resume_reviewed(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.WAITING_FOR_RESPONSE)
        self.assertTrue(resumed.is_submitted)
        self.assertFalse(resumed.resume_requires_opt_in)

    def test_crash_during_submission_requires_review_not_retry(self):
        task = self._create(status=TaskStatus.READY)
        self.store.transition(task.id, TaskStatus.SENDING)
        again = RunStateStore(self.path)
        again.reconcile_startup()
        reviewed = again.get(task.id)
        assert reviewed is not None
        self.assertEqual(reviewed.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(reviewed.resume_requires_opt_in)

    def test_unconfirmed_submission_crash_resumes_monitoring_only(self):
        task = self._create(status=TaskStatus.READY)
        self.store.transition(task.id, TaskStatus.SENDING)
        self.store.transition(task.id, TaskStatus.SUBMITTED_UNCONFIRMED)
        again = RunStateStore(self.path)
        again.reconcile_startup()
        reviewed = again.get(task.id)
        assert reviewed is not None
        self.assertEqual(reviewed.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        self.assertTrue(reviewed.is_submitted)
        resumed = again.resume_reviewed(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.WAITING_FOR_RESPONSE)

    def test_user_can_explicitly_resume_an_interrupted_queued_task(self):
        task = self._create(status=TaskStatus.QUEUED)
        again = RunStateStore(self.path)
        again.reconcile_startup()
        reviewed = again.get(task.id)
        assert reviewed is not None
        self.assertEqual(reviewed.status_enum, TaskStatus.NEEDS_USER_REVIEW)
        resumed = again.resume_reviewed(task.id)
        self.assertEqual(resumed.status_enum, TaskStatus.QUEUED)
        self.assertFalse(resumed.resume_requires_opt_in)

    def test_completed_and_cancelled_tasks_never_resume(self):
        done = self._create(status=TaskStatus.READY)
        self.store.transition(done.id, TaskStatus.SENDING)
        self.store.transition(done.id, TaskStatus.SUBMITTED_CONFIRMED)
        self.store.transition(done.id, TaskStatus.WAITING_FOR_RESPONSE)
        self.store.mark_complete(done.id)
        cancelled = self._create()
        self.store.cancel(cancelled.id)
        again = RunStateStore(self.path)
        summary = again.reconcile_startup()
        self.assertEqual(
            {item["id"] for item in summary["terminal"]},
            {done.id, cancelled.id},
        )
        for task_id, status in ((done.id, TaskStatus.RESPONSE_COMPLETE), (cancelled.id, TaskStatus.CANCELLED)):
            with self.assertRaises(TransitionError):
                again.resume_reviewed(task_id)
            with self.assertRaises(TransitionError):
                again.transition(task_id, TaskStatus.QUEUED)
            self.assertEqual(again.get(task_id).status_enum, status)

    def test_corrupt_primary_file_recovers_from_backup(self):
        task = self._create()
        self.assertIsNotNone(self.store.get(task.id))
        self.path.write_text("{not json", encoding="utf-8")
        recovered = RunStateStore(self.path)
        self.assertIsNotNone(recovered.get(task.id))

    def test_snapshot_and_summary_do_not_expose_paths(self):
        task = self._create(attachment_count=2)
        summary = self.store.summary()
        self.assertEqual(summary["active_task_id"], task.id)
        entry = summary["tasks"][0]
        self.assertEqual(entry["chat_name"], "Project")
        self.assertNotIn("message", entry)
        self.assertEqual(entry["message_hash"], task.message_hash)
        self.assertEqual(entry["attachment_count"], 2)
        self.assertFalse(entry["submitted"])
        self.assertNotIn("history", entry)
        self.assertNotIn("composer_fingerprint", entry)


if __name__ == "__main__":
    unittest.main()
