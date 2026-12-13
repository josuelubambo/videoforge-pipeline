"""Single-worker persistent jobs with JSON results and checkpoints.

handler(payload, context) returns JSON-compatible data.
context.checkpoint contains the last saved JSON value.
context.save_checkpoint(value) commits a checkpoint immediately.

initial_checkpoint optionally supplies a JSON value or a zero-argument factory.
It is evaluated only when inserting a new job and persisted before its handler
runs. Existing jobs retain their original checkpoint, including during recovery.
Checkpoint contents are not part of job identity.

A fresh run counts as one attempt. Recovery of an interrupted running attempt
increments attempts once and resumes at that attempt number. A failed attempt
can retry until max_attempts. Exception is recorded and retried; BaseException
deliberately leaves status running, permitting interruption simulation.

Use one worker per database. No lease, parallel worker or external exactly-once
guarantee is provided. Handlers must tolerate replay since their last checkpoint.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

from .catalog import canonical_json, now


class JobError(RuntimeError):
    pass


def job_id(kind, payload):
    if not isinstance(kind, str) or not kind:
        raise ValueError("kind must be nonempty")
    # JSON array provides unambiguous framing of kind and canonical payload.
    return hashlib.sha256(
        canonical_json([kind, payload]).encode("utf-8")
    ).hexdigest()


def _connect(db):
    connection = sqlite3.connect(str(db))
    connection.row_factory = sqlite3.Row
    connection.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            payload TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('pending','running','done','failed')),
            attempts INTEGER NOT NULL,
            checkpoint TEXT NOT NULL,
            last_error TEXT,
            updated_at TEXT NOT NULL,
            result TEXT
        )
    """)
    connection.commit()
    return connection


class JobContext:
    def __init__(self, connection, identifier, checkpoint, attempts):
        self._connection = connection
        self.id = identifier
        self.checkpoint = checkpoint
        self.attempts = attempts

    def save_checkpoint(self, value):
        encoded = canonical_json(value)
        with self._connection:
            self._connection.execute(
                "UPDATE jobs SET checkpoint=?, updated_at=? WHERE id=?",
                (encoded, now(), self.id),
            )
        self.checkpoint = json.loads(encoded)


def run_job(
    kind, payload, handler, db, max_attempts=3, *, initial_checkpoint=None,
):
    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or max_attempts < 1
    ):
        raise ValueError("max_attempts must be a positive integer")
    identifier = job_id(kind, payload)
    encoded_payload = canonical_json(payload)
    connection = _connect(db)
    try:
        row = connection.execute(
            "SELECT * FROM jobs WHERE id=?", (identifier,)
        ).fetchone()
        if row is None:
            checkpoint = (
                initial_checkpoint()
                if callable(initial_checkpoint)
                else initial_checkpoint
            )
            encoded_checkpoint = canonical_json(checkpoint)
            with connection:
                connection.execute("""
                    INSERT OR IGNORE INTO jobs
                        (id,kind,payload,status,attempts,checkpoint,
                         last_error,updated_at,result)
                    VALUES (?,?,?,'pending',0,?,NULL,?,NULL)
                """, (
                    identifier, kind, encoded_payload, encoded_checkpoint, now(),
                ))
            row = connection.execute(
                "SELECT * FROM jobs WHERE id=?", (identifier,)
            ).fetchone()
        if row["status"] == "done":
            return json.loads(row["result"])

        recovered = row["status"] == "running"
        if recovered:
            with connection:
                connection.execute("""
                    UPDATE jobs SET status='pending', attempts=attempts+1,
                        updated_at=? WHERE id=?
                """, (now(), identifier))

        while True:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id=?", (identifier,)
            ).fetchone()
            attempt = row["attempts"] if recovered else row["attempts"] + 1
            recovered = False
            if attempt > max_attempts:
                with connection:
                    connection.execute("""
                        UPDATE jobs SET status='failed', updated_at=? WHERE id=?
                    """, (now(), identifier))
                raise JobError(
                    f"Job {identifier} exhausted {max_attempts} attempts; "
                    "inspect last_error in its database"
                )
            with connection:
                connection.execute("""
                    UPDATE jobs SET status='running', attempts=?, updated_at=?
                    WHERE id=?
                """, (attempt, now(), identifier))
            context = JobContext(
                connection, identifier, json.loads(row["checkpoint"]), attempt,
            )
            try:
                result = handler(json.loads(encoded_payload), context)
                encoded_result = canonical_json(result)
            except Exception as error:
                with connection:
                    connection.execute("""
                        UPDATE jobs SET status='failed', last_error=?, updated_at=?
                        WHERE id=?
                    """, (f"{type(error).__name__}: {error}", now(), identifier))
                if attempt >= max_attempts:
                    raise JobError(
                        f"Job {identifier} failed after {attempt} attempts"
                    ) from error
            else:
                with connection:
                    connection.execute("""
                        UPDATE jobs SET status='done', result=?, last_error=NULL,
                            updated_at=? WHERE id=?
                    """, (encoded_result, now(), identifier))
                return json.loads(encoded_result)
    finally:
        connection.close()
