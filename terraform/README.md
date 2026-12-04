# Chess Insights: Google Cloud Deployment

This directory deploys Chess Insights to Google Cloud with Terraform. The deployment scales to zero and is private behind Google sign-in. With a free database it typically costs **$0/month** (see [Costs](#costs)).

| Component | Google Cloud resource | Notes |
| :--- | :--- | :--- |
| **App** (`chess-insights-app`) | Cloud Run service (1 vCPU, 512 MiB, `min_instances = 0`) | React dashboard + FastAPI in one container (`Dockerfile.app`) |
| **Sign-in** | Identity-Aware Proxy (IAP) on the Cloud Run service | Google sign-in. Only accounts in `iap_members` get in; the service has no public access |
| **Worker** (`chess-insights-worker`) | Cloud Run job (8 vCPU, 8 GiB, 8 Stockfish processes using the official AVX2 build) | Started from the dashboard's Data page or Cloud Scheduler; billed only while running |
| **Scheduler** *(optional)* | Cloud Scheduler | Daily incremental sync (`enable_scheduler = true`) |
| **Images** | Artifact Registry (`chess-insights`) | Keeps the 3 most recent versions |
| **Secrets** | Secret Manager (`chess-insights-db-dsn`) | Database connection string, readable only by the app and worker |
| **Database** | SingleStore Free Shared Tier **or** Neon Postgres | Hosted outside GCP. Default region `us-east4` (Ashburn) sits next to SingleStore's free tier in AWS `us-east-1` |

---

## Contents
1. [Choose your options](#1-choose-your-options)
2. [Install the tools](#2-install-the-tools)
3. [Create the GCP project](#3-create-the-gcp-project)
4. [Set up the database](#4-set-up-the-database)
5. [Configure `terraform.tfvars`](#5-configure-terraformtfvars)
6. [Set up sign-in (personal Google accounts only)](#6-set-up-sign-in-personal-google-accounts-only)
7. [Deploy](#7-deploy)
8. [Load your games](#8-load-your-games)
9. [Operations](#operations)
10. [Costs](#costs)
11. [Security notes](#security-notes)
12. [Troubleshooting](#troubleshooting)

---

## 1. Choose your options

| Decision | Options | Recommendation |
| :--- | :--- | :--- |
| **Database** | **A.** SingleStore Free Shared Tier (you create it in the SingleStore portal and give Terraform its DSN)<br>**B.** Neon Postgres free tier (Terraform creates it with your Neon API key) | **A**: generous free tier, already the reference setup. Use **B** if you prefer Postgres. |
| **Who signs in** | **Organization accounts:** users belong to the Google Workspace / Cloud Identity organization that owns the project<br>**Personal accounts:** e.g. `@gmail.com`, or anyone outside that organization | Personal accounts need the one-time OAuth client setup in [step 6](#6-set-up-sign-in-personal-google-accounts-only). Organization-only access works without it. |
| **Daily sync** | On (Cloud Scheduler) or off (sync manually from the Data page) | Off to start; turn on later with `enable_scheduler = true`. |

---

## 2. Install the tools

* **Google Cloud CLI** (`gcloud`): `brew install --cask gcloud-cli` on macOS, or see [cloud.google.com/sdk/docs/install](https://cloud.google.com/sdk/docs/install).
* **Terraform 1.5+**: `brew tap hashicorp/tap && brew install hashicorp/tap/terraform`, or see [developer.hashicorp.com/terraform/install](https://developer.hashicorp.com/terraform/install).
* **Python 3** and **Docker**: only needed to migrate an existing local database ([step 8](#8-load-your-games)).

You don't need Docker to deploy: images are built remotely by Cloud Build.

---

## 3. Create the GCP project

1. Create a project in the [Google Cloud console](https://console.cloud.google.com/projectcreate) and note its **project ID** (e.g. `chess-insights-123456`), which can differ from its display name.
2. **Link a billing account** (Billing → link project). Cloud Run, Cloud Build, Artifact Registry and Secret Manager require billing even when usage stays within their free tiers. Setting a small [budget alert](https://console.cloud.google.com/billing/budgets) (e.g. $5) is a good idea.
3. Sign in and select the project:
   ```bash
   gcloud auth login
   gcloud auth application-default login   # credentials Terraform uses
   gcloud config set project YOUR_PROJECT_ID
   ```

Terraform enables every API it needs (Cloud Run, Cloud Build, Artifact Registry, Secret Manager, IAP, Cloud Scheduler, IAM, Resource Manager).

---

## 4. Set up the database

### Option A: SingleStore Free Shared Tier
1. Sign up at [portal.singlestore.com](https://portal.singlestore.com) and create a **free (shared tier) workspace**. Free workspaces run in AWS `us-east-1`.
2. Open the workspace's **Connect** dialog and note the **host** (`svc-…-shared-dml.aws-virginia-N.svc.singlestore.com`), **port** (`3333`), **database name** (e.g. `db_yourname_xxxxx`), **user** and **password**. You can also create a dedicated user for the app.
3. Check the workspace accepts connections from anywhere (`0.0.0.0/0`). Cloud Run has no fixed outbound IP, so access is protected by TLS and the password.
4. **URL-encode the password.** Characters such as `@ : / ? # % & + = ( ) { } | ;` would otherwise break the DSN:
   ```bash
   python3 -c "import urllib.parse,getpass;print(urllib.parse.quote(getpass.getpass(), safe=''))"
   ```
5. Build the DSN. Keep the `ssl_*` options: the workspace only accepts TLS, and the client doesn't enable TLS on its own.
   ```text
   mysql://USER:ENCODED_PASSWORD@HOST:3333/DB_NAME?ssl_verify_cert=true&ssl_verify_identity=true
   ```

The app creates its tables (`games`, `moves`, `sync_runs`) on first start. Free workspaces don't allow creating databases, so the DSN must name the existing one.

### Option B: Neon Postgres free tier
1. Create an account at [console.neon.tech](https://console.neon.tech) and an API key (Account settings → API keys).
2. Export it for Terraform. Use `TF_VAR_neon_api_key`, because Terraform does not read `NEON_API_KEY`:
   ```bash
   export TF_VAR_neon_api_key="your_neon_api_key"
   ```
Terraform creates the Neon project (`aws-us-east-1`), role and database, and builds the DSN itself.

---

## 5. Configure `terraform.tfvars`

```bash
cd terraform
cp terraform.tfvars.example terraform.tfvars
```

Set at least:

```hcl
project_id     = "your-gcp-project-id"
chess_username = "your_chess_com_username"
contact_email  = "you@example.com"

iap_members  = ["user:you@gmail.com"]   # who can open the dashboard ("group:..." also works)
admin_emails = ["you@gmail.com"]        # who can start syncs on the Data page
```

**Option A (SingleStore):**
```hcl
db_backend         = "singlestore"
manage_singlestore = false
```
Pass the DSN from step 4 with `export TF_VAR_db_dsn='mysql://...'` (single quotes), or set `db_dsn = "..."` in `terraform.tfvars`. Both locations are gitignored.

**Option B (Neon):**
```hcl
db_backend  = "postgres"
manage_neon = true
```

**Optional AI coach (Google Gemini):** create a key at [Google AI Studio](https://aistudio.google.com/apikey), choosing this project, and put it in `../.env.cloud` or `../.env` as `GEMINI_API_KEY=...`. `deploy.sh` picks it up from there; alternatively set `gemini_api_key = "..."` in `terraform.tfvars` or `TF_VAR_gemini_api_key`. It is stored in Secret Manager and only the app service can read it. `gemini_model`, `gemini_fallback_models` and `gemini_deep_model` (the on-request Deep review) choose the models. Without a key the AI buttons are hidden. Only `admin_emails` see and can use them.

Other useful settings (see `variables.tf`): `region` (default `us-east4`), `worker_cpu` / `worker_memory` / `analysis_workers`, `enable_scheduler` / `scheduler_cron` / `scheduler_time_zone`.

---

## 6. Set up sign-in (personal Google accounts only)

IAP's default sign-in uses a Google-managed OAuth client that **only admits accounts in the project's organization**. Personal accounts (e.g. Gmail) get *"You don't have access"* even when listed in `iap_members`. To allow them, create your own OAuth client once:

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview) for the project and click **Get started**: app name `Chess Insights`, your support email, audience **External**, contact email.
2. **Audience → Test users → Add users**: add every account in `iap_members`. While the app is in *Testing*, only these accounts can sign in.
3. **Clients → Create client → Web application** (name e.g. `IAP chess-insights-app`), then click **Download JSON** and save the file into this `terraform/` directory. `client_secret*.json` is gitignored and excluded from Cloud Build uploads.
4. Edit the client and add this **Authorized redirect URI** (using the client ID shown on the page):
   ```text
   https://iap.googleapis.com/v1/oauth/clientIds/CLIENT_ID:handleRedirect
   ```

`deploy.sh` applies this client to IAP on every run (`gcloud iap settings set`). You can do this step after the first deploy: just re-run `./deploy.sh`.

**Optional: publish the app instead of maintaining test users.** While the app is in *Testing*, every person must also be added as a test user (max 100), the console may refuse some accounts, and sign-ins can expire after 7 days. Publishing removes the test-user list. Access is still limited to `iap_members` by IAP, and an app using only the default sign-in scopes needs no Google verification. To publish:
1. **Branding:** optionally upload `branding/logo-120.png` as the app logo (Google may then require brand verification, which needs a domain you own; skip the logo to publish without it). Fill in the app name, support email, **homepage** (e.g. `https://github.com/<you>/chess-insights`) and **privacy policy** (e.g. `https://github.com/<you>/chess-insights/blob/main/PRIVACY.md`), and add their domain (`github.com`) under **Authorized domains**.
2. **Audience → Publish app → Confirm.**

---

## 7. Deploy

```bash
./deploy.sh
```

It runs four steps:
1. `terraform init`.
2. Enables the APIs and creates the Artifact Registry repository and the Cloud Build service account.
3. Builds the `app` and `worker` images in Cloud Build (about 2 minutes), each tagged `<UTC timestamp>-<git sha>` so Cloud Run always rolls out the new version. The tag is recorded in `deploy.auto.tfvars`.
4. `terraform apply` for everything else, then applies the IAP OAuth client (if present).

When it finishes it prints the **dashboard URL**. Open it and sign in with an account from `iap_members`.

On a brand-new project, Cloud Build can reject builds for a few minutes after its API is enabled (`PERMISSION_DENIED … serviceusage.services.use`). `deploy.sh` retries automatically for up to 5 minutes.

---

## 8. Load your games

Choose one:

* **From the dashboard:** open **Data** (`<dashboard_url>/#/data`), choose **Full history** and press **Start sync**. This starts the Cloud Run worker job. A full import of ~20k games takes roughly 30–40 minutes, and the page shows live progress.
* **From the command line:**
  ```bash
  eval "$(terraform output -raw run_full_backfill_command)"
  ```
* **Migrate an existing local database** (Option A only): copy your local Postgres data into the SingleStore workspace. Run this from the repository root with the local stack's Postgres running:
  ```bash
  docker compose start postgres   # or: docker start chess_insights_db
  docker compose --profile worker run --rm --no-deps worker \
    python -u migrate_pg_to_singlestore.py \
      --source-dsn postgresql://chess_user:chess_password@postgres:5432/chess_insights \
      --target-dsn 'mysql://USER:ENCODED_PASSWORD@HOST:3333/DB_NAME?ssl_verify_cert=true&ssl_verify_identity=true'
  ```
  It upserts in batches and verifies row counts. 22k games / 1.4M moves takes about 4 minutes over the internet.

---

## Operations

| Task | How |
| :--- | :--- |
| Deploy code changes | `./deploy.sh` (rebuilds images, rolls out new revisions) |
| Give someone access | Add `"user:their@email"` to `iap_members` (and to the OAuth app's test users, for personal accounts), then `./deploy.sh` or `terraform apply` |
| Let someone start syncs | Add their email to `admin_emails`, then `terraform apply` |
| Turn on the daily sync | `enable_scheduler = true` (optionally `scheduler_cron`, `scheduler_time_zone`), then `terraform apply` |
| Run a sync from the CLI | `eval "$(terraform output -raw run_incremental_sync_command)"` (last two months) |
| After upgrading | Open **Data** and run **Reclassify moves** once: it adds misses, refreshes brilliant/great, and fills clock times for the time-pressure charts |
| Worker run history | `gcloud run jobs executions list --job chess-insights-worker --region us-east4` |
| Logs | Cloud console → Cloud Run → service / job → Logs, or `gcloud logging read 'resource.type="cloud_run_job"' --limit 50` |
| Tear down | `terraform destroy`. Then delete the OAuth client / consent screen in the console, and the database in SingleStore or Neon if no longer needed |

---

## Costs

For one person's usage this normally stays within the free tiers:

| Item | Free allowance | Typical use |
| :--- | :--- | :--- |
| Cloud Run (app + worker job) | 180k vCPU-seconds and 360k GiB-seconds per month | Daily syncs of a few minutes on 8 vCPU ≈ 45k vCPU-s/month; a full re-analysis of ~22k games ≈ 1¾ h ≈ 50k vCPU-s (about $1 if past the free tier); *Reclassify moves* ≈ 1k |
| Cloud Build | 2,500 build-minutes per month | ~2 minutes per deploy |
| Artifact Registry | 0.5 GB storage | Cleanup keeps 3 versions per image |
| Secret Manager, IAP, Cloud Scheduler | 6 secret versions / free / 3 jobs | 2 secrets (DSN, Gemini key) / 1 service / ≤1 job |
| Gemini API (optional AI coach) | Free tier: per-minute and daily request limits per project | One request per review; saved reviews are reused for free |
| SingleStore Free Shared Tier / Neon free tier | Free | ~40 MB for 22k games |

Outbound traffic to the database is a few MB per month. Check current pricing pages before relying on these numbers.

---

## Security notes

* **The service is private.** Only IAP may invoke it, and only `iap_members` pass IAP. The app also verifies IAP's signed JWT on every request (`AUTH_MODE=iap`), and only `admin_emails` can start or cancel runs. `/api/health` is the only path the app serves without an identity, for Cloud Run's startup probe; from outside it is still behind IAP.
* **Secrets stay out of git and builds.** These hold credentials and are gitignored, excluded from Cloud Build uploads (`.gcloudignore`) and from images (`.dockerignore`):

  | File | Contains |
  | :--- | :--- |
  | `terraform.tfvars` | Database DSN and Gemini API key (if set there) |
  | `terraform.tfstate*` | DSN, Gemini API key, generated passwords |
  | `client_secret*.json` | OAuth client secret |
  | `deploy.auto.tfvars` | Deployed image tag (not secret) |
  | `../.env*` | Local configuration, including cloud DSNs and the Gemini API key |
* **Terraform state is local.** For safety and to deploy from more than one machine, consider a [GCS backend](https://developer.hashicorp.com/terraform/language/backend/gcs).

---

## Troubleshooting

| Symptom | Cause and fix |
| :--- | :--- |
| *"You don't have access"* after signing in | The account isn't in `iap_members`, or it's a personal account and IAP is still using the Google-managed OAuth client. Do [step 6](#6-set-up-sign-in-personal-google-accounts-only) and re-run `./deploy.sh`. Also check the error page names the account you expect. |
| Google shows `redirect_uri_mismatch` | The client's redirect URI must be exactly `https://iap.googleapis.com/v1/oauth/clientIds/CLIENT_ID:handleRedirect`. |
| Page or API returns `401 Invalid IAP assertion` | The app rejected IAP's JWT. Check `terraform output iap_audience` matches the audience in the error message. |
| `deploy.sh` fails with `PERMISSION_DENIED` during the build | Cloud Build is still provisioning on a new project; `deploy.sh` retries. If it keeps failing, wait a few minutes and run it again. |
| Worker job fails with `Access denied for user` | Wrong password, or the password isn't URL-encoded in the DSN. Update `db_dsn` / `TF_VAR_db_dsn` and `terraform apply` (the Secret Manager version updates). |
| Connection rejected as insecure, or `Access denied` with a correct password | The DSN may be missing `?ssl_verify_cert=true&ssl_verify_identity=true`. Users created with `REQUIRE SSL` (the free tier default) only accept TLS. |
| `In order to use shared tier you need to select a database by default` | The DSN must include the workspace's database name after the port. |
| Data page run stuck at *queued* | Check `gcloud run jobs executions list --job chess-insights-worker`. Runs with no progress for 20 minutes are marked failed automatically. |
