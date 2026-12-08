"""Database backend abstraction supporting PostgreSQL and SingleStore."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Literal, Sequence
from urllib.parse import urlparse

BackendType = Literal["postgres", "singlestore"]

DEFAULT_POSTGRES_DSN = "postgresql://chess_user:chess_password@localhost:5432/chess_insights"
DEFAULT_SINGLESTORE_DSN = "mysql://root:chess_password@localhost:3306/chess_insights"


def get_backend(dsn: str | None = None, backend: str | None = None) -> BackendType:
    """Resolve active database backend ('postgres' or 'singlestore')."""
    explicit = (backend if backend is not None else os.getenv("DB_BACKEND", "")).strip().lower()
    if explicit in ("singlestore", "s2", "mysql"):
        return "singlestore"
    if explicit in ("postgres", "postgresql", "pg"):
        return "postgres"

    raw_dsn = (dsn if dsn is not None else os.getenv("DB_DSN", "")).strip().lower()
    if raw_dsn.startswith(("singlestore://", "singlestoredb://", "mysql://", "mysql+pymysql://")):
        return "singlestore"
    return "postgres"


def get_dsn(dsn: str | None = None, backend: BackendType | None = None) -> str:
    """Return configured DSN or a sensible default for the active backend."""
    raw = (dsn if dsn is not None else os.getenv("DB_DSN", "")).strip()
    if raw:
        return raw
    active = backend or get_backend()
    return DEFAULT_SINGLESTORE_DSN if active == "singlestore" else DEFAULT_POSTGRES_DSN


def normalize_singlestore_dsn(dsn: str) -> str:
    """Convert singlestore:// / singlestoredb:// scheme aliases to mysql:// for singlestoredb."""
    lower = dsn.lower()
    for prefix in ("singlestoredb://", "singlestore://", "mysql+pymysql://"):
        if lower.startswith(prefix):
            return "mysql://" + dsn[len(prefix):]
    return dsn


_S2_CONVERSIONS: dict | None = None


def _singlestore_utc_conversions() -> dict:
    """Converters that return DATETIME/TIMESTAMP values as UTC-aware datetimes.

    All timestamps are stored as naive UTC in SingleStore (see normalize_dt). Without a
    tzinfo they serialize without an offset, and browsers then parse them as local time.
    Tagging them UTC makes API output identical to Postgres TIMESTAMPTZ ("...+00:00").
    """
    global _S2_CONVERSIONS
    if _S2_CONVERSIONS is None:
        from singlestoredb.mysql import converters
        from singlestoredb.mysql.constants import FIELD_TYPE

        conv = converters.conversions.copy()
        for field_type in (FIELD_TYPE.DATETIME, FIELD_TYPE.TIMESTAMP):
            base = conv[field_type]

            def _to_utc(value, _base=base):
                parsed = _base(value)
                if isinstance(parsed, datetime) and parsed.tzinfo is None:
                    return parsed.replace(tzinfo=timezone.utc)
                return parsed

            conv[field_type] = _to_utc
        _S2_CONVERSIONS = conv
    return _S2_CONVERSIONS


def connect(
    dict_rows: bool = False,
    dsn: str | None = None,
    backend: BackendType | None = None,
    autocommit: bool = False,
):
    """Open a DB-API connection for the configured backend."""
    active = backend or get_backend(dsn=dsn)
    resolved_dsn = get_dsn(dsn=dsn, backend=active)

    if active == "singlestore":
        import singlestoredb as s2

        s2_dsn = normalize_singlestore_dsn(resolved_dsn)
        results_type = "dicts" if dict_rows else "tuples"
        return s2.connect(
            s2_dsn,
            results_type=results_type,
            autocommit=autocommit,
            conv=_singlestore_utc_conversions(),
        )

    import psycopg
    from psycopg.rows import dict_row

    row_factory = dict_row if dict_rows else None
    return psycopg.connect(resolved_dsn, row_factory=row_factory, autocommit=autocommit)


def execute(cur: Any, sql: str, params: Sequence[Any] | None = None):
    """Execute SQL safely across psycopg and singlestoredb, even when params is empty."""
    if params:
        return cur.execute(sql, tuple(params))
    # Avoid leaving doubled '%%' unescaped when executing parameterless queries.
    clean_sql = sql.replace("%%", "%")
    return cur.execute(clean_sql)


def executemany(cur: Any, sql: str, rows: Sequence[Sequence[Any]]):
    """Execute a batch statement if rows are non-empty."""
    if not rows:
        return None
    return cur.executemany(sql, rows)


def normalize_dt(dt: datetime, backend: BackendType | None = None) -> datetime:
    """Convert UTC timestamps to naive UTC for SingleStore DATETIME(6) or aware UTC for Postgres."""
    active = backend or get_backend()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    if active == "singlestore":
        return dt.replace(tzinfo=None)
    return dt


def parse_singlestore_db_name(dsn: str) -> str | None:
    """Extract database name from a SingleStore/MySQL DSN URL."""
    parsed = urlparse(normalize_singlestore_dsn(dsn))
    db_name = parsed.path.lstrip("/").split("/")[0]
    return db_name or None


def wait_for_db(
    max_wait_sec: int = 60,
    interval_sec: float = 2.0,
    dsn: str | None = None,
    backend: BackendType | None = None,
) -> None:
    """Wait until the configured database accepts connections."""
    active = backend or get_backend(dsn=dsn)
    resolved_dsn = get_dsn(dsn=dsn, backend=active)
    deadline = time.monotonic() + max_wait_sec
    last_err: Exception | None = None
    while True:
        try:
            with connect(dict_rows=False, dsn=resolved_dsn, backend=active) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
                return
        except Exception as exc:
            last_err = exc
            if active == "singlestore" and "unknown database" in str(exc).lower():
                db_name = parse_singlestore_db_name(resolved_dsn)
                if db_name:
                    try:
                        from urllib.parse import urlparse, urlunparse

                        parsed = urlparse(normalize_singlestore_dsn(resolved_dsn))
                        server_dsn = urlunparse(parsed._replace(path="/"))
                        with connect(dsn=server_dsn, backend="singlestore", autocommit=True) as srv:
                            with srv.cursor() as cur:
                                safe_db = db_name.replace("`", "")
                                cur.execute(f"CREATE DATABASE IF NOT EXISTS `{safe_db}`")
                        continue
                    except Exception:
                        pass
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Database not reachable after {max_wait_sec}s: {last_err}"
                ) from last_err
            time.sleep(interval_sec)


def sql_round(expr: str, digits: int = 1, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        # ROUND() on FLOAT/DOUBLE rounds half-to-even; casting to DECIMAL first matches
        # Postgres' ::numeric half-away-from-zero (e.g. 86.25 -> 86.3 on both backends).
        return f"ROUND(CAST({expr} AS DECIMAL(30, 10)), {digits})"
    return f"ROUND(({expr})::numeric, {digits})"


def sql_int_cast(expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"CAST({expr} AS SIGNED)"
    return f"({expr})::int"


def sql_text_cast(expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"CAST({expr} AS CHAR)"
    return f"({expr})::text"


def sql_date_cast(expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"CAST({expr} AS DATE)"
    return f"({expr})::date"


def sql_date_add_one_day(expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"DATE_ADD(CAST({expr} AS DATE), INTERVAL 1 DAY)"
    return f"({expr}::date + INTERVAL '1 day')"


def sql_days_ago(expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"DATE_SUB(UTC_TIMESTAMP(), INTERVAL {expr} DAY)"
    return f"NOW() - ({expr} || ' days')::INTERVAL"


def sql_ilike(col_expr: str, pattern_expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"LOWER({col_expr}) LIKE LOWER({pattern_expr})"
    return f"{col_expr} ILIKE {pattern_expr}"


def sql_concat(*parts: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"CONCAT({', '.join(parts)})"
    return " || ".join(parts)


def sql_format_date(expr: str, fmt: Literal["ymd", "mdhm", "ymdhm"], backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        fmt_map = {
            "ymd": "%%Y-%%m-%%d",
            "mdhm": "%%m-%%d %%H:%%i",
            "ymdhm": "%%Y-%%m-%%d %%H:%%i",
        }
        return f"DATE_FORMAT({expr}, '{fmt_map[fmt]}')"
    pg_map = {
        "ymd": ("YYYY-MM-DD", False),
        "mdhm": ("MM-DD HH24:MI", True),
        "ymdhm": ("YYYY-MM-DD HH24:MI", True),
    }
    pg_fmt, use_utc = pg_map[fmt]
    target = f"{expr} AT TIME ZONE 'UTC'" if use_utc else expr
    return f"TO_CHAR({target}, '{pg_fmt}')"


def sql_epoch_diff_days(max_expr: str, min_expr: str, backend: BackendType | None = None) -> str:
    active = backend or get_backend()
    if active == "singlestore":
        return f"TIMESTAMPDIFF(SECOND, {min_expr}, {max_expr}) / 86400.0"
    return f"EXTRACT(EPOCH FROM ({max_expr} - {min_expr})) / 86400.0"


_PG_GAME_EXTRA_COLS = [
    ("pgn_raw", "TEXT"),
    ("opp_api_accuracy", "REAL"),
    ("caps_accuracy", "REAL"),
    ("opp_caps_accuracy", "REAL"),
    ("opp_computed_accuracy", "REAL"),
    ("loss_cause", "VARCHAR(32)"),
    ("win_cause", "VARCHAR(32)"),
    ("game_flow", "VARCHAR(32)"),
    ("end_phase", "VARCHAR(16)"),
    ("endgame_entry_state", "VARCHAR(16)"),
    ("win_termination", "VARCHAR(32)"),
    ("started_at", "TIMESTAMPTZ"),        # from the PGN's UTCDate/UTCTime (played_at = end)
    ("rated", "SMALLINT"),                # 1 rated, 0 unrated (Chess.com API); NULL = not yet known
    ("variations", "TEXT"),               # your own analysis lines, JSON (backend/variations.py)
]

_S2_GAME_EXTRA_COLS = [
    ("pgn_raw", "LONGTEXT"),
    ("opp_api_accuracy", "FLOAT"),
    ("caps_accuracy", "FLOAT"),
    ("opp_caps_accuracy", "FLOAT"),
    ("opp_computed_accuracy", "FLOAT"),
    ("loss_cause", "VARCHAR(32)"),
    ("win_cause", "VARCHAR(32)"),
    ("game_flow", "VARCHAR(32)"),
    ("end_phase", "VARCHAR(16)"),
    ("endgame_entry_state", "VARCHAR(16)"),
    ("win_termination", "VARCHAR(32)"),
    ("started_at", "DATETIME(6)"),
    ("rated", "SMALLINT"),
    ("variations", "LONGTEXT"),
]


# clock_sec: clock remaining after the move ([%clk]); alt_eval_cp: second-best engine line
# for the position before the move (player's POV), used by the "great" move rule.
_PG_MOVE_EXTRA_COLS = [
    ("is_player", "BOOLEAN DEFAULT TRUE"),
    ("clock_sec", "REAL"),
    ("alt_eval_cp", "INTEGER"),
    ("best_move_san", "VARCHAR(16)"),     # engine's top move in the position before this ply
    ("best_line", "VARCHAR(255)"),        # its principal variation, space-separated SAN
    ("alt_move_san", "VARCHAR(16)"),      # engine's second choice
]

_S2_MOVE_EXTRA_COLS = [
    ("is_player", "BOOLEAN DEFAULT TRUE"),
    ("clock_sec", "FLOAT"),
    ("alt_eval_cp", "INT"),
    ("best_move_san", "VARCHAR(16)"),
    ("best_line", "VARCHAR(255)"),
    ("alt_move_san", "VARCHAR(16)"),
]


def ensure_schema(conn: Any, backend: BackendType | None = None) -> None:
    """Ensure core tables and any evolved columns exist for Postgres or SingleStore."""
    active = backend or get_backend()
    with conn.cursor() as cur:
        if active == "singlestore":
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    game_id VARCHAR(64) NOT NULL,
                    url TEXT NOT NULL,
                    played_at DATETIME(6) NOT NULL,
                    hour_of_day SMALLINT NOT NULL,
                    day_of_week SMALLINT NOT NULL,
                    time_class VARCHAR(16) NOT NULL,
                    time_control VARCHAR(32) NOT NULL,
                    player_color VARCHAR(5) NOT NULL,
                    player_rating INT,
                    opponent_rating INT,
                    result VARCHAR(10) NOT NULL,
                    termination VARCHAR(32),
                    win_termination VARCHAR(32),
                    eco_code VARCHAR(8),
                    opening_name TEXT,
                    api_accuracy FLOAT,
                    computed_accuracy FLOAT,
                    opp_api_accuracy FLOAT,
                    opp_computed_accuracy FLOAT,
                    caps_accuracy FLOAT,
                    opp_caps_accuracy FLOAT,
                    loss_cause VARCHAR(32),
                    win_cause VARCHAR(32),
                    game_flow VARCHAR(32),
                    end_phase VARCHAR(16),
                    endgame_entry_state VARCHAR(16),
                    total_moves INT,
                    pgn_raw LONGTEXT,
                    analyzed BOOLEAN DEFAULT FALSE,
                    PRIMARY KEY (game_id),
                    SHARD KEY (game_id),
                    SORT KEY (played_at DESC, time_class, player_color)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS moves (
                    game_id VARCHAR(64) NOT NULL,
                    ply INT NOT NULL,
                    move_san VARCHAR(16) NOT NULL,
                    phase VARCHAR(12) NOT NULL,
                    eval_cp INT,
                    win_pct_drop FLOAT,
                    classification VARCHAR(16),
                    time_spent_sec FLOAT,
                    is_player BOOLEAN DEFAULT TRUE,
                    clock_sec FLOAT,
                    alt_eval_cp INT,
                    PRIMARY KEY (game_id, ply),
                    SHARD KEY (game_id),
                    SORT KEY (game_id, ply)
                )
                """
            )
            cur.execute(
                """
                SELECT TABLE_NAME, COLUMN_NAME
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME IN ('games', 'moves')
                """
            )
            existing = set()
            for row in cur.fetchall():
                if isinstance(row, dict):
                    existing.add((row["TABLE_NAME"].lower(), row["COLUMN_NAME"].lower()))
                else:
                    existing.add((str(row[0]).lower(), str(row[1]).lower()))

            for col_name, col_type in _S2_GAME_EXTRA_COLS:
                if ("games", col_name.lower()) not in existing:
                    cur.execute(f"ALTER TABLE games ADD COLUMN {col_name} {col_type}")
            for col_name, col_type in _S2_MOVE_EXTRA_COLS:
                if ("moves", col_name.lower()) not in existing:
                    cur.execute(f"ALTER TABLE moves ADD COLUMN {col_name} {col_type}")
        else:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    game_id VARCHAR(64) PRIMARY KEY,
                    url TEXT NOT NULL,
                    played_at TIMESTAMPTZ NOT NULL,
                    hour_of_day SMALLINT NOT NULL,
                    day_of_week SMALLINT NOT NULL,
                    time_class VARCHAR(16) NOT NULL,
                    time_control VARCHAR(32) NOT NULL,
                    player_color VARCHAR(5) NOT NULL,
                    player_rating INTEGER,
                    opponent_rating INTEGER,
                    result VARCHAR(10) NOT NULL,
                    termination VARCHAR(32),
                    win_termination VARCHAR(32),
                    eco_code VARCHAR(8),
                    opening_name TEXT,
                    api_accuracy REAL,
                    computed_accuracy REAL,
                    opp_api_accuracy REAL,
                    opp_computed_accuracy REAL,
                    caps_accuracy REAL,
                    opp_caps_accuracy REAL,
                    loss_cause VARCHAR(32),
                    win_cause VARCHAR(32),
                    game_flow VARCHAR(32),
                    end_phase VARCHAR(16),
                    endgame_entry_state VARCHAR(16),
                    total_moves INTEGER,
                    pgn_raw TEXT,
                    analyzed BOOLEAN DEFAULT FALSE
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS moves (
                    game_id VARCHAR(64) REFERENCES games(game_id) ON DELETE CASCADE,
                    ply INTEGER NOT NULL,
                    move_san VARCHAR(16) NOT NULL,
                    phase VARCHAR(12) NOT NULL,
                    eval_cp INTEGER,
                    win_pct_drop REAL,
                    classification VARCHAR(16),
                    time_spent_sec REAL,
                    is_player BOOLEAN DEFAULT TRUE,
                    clock_sec REAL,
                    alt_eval_cp INTEGER,
                    PRIMARY KEY (game_id, ply)
                )
                """
            )
            for col_name, col_type in _PG_GAME_EXTRA_COLS:
                cur.execute(f"ALTER TABLE games ADD COLUMN IF NOT EXISTS {col_name} {col_type};")
            for col_name, col_type in _PG_MOVE_EXTRA_COLS:
                cur.execute(f"ALTER TABLE moves ADD COLUMN IF NOT EXISTS {col_name} {col_type};")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_played_at ON games(played_at);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_opening ON games(player_color, eco_code);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_hour ON games(hour_of_day);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_loss_cause ON games(loss_cause);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_win_cause ON games(win_cause);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_games_game_flow ON games(game_flow);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_moves_classification ON moves(classification, phase, is_player);")
    conn.commit()
