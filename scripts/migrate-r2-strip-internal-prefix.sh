#!/usr/bin/env bash
# Copy R2 objects from internal/{rest} → {rest} in the same bucket (bizs.dev migration).
#
# Requires: aws CLI, R2 S3-compatible credentials in env.
#   export AWS_ACCESS_KEY_ID=...
#   export AWS_SECRET_ACCESS_KEY=...
#   export AWS_ENDPOINT_URL=https://<account>.r2.cloudflarestorage.com
#
# Usage:
#   ./migrate-r2-strip-internal-prefix.sh --dry-run
#   ./migrate-r2-strip-internal-prefix.sh
#   BUCKET=my-bucket ./migrate-r2-strip-internal-prefix.sh

set -euo pipefail

BUCKET="${BUCKET:-bizs-app-inbound-mail-dev}"
PREFIX="internal/"
DRY_RUN=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -h|--help)
      sed -n '2,12p' "$0"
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

copied=0
skipped_collision=0
skipped_other=0

while IFS= read -r key; do
  [[ -z "$key" ]] && continue
  target="${key#${PREFIX}}"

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
done < <(aws s3 ls "s3://${BUCKET}/${PREFIX}" --recursive | awk '{print $4}')

echo "---"
echo "bucket=$BUCKET dry_run=$DRY_RUN copied=$copied collisions=$skipped_collision failures=$skipped_other"
