#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "$SCRIPT_DIR"

if [[ ! -f "terraform.tfvars" ]]; then
  echo "ERROR: terraform/terraform.tfvars not found."
  echo "Copy terraform.tfvars.example to terraform.tfvars and fill in your values."
  exit 1
fi

extract_tfvar() {
  local key="$1"
  local default_val="$2"
  local val
  val="$(grep -E "^[[:space:]]*${key}[[:space:]]*=" terraform.tfvars | tail -n 1 | sed -E 's/^[^=]+=[[:space:]]*"([^"]*)".*/\1/' || true)"
  if [[ -n "$val" ]]; then
    echo "$val"
  else
    echo "$default_val"
  fi
}

PROJECT_ID="${TF_VAR_project_id:-$(extract_tfvar project_id "")}"
REGION="${TF_VAR_region:-$(extract_tfvar region "us-east4")}"
REPO_NAME="${TF_VAR_artifact_repo_name:-$(extract_tfvar artifact_repo_name "chess-insights")}"
# Unique tag per deploy: Cloud Run pins each revision to an image digest, so re-pushing a
# fixed tag like "latest" would never roll out. Override with TF_VAR_image_tag if needed.
GIT_SHA="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo nogit)"
DEFAULT_TAG="$(date -u +%Y%m%d-%H%M%S)-${GIT_SHA}"
IMAGE_TAG="${TF_VAR_image_tag:-$(extract_tfvar image_tag "$DEFAULT_TAG")}"

if [[ -z "$PROJECT_ID" || "$PROJECT_ID" == "your-gcp-project-id" ]]; then
  echo "ERROR: Set project_id in terraform/terraform.tfvars (or TF_VAR_project_id)."
  exit 1
fi

REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}"

# AI coach: reuse GEMINI_API_KEY from the local env files unless terraform.tfvars or
# TF_VAR_gemini_api_key already sets it. The key goes to Secret Manager, never into images.
if [[ -z "${TF_VAR_gemini_api_key:-}" ]] && ! grep -qE '^[[:space:]]*gemini_api_key[[:space:]]*=' terraform.tfvars; then
  for env_file in "$REPO_ROOT/.env.cloud" "$REPO_ROOT/.env"; do
    gemini_key="$(grep -E '^GEMINI_API_KEY=' "$env_file" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d "\"'" || true)"
    if [[ -n "$gemini_key" ]]; then
      export TF_VAR_gemini_api_key="$gemini_key"
      echo "==> AI coach: using GEMINI_API_KEY from $(basename "$env_file")"
      break
    fi
  done
fi

echo "==> 1/4 Initializing Terraform..."
terraform init

echo "==> 2/4 Enabling GCP APIs, Artifact Registry and Cloud Build permissions..."
terraform apply -auto-approve \
  -target=google_project_service.apis \
  -target=google_artifact_registry_repository.repo \
  -target=google_service_account.build \
  -target=google_project_iam_member.build

echo "==> 3/4 Building and pushing app and worker images via Cloud Build..."
BUILD_SA="$(terraform output -raw build_service_account)"
# On a brand-new project, Cloud Build can reject submissions with PERMISSION_DENIED for a
# few minutes after its API is enabled (internal service agents still provisioning).
# Retry only that error; anything else fails immediately.
BUILD_LOG="$(mktemp)"
trap 'rm -f "$BUILD_LOG"' EXIT
for attempt in 1 2 3 4 5 6; do
  if gcloud builds submit "$REPO_ROOT" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --service-account="projects/${PROJECT_ID}/serviceAccounts/${BUILD_SA}" \
    --config="${SCRIPT_DIR}/cloudbuild.yaml" \
    --substitutions="_REGISTRY=${REGISTRY},_TAG=${IMAGE_TAG}" 2>&1 | tee "$BUILD_LOG"; then
    break
  fi
  if grep -q "PERMISSION_DENIED" "$BUILD_LOG" && [[ $attempt -lt 6 ]]; then
    echo "Cloud Build not ready yet (attempt ${attempt}/6); retrying in 60s..."
    sleep 60
  else
    echo "ERROR: Cloud Build failed."
    exit 1
  fi
done

echo "==> 4/4 Applying full Terraform infrastructure (image tag ${IMAGE_TAG})..."
# Record the deployed tag so later manual `terraform plan/apply` runs keep it.
printf '# Written by deploy.sh: image tag currently deployed\nimage_tag = "%s"\n' "$IMAGE_TAG" > deploy.auto.tfvars
terraform apply -auto-approve

# IAP sign-in client: Google's managed client only admits accounts inside the project's
# organization, so personal (e.g. Gmail) accounts need a custom OAuth client. Terraform
# can't set it, so apply it here from the client JSON downloaded from the console
# (terraform/client_secret*.json, gitignored). Idempotent.
OAUTH_JSON="$(ls "$SCRIPT_DIR"/client_secret*.json 2>/dev/null | head -n 1 || true)"
if [[ -n "$OAUTH_JSON" ]]; then
  echo "==> Configuring IAP to use OAuth client from $(basename "$OAUTH_JSON")..."
  IAP_SETTINGS="$(mktemp)"
  python3 - "$OAUTH_JSON" "$IAP_SETTINGS" <<'PYEOF'
import json, sys
web = json.load(open(sys.argv[1]))["web"]
with open(sys.argv[2], "w") as f:
    f.write("access_settings:\n  oauth_settings:\n")
    f.write(f"    client_id: {web['client_id']}\n    client_secret: {web['client_secret']}\n")
PYEOF
  gcloud iap settings set "$IAP_SETTINGS" \
    --project="$PROJECT_ID" --resource-type=cloud-run \
    --service="$(terraform output -raw app_service_name)" --region="$REGION" >/dev/null
  rm -f "$IAP_SETTINGS"
else
  echo "NOTE: no terraform/client_secret*.json found; IAP uses Google's managed OAuth client,"
  echo "      which only admits accounts in the project's organization (see terraform/README.md)."
fi

echo ""
echo "======================================================================"
echo "Deployment complete!"
echo "Dashboard URL: $(terraform output -raw dashboard_url)"
echo "DB Backend:    $(terraform output -raw db_backend)"
echo ""
echo "Sign in with a Google account listed in iap_members. Accounts in admin_emails"
echo "can start syncs from the Data page (#/data)."
echo ""
echo "Run initial full historical backfill:"
echo "  $(terraform output -raw run_full_backfill_command)"
echo ""
echo "Run incremental sync (last two months):"
echo "  $(terraform output -raw run_incremental_sync_command)"
echo "======================================================================"
