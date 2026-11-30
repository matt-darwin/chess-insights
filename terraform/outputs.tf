output "dashboard_url" {
  description = "URL of the Chess Insights dashboard + API (Cloud Run, behind IAP: Google sign-in)"
  value       = google_cloud_run_v2_service.app.uri
}

output "iap_audience" {
  description = "Audience the app expects in IAP-signed JWTs"
  value       = local.iap_audience
}

output "artifact_registry_repository" {
  description = "Artifact Registry Docker repository base URL"
  value       = local.registry_base
}

output "db_backend" {
  description = "Configured database backend ('postgres' or 'singlestore')"
  value       = var.db_backend
}

output "db_dsn_secret_name" {
  description = "GCP Secret Manager secret ID holding the database DSN"
  value       = google_secret_manager_secret.db_dsn.secret_id
}

output "worker_job_name" {
  description = "Cloud Run v2 Job name for Stockfish analysis"
  value       = google_cloud_run_v2_job.worker.name
}

output "run_full_backfill_command" {
  description = "Command to run a full historical backfill on Cloud Run Jobs"
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.worker.name} --region=${var.region} --project=${var.project_id} --update-env-vars=ONLY_LATEST_ARCHIVE=false --wait"
}

output "run_incremental_sync_command" {
  description = "Command to run an incremental sync of the last two monthly archives"
  value       = "gcloud run jobs execute ${google_cloud_run_v2_job.worker.name} --region=${var.region} --project=${var.project_id} --wait"
}

output "neon_database_host" {
  description = "Provisioned Neon PostgreSQL host (when manage_neon = true)"
  value       = local.use_managed_neon ? neon_project.chess_insights[0].database_host : null
}

output "singlestore_cluster_endpoint" {
  description = "Provisioned SingleStore Helios endpoint (when manage_singlestore = true)"
  value       = local.use_managed_singlestore ? singlestoredb_cluster.chess_insights[0].endpoint : null
}

output "build_service_account" {
  description = "Service account Cloud Build runs as (used by deploy.sh)"
  value       = google_service_account.build.email
}

output "app_service_name" {
  description = "Cloud Run service name of the app (dashboard + API)"
  value       = google_cloud_run_v2_service.app.name
}
