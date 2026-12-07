import atexit
import io
import math
import multiprocessing
import os
import re
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed, wait as wait_futures
from datetime import datetime, timezone
from urllib.parse import urlparse

import chess
import chess.engine
import chess.pgn
import requests
from dotenv import load_dotenv

from backend import db, jobs, lines, reclassify, sessions
from backend.classification import classify_move, cp_to_win_pct

load_dotenv()

CHESS_USERNAME = os.getenv("CHESS_USERNAME", "your_username")
CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "you@example.com")
DB_BACKEND = db.get_backend()
DB_DSN = db.get_dsn(backend=DB_BACKEND)
STOCKFISH_PATH = os.getenv("STOCKFISH_PATH") or shutil.which("stockfish") or "/usr/bin/stockfish"

ANALYSIS_WORKERS = int(os.getenv("ANALYSIS_WORKERS", str(max(1, (os.cpu_count() or 4) - 1))))
ENGINE_NODES = int(os.getenv("ENGINE_NODES", "25000"))
ENGINE_TIME_CAP = float(os.getenv("ENGINE_TIME_CAP", "0.04"))
ENGINE_HASH_MB = int(os.getenv("ENGINE_HASH_MB", "128"))
SKIP_OPENING_PLIES = int(os.getenv("SKIP_OPENING_PLIES", "8"))
ANALYSIS_BATCH_LIMIT = int(os.getenv("ANALYSIS_BATCH_LIMIT", "25000"))
COMMIT_CHUNK_SIZE = int(os.getenv("COMMIT_CHUNK_SIZE", "50"))
SYNC_ONLY = os.getenv("SYNC_ONLY", "false").lower() in ("1", "true", "yes")
ONLY_LATEST_ARCHIVE = os.getenv("ONLY_LATEST_ARCHIVE", "false").lower() in ("1", "true", "yes")
# "Recent" syncs (ONLY_LATEST_ARCHIVE / the latest & sync_only modes) fetch this many monthly
# archives, so games from the end of last month are not missed just after a month boundary.
RECENT_ARCHIVES = 2
ARCHIVES_LIMIT = int(os.getenv("ARCHIVES_LIMIT", "0"))
REANALYZE_ALL = os.getenv("REANALYZE_ALL", "false").lower() in ("1", "true", "yes")

HEADERS = {
    "User-Agent": f"PersonalChessInsights/1.0 ({CONTACT_EMAIL})",
    "Accept-Encoding": "gzip",
}

CLK_REGEX = re.compile(r"\[%clk\s+(\d+):(\d+):(\d+(?:\.\d+)?)\]")

_worker_engine: chess.engine.SimpleEngine | None = None

PIECE_VALUES = {
    chess.PAWN: 1,
    chess.KNIGHT: 3,
    chess.BISHOP: 3,
    chess.ROOK: 5,
    chess.QUEEN: 9,
}


def _shutdown_worker_engine():
    global _worker_engine
    if _worker_engine is not None:
        try:
            _worker_engine.quit()
        except Exception:
            pass
        _worker_engine = None


def _init_worker(engine_path: str, hash_mb: int):
    global _worker_engine
    _worker_engine = chess.engine.SimpleEngine.popen_uci(engine_path)
    _worker_engine.configure({
        "Threads": 1,
        "Hash": hash_mb,
    })
    atexit.register(_shutdown_worker_engine)


def win_drop_to_accuracy(win_drop: float) -> float:
    win_drop = max(0.0, win_drop)
    acc = 103.1668 * math.exp(-0.04354 * win_drop) - 3.1669
    return max(0.0, min(100.0, acc))


def win_drop_to_caps2_accuracy(win_drop: float) -> float:
    win_drop = max(0.0, win_drop)
    acc = 101.5 * math.exp(-0.068 * win_drop) - 1.5
    return max(0.0, min(100.0, acc))


def aggregate_caps2_game_accuracy(move_scores: list[float]) -> float | None:
    if not move_scores:
        return None
    arith = sum(move_scores) / len(move_scores)
    safe_scores = [max(5.0, s) for s in move_scores]
    harm = len(safe_scores) / sum(1.0 / s for s in safe_scores)
    return round(0.65 * arith + 0.35 * harm, 2)


def material_balance(board: chess.Board, color: chess.Color) -> int:
    mine = sum(len(board.pieces(pt, color)) * val for pt, val in PIECE_VALUES.items())
    theirs = sum(len(board.pieces(pt, not color)) * val for pt, val in PIECE_VALUES.items())
    return mine - theirs


def evaluate_true_sacrifice(
    board_before: chess.Board,
    move: chess.Move,
    mover_color: chess.Color,
) -> bool:
    """
    Detect whether `move` is a genuine piece or exchange sacrifice (not a routine capture,
    equal trade, or harmless pawn push):
      1. Direct material/exchange sacrifice: net material drops by >= 2 points (e.g. R for B/N,
         Q for R/minor, or giving up a piece for a pawn), OR a piece (val >= 3) captures a lesser
         target and is left under-defended so opponent wins material on the recapture.
      2. Piece offered en prise: a minor/major piece (val >= 3) moves to a square attacked by
         the opponent where either (a) an opponent attacker is worth strictly less than the moved
         piece (and captured_val < moved_val), or (b) opponent attackers outnumber mover defenders
         (and if it was a capture, captured_val < moved_val so equal trades like Nxf6 are excluded).
      3. Poisoned/left-hanging piece elsewhere: another friendly piece (val >= 3) that was NOT
         previously hanging is left newly en prise (attackers > defenders) after this move.
    """
    moved_piece = board_before.piece_at(move.from_square)
    if not moved_piece:
        return False
    moved_val = PIECE_VALUES.get(moved_piece.piece_type, 0)
    is_capture = board_before.is_capture(move)
    if board_before.is_en_passant(move):
        captured_val = 1
    elif is_capture:
        cap_piece = board_before.piece_at(move.to_square)
        captured_val = PIECE_VALUES.get(cap_piece.piece_type, 0) if cap_piece else 0
    else:
        captured_val = 0

    mat_before = material_balance(board_before, mover_color)

    # Track friendly pieces that were already hanging before the move
    pre_hanging_squares = set()
    for sq, piece in board_before.piece_map().items():
        if piece.color == mover_color and PIECE_VALUES.get(piece.piece_type, 0) >= 3:
            opp_att = len(board_before.attackers(not mover_color, sq))
            my_def = len(board_before.attackers(mover_color, sq))
            if opp_att > my_def:
                pre_hanging_squares.add(sq)

    board_after = board_before.copy(stack=False)
    board_after.push(move)
    mat_after = material_balance(board_after, mover_color)

    # Case 1: Net material dropped by at least 2 points (exchange sac or full piece sac)
    if (mat_before - mat_after) >= 2:
        return True

    # Case 2: Moved minor/major piece is offered on destination square for a net material loss
    if moved_val >= 3 and (not is_capture or captured_val < moved_val):
        opp_attackers = board_after.attackers(not mover_color, move.to_square)
        my_defenders = board_after.attackers(mover_color, move.to_square)
        if len(opp_attackers) > 0:
            min_opp_val = min(
                PIECE_VALUES.get(board_after.piece_at(sq).piece_type, 9)
                for sq in opp_attackers
                if board_after.piece_at(sq) is not None
            )
            # (a) A lower-value piece can capture our piece (e.g. pawn/minor takes Q/R),
            # (b) Opponent has strictly more attackers than we have defenders, OR
            # (c) We captured a lesser piece (e.g. Rook takes Knight/Bishop/Pawn = exchange sac,
            #     or Queen takes Rook/Minor/Pawn) and opponent can immediately recapture us.
            if (
                min_opp_val < moved_val
                or len(opp_attackers) > len(my_defenders)
                or (is_capture and (moved_val - captured_val) >= 2)
            ):
                return True

    # Case 3: Move intentionally leaves another friendly minor/major piece newly hanging (poisoned piece)
    for sq, piece in board_after.piece_map().items():
        if sq == move.to_square or sq in pre_hanging_squares:
            continue
        p_val = PIECE_VALUES.get(piece.piece_type, 0)
        if piece.color == mover_color and p_val >= 3:
            opp_att = len(board_after.attackers(not mover_color, sq))
            my_def = len(board_after.attackers(mover_color, sq))
            if opp_att > 0 and opp_att > my_def:
                return True

    return False


def determine_game_flow(result: str, eval_series: list[int]) -> str:
    """
    Classify the narrative arc of the game from player's POV centipawn evaluations.
    """
    if not eval_series:
        return "close_grind"

    max_eval = max(eval_series)
    min_eval = min(eval_series)
    had_clear_lead = max_eval >= 160
    had_clear_deficit = min_eval <= -160

    if result == "win":
        if had_clear_deficit:
            return "comeback_win"
        if had_clear_lead:
            first_lead_idx = next(i for i, cp in enumerate(eval_series) if cp >= 160)
            post_lead_min = min(eval_series[first_lead_idx:])
            if post_lead_min >= 40:
                return "wire_to_wire_win"
            return "wild_seesaw"
        return "close_grind"

    if result == "loss":
        if had_clear_lead and had_clear_deficit:
            first_lead_idx = next(i for i, cp in enumerate(eval_series) if cp >= 160)
            if first_lead_idx < len(eval_series) - 1:
                return "threw_winning_game"
        if had_clear_lead:
            return "threw_winning_game"
        if had_clear_deficit:
            return "crushed_from_start"
        return "close_grind"

    # Draw
    if had_clear_lead and had_clear_deficit:
        return "wild_seesaw"
    if max_eval >= 200:
        return "threw_winning_game"
    if min_eval <= -200:
        return "comeback_win"
    return "close_grind"


def determine_loss_cause(
    result: str,
    termination: str,
    player_move_evals: list[dict],
) -> str | None:
    if result != "loss":
        return None

    decisive_blunder = False
    decisive_mistake = False

    for idx, mv in enumerate(player_move_evals):
        if mv["prev_win_pct"] < 22.0:
            continue
        later_win_pcts = [m["post_win_pct"] for m in player_move_evals[idx + 1 :]]
        if any(wp >= 45.0 for wp in later_win_pcts):
            continue

        if mv["classification"] == "blunder":
            decisive_blunder = True
        elif mv["classification"] == "mistake":
            decisive_mistake = True

    if decisive_blunder:
        return "blunder"
    if decisive_mistake:
        return "mistake"
    if termination == "timeout":
        return "timeout_clean"
    return "outplayed"


def determine_win_cause(
    result: str,
    opp_termination: str,
    opp_move_evals: list[dict],
) -> str | None:
    if result != "win":
        return None

    decisive_opp_blunder = False
    decisive_opp_mistake = False

    for idx, mv in enumerate(opp_move_evals):
        if mv["prev_opp_win_pct"] < 22.0:
            continue
        later_opp_win_pcts = [m["post_opp_win_pct"] for m in opp_move_evals[idx + 1 :]]
        if any(wp >= 45.0 for wp in later_opp_win_pcts):
            continue

        if mv["classification"] == "blunder":
            decisive_opp_blunder = True
        elif mv["classification"] == "mistake":
            decisive_opp_mistake = True

    if decisive_opp_blunder:
        return "opp_blunder"
    if decisive_opp_mistake:
        return "opp_mistake"
    if opp_termination == "timeout":
        return "opp_timeout_clean"
    return "outplayed"


def detect_phase(board: chess.Board, ply: int) -> str:
    non_pawn_material = sum(
        len(board.pieces(pt, color))
        for color in (chess.WHITE, chess.BLACK)
        for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT)
    )
    if ply <= 16 and non_pawn_material >= 12:
        return "opening"
    if non_pawn_material <= 6:
        return "endgame"
    return "middlegame"


def parse_opening_name(eco_url: str) -> str:
    if not eco_url:
        return "Unknown"
    slug = urlparse(eco_url).path.rstrip("/").split("/")[-1]
    return slug.replace("-", " ")


def normalize_result(raw_result: str) -> tuple[str, str]:
    if raw_result == "win":
        return "win", "win"
    draws = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
    if raw_result in draws:
        return "draw", raw_result
    return "loss", raw_result


def parse_clock(comment: str) -> float | None:
    match = CLK_REGEX.search(comment)
    if not match:
        return None
    h, m, s = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return h * 3600 + m * 60 + s


def analyze_single_game_task(task: tuple) -> dict | None:
    global _worker_engine
    game_id, player_color, result, termination, win_termination, pgn_raw = task

    if _worker_engine is None:
        return None

    pgn_game = chess.pgn.read_game(io.StringIO(pgn_raw))
    if not pgn_game:
        return {
            "game_id": game_id,
            "computed_acc": None,
            "opp_computed_acc": None,
            "caps_acc": None,
            "opp_caps_acc": None,
            "loss_cause": None,
            "win_cause": None,
            "game_flow": "close_grind",
            "win_termination": win_termination,
            "move_records": [],
        }

    if result == "win" and not win_termination:
        term_hdr = pgn_game.headers.get("Termination", "").lower()
        if "checkmate" in term_hdr:
            win_termination = "checkmated"
        elif "resignation" in term_hdr:
            win_termination = "resigned"
        elif "time" in term_hdr:
            win_termination = "timeout"
        elif "abandoned" in term_hdr:
            win_termination = "abandoned"


    board = pgn_game.board()
    pov = chess.WHITE if player_color == "white" else chess.BLACK
    limit = chess.engine.Limit(nodes=ENGINE_NODES, time=ENGINE_TIME_CAP)

    mainline_nodes = list(pgn_game.mainline())
    total_plies = len(mainline_nodes)

    start_eval_ply = min(SKIP_OPENING_PLIES, max(0, total_plies - 1))
    prev_player_clock = None
    prev_opp_clock = None
    move_records = []
    eval_series = []

    for ply in range(1, start_eval_ply + 1):
        node = mainline_nodes[ply - 1]
        move = node.move
        san = board.san(move)
        is_player_turn = board.turn == pov
        board.push(move)

        clk = parse_clock(node.comment)
        time_spent = None
        if is_player_turn:
            if clk is not None and prev_player_clock is not None:
                time_spent = max(0.0, prev_player_clock - clk)
            if clk is not None:
                prev_player_clock = clk
        else:
            if clk is not None and prev_opp_clock is not None:
                time_spent = max(0.0, prev_opp_clock - clk)
            if clk is not None:
                prev_opp_clock = clk

        eval_series.append(20)
        move_records.append(
            (game_id, ply, san, "opening", 20, 0.0, "best", time_spent, is_player_turn, clk, None,
             None, None, None)
        )

    def _analyse_multipv(b: chess.Board, is_new_game: bool = False):
        kw = {"multipv": 2}
        if is_new_game:
            kw["game"] = game_id
        try:
            res = _worker_engine.analyse(b, limit, **kw)
        except Exception:
            try:
                _worker_engine.quit()
            except Exception:
                pass
            _init_worker(STOCKFISH_PATH, ENGINE_HASH_MB)
            res = _worker_engine.analyse(b, limit, **kw)
        if isinstance(res, dict):
            return [res]
        return res

    if total_plies > 0:
        init_infos = _analyse_multipv(board, is_new_game=True)
        prev_win_pct = cp_to_win_pct(init_infos[0]["score"].pov(pov).score(mate_score=1000))
        prev_pv1_move = init_infos[0].get("pv", [None])[0]
        prev_pv = init_infos[0].get("pv")
        prev_pv2_move = init_infos[1].get("pv", [None])[0] if len(init_infos) > 1 and init_infos[1].get("pv") else None
        prev_pv2_cp = (
            init_infos[1]["score"].pov(pov).score(mate_score=1000)
            if len(init_infos) > 1 and "score" in init_infos[1]
            else None
        )
        prev_pv2_win_pct = cp_to_win_pct(prev_pv2_cp) if prev_pv2_cp is not None else None
    else:
        prev_win_pct = 50.0
        prev_pv1_move = None
        prev_pv = None
        prev_pv2_move = None
        prev_pv2_cp = None
        prev_pv2_win_pct = None
    # Win% the previous move gave away (from its mover's view), for "miss" detection.
    last_move_drop = 0.0

    player_move_accuracies = []
    opp_move_accuracies = []
    player_caps_accuracies = []
    opp_caps_accuracies = []
    player_move_evals = []
    opp_move_evals = []

    last_phase = "opening"
    endgame_entry_state = "not_reached"
    endgame_entered = False

    game_t0 = time.monotonic()
    max_game_wall_sec = max(12.0, ENGINE_TIME_CAP * 200.0)
    for ply in range(start_eval_ply + 1, total_plies + 1):
        if time.monotonic() - game_t0 > max_game_wall_sec:
            break
        node = mainline_nodes[ply - 1]
        move = node.move
        mover_color = board.turn
        is_player_turn = mover_color == pov
        san = board.san(move)

        mat_before = material_balance(board, mover_color)
        is_sacrifice = evaluate_true_sacrifice(board, move, mover_color)
        best_san, best_line, alt_san = lines.line_fields(board, prev_pv, prev_pv2_move)
        board.push(move)
        mat_after = material_balance(board, mover_color)

        clk = parse_clock(node.comment)
        time_spent = None
        if is_player_turn:
            if clk is not None and prev_player_clock is not None:
                time_spent = max(0.0, prev_player_clock - clk)
            if clk is not None:
                prev_player_clock = clk
        else:
            if clk is not None and prev_opp_clock is not None:
                time_spent = max(0.0, prev_opp_clock - clk)
            if clk is not None:
                prev_opp_clock = clk

        infos = _analyse_multipv(board, is_new_game=False)
        info = infos[0]
        score = info["score"].pov(pov).score(mate_score=1000)
        eval_series.append(score)
        curr_win_pct = cp_to_win_pct(score)
        phase = detect_phase(board, ply)
        last_phase = phase
        if phase == "endgame" and not endgame_entered:
            endgame_entered = True
            if score >= 100:
                endgame_entry_state = "winning"
            elif score <= -100:
                endgame_entry_state = "behind"
            else:
                endgame_entry_state = "level" 
        played_top_move = prev_pv1_move is not None and move == prev_pv1_move

        if is_player_turn:
            win_drop = 0.0 if played_top_move else max(0.0, prev_win_pct - curr_win_pct)
            classification = classify_move(
                win_drop,
                prev_win_pct,
                curr_win_pct,
                mat_before,
                mat_after,
                is_sacrifice,
                second_best_win_pct=prev_pv2_win_pct,
                played_top_engine_move=played_top_move,
                opponent_prev_drop=last_move_drop,
            )
            last_move_drop = win_drop
            player_move_evals.append({
                "classification": classification,
                "prev_win_pct": prev_win_pct,
                "post_win_pct": curr_win_pct,
            })
            player_move_accuracies.append(win_drop_to_accuracy(win_drop))
            player_caps_accuracies.append(win_drop_to_caps2_accuracy(win_drop))
            move_records.append(
                (game_id, ply, san, phase, score, win_drop, classification, time_spent, True,
                 clk, prev_pv2_cp, best_san, best_line, alt_san)
            )
        else:
            prev_opp_win_pct = 100.0 - prev_win_pct
            post_opp_win_pct = 100.0 - curr_win_pct
            opp_pv2_win_pct = (100.0 - prev_pv2_win_pct) if prev_pv2_win_pct is not None else None
            opp_win_drop = 0.0 if played_top_move else max(0.0, prev_opp_win_pct - post_opp_win_pct)
            opp_class = classify_move(
                opp_win_drop,
                prev_opp_win_pct,
                post_opp_win_pct,
                mat_before,
                mat_after,
                is_sacrifice,
                second_best_win_pct=opp_pv2_win_pct,
                played_top_engine_move=played_top_move,
                opponent_prev_drop=last_move_drop,
            )
            last_move_drop = opp_win_drop
            opp_move_evals.append({
                "classification": opp_class,
                "prev_opp_win_pct": prev_opp_win_pct,
                "post_opp_win_pct": post_opp_win_pct,
            })
            opp_move_accuracies.append(win_drop_to_accuracy(opp_win_drop))
            opp_caps_accuracies.append(win_drop_to_caps2_accuracy(opp_win_drop))
            move_records.append(
                (game_id, ply, san, phase, score, opp_win_drop, opp_class, time_spent, False,
                 clk, prev_pv2_cp, best_san, best_line, alt_san)
            )

        prev_win_pct = curr_win_pct
        prev_pv1_move = info.get("pv", [None])[0]
        prev_pv = info.get("pv")
        prev_pv2_move = infos[1].get("pv", [None])[0] if len(infos) > 1 and infos[1].get("pv") else None
        prev_pv2_cp = (
            infos[1]["score"].pov(pov).score(mate_score=1000)
            if len(infos) > 1 and "score" in infos[1]
            else None
        )
        prev_pv2_win_pct = cp_to_win_pct(prev_pv2_cp) if prev_pv2_cp is not None else None

    computed_acc = (
        sum(player_move_accuracies) / len(player_move_accuracies)
        if player_move_accuracies
        else None
    )
    opp_computed_acc = (
        sum(opp_move_accuracies) / len(opp_move_accuracies)
        if opp_move_accuracies
        else None
    )
    caps_acc = aggregate_caps2_game_accuracy(player_caps_accuracies)
    opp_caps_acc = aggregate_caps2_game_accuracy(opp_caps_accuracies)
    loss_cause = determine_loss_cause(result, termination, player_move_evals)
    win_cause = determine_win_cause(result, win_termination or "", opp_move_evals)
    game_flow = determine_game_flow(result, eval_series)

    return {
        "game_id": game_id,
        "computed_acc": computed_acc,
        "opp_computed_acc": opp_computed_acc,
        "caps_acc": caps_acc,
        "opp_caps_acc": opp_caps_acc,
        "loss_cause": loss_cause,
        "win_cause": win_cause,
        "game_flow": game_flow,
        "end_phase": last_phase,
        "endgame_entry_state": endgame_entry_state,
        "win_termination": win_termination,
        "move_records": move_records,
    }


def ensure_columns(conn):
    db.ensure_schema(conn, backend=DB_BACKEND)


def fetch_and_store_games(
    conn,
    username: str,
    only_latest: bool | None = None,
    archives_limit: int | None = None,
    progress=None,
):
    """Fetch monthly archives into `games`. Returns the number of game rows upserted."""
    only_latest = ONLY_LATEST_ARCHIVE if only_latest is None else only_latest
    archives_limit = ARCHIVES_LIMIT if archives_limit is None else archives_limit
    report = progress or (lambda _msg: None)
    if username == "your_username":
        raise ValueError("Please set CHESS_USERNAME in your .env file before running.")

    # One-off: games stored before the `rated` column existed get it from a full pass over
    # the archives (metadata only, no engine work). Leftovers (games no longer in any
    # archive) are then assumed rated, so this runs once.
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM games WHERE rated IS NULL")
        row = cur.fetchone()
    rated_missing = int((row[0] if not isinstance(row, dict) else list(row.values())[0]) or 0)
    if rated_missing and (only_latest or archives_limit > 0):
        only_latest, archives_limit = False, 0
        report(f"Checking all archives once to mark rated/unrated on {rated_missing} older games...")

    archives_url = f"https://api.chess.com/pub/player/{username.lower()}/games/archives"
    resp = requests.get(archives_url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    archive_urls = resp.json().get("archives", [])

    ordered_archives = list(reversed(archive_urls))
    if only_latest:
        ordered_archives = ordered_archives[:RECENT_ARCHIVES]
    elif archives_limit > 0:
        ordered_archives = ordered_archives[:archives_limit]
    report(f"Fetching {len(ordered_archives)} monthly archive(s) from Chess.com...")

    inserted = 0
    for archive_idx, url in enumerate(ordered_archives, start=1):
        time.sleep(0.2)
        m_resp = requests.get(url, headers=HEADERS, timeout=20)
        if m_resp.status_code == 429:
            time.sleep(5)
            m_resp = requests.get(url, headers=HEADERS, timeout=20)
        m_resp.raise_for_status()

        batch_rows = []
        for g in m_resp.json().get("games", []):
            if g.get("rules") != "chess" or "pgn" not in g:
                continue

            game_url = g["url"]
            game_id = game_url.rstrip("/").split("/")[-1]
            is_white = g["white"]["username"].lower() == username.lower()
            player_side = g["white"] if is_white else g["black"]
            opp_side = g["black"] if is_white else g["white"]
            player_color = "white" if is_white else "black"
            opp_color = "black" if is_white else "white"

            result, termination = normalize_result(player_side["result"])
            win_termination = opp_side.get("result") if result == "win" else None
            played_at = db.normalize_dt(
                datetime.fromtimestamp(g["end_time"], tz=timezone.utc),
                backend=DB_BACKEND,
            )

            pgn_game = chess.pgn.read_game(io.StringIO(g["pgn"]))
            headers = pgn_game.headers if pgn_game else {}
            eco_code = headers.get("ECO", "")
            opening_name = parse_opening_name(headers.get("ECOUrl", ""))

            accuracies = g.get("accuracies", {})
            api_acc = accuracies.get(player_color)
            opp_api_acc = accuracies.get(opp_color)
            total_plies = sum(1 for _ in pgn_game.mainline_moves()) if pgn_game else 0

            batch_rows.append((
                game_id,
                game_url,
                played_at,
                played_at.hour,
                played_at.weekday(),
                g.get("time_class", "unknown"),
                str(g.get("time_control", "")),
                player_color,
                player_side.get("rating"),
                opp_side.get("rating"),
                result,
                termination,
                win_termination,
                eco_code,
                opening_name,
                api_acc,
                opp_api_acc,
                (total_plies + 1) // 2,
                g["pgn"],
                db.normalize_dt(
                    sessions.start_for(g["pgn"][:1500], datetime.fromtimestamp(g["end_time"], tz=timezone.utc)),
                    backend=DB_BACKEND,
                ),
                1 if g.get("rated", True) else 0,
            ))

        if batch_rows:
            upsert_games_sql = (
                """
                INSERT INTO games (
                    game_id, url, played_at, hour_of_day, day_of_week,
                    time_class, time_control, player_color, player_rating,
                    opponent_rating, result, termination, win_termination, eco_code,
                    opening_name, api_accuracy, opp_api_accuracy, total_moves, pgn_raw, started_at, rated
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON DUPLICATE KEY UPDATE
                    api_accuracy = COALESCE(VALUES(api_accuracy), api_accuracy),
                    opp_api_accuracy = COALESCE(VALUES(opp_api_accuracy), opp_api_accuracy),
                    win_termination = COALESCE(VALUES(win_termination), win_termination),
                    started_at = COALESCE(started_at, VALUES(started_at)),
                    rated = VALUES(rated)
                """
                if DB_BACKEND == "singlestore"
                else """
                INSERT INTO games (
                    game_id, url, played_at, hour_of_day, day_of_week,
                    time_class, time_control, player_color, player_rating,
                    opponent_rating, result, termination, win_termination, eco_code,
                    opening_name, api_accuracy, opp_api_accuracy, total_moves, pgn_raw, started_at, rated
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (game_id) DO UPDATE SET
                    api_accuracy = COALESCE(EXCLUDED.api_accuracy, games.api_accuracy),
                    opp_api_accuracy = COALESCE(EXCLUDED.opp_api_accuracy, games.opp_api_accuracy),
                    win_termination = COALESCE(EXCLUDED.win_termination, games.win_termination),
                    started_at = COALESCE(games.started_at, EXCLUDED.started_at),
                    rated = EXCLUDED.rated
                """
            )
            with conn.cursor() as cur:
                cur.executemany(upsert_games_sql, batch_rows)
            conn.commit()
            inserted += len(batch_rows)
        archive_msg = (
            f"Synced archive {url.split('/')[-2]}/{url.split('/')[-1]} "
            f"({archive_idx}/{len(ordered_archives)}, {inserted} games)"
        )
        print(archive_msg)
        report(archive_msg)
    if rated_missing:
        with conn.cursor() as cur:
            cur.execute("UPDATE games SET rated = 1 WHERE rated IS NULL")
        conn.commit()
    print(f"Metadata sync complete: {inserted} games stored.")
    return inserted


def flush_results_batch(conn, results_batch: list[dict]):
    if not results_batch:
        return

    all_move_records = []
    game_updates = []
    for item in results_batch:
        all_move_records.extend(item["move_records"])
        game_updates.append((
            item["computed_acc"],
            item["opp_computed_acc"],
            item.get("caps_acc"),
            item.get("opp_caps_acc"),
            item["loss_cause"],
            item["win_cause"],
            item["game_flow"],
            item.get("end_phase"),
            item.get("endgame_entry_state"),
            item["win_termination"],
            item["game_id"],
        ))

    upsert_moves_sql = (
        """
        INSERT INTO moves (
            game_id, ply, move_san, phase, eval_cp,
            win_pct_drop, classification, time_spent_sec, is_player, clock_sec, alt_eval_cp,
            best_move_san, best_line, alt_move_san
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            is_player = VALUES(is_player),
            eval_cp = VALUES(eval_cp),
            win_pct_drop = VALUES(win_pct_drop),
            classification = VALUES(classification),
            clock_sec = VALUES(clock_sec),
            alt_eval_cp = VALUES(alt_eval_cp),
            best_move_san = VALUES(best_move_san),
            best_line = VALUES(best_line),
            alt_move_san = VALUES(alt_move_san)
        """
        if DB_BACKEND == "singlestore"
        else """
        INSERT INTO moves (
            game_id, ply, move_san, phase, eval_cp,
            win_pct_drop, classification, time_spent_sec, is_player, clock_sec, alt_eval_cp,
            best_move_san, best_line, alt_move_san
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (game_id, ply) DO UPDATE SET
            is_player = EXCLUDED.is_player,
            eval_cp = EXCLUDED.eval_cp,
            win_pct_drop = EXCLUDED.win_pct_drop,
            classification = EXCLUDED.classification,
            clock_sec = EXCLUDED.clock_sec,
            alt_eval_cp = EXCLUDED.alt_eval_cp,
            best_move_san = EXCLUDED.best_move_san,
            best_line = EXCLUDED.best_line,
            alt_move_san = EXCLUDED.alt_move_san
        """
    )

    with conn.cursor() as cur:
        if all_move_records:
            cur.executemany(upsert_moves_sql, all_move_records)
        cur.executemany(
            """
            UPDATE games
            SET computed_accuracy = %s,
                opp_computed_accuracy = %s,
                caps_accuracy = %s,
                opp_caps_accuracy = %s,
                loss_cause = %s,
                win_cause = %s,
                game_flow = %s,
                end_phase = %s,
                endgame_entry_state = %s,
                win_termination = COALESCE(%s, win_termination),
                analyzed = TRUE
            WHERE game_id = %s
            """,
            game_updates,
        )
    conn.commit()


def analyze_unanalyzed_games(conn, engine_path: str, limit: int = 25000, progress=None,
                             reanalyze_all: bool | None = None):
    """Run Stockfish over unanalyzed games. Returns the number of games processed."""
    report = progress or (lambda _msg: None)
    if not os.path.exists(engine_path):
        raise FileNotFoundError(f"Stockfish not found at {engine_path}")

    # The opponent-accuracy / opponent-move checks catch games analyzed by older versions.
    # Only apply them to games long enough for re-analysis to fill them in: Stockfish
    # evaluates plies after min(SKIP_OPENING_PLIES, plies - 1), so a game needs at least
    # SKIP_OPENING_PLIES + 2 plies before both sides are guaranteed an evaluated move.
    # Shorter games legitimately have no opponent accuracy and would otherwise be
    # re-analyzed on every sync forever.
    min_plies_for_opp_eval = SKIP_OPENING_PLIES + 2
    where_cond = (
        "g.pgn_raw IS NOT NULL"
        if (REANALYZE_ALL if reanalyze_all is None else reanalyze_all)
        else f"""g.pgn_raw IS NOT NULL
              AND (
                  g.analyzed = FALSE
                  OR (g.result = 'win' AND g.win_cause IS NULL)
                  OR (g.result = 'loss' AND g.loss_cause IS NULL)
                  OR (
                      (
                          g.opp_computed_accuracy IS NULL
                          OR NOT EXISTS (
                              SELECT 1 FROM moves m WHERE m.game_id = g.game_id AND m.is_player = FALSE
                          )
                      )
                      AND (
                          SELECT MAX(mp.ply) FROM moves mp WHERE mp.game_id = g.game_id
                      ) >= {int(min_plies_for_opp_eval)}
                  )
              )"""
    )
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT g.game_id, g.player_color, g.result, g.termination, g.win_termination, g.pgn_raw
            FROM games g
            WHERE {where_cond}
            ORDER BY g.played_at DESC
            LIMIT %s
            """,
            (limit,),
        )
        rows = cur.fetchall()

    total_to_analyze = len(rows)
    if total_to_analyze == 0:
        print("All games are already analyzed with full player & opponent move flags.")
        report("No new games need Stockfish analysis")
        return 0
    report(f"Analyzing {total_to_analyze} games with Stockfish...")

    workers = max(1, min(ANALYSIS_WORKERS, total_to_analyze))
    print(
        f"Starting parallel Stockfish analysis for {total_to_analyze} games "
        f"(Workers={workers}, Nodes={ENGINE_NODES}, Hash={ENGINE_HASH_MB}MB/worker, "
        f"SkipBookPlies={SKIP_OPENING_PLIES})..."
    )

    t0 = time.time()
    completed = 0
    pending_writes = []

    pool = ProcessPoolExecutor(
        max_workers=workers,
        initializer=_init_worker,
        initargs=(engine_path, ENGINE_HASH_MB),
    )
    timed_out = False
    try:
        window_size = workers * 16
        per_game_timeout = max(15.0, ENGINE_TIME_CAP * 60.0)
        for start_idx in range(0, total_to_analyze, window_size):
            chunk = rows[start_idx : start_idx + window_size]
            future_to_task = {pool.submit(analyze_single_game_task, task): task for task in chunk}
            chunk_deadline = time.time() + max(60.0, per_game_timeout * max(1, len(chunk) // workers))

            remaining = set(future_to_task.keys())
            while remaining:
                wait_slice = max(1.0, min(15.0, chunk_deadline - time.time()))
                if time.time() >= chunk_deadline:
                    timed_out = True
                    for stuck_fut in remaining:
                        stuck_task = future_to_task[stuck_fut]
                        print(f"Warning: timing out stuck game {stuck_task[0]} in batch.")
                        completed += 1
                    break

                done_futs, remaining = wait_futures(remaining, timeout=wait_slice)
                for fut in done_futs:
                    task = future_to_task[fut]
                    try:
                        res = fut.result(timeout=2.0)
                    except Exception as exc:
                        print(f"Warning: skipping game {task[0]} after error/timeout: {exc}")
                        res = None
                    completed += 1
                    if res:
                        pending_writes.append(res)

                    if len(pending_writes) >= COMMIT_CHUNK_SIZE:
                        flush_results_batch(conn, pending_writes)
                        pending_writes.clear()
                        elapsed = max(0.1, time.time() - t0)
                        rate = completed / elapsed
                        eta_min = ((total_to_analyze - completed) / rate) / 60.0
                        progress_msg = (
                            f"Analyzed {completed}/{total_to_analyze} games "
                            f"({rate:.1f} games/sec · ETA ~{eta_min:.1f} min)"
                        )
                        print(progress_msg)
                        report(progress_msg)

            # Flush partial/final batch at the end of each window so the last batch commits promptly
            if pending_writes:
                flush_results_batch(conn, pending_writes)
                pending_writes.clear()
                elapsed = max(0.1, time.time() - t0)
                rate = completed / elapsed
                eta_min = ((total_to_analyze - completed) / rate) / 60.0
                progress_msg = (
                    f"Analyzed {completed}/{total_to_analyze} games "
                    f"({rate:.1f} games/sec · ETA ~{eta_min:.1f} min)"
                )
                print(progress_msg)
                report(progress_msg)

            if timed_out:
                break
    finally:
        # Force-terminate worker processes immediately so Stockfish UCI subprocesses
        # never block pool.shutdown(wait=True) on asyncio/pipe teardown after all results are flushed.
        for p in list(getattr(pool, "_processes", {}).values()):
            try:
                p.terminate()
            except Exception:
                pass
        for p in list(getattr(pool, "_processes", {}).values()):
            try:
                p.join(timeout=1.0)
                if p.is_alive():
                    p.kill()
            except Exception:
                pass
        pool.shutdown(wait=False, cancel_futures=True)

    total_min = (time.time() - t0) / 60.0
    print(f"Finished analyzing {completed} games in {total_min:.1f} minutes.")
    return completed


def ensure_tables(conn):
    ensure_columns(conn)
    jobs.ensure_runs_table(conn, DB_BACKEND)


def execute_run(conn, run_id: str, task: str, mode: str | None) -> None:
    """Execute one recorded run, reporting progress and the final status to sync_runs."""
    last_report = [0.0]

    def progress(msg: str) -> None:
        # Throttle heartbeats to at most one every 2s to keep DB writes cheap.
        now = time.monotonic()
        if now - last_report[0] >= 2.0:
            last_report[0] = now
            jobs.update_progress(conn, DB_BACKEND, run_id, msg)

    print(f"Executing run {run_id}: task={task} mode={mode}")
    try:
        if task == jobs.TASK_SYNC:
            spec = jobs.SYNC_MODES.get(mode or jobs.DEFAULT_SYNC_MODE)
            if spec is None:
                raise ValueError(f"Unknown sync mode '{mode}'")
            synced = fetch_and_store_games(
                conn, CHESS_USERNAME, only_latest=spec["only_latest"], archives_limit=0, progress=progress
            )
            summary = f"Fetched {synced} games from Chess.com"
            if spec["analyze"]:
                analyzed = analyze_unanalyzed_games(
                    conn, STOCKFISH_PATH, limit=ANALYSIS_BATCH_LIMIT, progress=progress
                )
                summary += f"; analyzed {analyzed} with Stockfish"
            else:
                summary += " (Stockfish skipped)"
        elif task == jobs.TASK_RECLASSIFY:
            stats = reclassify.reclassify_moves(conn, DB_BACKEND, progress=progress)
            summary = reclassify.summarize(stats)
        elif task == jobs.TASK_REANALYZE:
            analyzed = analyze_unanalyzed_games(
                conn, STOCKFISH_PATH, limit=ANALYSIS_BATCH_LIMIT, progress=progress, reanalyze_all=True
            )
            summary = f"Re-analyzed {analyzed} games with Stockfish"
        else:
            raise ValueError(f"Unknown task '{task}'")
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        print(f"Run {run_id} failed: {exc}")
        jobs.finish_run(conn, DB_BACKEND, run_id, jobs.STATUS_FAILED, f"{type(exc).__name__}: {exc}")
        raise
    print(summary)
    jobs.finish_run(conn, DB_BACKEND, run_id, jobs.STATUS_SUCCEEDED, summary)


def run_from_env(conn) -> None:
    """CLI / Cloud Scheduler path. Honors SYNC_RUN_ID (UI-dispatched Cloud Run job) or env flags."""
    run_id = os.getenv("SYNC_RUN_ID", "").strip()
    if run_id:
        run = jobs.get_run(conn, run_id)
        if not run:
            raise SystemExit(f"Run {run_id} not found")
        if not jobs.claim_run(conn, DB_BACKEND, run_id):
            raise SystemExit(f"Run {run_id} is not queued (status={run['status']}); refusing to run twice")
        execute_run(conn, run_id, run["task"], run["mode"])
        return

    # Legacy env-driven run (run-worker.sh, scheduler). Recorded so it shows on the Data page.
    if ARCHIVES_LIMIT > 0 and not ONLY_LATEST_ARCHIVE:
        # No named mode covers an N-archive limit; run directly but still record it.
        mode = f"last_{ARCHIVES_LIMIT}"
    elif SYNC_ONLY:
        mode = "sync_only" if ONLY_LATEST_ARCHIVE else "sync_only_full"
    else:
        mode = "latest" if ONLY_LATEST_ARCHIVE else "full"
    run_id = jobs.create_run(
        conn, DB_BACKEND, jobs.TASK_SYNC, mode, source="cli", status=jobs.STATUS_RUNNING, runner="cli"
    )

    def progress(msg: str) -> None:
        jobs.update_progress(conn, DB_BACKEND, run_id, msg)

    try:
        synced = fetch_and_store_games(conn, CHESS_USERNAME, progress=progress)
        summary = f"Fetched {synced} games from Chess.com"
        if not SYNC_ONLY:
            analyzed = analyze_unanalyzed_games(conn, STOCKFISH_PATH, limit=ANALYSIS_BATCH_LIMIT, progress=progress)
            summary += f"; analyzed {analyzed} with Stockfish"
        else:
            print("SYNC_ONLY=true set; skipping Stockfish engine pass.")
            summary += " (Stockfish skipped)"
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        jobs.finish_run(conn, DB_BACKEND, run_id, jobs.STATUS_FAILED, f"{type(exc).__name__}: {exc}")
        raise
    jobs.finish_run(conn, DB_BACKEND, run_id, jobs.STATUS_SUCCEEDED, summary)


def listen_forever(poll_seconds: float = 3.0) -> None:
    """Local queue runner (Docker Compose `jobs` service): execute runs queued from the UI."""
    print(f"Listening for queued runs (backend={DB_BACKEND}, poll={poll_seconds}s)...")
    while True:
        try:
            db.wait_for_db(max_wait_sec=300, backend=DB_BACKEND)
            with db.connect(dict_rows=False, backend=DB_BACKEND) as conn:
                ensure_tables(conn)
                while True:
                    jobs.expire_stale_runs(conn, DB_BACKEND)
                    run_id = jobs.next_queued_run_id(conn)
                    if run_id and jobs.claim_run(conn, DB_BACKEND, run_id):
                        run = jobs.get_run(conn, run_id)
                        try:
                            execute_run(conn, run_id, run["task"], run["mode"])
                        except Exception:
                            pass  # already recorded as failed; keep listening
                        continue
                    conn.commit()  # end the read transaction so new rows are visible
                    time.sleep(poll_seconds)
        except Exception as exc:
            print(f"Listener error (reconnecting in 10s): {exc}")
            time.sleep(10)


if __name__ == "__main__":
    try:
        multiprocessing.set_start_method("spawn", force=False)
    except RuntimeError:
        pass

    print(f"Starting chess-insights worker using backend={DB_BACKEND}")
    if "--listen" in sys.argv[1:]:
        listen_forever()

    exit_code = 0
    db.wait_for_db(max_wait_sec=60, backend=DB_BACKEND)
    with db.connect(dict_rows=False, backend=DB_BACKEND) as conn:
        ensure_tables(conn)
        try:
            run_from_env(conn)
        except SystemExit as exc:
            print(exc)
            exit_code = 1
        except Exception:
            import traceback

            traceback.print_exc()
            exit_code = 1

    for child in multiprocessing.active_children():
        try:
            child.terminate()
            child.join(timeout=1.0)
        except Exception:
            pass
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(exit_code)
