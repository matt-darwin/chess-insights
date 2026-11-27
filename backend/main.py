import io
import math
import os
from typing import Optional
import chess
import chess.pgn
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

load_dotenv()

DB_DSN = os.getenv(
    "DB_DSN", "postgresql://chess_user:chess_password@localhost:5432/chess_insights"
)

app = FastAPI(title="Chess Insights API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


import re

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
    (
        SELECT AVG(GREATEST(0.0, LEAST(100.0, 101.5 * EXP(-0.068 * GREATEST(0.0, COALESCE(m.win_pct_drop, 0.0))) - 1.5)))
        FROM moves m
        WHERE m.game_id = g.game_id AND m.is_player = TRUE AND m.ply > 8
    ),
    g.computed_accuracy
)"""

OPP_CHESSCOM_EXPR = """COALESCE(
    g.opp_api_accuracy,
    g.opp_caps_accuracy,
    (
        SELECT AVG(GREATEST(0.0, LEAST(100.0, 101.5 * EXP(-0.068 * GREATEST(0.0, COALESCE(m.win_pct_drop, 0.0))) - 1.5)))
        FROM moves m
        WHERE m.game_id = g.game_id AND m.is_player = FALSE AND m.ply > 8
    ),
    g.opp_computed_accuracy
)"""

PLAYER_ACC_EXPR = PLAYER_CHESSCOM_EXPR
OPP_ACC_EXPR = OPP_CHESSCOM_EXPR
ACC_DIFF_EXPR = f"({PLAYER_ACC_EXPR} - {OPP_ACC_EXPR})"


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
        WHEN EXISTS (
            SELECT 1 FROM moves m
            WHERE m.game_id = g.game_id
              AND m.is_player = TRUE
              AND m.win_pct_drop > 25.0
              AND m.eval_cp > -350
        ) THEN 'blunder'
        WHEN EXISTS (
            SELECT 1 FROM moves m
            WHERE m.game_id = g.game_id
              AND m.is_player = TRUE
              AND m.win_pct_drop > 12.0
              AND m.eval_cp > -350
        ) THEN 'mistake'
        WHEN g.termination = 'timeout' THEN 'timeout_clean'
        WHEN g.analyzed = TRUE THEN 'outplayed'
        ELSE 'unanalyzed'
    END
)
"""

# Dynamic SQL expression for win cause (works both when opponent moves are stored AND on legacy player-only move rows via eval_cp jumps)
WIN_CAUSE_EXPR = """
COALESCE(
    g.win_cause,
    CASE
        WHEN g.result != 'win' THEN NULL
        WHEN EXISTS (
            SELECT 1 FROM moves m
            WHERE m.game_id = g.game_id
              AND m.is_player = FALSE
              AND m.win_pct_drop > 25.0
              AND m.eval_cp < 350
        ) THEN 'opp_blunder'
        WHEN EXISTS (
            SELECT 1 FROM moves m
            WHERE m.game_id = g.game_id
              AND m.is_player = FALSE
              AND m.win_pct_drop > 12.0
              AND m.eval_cp < 350
        ) THEN 'opp_mistake'
        WHEN NOT EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.is_player = FALSE
        ) AND EXISTS (
            SELECT 1 FROM (
                SELECT
                    eval_cp,
                    LAG(eval_cp, 1, 20) OVER (ORDER BY ply) AS prev_player_eval
                FROM moves
                WHERE game_id = g.game_id AND is_player = TRUE
            ) s
            WHERE s.prev_player_eval < 300 AND (s.eval_cp - s.prev_player_eval) >= 220
        ) THEN 'opp_blunder'
        WHEN NOT EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.is_player = FALSE
        ) AND EXISTS (
            SELECT 1 FROM (
                SELECT
                    eval_cp,
                    LAG(eval_cp, 1, 20) OVER (ORDER BY ply) AS prev_player_eval
                FROM moves
                WHERE game_id = g.game_id AND is_player = TRUE
            ) s
            WHERE s.prev_player_eval < 300 AND (s.eval_cp - s.prev_player_eval) >= 110
        ) THEN 'opp_mistake'
        WHEN g.win_termination = 'timeout' OR g.pgn_raw ILIKE '%%won on time%%' THEN 'opp_timeout_clean'
        WHEN g.analyzed = TRUE THEN 'outplayed'
        ELSE 'unanalyzed'
    END
)
"""

# Dynamic SQL expression for how a win terminated (checkmated, resigned, timeout, abandoned, etc.)



FIRST_DEV_PLY_EXPR = """
(
    SELECT MIN(m.ply)
    FROM moves m
    WHERE m.game_id = g.game_id
      AND (
          m.classification IN ('inaccuracy', 'mistake', 'blunder')
          OR COALESCE(m.win_pct_drop, 0) > 3.5
      )
)
"""

BOOK_END_PLY_EXPR = f"""
CASE
    WHEN {FIRST_DEV_PLY_EXPR} IS NOT NULL THEN GREATEST(0, {FIRST_DEV_PLY_EXPR} - 1)
    ELSE LEAST(COALESCE((SELECT MAX(m.ply) FROM moves m WHERE m.game_id = g.game_id), 0), 12)
END
"""

MY_BOOK_MOVES_EXPR = f"""
(
    SELECT COUNT(*)
    FROM moves m
    WHERE m.game_id = g.game_id
      AND m.is_player = TRUE
      AND m.ply <= ({BOOK_END_PLY_EXPR})
)
"""

LEFT_BOOK_FIRST_EXPR = f"""
CASE
    WHEN NOT EXISTS (SELECT 1 FROM moves m WHERE m.game_id = g.game_id) THEN NULL
    WHEN {FIRST_DEV_PLY_EXPR} IS NULL THEN 'neither'
    WHEN (
        SELECT m.is_player
        FROM moves m
        WHERE m.game_id = g.game_id AND m.ply = ({FIRST_DEV_PLY_EXPR})
        LIMIT 1
    ) = TRUE THEN 'me'
    ELSE 'opponent'
END
"""

MOVE_COUNT_EXPR = "COALESCE(g.total_moves, (SELECT (MAX(m.ply) + 1) / 2 FROM moves m WHERE m.game_id = g.game_id))"

GAME_FLOW_EXPR = """
COALESCE(
    g.game_flow,
    CASE
        WHEN g.analyzed = FALSE THEN 'unanalyzed'
        WHEN g.result = 'win' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp <= -160
        ) THEN 'comeback_win'
        WHEN g.result = 'win' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp >= 160
        ) AND NOT EXISTS (
            SELECT 1 FROM moves m
            WHERE m.game_id = g.game_id
              AND m.eval_cp < 40
              AND m.ply > (
                  SELECT MIN(m2.ply) FROM moves m2 WHERE m2.game_id = g.game_id AND m2.eval_cp >= 160
              )
        ) THEN 'wire_to_wire_win'
        WHEN g.result = 'win' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp >= 160
        ) THEN 'wild_seesaw'
        WHEN g.result = 'loss' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp >= 160
        ) THEN 'threw_winning_game'
        WHEN g.result = 'loss' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp <= -160
        ) THEN 'crushed_from_start'
        WHEN g.result = 'draw' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp >= 160
        ) AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp <= -160
        ) THEN 'wild_seesaw'
        WHEN g.result = 'draw' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp >= 200
        ) THEN 'threw_winning_game'
        WHEN g.result = 'draw' AND EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.eval_cp <= -200
        ) THEN 'comeback_win'
        ELSE 'close_grind'
    END
)
"""

WIN_TERM_EXPR = """
COALESCE(
    g.win_termination,
    CASE
        WHEN g.result != 'win' THEN NULL
        WHEN g.pgn_raw ILIKE '%%won by checkmate%%' THEN 'checkmated'
        WHEN g.pgn_raw ILIKE '%%won by resignation%%' THEN 'resigned'
        WHEN g.pgn_raw ILIKE '%%won on time%%' THEN 'timeout'
        WHEN g.pgn_raw ILIKE '%%game abandoned%%' THEN 'abandoned'
        ELSE 'other'
    END
)
"""

END_PHASE_EXPR = """
COALESCE(
    g.end_phase,
    (
        SELECT m.phase
        FROM moves m
        WHERE m.game_id = g.game_id
        ORDER BY m.ply DESC
        LIMIT 1
    ),
    CASE WHEN g.analyzed = TRUE THEN 'middlegame' ELSE NULL END
)
"""

ENDGAME_ENTRY_EXPR = """
COALESCE(
    g.endgame_entry_state,
    CASE
        WHEN g.analyzed = FALSE AND NOT EXISTS (SELECT 1 FROM moves m WHERE m.game_id = g.game_id) THEN NULL
        WHEN NOT EXISTS (
            SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.phase = 'endgame'
        ) THEN 'not_reached'
        WHEN (
            SELECT m.eval_cp
            FROM moves m
            WHERE m.game_id = g.game_id AND m.phase = 'endgame'
            ORDER BY m.ply ASC
            LIMIT 1
        ) >= 100 THEN 'winning'
        WHEN (
            SELECT m.eval_cp
            FROM moves m
            WHERE m.game_id = g.game_id AND m.phase = 'endgame'
            ORDER BY m.ply ASC
            LIMIT 1
        ) <= -100 THEN 'behind'
        ELSE 'level'
    END
)
"""


def ensure_schema_columns():
    try:
        with psycopg.connect(DB_DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS opp_api_accuracy REAL;")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS caps_accuracy REAL;")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS opp_caps_accuracy REAL;")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS opp_computed_accuracy REAL;")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS loss_cause VARCHAR(32);")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS win_cause VARCHAR(32);")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS game_flow VARCHAR(32);")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS end_phase VARCHAR(16);")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS endgame_entry_state VARCHAR(16);")
                cur.execute("ALTER TABLE games ADD COLUMN IF NOT EXISTS win_termination VARCHAR(32);")
                cur.execute("ALTER TABLE moves ADD COLUMN IF NOT EXISTS is_player BOOLEAN DEFAULT TRUE;")
            conn.commit()
    except Exception as e:
        print(f"Schema migration check warning: {e}")


@app.on_event("startup")
def on_startup():
    ensure_schema_columns()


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
):
    clauses = ["1=1"]
    params = []
    if time_class and time_class != "all":
        clauses.append("g.time_class = %s")
        params.append(time_class)
    if color and color != "all":
        clauses.append("g.player_color = %s")
        params.append(color)
    if start_date:
        clauses.append("g.played_at >= %s::date")
        params.append(start_date)
    if end_date:
        clauses.append("g.played_at < (%s::date + INTERVAL '1 day')")
        params.append(end_date)
    if not start_date and not end_date and days and days > 0:
        clauses.append("g.played_at >= NOW() - (%s || ' days')::INTERVAL")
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
            like_clauses = " OR ".join(["g.opening_name ILIKE %s" for _ in family_patterns])
            clauses.append(f"({like_clauses})")
            params.extend([f"%{pat}%" for pat in family_patterns])
        else:
            clauses.append("g.opening_name ILIKE %s")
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
            clauses.append("g.opponent_rating IS NOT NULL AND (FLOOR(g.opponent_rating / 100.0)::int * 100) = %s")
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
            m_sub_clauses.append("CEIL(m_flt.ply / 2.0)::int = %s")
            params.append(mistake_move_num)
        if mistake_move_san:
            m_sub_clauses.append("m_flt.move_san = %s")
            params.append(mistake_move_san)
        if mistake_classification and mistake_classification != "all":
            m_sub_clauses.append("m_flt.classification = %s")
            params.append(mistake_classification)
        else:
            m_sub_clauses.append("m_flt.classification IN ('inaccuracy', 'mistake', 'blunder')")
        clauses.append(f"EXISTS (SELECT 1 FROM moves m_flt WHERE {' AND '.join(m_sub_clauses)})")

    return " AND ".join(clauses), params


@app.get("/api/health")
def health():
    return {"status": "ok"}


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
    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT
                    g.eco_code,
                    g.opening_name,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE g.result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct
                FROM games g
                WHERE {where_sql}
                  AND g.opening_name IS NOT NULL
                  AND g.opening_name != 'Unknown'
                GROUP BY g.eco_code, g.opening_name
                ORDER BY games DESC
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
):
    p_acc_expr, o_acc_expr, diff_acc_expr = resolve_acc_exprs(accuracy_scale)
    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            color_clause = ""
            base_params = []
            if color and color != "all":
                color_clause = "AND g.player_color = %s"
                base_params.append(color)

            cur.execute(
                f"""
                SELECT
                    g.time_class,
                    COUNT(*) AS total_games,
                    COUNT(*) FILTER (WHERE g.result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE g.result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE g.result = 'loss') AS losses,
                    (ARRAY_AGG(g.player_rating ORDER BY g.played_at DESC) FILTER (WHERE g.player_rating IS NOT NULL))[1] AS current_rating,
                    MAX(g.player_rating) AS peak_rating,
                    MAX(g.played_at) AS last_played_at
                FROM games g
                WHERE g.time_class IN ('bullet', 'blitz', 'rapid', 'daily')
                  {color_clause}
                GROUP BY g.time_class
                """,
                base_params,
            )
            all_time_rows = {r["time_class"]: r for r in cur.fetchall()}

            period_where, period_params = build_filters(
                time_class="all",
                color=color,
                days=days,
                start_date=start_date,
                end_date=end_date,
            )
            cur.execute(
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

            recent_games_series = [
                {
                    "game_id": g["game_id"],
                    "label": g["played_at"].strftime("%m-%d %H:%M"),
                    "full_date": g["played_at"].strftime("%Y-%m-%d %H:%M"),
                    "rating": g["player_rating"],
                    "result": g["result"],
                    "opening_name": g["opening_name"],
                }
                for g in target_games[-100:]
                if g["player_rating"] is not None
            ]

    return {
        "cards": cards,
        "drill": {
            "time_class": target_tc,
            "daily_series": daily_series,
            "recent_games": recent_games_series,
        },
    }




BRILLIANT_PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
}


def _cp_to_win_pct_backend(cp: int) -> float:
    c = max(-1000, min(1000, int(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * c)) - 1.0)


def _board_material_balance(board: chess.Board, color: chess.Color) -> int:
    mine = sum(len(board.pieces(pt, color)) * val for pt, val in BRILLIANT_PIECE_VALUES.items())
    theirs = sum(len(board.pieces(pt, not color)) * val for pt, val in BRILLIANT_PIECE_VALUES.items())
    return mine - theirs


def evaluate_true_sacrifice_on_board(
    board_before: chess.Board,
    move: chess.Move,
    mover_color: chess.Color,
) -> bool:
    moved_piece = board_before.piece_at(move.from_square)
    if not moved_piece:
        return False
    moved_val = BRILLIANT_PIECE_VALUES.get(moved_piece.piece_type, 0)
    is_capture = board_before.is_capture(move)
    if board_before.is_en_passant(move):
        captured_val = 1
    elif is_capture:
        cap_piece = board_before.piece_at(move.to_square)
        captured_val = BRILLIANT_PIECE_VALUES.get(cap_piece.piece_type, 0) if cap_piece else 0
    else:
        captured_val = 0

    mat_before = _board_material_balance(board_before, mover_color)

    pre_hanging_squares = set()
    for sq, piece in board_before.piece_map().items():
        if piece.color == mover_color and BRILLIANT_PIECE_VALUES.get(piece.piece_type, 0) >= 3:
            opp_att = len(board_before.attackers(not mover_color, sq))
            my_def = len(board_before.attackers(mover_color, sq))
            if opp_att > my_def:
                pre_hanging_squares.add(sq)

    board_after = board_before.copy(stack=False)
    board_after.push(move)
    mat_after = _board_material_balance(board_after, mover_color)

    if (mat_before - mat_after) >= 2:
        return True

    if moved_val >= 3 and (not is_capture or captured_val < moved_val):
        opp_attackers = board_after.attackers(not mover_color, move.to_square)
        my_defenders = board_after.attackers(mover_color, move.to_square)
        if len(opp_attackers) > 0:
            min_opp_val = min(
                BRILLIANT_PIECE_VALUES.get(board_after.piece_at(sq).piece_type, 9)
                for sq in opp_attackers
                if board_after.piece_at(sq) is not None
            )
            if min_opp_val < moved_val or len(opp_attackers) > len(my_defenders):
                return True

    for sq, piece in board_after.piece_map().items():
        if sq == move.to_square or sq in pre_hanging_squares:
            continue
        p_val = BRILLIANT_PIECE_VALUES.get(piece.piece_type, 0)
        if piece.color == mover_color and p_val >= 3:
            opp_att = len(board_after.attackers(not mover_color, sq))
            my_def = len(board_after.attackers(mover_color, sq))
            if opp_att > 0 and opp_att > my_def:
                return True

    return False


def compute_pgn_sacrifice_plies(pgn_raw: Optional[str]) -> dict[int, bool]:
    if not pgn_raw:
        return {}
    try:
        pgn_game = chess.pgn.read_game(io.StringIO(pgn_raw))
        if not pgn_game:
            return {}
        board = pgn_game.board()
        sac_by_ply: dict[int, bool] = {}
        for ply_idx, move in enumerate(pgn_game.mainline_moves(), start=1):
            mover = board.turn
            sac_by_ply[ply_idx] = evaluate_true_sacrifice_on_board(board, move, mover)
            board.push(move)
        return sac_by_ply
    except Exception:
        return {}


def is_brilliant_sacrifice_move(
    is_true_sac: bool,
    classification: str,
    win_pct_drop: float,
    eval_cp: Optional[int],
    prev_eval_cp: Optional[int],
) -> bool:
    if not is_true_sac:
        return False
    if classification in ("blunder", "mistake", "inaccuracy"):
        return False
    drop = float(win_pct_drop or 0.0)
    if drop > 2.0:
        return False
    if eval_cp is None:
        return classification == "brilliant"
    post_wp = _cp_to_win_pct_backend(eval_cp)
    prev_wp = _cp_to_win_pct_backend(prev_eval_cp) if prev_eval_cp is not None else min(100.0, post_wp + drop)
    return (post_wp >= 45.0) and (prev_wp <= 86.0)


def _compute_insights_payload(
    conn: psycopg.Connection,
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
    )

    if True:
        with conn.cursor() as cur:
            # 1. Summary KPIs
            cur.execute(
                f"""
                SELECT
                    COUNT(*) AS total_games,
                    COUNT(*) FILTER (WHERE analyzed) AS analyzed_games,
                    ROUND(AVG({p_acc_expr})::numeric, 1) AS avg_accuracy,
                    ROUND(AVG({o_acc_expr})::numeric, 1) AS avg_opp_accuracy,
                    ROUND(AVG({diff_expr})::numeric, 1) AS avg_acc_diff,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_rate,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'draw') / NULLIF(COUNT(*), 0), 1) AS draw_rate,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_rate,
                    ROUND(AVG({MOVE_COUNT_EXPR})::numeric, 1) AS avg_moves
                FROM games g
                WHERE {where_sql}
                """,
                params,
            )
            summary = cur.fetchone()

            # 2. Time of Day Breakdown (0-23 UTC)
            cur.execute(
                f"""
                SELECT
                    hour_of_day AS hour,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(AVG({p_acc_expr})::numeric, 1) AS accuracy,
                    ROUND(AVG({o_acc_expr})::numeric, 1) AS opp_accuracy
                FROM games g
                WHERE {where_sql}
                GROUP BY hour_of_day
                ORDER BY hour_of_day
                """,
                params,
            )
            by_hour = cur.fetchall()

            # 3. Openings Breakdown grouped by Opening Family (with variant drill-down list & Chess.com vs Lichess scales)
            cur.execute(
                f"""
                SELECT
                    player_color,
                    eco_code,
                    opening_name,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(AVG({p_acc_expr})::numeric, 1) AS accuracy,
                    ROUND(AVG({o_acc_expr})::numeric, 1) AS opp_accuracy,
                    ROUND(AVG({diff_expr})::numeric, 1) AS acc_diff,
                    ROUND(AVG({PLAYER_CHESSCOM_EXPR})::numeric, 1) AS chesscom_accuracy,
                    ROUND(AVG({PLAYER_LICHESS_EXPR})::numeric, 1) AS lichess_accuracy,
                    ROUND(AVG({OPP_CHESSCOM_EXPR})::numeric, 1) AS opp_chesscom_accuracy,
                    ROUND(AVG({OPP_LICHESS_EXPR})::numeric, 1) AS opp_lichess_accuracy,
                    ROUND(AVG(({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR}))::numeric, 1) AS chesscom_acc_diff,
                    ROUND(AVG(({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR}))::numeric, 1) AS lichess_acc_diff
                FROM games g
                WHERE {where_sql} AND opening_name IS NOT NULL AND opening_name != 'Unknown'
                GROUP BY player_color, eco_code, opening_name
                ORDER BY games DESC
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
                for mf in metric_fields:
                    n_cnt = agg.pop(f"_n_{mf}")
                    w_sum = agg.pop(f"_w_{mf}")
                    agg[mf] = round(w_sum / n_cnt, 1) if n_cnt else None
                agg["variants"].sort(key=lambda v: (-v["games"], v["opening_name"]))
                openings.append(agg)

            openings.sort(key=lambda x: (-x["games"], x["opening_family"]))
            openings = openings[:15]

            # 4. Move Quality by Game Phase (My Moves vs Opponent Moves)
            cur.execute(
                f"""
                SELECT
                    m.is_player,
                    m.phase,
                    m.classification,
                    COUNT(*) AS count
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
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
                    cur.execute(
                        f"""
                        SELECT EXTRACT(EPOCH FROM (MAX(played_at) - MIN(played_at))) / 86400.0 AS span_days
                        FROM games g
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
                cur.execute(
                    f"""
                    SELECT * FROM (
                        SELECT
                            g.game_id,
                            TO_CHAR(g.played_at AT TIME ZONE 'UTC', 'MM-DD HH24:MI') AS label,
                            TO_CHAR(g.played_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI') AS full_date,
                            g.played_at,
                            1 AS games,
                            ROUND({p_acc_expr}::numeric, 1) AS accuracy,
                            ROUND({o_acc_expr}::numeric, 1) AS opp_accuracy,
                            ROUND({diff_expr}::numeric, 1) AS acc_diff,
                            g.player_rating AS rating,
                            g.result,
                            g.opening_name
                        FROM games g
                        WHERE {where_sql}
                        ORDER BY g.played_at DESC
                        LIMIT 250
                    ) recent_games
                    ORDER BY played_at ASC
                    """,
                    params,
                )
                trends = cur.fetchall()
            else:
                trunc_unit = "day" if effective_granularity == "day" else "week"
                cur.execute(
                    f"""
                    SELECT
                        TO_CHAR(DATE_TRUNC('{trunc_unit}', played_at), 'YYYY-MM-DD') AS label,
                        TO_CHAR(DATE_TRUNC('{trunc_unit}', played_at), 'YYYY-MM-DD') AS full_date,
                        COUNT(*) AS games,
                        COUNT(*) FILTER (WHERE result = 'win') AS wins,
                        COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                        COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                        ROUND(AVG({p_acc_expr})::numeric, 1) AS accuracy,
                        ROUND(AVG({o_acc_expr})::numeric, 1) AS opp_accuracy,
                        ROUND(AVG({diff_expr})::numeric, 1) AS acc_diff,
                        (ARRAY_AGG(player_rating ORDER BY played_at DESC) FILTER (WHERE player_rating IS NOT NULL))[1] AS rating
                    FROM games g
                    WHERE {where_sql}
                    GROUP BY DATE_TRUNC('{trunc_unit}', played_at)
                    ORDER BY DATE_TRUNC('{trunc_unit}', played_at)
                    """,
                    params,
                )
                trends = cur.fetchall()

            # 6. Termination Breakdown (with Win Termination details like checkmated, resigned, timeout, abandoned)
            cur.execute(
                f"""
                SELECT
                    result,
                    CASE
                        WHEN result = 'win' THEN {WIN_TERM_EXPR}
                        ELSE termination
                    END AS termination,
                    COUNT(*) AS count
                FROM games g
                WHERE {where_sql}
                GROUP BY result, 2
                ORDER BY count DESC
                LIMIT 12
                """,
                params,
            )
            terminations = cur.fetchall()

            # 6b. Specific Win Outcomes Breakdown (Checkmate, Resignation, Timeout, Abandonment)
            cur.execute(
                f"""
                SELECT
                    {WIN_TERM_EXPR} AS method,
                    COUNT(*) AS count
                FROM games g
                WHERE {where_sql} AND g.result = 'win'
                GROUP BY method
                ORDER BY count DESC
                """,
                params,
            )
            win_terminations = cur.fetchall()

            # 7. Loss Cause Attribution
            cur.execute(
                f"""
                SELECT
                    {LOSS_CAUSE_EXPR} AS cause,
                    COUNT(*) AS count
                FROM games g
                WHERE {where_sql} AND g.result = 'loss'
                GROUP BY cause
                ORDER BY count DESC
                """,
                params,
            )
            loss_causes = cur.fetchall()

            # 7b. Win Cause Attribution (Opponent Blunder vs Opponent Mistake vs Outplayed vs Opponent Timeout)
            cur.execute(
                f"""
                SELECT
                    {WIN_CAUSE_EXPR} AS cause,
                    COUNT(*) AS count
                FROM games g
                WHERE {where_sql} AND g.result = 'win'
                GROUP BY cause
                ORDER BY count DESC
                """,
                params,
            )
            win_causes = cur.fetchall()

            # 7c. Game Dynamics / Narrative Arc Breakdown
            cur.execute(
                f"""
                SELECT
                    {GAME_FLOW_EXPR} AS flow,
                    COUNT(*) AS count,
                    COUNT(*) FILTER (WHERE g.result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE g.result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE g.result = 'loss') AS losses
                FROM games g
                WHERE {where_sql} AND {GAME_FLOW_EXPR} != 'unanalyzed'
                GROUP BY flow
                ORDER BY count DESC
                """,
                params,
            )
            game_flows = cur.fetchall()

            # 8. Common Mistakes & Blunders in the Opening Phase grouped by Opening Family (with variant drill-down)
            cur.execute(
                f"""
                SELECT
                    g.player_color,
                    g.eco_code,
                    g.opening_name,
                    CEIL(m.ply / 2.0)::int AS move_num,
                    m.move_san,
                    m.classification,
                    COUNT(*) AS occurrences,
                    ROUND(AVG(m.win_pct_drop)::numeric, 1) AS avg_win_drop,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE g.result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_pct
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
                WHERE {where_sql}
                  AND m.is_player = TRUE
                  AND m.phase = 'opening'
                  AND m.classification IN ('inaccuracy', 'mistake', 'blunder')
                GROUP BY g.player_color, g.eco_code, g.opening_name, CEIL(m.ply / 2.0)::int, m.move_san, m.classification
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

            sev_rank = {"blunder": 1, "mistake": 2, "inaccuracy": 3}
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
            cur.execute(
                f"""
                SELECT
                    bucket,
                    COUNT(*) AS games,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct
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
                cur.execute(
                    f"""
                    SELECT
                        bucket,
                        filter_key,
                        COUNT(*) AS games,
                        COUNT(*) FILTER (WHERE result = 'win') AS wins,
                        COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                        COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                        ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct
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
            cur.execute(
                f"""
                SELECT
                    bucket,
                    filter_key,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'draw') / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    ROUND(AVG(player_acc)::numeric, 1) AS avg_accuracy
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
                    WHERE {where_sql} AND {MOVE_COUNT_EXPR} IS NOT NULL
                ) sub
                GROUP BY bucket, filter_key, sort_order
                ORDER BY sort_order
                """,
                params,
            )
            move_count_dist = cur.fetchall()

            # 12. Brilliant Sacrifice Moves in matching games
            cur.execute(
                f"""
                WITH ordered_moves AS (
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
                        g.played_at,
                        g.time_class,
                        g.player_color,
                        g.opening_name,
                        g.result
                    FROM moves m
                    JOIN games g ON g.game_id = m.game_id
                    WHERE {where_sql}
                      AND m.is_player = TRUE
                )
                SELECT
                    game_id,
                    ply,
                    CEIL(ply / 2.0)::int AS move_num,
                    move_san,
                    phase,
                    eval_cp,
                    prev_eval_cp,
                    next_eval_cp,
                    ROUND(COALESCE(win_pct_drop, 0)::numeric, 1) AS win_pct_drop,
                    classification,
                    played_at,
                    time_class,
                    player_color,
                    opening_name,
                    result
                FROM ordered_moves
                WHERE classification = 'brilliant'
                  AND COALESCE(win_pct_drop, 0) <= 2.0
                ORDER BY played_at DESC, ply ASC
                LIMIT 40
                """,
                params,
            )
            raw_brilliant_rows = cur.fetchall()
            brilliant_sacrifices = []
            if raw_brilliant_rows:
                cand_ids = list({r["game_id"] for r in raw_brilliant_rows})
                cur.execute(
                    "SELECT game_id, pgn_raw FROM games WHERE game_id = ANY(%s)",
                    (cand_ids,),
                )
                pgn_by_id = {r["game_id"]: r["pgn_raw"] for r in cur.fetchall()}
                sac_cache = {gid: compute_pgn_sacrifice_plies(pgn) for gid, pgn in pgn_by_id.items()}
                for r in raw_brilliant_rows:
                    sac_map = sac_cache.get(r["game_id"], {})
                    if sac_map and not sac_map.get(int(r["ply"]), False):
                        continue
                    brilliant_sacrifices.append(r)
                    if len(brilliant_sacrifices) >= 20:
                        break

            # 13. Opening Accuracy, Book Moves Before Deviation & Who Left Book First
            cur.execute(
                f"""
                SELECT
                    ROUND(AVG(
                        CASE
                            WHEN COALESCE(m.win_pct_drop, 0) <= 2 THEN 100.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 5 THEN 92.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 10 THEN 78.0
                            WHEN COALESCE(m.win_pct_drop, 0) <= 20 THEN 55.0
                            ELSE 25.0
                        END
                    )::numeric, 1) AS avg_opening_move_accuracy
                FROM moves m
                JOIN games g ON g.game_id = m.game_id
                WHERE {where_sql}
                  AND m.is_player = TRUE
                  AND m.phase = 'opening'
                """,
                params,
            )
            op_acc_row = cur.fetchone() or {}

            cur.execute(
                f"""
                SELECT
                    COALESCE(left_book_first, 'unknown') AS who_left_first,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(AVG(my_book_moves)::numeric, 1) AS avg_book_moves,
                    ROUND(AVG(player_acc)::numeric, 1) AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {MY_BOOK_MOVES_EXPR} AS my_book_moves,
                        {LEFT_BOOK_FIRST_EXPR} AS left_book_first
                    FROM games g
                    WHERE {where_sql}
                ) sub
                GROUP BY COALESCE(left_book_first, 'unknown')
                ORDER BY games DESC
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
            cur.execute(
                f"""
                SELECT
                    ep AS phase,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'draw') / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    ROUND(AVG(player_acc)::numeric, 1) AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {END_PHASE_EXPR} AS ep
                    FROM games g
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
            cur.execute(
                f"""
                SELECT
                    eg_state AS state,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'draw') / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    ROUND(AVG(player_acc)::numeric, 1) AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        {ENDGAME_ENTRY_EXPR} AS eg_state
                    FROM games g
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
            cur.execute(
                f"""
                SELECT
                    bucket_floor::text AS filter_key,
                    (bucket_floor::text || '–' || (bucket_floor + 99)::text) AS bucket,
                    COUNT(*) AS games,
                    COUNT(*) FILTER (WHERE result = 'win') AS wins,
                    COUNT(*) FILTER (WHERE result = 'draw') AS draws,
                    COUNT(*) FILTER (WHERE result = 'loss') AS losses,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'win') / NULLIF(COUNT(*), 0), 1) AS win_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'draw') / NULLIF(COUNT(*), 0), 1) AS draw_pct,
                    ROUND(100.0 * COUNT(*) FILTER (WHERE result = 'loss') / NULLIF(COUNT(*), 0), 1) AS loss_pct,
                    ROUND(AVG(player_acc)::numeric, 1) AS avg_accuracy
                FROM (
                    SELECT
                        g.result,
                        {p_acc_expr} AS player_acc,
                        (FLOOR(g.opponent_rating / 100.0)::int * 100) AS bucket_floor
                    FROM games g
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
        "terminations": terminations,
        "win_terminations": win_terminations,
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
):
    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        base_payload = _compute_insights_payload(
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
        )
        by_color = {"all": base_payload, "white": base_payload, "black": base_payload}
        if not color or color == "all":
            by_color["white"] = _compute_insights_payload(
                conn,
                time_class,
                "white",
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
            )
            by_color["black"] = _compute_insights_payload(
                conn,
                time_class,
                "black",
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
            )
        base_payload["by_color"] = by_color
        return base_payload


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
    )
    if result and result != "all":
        where_sql += " AND g.result = %s"
        params.append(result)
    if search:
        where_sql += " AND (g.opening_name ILIKE %s OR g.eco_code ILIKE %s OR g.game_id ILIKE %s)"
        like_term = f"%{search}%"
        params.extend([like_term, like_term, like_term])

    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) AS total FROM games g WHERE {where_sql}", params)
            total = cur.fetchone()["total"]

            cur.execute(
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
                    ROUND({p_acc_expr}::numeric, 1) AS accuracy,
                    ROUND({o_acc_expr}::numeric, 1) AS opp_accuracy,
                    ROUND({diff_expr}::numeric, 1) AS acc_diff,
                    ROUND(({PLAYER_CHESSCOM_EXPR})::numeric, 1) AS chesscom_accuracy,
                    ROUND(({PLAYER_LICHESS_EXPR})::numeric, 1) AS lichess_accuracy,
                    ROUND(({OPP_CHESSCOM_EXPR})::numeric, 1) AS opp_chesscom_accuracy,
                    ROUND(({OPP_LICHESS_EXPR})::numeric, 1) AS opp_lichess_accuracy,
                    ROUND((({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR}))::numeric, 1) AS chesscom_acc_diff,
                    ROUND((({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR}))::numeric, 1) AS lichess_acc_diff,
                    g.api_accuracy IS NOT NULL AS has_official_chesscom_acc,
                    {MOVE_COUNT_EXPR} AS total_moves,
                    {MY_BOOK_MOVES_EXPR} AS my_book_moves,
                    {LEFT_BOOK_FIRST_EXPR} AS left_book_first,
                    g.analyzed
                FROM games g
                WHERE {where_sql}
                ORDER BY g.played_at DESC
                LIMIT %s OFFSET %s
                """,
                [*params, limit, offset],
            )
            games = cur.fetchall()

    return {"total": total, "games": games}


@app.get("/api/games/{game_id}")
def get_game_detail(game_id: str):
    diff_expr = ACC_DIFF_EXPR
    with psycopg.connect(DB_DSN, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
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
                    ROUND(g.api_accuracy::numeric, 1) AS api_accuracy,
                    ROUND(g.computed_accuracy::numeric, 1) AS computed_accuracy,
                    ROUND(g.opp_api_accuracy::numeric, 1) AS opp_api_accuracy,
                    ROUND(g.opp_computed_accuracy::numeric, 1) AS opp_computed_accuracy,
                    ROUND(({PLAYER_CHESSCOM_EXPR})::numeric, 1) AS chesscom_accuracy,
                    ROUND(({PLAYER_LICHESS_EXPR})::numeric, 1) AS lichess_accuracy,
                    ROUND(({OPP_CHESSCOM_EXPR})::numeric, 1) AS opp_chesscom_accuracy,
                    ROUND(({OPP_LICHESS_EXPR})::numeric, 1) AS opp_lichess_accuracy,
                    ROUND((({PLAYER_CHESSCOM_EXPR}) - ({OPP_CHESSCOM_EXPR}))::numeric, 1) AS chesscom_acc_diff,
                    ROUND((({PLAYER_LICHESS_EXPR}) - ({OPP_LICHESS_EXPR}))::numeric, 1) AS lichess_acc_diff,
                    g.api_accuracy IS NOT NULL AS has_official_chesscom_acc,
                    ROUND({diff_expr}::numeric, 1) AS acc_diff,
                    {MOVE_COUNT_EXPR} AS total_moves,
                    g.pgn_raw,
                    g.analyzed
                FROM games g
                WHERE g.game_id = %s
                """,
                (game_id,),
            )
            game = cur.fetchone()
            if not game:
                raise HTTPException(status_code=404, detail="Game not found")

            cur.execute(
                """
                SELECT
                    ply,
                    move_san,
                    phase,
                    eval_cp,
                    ROUND(win_pct_drop::numeric, 1) AS win_pct_drop,
                    classification,
                    ROUND(time_spent_sec::numeric, 1) AS time_spent_sec,
                    is_player
                FROM moves
                WHERE game_id = %s
                ORDER BY ply ASC
                """,
                (game_id,),
            )
            moves = cur.fetchall()

    # If a legacy analyzed game only has player moves stored, synthesize opponent move
    # classifications from the eval_cp change before the player's next move so flags appear immediately
    has_opp_moves = any(m.get("is_player") is False for m in moves)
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
        is_player_mv = mv.get("is_player") is not False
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
            if mv.get("classification") not in ("blunder", "mistake", "inaccuracy"):
                mv["classification"] = "brilliant"
        else:
            mv["is_brilliant_sacrifice"] = False
            if mv.get("classification") == "brilliant":
                mv["classification"] = "best"

    return {"game": game, "moves": moves}
