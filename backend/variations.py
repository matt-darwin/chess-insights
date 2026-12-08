"""Your own analysis lines ("variations") stored alongside a game.

A variation is an alternative to one of the game's moves: `ply` is the game move it
replaces (the line starts from the position before that move, like the engine's lines),
`moves` are SAN moves from there. They live as a JSON list in games.variations (one
column rather than a new table: the SingleStore free tier caps the number of tables).

Every move is checked against the rules on save, and Stockfish evaluates where the line
ends (from the player's point of view, like the game's own evals).
"""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

import chess
import chess.engine
import chess.pgn

try:
    from backend import db, lines
except ImportError:  # flat layout inside the API container
    import db
    import lines

MAX_VARIATIONS = 100      # per game
MAX_MOVES = 80            # per variation (plies)
MAX_NOTE = 1000           # characters
EVAL_NODES = 150_000
EVAL_TIME_CAP = 0.3


class VariationError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse(raw) -> list[dict]:
    if not raw:
        return []
    try:
        data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except ValueError:
        return []
    return [v for v in data if isinstance(v, dict) and v.get("id")] if isinstance(data, list) else []


def load(conn, game_id: str) -> tuple[list[dict], dict]:
    """(variations, game row with pgn_raw / player_color) for a game."""
    with conn.cursor() as cur:
        db.execute(cur, "SELECT game_id, pgn_raw, player_color, variations FROM games WHERE game_id = %s",
                   (game_id,))
        row = cur.fetchone()
    if not row:
        raise LookupError("Game not found")
    if not isinstance(row, dict):
        row = dict(zip(("game_id", "pgn_raw", "player_color", "variations"), row))
    return parse(row.get("variations")), row


def _store(conn, game_id: str, variations: list[dict]) -> None:
    with conn.cursor() as cur:
        db.execute(cur, "UPDATE games SET variations = %s WHERE game_id = %s",
                   (json.dumps(variations, separators=(",", ":")) if variations else None, game_id))
    conn.commit()


def _board_before(pgn: str, ply: int) -> chess.Board:
    game = chess.pgn.read_game(io.StringIO(pgn or ""))
    if game is None:
        raise VariationError("This game's moves can't be read")
    board = game.board()
    mainline = list(game.mainline_moves())
    if not 1 <= ply <= len(mainline) + 1:  # len + 1: a line continuing after the game's end
        raise VariationError(f"Move {ply} isn't in this game")
    for mv in mainline[: ply - 1]:
        board.push(mv)
    return board


def _check_moves(board: chess.Board, moves: list[str]) -> tuple[list[str], chess.Board]:
    """Normalised SAN for `moves` from `board` (raises on the first illegal move)."""
    if not moves:
        raise VariationError("A line needs at least one move")
    if len(moves) > MAX_MOVES:
        raise VariationError(f"Lines can be at most {MAX_MOVES} moves")
    b = board.copy(stack=False)
    sans = []
    for i, san in enumerate(moves):
        try:
            mv = b.parse_san(str(san).strip())
        except ValueError:
            raise VariationError(f"Move {i + 1} of the line ({san}) isn't legal there") from None
        sans.append(b.san(mv))
        b.push(mv)
    return sans, b


def _evaluate(board: chess.Board, player_color: str) -> dict:
    """Stockfish's verdict on the final position, player's point of view."""
    path = lines.stockfish_path()
    if board.is_game_over():
        outcome = board.outcome()
        if outcome and outcome.winner is not None:
            mine = (outcome.winner == chess.WHITE) == (player_color == "white")
            return {"eval_cp": 10000 if mine else -10000, "mate": 0, "final": "checkmate"}
        return {"eval_cp": 0, "mate": None, "final": "draw"}
    if not path:
        return {}
    pov = chess.WHITE if player_color == "white" else chess.BLACK
    with lines._engine_lock:
        engine = chess.engine.SimpleEngine.popen_uci(path)
        try:
            info = engine.analyse(board, chess.engine.Limit(nodes=EVAL_NODES, time=EVAL_TIME_CAP))
        finally:
            engine.quit()
    score = info.get("score")
    if score is None:
        return {}
    s = score.pov(pov)
    out = {"eval_cp": s.score(mate_score=10000), "mate": s.mate()}
    pv = info.get("pv") or []
    if pv:
        out["engine_next"] = board.san(pv[0])
    return out


def create(conn, game_id: str, ply: int, moves: list[str], note: str = "",
           by: Optional[str] = None) -> tuple[dict, list[dict]]:
    variations, game = load(conn, game_id)
    if len(variations) >= MAX_VARIATIONS:
        raise VariationError(f"A game can have at most {MAX_VARIATIONS} lines")
    board = _board_before(game["pgn_raw"], int(ply))
    sans, end = _check_moves(board, moves)
    v = {
        "id": uuid.uuid4().hex[:12],
        "ply": int(ply),
        "moves": sans,
        "note": (note or "").strip()[:MAX_NOTE],
        "created_at": _now(),
        "updated_at": _now(),
        "by": by,
        **_evaluate(end, game["player_color"]),
    }
    variations.append(v)
    _store(conn, game_id, variations)
    return v, variations


def update(conn, game_id: str, variation_id: str, moves: Optional[list[str]] = None,
           note: Optional[str] = None) -> tuple[dict, list[dict]]:
    variations, game = load(conn, game_id)
    v = next((x for x in variations if x["id"] == variation_id), None)
    if v is None:
        raise LookupError("Line not found")
    if moves is not None:
        board = _board_before(game["pgn_raw"], int(v["ply"]))
        sans, end = _check_moves(board, moves)
        for k in ("eval_cp", "mate", "final", "engine_next"):
            v.pop(k, None)
        v.update(moves=sans, **_evaluate(end, game["player_color"]))
    if note is not None:
        v["note"] = note.strip()[:MAX_NOTE]
    v["updated_at"] = _now()
    _store(conn, game_id, variations)
    return v, variations


def delete(conn, game_id: str, variation_id: str) -> list[dict]:
    variations, _ = load(conn, game_id)
    kept = [v for v in variations if v["id"] != variation_id]
    if len(kept) == len(variations):
        raise LookupError("Line not found")
    _store(conn, game_id, kept)
    return kept
