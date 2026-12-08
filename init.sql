CREATE TABLE IF NOT EXISTS games (
    game_id VARCHAR(64) PRIMARY KEY,
    url TEXT NOT NULL,
    played_at TIMESTAMPTZ NOT NULL,
    hour_of_day SMALLINT NOT NULL,
    day_of_week SMALLINT NOT NULL,
    time_class VARCHAR(16) NOT NULL,
    time_control VARCHAR(32) NOT NULL,
    player_color VARCHAR(5) NOT NULL,
    player_rating INTEGER,
    opponent_rating INTEGER,
    result VARCHAR(10) NOT NULL,
    termination VARCHAR(32),
    win_termination VARCHAR(32),
    eco_code VARCHAR(8),
    opening_name TEXT,
    api_accuracy REAL,
    computed_accuracy REAL,
    opp_api_accuracy REAL,
    opp_computed_accuracy REAL,
    loss_cause VARCHAR(32),
    win_cause VARCHAR(32),
    game_flow VARCHAR(32),
    end_phase VARCHAR(16),
    endgame_entry_state VARCHAR(16),
    total_moves INTEGER,
    pgn_raw TEXT,
    analyzed BOOLEAN DEFAULT FALSE,
    started_at TIMESTAMPTZ,          -- from the PGN header; played_at is the end time
    rated SMALLINT,                  -- 1 rated, 0 unrated; NULL until known (treated as rated)
    variations TEXT                  -- your own analysis lines, JSON (backend/variations.py)
);

CREATE TABLE IF NOT EXISTS moves (
    game_id VARCHAR(64) REFERENCES games(game_id) ON DELETE CASCADE,
    ply INTEGER NOT NULL,
    move_san VARCHAR(16) NOT NULL,
    phase VARCHAR(12) NOT NULL,
    eval_cp INTEGER,
    win_pct_drop REAL,
    classification VARCHAR(16),
    time_spent_sec REAL,
    is_player BOOLEAN DEFAULT TRUE,
    clock_sec REAL,           -- clock remaining after the move (from [%clk])
    alt_eval_cp INTEGER,      -- second-best engine line before the move (player POV)
    best_move_san VARCHAR(16),  -- engine's top move in the position before this ply
    best_line VARCHAR(255),     -- its principal variation (space-separated SAN)
    alt_move_san VARCHAR(16),   -- engine's second choice
    PRIMARY KEY (game_id, ply)
);

CREATE INDEX IF NOT EXISTS idx_games_played_at ON games(played_at);
CREATE INDEX IF NOT EXISTS idx_games_opening ON games(player_color, eco_code);
CREATE INDEX IF NOT EXISTS idx_games_hour ON games(hour_of_day);
CREATE INDEX IF NOT EXISTS idx_games_loss_cause ON games(loss_cause);
CREATE INDEX IF NOT EXISTS idx_games_win_cause ON games(win_cause);
CREATE INDEX IF NOT EXISTS idx_games_game_flow ON games(game_flow);
CREATE INDEX IF NOT EXISTS idx_moves_classification ON moves(classification, phase, is_player);
