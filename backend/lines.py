"""Engine best moves and lines ("what should have been played") for each ply.

For every ply, moves.best_move_san / best_line / alt_move_san describe the position *before*
that move: Stockfish's top choice, its principal variation (space-separated SAN) and its
second choice. New analyses store them as they go (ingest.py). Games analysed before these
columns existed get them on demand (`ensure_lines`) the first time they are opened or
reviewed, using the same node budget as the analysis.
"""
from __future__ import annotations

import io
import os
import shutil
import threading
from typing import Optional

import chess
import chess.engine
import chess.pgn

try:
    from backend import db
except ImportError:  # flat layout inside the API container
    import db

LINE_PLIES = 8           # moves of the principal variation to keep
ENGINE_NODES = int(os.getenv("ENGINE_NODES", "25000"))
ENGINE_TIME_CAP = float(os.getenv("ENGINE_TIME_CAP", "0.04"))
# On-demand lines search a little deeper than the bulk analysis so the lines read better,
# but stay around a tenth of a second per position.
LINES_NODES = int(os.getenv("LINES_NODES", "60000"))
LINES_TIME_CAP = float(os.getenv("LINES_TIME_CAP", "0.12"))
# On demand, only positions where the move cost something get a line; the rest were the
# engine's choice or as good, and are marked done with empty values.
LINES_MIN_DROP = 1.0


def stockfish_path() -> Optional[str]:
    path = os.getenv("STOCKFISH_PATH") or shutil.which("stockfish") or "/usr/games/stockfish"
    return path if path and os.path.exists(path) else None


def line_fields(board: chess.Board, pv: Optional[list], pv2_move: Optional[chess.Move],
                max_plies: int = LINE_PLIES) -> tuple[str, str, str]:
    """(best SAN, line SAN, second-choice SAN) for `board` (position before the move).

    Empty strings (not None) when the engine gave nothing, so the ply counts as done.
    """
    best_san, line, alt_san = "", [], ""
    if pv:
        b = board.copy(stack=False)
        for mv in pv[:max_plies]:
            if mv not in b.legal_moves:
                break
            line.append(b.san(mv))
            b.push(mv)
        best_san = line[0] if line else ""
    if pv2_move is not None and pv2_move in board.legal_moves:
        alt_san = board.san(pv2_move)
    text = " ".join(line)
    while len(text) > 255:
        line.pop()
        text = " ".join(line)
    return best_san[:16], text, alt_san[:16]


_engine_lock = threading.Lock()


class _NoLock:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_no_lock = _NoLock()


def ensure_lines(conn, backend: str, game_id: str) -> int:
    """Compute and store best moves/lines for every ply of a game that lacks them.

    Returns the number of plies filled. No-op (0) when all plies already have them, the
    game isn't analysed, or Stockfish isn't installed.
    """
    with conn.cursor() as cur:
        db.execute(cur, """
            SELECT ply, win_pct_drop, classification FROM moves
            WHERE game_id = %s AND best_move_san IS NULL ORDER BY ply
        """, [game_id])
        rows = [r if isinstance(r, dict) else dict(zip(("ply", "win_pct_drop", "classification"), r))
                for r in cur.fetchall()]
        if not rows:
            return 0
        costly = {"good", "inaccuracy", "mistake", "miss", "blunder"}
        missing = {int(r["ply"]) for r in rows
                   if (r["win_pct_drop"] or 0) >= LINES_MIN_DROP or r["classification"] in costly}
        skipped = {int(r["ply"]) for r in rows} - missing
        db.execute(cur, "SELECT pgn_raw FROM games WHERE game_id = %s", [game_id])
        row = cur.fetchone()
    pgn = (row["pgn_raw"] if isinstance(row, dict) else row[0]) if row else None
    engine_path = stockfish_path()
    if not pgn or not engine_path:
        return 0
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        return 0

    updates: dict[int, tuple[str, str, str]] = {p: ("", "", "") for p in skipped}
    limit = chess.engine.Limit(nodes=LINES_NODES, time=LINES_TIME_CAP)
    with _engine_lock if missing else _no_lock:  # one engine at a time per API instance
        engine = chess.engine.SimpleEngine.popen_uci(engine_path) if missing else None
        try:
            if engine:
                engine.configure({"Hash": 64})
            board = game.board()
            for ply, move in enumerate(game.mainline_moves(), start=1):
                if engine and ply in missing:
                    infos = engine.analyse(board, limit, multipv=2, game=game_id)
                    if isinstance(infos, dict):
                        infos = [infos]
                    pv = infos[0].get("pv") if infos else None
                    pv2 = infos[1].get("pv", [None])[0] if len(infos) > 1 and infos[1].get("pv") else None
                    updates[ply] = line_fields(board, pv, pv2)
                board.push(move)
        finally:
            if engine:
                engine.quit()

    if not updates:
        return 0
    plies = sorted(updates)
    cols = {"best_move_san": 0, "best_line": 1, "alt_move_san": 2}
    sets, params = [], []
    for col, idx in cols.items():
        sets.append(f"{col} = CASE ply {' '.join(['WHEN %s THEN %s'] * len(plies))} END")
        for p in plies:
            params += [p, updates[p][idx]]
    with conn.cursor() as cur:
        db.execute(cur, f"""
            UPDATE moves SET {', '.join(sets)}
            WHERE game_id = %s AND ply IN ({', '.join(['%s'] * len(plies))})
        """, params + [game_id] + plies)
    conn.commit()
    return len(plies)
