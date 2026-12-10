# Chess Insights: Chess.com Analytics & Stockfish Review Platform

A full-stack analytics dashboard and engine-backed game review platform for your **Chess.com** games. It imports your full PGN archive, runs parallel **Stockfish** move-by-move evaluation, classifies every move and game trajectory, and provides an interactive React dashboard with both **Chess.com (CAPS)** and **Lichess** accuracy scales.

Run it locally with Docker (on **PostgreSQL** or **SingleStore**), or deploy it privately to **Google Cloud**, where it typically costs nothing on free tiers.

![Chess Insights dashboard: filters and current ratings by time control](docs/screenshots/overview.png)

---

## Table of Contents
1. [Choose a Setup](#choose-a-setup)
2. [Prerequisites](#prerequisites)
3. [Installation](#installation)
   - [Option 1: Local with PostgreSQL](#option-1-local-with-postgresql-default)
   - [Option 2: Local with SingleStore](#option-2-local-with-singlestore)
   - [Option 3: Local app + SingleStore Free Shared Tier](#option-3-local-app--singlestore-free-shared-tier)
   - [Option 4: Google Cloud deployment](#option-4-google-cloud-deployment)
4. [Loading & Analyzing Games](#loading--analyzing-games)
5. [Using the Dashboard](#using-the-dashboard)
   - [Dashboard Tour](#dashboard-tour)
6. [Configuration Reference](#configuration-reference)
7. [Privacy](#privacy)
8. [Architecture & Repository Layout](#architecture--repository-layout)
9. [REST API Reference](#rest-api-reference)
10. [Upgrading & Maintenance](#upgrading--maintenance)
11. [Troubleshooting](#troubleshooting)

---

## Choose a Setup

| Option | App runs | Database | Sign-in | Best for |
| :--- | :--- | :--- | :--- | :--- |
| **1. Local + PostgreSQL** | Docker on your machine | Postgres container | None | Quickest start |
| **2. Local + SingleStore** | Docker on your machine | SingleStore dev container | None | Trying SingleStore locally |
| **3. Local + cloud SingleStore** | Docker on your machine | SingleStore Free Shared Tier | None | Sharing one database between your laptop and the cloud deployment |
| **4. Google Cloud** | Cloud Run (scale to zero) | SingleStore Free Shared Tier **or** Neon Postgres | Google sign-in (IAP) | Private access from anywhere |

You can move between them: [`migrate_pg_to_singlestore.py`](#migrating-postgresql-to-singlestore) copies a Postgres database into SingleStore.

---

## Prerequisites

**All options**
* A public **Chess.com** username.
* **Git** (`git --version`).

**Options 1–3 (local)**
* **Docker** with **Docker Compose v2.24+** (`docker compose version`). Docker Desktop, Colima and OrbStack all work.
* **4–8 GB of memory for Docker** when running multi-process Stockfish analysis (see [Troubleshooting](#troubleshooting)).

**Option 4 (Google Cloud)**
* A Google Cloud account with **billing enabled** (usage normally stays within free tiers).
* **Google Cloud CLI** (`gcloud`) and **Terraform 1.5+**. Docker is not needed: images are built in Cloud Build.

---

## Installation

Start by cloning the repository and creating your `.env`:

```bash
git clone https://github.com/matt-darwin/chess-insights.git
cd chess-insights
cp .env.example .env
```

Edit `.env` and set your Chess.com username and a contact email. Chess.com's public API asks clients to identify themselves in the `User-Agent`:

```env
CHESS_USERNAME=your_chess_com_username
CONTACT_EMAIL=you@example.com
```

### Option 1: Local with PostgreSQL (default)

```bash
docker compose up -d --build
```

This starts `postgres`, `backend` (API on port 8000), `frontend` (dashboard on port 3000) and `jobs` (runs syncs started from the dashboard). Then:

1. Open **[http://localhost:3000](http://localhost:3000)**.
2. Click **Data**, choose **Full history** and press **Start sync** to import and analyze your games (see [Loading & Analyzing Games](#loading--analyzing-games)).

### Option 2: Local with SingleStore

1. Add these to `.env`, so plain `docker compose` and `./run-worker.sh` use SingleStore:
   ```env
   COMPOSE_FILE=docker-compose.yml:docker-compose.singlestore.yml
   DB_BACKEND=singlestore
   DB_DSN=mysql://root:chess_password@localhost:3306/chess_insights
   DOCKER_DB_DSN=mysql://root:chess_password@singlestore:3306/chess_insights
   ```
   **On Apple Silicon** also add `SINGLESTORE_IMAGE_TAG=0.2.62`. Newer `singlestoredb-dev` images don't run under emulation; see [Troubleshooting](#troubleshooting). If you use Colima, `./scripts/colima-singlestore.sh --with-singlestore` starts Colima with the settings SingleStore needs (macOS virtualization + Rosetta, enough memory), checks the pin, and starts the container. Use `--check` to only report.
2. Start the stack:
   ```bash
   docker compose up -d --build
   ```
3. Open [http://localhost:3000](http://localhost:3000) and sync from **Data** as in Option 1. SingleStore Studio (SQL editor) is at [http://localhost:8080](http://localhost:8080) (user `root`, password `chess_password` unless you set `SINGLESTORE_PASSWORD`).

### Option 3: Local app + SingleStore Free Shared Tier

The dashboard, API and worker run locally against a free cloud SingleStore workspace. This is useful for sharing data with an [Option 4](#option-4-google-cloud-deployment) deployment.

1. **Create the workspace:** follow [terraform/README.md → Option A](terraform/README.md#option-a-singlestore-free-shared-tier). You'll end up with a DSN like:
   ```text
   mysql://USER:URL_ENCODED_PASSWORD@svc-xxxx-shared-dml.aws-virginia-N.svc.singlestore.com:3333/DB_NAME?ssl_verify_cert=true&ssl_verify_identity=true
   ```
   The password must be URL-encoded, and the `ssl_*` options are required: the workspace only accepts TLS.
2. **Create a separate env file** (e.g. `.env.cloud`, gitignored) by copying `.env`, then set:
   ```env
   ENV_FILE=.env.cloud
   COMPOSE_FILE=docker-compose.yml:docker-compose.external-db.yml
   DB_BACKEND=singlestore
   DB_DSN=mysql://...           # the DSN above (used by host-side scripts)
   DOCKER_DB_DSN=mysql://...    # the same DSN (used inside the containers)
   TARGET_S2_DSN=mysql://...    # the same DSN (target for migrate_pg_to_singlestore.py)
   ```
   `docker-compose.external-db.yml` stops compose starting a local database.
3. **Start the stack with that file:**
   ```bash
   docker compose --env-file .env.cloud up -d --build
   ENV_FILE=.env.cloud ./run-worker.sh 4   # CLI runs use the same file
   ```
4. **Load data:** sync from **Data**, or [migrate an existing local Postgres database](#migrating-postgresql-to-singlestore).

### Option 4: Google Cloud deployment

The [`terraform/`](terraform/) directory deploys a private, scale-to-zero stack:

* **Dashboard + API:** one Cloud Run service (`Dockerfile.app`) in `us-east4`, next to SingleStore's free tier in AWS `us-east-1`.
* **Sign-in:** Identity-Aware Proxy (IAP). Only Google accounts in `iap_members` can open it, and only `admin_emails` can start syncs. The app also verifies IAP's signed JWT on every request.
* **Worker:** a Cloud Run job, started from the Data page or an optional daily Cloud Scheduler trigger. It's billed only while running.
* **Database:** **SingleStore Free Shared Tier** (you supply the DSN) or **Neon** Postgres (Terraform provisions it).

**Steps.** These are summarized here; [`terraform/README.md`](terraform/README.md) has full instructions for each:

1. Install `gcloud` and Terraform, create a GCP project, link billing, then run `gcloud auth login` and `gcloud auth application-default login`.
2. Create the database: a SingleStore free workspace (copy the DSN) **or** a Neon API key (`export TF_VAR_neon_api_key=...`).
3. `cd terraform && cp terraform.tfvars.example terraform.tfvars`. Set `project_id`, `chess_username`, `contact_email`, `iap_members`, `admin_emails` and the database option.
4. **Personal Google accounts (e.g. Gmail) only:** create an OAuth client in the console and save its JSON as `terraform/client_secret*.json`. IAP's default client only admits accounts in your organization.
5. Run `./deploy.sh`. It builds the images in Cloud Build, applies Terraform and prints the dashboard URL.
6. Sign in, open **Data** and run a **Full history** sync, or migrate your local data.

---

## Loading & Analyzing Games

Every run is **idempotent**: games are upserted by `game_id`, and already-analyzed games are skipped unless re-analysis is requested.

### From the dashboard (recommended)
Click **Data** in the dashboard header (`/#/data`):

| Mode | What it does |
| :--- | :--- |
| **Last two months** *(default)* | Fetches this month's and last month's archives and runs Stockfish on new games. Covering last month means games played just before a month boundary aren't missed. |
| **Full history** | Fetches every monthly archive and analyzes anything not yet analyzed. Use for the first import. |
| **Sync only (no Stockfish)** | Fetches the last two months' games without engine analysis. Ratings, openings and Chess.com accuracies appear immediately. |
| **Reclassify moves** | Re-applies the **brilliant**, **great** and **miss** rules to all analyzed games from stored evaluations, with no engine run (about 2 minutes for 22k games). It also fills in per-move clock times for the time-pressure charts. Other classifications are kept as stored. Run it after changing the rules, or once after upgrading. |
| **Full re-analysis** | Re-runs Stockfish on every game (about 1¾ hours for ~22k games on Google Cloud; measured at 3.8 games/s on the 8-vCPU worker). Recomputes all evaluations and classifications with the current rules, and stores the engine's second-best line so great moves can be detected for every game. Older analyses used slightly different thresholds, so historical stats shift a little. |

Locally, runs execute in the `jobs` service; on Google Cloud, in the Cloud Run worker job. Only one run is active at a time, and queued runs can be cancelled. The **Recent runs** table shows live progress, duration, result and who started each run, including CLI and scheduled runs.

### From the command line
```bash
./run-worker.sh 4                                                           # full history, 4 Stockfish processes
docker compose --profile worker run --rm -e ONLY_LATEST_ARCHIVE=true worker # last two months
docker compose --profile worker run --rm -e SYNC_ONLY=true worker           # metadata only, no engine
```
Results are committed every `COMMIT_CHUNK_SIZE` (50) games, so you can refresh the dashboard during a long import.

### Running `ingest.py` directly on the host
With Python 3.11+ and Stockfish installed (`brew install stockfish` / `apt install stockfish`), run against the exposed database port:
```bash
pip install -r requirements.txt
python ingest.py
```

### Migrating PostgreSQL to SingleStore
`migrate_pg_to_singlestore.py` streams `games` and `moves` from Postgres into SingleStore in idempotent batches, creates the schema if needed (`SHARD KEY (game_id)` on both tables, `SORT KEY (played_at DESC, …)` on `games`, `SORT KEY (game_id, ply)` on `moves`) and verifies row counts.

```bash
# Into the local SingleStore container (Option 2)
docker compose --profile postgres --profile singlestore up -d postgres singlestore
docker compose --profile worker run --rm --no-deps worker python -u migrate_pg_to_singlestore.py \
  --source-dsn postgresql://chess_user:chess_password@postgres:5432/chess_insights \
  --target-dsn mysql://root:chess_password@singlestore:3306/chess_insights

# Into a SingleStore Free Shared Tier workspace (Options 3 and 4); the target comes from TARGET_S2_DSN
docker compose --env-file .env.cloud --profile worker run --rm --no-deps worker python -u migrate_pg_to_singlestore.py \
  --source-dsn postgresql://chess_user:chess_password@postgres:5432/chess_insights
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
* **Rated / Unrated:** Unrated games are left out of every stat by default. Pick **Rated + unrated** or **Unrated only** to include or study them; the selector turns amber while it's not on the default, and unrated games are labelled in the game list. The rating cards and drill-down always use rated games (unrated games don't move your rating), and sessions are still built from every game played, with only the selected games counted.
* **Date Range & Quick Presets:** Filter by custom start/end dates or one-click presets (`7D`, `30D`, `90D`, `YTD`, `All`).
* **Time Control:** Filter by `bullet`, `blitz`, `rapid`, `daily`, or specific time control strings (e.g., `180`, `600`).
* **Color & Result:** Filter by `white`/`black` and `win`/`loss`/`draw`.
* **Opening Family & Sub-Variation:** Select from the dropdown or click any row in **Top Opening Families** (and expand **Variants** to isolate an exact ECO variation).
* **Outcome, Cause & Game Flow:** Click bars in *Why I Won*, *Why I Lost*, *Win / Loss / Draw Outcomes*, or *Game Dynamics & Lead Trajectory* (e.g., `Smooth Win`, `Comeback Win`, `Thrown Lead`, `One-Move Blunder`, `Time Scramble`).
* **Accuracy & Move-Count Buckets:** Click any 10% accuracy bucket or move-length bucket to inspect those exact games.

### Dashboard Tour
The screenshots below show the author's own blitz games, which are public on Chess.com. Every chart follows the filter bar, and most have an **All / White / Black** toggle that splits just that chart by colour. Charts marked *click to filter* apply their bar or row as a dashboard-wide filter; click it again to clear it.

#### Ratings and the time-control drill-down
The top of the page shows your current rating, peak, record and best streaks for each time control. **Details** on a card opens the drill-down for that time control; **Filter** scopes the whole dashboard to it.

![Blitz period drill-down: net rating change, streaks and rating history](docs/screenshots/rating-drilldown.png)

The drill-down shows the rating change, longest win and loss streaks, current streak, and win rate and accuracy for the selected dates. Its chart plots either the daily closing rating or the last 50, 100, 200 or 500 games.

The charts below the drill-down are all scoped to that one time control, so ratings and trends compare like with like.

| | |
| :---: | :---: |
| ![Accuracy and closing rating over time](docs/screenshots/accuracy-trend.png) | ![Move quality by game phase](docs/screenshots/move-quality-phase.png) |
| **Accuracy & Closing Rating:** your accuracy, your opponents' accuracy and your rating, either by period (day, week or month, chosen from the date range) or game by game for the last 50, 100, 200 or 500 games (the game-by-game view ignores the date range). Click a game to replay it. | **Move Quality by Game Phase:** the share of your moves (or your opponents') in each class, from brilliant to blunder, in the opening, middlegame and endgame. |

![Brilliant sacrifices list](docs/screenshots/brilliant-sacrifices.png)

**Brilliant Sacrifices:** every `!!` move you played, with the phase, opening, opponent and result. Click a row to replay the game at that move.

#### Why games were won, lost or drawn

| | |
| :---: | :---: |
| ![Why I Won](docs/screenshots/why-won.png) | ![Why I Lost](docs/screenshots/why-lost.png) |
| **Why I Won** *(click to filter)*: what Stockfish says decided each win: the opponent blundered, made a mistake, was outplayed by clean play, or flagged. | **Why I Lost** *(click to filter)*: whether a loss came from your blunder, a mistake, being outplayed with only inaccuracies, or running out of time in a clean game. |

![Win, loss and draw outcomes](docs/screenshots/outcomes.png)

**Win / Loss / Draw Outcomes** *(click to filter)*: how games ended. Wins and losses end by checkmate, resignation, timeout or abandonment. Draws end by repetition, agreement, stalemate, insufficient material, timeout against insufficient material or the 50-move rule. A loss or draw method can also be picked from **Loss/Draw Method** in the filter bar.

![Game dynamics and lead trajectory](docs/screenshots/game-dynamics.png)

**Game Dynamics & Lead Trajectory** *(click to filter)*: classifies each game by how the evaluation moved: took the lead and never let go, came back from behind, threw a winning position, fell behind early and never recovered, a seesaw, or balanced throughout. Each card shows its win/draw/loss split.

#### Accuracy

| | |
| :---: | :---: |
| ![Games and win rate by my accuracy](docs/screenshots/my-accuracy.png) | ![Games and win rate by opponent accuracy](docs/screenshots/opp-accuracy.png) |
| **Games & Win Rate by My Accuracy** *(click to filter)*: how many games fall in each 10% accuracy band, and your win rate in each. | **Games & Win Rate by Opponent Accuracy** *(click to filter)*: the same, by your opponent's accuracy. |
| ![Win rate by accuracy differential](docs/screenshots/accuracy-differential.png) | ![Performance by time of day](docs/screenshots/time-of-day.png) |
| **Win Rate by Accuracy Differential:** win rate by how much more (or less) accurately you played than your opponent. | **Performance by Time of Day:** games played, win rate and accuracy for each UTC hour. |

#### Game length, endings and opponents

| | |
| :---: | :---: |
| ![Win and loss percentage by game length](docs/screenshots/game-length.png) | ![Win/draw/loss by move count](docs/screenshots/move-count-wdl.png) |
| **Win % & Loss % by Game Length** *(click to filter)*: games, win rate and loss rate by number of moves. | **Win / Draw / Loss by Move Count** *(click to filter)*: the same buckets as stacked results. |
| ![Phase where the game ended](docs/screenshots/end-phase.png) | ![Endgame conversion](docs/screenshots/endgame-conversion.png) |
| **Phase Where Game Ended** *(click to filter)*: results for games that finished in the opening, middlegame or endgame, with your average accuracy in each. | **Endgame Conversion** *(click to filter)*: results by the evaluation when the endgame began: winning (+1 or better), level, or behind (−1 or worse). Shows how well you convert advantages and save bad endgames. |
| ![Win and loss percentage by opponent rating](docs/screenshots/opp-rating.png) | ![Win/draw/loss by opponent rating](docs/screenshots/opp-rating-wdl.png) |
| **Win % & Loss % by Opponent Rating** *(click to filter)*: games, win rate and loss rate against opponents in each 100-point rating band. | **Win / Draw / Loss by Opponent Rating** *(click to filter)*: the same bands as stacked results. |

#### Openings
The opening section filters independently of the time-control charts.

![Opening accuracy and book deviation](docs/screenshots/opening-accuracy.png)

**Opening Accuracy & Book Deviation:** your accuracy on opening moves, how many book moves you play before leaving theory, and who left the book first (you, your opponent or neither) with the win rate for each. Pick a family and variation to narrow it down.

![Opening families table](docs/screenshots/opening-families.png)

**Opening Families** *(click to filter)*: every opening family you have played, per colour (the square shows white or black). It shows games, a win/draw/loss bar, win, draw and loss %, and Chess.com and Lichess accuracy for both sides with the difference.
* Win % is colour-coded: green above 50%, amber 45–50%, red below 45%.
* Click any column header to sort.
* **Min games** (default 10, remembered per browser) hides small samples.
* **Variants** drills down to individual ECO variations.

![Common opening mistakes and blunders](docs/screenshots/opening-mistakes.png)

**Common Mistakes & Blunders in the Opening** *(click to filter)*: the opening moves you get wrong most often. It shows how often you played each one, the average win-probability drop, and how often those games were lost. Click a row to see exactly those games.

#### Time Management
This section shows how you use your clock. It follows the dashboard's filters, and daily games are excluded.

![Time management summary](docs/screenshots/time-summary.png)

**Summary:**
* Your average move time.
* Average thinking time before a blunder, compared with good moves.
* The share of moves played with little time **left on the game clock**, and the blunders made then.

The time-pressure threshold defaults to under 20 s left; choose 10, 20, 30 or 60 s.

| | |
| :---: | :---: |
| ![Average time per move](docs/screenshots/time-per-move.png) | ![Thinking time by move quality](docs/screenshots/time-by-quality.png) |
| **Average Time per Move:** your time per move number against your opponents'. | **Thinking Time by Move Quality:** average seconds spent on each class of move, from brilliant to blunder. |
| ![Blunders vs clock left](docs/screenshots/blunders-clock.png) | ![Blunders vs thinking time](docs/screenshots/blunders-think.png) |
| **Blunders vs Clock Left:** blunder rate (and mistakes + misses + blunders) by time left before the move. Buckets under the time-pressure threshold are highlighted, with opponents shown for comparison. | **Blunders vs Thinking Time:** how often a move is a blunder for each amount of thinking time. |

![Your blunders by thinking time](docs/screenshots/blunders-by-think-time.png)

**Your Blunders by Thinking Time:** every blunder, grouped by how long you thought (under 2 s up to 60 s+).
* Sort by most recent, longest think or biggest swing.
* Optionally show only blunders made with under N s left on the clock.
* Click a row to replay the game.

The clock charts need per-move clock times. Newly analyzed games have them, and **Data → Reclassify moves** adds them for existing games.

#### Sessions & Streaks

![Sessions and streaks](docs/screenshots/sessions.png)

A **session** is a run of games where each one starts no more than 30 minutes after the previous one ended. A gap of 10–30 minutes is a **mini break** inside the session (marked ☕). Results are measured as **score vs rating expectation**: your score minus what your and your opponents' ratings predict, in points. That way a run of stronger opponents doesn't look like tiredness. Daily games are excluded. Sessions are built from all your games in the date range, and the charts count the games that match the other filters.

* **Summary:** number of sessions, typical and longest session, and how often you take mini breaks.
* **Performance through a session:** score vs expectation (bars) and accuracy (line) by game number, by time into the session, or by games played since the last break. The box underneath names the **fatigue point**: the first point where results fall clearly below your first three games, by at least 3 points and by more than sampling noise, and stay down. If there is no such point, it says so.
* **After wins and losses:** how the next game in the same session goes after a win, after 2+ wins, after a draw, after a loss and after 2+ losses (tilt).
* **Breaks and session length:** playing straight on vs after a mini break, and short vs long sessions. Long sessions and play after losses are partly a choice (playing on to win rating back), so treat these as patterns, not proof.
* **Recent sessions:** every session in the date range, newest first, 10 per page, with a square for each game (click to replay; faded squares are outside the other filters). **Review session** asks Gemini how the whole session went (momentum, tilt, mini breaks, fatigue and when it would have paid to stop), using a timeline of every game, plus individual reviews of every analysed game in order. Longer sessions are reviewed in blocks of 10 games (one Gemini request each): the first block arrives with the session review and the rest load in turn, with their games greyed out in the game picker until they arrive. Those game reviews are saved as each game's own review too. **Export PGN** copies the session's games for a Lichess study (see below).
* **Export PGN (Lichess study):** from the ticked games in the games list, a session strip, or a multi-game / session review. Gives one annotated PGN of the games, oldest first: chess.com's headers and clock times (`[%clk]`), Stockfish evals (`[%eval]`, from White's side), ?! / ? / ?? on inaccuracies, mistakes and blunders (! / !! on great and brilliant moves) with the engine's better line as a variation, your own analysis lines with their notes, and the saved Gemini review (summary and lesson before the first move, turning-point comments on their moves). Tick boxes choose what goes in (engine lines, engine evals, move categorisations, Gemini annotations; all on by default and remembered); clock times and your own lines are always kept. Copy it or download it as a `.pgn`, then on Lichess open a study, click **+** (Add chapter), choose **PGN** and paste: each game becomes a chapter. A study holds 64 chapters, so bigger exports are split into parts of 64.

Start times come from each game's PGN header. They are filled in for existing games when the API starts, and stored for new games at sync time.

#### Games Explorer

![Games explorer](docs/screenshots/games-explorer.png)

**Games Explorer:** a paginated log of every game matching the filters. Each game shows:
* its outcome and how it ended;
* badges for cause, game dynamics, ending phase and endgame state;
* the opening, move count and book moves, and who left book first;
* Chess.com and Lichess accuracies.

Filter it by result or opening, and click a row to replay the game. When the AI coach is on, admins also get a tick box on each row to review up to 10 games together (see [AI Coach](#ai-coach-google-gemini)).

### Move Classifications
| Class | Meaning |
| :--- | :--- |
| `!!` Brilliant | A genuine sacrifice that is (nearly) the best move, without leaving a bad position. |
| `!` Great | The best move when every alternative was much worse (the only good move), or a move that swings the game across a critical threshold. Needs the engine's second-best line. |
| Best / Good | Win probability drop of up to 2% / 5% (older analyses: 2.5% / 6%). |
| `?!` Inaccuracy, `?` Mistake, `??` Blunder | Drops of up to 10%, up to 20%, and more (older analyses: 12%, 25%). |
| `✕` Miss | Failing to punish an opponent's error. Their move gave away at least 10% and left you at 60%+, then your reply gave back at least 10% without leaving you losing (under 40%); otherwise it stays a mistake or blunder. |

### Mobile
The dashboard works on phones in both orientations. Below desktop width the secondary filters fold behind a **Filters** button. In landscape, charts are sized to fit the screen and paired two-up, and the game replay shows the board beside the analysis.

### AI Coach (Google Gemini)
With a `GEMINI_API_KEY` set, **Review with Gemini** buttons appear for admins (`admin_emails` on Google Cloud; anyone locally, or whoever has the `ADMIN_TOKEN` if one is set). Other viewers don't see them, so they can't use up the shared free-tier quota. Gemini works from the Stockfish evaluations and statistics, so it explains why things happened rather than calculating lines itself (language models can't calculate chess reliably):
* **Game replay:** a review of the game with a summary, the turning points (click one to jump the board to that move), what went well, what to work on, and a one-line lesson. Where a turning point was a mistake, Gemini names the **better move** and its idea. The move and its line always come from Stockfish (anything else Gemini suggests is replaced), and **Show line** plays the line on the board.
* **Games Explorer:** tick up to 10 games and click **Review selected with Gemini** to review them in one request, oldest first. The result opens with an overall review (what the games have in common, recurring patterns and what to work on, citing games as Game 1, Game 2…), then a pager to step through each game's own review. Clicking a turning point opens that game's replay at the move. Each game's review is also saved, so opening the game on its own shows it straight away.
* **Chat:** **Chat with Gemini** under a game review or a multi-game review, or **Chat about these** for ticked games, starts a conversation about those games. Gemini keeps the whole conversation (and the earlier review) as context, so you can follow up ("is that the same mistake as in Game 2?"). **Add games** brings more games into the discussion (up to 20). Chats are saved: **Saved Gemini chats** above the Games Explorer lists them to carry on or delete. Tick **Deep** to have Gemini 4 Hydrogen answer a message.
* **Dashboard:** under the filter bar (overall review), above the opening analytics (openings review), above Time Management (clock review) and above Sessions & Streaks (session habits, fatigue and tilt). Each covers the games matching the current filters, with a headline, strengths, weaknesses and next steps that quote the underlying numbers.

![Gemini review of several games](docs/screenshots/ai-batch-review.png)

![Chatting with Gemini about a game](docs/screenshots/ai-chat.png)

**Deep review** asks a larger model (Gemini 4 Hydrogen by default) for a more thorough answer. It is slower and often busy on the free tier, so it is only used when you click it. If it doesn't answer within 3 minutes, the normal models answer instead and the review says so.

**Free-tier quotas.** The Flash models allow about 20 requests a day each and the Flash Lite models about 500. Reviews start with Gemini 3.6 Flash and move down the fallback list; chat (one request per message) uses Gemini 3.5 Flash Lite. When a model reports that its daily quota is used up, it is skipped until the quota resets at midnight Pacific time.

Answers are saved in the database: asking again for the same game, or the same filters before new games arrive, returns instantly without using quota. **Regenerate** asks Gemini again. The free tier has per-minute and daily request limits; if one is hit, the app says so. AI commentary can be wrong; the engine numbers are the source of truth.

To enable it, create a key at [Google AI Studio](https://aistudio.google.com/apikey) (ideally in the same Google Cloud project) and set `GEMINI_API_KEY` in `.env`. For Google Cloud, `deploy.sh` picks the key up from `.env.cloud` or `.env` (or set `gemini_api_key` in `terraform.tfvars`) and stores it in Secret Manager.

### Data Page: Sync & Reclassify
Click **Data** in the header to import games, run Stockfish and reclassify moves. See [Loading & Analyzing Games](#loading--analyzing-games).

![Data page: sync, reclassify, re-analyze and recent runs](docs/screenshots/data-page.png)

### Individual Game Replay & Stockfish Modal
Click any game row (or its **Replay** button) to open the interactive board modal:

![Game replay at a brilliant move, with the Stockfish advantage graph](docs/screenshots/game-replay.png)

* Step through moves with on-screen controls or **Left/Right/Up/Down arrow keys**, flip board orientation, and copy raw PGN.
* View the interactive **Evaluation Swing Chart** across plies.
* Compare **Chess.com (CAPS)** and **Lichess** accuracies and differentials for both **You** and **Opponent**, alongside per-side move quality tallies (`!!` Brilliant, `!` Great, `?!` Inaccuracy, `?` Mistake, `??` Blunder).
* Inspect move-by-move centipawn evaluations, win-percentage drops, move classifications, and clock time spent per move.
* **Engine alternatives:** when the move on the board wasn't Stockfish's choice, a blue arrow shows the better move. The panel under the board names it (and the engine's second choice) with its line. **Show line** plays the line on the board (arrow keys step through it; Esc or **Back to game** returns).

![Engine alternative and its line](docs/screenshots/engine-line.png)

New analyses store each position's best move, line and second choice as they go. Older games get them the first time they are opened or reviewed: the API runs Stockfish on just the positions where the move cost something, which takes a few seconds once.

* **Your own lines:** play moves on the board (click a piece then a square, or drag it) to try something else. Playing the game's own next move just steps forward; any other move starts **your line** instead of that move (amber, next to the engine's blue). Keep playing to extend it, step back with the arrow keys and play a different move to change it, **Cut here** to drop the moves after the current one, add a note, or **Delete** it. Playing on from an engine line makes a copy of your own. Lines are saved with the game as you go (admins only on Google Cloud; anyone locally), every move is checked for legality, and Stockfish's verdict on where the line ends is shown. Moves with lines are marked ✎ in the move list, all of a game's lines are listed under it, and Gemini reviews and chats see them as your own analysis.

---

## Configuration Reference

Set in `.env` (or the file passed with `--env-file`). On Google Cloud, Terraform sets the equivalents; see `terraform/variables.tf`.

**Core & database**

| Variable | Default | Description |
| :--- | :--- | :--- |
| `CHESS_USERNAME` | `your_chess_com_username` | Chess.com username whose public monthly archives are imported. |
| `CONTACT_EMAIL` | `you@example.com` | Sent in the `User-Agent` to `api.chess.com`. |
| `DB_BACKEND` | `postgres` | `postgres` or `singlestore` (auto-detected from the `DB_DSN` scheme if omitted). |
| `DB_DSN` | local Postgres | Connection string used by host-side scripts: `postgresql://…` or `mysql://…` / `singlestore://…`. |
| `DOCKER_DB_DSN` | Postgres container | Connection string used inside the containers. |
| `TARGET_S2_DSN` / `SOURCE_PG_DSN` | local containers | Defaults for `migrate_pg_to_singlestore.py`. |
| `COMPOSE_FILE` | `docker-compose.yml` | Compose files to combine, e.g. `docker-compose.yml:docker-compose.singlestore.yml`. |
| `ENV_FILE` | `.env` | Env file the `jobs` / `worker` containers load. Set it to the file's own name in alternatives like `.env.cloud`. |
| `SINGLESTORE_PASSWORD` | `chess_password` | `root` password for the local SingleStore container. |
| `SINGLESTORE_IMAGE_TAG` | `latest` | `singlestoredb-dev` image tag; use `0.2.62` on Apple Silicon. |

**Analysis**

| Variable | Default | Description |
| :--- | :--- | :--- |
| `ANALYSIS_WORKERS` | CPU count − 1 | Parallel Stockfish processes. Use `4`–`8` on laptops. |
| `ENGINE_NODES` | `25000` | Maximum Stockfish search nodes per ply. |
| `ENGINE_TIME_CAP` | `0.04` | Hard per-move time cap in seconds. |
| `ENGINE_HASH_MB` | `128` | Hash table size **per worker**. `workers × hash` must fit in Docker's memory. |
| `SKIP_OPENING_PLIES` | `8` | Skips engine evaluation of the first *N* plies. |
| `ANALYSIS_BATCH_LIMIT` | `25000` | Maximum games analyzed per run. |
| `COMMIT_CHUNK_SIZE` | `50` | Analyzed games committed per database transaction. |
| `SYNC_ONLY` | `false` | CLI runs: fetch games without running Stockfish. |
| `REANALYZE_ALL` | `false` | CLI runs: re-run Stockfish on every game. |
| `ONLY_LATEST_ARCHIVE` | `false` | CLI runs: fetch only the two most recent monthly archives. |
| `ARCHIVES_LIMIT` | `0` | CLI runs: if `> 0`, fetch only the *N* most recent archives. |

**AI coach (optional)**

| Variable | Default | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(unset)* | Google Gemini API key. Without it the AI buttons are hidden. On Google Cloud, `deploy.sh` stores it in Secret Manager. |
| `GEMINI_MODEL` | `gemini-3.6-flash` | Main model for reviews and insights. |
| `GEMINI_FALLBACK_MODELS` | `gemini-3.8-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite` | Tried in order when the main model is overloaded, times out or has used its daily quota. |
| `GEMINI_CHAT_MODEL` | `gemini-3.5-flash-lite` | Model for chat replies. |
| `GEMINI_CHAT_FALLBACK_MODELS` | `gemini-3.1-flash-lite` | Tried when the chat model fails. |
| `GEMINI_THINKING_LEVEL` | `low` | Gemini thinking level; `low` keeps answers to a few seconds. Empty lets the model decide. |
| `GEMINI_TIMEOUT_SECONDS` | `60` | Per-model request timeout. |
| `GEMINI_DEEP_MODEL` | `gemini-4-hydrogen` | Model for the on-request **Deep review**. Empty hides the option. |
| `GEMINI_DEEP_TIMEOUT_SECONDS` | `180` | How long a deep review may take before the main model answers instead. |

**Runs & access control**

| Variable | Default | Description |
| :--- | :--- | :--- |
| `ADMIN_TOKEN` | *(unset)* | Local/self-hosted only: if set, starting runs requires it (entered on the Data page). |
| `AUTH_MODE` | `none` | `iap` on Cloud Run: every request must carry a valid IAP JWT for `IAP_AUDIENCE`; only `ADMIN_EMAILS` (comma-separated) may start runs. |
| `JOB_RUNNER` | `queue` | `queue` (local `jobs` service) or `cloudrun` (starts the Cloud Run job named by `WORKER_JOB`). |
| `STALE_RUN_MINUTES` | `20` | A running run with no progress for this long is marked failed. |

---

## Privacy

See [PRIVACY.md](PRIVACY.md) for what the cloud deployment stores about people who sign in (in short: your Google email, only for access control, run history and saved AI reviews), and what the optional AI coach sends to Google.

---

## Architecture & Repository Layout

```text
chess-insights/
├── docker-compose.yml               # Postgres, SingleStore (profile), API, UI, jobs listener & worker (profile)
├── docker-compose.singlestore.yml   # Override: run against the local SingleStore container
├── docker-compose.external-db.yml   # Override: run against an external/cloud database (no local DB)
├── Dockerfile.app                   # Cloud image: React build + FastAPI in one container
├── Dockerfile.worker                # Python 3.12 + Stockfish (official AVX2 build on x86): ingestion, analysis, migration
├── docker/engine-wrapper.sh         # Picks the AVX2 Stockfish build when the CPU supports it
├── init.sql / init_singlestore.sql  # Initial schemas (Postgres / SingleStore columnstore)
├── ingest.py                        # Chess.com fetcher, parallel Stockfish analysis, run executor (--listen)
├── migrate_pg_to_singlestore.py     # Postgres → SingleStore batch migration
├── run-worker.sh                    # Build and run a one-off worker (ENV_FILE=... supported)
├── scripts/colima-singlestore.sh    # Start/verify Colima with Rosetta for the SingleStore container
├── .env.example                     # Configuration template
├── .gcloudignore / .dockerignore    # Keep secrets and build output out of uploads and images
├── branding/                        # Logo source (logo.svg) + PNGs (logo-120.png for the Google OAuth branding page)
├── backend/
│   ├── main.py                      # FastAPI API (+ serves the React build when STATIC_DIR is set)
│   ├── auth.py                      # IAP JWT verification and admin checks (AUTH_MODE=iap)
│   ├── db.py                        # Postgres/SingleStore adapter and SQL dialect helpers
│   ├── jobs.py                      # sync_runs table, run lifecycle, dispatch (queue / Cloud Run)
│   ├── classification.py            # Move classification rules (shared by analysis and reclassification)
│   ├── reclassify.py                # Re-apply brilliant/great/miss rules and fill clock times (no engine)
│   ├── brilliance.py                # Brilliant-sacrifice detection
│   ├── sessions.py                  # Playing sessions, fatigue point, streak/tilt statistics
│   ├── lines.py                     # Engine best moves/lines per ply (stored by analysis, or on demand)
│   ├── ai.py                        # Gemini coach: prompts, reviews, chats, cache
│   └── Dockerfile, requirements.txt
├── frontend/
│   ├── src/Root.jsx                 # Hash router: dashboard (#/) and Data page (#/data)
│   ├── src/App.jsx                  # Analytics dashboard, filters and game explorer
│   ├── src/DataPage.jsx             # Start syncs / reclassification / re-analysis, run history
│   ├── src/TimeInsights.jsx         # Time-management charts
│   ├── src/SessionInsights.jsx      # Sessions & streaks charts
│   ├── src/AICoach.jsx, BatchReview.jsx, AIChat.jsx  # Gemini reviews, multi-game review, chat
│   ├── src/GameModal.jsx            # Board replay, eval chart and move breakdown
│   └── Dockerfile, nginx.conf.template  # Local: Nginx serves the build and proxies /api/*
└── terraform/                       # Google Cloud deployment; see terraform/README.md
```

### Local services & ports
| Service | Container | Port | Description |
| :--- | :--- | :--- | :--- |
| **postgres** | `chess_insights_db` | `5432` | PostgreSQL 16, data in volume `chess_pgdata` |
| **singlestore** | `chess_insights_s2` | `3306`, `8080`, `9000` | SingleStore dev container (profile/override), data in `chess_s2data`; Studio on `8080` |
| **backend** | `chess_insights_api` | `8000` | FastAPI; applies idempotent schema migrations on startup |
| **frontend** | `chess_insights_ui` | `3000` | React + Vite + Tailwind + Recharts, served by Nginx |
| **jobs** | `chess_insights_jobs` | — | Always-on listener that executes runs started from the Data page |
| **worker** | `chess_insights_worker` | — | One-off CLI runs (`--profile worker`, `./run-worker.sh`) |

---

## REST API Reference

Interactive docs: [http://localhost:8000/docs](http://localhost:8000/docs) (local).

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Liveness check; returns the active database backend. |
| `GET` | `/api/ratings-summary` | Latest and peak ratings per time class. |
| `GET` | `/api/openings` | Opening families, ECO codes and sub-variations with game counts. |
| `GET` | `/api/insights` | Aggregated KPIs, distributions, openings, move quality and mistakes for the active filters. |
| `GET` | `/api/games` | Paginated game list supporting all dashboard filters. |
| `GET` | `/api/games/{game_id}` | Game metadata, PGN, accuracies and ply-by-ply evaluations. |
| `POST` | `/api/games/{game_id}/variations` | Admin: save one of your own lines: `{"ply": n, "moves": ["SAN", ...], "note": ""}` (`ply` = the game move it replaces; one past the last move continues after the game). Moves are checked and the end position evaluated. Game detail returns the saved lines as `variations`. |
| `PUT` / `DELETE` | `/api/games/{game_id}/variations/{id}` | Admin: change a line's `moves` and/or `note`, or delete it. |
| `POST` | `/api/games/export-pgn` | Annotated PGNs of `game_ids` (up to 500), oldest first, for a Lichess study; `engine_lines`, `evals`, `categories`, `annotations` (default true) switch those parts off: `games` (`game_id`, `pgn`, `reviewed`), `skipped`, `chapters_per_study`. |
| `GET` | `/api/games/{game_id}/lines` | Stockfish's best move, line and second choice for each ply (computed on first request for older games). |
| `GET` | `/api/sessions` | Playing sessions (30-minute gap rule, 10-minute mini breaks) and performance by game number, time into session, games since a break, previous results, breaks and session length; fatigue point. Accepts all dashboard filters. |
| `GET` | `/api/sessions/list` | Sessions in the date range, newest first: `offset`, `limit` (default 10, max 50) plus all dashboard filters. Only sessions with a game matching the filters are listed. |
| `POST` | `/api/ai/session` | Admin: Gemini review of a session (`game_ids` = all its games, `refresh`, `deep`, `chunk`): chunk 0 = session arc, when to stop, patterns and reviews of the first 10 analysed games; chunk 1, 2, … = the next 10 each. The response gives `chunks`. |
| `POST` | `/api/ai/chat` | Admin: send a message to a Gemini chat about games (`chat_id`, `message`, `game_ids` for a new chat, `add_game_ids`, `seed`, `deep`). |
| `GET` / `DELETE` | `/api/ai/chats`, `/api/ai/chats/{chat_id}` | Admin: list, open or delete saved chats. |
| `GET` | `/api/admin/status` | Sync modes, signed-in user, admin rights, the active run and the 20 most recent runs. |
| `GET` | `/api/time-insights/blunders` | Your blunders with per-thinking-time-bucket counts; `think_bucket` (`all`, `0`–`5`), `pressure_only`, `pressure_seconds`, `sort` (`recent` \| `think` \| `drop`), `limit`, `offset`, plus all dashboard filters. |
| `GET` | `/api/time-insights` | Move times, time by move quality, error rates by clock left / thinking time, and recent time-pressure blunders. Accepts all dashboard filters plus `pressure_seconds` (default `20`). |
| `POST` | `/api/admin/runs` | Start a run: `{"task": "sync", "mode": "latest" \| "full" \| "sync_only"}`, `{"task": "reclassify"}` or `{"task": "reanalyze"}`. `409` if a run is active. |
| `POST` | `/api/admin/runs/{run_id}/cancel` | Cancel a queued run. |

Every stats endpoint accepts `rated` = `rated` (default) \| `all` \| `unrated`. `/api/ratings-summary` always uses rated games.

With `AUTH_MODE=iap`, every endpoint except `/api/health` requires a valid IAP identity, and the `POST` endpoints require an admin email.

---

## Upgrading & Maintenance

**Local:**
```bash
git pull origin main
docker compose up -d --build            # add --env-file .env.cloud for Option 3
```
The backend applies any new database columns on startup.

**Google Cloud:**
```bash
git pull origin main
cd terraform && ./deploy.sh
```

---

## Troubleshooting

* **Worker exits with `EngineTerminatedError … (exit code: -9)`:** the Linux OOM killer stopped Stockfish because `ANALYSIS_WORKERS × ENGINE_HASH_MB` exceeded Docker's memory. Lower `ENGINE_HASH_MB` (e.g. `64`) and `ANALYSIS_WORKERS` (e.g. `4`).
* **No games after `docker compose up`:** ingestion only runs when requested. Use **Data → Start sync** (or `./run-worker.sh 4`).
* **Data page run stays *queued* locally:** the `jobs` service isn't running. Start it with `docker compose up -d jobs`.
* **Chess.com `HTTP 429` / `403`:** set a real `CONTACT_EMAIL`. Requests are throttled and retried automatically.
* **SingleStore container restarts with `Fatal glibc error: CPU does not support x86-64-v3` (Apple Silicon):** `singlestoredb-dev` images after `0.2.62` require x86-64-v3 (AVX2), which neither QEMU nor Rosetta provides. Set `SINGLESTORE_IMAGE_TAG=0.2.62` (engine 9.0), or use a SingleStore Free Shared Tier workspace (Option 3). Colima users can run `./scripts/colima-singlestore.sh --check` to verify their setup.
* **A container dies with `Illegal instruction` (Apple Silicon):** `cryptography` 47+ arm64 wheels crash in Linux VMs on Apple Silicon. `backend/requirements.txt` pins `cryptography<47`; keep that pin.
* **Cloud SingleStore `Access denied`:** URL-encode the password in the DSN and keep `?ssl_verify_cert=true&ssl_verify_identity=true`; free-tier users require TLS.
* **`In order to use shared tier you need to select a database by default`:** the DSN must name the workspace database after the port.
* **Google Cloud deployment issues** (sign-in errors, Cloud Build permissions, worker failures): see [terraform/README.md → Troubleshooting](terraform/README.md#troubleshooting).
* **Port `3000`, `8000` or `5432` in use:** change the left-hand port mappings in `docker-compose.yml` (e.g. `"3005:80"`).
