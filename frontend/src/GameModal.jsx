import React, { useEffect, useMemo, useRef, useState } from "react";
import { Chess } from "chess.js";
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  ReferenceLine,
} from "recharts";
import {
  X,
  ChevronFirst,
  ChevronLeft,
  ChevronRight,
  ChevronLast,
  ExternalLink,
  Copy,
  Check,
} from "lucide-react";
import { GameAIReview, GeminiButton, useAIStatus } from "./AICoach";

/**
 * Symmetric Chess.com Neo-inspired SVG Piece Set.
 * White and Black pieces use the exact same vector silhouettes so both sides look identical in weight and style.
 */
function ChessPieceSvg({ color, type }) {
  const isWhite = color === "w";
  const fill = isWhite ? "#f8fafc" : "#1e293b";
  const stroke = isWhite ? "#1e293b" : "#0f172a";
  const detailStroke = isWhite ? "#334155" : "#cbd5e1";

  return (
    <svg
      viewBox="0 0 45 45"
      className="w-[82%] h-[82%] drop-shadow-[0_1.5px_1.5px_rgba(0,0,0,0.45)] select-none pointer-events-none"
    >
      {type === "p" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M22.5 9c-2.21 0-4 1.79-4 4 0 .89.29 1.71.78 2.38C17.33 16.5 16 18.59 16 21c0 2.03.94 3.84 2.41 5.03-3 1.06-7.41 5.55-7.41 13.47h23c0-7.92-4.41-12.41-7.41-13.47 1.47-1.19 2.41-3 2.41-5.03 0-2.41-1.33-4.5-3.28-5.62.49-.67.78-1.49.78-2.38 0-2.21-1.79-4-4-4z" />
        </g>
      )}

      {type === "r" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M9 39h27v-3H9v3zM12 36v-4h21v4H12zM11 14V9h4v2h5V9h5v2h5V9h4v5" />
          <path d="M34 14l-3 3H14l-3-3" />
          <path d="M31 17v12.5H14V17" />
          <path d="M31 29.5l1.5 2.5h-20l1.5-2.5" />
          <path d="M11 14h23" fill="none" stroke={detailStroke} strokeWidth="1.6" />
          <path d="M14 29.5h17" fill="none" stroke={detailStroke} strokeWidth="1.6" />
        </g>
      )}

      {type === "n" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M 22,10 C 32.5,11 38.5,18 38,39 L 15,39 C 15,30 25,32.5 23,18" />
          <path d="M 24,18 C 24.38,20.91 18.45,25.37 16,27 C 13,29 13.18,31.34 11,31 C 9.958,30.06 12.41,27.96 11,28 C 10,28 11.19,29.23 10,30 C 9,30 5.997,31 6,26 C 6,24 12,14 12,14 C 12,14 13.89,12.1 14,10.5 C 13.27,9.506 13.5,8.5 13.5,7.5 C 14.5,6.5 16.5,10 16.5,10 L 18.5,10 C 18.5,10 19.28,8.008 21,7 C 22,7 22,10 22,10" />
          <circle cx="14.5" cy="15.5" r="1.3" fill={detailStroke} stroke="none" />
        </g>
      )}

      {type === "b" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M9 36c3.39-.97 10.11.43 13.5-2 3.39 2.43 10.11 1.03 13.5 2 0 0 1.65.54 3 2-.68.97-1.65.99-3 .5-3.39-.97-10.11.46-13.5-1-3.39 1.46-10.11.03-13.5 1-1.354.49-2.323.47-3-.5 1.354-1.94 3-2 3-2z" />
          <path d="M15 32c2.5 2.5 12.5 2.5 15 0 .5-1.5 0-2 0-2 0-2.5-2.5-4-2.5-4 5.5-1.5 6-11.5-5-15.5-11 4-10.5 14-5 15.5 0 0-2.5 1.5-2.5 4 0 0-.5.5 0 2z" />
          <circle cx="22.5" cy="8" r="2.2" />
          <path d="M17.5 26h10M15 30h15m-7.5-14.5v5M20 18h5" fill="none" stroke={detailStroke} strokeWidth="1.7" />
        </g>
      )}

      {type === "q" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="6" cy="12" r="2.2" />
          <circle cx="14" cy="9" r="2.2" />
          <circle cx="22.5" cy="8" r="2.2" />
          <circle cx="31" cy="9" r="2.2" />
          <circle cx="39" cy="12" r="2.2" />
          <path d="M9 26c8.5-1.5 21-1.5 27 0l2.5-12.5L31 25l-.3-14.1-5.2 13.6-3-14.5-3 14.5-5.2-13.6L14 25 6.5 13.5 9 26z" />
          <path d="M9 26c0 2 1.5 2 2.5 4 1 1.5 1 1 .5 3.5-1.5 1-1.5 2.5-1.5 2.5-1.5 1.5.5 2.5.5 2.5 6.5 1 16.5 1 23 0 0 0 1.5-1 0-2.5 0 0 .5-1.5-1-2.5-.5-2.5-.5-2 .5-3.5 1-2 2.5-2 2.5-4-8.5-1.5-18.5-1.5-27 0z" />
          <path d="M11.5 30c3.5-1 18.5-1 22 0M12 33.5c6-1 15-1 21 0" fill="none" stroke={detailStroke} strokeWidth="1.6" />
        </g>
      )}

      {type === "k" && (
        <g fill={fill} stroke={stroke} strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M22.5 11.63V6M20 8h5" fill="none" stroke={stroke} strokeWidth="2.4" />
          <path d="M22.5 25s4.5-7.5 3-10.5c0 0-1-2.5-3-2.5s-3 2.5-3 2.5c-1.5 3 3 10.5 3 10.5" />
          <path d="M11.5 37c5.5 3.5 15.5 3.5 21 0v-7s9-4.5 6-10.5c-4-6.5-13.5-3.5-16 4V27v-3.5c-3.5-7.5-13-10.5-16-4-3 6 5 10 5 10V37z" />
          <path d="M11.5 30c5.5-3 15.5-3 21 0m-21 3.5c5.5-3 15.5-3 21 0m-21 3.5c5.5-3 15.5-3 21 0" fill="none" stroke={detailStroke} strokeWidth="1.6" />
        </g>
      )}
    </svg>
  );
}

const CLASS_BADGES = {
  brilliant: "bg-cyan-500/20 text-cyan-300 border-cyan-400/50",
  great: "bg-blue-500/20 text-blue-300 border-blue-400/50",
  best: "bg-emerald-500/20 text-emerald-300 border-emerald-500/40",
  good: "bg-sky-500/20 text-sky-300 border-sky-500/40",
  inaccuracy: "bg-yellow-500/20 text-yellow-300 border-yellow-500/40",
  miss: "bg-pink-500/20 text-pink-300 border-pink-500/40",
  mistake: "bg-orange-500/20 text-orange-300 border-orange-500/40",
  blunder: "bg-rose-500/20 text-rose-300 border-rose-500/40",
};

const CLASS_SHORT_LABELS = {
  brilliant: "!! Brill",
  great: "! Great",
  inaccuracy: "?! Inacc",
  miss: "✕ Miss",
  mistake: "? Mistake",
  blunder: "?? Blunder",
};

const MARKER_COLORS = {
  brilliant: "#22d3ee",
  great: "#3b82f6",
  miss: "#ec4899",
  mistake: "#fb923c",
  blunder: "#f43f5e",
};

const CAUSE_LABELS = {
  blunder: "Lost due to Blunder",
  mistake: "Lost due to Mistake",
  outplayed: "Gradually Outplayed",
  timeout_clean: "Flagged / Timeout (Clean Play)",
  opp_blunder: "Won via Opponent Blunder",
  opp_mistake: "Won via Opponent Mistake",
  opp_timeout_clean: "Opponent Flagged (Clean Play)",
  unanalyzed: "Not Yet Analyzed",
};

const WIN_TERM_LABELS = {
  checkmated: "by Checkmate",
  resigned: "by Resignation",
  timeout: "on Time",
  abandoned: "by Abandonment",
};

function formatPlyPairLabel(ply) {
  const moveNum = Math.ceil(ply / 2);
  return ply % 2 === 1 ? `${moveNum}.` : `${moveNum}...`;
}

export default function GameModal({
  gameId,
  onClose,
  highlightMoveNum = null,
  highlightMoveSan = "",
  initialPly = null,
  aiReview = null, // a review already in hand (from a batch review): show it straight away
}) {
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [plyIndex, setPlyIndex] = useState(0);
  const [copiedPgn, setCopiedPgn] = useState(false);
  const [showAI, setShowAI] = useState(Boolean(aiReview));
  const scrollToAI = useRef(false);
  const aiStatus = useAIStatus();
  const modalRef = useRef(null);
  const aiRef = useRef(null);

  useEffect(() => setShowAI(Boolean(aiReview)), [gameId, aiReview]);
  // Scroll to the review only when the button opened it, not when it arrived with the game.
  useEffect(() => {
    if (showAI && scrollToAI.current) aiRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    scrollToAI.current = false;
  }, [showAI]);
  const jumpToPly = (ply) => {
    setPlyIndex(ply);
    modalRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  };

  useEffect(() => {
    if (!gameId) return;
    setLoading(true);
    fetch(`/api/games/${gameId}`)
      .then((r) => r.json())
      .then((d) => {
        setDetail(d);
        let startPly = initialPly ?? 0;
        if (initialPly == null && (highlightMoveNum != null || highlightMoveSan)) {
          const targetMv = (d?.moves || []).find(
            (mv) =>
              mv.is_player !== false &&
              (highlightMoveNum == null || Math.ceil(mv.ply / 2) === highlightMoveNum) &&
              (!highlightMoveSan || mv.move_san === highlightMoveSan)
          );
          if (targetMv?.ply) startPly = targetMv.ply;
        }
        setPlyIndex(startPly);
      })
      .finally(() => setLoading(false));
  }, [gameId, highlightMoveNum, highlightMoveSan, initialPly]);

  const { positions, sanHistory } = useMemo(() => {
    if (!detail?.game?.pgn_raw) return { positions: [], sanHistory: [] };
    const chess = new Chess();
    try {
      chess.loadPgn(detail.game.pgn_raw);
    } catch {
      return { positions: [new Chess().board()], sanHistory: [] };
    }
    const history = chess.history({ verbose: true });
    const replay = new Chess();
    const boards = [replay.board()];
    for (const m of history) {
      replay.move(m);
      boards.push(replay.board());
    }
    return { positions: boards, sanHistory: history };
  }, [detail]);

  const movePairs = useMemo(() => {
    const pairs = [];
    for (let i = 0; i < sanHistory.length; i += 2) {
      pairs.push({
        moveNum: Math.floor(i / 2) + 1,
        white: { ply: i + 1, san: sanHistory[i].san },
        black: sanHistory[i + 1]
          ? { ply: i + 2, san: sanHistory[i + 1].san }
          : null,
      });
    }
    return pairs;
  }, [sanHistory]);

  useEffect(() => {
    const handleKey = (e) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft") setPlyIndex((p) => Math.max(0, p - 1));
      if (e.key === "ArrowRight")
        setPlyIndex((p) => Math.min(positions.length - 1, p + 1));
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [positions.length, onClose]);

  if (!gameId) return null;

  const game = detail?.game;
  const analyzedMovesMap = useMemo(() => {
    const m = {};
    for (const mv of detail?.moves || []) {
      m[mv.ply] = mv;
    }
    return m;
  }, [detail]);

  const evalSeries = useMemo(() => {
    return (detail?.moves || []).map((mv) => {
      const pawns = mv.eval_cp != null ? Math.max(-8, Math.min(8, mv.eval_cp / 100)) : 0;
      const sanFromPgn = sanHistory[mv.ply - 1]?.san || mv.move_san || "";
      const pairPrefix = formatPlyPairLabel(mv.ply);
      return {
        ply: mv.ply,
        moveNum: Math.ceil(mv.ply / 2),
        pairLabel: sanFromPgn ? `${pairPrefix} ${sanFromPgn}` : pairPrefix,
        eval: Number(pawns.toFixed(2)),
        classification: mv.classification,
        isPlayer: mv.is_player,
      };
    });
  }, [detail, sanHistory]);

  const currentBoard = positions[plyIndex] || new Chess().board();
  const flipped = game?.player_color === "black";
  const lastMove = plyIndex > 0 ? sanHistory[plyIndex - 1] : null;
  const activeMoveAnalysis = analyzedMovesMap[plyIndex];

  const displayRows = flipped ? [...currentBoard].reverse() : currentBoard;

  const copyPgn = () => {
    if (!game?.pgn_raw) return;
    navigator.clipboard.writeText(game.pgn_raw);
    setCopiedPgn(true);
    setTimeout(() => setCopiedPgn(false), 2000);
  };

  const myChesscomAcc = game?.chesscom_accuracy ?? game?.api_accuracy ?? game?.computed_accuracy;
  const oppChesscomAcc = game?.opp_chesscom_accuracy ?? game?.opp_api_accuracy ?? game?.opp_computed_accuracy;
  const myLichessAcc = game?.lichess_accuracy ?? game?.computed_accuracy ?? game?.api_accuracy;
  const oppLichessAcc = game?.opp_lichess_accuracy ?? game?.opp_computed_accuracy ?? game?.opp_api_accuracy;
  const chesscomDiff =
    game?.chesscom_acc_diff ??
    (myChesscomAcc != null && oppChesscomAcc != null
      ? Number((myChesscomAcc - oppChesscomAcc).toFixed(1))
      : game?.acc_diff);
  const lichessDiff =
    game?.lichess_acc_diff ??
    (myLichessAcc != null && oppLichessAcc != null
      ? Number((myLichessAcc - oppLichessAcc).toFixed(1))
      : null);

  const moveCounts = useMemo(() => {
    const counts = {
      me: { brilliant: 0, great: 0, inaccuracy: 0, miss: 0, mistake: 0, blunder: 0 },
      opp: { brilliant: 0, great: 0, inaccuracy: 0, miss: 0, mistake: 0, blunder: 0 },
    };
    const isWhite = game?.player_color === "white";
    for (const mv of detail?.moves || []) {
      const side =
        mv.is_player !== undefined && mv.is_player !== null
          ? mv.is_player
            ? "me"
            : "opp"
          : (mv.ply % 2 === 1) === isWhite
          ? "me"
          : "opp";
      if (counts[side][mv.classification] !== undefined) {
        counts[side][mv.classification] += 1;
      }
    }
    return counts;
  }, [detail, game?.player_color]);

  const renderMoveCell = (moveObj) => {
    if (!moveObj) {
      return <div className="px-2 py-1.5 text-slate-600">—</div>;
    }
    const { ply, san } = moveObj;
    const info = analyzedMovesMap[ply];
    const isSelected = ply === plyIndex;
    const shortLabel = info ? CLASS_SHORT_LABELS[info.classification] : "";

    return (
      <button
        onClick={() => setPlyIndex(ply)}
        className={`w-full flex items-center justify-between px-2.5 py-1.5 rounded text-left transition cursor-pointer ${
          isSelected
            ? "bg-emerald-600 text-white font-bold ring-1 ring-emerald-300"
            : "hover:bg-slate-800 text-slate-200"
        }`}
      >
        <span>{san}</span>
        {shortLabel && (
          <span
            className={`text-[10px] px-1.5 py-0.5 rounded border font-semibold ${
              isSelected
                ? "bg-black/35 text-white border-white/40"
                : CLASS_BADGES[info.classification] || ""
            }`}
          >
            {shortLabel}
          </span>
        )}
      </button>
    );
  };

  const renderEvalDot = (props) => {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload) return null;

    const isCurrent = payload.ply === plyIndex;
    const markerColor = MARKER_COLORS[payload.classification];

    if (isCurrent) {
      return (
        <g key={`dot-${payload.ply}`}>
          <circle
            cx={cx}
            cy={cy}
            r={7}
            fill={markerColor || "#10b981"}
            fillOpacity={0.35}
          />
          <circle
            cx={cx}
            cy={cy}
            r={4.5}
            fill={markerColor || "#10b981"}
            stroke="#ffffff"
            strokeWidth={2}
          />
        </g>
      );
    }

    if (markerColor) {
      return (
        <circle
          key={`dot-${payload.ply}`}
          cx={cx}
          cy={cy}
          r={3.8}
          fill={markerColor}
          stroke="#0f172a"
          strokeWidth={1.2}
        />
      );
    }

    return null;
  };

  const activeCause =
    game?.result === "loss"
      ? game?.loss_cause
      : game?.result === "win"
      ? game?.win_cause
      : null;
  const resultLabel =
    game?.result === "win"
      ? `Win ${WIN_TERM_LABELS[game?.win_termination] || ""}`.trim()
      : `${game?.result} (${game?.termination})`;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4 short:p-1"
      onClick={onClose}
    >
      <div
        ref={modalRef}
        className="bg-slate-900 border border-slate-700 rounded-2xl max-w-5xl w-full max-h-[92dvh] short:max-h-[100dvh] overflow-y-auto p-4 sm:p-6 short:p-3 shadow-2xl space-y-5 short:space-y-3"
        onClick={(e) => e.stopPropagation()}
      >
        {loading || !game ? (
          <div className="py-20 text-center text-slate-400">Loading game replay...</div>
        ) : (
          <>
            {/* Top Bar */}
            <div className="flex flex-wrap items-start justify-between gap-4 short:gap-2 border-b border-slate-800 pb-4 short:pb-2">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span
                    className={`px-2 py-0.5 text-xs font-bold uppercase rounded ${
                      game.result === "win"
                        ? "bg-emerald-500/20 text-emerald-400"
                        : game.result === "loss"
                        ? "bg-rose-500/20 text-rose-400"
                        : "bg-slate-700 text-slate-300"
                    }`}
                  >
                    {resultLabel}
                  </span>
                  {activeCause && (
                    <span
                      className={`px-2 py-0.5 text-xs font-medium rounded border ${
                        game.result === "win"
                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
                          : "bg-amber-500/20 text-amber-300 border-amber-500/40"
                      }`}
                    >
                      {CAUSE_LABELS[activeCause] || activeCause}
                    </span>
                  )}
                  <span className="text-xs font-mono text-slate-400">
                    {game.eco_code}
                  </span>
                  <span className="text-xs text-slate-400 capitalize">
                    · {game.time_class} ({game.time_control})
                  </span>
                </div>
                <h2 className="text-lg font-bold text-slate-100 mt-1">
                  {game.opening_name}
                </h2>
                <p className="text-xs text-slate-400 mt-0.5">
                  Playing as{" "}
                  <span className="capitalize font-semibold text-slate-200">
                    {game.player_color}
                  </span>{" "}
                  ({game.player_rating}) vs Opponent ({game.opponent_rating}) ·{" "}
                  <span className="text-slate-300 font-medium">
                    {game.total_moves ?? Math.ceil(sanHistory.length / 2)} moves
                  </span>{" "}
                  · {new Date(game.played_at).toLocaleString()}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {aiStatus?.enabled && game.analyzed && (
                  <GeminiButton
                    onClick={() =>
                      showAI
                        ? aiRef.current?.scrollIntoView({ behavior: "smooth", block: "start" })
                        : ((scrollToAI.current = true), setShowAI(true))
                    }
                  >
                    Review with Gemini
                  </GeminiButton>
                )}
                <button
                  onClick={copyPgn}
                  className="flex items-center gap-1.5 bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs px-3 py-2 rounded-lg transition cursor-pointer"
                >
                  {copiedPgn ? (
                    <Check className="w-3.5 h-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                  {copiedPgn ? "Copied PGN" : "Copy PGN"}
                </button>
                <a
                  href={game.url}
                  target="_blank"
                  rel="noreferrer"
                  className="flex items-center gap-1.5 bg-emerald-600/20 hover:bg-emerald-600/30 border border-emerald-500/40 text-emerald-300 text-xs px-3 py-2 rounded-lg transition"
                >
                  Chess.com <ExternalLink className="w-3.5 h-3.5" />
                </a>
                <button
                  onClick={onClose}
                  className="p-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-slate-300 cursor-pointer"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>
            </div>

            {/* Main Replay Grid */}
            <div className="grid grid-cols-1 lg:grid-cols-12 short:grid-cols-12 gap-6 short:gap-3">
              {/* Left: Fixed-Grid Chessboard + Controls */}
              <div className="lg:col-span-5 short:col-span-5 flex flex-col items-center space-y-3">
                <div className="w-full max-w-[360px] short:max-w-[calc(100dvh-7.5rem)] aspect-square grid grid-cols-8 grid-rows-8 border-2 border-slate-700 rounded-lg overflow-hidden shadow-lg select-none">
                  {displayRows.map((row, rIdx) => {
                    const actualRank = flipped ? rIdx : 7 - rIdx;
                    const displayCols = flipped ? [...row].reverse() : row;
                    return displayCols.map((sq, cIdx) => {
                      const actualFile = flipped ? 7 - cIdx : cIdx;
                      const squareName =
                        String.fromCharCode(97 + actualFile) + (actualRank + 1);
                      const isLight = (actualRank + actualFile) % 2 === 1;
                      const isHighlighted =
                        lastMove &&
                        (lastMove.from === squareName || lastMove.to === squareName);

                      return (
                        <div
                          key={squareName}
                          className={`w-full h-full flex items-center justify-center overflow-hidden relative ${
                            isHighlighted
                              ? isLight
                                ? "bg-[#f6f669]"
                                : "bg-[#baca2b]"
                              : isLight
                              ? "bg-[#ebecd0]"
                              : "bg-[#739552]"
                          }`}
                        >
                          {sq && <ChessPieceSvg color={sq.color} type={sq.type} />}
                        </div>
                      );
                    });
                  })}
                </div>

                {/* Scrubber Controls */}
                <div className="flex items-center gap-2 bg-slate-800 px-3 py-1.5 rounded-lg">
                  <button
                    onClick={() => setPlyIndex(0)}
                    disabled={plyIndex === 0}
                    className="p-1.5 hover:bg-slate-700 rounded disabled:opacity-30 cursor-pointer"
                    title="Start"
                  >
                    <ChevronFirst className="w-4 h-4" />
                  </button>
                  <button
                    onClick={() => setPlyIndex((p) => Math.max(0, p - 1))}
                    disabled={plyIndex === 0}
                    className="p-1.5 hover:bg-slate-700 rounded disabled:opacity-30 cursor-pointer"
                    title="Previous Move (Left Arrow)"
                  >
                    <ChevronLeft className="w-4 h-4" />
                  </button>
                  <span className="text-xs font-mono text-slate-300 px-2">
                    {plyIndex === 0
                      ? "Start"
                      : `${formatPlyPairLabel(plyIndex)} ${
                          sanHistory[plyIndex - 1]?.san || ""
                        }`}{" "}
                    ({Math.ceil(plyIndex / 2)}/{Math.ceil((positions.length - 1) / 2)})
                  </span>
                  <button
                    onClick={() =>
                      setPlyIndex((p) => Math.min(positions.length - 1, p + 1))
                    }
                    disabled={plyIndex >= positions.length - 1}
                    className="p-1.5 hover:bg-slate-700 rounded disabled:opacity-30 cursor-pointer"
                    title="Next Move (Right Arrow)"
                  >
                    <ChevronRight className="w-4 h-4" />
                  </button>
                  <button
                    onClick={() => setPlyIndex(positions.length - 1)}
                    disabled={plyIndex >= positions.length - 1}
                    className="p-1.5 hover:bg-slate-700 rounded disabled:opacity-30 cursor-pointer"
                    title="End"
                  >
                    <ChevronLast className="w-4 h-4" />
                  </button>
                </div>

                {/* Accuracy Comparison, Move Quality Tallies & Active Move Callout */}
                <div className="w-full max-w-[360px] short:max-w-none bg-slate-800/70 border border-slate-700/70 rounded-lg p-3 text-xs space-y-2">
                  <div className="border-b border-slate-700/60 pb-2 space-y-1">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 font-semibold">
                          Chess.com{game.has_official_chesscom_acc ? "" : " Est."}
                        </span>
                        <span className="text-slate-400">You:</span>
                        <span className="font-bold text-emerald-400">
                          {myChesscomAcc != null ? `${myChesscomAcc}%` : "N/A"}
                        </span>
                        <span className="text-slate-500">vs</span>
                        <span className="text-slate-400">Opp:</span>
                        <span className="font-bold text-sky-400">
                          {oppChesscomAcc != null ? `${oppChesscomAcc}%` : "N/A"}
                        </span>
                      </div>
                      {chesscomDiff != null && (
                        <span
                          className={`font-mono font-bold ${
                            chesscomDiff >= 0 ? "text-emerald-400" : "text-rose-400"
                          }`}
                        >
                          {chesscomDiff > 0 ? `+${chesscomDiff}%` : `${chesscomDiff}%`}
                        </span>
                      )}
                    </div>

                    <div className="flex items-center justify-between text-[11px]">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30 font-semibold">
                          Lichess
                        </span>
                        <span className="text-slate-400">You:</span>
                        <span className="font-semibold text-emerald-300">
                          {myLichessAcc != null ? `${myLichessAcc}%` : "N/A"}
                        </span>
                        <span className="text-slate-500">vs</span>
                        <span className="text-slate-400">Opp:</span>
                        <span className="font-semibold text-sky-300">
                          {oppLichessAcc != null ? `${oppLichessAcc}%` : "N/A"}
                        </span>
                      </div>
                      {lichessDiff != null && (
                        <span
                          className={`font-mono font-semibold ${
                            lichessDiff >= 0 ? "text-emerald-300" : "text-rose-300"
                          }`}
                        >
                          {lichessDiff > 0 ? `+${lichessDiff}%` : `${lichessDiff}%`}
                        </span>
                      )}
                    </div>
                  </div>

                  {/* Per-Side Highlights & Errors Summary (You vs Opponent) */}
                  <div className="grid grid-cols-2 gap-2 border-b border-slate-700/60 pb-2 text-[11px]">
                    <div className="bg-slate-900/70 rounded px-2 py-1.5">
                      <div className="text-slate-400 font-medium mb-0.5">Your Moves</div>
                      <div className="flex flex-wrap items-center gap-1.5 font-mono">
                        {moveCounts.me.brilliant > 0 && (
                          <span className="text-cyan-300">{moveCounts.me.brilliant}!!</span>
                        )}
                        {moveCounts.me.great > 0 && (
                          <span className="text-blue-400">{moveCounts.me.great}!</span>
                        )}
                        <span className="text-rose-400">{moveCounts.me.blunder}B</span>
                        {moveCounts.me.miss > 0 && (
                          <span className="text-pink-400">{moveCounts.me.miss}✕</span>
                        )}
                        <span className="text-orange-400">{moveCounts.me.mistake}M</span>
                        <span className="text-yellow-400">{moveCounts.me.inaccuracy}I</span>
                      </div>
                    </div>
                    <div className="bg-slate-900/70 rounded px-2 py-1.5">
                      <div className="text-slate-400 font-medium mb-0.5">Opp Moves</div>
                      <div className="flex flex-wrap items-center gap-1.5 font-mono">
                        {moveCounts.opp.brilliant > 0 && (
                          <span className="text-cyan-300">{moveCounts.opp.brilliant}!!</span>
                        )}
                        {moveCounts.opp.great > 0 && (
                          <span className="text-blue-400">{moveCounts.opp.great}!</span>
                        )}
                        <span className="text-rose-400">{moveCounts.opp.blunder}B</span>
                        {moveCounts.opp.miss > 0 && (
                          <span className="text-pink-400">{moveCounts.opp.miss}✕</span>
                        )}
                        <span className="text-orange-400">{moveCounts.opp.mistake}M</span>
                        <span className="text-yellow-400">{moveCounts.opp.inaccuracy}I</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center justify-between">
                    <span className="text-slate-400">
                      {plyIndex === 0
                        ? "Position:"
                        : activeMoveAnalysis?.is_player === false ||
                          (activeMoveAnalysis?.is_player == null &&
                            (plyIndex % 2 === 1) !== (game?.player_color === "white"))
                        ? `Opp (${formatPlyPairLabel(plyIndex)}):`
                        : `You (${formatPlyPairLabel(plyIndex)}):`}
                    </span>
                    {activeMoveAnalysis ? (
                      <div className="flex items-center gap-2">
                        <span
                          className={`px-2 py-0.5 rounded border capitalize font-medium ${
                            CLASS_BADGES[activeMoveAnalysis.classification] || ""
                          }`}
                        >
                          {activeMoveAnalysis.classification}
                        </span>
                        <span className="font-mono text-slate-300">
                          {activeMoveAnalysis.eval_cp > 0 ? "+" : ""}
                          {(activeMoveAnalysis.eval_cp / 100).toFixed(2)}
                        </span>
                      </div>
                    ) : (
                      <span className="text-slate-500">
                        {plyIndex === 0 ? "Starting position" : "Not analyzed"}
                      </span>
                    )}
                  </div>
                </div>
              </div>

              {/* Right: Evaluation Graph (Move Pairs + Key Move Markers + Active Position Line) & Two-Column Move List */}
              <div className="lg:col-span-7 short:col-span-7 flex flex-col space-y-4 min-w-0">
                <div className="bg-slate-950/70 border border-slate-800 rounded-xl p-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <span className="text-xs font-medium text-slate-400">
                      Stockfish Advantage Graph (Move Pairs, Player POV)
                    </span>
                    <div className="flex flex-wrap items-center gap-2.5 text-[10px] text-slate-400">
                      <span className="flex items-center gap-1">
                        <span className="w-2 h-2 rounded-full bg-cyan-400 inline-block" /> Brilliant
                      </span>
                      <span className="flex items-center gap-1">
                        <span className="w-2 h-2 rounded-full bg-blue-500 inline-block" /> Great
                      </span>
                      <span className="flex items-center gap-1">
                        <span className="w-2 h-2 rounded-full bg-orange-400 inline-block" /> Mistake
                      </span>
                      <span className="flex items-center gap-1">
                        <span className="w-2 h-2 rounded-full bg-rose-500 inline-block" /> Blunder
                      </span>
                    </div>
                  </div>

                  {evalSeries.length > 0 ? (
                    <ResponsiveContainer width="100%" height={155}>
                      <AreaChart
                        data={evalSeries}
                        onClick={(e) => {
                          if (e?.activePayload?.[0]?.payload?.ply) {
                            setPlyIndex(e.activePayload[0].payload.ply);
                          }
                        }}
                      >
                        <XAxis
                          dataKey="ply"
                          stroke="#64748b"
                          fontSize={10}
                          tickFormatter={(ply) =>
                            ply % 2 === 1 ? `${Math.ceil(ply / 2)}.` : ""
                          }
                          interval="preserveStartEnd"
                        />
                        <YAxis domain={[-8, 8]} hide />
                        <ReferenceLine y={0} stroke="#475569" strokeDasharray="3 3" />
                        {plyIndex > 0 && (
                          <ReferenceLine
                            x={plyIndex}
                            stroke="#10b981"
                            strokeWidth={2}
                          />
                        )}
                        <Tooltip
                          contentStyle={{
                            backgroundColor: "#0f172a",
                            borderColor: "#334155",
                            fontSize: "12px",
                          }}
                          formatter={(val, _name, props) => {
                            const cls = props?.payload?.classification;
                            const label = cls ? ` (${cls})` : "";
                            return [`${val > 0 ? "+" : ""}${val}${label}`, "Eval"];
                          }}
                          labelFormatter={(_ply, payload) =>
                            payload?.[0]?.payload?.pairLabel || formatPlyPairLabel(_ply)
                          }
                        />
                        <Area
                          type="monotone"
                          dataKey="eval"
                          stroke="#10b981"
                          fill="#10b98133"
                          strokeWidth={2}
                          dot={renderEvalDot}
                          activeDot={{ r: 5, fill: "#10b981", stroke: "#fff", strokeWidth: 1.5 }}
                          isAnimationActive={false}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="h-[155px] flex items-center justify-center text-xs text-slate-500">
                      Not yet analyzed by Stockfish
                    </div>
                  )}
                </div>

                <div className="bg-slate-950/70 border border-slate-800 rounded-xl p-3 flex-1 max-h-[260px] overflow-y-auto">
                  <div className="grid grid-cols-[3rem_1fr_1fr] text-[11px] uppercase tracking-wider text-slate-400 border-b border-slate-800 pb-1.5 mb-1.5 px-1">
                    <span>#</span>
                    <span className="px-2.5">White</span>
                    <span className="px-2.5">Black</span>
                  </div>
                  <div className="divide-y divide-slate-900/80 text-xs font-mono">
                    {movePairs.map((pair) => (
                      <div
                        key={pair.moveNum}
                        className="grid grid-cols-[3rem_1fr_1fr] items-center py-0.5 px-1"
                      >
                        <span className="text-slate-500 select-none">
                          {pair.moveNum}.
                        </span>
                        <div>{renderMoveCell(pair.white)}</div>
                        <div>{renderMoveCell(pair.black)}</div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            </div>

            {showAI && (
              <div ref={aiRef} className="scroll-mt-2">
                <GameAIReview gameId={gameId} onJumpToPly={jumpToPly} initial={aiReview} />
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
