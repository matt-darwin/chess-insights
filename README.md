# Chess Insights — Self-Hosted Chess.com Analytics & Stockfish Review Platform

A containerized full-stack analytics dashboard and engine-backed game review platform for your **Chess.com** games. It automatically ingests your full PGN archive, runs parallel **Stockfish** move-by-move evaluations, classifies every move and game trajectory, and provides an interactive React dashboard with dual **Chess.com (CAPS)** and **Lichess** accuracy scales.

---

## Table of Contents
1. [Architecture & Repository Layout](#architecture--repository-layout)
2. [Prerequisites](#prerequisites)
3. [Quick Start Installation](#quick-start-installation)
4. [Configuration Reference (`.env`)](#configuration-reference-env)
5. [Ingesting & Analyzing Games](#ingesting--analyzing-games)
   - [Initial Full Backfill](#initial-full-backfill)
   - [Daily / Incremental Syncs](#daily--incremental-syncs)
   - [Metadata-Only Sync (No Engine)](#metadata-only-sync-no-engine)
   - [Running `ingest.py` Directly on Host](#running-ingestpy-directly-on-host)
6. [Using the Dashboard](#using-the-dashboard)
   - [Accuracy Scales (Chess.com CAPS vs. Lichess)](#accuracy-scales-chesscom-caps-vs-lichess)
   - [Global Filters & Interactive Drill-Downs](#global-filters--interactive-drill-downs)
   - [Analytics Modules](#analytics-modules)
   - [Individual Game Replay & Stockfish Modal](#individual-game-replay--stockfish-modal)
7. [REST API Reference](#rest-api-reference)
8. [Upgrading & Maintenance](#upgrading--maintenance)
9. [Troubleshooting](#troubleshooting)

---

## Architecture & Repository Layout

```text
chess-insights/
├── docker-compose.yml       # Orchestrates Postgres, FastAPI backend, Nginx/React UI, and Worker
├── init.sql                 # Initial PostgreSQL schema (games & moves tables + indexes)
├── .env.example             # Template for environment variables
├── ingest.py                # Chess.com API fetcher + parallel Stockfish analysis worker
├── Dockerfile.worker        # Python 3.12 + Stockfish image for ingestion/analysis jobs
├── run-worker.sh            # Helper script to build and run the worker container
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── main.py              # FastAPI REST API + automatic schema migrations
└── frontend/
    ├── Dockerfile
    ├── nginx.conf           # Serves React build & reverse-proxies /api/* to backend:8000
    ├── package.json
    └── src/
        ├── App.jsx          # Main analytics dashboard, charts, filters & game explorer
        └── GameModal.jsx    # Interactive PGN board replay, eval chart & move breakdown
```

### Services & Ports
| Service | Container Name | Default Port | Description |
| :--- | :--- | :--- | :--- |
| **postgres** | `chess_insights_db` | `5432` | PostgreSQL 16 database persisted in Docker volume `chess_pgdata` |
| **backend** | `chess_insights_api` | `8000` | FastAPI analytics server (auto-runs idempotent schema migrations on boot) |
| **frontend** | `chess_insights_ui` | `3000` | React + Vite + Tailwind + Recharts UI served via Nginx |
| **worker** | `chess_insights_worker` | — | On-demand profile (`--profile worker`) that fetches Chess.com archives & runs Stockfish |

---

## Prerequisites

* **Git** (`git --version`)
* **Docker** and **Docker Compose v2** (`docker compose version`)
* **RAM Recommendation:** Allocate at least **4–8 GB** of memory to Docker when running multi-worker Stockfish analysis (see [Troubleshooting](#troubleshooting) if you hit OOM kills).
* A public **Chess.com** username.

---

## Quick Start Installation

1. **Clone the repository and enter the project directory:**
   ```bash
   git clone https://github.com/matt-darwin/chess-insights.git
   cd chess-insights
   ```

2. **Create your `.env` file from the example template:**
   ```bash
   cp .env.example .env
   ```

3. **Edit `.env` and set your Chess.com username and contact email** (required by Chess.com's Public API `User-Agent` policy):
   ```env
   CHESS_USERNAME=your_chess_com_username
   CONTACT_EMAIL=you@example.com
   ```

4. **Start the core stack (PostgreSQL, FastAPI backend, and React frontend):**
   ```bash
   docker compose up -d --build postgres backend frontend
   ```

5. **Run the worker to download your Chess.com games and evaluate them with Stockfish:**
   ```bash
   chmod +x run-worker.sh
   ./run-worker.sh 4
   ```
   *(Pass the desired number of parallel Stockfish worker processes as the first argument, e.g., `./run-worker.sh 4` or `./run-worker.sh 6`.)*

6. **Open the dashboard in your browser:**
   * **Web UI:** [http://localhost:3000](http://localhost:3000)
   * **API Health Check:** [http://localhost:8000/api/health](http://localhost:8000/api/health)

---

## Configuration Reference (`.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CHESS_USERNAME` | `your_chess_com_username` | Target Chess.com username whose public monthly archives will be imported. |
| `CONTACT_EMAIL` | `you@example.com` | Included in HTTP `User-Agent` headers sent to `api.chess.com`. |
| `DB_DSN` | `postgresql://chess_user:chess_password@localhost:5432/chess_insights` | Postgres connection string (automatically overridden inside Docker Compose to use `@postgres:5432`). |
| `ANALYSIS_WORKERS` | `11` (or CPU count − 1) | Number of parallel Python/Stockfish worker processes. Set to `4`–`8` on laptops/Docker Desktop. |
| `ENGINE_NODES` | `25000` | Maximum Stockfish search nodes per ply (`25000` balances high accuracy with ~6–12 games/sec throughput). |
| `ENGINE_TIME_CAP` | `0.04` | Hard per-move time cap in seconds (`0.04` = 40 ms max per ply). |
| `ENGINE_HASH_MB` | `128` | Transposition table size in MB **per worker**. Keep at `32`–`128` MB (`workers × hash` must fit comfortably in Docker RAM). |
| `SKIP_OPENING_PLIES` | `8` | Skips Stockfish evaluation on the first *N* plies (4 full moves) to accelerate ingestion while still classifying book deviations. |
| `ANALYSIS_BATCH_LIMIT` | `25000` | Maximum unanalyzed games processed in a single worker invocation. |
| `COMMIT_CHUNK_SIZE` | `50` | Number of analyzed games committed to PostgreSQL per transaction batch. |
| `SYNC_ONLY` | `false` | When `true`, fetches new PGNs and metadata from Chess.com without running Stockfish. |
| `REANALYZE_ALL` | `false` | When `true`, re-runs MultiPV=2 Stockfish classification across previously analyzed games. |
| `ONLY_LATEST_ARCHIVE` | `false` | When `true`, polls only the most recent monthly Chess.com archive instead of all historical months. |
| `ARCHIVES_LIMIT` | `0` | If `> 0`, fetches only the *N* most recent monthly archives (e.g., `2` at the start of a new month). |

---

## Ingesting & Analyzing Games

All ingestion runs are **idempotent** (`ON CONFLICT DO NOTHING` on `game_id`). Already-stored games are never duplicated, and already-analyzed games are skipped automatically.

### Initial Full Backfill
Fetches every historical monthly archive for `CHESS_USERNAME` and evaluates all unanalyzed games:
```bash
./run-worker.sh 4
```
Because results are committed every `COMMIT_CHUNK_SIZE` (50) games, you can refresh [http://localhost:3000](http://localhost:3000) while a large backfill is in progress to see games appear incrementally.

### Daily / Incremental Syncs
Poll only your latest monthly archive (~1 second network fetch) and run Stockfish only on newly played games:
```bash
docker compose --profile worker run --rm -e ONLY_LATEST_ARCHIVE=true -e ANALYSIS_WORKERS=4 worker
```
Around the first few days of a new calendar month, use `ARCHIVES_LIMIT=2` to cover both the new month and the end of the previous month:
```bash
docker compose --profile worker run --rm -e ARCHIVES_LIMIT=2 -e ANALYSIS_WORKERS=4 worker
```

### Metadata-Only Sync (No Engine)
Import all games, ratings, openings, terminations, and official Chess.com CAPS accuracies immediately without waiting for Stockfish:
```bash
docker compose --profile worker run --rm -e SYNC_ONLY=true worker
```

### Running `ingest.py` Directly on Host
If you have Python 3.11+ and `stockfish` installed locally (e.g., via `brew install stockfish` or `apt install stockfish`), you can run the pipeline outside Docker against the exposed Postgres port (`localhost:5432`):
```bash
pip install -r requirements.txt
python ingest.py
```

---

## Using the Dashboard

### Accuracy Scales (Chess.com CAPS vs. Lichess)
Every game and aggregate metric tracks **both** major accuracy formulas side by side:
* **Chess.com Scale (`CAPS`):** Uses official Chess.com API accuracy when available in the archive, falling back to a calibrated CAPS2 win-percentage-drop curve (`103.1668 * exp(-0.04354 * win_drop) - 3.1669`).
* **Lichess Scale (`Lich`):** Computes harmonic/weighted win-percentage-loss accuracy across moves using Lichess's `win% = 50 + 50 * (2 / (1 + exp(-0.00368208 * cp)) - 1)` curve.

Use the **Accuracy Scale** selector in the top filter bar to switch the primary chart axis between **Chess.com** and **Lichess**. In the **Top Opening Families**, **Sub-Variations**, **Games Explorer**, and **Individual Game Replay**, both scales are displayed simultaneously for both **You** and your **Opponent** along with the accuracy differential (`Diff`).

### Global Filters & Interactive Drill-Downs
All charts and tables respond dynamically to the top filter bar—and **clicking almost any bar, slice, or row filters the entire dashboard**:
* **Date Range & Quick Presets:** Filter by custom start/end dates or one-click presets (`7D`, `30D`, `90D`, `YTD`, `All`).
* **Time Control:** Filter by `bullet`, `blitz`, `rapid`, `daily`, or specific time control strings (e.g., `180`, `600`).
* **Color & Result:** Filter by `white`/`black` and `win`/`loss`/`draw`.
* **Opening Family & Sub-Variation:** Select from the dropdown or click any row in **Top Opening Families** (and expand **Variants** to isolate an exact ECO variation).
* **Outcome, Cause & Game Flow:** Click bars in *Why I Won*, *Why I Lost*, *Win Outcomes*, or *Game Dynamics & Lead Trajectory* (e.g., `Smooth Win`, `Comeback Win`, `Thrown Lead`, `One-Move Blunder`, `Time Scramble`).
* **Accuracy & Move-Count Buckets:** Click any 10% accuracy bucket or move-length bucket to inspect those exact games.

### Analytics Modules
* **Rating & Performance KPIs:** Current/peak rating, overall W/D/L record, average accuracy (Me vs. Opp), and accuracy differential.
* **Win/Loss Cause & Trajectory Breakdown:** Distinguishes checkmates, resignations, timeouts, abandonments, blunders, tactical collapses, and endgame conversions.
* **Accuracy Distributions & Differential Curve:** Win rate across 10% accuracy bands and `My Acc − Opp Acc` differential buckets.
* **Time of Day & Game Length:** Performance by UTC hour and game move count.
* **Opening Repertoire & Mistake Explorer:** Win rates, Chess.com vs. Lichess accuracies for both sides, book-exit tracking (`Left Book First`), and recurring opening mistakes/blunders grouped by family and variant.
* **Games Explorer:** Paginated, filterable game log with move counts, book depth, dual-scale accuracies, and one-click replay.

### Individual Game Replay & Stockfish Modal
Click any game row (or its **Replay** button) to open the interactive board modal:
* Step through moves with on-screen controls or **Left/Right/Up/Down arrow keys**, flip board orientation, and copy raw PGN.
* View the interactive **Evaluation Swing Chart** across plies.
* Compare **Chess.com (CAPS)** and **Lichess** accuracies and differentials for both **You** and **Opponent**, alongside per-side move quality tallies (`!!` Brilliant, `!` Great, `?!` Inaccuracy, `?` Mistake, `??` Blunder).
* Inspect move-by-move centipawn evaluations, win-percentage drops, move classifications, and clock time spent per move.

---

## REST API Reference

The FastAPI backend exposes interactive Swagger docs at [http://localhost:8000/docs](http://localhost:8000/docs) and the following endpoints:

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Database connectivity check and total/analyzed game counts. |
| `GET` | `/api/ratings-summary` | Latest and peak ratings per time class (`bullet`, `blitz`, `rapid`, `daily`). |
| `GET` | `/api/openings` | Hierarchical list of opening families, ECO codes, and sub-variations with game counts. |
| `GET` | `/api/insights` | Aggregated KPIs, distributions, opening breakdowns, phase move quality, and mistake stats for active filters. |
| `GET` | `/api/games` | Paginated game list supporting all dashboard filter query parameters. |
| `GET` | `/api/games/{game_id}` | Full game metadata, raw PGN, dual-scale accuracies, and ply-by-ply Stockfish evaluations. |

---

## Upgrading & Maintenance

When pulling the latest changes from the repository:
1. Pull the latest updates (your `.env` and Docker volume `chess_pgdata` remain intact):
   ```bash
   git pull origin main
   ```
2. Rebuild and restart the application containers:
   ```bash
   docker compose up -d --build backend frontend
   ```
   *(The backend automatically applies any new database column migrations on startup.)*
3. If `ingest.py` was updated, rebuild and run the worker:
   ```bash
   ./run-worker.sh 4
   ```

---

## Troubleshooting

* **Worker exits with `EngineTerminatedError: engine process died unexpectedly (exit code: -9)`:**
  * **Cause:** Linux OOM killer terminated Stockfish because `ANALYSIS_WORKERS × ENGINE_HASH_MB` exceeded available Docker RAM (e.g., 11 workers × 512 MB = 5.6 GB hash + ~1 GB NNUE weights).
  * **Fix:** Lower `ENGINE_HASH_MB=32` (or `64`) and `ANALYSIS_WORKERS=4` (or `6`) in `.env`. At `ENGINE_NODES=25000`, 32 MB hash per worker provides full search speed while keeping total RAM under ~700 MB.
* **No games appear after running `docker compose up`:**
  * `docker compose up` starts the database, API, and UI, while ingestion runs under the `worker` profile. Run `./run-worker.sh 4` to populate the database.
* **Chess.com API rate-limiting (`HTTP 429` or `403`):**
  * Ensure `CONTACT_EMAIL` is set to a valid email address in `.env`. `ingest.py` automatically throttles requests and retries transient HTTP 429/5xx responses with exponential backoff.
* **Port `3000`, `8000`, or `5432` already in use:**
  * Edit the left-hand host port mappings in `docker-compose.yml` (for example, `"3005:80"` for the frontend) and run `docker compose up -d`.
