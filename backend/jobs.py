"""Background data tasks (Chess.com sync & brilliant reclassification).

The API never runs these itself: it records a run in ``sync_runs`` and dispatches it.

* ``JOB_RUNNER=queue`` (default, Docker Compose): the ``jobs`` service
  (``ingest.py --listen``) polls for queued runs and executes them.
* ``JOB_RUNNER=cloudrun``: the API starts the Cloud Run Job named by ``WORKER_JOB``
  (not CLOUD_RUN_JOB, which Cloud Run reserves)
  (``projects/<p>/locations/<r>/jobs/<name>``), passing ``SYNC_RUN_ID`` as an env override.

The worker updates ``message`` and ``updated_at`` as it goes; a running row whose
heartbeat is older than ``STALE_RUN_MINUTES`` is treated as dead.
"""

from __future__ import annotations

import json
import os
import uuid
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from . import db
except ImportError:  # flat layout inside the API container
    import db

TASK_SYNC = "sync"
TASK_RECLASSIFY = "reclassify"
TASK_REANALYZE = "reanalyze"

# mode -> (archive scope, run Stockfish?). "only_latest" fetches the two most recent
# monthly archives (see ingest.RECENT_ARCHIVES) to cover month boundaries.
SYNC_MODES: dict[str, dict[str, Any]] = {
    "latest": {"only_latest": True, "analyze": True, "label": "Last two months"},
    "full": {"only_latest": False, "analyze": True, "label": "Full history"},
    "sync_only": {"only_latest": True, "analyze": False, "label": "Sync only (no Stockfish)"},
}
DEFAULT_SYNC_MODE = "latest"

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
ACTIVE_STATUSES = (STATUS_QUEUED, STATUS_RUNNING)

STALE_RUN_MINUTES = int(os.getenv("STALE_RUN_MINUTES", "20"))

RUN_COLUMNS = (
    "run_id", "task", "mode", "status", "source", "runner", "requested_by", "message",
    "requested_at", "started_at", "updated_at", "finished_at",
)

# Which executor a queued run is meant for. A local `jobs` listener only claims "queue"
# runs, so it never steals a run the API dispatched to Cloud Run when a local stack and a
# cloud deployment share one database.
RUNNER_QUEUE = "queue"


def _now(backend: db.BackendType) -> datetime:
    return db.normalize_dt(datetime.now(timezone.utc), backend=backend)


def ensure_runs_table(conn, backend: db.BackendType) -> None:
    ts = "DATETIME(6)" if backend == "singlestore" else "TIMESTAMPTZ"
    text = "LONGTEXT" if backend == "singlestore" else "TEXT"
    extra = ", SHARD KEY (run_id)" if backend == "singlestore" else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS sync_runs (
                run_id VARCHAR(36) NOT NULL,
                task VARCHAR(16) NOT NULL,
                mode VARCHAR(16),
                status VARCHAR(16) NOT NULL,
                source VARCHAR(16) NOT NULL,
                runner VARCHAR(16),
                requested_by VARCHAR(255),
                message {text},
                requested_at {ts} NOT NULL,
                started_at {ts},
                updated_at {ts},
                finished_at {ts},
                PRIMARY KEY (run_id){extra}
            )
            """
        )
    conn.commit()
    # Tables created before these columns existed: add them (Postgres and SingleStore).
    for column, ddl in (("runner", "VARCHAR(16)"), ("requested_by", "VARCHAR(255)")):
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {column} FROM sync_runs WHERE 1 = 0")
                cur.fetchall()
        except Exception:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute(f"ALTER TABLE sync_runs ADD COLUMN {column} {ddl}")
            conn.commit()


def _row_to_dict(row) -> dict:
    return dict(row) if isinstance(row, dict) else dict(zip(RUN_COLUMNS, row))


def get_run(conn, run_id: str) -> dict | None:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(RUN_COLUMNS)} FROM sync_runs WHERE run_id = %s", (run_id,))
        row = cur.fetchone()
    return _row_to_dict(row) if row else None


def list_runs(conn, limit: int = 20) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {', '.join(RUN_COLUMNS)} FROM sync_runs ORDER BY requested_at DESC, run_id LIMIT %s",
            (limit,),
        )
        return [_row_to_dict(r) for r in cur.fetchall()]


def expire_stale_runs(conn, backend: db.BackendType) -> None:
    """Mark running rows with no heartbeat for STALE_RUN_MINUTES as failed."""
    cutoff = _now(backend) - timedelta(minutes=STALE_RUN_MINUTES)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_runs
            SET status = %s, finished_at = %s,
                message = CONCAT(COALESCE(message, ''), ' [worker stopped responding]')
            WHERE status = %s AND COALESCE(updated_at, started_at, requested_at) < %s
            """,
            (STATUS_FAILED, _now(backend), STATUS_RUNNING, cutoff),
        )
    conn.commit()


def active_run(conn, backend: db.BackendType) -> dict | None:
    expire_stale_runs(conn, backend)
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT {', '.join(RUN_COLUMNS)} FROM sync_runs
            WHERE status IN (%s, %s)
            ORDER BY requested_at ASC, run_id LIMIT 1
            """,
            ACTIVE_STATUSES,
        )
        row = cur.fetchone()
    return _row_to_dict(row) if row else None


def create_run(conn, backend: db.BackendType, task: str, mode: str | None, source: str,
               status: str = STATUS_QUEUED, runner: str | None = None,
               requested_by: str | None = None) -> str:
    run_id = str(uuid.uuid4())
    now = _now(backend)
    started = now if status == STATUS_RUNNING else None
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO sync_runs (run_id, task, mode, status, source, runner, requested_by,
                                   message, requested_at, started_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (run_id, task, mode, status, source, runner or job_runner(), requested_by,
             "Queued" if status == STATUS_QUEUED else "Starting",
             now, started, now),
        )
    conn.commit()
    return run_id


def claim_run(conn, backend: db.BackendType, run_id: str) -> bool:
    """Atomically move a queued run to running. Returns False if someone else took it."""
    now = _now(backend)
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_runs SET status = %s, started_at = %s, updated_at = %s, message = %s
            WHERE run_id = %s AND status = %s
            """,
            (STATUS_RUNNING, now, now, "Starting", run_id, STATUS_QUEUED),
        )
        claimed = cur.rowcount == 1
    conn.commit()
    return claimed


def next_queued_run_id(conn) -> str | None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT run_id FROM sync_runs WHERE status = %s AND COALESCE(runner, %s) = %s "
            "ORDER BY requested_at ASC, run_id LIMIT 1",
            (STATUS_QUEUED, RUNNER_QUEUE, RUNNER_QUEUE),
        )
        row = cur.fetchone()
    if not row:
        return None
    return row["run_id"] if isinstance(row, dict) else row[0]


def update_progress(conn, backend: db.BackendType, run_id: str, message: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_runs SET message = %s, updated_at = %s WHERE run_id = %s",
            (message[:2000], _now(backend), run_id),
        )
    conn.commit()


def finish_run(conn, backend: db.BackendType, run_id: str, status: str, message: str) -> None:
    now = _now(backend)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_runs SET status = %s, message = %s, updated_at = %s, finished_at = %s WHERE run_id = %s",
            (status, message[:2000], now, now, run_id),
        )
    conn.commit()


def cancel_queued_run(conn, backend: db.BackendType, run_id: str) -> bool:
    now = _now(backend)
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sync_runs SET status = %s, message = %s, finished_at = %s, updated_at = %s "
            "WHERE run_id = %s AND status = %s",
            (STATUS_CANCELLED, "Cancelled before it started", now, now, run_id, STATUS_QUEUED),
        )
        ok = cur.rowcount == 1
    conn.commit()
    return ok


# ------------------------------------------------------------------------------
# Dispatch
# ------------------------------------------------------------------------------
def job_runner() -> str:
    return os.getenv("JOB_RUNNER", "queue").strip().lower() or "queue"


def _metadata_access_token() -> str:
    req = urllib.request.Request(
        "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
        headers={"Metadata-Flavor": "Google"},
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        return json.load(resp)["access_token"]


def dispatch(run_id: str) -> None:
    """Start execution of a queued run. Raises on failure (caller marks the run failed)."""
    if job_runner() != "cloudrun":
        return  # the `jobs` listener service will pick it up from the queue
    job = os.getenv("WORKER_JOB", "").strip()
    if not job:
        raise RuntimeError("JOB_RUNNER=cloudrun but WORKER_JOB is not set")
    body = json.dumps({
        "overrides": {"containerOverrides": [{"env": [{"name": "SYNC_RUN_ID", "value": run_id}]}]}
    }).encode()
    req = urllib.request.Request(
        f"https://run.googleapis.com/v2/{job}:run",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {_metadata_access_token()}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"Cloud Run job start failed (HTTP {exc.code}): {detail}") from exc
