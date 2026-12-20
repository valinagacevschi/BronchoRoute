<!-- Changes: document GitHub Releases auto-update (ask before download; Settings switch). -->
<!-- Changes: document tag-driven release workflow, secrets and Check for Updates. -->
<!-- Changes: document npm run build:ffmpeg and the packaged LGPL binary path. -->
# BronchoRoute desktop shell

Electron shell for BronchoRoute. It wraps the Python sidecar
(`pipeline/app_server.py`), the viewer, downloads for model weights and the
optional realism model, packaging, and updates.

Run in development from this directory:

```sh
npm install
npm start
```

The shell starts `pipeline/app_server.py` with `uv` (must be on `PATH`) and opens
the viewer. Set `BRONCHOROUTE_DATA_ROOT` to use a data root other than
`~/Library/Application Support/BronchoRoute` (a pipeline tree, for local dev).

See also [../README.md](../README.md) and [../public/README.md](../public/README.md).

## Video

Live Record writes MP4 H.264 with ffmpeg's `h264_videotoolbox` encoder. An LGPL
ffmpeg build has no `libx264`, so the encoder name stays `h264_videotoolbox`.
In development, `BRONCHOROUTE_FFMPEG` selects the binary when it is set to an
existing path; otherwise the shell uses `ffmpeg` on `PATH`. A packaged app uses
`process.resourcesPath/ffmpeg/ffmpeg` (`Contents/Resources/ffmpeg/ffmpeg`).

Build the bundled binary on an Apple Silicon Mac (no Homebrew libs linked into
it):

```sh
npm run build:ffmpeg
```

That writes `build/ffmpeg/ffmpeg` and `build/ffmpeg/BUILD_INFO.txt` (pinned
source SHA-256 and configure line). `npm run pack` copies `build/ffmpeg` into
`Contents/Resources/ffmpeg`. Sign/notarize covers that binary with hardened
runtime and no entitlements.

## Model weights

Dev mode uses the TotalSegmentator weights already on this Mac and does not
download them. A packaged app downloads the manifest in `weights-manifest.json`
into `<data root>/models/nnunet/results` before an Archive can be processed.
Cases already stored still open. Set `BRONCHOROUTE_FORCE_WEIGHTS=1` to show that
download in dev, and `BRONCHOROUTE_WEIGHTS_BASE_URL` to point it at a mirror
other than the GitHub Release.

```sh
scripts/mirror-weights.py --pack --dry-run
```

`--pack` writes stored zips and updates the manifest. `--upload` prints `gh
release` commands and does not run them.

## Realism model

The realism model (`unet-ct-int8.onnx`, 98 MB, from the
[Hugging Face repo](https://huggingface.co/asandeistefan/broncho-sim2real))
downloads into `<data root>/models/realism` from the Settings "Realistic fork
views" row.
Download and Remove toggle: Download shows when the model is missing, Remove when
it is verified installed. Set `BRONCHOROUTE_MODELS_BASE_URL` to download from a
mirror other than the GitHub Release. Dev/`npm start` can use a local pipeline
tree's model file directly; the download verifies size and SHA-256 before the
file is used.

## Updates

A packaged app checks GitHub Releases for `valinagacevschi/BronchoRoute` once
after the viewer loads, only when Settings → "Check for updates at launch" is on
(default). Changing that switch applies on the next launch. Dev/`npm start`
never checks. When an update is found, a native dialog asks before downloading;
after download, another dialog asks before restarting to install. Offline or
missing-release errors are logged once and do not block the app.

The app menu has "Check for Updates…". It runs the same check on demand, even
when the launch check is off. It shows "You are up to date" when there is no
update, and an info dialog in dev/unpackaged runs. Only one check runs at a time.

### Releasing

Set `version` in `desktop/package.json`, merge, then push a tag `v<version>`
(for example `v0.1.3`). `.github/workflows/release.yml` fails if the tag is not
`v` + that version (`scripts/check-release-tag.js`). A tag with a `-`
(`v0.1.3-rc1`) publishes as a GitHub prerelease; the updater does not offer
prereleases. The workflow builds Windows x64 and macOS arm64 in parallel,
uploads to a draft release, and makes the release public after both succeed. If
a build fails, the draft stays; fix and re-run the failed jobs.

Assets on the release:

| Platform | Files |
|---|---|
| Windows x64 | `BronchoRoute-<v>-x64.exe`, `.exe.blockmap`, `latest.yml` |
| macOS arm64 | `BronchoRoute-<v>-arm64.zip` (used by the updater), `.zip.blockmap`, `latest-mac.yml` |

The macOS job signs with Developer ID and hardened runtime, notarizes and staples
the app and DMG (`npm run sign`), then zips the signed app with
`electron-builder --prepackaged dist/mac-arm64`. The Windows installer is not code-signed.
`build-windows.yml` stays as the main-branch build check (`--publish never`).

Repository secrets for the macOS job:

| Secret | Value |
|---|---|
| `MACOS_CERTIFICATE` | base64 of the Developer ID Application `.p12` (`base64 -i cert.p12`) |
| `MACOS_CERTIFICATE_PWD` | password of that `.p12` |
| `APPLE_ID` | Apple ID email used for notarization |
| `APPLE_APP_SPECIFIC_PASSWORD` | app-specific password for that Apple ID |
| `APPLE_TEAM_ID` | 10-character team id (used as `TEAM_ID`) |

The job imports the certificate into a temporary keychain, creates the
`br-notary-ci` notarytool profile, and deletes the keychain at the end.

`npm run pack` still builds the unpacked `dir` target with `--publish never`.
Release artifacts are arm64 `zip` (plus `dir` for smoke tests), named
without spaces, and must stay under 2 GiB. The DMG is built only as the
notarization container and is not uploaded to the release.

## Signing and notarisation

`npm run pack` leaves the app unsigned (`identity` is null). Sign that build on
this Mac.

Install the Developer ID Application certificate for your team
(`<YOUR_APPLE_TEAM_ID>`). An Apple Development certificate is not the signing
identity. In Xcode: Settings → Accounts → Manage Certificates, and add Developer
ID Application. Or create it at developer.apple.com, download it, and open it so
it is in the login keychain.

Create a notarytool keychain profile yourself. The command prompts for an
app-specific password; that password stays in the keychain.

```sh
xcrun notarytool store-credentials <profile> --apple-id <email> --team-id <YOUR_APPLE_TEAM_ID>
```

From this directory, after `npm run build:python`, `npm run build:ffmpeg`,
and `npm run pack`:

```sh
NOTARY_PROFILE=<profile> npm run sign
```

If `NOTARY_PROFILE` is unset, the script signs and verifies the app and DMG,
then stops before notarising. `npm run sign:adhoc` sets `IDENTITY=-`, signs
ad-hoc, and does not build a DMG or notarise.

The packaged app is arm64-only and quits on any other architecture.
`LSMinimumSystemVersion` is 14.0. The first launch on a Mac with less than 16 GB
of memory shows a one-time warning.

## Environment variables

| Variable | Purpose |
|---|---|
| `BRONCHOROUTE_DATA_ROOT` | Override the data root (local dev pipeline tree) |
| `BRONCHOROUTE_FFMPEG` | ffmpeg binary path in development |
| `BRONCHOROUTE_FORCE_WEIGHTS` | Force the weights download in dev (`1`) |
| `BRONCHOROUTE_WEIGHTS_BASE_URL` | Mirror for model weights |
| `BRONCHOROUTE_MODELS_BASE_URL` | Mirror for the realism model |
| `NOTARY_PROFILE` | Notarytool keychain profile name |
| `IDENTITY` | Signing identity override (`-` for ad-hoc) |
