import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  CircleDashed,
  Download,
  KeyRound,
  Loader2,
  Sparkles,
  XCircle,
  Ban,
  Cpu,
} from "lucide-react";

const TOKEN_KEY = "chessInsightsAdminToken";

const MODE_DESCRIPTIONS = {
  latest:
    "Fetch this month's and last month's games and analyze any new ones with Stockfish. The quick option for routine updates.",
  full:
    "Re-fetch every monthly archive and analyze anything not yet analyzed. Use for a first import or to fill gaps.",
  sync_only:
    "Fetch this month's and last month's games without Stockfish. Ratings, openings and Chess.com accuracy appear straight away; engine stats follow on the next analyzing sync.",
};

const TASK_LABELS = { sync: "Sync", reclassify: "Reclassify moves", reanalyze: "Full re-analysis" };
const MODE_LABELS = {
  latest: "Last two months",
  full: "Full history",
  sync_only: "Sync only (last two months)",
  sync_only_full: "Sync only (all archives)",
};

function formatDate(value) {
  if (!value) return "—";
  return new Date(value).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDuration(start, end) {
  if (!start) return "—";
  const ms = (end ? new Date(end) : new Date()) - new Date(start);
  const secs = Math.max(0, Math.round(ms / 1000));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins}m ${secs % 60}s`;
  return `${Math.floor(mins / 60)}h ${mins % 60}m`;
}

function StatusBadge({ status }) {
  const styles = {
    queued: "bg-slate-700/40 text-slate-300 border-slate-600",
    running: "bg-sky-500/15 text-sky-300 border-sky-500/40",
    succeeded: "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
    failed: "bg-rose-500/15 text-rose-300 border-rose-500/40",
    cancelled: "bg-slate-700/40 text-slate-400 border-slate-600",
  };
  const icons = {
    queued: <CircleDashed className="w-3 h-3" />,
    running: <Loader2 className="w-3 h-3 animate-spin" />,
    succeeded: <CheckCircle2 className="w-3 h-3" />,
    failed: <XCircle className="w-3 h-3" />,
    cancelled: <Ban className="w-3 h-3" />,
  };
  return (
    <span
      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-medium capitalize ${
        styles[status] || styles.queued
      }`}
    >
      {icons[status]}
      {status}
    </span>
  );
}

function Card({ title, icon, children }) {
  return (
    <section className="bg-slate-900 border border-slate-800 rounded-xl p-5 space-y-4">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
        {icon}
        {title}
      </h2>
      {children}
    </section>
  );
}

export default function DataPage() {
  const [status, setStatus] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [syncMode, setSyncMode] = useState(null);
  const [token, setToken] = useState(() => localStorage.getItem(TOKEN_KEY) || "");
  const [, setTick] = useState(0);

  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/admin/status");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      setStatus(json);
      setLoadError(null);
      setSyncMode((prev) => prev || json.sync_modes.find((m) => m.default)?.id || "latest");
    } catch (err) {
      setLoadError(`Could not load run status (${err.message}).`);
    }
  }, []);

  const active = status?.active_run;

  // Poll quickly while something is queued/running, slowly otherwise.
  useEffect(() => {
    load();
    const id = setInterval(load, active ? 3000 : 15000);
    return () => clearInterval(id);
  }, [load, active?.run_id, active?.status]);

  // Re-render every second so elapsed times tick while a run is active.
  useEffect(() => {
    if (!active) return undefined;
    const id = setInterval(() => setTick((t) => t + 1), 1000);
    return () => clearInterval(id);
  }, [active?.run_id]);

  const saveToken = (value) => {
    setToken(value);
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  };

  const post = async (url, body) => {
    setSubmitting(true);
    setActionError(null);
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { "X-Admin-Token": token } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      if (!res.ok) {
        const detail = (await res.json().catch(() => ({}))).detail;
        if (res.status === 401) throw new Error("The admin token is missing or incorrect.");
        throw new Error(detail || `HTTP ${res.status}`);
      }
      await load();
    } catch (err) {
      setActionError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const startRun = (task, mode) => post("/api/admin/runs", { task, mode });
  const cancelRun = (runId) => post(`/api/admin/runs/${runId}/cancel`);

  // Under IAP the server knows who you are; in token mode it checks the token when you start a run.
  const canAdmin = status ? (status.auth_mode === "iap" ? Boolean(status.can_admin) : true) : false;
  const busy = Boolean(active) || submitting || !canAdmin;
  const waitingForWorker =
    active?.status === "queued" &&
    status?.runner === "queue" &&
    Date.now() - new Date(active.requested_at) > 20000;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 p-3 sm:p-6 short:p-2 font-sans">
      <div className="max-w-4xl mx-auto space-y-6">
        <header className="flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <img src="/logo.svg" alt="" className="w-10 h-10 shrink-0" />
            <div>
            <h1 className="text-2xl font-bold tracking-tight text-emerald-400">Data</h1>
            <p className="text-xs text-slate-400">
              Import games from Chess.com and maintain move classifications
              {status?.user_email && (
                <span className="text-slate-500"> · Signed in as {status.user_email}</span>
              )}
            </p>
            </div>
          </div>
          <a
            href="#/"
            className="flex items-center gap-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-xs font-medium px-3 py-2 rounded-lg transition"
          >
            <ArrowLeft className="w-3.5 h-3.5" />
            Dashboard
          </a>
        </header>

        {loadError && (
          <div className="p-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-sm text-rose-200">
            {loadError}
          </div>
        )}

        {status?.auth_required && (
          <Card title="Admin token" icon={<KeyRound className="w-4 h-4 text-amber-400" />}>
            <p className="text-xs text-slate-400">
              This deployment requires a token to start runs. It is saved in this browser only.
              Get it with <code className="text-slate-300">terraform output -raw admin_token</code>.
            </p>
            <input
              type="password"
              value={token}
              onChange={(e) => saveToken(e.target.value.trim())}
              placeholder="Paste admin token"
              className="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-emerald-500"
            />
          </Card>
        )}

        {active && (
          <div className="p-4 rounded-xl border border-sky-500/30 bg-sky-500/5 space-y-2">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-center gap-2 text-sm">
                <StatusBadge status={active.status} />
                <span className="font-medium text-slate-200">
                  {TASK_LABELS[active.task] || active.task}
                  {active.mode ? ` · ${MODE_LABELS[active.mode] || active.mode}` : ""}
                </span>
              </div>
              <div className="flex items-center gap-3">
                <span className="text-xs font-mono text-slate-400">
                  {formatDuration(active.started_at || active.requested_at)}
                </span>
                {active.status === "queued" && (
                  <button
                    onClick={() => cancelRun(active.run_id)}
                    disabled={submitting}
                    className="text-xs text-slate-400 hover:text-rose-300 underline cursor-pointer"
                  >
                    Cancel
                  </button>
                )}
              </div>
            </div>
            <p className="text-sm text-slate-300">{active.message}</p>
            {waitingForWorker && (
              <p className="text-xs text-amber-300">
                No worker has picked this up yet. Make sure the jobs service is running:{" "}
                <code>docker compose up -d jobs</code>
              </p>
            )}
          </div>
        )}

        {status && !canAdmin && status.auth_mode === "iap" && (
          <div className="p-3 rounded-lg border border-amber-500/40 bg-amber-500/10 text-sm text-amber-200">
            You can view run history, but only admins can start or cancel runs.
          </div>
        )}

        {actionError && (
          <div className="p-3 rounded-lg border border-rose-500/40 bg-rose-500/10 text-sm text-rose-200">
            {actionError}
          </div>
        )}

        <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-6">
          <Card title="Sync games" icon={<Download className="w-4 h-4 text-emerald-400" />}>
            <div className="space-y-2" role="radiogroup" aria-label="Sync mode">
              {(status?.sync_modes || []).map((m) => (
                <label
                  key={m.id}
                  className={`block p-3 rounded-lg border cursor-pointer transition ${
                    syncMode === m.id
                      ? "border-emerald-500/60 bg-emerald-500/5"
                      : "border-slate-800 hover:border-slate-700"
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="radio"
                      name="sync-mode"
                      value={m.id}
                      checked={syncMode === m.id}
                      onChange={() => setSyncMode(m.id)}
                      className="accent-emerald-500"
                    />
                    <span className="text-sm font-medium text-slate-200">{m.label}</span>
                    {m.default && (
                      <span className="text-[10px] uppercase tracking-wide text-slate-500">default</span>
                    )}
                  </div>
                  <p className="text-xs text-slate-400 mt-1 ml-5">{MODE_DESCRIPTIONS[m.id]}</p>
                </label>
              ))}
            </div>
            <button
              onClick={() => startRun("sync", syncMode)}
              disabled={busy || !status}
              className="w-full flex items-center justify-center gap-2 bg-emerald-600 hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-white text-sm font-medium px-4 py-2 rounded-lg transition cursor-pointer"
            >
              <Download className="w-4 h-4" />
              Start sync
            </button>
          </Card>

          <Card title="Reclassify moves" icon={<Sparkles className="w-4 h-4 text-cyan-400" />}>
            <p className="text-xs text-slate-400">
              Re-applies the current rules for <span className="text-cyan-300">!! brilliant</span>,{" "}
              <span className="text-blue-300">! great</span> and <span className="text-pink-300">✕ miss</span> moves
              to every analyzed game using the stored Stockfish evaluations. No engine re-run is needed, and it takes
              about 2 minutes. It also fills in clock times used by the time-pressure charts. Other classifications are
              left as they are.
            </p>
            <p className="text-[11px] text-slate-500">
              Great moves need the engine's second-best line. Games analyzed before it was stored keep their current
              great marks until a full re-analysis.
            </p>
            <button
              onClick={() => startRun("reclassify")}
              disabled={busy || !status}
              className="w-full flex items-center justify-center gap-2 bg-cyan-700 hover:bg-cyan-600 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-white text-sm font-medium px-4 py-2 rounded-lg transition cursor-pointer"
            >
              <Sparkles className="w-4 h-4" />
              Reclassify
            </button>
          </Card>

          <Card title="Full re-analysis" icon={<Cpu className="w-4 h-4 text-amber-400" />}>
            <p className="text-xs text-slate-400">
              Re-runs Stockfish on every game, recomputing all evaluations, accuracies and classifications with the
              current rules, and stores the second-best line so great moves can be detected everywhere.
            </p>
            <p className="text-[11px] text-amber-300/80">
              Slow: about 1¾ hours on Google Cloud for ~22k games (around 3.8 games per second). Classifications from older analyses (which used different
              thresholds) will change, so historical stats shift slightly.
            </p>
            <button
              onClick={() => {
                if (window.confirm("Re-run Stockfish on every game? This takes about 1¾ hours for ~22k games and recomputes all classifications.")) {
                  startRun("reanalyze");
                }
              }}
              disabled={busy || !status}
              className="w-full flex items-center justify-center gap-2 bg-amber-700 hover:bg-amber-600 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-white text-sm font-medium px-4 py-2 rounded-lg transition cursor-pointer"
            >
              <Cpu className="w-4 h-4" />
              Re-analyze all games
            </button>
          </Card>
        </div>
        {active && (
          <p className="text-xs text-slate-500 -mt-3">
            New runs are disabled until the current one finishes.
          </p>
        )}

        <Card title="Recent runs">
          {!status?.runs?.length ? (
            <p className="text-sm text-slate-500">No runs yet.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-[11px] uppercase text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 px-2">Task</th>
                    <th className="py-2 px-2">Status</th>
                    <th className="py-2 px-2">Started</th>
                    <th className="py-2 px-2 text-right">Duration</th>
                    <th className="py-2 px-2">Result</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {status.runs.map((r) => (
                    <tr key={r.run_id} className="align-top">
                      <td className="py-2.5 px-2 whitespace-nowrap text-slate-200">
                        {TASK_LABELS[r.task] || r.task}
                        {r.mode && (
                          <div className="text-[11px] text-slate-500">{MODE_LABELS[r.mode] || r.mode}</div>
                        )}
                        {r.requested_by ? (
                          <div className="text-[10px] text-slate-600">{r.requested_by}</div>
                        ) : (
                          r.source !== "ui" && (
                            <div className="text-[10px] uppercase text-slate-600">{r.source}</div>
                          )
                        )}
                      </td>
                      <td className="py-2.5 px-2">
                        <StatusBadge status={r.status} />
                      </td>
                      <td className="py-2.5 px-2 whitespace-nowrap text-slate-400">
                        {formatDate(r.started_at || r.requested_at)}
                      </td>
                      <td className="py-2.5 px-2 text-right font-mono text-slate-400 whitespace-nowrap">
                        {r.status === "queued" || r.status === "cancelled"
                          ? "—"
                          : formatDuration(r.started_at, r.finished_at)}
                      </td>
                      <td className="py-2.5 px-2 text-slate-300">{r.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
