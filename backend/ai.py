"""Gemini-powered coaching: game reviews and trend / opening / time-management summaries.

Calls the Gemini REST API (generateContent) with structured JSON output, so the UI renders
fields rather than free-form markdown. Results are cached in ``ai_analyses`` by a hash of
the prompt: asking again for the same game, or the same filters over unchanged data, is
free and instant. A new sync or reclassification changes the prompt and so the cache key.

Configuration (environment):
  GEMINI_API_KEY          required; without it the AI buttons are hidden.
  GEMINI_MODEL            default ``gemini-3.5-flash`` (free-tier Flash).
  GEMINI_FALLBACK_MODELS  comma-separated models tried in order when the main model is
                          overloaded (429/5xx) or times out; default
                          ``gemini-flash-latest,gemini-flash-lite-latest``. Empty disables it.
  GEMINI_THINKING_LEVEL   default ``low`` (faster answers); empty lets the model decide.
  GEMINI_TIMEOUT_SECONDS  per-model request timeout, default 60.
  GEMINI_DEEP_MODEL       model for on-request "Deep review", default ``gemini-4-hydrogen``;
                          empty hides the option. Uses the model's own thinking level.
  GEMINI_DEEP_TIMEOUT_SECONDS  default 180. If the deep model is busy or times out, the
                          main model answers once instead (labelled, and not saved as deep).

Chess caveat: language models do not calculate chess reliably, so prompts give the model
Stockfish's verdicts (evaluations, classifications, win-% drops) and tell it to explain
those rather than invent variations.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import chess
import requests
from dotenv import load_dotenv

try:
    from . import db
except ImportError:  # flat layout inside the API container
    import db

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Free tier: the Flash models allow ~20 requests a day each, the Flash Lite models ~500.
# Reviews use the best Flash model and fall back down the list; chat (one request per
# message) uses Flash Lite.


def _models(env: str, default: str, exclude: str = "") -> list[str]:
    return [m.strip() for m in os.getenv(env, default).split(",") if m.strip() and m.strip() != exclude]


GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip() or "gemini-3.6-flash"
GEMINI_FALLBACK_MODELS = _models(
    "GEMINI_FALLBACK_MODELS", "gemini-3.8-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite", GEMINI_MODEL)
GEMINI_CHAT_MODEL = os.getenv("GEMINI_CHAT_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_CHAT_FALLBACK_MODELS = _models(
    "GEMINI_CHAT_FALLBACK_MODELS", "gemini-3.1-flash-lite", GEMINI_CHAT_MODEL)
GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "low").strip().lower()
GEMINI_TIMEOUT_SECONDS = float(os.getenv("GEMINI_TIMEOUT_SECONDS", "60"))
GEMINI_DEEP_MODEL = os.getenv("GEMINI_DEEP_MODEL", "gemini-4-hydrogen").strip()
GEMINI_DEEP_TIMEOUT_SECONDS = float(os.getenv("GEMINI_DEEP_TIMEOUT_SECONDS", "180"))
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# Bump when prompts or schemas change so cached answers are regenerated.
PROMPT_VERSION = "4"

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


log = logging.getLogger("chess_insights.ai")


class AIError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def enabled() -> bool:
    return bool(GEMINI_API_KEY)


def status() -> dict:
    return {
        "enabled": enabled(),
        "provider": "Google Gemini",
        "model": GEMINI_MODEL if enabled() else None,
        "fallback_models": GEMINI_FALLBACK_MODELS if enabled() else [],
        "chat_model": GEMINI_CHAT_MODEL if enabled() else None,
        "exhausted_models": sorted(m for m in list(_exhausted_until) if quota_exhausted(m)),
        "deep_model": (GEMINI_DEEP_MODEL or None) if enabled() else None,
    }


# ------------------------------------------------------------------------------
# Gemini client
# ------------------------------------------------------------------------------
def _call_model(model: str, system: str, prompt, schema: Optional[dict], thinking: bool = True,
                timeout: float = GEMINI_TIMEOUT_SECONDS) -> dict:
    """One Gemini request. `prompt` is a string (single turn) or a list of Gemini `contents`
    (a conversation). With a schema the answer is parsed JSON; without, {"text": ...}."""
    contents = prompt if isinstance(prompt, list) else [{"role": "user", "parts": [{"text": prompt}]}]
    config = ({"responseMimeType": "application/json", "responseSchema": schema, "temperature": 0.4}
              if schema else {"temperature": 0.6})
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": contents,
        "generationConfig": config,
    }
    if thinking and GEMINI_THINKING_LEVEL:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": GEMINI_THINKING_LEVEL}
    resp = requests.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": GEMINI_API_KEY, "Content-Type": "application/json"},
        json=body,
        timeout=timeout,
    )
    if resp.status_code != 200:
        try:
            err = resp.json().get("error", {})
            detail = err.get("message", "")
            # 429s name the exhausted quota (e.g. "...RequestsPerDay...") only in the details.
            quota_ids = [v.get("quotaId", "") for d in err.get("details") or [] if isinstance(d, dict)
                         for v in d.get("violations") or [] if isinstance(v, dict)]
            if any(quota_ids):
                detail += f" [quota: {', '.join(q for q in quota_ids if q)}]"
        except (ValueError, AttributeError):
            detail = resp.text[:300]
        if resp.status_code == 400 and thinking and "thinking" in detail.lower():
            return _call_model(model, system, prompt, schema, thinking=False, timeout=timeout)  # no levels
        raise AIError(f"Gemini {model} returned {resp.status_code}: {detail}", resp.status_code)
    data = resp.json()
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise AIError(f"Gemini {model} returned no answer ({reason})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    # The answer can be split across several text parts (Gemini 4 models do this); thought
    # summaries, if any, are flagged and skipped.
    text = "".join(p["text"] for p in parts if p.get("text") and not p.get("thought")).strip()
    if not schema:
        if not text:
            raise AIError(f"Gemini {model} returned an empty answer")
        return {"text": text}
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    try:
        return json.loads(text)
    except ValueError as exc:
        raise AIError(f"Gemini {model} returned malformed JSON") from exc


def _friendly(err: AIError) -> AIError:
    if err.status_code == 429:
        return AIError(
            "Gemini's free-tier quota is used up for now. Try again in a minute, or tomorrow if "
            "the daily limit was reached.",
            429,
        )
    if err.status_code in (500, 502, 503):
        return AIError(
            "Gemini is busy right now (free-tier models are often in high demand). Try again in "
            "a minute.",
            503,
        )
    return err


# Cloud Run's default request timeout is 300 s; stay inside it.
REQUEST_BUDGET_SECONDS = float(os.getenv("GEMINI_REQUEST_BUDGET_SECONDS", "270"))


def _attempt(model: str, system: str, prompt, schema: Optional[dict], timeout: float,
             thinking: bool = True) -> dict:
    try:
        return _call_model(model, system, prompt, schema, thinking=thinking, timeout=timeout)
    except requests.Timeout:
        raise AIError(f"Gemini {model} didn't answer within {timeout:.0f}s", 504)
    except requests.RequestException as exc:
        raise AIError(f"Could not reach Gemini: {exc}", 502)


# ------------------------------------------------------------------------------
# Daily quotas: once a model says its free daily quota is used up, skip it until the
# quota resets (midnight Pacific time) instead of spending time and requests on it.
# ------------------------------------------------------------------------------
_exhausted_until: dict[str, datetime] = {}


def _next_quota_reset(now: Optional[datetime] = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        pacific = ZoneInfo("America/Los_Angeles")
    except Exception:  # no tz database: Pacific standard time is close enough
        pacific = timezone(timedelta(hours=-8))
    local = now.astimezone(pacific)
    midnight = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(timezone.utc)


def _is_daily_quota(err: "AIError") -> bool:
    text = str(err).lower().replace(" ", "")
    return err.status_code == 429 and ("perday" in text or "daily" in text)


def _note_failure(model: str, err: "AIError") -> None:
    if _is_daily_quota(err):
        _exhausted_until[model] = _next_quota_reset()
        log.warning("Gemini %s has used its daily free quota; skipping it until %s", model,
                    _exhausted_until[model].isoformat())


def quota_exhausted(model: str) -> bool:
    until = _exhausted_until.get(model)
    if until and datetime.now(timezone.utc) < until:
        return True
    _exhausted_until.pop(model, None)
    return False


def generate(system: str, prompt, schema: Optional[dict], per_attempt: Optional[float] = None,
             deadline: Optional[float] = None, models: Optional[list[str]] = None) -> tuple[dict, str]:
    """Try each model in turn (main, then fallbacks) until one answers or the deadline
    (monotonic time) passes. Models whose daily quota is used up are skipped."""
    if not enabled():
        raise AIError("Gemini is not configured (set GEMINI_API_KEY)", 503)
    per_attempt = per_attempt or GEMINI_TIMEOUT_SECONDS
    deadline = deadline or time.monotonic() + REQUEST_BUDGET_SECONDS
    attempts = models or [GEMINI_MODEL] + GEMINI_FALLBACK_MODELS
    last_error: Optional[AIError] = None
    for model in attempts:
        if quota_exhausted(model):
            last_error = last_error or AIError(f"Gemini {model} daily quota used up", 429)
            continue
        remaining = deadline - time.monotonic()
        if remaining < 10:
            break
        try:
            return _attempt(model, system, prompt, schema, min(per_attempt, remaining)), model
        except AIError as exc:
            last_error = exc
            _note_failure(model, exc)
            log.warning("Gemini %s failed (HTTP %s); %s", model, exc.status_code,
                        "trying next model" if exc.status_code in RETRYABLE_STATUS else "giving up")
            if exc.status_code not in RETRYABLE_STATUS:
                break
    raise _friendly(last_error or AIError("Gemini didn't answer in time", 504))


def generate_deep(system: str, prompt, schema: Optional[dict], per_attempt: Optional[float] = None,
                  fallback_models: Optional[list[str]] = None) -> tuple[dict, str, Optional[str]]:
    """One attempt on the deep model with its own thinking, then the usual chain with
    whatever time is left. Returns (result, model, fallback_reason)."""
    if not enabled() or not GEMINI_DEEP_MODEL:
        raise AIError("Deep review is not configured (set GEMINI_DEEP_MODEL)", 503)
    deadline = time.monotonic() + REQUEST_BUDGET_SECONDS
    deep_timeout = min(GEMINI_DEEP_TIMEOUT_SECONDS, REQUEST_BUDGET_SECONDS - 60)
    if quota_exhausted(GEMINI_DEEP_MODEL):
        result, model = generate(system, prompt, schema, per_attempt=per_attempt, deadline=deadline,
                                 models=fallback_models)
        return result, model, "has used today's free quota"
    try:
        return _attempt(GEMINI_DEEP_MODEL, system, prompt, schema, deep_timeout,
                        thinking=False), GEMINI_DEEP_MODEL, None
    except AIError as exc:
        _note_failure(GEMINI_DEEP_MODEL, exc)
        if exc.status_code not in RETRYABLE_STATUS:
            raise _friendly(exc)
        reason = (
            "was busy (high demand)" if exc.status_code in (500, 503)
            else "has used today's free quota" if _is_daily_quota(exc)
            else "hit the free-tier limit" if exc.status_code == 429
            else f"didn't answer within {deep_timeout:.0f}s" if exc.status_code == 504
            else "couldn't be reached"
        )
    log.warning("Deep model %s %s; falling back", GEMINI_DEEP_MODEL, reason)
    result, model = generate(system, prompt, schema, per_attempt=per_attempt, deadline=deadline,
                             models=fallback_models)
    return result, model, reason


# ------------------------------------------------------------------------------
# Cache
# ------------------------------------------------------------------------------
def ensure_cache_table(conn, backend: db.BackendType) -> None:
    ts = "DATETIME(6)" if backend == "singlestore" else "TIMESTAMPTZ"
    text = "LONGTEXT" if backend == "singlestore" else "TEXT"
    extra = ", SHARD KEY (cache_key)" if backend == "singlestore" else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS ai_analyses (
                cache_key VARCHAR(64) NOT NULL,
                kind VARCHAR(16) NOT NULL,
                subject VARCHAR(255),
                model VARCHAR(64),
                result {text} NOT NULL,
                requested_by VARCHAR(255),
                created_at {ts} NOT NULL,
                PRIMARY KEY (cache_key){extra}
            )
            """
        )
    conn.commit()


def cache_key(kind: str, prompt: str, deep: bool = False) -> str:
    model = GEMINI_DEEP_MODEL if deep else GEMINI_MODEL
    return hashlib.sha256(f"{PROMPT_VERSION}|{kind}|{model}|{prompt}".encode()).hexdigest()


def cache_get(conn, key: str) -> Optional[dict]:
    with conn.cursor() as cur:
        cur.execute("SELECT model, result, created_at FROM ai_analyses WHERE cache_key = %s", (key,))
        row = cur.fetchone()
    if not row:
        return None
    if not isinstance(row, dict):
        row = {"model": row[0], "result": row[1], "created_at": row[2]}
    return {"model": row["model"], "result": json.loads(row["result"]), "created_at": row["created_at"]}


def cache_put(conn, backend: db.BackendType, key: str, kind: str, subject: str, model: str,
              result: dict, requested_by: Optional[str]) -> datetime:
    now = db.normalize_dt(datetime.now(timezone.utc), backend=backend)
    payload = json.dumps(result)
    with conn.cursor() as cur:
        cur.execute("DELETE FROM ai_analyses WHERE cache_key = %s", (key,))
        cur.execute(
            "INSERT INTO ai_analyses (cache_key, kind, subject, model, result, requested_by, created_at) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (key, kind, subject[:255], model, payload, requested_by, now),
        )
    conn.commit()
    return now


def cached_generate(conn, backend: db.BackendType, kind: str, subject: str, system: str,
                    prompt: str, schema: dict, refresh: bool, requested_by: Optional[str],
                    postprocess=None, deep: bool = False, per_attempt: Optional[float] = None) -> dict:
    ensure_cache_table(conn, backend)
    if deep:
        kind = f"{kind}-deep"
    key = cache_key(kind, prompt, deep)
    if not refresh:
        hit = cache_get(conn, key)
        if hit:
            return {**hit, "cached": True, "deep": deep}
    t0 = time.monotonic()
    reason = None
    if deep:
        result, model, reason = generate_deep(system, prompt, schema, per_attempt=per_attempt)
    else:
        result, model = generate(system, prompt, schema, per_attempt=per_attempt)
    if postprocess:
        result = postprocess(result)
    # A deep request answered by the main model (deep model busy) is not saved as deep,
    # so the next "Deep review" click tries the deep model again.
    deep_fallback = deep and model != GEMINI_DEEP_MODEL
    created = (
        datetime.now(timezone.utc)
        if deep_fallback
        else cache_put(conn, backend, key, kind, subject, model, result, requested_by)
    )
    return {
        "model": model,
        "result": result,
        "created_at": created,
        "cached": False,
        "deep": deep,
        "deep_fallback": deep_fallback,
        "deep_fallback_reason": reason if deep_fallback else None,
        "seconds": round(time.monotonic() - t0, 1),
    }


# ------------------------------------------------------------------------------
# Prompts & schemas
# ------------------------------------------------------------------------------
COACH_SYSTEM = (
    "You are an experienced, encouraging chess coach reviewing a club player's own games. "
    "All evaluations, move classifications and accuracy figures come from Stockfish and the "
    "app's analysis; treat them as ground truth. Do not invent concrete variations, piece "
    "placements or tactics that the data does not show, because you cannot calculate reliably. "
    "Where the data gives Stockfish's better move and line for a position, you may quote them "
    "and explain the idea behind them in general terms; never suggest a move or line that is "
    "not given. "
    "Explain the patterns behind the numbers, refer to moves by number and SAN as given, and "
    "keep advice practical for a player at this rating. Statistics show correlation, not "
    "cause: for example, players think longer in harder positions, so more errors on long thinks "
    "does not by itself mean thinking less would help; say so when it matters. Only trust "
    "samples of roughly 20+ games or moves. Write in plain British English, no markdown, "
    "second person ('you')."
)

_STR = {"type": "STRING"}

GAME_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {**_STR, "description": "2-4 sentences on how the game went and what decided it."},
        "turning_points": {
            "type": "ARRAY",
            "description": "3-6 moments that changed the evaluation most, in game order.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "ply": {"type": "INTEGER", "description": "Ply number exactly as given in the move list."},
                    "move": {**_STR, "description": "Move number and SAN, e.g. '12. Nxc7+' or '18... Qe7'."},
                    "side": {"type": "STRING", "enum": ["you", "opponent"]},
                    "comment": {**_STR, "description": "1-2 sentences: what happened and why it mattered."},
                    "better": {
                        "type": "OBJECT",
                        "description": (
                            "Only when this move cost something and its MOVES line gives 'best': "
                            "the engine's better move and line exactly as given, and the idea behind it."
                        ),
                        "properties": {
                            "move": {**_STR, "description": "The 'best' (or 'alt') move exactly as given, SAN only."},
                            "line": {**_STR, "description": "The given 'line' for it, unchanged (may be shortened)."},
                            "idea": {**_STR, "description": "1 sentence: what the better move achieves or prevents."},
                        },
                        "required": ["move", "idea"],
                    },
                },
                "required": ["ply", "move", "side", "comment"],
            },
        },
        "strengths": {"type": "ARRAY", "items": _STR, "description": "1-3 things you did well."},
        "improvements": {"type": "ARRAY", "items": _STR, "description": "1-3 specific things to work on."},
        "lesson": {**_STR, "description": "One-sentence takeaway to remember from this game."},
    },
    "required": ["summary", "turning_points", "strengths", "improvements", "lesson"],
}

_POINT = {
    "type": "OBJECT",
    "properties": {
        "title": {**_STR, "description": "Short heading, under 8 words."},
        "detail": {**_STR, "description": "1-3 sentences citing the specific numbers that support it."},
    },
    "required": ["title", "detail"],
}

INSIGHTS_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "headline": {**_STR, "description": "One-sentence verdict on the most important finding."},
        "strengths": {"type": "ARRAY", "items": _POINT, "description": "2-4 strengths."},
        "weaknesses": {"type": "ARRAY", "items": _POINT, "description": "2-4 weaknesses or leaks."},
        "recommendations": {"type": "ARRAY", "items": _POINT, "description": "3-5 concrete, prioritised actions."},
    },
    "required": ["headline", "strengths", "weaknesses", "recommendations"],
}

FOCUS_BRIEFS = {
    "overview": (
        "Give an overall review of this player's results: what wins and loses their games, how "
        "accuracy, game length, endings, opponent strength and time of day relate to results, and "
        "where the biggest rating gains are."
    ),
    "openings": (
        "Review this player's opening repertoire: which families score well or badly for each "
        "colour (only trust samples of roughly 20+ games), recurring opening mistakes, book "
        "knowledge, and what to keep, fix, study or drop."
    ),
    "time": (
        "Review this player's time management: how they spend the clock by move number and move "
        "quality, whether thinking longer helps, how errors change with little time left, and "
        "concrete clock habits to adopt."
    ),
    "sessions": (
        "Review this player's playing sessions (runs of games no more than 30 minutes apart; a "
        "10-30 minute gap inside a session is a mini break). Judge results mainly by "
        "vs_expected: score minus the rating-expected score, in percentage points, which "
        "separates tiredness from tougher pairings. Look at how results, accuracy, errors and "
        "move speed change with game number, time into the session and games since a break; "
        "whether there is a point where fatigue sets in (fatigue is null when no clear drop was "
        "found: say so rather than inventing one); how they play after wins and after losses "
        "(tilt); whether mini breaks help; and short vs long sessions. Long sessions and play "
        "after losses are partly a choice (people keep playing to win back rating), so phrase "
        "those as patterns, not proof. Recommend concrete session habits: a game or time "
        "limit, when to take a break, when to stop."
    ),
}


def _num(v: Any) -> Any:
    if isinstance(v, float):
        return round(v, 1)
    if hasattr(v, "__float__") and not isinstance(v, (int, bool)):
        try:
            return round(float(v), 1)
        except (TypeError, ValueError):
            return str(v)
    if isinstance(v, datetime):
        return v.date().isoformat()
    return v


def _compact(obj: Any, list_limit: int = 40) -> Any:
    """Round numbers, drop nulls and cap list lengths to keep the prompt small."""
    if isinstance(obj, dict):
        return {k: _compact(v, list_limit) for k, v in obj.items() if v is not None and v != []}
    if isinstance(obj, (list, tuple)):
        return [_compact(v, list_limit) for v in list(obj)[:list_limit]]
    return _num(obj)


def describe_filters(params: dict) -> str:
    parts = []
    tc = params.get("time_class") or "all"
    parts.append(f"time control: {tc}")
    if params.get("start_date") or params.get("end_date"):
        parts.append(f"dates {params.get('start_date') or '…'} to {params.get('end_date') or '…'}")
    else:
        days = int(params.get("days") or 0)
        parts.append(f"last {days} days" if days > 0 else "all dates")
    if (params.get("color") or "all") != "all":
        parts.append(f"playing {params['color']}")
    rated = (params.get("rated") or "rated").lower()
    if rated == "all":
        parts.append("rated and unrated games")
    elif rated == "unrated":
        parts.append("unrated games only")
    for k, v in params.items():
        if k in ("time_class", "days", "start_date", "end_date", "color", "accuracy_scale", "rated",
                 "trend_granularity", "trend_games", "pressure_seconds"):
            continue
        if v not in (None, "", "all"):
            parts.append(f"{k.replace('_', ' ')} = {v}")
    return "; ".join(parts)


def build_insights_prompt(focus: str, params: dict, insights: dict, time_data: Optional[dict]) -> str:
    keep_overview = [
        "summary", "win_causes", "loss_causes", "win_terminations", "loss_terminations",
        "draw_terminations", "game_flows", "end_phase_dist", "endgame_entry_dist",
        "my_acc_dist", "opp_acc_dist", "acc_diff_dist", "move_count_dist", "opp_rating_dist",
        "by_hour", "move_quality", "opp_move_quality", "trends",
    ]
    if focus == "openings":
        data = {
            "summary": insights.get("summary"),
            "opening_families": insights.get("openings"),
            "opening_mistakes": insights.get("opening_mistakes"),
            "opening_analytics": insights.get("opening_analytics"),
        }
        data = _compact(data, list_limit=30)
        # Variant lists are long; keep the top few per family.
        for fam in data.get("opening_families", []):
            if isinstance(fam.get("variants"), list):
                fam["variants"] = fam["variants"][:5]
    elif focus == "sessions":
        data = {"summary": insights.get("summary"), "sessions": time_data}
        data = _compact(data, list_limit=60)
    elif focus == "time":
        data = {"summary": insights.get("summary"), "time_management": time_data}
        data = _compact(data, list_limit=60)
    else:
        data = _compact({k: insights.get(k) for k in keep_overview}, list_limit=40)
        data["top_opening_families"] = _compact(insights.get("openings") or [], list_limit=10)
        for fam in data["top_opening_families"]:
            fam.pop("variants", None)

    return (
        f"{FOCUS_BRIEFS[focus]}\n\n"
        f"Filters applied: {describe_filters(params)}.\n"
        "Accuracy figures are percentages (Chess.com CAPS scale unless labelled Lichess). "
        "Win-% drop is the loss in winning chances caused by a move. Daily games are excluded "
        "from time data.\n\n"
        f"DATA (JSON):\n{json.dumps(data, default=str, separators=(',', ':'))}"
    )


def _game_block(game: dict, moves: list[dict]) -> str:
    """Game metadata plus one line per ply (Stockfish eval, class, drop, clock)."""
    you = game.get("player_color") or "white"
    lines = []
    board = chess.Board()
    for m in moves:
        ply = int(m["ply"])
        mover = "you" if m.get("is_player") not in (False, 0) else "opp"
        ev = m.get("eval_cp")
        ev_txt = f"{ev / 100:+.2f}" if ev is not None else "?"
        bits = [f"ply {ply}", move_label(ply, m.get('move_san') or '?'), mover, f"eval {ev_txt}"]
        if m.get("classification"):
            bits.append(m["classification"])
        if m.get("win_pct_drop"):
            bits.append(f"drop {float(m['win_pct_drop']):.1f}%")
        if m.get("time_spent_sec") is not None:
            bits.append(f"think {float(m['time_spent_sec']):.1f}s")
        if m.get("clock_sec") is not None:
            bits.append(f"clock {float(m['clock_sec']):.0f}s")
        if m.get("classification") in ("mistake", "miss", "blunder") and board is not None:
            bits.append(f"fen_before {board.fen()}")
        if board is not None:
            try:
                board.push_san(m.get("move_san") or "")
            except ValueError:
                board = None  # stop giving positions if the stored moves don't replay
        best = m.get("best_move_san")
        costly = (m.get("win_pct_drop") or 0) >= 1.0 or m.get("classification") in (
            "good", "inaccuracy", "mistake", "miss", "blunder")
        if best and best != m.get("move_san") and costly:
            line = " ".join((m.get("best_line") or best).split()[:6])
            bits.append(f"best {best} (line: {line})")
            alt = m.get("alt_move_san")
            if alt and alt not in (best, m.get("move_san")):
                bits.append(f"alt {alt}")
        lines.append(" | ".join(bits))

    meta = {
        "you_played": you,
        "your_rating": game.get("player_rating"),
        "opponent_rating": game.get("opponent_rating"),
        "time_class": game.get("time_class"),
        "time_control_seconds": game.get("time_control"),
        "result_for_you": game.get("result"),
        "how_it_ended": game.get("win_termination") if game.get("result") == "win" else game.get("termination"),
        "opening": f"{game.get('eco_code') or ''} {game.get('opening_name') or ''}".strip(),
        "your_accuracy": game.get("chesscom_accuracy"),
        "opponent_accuracy": game.get("opp_chesscom_accuracy"),
        "app_cause": game.get("win_cause") if game.get("result") == "win" else game.get("loss_cause"),
        "app_game_flow": game.get("game_flow"),
    }
    out = f"GAME: {json.dumps(_compact(meta), default=str)}\nMOVES:\n" + "\n".join(lines)
    own = game.get("variations") or []
    if own:
        rows = []
        for v in own[:20]:
            ply = int(v.get("ply") or 0)
            label = move_label(ply, "").strip()
            ev = v.get("eval_cp")
            verdict = ("" if ev is None else
                       f" -> Stockfish {'mate' if v.get('mate') is not None and abs(ev) >= 10000 else f'{ev / 100:+.2f}'} for you")
            note = f' (note: "{str(v.get("note"))[:200]}")' if v.get("note") else ""
            rows.append(f"instead of ply {ply} ({label}): {' '.join(v.get('moves') or [])}{verdict}{note}")
        out += ("\nYOUR OWN ANALYSIS LINES (played on the board by the player, not engine lines; "
                "the Stockfish value is for the position at the end of the line):\n" + "\n".join(rows))
    return out


MOVES_LEGEND = (
    "Each MOVES line is one ply. 'eval' is Stockfish's evaluation in pawns from YOUR point of "
    "view after the move (positive = you are better). 'drop' is the win-% the mover gave away. "
    "'think' is seconds spent on the move and 'clock' the time left afterwards. 'best' is "
    "Stockfish's preferred move in the position before this move (when the move played "
    "differed), with its main line; 'alt' is the engine's second choice. 'fen_before' (on "
    "mistakes and blunders) is the exact position before the move: use it when describing where "
    "pieces stand or what is attacked. Opening book moves may have no classification."
)


def build_game_prompt(game: dict, moves: list[dict]) -> str:
    return f"Review this game for the player ('you').\n{MOVES_LEGEND}\n\n{_game_block(game, moves)}"


def build_batch_prompt(items: list[tuple[dict, list[dict]]]) -> str:
    blocks = [
        f"=== Game {i} (game_id {game['game_id']}) ===\n{_game_block(game, moves)}"
        for i, (game, moves) in enumerate(items, 1)
    ]
    return (
        f"Review these {len(items)} games by the same player ('you') together. First give an "
        "overall review: what these games have in common, recurring strengths and mistakes, and "
        "what to work on. In all text refer to games as 'Game 1', 'Game 2' and so on, never by "
        "game_id. Then review each game briefly, echoing its game_id exactly in the game_id "
        "field. Keep each game review short (2-4 turning points) so every game is covered.\n"
        f"{MOVES_LEGEND}\n\n" + "\n\n".join(blocks)
    )


_GAME_REVIEW_PROPS = GAME_SCHEMA["properties"]

BATCH_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "overall": {
            "type": "OBJECT",
            "properties": {
                "summary": {**_STR, "description": "3-5 sentences on how these games went overall."},
                "patterns": {"type": "ARRAY", "items": _POINT, "description": "2-4 recurring themes across the games, citing which games (as 'Game N')."},
                "recommendations": {"type": "ARRAY", "items": _POINT, "description": "2-4 prioritised things to work on."},
            },
            "required": ["summary", "patterns", "recommendations"],
        },
        "games": {
            "type": "ARRAY",
            "description": "One review per game, in the order given.",
            "items": {
                "type": "OBJECT",
                "properties": {"game_id": {**_STR, "description": "The game_id exactly as given."}, **_GAME_REVIEW_PROPS},
                "required": ["game_id", "summary", "turning_points", "strengths", "improvements", "lesson"],
            },
        },
    },
    "required": ["overall", "games"],
}


def _session_line(g: dict) -> str:
    gap = ("first game" if g.get("gap_min") is None
           else f"{g['gap_min']:.0f} min after the previous game" + (" (mini break)" if g.get("mini_break") else ""))
    result = g["result"]
    how = g.get("win_termination") if result == "win" else g.get("termination")
    parts = [
        f"Game {g['position']}",
        f"started {g['started_at']:%H:%M} UTC, {g.get('elapsed_min', 0):.0f} min into the session, {gap}",
        f"{g.get('time_class')} {g.get('time_control') or ''}".strip() + ("" if g.get("rated", True) else " (unrated)"),
        f"you {g.get('player_color')} {g.get('player_rating') or '?'} vs {g.get('opponent_rating') or '?'}",
        f"{result}" + (f" ({'opponent ' if result == 'win' else ''}{str(how).replace('_', ' ')})" if how else ""),
    ]
    if g.get("analyzed"):
        acc = f"accuracy {g['accuracy']:.1f}" if g.get("accuracy") is not None else "accuracy n/a"
        parts.append(f"{acc}, {g.get('blunders', 0)} blunders, {g.get('errors', 0)} mistakes+misses+blunders")
        if g.get("avg_move_sec") is not None:
            parts.append(f"{g['avg_move_sec']:.1f}s per move")
    else:
        parts.append("not analysed")
    if g.get("opening_name"):
        parts.append(str(g["opening_name"]))
    return " | ".join(parts)


def _session_blocks(items, position) -> list[str]:
    return [
        f"=== Game {position.get(str(game['game_id']), '?')} (game_id {game['game_id']}) ===\n{_game_block(game, moves)}"
        for game, moves in items
    ]


def build_session_prompt(timeline: list[dict], items: list[tuple[dict, list[dict]]],
                         position: dict, analysed: Optional[int] = None) -> str:
    """One playing session: a line per game (all of them) plus full move data for the
    first block of games to review individually (labelled by their number in the session).
    Later blocks are reviewed by separate requests (build_session_chunk_prompt)."""
    blocks = _session_blocks(items, position)
    n, k = len(timeline), len(items)
    analysed = analysed if analysed is not None else k
    chosen = ("all of them" if k == n else
              f"the first {k} analysed games; the other games are reviewed separately, so use the "
              "timeline for them in the session review" if analysed > k else
              f"the {k} analysed games")
    return (
        f"Review this playing session by one player ('you'): {n} games played back to back "
        f"(a new session starts after a 30+ minute gap; a 10-30 minute gap is a 'mini break'). "
        "First review the session as a whole: how it went from start to finish, whether "
        "results, accuracy, blunders or time use changed as it went on (fatigue), how you "
        "reacted to wins and losses (tilt, momentum), what the mini breaks did, and whether and "
        "when it would have been better to stop or take a break. Refer to games as 'Game N' "
        "using the numbers below (their order in the session), never by game_id. Then review "
        f"each game given move by move ({chosen}) briefly, echoing its game_id exactly in the "
        "game_id field, in the order given.\n\n"
        "Session timeline:\n" + "\n".join(_session_line(g) for g in timeline) +
        f"\n\n{MOVES_LEGEND}\n\n" + "\n\n".join(blocks)
    )


def build_session_chunk_prompt(timeline: list[dict], items: list[tuple[dict, list[dict]]],
                               position: dict) -> str:
    """A later block of a session's games: individual reviews only, with the timeline so the
    reviews can mention where in the session each game came."""
    return (
        f"These are some of the {len(timeline)} games of one playing session by one player "
        "('you'), played back to back. The session as a whole has already been reviewed; now "
        f"review each of these {len(items)} games briefly (2-4 turning points), in the order "
        "given, echoing its game_id exactly in the game_id field. Refer to games as 'Game N' "
        "using their numbers in the session, never by game_id; you may note where the game "
        "came in the session (e.g. after a run of losses, late in a long session).\n\n"
        "Session timeline:\n" + "\n".join(_session_line(g) for g in timeline) +
        f"\n\n{MOVES_LEGEND}\n\n" + "\n\n".join(_session_blocks(items, position))
    )


SESSION_GAMES_SCHEMA = {
    "type": "OBJECT",
    "properties": {"games": BATCH_SCHEMA["properties"]["games"]},
    "required": ["games"],
}


SESSION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "overall": {
            "type": "OBJECT",
            "properties": {
                "summary": {**_STR, "description": "3-5 sentences on how the session went from start to finish."},
                "arc": {"type": "ARRAY", "items": _POINT, "description": "2-4 phases of the session in order (e.g. 'Games 1-4: ...'), with what changed and why."},
                "stop_advice": {**_STR, "description": "1-2 sentences: whether and when stopping or a break would have helped, citing the game number."},
                "patterns": {"type": "ARRAY", "items": _POINT, "description": "2-4 recurring themes across the games, citing which games (as 'Game N')."},
                "recommendations": {"type": "ARRAY", "items": _POINT, "description": "2-4 prioritised things to do differently in future sessions."},
            },
            "required": ["summary", "arc", "stop_advice", "patterns", "recommendations"],
        },
        "games": BATCH_SCHEMA["properties"]["games"],
    },
    "required": ["overall", "games"],
}


def fix_batch(result: dict, items: list[tuple[dict, list[dict]]]) -> dict:
    """Match game reviews to the requested games (in request order) and correct each
    review's turning points from that game's moves."""
    by_id = {str(g.get("game_id", "")).strip(): g for g in result.get("games") or []}
    games = []
    for game, moves in items:
        gid = str(game["game_id"])
        review = by_id.get(gid)
        if review is None:
            games.append({"game_id": gid, "missing": True})
            continue
        review = fix_turning_points({**review, "game_id": gid}, moves)
        games.append(review)
    result["games"] = games
    return result


def move_label(ply: int, san: str) -> str:
    num = (ply + 1) // 2
    return f"{num}. {san}" if ply % 2 == 1 else f"{num}... {san}"


def _fix_better(better: Any, mv: dict) -> Optional[dict]:
    """Keep a suggested better move only if it is the engine's (best or second choice) for
    that position; the line always comes from the engine, never the model."""
    best, alt, played = mv.get("best_move_san"), mv.get("alt_move_san"), mv.get("move_san")
    if not best or best == played:
        return None
    engine_line = (mv.get("best_line") or best).split()
    if not isinstance(better, dict):
        return None
    said = re.sub(r"^\d+\.+\s*", "", str(better.get("move") or "").strip())
    if said == best:
        return {"move": best, "line": engine_line, "idea": better.get("idea") or ""}
    if alt and said == alt and alt != played:
        return {"move": alt, "line": [alt], "idea": better.get("idea") or ""}
    # The model named some other move: show the engine's move, without its idea text.
    return {"move": best, "line": engine_line, "idea": ""}


def fix_turning_points(result: dict, moves: list[dict]) -> dict:
    """Replace the model's move labels and sides with the real ones.

    Models miscount move numbers, so each turning point is matched to a stored move: by
    ply when the SAN agrees, else by the SAN the model wrote (nearest to its ply). Points
    that match no move are dropped.
    """
    by_ply = {int(m["ply"]): m for m in moves if m.get("move_san")}
    fixed = []
    for tp in result.get("turning_points") or []:
        try:
            ply = int(tp.get("ply"))
        except (TypeError, ValueError):
            ply = 0
        text = str(tp.get("move") or "")
        sans = [m["move_san"] for m in by_ply.values()]
        named = next((san for san in sorted(set(sans), key=len, reverse=True)
                      if re.search(rf"(?<![\w]){re.escape(san)}(?![\w])", text)), None)
        mv = by_ply.get(ply)
        if not mv or (named and mv["move_san"] != named):
            candidates = [m for m in by_ply.values() if named and m["move_san"] == named]
            mv = min(candidates, key=lambda m: abs(int(m["ply"]) - ply)) if candidates else None
        if not mv:
            continue
        p = int(mv["ply"])
        point = {
            **tp,
            "ply": p,
            "move": move_label(p, mv["move_san"]),
            "side": "you" if mv.get("is_player") not in (False, 0) else "opponent",
        }
        better = _fix_better(tp.get("better"), mv)
        if better:
            point["better"] = better
        else:
            point.pop("better", None)
        fixed.append(point)
    fixed.sort(key=lambda t: t["ply"])
    result["turning_points"] = fixed
    return result


# ------------------------------------------------------------------------------
# Chat: an ongoing conversation about a set of games, kept in ai_chats
# ------------------------------------------------------------------------------
CHAT_MAX_GAMES = 20
CHAT_HISTORY_MESSAGES = 40  # earlier messages are dropped from what Gemini sees

CHAT_RULES = (
    "You are now in a conversation with the player about the games below. Answer their "
    "questions directly and conversationally, building on what has already been said. Keep "
    "answers focused (usually 1-3 short paragraphs). Plain text: no markdown except simple "
    "'- ' bullet lists. Refer to games as 'Game N' and to moves by number and SAN as given "
    "(e.g. 'Game 2, 13... Bd5'). Only quote engine moves and lines that appear in the data "
    "('best', 'line', 'alt'); if asked about a move or line that isn't there, say you can't "
    "check it without the engine rather than guessing. If the player adds games, include them "
    "in your answers from then on."
)


def ensure_chat_table(conn, backend: db.BackendType) -> None:
    ts = "DATETIME(6)" if backend == "singlestore" else "TIMESTAMPTZ"
    text = "LONGTEXT" if backend == "singlestore" else "TEXT"
    extra = ", SHARD KEY (chat_id)" if backend == "singlestore" else ""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            CREATE TABLE IF NOT EXISTS ai_chats (
                chat_id VARCHAR(36) NOT NULL,
                title VARCHAR(255),
                game_ids {text} NOT NULL,
                seed {text},
                messages {text} NOT NULL,
                requested_by VARCHAR(255),
                created_at {ts} NOT NULL,
                updated_at {ts} NOT NULL,
                PRIMARY KEY (chat_id){extra}
            )
            """
        )
    conn.commit()


def chat_get(conn, chat_id: str) -> Optional[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT chat_id, title, game_ids, seed, messages, requested_by, created_at, updated_at "
            "FROM ai_chats WHERE chat_id = %s",
            (chat_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    if not isinstance(row, dict):
        row = dict(zip(("chat_id", "title", "game_ids", "seed", "messages", "requested_by",
                        "created_at", "updated_at"), row))
    return {
        **row,
        "game_ids": json.loads(row["game_ids"]),
        "seed": json.loads(row["seed"]) if row.get("seed") else None,
        "messages": json.loads(row["messages"]),
    }


def chat_save(conn, backend: db.BackendType, chat: dict, is_new: bool) -> None:
    now = db.normalize_dt(datetime.now(timezone.utc), backend=backend)
    with conn.cursor() as cur:
        if is_new:
            cur.execute(
                "INSERT INTO ai_chats (chat_id, title, game_ids, seed, messages, requested_by, "
                "created_at, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (chat["chat_id"], chat.get("title"), json.dumps(chat["game_ids"]),
                 json.dumps(chat["seed"]) if chat.get("seed") else None,
                 json.dumps(chat["messages"]), chat.get("requested_by"), now, now),
            )
        else:
            cur.execute(
                "UPDATE ai_chats SET title = %s, game_ids = %s, messages = %s, updated_at = %s "
                "WHERE chat_id = %s",
                (chat.get("title"), json.dumps(chat["game_ids"]), json.dumps(chat["messages"]),
                 now, chat["chat_id"]),
            )
    conn.commit()


def chat_list(conn, requested_by: Optional[str], limit: int = 30) -> list[dict]:
    where, params = ("WHERE requested_by = %s", [requested_by]) if requested_by else ("", [])
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT chat_id, title, game_ids, created_at, updated_at FROM ai_chats {where} "
            f"ORDER BY updated_at DESC LIMIT {int(limit)}",
            params,
        )
        rows = cur.fetchall()
    out = []
    for r in rows:
        if not isinstance(r, dict):
            r = dict(zip(("chat_id", "title", "game_ids", "created_at", "updated_at"), r))
        out.append({**r, "games": len(json.loads(r["game_ids"]))})
    return out


def chat_delete(conn, chat_id: str) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM ai_chats WHERE chat_id = %s", (chat_id,))
    conn.commit()


def build_chat_system(items: list[tuple[dict, list[dict]]], seed: Optional[dict]) -> str:
    blocks = [f"=== Game {i} ===\n{_game_block(game, moves)}" for i, (game, moves) in enumerate(items, 1)]
    earlier = ""
    if seed:
        earlier = ("\n\nEARLIER REVIEW (already shown to the player; build on it, don't repeat "
                   f"it):\n{json.dumps(seed, default=str, separators=(',', ':'))}")
    return (f"{COACH_SYSTEM}\n\n{CHAT_RULES}\n\n{MOVES_LEGEND}\n\nGAMES:\n" + "\n\n".join(blocks)
            + earlier)


def build_chat_contents(messages: list[dict]) -> list[dict]:
    """Stored messages -> Gemini contents. Notes (e.g. "Game 6 added") are folded into the
    next user turn so the model sees them in order; turns must alternate user/model."""
    contents, pending_notes = [], []
    for m in messages[-CHAT_HISTORY_MESSAGES:]:
        if m["role"] == "note":
            pending_notes.append(m["text"])
            continue
        role = "model" if m["role"] == "model" else "user"
        text = m["text"]
        if role == "user" and pending_notes:
            text = "".join(f"[{n}]\n" for n in pending_notes) + text
            pending_notes = []
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    while contents and contents[0]["role"] != "user":
        contents.pop(0)
    return contents


def chat_reply(system: str, contents: list[dict], deep: bool = False) -> tuple[str, str, Optional[str]]:
    """(reply text, model, deep-fallback reason)."""
    chat_models = [GEMINI_CHAT_MODEL] + GEMINI_CHAT_FALLBACK_MODELS
    if deep:
        result, model, reason = generate_deep(system, contents, None, per_attempt=120,
                                              fallback_models=chat_models)
    else:
        result, model = generate(system, contents, None, per_attempt=40, models=chat_models)
        reason = None
    return result["text"], model, reason
