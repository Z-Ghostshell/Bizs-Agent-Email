#!/usr/bin/env bash
# Delete legacy handle-first R2 objects after domain-prefix migration and verification.
#
# Run ONLY after:
#   1. migrate-r2-legacy-to-domain-prefix.sh completed
#   2. Postgres r2_object_key updated (migrate-db-legacy-to-domain-prefix.sql)
#   3. Historical mail readable at mail.bizs.dev
#
# Usage:
#   ./cleanup-r2-legacy-keys.sh --dry-run
#   ./cleanup-r2-legacy-keys.sh

set -euo pipefail

BUCKET="${BUCKET:-bizs-app-inbound-mail-dev}"
SUPPORTED_DOMAINS="${SUPPORTED_DOMAINS:-bizs.dev,hysp.org,moe-team.com,inflab.org}"
DRY_RUN=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,11p' "$0"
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

to_delete=0
skipped=0

while IFS= read -r key; do
  [[ -z "$key" ]] && continue
  [[ "$key" == *.eml ]] || continue
  [[ "$key" == internal/* ]] && continue

  first="${key%%/*}"
  if is_supported_domain "$first"; then
    skipped=$((skipped + 1))
    continue
  fi

  to_delete=$((to_delete + 1))
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "would delete: $key"
  else
    aws s3 rm "s3://${BUCKET}/${key}"
    echo "deleted: $key"
  fi
done < <(aws s3 ls "s3://${BUCKET}/" --recursive | awk '{print $4}')

echo "---"
echo "bucket=$BUCKET dry_run=$DRY_RUN legacy_deleted=$to_delete domain_prefixed_skipped=$skipped"
