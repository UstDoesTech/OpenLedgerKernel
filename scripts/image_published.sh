#!/usr/bin/env bash
# Succeed only if an image the layers need is already there.
#
# Usage: ROOT=<layer directory, initialised> scripts/image_published.sh <image>
#   etcd, postgres, api  the AWS repository of the layer in $ROOT holds the image's pinned digest.
#   flatcar              the release flatcar-<version> holds all three kept files.
#   flatcar-aws          this account has the AMI, made from the pinned file.
#   flatcar-azure        this subscription has the managed image, made from the pinned file.
#   flatcar-gcp          this project has the Compute Engine image, made from the pinned file.
# It prints nothing. Addresses and names hold account identifiers, so they are never echoed.
# publish-images checks every cloud when it copies a container image. For those this reads AWS only,
# as a sign that it has run, and the layers that pull the image fail on their own if another cloud
# lacks it. The Flatcar checks read the one cloud they name, and for the AMI the registries layer
# in $ROOT (initialised) says which region.
set -uo pipefail

image="${1:?usage: image_published.sh <etcd|postgres|api|flatcar|flatcar-aws|flatcar-azure|flatcar-gcp>}"
root="${ROOT:?ROOT is not set}"

flatcar_name() { jq -r '"ledger-flatcar-" + .flatcar.channel + "-" + .flatcar.version' infra/images.json; }

case "$image" in
  etcd | postgres | api)
    case "$image" in
      etcd) output=etcd_repositories ;;
      postgres) output=postgres_repositories ;;
      api) output=api_repositories ;;
    esac
    digest=$(jq -r --arg i "$image" '.[$i].digest' infra/images.json) || exit 2
    [[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || exit 2
    url=$(tofu -chdir="$root" output -json "$output" 2> /dev/null | jq -r '.aws') || exit 1
    # <account>.dkr.ecr.<region>.amazonaws.com/<repository>
    [[ "$url" =~ ^[0-9]+\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/(.+)$ ]] || exit 1
    aws ecr describe-images --region "${BASH_REMATCH[1]}" --repository-name "${BASH_REMATCH[2]}" \
      --image-ids "imageDigest=$digest" > /dev/null 2>&1
    ;;
  flatcar)
    version=$(jq -r '.flatcar.version' infra/images.json) || exit 2
    [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 2
    have=$(gh release view "flatcar-$version" --repo "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is not set}" --json assets --jq '.assets[].name' 2> /dev/null) || exit 1
    for file in $(jq -r '.flatcar.files[].name' infra/images.json); do
      grep -qxF "$file" <<< "$have" || exit 1
    done
    ;;
  flatcar-aws | flatcar-azure | flatcar-gcp)
    cloud="${image#flatcar-}"
    sha=$(jq -r --arg c "$cloud" '.flatcar.files[$c].sha256' infra/images.json) || exit 2
    [[ "$sha" =~ ^[0-9a-f]{64}$ ]] || exit 2
    name=$(flatcar_name) || exit 2
    [[ "$name" =~ ^ledger-flatcar-(stable|lts)-[0-9]+\.[0-9]+\.[0-9]+$ ]] || exit 2
    case "$cloud" in
      aws)
        region=$(tofu -chdir="$root" output -json flatcar_import 2> /dev/null | jq -r '.region') || exit 1
        [[ "$region" =~ ^[a-z]{2}-[a-z]+-[0-9]$ ]] || exit 1
        found=$(aws ec2 describe-images --region "$region" --owners self --filters "Name=name,Values=$name" "Name=tag:flatcar_sha256,Values=$sha" --query 'Images[].ImageId' --output text 2> /dev/null) || exit 1
        ;;
      azure)
        geo=$(jq -r '.geo' "$root/../deployment.json") || exit 2
        [[ "$geo" =~ ^[a-z][a-z0-9-]{0,30}$ ]] || exit 2
        found=$(az image list --resource-group "ledger-$geo-images" --query "[?name=='$name' && tags.flatcar_sha256=='$sha'].name" -o tsv 2> /dev/null) || exit 1
        ;;
      gcp)
        gname="${name//./-}"
        found=$(gcloud compute images list --no-standard-images --filter="name=$gname AND description~sha256=$sha" --format='value(name)' 2> /dev/null) || exit 1
        ;;
    esac
    [ -n "$found" ]
    ;;
  *) exit 2 ;;
esac
