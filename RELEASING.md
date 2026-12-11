# Releasing Navide

Navide ships as a signed + notarized macOS app, unsigned Windows x64 and
arm64 installers, and a Linux x64 AppImage and `.deb`. Users receive updates through
the in-app updater (electron-updater; the `.deb` updates through `apt`), which
downloads the full zip for every update — see "Updates are full downloads"
below for why.

We use a **two-tier** model.

| Tier | When | Command | Extra steps |
|------|------|---------|-------------|
| **Patch / hotfix** | small fixes, no new user-facing feature | `./release.sh patch` | none |
| **Minor / major** | new features, notable changes | `./release.sh minor` (or `major`) | announce (release notes, etc.) |

`release.sh` updates the README download links to the new version on **every**
release (patch included), so the download point always reflects the latest
version — no manual README edit is needed for any tier.

Every release — patch or major — is fully built, signed, notarized, and
published to GitHub Releases (with `latest-mac.yml`, `latest.yml` and
`latest-linux.yml`), then mirrored byte for byte to `dl.navide.dev` (see
"Download mirror" below). There is no "hot patch"
that skips the build; the difference between the tiers is only the **ceremony**
around it, not the build itself.

## Prerequisites

- Clean `main`, in sync with `origin/main` (`release.sh` enforces this).
- Signing assets present and GitHub secrets set. The signing assets and the exact
  commands to (re)apply the secrets are kept by the release maintainers outside
  the repository (5 secrets: `CSC_LINK`, `CSC_KEY_PASSWORD`, `APPLE_ID`, `APPLE_TEAM_ID`,
  `APPLE_APP_SPECIFIC_PASSWORD`). The mirror job needs two more,
  `NAVIDE_MIRROR_AWS_ACCESS_KEY_ID` and `NAVIDE_MIRROR_AWS_SECRET_ACCESS_KEY`
  (IAM user `navide-release-upload`, in the project's AWS account; it can only write
  `releases/*` in the mirror bucket and invalidate its distribution).
- `node`, `pnpm`, `uv`, `git` on PATH.

## Pre-release checklist

CI proves that every platform compiles, passes its unit tests and packages. It
does not prove the installed app works: v0.2.3's arm64 build passed every job
and still could not open a terminal pane until a VM run caught an event-loop
stall (#102). Walk this list before `./release.sh`; nothing here is automated.

1. **`main` is green on all three platforms** — the last CI run on `origin/main`
   passed Frontend and Backend checks for macOS, Linux and Windows. A PR whose
   Windows job was skipped or rerun-to-green does not count.
2. **Dry-run the release workflow** — trigger `Release` with
   `workflow_dispatch` on `main`. It builds every platform (macOS, Linux x64,
   Linux arm64, Windows x64, Windows arm64) without publishing. All jobs must
   pass, including the Windows `--self-check conpty` and `check-pe-machine`
   steps; download the Windows artifacts from the run for step 3.
3. **Smoke-test the installers on a real OS** — on a clean Windows and a clean
   Linux machine or VM (restore a snapshot; never test over an old install):
   install the dry-run artifact, launch, open one Terminal pane and type into
   it, open one CLI pane and reach its login prompt.
   Read `backend.log` for `loop_watchdog` stalls while doing so. Windows on Arm
   must run the arm64 build natively — verify with
   `GetProcessInformation(ProcessMachineTypeInfo)` and the absence of
   `xtajit64.dll`, not `IsWow64Process2`, which reports x64 emulation as native.
4. **Dependency audit warnings** — the Windows-on-Arm pass of the Dependency
   audit job only warns. Read its output; the `cryptography` pin for win_arm64
   is a known, accepted item until upstream ships newer wheels. The main
   pip-audit pass blocks on high and critical advisories (and on any advisory
   it cannot rate) but only warns on low and moderate ones
   (`scripts/pip-audit-severity-gate.py`): read those warnings too and decide
   whether the release bumps the package.
5. **What's New and CHANGELOG** — add the `whatsNew.ts` entry (below) and the
   release notes under `CHANGELOG.md`'s `## [Unreleased]` heading. `release.sh`
   bumps versions and README download links and renames that heading to
   `## [X.Y.Z] — YYYY-MM-DD` (left alone when the dated heading is already
   there; it stops when there is neither), but writes no notes of its own.
6. **Signing status** — macOS signs and notarizes in CI; Windows is unsigned
   and shows SmartScreen's "Unknown publisher" prompt. Do not describe a Windows
   build as signed anywhere until that changes. Windows signing, once a
   certificate exists, is done locally after the CI run, never in CI:
   `scripts/sign-windows-local.mjs` (docs/en-US/releases.md, "Windows code
   signing (local)").
7. **Is the production Marketplace Registry caught up with `main`?** — the
   Registry is deployed separately from the app, and a stale one refuses
   publishes the current code expects (in 0.2.31 it rejected `navide.plans`
   with a 400 because its manifest checks were 46 commits behind). Before
   tagging, check that the Registry *server* is current:
   - **Registry code**: `git diff <deployed tag>..main -- marketplace/registry`
     shows nothing beyond docs, or the change is deployed.
   - **Registry schema version**: on the Registry host, `SELECT max(version)
     FROM schema_migrations` in `$REGISTRY_DATA_DIR/registry.db` must equal the
     last entry of `MIGRATIONS` in `marketplace/registry/registry/migrations.py`
     on `main`. The API does not report it, so this needs host access.

   If either is behind, deploy the Registry first (a production change: it
   needs the user's explicit go-ahead), then tag.

   First-party plugin publishes (`git`, `mini-ide`, `plans`) do **not** gate a
   release: plugins ship through the Marketplace on their own schedule, and a
   plugin whose code has not changed needs no new version. Publish one when its
   code changed (see `scripts/publish-first-party-plugins.sh`), each publish
   with the user's go-ahead. To see what is live,
   `curl -s https://server.navide.dev/registry/api/extensions/navide/<name>`
   and read `latest_version` and `latest_targets`.
8. **Version catalog boundaries** — the App's "install another version" list
   grades every older version green, yellow or red from
   `scripts/release-catalog-boundaries.json`. Decide whether this release
   changes data compatibility: database schema or migrations, encryption,
   settings format, account sign-in, schedule state. If it does, add a rule
   below this version (what an older version would get wrong after going back,
   and its grade and impact codes from `src/shared/releaseCatalog.ts`), and
   list the change under the release report's risks. A release that changes
   none of these adds nothing.

### After the tag push

The GitHub Release is a **draft** until the very last job. The macOS job
creates it; the Linux x64, Windows x64 and Windows arm64 jobs upload into it;
`mirror-release` (shown as *Mirror vX.Y.Z to dl.navide.dev*) copies it to the
mirror once those four have passed; and `publish-release` (*Publish the GitHub
Release*) runs only when all five are green, turning the draft into the public,
Latest release. Until then neither the website nor the updater's GitHub
fallback can see it — though the mirror's `releases/latest/` already names the
new version in the seconds between the mirror and publish jobs. Confirm the
Release carries every asset listed under "Rollback" below plus a single
`latest.yml` whose `files` list names both `win-x64` and `win-arm64`; when the
publish job is green, run

```bash
scripts/verify-release-mirror.sh vX.Y.Z
```

which checks every asset's sha256 against GitHub's own `digest` and confirms
`releases/latest/` now names the new version (it reads the published
release, so run it after the publish job, not before).

Then check the version catalog the mirror job published. Its newest entry must
be the new version, its installer URLs and sha512 must match the latest*.yml,
and any older version whose grade changed must show the new grade. Rebuilding
it from GitHub and comparing covers all three (the new version's publish time
is left out: the mirror job built the catalog while the release was a draft):

```bash
node --experimental-strip-types scripts/build-release-catalog.mjs --tag vX.Y.Z --out expected.json
curl -fsSL https://dl.navide.dev/releases/latest/release-catalog.json -o published.json
diff <(jq 'del(.generatedAt, .releases[0].publishedAt)' expected.json) \
     <(jq 'del(.generatedAt, .releases[0].publishedAt)' published.json)
```

A warning on the mirror job's *Warn when release-catalog.json was not
published* step means the App still offers the previous release's list; re-run
the mirror by hand (below) once the cause is fixed.

**If a job fails**, nothing reaches users: a platform or mirror failure skips
`publish-release`, and the release stays a draft (visible only to maintainers
on the Releases page). Everyone stays on the previous version, the same as
before the tag push, except in the one case below.

- **Finish it**: fix the cause, then use **Re-run failed jobs** on the Release
  run. The failed job re-uploads with `--clobber` into the same draft, and the
  jobs it skipped — the mirror and publish jobs — run after it. A fix that
  needs new code needs a new patch version, not a moved tag.
- **Mirror fixed separately**: if you re-ran the mirror by hand
  (`gh workflow run mirror.yml -R Navide-dev/Navide --ref main -f
  tag=vX.Y.Z -f refresh_latest=true`, which can read the draft), publish with
  `gh release edit vX.Y.Z -R Navide-dev/Navide --draft=false --latest`.
- **Abandon it**: `gh release delete vX.Y.Z -R Navide-dev/Navide --yes`
  removes the draft and its assets and keeps the tag; add `--cleanup-tag` to
  delete the tag as well. If the mirror job had already passed, also re-point
  the mirror's `releases/latest/` at the previous release (see "Rollback").
- **Only the publish job failed** (the mirror already passed): the updater
  already offers the new version from the mirror while GitHub still shows the
  old one. Re-run that job, or run the `gh release edit` command above.
- **Re-running an older tag's run** after a newer version shipped publishes
  that tag but leaves both GitHub's Latest and the mirror's `releases/latest/`
  on the newer version (`scripts/release-latest-guard.sh`; the job logs a
  notice). An equal tag is a plain rerun and is marked Latest as before. Only
  a manual mirror run with `refresh_latest=true` moves `releases/latest/`
  back — that is the rollback path.

## Pre-release step: Update What's New announcement

Before running `./release.sh`, add a new entry to `src/renderer/src/lib/whatsNew.ts` for the target version (e.g. `0.1.70`). Include title and bullet points in both `'zh-TW'` and `'en-US'`. This ensures that when users launch the newly updated app, the in-app What's New modal (`WhatsNewModal`) automatically pops up with the new features and fixes.

## Patch / hotfix flow

```bash
./release.sh patch      # e.g. 0.1.50 -> 0.1.51
```

`release.sh` bumps the version across all version files, runs the gates
(typecheck + frontend + backend tests), builds locally, commits, tags, and
(after you confirm) pushes `main` + the tag. The tag push triggers the
**Release** CI workflow: its macOS job signs, notarizes, and creates the
GitHub Release as a draft, then the Linux x64 and Windows x64 jobs add their
installers, and the Windows arm64 job adds its installer and merges both
Windows entries into one `latest.yml`. The mirror job then copies the finished
draft to `dl.navide.dev`, and only after that does the last job publish the
release. A failure anywhere leaves it a draft (see "After the tag push").
Existing users' apps auto-check (startup + every 30 min), download the
update in the background, and prompt "Restart to update".

That's the whole hotfix flow. `release.sh` already repointed the README
download links (and the `latest-release` badge tracks the newest release), so
new users downloading an installer always get the latest version too.

## Minor / major flow

```bash
./release.sh minor      # e.g. 0.1.50 -> 0.2.0
# or
./release.sh major      # e.g. 0.1.50 -> 1.0.0
```

Same as above (the README download links are updated by `release.sh`
automatically), **plus** announce as appropriate (release notes, etc.) after
the GitHub Release is published.

The draft is created with the dl.navide.dev download table above GitHub's
generated notes (`scripts/release-download-table.mjs`). If you replace the
notes by hand, put the table back on top:

```bash
gh release view vX.Y.Z --json body --jq .body > notes.md   # then edit notes.md
node scripts/release-download-table.mjs vX.Y.Z --into notes.md
gh release edit vX.Y.Z --notes-file notes.md
```

## Explicit version

The classic form still works unchanged:

```bash
./release.sh 0.3.0
```

## Download mirror

GitHub serves release assets through `release-assets.githubusercontent.com`
with one-hour signed URLs. Some networks filter that host, and from Taiwan it
has measured under 60 KB/s — below what a 200 MB installer needs to finish
before its URL expires (2026-09-16, users could not download the DMG from
GitHub or navide.dev, which linked the same URL). Every release is therefore
also served from `https://dl.navide.dev`, a CloudFront distribution in front of
the private S3 bucket `navide-releases` (in the project's AWS account, which also holds
the `navide.dev` zone).

- **Who writes it**: `.github/workflows/mirror.yml`, called by `release.yml`
  just before the job that publishes the release. It downloads the finished
  (still draft) GitHub Release on the runner, uploads
  it to `releases/<tag>/` (permanent) plus a `SHA256SUMS`, replaces
  `releases/latest/` wholesale, invalidates CloudFront, then downloads every
  file back from `dl.navide.dev` and fails on any sha256 mismatch. A release
  missing one platform's manifest is not mirrored at all — a partial mirror
  would send visitors to 404s.
- **Who reads it**: the website probes `releases/<tag>/<file>` with a HEAD and
  links there when it answers, GitHub otherwise (navide-web `src/release.ts`);
  the in-app updater reads `releases/latest/` as its feed and switches to the
  GitHub Release only after a network failure on the mirror
  (`src/main/updater-mirror-feed.ts`) — so a red `mirror-release` job leaves
  every client on the previous version until the mirror is re-run, which is why
  the verify step below is part of every release; the READMEs link the mirror
  first with a *GitHub* link beside each download, and `release.sh` repoints
  both.
- **Backfill or re-run by hand**: `gh workflow run mirror.yml --ref main -f
  tag=vX.Y.Z -f refresh_latest=<true|false>`. Pass `false` for an older
  release so `releases/latest/` keeps pointing at the newest one.
- **Verify**: `scripts/verify-release-mirror.sh vX.Y.Z` (add `--no-latest` for
  a backfilled older release).
- **Version catalog**: the mirror job also publishes `release-catalog.json`
  (`scripts/build-release-catalog.mjs`) to `releases/<tag>/` and
  `releases/latest/`, and attaches it to the Latest GitHub release as the
  App's fallback. When an older version turns out to have a compatibility
  problem, do not wait for a release: add the rule to
  `scripts/release-catalog-boundaries.json` on `main`, re-run the mirror for
  the current Latest tag (`gh workflow run mirror.yml --ref main -f
  tag=<Latest tag> -f refresh_latest=true`; the installers are copied again
  unchanged), and note it in the next release report.
- **Releases before the mirror** (v0.1.40 – v0.2.1, macOS only) cannot go
  through `mirror.yml`, which needs all three latest*.yml.
  `scripts/backfill-release-mirror.sh` copies them the same way; it is a dry
  run unless given `--execute`, and uploading needs the user's go-ahead.
- **Cost**: ~1.2 GB of S3 per release; CloudFront traffic has stayed inside the
  free tier. Nothing expires; old releases stay downloadable from the mirror
  as they do from GitHub.

## Releasing navide.git on its own

navide.git is developed in its own repository,
[Navide-dev/navide-git](https://github.com/Navide-dev/navide-git), and ships
through the Navide Marketplace without waiting for an App release. An
installed App picks the newer version up from the Marketplace (a verified
Marketplace copy wins over the bundled one of the same or a lower version),
so a Git fix reaches users without a new installer. The App installer carries
the version `official-plugins.lock.json` locks, downloaded and verified from
the official Registry at build time; the build accepts only the package bytes
whose sha256 the lock records, so the same lock always stages the same files.

1. **Branch and tests.** Change navide-git on its own branch in its
   repository; its CI runs the typecheck, the tests (the catalog checks
   included) and the build, validate and package steps. It installs
   `@navide/plugin-{contracts,sdk,ui}` from the tarballs a Navide GitHub
   Release carries; a change it needs in those packages ships in Navide first.
2. **Bridge contract.** Git's Git operations run in the Host over the
   first-party bridge, frozen in `src/shared/gitBridgeContract.json` (Host);
   the plugin keeps a copy of the version it is built against
   (`src/git-feature/gitBridgeContract.json`, `GIT_BRIDGE_VERSION`). A
   Git-only release leaves both untouched. Adding a `git.*` request or event
   is a minor contract version, removing or renaming one a major; it changes
   the Host copy and its `FROZEN` digest in
   `src/main/plugins/gitBridgeContract.test.ts` and needs a Host release
   first: raise `engines.navide` in navide-git's `manifest.json` to that App
   version so an older App never installs a Git that needs more than it
   serves. The Host serves any plugin contract of the same major and a lower
   or equal minor.patch (`PINNED_GIT_BRIDGE_VERSION`,
   `tests/infrastructure/gitBridgeContract.test.ts`). The bridge stays
   first-party only; there is no public `git` capability namespace.
3. **Version.** Bump the patch (or minor) version once per release cycle in
   navide-git's `manifest.json` and `package.json`, and add a CHANGELOG line
   there. The Registry refuses a version already published, so a second
   change needs a new version.
4. **Publish, with the user's go-ahead.** On the release machine, where the
   publisher key lives (never in CI or the repository), publish the vsix
   navide-git's CI packed:
   `NAVIDE_REGISTRY_URL=… NAVIDE_PUBLISHER_KEY=… NAVIDE_PLUGIN_TOKEN=…
   scripts/publish-first-party-plugins.sh --package navide-git.vsix --id navide.git --target universal --version <version>`.

   **Permission gate.** Before signing, the script runs
   `scripts/first-party-permission-gate.mjs`: for a plugin
   `official-plugins.lock.json` lists, it compares the new manifest with the
   version the App bundles and with the latest earlier, non-yanked version on
   the Registry, and refuses the publish, printing each difference, when the
   App's own bundled-refresh rule (`bundledUpdateNeedsApproval` in
   `src/main/plugins/bundledOfficialRefresh.ts`: a different disclosure or
   risk, or views added or removed) would hold it, or when `permissions` (the
   `system` capabilities included) or `engines` differ. An installed App
   refreshes its bundled copy from the Marketplace only while the new version
   discloses exactly what the bundled copy does and keeps its views; any
   other version is held as needs-approval, so it never
   updates on its own and every user has to approve it by hand (Navide 0.2.53
   to 0.2.55 also download it again on every refresh until then). When the
   change is intended and the user agreed to it, re-run with
   `--allow-permission-change`: the script prints the difference and the
   impact as a warning, then publishes.
5. **Check.** `curl -s https://server.navide.dev/registry/api/extensions/navide/git`
   shows the new `latest_version`; an installed App offers the update.
6. **Bundle it in the next App release.** Run
   `node scripts/update-official-plugin-lock.mjs navide.git@<version>`: it
   records the version and the sha256 of each target package the Registry
   publishes in `official-plugins.lock.json` and raises the matching entry in
   `src/main/plugins/officialPluginVersions.ts`; commit both. Raise
   `PINNED_GIT_BRIDGE_VERSION` if it was built against a newer contract, and
   update `tests/fixtures/navide-git/` (its manifest and target schema) and
   `tests/infrastructure/externalPluginUiKeys.json` (the plugin-ui strings it
   shows) from that version. `release.sh` stops before anything else when the
   locked version is not on the Registry, does not verify, or its sha256
   differs from the lock
   (`node scripts/stage-official-plugin-artifacts.mjs --check-registry`).

navide.mini-ide follows the same steps from
[Navide-dev/navide-mini-ide](https://github.com/Navide-dev/navide-mini-ide)
(`--id navide.mini-ide`), without a bridge contract: it uses public
capabilities only. Its pinned manifest lives in `tests/fixtures/navide-mini-ide/`
and its plugin-ui strings under `navide-mini-ide` in
`tests/infrastructure/externalPluginUiKeys.json`.

navide.browser follows them from
[Navide-dev/navide-browser](https://github.com/Navide-dev/navide-browser)
with one package per target: its packaging workflow builds each target the
App ships on its own runner, and the release machine lists them with
`scripts/publish-first-party-plugins.sh --from-run <run id> --repo
Navide-dev/navide-browser --id navide.browser --version <version> --yes`.
Every target must be on the Registry before an App release: each platform's
build stages its own. Its pinned manifest lives in
`tests/fixtures/navide-browser/`.

## Notes

- **Bump keywords** (`patch`/`minor`/`major`) compute the next version from the
  current `package.json`. Never hand-edit version numbers — always go through
  `release.sh`, or the version files desync and the script refuses to run.
- **Updates are full downloads**, not deltas. `scripts/fix-mac-update-zip.mjs`
  re-zips the signed app with `ditto` and deliberately leaves the now-stale
  `.zip.blockmap` alone; since `latest-mac.yml` carries no `blockMapSize`,
  electron-updater never consults the blockmap and fetches the whole `.zip`.
- **Channels** (stable/beta) are an orthogonal, user-facing choice in
  Settings → Updates — unrelated to the patch/major tiers. A beta CI publishing
  feed is not wired yet; the App side is ready for it.
- **First run after upgrade**: the backend backs up its JSON stores
  (`<app-data>/store-backups/<version>/`, last 2 kept) and forward-migrates the
  schema, so an upgrade never corrupts saved settings.
- **Rollback**: users can download an older installer from the Releases page; to
  pull a bad auto-update, remove/replace its `latest-mac.yml` / `latest.yml` /
  `latest-linux.yml` on the release **and** re-point the mirror's
  `releases/latest/` at the previous release, since the updater falls back to
  that prefix: `gh workflow run mirror.yml --ref main -f tag=<previous tag> -f
  refresh_latest=true`. That run also rebuilds `releases/latest/`'s
  `release-catalog.json` up to the previous tag, so the bad version leaves the
  App's version list; delete the bad release's own attached copy too
  (`gh release delete-asset <bad tag> release-catalog.json`), which the App
  reads when the mirror is unreachable. The bad version's own `releases/<tag>/` copy can stay —
  nothing links to it once the website's release list moves on — or be
  removed with `aws s3 rm --recursive`. A complete release carries
  `Navide-<v>-arm64.dmg` + `.zip` (+ `.blockmap`), `Navide-<v>-win-x64.exe`,
  `Navide-<v>-win-arm64.exe` (+ `.blockmap`), `Navide-<v>-x86_64.AppImage`,
  `Navide-<v>-amd64.deb`, and the three manifests.
