# Pinning a Flatcar release, and keeping its files

Use this when you pin a Flatcar release for the first time, or move to a new one. The clouds import their machine image from files kept as assets of a GitHub Release in this repository, so each file is checked against a sha256 you pinned, and not trusted because of where it came from.

`infra/images.json` holds, for the pinned release, each cloud's file name and download link. You add the file's `sha256` beside them. The `publish-images` workflow, with the image `flatcar`, downloads the files, checks each one against its pinned sha256, and keeps them as assets of the release `flatcar-<version>`. It holds no cloud credential, never replaces an asset, and stops at once if a checksum is missing or does not match.

## Pin the checksums

An agent cannot do this step: the release server refuses its requests. Do it by hand, on your own machine.

1. Find the version in `infra/images.json` (`flatcar.version`) and its channel (`flatcar.channel`).
2. Download each of the three files named in `flatcar.files` from its `url`, with its `.DIGESTS` and `.sig` files beside it. The release server redirects to a mirror, so follow redirects (`-L`). For example:

   ```
   v=<the version>
   for f in <the three names>; do
     for s in "" .DIGESTS .sig; do
       curl -fsSLO "https://stable.release.flatcar-linux.net/amd64-usr/$v/$f$s"
     done
   done
   ```

3. Check the signature of each file with its `.sig` and Flatcar's published image-signing key (see Flatcar's page on installing from a VMDK image). A file that fails its signature is not pinned.
4. Work out each file's checksum with `sha256sum`. The `.DIGESTS` files list MD5, SHA1 and SHA512 and no SHA256, so the sha256 is the one you work out yourself. Use the SHA512 in `.DIGESTS` as a second check that the file is whole: `sha512sum <file>` must give the same value as the SHA512 line.
5. In `infra/images.json`, add `"sha256": "<64 lower-case hex digits>"` to each of the three files, beside its `name` and `url`. Change nothing else.
6. Open a pull request. A test checks the form of each value. It cannot check that the value is the right one, so say in the pull request how you checked it.

## Keep the files

1. Merge the pull request. The workflow reads `infra/images.json` from `main`.
2. Dispatch `publish-images` from `main` with `env` `uk` and `image` `flatcar`, and approve the `infra-apply` environment. Only the repository's owner may dispatch it. An agent never does.
3. The log prints file names and one line for each step. Nothing in it is private.
4. Open the repository's releases. You should see `flatcar-<version>` with three assets. Run the workflow again to prove it is safe to repeat: it says each asset is already kept and matches.

## Import it into AWS

AWS machines start from an AMI this account makes from the kept file, and not from an image in the Flatcar project's account (I-01sb). Do this once for each pinned version, after the `registries` layer is applied.

1. Apply the `registries` layer for the environment, as usual. It makes the import bucket and the `vmimport` role.
2. Dispatch `publish-images` from `main` with `env` `uk` and `image` `flatcar-aws`, and approve `infra-apply`. It takes about half an hour, most of it EC2 reading the disk. The log says only which step it is on, never the bucket's name.
3. When it finishes, the account holds an AMI named `ledger-flatcar-<channel>-<version>` and its snapshot. Run it again to prove it is safe: it says the AMI is already there and was made from the pinned file.
4. Apply `control-plane`, `api` and `cells` as usual. Each finds the AMI by that name, owned by the account. Until the AMI exists their plan stops with "no matching EC2 AMI found".

| The log says | What it means |
| --- | --- |
| `could not read flatcar_import from the registries layer` | The `registries` layer has not been applied since this change. Apply it. |
| `the kept file does not match the sha256 pinned` or `the release has no <file>` | Run `publish-images` with `flatcar` first, and check the pin. |
| `could not start the import` | The `infra-apply` role may not call `ec2:ImportSnapshot`, or the `vmimport` role is missing. See the table in [Credentialed workflows](../credentialed-workflows.md). |
| `the AMI ... was not made from the pinned file` | An AMI of that name exists with another file's checksum. AMIs cannot change: bump the version in `infra/images.json`. |

The AMI and snapshot stay when an environment is torn down. Deregister the AMI and delete its snapshot by hand if you want them gone.

## Import it into Azure

Azure machines start from a managed image this subscription makes from the kept file, and not from an image you made by hand (I-01sc). Do this once for each pinned version, after the `registries` layer is applied.

1. Apply the `registries` layer for the environment. It needs the `azure_subscription_id` secret now. It makes the resource group `ledger-<geo>-images` and the private storage account.
2. Dispatch `publish-images` from `main` with `env` `uk` and `image` `flatcar-azure`, and approve `infra-apply`. The upload of the disk is most of the time. The log says only which step it is on.
3. When it finishes, the resource group holds a managed image named `ledger-flatcar-<channel>-<version>`. Run it again to prove it is safe: it says the image is already there and was made from the pinned file.
4. Apply `control-plane`, `api` and `cells`. Each finds the image by that name. You no longer set `TF_VAR_azure_flatcar_image_id`; delete that secret.

| The log says | What it means |
| --- | --- |
| `the storage account is not there` or `the resource group is not there` | Apply the `registries` layer. If you did, the secret `AZURE_SUBSCRIPTION_ID` may differ from the `TF_VAR_azure_subscription_id` the layer used, because the account's name comes from it. |
| `this is not the import account`, `allows anonymous reads`, `allows shared keys` or `does not insist on TLS 1.2` | The account is not the one the layer made, or someone changed it. The job will not put the file in it. Apply the layer again. |
| `the resource group is not in a UK region` | The group has been moved or made by hand. Apply the layer. |
| `the kept file does not match the sha256 pinned` or `the release has no <file>` | Run `publish-images` with `flatcar` first, and check the pin. |
| `could not upload the VHD`, `could not make the managed disk` or `could not make the managed image` | The `infra-apply` identity lacks a right in the table in [Credentialed workflows](../credentialed-workflows.md), or Azure refused the file. Run the step by hand to see Azure's message. |
| `the image ... was not made from the pinned file` | An image of that name exists with another file's checksum. Images are never replaced: bump the version in `infra/images.json`. |
| `could not delete the temporary managed disk` (a warning) | Delete the disk named `ledger-flatcar-<version>-import-<run id>` in the group by hand. |

## Import it into Google Cloud

Google Cloud machines start from a Compute Engine image this project makes from the kept file, and not from an image in the Flatcar project (I-01sd). Do this once for each pinned version, after the `registries` layer is applied.

1. Apply the `registries` layer for the environment. It makes the import bucket.
2. Dispatch `publish-images` from `main` with `env` `uk` and `image` `flatcar-gcp`, and approve `infra-apply`. The log says only which step it is on, never the bucket's name.
3. When it finishes, the project holds an image named `ledger-flatcar-<channel>-<version with dashes>`, for example `ledger-flatcar-stable-4757-2-3`. Run it again to prove it is safe: it says the image is already there and was made from the pinned file.
4. Apply `control-plane`, `api` and `cells`. Each finds the image by that name in its own project. Until it exists their plan stops with a "not found" error. If your organisation restricts image projects, you no longer need to allow `kinvolk-public`.

| The log says | What it means |
| --- | --- |
| `could not tell which project the sign-in is for` | The sign-in names no project and the service account's address does not end in `<project id>.iam.gserviceaccount.com`. Use a service account of the project. |
| `the bucket is not there` | Apply the `registries` layer. |
| `this is not the import bucket`, `does not use uniform access`, `does not prevent public access` or `is not in the UK region` | The bucket is not the one the layer made, or someone changed it. The job will not put the file in it. Apply the layer again. |
| `the kept file does not match the sha256 pinned` or `the release has no <file>` | Run `publish-images` with `flatcar` first, and check the pin. |
| `could not upload the disk file` or `could not make the image` | The `infra-apply` service account lacks a right in the table in [Credentialed workflows](../credentialed-workflows.md), or Compute Engine refused the file. Run the step by hand to see Google's message. |
| `the image ... was not made from the pinned file` | An image of that name exists with another file's checksum. Images are never replaced: bump the version in `infra/images.json`. |

The image stays when an environment is torn down. Delete it by hand if you want it gone.

## Let Up check it

`infra-environment` with `up` checks each of these before it applies the layers that start machines (I-01se). If one is missing it stops and names it: `The flatcar-aws image is not there yet. Run the publish-images workflow with image=flatcar-aws, then run this workflow again.` Run `publish-images` with that input, then run Up again. It carries on where it stopped. The checks need the pins: if a file has no `sha256` in `infra/images.json` on `main`, Up says so before it starts.

## Move to a new Flatcar release

A kept asset is never replaced, so a new version is a new release.

1. Change `flatcar.version` and each file's `url` in `infra/images.json`, and remove the old `sha256` values.
2. Pin the new checksums as above.
3. Dispatch `publish-images` with `flatcar` again. It makes a new release `flatcar-<new version>`. The old release stays.
4. Dispatch it with `flatcar-aws`, `flatcar-azure` and `flatcar-gcp` to import the new files. Do that before you apply the layers, because they look up the new version's AMI and images.

## If it fails

| The log says | What it means |
| --- | --- |
| `the <cloud> file has no sha256 pinned` | You have not pinned that file's checksum yet. Pin it, as above. |
| `the link must be the release server's, for this version` | A `url` does not match the channel, the version and the file name. Fix the link. |
| `a downloaded file does not match the sha256 pinned` | The file from the release server is not the file you checked. Do not change the pin to make it pass. Download it again by hand and check its signature. If it still differs, stop and ask the Flatcar project. |
| `the kept <file> does not match the pinned sha256` | An asset with that name is already kept and is different. Assets cannot change. Find out why, and bump the version if the pin was wrong. |
