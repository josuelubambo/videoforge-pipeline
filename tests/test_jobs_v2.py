import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from twpipe.jobs import JobError, job_id, run_job


class SimulatedInterruption(BaseException):
    pass


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name) / "tests/data/v2"
        root.mkdir(parents=True)
        self.db = root / "jobs.sqlite3"

    def row(self):
        with sqlite3.connect(self.db) as connection:
            connection.row_factory = sqlite3.Row
            return dict(connection.execute("SELECT * FROM jobs").fetchone())

    def test_done_is_never_replayed_and_payload_is_canonical(self):
        calls = []

        def handler(payload, context):
            calls.append(payload)
            return {"answer": 42}

        first = run_job("test", {"b": 2, "a": 1}, handler, self.db)
        second = run_job("test", {"a": 1, "b": 2}, handler, self.db)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.row()["status"], "done")
        self.assertEqual(self.row()["attempts"], 1)
        self.assertEqual(
            job_id("test", {"a": 1, "b": 2}),
            job_id("test", {"b": 2, "a": 1}),
        )

    def test_running_interruption_recovers_checkpoint(self):
        def interrupted(payload, context):
            context.save_checkpoint({"next": 2})
            raise SimulatedInterruption()

        with self.assertRaises(SimulatedInterruption):
            run_job("resume", {}, interrupted, self.db)
        self.assertEqual(self.row()["status"], "running")
        self.assertEqual(json.loads(self.row()["checkpoint"]), {"next": 2})

        def resume(payload, context):
            self.assertEqual(context.checkpoint, {"next": 2})
            self.assertEqual(context.attempts, 2)
            return {"resumed": True}

        self.assertEqual(
            run_job("resume", {}, resume, self.db),
            {"resumed": True},
        )
        self.assertEqual(self.row()["attempts"], 2)
        self.assertEqual(self.row()["status"], "done")

    def test_initial_checkpoint_factory_is_persisted_and_not_repeated(self):
        snapshots = []

        def snapshot():
            snapshots.append(True)
            return {"previous": [{"slug": "existing"}]}

        def interrupted(payload, context):
            self.assertEqual(
                context.checkpoint,
                {"previous": [{"slug": "existing"}]},
            )
            raise SimulatedInterruption()

        with self.assertRaises(SimulatedInterruption):
            run_job(
                "check", {"input": "stable"}, interrupted, self.db,
                initial_checkpoint=snapshot,
            )
        self.assertEqual(snapshots, [True])
        self.assertEqual(
            json.loads(self.row()["checkpoint"]),
            {"previous": [{"slug": "existing"}]},
        )

        def forbidden_snapshot():
            self.fail("An existing job must reuse its persisted checkpoint")

        def resume(payload, context):
            self.assertEqual(context.attempts, 2)
            self.assertEqual(
                context.checkpoint,
                {"previous": [{"slug": "existing"}]},
            )
            return {"resumed": True}

        result = run_job(
            "check", {"input": "stable"}, resume, self.db,
            initial_checkpoint=forbidden_snapshot,
        )
        self.assertEqual(result, {"resumed": True})
        self.assertEqual(self.row()["attempts"], 2)
        self.assertEqual(
            run_job(
                "check", {"input": "stable"}, resume, self.db,
                initial_checkpoint=forbidden_snapshot,
            ),
            result,
        )
        self.assertEqual(self.row()["attempts"], 2)

    def test_initial_checkpoint_value(self):
        supplied = {"step": 0}

        def handler(payload, context):
            self.assertEqual(context.checkpoint, supplied)
            context.save_checkpoint({"step": 1})
            return "ok"

        self.assertEqual(
            run_job(
                "initial", {}, handler, self.db,
                initial_checkpoint=supplied,
            ),
            "ok",
        )
        self.assertEqual(json.loads(self.row()["checkpoint"]), {"step": 1})
        self.assertEqual(supplied, {"step": 0})

    def test_retry_uses_saved_checkpoint(self):
        calls = []

        def handler(payload, context):
            calls.append(context.attempts)
            if context.checkpoint is None:
                context.save_checkpoint({"step": 1})
                raise ValueError("temporary failure")
            self.assertEqual(context.checkpoint, {"step": 1})
            return "ok"

        self.assertEqual(run_job("retry", {}, handler, self.db), "ok")
        self.assertEqual(calls, [1, 2])

    def test_failure_limit(self):
        calls = []

        def failing(payload, context):
            calls.append(context.attempts)
            raise ValueError("failure")

        with self.assertRaises(JobError):
            run_job("fail", {}, failing, self.db, max_attempts=2)
        self.assertEqual(calls, [1, 2])
        self.assertEqual(self.row()["status"], "failed")
        self.assertIn("ValueError", self.row()["last_error"])
        with self.assertRaises(JobError):
            run_job("fail", {}, failing, self.db, max_attempts=2)
        self.assertEqual(calls, [1, 2])


if __name__ == "__main__":
    unittest.main()
