# Tactility App Publisher

Builds, versions and publishes Tactility apps to an S3 compatible bucket or to GitHub Pages.
It makes the catalog files that the Tactility app hub reads: `apps.json`, `index.json`, `list_N.json`, `list-<arch>-N.json`, a `<app id>.json` per app and the icons.
Both targets get the same layout, `apps/<catalog>/...`, so a device only needs another base URL.

## Catalogs

The firmware reads the catalog of its own version: `stable/<major>` for a release, `beta/<major>` for a beta or `-dev` build, where `<major>` is the major version, or major and minor before 1.0.0 (`stable/0.8`).
The catalog of the apps follows from the SDK they were built against (`target.sdk` in the packages):

| SDK            | Catalog          |
|----------------|------------------|
| `0.8.0`        | `stable/0.8`     |
| `0.8.0-beta.2` | `beta/0.8`       |
| `2.1.0`        | `stable/2`       |
| `0.8.0-dev`    | None, not published: the `-dev` SDK is overwritten |

All apps of a build must belong to the same catalog.

## Use it in a project

A project has an `Apps/` folder with one folder per app (each with a `manifest.properties`) and a `tt.py` in its root.
Add `.github/workflows/main.yml`:

```yaml
name: Main
on:
  push:
    branches: [main, beta, stable]
  pull_request:
    types: [opened, synchronize, reopened]

jobs:
  apps:
    uses: TactilityProject/TactilityAppPublisher/.github/workflows/publish.yml@main
    with:
      target: both          # s3, pages or both
    permissions:
      contents: read
      pages: write          # GitHub rejects the workflow without these two, also when target is s3
      id-token: write
    secrets: inherit        # S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY, only for s3 or both
```

What it does:

- Pull requests: checks that every changed app has a higher `version.code` and another `version.name`.
- Every app folder is built with `tt app build`. A job per platform builds all apps of that platform, so the checkout and setup happen once per platform: an ESP32 platform in the ESP-IDF container (with a compiler cache), a simulator platform on a runner of its operating system (`linux-aarch64` is cross-compiled in a container, whose image is cached). The packages of an app are merged into one.
- Apps without `target.sdk` in their manifest get the SDK of `tactility.properties` from tt, with the channel of the branch (of the branch that a pull request targets): `beta` and `stable` build against the newest beta SDK and the release SDK, other branches against the `-dev` SDK.
- The packages are bundled into the catalog files. All apps must belong to the same catalog, see "Catalogs".
- Pushes to the publish branches (`beta` and `stable`) publish: to the S3 bucket, and/or to the GitHub Pages site.

Options (`with:`):

| Option | Default | |
|---|---|---|
| `target` | `s3` | `s3`, `pages` or `both` |
| `apps_dir` | `Apps` | Folder with the apps |
| `tt_path` | `tt.py` | The `tt.py` of the project, relative to its root |
| `esp_idf_version` | `v6.1` | |
| `publish_branches` | `beta stable` | The branches that publish, separated by spaces. Other branches and pull requests only build |
| `test_command` | | A command that tests the apps, run from the root of the repository in the Build job of `test_platform`, after its apps were built and their packages uploaded. Empty runs no tests |
| `test_platform` | `linux-x86_64` | The platform whose Build job runs `test_command` |
| `warm_cache_app` | | Unused, kept for existing callers |
| `bucket`, `prefix` | `tactility`, `apps` | Where files go in the bucket, and the folder in the Pages site |
| `endpoint_url`, `region` | empty, `auto` | The S3 service, see below |

For GitHub Pages, set Settings > Pages > Source to "GitHub Actions". A deployment replaces the whole site, so the site holds the catalog of the latest build only: a push to `beta` removes the `stable` catalog and the other way around. For Pages, publish one branch, e.g. `publish_branches: stable`.
### S3 compatible storage

The `s3` target uploads with `boto3`, so it works with services that have an S3 compatible API, such as AWS S3, Cloudflare R2, Backblaze B2, DigitalOcean Spaces, Wasabi, MinIO and Hetzner Object Storage.
**It has only been tested with Cloudflare R2.** Other services should work, but they have not been tried.

Set the secrets `S3_ACCESS_KEY_ID` and `S3_SECRET_ACCESS_KEY`, and the `endpoint_url` option (or the `S3_ENDPOINT_URL` secret as an environment variable when running locally). Without an endpoint it uses AWS S3. Set `region` when the service needs one (R2 uses `auto`, the default).

The older secrets of Cloudflare R2 still work: `CDN_TOKEN_NAME` and `CDN_TOKEN_VALUE` are the access key, and without an endpoint, `CDN_ID` (the Cloudflare account id) gives the R2 endpoint `https://<CDN_ID>.r2.cloudflarestorage.com`.

The files go to `<prefix>/<catalog>/` in the bucket. The packages, details and icons are uploaded first and the index files last. The bucket has to serve the files publicly, for example through a CDN or a public bucket URL. Other storage APIs (Azure Blob, Bunny Storage and so on) are not supported.

The JSON files are uploaded with `Cache-Control: public, max-age=60`. With the secrets `CLOUDFLARE_ZONE_ID` and `CLOUDFLARE_PURGE_CACHE_TOKEN` (an API token with the Zone > Cache Purge permission), the Cloudflare cache of the uploaded files is purged after the upload. Without them, or when the purge fails, the job only prints a warning.

The workflow and its actions are used at `@main`. Fork the repository or change the `@main` of the actions in `publish.yml` to pin a version.

## Use it locally

Python 3.11 or newer. Only the S3 upload needs `pip install boto3`.

```
python apppublisher.py matrix [--apps-dir Apps] [--sdk-version <version of apps without target.sdk>]
python apppublisher.py merge downloaded_apps release_files
python apppublisher.py check-versions [base-ref] [--apps-dir Apps]
python apppublisher.py bump major|minor|patch [--apps-dir Apps]
python apppublisher.py release <folder with .app files> [--catalog-file catalog.txt]
python apppublisher.py publish s3 <folder> --catalog <catalog> [--endpoint-url <url>] [--region <region>]
                                  # env: S3_ACCESS_KEY_ID, S3_SECRET_ACCESS_KEY, S3_ENDPOINT_URL
python apppublisher.py publish pages <folder> --catalog <catalog> --out <site folder>
python apppublisher.py purge-cache <folder> --catalog <catalog> [--prefix apps] [--base-url https://cdn.tactilityproject.org]
                                  # env: CLOUDFLARE_ZONE_ID, CLOUDFLARE_PURGE_CACHE_TOKEN
```

`release` runs in a git repository, as it stores the commit hash. It renames the `.app` files to `<app id>-<version code>.app`, writes the catalog files next to them and the catalog folder (e.g. `beta/0.8`) to `catalog.txt`, empty when the apps aren't published. Then `publish` uploads or copies the folder.
An app needs `description.short` (at most 32 characters) in its `manifest.properties`.

Tests: `python -m unittest discover -s tests`.

## License

[Apache License v2](LICENSE.md)
