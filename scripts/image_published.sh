#!/usr/bin/env bash
# Succeed only if the AWS repository of the layer in $ROOT already holds an image's pinned digest.
#
# Usage: ROOT=<layer directory, initialised> scripts/image_published.sh <etcd|postgres|api>
# It prints nothing. The repository's address holds an account number, so it is never echoed.
# publish-images checks every cloud when it copies an image. This reads AWS only, as a sign that it
# has run, and the layers that pull the image fail on their own if another cloud lacks it.
set -uo pipefail

image="${1:?usage: image_published.sh <etcd|postgres|api>}"
root="${ROOT:?ROOT is not set}"
case "$image" in
  etcd) output=etcd_repositories ;;
  postgres) output=postgres_repositories ;;
  api) output=api_repositories ;;
  *) exit 2 ;;
esac

digest=$(jq -r --arg i "$image" '.[$i].digest' infra/images.json) || exit 2
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
url=$(tofu -chdir="$root" output -json "$output" 2> /dev/null | jq -r '.aws') || exit 1
# <account>.dkr.ecr.<region>.amazonaws.com/<repository>
[[ "$url" =~ ^[0-9]+\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/(.+)$ ]] || exit 1
aws ecr describe-images --region "${BASH_REMATCH[1]}" --repository-name "${BASH_REMATCH[2]}" \
  --image-ids "imageDigest=$digest" > /dev/null 2>&1
