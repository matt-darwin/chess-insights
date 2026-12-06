variable "project_id" {
  description = "GCP Project ID"
  type        = string
}

variable "region" {
  description = "GCP region. us-east4 (Ashburn, N. Virginia) sits next to AWS us-east-1, where SingleStore's free shared tier runs"
  type        = string
  default     = "us-east4"
}

variable "name_prefix" {
  description = "Prefix for GCP resources"
  type        = string
  default     = "chess-insights"
}

variable "artifact_repo_name" {
  description = "Artifact Registry Docker repository ID"
  type        = string
  default     = "chess-insights"
}

variable "image_tag" {
  description = "Docker image tag pushed to Artifact Registry"
  type        = string
  default     = "latest"
}

# ------------------------------------------------------------------------------
# Database Backend Selection (PostgreSQL or SingleStore)
# ------------------------------------------------------------------------------
variable "db_backend" {
  description = "Database backend to configure on Cloud Run services & worker: 'postgres' or 'singlestore'"
  type        = string
  default     = "singlestore"

  validation {
    condition     = contains(["postgres", "singlestore"], var.db_backend)
    error_message = "db_backend must be either 'postgres' or 'singlestore'."
  }
}

variable "db_dsn" {
  description = "External database DSN (required when manage_neon = false and manage_singlestore = false, e.g., SingleStore Free Shared Tier URI)"
  type        = string
  default     = ""
  sensitive   = true
}

# Neon PostgreSQL (free tier)
variable "manage_neon" {
  description = "When db_backend = 'postgres', provision a free-tier Neon PostgreSQL project via Terraform"
  type        = bool
  default     = false
}

variable "neon_api_key" {
  description = "Neon API key. Pass via TF_VAR_neon_api_key (NEON_API_KEY is not read)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "neon_project_name" {
  description = "Neon project name"
  type        = string
  default     = "chess-insights"
}

variable "neon_region_id" {
  description = "Neon region ID (aws-us-east-1 is closest to GCP us-east4)"
  type        = string
  default     = "aws-us-east-1"
}

variable "neon_database_name" {
  description = "Neon database name"
  type        = string
  default     = "chess_insights"
}

variable "neon_role_name" {
  description = "Neon database role/user name. The Neon-generated password is percent-encoded with urlencode() when building the DSN."
  type        = string
  default     = "chess_user"
}

# SingleStore Cloud (optional managed Helios cluster; leave manage_singlestore = false for Free Shared Tier)
variable "manage_singlestore" {
  description = "When db_backend = 'singlestore', provision a dedicated SingleStore cluster via Terraform (false = use Free Shared Tier DSN in db_dsn)"
  type        = bool
  default     = false
}

variable "singlestore_api_key" {
  description = "SingleStore Management API key (only needed if manage_singlestore = true)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "singlestore_cluster_name" {
  description = "SingleStore Helios cluster name"
  type        = string
  default     = "chess-insights"
}

variable "singlestore_project_name" {
  description = "SingleStore Cloud organization project name"
  type        = string
  default     = "Standard Project"
}

variable "singlestore_cluster_size" {
  description = "SingleStore cluster size (e.g., S-00)"
  type        = string
  default     = "S-00"
}

variable "singlestore_deployment_type" {
  description = "SingleStore deployment type (NON-PRODUCTION or PRODUCTION)"
  type        = string
  default     = "NON-PRODUCTION"
}

variable "singlestore_firewall_ranges" {
  description = "Allowed CIDR ranges for managed SingleStore cluster (Cloud Run uses dynamic egress IPs unless VPC-routed)"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "singlestore_database_name" {
  description = "Database name for Terraform-managed SingleStore cluster"
  type        = string
  default     = "chess_insights"
}

# ------------------------------------------------------------------------------
# Cloud Run Scaling & Stockfish Worker Settings
# ------------------------------------------------------------------------------
variable "app_max_instances" {
  description = "Maximum scale-out instances for the app (dashboard + API) service"
  type        = number
  default     = 2
}

# ------------------------------------------------------------------------------
# Access control (Identity-Aware Proxy)
# ------------------------------------------------------------------------------
variable "iap_members" {
  description = "Who may sign in to the dashboard via IAP, e.g. [\"user:you@gmail.com\"] (also group:, domain:)"
  type        = list(string)

  validation {
    condition     = length(var.iap_members) > 0
    error_message = "Set at least one iap_members entry, or nobody can reach the dashboard."
  }
}

variable "admin_emails" {
  description = "Signed-in emails allowed to start / cancel sync and reclassify runs on the Data page"
  type        = list(string)
  default     = []
}

variable "worker_cpu" {
  description = "vCPU allocation for the Stockfish worker Cloud Run Job"
  type        = string
  default     = "8"
}

variable "worker_memory" {
  description = "Memory allocation for the Stockfish worker Cloud Run Job"
  type        = string
  default     = "8Gi"
}

variable "worker_timeout" {
  description = "Max execution duration for the Cloud Run Job (a full re-analysis of ~22k games takes about 1.75 h)"
  type        = string
  default     = "14400s"
}

variable "chess_username" {
  description = "Chess.com username to import"
  type        = string
}

variable "contact_email" {
  description = "Contact email included in Chess.com API User-Agent headers"
  type        = string
}

# ------------------------------------------------------------------------------
# Optional AI coach (Google Gemini API, free tier)
# ------------------------------------------------------------------------------
variable "gemini_api_key" {
  description = "Gemini API key for the AI coach (empty disables it). deploy.sh fills it from GEMINI_API_KEY in .env.cloud or .env when unset."
  type        = string
  default     = ""
  sensitive   = true
}

variable "gemini_model" {
  description = "Gemini model for the AI coach"
  type        = string
  default     = "gemini-3.6-flash"
}

variable "gemini_fallback_models" {
  description = "Comma-separated Gemini models tried in order when the main model is overloaded"
  type        = string
  default     = "gemini-3.8-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
}

variable "gemini_chat_model" {
  description = "Gemini model for chat (one request per message, so a Flash Lite model with a bigger daily quota)"
  type        = string
  default     = "gemini-3.5-flash-lite"
}

variable "gemini_chat_fallback_models" {
  description = "Comma-separated Gemini models tried in order when the chat model fails"
  type        = string
  default     = "gemini-3.1-flash-lite"
}

variable "gemini_deep_model" {
  description = "Gemini model for the on-request Deep review (empty hides it)"
  type        = string
  default     = "gemini-4-hydrogen"
}

variable "analysis_workers" {
  description = "Parallel Stockfish worker processes inside the Cloud Run Job (one per vCPU)"
  type        = number
  default     = 8
}

variable "engine_nodes" {
  description = "Max Stockfish nodes per ply"
  type        = number
  default     = 25000
}

variable "engine_hash_mb" {
  description = "Stockfish hash size in MB per worker"
  type        = number
  default     = 128
}

variable "skip_opening_plies" {
  description = "Opening plies skipped by Stockfish"
  type        = number
  default     = 8
}

variable "analysis_batch_limit" {
  description = "Maximum unanalyzed games processed per worker run"
  type        = number
  default     = 25000
}

variable "commit_chunk_size" {
  description = "Games committed per database batch"
  type        = number
  default     = 50
}

variable "only_latest_archive" {
  description = "Default worker setting to sync only the two most recent monthly Chess.com archives (this month and last)"
  type        = bool
  default     = true
}

variable "archives_limit" {
  description = "Limit number of monthly archives fetched (0 = unlimited)"
  type        = number
  default     = 0
}

# ------------------------------------------------------------------------------
# Optional Cloud Scheduler
# ------------------------------------------------------------------------------
variable "enable_scheduler" {
  description = "Create a Cloud Scheduler job to run incremental syncs automatically"
  type        = bool
  default     = false
}

variable "scheduler_cron" {
  description = "Cron schedule for incremental worker runs"
  type        = string
  default     = "0 6 * * *"
}

variable "scheduler_time_zone" {
  description = "IANA time zone for Cloud Scheduler"
  type        = string
  default     = "UTC"
}
