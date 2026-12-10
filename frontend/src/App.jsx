import React, { useEffect, useRef, useState } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  Bar,
  Line,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
  BarChart,
  Area,
} from "recharts";
import {
  RefreshCw,
  Trophy,
  Target,
  Activity,
  Scale,
  Calendar,
  Eye,
  FilterX,
  Flame,
  TrendingUp,
  TrendingDown,
  Zap,
  Clock,
  Timer,
  CalendarDays,
  ChevronDown,
  ChevronUp,
  Database,
  SlidersHorizontal,
} from "lucide-react";
import GameModal from "./GameModal";
import TimeInsights from "./TimeInsights";
import SessionInsights from "./SessionInsights";
import { AICoach, useAIStatus, GeminiButton, DEEP_LABEL } from "./AICoach";
import BatchReview, { BATCH_MAX } from "./BatchReview";
import { PgnExportButton } from "./PgnExport";
import { ChatsModal } from "./AIChat";
import OpeningFamiliesTable from "./OpeningFamiliesTable";
import useChartHeight from "./useChartHeight";

// Initial date range: the last 7 days keeps the first dashboard load quick.
const DEFAULT_DAYS = 7;
// "Last N games" options for the game-by-game charts (these ignore the date range).
const GAME_COUNT_OPTIONS = [50, 100, 200, 500];

const DATE_PRESETS = [
  { label: "7D", days: 7 },
  { label: "30D", days: 30 },
  { label: "90D", days: 90 },
  { label: "1Y", days: 365 },
  { label: "All", days: 0 },
];

const ACC_BUCKETS = [
  { value: "all", label: "All" },
  { value: "<50", label: "< 50%" },
  { value: "50-60", label: "50% – 60%" },
  { value: "60-70", label: "60% – 70%" },
  { value: "70-80", label: "70% – 80%" },
  { value: "80-90", label: "80% – 90%" },
  { value: "90+", label: "90% – 100%" },
];

const MOVE_BUCKETS = [
  { value: "all", label: "All Lengths" },
  { value: "<20", label: "< 20 moves" },
  { value: "20-30", label: "20 – 29 moves" },
  { value: "30-40", label: "30 – 39 moves" },
  { value: "40-50", label: "40 – 49 moves" },
  { value: "50-60", label: "50 – 59 moves" },
  { value: "60+", label: "60+ moves" },
];

const END_PHASE_META = {
  opening: {
    label: "Opening",
    short: "End: Opening",
    desc: "Decided in the opening phase (≤ 8 moves, ≥ 12 minor/major pieces)",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/40",
  },
  middlegame: {
    label: "Middlegame",
    short: "End: Middlegame",
    desc: "Decided in the middlegame before reaching endgame material",
    badge: "bg-indigo-500/15 text-indigo-300 border-indigo-500/40",
  },
  endgame: {
    label: "Endgame",
    short: "End: Endgame",
    desc: "Reached the endgame (≤ 6 minor/major pieces remaining)",
    badge: "bg-teal-500/15 text-teal-300 border-teal-500/40",
  },
};

const ENDGAME_ENTRY_META = {
  winning: {
    label: "Winning (≥ +1.0)",
    short: "EG: Winning",
    desc: "Entered the endgame ahead by at least +1.00 pawns",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
  },
  level: {
    label: "Level (-1.0 to +1.0)",
    short: "EG: Level",
    desc: "Entered the endgame within ±1.00 pawn evaluation",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/40",
  },
  behind: {
    label: "Behind (≤ -1.0)",
    short: "EG: Behind",
    desc: "Entered the endgame down by at least -1.00 pawns",
    badge: "bg-rose-500/15 text-rose-300 border-rose-500/40",
  },
};

const DIFF_BUCKETS = [
  { value: "all", label: "All" },
  { value: "<-10", label: "< -10% (Outclassed)" },
  { value: "-10_to_-3", label: "-10% to -3% (Worse)" },
  { value: "-3_to_+3", label: "-3% to +3% (Even)" },
  { value: "+3_to_+10", label: "+3% to +10% (Better)" },
  { value: ">+10", label: "> +10% (Dominated)" },
];

const LOSS_CAUSE_META = {
  blunder: { label: "Lost via Blunder", short: "Blunder", color: "bg-rose-500", badge: "bg-rose-500/20 text-rose-300 border-rose-500/40" },
  mistake: { label: "Lost via Mistake (No Blunder)", short: "Mistake", color: "bg-orange-400", badge: "bg-orange-500/20 text-orange-300 border-orange-500/40" },
  outplayed: { label: "Outplayed (Clean / Inaccuracies Only)", short: "Outplayed", color: "bg-sky-400", badge: "bg-sky-500/20 text-sky-300 border-sky-500/40" },
  timeout_clean: { label: "Timeout (Clean Play)", short: "Timeout", color: "bg-amber-400", badge: "bg-amber-500/20 text-amber-300 border-amber-500/40" },
  unanalyzed: { label: "Not Yet Analyzed", short: "Unanalyzed", color: "bg-slate-600", badge: "bg-slate-700 text-slate-300 border-slate-600" },
};

const WIN_CAUSE_META = {
  opp_blunder: { label: "Opponent Blundered", short: "Opp Blunder", color: "bg-emerald-500", badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40" },
  opp_mistake: { label: "Opponent Made a Mistake", short: "Opp Mistake", color: "bg-teal-400", badge: "bg-teal-500/20 text-teal-300 border-teal-500/40" },
  outplayed: { label: "Outplayed Opponent (Clean Play)", short: "Outplayed", color: "bg-sky-400", badge: "bg-sky-500/20 text-sky-300 border-sky-500/40" },
  opp_timeout_clean: { label: "Opponent Flagged (Clean Play)", short: "Opp Timeout", color: "bg-amber-400", badge: "bg-amber-500/20 text-amber-300 border-amber-500/40" },
  unanalyzed: { label: "Not Yet Analyzed", short: "Unanalyzed", color: "bg-slate-600", badge: "bg-slate-700 text-slate-300 border-slate-600" },
};

const WIN_TERM_META = {
  checkmated: { label: "Checkmate", color: "bg-emerald-500" },
  resigned: { label: "Resignation", color: "bg-sky-400" },
  timeout: { label: "Timeout / Flagged", color: "bg-amber-400" },
  abandoned: { label: "Abandoned", color: "bg-purple-400" },
  other: { label: "Other", color: "bg-slate-500" },
};

// How losses and draws ended (games.termination, from chess.com's result codes).
const LOSS_TERM_META = {
  resigned: { label: "Resigned", color: "bg-sky-400" },
  checkmated: { label: "Checkmated", color: "bg-rose-500" },
  timeout: { label: "Timeout / Flagged", color: "bg-amber-400" },
  abandoned: { label: "Abandoned", color: "bg-purple-400" },
  aborted: { label: "Aborted", color: "bg-slate-500" },
  other: { label: "Other", color: "bg-slate-500" },
};

const DRAW_TERM_META = {
  repetition: { label: "Repetition", color: "bg-sky-400" },
  agreed: { label: "Agreed", color: "bg-emerald-500" },
  stalemate: { label: "Stalemate", color: "bg-purple-400" },
  insufficient: { label: "Insufficient Material", color: "bg-teal-400" },
  timevsinsufficient: { label: "Timeout vs Insufficient Material", color: "bg-amber-400" },
  "50move": { label: "50-Move Rule", color: "bg-indigo-400" },
  other: { label: "Other", color: "bg-slate-500" },
};

const GAME_FLOW_META = {
  wire_to_wire_win: {
    label: "Took Lead & Never Let Go",
    short: "Wire-to-Wire Win",
    color: "bg-emerald-500",
    badge: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  },
  comeback_win: {
    label: "Comeback From Behind",
    short: "Comeback",
    color: "bg-cyan-400",
    badge: "bg-cyan-500/20 text-cyan-300 border-cyan-500/40",
  },
  wild_seesaw: {
    label: "Chances Both Ways (Seesaw)",
    short: "Seesaw",
    color: "bg-purple-400",
    badge: "bg-purple-500/20 text-purple-300 border-purple-500/40",
  },
  threw_winning_game: {
    label: "Lost / Drew From Winning Position",
    short: "Threw Lead",
    color: "bg-rose-500",
    badge: "bg-rose-500/20 text-rose-300 border-rose-500/40",
  },
  crushed_from_start: {
    label: "Behind Early & Never Recovered",
    short: "Outplayed Early",
    color: "bg-orange-400",
    badge: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  },
  close_grind: {
    label: "Close / Balanced Throughout",
    short: "Close Grind",
    color: "bg-sky-400",
    badge: "bg-sky-500/20 text-sky-300 border-sky-500/40",
  },
};

const MISTAKE_BADGES = {
  blunder: "bg-rose-500/20 text-rose-300 border-rose-500/40",
  mistake: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  miss: "bg-pink-500/20 text-pink-300 border-pink-500/40",
  inaccuracy: "bg-yellow-500/20 text-yellow-300 border-yellow-500/40",
};

export default function App() {
  const [data, setData] = useState(null);
  const [gamesList, setGamesList] = useState({ total: 0, games: [] });
  const [loading, setLoading] = useState(true);
  const [gamesLoading, setGamesLoading] = useState(false);

  const [openingHierarchy, setOpeningHierarchy] = useState([]);
  const [ratingsSummary, setRatingsSummary] = useState(null);
  const [drillTimeClass, setDrillTimeClass] = useState(null);
  const [expandedMistakeKey, setExpandedMistakeKey] = useState(null);
  const [drillChartMode, setDrillChartMode] = useState("daily");
  const [filters, setFilters] = useState({
    rated: "rated",
    time_class: "all",
    color: "all",
    days: DEFAULT_DAYS,
    start_date: "",
    end_date: "",
    eco_code: "",
    opening_family: "all",
    opening_name: "all",
    my_acc_bucket: "all",
    opp_acc_bucket: "all",
    acc_diff_bucket: "all",
    loss_cause: "all",
    win_cause: "all",
    win_termination: "all",
    termination: "all",
    game_flow: "all",
    move_bucket: "all",
    end_phase: "all",
    endgame_entry: "all",
    opp_rating_bucket: "all",
    accuracy_scale: "chesscom",
    mistake_move_num: null,
    mistake_move_san: "",
    mistake_classification: "all",
  });

  const [trendMode, setTrendMode] = useState("auto"); // 'auto' | 'game'
  const [trendGames, setTrendGames] = useState(100); // game-by-game: last N games
  const [drillGames, setDrillGames] = useState(100); // rating drill-down: last N games
  const [moveQualitySide, setMoveQualitySide] = useState("me"); // 'me' | 'opp'
  const [gameResultFilter, setGameResultFilter] = useState("all");
  const [gameSearch, setGameSearch] = useState("");
  const [pageOffset, setPageOffset] = useState(0);
  const [selectedGameId, setSelectedGameId] = useState(null);
  // Games ticked for a combined Gemini review (kept across pages and filter changes).
  const [batchSel, setBatchSel] = useState([]);
  const [batchReview, setBatchReview] = useState(null); // { ids, deep }
  const [chats, setChats] = useState(null); // null | { startWith: ids | null }
  const aiStatus = useAIStatus();
  const aiEnabled = Boolean(aiStatus?.enabled);
  const toggleBatch = (id) =>
    setBatchSel((sel) =>
      sel.includes(id) ? sel.filter((x) => x !== id) : sel.length >= BATCH_MAX ? sel : [...sel, id]
    );
  const [chartColors, setChartColors] = useState({});
  const [brilliantPage, setBrilliantPage] = useState(0);
  // Below lg the secondary filter rows collapse behind a "Filters" button.
  const [filtersOpen, setFiltersOpen] = useState(false);
  const chartH = useChartHeight();
  const [colorSlices, setColorSlices] = useState({});
  const [loadingColorSlices, setLoadingColorSlices] = useState({});

  const ensureColorSlice = async (targetColor) => {
    if (!targetColor || targetColor === "all" || filters.color !== "all") return;
    if (colorSlices[targetColor] || loadingColorSlices[targetColor]) return;
    setLoadingColorSlices((prev) => ({ ...prev, [targetColor]: true }));
    try {
      const res = await fetch(
        `/api/insights?${buildQueryParams({ color: targetColor, trend_granularity: trendMode, trend_games: trendGames })}`
      );
      const json = await res.json();
      setColorSlices((prev) => ({ ...prev, [targetColor]: json }));
    } catch (err) {
      console.error(`Failed to fetch ${targetColor} chart slice:`, err);
    } finally {
      setLoadingColorSlices((prev) => ({ ...prev, [targetColor]: false }));
    }
  };

  const setChartColor = (chartKey, val) => {
    setChartColors((prev) => ({ ...prev, [chartKey]: val }));
    if (chartKey === "brilliant_sacrifices") {
      setBrilliantPage(0);
    }
    if (val === "white" || val === "black") {
      ensureColorSlice(val);
    }
  };

  const getChartSlice = (chartKey) => {
    const sel = chartColors[chartKey] || "all";
    if (sel !== "all" && colorSlices[sel]) {
      return colorSlices[sel];
    }
    return data || {};
  };

  // Loss/draw method filter: clears win-only filters (and the loss reason for draws) and
  // points the games list at the matching result.
  const selectTermination = (val) => {
    const isDraw = Boolean(DRAW_TERM_META[val]);
    setFilters({
      ...filters,
      termination: val,
      win_cause: "all",
      win_termination: "all",
      loss_cause: isDraw ? "all" : filters.loss_cause,
    });
    if (val !== "all") setGameResultFilter(isDraw ? "draw" : "loss");
  };

  const buildQueryParams = (extra = {}) => {
    const params = new URLSearchParams({
      rated: filters.rated,
      time_class: filters.time_class,
      color: filters.color,
      days: String(filters.days),
      opening_family: filters.opening_family,
      opening_name: filters.opening_name,
      my_acc_bucket: filters.my_acc_bucket,
      opp_acc_bucket: filters.opp_acc_bucket,
      acc_diff_bucket: filters.acc_diff_bucket,
      loss_cause: filters.loss_cause,
      win_cause: filters.win_cause,
      win_termination: filters.win_termination,
      termination: filters.termination,
      game_flow: filters.game_flow,
      move_bucket: filters.move_bucket,
      end_phase: filters.end_phase,
      endgame_entry: filters.endgame_entry,
      opp_rating_bucket: filters.opp_rating_bucket,
      accuracy_scale: filters.accuracy_scale,
      ...extra,
    });
    if (filters.start_date) params.set("start_date", filters.start_date);
    if (filters.end_date) params.set("end_date", filters.end_date);
    if (filters.eco_code) params.set("eco_code", filters.eco_code);
    if (filters.mistake_move_num != null) params.set("mistake_move_num", String(filters.mistake_move_num));
    if (filters.mistake_move_san) params.set("mistake_move_san", filters.mistake_move_san);
    if (filters.mistake_classification && filters.mistake_classification !== "all") {
      params.set("mistake_classification", filters.mistake_classification);
    }
    return params;
  };

  const fetchRatingsSummary = async (targetTc = drillTimeClass || "blitz") => {
    try {
      const params = new URLSearchParams({
        color: filters.color,
        days: String(filters.days),
        drill_time_class: targetTc,
        recent_games: String(drillGames),
      });
      if (filters.start_date) params.set("start_date", filters.start_date);
      if (filters.end_date) params.set("end_date", filters.end_date);
      const res = await fetch(`/api/ratings-summary?${params}`);
      const json = await res.json();
      setRatingsSummary(json);
    } catch (err) {
      console.error("Failed to fetch ratings summary:", err);
    }
  };

  const fetchOpeningsHierarchy = async () => {
    try {
      const params = new URLSearchParams({
        rated: filters.rated,
        time_class: filters.time_class,
        color: filters.color,
        days: String(filters.days),
      });
      if (filters.start_date) params.set("start_date", filters.start_date);
      if (filters.end_date) params.set("end_date", filters.end_date);
      const res = await fetch(`/api/openings?${params}`);
      const json = await res.json();
      setOpeningHierarchy(json.families || []);
    } catch (err) {
      console.error("Failed to fetch opening hierarchy:", err);
    }
  };

  // Filter clicks can overlap: only the latest request may update state, so a slow,
  // older response (e.g. an unfiltered all-time load) can't overwrite a newer filter.
  const insightsReq = useRef(0);
  const gamesReq = useRef(0);

  const fetchInsights = async () => {
    const reqId = ++insightsReq.current;
    setLoading(true);
    try {
      const res = await fetch(
        `/api/insights?${buildQueryParams({ trend_granularity: trendMode, trend_games: trendGames })}`
      );
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const json = await res.json();
      if (reqId === insightsReq.current) setData(json);
    } catch (err) {
      console.error("Failed to fetch insights:", err);
      if (reqId === insightsReq.current) setData((prev) => prev || { summary: {} });
    } finally {
      if (reqId === insightsReq.current) setLoading(false);
    }
  };



  const fetchGames = async (offset = 0) => {
    const reqId = ++gamesReq.current;
    setGamesLoading(true);
    try {
      const params = buildQueryParams({
        result: gameResultFilter,
        limit: "25",
        offset: String(offset),
      });
      if (gameSearch.trim()) params.set("search", gameSearch.trim());
      const res = await fetch(`/api/games?${params}`);
      const json = await res.json();
      if (reqId !== gamesReq.current) return;
      setGamesList(json);
      setPageOffset(offset);
    } catch (err) {
      console.error("Failed to fetch games:", err);
    } finally {
      if (reqId === gamesReq.current) setGamesLoading(false);
    }
  };

  useEffect(() => {
    fetchRatingsSummary(drillTimeClass || "blitz");
  }, [filters.color, filters.days, filters.start_date, filters.end_date, filters.accuracy_scale, drillTimeClass, drillGames]);

  useEffect(() => {
    fetchOpeningsHierarchy();
  }, [filters.rated, filters.time_class, filters.color, filters.days, filters.start_date, filters.end_date]);

  useEffect(() => {
    setChartColors({});
    setColorSlices({});
    setLoadingColorSlices({});
    setBrilliantPage(0);
    fetchInsights();
  }, [filters, trendMode, trendGames]);

  useEffect(() => {
    fetchGames(0);
  }, [filters, gameResultFilter]);

  const handlePresetClick = (days) => {
    setFilters((prev) => ({
      ...prev,
      days,
      start_date: "",
      end_date: "",
    }));
  };

  const handleDateChange = (field, value) => {
    setFilters((prev) => ({
      ...prev,
      days: 0,
      [field]: value,
    }));
  };

  const resetAllFilters = () => {
    setFilters({
      rated: "rated",
      time_class: "all",
      color: "all",
      days: DEFAULT_DAYS,
      start_date: "",
      end_date: "",
      eco_code: "",
      opening_family: "all",
      opening_name: "all",
      my_acc_bucket: "all",
      opp_acc_bucket: "all",
      acc_diff_bucket: "all",
      loss_cause: "all",
      win_cause: "all",
      win_termination: "all",
      termination: "all",
      game_flow: "all",
      move_bucket: "all",
      end_phase: "all",
      endgame_entry: "all",
      opp_rating_bucket: "all",
      accuracy_scale: "chesscom",
      mistake_move_num: null,
      mistake_move_san: "",
      mistake_classification: "all",
    });
    setGameResultFilter("all");
    setGameSearch("");
  };

  if (!data && loading) {
    return (
      <div className="min-h-screen bg-slate-950 text-slate-200 flex items-center justify-center">
        Loading Chess Insights...
      </div>
    );
  }

  const {
    summary,
    by_hour,
    openings,
    move_quality,
    opp_move_quality,
    trends,
    trend_granularity,
    win_terminations,
    loss_terminations,
    draw_terminations,
    loss_causes,
    win_causes,
    game_flows,
    end_phase_dist,
    endgame_entry_dist,
    opp_rating_dist,
    opening_mistakes,
    acc_diff_dist,
    my_acc_dist,
    opp_acc_dist,
    move_count_dist,
    brilliant_sacrifices,
    opening_analytics,
  } = data || {};

  const isCustomRange = Boolean(filters.start_date || filters.end_date);
  const hasActiveFilters =
    filters.rated !== "rated" ||
    filters.time_class !== "all" ||
    filters.color !== "all" ||
    (!isCustomRange && filters.days !== DEFAULT_DAYS) ||
    isCustomRange ||
    Boolean(filters.eco_code) ||
    filters.opening_family !== "all" ||
    filters.opening_name !== "all" ||
    filters.my_acc_bucket !== "all" ||
    filters.opp_acc_bucket !== "all" ||
    filters.acc_diff_bucket !== "all" ||
    filters.loss_cause !== "all" ||
    filters.win_cause !== "all" ||
    filters.win_termination !== "all" ||
    filters.termination !== "all" ||
    filters.game_flow !== "all" ||
    filters.move_bucket !== "all" ||
    filters.end_phase !== "all" ||
    filters.endgame_entry !== "all" ||
    filters.opp_rating_bucket !== "all" ||
    filters.mistake_move_num != null ||
    Boolean(filters.mistake_move_san) ||
    (filters.mistake_classification && filters.mistake_classification !== "all") ||
    gameResultFilter !== "all";

  const selectedFamilyObj = openingHierarchy.find(
    (f) => f.family === filters.opening_family
  );

  const totalLosses = (loss_causes || []).reduce((acc, r) => acc + r.count, 0) || 1;
  const totalWins = (win_causes || []).reduce((acc, r) => acc + r.count, 0) || 1;
  const totalFlows = (game_flows || []).reduce((acc, r) => acc + r.count, 0) || 1;
  const avgDiff = summary?.avg_acc_diff;
  const activeMoveQuality = moveQualitySide === "me" ? move_quality : opp_move_quality;

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100 p-3 sm:p-6 short:p-2 font-sans">
      <div className="max-w-7xl mx-auto space-y-6 short:space-y-3">
        {/* Header & Multi-Control Filter Bar */}
        <header className="bg-slate-900 border border-slate-800 p-4 short:p-3 rounded-xl space-y-4 short:space-y-3">
          <div className="flex flex-col md:flex-row md:items-center short:flex-row short:items-center justify-between gap-4 short:gap-2">
            <div className="flex items-center gap-3 short:gap-2">
              <img src="/logo.svg" alt="" className="w-11 h-11 short:w-8 short:h-8 shrink-0" />
              <div>
              <h1 className="text-2xl short:text-lg font-bold tracking-tight text-emerald-400">
                Chess Insights
              </h1>
              <p className="text-xs text-slate-400">
                {summary?.analyzed_games ?? 0} of {summary?.total_games ?? 0} games analyzed with Stockfish
              </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <select
                value={filters.rated}
                onChange={(e) => setFilters({ ...filters, rated: e.target.value })}
                title="Unrated games are left out of every stat unless you include them here"
                className={`border text-sm rounded-lg px-3 py-2 focus:outline-none ${
                  filters.rated === "rated"
                    ? "bg-slate-800 border-slate-700"
                    : "bg-amber-500/10 border-amber-500/50 text-amber-200"
                }`}
              >
                <option value="rated">Rated games</option>
                <option value="all">Rated + unrated</option>
                <option value="unrated">Unrated only</option>
              </select>

              <select
                value={filters.time_class}
                onChange={(e) => setFilters({ ...filters, time_class: e.target.value })}
                className="bg-slate-800 border border-slate-700 text-sm rounded-lg px-3 py-2 focus:outline-none"
              >
                <option value="all">All Time Controls</option>
                <option value="bullet">Bullet</option>
                <option value="blitz">Blitz</option>
                <option value="rapid">Rapid</option>
                <option value="daily">Daily</option>
              </select>

              <select
                value={filters.color}
                onChange={(e) => setFilters({ ...filters, color: e.target.value })}
                className="bg-slate-800 border border-slate-700 text-sm rounded-lg px-3 py-2 focus:outline-none"
              >
                <option value="all">White & Black</option>
                <option value="white">White Only</option>
                <option value="black">Black Only</option>
              </select>

              <a
                href="#/data"
                title="Sync games & maintenance"
                className="flex items-center gap-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-xs font-medium px-3 py-2 rounded-lg transition"
              >
                <Database className="w-3.5 h-3.5" />
                Data
              </a>

              {hasActiveFilters && (
                <button
                  onClick={resetAllFilters}
                  className="flex items-center gap-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-xs font-medium px-3 py-2 rounded-lg transition cursor-pointer"
                >
                  <FilterX className="w-3.5 h-3.5" />
                  Reset Filters
                </button>
              )}

              <button
                type="button"
                onClick={() => setFiltersOpen((o) => !o)}
                aria-expanded={filtersOpen}
                className="lg:hidden flex items-center gap-1.5 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 text-xs font-medium px-3 py-2 rounded-lg transition cursor-pointer"
              >
                <SlidersHorizontal className="w-3.5 h-3.5" />
                Filters
                {hasActiveFilters && <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />}
                {filtersOpen ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
              </button>

              <button
                onClick={() => {
                  fetchInsights();
                  fetchGames(pageOffset);
                  fetchRatingsSummary(drillTimeClass || "blitz");
                }}
                className="flex items-center gap-1.5 bg-emerald-600 hover:bg-emerald-500 text-white text-sm font-medium px-3 py-2 rounded-lg transition cursor-pointer"
                title="Reload data"
              >
                <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
                Refresh
              </button>
            </div>
          </div>

          {/* Secondary filters: always shown on lg+, collapsible below */}
          <div className={filtersOpen ? "space-y-4" : "hidden lg:block space-y-4"}>
          {/* Date Controls & Two-Level Opening Dropdowns Row */}
          <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-slate-800/80">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-slate-400 flex items-center gap-1 mr-1">
                <Calendar className="w-3.5 h-3.5" /> Range:
              </span>
              <div className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700">
                {DATE_PRESETS.map((p) => {
                  const active = !isCustomRange && filters.days === p.days;
                  return (
                    <button
                      key={p.label}
                      onClick={() => handlePresetClick(p.days)}
                      className={`px-2.5 py-1 text-xs font-medium rounded-md transition cursor-pointer ${
                        active
                          ? "bg-emerald-600 text-white"
                          : "text-slate-300 hover:text-white"
                      }`}
                    >
                      {p.label}
                    </button>
                  );
                })}
              </div>

              <div className="flex items-center gap-1.5 ml-2">
                <input
                  type="date"
                  value={filters.start_date}
                  onChange={(e) => handleDateChange("start_date", e.target.value)}
                  className="bg-slate-800 border border-slate-700 text-xs text-slate-200 rounded-lg px-2.5 py-1.5 focus:outline-none"
                  aria-label="Start date"
                />
                <span className="text-slate-500 text-xs">to</span>
                <input
                  type="date"
                  value={filters.end_date}
                  onChange={(e) => handleDateChange("end_date", e.target.value)}
                  className="bg-slate-800 border border-slate-700 text-xs text-slate-200 rounded-lg px-2.5 py-1.5 focus:outline-none"
                  aria-label="End date"
                />
              </div>
            </div>

            {/* Hierarchical Opening Family & Sub-Variation Dropdowns */}
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="text-slate-400">Opening:</span>
              <select
                value={filters.opening_family}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_family: e.target.value,
                    opening_name: "all",
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-200 max-w-[230px] focus:outline-none"
                aria-label="Main Opening Family"
              >
                <option value="all">
                  All Opening Families ({openingHierarchy.length})
                </option>
                {openingHierarchy.map((fam) => (
                  <option key={fam.family} value={fam.family}>
                    {fam.family} ({fam.games} · {fam.win_pct}% W)
                  </option>
                ))}
              </select>

              <select
                value={filters.opening_name}
                disabled={!selectedFamilyObj}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_name: e.target.value,
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-200 max-w-[290px] focus:outline-none disabled:opacity-45 disabled:cursor-not-allowed"
                aria-label="Opening Sub-Variation"
                title={
                  selectedFamilyObj
                    ? "Filter by specific variation"
                    : "Select an opening family first"
                }
              >
                <option value="all">
                  {selectedFamilyObj
                    ? `All ${selectedFamilyObj.family} Variations (${selectedFamilyObj.variations.length})`
                    : "Select a family first..."}
                </option>
                {selectedFamilyObj &&
                  selectedFamilyObj.variations.map((v) => (
                    <option key={v.opening_name} value={v.opening_name}>
                      {v.eco_code ? `[${v.eco_code}] ` : ""}
                      {v.opening_name} ({v.games} · {v.win_pct}% W)
                    </option>
                  ))}
              </select>

              {(filters.opening_family !== "all" ||
                filters.opening_name !== "all" ||
                filters.eco_code) && (
                <button
                  onClick={() =>
                    setFilters({
                      ...filters,
                      opening_family: "all",
                      opening_name: "all",
                      eco_code: "",
                    })
                  }
                  className="flex items-center gap-1 bg-amber-500/20 border border-amber-500/40 text-amber-300 px-2 py-1.5 rounded-lg cursor-pointer hover:bg-amber-500/30"
                  title="Clear opening filter"
                >
                  <FilterX className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* Accuracy Buckets & Win/Loss Reason Filter Row */}
          <div className="flex flex-wrap items-center gap-3 pt-3 border-t border-slate-800/80 text-xs">
            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">My Acc:</span>
              <select
                value={filters.my_acc_bucket}
                onChange={(e) => setFilters({ ...filters, my_acc_bucket: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                {ACC_BUCKETS.map((b) => (
                  <option key={b.value} value={b.value}>{b.label}</option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Opp Acc:</span>
              <select
                value={filters.opp_acc_bucket}
                onChange={(e) => setFilters({ ...filters, opp_acc_bucket: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                {ACC_BUCKETS.map((b) => (
                  <option key={b.value} value={b.value}>{b.label}</option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Acc Diff:</span>
              <select
                value={filters.acc_diff_bucket}
                onChange={(e) => setFilters({ ...filters, acc_diff_bucket: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                {DIFF_BUCKETS.map((b) => (
                  <option key={b.value} value={b.value}>{b.label}</option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Win Reason:</span>
              <select
                value={filters.win_cause}
                onChange={(e) => {
                  const val = e.target.value;
                  setFilters({ ...filters, win_cause: val, loss_cause: "all", termination: "all" });
                  if (val !== "all") setGameResultFilter("win");
                }}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All</option>
                <option value="opp_blunder">Opponent Blundered</option>
                <option value="opp_mistake">Opponent Mistake (No Blunder)</option>
                <option value="outplayed">Outplayed Opponent</option>
                <option value="opp_timeout_clean">Opponent Flagged</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Win Method:</span>
              <select
                value={filters.win_termination}
                onChange={(e) => {
                  const val = e.target.value;
                  setFilters({ ...filters, win_termination: val, loss_cause: "all", termination: "all" });
                  if (val !== "all") setGameResultFilter("win");
                }}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All</option>
                <option value="checkmated">Checkmate</option>
                <option value="resigned">Resignation</option>
                <option value="timeout">Timeout</option>
                <option value="abandoned">Abandoned</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Loss/Draw Method:</span>
              <select
                value={filters.termination}
                onChange={(e) => selectTermination(e.target.value)}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All</option>
                <optgroup label="Losses">
                  {Object.entries(LOSS_TERM_META)
                    .filter(([k]) => k !== "other")
                    .map(([k, m]) => (
                      <option key={k} value={k}>{m.label}</option>
                    ))}
                </optgroup>
                <optgroup label="Draws">
                  {Object.entries(DRAW_TERM_META)
                    .filter(([k]) => k !== "other")
                    .map(([k, m]) => (
                      <option key={k} value={k}>{m.label}</option>
                    ))}
                </optgroup>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Loss Reason:</span>
              <select
                value={filters.loss_cause}
                onChange={(e) => {
                  const val = e.target.value;
                  setFilters({
                    ...filters,
                    loss_cause: val,
                    win_cause: "all",
                    win_termination: "all",
                    termination: DRAW_TERM_META[filters.termination] ? "all" : filters.termination,
                  });
                  if (val !== "all") setGameResultFilter("loss");
                }}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All</option>
                <option value="blunder">Lost due to Blunder</option>
                <option value="mistake">Lost due to Mistake</option>
                <option value="outplayed">Outplayed</option>
                <option value="timeout_clean">Lost on Time</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Game Dynamics:</span>
              <select
                value={filters.game_flow}
                onChange={(e) => setFilters({ ...filters, game_flow: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All Game Types</option>
                <option value="wire_to_wire_win">Took Lead & Never Let Go</option>
                <option value="comeback_win">Comeback From Behind</option>
                <option value="wild_seesaw">Chances Both Ways</option>
                <option value="threw_winning_game">Lost/Drew From Winning Pos</option>
                <option value="crushed_from_start">Behind Early & Lost</option>
                <option value="close_grind">Close / Balanced Throughout</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Moves:</span>
              <select
                value={filters.move_bucket}
                onChange={(e) => setFilters({ ...filters, move_bucket: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                {MOVE_BUCKETS.map((b) => (
                  <option key={b.value} value={b.value}>{b.label}</option>
                ))}
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Ended Phase:</span>
              <select
                value={filters.end_phase}
                onChange={(e) => setFilters({ ...filters, end_phase: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All Phases</option>
                <option value="opening">Opening</option>
                <option value="middlegame">Middlegame</option>
                <option value="endgame">Endgame</option>
              </select>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Endgame Entry:</span>
              <select
                value={filters.endgame_entry}
                onChange={(e) => setFilters({ ...filters, endgame_entry: e.target.value })}
                className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
              >
                <option value="all">All Entries</option>
                <option value="winning">Winning (≥ +1.0)</option>
                <option value="level">Level (-1.0 to +1.0)</option>
                <option value="behind">Behind (≤ -1.0)</option>
              </select>
            </div>

            {opp_rating_dist && opp_rating_dist.length > 0 && (
              <div className="flex items-center gap-1.5">
                <span className="text-slate-400">Opp Rating:</span>
                <select
                  value={filters.opp_rating_bucket}
                  onChange={(e) => setFilters({ ...filters, opp_rating_bucket: e.target.value })}
                  className="bg-slate-800 border border-slate-700 rounded-lg px-2 py-1.5 text-slate-200 focus:outline-none"
                >
                  <option value="all">All Ratings</option>
                  {opp_rating_dist.map((b) => (
                    <option key={b.filter_key} value={b.filter_key}>
                      {b.bucket} ({b.games})
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div className="flex items-center gap-1.5">
              <span className="text-slate-400">Accuracy Scale:</span>
              <div className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700 text-xs">
                <button
                  type="button"
                  onClick={() => setFilters({ ...filters, accuracy_scale: "chesscom" })}
                  className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                    filters.accuracy_scale === "chesscom"
                      ? "bg-emerald-600 text-white"
                      : "text-slate-300 hover:text-white"
                  }`}
                >
                  Chess.com (CAPS2)
                </button>
                <button
                  type="button"
                  onClick={() => setFilters({ ...filters, accuracy_scale: "lichess" })}
                  className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                    filters.accuracy_scale === "lichess"
                      ? "bg-sky-600 text-white"
                      : "text-slate-300 hover:text-white"
                  }`}
                >
                  Lichess Win%
                </button>
              </div>
            </div>

            {(filters.mistake_move_num != null || filters.mistake_move_san) && (
              <div className="flex items-center gap-1.5 bg-rose-500/15 border border-rose-500/40 text-rose-200 px-2.5 py-1 rounded-lg">
                <span className="text-[11px]">Opening Move Filter:</span>
                <span className="font-mono font-bold">
                  {filters.mistake_move_num != null
                    ? `${filters.mistake_move_num}.${filters.color === "black" ? ".." : ""} `
                    : ""}
                  {filters.mistake_move_san}
                </span>
                {filters.mistake_classification && filters.mistake_classification !== "all" && (
                  <span className="capitalize text-[11px] text-rose-300">
                    ({filters.mistake_classification})
                  </span>
                )}
                <button
                  type="button"
                  onClick={() =>
                    setFilters({
                      ...filters,
                      mistake_move_num: null,
                      mistake_move_san: "",
                      mistake_classification: "all",
                    })
                  }
                  className="ml-1 text-rose-300 hover:text-white cursor-pointer"
                  title="Clear opening mistake move filter"
                >
                  <FilterX className="w-3.5 h-3.5" />
                </button>
              </div>
            )}
          </div>
          </div>
        </header>

        {/* Gemini coach: overall review of the games matching the filters (hidden without a key) */}
        <AICoach focus="overview" filters={Object.fromEntries(buildQueryParams().entries())} />

        {/* Current Ratings by Time Control Panel + Interactive Drill-Down */}
        {ratingsSummary?.cards && (
          <section className="bg-slate-900 border border-slate-800 rounded-xl p-4 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Trophy className="w-4 h-4 text-amber-400" />
                <h2 className="text-sm font-semibold text-slate-200">
                  Current Ratings by Time Control
                </h2>
                <span className="text-xs text-slate-400">
                  · Click any card to inspect streaks & period rating trajectory
                </span>
              </div>
              {drillTimeClass && (
                <button
                  onClick={() => setDrillTimeClass(null)}
                  className="text-xs text-slate-400 hover:text-slate-200 flex items-center gap-1 cursor-pointer"
                >
                  Close Drill-Down <ChevronUp className="w-3.5 h-3.5" />
                </button>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {ratingsSummary.cards.map((card) => {
                const isDrilled = drillTimeClass === card.time_class;
                const isFiltered = filters.time_class === card.time_class;
                const delta = card.period_rating_change ?? 0;
                const tcIcons = {
                  bullet: <Zap className="w-4 h-4 text-amber-400" />,
                  blitz: <Flame className="w-4 h-4 text-orange-400" />,
                  rapid: <Timer className="w-4 h-4 text-emerald-400" />,
                  daily: <CalendarDays className="w-4 h-4 text-sky-400" />,
                };

                return (
                  <div
                    key={card.time_class}
                    onClick={() => {
                      const nextTc = isDrilled ? null : card.time_class;
                      setDrillTimeClass(nextTc);
                      setFilters((prev) => ({
                        ...prev,
                        time_class: nextTc ? nextTc : "all",
                      }));
                    }}
                    className={`p-3.5 rounded-xl border transition cursor-pointer ${
                      isDrilled
                        ? "bg-slate-800 border-emerald-500 ring-1 ring-emerald-500/40"
                        : "bg-slate-800/50 border-slate-800 hover:bg-slate-800"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1.5">
                      <div className="flex items-center gap-1.5">
                        {tcIcons[card.time_class]}
                        <span className="text-xs font-bold uppercase tracking-wider text-slate-300">
                          {card.time_class}
                        </span>
                      </div>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          setFilters((prev) => ({
                            ...prev,
                            time_class: isFiltered ? "all" : card.time_class,
                          }));
                        }}
                        className={`text-[10px] px-2 py-0.5 rounded border font-medium transition cursor-pointer ${
                          isFiltered
                            ? "bg-emerald-600 text-white border-emerald-500"
                            : "bg-slate-900/80 text-slate-400 border-slate-700 hover:text-slate-200"
                        }`}
                        title="Filter entire dashboard to this time control"
                      >
                        {isFiltered ? "Filtered" : "Filter"}
                      </button>
                    </div>

                    <div className="flex items-baseline justify-between">
                      <div className="text-2xl font-bold font-mono text-slate-100">
                        {card.current_rating ?? "—"}
                      </div>
                      {card.period_games > 0 && (
                        <span
                          className={`text-xs font-mono font-bold flex items-center gap-0.5 ${
                            delta > 0
                              ? "text-emerald-400"
                              : delta < 0
                              ? "text-rose-400"
                              : "text-slate-400"
                          }`}
                        >
                          {delta > 0 ? (
                            <TrendingUp className="w-3.5 h-3.5" />
                          ) : delta < 0 ? (
                            <TrendingDown className="w-3.5 h-3.5" />
                          ) : null}
                          {delta > 0 ? `+${delta}` : delta}
                        </span>
                      )}
                    </div>

                    <div className="flex items-center justify-between text-[11px] text-slate-400 mt-1.5 pt-1.5 border-t border-slate-700/60">
                      <span>Peak: {card.peak_rating ?? "—"}</span>
                      <span>
                        {card.period_games} games ({card.period_wins}W/{card.period_losses}L)
                      </span>
                    </div>

                    <div className="flex items-center justify-between text-[11px] mt-1">
                      <span className="text-slate-400">
                        Best Streak:{" "}
                        <span className="text-emerald-400 font-mono font-semibold">
                          {card.longest_win_streak}W
                        </span>{" "}
                        /{" "}
                        <span className="text-rose-400 font-mono font-semibold">
                          {card.longest_loss_streak}L
                        </span>
                      </span>
                      <span className="flex items-center gap-0.5 text-slate-400">
                        Details{" "}
                        {isDrilled ? (
                          <ChevronUp className="w-3 h-3" />
                        ) : (
                          <ChevronDown className="w-3 h-3" />
                        )}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>

            {/* Expandable Drill-Down Drawer for Selected Time Control */}
            {drillTimeClass && (() => {
              const activeCard = ratingsSummary.cards.find(
                (c) => c.time_class === drillTimeClass
              );
              const drillData =
                drillChartMode === "daily"
                  ? ratingsSummary.drill?.daily_series || []
                  : ratingsSummary.drill?.recent_games || [];

              if (!activeCard) return null;
              const delta = activeCard.period_rating_change ?? 0;

              return (
                <div className="bg-slate-950/80 border border-slate-800 rounded-xl p-4 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
                    <div>
                      <h3 className="text-sm font-bold text-emerald-400 uppercase tracking-wide">
                        {activeCard.time_class} Period Drill-Down
                      </h3>
                      <p className="text-xs text-slate-400">
                        Start Rating:{" "}
                        <span className="font-mono text-slate-200">
                          {activeCard.period_start_rating ?? "—"}
                        </span>{" "}
                        → Current:{" "}
                        <span className="font-mono text-slate-200">
                          {activeCard.period_end_rating ?? "—"}
                        </span>{" "}
                        · Period Range:{" "}
                        <span className="font-mono text-slate-300">
                          {activeCard.period_low_rating ?? "—"} –{" "}
                          {activeCard.period_peak_rating ?? "—"}
                        </span>
                      </p>
                    </div>

                    <div className="flex items-center gap-2">
                      <div className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700 text-xs">
                        <button
                          onClick={() => setDrillChartMode("daily")}
                          className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                            drillChartMode === "daily"
                              ? "bg-emerald-600 text-white"
                              : "text-slate-300 hover:text-white"
                          }`}
                        >
                          Daily Closing Rating
                        </button>
                        <button
                          onClick={() => setDrillChartMode("games")}
                          className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                            drillChartMode === "games"
                              ? "bg-emerald-600 text-white"
                              : "text-slate-300 hover:text-white"
                          }`}
                        >
                          Last {drillGames} Games
                        </button>
                      </div>
                      {drillChartMode === "games" && (
                        <GameCountToggle value={drillGames} onChange={setDrillGames} />
                      )}
                    </div>
                  </div>

                  {/* Streaks & Period Change Metrics */}
                  <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <div className="text-slate-400">Period Net Change</div>
                      <div
                        className={`text-xl font-bold font-mono mt-0.5 ${
                          delta > 0
                            ? "text-emerald-400"
                            : delta < 0
                            ? "text-rose-400"
                            : "text-slate-200"
                        }`}
                      >
                        {delta > 0 ? `+${delta}` : delta}
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        {activeCard.period_games} games played
                      </div>
                    </div>

                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <div className="text-slate-400">Longest Win Streak</div>
                      <div className="text-xl font-bold font-mono text-emerald-400 mt-0.5">
                        {activeCard.longest_win_streak} wins
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        In selected period
                      </div>
                    </div>

                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <div className="text-slate-400">Longest Loss Streak</div>
                      <div className="text-xl font-bold font-mono text-rose-400 mt-0.5">
                        {activeCard.longest_loss_streak} losses
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        In selected period
                      </div>
                    </div>

                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <div className="text-slate-400">Current Active Streak</div>
                      <div
                        className={`text-xl font-bold font-mono mt-0.5 ${
                          activeCard.current_streak_type === "win"
                            ? "text-emerald-400"
                            : activeCard.current_streak_type === "loss"
                            ? "text-rose-400"
                            : "text-slate-300"
                        }`}
                      >
                        {activeCard.current_streak_count > 0
                          ? `${activeCard.current_streak_count}${
                              activeCard.current_streak_type === "win" ? "W" : "L"
                            }`
                          : "0 (Draw)"}
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        Latest streak
                      </div>
                    </div>

                    <div className="bg-slate-900 border border-slate-800 rounded-lg p-3">
                      <div className="text-slate-400">Period Win Rate & Acc</div>
                      <div className="text-xl font-bold font-mono text-sky-400 mt-0.5">
                        {activeCard.period_win_rate}%
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        Avg Acc: {activeCard.period_avg_acc ?? "—"}%
                      </div>
                    </div>
                  </div>

                  {/* Drill-down Rating Line Chart */}
                  {drillData.length > 0 ? (
                    <ResponsiveContainer width="100%" height={chartH(210)}>
                      <ComposedChart
                        data={drillData}
                        onClick={(e) => {
                          const gid = e?.activePayload?.[0]?.payload?.game_id;
                          if (gid) setSelectedGameId(gid);
                        }}
                      >
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis
                          dataKey={drillChartMode === "daily" ? "date" : "label"}
                          stroke="#94a3b8"
                          fontSize={11}
                        />
                        <YAxis domain={["auto", "auto"]} stroke="#38bdf8" fontSize={11} />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: "#0f172a",
                            borderColor: "#334155",
                            fontSize: "12px",
                          }}
                          labelFormatter={(label, payload) => {
                            const row = payload?.[0]?.payload;
                            if (!row) return label;
                            if (row.game_id) {
                              return `${row.full_date} · ${row.result?.toUpperCase()} (${
                                row.opening_name || ""
                              })`;
                            }
                            return `${row.date} (${row.games} games: ${row.wins}W / ${row.draws}D / ${row.losses}L)`;
                          }}
                        />
                        <Area
                          type="monotone"
                          dataKey="rating"
                          name={
                            drillChartMode === "daily"
                              ? "Day Closing Rating"
                              : "Game Rating"
                          }
                          stroke="#38bdf8"
                          fill="#38bdf822"
                          strokeWidth={2.5}
                          dot={drillChartMode === "games" ? { r: 2.5, fill: "#38bdf8" } : false}
                          activeDot={{ r: 5 }}
                        />
                      </ComposedChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="py-10 text-center text-xs text-slate-500">
                      No rated games in this time control for the selected date range.
                    </div>
                  )}

                  <div className="pt-2 border-t border-slate-800/80">
                    {/* Time-Control Scoped Charts & Brilliant Sacrifices Hub */}
        <section className="bg-slate-900/60 border border-slate-800 rounded-2xl p-5 space-y-6">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
            <div>
              <h2 className="text-lg font-bold text-slate-100">
                Performance Charts & Brilliant Sacrifices
              </h2>
              <p className="text-xs text-slate-400">
                Scoped to a single time control so ratings and trends stay meaningful · Openings & Games Explorer filter independently below
              </p>
            </div>

                      </div>

          {/* Row 1: Accuracy & Closing Rating Trend + Move Quality by Phase */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                <div>
                  <h3 className="text-base font-semibold text-slate-200">
                    Accuracy & Closing Rating ({activeCard.time_class.toUpperCase()} ·{" "}
                    {trend_granularity === "game"
                      ? "Game-by-Game"
                      : trend_granularity === "day"
                      ? "Daily"
                      : "Weekly"}
                    )
                  </h3>
                  {trend_granularity === "game" && (
                    <p className="text-[11px] text-slate-400">
                      Last {data?.trend_games ?? trendGames} matching games (ignores the date range) · Click any point to replay
                    </p>
                  )}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <ChartColorToggle
                    value={chartColors.trends || "all"}
                    onChange={(v) => setChartColor("trends", v)}
                    globalColor={filters.color}
                  />
                  <div className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700 text-xs">
                  <button
                    onClick={() => setTrendMode("auto")}
                    className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                      trendMode === "auto"
                        ? "bg-emerald-600 text-white"
                        : "text-slate-300 hover:text-white"
                    }`}
                  >
                    {trend_granularity === "day" ? "By Day" : "By Period"}
                  </button>
                  <button
                    onClick={() => setTrendMode("game")}
                    className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                      trendMode === "game"
                        ? "bg-emerald-600 text-white"
                        : "text-slate-300 hover:text-white"
                    }`}
                  >
                    Game-by-Game
                  </button>
                  </div>
                  {trendMode === "game" && (
                    <GameCountToggle value={trendGames} onChange={setTrendGames} />
                  )}
                </div>
              </div>

              <ResponsiveContainer width="100%" height={chartH(280)}>
                <ComposedChart
                  data={getChartSlice("trends").trends || []}
                  onClick={(e) => {
                    const clickedGameId = e?.activePayload?.[0]?.payload?.game_id;
                    if (clickedGameId) {
                      setSelectedGameId(clickedGameId);
                    }
                  }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                  <YAxis yAxisId="left" domain={[40, 100]} stroke="#10b981" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={["auto", "auto"]} stroke="#94a3b8" fontSize={12} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    labelFormatter={(label, payload) => {
                      const row = payload?.[0]?.payload;
                      if (!row) return label;
                      if (row.game_id) {
                        return `${row.full_date} · ${row.result?.toUpperCase()} (${row.opening_name || ""})`;
                      }
                      return `${row.full_date} (${row.games} games · Closing Rating)`;
                    }}
                  />
                  <Legend />
                  <Area
                    yAxisId="left"
                    type="monotone"
                    dataKey="accuracy"
                    name="My Accuracy %"
                    fill="#10b98133"
                    stroke="#10b981"
                    strokeWidth={2}
                    dot={trend_granularity === "game" ? { r: 2.5, fill: "#10b981" } : false}
                    activeDot={{ r: 5 }}
                  />
                  <Line
                    yAxisId="left"
                    type="monotone"
                    dataKey="opp_accuracy"
                    name="Opponent Accuracy %"
                    stroke="#f43f5e"
                    strokeWidth={2}
                    dot={false}
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="rating"
                    name="Closing Rating"
                    stroke="#38bdf8"
                    strokeDasharray="4 4"
                    strokeWidth={1.5}
                    dot={trend_granularity === "game" ? { r: 2, fill: "#38bdf8" } : false}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </div>

            <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
                <h3 className="text-base font-semibold text-slate-200">
                  Move Quality by Game Phase (%)
                </h3>
                <div className="flex flex-wrap items-center gap-2">
                  <ChartColorToggle
                    value={chartColors.move_quality || "all"}
                    onChange={(v) => setChartColor("move_quality", v)}
                    globalColor={filters.color}
                  />
                  <div className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700 text-xs">
                  <button
                    onClick={() => setMoveQualitySide("me")}
                    className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                      moveQualitySide === "me"
                        ? "bg-emerald-600 text-white"
                        : "text-slate-300 hover:text-white"
                    }`}
                  >
                    My Moves
                  </button>
                  <button
                    onClick={() => setMoveQualitySide("opp")}
                    className={`px-2.5 py-1 rounded-md font-medium transition cursor-pointer ${
                      moveQualitySide === "opp"
                        ? "bg-emerald-600 text-white"
                        : "text-slate-300 hover:text-white"
                    }`}
                  >
                    Opponent Moves
                  </button>
                  </div>
                </div>
              </div>

              <ResponsiveContainer width="100%" height={chartH(280)}>
                <BarChart
                  data={
                    moveQualitySide === "me"
                      ? getChartSlice("move_quality").move_quality || []
                      : getChartSlice("move_quality").opp_move_quality || []
                  }
                  layout="vertical"
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis type="number" domain={[0, 100]} stroke="#94a3b8" fontSize={12} />
                  <YAxis type="category" dataKey="phase" stroke="#94a3b8" fontSize={12} width={90} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                  <Legend />
                  <Bar dataKey="brilliant" stackId="a" name="Brilliant" fill="#22d3ee" />
                  <Bar dataKey="great" stackId="a" name="Great" fill="#3b82f6" />
                  <Bar dataKey="best" stackId="a" name="Best" fill="#10b981" />
                  <Bar dataKey="good" stackId="a" name="Good" fill="#38bdf8" />
                  <Bar dataKey="inaccuracy" stackId="a" name="Inaccuracy" fill="#facc15" />
                  <Bar dataKey="miss" stackId="a" name="Miss" fill="#ec4899" />
                  <Bar dataKey="mistake" stackId="a" name="Mistake" fill="#fb923c" />
                  <Bar dataKey="blunder" stackId="a" name="Blunder" fill="#ef4444" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Brilliant Sacrifices Tracker */}
          {(() => {
            const sacList = getChartSlice("brilliant_sacrifices").brilliant_sacrifices || [];
            const pageSize = 10;
            const totalPages = Math.max(1, Math.ceil(sacList.length / pageSize));
            const safePage = Math.min(brilliantPage, totalPages - 1);
            const pagedSacs = sacList.slice(safePage * pageSize, (safePage + 1) * pageSize);

            return (
          <ChartCard
            title={`Brilliant Sacrifices (${sacList.length} found · Click any row to replay)`}
            headerRight={
              <ChartColorToggle
                value={chartColors.brilliant_sacrifices || "all"}
                onChange={(v) => setChartColor("brilliant_sacrifices", v)}
                globalColor={filters.color}
              />
            }
          >
            {sacList.length === 0 ? (
              <p className="text-sm text-slate-500 py-4 text-center">
                No brilliant sacrifice moves detected for this filter selection yet.
              </p>
            ) : (
              <div className="space-y-3">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="text-[11px] uppercase text-slate-400 border-b border-slate-800">
                      <tr>
                        <th className="py-2 px-2">Move</th>
                        <th className="py-2 px-2">Phase</th>
                        <th className="py-2 px-2">Opening</th>
                        <th className="py-2 px-2">Opponent</th>
                        <th className="py-2 px-2">Time</th>
                        <th className="py-2 px-2 text-right">Win % Drop</th>
                        <th className="py-2 px-2">Result</th>
                        <th className="py-2 px-2 text-right">Date</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {pagedSacs.map((sac, i) => (
                        <tr
                          key={`${sac.game_id}-${sac.ply}-${safePage}-${i}`}
                          onClick={() => setSelectedGameId(sac.game_id)}
                          className="hover:bg-slate-800/70 transition cursor-pointer"
                        >
                          <td className="py-2.5 px-2 whitespace-nowrap">
                            <span className="px-2 py-0.5 text-[11px] font-mono font-bold rounded bg-cyan-500/20 text-cyan-300 border border-cyan-400/40">
                              !! {sac.move_num}.{sac.player_color === "black" ? ".." : ""} {sac.move_san}
                            </span>
                          </td>
                          <td className="py-2.5 px-2 capitalize text-slate-300 whitespace-nowrap">
                            {sac.phase}
                          </td>
                          <td className="py-2.5 px-2 text-slate-200 max-w-[260px] truncate" title={sac.opening_name || ""}>
                            {sac.opening_name || "Unknown Opening"}
                          </td>
                          <td className="py-2.5 px-2 text-slate-300 whitespace-nowrap">
                            {sac.opponent_username ? (
                              <span>
                                {sac.opponent_username}{" "}
                                {sac.opponent_rating ? (
                                  <span className="text-slate-500 font-mono">({sac.opponent_rating})</span>
                                ) : null}
                              </span>
                            ) : (
                              <span className="text-slate-500 capitalize">{sac.player_color}</span>
                            )}
                          </td>
                          <td className="py-2.5 px-2 uppercase text-slate-400 font-mono text-[11px] whitespace-nowrap">
                            {sac.time_class || "—"}
                          </td>
                          <td className="py-2.5 px-2 text-right font-mono text-cyan-300 font-semibold whitespace-nowrap">
                            -{sac.win_pct_drop}%
                          </td>
                          <td className="py-2.5 px-2 whitespace-nowrap">
                            <span
                              className={`uppercase font-semibold text-[11px] ${
                                sac.result === "win"
                                  ? "text-emerald-400"
                                  : sac.result === "loss"
                                  ? "text-rose-400"
                                  : "text-slate-400"
                              }`}
                            >
                              {sac.result}
                            </span>
                          </td>
                          <td className="py-2.5 px-2 text-right font-mono text-slate-400 whitespace-nowrap">
                            {new Date(sac.played_at).toLocaleDateString()}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {sacList.length > pageSize && (
                  <div className="flex items-center justify-between pt-2 border-t border-slate-800/80 text-xs text-slate-400">
                    <span>
                      Showing {safePage * pageSize + 1}–{Math.min((safePage + 1) * pageSize, sacList.length)} of{" "}
                      {sacList.length} brilliant sacrifices
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        disabled={safePage === 0}
                        onClick={() => setBrilliantPage((p) => Math.max(0, p - 1))}
                        className="px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition"
                      >
                        Previous
                      </button>
                      <span className="font-mono text-slate-300">
                        Page {safePage + 1} of {totalPages}
                      </span>
                      <button
                        type="button"
                        disabled={safePage >= totalPages - 1}
                        onClick={() => setBrilliantPage((p) => Math.min(totalPages - 1, p + 1))}
                        className="px-2.5 py-1 rounded-md bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer transition"
                      >
                        Next
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </ChartCard>
            );
          })()}

          {/* Row 2: Why I Won & Why I Lost */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            {(() => {
              const localWinCauses = getChartSlice("win_causes").win_causes || [];
              const localTotalWins = localWinCauses.reduce((acc, r) => acc + r.count, 0) || 1;
              return (
            <ChartCard
              title="Why I Won (Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.win_causes || "all"}
                  onChange={(v) => setChartColor("win_causes", v)}
                  globalColor={filters.color}
                />
              }
            >
              <div className="space-y-2.5">
                {localWinCauses.length === 0 ? (
                  <p className="text-sm text-slate-500 py-8 text-center">
                    No wins in the selected filter range.
                  </p>
                ) : (
                  localWinCauses.map((wc) => {
                    const meta = WIN_CAUSE_META[wc.cause] || {
                      label: wc.cause,
                      color: "bg-slate-500",
                    };
                    const pct = Math.round((1000 * wc.count) / localTotalWins) / 10;
                    const isSelected = filters.win_cause === wc.cause;
                    return (
                      <div
                        key={wc.cause}
                        onClick={() => {
                          const next = isSelected ? "all" : wc.cause;
                          setFilters({ ...filters, win_cause: next, loss_cause: "all", termination: "all" });
                          if (next !== "all") setGameResultFilter("win");
                        }}
                        className={`p-2.5 rounded-xl border transition cursor-pointer ${
                          isSelected
                            ? "bg-slate-800 border-emerald-500"
                            : "bg-slate-800/50 border-slate-800 hover:bg-slate-800"
                        }`}
                      >
                        <div className="flex items-center justify-between text-xs mb-1.5">
                          <span className="font-medium text-slate-200">{meta.label}</span>
                          <span className="font-mono text-slate-300">
                            {wc.count} ({pct}%)
                          </span>
                        </div>
                        <div className="w-full h-2 bg-slate-900 rounded-full overflow-hidden">
                          <div className={`h-full ${meta.color}`} style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </ChartCard>
              );
            })()}

            {(() => {
              const localLossCauses = getChartSlice("loss_causes").loss_causes || [];
              const localTotalLosses = localLossCauses.reduce((acc, r) => acc + r.count, 0) || 1;
              return (
            <ChartCard
              title="Why I Lost (Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.loss_causes || "all"}
                  onChange={(v) => setChartColor("loss_causes", v)}
                  globalColor={filters.color}
                />
              }
            >
              <div className="space-y-2.5">
                {localLossCauses.length === 0 ? (
                  <p className="text-sm text-slate-500 py-8 text-center">
                    No losses in the selected filter range.
                  </p>
                ) : (
                  localLossCauses.map((lc) => {
                    const meta = LOSS_CAUSE_META[lc.cause] || {
                      label: lc.cause,
                      color: "bg-slate-500",
                    };
                    const pct = Math.round((1000 * lc.count) / localTotalLosses) / 10;
                    const isSelected = filters.loss_cause === lc.cause;
                    return (
                      <div
                        key={lc.cause}
                        onClick={() => {
                          const next = isSelected ? "all" : lc.cause;
                          setFilters({
                            ...filters,
                            loss_cause: next,
                            win_cause: "all",
                            win_termination: "all",
                            termination: DRAW_TERM_META[filters.termination] ? "all" : filters.termination,
                          });
                          if (next !== "all") setGameResultFilter("loss");
                        }}
                        className={`p-2.5 rounded-xl border transition cursor-pointer ${
                          isSelected
                            ? "bg-slate-800 border-emerald-500"
                            : "bg-slate-800/50 border-slate-800 hover:bg-slate-800"
                        }`}
                      >
                        <div className="flex items-center justify-between text-xs mb-1.5">
                          <span className="font-medium text-slate-200">{meta.label}</span>
                          <span className="font-mono text-slate-300">
                            {lc.count} ({pct}%)
                          </span>
                        </div>
                        <div className="w-full h-2 bg-slate-900 rounded-full overflow-hidden">
                          <div className={`h-full ${meta.color}`} style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    );
                  })
                )}
              </div>
            </ChartCard>
              );
            })()}
          </div>

          {/* Row 2A: How games ended - wins, losses and draws */}
          <div className="grid grid-cols-1 lg:grid-cols-3 short:grid-cols-3 gap-6 short:gap-3">
            <OutcomeCard
              title="Win Outcomes (Click to filter)"
              chartKey="win_terminations"
              rows={getChartSlice("win_terminations").win_terminations}
              meta={WIN_TERM_META}
              emptyText="No wins in the selected filter range."
              selected={filters.win_termination}
              onSelect={(method) => {
                const next = filters.win_termination === method ? "all" : method;
                setFilters({ ...filters, win_termination: next, loss_cause: "all", termination: "all" });
                if (next !== "all") setGameResultFilter("win");
              }}
              chartColors={chartColors}
              setChartColor={setChartColor}
              globalColor={filters.color}
            />
            <OutcomeCard
              title="Loss Outcomes (Click to filter)"
              chartKey="loss_terminations"
              rows={getChartSlice("loss_terminations").loss_terminations}
              meta={LOSS_TERM_META}
              emptyText="No losses in the selected filter range."
              selected={filters.termination}
              onSelect={(method) => selectTermination(filters.termination === method ? "all" : method)}
              chartColors={chartColors}
              setChartColor={setChartColor}
              globalColor={filters.color}
            />
            <OutcomeCard
              title="Draw Outcomes (Click to filter)"
              chartKey="draw_terminations"
              rows={getChartSlice("draw_terminations").draw_terminations}
              meta={DRAW_TERM_META}
              emptyText="No draws in the selected filter range."
              selected={filters.termination}
              onSelect={(method) => selectTermination(filters.termination === method ? "all" : method)}
              chartColors={chartColors}
              setChartColor={setChartColor}
              globalColor={filters.color}
            />
          </div>

          {/* Row 2B: Game Dynamics & Lead Trajectory Breakdown */}
          {(() => {
            const localFlows = getChartSlice("game_flows").game_flows || [];
            const localTotalFlows = localFlows.reduce((acc, r) => acc + r.count, 0) || 1;
            return (
          <ChartCard
            title="Game Dynamics & Lead Trajectory (Click to filter)"
            headerRight={
              <ChartColorToggle
                value={chartColors.game_flows || "all"}
                onChange={(v) => setChartColor("game_flows", v)}
                globalColor={filters.color}
              />
            }
          >
            {localFlows.length === 0 ? (
              <p className="text-sm text-slate-500 py-6 text-center">
                No analyzed games available for game dynamics breakdown.
              </p>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 short:grid-cols-2 lg:grid-cols-3 gap-3">
                {localFlows.map((gf) => {
                  const meta = GAME_FLOW_META[gf.flow] || {
                    label: gf.flow,
                    color: "bg-slate-500",
                  };
                  const pct = Math.round((1000 * gf.count) / localTotalFlows) / 10;
                  const isSelected = filters.game_flow === gf.flow;
                  return (
                    <div
                      key={gf.flow}
                      onClick={() =>
                        setFilters((prev) => ({
                          ...prev,
                          game_flow: isSelected ? "all" : gf.flow,
                        }))
                      }
                      className={`p-3 rounded-xl border transition cursor-pointer ${
                        isSelected
                          ? "bg-slate-800 border-emerald-500"
                          : "bg-slate-800/50 border-slate-800 hover:bg-slate-800"
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs mb-1">
                        <span className="font-semibold text-slate-200">{meta.label}</span>
                        <span className="font-mono text-slate-300">
                          {gf.count} ({pct}%)
                        </span>
                      </div>
                      <div className="w-full h-2 bg-slate-900 rounded-full overflow-hidden mb-1.5">
                        <div className={`h-full ${meta.color}`} style={{ width: `${pct}%` }} />
                      </div>
                      <div className="text-[11px] text-slate-400 font-mono">
                        {gf.wins}W · {gf.draws}D · {gf.losses}L
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </ChartCard>
            );
          })()}

          {/* Row 3A: 10% Accuracy Bucket Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            <ChartCard
              title="Games & Win Rate by My Accuracy (10% Buckets · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.my_acc_dist || "all"}
                  onChange={(v) => setChartColor("my_acc_dist", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <ComposedChart
                  data={getChartSlice("my_acc_dist").my_acc_dist || []}
                  onClick={(e) => {
                    const key = e?.activePayload?.[0]?.payload?.filter_key;
                    if (key) {
                      setFilters((prev) => ({
                        ...prev,
                        my_acc_bucket: prev.my_acc_bucket === key ? "all" : key,
                      }));
                    }
                  }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" fontSize={12} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    formatter={(value, name, props) => {
                      if (name === "Games") {
                        const { wins, draws, losses } = props.payload;
                        return [`${value} (${wins}W / ${draws}D / ${losses}L)`, name];
                      }
                      return [`${value}%`, name];
                    }}
                  />
                  <Legend />
                  <Bar
                    yAxisId="left"
                    dataKey="games"
                    name="Games"
                    fill="#0ea5e9"
                    radius={[4, 4, 0, 0]}
                    className="cursor-pointer"
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="win_pct"
                    name="My Win %"
                    stroke="#10b981"
                    strokeWidth={2.5}
                    dot={{ r: 3.5, fill: "#10b981" }}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Games & Win Rate by Opponent Accuracy (10% Buckets · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.opp_acc_dist || "all"}
                  onChange={(v) => setChartColor("opp_acc_dist", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <ComposedChart
                  data={getChartSlice("opp_acc_dist").opp_acc_dist || []}
                  onClick={(e) => {
                    const key = e?.activePayload?.[0]?.payload?.filter_key;
                    if (key) {
                      setFilters((prev) => ({
                        ...prev,
                        opp_acc_bucket: prev.opp_acc_bucket === key ? "all" : key,
                      }));
                    }
                  }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#f59e0b" fontSize={12} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    formatter={(value, name, props) => {
                      if (name === "Games") {
                        const { wins, draws, losses } = props.payload;
                        return [`${value} (${wins}W / ${draws}D / ${losses}L)`, name];
                      }
                      return [`${value}%`, name];
                    }}
                  />
                  <Legend />
                  <Bar
                    yAxisId="left"
                    dataKey="games"
                    name="Games"
                    fill="#6366f1"
                    radius={[4, 4, 0, 0]}
                    className="cursor-pointer"
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="win_pct"
                    name="My Win %"
                    stroke="#f59e0b"
                    strokeWidth={2.5}
                    dot={{ r: 3.5, fill: "#f59e0b" }}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          {/* Row 3B: Accuracy Differential Distribution & Performance by Time of Day */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            <ChartCard
              title="Win Rate by Accuracy Differential (Me - Opponent)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.acc_diff_dist || "all"}
                  onChange={(v) => setChartColor("acc_diff_dist", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <ComposedChart data={getChartSlice("acc_diff_dist").acc_diff_dist || []}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" fontSize={12} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                  <Legend />
                  <Bar yAxisId="left" dataKey="games" name="Games" fill="#334155" radius={[4, 4, 0, 0]} />
                  <Line yAxisId="right" type="monotone" dataKey="win_pct" name="Win %" stroke="#10b981" strokeWidth={2.5} />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Performance by Time of Day (UTC Hour)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.by_hour || "all"}
                  onChange={(v) => setChartColor("by_hour", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <ComposedChart data={getChartSlice("by_hour").by_hour || []}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="hour" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" fontSize={12} />
                  <Tooltip contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }} />
                  <Legend />
                  <Bar yAxisId="left" dataKey="games" name="Games Played" fill="#334155" radius={[4, 4, 0, 0]} />
                  <Line yAxisId="right" type="monotone" dataKey="win_pct" name="Win %" stroke="#f59e0b" strokeWidth={2} />
                  <Line yAxisId="right" type="monotone" dataKey="accuracy" name="Accuracy %" stroke="#10b981" strokeWidth={2} />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          {/* Row 3C: Game Length / Move Count Bucket Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            <ChartCard
              title="Win % & Loss % by Game Length (Move Buckets · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.move_count_rate || "all"}
                  onChange={(v) => setChartColor("move_count_rate", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <ComposedChart
                  data={getChartSlice("move_count_rate").move_count_dist || []}
                  onClick={(e) => {
                    const key = e?.activePayload?.[0]?.payload?.filter_key;
                    if (key) {
                      setFilters((prev) => ({
                        ...prev,
                        move_bucket: prev.move_bucket === key ? "all" : key,
                      }));
                    }
                  }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                  <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" fontSize={12} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    labelFormatter={(label) => `${label} moves`}
                    formatter={(value, name, props) => {
                      if (name === "Games") {
                        const { wins, draws, losses, avg_accuracy } = props.payload;
                        return [
                          `${value} (${wins}W / ${draws}D / ${losses}L · Acc ${avg_accuracy ?? "—"}%)`,
                          name,
                        ];
                      }
                      return [`${value}%`, name];
                    }}
                  />
                  <Legend />
                  <Bar
                    yAxisId="left"
                    dataKey="games"
                    name="Games"
                    fill="#334155"
                    radius={[4, 4, 0, 0]}
                    className="cursor-pointer"
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="win_pct"
                    name="Win %"
                    stroke="#10b981"
                    strokeWidth={2.5}
                    dot={{ r: 3.5, fill: "#10b981" }}
                  />
                  <Line
                    yAxisId="right"
                    type="monotone"
                    dataKey="loss_pct"
                    name="Loss %"
                    stroke="#f43f5e"
                    strokeWidth={2.5}
                    dot={{ r: 3.5, fill: "#f43f5e" }}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>

            <ChartCard
              title="Win / Draw / Loss Breakdown by Move Count Bucket (Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.move_count_wdl || "all"}
                  onChange={(v) => setChartColor("move_count_wdl", v)}
                  globalColor={filters.color}
                />
              }
            >
              <ResponsiveContainer width="100%" height={chartH(260)}>
                <BarChart
                  data={getChartSlice("move_count_wdl").move_count_dist || []}
                  onClick={(e) => {
                    const key = e?.activePayload?.[0]?.payload?.filter_key;
                    if (key) {
                      setFilters((prev) => ({
                        ...prev,
                        move_bucket: prev.move_bucket === key ? "all" : key,
                      }));
                    }
                  }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={12} />
                  <YAxis stroke="#94a3b8" fontSize={12} />
                  <Tooltip
                    contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                    labelFormatter={(label) => `${label} moves`}
                  />
                  <Legend />
                  <Bar dataKey="wins" stackId="wdl" name="Wins" fill="#10b981" className="cursor-pointer" />
                  <Bar dataKey="draws" stackId="wdl" name="Draws" fill="#94a3b8" className="cursor-pointer" />
                  <Bar dataKey="losses" stackId="wdl" name="Losses" fill="#f43f5e" radius={[4, 4, 0, 0]} className="cursor-pointer" />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
          </div>

          {/* Row 3D: Game Ending Phase & Endgame Entry State */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            {(() => {
              const localEndPhase = getChartSlice("end_phase_dist").end_phase_dist || [];
              return (
            <ChartCard
              title="Phase Where Game Ended (Opening / Middlegame / Endgame · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.end_phase_dist || "all"}
                  onChange={(v) => setChartColor("end_phase_dist", v)}
                  globalColor={filters.color}
                />
              }
            >
              {localEndPhase.length === 0 ? (
                <p className="text-sm text-slate-500 py-8 text-center">
                  No analyzed phase termination data for this filter.
                </p>
              ) : (
                <div className="space-y-4">
                  <ResponsiveContainer width="100%" height={chartH(200)}>
                    <BarChart
                      data={localEndPhase.map((r) => ({
                        ...r,
                        label: END_PHASE_META[r.phase]?.label || r.phase,
                      }))}
                      onClick={(e) => {
                        const key = e?.activePayload?.[0]?.payload?.phase;
                        if (key) {
                          setFilters((prev) => ({
                            ...prev,
                            end_phase: prev.end_phase === key ? "all" : key,
                          }));
                        }
                      }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis dataKey="label" stroke="#94a3b8" fontSize={12} />
                      <YAxis stroke="#94a3b8" fontSize={12} />
                      <Tooltip
                        contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                        formatter={(value, name, props) => {
                          const p = props.payload;
                          if (name === "Wins") return [`${value} (${p.win_pct}%)`, name];
                          if (name === "Draws") return [`${value} (${p.draw_pct}%)`, name];
                          if (name === "Losses") return [`${value} (${p.loss_pct}%)`, name];
                          return [value, name];
                        }}
                      />
                      <Legend />
                      <Bar dataKey="wins" stackId="wdl" name="Wins" fill="#10b981" className="cursor-pointer" />
                      <Bar dataKey="draws" stackId="wdl" name="Draws" fill="#94a3b8" className="cursor-pointer" />
                      <Bar dataKey="losses" stackId="wdl" name="Losses" fill="#f43f5e" radius={[4, 4, 0, 0]} className="cursor-pointer" />
                    </BarChart>
                  </ResponsiveContainer>

                  <div className="grid grid-cols-3 gap-2.5 text-xs">
                    {localEndPhase.map((row) => {
                      const meta = END_PHASE_META[row.phase] || { label: row.phase, badge: "" };
                      const isSel = filters.end_phase === row.phase;
                      return (
                        <button
                          key={row.phase}
                          type="button"
                          onClick={() =>
                            setFilters((prev) => ({
                              ...prev,
                              end_phase: prev.end_phase === row.phase ? "all" : row.phase,
                            }))
                          }
                          className={`text-left p-2.5 rounded-lg border transition cursor-pointer ${
                            isSel
                              ? "bg-emerald-950/50 border-emerald-500/60"
                              : "bg-slate-950/60 border-slate-800 hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1 mb-1">
                            <span className="font-semibold text-slate-200">{meta.label}</span>
                            <span className="font-mono text-slate-400">{row.games}</span>
                          </div>
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="text-emerald-400 font-semibold">{row.win_pct}% W</span>
                            <span className="text-slate-400">{row.draw_pct}% D</span>
                            <span className="text-rose-400">{row.loss_pct}% L</span>
                          </div>
                          {row.avg_accuracy != null && (
                            <div className="text-[10px] text-slate-400 mt-1 font-mono">
                              Avg Acc: {row.avg_accuracy}%
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </ChartCard>
              );
            })()}

            {(() => {
              const localEgEntry = getChartSlice("endgame_entry_dist").endgame_entry_dist || [];
              return (
            <ChartCard
              title="Endgame Conversion: Evaluation Entering Endgame (Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.endgame_entry_dist || "all"}
                  onChange={(v) => setChartColor("endgame_entry_dist", v)}
                  globalColor={filters.color}
                />
              }
            >
              {localEgEntry.length === 0 ? (
                <p className="text-sm text-slate-500 py-8 text-center">
                  No endgame transition data for this filter.
                </p>
              ) : (
                <div className="space-y-4">
                  <ResponsiveContainer width="100%" height={chartH(200)}>
                    <BarChart
                      data={localEgEntry.map((r) => ({
                        ...r,
                        label: ENDGAME_ENTRY_META[r.state]?.label || r.state,
                      }))}
                      onClick={(e) => {
                        const key = e?.activePayload?.[0]?.payload?.state;
                        if (key) {
                          setFilters((prev) => ({
                            ...prev,
                            endgame_entry: prev.endgame_entry === key ? "all" : key,
                          }));
                        }
                      }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis dataKey="label" stroke="#94a3b8" fontSize={12} />
                      <YAxis stroke="#94a3b8" fontSize={12} />
                      <Tooltip
                        contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                        formatter={(value, name, props) => {
                          const p = props.payload;
                          if (name === "Wins") return [`${value} (${p.win_pct}%)`, name];
                          if (name === "Draws") return [`${value} (${p.draw_pct}%)`, name];
                          if (name === "Losses") return [`${value} (${p.loss_pct}%)`, name];
                          return [value, name];
                        }}
                      />
                      <Legend />
                      <Bar dataKey="wins" stackId="wdl" name="Wins" fill="#10b981" className="cursor-pointer" />
                      <Bar dataKey="draws" stackId="wdl" name="Draws" fill="#94a3b8" className="cursor-pointer" />
                      <Bar dataKey="losses" stackId="wdl" name="Losses" fill="#f43f5e" radius={[4, 4, 0, 0]} className="cursor-pointer" />
                    </BarChart>
                  </ResponsiveContainer>

                  <div className="grid grid-cols-3 gap-2.5 text-xs">
                    {localEgEntry.map((row) => {
                      const meta = ENDGAME_ENTRY_META[row.state] || { label: row.state, badge: "" };
                      const isSel = filters.endgame_entry === row.state;
                      return (
                        <button
                          key={row.state}
                          type="button"
                          onClick={() =>
                            setFilters((prev) => ({
                              ...prev,
                              endgame_entry: prev.endgame_entry === row.state ? "all" : row.state,
                            }))
                          }
                          className={`text-left p-2.5 rounded-lg border transition cursor-pointer ${
                            isSel
                              ? "bg-emerald-950/50 border-emerald-500/60"
                              : "bg-slate-950/60 border-slate-800 hover:border-slate-700"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-1 mb-1">
                            <span className="font-semibold text-slate-200 truncate">{meta.label}</span>
                            <span className="font-mono text-slate-400 shrink-0">{row.games}</span>
                          </div>
                          <div className="flex items-center justify-between text-[11px]">
                            <span className="text-emerald-400 font-semibold">{row.win_pct}% W</span>
                            <span className="text-slate-400">{row.draw_pct}% D</span>
                            <span className="text-rose-400">{row.loss_pct}% L</span>
                          </div>
                          {row.avg_accuracy != null && (
                            <div className="text-[10px] text-slate-400 mt-1 font-mono">
                              Avg Acc: {row.avg_accuracy}%
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </ChartCard>
              );
            })()}
          </div>

          {/* Row 3E: Win/Loss Rate by Opponent Rating Bucket (in 100s) */}
          <div className="grid grid-cols-1 lg:grid-cols-2 short:grid-cols-2 gap-6 short:gap-3">
            {(() => {
              const localOppRatingRate = getChartSlice("opp_rating_rate").opp_rating_dist || [];
              return (
            <ChartCard
              title="Win % & Loss % by Opponent Rating (100-pt Buckets · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.opp_rating_rate || "all"}
                  onChange={(v) => setChartColor("opp_rating_rate", v)}
                  globalColor={filters.color}
                />
              }
            >
              {localOppRatingRate.length === 0 ? (
                <p className="text-sm text-slate-500 py-8 text-center">
                  No opponent rating data for this filter.
                </p>
              ) : (
                <ResponsiveContainer width="100%" height={chartH(260)}>
                  <ComposedChart
                    data={localOppRatingRate}
                    onClick={(e) => {
                      const key = e?.activePayload?.[0]?.payload?.filter_key;
                      if (key) {
                        setFilters((prev) => ({
                          ...prev,
                          opp_rating_bucket: prev.opp_rating_bucket === key ? "all" : key,
                        }));
                      }
                    }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={11} />
                    <YAxis yAxisId="left" stroke="#94a3b8" fontSize={12} />
                    <YAxis yAxisId="right" orientation="right" domain={[0, 100]} stroke="#10b981" fontSize={12} />
                    <Tooltip
                      contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                      labelFormatter={(label) => `Opponent Rating: ${label}`}
                      formatter={(value, name, props) => {
                        if (name === "Games") {
                          const { wins, draws, losses, avg_accuracy } = props.payload;
                          return [
                            `${value} (${wins}W / ${draws}D / ${losses}L · Acc ${avg_accuracy ?? "—"}%)`,
                            name,
                          ];
                        }
                        return [`${value}%`, name];
                      }}
                    />
                    <Legend />
                    <Bar
                      yAxisId="left"
                      dataKey="games"
                      name="Games"
                      fill="#334155"
                      radius={[4, 4, 0, 0]}
                      className="cursor-pointer"
                    />
                    <Line
                      yAxisId="right"
                      type="monotone"
                      dataKey="win_pct"
                      name="Win %"
                      stroke="#10b981"
                      strokeWidth={2.5}
                      dot={{ r: 3.5, fill: "#10b981" }}
                    />
                    <Line
                      yAxisId="right"
                      type="monotone"
                      dataKey="loss_pct"
                      name="Loss %"
                      stroke="#f43f5e"
                      strokeWidth={2.5}
                      dot={{ r: 3.5, fill: "#f43f5e" }}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              )}
            </ChartCard>
              );
            })()}

            {(() => {
              const localOppRatingWdl = getChartSlice("opp_rating_wdl").opp_rating_dist || [];
              return (
            <ChartCard
              title="Win / Draw / Loss Breakdown by Opponent Rating (100-pt Buckets · Click to filter)"
              headerRight={
                <ChartColorToggle
                  value={chartColors.opp_rating_wdl || "all"}
                  onChange={(v) => setChartColor("opp_rating_wdl", v)}
                  globalColor={filters.color}
                />
              }
            >
              {localOppRatingWdl.length === 0 ? (
                <p className="text-sm text-slate-500 py-8 text-center">
                  No opponent rating data for this filter.
                </p>
              ) : (
                <ResponsiveContainer width="100%" height={chartH(260)}>
                  <BarChart
                    data={localOppRatingWdl}
                    onClick={(e) => {
                      const key = e?.activePayload?.[0]?.payload?.filter_key;
                      if (key) {
                        setFilters((prev) => ({
                          ...prev,
                          opp_rating_bucket: prev.opp_rating_bucket === key ? "all" : key,
                        }));
                      }
                    }}
                  >
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="bucket" stroke="#94a3b8" fontSize={11} />
                    <YAxis stroke="#94a3b8" fontSize={12} />
                    <Tooltip
                      contentStyle={{ backgroundColor: "#0f172a", borderColor: "#334155" }}
                      labelFormatter={(label) => `Opponent Rating: ${label}`}
                      formatter={(value, name, props) => {
                        const p = props.payload;
                        if (name === "Wins") return [`${value} (${p.win_pct}%)`, name];
                        if (name === "Draws") return [`${value} (${p.draw_pct}%)`, name];
                        if (name === "Losses") return [`${value} (${p.loss_pct}%)`, name];
                        return [value, name];
                      }}
                    />
                    <Legend />
                    <Bar dataKey="wins" stackId="wdl" name="Wins" fill="#10b981" className="cursor-pointer" />
                    <Bar dataKey="draws" stackId="wdl" name="Draws" fill="#94a3b8" className="cursor-pointer" />
                    <Bar dataKey="losses" stackId="wdl" name="Losses" fill="#f43f5e" radius={[4, 4, 0, 0]} className="cursor-pointer" />
                  </BarChart>
                </ResponsiveContainer>
              )}
            </ChartCard>
              );
            })()}
          </div>
        </section>
                  </div>
                </div>
              );
            })()}
          </section>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <KpiCard
            icon={<Activity className="w-5 h-5 text-sky-400" />}
            label="Total Games"
            value={summary?.total_games ?? 0}
            sub={`${summary?.analyzed_games ?? 0} analyzed · Avg ${summary?.avg_moves ?? "—"} moves`}
          />
          <KpiCard
            icon={<Target className="w-5 h-5 text-emerald-400" />}
            label={`My Avg Accuracy (${filters.accuracy_scale === "lichess" ? "Lichess" : "CAPS2"})`}
            value={`${summary?.avg_accuracy ?? 0}%`}
            sub={`Opp: ${summary?.avg_opp_accuracy ?? "—"}% · ${
              filters.accuracy_scale === "lichess" ? "Lichess Win% scale" : "Chess.com CAPS2 scale"
            }`}
          />
          <KpiCard
            icon={<Scale className="w-5 h-5 text-indigo-400" />}
            label="Accuracy Differential"
            value={
              avgDiff != null
                ? `${avgDiff > 0 ? "+" : ""}${avgDiff}%`
                : "—"
            }
            sub="Your accuracy minus opponent's"
          />
          <KpiCard
            icon={<Trophy className="w-5 h-5 text-amber-400" />}
            label="Win / Draw / Loss"
            value={`${summary?.win_rate ?? 0}% W`}
            sub={`${summary?.draw_rate ?? 0}% D · ${summary?.loss_rate ?? 0}% L`}
          />
        </div>

        <AICoach focus="openings" filters={Object.fromEntries(buildQueryParams().entries())} />

        {/* Opening Accuracy, Book Moves Before Deviation & Left Book First */}
        {(() => {
          const localOpAnalytics = getChartSlice("opening_analytics").opening_analytics || opening_analytics;
          return (
        <ChartCard
          title="Opening Accuracy & Book Deviation Analytics"
          headerRight={
            <ChartColorToggle
              value={chartColors.opening_analytics || "all"}
              onChange={(v) => setChartColor("opening_analytics", v)}
              globalColor={filters.color}
            />
          }
        >
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4 pb-3 border-b border-slate-800/80">
            <div className="text-xs text-slate-400">
              Select an <span className="text-slate-200 font-medium">Opening Family</span> first, then narrow down to a specific <span className="text-slate-200 font-medium">Variation</span>.
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                value={filters.opening_family}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_family: e.target.value,
                    opening_name: "all",
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-200 focus:outline-none"
                aria-label="Opening Analysis Family"
              >
                <option value="all">All Opening Families</option>
                {openingHierarchy.map((fam) => (
                  <option key={fam.family} value={fam.family}>
                    {fam.family} ({fam.games})
                  </option>
                ))}
              </select>

              <select
                value={filters.opening_name}
                disabled={!selectedFamilyObj}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_name: e.target.value,
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-1.5 text-slate-200 max-w-[280px] focus:outline-none disabled:opacity-45 disabled:cursor-not-allowed"
                aria-label="Opening Analysis Variation"
              >
                <option value="all">
                  {selectedFamilyObj
                    ? `All ${selectedFamilyObj.family} Variations (${selectedFamilyObj.variations.length})`
                    : "Select a family first..."}
                </option>
                {selectedFamilyObj &&
                  selectedFamilyObj.variations.map((v) => (
                    <option key={v.opening_name} value={v.opening_name}>
                      {v.eco_code ? `[${v.eco_code}] ` : ""}
                      {v.opening_name} ({v.games})
                    </option>
                  ))}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 short:grid-cols-3 gap-4 mb-4">
            <div className="bg-slate-800/60 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400 uppercase tracking-wider">Opening Move Accuracy</div>
              <div className="text-2xl font-bold text-sky-400 mt-1">
                {localOpAnalytics?.avg_opening_accuracy != null
                  ? `${localOpAnalytics.avg_opening_accuracy}%`
                  : "—"}
              </div>
              <div className="text-xs text-slate-500 mt-0.5">Avg accuracy on opening-phase moves</div>
            </div>

            <div className="bg-slate-800/60 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400 uppercase tracking-wider">Book Moves Before Deviation</div>
              <div className="text-2xl font-bold text-emerald-400 mt-1">
                {localOpAnalytics?.avg_book_moves_before_dev != null
                  ? `${localOpAnalytics.avg_book_moves_before_dev}`
                  : "—"}
              </div>
              <div className="text-xs text-slate-500 mt-0.5">Avg book moves played by you before first deviation</div>
            </div>

            <div className="bg-slate-800/60 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400 uppercase tracking-wider">Who Left Book First</div>
              <div className="flex flex-wrap gap-2 mt-2 text-xs font-mono">
                {(localOpAnalytics?.by_left_book || [])
                  .filter((r) => r.who_left_first !== "unknown")
                  .map((r) => (
                    <span
                      key={r.who_left_first}
                      className="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-slate-200"
                    >
                      {r.who_left_first === "me"
                        ? "Me"
                        : r.who_left_first === "opponent"
                        ? "Opponent"
                        : "Neither"}
                      : {r.games} ({r.win_pct}% W)
                    </span>
                  ))}
              </div>
            </div>
          </div>
        </ChartCard>
          );
        })()}

        {/* Row 4: Opening repertoire by family: all families, sortable, W/D/L %, variant drill-down */}
        <OpeningFamiliesTable openings={openings} filters={filters} setFilters={setFilters} />

        {/* Row 5: Common Mistakes & Blunders in the Opening by Family (with Variant Drill-Down) */}
        <ChartCard title="Common Mistakes & Blunders in the Opening (Click any row to filter exact games · Click Variants to drill down)">
          {!opening_mistakes || opening_mistakes.length === 0 ? (
            <p className="text-sm text-slate-500 py-6 text-center">
              No recurring opening inaccuracies, mistakes, or blunders found for this filter.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-3 px-2">Color</th>
                    <th className="py-3 px-2">Opening Family</th>
                    <th className="py-3 px-2">Your Move</th>
                    <th className="py-3 px-2">Severity</th>
                    <th className="py-3 px-2 text-right">Times Played</th>
                    <th className="py-3 px-2 text-right">Avg Win% Drop</th>
                    <th className="py-3 px-2 text-right">Game Loss %</th>
                    <th className="py-3 px-2 text-right">Variants</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {opening_mistakes.map((m, idx) => {
                    const famName = m.opening_family;
                    const isMistakeRowSel =
                      filters.opening_family === famName &&
                      filters.opening_name === "all" &&
                      filters.mistake_move_num === m.move_num &&
                      filters.mistake_move_san === m.move_san &&
                      filters.mistake_classification === m.classification;
                    const mKey = `${famName}__${m.move_num}__${m.move_san}__${m.classification}__${idx}`;
                    const isExpanded = expandedMistakeKey === mKey;
                    const variants = m.variants || [];

                    return (
                      <React.Fragment key={mKey}>
                        <tr
                          onClick={() => {
                            if (isMistakeRowSel) {
                              setFilters({
                                ...filters,
                                opening_family: "all",
                                opening_name: "all",
                                eco_code: "",
                                mistake_move_num: null,
                                mistake_move_san: "",
                                mistake_classification: "all",
                              });
                            } else {
                              setFilters({
                                ...filters,
                                color: m.player_color || filters.color,
                                opening_family: famName,
                                opening_name: "all",
                                eco_code: "",
                                mistake_move_num: m.move_num,
                                mistake_move_san: m.move_san,
                                mistake_classification: m.classification,
                              });
                            }
                          }}
                          className={`cursor-pointer transition ${
                            isMistakeRowSel ? "bg-rose-950/50" : "hover:bg-slate-800/50"
                          }`}
                        >
                          <td className="py-2.5 px-2">
                            <span
                              className={`inline-block w-3.5 h-3.5 rounded-sm border ${
                                m.player_color === "white"
                                  ? "bg-slate-100 border-slate-400"
                                  : "bg-slate-900 border-slate-500"
                              }`}
                            />
                          </td>
                          <td className="py-2.5 px-2 font-semibold text-slate-200">
                            {famName}
                          </td>
                          <td className="py-2.5 px-2 font-mono font-bold text-slate-100">
                            {m.move_num}.{m.player_color === "black" ? ".." : ""} {m.move_san}
                          </td>
                          <td className="py-2.5 px-2">
                            <span
                              className={`px-2 py-0.5 text-xs rounded border capitalize font-medium ${
                                MISTAKE_BADGES[m.classification] || ""
                              }`}
                            >
                              {m.classification}
                            </span>
                          </td>
                          <td className="py-2.5 px-2 text-right font-semibold text-slate-200">
                            {m.occurrences}×
                          </td>
                          <td className="py-2.5 px-2 text-right font-mono text-rose-400">
                            -{m.avg_win_drop}%
                          </td>
                          <td className="py-2.5 px-2 text-right text-slate-300">
                            {m.loss_pct}%
                          </td>
                          <td className="py-2.5 px-2 text-right">
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                setExpandedMistakeKey(isExpanded ? null : mKey);
                              }}
                              className={`inline-flex items-center gap-1 text-xs px-2 py-1 rounded border transition cursor-pointer ${
                                isExpanded
                                  ? "bg-emerald-600/25 border-emerald-500/50 text-emerald-300"
                                  : "bg-slate-800 border-slate-700 text-slate-300 hover:text-white"
                              }`}
                            >
                              {variants.length} {isExpanded ? "▲" : "▼"}
                            </button>
                          </td>
                        </tr>

                        {isExpanded && variants.length > 0 && (
                          <tr className="bg-slate-950/70">
                            <td colSpan={8} className="px-4 py-3">
                              <div className="text-[11px] uppercase tracking-wider text-slate-400 mb-2">
                                Sub-Variations for {famName} ({m.move_num}. {m.move_san})
                              </div>
                              <div className="divide-y divide-slate-800/70 border border-slate-800 rounded-lg overflow-hidden">
                                {variants.map((v, vIdx) => {
                                  const isVarSel =
                                    filters.opening_name === v.opening_name &&
                                    filters.mistake_move_num === m.move_num &&
                                    filters.mistake_move_san === m.move_san &&
                                    filters.mistake_classification === m.classification;
                                  return (
                                    <div
                                      key={`${v.opening_name}-${vIdx}`}
                                      onClick={(e) => {
                                        e.stopPropagation();
                                        if (isVarSel) {
                                          setFilters({
                                            ...filters,
                                            opening_family: "all",
                                            opening_name: "all",
                                            eco_code: "",
                                            mistake_move_num: null,
                                            mistake_move_san: "",
                                            mistake_classification: "all",
                                          });
                                        } else {
                                          setFilters({
                                            ...filters,
                                            color: m.player_color || filters.color,
                                            opening_family: famName,
                                            opening_name: v.opening_name,
                                            eco_code: "",
                                            mistake_move_num: m.move_num,
                                            mistake_move_san: m.move_san,
                                            mistake_classification: m.classification,
                                          });
                                        }
                                      }}
                                      className={`flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs cursor-pointer transition ${
                                        isVarSel
                                          ? "bg-emerald-950/60 text-emerald-300"
                                          : "hover:bg-slate-800/60 text-slate-200"
                                      }`}
                                    >
                                      <div className="flex items-center gap-2 min-w-0">
                                        {v.eco_code && (
                                          <span className="font-mono text-[11px] text-slate-400 shrink-0">
                                            [{v.eco_code}]
                                          </span>
                                        )}
                                        <span className="font-medium truncate">{v.opening_name}</span>
                                      </div>
                                      <div className="flex items-center gap-4 font-mono shrink-0">
                                        <span className="text-slate-200 font-semibold">
                                          {v.occurrences}×
                                        </span>
                                        <span className="text-rose-400">
                                          -{v.avg_win_drop}% drop
                                        </span>
                                        <span className="text-slate-400">
                                          {v.loss_pct}% loss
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
          )}
        </ChartCard>

        {/* Time Management: move times, time per move quality, time-pressure blunders */}
        <AICoach focus="time" filters={Object.fromEntries(buildQueryParams().entries())} />
        <TimeInsights queryString={buildQueryParams().toString()} onOpenGame={setSelectedGameId} />

        {/* Sessions & streaks: fatigue through a session, tilt after losses, mini breaks */}
        <AICoach focus="sessions" filters={Object.fromEntries(buildQueryParams().entries())} />
        <SessionInsights queryString={buildQueryParams().toString()} onOpenGame={setSelectedGameId} />

        {/* Row 6: Game Explorer & Drilldown Table */}
        <ChartCard title={`Games Explorer (${gamesList.total} matching games)`}>
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <div className="flex items-center gap-2">
              {["all", "win", "loss", "draw"].map((res) => (
                <button
                  key={res}
                  onClick={() => setGameResultFilter(res)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-lg capitalize cursor-pointer transition ${
                    gameResultFilter === res
                      ? "bg-slate-700 text-white"
                      : "bg-slate-800/60 text-slate-400 hover:text-slate-200"
                  }`}
                >
                  {res === "all" ? "All Results" : res}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                value={filters.opening_family}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_family: e.target.value,
                    opening_name: "all",
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 text-xs rounded-lg px-2.5 py-2 text-slate-200 max-w-[220px] focus:outline-none"
              >
                <option value="all">All Opening Families</option>
                {openingHierarchy.map((fam) => (
                  <option key={fam.family} value={fam.family}>
                    {fam.family} ({fam.games})
                  </option>
                ))}
              </select>

              <select
                value={filters.opening_name}
                disabled={!selectedFamilyObj}
                onChange={(e) =>
                  setFilters({
                    ...filters,
                    opening_name: e.target.value,
                    eco_code: "",
                  })
                }
                className="bg-slate-800 border border-slate-700 text-xs rounded-lg px-2.5 py-2 text-slate-200 max-w-[270px] focus:outline-none disabled:opacity-45 disabled:cursor-not-allowed"
              >
                <option value="all">
                  {selectedFamilyObj
                    ? `All ${selectedFamilyObj.family} Variations`
                    : "Select a family first..."}
                </option>
                {selectedFamilyObj &&
                  selectedFamilyObj.variations.map((v) => (
                    <option key={v.opening_name} value={v.opening_name}>
                      {v.eco_code ? `[${v.eco_code}] ` : ""}
                      {v.opening_name} ({v.games})
                    </option>
                  ))}
              </select>
            </div>
          </div>

          {aiEnabled && (
            <div className="flex flex-wrap items-center gap-2 mb-3 text-xs">
              <span className={batchSel.length ? "text-violet-200" : "text-slate-500"}>
                {batchSel.length
                  ? `${batchSel.length}/${BATCH_MAX} selected`
                  : `Tick up to ${BATCH_MAX} games to review them together with Gemini`}
              </span>
              {batchSel.length > 0 && (
                <>
                  <GeminiButton small onClick={() => setBatchReview({ ids: batchSel, deep: false })}>
                    Review selected with Gemini
                  </GeminiButton>
                  {aiStatus?.deep_model && (
                    <button
                      onClick={() => setBatchReview({ ids: batchSel, deep: true })}
                      className="text-violet-300/80 hover:text-violet-100 px-2 py-1.5 cursor-pointer"
                    >
                      {DEEP_LABEL}
                    </button>
                  )}
                  <button
                    onClick={() => setChats({ startWith: batchSel })}
                    className="text-violet-300/80 hover:text-violet-100 px-2 py-1.5 cursor-pointer"
                  >
                    Chat about these
                  </button>
                  <PgnExportButton small gameIds={batchSel} title={`${batchSel.length} selected games`} />
                  <button
                    onClick={() => setBatchSel([])}
                    className="text-slate-500 hover:text-slate-300 px-2 py-1.5 cursor-pointer"
                  >
                    Clear
                  </button>
                </>
              )}
              <button
                onClick={() => setChats({ startWith: null })}
                className="ml-auto text-slate-400 hover:text-violet-200 px-2 py-1.5 cursor-pointer"
              >
                Saved Gemini chats
              </button>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-slate-400 border-b border-slate-800">
                <tr>
                  {aiEnabled && <th className="py-3 pl-2 pr-0 w-6" aria-label="Select for Gemini review" />}
                  <th className="py-3 px-2">Date</th>
                  <th className="py-3 px-2">Time</th>
                  <th className="py-3 px-2">Color</th>
                  <th className="py-3 px-2">Outcome & Cause</th>
                  <th className="py-3 px-2">Opening</th>
                  <th className="py-3 px-2 text-right">Moves</th>
                  <th className="py-3 px-2 text-right">Book Moves</th>
                  <th className="py-3 px-2">Left Book</th>
                  <th className="py-3 px-2 text-right">My Acc</th>
                  <th className="py-3 px-2 text-right">Opp Acc</th>
                  <th className="py-3 px-2 text-right">Diff</th>
                  <th className="py-3 px-2 text-right">View</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {gamesList.games?.map((g) => {
                  const lossMeta = g.loss_cause ? LOSS_CAUSE_META[g.loss_cause] : null;
                  const winMeta = g.win_cause ? WIN_CAUSE_META[g.win_cause] : null;
                  const winTermMeta = g.win_termination ? WIN_TERM_META[g.win_termination] : null;
                  const flowMeta = g.game_flow ? GAME_FLOW_META[g.game_flow] : null;
                  const endPhaseMeta = g.end_phase ? END_PHASE_META[g.end_phase] : null;
                  const egEntryMeta =
                    g.endgame_entry_state && g.endgame_entry_state !== "not_reached"
                      ? ENDGAME_ENTRY_META[g.endgame_entry_state]
                      : null;
                  return (
                    <tr
                      key={g.game_id}
                      onClick={() => setSelectedGameId(g.game_id)}
                      className={`hover:bg-slate-800/50 cursor-pointer transition ${
                        batchSel.includes(g.game_id) ? "bg-violet-500/10" : ""
                      }`}
                    >
                      {aiEnabled && (
                        <td className="py-2.5 pl-2 pr-0" onClick={(e) => e.stopPropagation()}>
                          <input
                            type="checkbox"
                            checked={batchSel.includes(g.game_id)}
                            disabled={!batchSel.includes(g.game_id) && batchSel.length >= BATCH_MAX}
                            onChange={() => toggleBatch(g.game_id)}
                            title={
                              !batchSel.includes(g.game_id) && batchSel.length >= BATCH_MAX
                                ? `At most ${BATCH_MAX} games per review`
                                : "Select for a combined Gemini review"
                            }
                            className="w-3.5 h-3.5 accent-violet-500 cursor-pointer disabled:cursor-not-allowed disabled:opacity-40"
                          />
                        </td>
                      )}
                      <td className="py-2.5 px-2 text-xs text-slate-300 whitespace-nowrap">
                        {new Date(g.played_at).toLocaleDateString()}
                      </td>
                      <td className="py-2.5 px-2 text-xs capitalize text-slate-400 whitespace-nowrap">
                        {g.time_class}
                        {g.rated === false && (
                          <span
                            title="Unrated game"
                            className="ml-1.5 normal-case text-[10px] px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30"
                          >
                            unrated
                          </span>
                        )}
                      </td>
                      <td className="py-2.5 px-2">
                        <span
                          className={`inline-block w-3.5 h-3.5 rounded-sm border ${
                            g.player_color === "white"
                              ? "bg-slate-100 border-slate-400"
                              : "bg-slate-900 border-slate-500"
                          }`}
                        />
                      </td>
                      <td className="py-2.5 px-2 whitespace-nowrap">
                        <div className="flex items-center gap-1.5">
                          <span
                            className={`px-2 py-0.5 text-xs rounded font-medium capitalize ${
                              g.result === "win"
                                ? "bg-emerald-500/20 text-emerald-400"
                                : g.result === "loss"
                                ? "bg-rose-500/20 text-rose-400"
                                : "bg-slate-700 text-slate-300"
                            }`}
                          >
                            {g.result === "win" && winTermMeta
                              ? `Win (${winTermMeta.label})`
                              : g.result === "loss" && LOSS_TERM_META[g.termination]
                              ? `Loss (${LOSS_TERM_META[g.termination].label})`
                              : g.result === "draw" && DRAW_TERM_META[g.termination]
                              ? `Draw (${DRAW_TERM_META[g.termination].label})`
                              : g.result}
                          </span>
                          {g.result === "win" && winMeta && (
                            <span
                              className={`px-1.5 py-0.5 text-[10px] rounded border ${winMeta.badge}`}
                            >
                              {winMeta.short}
                            </span>
                          )}
                          {g.result === "loss" && lossMeta && (
                            <span
                              className={`px-1.5 py-0.5 text-[10px] rounded border ${lossMeta.badge}`}
                            >
                              {lossMeta.short}
                            </span>
                          )}
                          {flowMeta && (
                            <span
                              className={`px-1.5 py-0.5 text-[10px] rounded border ${flowMeta.badge}`}
                            >
                              {flowMeta.short}
                            </span>
                          )}
                          {endPhaseMeta && (
                            <span
                              className={`px-1.5 py-0.5 text-[10px] rounded border ${endPhaseMeta.badge}`}
                            >
                              {endPhaseMeta.short}
                            </span>
                          )}
                          {egEntryMeta && (
                            <span
                              className={`px-1.5 py-0.5 text-[10px] rounded border ${egEntryMeta.badge}`}
                            >
                              {egEntryMeta.short}
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-2.5 px-2 text-slate-200 max-w-xs truncate">
                        <span className="font-mono text-xs text-slate-400 mr-1.5">
                          {g.eco_code}
                        </span>
                        {g.opening_name}
                      </td>
                      <td className="py-2.5 px-2 text-right font-mono text-xs text-slate-300">
                        {g.total_moves ?? "—"}
                      </td>
                      <td className="py-2.5 px-2 text-right font-mono text-xs text-emerald-400">
                        {g.my_book_moves ?? "—"}
                      </td>
                      <td className="py-2.5 px-2 text-xs whitespace-nowrap">
                        {g.left_book_first === "me" ? (
                          <span className="px-2 py-0.5 rounded bg-amber-500/20 text-amber-300 border border-amber-500/40">
                            Me
                          </span>
                        ) : g.left_book_first === "opponent" ? (
                          <span className="px-2 py-0.5 rounded bg-sky-500/20 text-sky-300 border border-sky-500/40">
                            Opponent
                          </span>
                        ) : g.left_book_first === "neither" ? (
                          <span className="px-2 py-0.5 rounded bg-slate-700/70 text-slate-300">
                            Neither
                          </span>
                        ) : (
                          <span className="text-slate-500">—</span>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right whitespace-nowrap">
                        <div className="font-medium text-sky-400">
                          {g.accuracy != null ? `${g.accuracy}%` : "—"}
                        </div>
                        {g.chesscom_accuracy != null && g.lichess_accuracy != null && (
                          <div className="text-[10px] font-mono text-slate-400">
                            {filters.accuracy_scale === "lichess"
                              ? `CAPS ${g.chesscom_accuracy}%`
                              : `Lich ${g.lichess_accuracy}%`}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right whitespace-nowrap">
                        <div className="font-medium text-slate-300">
                          {g.opp_accuracy != null ? `${g.opp_accuracy}%` : "—"}
                        </div>
                        {g.opp_chesscom_accuracy != null && g.opp_lichess_accuracy != null && (
                          <div className="text-[10px] font-mono text-slate-500">
                            {filters.accuracy_scale === "lichess"
                              ? `CAPS ${g.opp_chesscom_accuracy}%`
                              : `Lich ${g.opp_lichess_accuracy}%`}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right font-mono text-xs whitespace-nowrap">
                        <div
                          className={
                            g.acc_diff == null
                              ? "text-slate-500"
                              : g.acc_diff >= 0
                              ? "text-emerald-400"
                              : "text-rose-400"
                          }
                        >
                          {g.acc_diff != null
                            ? `${g.acc_diff > 0 ? "+" : ""}${g.acc_diff}%`
                            : "—"}
                        </div>
                        {g.chesscom_acc_diff != null && g.lichess_acc_diff != null && (
                          <div className="text-[10px] text-slate-500">
                            {filters.accuracy_scale === "lichess"
                              ? `CAPS ${g.chesscom_acc_diff > 0 ? "+" : ""}${g.chesscom_acc_diff}%`
                              : `Lich ${g.lichess_acc_diff > 0 ? "+" : ""}${g.lichess_acc_diff}%`}
                          </div>
                        )}
                      </td>
                      <td className="py-2.5 px-2 text-right">
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            setSelectedGameId(g.game_id);
                          }}
                          className="inline-flex items-center gap-1 bg-slate-800 hover:bg-emerald-600 text-slate-200 hover:text-white text-xs px-2.5 py-1 rounded transition cursor-pointer"
                        >
                          <Eye className="w-3.5 h-3.5" /> Replay
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="flex items-center justify-between mt-4 pt-3 border-t border-slate-800 text-xs text-slate-400">
            <span>
              Showing {gamesList.total === 0 ? 0 : pageOffset + 1}–
              {Math.min(pageOffset + 25, gamesList.total)} of {gamesList.total}
            </span>
            <div className="flex gap-2">
              <button
                disabled={pageOffset === 0 || gamesLoading}
                onClick={() => fetchGames(Math.max(0, pageOffset - 25))}
                className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 rounded disabled:opacity-40 cursor-pointer"
              >
                Previous
              </button>
              <button
                disabled={pageOffset + 25 >= gamesList.total || gamesLoading}
                onClick={() => fetchGames(pageOffset + 25)}
                className="px-3 py-1.5 bg-slate-800 hover:bg-slate-700 rounded disabled:opacity-40 cursor-pointer"
              >
                Next
              </button>
            </div>
          </div>
        </ChartCard>
      </div>

      {chats && (
        <ChatsModal
          startWith={chats.startWith}
          onClose={() => setChats(null)}
          onOpenGame={setSelectedGameId}
        />
      )}

      {batchReview && (
        <BatchReview
          gameIds={batchReview.ids}
          deep={batchReview.deep}
          onClose={() => setBatchReview(null)}
        />
      )}

      {/* Interactive Game Replay Modal */}
      {selectedGameId && (
        <GameModal
          gameId={selectedGameId}
          highlightMoveNum={filters.mistake_move_num}
          highlightMoveSan={filters.mistake_move_san}
          onClose={() => setSelectedGameId(null)}
        />
      )}
    </div>
  );
}

function GameCountToggle({ value, onChange }) {
  return (
    <div
      className="inline-flex rounded-lg bg-slate-800 p-0.5 border border-slate-700 text-xs"
      role="group"
      aria-label="Number of recent games"
      title="Show the last N games (ignores the date range)"
    >
      {GAME_COUNT_OPTIONS.map((n) => (
        <button
          key={n}
          type="button"
          onClick={() => onChange(n)}
          aria-pressed={value === n}
          className={`px-2 py-1 rounded-md font-medium transition cursor-pointer ${
            value === n ? "bg-sky-600 text-white" : "text-slate-300 hover:text-white"
          }`}
        >
          {n}
        </button>
      ))}
    </div>
  );
}

function KpiCard({ icon, label, value, sub }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-4 flex items-start justify-between">
      <div>
        <p className="text-xs text-slate-400 uppercase tracking-wider">{label}</p>
        <p className="text-2xl font-bold mt-1 text-slate-100">{value}</p>
        <p className="text-xs text-slate-500 mt-1">{sub}</p>
      </div>
      <div className="p-2 bg-slate-800 rounded-lg">{icon}</div>
    </div>
  );
}

function ChartColorToggle({ value = "all", onChange, globalColor = "all" }) {
  const locked = globalColor !== "all";
  return (
    <div
      className="inline-flex rounded-lg bg-slate-800/90 p-0.5 border border-slate-700 text-[11px] shrink-0"
      title={
        locked
          ? `Global color filter is set to ${globalColor.toUpperCase()}`
          : "Filter only this chart by piece color (resets when global filters change)"
      }
    >
      {[
        { key: "all", label: "All" },
        { key: "white", label: "White" },
        { key: "black", label: "Black" },
      ].map((opt) => {
        const active = locked ? globalColor === opt.key : value === opt.key;
        return (
          <button
            key={opt.key}
            type="button"
            disabled={locked}
            onClick={(e) => {
              e.stopPropagation();
              onChange(opt.key);
            }}
            className={`px-2 py-0.5 rounded-md font-medium transition ${
              locked ? "cursor-not-allowed opacity-65 " : "cursor-pointer "
            }${
              active
                ? "bg-emerald-600 text-white"
                : "text-slate-300 hover:text-white"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}

// Clickable bar list of how games ended (win, loss or draw methods).
function OutcomeCard({ title, chartKey, rows, meta, emptyText, selected, onSelect, chartColors, setChartColor, globalColor }) {
  const list = rows || [];
  const total = list.reduce((acc, r) => acc + r.count, 0) || 1;
  return (
    <ChartCard
      title={title}
      headerRight={
        <ChartColorToggle
          value={chartColors[chartKey] || "all"}
          onChange={(v) => setChartColor(chartKey, v)}
          globalColor={globalColor}
        />
      }
    >
      <div className="space-y-2.5">
        {list.length === 0 ? (
          <p className="text-sm text-slate-500 py-8 text-center">{emptyText}</p>
        ) : (
          list.map((row) => {
            const m = meta[row.method] || { label: row.method, color: "bg-slate-500" };
            const pct = Math.round((1000 * row.count) / total) / 10;
            const isSelected = selected === row.method;
            return (
              <div
                key={row.method}
                onClick={() => onSelect(row.method)}
                className={`p-2.5 rounded-xl border transition cursor-pointer ${
                  isSelected
                    ? "bg-slate-800 border-emerald-500"
                    : "bg-slate-800/50 border-slate-800 hover:bg-slate-800"
                }`}
              >
                <div className="flex items-center justify-between text-xs mb-1.5">
                  <span className="font-medium text-slate-200">{m.label}</span>
                  <span className="font-mono text-slate-300">
                    {row.count} ({pct}%)
                  </span>
                </div>
                <div className="w-full h-2 bg-slate-900 rounded-full overflow-hidden">
                  <div className={`h-full ${m.color}`} style={{ width: `${pct}%` }} />
                </div>
              </div>
            );
          })
        )}
      </div>
    </ChartCard>
  );
}

function ChartCard({ title, headerRight, children }) {
  return (
    <div className="bg-slate-900 border border-slate-800 rounded-xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <h2 className="text-base font-semibold text-slate-200">{title}</h2>
        {headerRight}
      </div>
      {children}
    </div>
  );
}
