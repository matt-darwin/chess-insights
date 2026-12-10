import React, { useEffect, useMemo, useRef, useState } from "react";
import { Sparkles, ChevronLeft, ChevronRight, X, Layers, Target, Brain, AlertTriangle, MessageSquare, TrendingDown, Coffee } from "lucide-react";
import GameModal from "./GameModal";
import { PgnExportButton } from "./PgnExport";
import { AIChat } from "./AIChat";
import {
  useAIStatus,
  postJSON,
  modelName,
  DEEP_LABEL,
  DeepBadge,
  deepThinking,
  Thinking,
  ErrorNote,
  ReviewBody,
  PointList,
  timeAgo,
} from "./AICoach";

export const BATCH_MAX = 10;

const RESULT_STYLES = {
  win: "text-emerald-300 border-emerald-500/40 bg-emerald-500/10",
  loss: "text-rose-300 border-rose-500/40 bg-rose-500/10",
  draw: "text-slate-300 border-slate-500/40 bg-slate-500/10",
};

function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function GameHeader({ meta, index }) {
  if (!meta) return null;
  const opp = meta.opponent_rating ? ` vs ${meta.opponent_rating}` : "";
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
      <span className="font-semibold text-slate-100 text-sm">Game {meta.position ?? index + 1}</span>
      <span
        className={`px-1.5 py-0.5 rounded border capitalize ${RESULT_STYLES[meta.result] || RESULT_STYLES.draw}`}
      >
        {meta.result}
        {meta.termination ? ` · ${String(meta.termination).replace(/_/g, " ")}` : ""}
      </span>
      <span>{shortDate(meta.played_at)}</span>
      <span className="capitalize">
        {meta.time_class} · {meta.player_color}
        {meta.player_rating ? ` (${meta.player_rating}${opp})` : ""}
      </span>
      {meta.opening_name && <span className="text-slate-300">{meta.opening_name}</span>}
      {meta.accuracy != null && (
        <span>
          Accuracy {Number(meta.accuracy).toFixed(1)}
          {meta.opp_accuracy != null ? ` / ${Number(meta.opp_accuracy).toFixed(1)}` : ""}
        </span>
      )}
    </div>
  );
}

function sessionWhen(session) {
  if (!session?.start) return "";
  const start = new Date(session.start);
  const end = new Date(session.end);
  const t = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return `${start.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })}, ${t(start)}–${t(end)}`;
}

/**
 * Reviews up to BATCH_MAX games in one Gemini request: an overall summary across the games,
 * then a pager through each game's own review. Turning points open the game replay at that move.
 *
 * With `session` (a session from /api/sessions/list), `gameIds` are all the session's games and
 * the review covers the session as a whole (arc, when to stop) plus up to 10 of its games.
 */
export default function BatchReview({ gameIds, deep = false, onClose, session = null }) {
  const status = useAIStatus();
  const deepModel = status?.deep_model;
  const [state, setState] = useState({ loading: true, data: null, error: null, deep: false });
  const [page, setPage] = useState(0);
  const [openGame, setOpenGame] = useState(null); // { gameId, ply, review }
  const [chatOpen, setChatOpen] = useState(false);

  // Sessions are reviewed in blocks of 10 games: the first answer covers the session as a
  // whole plus games 1-10; later blocks (one request each) are fetched in turn and appended.
  const [more, setMore] = useState({ games: [], meta: [], loading: null, error: null });
  const runId = useRef(0);
  const run = (refresh = false, deep = false) => {
    const id = ++runId.current;
    setState((s) => ({ ...s, loading: true, error: null, deep }));
    setMore({ games: [], meta: [], loading: null, error: null });
    const url = session ? "/api/ai/session" : "/api/ai/games/batch";
    postJSON(url, { game_ids: gameIds, refresh, deep })
      .then(async (data) => {
        if (id !== runId.current) return;
        setState({ loading: false, data, error: null, deep });
        for (let chunk = 1; session && chunk < (data.chunks || 1); chunk++) {
          setMore((m) => ({ ...m, loading: chunk }));
          try {
            const part = await postJSON(url, { game_ids: gameIds, refresh, deep, chunk });
            if (id !== runId.current) return;
            setMore((m) => ({
              ...m,
              games: [...m.games, ...(part.result?.games || [])],
              meta: [...m.meta, ...(part.games_meta || [])],
            }));
          } catch (err) {
            if (id !== runId.current) return;
            setMore((m) => ({ ...m, loading: null, error: { chunk, message: err.message } }));
            return;
          }
        }
        if (id === runId.current) setMore((m) => ({ ...m, loading: null }));
      })
      .catch((err) => id === runId.current && setState((s) => ({ ...s, loading: false, error: err.message })));
  };
  // Retry a block that failed (e.g. Gemini busy), then carry on with the rest.
  const resumeFrom = async (chunk) => {
    const id = runId.current;
    const data = state.data;
    const url = "/api/ai/session";
    setMore((m) => ({ ...m, error: null }));
    for (let c = chunk; c < (data?.chunks || 1); c++) {
      setMore((m) => ({ ...m, loading: c }));
      try {
        const part = await postJSON(url, { game_ids: gameIds, deep: state.deep, chunk: c });
        if (id !== runId.current) return;
        setMore((m) => ({
          ...m,
          games: [...m.games, ...(part.result?.games || [])],
          meta: [...m.meta, ...(part.games_meta || [])],
        }));
      } catch (err) {
        if (id === runId.current) setMore((m) => ({ ...m, loading: null, error: { chunk: c, message: err.message } }));
        return;
      }
    }
    if (id === runId.current) setMore((m) => ({ ...m, loading: null }));
  };

  useEffect(() => {
    run(false, deep);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameIds.join(","), deep]);

  const data = state.data;
  const overall = data?.result?.overall;
  const games = useMemo(() => [...(data?.result?.games || []), ...more.games], [data, more.games]);
  const allMeta = useMemo(() => [...(data?.games_meta || []), ...more.meta], [data, more.meta]);
  const metaById = Object.fromEntries(allMeta.map((m) => [m.game_id, m]));
  const current = games[page];
  const n = games.length;

  // Session games whose block hasn't come back yet: shown greyed out in the pager until it does.
  const pending = useMemo(() => {
    if (!session || !data?.chunks || data.chunks < 2) return [];
    const have = new Set(games.map((g) => g.game_id));
    const order = (session.games || []).map((g, i) => ({ ...g, position: i + 1 }));
    return order.filter((g) => g.analyzed && !have.has(g.game_id)).map((g, i) => ({
      ...g,
      block: Math.floor((games.length + i) / 10),
    }));
  }, [session, data, games]);

  // The current game's review in the single-game response shape, so the replay can show it.
  const currentReview = useMemo(() => {
    if (!current || current.missing) return null;
    const { game_id, ...result } = current; // eslint-disable-line no-unused-vars
    return {
      result,
      model: data.model,
      deep: data.deep,
      deep_fallback: data.deep_fallback,
      deep_fallback_reason: data.deep_fallback_reason,
      created_at: data.created_at,
      cached: true,
      batch_size: games.length,
    };
  }, [current, data, games.length]);
  const open = (ply = null, line = null) =>
    setOpenGame({ gameId: current.game_id, ply, review: currentReview, line });

  // Keyboard: Escape closes, arrows page (unless the game replay is open on top).
  useEffect(() => {
    const onKey = (e) => {
      if (openGame) return;
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft") setPage((p) => Math.max(0, p - 1));
      if (e.key === "ArrowRight") setPage((p) => Math.min(Math.max(n - 1, 0), p + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openGame, n, onClose]);

  return (
    <>
      <div
        className="fixed inset-0 z-40 bg-black/75 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4"
        onClick={onClose}
      >
        <div
          className="bg-slate-900 border border-violet-500/30 rounded-2xl max-w-4xl w-full max-h-[92dvh] overflow-y-auto p-4 sm:p-6 shadow-2xl space-y-5"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="flex items-start justify-between gap-3">
            <h2 className="flex items-center gap-2 text-lg font-semibold text-violet-100">
              <Sparkles className="w-5 h-5 text-violet-400" />
              {session ? (
                <span>
                  Gemini review of a {gameIds.length}-game session
                  <span className="block text-xs font-normal text-slate-400">{sessionWhen(session)}</span>
                </span>
              ) : (
                `Gemini review of ${gameIds.length} games`
              )}
            </h2>
            <span className="flex items-center gap-1.5 shrink-0">
              <PgnExportButton
                gameIds={gameIds}
                title={session ? `${gameIds.length}-game session, ${sessionWhen(session)}` : `${gameIds.length} games`}
              />
              <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </span>
          </div>

          {state.error && <ErrorNote message={state.error} />}
          {state.loading && (!data || state.deep) && (
            <Thinking
              label={
                state.deep
                  ? deepThinking(deepModel)
                  : session
                  ? `Gemini is reviewing your ${gameIds.length}-game session. This usually takes a minute or two…`
                  : `Gemini is reviewing ${gameIds.length} games together. This usually takes up to a minute…`
              }
            />
          )}

          {data && (
            <div className={`space-y-5 ${state.loading ? "opacity-60" : ""}`}>
              <DeepBadge meta={data} deepModel={deepModel} />

              {session && data.session && data.session.analysed < data.session.games && (
                <p className="text-xs text-slate-400">
                  {data.session.games - data.session.analysed} of the session's {data.session.games} games haven't
                  been analysed by Stockfish yet, so they're only in the session review, not reviewed one by one.
                </p>
              )}
              {session && more.loading != null && (
                <p className="flex items-center gap-2 text-xs text-violet-200">
                  <Sparkles className="w-3.5 h-3.5 animate-pulse" />
                  Reviewing the next {Math.min(10, (data.session?.analysed || 0) - games.length)} games (block{" "}
                  {more.loading + 1} of {data.chunks}, {games.length} of {data.session?.analysed} done)… the reviews so far are
                  below.
                </p>
              )}
              {session && more.error && (
                <p className="flex flex-wrap items-center gap-2 text-xs text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-md px-2 py-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                  Couldn't review block {more.error.chunk + 1} of {data.chunks} ({games.length} of{" "}
                  {data.session?.analysed} games done): {more.error.message}
                  <button
                    onClick={() => resumeFrom(more.error.chunk)}
                    className="underline text-amber-200 hover:text-white cursor-pointer"
                  >
                    Try again
                  </button>
                </p>
              )}

              {data.skipped?.length > 0 && !session && (
                <p className="flex items-start gap-2 text-xs text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-md px-2 py-1.5">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                  Skipped {data.skipped.length} game{data.skipped.length === 1 ? "" : "s"}:{" "}
                  {data.skipped.map((s) => `${s.game_id} (${s.reason})`).join(", ")}
                </p>
              )}

              {overall && (
                <section className="space-y-3">
                  <h3 className="flex items-center gap-2 text-xs uppercase tracking-wider text-slate-400">
                    <Layers className="w-3.5 h-3.5" /> {session ? "Across the session" : "Across these games"}
                  </h3>
                  <p className="text-sm text-slate-100 leading-relaxed">{overall.summary}</p>
                  {overall.arc?.length > 0 && (
                    <PointList icon={TrendingDown} tone="sky" title="How the session went" items={overall.arc} />
                  )}
                  {overall.stop_advice && (
                    <p className="flex items-start gap-2 text-sm text-amber-100 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
                      <Coffee className="w-4 h-4 shrink-0 mt-0.5 text-amber-300" />
                      <span>
                        <span className="font-semibold text-amber-300">When to stop: </span>
                        {overall.stop_advice}
                      </span>
                    </p>
                  )}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                    <PointList icon={Layers} tone="sky" title="Recurring patterns" items={overall.patterns} />
                    <PointList icon={Target} tone="amber" title="What to work on" items={overall.recommendations} />
                  </div>
                </section>
              )}

              {n > 0 && (
                <section className="space-y-3 border-t border-slate-800 pt-4">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                      disabled={page === 0}
                      className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
                    >
                      <ChevronLeft className="w-3.5 h-3.5" /> Previous
                    </button>
                    <div className="flex flex-wrap justify-center gap-1">
                      {games.map((g, i) => {
                        const m = metaById[g.game_id];
                        return (
                          <button
                            key={g.game_id}
                            onClick={() => setPage(i)}
                            title={m ? `${shortDate(m.played_at)} · ${m.result} · ${m.opening_name || ""}` : g.game_id}
                            className={`w-7 h-7 text-xs rounded-md border cursor-pointer ${
                              i === page
                                ? "bg-violet-600/40 border-violet-400 text-white"
                                : `${RESULT_STYLES[m?.result] || RESULT_STYLES.draw} hover:brightness-125`
                            }`}
                          >
                            {m?.position ?? i + 1}
                          </button>
                        );
                      })}
                      {pending.map((g) => {
                        const active = more.loading != null && !more.error;
                        const busy = active && g.block === more.loading;
                        return (
                          <span
                            key={g.game_id}
                            title={
                              more.error
                                ? "Not reviewed yet: Try again above"
                                : busy
                                ? "Gemini is reviewing this game…"
                                : `Waiting for block ${g.block + 1} of ${data.chunks}`
                            }
                            className={`w-7 h-7 text-xs rounded-md border border-slate-700/70 bg-slate-800/40 text-slate-500 flex items-center justify-center cursor-default ${
                              busy ? "animate-pulse" : "opacity-60"
                            }`}
                          >
                            {g.position}
                          </span>
                        );
                      })}
                    </div>
                    <button
                      onClick={() => setPage((p) => Math.min(n - 1, p + 1))}
                      disabled={page >= n - 1}
                      className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 disabled:opacity-40 cursor-pointer"
                    >
                      Next <ChevronRight className="w-3.5 h-3.5" />
                    </button>
                  </div>

                  {current && (
                    <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-4 space-y-4 text-sm">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <GameHeader meta={metaById[current.game_id]} index={page} />
                        <button
                          onClick={() => open()}
                          className="text-xs text-sky-300 hover:text-sky-100 cursor-pointer"
                        >
                          Open replay →
                        </button>
                      </div>
                      {current.missing ? (
                        <p className="text-xs text-slate-400">
                          Gemini didn't return a review for this game. Try Regenerate, or open the game and review
                          it on its own.
                        </p>
                      ) : (
                        <ReviewBody
                          r={current}
                          onJumpToPly={(ply) => open(ply)}
                          onShowLine={(ply, line) => open(ply, line)}
                        />
                      )}
                    </div>
                  )}
                </section>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-slate-800 text-[11px] text-slate-500">
                <span>
                  Generated by {data.model}
                  {data.cached ? ` · saved ${timeAgo(data.created_at)}` : data.seconds ? ` in ${data.seconds}s` : ""} ·
                  AI commentary can be wrong; the Stockfish numbers are the source of truth.
                </span>
                <span className="flex items-center gap-3">
                  {deepModel && !data.deep && (
                    <button
                      onClick={() => run(false, true)}
                      disabled={state.loading}
                      title={`Ask ${modelName(deepModel)}: more thorough, but can take a few minutes`}
                      className="flex items-center gap-1 text-violet-300 hover:text-violet-100 disabled:opacity-50 cursor-pointer"
                    >
                      <Brain className="w-3 h-3" /> {DEEP_LABEL} ({modelName(deepModel)})
                    </button>
                  )}
                  <button
                    onClick={() => run(true, Boolean(data.deep))}
                    disabled={state.loading}
                    className="text-slate-400 hover:text-slate-200 disabled:opacity-50 cursor-pointer"
                  >
                    Regenerate
                  </button>
                </span>
              </div>

              {chatOpen ? (
                <AIChat
                  gameIds={games.filter((g) => !g.missing).map((g) => g.game_id)}
                  initialGames={allMeta.filter((m) => games.some((g) => g.game_id === m.game_id && !g.missing))}
                  seed={{ kind: session ? "session review" : "multi-game review", ...data.result }}
                  onOpenGame={(gid) => {
                    const i = games.findIndex((g) => g.game_id === gid);
                    if (i >= 0) setPage(i);
                    setOpenGame({ gameId: gid, ply: null, review: null });
                  }}
                />
              ) : (
                <button
                  onClick={() => setChatOpen(true)}
                  className="w-full flex items-center justify-center gap-2 py-2.5 rounded-xl border border-dashed border-violet-500/40 text-sm text-violet-200 hover:bg-violet-500/10 cursor-pointer"
                >
                  <MessageSquare className="w-4 h-4" /> Chat with Gemini about these games
                </button>
              )}
            </div>
          )}
        </div>
      </div>

      {openGame && (
        <GameModal
          gameId={openGame.gameId}
          initialPly={openGame.ply}
          initialLine={openGame.line}
          aiReview={openGame.review}
          onClose={() => setOpenGame(null)}
        />
      )}
    </>
  );
}
