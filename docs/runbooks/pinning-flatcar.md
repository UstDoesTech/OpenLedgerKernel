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

## Move to a new Flatcar release

A kept asset is never replaced, so a new version is a new release.

1. Change `flatcar.version` and each file's `url` in `infra/images.json`, and remove the old `sha256` values.
2. Pin the new checksums as above.
3. Dispatch `publish-images` with `flatcar` again. It makes a new release `flatcar-<new version>`. The old release stays.
4. Dispatch it with `flatcar-aws` to import the new file. Do that before you apply the layers, because they look up the new version's AMI.

## If it fails

| The log says | What it means |
| --- | --- |
| `the <cloud> file has no sha256 pinned` | You have not pinned that file's checksum yet. Pin it, as above. |
| `the link must be the release server's, for this version` | A `url` does not match the channel, the version and the file name. Fix the link. |
| `a downloaded file does not match the sha256 pinned` | The file from the release server is not the file you checked. Do not change the pin to make it pass. Download it again by hand and check its signature. If it still differs, stop and ask the Flatcar project. |
| `the kept <file> does not match the pinned sha256` | An asset with that name is already kept and is different. Assets cannot change. Find out why, and bump the version if the pin was wrong. |
