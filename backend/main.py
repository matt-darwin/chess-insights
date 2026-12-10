from datetime import datetime, timedelta, timezone
import hmac
import inspect
import math
import os
import re
import threading
import time
import uuid
from contextvars import ContextVar
from typing import Optional
import chess
import chess.pgn
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from dotenv import load_dotenv

try:
    from . import ai, auth, brilliance, db, jobs, lines, pgn_export, sessions, variations
    from .brilliance import compute_pgn_sacrifice_plies, is_brilliant_sacrifice_move
except ImportError:
    import ai
    import auth
    import brilliance
    import db
    import jobs
    import lines
    import pgn_export
    import sessions
    import variations
    from brilliance import compute_pgn_sacrifice_plies, is_brilliant_sacrifice_move

load_dotenv()

DB_BACKEND = db.get_backend()
DB_DSN = db.get_dsn(backend=DB_BACKEND)

app = FastAPI(title="Chess Insights API")

# Insights payloads are large (all opening families + variants): compress them.
app.add_middleware(GZipMiddleware, minimum_size=1024)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------------------------------------------------------
# Rated / unrated: a global filter. Every request may carry ?rated=rated|all|unrated
# (default rated); build_filters applies it, so all stats exclude unrated games unless
# asked. A pure ASGI middleware (not BaseHTTPMiddleware) so the value reaches the
# threadpool where the endpoints run.
# ------------------------------------------------------------------------------
RATED_MODES = ("rated", "all", "unrated")
RATED_ONLY_SQL = "COALESCE(g.rated, 1) = 1"  # NULL = not yet known: treated as rated
_rated_mode: ContextVar[str] = ContextVar("rated_mode", default="rated")


def rated_mode(value: Optional[str] = None) -> str:
    value = (value or _rated_mode.get() or "rated").lower()
    return value if value in RATED_MODES else "rated"


def rated_clause(mode: Optional[str] = None) -> Optional[str]:
    mode = rated_mode(mode)
    if mode == "rated":
        return RATED_ONLY_SQL
    if mode == "unrated":
        return "g.rated = 0"
    return None


class RatedScopeMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from urllib.parse import parse_qs
        qs = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        token = _rated_mode.set(rated_mode((qs.get("rated") or ["rated"])[0]))
        try:
            return await self.app(scope, receive, send)
        finally:
            _rated_mode.reset(token)


app.add_middleware(RatedScopeMiddleware)


@app.middleware("http")
async def iap_auth(request: Request, call_next):
    """With AUTH_MODE=iap, every request must carry a valid IAP identity (see auth.py)."""
    request.state.user_email = None
    if auth.iap_enabled() and request.url.path not in auth.PUBLIC_PATHS:
        try:
            request.state.user_email = auth.verify_iap_jwt(request.headers.get(auth.IAP_JWT_HEADER))
        except auth.AuthError as exc:
            return JSONResponse(status_code=401, content={"detail": str(exc)})
    return await call_next(request)

KNOWN_OPENING_FAMILIES = [
    ("Caro Kann", "Caro-Kann"),
    ("Caro-Kann", "Caro-Kann"),
    ("Sicilian", "Sicilian"),
    ("French", "French"),
    ("Ruy Lopez", "Ruy Lopez"),
    ("Spanish", "Ruy Lopez"),
    ("Italian", "Italian"),
    ("Giuoco Piano", "Italian"),
    ("Two Knights", "Italian"),
    ("Evans Gambit", "Italian"),
    ("Hungarian Defense", "Italian"),
    ("Scotch", "Scotch"),
    ("Petrov", "Petrov"),
    ("Russian Game", "Petrov"),
    ("Philidor", "Philidor"),
    ("Vienna", "Vienna"),
    ("King's Gambit", "King's Gambit"),
    ("Kings Gambit", "King's Gambit"),
    ("Scandinavian", "Scandinavian"),
    ("Center Counter", "Scandinavian"),
    ("Alekhine", "Alekhine"),
    ("Pirc", "Pirc"),
    ("Modern Defense", "Modern"),
    ("Robatsch", "Modern"),
    ("Queen's Gambit", "Queen's Gambit"),
    ("Queens Gambit", "Queen's Gambit"),
    ("Semi Slav", "Slav"),
    ("Semi-Slav", "Slav"),
    ("Slav", "Slav"),
    ("London", "London"),
    ("Colle", "Colle"),
    ("Torre Attack", "Torre"),
    ("Trompowsky", "Trompowsky"),
    ("Catalan", "Catalan"),
    ("King's Indian", "King's Indian"),
    ("Kings Indian", "King's Indian"),
    ("Nimzo Indian", "Nimzo-Indian"),
    ("Nimzo-Indian", "Nimzo-Indian"),
    ("Queen's Indian", "Queen's Indian"),
    ("Queens Indian", "Queen's Indian"),
    ("Bogo Indian", "Bogo-Indian"),
    ("Bogo-Indian", "Bogo-Indian"),
    ("Old Indian", "Old Indian"),
    ("Grunfeld", "Grünfeld"),
    ("Grünfeld", "Grünfeld"),
    ("Benko", "Benoni"),
    ("Benoni", "Benoni"),
    ("Dutch", "Dutch"),
    ("English", "English"),
    ("Reti", "Réti"),
    ("Réti", "Réti"),
    ("Bird", "Bird"),
    ("Nimzowitsch Larsen", "Nimzowitsch-Larsen"),
    ("Nimzo Larsen", "Nimzowitsch-Larsen"),
    ("Larsen", "Nimzowitsch-Larsen"),
    ("Four Knights", "Four Knights"),
    ("Three Knights", "Three Knights"),
    ("Bishop's Opening", "Bishop's Opening"),
    ("Bishops Opening", "Bishop's Opening"),
    ("Ponziani", "Ponziani"),
    ("Danish Gambit", "Danish Gambit"),
    ("Center Game", "Center Game"),
    ("Alapin", "Sicilian"),
    ("Closed Sicilian", "Sicilian"),
    ("Smith Morra", "Sicilian"),
    ("Grand Prix", "Sicilian"),
    ("Queen's Pawn", "Queen's Pawn"),
    ("Queens Pawn", "Queen's Pawn"),
    ("King's Pawn", "King's Pawn"),
    ("Kings Pawn", "King's Pawn"),
]


def extract_opening_family(opening_name: str, eco_code: str = "") -> str:
    if not opening_name or opening_name == "Unknown":
        return "Other / Unknown"
    lower_name = opening_name.lower()
    for prefix, canonical in KNOWN_OPENING_FAMILIES:
        if prefix.lower() in lower_name:
            return canonical

    # Condense any remaining opening name to its root family by stripping common suffixes & qualifiers
    cleaned = re.split(
        r"\b(?:Defense|Defence|Opening|Game|Variation|Attack|Gambit|System|Line|Accepted|Declined|Classical|Modern|Exchange|Advance|Main|Delayed|Accelerated|Countergambit)\b",
        opening_name,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip(" :-,")
    words = cleaned.split()
    if words:
        return " ".join(words[:2]).title()
    return opening_name.split()[0].title()


PLAYER_LICHESS_EXPR = "COALESCE(g.computed_accuracy, g.api_accuracy)"
OPP_LICHESS_EXPR = "COALESCE(g.opp_computed_accuracy, g.opp_api_accuracy)"

PLAYER_CHESSCOM_EXPR = """COALESCE(
    g.api_accuracy,
    g.caps_accuracy,
    gms.player_caps_acc,
    g.computed_accuracy
)"""

OPP_CHESSCOM_EXPR = """COALESCE(
    g.opp_api_accuracy,
    g.opp_caps_accuracy,
    gms.opp_caps_acc,
    g.opp_computed_accuracy
)"""

PLAYER_ACC_EXPR = PLAYER_CHESSCOM_EXPR
OPP_ACC_EXPR = OPP_CHESSCOM_EXPR
ACC_DIFF_EXPR = f"({PLAYER_ACC_EXPR} - {OPP_ACC_EXPR})"


def build_game_move_stats_sql(game_id_filter: str = "", scope_sql: str = "") -> str:
    """
    Pre-aggregate move-level signals per game_id in a single pass.
    Avoids correlated subqueries with LIMIT 1 or nested LAG() so queries
    execute cleanly and co-located on both PostgreSQL and SingleStore.

    scope_sql: optional parameter-free condition on `mv` restricting which games are
    aggregated (e.g. a date window). Callers must ensure it covers every game their
    outer query can select, since the result is LEFT JOINed per game.
    """
    if game_id_filter:
        where_mv = f"WHERE mv.game_id = {game_id_filter}"
    elif scope_sql:
        where_mv = f"WHERE {scope_sql}"
    else:
        where_mv = ""
    return f"""
    SELECT
        m.game_id,
        MAX(m.ply) AS max_ply,
        COUNT(*) AS move_count,
        MAX(CASE WHEN m.is_player = FALSE THEN 1 ELSE 0 END) AS has_opp_moves,
        AVG(CASE WHEN m.is_player = TRUE AND m.ply > 8 THEN GREATEST(0.0, LEAST(100.0, 101.5 * EXP(-0.068 * GREATEST(0.0, COALESCE(m.win_pct_drop, 0.0))) - 1.5)) END) AS player_caps_acc,
        AVG(CASE WHEN m.is_player = FALSE AND m.ply > 8 THEN GREATEST(0.0, LEAST(100.0, 101.5 * EXP(-0.068 * GREATEST(0.0, COALESCE(m.win_pct_drop, 0.0))) - 1.5)) END) AS opp_caps_acc,
        MAX(CASE WHEN m.is_player = TRUE AND m.win_pct_drop > 25.0 AND m.eval_cp > -350 THEN 1 ELSE 0 END) AS has_player_blunder,
        MAX(CASE WHEN m.is_player = TRUE AND m.win_pct_drop > 12.0 AND m.eval_cp > -350 THEN 1 ELSE 0 END) AS has_player_mistake,
        MAX(CASE WHEN m.is_player = FALSE AND m.win_pct_drop > 25.0 AND m.eval_cp < 350 THEN 1 ELSE 0 END) AS has_opp_blunder,
        MAX(CASE WHEN m.is_player = FALSE AND m.win_pct_drop > 12.0 AND m.eval_cp < 350 THEN 1 ELSE 0 END) AS has_opp_mistake,
        MAX(CASE WHEN m.is_player = TRUE AND m.prev_player_eval < 300 AND (m.eval_cp - m.prev_player_eval) >= 220 THEN 1 ELSE 0 END) AS has_legacy_opp_blunder,
        MAX(CASE WHEN m.is_player = TRUE AND m.prev_player_eval < 300 AND (m.eval_cp - m.prev_player_eval) >= 110 THEN 1 ELSE 0 END) AS has_legacy_opp_mistake,
        MIN(m.eval_cp) AS min_eval_cp,
        MAX(m.eval_cp) AS max_eval_cp,
        MAX(CASE WHEN m.first_lead_ply IS NOT NULL AND m.ply > m.first_lead_ply AND m.eval_cp < 40 THEN 1 ELSE 0 END) AS has_post_lead_dip,
        MAX(m.first_dev_ply) AS first_dev_ply,
        MAX(CASE WHEN m.ply = m.first_dev_ply THEN CASE WHEN m.is_player = TRUE THEN 1 ELSE 0 END END) AS first_dev_is_player,
        SUM(CASE WHEN m.is_player = TRUE AND m.ply <= (
            CASE
                WHEN m.first_dev_ply IS NOT NULL THEN GREATEST(0, m.first_dev_ply - 1)
                ELSE LEAST(COALESCE(m.max_ply, 0), 12)
            END
        ) THEN 1 ELSE 0 END) AS my_book_moves,
        MAX(CASE WHEN m.ply = m.max_ply THEN m.phase END) AS end_phase,
        MAX(CASE WHEN m.phase = 'endgame' THEN 1 ELSE 0 END) AS has_endgame,
        MAX(CASE WHEN m.ply = m.first_endgame_ply THEN m.eval_cp END) AS endgame_entry_eval
    FROM (
        SELECT
            mv.game_id,
            mv.ply,
            mv.phase,
            mv.eval_cp,
            mv.win_pct_drop,
            mv.is_player,
            -- Equivalent to LAG(eval_cp, 1, 20): SingleStore's LAG has no default argument.
            -- (COALESCE would also replace NULL evals from skipped opening plies.)
            CASE
                WHEN ROW_NUMBER() OVER (
                    PARTITION BY mv.game_id
                    ORDER BY CASE WHEN mv.is_player = TRUE THEN 0 ELSE 1 END, mv.ply
                ) = 1 THEN 20
                ELSE LAG(mv.eval_cp, 1) OVER (
                    PARTITION BY mv.game_id
                    ORDER BY CASE WHEN mv.is_player = TRUE THEN 0 ELSE 1 END, mv.ply
                )
            END AS prev_player_eval,
            MIN(CASE
                WHEN mv.classification IN ('inaccuracy', 'mistake', 'blunder', 'miss')
                  OR COALESCE(mv.win_pct_drop, 0) > 3.5
                THEN mv.ply
            END) OVER (PARTITION BY mv.game_id) AS first_dev_ply,
            MAX(mv.ply) OVER (PARTITION BY mv.game_id) AS max_ply,
            MIN(CASE WHEN mv.eval_cp >= 160 THEN mv.ply END) OVER (PARTITION BY mv.game_id) AS first_lead_ply,
            MIN(CASE WHEN mv.phase = 'endgame' THEN mv.ply END) OVER (PARTITION BY mv.game_id) AS first_endgame_ply
        FROM moves mv
        {where_mv}
    ) m
    GROUP BY m.game_id
    """


GAME_MOVE_STATS_SQL = build_game_move_stats_sql()

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def scoped_game_move_stats_sql(days: Optional[int], start_date: Optional[str], end_date: Optional[str]) -> str:
    """Move stats limited to games in the date window (plus a day of slack either side).

    Aggregating only those games instead of all ~1.4M moves makes date-filtered dashboards
    much faster. Literals are computed here (never taken from user input), so the SQL stays
    parameter-free. Falls back to the unscoped version when no usable date filter is set.
    """
    conds = []
    if days and days > 0:
        cutoff = datetime.now(timezone.utc) - timedelta(days=int(days) + 1)
        conds.append(f"gs.played_at >= '{cutoff:%Y-%m-%d %H:%M:%S}'")
    else:
        if start_date and _ISO_DATE.match(start_date):
            start = datetime.strptime(start_date, "%Y-%m-%d") - timedelta(days=1)
            conds.append(f"gs.played_at >= '{start:%Y-%m-%d}'")
        if end_date and _ISO_DATE.match(end_date):
            end = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=2)
            conds.append(f"gs.played_at < '{end:%Y-%m-%d}'")
    if not conds:
        return GAME_MOVE_STATS_SQL
    return build_game_move_stats_sql(
        scope_sql=f"mv.game_id IN (SELECT gs.game_id FROM games gs WHERE {' AND '.join(conds)})"
    )


def resolve_acc_exprs(accuracy_scale: Optional[str] = "chesscom") -> tuple[str, str, str]:
    if (accuracy_scale or "").lower() == "lichess":
        p_expr = PLAYER_LICHESS_EXPR
        o_expr = OPP_LICHESS_EXPR
    else:
        p_expr = PLAYER_CHESSCOM_EXPR
        o_expr = OPP_CHESSCOM_EXPR
    return p_expr, o_expr, f"({p_expr} - {o_expr})"


# Dynamic SQL expression for loss cause (turning-point aware: ignores garbage-time errors when already dead lost)
LOSS_CAUSE_EXPR = """
COALESCE(
    g.loss_cause,
    CASE
        WHEN g.result != 'loss' THEN NULL
        WHEN COALESCE(gms.has_player_blunder, 0) = 1 THEN 'blunder'
        WHEN COALESCE(gms.has_player_mistake, 0) = 1 THEN 'mistake'
        WHEN g.termination = 'timeout' THEN 'timeout_clean'
        WHEN g.analyzed = TRUE THEN 'outplayed'
        ELSE 'unanalyzed'
    END
)
"""

# Dynamic SQL expression for win cause (works both when opponent moves are stored AND on legacy player-only move rows via eval_cp jumps)
WIN_CAUSE_EXPR = f"""
COALESCE(
    g.win_cause,
    CASE
        WHEN g.result != 'win' THEN NULL
        WHEN COALESCE(gms.has_opp_blunder, 0) = 1 THEN 'opp_blunder'
        WHEN COALESCE(gms.has_opp_mistake, 0) = 1 THEN 'opp_mistake'
        WHEN COALESCE(gms.has_opp_moves, 0) = 0 AND COALESCE(gms.has_legacy_opp_blunder, 0) = 1 THEN 'opp_blunder'
        WHEN COALESCE(gms.has_opp_moves, 0) = 0 AND COALESCE(gms.has_legacy_opp_mistake, 0) = 1 THEN 'opp_mistake'
        WHEN g.win_termination = 'timeout' OR {db.sql_ilike("g.pgn_raw", "'%%won on time%%'", backend=DB_BACKEND)} THEN 'opp_timeout_clean'
        WHEN g.analyzed = TRUE THEN 'outplayed'
        ELSE 'unanalyzed'
    END
)
"""

MY_BOOK_MOVES_EXPR = "COALESCE(gms.my_book_moves, 0)"

LEFT_BOOK_FIRST_EXPR = """
CASE
    WHEN COALESCE(gms.move_count, 0) = 0 THEN NULL
    WHEN gms.first_dev_ply IS NULL THEN 'neither'
    WHEN gms.first_dev_is_player = 1 THEN 'me'
    ELSE 'opponent'
END
"""

MOVE_COUNT_EXPR = f"COALESCE(g.total_moves, {db.sql_int_cast('FLOOR((gms.max_ply + 1) / 2.0)', backend=DB_BACKEND)})"

GAME_FLOW_EXPR = """
COALESCE(
    g.game_flow,
    CASE
        WHEN g.analyzed = FALSE THEN 'unanalyzed'
        WHEN g.result = 'win' AND gms.min_eval_cp <= -160 THEN 'comeback_win'
        WHEN g.result = 'win' AND gms.max_eval_cp >= 160 AND COALESCE(gms.has_post_lead_dip, 0) = 0 THEN 'wire_to_wire_win'
        WHEN g.result = 'win' AND gms.max_eval_cp >= 160 THEN 'wild_seesaw'
        WHEN g.result = 'loss' AND gms.max_eval_cp >= 160 THEN 'threw_winning_game'
        WHEN g.result = 'loss' AND gms.min_eval_cp <= -160 THEN 'crushed_from_start'
        WHEN g.result = 'draw' AND gms.max_eval_cp >= 160 AND gms.min_eval_cp <= -160 THEN 'wild_seesaw'
        WHEN g.result = 'draw' AND gms.max_eval_cp >= 200 THEN 'threw_winning_game'
        WHEN g.result = 'draw' AND gms.min_eval_cp <= -200 THEN 'comeback_win'
        ELSE 'close_grind'
    END
)
"""

WIN_TERM_EXPR = f"""
COALESCE(
    g.win_termination,
    CASE
        WHEN g.result != 'win' THEN NULL
        WHEN {db.sql_ilike("g.pgn_raw", "'%%won by checkmate%%'", backend=DB_BACKEND)} THEN 'checkmated'
        WHEN {db.sql_ilike("g.pgn_raw", "'%%won by resignation%%'", backend=DB_BACKEND)} THEN 'resigned'
        WHEN {db.sql_ilike("g.pgn_raw", "'%%won on time%%'", backend=DB_BACKEND)} THEN 'timeout'
        WHEN {db.sql_ilike("g.pgn_raw", "'%%game abandoned%%'", backend=DB_BACKEND)} THEN 'abandoned'
        ELSE 'other'
    END
)
"""

END_PHASE_EXPR = """
COALESCE(
    g.end_phase,
    gms.end_phase,
    CASE WHEN g.analyzed = TRUE THEN 'middlegame' ELSE NULL END
)
"""

ENDGAME_ENTRY_EXPR = """
COALESCE(
    g.endgame_entry_state,
    CASE
        WHEN g.analyzed = FALSE AND COALESCE(gms.move_count, 0) = 0 THEN NULL
        WHEN COALESCE(gms.has_endgame, 0) = 0 THEN 'not_reached'
        WHEN gms.endgame_entry_eval >= 100 THEN 'winning'
        WHEN gms.endgame_entry_eval <= -100 THEN 'behind'
        ELSE 'level'
    END
)
"""


def ensure_schema_columns():
    try:
        with db.connect(dict_rows=False, backend=DB_BACKEND) as conn:
            db.ensure_schema(conn, backend=DB_BACKEND)
    except Exception as e:
        print(f"Schema migration check warning: {e}")


@app.on_event("startup")
def on_startup():
    # Schema checks only. Data tasks (sync / reclassification) are triggered explicitly
    # from the Data page and executed by the worker, never automatically on API boot.
    def _init_schema():
        try:
            db.wait_for_db(max_wait_sec=60, backend=DB_BACKEND)
        except Exception as e:
            print(f"Database startup wait warning: {e}")
            return
        ensure_schema_columns()
        try:
            with db.connect(dict_rows=False, backend=DB_BACKEND) as conn:
                jobs.ensure_runs_table(conn, DB_BACKEND)
        except Exception as e:
            print(f"sync_runs table check warning: {e}")
        # One-off fill of the derived games.started_at column (from each PGN's header) for
        # games stored before it existed; new games get it at sync time. Cheap when done.
        try:
            with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
                sessions.backfill_started_at(conn, DB_BACKEND)
        except Exception as e:
            print(f"started_at backfill warning: {e}")

    threading.Thread(target=_init_schema, daemon=True).start()


# ------------------------------------------------------------------------------
# Admin: data sync & reclassification runs (see backend/jobs.py)
# ------------------------------------------------------------------------------
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()


def _can_admin(request: Request, token: Optional[str]) -> bool:
    if auth.iap_enabled():
        return auth.is_admin(request.state.user_email)
    if ADMIN_TOKEN:
        return hmac.compare_digest((token or "").encode(), ADMIN_TOKEN.encode())
    return True


def _require_admin(request: Request, token: Optional[str], action: str = "start or cancel runs") -> None:
    if _can_admin(request, token):
        return
    if auth.iap_enabled():
        raise HTTPException(status_code=403, detail=f"Only admins can {action}")
    raise HTTPException(status_code=401, detail="Admin token required")


class RunRequest(BaseModel):
    task: str
    mode: Optional[str] = None


@app.get("/api/admin/status")
def admin_status(request: Request, x_admin_token: Optional[str] = Header(None)):
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        jobs.ensure_runs_table(conn, DB_BACKEND)
        active = jobs.active_run(conn, DB_BACKEND)
        runs = jobs.list_runs(conn, limit=20)
    return {
        "auth_mode": auth.AUTH_MODE,
        "user_email": request.state.user_email,
        # Token entry box on the Data page: only for token mode (not IAP).
        "auth_required": bool(ADMIN_TOKEN) and not auth.iap_enabled(),
        "can_admin": _can_admin(request, x_admin_token),
        "runner": jobs.job_runner(),
        "sync_modes": [
            {"id": k, "label": v["label"], "default": k == jobs.DEFAULT_SYNC_MODE}
            for k, v in jobs.SYNC_MODES.items()
        ],
        "active_run": active,
        "runs": runs,
    }


@app.post("/api/admin/runs", status_code=202)
def start_run(req: RunRequest, request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token)
    if req.task == jobs.TASK_SYNC:
        mode = req.mode or jobs.DEFAULT_SYNC_MODE
        if mode not in jobs.SYNC_MODES:
            raise HTTPException(status_code=400, detail=f"Unknown sync mode '{mode}'")
    elif req.task in (jobs.TASK_RECLASSIFY, jobs.TASK_REANALYZE):
        mode = None
    else:
        raise HTTPException(status_code=400, detail=f"Unknown task '{req.task}'")

    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        jobs.ensure_runs_table(conn, DB_BACKEND)
        active = jobs.active_run(conn, DB_BACKEND)
        if active:
            raise HTTPException(
                status_code=409,
                detail=f"A {active['task']} run is already {active['status']}; wait for it to finish.",
            )
        run_id = jobs.create_run(
            conn, DB_BACKEND, req.task, mode, source="ui", requested_by=request.state.user_email
        )
        try:
            jobs.dispatch(run_id)
        except Exception as e:
            jobs.finish_run(conn, DB_BACKEND, run_id, jobs.STATUS_FAILED, f"Could not start worker: {e}")
            raise HTTPException(status_code=502, detail=str(e))
        return jobs.get_run(conn, run_id)


@app.post("/api/admin/runs/{run_id}/cancel")
def cancel_run(run_id: str, request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token)
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        if not jobs.cancel_queued_run(conn, DB_BACKEND, run_id):
            raise HTTPException(status_code=409, detail="Only queued runs can be cancelled")
        return jobs.get_run(conn, run_id)


def apply_accuracy_bucket(clauses: list, params: list, expr: str, bucket: Optional[str]):
    if not bucket or bucket == "all":
        return
    if bucket == "<50":
        clauses.append(f"{expr} IS NOT NULL AND {expr} < 50")
    elif bucket == "50-60":
        clauses.append(f"{expr} >= 50 AND {expr} < 60")
    elif bucket == "<60":
        clauses.append(f"{expr} IS NOT NULL AND {expr} < 60")
    elif bucket == "60-70":
        clauses.append(f"{expr} >= 60 AND {expr} < 70")
    elif bucket == "70-80":
        clauses.append(f"{expr} >= 70 AND {expr} < 80")
    elif bucket == "80-90":
        clauses.append(f"{expr} >= 80 AND {expr} < 90")
    elif bucket in ("90+", "90-100"):
        clauses.append(f"{expr} >= 90")


def apply_diff_bucket(clauses: list, params: list, bucket: Optional[str], diff_expr: str = ACC_DIFF_EXPR):
    if not bucket or bucket == "all":
        return
    if bucket == "<-10":
        clauses.append(f"{diff_expr} IS NOT NULL AND {diff_expr} < -10")
    elif bucket == "-10_to_-3":
        clauses.append(f"{diff_expr} >= -10 AND {diff_expr} < -3")
    elif bucket == "-3_to_+3":
        clauses.append(f"{diff_expr} >= -3 AND {diff_expr} <= 3")
    elif bucket == "+3_to_+10":
        clauses.append(f"{diff_expr} > 3 AND {diff_expr} <= 10")
    elif bucket == ">+10":
        clauses.append(f"{diff_expr} > 10")




def apply_move_bucket(clauses: list, params: list, bucket: Optional[str]):
    if not bucket or bucket == "all":
        return
    if bucket == "<20":
        clauses.append(f"{MOVE_COUNT_EXPR} IS NOT NULL AND {MOVE_COUNT_EXPR} < 20")
    elif bucket == "20-30":
        clauses.append(f"{MOVE_COUNT_EXPR} >= 20 AND {MOVE_COUNT_EXPR} < 30")
    elif bucket == "30-40":
        clauses.append(f"{MOVE_COUNT_EXPR} >= 30 AND {MOVE_COUNT_EXPR} < 40")
    elif bucket == "40-50":
        clauses.append(f"{MOVE_COUNT_EXPR} >= 40 AND {MOVE_COUNT_EXPR} < 50")
    elif bucket == "50-60":
        clauses.append(f"{MOVE_COUNT_EXPR} >= 50 AND {MOVE_COUNT_EXPR} < 60")
    elif bucket == "60+":
        clauses.append(f"{MOVE_COUNT_EXPR} >= 60")


def build_filters(
    time_class: Optional[str],
    color: Optional[str],
    days: Optional[int],
    start_date: Optional[str],
    end_date: Optional[str],
    eco_code: Optional[str] = None,
    opening_family: Optional[str] = None,
    opening_name: Optional[str] = None,
    my_acc_bucket: Optional[str] = None,
    opp_acc_bucket: Optional[str] = None,
    acc_diff_bucket: Optional[str] = None,
    loss_cause: Optional[str] = None,
    win_cause: Optional[str] = None,
    win_termination: Optional[str] = None,
    game_flow: Optional[str] = None,
    move_bucket: Optional[str] = None,
    accuracy_scale: Optional[str] = "chesscom",
    mistake_move_num: Optional[int] = None,
    mistake_move_san: Optional[str] = None,
    mistake_classification: Optional[str] = None,
    end_phase: Optional[str] = None,
    endgame_entry: Optional[str] = None,
    opp_rating_bucket: Optional[str] = None,
    termination: Optional[str] = None,
    rated: Optional[str] = None,
):
    """Dashboard filters -> WHERE clause on `games g`. `rated` defaults to the request's
    global rated/unrated choice (see RatedScopeMiddleware)."""
    clauses = ["1=1"]
    params = []
    rc = rated_clause(rated)
    if rc:
        clauses.append(rc)
    if time_class and time_class != "all":
        clauses.append("g.time_class = %s")
        params.append(time_class)
    if color and color != "all":
        clauses.append("g.player_color = %s")
        params.append(color)
    if start_date:
        clauses.append(f"g.played_at >= {db.sql_date_cast('%s', backend=DB_BACKEND)}")
        params.append(start_date)
    if end_date:
        clauses.append(f"g.played_at < {db.sql_date_add_one_day('%s', backend=DB_BACKEND)}")
        params.append(end_date)
    if not start_date and not end_date and days and days > 0:
        clauses.append(f"g.played_at >= {db.sql_days_ago('%s', backend=DB_BACKEND)}")
        params.append(days)
    if eco_code:
        clauses.append("g.eco_code = %s")
        params.append(eco_code)
    if opening_name and opening_name != "all":
        clauses.append("g.opening_name = %s")
        params.append(opening_name)
    elif opening_family and opening_family != "all":
        # Match every opening_name that maps to this canonical family via extract_opening_family
        family_patterns = [
            p for p, canonical in KNOWN_OPENING_FAMILIES if canonical == opening_family
        ]
        if family_patterns:
            like_clauses = " OR ".join(
                [db.sql_ilike("g.opening_name", "%s", backend=DB_BACKEND) for _ in family_patterns]
            )
            clauses.append(f"({like_clauses})")
            params.extend([f"%{pat}%" for pat in family_patterns])
        else:
            clauses.append(db.sql_ilike("g.opening_name", "%s", backend=DB_BACKEND))
            params.append(f"{opening_family}%")

    p_acc_expr, o_acc_expr, diff_acc_expr = resolve_acc_exprs(accuracy_scale)
    diff_expr = diff_acc_expr
    apply_accuracy_bucket(clauses, params, p_acc_expr, my_acc_bucket)
    apply_accuracy_bucket(clauses, params, o_acc_expr, opp_acc_bucket)
    apply_diff_bucket(clauses, params, acc_diff_bucket, diff_acc_expr)
    apply_move_bucket(clauses, params, move_bucket)

    if loss_cause and loss_cause != "all":
        clauses.append(f"{LOSS_CAUSE_EXPR} = %s")
        params.append(loss_cause)
    if win_cause and win_cause != "all":
        clauses.append(f"{WIN_CAUSE_EXPR} = %s")
        params.append(win_cause)
    if win_termination and win_termination != "all":
        clauses.append(f"{WIN_TERM_EXPR} = %s")
        params.append(win_termination)
    if termination and termination != "all":
        # How a loss or draw ended (resigned, checkmated, timeout, repetition, agreed, ...).
        # Loss and draw values don't overlap, so the value alone identifies the result.
        clauses.append("g.result <> 'win' AND g.termination = %s")
        params.append(termination)
    if game_flow and game_flow != "all":
        clauses.append(f"{GAME_FLOW_EXPR} = %s")
        params.append(game_flow)
    if end_phase and end_phase != "all":
        clauses.append(f"{END_PHASE_EXPR} = %s")
        params.append(end_phase)
    if endgame_entry and endgame_entry != "all":
        clauses.append(f"{ENDGAME_ENTRY_EXPR} = %s")
        params.append(endgame_entry)
    if opp_rating_bucket and opp_rating_bucket != "all":
        try:
            bucket_floor = int(opp_rating_bucket)
            floor_int = db.sql_int_cast("FLOOR(g.opponent_rating / 100.0)", backend=DB_BACKEND)
            clauses.append(f"g.opponent_rating IS NOT NULL AND ({floor_int} * 100) = %s")
            params.append(bucket_floor)
        except ValueError:
            pass

    if mistake_move_num is not None or mistake_move_san or (mistake_classification and mistake_classification != "all"):
        m_sub_clauses = [
            "m_flt.game_id = g.game_id",
            "m_flt.is_player = TRUE",
            "m_flt.phase = 'opening'",
        ]
        if mistake_move_num is not None:
            m_sub_clauses.append(f"{db.sql_int_cast('CEIL(m_flt.ply / 2.0)', backend=DB_BACKEND)} = %s")
            params.append(mistake_move_num)
        if mistake_move_san:
            m_sub_clauses.append("m_flt.move_san = %s")
            params.append(mistake_move_san)
        if mistake_classification and mistake_classification != "all":
            m_sub_clauses.append("m_flt.classification = %s")
            params.append(mistake_classification)
        else:
            m_sub_clauses.append("m_flt.classification IN ('inaccuracy', 'mistake', 'blunder', 'miss')")
        clauses.append(f"EXISTS (SELECT 1 FROM moves m_flt WHERE {' AND '.join(m_sub_clauses)})")

    return " AND ".join(clauses), params


@app.get("/api/health")
def health():
    return {"status": "ok", "backend": DB_BACKEND}


@app.get("/api/openings")
def list_openings_hierarchy(
    time_class: Optional[str] = Query("all"),
    color: Optional[str] = Query("all"),
    days: Optional[int] = Query(0),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
):
    where_sql, params = build_filters(
        time_class=time_class,
        color=color,
        days=days,
        start_date=start_date,
        end_date=end_date,
    )
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        with conn.cursor() as cur:
            db.execute(
                cur,
                f"""
                SELECT
                    g.eco_code,
                    g.opening_name,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct
                FROM games g
                WHERE {where_sql}
                  AND g.opening_name IS NOT NULL
                  AND g.opening_name != 'Unknown'
                GROUP BY g.eco_code, g.opening_name
                ORDER BY games DESC, g.eco_code, g.opening_name
                """,
                params,
            )
            rows = cur.fetchall()

    families_map = {}
    for r in rows:
        fam = extract_opening_family(r["opening_name"], r["eco_code"] or "")
        if fam not in families_map:
            families_map[fam] = {
                "family": fam,
                "games": 0,
                "wins_weighted": 0.0,
                "variations_map": {},
            }
        entry = families_map[fam]
        g_cnt = int(r["games"])
        w_pct = float(r["win_pct"] or 0.0)
        entry["games"] += g_cnt
        entry["wins_weighted"] += g_cnt * w_pct

        v_name = r["opening_name"]
        if v_name not in entry["variations_map"]:
            entry["variations_map"][v_name] = {
                "opening_name": v_name,
                "eco_code": r["eco_code"] or "",
                "games": 0,
                "wins_weighted": 0.0,
            }
        v_entry = entry["variations_map"][v_name]
        v_entry["games"] += g_cnt
        v_entry["wins_weighted"] += g_cnt * w_pct

    families_list = []
    for fam, entry in families_map.items():
        total_g = entry["games"] or 1
        variations = []
        for v_name, v_data in entry["variations_map"].items():
            vg = v_data["games"] or 1
            variations.append({
                "opening_name": v_data["opening_name"],
                "eco_code": v_data["eco_code"],
                "games": v_data["games"],
                "win_pct": round(v_data["wins_weighted"] / vg, 1),
            })
        variations.sort(key=lambda x: (-x["games"], x["opening_name"]))
        families_list.append({
            "family": fam,
            "games": entry["games"],
            "win_pct": round(entry["wins_weighted"] / total_g, 1),
            "variations": variations,
        })

    families_list.sort(key=lambda x: (-x["games"], x["family"]))
    return {"families": families_list}




def compute_streaks(ordered_results: list[str]) -> dict:
    longest_win = 0
    longest_loss = 0
    cur_w = 0
    cur_l = 0
    for r in ordered_results:
        if r == "win":
            cur_w += 1
            cur_l = 0
            if cur_w > longest_win:
                longest_win = cur_w
        elif r == "loss":
            cur_l += 1
            cur_w = 0
            if cur_l > longest_loss:
                longest_loss = cur_l
        else:
            cur_w = 0
            cur_l = 0

    current_type = "none"
    current_count = 0
    for r in reversed(ordered_results):
        if current_type == "none":
            if r in ("win", "loss"):
                current_type = r
                current_count = 1
            else:
                break
        elif r == current_type:
            current_count += 1
        else:
            break

    return {
        "longest_win_streak": longest_win,
        "longest_loss_streak": longest_loss,
        "current_streak_type": current_type,
        "current_streak_count": current_count,
    }


@app.get("/api/ratings-summary")
def get_ratings_summary(
    color: Optional[str] = Query("all"),
    days: Optional[int] = Query(0),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    drill_time_class: Optional[str] = Query("blitz"),
    accuracy_scale: Optional[str] = Query("chesscom"),
    recent_games: int = Query(100, ge=10, le=1000),
):
    p_acc_expr, o_acc_expr, diff_acc_expr = resolve_acc_exprs(accuracy_scale)
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        with conn.cursor() as cur:
            # Ratings only move in rated games, so this view ignores the global filter.
            color_clause = f"AND {RATED_ONLY_SQL}"
            base_params = []
            if color and color != "all":
                color_clause += " AND g.player_color = %s"
                base_params.append(color)

            db.execute(
                cur,
                f"""
                SELECT
                    t.time_class,
                    t.total_games,
                    t.wins,
                    t.draws,
                    t.losses,
                    r.player_rating AS current_rating,
                    t.peak_rating,
                    t.last_played_at
                FROM (
                    SELECT
                        g.time_class,
                        COUNT(*) AS total_games,
                        COUNT(CASE WHEN g.result = 'win' THEN 1 END) AS wins,
                        COUNT(CASE WHEN g.result = 'draw' THEN 1 END) AS draws,
                        COUNT(CASE WHEN g.result = 'loss' THEN 1 END) AS losses,
                        MAX(g.player_rating) AS peak_rating,
                        MAX(g.played_at) AS last_played_at
                    FROM games g
                    WHERE g.time_class IN ('bullet', 'blitz', 'rapid', 'daily')
                      {color_clause}
                    GROUP BY g.time_class
                ) t
                LEFT JOIN (
                    SELECT time_class, player_rating
                    FROM (
                        SELECT
                            g.time_class,
                            g.player_rating,
                            ROW_NUMBER() OVER (PARTITION BY g.time_class ORDER BY g.played_at DESC) AS rn
                        FROM games g
                        WHERE g.time_class IN ('bullet', 'blitz', 'rapid', 'daily')
                          AND g.player_rating IS NOT NULL
                          {color_clause}
                    ) ranked
                    WHERE rn = 1
                ) r ON r.time_class = t.time_class
                """,
                [*base_params, *base_params],
            )
            all_time_rows = {r["time_class"]: r for r in cur.fetchall()}

            period_where, period_params = build_filters(
                time_class="all",
                color=color,
                days=days,
                start_date=start_date,
                end_date=end_date,
                rated="rated",
            )
            db.execute(
                cur,
                f"""
                SELECT
                    g.time_class,
                    g.game_id,
                    g.played_at,
                    g.result,
                    g.player_rating,
                    {p_acc_expr} AS acc,
                    g.opening_name
                FROM games g
                LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id
                WHERE {period_where}
                  AND g.time_class IN ('bullet', 'blitz', 'rapid', 'daily')
                ORDER BY g.played_at ASC
                """,
                period_params,
            )
            period_games = cur.fetchall()

            by_tc_games = {"bullet": [], "blitz": [], "rapid": [], "daily": []}
            for g in period_games:
                tc = g["time_class"]
                if tc in by_tc_games:
                    by_tc_games[tc].append(g)

            cards = []
            for tc in ["bullet", "blitz", "rapid", "daily"]:
                at = all_time_rows.get(tc)
                p_list = by_tc_games[tc]
                rated_list = [x for x in p_list if x["player_rating"] is not None]
                start_rating = rated_list[0]["player_rating"] if rated_list else None
                end_rating = rated_list[-1]["player_rating"] if rated_list else (at["current_rating"] if at else None)
                rating_change = (
                    (end_rating - start_rating)
                    if (start_rating is not None and end_rating is not None)
                    else 0
                )
                streaks = compute_streaks([x["result"] for x in p_list])
                accs = [float(x["acc"]) for x in p_list if x["acc"] is not None]

                cards.append({
                    "time_class": tc,
                    "current_rating": at["current_rating"] if at else None,
                    "peak_rating": at["peak_rating"] if at else None,
                    "total_games": at["total_games"] if at else 0,
                    "period_games": len(p_list),
                    "period_wins": sum(1 for x in p_list if x["result"] == "win"),
                    "period_draws": sum(1 for x in p_list if x["result"] == "draw"),
                    "period_losses": sum(1 for x in p_list if x["result"] == "loss"),
                    "period_win_rate": round(100.0 * sum(1 for x in p_list if x["result"] == "win") / len(p_list), 1) if p_list else 0.0,
                    "period_avg_acc": round(sum(accs) / len(accs), 1) if accs else None,
                    "period_start_rating": start_rating,
                    "period_end_rating": end_rating,
                    "period_rating_change": rating_change,
                    "period_peak_rating": max((x["player_rating"] for x in rated_list), default=None),
                    "period_low_rating": min((x["player_rating"] for x in rated_list), default=None),
                    **streaks,
                })

            target_tc = drill_time_class if drill_time_class in by_tc_games else "blitz"
            target_games = by_tc_games[target_tc]

            daily_map = {}
            for g in target_games:
                day_key = g["played_at"].strftime("%Y-%m-%d")
                if day_key not in daily_map:
                    daily_map[day_key] = {
                        "date": day_key,
                        "rating": g["player_rating"],
                        "games": 0,
                        "wins": 0,
                        "losses": 0,
                        "draws": 0,
                    }
                d = daily_map[day_key]
                if g["player_rating"] is not None:
                    d["rating"] = g["player_rating"]
                d["games"] += 1
                if g["result"] == "win":
                    d["wins"] += 1
                elif g["result"] == "loss":
                    d["losses"] += 1
                else:
                    d["draws"] += 1

            daily_series = list(daily_map.values())

            # "Last N games" ignores the date range (keeps the colour filter).
            db.execute(
                cur,
                f"""
                SELECT g.game_id, g.played_at, g.result, g.player_rating, g.opening_name
                FROM games g
                WHERE g.time_class = %s AND g.player_rating IS NOT NULL {color_clause}
                ORDER BY g.played_at DESC, g.game_id DESC
                LIMIT %s
                """,
                [target_tc, *base_params, int(recent_games)],
            )
            recent_games_series = [
                {
                    "game_id": g["game_id"],
                    "label": g["played_at"].strftime("%m-%d %H:%M"),
                    "full_date": g["played_at"].strftime("%Y-%m-%d %H:%M"),
                    "rating": g["player_rating"],
                    "result": g["result"],
                    "opening_name": g["opening_name"],
                }
                for g in reversed(cur.fetchall())
            ]

    return {
        "cards": cards,
        "drill": {
            "time_class": target_tc,
            "daily_series": daily_series,
            "recent_games": recent_games_series,
        },
    }




def _compute_insights_payload(
    conn,
    time_class: Optional[str],
    color: Optional[str],
    days: Optional[int],
    start_date: Optional[str],
    end_date: Optional[str],
    eco_code: Optional[str],
    opening_family: Optional[str],
    opening_name: Optional[str],
    my_acc_bucket: Optional[str],
    opp_acc_bucket: Optional[str],
    acc_diff_bucket: Optional[str],
    loss_cause: Optional[str],
    win_cause: Optional[str],
    win_termination: Optional[str],
    game_flow: Optional[str],
    move_bucket: Optional[str],
    accuracy_scale: Optional[str],
    mistake_move_num: Optional[int],
    mistake_move_san: Optional[str],
    mistake_classification: Optional[str],
    end_phase: Optional[str],
    endgame_entry: Optional[str],
    opp_rating_bucket: Optional[str],
    trend_granularity: Optional[str],
    trend_games: int = 100,
    termination: Optional[str] = None,
):
    p_acc_expr, o_acc_expr, diff_acc_expr = resolve_acc_exprs(accuracy_scale)
    diff_expr = diff_acc_expr
    # Per-game move stats restricted to the date window (the "last N games" trend, which
    # ignores dates, keeps the full GAME_MOVE_STATS_SQL).
    gms_sql = scoped_game_move_stats_sql(days, start_date, end_date)
    where_sql, params = build_filters(
        time_class,
        color,
        days,
        start_date,
        end_date,
        eco_code,
        opening_family,
        opening_name,
        my_acc_bucket,
        opp_acc_bucket,
        acc_diff_bucket,
        loss_cause,
        win_cause,
        win_termination,
        game_flow,
        move_bucket,
        accuracy_scale,
        mistake_move_num,
        mistake_move_san,
        mistake_classification,
        end_phase,
        endgame_entry,
        opp_rating_bucket,
        termination=termination,
    )
    # "Last N games" ignores the date range (keeps every other filter).
    nodate_where_sql, nodate_params = build_filters(
        time_class,
        color,
        0,
        None,
        None,
        eco_code,
        opening_family,
        opening_name,
        my_acc_bucket,
        opp_acc_bucket,
        acc_diff_bucket,
        loss_cause,
        win_cause,
        win_termination,
        game_flow,
        move_bucket,
        accuracy_scale,
        mistake_move_num,
        mistake_move_san,
        mistake_classification,
        end_phase,
        endgame_entry,
        opp_rating_bucket,
        termination=termination,
    )

    if True:
        with conn.cursor() as cur:
            # 1. Summary KPIs
            db.execute(
                cur,
                f"""
                SELECT
                    COUNT(*) AS total_games,
                    COUNT(CASE WHEN g.analyzed = TRUE THEN 1 END) AS analyzed_games,
                    {db.sql_round(f"AVG({p_acc_expr})", 1, backend=DB_BACKEND)} AS avg_accuracy,
                    {db.sql_round(f"AVG({o_acc_expr})", 1, backend=DB_BACKEND)} AS avg_opp_accuracy,
                    {db.sql_round(f"AVG({diff_expr})", 1, backend=DB_BACKEND)} AS avg_acc_diff,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_rate,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'draw' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS draw_rate,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_rate,
                    {db.sql_round(f"AVG({MOVE_COUNT_EXPR})", 1, backend=DB_BACKEND)} AS avg_moves
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                """,
                params,
            )
            summary = cur.fetchone()

            # 2. Time of Day Breakdown (0-23 UTC)
            db.execute(
                cur,
                f"""
                SELECT
                    g.hour_of_day AS hour,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    {db.sql_round(f"AVG({p_acc_expr})", 1, backend=DB_BACKEND)} AS accuracy,
                    {db.sql_round(f"AVG({o_acc_expr})", 1, backend=DB_BACKEND)} AS opp_accuracy
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                GROUP BY g.hour_of_day
                ORDER BY g.hour_of_day
                """,
                params,
            )
            by_hour = cur.fetchall()

            # 3. Openings Breakdown grouped by Opening Family (with variant drill-down list & Chess.com vs Lichess scales)
            db.execute(
                cur,
                f"""
                SELECT
                    g.player_color,
                    g.eco_code,
                    g.opening_name,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN g.result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN g.result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN g.result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    {db.sql_round(f"AVG({p_acc_expr})", 1, backend=DB_BACKEND)} AS accuracy,
                    {db.sql_round(f"AVG({o_acc_expr})", 1, backend=DB_BACKEND)} AS opp_accuracy,
                    {db.sql_round(f"AVG({diff_expr})", 1, backend=DB_BACKEND)} AS acc_diff,
                    {db.sql_round(f"AVG({PLAYER_CHESSCOM_EXPR})", 1, backend=DB_BACKEND)} AS chesscom_accuracy,
                    {db.sql_round(f"AVG({PLAYER_LICHESS_EXPR})", 1, backend=DB_BACKEND)} AS lichess_accuracy,
                    {db.sql_round(f"AVG({OPP_CHESSCOM_EXPR})", 1, backend=DB_BACKEND)} AS opp_chesscom_accuracy,
                    {db.sql_round(f"AVG({OPP_LICHESS_EXPR})", 1, backend=DB_BACKEND)} AS opp_lichess_accuracy,
                    {db.sql_round(f"AVG(({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR}))", 1, backend=DB_BACKEND)} AS chesscom_acc_diff,
                    {db.sql_round(f"AVG(({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR}))", 1, backend=DB_BACKEND)} AS lichess_acc_diff
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND g.opening_name IS NOT NULL AND g.opening_name != 'Unknown'
                GROUP BY g.player_color, g.eco_code, g.opening_name
                ORDER BY games DESC, g.player_color, g.eco_code, g.opening_name
                """,
                params,
            )
            raw_openings = cur.fetchall()

            metric_fields = (
                "accuracy",
                "opp_accuracy",
                "acc_diff",
                "chesscom_accuracy",
                "lichess_accuracy",
                "opp_chesscom_accuracy",
                "opp_lichess_accuracy",
                "chesscom_acc_diff",
                "lichess_acc_diff",
            )

            family_agg_map = {}
            for row in raw_openings:
                fam = extract_opening_family(row["opening_name"], row["eco_code"] or "")
                key = (fam, row["player_color"])
                if key not in family_agg_map:
                    entry = {
                        "opening_family": fam,
                        "player_color": row["player_color"],
                        "eco_code": row["eco_code"] or "",
                        "games": 0,
                        "wins": 0,
                        "draws": 0,
                        "losses": 0,
                        "variants": [],
                    }
                    for mf in metric_fields:
                        entry[f"_w_{mf}"] = 0.0
                        entry[f"_n_{mf}"] = 0
                    family_agg_map[key] = entry

                agg = family_agg_map[key]
                g_cnt = int(row["games"] or 0)
                agg["games"] += g_cnt
                agg["wins"] += int(row["wins"] or 0)
                agg["draws"] += int(row["draws"] or 0)
                agg["losses"] += int(row["losses"] or 0)
                if not agg["eco_code"] and row["eco_code"]:
                    agg["eco_code"] = row["eco_code"]

                var_obj = {
                    "opening_name": row["opening_name"],
                    "eco_code": row["eco_code"] or "",
                    "games": g_cnt,
                    "wins": int(row["wins"] or 0),
                    "draws": int(row["draws"] or 0),
                    "losses": int(row["losses"] or 0),
                    "win_pct": float(row["win_pct"] or 0.0),
                    "draw_pct": round(100.0 * int(row["draws"] or 0) / g_cnt, 1) if g_cnt else 0.0,
                    "loss_pct": round(100.0 * int(row["losses"] or 0) / g_cnt, 1) if g_cnt else 0.0,
                }
                for mf in metric_fields:
                    val = row.get(mf)
                    if val is not None:
                        fval = float(val)
                        agg[f"_w_{mf}"] += fval * g_cnt
                        agg[f"_n_{mf}"] += g_cnt
                        var_obj[mf] = fval
                    else:
                        var_obj[mf] = None

                agg["variants"].append(var_obj)

            openings = []
            for agg in family_agg_map.values():
                tot_g = agg["games"] or 1
                agg["win_pct"] = round(100.0 * agg["wins"] / tot_g, 1)
                agg["draw_pct"] = round(100.0 * agg["draws"] / tot_g, 1)
                agg["loss_pct"] = round(100.0 * agg["losses"] / tot_g, 1)
                for mf in metric_fields:
                    n_cnt = agg.pop(f"_n_{mf}")
                    w_sum = agg.pop(f"_w_{mf}")
                    agg[mf] = round(w_sum / n_cnt, 1) if n_cnt else None
                agg["variants"].sort(key=lambda v: (-v["games"], v["opening_name"]))
                openings.append(agg)

            # All families (no top-N cap); the dashboard sorts client-side by any column.
            openings.sort(key=lambda x: (-x["games"], x["opening_family"]))

            # 4. Move Quality by Game Phase (My Moves vs Opponent Moves)
            db.execute(
                cur,
                f"""
                SELECT
                    m.is_player,
                    m.phase,
                    m.classification,
                    COUNT(*) AS count
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                GROUP BY m.is_player, m.phase, m.classification
                """,
                params,
            )
            raw_moves = cur.fetchall()

            # 5. Accuracy, Opponent Accuracy & Rating Trend Over Time
            effective_granularity = trend_granularity or "auto"
            if effective_granularity == "auto":
                if days and 0 < days <= 60:
                    effective_granularity = "day"
                elif start_date or end_date:
                    db.execute(
                        cur,
                        f"""
                        SELECT {db.sql_epoch_diff_days('MAX(g.played_at)', 'MIN(g.played_at)', backend=DB_BACKEND)} AS span_days
                        FROM games g
                        LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                        WHERE {where_sql}
                        """,
                        params,
                    )
                    span_row = cur.fetchone()
                    span_days = span_row["span_days"] if span_row and span_row["span_days"] is not None else 0
                    effective_granularity = "day" if span_days <= 60 else "week"
                else:
                    effective_granularity = "week"

            if effective_granularity == "game":
                db.execute(
                    cur,
                    f"""
                    SELECT * FROM (
                        SELECT
                            g.game_id,
                            {db.sql_format_date('g.played_at', 'mdhm', backend=DB_BACKEND)} AS label,
                            {db.sql_format_date('g.played_at', 'ymdhm', backend=DB_BACKEND)} AS full_date,
                            g.played_at,
                            1 AS games,
                            {db.sql_round(p_acc_expr, 1, backend=DB_BACKEND)} AS accuracy,
                            {db.sql_round(o_acc_expr, 1, backend=DB_BACKEND)} AS opp_accuracy,
                            {db.sql_round(diff_expr, 1, backend=DB_BACKEND)} AS acc_diff,
                            g.player_rating AS rating,
                            g.result,
                            g.opening_name
                        FROM games g
                        LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id
                        WHERE {nodate_where_sql}
                        ORDER BY g.played_at DESC, g.game_id DESC
                        LIMIT %s
                    ) recent_games
                    ORDER BY played_at ASC
                    """,
                    list(nodate_params) + [int(trend_games)],
                )
                trends = cur.fetchall()
            else:
                trunc_unit = "day" if effective_granularity == "day" else "week"
                date_trunc_expr = (
                    f"DATE_TRUNC('{trunc_unit}', g.played_at AT TIME ZONE 'UTC')"
                    if DB_BACKEND == "postgres"
                    else f"DATE_TRUNC('{trunc_unit}', g.played_at)"
                )
                db.execute(
                    cur,
                    f"""
                    WITH bucketed AS (
                        SELECT
                            {date_trunc_expr} AS bucket_dt,
                            g.result,
                            {p_acc_expr} AS p_acc,
                            {o_acc_expr} AS o_acc,
                            {diff_expr} AS d_acc,
                            g.player_rating,
                            g.played_at
                        FROM games g
                        LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                        WHERE {where_sql}
                    ),
                    latest_ratings AS (
                        SELECT
                            bucket_dt,
                            player_rating,
                            ROW_NUMBER() OVER (PARTITION BY bucket_dt ORDER BY played_at DESC) AS rn
                        FROM bucketed
                        WHERE player_rating IS NOT NULL
                    )
                    SELECT
                        {db.sql_format_date('b.bucket_dt', 'ymd', backend=DB_BACKEND)} AS label,
                        {db.sql_format_date('b.bucket_dt', 'ymd', backend=DB_BACKEND)} AS full_date,
                        COUNT(*) AS games,
                        COUNT(CASE WHEN b.result = 'win' THEN 1 END) AS wins,
                        COUNT(CASE WHEN b.result = 'draw' THEN 1 END) AS draws,
                        COUNT(CASE WHEN b.result = 'loss' THEN 1 END) AS losses,
                        {db.sql_round('AVG(b.p_acc)', 1, backend=DB_BACKEND)} AS accuracy,
                        {db.sql_round('AVG(b.o_acc)', 1, backend=DB_BACKEND)} AS opp_accuracy,
                        {db.sql_round('AVG(b.d_acc)', 1, backend=DB_BACKEND)} AS acc_diff,
                        MAX(lr.player_rating) AS rating
                    FROM bucketed b
                    LEFT JOIN latest_ratings lr ON lr.bucket_dt = b.bucket_dt AND lr.rn = 1
                    GROUP BY b.bucket_dt
                    ORDER BY b.bucket_dt
                    """,
                    params,
                )
                trends = cur.fetchall()

            # 6. Termination Breakdown (with Win Termination details like checkmated, resigned, timeout, abandoned)
            db.execute(
                cur,
                f"""
                SELECT
                    g.result,
                    CASE
                        WHEN g.result = 'win' THEN {WIN_TERM_EXPR}
                        ELSE g.termination
                    END AS termination,
                    COUNT(*) AS count
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                GROUP BY 1, 2
                ORDER BY count DESC, 1, 2
                LIMIT 12
                """,
                params,
            )
            terminations = cur.fetchall()

            # 6b. Specific Win Outcomes Breakdown (Checkmate, Resignation, Timeout, Abandonment)
            db.execute(
                cur,
                f"""
                SELECT
                    {WIN_TERM_EXPR} AS method,
                    COUNT(*) AS count
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND g.result = 'win'
                GROUP BY method
                ORDER BY count DESC, 1
                """,
                params,
            )
            win_terminations = cur.fetchall()

            # 6c. Loss and draw outcomes (how non-wins ended: resigned, checkmated, timeout,
            # abandoned / repetition, agreed, stalemate, insufficient material, ...)
            outcome_rows = {"loss": [], "draw": []}
            db.execute(
                cur,
                f"""
                SELECT
                    g.result,
                    COALESCE(g.termination, 'other') AS method,
                    COUNT(*) AS count
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND g.result IN ('loss', 'draw')
                GROUP BY g.result, COALESCE(g.termination, 'other')
                ORDER BY count DESC, 2
                """,
                params,
            )
            for row in cur.fetchall():
                outcome_rows[row["result"]].append({"method": row["method"], "count": row["count"]})
            loss_terminations = outcome_rows["loss"]
            draw_terminations = outcome_rows["draw"]

            # 7. Loss Cause Attribution
            db.execute(
                cur,
                f"""
                SELECT
                    {LOSS_CAUSE_EXPR} AS cause,
                    COUNT(*) AS count
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND g.result = 'loss'
                GROUP BY cause
                ORDER BY count DESC, 1
                """,
                params,
            )
            loss_causes = cur.fetchall()

            # 7b. Win Cause Attribution (Opponent Blunder vs Opponent Mistake vs Outplayed vs Opponent Timeout)
            db.execute(
                cur,
                f"""
                SELECT
                    {WIN_CAUSE_EXPR} AS cause,
                    COUNT(*) AS count
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND g.result = 'win'
                GROUP BY cause
                ORDER BY count DESC, 1
                """,
                params,
            )
            win_causes = cur.fetchall()

            # 7c. Game Dynamics / Narrative Arc Breakdown
            db.execute(
                cur,
                f"""
                SELECT
                    {GAME_FLOW_EXPR} AS flow,
                    COUNT(*) AS count,
                    COUNT(CASE WHEN g.result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN g.result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN g.result = 'loss' THEN 1 END) AS losses
                FROM games g
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql} AND {GAME_FLOW_EXPR} != 'unanalyzed'
                GROUP BY flow
                ORDER BY count DESC, 1
                """,
                params,
            )
            game_flows = cur.fetchall()

            # 8. Common Mistakes & Blunders in the Opening Phase grouped by Opening Family (with variant drill-down)
            move_num_expr = db.sql_int_cast("CEIL(m.ply / 2.0)", backend=DB_BACKEND)
            db.execute(
                cur,
                f"""
                SELECT
                    g.player_color,
                    g.eco_code,
                    g.opening_name,
                    {move_num_expr} AS move_num,
                    m.move_san,
                    m.classification,
                    COUNT(*) AS occurrences,
                    {db.sql_round('AVG(m.win_pct_drop)', 1, backend=DB_BACKEND)} AS avg_win_drop,
                    ROUND(100.0 * COUNT(CASE WHEN g.result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_pct
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                  AND m.is_player = TRUE
                  AND m.phase = 'opening'
                  AND m.classification IN ('inaccuracy', 'mistake', 'blunder', 'miss')
                GROUP BY g.player_color, g.eco_code, g.opening_name, {move_num_expr}, m.move_san, m.classification
                ORDER BY occurrences DESC, g.player_color, g.eco_code, g.opening_name, move_num, m.move_san, m.classification
                """,
                params,
            )
            raw_mistakes = cur.fetchall()

            mistake_fam_map = {}
            for mrow in raw_mistakes:
                fam = extract_opening_family(mrow["opening_name"] or "", mrow["eco_code"] or "")
                mkey = (fam, mrow["player_color"], int(mrow["move_num"]), mrow["move_san"], mrow["classification"])
                if mkey not in mistake_fam_map:
                    mistake_fam_map[mkey] = {
                        "opening_family": fam,
                        "player_color": mrow["player_color"],
                        "eco_code": mrow["eco_code"] or "",
                        "move_num": int(mrow["move_num"]),
                        "move_san": mrow["move_san"],
                        "classification": mrow["classification"],
                        "occurrences": 0,
                        "_drop_w": 0.0,
                        "_loss_w": 0.0,
                        "variants": [],
                    }
                magg = mistake_fam_map[mkey]
                occ = int(mrow["occurrences"] or 0)
                drop = float(mrow["avg_win_drop"] or 0.0)
                l_pct = float(mrow["loss_pct"] or 0.0)
                magg["occurrences"] += occ
                magg["_drop_w"] += drop * occ
                magg["_loss_w"] += l_pct * occ
                magg["variants"].append({
                    "opening_name": mrow["opening_name"],
                    "eco_code": mrow["eco_code"] or "",
                    "occurrences": occ,
                    "avg_win_drop": round(drop, 1),
                    "loss_pct": round(l_pct, 1),
                })

            sev_rank = {"blunder": 1, "mistake": 2, "miss": 3, "inaccuracy": 4}
            opening_mistakes = []
            for magg in mistake_fam_map.values():
                occ_tot = magg["occurrences"] or 1
                magg["avg_win_drop"] = round(magg["_drop_w"] / occ_tot, 1)
                magg["loss_pct"] = round(magg["_loss_w"] / occ_tot, 1)
                magg["variants"].sort(key=lambda v: (-v["occurrences"], -v["avg_win_drop"], v["opening_name"]))
                del magg["_drop_w"]
                del magg["_loss_w"]
                opening_mistakes.append(magg)

            opening_mistakes.sort(
                key=lambda x: (
                    sev_rank.get(x["classification"], 9),
                    -x["occurrences"],
                    -x["avg_win_drop"],
                )
            )
            opening_mistakes = opening_mistakes[:15]

            # 9. Accuracy Differential Distribution (Buckets)
            db.execute(
                cur,
                f"""
                SELECT
                    bucket,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct
                FROM (
                    SELECT
                        g.result,
                        CASE
                            WHEN {diff_expr} < -10 THEN '<-10%%'
                            WHEN {diff_expr} >= -10 AND {diff_expr} < -3 THEN '-10%% to -3%%'
                            WHEN {diff_expr} >= -3 AND {diff_expr} <= 3 THEN '-3%% to +3%%'
                            WHEN {diff_expr} > 3 AND {diff_expr} <= 10 THEN '+3%% to +10%%'
                            WHEN {diff_expr} > 10 THEN '>+10%%'
                        END AS bucket,
                        CASE
                            WHEN {diff_expr} < -10 THEN 1
                            WHEN {diff_expr} >= -10 AND {diff_expr} < -3 THEN 2
                            WHEN {diff_expr} >= -3 AND {diff_expr} <= 3 THEN 3
                            WHEN {diff_expr} > 3 AND {diff_expr} <= 10 THEN 4
                            WHEN {diff_expr} > 10 THEN 5
                        END AS sort_order
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql} AND {diff_expr} IS NOT NULL
                ) sub
                GROUP BY bucket, sort_order
                ORDER BY sort_order
                """,
                params,
            )
            acc_diff_dist = cur.fetchall()

            # 10. 10% Accuracy Bucket Distributions (My Accuracy & Opponent Accuracy)
            def fetch_10pct_acc_buckets(acc_expr: str):
                db.execute(
                    cur,
                    f"""
                    SELECT
                        bucket,
                        filter_key,
                        COUNT(*) AS games,
                        COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                        COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                        COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                        ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct
                    FROM (
                        SELECT
                            g.result,
                            CASE
                                WHEN {acc_expr} < 50 THEN '<50%%'
                                WHEN {acc_expr} >= 50 AND {acc_expr} < 60 THEN '50-60%%'
                                WHEN {acc_expr} >= 60 AND {acc_expr} < 70 THEN '60-70%%'
                                WHEN {acc_expr} >= 70 AND {acc_expr} < 80 THEN '70-80%%'
                                WHEN {acc_expr} >= 80 AND {acc_expr} < 90 THEN '80-90%%'
                                WHEN {acc_expr} >= 90 THEN '90-100%%'
                            END AS bucket,
                            CASE
                                WHEN {acc_expr} < 50 THEN '<50'
                                WHEN {acc_expr} >= 50 AND {acc_expr} < 60 THEN '50-60'
                                WHEN {acc_expr} >= 60 AND {acc_expr} < 70 THEN '60-70'
                                WHEN {acc_expr} >= 70 AND {acc_expr} < 80 THEN '70-80'
                                WHEN {acc_expr} >= 80 AND {acc_expr} < 90 THEN '80-90'
                                WHEN {acc_expr} >= 90 THEN '90+'
                            END AS filter_key,
                            CASE
                                WHEN {acc_expr} < 50 THEN 1
                                WHEN {acc_expr} >= 50 AND {acc_expr} < 60 THEN 2
                                WHEN {acc_expr} >= 60 AND {acc_expr} < 70 THEN 3
                                WHEN {acc_expr} >= 70 AND {acc_expr} < 80 THEN 4
                                WHEN {acc_expr} >= 80 AND {acc_expr} < 90 THEN 5
                                WHEN {acc_expr} >= 90 THEN 6
                            END AS sort_order
                        FROM games g
                        LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                        WHERE {where_sql} AND {acc_expr} IS NOT NULL
                    ) sub
                    GROUP BY bucket, filter_key, sort_order
                    ORDER BY sort_order
                    """,
                    params,
                )
                return cur.fetchall()

            my_acc_dist = fetch_10pct_acc_buckets(PLAYER_ACC_EXPR)
            opp_acc_dist = fetch_10pct_acc_buckets(OPP_ACC_EXPR)

            # 11. Game Length / Move Count Bucket Distribution (<20, 20-29, 30-39, 40-49, 50-59, 60+)
            db.execute(
                cur,
                f"""
                SELECT
                    bucket,
                    filter_key,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'draw' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    {db.sql_round('AVG(player_acc)', 1, backend=DB_BACKEND)} AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        CASE
                            WHEN {MOVE_COUNT_EXPR} < 20 THEN '< 20'
                            WHEN {MOVE_COUNT_EXPR} >= 20 AND {MOVE_COUNT_EXPR} < 30 THEN '20–29'
                            WHEN {MOVE_COUNT_EXPR} >= 30 AND {MOVE_COUNT_EXPR} < 40 THEN '30–39'
                            WHEN {MOVE_COUNT_EXPR} >= 40 AND {MOVE_COUNT_EXPR} < 50 THEN '40–49'
                            WHEN {MOVE_COUNT_EXPR} >= 50 AND {MOVE_COUNT_EXPR} < 60 THEN '50–59'
                            WHEN {MOVE_COUNT_EXPR} >= 60 THEN '60+'
                        END AS bucket,
                        CASE
                            WHEN {MOVE_COUNT_EXPR} < 20 THEN '<20'
                            WHEN {MOVE_COUNT_EXPR} >= 20 AND {MOVE_COUNT_EXPR} < 30 THEN '20-30'
                            WHEN {MOVE_COUNT_EXPR} >= 30 AND {MOVE_COUNT_EXPR} < 40 THEN '30-40'
                            WHEN {MOVE_COUNT_EXPR} >= 40 AND {MOVE_COUNT_EXPR} < 50 THEN '40-50'
                            WHEN {MOVE_COUNT_EXPR} >= 50 AND {MOVE_COUNT_EXPR} < 60 THEN '50-60'
                            WHEN {MOVE_COUNT_EXPR} >= 60 THEN '60+'
                        END AS filter_key,
                        CASE
                            WHEN {MOVE_COUNT_EXPR} < 20 THEN 1
                            WHEN {MOVE_COUNT_EXPR} >= 20 AND {MOVE_COUNT_EXPR} < 30 THEN 2
                            WHEN {MOVE_COUNT_EXPR} >= 30 AND {MOVE_COUNT_EXPR} < 40 THEN 3
                            WHEN {MOVE_COUNT_EXPR} >= 40 AND {MOVE_COUNT_EXPR} < 50 THEN 4
                            WHEN {MOVE_COUNT_EXPR} >= 50 AND {MOVE_COUNT_EXPR} < 60 THEN 5
                            WHEN {MOVE_COUNT_EXPR} >= 60 THEN 6
                        END AS sort_order
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql} AND {MOVE_COUNT_EXPR} IS NOT NULL
                ) sub
                GROUP BY bucket, filter_key, sort_order
                ORDER BY sort_order
                """,
                params,
            )
            move_count_dist = cur.fetchall()

            # 12. Brilliant Sacrifice Moves in matching games
            brilliant_move_num_expr = db.sql_int_cast("CEIL(ply / 2.0)", backend=DB_BACKEND)
            db.execute(
                cur,
                f"""
                WITH recent_candidate_games AS (
                    SELECT
                        g.game_id,
                        g.played_at,
                        g.time_class,
                        g.player_color,
                        g.opening_name,
                        g.result
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql}
                      AND g.analyzed = TRUE
                      AND EXISTS (
                          SELECT 1
                          FROM moves mc
                          WHERE mc.game_id = g.game_id
                            AND mc.is_player = TRUE
                            AND mc.ply > 8
                            AND mc.classification IN ('brilliant', 'great', 'best')
                            AND COALESCE(mc.win_pct_drop, 0) <= 4.5
                      )
                    ORDER BY g.played_at DESC, g.game_id DESC
                    LIMIT 350
                ),
                ordered_moves AS (
                    SELECT
                        m.game_id,
                        m.ply,
                        m.move_san,
                        m.phase,
                        m.eval_cp,
                        m.win_pct_drop,
                        m.classification,
                        m.is_player,
                        LAG(m.eval_cp) OVER (PARTITION BY m.game_id ORDER BY m.ply) AS prev_eval_cp,
                        LEAD(m.eval_cp) OVER (PARTITION BY m.game_id ORDER BY m.ply) AS next_eval_cp,
                        cg.played_at,
                        cg.time_class,
                        cg.player_color,
                        cg.opening_name,
                        cg.result
                    FROM recent_candidate_games cg
                    JOIN moves m ON m.game_id = cg.game_id
                )
                SELECT
                    game_id,
                    ply,
                    {brilliant_move_num_expr} AS move_num,
                    move_san,
                    phase,
                    eval_cp,
                    prev_eval_cp,
                    next_eval_cp,
                    {db.sql_round('COALESCE(win_pct_drop, 0)', 1, backend=DB_BACKEND)} AS win_pct_drop,
                    classification,
                    played_at,
                    time_class,
                    player_color,
                    opening_name,
                    result
                FROM ordered_moves
                WHERE is_player = TRUE
                  AND ply > 8
                  AND classification IN ('brilliant', 'great', 'best')
                  AND COALESCE(win_pct_drop, 0) <= 4.5
                ORDER BY played_at DESC, ply ASC
                LIMIT 600
                """,
                params,
            )
            raw_brilliant_rows = cur.fetchall()
            brilliant_sacrifices = []
            if raw_brilliant_rows:
                cand_ids = list({r["game_id"] for r in raw_brilliant_rows})
                placeholders = ", ".join(["%s"] * len(cand_ids))
                db.execute(
                    cur,
                    f"SELECT game_id, pgn_raw, opponent_rating FROM games WHERE game_id IN ({placeholders})",
                    cand_ids,
                )
                pgn_by_id = {}
                opp_rating_by_id = {}
                for gr in cur.fetchall():
                    pgn_by_id[gr["game_id"]] = gr["pgn_raw"]
                    opp_rating_by_id[gr["game_id"]] = gr["opponent_rating"]
                sac_cache = {gid: compute_pgn_sacrifice_plies(pgn) for gid, pgn in pgn_by_id.items()}
                opp_name_by_id = {}
                for gid, pgn in pgn_by_id.items():
                    if not pgn:
                        continue
                    w_m = re.search(r'^\[White\s+"([^"]+)"\]', pgn, re.MULTILINE)
                    b_m = re.search(r'^\[Black\s+"([^"]+)"\]', pgn, re.MULTILINE)
                    opp_name_by_id[gid] = (w_m.group(1) if w_m else None, b_m.group(1) if b_m else None)
                for r in raw_brilliant_rows:
                    sac_map = sac_cache.get(r["game_id"], {})
                    is_true_sac = bool(sac_map.get(int(r["ply"]), False))
                    if not is_brilliant_sacrifice_move(
                        is_true_sac,
                        r.get("classification") or "",
                        r.get("win_pct_drop") or 0.0,
                        r.get("eval_cp"),
                        r.get("prev_eval_cp"),
                    ):
                        continue
                    w_name, b_name = opp_name_by_id.get(r["game_id"], (None, None))
                    r["opponent_username"] = b_name if r.get("player_color") == "white" else w_name
                    r["opponent_rating"] = opp_rating_by_id.get(r["game_id"])
                    brilliant_sacrifices.append(r)
                    if len(brilliant_sacrifices) >= 100:
                        break

            # 13. Opening Accuracy, Book Moves Before Deviation & Who Left Book First
            db.execute(
                cur,
                f"""
                SELECT
                    {db.sql_round('''AVG(
                        CASE
                            WHEN COALESCE(m.win_pct_drop, 0) <= 2 THEN 100.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 5 THEN 92.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 10 THEN 78.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 20 THEN 55.0
                            ELSE 25.0
                        END
                    )''', 1, backend=DB_BACKEND)} AS avg_opening_move_accuracy
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
                LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                  AND m.is_player = TRUE
                  AND m.phase = 'opening'
                """,
                params,
            )
            op_acc_row = cur.fetchone() or {}

            db.execute(
                cur,
                f"""
                SELECT
                    COALESCE(left_book_first, 'unknown') AS who_left_first,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    {db.sql_round('AVG(my_book_moves)', 1, backend=DB_BACKEND)} AS avg_book_moves,
                    {db.sql_round('AVG(player_acc)', 1, backend=DB_BACKEND)} AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {MY_BOOK_MOVES_EXPR} AS my_book_moves,
                        {LEFT_BOOK_FIRST_EXPR} AS left_book_first
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql}
                ) sub
                GROUP BY who_left_first
                ORDER BY games DESC, who_left_first
                """,
                params,
            )
            by_left_book = cur.fetchall()

            total_book_games = sum(int(r["games"] or 0) for r in by_left_book if r["who_left_first"] != "unknown")
            weighted_book_moves = sum(
                float(r["avg_book_moves"] or 0.0) * int(r["games"] or 0)
                for r in by_left_book
                if r["who_left_first"] != "unknown"
            )
            opening_analytics = {
                "avg_opening_accuracy": op_acc_row.get("avg_opening_move_accuracy"),
                "avg_book_moves_before_dev": round(weighted_book_moves / total_book_games, 1) if total_book_games else None,
                "by_left_book": by_left_book,
            }

    def build_phase_quality(is_player_flag: bool):
        phases = {"opening": {}, "middlegame": {}, "endgame": {}}
        for row in raw_moves:
            if bool(row["is_player"]) != is_player_flag:
                continue
            p = row["phase"]
            if p in phases:
                phases[p][row["classification"]] = row["count"]
        out = []
        for phase_name in ["opening", "middlegame", "endgame"]:
            counts = phases[phase_name]
            total = sum(counts.values()) or 1
            out.append({
                "phase": phase_name.capitalize(),
                "brilliant": round(100 * counts.get("brilliant", 0) / total, 2),
                "great": round(100 * counts.get("great", 0) / total, 1),
                "best": round(100 * counts.get("best", 0) / total, 1),
                "good": round(100 * counts.get("good", 0) / total, 1),
                "inaccuracy": round(100 * counts.get("inaccuracy", 0) / total, 1),
                "miss": round(100 * counts.get("miss", 0) / total, 1),
                "mistake": round(100 * counts.get("mistake", 0) / total, 1),
                "blunder": round(100 * counts.get("blunder", 0) / total, 1),
                "total_moves": sum(counts.values()),
            })
        return out

    move_quality = build_phase_quality(True)
    opp_move_quality = build_phase_quality(False)

    if True:
        with conn.cursor() as cur:
            # 14. Game Ending Phase Breakdown (Opening, Middlegame, Endgame)
            db.execute(
                cur,
                f"""
                SELECT
                    ep AS phase,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'draw' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    {db.sql_round('AVG(player_acc)', 1, backend=DB_BACKEND)} AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {END_PHASE_EXPR} AS ep
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql}
                ) sub
                WHERE ep IS NOT NULL
                GROUP BY ep
                ORDER BY CASE ep
                    WHEN 'opening' THEN 1
                    WHEN 'middlegame' THEN 2
                    WHEN 'endgame' THEN 3
                    ELSE 4
                END
                """,
                params,
            )
            end_phase_dist = cur.fetchall()

            # 15. Endgame Entry Evaluation State (Winning >= +1.0, Level -1.0 to +1.0, Behind <= -1.0)
            db.execute(
                cur,
                f"""
                SELECT
                    eg_state AS state,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'draw' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    {db.sql_round('AVG(player_acc)', 1, backend=DB_BACKEND)} AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {ENDGAME_ENTRY_EXPR} AS eg_state
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql}
                ) sub
                WHERE eg_state IN ('winning', 'level', 'behind')
                GROUP BY eg_state
                ORDER BY CASE eg_state
                    WHEN 'winning' THEN 1
                    WHEN 'level' THEN 2
                    WHEN 'behind' THEN 3
                    ELSE 4
                END
                """,
                params,
            )
            endgame_entry_dist = cur.fetchall()

            # 16. Win / Draw / Loss Rate by Opponent Rating Bucket (in 100s)
            floor_expr = db.sql_int_cast("FLOOR(g.opponent_rating / 100.0)", backend=DB_BACKEND)
            bucket_label_expr = db.sql_concat(
                db.sql_text_cast("bucket_floor", backend=DB_BACKEND),
                "'–'",
                db.sql_text_cast("bucket_floor + 99", backend=DB_BACKEND),
                backend=DB_BACKEND,
            )
            db.execute(
                cur,
                f"""
                SELECT
                    {db.sql_text_cast('bucket_floor', backend=DB_BACKEND)} AS filter_key,
                    {bucket_label_expr} AS bucket,
                    COUNT(*) AS games,
                    COUNT(CASE WHEN result = 'win' THEN 1 END) AS wins,
                    COUNT(CASE WHEN result = 'draw' THEN 1 END) AS draws,
                    COUNT(CASE WHEN result = 'loss' THEN 1 END) AS losses,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'win' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'draw' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(CASE WHEN result = 'loss' THEN 1 END) / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    {db.sql_round('AVG(player_acc)', 1, backend=DB_BACKEND)} AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        ({floor_expr} * 100) AS bucket_floor
                    FROM games g
                    LEFT JOIN ({gms_sql}) gms ON gms.game_id = g.game_id
                    WHERE {where_sql}
                      AND g.opponent_rating IS NOT NULL
                ) sub
                GROUP BY bucket_floor
                ORDER BY bucket_floor ASC
                """,
                params,
            )
            opp_rating_dist = cur.fetchall()

    return {
        "summary": summary,
        "by_hour": by_hour,
        "openings": openings,
        "move_quality": move_quality,
        "opp_move_quality": opp_move_quality,
        "trends": trends,
        "trend_granularity": effective_granularity,
        "trend_games": trend_games,
        "terminations": terminations,
        "win_terminations": win_terminations,
        "loss_terminations": loss_terminations,
        "draw_terminations": draw_terminations,
        "loss_causes": loss_causes,
        "win_causes": win_causes,
        "game_flows": game_flows,
        "end_phase_dist": end_phase_dist,
        "endgame_entry_dist": endgame_entry_dist,
        "opp_rating_dist": opp_rating_dist,
        "opening_mistakes": opening_mistakes,
        "acc_diff_dist": acc_diff_dist,
        "my_acc_dist": my_acc_dist,
        "opp_acc_dist": opp_acc_dist,
        "move_count_dist": move_count_dist,
        "brilliant_sacrifices": brilliant_sacrifices,
        "opening_analytics": opening_analytics,
    }


@app.get("/api/insights")
def get_insights(
    time_class: Optional[str] = Query("all"),
    color: Optional[str] = Query("all"),
    days: Optional[int] = Query(0),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    eco_code: Optional[str] = Query(None),
    opening_family: Optional[str] = Query("all"),
    opening_name: Optional[str] = Query("all"),
    my_acc_bucket: Optional[str] = Query("all"),
    opp_acc_bucket: Optional[str] = Query("all"),
    acc_diff_bucket: Optional[str] = Query("all"),
    loss_cause: Optional[str] = Query("all"),
    win_cause: Optional[str] = Query("all"),
    win_termination: Optional[str] = Query("all"),
    termination: Optional[str] = Query("all"),
    game_flow: Optional[str] = Query("all"),
    move_bucket: Optional[str] = Query("all"),
    accuracy_scale: Optional[str] = Query("chesscom"),
    mistake_move_num: Optional[int] = Query(None),
    mistake_move_san: Optional[str] = Query(None),
    mistake_classification: Optional[str] = Query("all"),
    end_phase: Optional[str] = Query("all"),
    endgame_entry: Optional[str] = Query("all"),
    opp_rating_bucket: Optional[str] = Query("all"),
    trend_granularity: Optional[str] = Query("auto"),
    trend_games: int = Query(100, ge=10, le=1000),
):
    try:
        with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
            return _compute_insights_payload(
                conn,
                time_class,
                color,
                days,
                start_date,
                end_date,
                eco_code,
                opening_family,
                opening_name,
                my_acc_bucket,
                opp_acc_bucket,
                acc_diff_bucket,
                loss_cause,
                win_cause,
                win_termination,
                game_flow,
                move_bucket,
                accuracy_scale,
                mistake_move_num,
                mistake_move_san,
                mistake_classification,
                end_phase,
                endgame_entry,
                opp_rating_bucket,
                trend_granularity,
                trend_games,
                termination=termination,
            )
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))


CLASS_ORDER = ["brilliant", "great", "best", "good", "inaccuracy", "miss", "mistake", "blunder"]
NON_ERROR_CLASSES = ("brilliant", "great", "best", "good")
CLOCK_BUCKETS = [(0, "<10s"), (1, "10–20s"), (2, "20–30s"), (3, "30–60s"), (4, "1–2 min"), (5, "2+ min")]
THINK_BUCKETS = [(0, "<2s"), (1, "2–5s"), (2, "5–10s"), (3, "10–20s"), (4, "20–60s"), (5, "60s+")]


def _pct(part, whole) -> Optional[float]:
    return round(100.0 * part / whole, 1) if whole else None


def time_filter_scope(
    time_class: Optional[str] = Query("all"),
    color: Optional[str] = Query("all"),
    days: Optional[int] = Query(0),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    eco_code: Optional[str] = Query(None),
    opening_family: Optional[str] = Query("all"),
    opening_name: Optional[str] = Query("all"),
    my_acc_bucket: Optional[str] = Query("all"),
    opp_acc_bucket: Optional[str] = Query("all"),
    acc_diff_bucket: Optional[str] = Query("all"),
    loss_cause: Optional[str] = Query("all"),
    win_cause: Optional[str] = Query("all"),
    win_termination: Optional[str] = Query("all"),
    termination: Optional[str] = Query("all"),
    game_flow: Optional[str] = Query("all"),
    move_bucket: Optional[str] = Query("all"),
    accuracy_scale: Optional[str] = Query("chesscom"),
    mistake_move_num: Optional[int] = Query(None),
    mistake_move_san: Optional[str] = Query(None),
    mistake_classification: Optional[str] = Query("all"),
    end_phase: Optional[str] = Query("all"),
    endgame_entry: Optional[str] = Query("all"),
    opp_rating_bucket: Optional[str] = Query("all"),
) -> dict:
    """Dashboard filters -> FROM/WHERE for move-level time queries (daily games excluded)."""
    where_sql, params = build_filters(
        time_class, color, days, start_date, end_date, eco_code, opening_family, opening_name,
        my_acc_bucket, opp_acc_bucket, acc_diff_bucket, loss_cause, win_cause, win_termination,
        game_flow, move_bucket, accuracy_scale, mistake_move_num, mistake_move_san,
        mistake_classification, end_phase, endgame_entry, opp_rating_bucket,
        termination=termination,
    )
    gms_join = f" LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id" if "gms." in where_sql else ""
    base_where = f"({where_sql}) AND g.time_class <> 'daily' AND m.time_spent_sec IS NOT NULL"
    return {
        "from_sql": f"moves m JOIN games g ON g.game_id = m.game_id{gms_join}",
        "base_where": base_where,
        "eval_where": f"{base_where} AND m.ply > 8",  # book plies are not engine-evaluated
        "params": list(params),
    }


# Clock left on the game clock *before* the move = clock after the move + time spent on it.
CLOCK_BEFORE_SQL = "(m.clock_sec + m.time_spent_sec)"
THINK_BUCKET_SQL = """CASE WHEN m.time_spent_sec < 2 THEN 0 WHEN m.time_spent_sec < 5 THEN 1
                          WHEN m.time_spent_sec < 10 THEN 2 WHEN m.time_spent_sec < 20 THEN 3
                          WHEN m.time_spent_sec < 60 THEN 4 ELSE 5 END"""


@app.get("/api/time-insights")
def get_time_insights(
    scope: dict = Depends(time_filter_scope),
    pressure_seconds: int = Query(20, ge=1, le=600),
):
    """Time-management analytics: move times, time per move quality, and errors vs the clock.

    Daily games are excluded. Time pressure = under `pressure_seconds` left on the game
    clock before the move. Book plies (<= 8) are excluded from quality stats.
    """
    from_sql, base_where, eval_where, params = (
        scope["from_sql"], scope["base_where"], scope["eval_where"], scope["params"]
    )
    clock_before = CLOCK_BEFORE_SQL
    move_num = db.sql_int_cast("CEIL(m.ply / 2.0)", backend=DB_BACKEND)
    rnd = lambda e: db.sql_round(e, 1, backend=DB_BACKEND)  # noqa: E731
    errors_sql = "('mistake', 'miss', 'blunder')"

    try:
        with db.connect(dict_rows=True, backend=DB_BACKEND) as conn, conn.cursor() as cur:
            # 1. Average time per move number
            db.execute(cur, f"""
                SELECT {move_num} AS move_num,
                       {rnd("AVG(CASE WHEN m.is_player = TRUE THEN m.time_spent_sec END)")} AS my_avg,
                       {rnd("AVG(CASE WHEN m.is_player = FALSE THEN m.time_spent_sec END)")} AS opp_avg,
                       COUNT(CASE WHEN m.is_player = TRUE THEN 1 END) AS my_moves
                FROM {from_sql}
                WHERE {base_where} AND {move_num} <= 60
                GROUP BY 1 ORDER BY 1
            """, params)
            by_move = [
                {"move_num": int(r["move_num"]), "my_avg": _num(r["my_avg"]),
                 "opp_avg": _num(r["opp_avg"]), "my_moves": int(r["my_moves"])}
                for r in cur.fetchall()
            ]

            # 2. Average time per classification
            db.execute(cur, f"""
                SELECT m.classification AS cls, m.is_player AS is_player,
                       {rnd("AVG(m.time_spent_sec)")} AS avg_time, COUNT(*) AS moves
                FROM {from_sql}
                WHERE {eval_where} AND m.classification IS NOT NULL
                GROUP BY m.classification, m.is_player
            """, params)
            by_cls_raw: dict = {}
            for r in cur.fetchall():
                side = "my" if r["is_player"] not in (False, 0) else "opp"
                by_cls_raw.setdefault(r["cls"], {})[side] = (_num(r["avg_time"]), int(r["moves"]))
            by_classification = [
                {
                    "classification": c,
                    "my_avg": by_cls_raw.get(c, {}).get("my", (None, 0))[0],
                    "my_moves": by_cls_raw.get(c, {}).get("my", (None, 0))[1],
                    "opp_avg": by_cls_raw.get(c, {}).get("opp", (None, 0))[0],
                    "opp_moves": by_cls_raw.get(c, {}).get("opp", (None, 0))[1],
                }
                for c in CLASS_ORDER if c in by_cls_raw
            ]

            # 3. Error rates by clock left before the move
            db.execute(cur, f"""
                SELECT CASE WHEN {clock_before} < 10 THEN 0 WHEN {clock_before} < 20 THEN 1
                            WHEN {clock_before} < 30 THEN 2 WHEN {clock_before} < 60 THEN 3
                            WHEN {clock_before} < 120 THEN 4 ELSE 5 END AS bucket,
                       m.is_player AS is_player,
                       COUNT(*) AS moves,
                       COUNT(CASE WHEN m.classification = 'blunder' THEN 1 END) AS blunders,
                       COUNT(CASE WHEN m.classification IN {errors_sql} THEN 1 END) AS errors,
                       {rnd("AVG(m.time_spent_sec)")} AS avg_time
                FROM {from_sql}
                WHERE {eval_where} AND m.clock_sec IS NOT NULL
                GROUP BY 1, m.is_player
            """, params)
            clock_raw: dict = {}
            for r in cur.fetchall():
                side = "my" if r["is_player"] not in (False, 0) else "opp"
                clock_raw[(int(r["bucket"]), side)] = r
            by_clock = []
            for key, label in CLOCK_BUCKETS:
                my = clock_raw.get((key, "my")); opp = clock_raw.get((key, "opp"))
                by_clock.append({
                    "bucket": label,
                    "my_moves": int(my["moves"]) if my else 0,
                    "my_blunders": int(my["blunders"]) if my else 0,
                    "my_blunder_rate": _pct(int(my["blunders"]), int(my["moves"])) if my else None,
                    "my_error_rate": _pct(int(my["errors"]), int(my["moves"])) if my else None,
                    "my_avg_time": _num(my["avg_time"]) if my else None,
                    "opp_blunder_rate": _pct(int(opp["blunders"]), int(opp["moves"])) if opp else None,
                    "opp_error_rate": _pct(int(opp["errors"]), int(opp["moves"])) if opp else None,
                })

            # 4. Blunder rate by thinking time (player)
            db.execute(cur, f"""
                SELECT {THINK_BUCKET_SQL} AS bucket,
                       COUNT(*) AS moves,
                       COUNT(CASE WHEN m.classification = 'blunder' THEN 1 END) AS blunders,
                       COUNT(CASE WHEN m.classification IN {errors_sql} THEN 1 END) AS errors
                FROM {from_sql}
                WHERE {eval_where} AND m.is_player = TRUE
                GROUP BY 1
            """, params)
            think_raw = {int(r["bucket"]): r for r in cur.fetchall()}
            by_think_time = [
                {
                    "bucket": label,
                    "moves": int(think_raw[k]["moves"]) if k in think_raw else 0,
                    "blunders": int(think_raw[k]["blunders"]) if k in think_raw else 0,
                    "blunder_rate": _pct(int(think_raw[k]["blunders"]), int(think_raw[k]["moves"])) if k in think_raw else None,
                    "error_rate": _pct(int(think_raw[k]["errors"]), int(think_raw[k]["moves"])) if k in think_raw else None,
                }
                for k, label in THINK_BUCKETS
            ]

            # 5. Time-pressure summary (player): moves / blunders with little time on the clock
            db.execute(cur, f"""
                SELECT COUNT(*) AS moves,
                       COUNT(CASE WHEN m.classification = 'blunder' THEN 1 END) AS blunders,
                       COUNT(CASE WHEN {clock_before} < %s THEN 1 END) AS pressure_moves,
                       COUNT(CASE WHEN {clock_before} < %s AND m.classification = 'blunder' THEN 1 END) AS pressure_blunders,
                       COUNT(DISTINCT CASE WHEN {clock_before} < %s AND m.classification = 'blunder'
                                           THEN m.game_id END) AS pressure_blunder_games
                FROM {from_sql}
                WHERE {eval_where} AND m.is_player = TRUE AND m.clock_sec IS NOT NULL
            """, [pressure_seconds, pressure_seconds, pressure_seconds] + list(params))
            pr = cur.fetchone() or {}

    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

    def weighted(classes):
        rows = [r for r in by_classification if r["classification"] in classes and r["my_avg"] is not None]
        n = sum(r["my_moves"] for r in rows)
        return round(sum(r["my_avg"] * r["my_moves"] for r in rows) / n, 1) if n else None

    all_my = [r for r in by_move if r["my_avg"] is not None]
    n_all = sum(r["my_moves"] for r in all_my)
    moves = int(pr.get("moves") or 0)
    blunders = int(pr.get("blunders") or 0)
    p_moves = int(pr.get("pressure_moves") or 0)
    p_blunders = int(pr.get("pressure_blunders") or 0)
    return {
        "pressure_seconds": pressure_seconds,
        "summary": {
            "avg_move_time": round(sum(r["my_avg"] * r["my_moves"] for r in all_my) / n_all, 1) if n_all else None,
            "avg_blunder_time": weighted(("blunder",)),
            "avg_good_move_time": weighted(NON_ERROR_CLASSES),
            "pressure_move_pct": _pct(p_moves, moves),
            "pressure_blunders": p_blunders,
            "pressure_blunder_share": _pct(p_blunders, blunders),
            "pressure_blunder_rate": _pct(p_blunders, p_moves),
            "normal_blunder_rate": _pct(blunders - p_blunders, moves - p_moves),
            "pressure_blunder_games": int(pr.get("pressure_blunder_games") or 0),
        },
        "by_move_number": by_move,
        "by_classification": by_classification,
        "by_clock_left": by_clock,
        "by_think_time": by_think_time,
    }


BLUNDER_SORTS = {
    "recent": "g.played_at DESC, g.game_id DESC, m.ply DESC",
    "think": "m.time_spent_sec DESC, g.played_at DESC, g.game_id DESC, m.ply DESC",
    "drop": "m.win_pct_drop DESC, g.played_at DESC, g.game_id DESC, m.ply DESC",
}


def _game_scope(**kw) -> dict:
    """Dashboard filters -> game-level WHERE (same parameters as time_filter_scope)."""
    where_sql, params = build_filters(
        kw["time_class"], kw["color"], kw["days"], kw["start_date"], kw["end_date"], kw["eco_code"],
        kw["opening_family"], kw["opening_name"], kw["my_acc_bucket"], kw["opp_acc_bucket"],
        kw["acc_diff_bucket"], kw["loss_cause"], kw["win_cause"], kw["win_termination"],
        kw["game_flow"], kw["move_bucket"], kw["accuracy_scale"], kw["mistake_move_num"],
        kw["mistake_move_san"], kw["mistake_classification"], kw["end_phase"], kw["endgame_entry"],
        kw["opp_rating_bucket"], termination=kw["termination"],
    )
    # Sessions are built from every game played (unrated ones still take time and energy);
    # only the filtered games are counted in the stats.
    window_sql, window_params = build_filters(None, None, kw["days"], kw["start_date"], kw["end_date"],
                                              rated="all")
    return {
        "where_sql": where_sql, "params": list(params),
        "window_sql": window_sql, "window_params": list(window_params),
        "accuracy_scale": kw["accuracy_scale"],
        "gms_join": f" LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id" if "gms." in where_sql else "",
    }


_game_scope.__signature__ = inspect.signature(time_filter_scope).replace(return_annotation=dict)


def _session_game_rows(cur, where_sql: str, params: list, lichess: bool = False) -> list[dict]:
    """Per-game rows for session building: times, result, ratings, accuracy, errors."""
    acc_sql = ("COALESCE(g.computed_accuracy, g.api_accuracy)" if lichess
               else "COALESCE(g.api_accuracy, g.caps_accuracy, ms.caps_acc)")
    caps = "GREATEST(0.0, LEAST(100.0, 101.5 * EXP(-0.068 * GREATEST(0.0, COALESCE(m.win_pct_drop, 0.0))) - 1.5))"
    db.execute(cur, f"""
        SELECT g.game_id, g.started_at, g.played_at, g.result, g.time_class, g.time_control,
               g.player_color, g.player_rating, g.opponent_rating, g.opening_name, g.analyzed,
               g.termination, g.win_termination, COALESCE(g.rated, 1) AS rated,
               {acc_sql} AS accuracy, ms.blunders, ms.errors, ms.avg_move_sec
        FROM games g
        LEFT JOIN (
            SELECT m.game_id,
                   SUM(CASE WHEN m.is_player = TRUE AND m.classification = 'blunder' THEN 1 ELSE 0 END) AS blunders,
                   SUM(CASE WHEN m.is_player = TRUE AND m.classification IN ('mistake', 'miss', 'blunder')
                            THEN 1 ELSE 0 END) AS errors,
                   AVG(CASE WHEN m.is_player = TRUE THEN m.time_spent_sec END) AS avg_move_sec,
                   AVG(CASE WHEN m.is_player = TRUE AND m.ply > 8 THEN {caps} END) AS caps_acc
            FROM moves m JOIN games g ON g.game_id = m.game_id
            WHERE {where_sql} AND g.time_class <> 'daily'
            GROUP BY m.game_id
        ) ms ON ms.game_id = g.game_id
        WHERE {where_sql} AND g.time_class <> 'daily'
    """, list(params) + list(params))
    return [
        {**r, "accuracy": _num(r["accuracy"]), "avg_move_sec": _num(r["avg_move_sec"]),
         "blunders": int(r["blunders"] or 0), "errors": int(r["errors"] or 0),
         "analyzed": bool(r["analyzed"]), "rated": bool(r["rated"])}
        for r in cur.fetchall()
    ]


def _session_inputs(scope: dict) -> tuple[list[dict], set]:
    """Every game in the date window (sessions are built from these) and the ids of the
    games matching all the dashboard filters (the ones counted in the statistics)."""
    lichess = (scope["accuracy_scale"] or "").lower() == "lichess"
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn, conn.cursor() as cur:
        games = _session_game_rows(cur, scope["window_sql"], scope["window_params"], lichess)
        db.execute(cur, f"""
            SELECT g.game_id FROM games g{scope["gms_join"]}
            WHERE ({scope["where_sql"]}) AND g.time_class <> 'daily'
        """, scope["params"])
        counted = {r["game_id"] for r in cur.fetchall()}
    return games, counted


@app.get("/api/sessions")
def get_session_insights(scope: dict = Depends(_game_scope)):
    """Playing sessions (games no more than 30 min apart) and how play changes through them.

    Sessions are built from every non-daily game in the date window, whatever the other
    filters; the statistics count only the games matching all the dashboard filters.
    """
    games, counted = _session_inputs(scope)
    return sessions.analyse(games, counted)


@app.get("/api/sessions/list")
def list_sessions(
    scope: dict = Depends(_game_scope),
    offset: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=50),
):
    """Sessions in the date window, newest first, a page at a time (only sessions with at
    least one game matching the dashboard filters)."""
    games, counted = _session_inputs(scope)
    return sessions.page_sessions(games, counted, offset, limit)


@app.get("/api/time-insights/blunders")
def list_blunders_by_time(
    scope: dict = Depends(time_filter_scope),
    think_bucket: str = Query("all", pattern="^(all|[0-5])$"),
    pressure_only: bool = Query(False),
    pressure_seconds: int = Query(20, ge=1, le=600),
    sort: str = Query("recent", pattern="^(recent|think|drop)$"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    """Your blunders (all of them), with counts per thinking-time bucket and a paged list.

    think_bucket: index into THINK_BUCKETS, or "all". pressure_only: only blunders made with
    under `pressure_seconds` left on the game clock.
    """
    from_sql, eval_where, params = scope["from_sql"], scope["eval_where"], scope["params"]
    where = f"{eval_where} AND m.is_player = TRUE AND m.classification = 'blunder'"
    where_params = list(params)
    if pressure_only:
        where += f" AND m.clock_sec IS NOT NULL AND {CLOCK_BEFORE_SQL} < %s"
        where_params.append(pressure_seconds)
    move_num = db.sql_int_cast("CEIL(m.ply / 2.0)", backend=DB_BACKEND)
    rnd = lambda e: db.sql_round(e, 1, backend=DB_BACKEND)  # noqa: E731
    try:
        with db.connect(dict_rows=True, backend=DB_BACKEND) as conn, conn.cursor() as cur:
            db.execute(cur, f"""
                SELECT {THINK_BUCKET_SQL} AS bucket, COUNT(*) AS n
                FROM {from_sql} WHERE {where} GROUP BY 1
            """, where_params)
            counts = {int(r["bucket"]): int(r["n"]) for r in cur.fetchall()}

            list_where, list_params = where, list(where_params)
            if think_bucket != "all":
                list_where += f" AND {THINK_BUCKET_SQL} = %s"
                list_params.append(int(think_bucket))
            db.execute(cur, f"""
                SELECT g.game_id, g.played_at, g.time_class, g.time_control, g.result,
                       g.opponent_rating, {move_num} AS move_num, m.ply, m.move_san,
                       {rnd(CLOCK_BEFORE_SQL)} AS clock_left, {rnd("m.time_spent_sec")} AS time_spent,
                       {rnd("m.win_pct_drop")} AS win_pct_drop
                FROM {from_sql}
                WHERE {list_where}
                ORDER BY {BLUNDER_SORTS[sort]}
                LIMIT %s OFFSET %s
            """, list_params + [limit, offset])
            rows = [
                {**r, "move_num": int(r["move_num"]), "clock_left": _num(r["clock_left"]),
                 "time_spent": _num(r["time_spent"]), "win_pct_drop": _num(r["win_pct_drop"])}
                for r in cur.fetchall()
            ]
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

    buckets = [{"key": str(k), "label": label, "count": counts.get(k, 0)} for k, label in THINK_BUCKETS]
    total_all = sum(counts.values())
    return {
        "buckets": buckets,
        "total": total_all if think_bucket == "all" else counts.get(int(think_bucket), 0),
        "total_all": total_all,
        "blunders": rows,
    }


def _num(v) -> Optional[float]:
    return None if v is None else float(v)


@app.get("/api/games")
def list_games(
    time_class: Optional[str] = Query("all"),
    color: Optional[str] = Query("all"),
    days: Optional[int] = Query(0),
    start_date: Optional[str] = Query(None),
    end_date: Optional[str] = Query(None),
    eco_code: Optional[str] = Query(None),
    opening_family: Optional[str] = Query("all"),
    opening_name: Optional[str] = Query("all"),
    my_acc_bucket: Optional[str] = Query("all"),
    opp_acc_bucket: Optional[str] = Query("all"),
    acc_diff_bucket: Optional[str] = Query("all"),
    loss_cause: Optional[str] = Query("all"),
    win_cause: Optional[str] = Query("all"),
    win_termination: Optional[str] = Query("all"),
    termination: Optional[str] = Query("all"),
    game_flow: Optional[str] = Query("all"),
    move_bucket: Optional[str] = Query("all"),
    accuracy_scale: Optional[str] = Query("chesscom"),
    mistake_move_num: Optional[int] = Query(None),
    mistake_move_san: Optional[str] = Query(None),
    mistake_classification: Optional[str] = Query("all"),
    end_phase: Optional[str] = Query("all"),
    endgame_entry: Optional[str] = Query("all"),
    opp_rating_bucket: Optional[str] = Query("all"),
    result: Optional[str] = Query("all"),
    search: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    p_acc_expr, o_acc_expr, diff_acc_expr = resolve_acc_exprs(accuracy_scale)
    diff_expr = diff_acc_expr
    where_sql, params = build_filters(
        time_class,
        color,
        days,
        start_date,
        end_date,
        eco_code,
        opening_family,
        opening_name,
        my_acc_bucket,
        opp_acc_bucket,
        acc_diff_bucket,
        loss_cause,
        win_cause,
        win_termination,
        game_flow,
        move_bucket,
        accuracy_scale,
        mistake_move_num,
        mistake_move_san,
        mistake_classification,
        end_phase,
        endgame_entry,
        opp_rating_bucket,
        termination=termination,
    )
    if result and result != "all":
        where_sql += " AND g.result = %s"
        params.append(result)
    if search:
        where_sql += (
            f" AND ({db.sql_ilike('g.opening_name', '%s', backend=DB_BACKEND)}"
            f" OR {db.sql_ilike('g.eco_code', '%s', backend=DB_BACKEND)}"
            f" OR {db.sql_ilike('g.game_id', '%s', backend=DB_BACKEND)})"
        )
        like_term = f"%{search}%"
        params.extend([like_term, like_term, like_term])

    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        with conn.cursor() as cur:
            db.execute(
                cur,
                f"""
                SELECT COUNT(*) AS total
                FROM games g
                LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                """,
                params,
            )
            total = cur.fetchone()["total"]

            db.execute(
                cur,
                f"""
                SELECT
                    g.game_id,
                    g.url,
                    g.played_at,
                    g.time_class,
                    g.time_control,
                    g.player_color,
                    g.player_rating,
                    g.opponent_rating,
                    g.result,
                    g.termination,
                    {WIN_TERM_EXPR} AS win_termination,
                    {LOSS_CAUSE_EXPR} AS loss_cause,
                    {WIN_CAUSE_EXPR} AS win_cause,
                    {GAME_FLOW_EXPR} AS game_flow,
                    {END_PHASE_EXPR} AS end_phase,
                    {ENDGAME_ENTRY_EXPR} AS endgame_entry_state,
                    g.eco_code,
                    g.opening_name,
                    {db.sql_round(p_acc_expr, 1, backend=DB_BACKEND)} AS accuracy,
                    {db.sql_round(o_acc_expr, 1, backend=DB_BACKEND)} AS opp_accuracy,
                    {db.sql_round(diff_expr, 1, backend=DB_BACKEND)} AS acc_diff,
                    {db.sql_round(PLAYER_CHESSCOM_EXPR, 1, backend=DB_BACKEND)} AS chesscom_accuracy,
                    {db.sql_round(PLAYER_LICHESS_EXPR, 1, backend=DB_BACKEND)} AS lichess_accuracy,
                    {db.sql_round(OPP_CHESSCOM_EXPR, 1, backend=DB_BACKEND)} AS opp_chesscom_accuracy,
                    {db.sql_round(OPP_LICHESS_EXPR, 1, backend=DB_BACKEND)} AS opp_lichess_accuracy,
                    {db.sql_round(f'({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR})', 1, backend=DB_BACKEND)} AS chesscom_acc_diff,
                    {db.sql_round(f'({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR})', 1, backend=DB_BACKEND)} AS lichess_acc_diff,
                    g.api_accuracy IS NOT NULL AS has_official_chesscom_acc,
                    {MOVE_COUNT_EXPR} AS total_moves,
                    {MY_BOOK_MOVES_EXPR} AS my_book_moves,
                    {LEFT_BOOK_FIRST_EXPR} AS left_book_first,
                    g.analyzed,
                    COALESCE(g.rated, 1) AS rated
                FROM games g
                LEFT JOIN ({GAME_MOVE_STATS_SQL}) gms ON gms.game_id = g.game_id
                WHERE {where_sql}
                ORDER BY g.played_at DESC, g.game_id DESC
                LIMIT %s OFFSET %s
                """,
                [*params, limit, offset],
            )
            games = cur.fetchall()
            for g in games:
                g["has_official_chesscom_acc"] = bool(g.get("has_official_chesscom_acc"))
                g["analyzed"] = bool(g.get("analyzed"))
                g["rated"] = bool(g.get("rated"))

    return {"total": total, "games": games}


@app.get("/api/games/{game_id}/lines")
def get_game_lines(game_id: str):
    """Engine best move, line and second choice for each ply (position before the move).

    Games analysed before these were stored get them computed now (a few seconds, once).
    """
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        try:
            filled = lines.ensure_lines(conn, DB_BACKEND, game_id)
        except Exception as e:  # engine trouble shouldn't break the replay
            print(f"Engine lines for {game_id} failed: {e}")
            filled = 0
        with conn.cursor() as cur:
            db.execute(cur, """
                SELECT ply, best_move_san, best_line, alt_move_san
                FROM moves WHERE game_id = %s ORDER BY ply
            """, [game_id])
            rows = cur.fetchall()
    return {
        "game_id": game_id,
        "computed": filled,
        "engine": bool(lines.stockfish_path()),
        "lines": [
            {"ply": int(r["ply"]), "best": r["best_move_san"] or None,
             "line": r["best_line"] or None, "alt": r["alt_move_san"] or None}
            for r in rows
        ],
    }


@app.get("/api/games/{game_id}")
def get_game_detail(game_id: str):
    diff_expr = ACC_DIFF_EXPR
    single_game_stats_sql = build_game_move_stats_sql("%s")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        with conn.cursor() as cur:
            db.execute(
                cur,
                f"""
                SELECT
                    g.game_id,
                    g.url,
                    g.played_at,
                    g.time_class,
                    g.time_control,
                    g.player_color,
                    g.player_rating,
                    g.opponent_rating,
                    g.result,
                    g.termination,
                    {WIN_TERM_EXPR} AS win_termination,
                    {LOSS_CAUSE_EXPR} AS loss_cause,
                    {WIN_CAUSE_EXPR} AS win_cause,
                    {GAME_FLOW_EXPR} AS game_flow,
                    g.eco_code,
                    g.opening_name,
                    {db.sql_round('g.api_accuracy', 1, backend=DB_BACKEND)} AS api_accuracy,
                    {db.sql_round('g.computed_accuracy', 1, backend=DB_BACKEND)} AS computed_accuracy,
                    {db.sql_round('g.opp_api_accuracy', 1, backend=DB_BACKEND)} AS opp_api_accuracy,
                    {db.sql_round('g.opp_computed_accuracy', 1, backend=DB_BACKEND)} AS opp_computed_accuracy,
                    {db.sql_round(PLAYER_CHESSCOM_EXPR, 1, backend=DB_BACKEND)} AS chesscom_accuracy,
                    {db.sql_round(PLAYER_LICHESS_EXPR, 1, backend=DB_BACKEND)} AS lichess_accuracy,
                    {db.sql_round(OPP_CHESSCOM_EXPR, 1, backend=DB_BACKEND)} AS opp_chesscom_accuracy,
                    {db.sql_round(OPP_LICHESS_EXPR, 1, backend=DB_BACKEND)} AS opp_lichess_accuracy,
                    {db.sql_round(f'({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR})', 1, backend=DB_BACKEND)} AS chesscom_acc_diff,
                    {db.sql_round(f'({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR})', 1, backend=DB_BACKEND)} AS lichess_acc_diff,
                    g.api_accuracy IS NOT NULL AS has_official_chesscom_acc,
                    {db.sql_round(diff_expr, 1, backend=DB_BACKEND)} AS acc_diff,
                    {MOVE_COUNT_EXPR} AS total_moves,
                    g.pgn_raw,
                    g.analyzed,
                    g.variations
                FROM games g
                LEFT JOIN ({single_game_stats_sql}) gms ON gms.game_id = g.game_id
                WHERE g.game_id = %s
                """,
                (game_id, game_id),
            )
            game = cur.fetchone()
            if not game:
                raise HTTPException(status_code=404, detail="Game not found")
            game["has_official_chesscom_acc"] = bool(game.get("has_official_chesscom_acc"))
            game["analyzed"] = bool(game.get("analyzed"))
            user_lines = variations.parse(game.pop("variations", None))

            db.execute(
                cur,
                f"""
                SELECT
                    ply,
                    move_san,
                    phase,
                    eval_cp,
                    {db.sql_round('win_pct_drop', 1, backend=DB_BACKEND)} AS win_pct_drop,
                    classification,
                    {db.sql_round('time_spent_sec', 1, backend=DB_BACKEND)} AS time_spent_sec,
                    is_player,
                    best_move_san,
                    best_line,
                    alt_move_san
                FROM moves
                WHERE game_id = %s
                ORDER BY ply ASC
                """,
                (game_id,),
            )
            moves = cur.fetchall()
            for mv in moves:
                if mv.get("is_player") is not None:
                    mv["is_player"] = bool(mv["is_player"])

    # If a legacy analyzed game only has player moves stored, synthesize opponent move
    # classifications from the eval_cp change before the player's next move so flags appear immediately
    has_opp_moves = any(m.get("is_player") in (False, 0) for m in moves)
    if moves and not has_opp_moves:
        import math

        def _cp_win(cp_val: int) -> float:
            c = max(-1000, min(1000, cp_val))
            return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * c)) - 1.0)

        def _cls(drop: float, prev_wp: float = 50.0, post_wp: float = 50.0) -> str:
            if drop <= 1.2 and (post_wp - prev_wp) >= 12.0 and 25.0 <= prev_wp <= 82.0:
                return "great"
            if drop <= 2.5:
                return "best"
            if drop <= 6.0:
                return "good"
            if drop <= 12.0:
                return "inaccuracy"
            if drop <= 25.0:
                return "mistake"
            return "blunder"

        enriched = []
        for idx, mv in enumerate(moves):
            enriched.append(mv)
            # Infer opponent's reply on ply + 1 using the player's next recorded move + its win_pct_drop
            next_mv = moves[idx + 1] if idx + 1 < len(moves) else None
            if next_mv and mv.get("eval_cp") is not None and next_mv.get("eval_cp") is not None:
                prev_player_wp = _cp_win(mv["eval_cp"])
                after_next_player_wp = _cp_win(next_mv["eval_cp"])
                player_drop = float(next_mv.get("win_pct_drop") or 0.0)
                before_next_player_wp = min(100.0, after_next_player_wp + player_drop)
                opp_drop = max(0.0, before_next_player_wp - prev_player_wp)
                enriched.append({
                    "ply": mv["ply"] + 1,
                    "move_san": "",
                    "phase": mv["phase"],
                    "eval_cp": next_mv["eval_cp"],
                    "win_pct_drop": round(opp_drop, 1),
                    "classification": _cls(opp_drop, 100.0 - before_next_player_wp, 100.0 - prev_player_wp),
                    "time_spent_sec": None,
                    "is_player": False,
                })
        moves = sorted(enriched, key=lambda x: x["ply"])

    sac_by_ply = compute_pgn_sacrifice_plies(game.get("pgn_raw"))
    for idx, mv in enumerate(moves):
        ply_num = int(mv.get("ply") or 0)
        is_true_sac = sac_by_ply.get(ply_num, False)
        prev_cp = moves[idx - 1].get("eval_cp") if idx > 0 else None
        # Note: eval_cp in moves table is stored from player's POV; convert to mover's POV if opponent move
        is_player_mv = mv.get("is_player") not in (False, 0)
        raw_eval = mv.get("eval_cp")
        raw_prev = prev_cp
        mover_eval = raw_eval if is_player_mv else (-raw_eval if raw_eval is not None else None)
        mover_prev = raw_prev if is_player_mv else (-raw_prev if raw_prev is not None else None)

        if is_brilliant_sacrifice_move(
            is_true_sac,
            mv.get("classification") or "",
            mv.get("win_pct_drop") or 0.0,
            mover_eval,
            mover_prev,
        ):
            mv["is_brilliant_sacrifice"] = True
            if mv.get("classification") not in ("blunder", "mistake", "inaccuracy", "miss"):
                mv["classification"] = "brilliant"
        else:
            mv["is_brilliant_sacrifice"] = False
            if mv.get("classification") == "brilliant":
                mv["classification"] = "best"

    return {"game": game, "moves": moves, "variations": user_lines}


# ------------------------------------------------------------------------------
# Annotated PGN export for Lichess studies (backend/pgn_export.py)
# ------------------------------------------------------------------------------
class PgnExportRequest(BaseModel):
    game_ids: list[str]
    engine_lines: bool = True   # engine's better line on mistakes
    evals: bool = True          # [%eval] per move
    categories: bool = True     # ?! ? ?? ! !! marks
    annotations: bool = True    # Gemini review comments


@app.post("/api/games/export-pgn")
def export_pgn(req: PgnExportRequest):
    """Annotated PGNs (evals, mistake marks, engine and your own lines, Gemini comments,
    clocks) of the given games, oldest first, ready to paste into a Lichess study."""
    if not req.game_ids:
        raise HTTPException(status_code=400, detail="No games to export")
    if len(req.game_ids) > pgn_export.MAX_EXPORT_GAMES:
        raise HTTPException(status_code=400,
                            detail=f"Export at most {pgn_export.MAX_EXPORT_GAMES} games at a time")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        out = pgn_export.export(conn, DB_BACKEND, req.game_ids, {
            "engine_lines": req.engine_lines, "evals": req.evals,
            "categories": req.categories, "annotations": req.annotations,
        })
    out["chapters_per_study"] = pgn_export.LICHESS_STUDY_CHAPTERS
    return out


# ------------------------------------------------------------------------------
# Your own analysis lines, stored with the game (backend/variations.py)
# ------------------------------------------------------------------------------
class VariationCreate(BaseModel):
    ply: int
    moves: list[str]
    note: str = ""


class VariationUpdate(BaseModel):
    moves: Optional[list[str]] = None
    note: Optional[str] = None


def _variation_call(fn):
    try:
        with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
            return fn(conn)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except variations.VariationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/games/{game_id}/variations")
def create_variation(game_id: str, req: VariationCreate, request: Request,
                     x_admin_token: Optional[str] = Header(None)):
    """Save a line you played on the board: an alternative to game move `ply`."""
    _require_admin(request, x_admin_token, "save analysis lines")
    v, all_lines = _variation_call(lambda conn: variations.create(
        conn, game_id, req.ply, req.moves, req.note, request.state.user_email))
    return {"variation": v, "variations": all_lines}


@app.put("/api/games/{game_id}/variations/{variation_id}")
def update_variation(game_id: str, variation_id: str, req: VariationUpdate, request: Request,
                     x_admin_token: Optional[str] = Header(None)):
    """Change a saved line's moves and/or note."""
    _require_admin(request, x_admin_token, "edit analysis lines")
    v, all_lines = _variation_call(lambda conn: variations.update(
        conn, game_id, variation_id, req.moves, req.note))
    return {"variation": v, "variations": all_lines}


@app.delete("/api/games/{game_id}/variations/{variation_id}")
def delete_variation(game_id: str, variation_id: str, request: Request,
                     x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token, "delete analysis lines")
    all_lines = _variation_call(lambda conn: variations.delete(conn, game_id, variation_id))
    return {"variations": all_lines}


# ------------------------------------------------------------------------------
# AI coach (Google Gemini): game reviews and dashboard summaries. See backend/ai.py.
# ------------------------------------------------------------------------------
class AIInsightsRequest(BaseModel):
    focus: str = "overview"
    filters: dict = {}
    refresh: bool = False
    deep: bool = False


def _call_endpoint(fn, supplied: dict, **fixed):
    """Call a FastAPI endpoint function directly: unspecified params take their Query
    defaults, and only the endpoint's own parameter names are accepted from `supplied`."""
    kwargs = {}
    for name, param in inspect.signature(fn).parameters.items():
        if name in fixed:
            kwargs[name] = fixed[name]
            continue
        default = param.default
        if hasattr(default, "default"):  # fastapi.params.Query / Depends
            default = default.default
        value = supplied.get(name, default)
        if value is not None and isinstance(default, int) and not isinstance(default, bool):
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = default
        elif name in ("mistake_move_num",) and value not in (None, ""):
            value = int(value)
        kwargs[name] = value
    return fn(**kwargs)


def _ai_response(out: dict) -> dict:
    created = out.get("created_at")
    return {
        "result": out["result"],
        "model": out.get("model"),
        "cached": out.get("cached", False),
        "created_at": created.isoformat() if hasattr(created, "isoformat") else created,
        "seconds": out.get("seconds"),
        "deep": out.get("deep", False),
        "deep_fallback": out.get("deep_fallback", False),
        "deep_fallback_reason": out.get("deep_fallback_reason"),
    }


def _raise_ai(exc: "ai.AIError"):
    raise HTTPException(status_code=exc.status_code, detail=str(exc))


# The AI coach is admin-only: it spends the project's shared free-tier quota. Others get
# enabled=false, so the buttons are hidden for them.
@app.get("/api/ai/status")
def ai_status(request: Request, x_admin_token: Optional[str] = Header(None)):
    st = ai.status()
    if not _can_admin(request, x_admin_token):
        return {**st, "enabled": False, "model": None, "fallback_models": [], "deep_model": None,
                "reason": "admins only"}
    return st


def _load_game_for_ai(conn, game_id: str, with_lines: bool = True) -> tuple[dict, list[dict]]:
    """Game detail plus per-move clock times and engine lines, as the AI prompts need them."""
    if with_lines:
        try:
            lines.ensure_lines(conn, DB_BACKEND, game_id)
        except Exception as e:  # the review still works without the engine's alternatives
            print(f"Engine lines for {game_id} failed: {e}")
    detail = get_game_detail(game_id)
    game, moves = detail["game"], detail["moves"]
    game["variations"] = detail.get("variations") or []
    with conn.cursor() as cur:
        db.execute(cur, "SELECT ply, clock_sec FROM moves WHERE game_id = %s", (game_id,))
        clocks = {int(r["ply"]): r["clock_sec"] for r in cur.fetchall()}
    for mv in moves:
        mv["clock_sec"] = clocks.get(int(mv["ply"]))
    return game, moves


class AIBatchRequest(BaseModel):
    game_ids: list[str]
    refresh: bool = False
    deep: bool = False


AI_BATCH_MAX_GAMES = 10
AI_BATCH_LINES_SECONDS = 30


# Registered before /api/ai/games/{game_id} so "batch" is not taken for a game id.
@app.post("/api/ai/games/batch")
def ai_review_games_batch(req: AIBatchRequest, request: Request, x_admin_token: Optional[str] = Header(None)):
    """Review up to 10 games in one Gemini request: an overall summary plus a short review of
    each game. Each game's review is also saved as that game's single review."""
    _require_admin(request, x_admin_token, "use the AI coach")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="Gemini is not configured (set GEMINI_API_KEY)")
    ids = list(dict.fromkeys(str(g).strip() for g in req.game_ids if str(g).strip()))
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one game")
    if len(ids) > AI_BATCH_MAX_GAMES:
        raise HTTPException(status_code=400, detail=f"Select at most {AI_BATCH_MAX_GAMES} games")

    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        items, skipped = [], []
        # Engine lines for older games take a few seconds each; cap the total so Gemini
        # still has most of the request's time budget.
        lines_until = time.monotonic() + AI_BATCH_LINES_SECONDS
        for gid in ids:
            try:
                game, moves = _load_game_for_ai(conn, gid, with_lines=time.monotonic() < lines_until)
            except HTTPException:
                skipped.append({"game_id": gid, "reason": "not found"})
                continue
            if not game.get("analyzed") or not moves:
                skipped.append({"game_id": gid, "reason": "not analysed by Stockfish yet"})
                continue
            items.append((game, moves))
        if not items:
            raise HTTPException(status_code=409, detail="None of the selected games have been analysed by Stockfish yet")
        # Oldest first, whatever order they were ticked or listed in.
        items.sort(key=lambda it: _sort_time(it[0].get("played_at")))

        prompt = ai.build_batch_prompt(items)
        try:
            out = ai.cached_generate(
                conn, DB_BACKEND, "batch", ",".join(g["game_id"] for g, _ in items),
                ai.COACH_SYSTEM, prompt, ai.BATCH_SCHEMA, req.refresh, request.state.user_email,
                postprocess=lambda r: ai.fix_batch(r, items), deep=req.deep, per_attempt=100,
            )
        except ai.AIError as exc:
            _raise_ai(exc)

        _save_game_reviews(conn, out, items, req.deep, request.state.user_email)

    resp = _ai_response(out)
    resp["games_meta"] = [_game_meta(g) for g, _ in items]
    resp["skipped"] = skipped
    return resp


class AISessionRequest(BaseModel):
    game_ids: list[str]            # every game of the session
    refresh: bool = False
    deep: bool = False
    chunk: int = 0                 # which block of AI_SESSION_CHUNK analysed games to review


AI_SESSION_MAX_GAMES = 200        # timeline rows (cheap)
AI_SESSION_CHUNK = 10             # games sent move by move and reviewed per request


@app.post("/api/ai/session")
def ai_review_session(req: AISessionRequest, request: Request, x_admin_token: Optional[str] = Header(None)):
    """Review a playing session, in chronological blocks of 10 analysed games.

    Chunk 0: the session as a whole (momentum, tilt, breaks, fatigue, when to stop) from a
    timeline of every game, plus reviews of the first 10 analysed games. Chunks 1, 2, ...:
    reviews of the next 10 games each, with the timeline for context. The response says
    how many chunks there are; the client asks for the rest in turn."""
    _require_admin(request, x_admin_token, "use the AI coach")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="Gemini is not configured (set GEMINI_API_KEY)")
    ids = list(dict.fromkeys(str(g).strip() for g in req.game_ids if str(g).strip()))
    if not ids:
        raise HTTPException(status_code=400, detail="No games in this session")
    if len(ids) > AI_SESSION_MAX_GAMES:
        raise HTTPException(status_code=400, detail=f"Sessions of more than {AI_SESSION_MAX_GAMES} games can't be reviewed")

    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        with conn.cursor() as cur:
            placeholders = ", ".join(["%s"] * len(ids))
            rows = _session_game_rows(cur, f"g.game_id IN ({placeholders})", ids)
        timeline = sessions.session_timeline(rows)
        if not timeline:
            raise HTTPException(status_code=404, detail="Session games not found")
        analysed = [g for g in timeline if g["analyzed"]]
        if not analysed:
            raise HTTPException(status_code=409, detail="None of this session's games have been analysed by Stockfish yet")
        chunks = math.ceil(len(analysed) / AI_SESSION_CHUNK)
        if not 0 <= req.chunk < chunks:
            raise HTTPException(status_code=400, detail=f"This session has {chunks} block(s) of games to review")
        detail = analysed[req.chunk * AI_SESSION_CHUNK:(req.chunk + 1) * AI_SESSION_CHUNK]
        position = {g["game_id"]: g["position"] for g in timeline}

        items = []
        skipped = ([{"game_id": g["game_id"], "reason": "not analysed by Stockfish yet"}
                    for g in timeline if not g["analyzed"]] if req.chunk == 0 else [])
        lines_until = time.monotonic() + AI_BATCH_LINES_SECONDS
        for g in detail:
            try:
                game, moves = _load_game_for_ai(conn, g["game_id"], with_lines=time.monotonic() < lines_until)
            except HTTPException:
                skipped.append({"game_id": g["game_id"], "reason": "not found"})
                continue
            if moves:
                items.append((game, moves))
        if not items:
            raise HTTPException(status_code=409, detail="None of this session's games have been analysed by Stockfish yet")

        if req.chunk == 0:
            prompt = ai.build_session_prompt(timeline, items, position, len(analysed))
            schema = ai.SESSION_SCHEMA
        else:
            prompt = ai.build_session_chunk_prompt(timeline, items, position)
            schema = ai.SESSION_GAMES_SCHEMA
        subject = (f"#{req.chunk}:" if req.chunk else "") + ",".join(g["game_id"] for g in timeline)
        try:
            out = ai.cached_generate(
                conn, DB_BACKEND, "session", subject[:255],
                ai.COACH_SYSTEM, prompt, schema, req.refresh, request.state.user_email,
                postprocess=lambda r: ai.fix_batch(r, items), deep=req.deep, per_attempt=100,
            )
        except ai.AIError as exc:
            _raise_ai(exc)
        _save_game_reviews(conn, out, items, req.deep, request.state.user_email)

    resp = _ai_response(out)
    resp["games_meta"] = [{**_game_meta(g), "position": position.get(str(g["game_id"]))} for g, _ in items]
    resp["chunk"] = req.chunk
    resp["chunks"] = chunks
    resp["session"] = {
        "games": len(timeline),
        "analysed": len(analysed),
        "reviewed": len(items),
        "start": timeline[0]["started_at"].isoformat(),
        "end": timeline[-1]["played_at"].isoformat(),
        "wins": sum(1 for g in timeline if g["result"] == "win"),
        "losses": sum(1 for g in timeline if g["result"] == "loss"),
        "draws": sum(1 for g in timeline if g["result"] == "draw"),
    }
    resp["skipped"] = skipped
    return resp


def _sort_time(v) -> str:
    return v.astimezone(timezone.utc).isoformat() if hasattr(v, "astimezone") else str(v or "")


def _save_game_reviews(conn, out: dict, items: list, deep: bool, user_email: Optional[str]) -> None:
    """Save each game's review from a multi-game answer as that game's single review too,
    so opening the game shows it."""
    if out.get("cached") or out.get("deep_fallback"):
        return
    kind = "game-deep" if deep else "game"
    by_id = {g["game_id"]: g for g in out["result"].get("games", []) if not g.get("missing")}
    for game, moves in items:
        review = by_id.get(str(game["game_id"]))
        if not review:
            continue
        single = {k: v for k, v in review.items() if k != "game_id"}
        key = ai.cache_key(kind, ai.build_game_prompt(game, moves), deep=deep)
        ai.cache_put(conn, DB_BACKEND, key, kind, str(game["game_id"]), out["model"], single, user_email)


def _game_meta(g: dict) -> dict:
    """The few game facts the AI panels show next to a review."""
    return {
        "game_id": str(g["game_id"]),
        "url": g.get("url"),
        "played_at": g["played_at"].isoformat() if hasattr(g.get("played_at"), "isoformat") else g.get("played_at"),
        "time_class": g.get("time_class"),
        "player_color": g.get("player_color"),
        "player_rating": g.get("player_rating"),
        "opponent_rating": g.get("opponent_rating"),
        "result": g.get("result"),
        "termination": g.get("win_termination") if g.get("result") == "win" else g.get("termination"),
        "opening_name": g.get("opening_name"),
        "eco_code": g.get("eco_code"),
        "accuracy": g.get("chesscom_accuracy"),
        "opp_accuracy": g.get("opp_chesscom_accuracy"),
    }


# ------------------------------------------------------------------------------
# AI chat: a conversation about a set of games (context kept server-side in ai_chats)
# ------------------------------------------------------------------------------
class AIChatRequest(BaseModel):
    chat_id: Optional[str] = None
    message: str = ""
    game_ids: list[str] = []       # games for a new chat
    add_game_ids: list[str] = []   # games to add to the discussion
    seed: Optional[dict] = None    # an earlier review the chat follows on from (new chats)
    deep: bool = False


_chat_table_ready = False


def _chat_conn_ready(conn) -> None:
    global _chat_table_ready
    if not _chat_table_ready:
        ai.ensure_chat_table(conn, DB_BACKEND)
        _chat_table_ready = True


def _chat_payload(chat: dict, items: list[tuple[dict, list[dict]]], skipped: list | None = None) -> dict:
    return {
        "chat_id": chat["chat_id"],
        "title": chat.get("title"),
        "games": [_game_meta(g) for g, _ in items],
        "messages": chat["messages"],
        "has_seed": bool(chat.get("seed")),
        "skipped": skipped or [],
    }


def _short_date(g: dict) -> str:
    d = g.get("played_at")
    return d.strftime("%-d %b") if hasattr(d, "strftime") else str(d or "")[:10]


@app.post("/api/ai/chat")
def ai_chat(req: AIChatRequest, request: Request, x_admin_token: Optional[str] = Header(None)):
    """Send a message (and/or add games) to a Gemini chat about games; starts a chat when no
    chat_id is given. The whole conversation and the games' data go to Gemini each turn."""
    _require_admin(request, x_admin_token, "use the AI coach")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="Gemini is not configured (set GEMINI_API_KEY)")
    message = (req.message or "").strip()[:4000]
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        _chat_conn_ready(conn)
        is_new = not req.chat_id
        if is_new:
            chat = {"chat_id": str(uuid.uuid4()), "title": None, "game_ids": [], "messages": [],
                    "seed": req.seed, "requested_by": request.state.user_email}
            wanted = list(req.game_ids) + list(req.add_game_ids)
        else:
            chat = ai.chat_get(conn, req.chat_id)
            if not chat:
                raise HTTPException(status_code=404, detail="Chat not found")
            wanted = list(req.add_game_ids)
        new_ids = [g for g in dict.fromkeys(str(x).strip() for x in wanted if str(x).strip())
                   if g not in chat["game_ids"]]
        if is_new and not new_ids:
            raise HTTPException(status_code=400, detail="Pick at least one game to discuss")
        if len(chat["game_ids"]) + len(new_ids) > ai.CHAT_MAX_GAMES:
            raise HTTPException(status_code=400,
                                detail=f"A chat can cover at most {ai.CHAT_MAX_GAMES} games")

        items, skipped = [], []
        for gid in chat["game_ids"]:
            try:
                items.append(_load_game_for_ai(conn, gid, with_lines=False))
            except HTTPException:
                pass
        lines_until = time.monotonic() + AI_BATCH_LINES_SECONDS
        added = []
        for gid in new_ids:
            try:
                game, moves = _load_game_for_ai(conn, gid, with_lines=time.monotonic() < lines_until)
            except HTTPException:
                skipped.append({"game_id": gid, "reason": "not found"})
                continue
            if not game.get("analyzed") or not moves:
                skipped.append({"game_id": gid, "reason": "not analysed by Stockfish yet"})
                continue
            items.append((game, moves))
            added.append(game)
        if is_new and not items:
            raise HTTPException(status_code=400, detail="None of those games has been analysed yet")

        messages = list(chat["messages"])
        if added and not is_new:
            n0 = len(chat["game_ids"])
            for i, g in enumerate(added, 1):
                messages.append({
                    "role": "note",
                    "text": (f"Game {n0 + i} added: {_short_date(g)}, {g.get('result')} as "
                             f"{g.get('player_color')}, {g.get('opening_name') or 'unknown opening'}"),
                    "at": datetime.now(timezone.utc).isoformat(),
                })
        chat["game_ids"] = chat["game_ids"] + [str(g["game_id"]) for g in added]

        if message:
            messages.append({"role": "user", "text": message, "at": datetime.now(timezone.utc).isoformat()})
            system = ai.build_chat_system(items, chat.get("seed"))
            try:
                t0 = time.monotonic()
                text, model, reason = ai.chat_reply(system, ai.build_chat_contents(messages), deep=req.deep)
            except ai.AIError as exc:
                _raise_ai(exc)  # nothing saved, so the message can simply be sent again
            messages.append({
                "role": "model", "text": text, "model": model, "deep": req.deep,
                "deep_fallback_reason": reason, "seconds": round(time.monotonic() - t0, 1),
                "at": datetime.now(timezone.utc).isoformat(),
            })
        chat["messages"] = messages
        if not chat.get("title"):
            first = next((m["text"] for m in messages if m["role"] == "user"), None)
            chat["title"] = (first[:77] + "…" if first and len(first) > 80 else first) or f"{len(items)} games"
        if message or added or is_new:
            ai.chat_save(conn, DB_BACKEND, chat, is_new)
    return _chat_payload(chat, items, skipped)


@app.get("/api/ai/chats")
def ai_chat_list(request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token, "use the AI coach")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        _chat_conn_ready(conn)
        chats = ai.chat_list(conn, request.state.user_email)
    for c in chats:
        for k in ("created_at", "updated_at"):
            if hasattr(c.get(k), "isoformat"):
                c[k] = c[k].isoformat()
        c.pop("game_ids", None)
    return {"chats": chats}


@app.get("/api/ai/chats/{chat_id}")
def ai_chat_get(chat_id: str, request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token, "use the AI coach")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        _chat_conn_ready(conn)
        chat = ai.chat_get(conn, chat_id)
        if not chat:
            raise HTTPException(status_code=404, detail="Chat not found")
        items = []
        for gid in chat["game_ids"]:
            try:
                items.append((get_game_detail(gid)["game"], []))
            except HTTPException:
                pass
    return _chat_payload(chat, items)


@app.delete("/api/ai/chats/{chat_id}")
def ai_chat_delete(chat_id: str, request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token, "use the AI coach")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        _chat_conn_ready(conn)
        ai.chat_delete(conn, chat_id)
    return {"deleted": chat_id}


@app.post("/api/ai/games/{game_id}")
def ai_review_game(
    game_id: str,
    request: Request,
    refresh: bool = Query(False),
    deep: bool = Query(False),
    x_admin_token: Optional[str] = Header(None),
):
    _require_admin(request, x_admin_token, "use the AI coach")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="Gemini is not configured (set GEMINI_API_KEY)")
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        game, moves = _load_game_for_ai(conn, game_id)
        if not game.get("analyzed") or not moves:
            raise HTTPException(status_code=409, detail="This game hasn't been analysed by Stockfish yet")
        prompt = ai.build_game_prompt(game, moves)
        try:
            out = ai.cached_generate(
                conn, DB_BACKEND, "game", game_id, ai.COACH_SYSTEM, prompt, ai.GAME_SCHEMA,
                refresh, request.state.user_email,
                postprocess=lambda r: ai.fix_turning_points(r, moves),
                deep=deep,
            )
        except ai.AIError as exc:
            _raise_ai(exc)
    return _ai_response(out)


@app.post("/api/ai/insights")
def ai_insights(req: AIInsightsRequest, request: Request, x_admin_token: Optional[str] = Header(None)):
    _require_admin(request, x_admin_token, "use the AI coach")
    if not ai.enabled():
        raise HTTPException(status_code=503, detail="Gemini is not configured (set GEMINI_API_KEY)")
    if req.focus not in ai.FOCUS_BRIEFS:
        raise HTTPException(status_code=400, detail=f"Unknown focus '{req.focus}'")
    params = {k: v for k, v in (req.filters or {}).items() if isinstance(v, (str, int, float, bool)) or v is None}
    _rated_mode.set(rated_mode(str(params.get("rated") or "rated")))  # filters arrive in the body
    insights = _call_endpoint(get_insights, params, trend_granularity="auto", trend_games=100)
    time_data = None
    if req.focus == "time":
        scope = _call_endpoint(time_filter_scope, params)
        time_data = _call_endpoint(get_time_insights, params, scope=scope)
    elif req.focus == "sessions":
        scope = _call_endpoint(_game_scope, params)
        time_data = _call_endpoint(get_session_insights, params, scope=scope)
    prompt = ai.build_insights_prompt(req.focus, params, insights, time_data)
    with db.connect(dict_rows=True, backend=DB_BACKEND) as conn:
        try:
            out = ai.cached_generate(
                conn, DB_BACKEND, req.focus, ai.describe_filters(params), ai.COACH_SYSTEM, prompt,
                ai.INSIGHTS_SCHEMA, req.refresh, request.state.user_email, deep=req.deep,
            )
        except ai.AIError as exc:
            _raise_ai(exc)
    resp = _ai_response(out)
    resp["filters_described"] = ai.describe_filters(params)
    return resp


# ------------------------------------------------------------------------------
# Single-service deployment: serve the built React app (Dockerfile.app sets STATIC_DIR).
# Registered last so every /api route above takes precedence.
# ------------------------------------------------------------------------------
STATIC_DIR = os.getenv("STATIC_DIR", "").strip()
NO_CACHE = {"Cache-Control": "no-cache"}
if STATIC_DIR and os.path.isdir(STATIC_DIR):
    _static_root = os.path.realpath(STATIC_DIR)
    if os.path.isdir(os.path.join(_static_root, "assets")):
        app.mount("/assets", StaticFiles(directory=os.path.join(_static_root, "assets")), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = os.path.realpath(os.path.join(_static_root, full_path))
        if full_path and candidate.startswith(_static_root + os.sep) and os.path.isfile(candidate):
            if candidate.endswith(".html"):
                return FileResponse(candidate, headers=NO_CACHE)
            return FileResponse(candidate)
        # Browsers must re-check the page shell, or after a deploy they keep loading the old
        # build's scripts against the new API. Built assets have hashed names, so they can cache.
        return FileResponse(os.path.join(_static_root, "index.html"), headers=NO_CACHE)
