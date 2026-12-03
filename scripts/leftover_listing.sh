#!/usr/bin/env bash
# Write what each cloud still holds for an environment to files in $OUT, for count_leftovers.py.
#
# Usage: OUT=<dir> HAS_AZURE=true|false HAS_GCP=true|false scripts/leftover_listing.sh <env>
# It prints nothing: the listings hold addresses and names. Run it only through scripts/quiet.sh,
# with the read-only plan identity. It only lists and describes. It changes nothing.
set -uo pipefail

env="${1:?usage: leftover_listing.sh <env>}"
[[ "$env" =~ ^[a-z][a-z0-9-]{0,30}$ ]] || exit 2
out="${OUT:?OUT is not set}"
mkdir -p "$out"

# Global services such as IAM are listed from us-east-1 only.
for region in $(python3 scripts/count_leftovers.py regions "$env") us-east-1; do
  aws resourcegroupstaggingapi get-resources --region "$region" \
    --tag-filters "Key=ledger_environment,Values=$env" --output json > "$out/aws-$region.json" || exit 1
done

# A key that is waiting to be deleted is not a leftover. Ask each key's state.
: > "$out/aws-kms-states.txt"
for arn in $(python3 scripts/count_leftovers.py kms-arns "$out"); do
  region=$(cut -d: -f4 <<< "$arn")
  state=$(aws kms describe-key --region "$region" --key-id "$arn" --query KeyMetadata.KeyState --output text 2> /dev/null) || state=Unknown
  echo "$arn $state" >> "$out/aws-kms-states.txt"
done

if [ "${HAS_AZURE:-false}" = "true" ]; then
  az group list --tag "ledger_environment=$env" --output json > "$out/azure.json" || exit 1
fi
if [ "${HAS_GCP:-false}" = "true" ]; then
  # The search index can lag by a few minutes, and the Cloud Asset API must be on in the project.
  gcloud asset search-all-resources --scope="projects/${GOOGLE_CLOUD_PROJECT:?}" \
    --query="labels.ledger_environment:$env" --format=json > "$out/gcp.json" || exit 1
fi
exit 0
