"""Re-apply move classification rules to analyzed games from stored data (no engine).

For every analyzed game this recomputes each move's class from the stored evaluations:
  brilliant  sacrifice detected from the PGN + brilliance rules (brilliance.py)
  great      needs moves.alt_eval_cp (second-best line); games analyzed before that column
             existed keep their current "great" marks until a full re-analysis
  miss       failed to punish the opponent's error (classification.is_miss)
Base classes (best/good/inaccuracy/mistake/blunder) are kept as stored, because older
analyses used different thresholds; a move losing a special class falls back to the
threshold class for its win% drop.
and fills moves.clock_sec (clock remaining after the move) from the PGN's [%clk] tags
where it is missing.

Only changed rows are written, in bulk: each chunk is staged in `moves_update_stage` and
applied with one joined UPDATE, which matters against a remote (cloud) database.
"""

from __future__ import annotations

import io
import os
import re
from collections import Counter
from typing import Callable, Optional

import chess
import chess.pgn

try:
    from . import brilliance, db
    from .classification import (
        ERROR_CLASSES,
        cp_to_win_pct,
        is_great_move,
        is_miss,
        threshold_class,
    )
except ImportError:  # flat layout inside the API container
    import brilliance
    import db
    from classification import ERROR_CLASSES, cp_to_win_pct, is_great_move, is_miss, threshold_class

SKIP_OPENING_PLIES = int(os.getenv("SKIP_OPENING_PLIES", "8"))
CHUNK_GAMES = 200
CLK_REGEX = re.compile(r"\[%clk\s+(\d+):(\d+):(\d+(?:\.\d+)?)\]")
STAGE_TABLE = "moves_update_stage"
BASE_CLASSES = ("best", "good", "inaccuracy", "mistake", "blunder")


def parse_clock(comment: str) -> Optional[float]:
    m = CLK_REGEX.search(comment or "")
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def parse_pgn(pgn_raw: Optional[str]) -> tuple[dict[int, bool], dict[int, float]]:
    """Return ({ply: is_true_sacrifice}, {ply: clock_after_move_sec}) from one PGN parse."""
    sacrifices: dict[int, bool] = {}
    clocks: dict[int, float] = {}
    if not pgn_raw:
        return sacrifices, clocks
    try:
        game = chess.pgn.read_game(io.StringIO(pgn_raw))
    except Exception:
        return sacrifices, clocks
    if game is None:
        return sacrifices, clocks
    board = game.board()
    for ply, node in enumerate(game.mainline(), start=1):
        move = node.move
        try:
            sacrifices[ply] = brilliance.evaluate_true_sacrifice_on_board(board, move, board.turn)
        except Exception:
            sacrifices[ply] = False
        board.push(move)
        clk = parse_clock(node.comment)
        if clk is not None:
            clocks[ply] = clk
    return sacrifices, clocks


def classify_stored_moves(rows: list[dict], sacrifices: dict[int, bool]) -> dict[int, str]:
    """New classification per ply for one game's moves (sorted by ply)."""
    out: dict[int, str] = {}
    for idx, row in enumerate(rows):
        ply = int(row["ply"])
        if ply <= SKIP_OPENING_PLIES or row["eval_cp"] is None or idx == 0:
            continue  # book moves are not engine-evaluated
        prev = rows[idx - 1]
        if prev["eval_cp"] is None:
            continue
        mover_is_player = row["is_player"] not in (False, 0)

        def mover_wp(cp: int) -> float:
            wp = cp_to_win_pct(cp)
            return wp if mover_is_player else 100.0 - wp

        prev_wp = mover_wp(prev["eval_cp"])
        post_wp = mover_wp(row["eval_cp"])
        drop = float(row["win_pct_drop"] or 0.0)
        opp_prev_drop = float(prev["win_pct_drop"] or 0.0) if int(prev["ply"]) > SKIP_OPENING_PLIES else 0.0
        second_wp = mover_wp(row["alt_eval_cp"]) if row["alt_eval_cp"] is not None else None
        stored = row["classification"]
        # Keep the stored base class (best/good/.../blunder): older analyses used different
        # thresholds, and re-bucketing them would silently shift historical stats. Only the
        # special classes (brilliant / great / miss) are re-derived; when a special class no
        # longer applies, the move falls back to the threshold class for its win% drop.
        # (A demoted brilliant becomes "best", as the original brilliance backfill did.)
        if stored in BASE_CLASSES:
            base = stored
        elif stored == "brilliant":
            base = "best"
        else:
            base = threshold_class(drop)

        mover_eval = row["eval_cp"] if mover_is_player else -row["eval_cp"]
        mover_prev = prev["eval_cp"] if mover_is_player else -prev["eval_cp"]
        if stored in ("best", "great", "brilliant") and brilliance.is_brilliant_sacrifice_move(
            sacrifices.get(ply, False), base, drop, mover_eval, mover_prev
        ):
            new = "brilliant"
        elif second_wp is not None and is_great_move(drop, prev_wp, post_wp, second_wp):
            new = "great"
        elif second_wp is None and row["classification"] == "great":
            new = "great"  # can't re-evaluate without the second-best line; keep it
        elif base in ERROR_CLASSES and is_miss(drop, prev_wp, post_wp, opp_prev_drop):
            new = "miss"
        else:
            new = base
        out[ply] = new
    return out


def _ensure_stage_table(conn, backend: db.BackendType) -> None:
    extra = ", SHARD KEY (game_id)" if backend == "singlestore" else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {STAGE_TABLE} (
                game_id VARCHAR(64) NOT NULL,
                ply INT NOT NULL,
                classification VARCHAR(16),
                clock_sec FLOAT{extra}
            )
            """
        )
        cur.execute(f"DELETE FROM {STAGE_TABLE}")
    conn.commit()


def _apply_updates(conn, backend: db.BackendType, updates: list[tuple]) -> None:
    if not updates:
        return
    with conn.cursor() as cur:
        cur.executemany(
            f"INSERT INTO {STAGE_TABLE} (game_id, ply, classification, clock_sec) VALUES (%s, %s, %s, %s)",
            updates,
        )
        if backend == "singlestore":
            cur.execute(
                f"""
                UPDATE moves m JOIN {STAGE_TABLE} s ON m.game_id = s.game_id AND m.ply = s.ply
                SET m.classification = COALESCE(s.classification, m.classification),
                    m.clock_sec = COALESCE(s.clock_sec, m.clock_sec)
                """
            )
        else:
            cur.execute(
                f"""
                UPDATE moves m
                SET classification = COALESCE(s.classification, m.classification),
                    clock_sec = COALESCE(s.clock_sec, m.clock_sec)
                FROM {STAGE_TABLE} s
                WHERE m.game_id = s.game_id AND m.ply = s.ply
                """
            )
        cur.execute(f"DELETE FROM {STAGE_TABLE}")
    conn.commit()


def reclassify_moves(
    conn,
    backend: db.BackendType,
    progress: Optional[Callable[[str], None]] = None,
) -> dict:
    report = progress or (lambda _msg: None)
    db.ensure_schema(conn, backend=backend)
    _ensure_stage_table(conn, backend)

    with conn.cursor() as cur:
        cur.execute(
            "SELECT game_id FROM games WHERE analyzed = TRUE AND pgn_raw IS NOT NULL ORDER BY game_id"
        )
        game_ids = [r[0] if not isinstance(r, dict) else r["game_id"] for r in cur.fetchall()]
    total = len(game_ids)
    report(f"Reclassifying moves in {total} games...")

    transitions: Counter = Counter()
    clocks_filled = 0
    moves_without_alt = 0
    cols = ("game_id", "ply", "eval_cp", "win_pct_drop", "classification", "is_player",
            "alt_eval_cp", "clock_sec")

    for start in range(0, total, CHUNK_GAMES):
        chunk = game_ids[start:start + CHUNK_GAMES]
        marks = ", ".join(["%s"] * len(chunk))
        with conn.cursor() as cur:
            cur.execute(f"SELECT game_id, pgn_raw FROM games WHERE game_id IN ({marks})", chunk)
            pgns = {(r[0] if not isinstance(r, dict) else r["game_id"]):
                    (r[1] if not isinstance(r, dict) else r["pgn_raw"]) for r in cur.fetchall()}
            cur.execute(
                f"SELECT {', '.join(cols)} FROM moves WHERE game_id IN ({marks}) ORDER BY game_id, ply",
                chunk,
            )
            by_game: dict[str, list[dict]] = {}
            for r in cur.fetchall():
                row = r if isinstance(r, dict) else dict(zip(cols, r))
                by_game.setdefault(row["game_id"], []).append(row)

        updates: list[tuple] = []
        for gid in chunk:
            rows = by_game.get(gid, [])
            if not rows:
                continue
            sacrifices, clocks = parse_pgn(pgns.get(gid))
            new_classes = classify_stored_moves(rows, sacrifices)
            for row in rows:
                ply = int(row["ply"])
                if ply > SKIP_OPENING_PLIES and row["alt_eval_cp"] is None and row["eval_cp"] is not None:
                    moves_without_alt += 1
                new_cls = new_classes.get(ply)
                cls_update = new_cls if new_cls is not None and new_cls != row["classification"] else None
                clk_update = clocks.get(ply) if row["clock_sec"] is None else None
                if cls_update is not None:
                    transitions[(row["classification"], new_cls)] += 1
                if clk_update is not None:
                    clocks_filled += 1
                if cls_update is not None or clk_update is not None:
                    updates.append((gid, ply, cls_update, clk_update))
        _apply_updates(conn, backend, updates)
        done = min(start + CHUNK_GAMES, total)
        report(
            f"Reclassified {done}/{total} games "
            f"({sum(transitions.values())} moves changed, {clocks_filled} clock times filled)"
        )

    gained = Counter()
    lost = Counter()
    for (old, new), n in transitions.items():
        gained[new] += n
        lost[old] += n
    return {
        "games": total,
        "changed": sum(transitions.values()),
        "gained": dict(gained),
        "lost": dict(lost),
        "clocks_filled": clocks_filled,
        "moves_without_alt": moves_without_alt,
    }


def summarize(stats: dict) -> str:
    parts = [f"Reclassified {stats['games']} games: {stats['changed']} moves changed"]
    net = []
    for cls in ("brilliant", "great", "miss"):
        delta = stats["gained"].get(cls, 0) - stats["lost"].get(cls, 0)
        if delta:
            net.append(f"{cls} {delta:+d}")
    if net:
        parts.append("(" + ", ".join(net) + ")")
    msg = " ".join(parts)
    if stats["clocks_filled"]:
        msg += f"; filled {stats['clocks_filled']} clock times"
    if stats["moves_without_alt"]:
        msg += (
            f". Great moves weren't re-evaluated for {stats['moves_without_alt']} moves analyzed "
            "before second-best evaluations were stored; run a Full re-analysis to include them"
        )
    return msg
