#!/usr/bin/env python3
"""Migrate existing Chess Insights data from PostgreSQL to SingleStore.

Usage:
    python migrate_pg_to_singlestore.py \
        --source-dsn postgresql://chess_user:chess_password@localhost:5432/chess_insights \
        --target-dsn mysql://root:chess_password@localhost:3306/chess_insights

Environment variable fallbacks:
    SOURCE_PG_DSN (or DB_DSN if it points to postgres)
    TARGET_S2_DSN (defaults to mysql://root:chess_password@localhost:3306/chess_insights)
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import psycopg
from dotenv import load_dotenv

from backend import db

GAME_COLUMNS = [
    "game_id",
    "url",
    "played_at",
    "hour_of_day",
    "day_of_week",
    "time_class",
    "time_control",
    "player_color",
    "player_rating",
    "opponent_rating",
    "result",
    "termination",
    "win_termination",
    "eco_code",
    "opening_name",
    "api_accuracy",
    "computed_accuracy",
    "opp_api_accuracy",
    "opp_computed_accuracy",
    "caps_accuracy",
    "opp_caps_accuracy",
    "loss_cause",
    "win_cause",
    "game_flow",
    "end_phase",
    "endgame_entry_state",
    "total_moves",
    "pgn_raw",
    "analyzed",
]

MOVE_COLUMNS = [
    "game_id",
    "ply",
    "move_san",
    "phase",
    "eval_cp",
    "win_pct_drop",
    "classification",
    "time_spent_sec",
    "is_player",
    "clock_sec",
    "alt_eval_cp",
]


def _default_source_dsn() -> str:
    if env_src := os.getenv("SOURCE_PG_DSN", "").strip():
        return env_src
    env_dsn = os.getenv("DB_DSN", "").strip()
    if env_dsn and db.get_backend(dsn=env_dsn) == "postgres":
        return env_dsn
    return db.DEFAULT_POSTGRES_DSN


def _default_target_dsn() -> str:
    if env_tgt := os.getenv("TARGET_S2_DSN", "").strip():
        return env_tgt
    env_dsn = os.getenv("DB_DSN", "").strip()
    if env_dsn and db.get_backend(dsn=env_dsn) == "singlestore":
        return env_dsn
    return db.DEFAULT_SINGLESTORE_DSN


def _ensure_target_database(target_dsn: str, wait_seconds: int) -> None:
    """Wait for SingleStore and create the target database if it does not yet exist."""
    s2_dsn = db.normalize_singlestore_dsn(target_dsn)

    # Connect to the target database directly: shared-tier (free) workspaces reject
    # sessions without a default database. wait_for_db creates the database only if
    # the server reports it as unknown (e.g. a fresh local dev container).
    db.wait_for_db(
        max_wait_sec=wait_seconds,
        interval_sec=2.0,
        dsn=s2_dsn,
        backend="singlestore",
    )

    with db.connect(dsn=s2_dsn, backend="singlestore", autocommit=False) as conn:
        db.ensure_schema(conn, backend="singlestore")


def _get_pg_table_columns(pg_conn: psycopg.Connection, table_name: str) -> set[str]:
    with pg_conn.cursor() as cur:
        cur.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s
            """,
            (table_name,),
        )
        return {row[0] for row in cur.fetchall()}


def _build_s2_upsert_sql(table_name: str, columns: list[str], pk_cols: set[str]) -> str:
    col_list = ", ".join(columns)
    placeholders = ", ".join(["%s"] * len(columns))
    updates = ", ".join(f"{c} = VALUES({c})" for c in columns if c not in pk_cols)
    return (
        f"INSERT INTO {table_name} ({col_list}) VALUES ({placeholders}) "
        f"ON DUPLICATE KEY UPDATE {updates}"
    )


def _migrate_games(
    pg_conn: psycopg.Connection,
    s2_conn,
    batch_size: int,
) -> int:
    pg_cols = _get_pg_table_columns(pg_conn, "games")
    select_exprs = [col if col in pg_cols else f"NULL AS {col}" for col in GAME_COLUMNS]
    select_sql = f"SELECT {', '.join(select_exprs)} FROM games ORDER BY played_at ASC, game_id ASC"
    upsert_sql = _build_s2_upsert_sql("games", GAME_COLUMNS, {"game_id"})

    total = 0
    played_at_idx = GAME_COLUMNS.index("played_at")
    analyzed_idx = GAME_COLUMNS.index("analyzed")

    with pg_conn.cursor(name="migrate_games_cursor") as pg_cur:
        pg_cur.itersize = batch_size
        pg_cur.execute(select_sql)
        while True:
            rows = pg_cur.fetchmany(batch_size)
            if not rows:
                break
            transformed = []
            for row in rows:
                vals = list(row)
                if vals[played_at_idx] is not None:
                    vals[played_at_idx] = db.normalize_dt(vals[played_at_idx], backend="singlestore")
                vals[analyzed_idx] = bool(vals[analyzed_idx]) if vals[analyzed_idx] is not None else False
                transformed.append(tuple(vals))

            with s2_conn.cursor() as s2_cur:
                s2_cur.executemany(upsert_sql, transformed)
            s2_conn.commit()
            total += len(transformed)
            print(f"  Migrated games: {total}", flush=True)

    return total


def _migrate_moves(
    pg_conn: psycopg.Connection,
    s2_conn,
    batch_size: int,
) -> int:
    pg_cols = _get_pg_table_columns(pg_conn, "moves")
    move_defaults = {"is_player": "TRUE"}
    select_exprs = [
        col if col in pg_cols else f"{move_defaults.get(col, 'NULL')} AS {col}" for col in MOVE_COLUMNS
    ]
    select_sql = f"SELECT {', '.join(select_exprs)} FROM moves ORDER BY game_id ASC, ply ASC"
    upsert_sql = _build_s2_upsert_sql("moves", MOVE_COLUMNS, {"game_id", "ply"})

    total = 0
    is_player_idx = MOVE_COLUMNS.index("is_player")

    with pg_conn.cursor(name="migrate_moves_cursor") as pg_cur:
        pg_cur.itersize = batch_size
        pg_cur.execute(select_sql)
        while True:
            rows = pg_cur.fetchmany(batch_size)
            if not rows:
                break
            transformed = []
            for row in rows:
                vals = list(row)
                vals[is_player_idx] = True if vals[is_player_idx] is None else bool(vals[is_player_idx])
                transformed.append(tuple(vals))

            with s2_conn.cursor() as s2_cur:
                s2_cur.executemany(upsert_sql, transformed)
            s2_conn.commit()
            total += len(transformed)
            print(f"  Migrated moves: {total}", flush=True)

    return total


def _fetch_counts(conn) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM games")
        games_cnt = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM games WHERE analyzed = TRUE")
        analyzed_cnt = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM moves")
        moves_cnt = int(cur.fetchone()[0])
    return {
        "games": games_cnt,
        "analyzed_games": analyzed_cnt,
        "moves": moves_cnt,
    }


def main() -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="Migrate Chess Insights PostgreSQL database to SingleStore."
    )
    parser.add_argument(
        "--source-dsn",
        default=_default_source_dsn(),
        help="PostgreSQL source DSN",
    )
    parser.add_argument(
        "--target-dsn",
        default=_default_target_dsn(),
        help="SingleStore target DSN (mysql:// or singlestore://)",
    )
    parser.add_argument(
        "--games-batch-size",
        type=int,
        default=500,
        help="Batch size for migrating games (default: 500)",
    )
    parser.add_argument(
        "--moves-batch-size",
        type=int,
        default=5000,
        help="Batch size for migrating moves (default: 5000)",
    )
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Truncate target SingleStore tables before migrating",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Only compare source and target row counts without copying data",
    )
    parser.add_argument(
        "--wait-seconds",
        type=int,
        default=60,
        help="Max seconds to wait for SingleStore readiness (default: 60)",
    )
    args = parser.parse_args()

    t0 = time.monotonic()
    print("Ensuring target SingleStore database & schema...")
    _ensure_target_database(args.target_dsn, wait_seconds=args.wait_seconds)

    with psycopg.connect(args.source_dsn) as pg_conn, db.connect(
        dsn=args.target_dsn, backend="singlestore", autocommit=False
    ) as s2_conn:
        if args.verify_only:
            pg_counts = _fetch_counts(pg_conn)
            s2_counts = _fetch_counts(s2_conn)
            print(f"PostgreSQL counts:  {pg_counts}")
            print(f"SingleStore counts: {s2_counts}")
            return 0 if pg_counts == s2_counts else 1

        if args.truncate:
            print("Truncating target SingleStore tables...")
            with s2_conn.cursor() as s2_cur:
                s2_cur.execute("TRUNCATE TABLE moves")
                s2_cur.execute("TRUNCATE TABLE games")
            s2_conn.commit()

        print("Migrating games...")
        games_migrated = _migrate_games(pg_conn, s2_conn, args.games_batch_size)

        print("Migrating moves...")
        moves_migrated = _migrate_moves(pg_conn, s2_conn, args.moves_batch_size)

        pg_counts = _fetch_counts(pg_conn)
        s2_counts = _fetch_counts(s2_conn)

    elapsed = time.monotonic() - t0
    print(f"\nMigration finished in {elapsed:.1f}s (copied {games_migrated} games, {moves_migrated} moves).")
    print(f"PostgreSQL counts:  {pg_counts}")
    print(f"SingleStore counts: {s2_counts}")

    if pg_counts != s2_counts:
        print("WARNING: Row counts differ between source and target!", file=sys.stderr)
        return 1
    print("Verification passed: all counts match.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
