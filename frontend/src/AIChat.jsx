import React, { useEffect, useRef, useState } from "react";
import { MessageSquare, Send, Plus, X, Brain, Loader2, Trash2, Search, Check } from "lucide-react";
import { useAIStatus, postJSON, modelName, ErrorNote } from "./AICoach";

const TOKEN_KEY = "chessInsightsAdminToken";
function authHeaders() {
  const token = typeof localStorage !== "undefined" ? localStorage.getItem(TOKEN_KEY) : null;
  return token ? { "X-Admin-Token": token } : {};
}

export const CHAT_MAX_GAMES = 20;

const RESULT_STYLES = {
  win: "text-emerald-300 border-emerald-500/40 bg-emerald-500/10",
  loss: "text-rose-300 border-rose-500/40 bg-rose-500/10",
  draw: "text-slate-300 border-slate-500/40 bg-slate-500/10",
};

const SUGGESTIONS_ONE = [
  "What was the real turning point, and what should I have played instead?",
  "How could I have used my clock better in this game?",
  "What's one thing to practise so I don't repeat this?",
];
const SUGGESTIONS_MANY = [
  "What's my most common mistake across these games?",
  "Which of these games should I study first, and why?",
  "What should I have played instead at the key moments?",
];

function shortDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

// ------------------------------------------------------------------------------
// Light formatting for replies: paragraphs, "- " bullets, **bold** and *italic*.
// ------------------------------------------------------------------------------
function inline(text) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)/g);
  return parts.map((p, i) => {
    if (p.startsWith("**") && p.endsWith("**")) return <b key={i}>{p.slice(2, -2)}</b>;
    if (p.length > 2 && p.startsWith("*") && p.endsWith("*")) return <i key={i}>{p.slice(1, -1)}</i>;
    return <React.Fragment key={i}>{p}</React.Fragment>;
  });
}

function RichText({ text }) {
  const blocks = [];
  let list = null;
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
    if (bullet) {
      if (!list) {
        list = [];
        blocks.push({ type: "ul", items: list });
      }
      list.push(bullet[1]);
    } else {
      list = null;
      if (line.trim()) blocks.push({ type: "p", text: line.trim() });
    }
  }
  return (
    <div className="space-y-2">
      {blocks.map((b, i) =>
        b.type === "ul" ? (
          <ul key={i} className="list-disc pl-5 space-y-1">
            {b.items.map((it, j) => (
              <li key={j}>{inline(it)}</li>
            ))}
          </ul>
        ) : (
          <p key={i}>{inline(b.text)}</p>
        )
      )}
    </div>
  );
}

// ------------------------------------------------------------------------------
// Picking more games to discuss
// ------------------------------------------------------------------------------
function GamePicker({ exclude, room, onAdd, onClose }) {
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [data, setData] = useState({ games: [], total: 0 });
  const [picked, setPicked] = useState([]);
  const PAGE = 15;

  useEffect(() => {
    const qs = new URLSearchParams({ days: "0", rated: "all", limit: String(PAGE), offset: String(offset) });
    if (search.trim()) qs.set("search", search.trim());
    const t = setTimeout(() => {
      fetch(`/api/games?${qs}`)
        .then((r) => r.json())
        .then(setData)
        .catch(() => setData({ games: [], total: 0 }));
    }, 250);
    return () => clearTimeout(t);
  }, [search, offset]);

  const toggle = (id) =>
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : p.length >= room ? p : [...p, id]));

  return (
    <div className="border border-slate-700 bg-slate-950 rounded-lg p-3 space-y-2">
      <div className="flex items-center gap-2">
        <div className="flex-1 flex items-center gap-1.5 bg-slate-900 border border-slate-700 rounded-md px-2">
          <Search className="w-3.5 h-3.5 text-slate-500" />
          <input
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setOffset(0);
            }}
            placeholder="Search by opening, ECO code or opponent…"
            className="flex-1 bg-transparent py-1.5 text-xs text-slate-200 focus:outline-none"
          />
        </div>
        <button onClick={onClose} className="p-1 text-slate-400 hover:text-slate-200 cursor-pointer">
          <X className="w-4 h-4" />
        </button>
      </div>
      <ul className="max-h-60 overflow-y-auto divide-y divide-slate-800/70">
        {(data.games || []).map((g) => {
          const inChat = exclude.includes(g.game_id);
          const on = picked.includes(g.game_id);
          const disabled = inChat || !g.analyzed || (!on && picked.length >= room);
          return (
            <li key={g.game_id}>
              <label
                className={`flex items-center gap-2 py-1.5 px-1 text-xs ${
                  disabled ? "opacity-40" : "cursor-pointer hover:bg-slate-900"
                }`}
              >
                <input
                  type="checkbox"
                  checked={on || inChat}
                  disabled={disabled}
                  onChange={() => toggle(g.game_id)}
                  className="accent-violet-500"
                />
                <span className="w-14 text-slate-400">{shortDate(g.played_at)}</span>
                <span className={`px-1.5 rounded border capitalize ${RESULT_STYLES[g.result] || ""}`}>{g.result}</span>
                <span className="text-slate-500 capitalize w-12">{g.time_class}</span>
                <span className="flex-1 truncate text-slate-300">{g.opening_name}</span>
                {inChat && <span className="text-[10px] text-violet-300">in chat</span>}
                {!g.analyzed && <span className="text-[10px] text-slate-500">not analysed</span>}
              </label>
            </li>
          );
        })}
      </ul>
      <div className="flex items-center justify-between text-xs">
        <span className="flex items-center gap-2 text-slate-500">
          <button
            disabled={offset === 0}
            onClick={() => setOffset((o) => Math.max(0, o - PAGE))}
            className="hover:text-slate-200 disabled:opacity-40 cursor-pointer"
          >
            ‹ Newer
          </button>
          <button
            disabled={offset + PAGE >= data.total}
            onClick={() => setOffset((o) => o + PAGE)}
            className="hover:text-slate-200 disabled:opacity-40 cursor-pointer"
          >
            Older ›
          </button>
          <span>{data.total} games</span>
        </span>
        <button
          disabled={!picked.length}
          onClick={() => onAdd(picked)}
          className="flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-violet-600/30 border border-violet-500/50 text-violet-100 disabled:opacity-40 cursor-pointer"
        >
          <Check className="w-3.5 h-3.5" /> Add {picked.length || ""} game{picked.length === 1 ? "" : "s"}
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------------------
// The chat itself
// ------------------------------------------------------------------------------
/**
 * A conversation with Gemini about games. Either start one from `gameIds` (optionally
 * following on from an earlier review, `seed`) or resume a saved one with `chatId`.
 * The server keeps the conversation, so every message builds on the earlier ones.
 */
export function AIChat({ gameIds = [], initialGames = [], seed = null, chatId = null, onOpenGame, onChatStarted }) {
  const status = useAIStatus();
  const deepModel = status?.deep_model;
  const [chat, setChat] = useState(null); // server payload
  const [pendingIds, setPendingIds] = useState(gameIds); // before the first message
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [deep, setDeep] = useState(false);
  const [picking, setPicking] = useState(false);
  const [pendingText, setPendingText] = useState(null); // the question being answered
  const endRef = useRef(null);

  useEffect(() => {
    if (!chatId) return;
    fetch(`/api/ai/chats/${encodeURIComponent(chatId)}`, { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then(setChat)
      .catch((e) => setError(`Couldn't load the chat (${e.message}).`));
  }, [chatId]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [chat?.messages?.length, busy]);
  useEffect(() => setPendingIds(gameIds), [gameIds.join(",")]); // eslint-disable-line react-hooks/exhaustive-deps

  const games = chat?.games || initialGames;
  const allIds = chat ? games.map((g) => g.game_id) : pendingIds;
  const messages = chat?.messages || [];

  const send = (text, addIds = []) => {
    const message = (text ?? input).trim();
    if ((!message && !addIds.length) || busy) return;
    setBusy(true);
    setError(null);
    const body = chat
      ? { chat_id: chat.chat_id, message, add_game_ids: addIds, deep }
      : { game_ids: pendingIds, add_game_ids: addIds, message, seed, deep };
    setPendingText(message || null); // shown straight away; the server's copy replaces it
    postJSON("/api/ai/chat", body)
      .then((data) => {
        setChat(data);
        setInput("");
        if (!chat) onChatStarted?.(data.chat_id);
        if (data.skipped?.length)
          setError(`Skipped: ${data.skipped.map((s) => `${s.game_id} (${s.reason})`).join(", ")}`);
      })
      .catch((err) => setError(err.message))
      .finally(() => {
        setBusy(false);
        setPendingText(null);
      });
  };

  const addGames = (ids) => {
    setPicking(false);
    if (!chat) {
      setPendingIds((p) => [...p, ...ids.filter((id) => !p.includes(id))]);
    } else {
      send("", ids);
    }
  };

  const suggestions = allIds.length > 1 ? SUGGESTIONS_MANY : SUGGESTIONS_ONE;

  return (
    <section className="bg-slate-950/60 border border-violet-500/30 rounded-xl p-4 space-y-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-violet-200">
          <MessageSquare className="w-4 h-4 text-violet-400" /> Chat with Gemini
          <span className="font-normal text-xs text-slate-500">
            · {allIds.length} game{allIds.length === 1 ? "" : "s"}
            {seed || chat?.has_seed ? " · follows on from the review above" : ""}
          </span>
        </h3>
        <button
          onClick={() => setPicking((v) => !v)}
          disabled={allIds.length >= CHAT_MAX_GAMES || busy}
          className="flex items-center gap-1 text-xs text-violet-300 hover:text-violet-100 disabled:opacity-40 cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" /> Add games
        </button>
      </div>

      {games.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {games.map((g, i) => (
            <button
              key={g.game_id}
              onClick={() => onOpenGame?.(g.game_id)}
              disabled={!onOpenGame}
              title={`${g.opening_name || ""}${onOpenGame ? " · open the replay" : ""}`}
              className={`text-[11px] px-2 py-0.5 rounded-md border ${RESULT_STYLES[g.result] || ""} ${
                onOpenGame ? "hover:brightness-125 cursor-pointer" : "cursor-default"
              }`}
            >
              Game {i + 1} · {shortDate(g.played_at)} · {g.result}
            </button>
          ))}
          {!chat && pendingIds.length > games.length && (
            <span className="text-[11px] text-slate-400 px-1">
              + {pendingIds.length - games.length} more to add with your first message
            </span>
          )}
        </div>
      )}

      {picking && (
        <GamePicker
          exclude={allIds}
          room={CHAT_MAX_GAMES - allIds.length}
          onAdd={addGames}
          onClose={() => setPicking(false)}
        />
      )}

      <div className="space-y-3 max-h-[28rem] overflow-y-auto pr-1">
        {messages.map((m, i) =>
          m.role === "note" ? (
            <p key={i} className="text-center text-[11px] text-violet-300/80">
              {m.text}
            </p>
          ) : m.role === "user" ? (
            <div key={i} className="flex justify-end">
              <div className="max-w-[85%] bg-violet-600/25 border border-violet-500/30 rounded-xl rounded-br-sm px-3 py-2 text-slate-100 whitespace-pre-wrap">
                {m.text}
              </div>
            </div>
          ) : (
            <div key={i} className="max-w-[92%] text-slate-200 leading-relaxed">
              <RichText text={m.text} />
              <p className="mt-1 text-[10px] text-slate-500">
                {modelName(m.model)}
                {m.deep && m.deep_fallback_reason
                  ? ` · ${modelName(deepModel)} ${m.deep_fallback_reason}, so this came from ${modelName(m.model)}`
                  : ""}
                {m.seconds ? ` · ${m.seconds}s` : ""}
              </p>
            </div>
          )
        )}
        {busy && pendingText && (
          <div className="flex justify-end">
            <div className="max-w-[85%] bg-violet-600/25 border border-violet-500/30 rounded-xl rounded-br-sm px-3 py-2 text-slate-100 whitespace-pre-wrap">
              {pendingText}
            </div>
          </div>
        )}
        {busy && (
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <Loader2 className="w-3.5 h-3.5 animate-spin text-violet-400" />
            {deep ? `${modelName(deepModel)} is thinking (can take a few minutes)…` : "Gemini is thinking…"}
          </div>
        )}
        <div ref={endRef} />
      </div>

      {!messages.length && !busy && (
        <div className="flex flex-wrap gap-1.5">
          {suggestions.map((q) => (
            <button
              key={q}
              onClick={() => send(q)}
              className="text-xs text-left px-2.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 cursor-pointer"
            >
              {q}
            </button>
          ))}
        </div>
      )}

      {error && <ErrorNote message={error} />}

      <div className="flex items-end gap-2">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              send();
            }
            e.stopPropagation(); // keep arrow keys / Escape for typing, not the board
          }}
          rows={2}
          placeholder="Ask about these games… (Enter to send, Shift+Enter for a new line)"
          className="flex-1 resize-y bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-violet-500/60"
        />
        <div className="flex flex-col items-end gap-1">
          {deepModel && (
            <label
              className="flex items-center gap-1 text-[11px] text-violet-300/80 cursor-pointer"
              title={`Answer with ${modelName(deepModel)}: more thorough, slower, often busy`}
            >
              <input type="checkbox" checked={deep} onChange={(e) => setDeep(e.target.checked)} className="accent-violet-500" />
              <Brain className="w-3 h-3" /> Deep
            </label>
          )}
          <button
            onClick={() => send()}
            disabled={busy || !input.trim()}
            className="flex items-center gap-1.5 px-3 py-2 rounded-lg bg-violet-600/40 hover:bg-violet-600/60 border border-violet-500/50 text-violet-50 text-xs disabled:opacity-40 cursor-pointer"
          >
            <Send className="w-3.5 h-3.5" /> Send
          </button>
        </div>
      </div>
      <p className="text-[10px] text-slate-500">
        Gemini sees these games' Stockfish data and the conversation so far. It can be wrong about positions; the
        engine's moves and lines are the source of truth.
      </p>
    </section>
  );
}

// ------------------------------------------------------------------------------
// Saved chats (resume later)
// ------------------------------------------------------------------------------
export function ChatsModal({ onClose, onOpenGame, startWith = null }) {
  const [chats, setChats] = useState(null);
  const [openId, setOpenId] = useState(null);
  const [fresh, setFresh] = useState(startWith); // game ids for a new chat

  const load = () =>
    fetch("/api/ai/chats", { headers: authHeaders() })
      .then((r) => r.json())
      .then((d) => setChats(d.chats || []))
      .catch(() => setChats([]));
  useEffect(() => {
    load();
  }, []);

  useEffect(() => {
    const onKey = (e) => {
      if (e.key !== "Escape" || document.querySelector(".z-50")) return; // a replay is open on top
      if (openId || fresh) {
        setOpenId(null);
        setFresh(null);
        load();
      } else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [openId, fresh, onClose]);

  const remove = (id) => {
    if (!window.confirm("Delete this chat?")) return;
    fetch(`/api/ai/chats/${encodeURIComponent(id)}`, { method: "DELETE", headers: authHeaders() }).then(load);
  };

  return (
    <div className="fixed inset-0 z-40 bg-black/75 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4" onClick={onClose}>
      <div
        className="bg-slate-900 border border-violet-500/30 rounded-2xl max-w-3xl w-full max-h-[92dvh] overflow-y-auto p-4 sm:p-6 shadow-2xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-lg font-semibold text-violet-100">
            <MessageSquare className="w-5 h-5 text-violet-400" /> Gemini chats
          </h2>
          <span className="flex items-center gap-3">
            {(openId || fresh) && (
              <button
                onClick={() => {
                  setOpenId(null);
                  setFresh(null);
                  load();
                }}
                className="text-xs text-slate-400 hover:text-slate-200 cursor-pointer"
              >
                ‹ All chats
              </button>
            )}
            <button onClick={onClose} className="p-1.5 rounded-lg hover:bg-slate-800 text-slate-400 cursor-pointer">
              <X className="w-4 h-4" />
            </button>
          </span>
        </div>
        {fresh ? (
          <AIChat gameIds={fresh} onOpenGame={onOpenGame} />
        ) : openId ? (
          <AIChat chatId={openId} onOpenGame={onOpenGame} />
        ) : chats === null ? (
          <p className="text-sm text-slate-400">Loading…</p>
        ) : chats.length === 0 ? (
          <p className="text-sm text-slate-400">
            No chats yet. Start one from a game review or a multi-game review ("Chat with Gemini").
          </p>
        ) : (
          <ul className="divide-y divide-slate-800">
            {chats.map((c) => (
              <li key={c.chat_id} className="flex items-center gap-3 py-2">
                <button onClick={() => setOpenId(c.chat_id)} className="flex-1 text-left cursor-pointer group">
                  <p className="text-sm text-slate-200 group-hover:text-white">{c.title}</p>
                  <p className="text-[11px] text-slate-500">
                    {c.games} game{c.games === 1 ? "" : "s"} · last message{" "}
                    {new Date(c.updated_at.endsWith("Z") || c.updated_at.includes("+") ? c.updated_at : `${c.updated_at}Z`).toLocaleString()}
                  </p>
                </button>
                <button onClick={() => remove(c.chat_id)} title="Delete" className="p-1.5 text-slate-500 hover:text-rose-300 cursor-pointer">
                  <Trash2 className="w-4 h-4" />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
