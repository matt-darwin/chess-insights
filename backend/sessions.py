"""Playing sessions: runs of games played one after another.

A session is a run of games where each game starts no more than SESSION_GAP_MIN minutes
after the previous one ended. Inside a session, a gap of more than MINI_BREAK_MIN minutes
(but within the session limit) is a "mini break". Daily (correspondence) games are left out.

From the sessions we measure how results, accuracy and errors change through a session
(game number, minutes played, games since the last break) and after wins and losses, and
look for the point where performance starts to fall away ("fatigue point").
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Iterable, Optional

try:
    from backend import db
except ImportError:  # flat layout inside the API container
    import db

SESSION_GAP_MIN = 30
MINI_BREAK_MIN = 10
MIN_SAMPLE = 20  # buckets with fewer games are shown but not used for conclusions

_UTC_DATE = re.compile(r'\[UTCDate "(\d{4})\.(\d{2})\.(\d{2})"\]')
_UTC_TIME = re.compile(r'\[UTCTime "(\d{1,2}):(\d{2}):(\d{2})"\]')


# ------------------------------------------------------------------------------
# Start times (played_at is when the game ended; the PGN header has the start)
# ------------------------------------------------------------------------------
def parse_start(pgn_head: Optional[str]) -> Optional[datetime]:
    """UTC start time from a PGN's UTCDate/UTCTime headers, or None."""
    if not pgn_head:
        return None
    d, t = _UTC_DATE.search(pgn_head), _UTC_TIME.search(pgn_head)
    if not d or not t:
        return None
    try:
        return datetime(*(int(x) for x in d.groups()), *(int(x) for x in t.groups()), tzinfo=timezone.utc)
    except ValueError:
        return None


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def start_for(pgn_head: Optional[str], played_at: datetime) -> datetime:
    """Start time to store: the PGN's, or the end time when missing or implausible."""
    end = _as_utc(played_at)
    start = parse_start(pgn_head)
    if start is None or start > end + timedelta(minutes=1):
        return end
    return start


def backfill_started_at(conn, backend: str, batch: int = 1000, log=print) -> int:
    """Fill games.started_at from the PGN headers wherever it is missing."""
    total = 0
    with conn.cursor() as cur:
        while True:
            db.execute(cur, f"""
                SELECT game_id, played_at, SUBSTRING(pgn_raw, 1, 1500) AS head
                FROM games WHERE started_at IS NULL LIMIT {int(batch)}
            """, [])
            rows = cur.fetchall()
            if not rows:
                break
            cases, ids, params = [], [], []
            for r in rows:
                gid = r["game_id"] if isinstance(r, dict) else r[0]
                played = r["played_at"] if isinstance(r, dict) else r[1]
                head = r["head"] if isinstance(r, dict) else r[2]
                cases.append("WHEN %s THEN %s")
                params += [gid, db.normalize_dt(start_for(head, played), backend=backend)]
                ids.append(gid)
            placeholders = ", ".join(["%s"] * len(ids))
            db.execute(cur, f"""
                UPDATE games SET started_at = CASE game_id {' '.join(cases)} END
                WHERE game_id IN ({placeholders})
            """, params + ids)
            conn.commit()
            total += len(rows)
            if len(rows) < batch:
                break
    if total:
        log(f"Filled in start times for {total} games")
    return total


# ------------------------------------------------------------------------------
# Building sessions
# ------------------------------------------------------------------------------
def build_sessions(games: Iterable[dict]) -> list[list[dict]]:
    """Group games (dicts with started_at / played_at datetimes) into sessions.

    Each game gets: gap_min (minutes since the previous game ended, None for the first),
    mini_break (bool), position (1-based game number in the session), since_break (games
    since the session start or the last mini break, 1-based), elapsed_min (minutes from
    the session's first start to this game's start).
    """
    ordered = sorted(games, key=lambda g: (g["started_at"], g["played_at"]))
    sessions: list[list[dict]] = []
    current: list[dict] = []
    prev_end: Optional[datetime] = None
    for g in ordered:
        start, end = g["started_at"], g["played_at"]
        gap = None if prev_end is None else max(0.0, (start - prev_end).total_seconds() / 60)
        if current and (gap is None or gap > SESSION_GAP_MIN):
            sessions.append(current)
            current = []
        if not current:
            g["gap_min"], g["mini_break"], g["since_break"] = None, False, 1
        else:
            g["gap_min"] = round(gap, 1)
            g["mini_break"] = gap > MINI_BREAK_MIN
            g["since_break"] = 1 if g["mini_break"] else current[-1]["since_break"] + 1
        g["position"] = len(current) + 1
        g["elapsed_min"] = (start - current[0]["started_at"]).total_seconds() / 60 if current else 0.0
        current.append(g)
        prev_end = end if len(current) == 1 else max(prev_end, end)
    if current:
        sessions.append(current)
    return sessions


# ------------------------------------------------------------------------------
# Statistics
# ------------------------------------------------------------------------------
def _score(result: str) -> float:
    return 1.0 if result == "win" else 0.5 if result == "draw" else 0.0


def _expected(me: Optional[int], opp: Optional[int]) -> Optional[float]:
    if me is None or opp is None:
        return None
    return 1.0 / (1.0 + 10 ** ((opp - me) / 400.0))


def _rating_before(g: dict) -> Optional[int]:
    return g.get("player_rating")


def _bucket_stats(label, games: list[dict], order: int) -> dict:
    n = len(games)
    out = {"label": label, "order": order, "games": n, "enough": n >= MIN_SAMPLE}
    if not n:
        return out
    wins = sum(1 for g in games if g["result"] == "win")
    losses = sum(1 for g in games if g["result"] == "loss")
    score = sum(_score(g["result"]) for g in games) / n
    exp = [(_score(g["result"]), e) for g in games
           if (e := _expected(_rating_before(g), g.get("opponent_rating"))) is not None]
    acc = [g["accuracy"] for g in games if g.get("accuracy") is not None]
    analysed = [g for g in games if g.get("analyzed")]
    out.update({
        "win_pct": round(100.0 * wins / n, 1),
        "loss_pct": round(100.0 * losses / n, 1),
        "score_pct": round(100.0 * score, 1),
        # Score minus the rating-expected score: separates "tired" from "tougher opponents".
        "vs_expected": round(100.0 * sum(s - e for s, e in exp) / len(exp), 1) if exp else None,
        "accuracy": round(sum(acc) / len(acc), 1) if acc else None,
        "blunders_per_game": round(sum(g["blunders"] for g in analysed) / len(analysed), 2) if analysed else None,
        "errors_per_game": round(sum(g["errors"] for g in analysed) / len(analysed), 2) if analysed else None,
        "avg_move_sec": (
            round(sum(g["avg_move_sec"] for g in analysed if g.get("avg_move_sec") is not None)
                  / max(1, sum(1 for g in analysed if g.get("avg_move_sec") is not None)), 1)
            if any(g.get("avg_move_sec") is not None for g in analysed) else None
        ),
    })
    return out


def _group(games: list[dict], key, labels: list[tuple]) -> list[dict]:
    """labels: [(bucket_key, label)] in display order."""
    buckets: dict = {k: [] for k, _ in labels}
    for g in games:
        k = key(g)
        if k in buckets:
            buckets[k].append(g)
    return [{**_bucket_stats(label, buckets[k], i), "key": k} for i, (k, label) in enumerate(labels)]


# Game number in the session: 1-10 one by one, then wider groups for long sessions.
def ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


# Game number within the session (labels are ordinals: "3rd" = the 3rd game of a session).
POSITION_LABELS = [(i, ordinal(i)) for i in range(1, 11)] + [
    (11, "11th–15th"), (16, "16th–20th"), (21, "21st–30th"), (31, "31st+")]


def _position_key(p: int) -> int:
    return p if p <= 10 else 11 if p <= 15 else 16 if p <= 20 else 21 if p <= 30 else 31


ELAPSED_BUCKETS = [(0, "0–30 min"), (30, "30–60 min"), (60, "1–1½ h"), (90, "1½–2 h"),
                   (120, "2–3 h"), (180, "3 h +")]
SINCE_BREAK_CAP = 6


def _elapsed_key(g):
    m = g["elapsed_min"]
    key = 0
    for lo, _ in ELAPSED_BUCKETS:
        if m >= lo:
            key = lo
    return key


def _prev_key(g):
    return g.get("prev_state")


PREV_LABELS = [
    ("first", "First game of session"),
    ("after_win", "After a win"),
    ("after_2wins", "After 2+ wins in a row"),
    ("after_draw", "After a draw"),
    ("after_loss", "After a loss"),
    ("after_2losses", "After 2+ losses in a row"),
]


def _annotate_streaks(session: list[dict]) -> None:
    run_type, run_len = None, 0
    for g in session:
        if run_type is None:
            g["prev_state"] = "first"
        elif run_type == "draw":
            g["prev_state"] = "after_draw"
        elif run_type == "win":
            g["prev_state"] = "after_2wins" if run_len >= 2 else "after_win"
        else:
            g["prev_state"] = "after_2losses" if run_len >= 2 else "after_loss"
        r = g["result"]
        if r == run_type:
            run_len += 1
        else:
            run_type, run_len = r, 1


def fatigue_point(buckets: list[dict], baseline_n: int = 3) -> Optional[dict]:
    """First bucket after the opening ones where results fall clearly below them.

    Baseline = the first `baseline_n` buckets together (e.g. games 1-3 of a session). A
    bucket counts as a drop when its score vs the rating expectation is lower than the
    baseline by at least 3 points and by more than twice its sampling error (so small
    buckets need a bigger drop), and the next usable bucket is also below the baseline.
    """
    base = [b for b in buckets[:baseline_n] if b.get("vs_expected") is not None]
    n_base = sum(b["games"] for b in base)
    if n_base < MIN_SAMPLE:
        return None
    baseline = sum(b["vs_expected"] * b["games"] for b in base) / n_base
    base_acc = [b for b in buckets[:baseline_n] if b.get("accuracy") is not None]
    acc_baseline = (sum(b["accuracy"] * b["games"] for b in base_acc) / sum(b["games"] for b in base_acc)
                    if base_acc else None)
    usable = [b for b in buckets[baseline_n:] if b["enough"] and b.get("vs_expected") is not None]
    for i, b in enumerate(usable):
        noise = 2 * 50.0 / (b["games"] ** 0.5)  # ~2 standard errors of a score %, in points
        drop = baseline - b["vs_expected"]
        if drop >= max(3.0, noise):
            nxt = usable[i + 1] if i + 1 < len(usable) else None
            if nxt is None or nxt["vs_expected"] < baseline:
                return {
                    "label": b["label"],
                    "order": b["order"],
                    "games": b["games"],
                    "baseline_vs_expected": round(baseline, 1),
                    "vs_expected": b["vs_expected"],
                    "drop": round(drop, 1),
                    "baseline_accuracy": round(acc_baseline, 1) if acc_baseline is not None else None,
                    "accuracy": b.get("accuracy"),
                }
    return None


def _iso(dt: datetime) -> str:
    return _as_utc(dt).isoformat()


def _prepare(all_games: list[dict]) -> list[list[dict]]:
    for g in all_games:
        g["started_at"] = _as_utc(g["started_at"] or g["played_at"])
        g["played_at"] = _as_utc(g["played_at"])
    sessions = build_sessions(all_games)
    for s in sessions:
        _annotate_streaks(s)
    return sessions


def _game_row(g: dict, counted_ids: Optional[set]) -> dict:
    return {
        "game_id": g["game_id"], "result": g["result"], "time_class": g["time_class"],
        "started_at": _iso(g["started_at"]), "played_at": _iso(g["played_at"]),
        "gap_min": g["gap_min"], "mini_break": g["mini_break"], "position": g["position"],
        "accuracy": g.get("accuracy"), "opening_name": g.get("opening_name"),
        "player_rating": g.get("player_rating"), "opponent_rating": g.get("opponent_rating"),
        "blunders": g.get("blunders"), "analyzed": bool(g.get("analyzed")),
        "counted": counted_ids is None or g["game_id"] in counted_ids,
    }


def _session_row(s: list[dict], counted_ids: Optional[set]) -> dict:
    return {
        "start": _iso(s[0]["started_at"]), "end": _iso(s[-1]["played_at"]),
        "minutes": round((s[-1]["played_at"] - s[0]["started_at"]).total_seconds() / 60),
        "wins": sum(1 for g in s if g["result"] == "win"),
        "losses": sum(1 for g in s if g["result"] == "loss"),
        "draws": sum(1 for g in s if g["result"] == "draw"),
        "mini_breaks": sum(1 for g in s if g["mini_break"]),
        "games": [_game_row(g, counted_ids) for g in s],
    }


def page_sessions(all_games: list[dict], counted_ids: Optional[set] = None,
                  offset: int = 0, limit: int = 10) -> dict:
    """Sessions newest first, one page at a time. Only sessions with at least one game
    matching the dashboard filters are listed (the other games still show, faded)."""
    sessions = [s for s in _prepare(all_games)
                if counted_ids is None or any(g["game_id"] in counted_ids for g in s)]
    sessions.reverse()
    page = sessions[offset:offset + limit]
    return {"total": len(sessions), "offset": offset, "limit": limit,
            "sessions": [_session_row(s, counted_ids) for s in page]}


def session_timeline(games: list[dict]) -> list[dict]:
    """The given games (one session) in order, with gap_min / mini_break / position /
    elapsed_min / prev_state filled in, for the Gemini session review."""
    return [g for s in _prepare(games) for g in s]


def analyse(all_games: list[dict], counted_ids: Optional[set] = None) -> dict:
    """Sessions from all games in the window; statistics over the games in `counted_ids`
    (the dashboard filters), so a filter like "white only" still keeps true session positions.
    The sessions themselves are listed a page at a time by `page_sessions`."""
    sessions = _prepare(all_games)

    flat = [g for s in sessions for g in s]
    counted = [g for g in flat if counted_ids is None or g["game_id"] in counted_ids]

    by_position = _group(counted, lambda g: _position_key(g["position"]), POSITION_LABELS)
    since_labels = [(i, ordinal(i)) for i in range(1, SINCE_BREAK_CAP)] + [
        (SINCE_BREAK_CAP, f"{ordinal(SINCE_BREAK_CAP)}+")]
    by_since_break = _group(counted, lambda g: min(g["since_break"], SINCE_BREAK_CAP), since_labels)
    by_elapsed = _group(counted, _elapsed_key, ELAPSED_BUCKETS)
    by_previous = _group(counted, _prev_key, PREV_LABELS)
    by_gap = _group(
        [g for g in counted if g["position"] > 1],
        lambda g: "break" if g["mini_break"] else "straight",
        [("straight", "Straight on"), ("break", "After a mini break")],
    )

    lengths = [len(s) for s in sessions]
    durations = [(s[-1]["played_at"] - s[0]["started_at"]).total_seconds() / 60 for s in sessions]
    by_length = _group(
        [dict(g, _len=len(s)) for s in sessions for g in s
         if counted_ids is None or g["game_id"] in counted_ids],
        lambda g: "short" if g["_len"] <= 3 else "medium" if g["_len"] <= 7 else "long",
        [("short", "1–3 game sessions"), ("medium", "4–7 game sessions"), ("long", "8+ game sessions")],
    )

    return {
        "rules": {"session_gap_min": SESSION_GAP_MIN, "mini_break_min": MINI_BREAK_MIN,
                  "min_sample": MIN_SAMPLE},
        "summary": {
            "sessions": len(sessions),
            "games": len(flat),
            "counted_games": len(counted),
            "avg_games": round(sum(lengths) / len(lengths), 1) if lengths else None,
            "longest_games": max(lengths) if lengths else None,
            "avg_minutes": round(sum(durations) / len(durations)) if durations else None,
            "longest_minutes": round(max(durations)) if durations else None,
            "sessions_with_breaks": sum(1 for s in sessions if any(g["mini_break"] for g in s)),
            "mini_breaks": sum(1 for g in flat if g["mini_break"]),
        },
        "by_position": by_position,
        "by_elapsed": by_elapsed,
        "by_since_break": by_since_break,
        "by_previous": by_previous,
        "by_gap": by_gap,
        "by_length": by_length,
        "fatigue": {
            "by_position": fatigue_point(by_position, baseline_n=3),
            "by_elapsed": fatigue_point(by_elapsed, baseline_n=2),
        },
    }
