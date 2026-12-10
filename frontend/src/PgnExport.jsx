import React, { useEffect, useMemo, useState } from "react";
import { X, Copy, Check, Download, FileText, AlertTriangle } from "lucide-react";
import { postJSON } from "./AICoach";

// Opens the PGN export window. Small enough to sit next to any "Review with Gemini" button.
export function PgnExportButton({ gameIds, title, small = false, className = "" }) {
  const [open, setOpen] = useState(false);
  if (!gameIds?.length) return null;
  return (
    <>
      <button
        onClick={(e) => {
          e.stopPropagation();
          setOpen(true);
        }}
        title="Annotated PGN of these games, to paste into a Lichess study"
        className={`flex items-center gap-1 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 hover:text-white cursor-pointer ${
          small ? "text-[11px] px-2 py-1" : "text-xs px-2.5 py-1.5"
        } ${className}`}
      >
        <FileText className={small ? "w-3 h-3" : "w-3.5 h-3.5"} /> Export PGN
      </button>
      {open && <PgnExport gameIds={gameIds} title={title} onClose={() => setOpen(false)} />}
    </>
  );
}

function CopyBlock({ text, label, filename }) {
  const [copied, setCopied] = useState(false);
  const copy = () =>
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  const download = () => {
    const url = URL.createObjectURL(new Blob([text + "\n"], { type: "application/x-chess-pgn" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: filename });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-xs text-slate-300">{label}</span>
        <span className="flex gap-1.5">
          <button
            onClick={download}
            className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" /> .pgn
          </button>
          <button
            onClick={copy}
            className="flex items-center gap-1 text-xs px-2.5 py-1.5 rounded-lg bg-sky-600/80 hover:bg-sky-500 text-white cursor-pointer"
          >
            {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
            {copied ? "Copied" : "Copy"}
          </button>
        </span>
      </div>
      <textarea
        readOnly
        value={text}
        onFocus={(e) => e.target.select()}
        className="w-full h-48 font-mono text-[11px] leading-snug bg-slate-950 border border-slate-800 rounded-lg p-2 text-slate-300"
      />
    </div>
  );
}

/** Annotated PGNs of `gameIds` (oldest first), split into Lichess-study-sized parts. */
export default function PgnExport({ gameIds, title, onClose }) {
  const [state, setState] = useState({ loading: true, data: null, error: null });

  useEffect(() => {
    let cancelled = false;
    postJSON("/api/games/export-pgn", { game_ids: gameIds })
      .then((data) => !cancelled && setState({ loading: false, data, error: null }))
      .catch((err) => !cancelled && setState({ loading: false, data: null, error: err.message }));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gameIds.join(",")]);

  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const data = state.data;
  const per = data?.chapters_per_study || 64;
  const parts = useMemo(() => {
    const games = data?.games || [];
    const out = [];
    for (let i = 0; i < games.length; i += per) out.push(games.slice(i, i + per));
    return out;
  }, [data, per]);
  const reviewed = (data?.games || []).filter((g) => g.reviewed).length;
  const stamp = new Date().toISOString().slice(0, 10);

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4"
      onClick={(e) => {
        e.stopPropagation();
        onClose();
      }}
    >
      <div
        className="bg-slate-900 border border-sky-500/30 rounded-2xl max-w-3xl w-full max-h-[92dvh] overflow-y-auto p-4 sm:p-6 shadow-2xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold text-sky-100">
            <FileText className="w-5 h-5 text-sky-400" />
            <span>
              Export PGN for a Lichess study
              {title && <span className="block text-xs font-normal text-slate-400">{title}</span>}
            </span>
          </h2>
          <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>

        {state.loading && <p className="text-sm text-slate-400">Building the PGN of {gameIds.length} games…</p>}
        {state.error && <p className="text-sm text-rose-300">Couldn't export: {state.error}</p>}

        {data && (
          <>
            <p className="text-xs text-slate-400 leading-relaxed">
              {data.games.length} game{data.games.length === 1 ? "" : "s"}, oldest first, with Stockfish evals, mistake
              marks (?! ? ??) and the engine's better line, your own analysis lines, clock times
              {reviewed ? `, and Gemini's review comments (${reviewed} reviewed game${reviewed === 1 ? "" : "s"})` : ""}.
              On Lichess, open or create a study, click <b className="text-slate-200">+</b> (Add chapter), choose the{" "}
              <b className="text-slate-200">PGN</b> tab and paste: each game becomes a chapter.
              {parts.length > 1 && ` A study holds up to ${per} chapters, so the export is split into ${parts.length} parts, one per study.`}
            </p>
            {data.skipped?.length > 0 && (
              <p className="flex items-start gap-2 text-xs text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-md px-2 py-1.5">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                Left out {data.skipped.length} game{data.skipped.length === 1 ? "" : "s"}:{" "}
                {data.skipped.map((s) => `${s.game_id} (${s.reason})`).join(", ")}
              </p>
            )}
            {parts.map((games, i) => (
              <CopyBlock
                key={i}
                text={games.map((g) => g.pgn).join("\n\n")}
                label={
                  parts.length > 1
                    ? `Part ${i + 1} of ${parts.length}: games ${i * per + 1}–${i * per + games.length}`
                    : `${games.length} game${games.length === 1 ? "" : "s"}`
                }
                filename={`chess-insights-${stamp}${parts.length > 1 ? `-part${i + 1}` : ""}.pgn`}
              />
            ))}
          </>
        )}
      </div>
    </div>
  );
}
