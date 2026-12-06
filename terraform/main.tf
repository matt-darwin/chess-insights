terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.0"
    }
    neon = {
      source  = "kislerdm/neon"
      version = ">= 0.6.0"
    }
    singlestoredb = {
      source  = "singlestore-labs/singlestoredb"
      version = ">= 0.2.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Needed for Cloud Run's direct IAP integration (iap_enabled) and the IAP service agent.
provider "google-beta" {
  project = var.project_id
  region  = var.region
}

locals {
  use_managed_neon        = var.db_backend == "postgres" && var.manage_neon
  use_managed_singlestore = var.db_backend == "singlestore" && var.manage_singlestore

  # Build the DSN for whichever database Terraform manages; otherwise use the
  # user-supplied db_dsn (e.g. SingleStore Free Shared Tier / external Postgres).
  #  - Neon: built from our custom role (the project's connection_uri uses the owner role).
  #  - Managed SingleStore: built from the cluster endpoint + provider-generated admin password.
  # Passwords are percent-encoded with urlencode() so any reserved characters are safe.
  _safe_neon_password        = local.use_managed_neon ? urlencode(neon_role.chess_user[0].password) : ""
  _safe_singlestore_password = local.use_managed_singlestore ? urlencode(singlestoredb_cluster.chess_insights[0].admin_password) : ""

  resolved_db_dsn = (
    local.use_managed_neon
    ? format(
      "postgresql://%s:%s@%s/%s?sslmode=require",
      neon_role.chess_user[0].name,
      local._safe_neon_password,
      neon_project.chess_insights[0].database_host,
      neon_database.chess_insights[0].name,
    )
    : (
      local.use_managed_singlestore
      ? format(
        "mysql://admin:%s@%s:3306/%s",
        local._safe_singlestore_password,
        singlestoredb_cluster.chess_insights[0].endpoint,
        var.singlestore_database_name,
      )
      : var.db_dsn
    )
  )

  registry_base = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.repo.repository_id}"

  enabled_apis = toset([
    "run.googleapis.com",
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "iap.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "generativelanguage.googleapis.com", # Gemini API (AI coach)
  ])

  use_gemini = length(trimspace(var.gemini_api_key)) > 0
}

resource "google_project_service" "apis" {
  for_each           = local.enabled_apis
  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

# Dedicated Cloud Build service account. deploy.sh passes it to `gcloud builds submit`, so
# builds don't depend on which default SA a project has (legacy Cloud Build SA vs the
# Compute Engine default SA, which only exists once the Compute API is enabled).
resource "google_service_account" "build" {
  account_id   = "${var.name_prefix}-build-sa"
  display_name = "Chess Insights Cloud Build SA"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "build" {
  for_each = toset([
    "roles/artifactregistry.writer", # push images
    "roles/logging.logWriter",       # build logs (CLOUD_LOGGING_ONLY)
    "roles/storage.objectViewer",    # read the uploaded source archive
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.build.email}"
}

# ------------------------------------------------------------------------------
# Artifact Registry (keeps latest 3 versions per image to stay inside 0.5 GB free tier)
# ------------------------------------------------------------------------------
resource "google_artifact_registry_repository" "repo" {
  location      = var.region
  repository_id = var.artifact_repo_name
  description   = "Container images for Chess Insights (app, worker)"
  format        = "DOCKER"

  cleanup_policy_dry_run = false

  cleanup_policies {
    id     = "keep-recent-versions"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }

  cleanup_policies {
    id     = "delete-older-images"
    action = "DELETE"
    condition {
      older_than = "86400s"
    }
  }

  depends_on = [google_project_service.apis]
}

# ------------------------------------------------------------------------------
# Secret Manager: Database DSN (Neon PostgreSQL or SingleStore)
# ------------------------------------------------------------------------------
resource "google_secret_manager_secret" "db_dsn" {
  secret_id = "${var.name_prefix}-db-dsn"

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "db_dsn" {
  secret      = google_secret_manager_secret.db_dsn.id
  secret_data = local.resolved_db_dsn

  lifecycle {
    precondition {
      condition     = length(trimspace(local.resolved_db_dsn)) > 0
      error_message = "A database DSN is required. Enable manage_neon/manage_singlestore or provide db_dsn."
    }
  }
}

# Optional Gemini API key for the AI coach; only the app service can read it.
resource "google_secret_manager_secret" "gemini_api_key" {
  count     = local.use_gemini ? 1 : 0
  secret_id = "${var.name_prefix}-gemini-api-key"

  replication {
    auto {}
  }

  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "gemini_api_key" {
  count       = local.use_gemini ? 1 : 0
  secret      = google_secret_manager_secret.gemini_api_key[0].id
  secret_data = var.gemini_api_key
}

resource "google_secret_manager_secret_iam_member" "api_gemini_access" {
  count     = local.use_gemini ? 1 : 0
  secret_id = google_secret_manager_secret.gemini_api_key[0].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

# ------------------------------------------------------------------------------
# Least-Privilege IAM Service Accounts
# ------------------------------------------------------------------------------
# The app service (dashboard + API) runs as this account. The resource keeps its original
# name ("api") so the existing service account and its grants are reused.
resource "google_service_account" "api" {
  account_id   = "${var.name_prefix}-api-sa"
  display_name = "Chess Insights App (dashboard + API) Cloud Run Service Account"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "worker" {
  account_id   = "${var.name_prefix}-worker-sa"
  display_name = "Chess Insights Stockfish Worker Cloud Run Job SA"
  depends_on   = [google_project_service.apis]
}

resource "google_service_account" "scheduler" {
  count        = var.enable_scheduler ? 1 : 0
  account_id   = "${var.name_prefix}-sched-sa"
  display_name = "Chess Insights Cloud Scheduler SA"
  depends_on   = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "api_db_dsn_access" {
  secret_id = google_secret_manager_secret.db_dsn.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

# The app starts the worker job with a SYNC_RUN_ID env override (runWithOverrides is in
# roles/run.developer, scoped here to this one job) and must be able to act as its SA.
resource "google_cloud_run_v2_job_iam_member" "api_job_runner" {
  location = google_cloud_run_v2_job.worker.location
  name     = google_cloud_run_v2_job.worker.name
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.api.email}"
}

resource "google_service_account_iam_member" "api_acts_as_worker" {
  service_account_id = google_service_account.worker.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "worker_db_dsn_access" {
  secret_id = google_secret_manager_secret.db_dsn.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.worker.email}"
}

# ------------------------------------------------------------------------------
# Cloud Run v2 Service: dashboard + API in one container (Dockerfile.app), private behind
# Identity-Aware Proxy. Only var.iap_members can reach it; the app verifies IAP's signed
# JWT on every request and only var.admin_emails can start sync / reclassify runs.
# ------------------------------------------------------------------------------
data "google_project" "this" {
  project_id = var.project_id
}

locals {
  app_service_name = "${var.name_prefix}-app"
  # Audience of the JWT IAP signs for a Cloud Run service with IAP enabled directly.
  iap_audience = "/projects/${data.google_project.this.number}/locations/${var.region}/services/${local.app_service_name}"
}

resource "google_cloud_run_v2_service" "app" {
  provider            = google-beta
  name                = local.app_service_name
  location            = var.region
  ingress             = "INGRESS_TRAFFIC_ALL"
  iap_enabled         = true
  deletion_protection = false

  # Cloud Run reports a service-level scaling block (zeros) that this config doesn't set;
  # ignore it so plans stay clean. Instance limits live in template.scaling.
  lifecycle {
    ignore_changes = [scaling]
  }

  template {
    service_account = google_service_account.api.email

    scaling {
      min_instance_count = 0
      max_instance_count = var.app_max_instances
    }

    containers {
      image = "${local.registry_base}/app:${var.image_tag}"

      ports {
        container_port = 8080
      }

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = true
        startup_cpu_boost = true
      }

      env {
        name  = "AUTH_MODE"
        value = "iap"
      }

      env {
        name  = "IAP_AUDIENCE"
        value = local.iap_audience
      }

      env {
        name  = "ADMIN_EMAILS"
        value = join(",", var.admin_emails)
      }

      env {
        name  = "JOB_RUNNER"
        value = "cloudrun"
      }

      env {
        name  = "WORKER_JOB"
        value = "projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.worker.name}"
      }

      env {
        name  = "DB_BACKEND"
        value = var.db_backend
      }

      env {
        name = "DB_DSN"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.db_dsn.secret_id
            version = "latest"
          }
        }
      }

      dynamic "env" {
        for_each = local.use_gemini ? [1] : []
        content {
          name = "GEMINI_API_KEY"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.gemini_api_key[0].secret_id
              version = "latest"
            }
          }
        }
      }

      env {
        name  = "GEMINI_MODEL"
        value = var.gemini_model
      }

      env {
        name  = "GEMINI_FALLBACK_MODELS"
        value = var.gemini_fallback_models
      }

      env {
        name  = "GEMINI_CHAT_MODEL"
        value = var.gemini_chat_model
      }

      env {
        name  = "GEMINI_CHAT_FALLBACK_MODELS"
        value = var.gemini_chat_fallback_models
      }

      env {
        name  = "GEMINI_DEEP_MODEL"
        value = var.gemini_deep_model
      }

      # Probes don't go through IAP; /api/health is the one unauthenticated path.
      startup_probe {
        initial_delay_seconds = 5
        period_seconds        = 10
        timeout_seconds       = 5
        failure_threshold     = 6
        http_get {
          path = "/api/health"
          port = 8080
        }
      }
    }
  }

  depends_on = [
    google_project_service.apis,
    google_secret_manager_secret_version.db_dsn,
    google_secret_manager_secret_iam_member.api_db_dsn_access,
    google_secret_manager_secret_version.gemini_api_key,
    google_secret_manager_secret_iam_member.api_gemini_access,
  ]
}

# IAP's service agent must be allowed to invoke the (otherwise private) service.
resource "google_project_service_identity" "iap" {
  provider   = google-beta
  project    = var.project_id
  service    = "iap.googleapis.com"
  depends_on = [google_project_service.apis]
}

resource "google_cloud_run_v2_service_iam_member" "iap_invoker" {
  location = google_cloud_run_v2_service.app.location
  name     = google_cloud_run_v2_service.app.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_project_service_identity.iap.email}"
}

# Who may sign in through IAP (e.g. "user:you@gmail.com").
resource "google_iap_web_cloud_run_service_iam_member" "access" {
  for_each               = toset(var.iap_members)
  project                = var.project_id
  location               = google_cloud_run_v2_service.app.location
  cloud_run_service_name = google_cloud_run_v2_service.app.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

# ------------------------------------------------------------------------------
# Cloud Run v2 Job: Parallel Stockfish Ingestion Worker ($0.00 when idle)
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_job" "worker" {
  name                = "${var.name_prefix}-worker"
  location            = var.region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.worker.email
      max_retries     = 0
      timeout         = var.worker_timeout

      containers {
        image = "${local.registry_base}/worker:${var.image_tag}"

        resources {
          limits = {
            cpu    = var.worker_cpu
            memory = var.worker_memory
          }
        }

        env {
          name  = "DB_BACKEND"
          value = var.db_backend
        }

        env {
          name = "DB_DSN"
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.db_dsn.secret_id
              version = "latest"
            }
          }
        }

        env {
          name  = "CHESS_USERNAME"
          value = var.chess_username
        }

        env {
          name  = "CONTACT_EMAIL"
          value = var.contact_email
        }

        env {
          name  = "STOCKFISH_PATH"
          value = "/usr/local/bin/stockfish" # wrapper: official AVX2 build when supported
        }

        env {
          name  = "ANALYSIS_WORKERS"
          value = tostring(var.analysis_workers)
        }

        env {
          name  = "ENGINE_NODES"
          value = tostring(var.engine_nodes)
        }

        env {
          name  = "ENGINE_HASH_MB"
          value = tostring(var.engine_hash_mb)
        }

        env {
          name  = "SKIP_OPENING_PLIES"
          value = tostring(var.skip_opening_plies)
        }

        env {
          name  = "ANALYSIS_BATCH_LIMIT"
          value = tostring(var.analysis_batch_limit)
        }

        env {
          name  = "COMMIT_CHUNK_SIZE"
          value = tostring(var.commit_chunk_size)
        }

        env {
          name  = "ONLY_LATEST_ARCHIVE"
          value = var.only_latest_archive ? "true" : "false"
        }

        env {
          name  = "ARCHIVES_LIMIT"
          value = tostring(var.archives_limit)
        }
      }
    }
  }

  depends_on = [
    google_project_service.apis,
    google_secret_manager_secret_version.db_dsn,
    google_secret_manager_secret_iam_member.worker_db_dsn_access,
  ]
}

# ------------------------------------------------------------------------------
# Optional Cloud Scheduler Trigger for Daily Incremental Sync
# ------------------------------------------------------------------------------
resource "google_cloud_run_v2_job_iam_member" "scheduler_invoker" {
  count    = var.enable_scheduler ? 1 : 0
  location = google_cloud_run_v2_job.worker.location
  name     = google_cloud_run_v2_job.worker.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler[0].email}"
}

resource "google_cloud_scheduler_job" "daily_sync" {
  count       = var.enable_scheduler ? 1 : 0
  name        = "${var.name_prefix}-daily-sync"
  description = "Triggers incremental Chess.com sync + Stockfish analysis job"
  schedule    = var.scheduler_cron
  time_zone   = var.scheduler_time_zone
  region      = var.region

  http_target {
    http_method = "POST"
    uri         = "https://${var.region}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${var.project_id}/jobs/${google_cloud_run_v2_job.worker.name}:run"

    oauth_token {
      service_account_email = google_service_account.scheduler[0].email
    }
  }

  depends_on = [
    google_project_service.apis,
    google_cloud_run_v2_job_iam_member.scheduler_invoker,
  ]
}
