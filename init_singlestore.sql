-- SingleStore Columnstore Schema for Chess Insights
--
-- Sharding & Sorting Design:
--   1. Both `games` and `moves` use `SHARD KEY (game_id)`.
--      - `game_id` has high cardinality and uniform distribution across partitions.
--      - Sharing the same shard key co-locates each game row with all of its ply rows
--        on the same partition, eliminating cross-node network shuffles during JOINs,
--        window functions, and point lookups (`WHERE game_id = ?`).
--      - `SHARD KEY (game_id)` is a subset of `PRIMARY KEY (game_id)` and
--        `PRIMARY KEY (game_id, ply)`, satisfying SingleStore's distributed uniqueness rule.
--   2. `games` uses `SORT KEY (played_at DESC, time_class, player_color)`.
--      - `played_at DESC` aligns with date-range filters (7D/30D/90D/YTD) for columnstore
--        segment elimination and avoids sorting for `ORDER BY played_at DESC LIMIT N`.
--      - `time_class` and `player_color` follow in low-cardinality order inside each segment.
--   3. `moves` uses `SORT KEY (game_id, ply)`.
--      - Physically orders moves contiguously by game and ply on disk for fast game replay
--        (`WHERE game_id = ? ORDER BY ply ASC`), `PARTITION BY game_id ORDER BY ply`
--        window functions, and local co-located merge joins with `games`.

CREATE DATABASE IF NOT EXISTS chess_insights;
USE chess_insights;

CREATE TABLE IF NOT EXISTS games (
    game_id VARCHAR(64) NOT NULL,
    url TEXT NOT NULL,
    played_at DATETIME(6) NOT NULL,
    hour_of_day SMALLINT NOT NULL,
    day_of_week SMALLINT NOT NULL,
    time_class VARCHAR(16) NOT NULL,
    time_control VARCHAR(32) NOT NULL,
    player_color VARCHAR(5) NOT NULL,
    player_rating INT,
    opponent_rating INT,
    result VARCHAR(10) NOT NULL,
    termination VARCHAR(32),
    win_termination VARCHAR(32),
    eco_code VARCHAR(8),
    opening_name TEXT,
    api_accuracy FLOAT,
    computed_accuracy FLOAT,
    opp_api_accuracy FLOAT,
    opp_computed_accuracy FLOAT,
    caps_accuracy FLOAT,
    opp_caps_accuracy FLOAT,
    loss_cause VARCHAR(32),
    win_cause VARCHAR(32),
    game_flow VARCHAR(32),
    end_phase VARCHAR(16),
    endgame_entry_state VARCHAR(16),
    total_moves INT,
    pgn_raw LONGTEXT,
    analyzed BOOLEAN DEFAULT FALSE,
    started_at DATETIME(6),          -- from the PGN header; played_at is the end time
    rated SMALLINT,                  -- 1 rated, 0 unrated; NULL until known (treated as rated)
    variations LONGTEXT,             -- your own analysis lines, JSON (backend/variations.py)
    PRIMARY KEY (game_id),
    SHARD KEY (game_id),
    SORT KEY (played_at DESC, time_class, player_color)
);

CREATE TABLE IF NOT EXISTS moves (
    game_id VARCHAR(64) NOT NULL,
    ply INT NOT NULL,
    move_san VARCHAR(16) NOT NULL,
    phase VARCHAR(12) NOT NULL,
    eval_cp INT,
    win_pct_drop FLOAT,
    classification VARCHAR(16),
    time_spent_sec FLOAT,
    is_player BOOLEAN DEFAULT TRUE,
    clock_sec FLOAT,          -- clock remaining after the move (from [%clk])
    alt_eval_cp INT,          -- second-best engine line before the move (player POV)
    best_move_san VARCHAR(16),  -- engine's top move in the position before this ply
    best_line VARCHAR(255),     -- its principal variation (space-separated SAN)
    alt_move_san VARCHAR(16),   -- engine's second choice
    PRIMARY KEY (game_id, ply),
    SHARD KEY (game_id),
    SORT KEY (game_id, ply)
);
