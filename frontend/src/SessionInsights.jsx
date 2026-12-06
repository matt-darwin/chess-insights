import React, { useEffect, useState } from "react";
import {
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Coffee, Layers, Timer, Repeat, TrendingDown, CheckCircle2 } from "lucide-react";
import useChartHeight from "./useChartHeight";

const TOOLTIP_STYLE = { backgroundColor: "#0f172a", borderColor: "#334155" };
const GOOD = "#10b981";
const BAD = "#f43f5e";
const ACC = "#38bdf8";

const RESULT_CHIP = {
  win: "bg-emerald-500/80 border-emerald-300/60",
  loss: "bg-rose-500/80 border-rose-300/60",
  draw: "bg-slate-400/70 border-slate-200/50",
};

const VIEWS = {
  position: { label: "Game number", key: "by_position", fatigue: "by_position" },
  elapsed: { label: "Time into session", key: "by_elapsed", fatigue: "by_elapsed" },
  since_break: { label: "Games since a break", key: "by_since_break" },
};

function fmtSigned(v, unit = "") {
  if (v === null || v === undefined) return "—";
  return `${v > 0 ? "+" : ""}${Number(v).toFixed(1)}${unit}`;
}

function fmtMinutes(m) {
  if (m === null || m === undefined) return "—";
  if (m < 60) return `${Math.round(m)} min`;
  const h = Math.floor(m / 60);
  const r = Math.round(m % 60);
  return r ? `${h} h ${r} min` : `${h} h`;
}

function Card({ title, subtitle, children, right }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 sm:p-5 min-w-0">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm sm:text-base font-semibold text-slate-200">{title}</h3>
          {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
        </div>
        {right}
      </div>
      {children}
    </div>
  );
}

function Stat({ icon, label, value, sub }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-3 sm:p-4 flex items-start justify-between gap-2 min-w-0">
      <div className="min-w-0">
        <p className="text-[11px] text-slate-400 uppercase tracking-wider">{label}</p>
        <p className="text-xl sm:text-2xl font-bold mt-1 text-slate-100">{value}</p>
        <p className="text-xs text-slate-500 mt-1">{sub}</p>
      </div>
      <div className="p-2 bg-slate-800 rounded-lg shrink-0">{icon}</div>
    </div>
  );
}

function BucketTooltip({ active, payload, minSample }) {
  if (!active || !payload?.length) return null;
  const b = payload[0].payload;
  return (
    <div style={TOOLTIP_STYLE} className="border rounded-lg px-3 py-2 text-xs space-y-0.5 shadow-xl">
      <p className="font-semibold text-slate-100">{b.label}</p>
      <p className="text-slate-400">
        {b.games} games{b.games < minSample ? " (too few to read much into)" : ""}
      </p>
      {b.games > 0 && (
        <>
          <p className="text-slate-300">
            Score vs rating expectation: <b>{fmtSigned(b.vs_expected, " pts")}</b>
          </p>
          <p className="text-slate-300">
            Won {b.win_pct}% · lost {b.loss_pct}%
          </p>
          {b.accuracy != null && <p className="text-slate-300">Accuracy {b.accuracy}</p>}
          {b.blunders_per_game != null && (
            <p className="text-slate-300">
              {b.blunders_per_game} blunders · {b.errors_per_game} mistakes+ per game
            </p>
          )}
          {b.avg_move_sec != null && <p className="text-slate-300">{b.avg_move_sec}s per move</p>}
        </>
      )}
    </div>
  );
}

/** Bars: score vs rating expectation (points). Line: accuracy. Thin samples are faded. */
function BucketChart({ rows, minSample, height, showAccuracy = true, xKey = "label", angled = false }) {
  const accs = rows.map((r) => r.accuracy).filter((v) => v != null);
  const accMin = accs.length ? Math.floor(Math.min(...accs) - 2) : 0;
  const accMax = accs.length ? Math.ceil(Math.max(...accs) + 2) : 100;
  return (
    <ResponsiveContainer width="100%" height={height}>
      <ComposedChart data={rows} margin={{ top: 8, right: 4, left: -16, bottom: angled ? 24 : 0 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
        <XAxis
          dataKey={xKey}
          tick={{ fill: "#94a3b8", fontSize: 10 }}
          interval={0}
          angle={angled ? -30 : 0}
          textAnchor={angled ? "end" : "middle"}
          height={angled ? 44 : 24}
        />
        <YAxis yAxisId="l" tick={{ fill: "#94a3b8", fontSize: 10 }} unit="" />
        {showAccuracy && (
          <YAxis
            yAxisId="r"
            orientation="right"
            domain={[accMin, accMax]}
            tick={{ fill: "#7dd3fc", fontSize: 10 }}
            width={32}
          />
        )}
        <ReferenceLine yAxisId="l" y={0} stroke="#475569" />
        <Tooltip content={<BucketTooltip minSample={minSample} />} cursor={{ fill: "#1e293b80" }} />
        <Bar yAxisId="l" dataKey="vs_expected" name="Score vs expected" radius={[3, 3, 0, 0]}>
          {rows.map((r, i) => (
            <Cell
              key={i}
              fill={(r.vs_expected ?? 0) >= 0 ? GOOD : BAD}
              fillOpacity={r.games >= minSample ? 0.85 : 0.3}
            />
          ))}
        </Bar>
        {showAccuracy && (
          <Line
            yAxisId="r"
            dataKey="accuracy"
            name="Accuracy"
            stroke={ACC}
            strokeWidth={2}
            dot={{ r: 2.5 }}
            connectNulls
          />
        )}
      </ComposedChart>
    </ResponsiveContainer>
  );
}

function FatigueCallout({ data, view }) {
  const f = data?.fatigue?.[VIEWS[view].fatigue];
  const rows = (data?.[VIEWS[view].key] || []).filter((b) => b.enough && b.vs_expected != null);
  if (!VIEWS[view].fatigue) {
    return (
      <p className="text-xs text-slate-400">
        Counts games played back to back: a mini break ({data.rules.mini_break_min}–{data.rules.session_gap_min} min)
        resets the count to 1.
      </p>
    );
  }
  if (f) {
    return (
      <p className="flex items-start gap-2 text-xs text-rose-200 bg-rose-500/10 border border-rose-500/30 rounded-lg p-2.5">
        <TrendingDown className="w-4 h-4 shrink-0 text-rose-400" />
        <span>
          Results drop from <b>{f.label.toLowerCase()}</b> ({f.games} games): {f.drop} points below the start of your
          sessions, against your opponents' ratings
          {f.accuracy != null && f.baseline_accuracy != null
            ? `, with accuracy ${f.accuracy} vs ${f.baseline_accuracy}`
            : ""}
          . That's the point to consider a break.
        </span>
      </p>
    );
  }
  if (rows.length < 3) {
    return <p className="text-xs text-slate-500">Not enough games yet to look for a fatigue point.</p>;
  }
  const vals = rows.map((r) => r.vs_expected);
  return (
    <p className="flex items-start gap-2 text-xs text-emerald-200 bg-emerald-500/10 border border-emerald-500/30 rounded-lg p-2.5">
      <CheckCircle2 className="w-4 h-4 shrink-0 text-emerald-400" />
      <span>
        No clear fatigue point: your results stay between {fmtSigned(Math.min(...vals))} and{" "}
        {fmtSigned(Math.max(...vals))} points of your rating expectation throughout (buckets with{" "}
        {data.rules.min_sample}+ games).
      </span>
    </p>
  );
}

function SessionStrip({ session, onOpenGame }) {
  const start = new Date(session.start);
  const end = new Date(session.end);
  const sameDay = start.toDateString() === end.toDateString();
  const t = (d) => d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <li className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-3 py-2">
      <div className="sm:w-52 shrink-0 text-xs">
        <p className="text-slate-200">
          {start.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" })} · {t(start)}–
          {sameDay ? t(end) : `${end.toLocaleDateString([], { day: "numeric", month: "short" })} ${t(end)}`}
        </p>
        <p className="text-slate-500">
          {fmtMinutes(session.minutes)} · {session.games.length} games ·{" "}
          <span className="text-emerald-400">{session.wins}W</span>{" "}
          <span className="text-rose-400">{session.losses}L</span>
          {session.draws ? <span className="text-slate-400"> {session.draws}D</span> : null}
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-1">
        {session.games.map((g) => (
          <React.Fragment key={g.game_id}>
            {g.mini_break && (
              <span
                className="flex items-center gap-0.5 text-[10px] text-amber-300/90 px-1"
                title={`Mini break of ${Math.round(g.gap_min)} minutes`}
              >
                <Coffee className="w-3 h-3" />
                {Math.round(g.gap_min)}m
              </span>
            )}
            <button
              onClick={() => onOpenGame?.(g.game_id)}
              title={`Game ${g.position}: ${g.result} · ${g.time_class}${g.opening_name ? ` · ${g.opening_name}` : ""}${
                g.accuracy != null ? ` · accuracy ${g.accuracy.toFixed(1)}` : ""
              }${g.blunders ? ` · ${g.blunders} blunder${g.blunders > 1 ? "s" : ""}` : ""}${
                g.counted ? "" : " (outside the current filters)"
              }`}
              className={`w-4 h-4 rounded-sm border cursor-pointer hover:scale-125 transition ${RESULT_CHIP[g.result]} ${
                g.counted ? "" : "opacity-30"
              }`}
            />
          </React.Fragment>
        ))}
      </div>
    </li>
  );
}

export default function SessionInsights({ queryString, onOpenGame }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const [view, setView] = useState("position");
  const [showAllSessions, setShowAllSessions] = useState(false);
  const chartH = useChartHeight();

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetch(`/api/sessions?${queryString || ""}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((json) => !cancelled && setData(json))
      .catch((err) => !cancelled && setError(`Couldn't load session analytics (${err.message}).`))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [queryString]);

  const s = data?.summary || {};
  const minSample = data?.rules?.min_sample ?? 20;
  const viewRows = (data?.[VIEWS[view].key] || []).map((b) => ({
    ...b,
    short: b.label.replace(/^Games? /, "#"),
  }));
  const sessionsShown = showAllSessions ? data?.recent_sessions || [] : (data?.recent_sessions || []).slice(0, 5);

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-lg font-semibold text-slate-100 flex items-center gap-2">
          <Layers className="w-5 h-5 text-violet-400" />
          Sessions &amp; Streaks
        </h2>
        <p className="text-xs text-slate-400">
          A session is a run of games with no more than {data?.rules?.session_gap_min ?? 30} minutes between one
          game ending and the next starting; a gap of {data?.rules?.mini_break_min ?? 10}–
          {data?.rules?.session_gap_min ?? 30} minutes is a mini break inside the session. Results are compared with
          what your and your opponents' ratings predict, so a tougher pairing doesn't look like tiredness. Daily games
          are excluded.
        </p>
      </div>

      {error && <p className="text-sm text-rose-300">{error}</p>}
      {loading && !data && <p className="text-sm text-slate-400 py-6 text-center">Loading sessions…</p>}

      {data && s.sessions === 0 && (
        <p className="text-sm text-slate-400">No sessions in this period.</p>
      )}

      {data && s.sessions > 0 && (
        <div className={`space-y-4 ${loading ? "opacity-60" : ""}`}>
          <div className="grid grid-cols-2 lg:grid-cols-4 short:grid-cols-4 gap-3 sm:gap-4">
            <Stat
              icon={<Layers className="w-5 h-5 text-violet-400" />}
              label="Sessions"
              value={s.sessions}
              sub={`${s.games} games`}
            />
            <Stat
              icon={<Repeat className="w-5 h-5 text-sky-400" />}
              label="Typical session"
              value={`${s.avg_games} games`}
              sub={`about ${fmtMinutes(s.avg_minutes)}`}
            />
            <Stat
              icon={<Timer className="w-5 h-5 text-amber-400" />}
              label="Longest session"
              value={`${s.longest_games} games`}
              sub={fmtMinutes(s.longest_minutes)}
            />
            <Stat
              icon={<Coffee className="w-5 h-5 text-amber-300" />}
              label="Mini breaks"
              value={s.mini_breaks}
              sub={`in ${s.sessions_with_breaks} of ${s.sessions} sessions`}
            />
          </div>

          <Card
            title="Performance through a session"
            subtitle="Bars: score vs rating expectation (points; above zero = better than your ratings predict). Line: accuracy. Faded bars have too few games to read much into."
            right={
              <div className="flex rounded-lg bg-slate-800/70 p-0.5 text-xs">
                {Object.entries(VIEWS).map(([k, v]) => (
                  <button
                    key={k}
                    onClick={() => setView(k)}
                    className={`px-2.5 py-1 rounded-md cursor-pointer ${
                      view === k ? "bg-slate-600 text-white" : "text-slate-400 hover:text-slate-200"
                    }`}
                  >
                    {v.label}
                  </button>
                ))}
              </div>
            }
          >
            <div className="space-y-3">
              <BucketChart
                rows={viewRows}
                minSample={minSample}
                height={chartH(260)}
                xKey={view === "position" ? "short" : "label"}
              />
              <FatigueCallout data={data} view={view} />
            </div>
          </Card>

          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-4 short:gap-3">
            <Card
              title="After wins and losses"
              subtitle="How the next game in the same session goes, by how the last one(s) went"
            >
              <BucketChart
                rows={data.by_previous}
                minSample={minSample}
                height={chartH(240)}
                angled
              />
            </Card>
            <Card title="Breaks and session length" subtitle="Playing straight on vs after a mini break, and short vs long sessions">
              <BucketChart
                rows={[...data.by_gap, ...data.by_length].map((b) => ({
                  ...b,
                  short: b.label
                    .replace("Straight on (under 10 min)", "Straight on")
                    .replace(/After a mini break.*/, "After mini break")
                    .replace("Sessions of 1–3 games", "1–3 game sessions")
                    .replace(/^4–7 games$/, "4–7 game sessions")
                    .replace(/^8\+ games$/, "8+ game sessions"),
                }))}
                xKey="short"
                minSample={minSample}
                height={chartH(240)}
                angled
              />
            </Card>
          </div>

          <Card
            title="Recent sessions"
            subtitle="Each square is a game (green win, red loss, grey draw); ☕ marks a mini break. Click a game to replay it."
          >
            <ul className="divide-y divide-slate-800/70">
              {sessionsShown.map((sess) => (
                <SessionStrip key={sess.start} session={sess} onOpenGame={onOpenGame} />
              ))}
            </ul>
            {(data.recent_sessions || []).length > 5 && (
              <button
                onClick={() => setShowAllSessions((v) => !v)}
                className="mt-2 text-xs text-slate-400 hover:text-slate-200 cursor-pointer"
              >
                {showAllSessions ? "Show fewer" : `Show ${data.recent_sessions.length - 5} more`}
              </button>
            )}
          </Card>
        </div>
      )}
    </section>
  );
}
