import React, { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  Cell,
} from "recharts";
import { Clock, Hourglass, AlarmClock, Timer } from "lucide-react";
import useChartHeight from "./useChartHeight";

const TOOLTIP_STYLE = { backgroundColor: "#0f172a", borderColor: "#334155" };
const ME = "#10b981";
const OPP = "#94a3b8";

const CLASS_COLORS = {
  brilliant: "#22d3ee",
  great: "#3b82f6",
  best: "#10b981",
  good: "#38bdf8",
  inaccuracy: "#facc15",
  miss: "#ec4899",
  mistake: "#fb923c",
  blunder: "#ef4444",
};

// Compact axis labels (chess annotation symbols); full names are shown in tooltips.
const CLASS_SYMBOLS = {
  brilliant: "!!",
  great: "!",
  best: "Best",
  good: "Good",
  inaccuracy: "?!",
  miss: "✕",
  mistake: "?",
  blunder: "??",
};

const CLASS_LABELS = {
  brilliant: "Brilliant",
  great: "Great",
  best: "Best",
  good: "Good",
  inaccuracy: "Inaccuracy",
  miss: "Miss",
  mistake: "Mistake",
  blunder: "Blunder",
};

// Buckets (clock left before the move) that fall inside the time-pressure threshold.
const BUCKET_UPPER = { "<10s": 10, "10–20s": 20, "20–30s": 30, "30–60s": 60, "1–2 min": 120, "2+ min": Infinity };

function fmtSec(v) {
  if (v === null || v === undefined) return "—";
  return `${Number(v).toFixed(1)}s`;
}

function Card({ title, subtitle, children }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 sm:p-5 min-w-0">
      <div className="mb-3">
        <h3 className="text-sm sm:text-base font-semibold text-slate-200">{title}</h3>
        {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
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

export default function TimeInsights({ queryString, onOpenGame }) {
  const [pressure, setPressure] = useState(20);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const chartH = useChartHeight();

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const qs = queryString ? `${queryString}&` : "";
        const res = await fetch(`/api/time-insights?${qs}pressure_seconds=${pressure}`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const json = await res.json();
        if (!cancelled) setData(json);
      } catch (err) {
        if (!cancelled) setError(`Couldn't load time analytics (${err.message}).`);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => {
      cancelled = true;
    };
  }, [queryString, pressure]);

  const s = data?.summary || {};
  const hasClock = s.pressure_move_pct !== null && s.pressure_move_pct !== undefined;
  const clockRows = (data?.by_clock_left || []).map((r) => ({
    ...r,
    under: BUCKET_UPPER[r.bucket] <= pressure,
  }));

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-100 flex items-center gap-2">
            <Clock className="w-5 h-5 text-amber-400" />
            Time Management
          </h2>
          <p className="text-xs text-slate-400">
            How long you take per move, and how often you go wrong when the clock runs low. Daily games are excluded.
          </p>
        </div>
        <label className="flex items-center gap-2 text-xs text-slate-400">
          Time pressure: under
          <select
            value={pressure}
            onChange={(e) => setPressure(Number(e.target.value))}
            className="bg-slate-800 border border-slate-700 text-sm rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
          >
            {[10, 20, 30, 60].map((v) => (
              <option key={v} value={v}>
                {v}s
              </option>
            ))}
          </select>
          left on the clock
        </label>
      </div>

      {error && (
        <div className="p-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-sm text-rose-200">{error}</div>
      )}

      <div className={`space-y-4 transition-opacity ${loading ? "opacity-50" : ""}`}>
        <div className="grid grid-cols-2 lg:grid-cols-4 short:grid-cols-4 gap-3 sm:gap-4">
          <Stat
            icon={<Timer className="w-5 h-5 text-emerald-400" />}
            label="Avg move time"
            value={fmtSec(s.avg_move_time)}
            sub={`Good moves ${fmtSec(s.avg_good_move_time)}`}
          />
          <Stat
            icon={<Hourglass className="w-5 h-5 text-rose-400" />}
            label="Avg time on blunders"
            value={fmtSec(s.avg_blunder_time)}
            sub="Thinking time before a blunder"
          />
          <Stat
            icon={<AlarmClock className="w-5 h-5 text-amber-400" />}
            label={`Moves with <${pressure}s on clock`}
            value={hasClock ? `${s.pressure_move_pct ?? 0}%` : "—"}
            sub={hasClock ? "Share of your moves played in time pressure" : "Run Reclassify moves to add clock data"}
          />
          <Stat
            icon={<AlarmClock className="w-5 h-5 text-pink-400" />}
            label={`Blunders with <${pressure}s on clock`}
            value={hasClock ? s.pressure_blunders ?? 0 : "—"}
            sub={
              hasClock
                ? `${s.pressure_blunder_share ?? 0}% of your blunders · ${s.pressure_blunder_rate ?? "—"}% of those moves vs ${
                    s.normal_blunder_rate ?? "—"
                  }% otherwise`
                : "No clock data yet"
            }
          />
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-4 short:gap-3">
          <Card title="Average Time per Move" subtitle="By move number, you vs your opponents">
            <ResponsiveContainer width="100%" height={chartH(240)}>
              <LineChart data={data?.by_move_number || []} margin={{ left: -10, right: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="move_num" stroke="#94a3b8" fontSize={11} />
                <YAxis stroke="#94a3b8" fontSize={11} unit="s" width={44} />
                <Tooltip contentStyle={TOOLTIP_STYLE} labelFormatter={(l) => `Move ${l}`} formatter={(v, n) => [fmtSec(v), n]} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line type="monotone" dataKey="my_avg" name="You" stroke={ME} strokeWidth={2} dot={false} />
                <Line type="monotone" dataKey="opp_avg" name="Opponents" stroke={OPP} strokeWidth={1.5} dot={false} strokeDasharray="4 3" />
              </LineChart>
            </ResponsiveContainer>
          </Card>

          <Card title="Thinking Time by Move Quality" subtitle="Average seconds spent on each kind of move (after the opening)">
            <ResponsiveContainer width="100%" height={chartH(240)}>
              <BarChart
                data={(data?.by_classification || []).map((r) => ({
                  ...r,
                  label: CLASS_SYMBOLS[r.classification],
                  name: CLASS_LABELS[r.classification],
                }))}
                margin={{ left: -10, right: 8 }}
              >
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} interval={0} />
                <YAxis stroke="#94a3b8" fontSize={11} unit="s" width={44} />
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  labelFormatter={(_l, payload) => payload?.[0]?.payload?.name || _l}
                  formatter={(v, n, p) => [
                    `${fmtSec(v)} (${(n === "You" ? p.payload.my_moves : p.payload.opp_moves).toLocaleString()} moves)`,
                    n,
                  ]}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="my_avg" name="You" fill={ME} radius={[4, 4, 0, 0]}>
                  {(data?.by_classification || []).map((r) => (
                    <Cell key={r.classification} fill={CLASS_COLORS[r.classification]} />
                  ))}
                </Bar>
                <Bar dataKey="opp_avg" name="Opponents" fill="#475569" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </Card>

          <Card
            title="Blunders vs Clock Left"
            subtitle={`Blunder rate by time left before the move · highlighted: under ${pressure}s`}
          >
            {hasClock ? (
              <ResponsiveContainer width="100%" height={chartH(240)}>
                <ComposedChart data={clockRows} margin={{ left: -10, right: 8 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={10} interval={0} />
                  <YAxis stroke="#94a3b8" fontSize={11} unit="%" width={44} />
                  <Tooltip
                    contentStyle={TOOLTIP_STYLE}
                    formatter={(v, n, p) =>
                      n === "Your blunder rate"
                        ? [`${v ?? "—"}% (${p.payload.my_blunders} of ${p.payload.my_moves.toLocaleString()} moves)`, n]
                        : [`${v ?? "—"}%`, n]
                    }
                  />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="my_blunder_rate" name="Your blunder rate" fill="#ef4444" radius={[4, 4, 0, 0]}>
                    {clockRows.map((r) => (
                      <Cell key={r.bucket} fill={r.under ? "#ef4444" : "#7f1d1d"} />
                    ))}
                  </Bar>
                  <Line type="monotone" dataKey="opp_blunder_rate" name="Opponents" stroke={OPP} strokeWidth={2} />
                  <Line type="monotone" dataKey="my_error_rate" name="Your mistakes+misses+blunders" stroke="#fb923c" strokeWidth={1.5} strokeDasharray="4 3" />
                </ComposedChart>
              </ResponsiveContainer>
            ) : (
              <p className="text-sm text-slate-500 py-10 text-center">
                No clock data yet. Run <span className="text-slate-300">Reclassify moves</span> on the Data page to add it.
              </p>
            )}
          </Card>

          <Card title="Blunders vs Thinking Time" subtitle="How often a move is a blunder, by how long you thought">
            <ResponsiveContainer width="100%" height={chartH(240)}>
              <ComposedChart data={data?.by_think_time || []} margin={{ left: -10, right: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={10} interval={0} />
                <YAxis stroke="#94a3b8" fontSize={11} unit="%" width={44} />
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  formatter={(v, n, p) =>
                    n === "Blunder rate"
                      ? [`${v ?? "—"}% (${(p.payload.blunders ?? 0).toLocaleString()} of ${p.payload.moves.toLocaleString()} moves)`, n]
                      : [`${v ?? "—"}%`, n]
                  }
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar dataKey="blunder_rate" name="Blunder rate" fill="#ef4444" radius={[4, 4, 0, 0]} />
                <Line type="monotone" dataKey="error_rate" name="Mistakes+misses+blunders" stroke="#fb923c" strokeWidth={2} />
              </ComposedChart>
            </ResponsiveContainer>
          </Card>
        </div>

        <BlundersByTime
          queryString={queryString}
          pressure={pressure}
          hasClock={hasClock}
          onOpenGame={onOpenGame}
        />
      </div>
    </section>
  );
}

const BLUNDER_SORTS = [
  { id: "recent", label: "Most recent" },
  { id: "think", label: "Longest think" },
  { id: "drop", label: "Biggest swing" },
];
const PAGE_SIZE = 20;

// All of your blunders, split by how long you thought, with an optional time-pressure filter.
function BlundersByTime({ queryString, pressure, hasClock, onOpenGame }) {
  const [bucket, setBucket] = useState("all");
  const [pressureOnly, setPressureOnly] = useState(false);
  const [sort, setSort] = useState("recent");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);

  // New filters or options start from the first page.
  useEffect(() => setOffset(0), [queryString, bucket, pressureOnly, sort, pressure]);

  useEffect(() => {
    let cancelled = false;
    const qs = new URLSearchParams(queryString || "");
    qs.set("think_bucket", bucket);
    qs.set("pressure_only", String(pressureOnly));
    qs.set("pressure_seconds", String(pressure));
    qs.set("sort", sort);
    qs.set("limit", String(PAGE_SIZE));
    qs.set("offset", String(offset));
    setLoading(true);
    fetch(`/api/time-insights/blunders?${qs.toString()}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((json) => !cancelled && setResult(json))
      .catch(() => !cancelled && setResult(null))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [queryString, bucket, pressureOnly, sort, pressure, offset]);

  const total = result?.total ?? 0;
  const rows = result?.blunders || [];
  const chip = (active) =>
    `px-2.5 py-1 rounded-lg border text-xs whitespace-nowrap transition cursor-pointer ${
      active
        ? "bg-rose-500/20 border-rose-500/50 text-rose-200"
        : "bg-slate-800 border-slate-700 text-slate-300 hover:text-white"
    }`;

  return (
    <Card
      title="Your Blunders by Thinking Time"
      subtitle="Every blunder, grouped by how long you thought before playing it · click a row to replay the game"
    >
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <button type="button" className={chip(bucket === "all")} onClick={() => setBucket("all")}>
          All {result ? `(${(result.total_all ?? 0).toLocaleString()})` : ""}
        </button>
        {(result?.buckets || []).map((b) => (
          <button key={b.key} type="button" className={chip(bucket === b.key)} onClick={() => setBucket(b.key)}>
            {b.label} ({b.count.toLocaleString()})
          </button>
        ))}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 mb-3 text-xs text-slate-400">
        <label className={`flex items-center gap-2 ${hasClock ? "cursor-pointer" : "opacity-50"}`}>
          <input
            type="checkbox"
            className="accent-amber-500"
            checked={pressureOnly}
            disabled={!hasClock}
            onChange={(e) => setPressureOnly(e.target.checked)}
          />
          Only with under {pressure}s left on the clock
        </label>
        <label className="flex items-center gap-2">
          Sort
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1 text-slate-200 focus:outline-none"
          >
            {BLUNDER_SORTS.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className={`transition-opacity ${loading ? "opacity-50" : ""}`}>
        {rows.length === 0 ? (
          <p className="text-sm text-slate-500 py-6 text-center">No blunders match this selection.</p>
        ) : (
          <div className="overflow-x-auto -mx-1">
            <table className="w-full text-left text-xs">
              <thead className="text-[11px] uppercase text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2 px-2">Date</th>
                  <th className="py-2 px-2">Move</th>
                  <th className="py-2 px-2 text-right">Thought</th>
                  <th className="py-2 px-2 text-right">Clock left</th>
                  <th className="py-2 px-2 text-right">Win % lost</th>
                  <th className="py-2 px-2">Time control</th>
                  <th className="py-2 px-2">Result</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {rows.map((b) => {
                  const pressured = b.clock_left !== null && b.clock_left < pressure;
                  return (
                    <tr
                      key={`${b.game_id}-${b.ply}`}
                      onClick={() => onOpenGame?.(b.game_id)}
                      className="hover:bg-slate-800/70 cursor-pointer"
                    >
                      <td className="py-2 px-2 whitespace-nowrap text-slate-400">
                        {new Date(b.played_at).toLocaleDateString()}
                      </td>
                      <td className="py-2 px-2 whitespace-nowrap font-mono text-rose-300">
                        {b.move_num}
                        {b.ply % 2 === 0 ? "..." : "."} {b.move_san} ??
                      </td>
                      <td className="py-2 px-2 text-right font-mono text-slate-200">{fmtSec(b.time_spent)}</td>
                      <td
                        className={`py-2 px-2 text-right font-mono ${pressured ? "text-amber-300 font-semibold" : "text-slate-400"}`}
                        title={pressured ? `Under ${pressure}s left on the clock` : undefined}
                      >
                        {fmtSec(b.clock_left)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono text-slate-300">{b.win_pct_drop ?? "—"}%</td>
                      <td className="py-2 px-2 whitespace-nowrap text-slate-400">
                        {b.time_class} · {b.time_control}
                      </td>
                      <td
                        className={`py-2 px-2 capitalize ${
                          b.result === "win" ? "text-emerald-400" : b.result === "loss" ? "text-rose-400" : "text-slate-400"
                        }`}
                      >
                        {b.result}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {total > PAGE_SIZE && (
          <div className="flex items-center justify-between mt-3 text-xs text-slate-400">
            <span>
              {(offset + 1).toLocaleString()}–{Math.min(offset + PAGE_SIZE, total).toLocaleString()} of{" "}
              {total.toLocaleString()}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                className="px-3 py-1 rounded-lg border border-slate-700 bg-slate-800 disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={offset + PAGE_SIZE >= total}
                onClick={() => setOffset(offset + PAGE_SIZE)}
                className="px-3 py-1 rounded-lg border border-slate-700 bg-slate-800 disabled:opacity-40 cursor-pointer disabled:cursor-not-allowed"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}
