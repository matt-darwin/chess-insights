# Optional free-tier Neon PostgreSQL 16 provisioning (used when db_backend = "postgres" and manage_neon = true)

provider "neon" {
  api_key = var.neon_api_key != "" ? var.neon_api_key : "unused-when-disabled"
}

resource "neon_project" "chess_insights" {
  count      = local.use_managed_neon ? 1 : 0
  name       = var.neon_project_name
  region_id  = var.neon_region_id
  pg_version = 16
}

resource "neon_role" "chess_user" {
  count      = local.use_managed_neon ? 1 : 0
  project_id = neon_project.chess_insights[0].id
  branch_id  = neon_project.chess_insights[0].default_branch_id
  name       = var.neon_role_name
}

resource "neon_database" "chess_insights" {
  count      = local.use_managed_neon ? 1 : 0
  project_id = neon_project.chess_insights[0].id
  branch_id  = neon_project.chess_insights[0].default_branch_id
  name       = var.neon_database_name
  owner_name = neon_role.chess_user[0].name
}
