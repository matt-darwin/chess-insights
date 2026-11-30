"""Brilliant-sacrifice detection and retroactive reclassification.

Shared by the API (live game views) and the worker (reclassification task), so it
depends only on python-chess and the db adapter.
"""

from __future__ import annotations

import io
import math
from typing import Callable, Optional

import chess
import chess.pgn

try:
    from . import db
except ImportError:  # flat layout inside the API container
    import db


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
            if (
                min_opp_val < moved_val
                or len(opp_attackers) > len(my_defenders)
                or (is_capture and (moved_val - captured_val) >= 2)
            ):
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
    if drop > 4.5:
        return False
    if eval_cp is None:
        return classification == "brilliant"
    post_wp = _cp_to_win_pct_backend(eval_cp)
    prev_wp = _cp_to_win_pct_backend(prev_eval_cp) if prev_eval_cp is not None else min(100.0, post_wp + drop)
    return (post_wp >= 42.0) and (prev_wp <= 92.0)


def backfill_brilliant_classifications(
    conn,
    backend: db.BackendType | None = None,
    progress: Optional[Callable[[str], None]] = None,
) -> int:
    """
    Retroactively evaluate existing analyzed games using stored eval_cp,
    win_pct_drop, and pgn_raw (no Stockfish re-run required) so previously ingested
    games reflect updated sacrifice & brilliant move classification rules.

    Returns the number of moves whose classification changed. Errors propagate to
    the caller so the run can be recorded as failed.
    """
    report = progress or (lambda _msg: None)
    with conn.cursor() as cur:
        db.execute(
            cur,
            """
            SELECT DISTINCT g.game_id, g.pgn_raw
            FROM games g
            JOIN moves m ON m.game_id = g.game_id
            WHERE g.analyzed = TRUE
              AND g.pgn_raw IS NOT NULL
              AND m.classification IN ('brilliant', 'great', 'best')
              AND COALESCE(m.win_pct_drop, 0) <= 4.5
            """,
        )
        games_rows = cur.fetchall()
    total = len(games_rows)
    report(f"Checking {total} games for brilliant sacrifices...")
    if not games_rows:
        return 0

    updated_count = 0
    with conn.cursor() as cur:
        for g_idx, g_row in enumerate(games_rows, start=1):
            gid, pgn_raw = (g_row["game_id"], g_row["pgn_raw"]) if isinstance(g_row, dict) else g_row[:2]
            sac_map = compute_pgn_sacrifice_plies(pgn_raw)
            if sac_map:
                cur.execute(
                    """
                    SELECT ply, eval_cp, win_pct_drop, classification, is_player
                    FROM moves
                    WHERE game_id = %s
                    ORDER BY ply ASC
                    """,
                    (gid,),
                )
                m_rows = [
                    r if isinstance(r, dict) else dict(zip(
                        ("ply", "eval_cp", "win_pct_drop", "classification", "is_player"), r
                    ))
                    for r in cur.fetchall()
                ]
                for idx, mr in enumerate(m_rows):
                    ply_num = int(mr["ply"] or 0)
                    if ply_num <= 8:
                        continue
                    is_sac = sac_map.get(ply_num, False)
                    raw_eval = mr["eval_cp"]
                    raw_prev = m_rows[idx - 1]["eval_cp"] if idx > 0 else None
                    is_pl = mr["is_player"] not in (False, 0)
                    mover_eval = raw_eval if is_pl else (-raw_eval if raw_eval is not None else None)
                    mover_prev = raw_prev if is_pl else (-raw_prev if raw_prev is not None else None)
                    qualifies = is_brilliant_sacrifice_move(
                        is_sac,
                        mr["classification"] or "",
                        mr["win_pct_drop"] or 0.0,
                        mover_eval,
                        mover_prev,
                    )
                    if qualifies and mr["classification"] in ("great", "best"):
                        cur.execute(
                            "UPDATE moves SET classification = 'brilliant' WHERE game_id = %s AND ply = %s",
                            (gid, ply_num),
                        )
                        updated_count += 1
                    elif not qualifies and mr["classification"] == "brilliant":
                        cur.execute(
                            "UPDATE moves SET classification = 'best' WHERE game_id = %s AND ply = %s",
                            (gid, ply_num),
                        )
                        updated_count += 1
            if g_idx % 200 == 0 or g_idx == total:
                conn.commit()
                report(f"Reclassified {g_idx}/{total} games ({updated_count} moves changed)")
    conn.commit()
    return updated_count
