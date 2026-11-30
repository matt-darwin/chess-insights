"""Move classification rules shared by live analysis (ingest.py) and reclassification.

All win percentages are from the *mover's* point of view (0-100).
"""

from __future__ import annotations

import math
from typing import Optional

# Classes that count as errors (used for filters, mistake lists, first-deviation stats).
ERROR_CLASSES = ("inaccuracy", "mistake", "blunder", "miss")


def cp_to_win_pct(cp: int) -> float:
    cp = max(-1000, min(1000, int(cp)))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def threshold_class(win_drop: float) -> str:
    """Chess.com expected-points thresholds."""
    if win_drop <= 2.0:
        return "best"
    if win_drop <= 5.0:
        return "good"
    if win_drop <= 10.0:
        return "inaccuracy"
    if win_drop <= 20.0:
        return "mistake"
    return "blunder"


def is_great_move(
    win_drop: float,
    prev_win_pct: float,
    post_win_pct: float,
    second_best_win_pct: Optional[float],
    played_top_engine_move: bool = False,
) -> bool:
    """Great move (!): the best (or near-best) move when the alternatives were much worse.

    - Only good move: the next-best alternative loses >= 12% win probability, OR
    - Critical swing: crosses losing->equal (45%) or equal->winning (65%) with a >= 9% gap
      over the second-best move. Not awarded when already trivially winning.
    Requires the second-best line's evaluation (stored as moves.alt_eval_cp).
    """
    if second_best_win_pct is None or not (played_top_engine_move or win_drop <= 1.5):
        return False
    alt_gap = prev_win_pct - second_best_win_pct  # prev_win_pct = win% with best play
    only_good_move = alt_gap >= 12.0 and post_win_pct >= 40.0 and second_best_win_pct <= 82.0
    crossed_critical_threshold = alt_gap >= 9.0 and (
        (second_best_win_pct < 45.0 <= post_win_pct) or (second_best_win_pct < 65.0 <= post_win_pct)
    )
    return only_good_move or crossed_critical_threshold


def is_miss(
    win_drop: float,
    prev_win_pct: float,
    post_win_pct: float,
    opponent_prev_drop: float,
) -> bool:
    """Miss: the mover failed to punish the opponent's error.

    - The opponent's previous move gave away >= 10% win probability (inaccuracy or worse),
    - leaving the mover clearly better (>= 60% with best play),
    - and the mover's reply threw away >= 10% of it,
    - without ending up losing (>= 40% after the move). Moves that turn the game into a
      loss stay mistakes/blunders.
    """
    return (
        opponent_prev_drop >= 10.0
        and prev_win_pct >= 60.0
        and win_drop >= 10.0
        and post_win_pct >= 40.0
    )


def classify_move(
    win_drop: float,
    prev_win_pct: float,
    post_win_pct: float,
    mat_before: int,
    mat_after: int,
    is_sacrifice: bool,
    second_best_win_pct: float | None = None,
    played_top_engine_move: bool = False,
    opponent_prev_drop: float = 0.0,
) -> str:
    """Classify a move during live analysis (ingest.py)."""
    best_win_pct = prev_win_pct

    # 1. Brilliant (!!): a genuine sacrifice that is (nearly) best, not leaving a bad position,
    #    and not already completely winning without it.
    not_already_crushing = (
        (second_best_win_pct is not None and second_best_win_pct <= 90.0)
        or (second_best_win_pct is None and best_win_pct <= 92.0)
    )
    if is_sacrifice and win_drop <= 4.5 and post_win_pct >= 42.0 and not_already_crushing:
        return "brilliant"

    # 2. Great (!)
    if is_great_move(win_drop, prev_win_pct, post_win_pct, second_best_win_pct, played_top_engine_move):
        return "great"

    # 3. Thresholds, with errors that failed to punish the opponent marked as misses.
    base = threshold_class(win_drop)
    if base in ("inaccuracy", "mistake", "blunder") and is_miss(
        win_drop, prev_win_pct, post_win_pct, opponent_prev_drop
    ):
        return "miss"
    return base
