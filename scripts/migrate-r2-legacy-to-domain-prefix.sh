#!/usr/bin/env bash
# Copy legacy R2 keys {handle}/... → {default_domain}/{handle}/... (bizs.dev migration).
#
# Run after migrate-r2-strip-internal-prefix.sh and migrate-db-strip-internal-prefix.sql.
#
# Requires: aws CLI, R2 S3-compatible credentials in env.
#   export AWS_ACCESS_KEY_ID=...
#   export AWS_SECRET_ACCESS_KEY=...
#   export AWS_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com
#
# Usage:
#   ./migrate-r2-legacy-to-domain-prefix.sh --dry-run
#   ./migrate-r2-legacy-to-domain-prefix.sh
#   BUCKET=my-bucket DEFAULT_DOMAIN=bizs.dev ./migrate-r2-legacy-to-domain-prefix.sh

set -euo pipefail

BUCKET="${BUCKET:-bizs-app-inbound-mail-dev}"
DEFAULT_DOMAIN="${DEFAULT_DOMAIN:-bizs.dev}"
# CSV of domain-first prefixes to skip (must match MAIL_GROUP_DOMAIN + MAIL_EXTRA_DOMAINS).
SUPPORTED_DOMAINS="${SUPPORTED_DOMAINS:-bizs.dev,hysp.org,moe-team.com,inflab.org}"
DRY_RUN=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,14p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

if [[ -z "${AWS_ENDPOINT_URL:-}" ]]; then
  echo "AWS_ENDPOINT_URL is required (R2 S3 endpoint)" >&2
  exit 1
fi

if ! command -v aws >/dev/null 2>&1; then
  echo "aws CLI is required" >&2
  exit 1
fi

is_supported_domain() {
  local first
  first="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')"
  local d lower
  IFS=',' read -ra _domains <<< "$SUPPORTED_DOMAINS"
  for d in "${_domains[@]}"; do
    d="${d// /}"
    [[ -z "$d" ]] && continue
    lower="$(printf '%s' "$d" | tr '[:upper:]' '[:lower:]')"
    if [[ "$lower" == "$first" ]]; then
      return 0
    fi
  done
  return 1
}

copied=0
skipped_collision=0
skipped_other=0
skipped_internal=0
skipped_already=0

while IFS= read -r key; do
  [[ -z "$key" ]] && continue
  [[ "$key" == *.eml ]] || continue

  if [[ "$key" == internal/* ]]; then
    echo "SKIP internal/: $key (run migrate-r2-strip-internal-prefix.sh first)" >&2
    skipped_internal=$((skipped_internal + 1))
    continue
  fi

  first="${key%%/*}"
  if is_supported_domain "$first"; then
    skipped_already=$((skipped_already + 1))
    continue
  fi

  target="${DEFAULT_DOMAIN}/${key}"

  if aws s3api head-object --bucket "$BUCKET" --key "$target" >/dev/null 2>&1; then
    echo "COLLISION: $key -> $target (target exists, skipped)"
    skipped_collision=$((skipped_collision + 1))
    continue
  fi

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "would copy: $key -> $target"
    copied=$((copied + 1))
    continue
  fi

  if aws s3 cp "s3://${BUCKET}/${key}" "s3://${BUCKET}/${target}" --metadata-directive COPY; then
    echo "copied: $key -> $target"
    copied=$((copied + 1))
  else
    echo "FAILED: $key" >&2
    skipped_other=$((skipped_other + 1))
  fi
done < <(aws s3 ls "s3://${BUCKET}/" --recursive | awk '{print $4}')

echo "---"
echo "bucket=$BUCKET default_domain=$DEFAULT_DOMAIN dry_run=$DRY_RUN copied=$copied collisions=$skipped_collision internal_skipped=$skipped_internal already_canonical=$skipped_already failures=$skipped_other"
