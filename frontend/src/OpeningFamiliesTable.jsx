import React, { useEffect, useMemo, useState } from "react";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";

// Win % colour bands: above 50% green, 45–50% amber, below 45% red.
export function winPctClass(pct) {
  if (pct === null || pct === undefined) return "text-slate-500";
  if (pct > 50) return "text-emerald-400";
  if (pct >= 45) return "text-amber-400";
  return "text-rose-400";
}

const COLUMNS = [
  { key: "player_color", label: "Color", type: "text" },
  { key: "opening_family", label: "Opening Family", type: "text" },
  { key: "games", label: "Games", align: "right" },
  { key: null, label: "W / D / L" },
  { key: "win_pct", label: "Win %", align: "right" },
  { key: "draw_pct", label: "Draw %", align: "right" },
  { key: "loss_pct", label: "Loss %", align: "right" },
  { key: "accuracy", label: "My Acc", align: "right" },
  { key: "opp_accuracy", label: "Opp Acc", align: "right" },
  { key: "acc_diff", label: "Diff", align: "right" },
  { key: "variants", label: "Variants", align: "right" },
];

// Minimum games for a family/variant to be listed: small samples (1-2 games at 100%) would
// otherwise dominate win % sorts. Remembered in this browser.
const MIN_GAMES_OPTIONS = [1, 5, 10, 25, 50, 100];
const MIN_GAMES_KEY = "chessInsightsOpeningsMinGames";
const DEFAULT_MIN_GAMES = 10;

function loadMinGames() {
  const v = Number(typeof window !== "undefined" ? window.localStorage.getItem(MIN_GAMES_KEY) : NaN);
  return MIN_GAMES_OPTIONS.includes(v) ? v : DEFAULT_MIN_GAMES;
}

// Variant rows follow the family sort where the field exists for variants.
const VARIANT_KEY = { opening_family: "opening_name", player_color: "games", variants: "games" };

function sortValue(row, key, minGames = 1) {
  if (key === "variants") return (row.variants || []).filter((v) => (v.games ?? 0) >= minGames).length;
  return row[key];
}

function compareRows(a, b, key, dir, type, minGames) {
  const va = sortValue(a, key, minGames);
  const vb = sortValue(b, key, minGames);
  const aMissing = va === null || va === undefined;
  const bMissing = vb === null || vb === undefined;
  if (aMissing || bMissing) {
    if (aMissing && bMissing) return 0;
    return aMissing ? 1 : -1; // empty values last in both directions
  }
  const cmp = type === "text" ? String(va).localeCompare(String(vb)) : va - vb;
  return dir === "asc" ? cmp : -cmp;
}

function sortRows(rows, key, dir, type, minGames = 1) {
  return [...rows].sort(
    (a, b) =>
      compareRows(a, b, key, dir, type, minGames) ||
      (b.games ?? 0) - (a.games ?? 0) ||
      String(a.opening_family ?? a.opening_name).localeCompare(String(b.opening_family ?? b.opening_name))
  );
}

function SecondaryScale({ value, scale, chesscom, lichess, signed = false }) {
  if (chesscom == null || lichess == null) return null;
  const fmt = (v) => `${signed && v > 0 ? "+" : ""}${v}%`;
  return (
    <div className="text-[10px] font-mono text-slate-500">
      {scale === "lichess" ? `CAPS ${fmt(chesscom)}` : `Lich ${fmt(lichess)}`}
    </div>
  );
}

export default function OpeningFamiliesTable({ openings, filters, setFilters }) {
  const [sort, setSort] = useState({ key: "games", dir: "desc", type: "number" });
  const [expandedKey, setExpandedKey] = useState(null);
  const [minGames, setMinGames] = useState(loadMinGames);
  const scale = filters.accuracy_scale;

  useEffect(() => {
    window.localStorage.setItem(MIN_GAMES_KEY, String(minGames));
  }, [minGames]);

  const allCount = (openings || []).length;
  const sorted = useMemo(
    () =>
      sortRows(
        (openings || []).filter((op) => (op.games ?? 0) >= minGames),
        sort.key,
        sort.dir,
        sort.type,
        minGames
      ),
    [openings, sort, minGames]
  );

  const onSort = (col) => {
    if (!col.key) return;
    setSort((prev) =>
      prev.key === col.key
        ? { ...prev, dir: prev.dir === "desc" ? "asc" : "desc" }
        : { key: col.key, dir: col.type === "text" ? "asc" : "desc", type: col.type || "number" }
    );
  };

  const variantSortKey = VARIANT_KEY[sort.key] || sort.key;
  const variantSortType = variantSortKey === "opening_name" ? "text" : "number";

  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-5 short:p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-4">
        <h2 className="text-base font-semibold text-slate-200">
          Opening Families ({sorted.length}
          {sorted.length !== allCount ? ` of ${allCount}` : ""})
          <span className="text-xs font-normal text-slate-400">
            {" "}
            · Click a family to filter · Click a column to sort · Click Variants to drill down
          </span>
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs text-slate-400">
            Min games
            <select
              value={minGames}
              onChange={(e) => setMinGames(Number(e.target.value))}
              className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1 text-slate-200 focus:outline-none"
              title="Hide families and variants with fewer games"
            >
              {MIN_GAMES_OPTIONS.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
          <span className="text-[11px] text-slate-500">
            Win %: <span className="text-emerald-400">above 50%</span> ·{" "}
            <span className="text-amber-400">45–50%</span> · <span className="text-rose-400">below 45%</span>
          </span>
        </div>
      </div>
      <div className="overflow-auto max-h-[70vh] short:max-h-[85dvh] rounded-lg">
        <table className="w-full text-left text-sm">
          <thead className="text-xs uppercase text-slate-400 border-b border-slate-800 sticky top-0 bg-slate-900 z-10">
            <tr>
              {COLUMNS.map((col) => {
                const active = col.key && sort.key === col.key;
                const Icon = !col.key ? null : active ? (sort.dir === "desc" ? ArrowDown : ArrowUp) : ArrowUpDown;
                return (
                  <th
                    key={col.label}
                    className={`py-3 px-2 whitespace-nowrap ${col.align === "right" ? "text-right" : ""}`}
                    aria-sort={active ? (sort.dir === "desc" ? "descending" : "ascending") : undefined}
                  >
                    {col.key ? (
                      <button
                        type="button"
                        onClick={() => onSort(col)}
                        className={`inline-flex items-center gap-1 uppercase cursor-pointer hover:text-slate-200 ${
                          active ? "text-emerald-300" : ""
                        }`}
                        title={`Sort by ${col.label}`}
                      >
                        {col.label}
                        {Icon && <Icon className={`w-3 h-3 ${active ? "" : "opacity-40"}`} />}
                      </button>
                    ) : (
                      col.label
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {sorted.map((op) => {
              const total = op.games || 1;
              const famName = op.opening_family;
              const isFamilySelected = filters.opening_family === famName && filters.opening_name === "all";
              const rowKey = `${famName}__${op.player_color}`;
              const isExpanded = expandedKey === rowKey;
              const allVariants = op.variants || [];
              const variants = allVariants.filter((v) => (v.games ?? 0) >= minGames);

              return (
                <React.Fragment key={rowKey}>
                  <tr
                    onClick={() =>
                      setFilters({
                        ...filters,
                        opening_family: isFamilySelected ? "all" : famName,
                        opening_name: "all",
                        eco_code: "",
                      })
                    }
                    className={`cursor-pointer transition ${isFamilySelected ? "bg-emerald-950/50" : "hover:bg-slate-800/50"}`}
                  >
                    <td className="py-2.5 px-2">
                      <span
                        className={`inline-block w-3.5 h-3.5 rounded-sm border ${
                          op.player_color === "white" ? "bg-slate-100 border-slate-400" : "bg-slate-900 border-slate-500"
                        }`}
                        title={op.player_color}
                      />
                    </td>
                    <td className="py-2.5 px-2 font-semibold text-slate-200">{famName}</td>
                    <td className="py-2.5 px-2 text-right text-slate-300">{op.games.toLocaleString()}</td>
                    <td className="py-2.5 px-2 w-28 min-w-[7rem]">
                      <div
                        className="flex h-2.5 rounded-full overflow-hidden bg-slate-800"
                        title={`${op.wins}W / ${op.draws}D / ${op.losses}L`}
                      >
                        <div style={{ width: `${(op.wins / total) * 100}%` }} className="bg-emerald-500" />
                        <div style={{ width: `${(op.draws / total) * 100}%` }} className="bg-slate-400" />
                        <div style={{ width: `${(op.losses / total) * 100}%` }} className="bg-rose-500" />
                      </div>
                    </td>
                    <td className={`py-2.5 px-2 text-right font-semibold ${winPctClass(op.win_pct)}`}>{op.win_pct}%</td>
                    <td className="py-2.5 px-2 text-right text-slate-400">{op.draw_pct ?? "—"}%</td>
                    <td className="py-2.5 px-2 text-right text-slate-400">{op.loss_pct ?? "—"}%</td>
                    <td className="py-2.5 px-2 text-right whitespace-nowrap">
                      <div className="font-medium text-sky-400">{op.accuracy != null ? `${op.accuracy}%` : "—"}</div>
                      <SecondaryScale scale={scale} chesscom={op.chesscom_accuracy} lichess={op.lichess_accuracy} />
                    </td>
                    <td className="py-2.5 px-2 text-right whitespace-nowrap">
                      <div className="font-medium text-slate-300">{op.opp_accuracy != null ? `${op.opp_accuracy}%` : "—"}</div>
                      <SecondaryScale scale={scale} chesscom={op.opp_chesscom_accuracy} lichess={op.opp_lichess_accuracy} />
                    </td>
                    <td className="py-2.5 px-2 text-right font-mono text-xs whitespace-nowrap">
                      <div
                        className={op.acc_diff == null ? "text-slate-500" : op.acc_diff >= 0 ? "text-emerald-400" : "text-rose-400"}
                      >
                        {op.acc_diff != null ? `${op.acc_diff > 0 ? "+" : ""}${op.acc_diff}%` : "—"}
                      </div>
                      <SecondaryScale
                        scale={scale}
                        chesscom={op.chesscom_acc_diff}
                        lichess={op.lichess_acc_diff}
                        signed
                      />
                    </td>
                    <td className="py-2.5 px-2 text-right">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setExpandedKey(isExpanded ? null : rowKey);
                        }}
                        className={`inline-flex items-center gap-1 text-xs px-2 py-1 rounded border transition cursor-pointer ${
                          isExpanded
                            ? "bg-emerald-600/25 border-emerald-500/50 text-emerald-300"
                            : "bg-slate-800 border-slate-700 text-slate-300 hover:text-white"
                        }`}
                      >
                        {variants.length}
                        {variants.length !== allVariants.length ? `/${allVariants.length}` : ""} {isExpanded ? "▲" : "▼"}
                      </button>
                    </td>
                  </tr>

                  {isExpanded && variants.length === 0 && (
                    <tr className="bg-slate-950/70">
                      <td colSpan={COLUMNS.length} className="px-4 py-3 text-xs text-slate-500">
                        No variants with at least {minGames} games. Lower <span className="text-slate-300">Min games</span> to see
                        all {allVariants.length}.
                      </td>
                    </tr>
                  )}
                  {isExpanded && variants.length > 0 && (
                    <tr className="bg-slate-950/70">
                      <td colSpan={COLUMNS.length} className="px-4 py-3">
                        <div className="text-[11px] uppercase tracking-wider text-slate-400 mb-2">
                          {famName} Sub-Variations ({variants.length}
                          {variants.length !== allVariants.length
                            ? ` of ${allVariants.length}, min ${minGames} game${minGames === 1 ? "" : "s"}`
                            : ""}
                          ) · Click a variant to filter
                        </div>
                        <div className="divide-y divide-slate-800/70 border border-slate-800 rounded-lg overflow-hidden">
                          {sortRows(variants, variantSortKey, sort.dir, variantSortType).map((v) => {
                            const isVarSelected = filters.opening_name === v.opening_name;
                            return (
                              <div
                                key={`${v.eco_code}-${v.opening_name}`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setFilters({
                                    ...filters,
                                    opening_family: famName,
                                    opening_name: isVarSelected ? "all" : v.opening_name,
                                    eco_code: "",
                                  });
                                }}
                                className={`flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs cursor-pointer transition ${
                                  isVarSelected ? "bg-emerald-950/60 text-emerald-300" : "hover:bg-slate-800/60 text-slate-200"
                                }`}
                              >
                                <div className="flex items-center gap-2 min-w-0">
                                  {v.eco_code && (
                                    <span className="font-mono text-[11px] text-slate-400 shrink-0">[{v.eco_code}]</span>
                                  )}
                                  <span className="font-medium truncate">{v.opening_name}</span>
                                </div>
                                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 font-mono shrink-0">
                                  <span className="text-slate-400">{v.games}g</span>
                                  <span>
                                    <span className={`font-semibold ${winPctClass(v.win_pct)}`}>{v.win_pct}% W</span>
                                    <span className="text-slate-400"> · {v.draw_pct ?? "—"}% D · {v.loss_pct ?? "—"}% L</span>
                                  </span>
                                  <span className="text-sky-400" title="My Accuracy (Chess.com CAPS / Lichess)">
                                    You {v.chesscom_accuracy ?? v.accuracy ?? "—"}%
                                    {v.lichess_accuracy != null ? ` (L:${v.lichess_accuracy}%)` : ""}
                                  </span>
                                  <span className="text-slate-400" title="Opponent Accuracy (Chess.com CAPS / Lichess)">
                                    Opp {v.opp_chesscom_accuracy ?? v.opp_accuracy ?? "—"}%
                                    {v.opp_lichess_accuracy != null ? ` (L:${v.opp_lichess_accuracy}%)` : ""}
                                  </span>
                                  <span
                                    className={
                                      v.acc_diff == null ? "text-slate-500" : v.acc_diff >= 0 ? "text-emerald-400" : "text-rose-400"
                                    }
                                  >
                                    {v.acc_diff != null ? `${v.acc_diff > 0 ? "+" : ""}${v.acc_diff}%` : "—"}
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
