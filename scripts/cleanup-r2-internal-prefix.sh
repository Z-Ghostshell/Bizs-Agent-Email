#!/usr/bin/env bash
# Delete legacy internal/ prefix objects from R2 after migration and verification.
#
# Run ONLY after:
#   1. migrate-r2-strip-internal-prefix.sh completed
#   2. Postgres r2_object_key updated (migrate-db-strip-internal-prefix.sql)
#   3. New mail flowing without internal/ prefix
#
# Usage:
#   ./cleanup-r2-internal-prefix.sh --dry-run
#   ./cleanup-r2-internal-prefix.sh

set -euo pipefail

BUCKET="${BUCKET:-bizs-app-inbound-mail-dev}"
PREFIX="internal/"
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

if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "Would delete: s3://${BUCKET}/${PREFIX} (recursive)"
  aws s3 ls "s3://${BUCKET}/${PREFIX}" --recursive | wc -l | xargs echo "object count:"
  exit 0
fi

aws s3 rm "s3://${BUCKET}/${PREFIX}" --recursive
echo "Deleted s3://${BUCKET}/${PREFIX}"
