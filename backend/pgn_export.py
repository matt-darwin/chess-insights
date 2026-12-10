"""Annotated PGN export, in the form a Lichess study accepts (Study > Add chapter > PGN).

Each game keeps chess.com's headers and [%clk] times and gains:
  * [%eval] after every analysed move (pawns, from White's side, as Lichess writes them),
  * ?!, ?, ?? (and !, !!) on inaccuracies, mistakes/misses, blunders, great and brilliant moves,
    with the engine's better line as a variation on the mistakes,
  * your own analysis lines from the replay board as variations, with their notes,
  * the saved Gemini review: summary and lesson before the first move, turning-point comments
    on their moves.
Games come out oldest first; Lichess makes one chapter per game (up to 64 per study).
"""
from __future__ import annotations

import io
import json
from typing import Optional

import chess
import chess.pgn

try:
    from backend import ai, db, variations
except ImportError:  # flat layout inside the API container
    import ai
    import db
    import variations

LICHESS_STUDY_CHAPTERS = 64
MAX_EXPORT_GAMES = 500

# What goes into the export, each one a tick box in the export window (all on by default).
# Clock times and your own analysis lines are always kept.
DEFAULT_OPTIONS = {
    "engine_lines": True,   # the engine's better line as a variation on mistakes
    "evals": True,          # [%eval] after each move (and at the end of your lines)
    "categories": True,     # ?! ? ?? ! !! on the moves
    "annotations": True,    # Gemini review comments
}

NAGS = {
    "inaccuracy": chess.pgn.NAG_DUBIOUS_MOVE,    # ?!
    "mistake": chess.pgn.NAG_MISTAKE,            # ?
    "miss": chess.pgn.NAG_MISTAKE,               # ?
    "blunder": chess.pgn.NAG_BLUNDER,            # ??
    "great": chess.pgn.NAG_GOOD_MOVE,            # !
    "brilliant": chess.pgn.NAG_BRILLIANT_MOVE,   # !!
}
SHOW_BETTER = {"inaccuracy", "mistake", "miss", "blunder"}
MAX_BETTER_PLIES = 10
BOOK_PLACEHOLDER_CP = 20   # ingest.py's eval for the opening plies it doesn't analyse
BOOK_PLIES_MAX = 12


def _clean(text) -> str:
    """PGN comments end at '}', so keep it out of free text."""
    return " ".join(str(text or "").replace("{", "(").replace("}", ")").split())


def _eval_tag(eval_cp, player_white: bool) -> Optional[str]:
    if eval_cp is None:
        return None
    cp = int(eval_cp) if player_white else -int(eval_cp)
    return f"[%eval {cp / 100:.2f}]"


def _clock_tag(seconds) -> Optional[str]:
    if seconds is None:
        return None
    s = max(0.0, float(seconds))
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    frac = s - int(s)
    return f"[%clk {h}:{m:02d}:{sec:02d}{f'{frac:.1f}'[1:] if frac >= 0.05 else ''}]"


def _add_line(parent: chess.pgn.GameNode, sans: list[str], limit: Optional[int] = None):
    """Add `sans` as a variation below `parent` (legal moves only). Returns (first, last) nodes."""
    board = parent.board()
    first = node = None
    for san in sans[:limit] if limit else sans:
        try:
            move = board.parse_san(san)
        except ValueError:
            break
        node = (parent if node is None else node).add_variation(move)
        first = first or node
        board.push(move)
    return first, node


def _latest_reviews(conn, backend, game_ids: list[str]) -> dict[str, dict]:
    """The newest saved Gemini review of each game (deep or normal)."""
    if not game_ids:
        return {}
    ai.ensure_cache_table(conn, backend)
    out: dict[str, tuple] = {}
    with conn.cursor() as cur:
        ph = ", ".join(["%s"] * len(game_ids))
        db.execute(cur, f"SELECT subject, result, created_at FROM ai_analyses "
                        f"WHERE kind IN ('game', 'game-deep') AND subject IN ({ph})", tuple(game_ids))
        for row in cur.fetchall():
            if not isinstance(row, dict):
                row = dict(zip(("subject", "result", "created_at"), row))
            prev = out.get(row["subject"])
            if prev is None or row["created_at"] > prev[0]:
                try:
                    out[row["subject"]] = (row["created_at"], json.loads(row["result"]))
                except ValueError:
                    pass
    return {gid: v[1] for gid, v in out.items()}


def _annotate(row: dict, moves: list[dict], review: Optional[dict], opts: dict = DEFAULT_OPTIONS) -> Optional[str]:
    game = chess.pgn.read_game(io.StringIO(row.get("pgn_raw") or ""))
    if game is None:
        return None
    player_white = (row.get("player_color") or "white") == "white"
    by_ply = {int(m["ply"]): m for m in moves}
    # Stockfish skips the opening book plies and stores a placeholder eval for them.
    for ply in range(1, BOOK_PLIES_MAX + 1):
        m = by_ply.get(ply)
        if not m or m.get("eval_cp") != BOOK_PLACEHOLDER_CP:
            break
        m["eval_cp"] = None
    if not opts.get("annotations"):
        review = None
    tps: dict[int, list[dict]] = {}
    for tp in (review or {}).get("turning_points") or []:
        try:
            tps.setdefault(int(tp.get("ply")), []).append(tp)
        except (TypeError, ValueError):
            continue

    game.headers["Annotator"] = "Chess Insights"
    if review:
        intro = [f"Gemini: {_clean(review.get('summary'))}"] if review.get("summary") else []
        if review.get("lesson"):
            intro.append(f"Lesson: {_clean(review['lesson'])}")
        game.comment = " ".join(intro)

    nodes = list(game.mainline())
    for ply, node in enumerate(nodes, start=1):
        clock = node.clock()
        m = by_ply.get(ply) or {}
        cls = (m.get("classification") or "").lower()
        texts = [_clean(tp.get("comment")) for tp in tps.get(ply, []) if tp.get("comment")]
        for tp in tps.get(ply, []):
            better = tp.get("better") or {}
            if better.get("idea"):
                texts.append(f"Better: {_clean(better.get('move'))}. {_clean(better['idea'])}".strip())
        evals = _eval_tag(m.get("eval_cp"), player_white) if opts.get("evals") else None
        tags = [t for t in (evals, _clock_tag(clock)) if t]
        node.comment = " ".join(texts + tags)
        if opts.get("categories") and cls in NAGS:
            node.nags = {NAGS[cls]}

        # The engine's better line, as an alternative to a mistake.
        best = (m.get("best_line") or m.get("best_move_san") or "").split()
        if opts.get("engine_lines") and cls in SHOW_BETTER and best and best[0] != node.san():
            first, _ = _add_line(node.parent, best, MAX_BETTER_PLIES)
            if first is not None:
                first.starting_comment = "Engine"

    # Your own analysis lines from the replay board.
    for v in sorted(variations.parse(row.get("variations")), key=lambda v: (v.get("ply") or 0)):
        ply = int(v.get("ply") or 0)
        sans = list(v.get("moves") or [])
        if not sans or not 1 <= ply <= len(nodes) + 1:
            continue
        if ply <= len(nodes):
            parent = nodes[ply - 1].parent
        else:  # continues after the game's end: shown as an alternative to the last move
            if not nodes:
                continue
            parent = nodes[-1].parent
            sans = [nodes[-1].san()] + sans
        first, last = _add_line(parent, sans)
        if first is None:
            continue
        first.starting_comment = " ".join(x for x in ("My line:", _clean(v.get("note"))) if x)
        if last is not None and opts.get("evals"):
            if v.get("final") == "checkmate" or v.get("mate") == 0:
                tag = None  # the board already shows it
            elif v.get("mate") is not None:  # mate in N, from the player's side like eval_cp
                tag = f"[%eval #{int(v['mate']) if player_white else -int(v['mate'])}]"
            else:
                tag = _eval_tag(v.get("eval_cp"), player_white)
            if tag:
                last.comment = " ".join(x for x in (last.comment, tag) if x)

    exporter = chess.pgn.StringExporter(headers=True, variations=True, comments=True, columns=None)
    return game.accept(exporter).strip()


def export(conn, backend, game_ids: list[str], options: Optional[dict] = None) -> dict:
    """Annotated PGN of the given games, oldest first. `options` switches parts off (see
    DEFAULT_OPTIONS)."""
    opts = {**DEFAULT_OPTIONS, **{k: bool(v) for k, v in (options or {}).items() if k in DEFAULT_OPTIONS}}
    ids = list(dict.fromkeys(str(g).strip() for g in game_ids if str(g).strip()))[:MAX_EXPORT_GAMES]
    if not ids:
        return {"games": [], "skipped": []}
    ph = ", ".join(["%s"] * len(ids))
    with conn.cursor() as cur:
        db.execute(cur, f"SELECT game_id, played_at, player_color, pgn_raw, variations FROM games "
                        f"WHERE game_id IN ({ph})", tuple(ids))
        rows = [r if isinstance(r, dict) else dict(zip(
            ("game_id", "played_at", "player_color", "pgn_raw", "variations"), r)) for r in cur.fetchall()]
        db.execute(cur, f"SELECT game_id, ply, eval_cp, classification, best_move_san, best_line "
                        f"FROM moves WHERE game_id IN ({ph}) ORDER BY game_id, ply", tuple(ids))
        moves: dict[str, list[dict]] = {}
        for m in cur.fetchall():
            if not isinstance(m, dict):
                m = dict(zip(("game_id", "ply", "eval_cp", "classification", "best_move_san", "best_line"), m))
            moves.setdefault(str(m["game_id"]), []).append(m)
    reviews = _latest_reviews(conn, backend, ids) if opts["annotations"] else {}

    found = {str(r["game_id"]) for r in rows}
    skipped = [{"game_id": g, "reason": "not found"} for g in ids if g not in found]
    out = []
    for row in sorted(rows, key=lambda r: r["played_at"]):
        gid = str(row["game_id"])
        try:
            pgn = _annotate(row, moves.get(gid, []), reviews.get(gid), opts)
        except Exception as exc:  # one odd game shouldn't sink the export
            pgn = None
            print(f"PGN export: game {gid} failed: {exc}")
        if pgn:
            out.append({"game_id": gid, "pgn": pgn, "reviewed": gid in reviews})
        else:
            skipped.append({"game_id": gid, "reason": "moves can't be read"})
    return {"games": out, "skipped": skipped}
