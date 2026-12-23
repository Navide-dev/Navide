# Navide Marketplace Registry

Self-hosted plugin marketplace registry for the Navide / Agent-Team project.
Standalone FastAPI service, managed with [uv]. It does **not** touch the
Electron app or `backend/agent_team_backend/` — it is purely additive under
`marketplace/`.

See [`FORMAT.md`](./FORMAT.md) for the `.vsix`-style package format.

> **Deployment status.** The Official Registry API is served at
> `https://server.navide.dev/registry` (a path prefix on the Navide server
> host); packaged App builds point there by default. The website is at
> `https://marketplace.navide.dev` (storefront) and
> `https://cloud.navide.dev` (developer console); see Host routing. See
> [Deployment](#deployment-official-registry-at-servernavidedevregistry) for
> the container, secrets and operational requirements. Known limit before
> wider use: package blobs live on the local data volume
> (`LocalStorageBackend`). Schema changes go through
> [migrations](#schema-migrations); a version may carry one artifact per
> platform target (see [Per-target artifacts](#per-target-artifacts)).
> Third-party publishing is open; see
> [the plugin development guide](../../docs/en-US/plugin-development.md).

## Run locally

```bash
# From the repo root; creates marketplace/registry/.venv on first run.
uv --project marketplace/registry run \
  uvicorn registry.app:app --reload --port 8787
```

Data (SQLite DB + package blobs) lands in `./.registry-data` by default;
override with `REGISTRY_DATA_DIR=/some/path`.

Health check: `curl http://localhost:8787/api/health` → `{"status":"ok"}`.

The `X-Admin-Token` endpoints (`POST /api/publishers`, `/featured` and the
`/api/admin/*` review/blocklist API) fail closed: while `REGISTRY_ADMIN_TOKEN`
is unset or blank they return `401` and log a warning. Set a token and send it
as `X-Admin-Token`. For a throwaway local registry only,
`REGISTRY_ALLOW_OPEN_ADMIN=1` leaves `/api/publishers` and `/featured` open
while no token is set (the startup log warns); `/api/admin/*` stays closed, and
the `official` profile refuses to start with it.

## Run tests

```bash
uv --project marketplace/registry run pytest marketplace/registry/tests
```

## HTTP API

| Method | Path | Behavior |
|---|---|---|
| GET | `/api/health` | Liveness probe. |
| POST | `/api/publishers` | Register/update a publisher's Ed25519 public key + bearer token. Admin-gated by `X-Admin-Token`; `401` while `REGISTRY_ADMIN_TOKEN` is unset or blank (unless `REGISTRY_ALLOW_OPEN_ADMIN`) and on a missing or wrong token. |
| POST | `/api/publish` | Upload a `.vsix` package (multipart field `package`); requires a `Bearer` publisher token and (in strict mode) a valid `signature`. Validates manifest, verifies signature, stores blob + assets, appends a version artifact for `?target=` (default `universal`) with a trust tier. 409 on a duplicate (version, target), on mixing `universal` with platform targets in one version, or on a yanked version; `?channel=testplace` needs a token and a vetted namespace (401/403), runs the automatic checks only (422 when one blocks) and signs a 90-day `expiresAt`; 400 on a `?channel=` that is unknown or does not match the version's SemVer channel; 403 on cross-namespace/bad-signature, 401 on bad/missing token. |
| GET | `/api/extensions` | Search (`q`) over name/description/categories, newest first, paginated (`offset`, `limit`). |
| GET | `/api/extensions/{namespace}/{name}` | Extension detail + full version list, registry envelopes/signatures, and root-signed trust metadata. |
| GET | `/api/extensions/{namespace}/{name}/{version}/download` | Stream one artifact's blob **and increment** its download counter plus the aggregate one. `?target=` picks the artifact exactly (no fallback to `universal`); it may be omitted only when the version has a single artifact, else `400` lists the available targets. With `REGISTRY_MIRROR_BASE_URL` and `REGISTRY_MIRROR_MANIFEST` set, a non-yanked artifact the manifest lists with its digest answers `302` to `<base>/<package_key>` (`Cache-Control: no-store`, `X-Package-Digest`) and still counts the download. |
| POST | `/api/extensions/{namespace}/{name}/{version}/yank` | Soft-yank a version — every target's artifact of it on one channel (excluded from latest resolution, still downloadable by exact version). `?channel=testplace` yanks the test build; otherwise the public artifacts, or the test build when the version has no public one. A version number belongs to one channel until promotion: publishing it on the other channel is refused (409). |
| POST | `/api/extensions/{namespace}/{name}/rating` | Retired: returns 401. Rating needs a Navide Cloud sign-in on the website (see below). |
| GET | `/api/testplace` | Testplace builds the calling Cloud account was invited to (account token). An uninvited account gets an empty list; 401 without a token. |
| GET | `/api/testplace/{namespace}/{name}` | One invited extension's live (unexpired, not revoked) testplace versions with their signed envelopes and the trust metadata; 404 exactly like a missing extension when the caller holds no seat. |
| GET | `/api/testplace/{namespace}/{name}/{version}/download` | Stream a live testplace artifact to an invited account (`?target=` as for public downloads). |
| POST | `/api/testplace/join` | `{ "token": "tpi_…" \| "tpc_…" }`: redeem a single-use invite token or an open public test code for the calling account. Every failure is the same 404; 409 `CODE_FULL` when a code has no seats left. |
| POST | `/api/testplace/{namespace}/{name}/leave` | Give up the caller's seat. |
| GET | `/api/testplace/{namespace}/{name}/withdrawn` | `{withdrawn: [{version, target}]}`: the test builds taken back (yanked or revoked; all of them when the publisher is frozen or disqualified). For any account that ever held a seat, revoked or not; anyone else gets the 404 of a missing extension. The App's kill switch for installed test builds. |
| GET/POST | `/api/testplace/{namespace}/{name}/invites` | Developer (publisher token of the namespace, or the owning account's token): list invites, or create `{ "labels": [...] }` single-use join tokens, returned once. There is no limit on how many invites an extension has. |
| POST | `/api/testplace/{namespace}/{name}/invites/{id}/revoke` | Developer: revoke an invite; a tester who joined through it loses access. |
| GET/POST | `/api/testplace/{namespace}/{name}/codes` | Developer: list public test codes, or create `{ "max_testers": n }` (any positive number; there is no upper limit). The extension's first code waits for a light admin review (`in-review`); later ones open at once. The code is returned once. |
| POST | `/api/testplace/{namespace}/{name}/codes/{id}/revoke` | Developer: stop new joins through a code; testers already in keep their seat. |
| GET | `/api/testplace/{namespace}/{name}/versions` | Developer: testplace versions with expiry and promotion state. |
| POST | `/api/testplace/{namespace}/{name}/versions/{version}/revoke` | Developer: revoke a testplace version early: it is yanked and listed in the tester detail's `withdrawn`, so each tester's Navide labels it at its next trust refresh and asks once whether to keep using, disable or remove it (0.2.28; 0.2.27 stopped it), and never offers to keep it once it has expired. Nothing goes into the public blocklist, which would tell anyone the version exists. |
| POST | `/api/testplace/{namespace}/{name}/versions/{version}/promote` | Developer: send the same artifact (digest unchanged) for Marketplace review. |
| GET | `/api/admin/testplace/codes`, `/api/admin/testplace/promotions` | Admin (`X-Admin-Token`): codes waiting for the light review, and promotion requests with tester count, testing period and report count. |
| POST | `/api/admin/testplace/codes/{id}/decision`, `/api/admin/testplace/promotions/{namespace}/{name}/{version}/decision` | Admin: `{ "approve": bool, "reason": "…" }` (a reason is required to reject; a promotion also names the reviewed `artifacts` digests). An approved promotion is re-signed on its SemVer channel with no expiry and becomes public. |
| POST | `/api/admin/testplace/{namespace}/{name}/versions/{version}/revoke` | Admin: force-revoke a testplace version (`{ "reason": "…" }`). |
| POST | `/api/extensions/{namespace}/{name}/featured` | Set the curation flag `{ "featured": bool }`. Admin-gated by `X-Admin-Token` (same gate as `/api/publishers`). |

**Security incidents.** A revoke or yank reaches a test build's testers only, through `/withdrawn`: online and signed in, within 15 minutes; offline or signed out, at the App's next trust refresh that reads the root-signed local-install document, which lists the withdrawn build's digest only (`testplace-withdrawn`; the App labels it and asks once, nothing is disabled), and at the latest when the build expires (up to 90 days). For a security problem an admin does not rely on that: block the package or publisher globally (signed `blockedPackages` / `blockedPublishers`, the existing takedown). Every App applies it at its next trust refresh (within 15 minutes while online), testers and everyone else alike; the tester routes stop serving it at once and list it as withdrawn. The cost is that the public learns the Navide plugin id exists; a security incident is worth it. An ordinary withdrawal goes through `/withdrawn`.

`GET /api/extensions` also accepts `category` (exact category filter) and
`sort` (`updated` default, `downloads`, `rating`). Each summary now carries
`download_count`, `rating_average`, `rating_count`, `featured`, and
`latest_targets` (the targets `latest_version` is published for); each entry in
a detail's `versions` is one artifact, carrying its `target` and
`download_count`.

## Per-target artifacts

A package version is published as **either** one `universal` artifact **or**
one artifact per platform target (`<platform>-<arch>` as Node reports it, e.g.
`darwin-arm64`, `win32-x64`) — never both. Rows are unique on
(extension, version, target); a duplicate target returns `409`, and so does a
platform artifact for a version that is universal (or the reverse). Mixing is
refused because the Client prefers an exact platform match over `universal`,
so a mixed version would install different bytes depending on what was
published when, and only a frontend-only package — which has nothing
platform-specific to split — is ever universal.

- **Storage.** New blobs live at `{namespace}/{name}/{version}/{target}/package.vsix`.
  Each row stores its own key, so artifacts published before per-target
  support keep their `{version}/package.vsix` key and still download.
- **Signing.** The registry-signed envelope already binds `target`; each
  artifact gets its own envelope, and the Client rejects an envelope whose
  target is not its own host target (or `universal`).
- **Yank** applies to the whole version, so "latest" resolves to the same
  version on every platform. A yanked version accepts no further targets.
- **Latest.** `latest_version` is the newest non-yanked version across all
  targets. A Host whose target the latest version lacks gets a clear
  "no artifact for host target" error rather than an older version.
- **Client selection** (`src/main/plugins/pluginTarget.ts`
  `selectPluginArtifact`): among the chosen version's rows, the exact host
  target, else `universal`, else an error naming the available targets. The
  download then passes `?target=` for a platform artifact.
- **Older Clients** pick the first row of a version and download without a
  target, so a multi-target version gets them a `400` (or an envelope target
  mismatch) instead of an install; universal versions are unaffected.

## Schema migrations

`registry/migrations.py` holds numbered, idempotent steps recorded in the
`schema_migrations` table; `create_db_engine` runs pending ones at startup,
after `create_all` creates any missing tables. Each step checks the live
schema before changing it (so a fresh database records every step without
work) and runs with its record in one `BEGIN IMMEDIATE` transaction, so a
failed step leaves nothing behind and concurrent starters apply it once.
The steps are listed in `MIGRATIONS` in `registry/migrations.py`.
Add a step by appending to `MIGRATIONS` with explicit SQL; never edit an
applied one.

## Discovery website

A dependency-light, server-rendered marketplace site is mounted on the **same**
FastAPI app (Jinja2 templates + self-hosted CSS in `registry/web_templates/`
and `registry/web_static/`; no JS build, no CDN assets). The `/api/*` JSON API
is untouched.

| Method | Path | Renders |
|---|---|---|
| GET | `/` | Home: Featured section, browse grid, keyword search, category filter, sort (downloads/rating/updated). Cards show displayName, publisher, description, categories, downloads, rating, trust badge, sensitive-capability warning. |
| GET | `/extensions/{namespace}/{name}` | Detail: rendered README, screenshots, rating, downloads, per-version trust tier + declared capabilities, install hint, publisher. |
| GET | `/extensions/{namespace}/{name}/{version}/assets/{path}` | Serve an image/asset extracted from the package blob (allow-listed against the version's recorded assets). |
| — | `/static/*` | Self-hosted CSS. |

**README rendering + sanitization.** READMEs are extracted from the stored
`.vsix` blob and rendered with `markdown-it-py` configured with raw HTML
**disabled** (`MarkdownIt("commonmark", {"html": False})`). Any `<script>` /
`<img onerror=…>` in a README is escaped to inert text, and dangerous link
schemes (`javascript:` etc.) are dropped by the built-in link validator, so no
user-authored active markup is ever emitted (`tests/test_web.py`).

**Ratings and reports.** A signed-in Navide Cloud member rates an extension
1-5 on its detail page (one rating per member, changeable and removable;
publishers cannot rate their own). `rating_sum` / `rating_count` cache the
member ratings only; anonymous ratings from before sign-in was required are
kept in `legacy_rating_*` for audit and never counted (migration 6). Members
report an extension from `/extensions/{namespace}/{name}/report`; admins
dismiss or act (yank / block) at `/admin/reports`, every event lands in
`report_audit`, and publishers see reports on their dashboard without the
reporter's identity. Ratings and reports are rate-limited per member.

## Security model

**Signing.** Publisher Ed25519 signatures authenticate strict-mode submissions,
but publisher keys are not part of the Client trust contract. After validating
the publisher, namespace, manifest, and complete archive, the registry signs a
canonical JSON envelope binding the archive digest, package/version/target,
publisher, signer `keyId`, and signing time. Extension detail responses include
that envelope/signature and current signer/blocklist metadata signed by the
registry root. A Client accepts this metadata only after verifying it with an
App- or user-pinned root; `rootFingerprint` in a response is informational and
MUST NOT establish trust.

The default `self-hosted-dev` profile creates persistent owner-only keys and a
persistent signer lifecycle under `REGISTRY_DATA_DIR/trust/`. Its signed metadata
is explicitly labelled `self-hosted-dev` and carries the generated root
fingerprint so an operator can approve that root out of band. It never claims
Official Registry provenance. The `official` profile never generates trust
material: startup requires an explicit deployment config whose expected root
fingerprint must match the configured root key and the root pinned into the App
build. Registry root and signer private-key files must be regular, non-symlink
files with owner-only permissions; generated files are created as `0600`.

**Publisher auth + namespace entitlement.** Publish/yank require an
`Authorization: Bearer <token>` header; the token is matched (sha256) against
`Publisher.token_hash`. A publisher may only publish/yank under **its own
namespace** — the `namespace` half of the manifest `id` must equal the
authenticated publisher (else `403`).

**Trust tier (`registry/trust.py`).** Accepted versions are `signed-verified`
after the registry signature is created. Permissive dev mode may accept a
submission without a publisher signature, but it still centrally signs the
accepted artifact before exposing it to clients.

`manifest.requires` is the declared capability allowlist; `fs` and `terminal`
are flagged as **sensitive** (filesystem/shell reach). Trust tier + capabilities
+ sensitive-capabilities are exposed per version in the extension API for the
Extensions view to warn users. This is metadata/gating only — no runtime sandbox.

### Policy config (env)

| Var | Default | Effect |
|---|---|---|
| `REGISTRY_VERIFIER` | `ed25519` | `ed25519` (real) or `accepting` (dev). |
| `REGISTRY_REQUIRE_SIGNATURE` | `true` | Reject unsigned publishes. |
| `REGISTRY_REQUIRE_AUTH` | `true` | Reject anonymous publish/yank. |
| `REGISTRY_ADMIN_TOKEN` | _(unset)_ | Gates `POST /api/publishers` and `/featured` (compared in constant time). Unset or blank refuses them and `/api/admin/*` with `401`; required and non-empty for the `official` profile. |
| `REGISTRY_ALLOW_OPEN_ADMIN` | `false` | Local dev only: with no admin token, leave `/api/publishers` and `/featured` open instead of refusing them (`/api/admin/*` stays closed). Ignored once a token is set; rejected by the `official` profile. |
| `REGISTRY_TRUST_PROFILE` | `self-hosted-dev` | `self-hosted-dev` for persistent locally generated trust material, or `official` for explicitly provisioned production material. |
| `REGISTRY_TRUST_CONFIG_FILE` | _(unset)_ | Required with `official`; path to the complete signer, root, rotation, validity, and blocklist policy below. Rejected for the default profile. |
| `REGISTRY_ROOT_PATH` | _(unset)_ | Public path prefix when served behind a reverse proxy, e.g. `/registry`. Requests are accepted with the prefix forwarded unchanged (AWS ALB) or stripped by the proxy, and every link the website emits carries it. `/registry-evil/...` is not served. Do not combine with `uvicorn --root-path`. |
| `REGISTRY_FORWARDED_ALLOW_IPS` | `*` | Container only (`deploy/entrypoint.sh` passes it to uvicorn `--forwarded-allow-ips`, with `--proxy-headers`). Lets the ALB's `X-Forwarded-Proto` through, so `og:url`, `og:image` and the dashboard's `registry_url` come out `https://`. The default `*` assumes only the ALB can reach the container port; otherwise set it to the ALB's subnet, e.g. `10.0.0.0/16`. |

### Official Registry trust deployment

Set `REGISTRY_TRUST_PROFILE=official` and point
`REGISTRY_TRUST_CONFIG_FILE` at a deployment-owned JSON file:

```json
{
  "schemaVersion": 1,
  "profile": "official",
  "expectedRootFingerprint": "sha256:<App-build-pinned-SPKI-digest>",
  "rootPrivateKeyFile": "/run/navide-keys/navide-registry-root.pem",
  "signer": {
    "keyId": "registry-2026-02",
    "privateKeyFile": "/run/navide-keys/navide-registry-signer.pem",
    "status": "active",
    "notBefore": "2026-08-01T00:00:00Z",
    "notAfter": "2027-08-01T00:00:00Z"
  },
  "trustedSigners": [
    {
      "keyId": "registry-2026-01",
      "publicKeyFile": "/etc/navide/trust/registry-2026-01.pub",
      "status": "rotating",
      "notBefore": "2025-08-01T00:00:00Z",
      "notAfter": "2026-09-01T00:00:00Z"
    }
  ],
  "blockedPublishers": ["compromised-publisher"],
  "blockedPackages": ["compromised.package", "acme.demo@1.2.3"]
}
```

All fields are required and unknown or duplicate JSON keys fail startup. The
current signer signs newly accepted artifacts. `trustedSigners` publishes prior
or staged public keys for rotation without granting them access to current
private signing material. Status is root-signed policy: `active` and
time-bounded `rotating` signers can validate artifacts, `expired` signers cannot
create new envelopes, and `revoked` signers fail closed. Package and publisher
blocklists are part of the same root-signed metadata. Changing the official
root requires a matching App build pin (or an authorization chain rooted in the
previous key); a Registry response cannot introduce its own replacement root.

The official profile also rejects verifier, signature, or publisher-auth
downgrades at startup and requires `REGISTRY_ADMIN_TOKEN`; those controls remain
configurable for `self-hosted-dev`.

`rootPrivateKeyFile` is needed by this current implementation to refresh trust
metadata. Production deployment must provide it as protected secret material;
moving root signing to an offline/HSM-backed publisher can replace this file
seam later without changing the Client wire contract.

## Packaging CLI (`navide-plugin`)

> **Deprecated for plugin authors.** The public `navide-plugin` is the SDK CLI
> (`packages/plugin-sdk/bin/navide-plugin.mjs`, shipped in
> `@navide/plugin-sdk`): `init`, `validate`, `package`, `keygen`, `sign`,
> `login`, `whoami`, `logout`, `publish`. See
> [`docs/en-US/marketplace-publishing.md`](../../docs/en-US/marketplace-publishing.md).
> This Python CLI prints a deprecation notice and stays for
> `scripts/publish-first-party-plugins.sh`, which signs and publishes the
> packages the first-party plugins' own repositories pack. Both CLIs share
> `~/.config/navide-plugin/credentials.json` and produce signatures this
> Registry verifies the same way (`tests/test_sdk_cli_compat.py`).

Console entry point (see `registry/cli.py`):

```bash
navide-plugin keygen  --out-dir . --name acme        # Ed25519 keypair -> acme.key/acme.pub
navide-plugin pack    ./plugin-src --out my.vsix      # frontend-only, universal
navide-plugin pack    ./backend-src --out mac.vsix --target darwin-arm64
navide-plugin sign    my.vsix --key acme.key --out my.sig
navide-plugin publish my.vsix --registry http://localhost:8787 \
  --signature my.sig [--target darwin-arm64]
```

`keygen` writes the private key owner-only (`0600`). `publish` reads the token
from `NAVIDE_PLUGIN_TOKEN` (or a stored `login`); a `--token` argument still
works but is visible in the process list. `login` and `publish` refuse a
plain-http registry that is not on loopback unless `--insecure-http` is given.
`--target` (default
`universal`) selects the Registry target bound into the signed envelope; a
package with a native backend must be published for its exact
`<platform>-<arch>` target.

`pack` requires `plugin-src/artifact-files.json` with a canonical `files` array
that names the manifest and every file to include. For a native backend, pass
the same `--target` when packing as when publishing so the executable path and
architecture are validated. `pack` reuses the format builder in
`registry/package.py`; `sign` reuses the Ed25519 primitives in
`registry/signing.py`.

## Deployment (Official Registry at server.navide.dev/registry)

The Registry runs as one container behind the load balancer that already
serves `wss://server.navide.dev/ws`, routed by the path rule `/registry/*`.
Deployment files live in `deploy/`:

| File | Purpose |
|---|---|
| `Dockerfile` | uv-built image, non-root user (uid 10001), data volume `/data`, health check on `/api/health`. Build context: `marketplace/registry`. |
| `deploy/entrypoint.sh` | Copies the key secrets into an owner-only directory, reads the admin token from a file, starts uvicorn. |
| `deploy/compose.example.yml` | Example Compose service: env, secrets, tmpfs key directory, data volume. |
| `deploy/official-trust.example.json` | Official trust config template (paths and the pinned root fingerprint; no secrets). |

**Path prefix.** Set `REGISTRY_ROOT_PATH=/registry`. An AWS ALB forwards the
path unchanged, which the app accepts; a proxy that strips the prefix works
too. The load balancer health check is `GET /registry/api/health`.

**Host routing.** The website moves to its own hosts while the API stays on
`server.navide.dev/registry`, which released Apps and CLIs have built in. Set
`REGISTRY_STORE_ORIGIN` and `REGISTRY_DEVELOPER_ORIGIN` (together) to turn it
on; the load balancer forwards every host to this one container with the path
unchanged, and the `Host` header picks the role (`registry/host_routing.py`):

| Host | Serves | Redirects (GET/HEAD only, 301) | `X-Robots-Tag` |
|---|---|---|---|
| Storefront, e.g. `https://marketplace.navide.dev` | `/`, `/extensions/{ns}/{name}` and its `/report`, `/removed`, package assets, rating and report forms, `/login`, `/auth/*`, `/logout`, `/static/*`, `/robots.txt` (allow); pages carry `<link rel="canonical">` | console pages → the console, same path | none |
| Developer console, e.g. `https://cloud.navide.dev` | `/publish`, `/publisher*`, `/developer/apply`, `/cli/authorize`, `/admin/*` (Testplace included), `/account/reset`, `/account/delete`, their forms, `/login`, `/auth/*`, `/logout`, `/static/*`, `/robots.txt` (disallow) | storefront pages → the storefront, same path; `/` → `/publisher` | `noindex, nofollow` |
| Legacy, `REGISTRY_LEGACY_HOSTS` (e.g. `server.navide.dev`), under `REGISTRY_ROOT_PATH` | the API, downloads, package assets, `/auth/*`, `/api/health`, every POST, `/robots.txt` | console pages (`/login`, `/publish`, `/publisher*`, `/developer*`, `/cli/authorize`, `/admin/*`, `/account/reset`, `/account/delete`) → the same path on the console with its query (older Apps and CLIs open them); storefront pages → `REGISTRY_LEGACY_REDIRECT_TO` | `noindex, nofollow` |
| Any other host (health checks by IP, the container healthcheck) | everything, as with routing off | none | `noindex, nofollow` |

Neither the storefront nor the console serves `/api/*` (404 there). Each of the
two signs in on its own host: its callback is `<origin>/auth/callback` and its
cookies are host-only, so both callbacks must be in navide-auth's
`REGISTRY_RETURN_URLS`; `REGISTRY_AUTH_RETURN_URL` stays the legacy callback so
a sign-in begun there before the move still finishes. With
`REGISTRY_AUTH_UPSTREAM` set, the sign-in page itself stays on that host too:
`/login` sends the browser to `<origin>/navide-auth/registry/sso`, and the
registry relays that path and its form post (and nothing else under
`/navide-auth`) to navide-auth, forwarding only navide-auth's own sign-in
cookie and the load balancer's X-Forwarded-For entry, and passing back only a
redirect to the same host's `/auth/callback`. The legacy
`/robots.txt` allows crawling by default so search engines see the redirects
and the `noindex`; set `REGISTRY_LEGACY_ROBOTS_DISALLOW=true` once the old URLs
have left the index.

**Secrets.** The root and signer private keys must reach the process as
regular, non-symlink, owner-only (`0600`) files; the Registry refuses to start
otherwise. Docker/Swarm secrets are mounted `0444` (Compose file secrets keep
the host file's owner and mode), so `deploy/entrypoint.sh` copies
`/run/secrets/navide-registry-root.pem` and
`/run/secrets/navide-registry-signer.pem` into `/run/navide-keys/` (a tmpfs
owned by the container user) as `0600`, and the trust config points at those
copies. With Compose file secrets, make the host files readable by uid 10001
(`chown 10001:10001 <file>; chmod 0400 <file>`). Never bake keys into the
image. The container needs:

- `REGISTRY_TRUST_PROFILE=official`
- `REGISTRY_TRUST_CONFIG_FILE` pointing at the trust config (non-secret; mount
  it read-only). Its `expectedRootFingerprint` must equal the root pinned in
  the App build, `resources/official-registry-root.pem`
  (`sha256:89dd424a…a35367`); startup fails on a mismatch.
- `REGISTRY_ADMIN_TOKEN`, or `REGISTRY_ADMIN_TOKEN_FILE` naming a secret file
  (read by the entrypoint). It gates `POST /api/publishers` and
  `/featured`; generate it randomly and keep it out of shell history.

**Data volume and backup.** `/data` holds the SQLite index (`registry.db`) and
every package blob (`packages/`). Use a named volume or host directory, back
it up (stop-the-world copy or `sqlite3 registry.db ".backup …"` plus the
`packages/` tree), and run a single worker: SQLite is the only index.

**Availability.** Root-signed trust metadata expires 24 hours after it is
generated (a fresh copy per request). Each App revalidates installed Registry
plugins against the copy from its last successful refresh; once that copy is
older than 24 hours, for example during a Registry outage longer than a day,
installed Registry plugins are quarantined until the Registry answers again. Put
uptime monitoring and alerting on `https://server.navide.dev/registry/api/health`.

### Publishing first-party plugins

One-off admin step: register the `navide` publisher with its public key and a
bearer token (the token is stored hashed; keep the plaintext for publishing):

```bash
python3 - <<'PY'
import json, os, pathlib, urllib.request
body = {
    "name": "navide",
    "display_name": "Navide",
    "public_key": pathlib.Path(os.path.expanduser(
        "<path-to>/plugin_publisher.pub.pem")).read_text(),
    "token": os.environ["NAVIDE_PLUGIN_TOKEN"],
}
req = urllib.request.Request(
    "https://server.navide.dev/registry/api/publishers",
    data=json.dumps(body).encode(), method="POST",
    headers={"Content-Type": "application/json",
             "X-Admin-Token": os.environ["REGISTRY_ADMIN_TOKEN"]})
print(urllib.request.urlopen(req).read().decode())
PY
```

Then, from the repository root:

```bash
NAVIDE_REGISTRY_URL=https://server.navide.dev/registry \
NAVIDE_PUBLISHER_KEY=<path-to>/plugin_publisher.key \
NAVIDE_PLUGIN_TOKEN=<navide publisher token> \
scripts/publish-first-party-plugins.sh --from-run <run id> --repo Navide-dev/navide-plans \
  --id navide.plans --version <version> [--target "linux-x64 linux-arm64"] [--yes]
```

The first-party plugins are built in their own repositories
(Navide-dev/navide-git, navide-mini-ide, navide-browser, navide-plans), whose
CI packs them; the script only signs and publishes. `navide.git` and
`navide.mini-ide` are frontend-only and published once as `universal` with
`--package <vsix> --id <plugin id> --target universal --version <version>`.

### Publishing platform-specific first-party plugins

`navide.plans` and `navide.browser` carry a PyInstaller backend, so every
target needs its own build. Their repositories' packaging workflow builds
each target the app ships (`darwin-arm64`, `linux-x64`, `linux-arm64`,
`win32-x64`, `win32-arm64`) on a runner of that target and uploads
`<id>-<version>-<target>.vsix` plus a `.sha256`. The workflows have no
secrets: signing and publishing stay on the maintainer's Mac, with
`--from-run <run id> --repo Navide-dev/navide-<name> --id <plugin id>`.
Publishing the same version for another target adds that target's artifact
to the version (see [Per-target artifacts](#per-target-artifacts));
re-publishing a target returns `409`.

Without `--yes` the script downloads the packages (`gh run download`), checks
each sha256 and the manifest id/version, and prints what it would publish.
`--target` limits it to the listed targets; leave out any target already
published for that version, which would `409` and stop the run. A single
already-packed file goes through `--package <vsix> --target <target> --version
<version>`. Both modes refuse a target outside the app's shipped list and a
package whose manifest is not the expected id and version.

A backend entry is written without an extension (`backend/navide-plans`); for
a `win32-*` target the Registry reads it as `backend/navide-plans.exe` and
takes the extension in place of the POSIX exec bit, exactly as the Host's
`backendEntryOnDisk` does. `navide-plugin pack --target <target>` applies the
same rule, so a Windows build packs and publishes like any other target.

## Third-party publishing

Self-service publishing is on when the four `REGISTRY_AUTH_*`/session
settings below are set; without them the registry behaves exactly as before
(admin-created publishers only).

- **Sign in** (`/publish`, `/login`, `/auth/callback`): the registry is the
  `registry` client of navide-auth (cloud.navide.dev/navide-auth). It signs the
  request with its own client secret, checks the returned signature, `client`,
  nonce (bound to a 10-minute login-state cookie), freshness and
  `email_verified`, then sets its own HttpOnly, Secure, SameSite=Lax session
  cookie (path = `REGISTRY_ROOT_PATH`). Only the member id, display name and
  email-verified flag are received; no Navide account token is involved.
- **Namespaces** (`/publisher/claim`): first come, first served; reserved words
  (`navide`, `official`, …) and look-alikes (`nav1de`, or a folded match of an
  existing namespace) are refused; at most 3 per account
  (`Publisher.navide_member_id`), not counting namespaces frozen by a
  qualification revocation or a reclaim. A frozen namespace keeps its name: no
  other account can claim it. `self_service.counted_namespaces` is the one
  count both the claim pre-check and the claim's `INSERT ... SELECT` use. A
  claimed namespace is review-required.
- **Review** (`/admin/review`, `GET /api/admin/review`,
  `POST /api/admin/review/{ns}/{name}/{version}/approve|reject`): uploads to a
  review-required namespace are stored `pending`, unsigned and invisible to
  every public read; approval registry-signs them, rejection needs a reason the
  publisher sees. Admin-created publishers (the official `navide` namespace)
  stay auto-approved. The queue shows name similarity (warn/block), a secret
  scan (file and line only, never the value), requested permissions and size.
  A similarity block cannot be approved; secret findings need an explicit
  false-positive acknowledgement. Target: 3 business days, no auto-approve.
  A decision carries the package digests the queue showed (`artifacts` in the
  JSON body, `artifact` form fields); if the pending set differs — a target was
  uploaded meanwhile — it is refused with 409 and the reviewer reloads.
- **Dashboard** (`/publisher/{ns}`): versions with review status and reasons,
  short-lived revocable tokens (≤ 90 days, stored as sha256), the signing
  public key, and optional DNS TXT verification
  (`_navide-verify.<domain>` = `navide-verify=<token>`) for a verified badge.
- **Blocklist** (`/admin/blocklist`, `/api/admin/blocklist`): entries join the
  trust-config lists in publish refusal and the signed trust metadata, and hide
  the package/publisher from public reads. `/removed` and `/api/removed` list
  every removal.
- **CLI**: `navide-plugin login --registry URL` opens the browser, receives a
  one-time code on a `127.0.0.1` loopback redirect (checked against a random
  `state`), and exchanges it with a PKCE verifier for a 30-day token stored in
  `~/.config/navide-plugin/credentials.json` (0600). `publish` uses it when no
  `--token`/`NAVIDE_PLUGIN_TOKEN` is given. No password is ever typed into the
  CLI.

### Developer qualification (0.2.27)

Only an approved developer can claim a namespace or obtain a publish token
(`qualification.py`). The record is keyed by `navide_member_id` and lives only
here; Cloud's `members` table is untouched, and no existing account is
approved by default.

- **Grandfathered namespaces** (migration 13): a namespace self-claimed before
  qualification existed keeps publishing for 30 days from the migration
  (`publisher.grandfather_until`) while its owner applies. The owner's first
  application, filed before the deadline, pauses the period; a rejection
  resumes it, extended by the pending time. Nothing else pauses it — an
  application filed after the deadline or a re-application after a rejection
  leaves the clock running — so the period cannot be stretched indefinitely. `GET /api/publisher/me` reports `grandfather: {until, paused,
  days_left, remind, expired}` (null when none applies) and the dashboard shows
  it, as a warning in the last 7 days. Past the deadline with no approved owner and
  no paused application, publishing is refused at once and a sweep (at most every
  10 minutes, on request traffic) reclaims the namespace the way a revocation
  tears one down, audited as `namespace.reclaim` by
  `system:grandfather-expired`; the account keeps its account token and may
  still apply.

- **Account token**: `/cli/authorize?scope=account` (same loopback + PKCE flow)
  issues an `nva_` token that names the Cloud account only. It can read and
  submit the account's developer application and list its versions; it never
  publishes. `/api/cli/token` answers `{token, scope, namespace, expires_at}`.
- **App sign-in through Navide Cloud**: `POST /api/cli/cloud-exchange`
  takes `{assertion, code_verifier, scope, namespace, label}`, where
  `assertion` is a short-lived (≤ 60 s) Ed25519 assertion Navide-Server signs
  for the signed-in member (`nvsa1.<kid>.<payload_b64>.<sig_b64>`, at most
  4096 bytes), bound to the App's PKCE challenge. It answers exactly like
  `/api/cli/token` and applies the same publish checks as `/cli/authorize`
  (`404` unknown namespace, `403 QUALIFICATION_REQUIRED`). Failures are `401`
  `ASSERTION_INVALID`, `ASSERTION_EXPIRED` (30 s clock skew allowed) or
  `ASSERTION_REPLAYED` (each `jti` is single-use, kept in
  `used_cloud_assertion`); repeated failures from one address get `429
  RATE_LIMITED` for a while. Without `REGISTRY_CLOUD_ASSERTION_KEYS_FILE` the
  route answers `404` and the App falls back to the browser sign-in. The
  exchange is audited as `cloud-assertion.exchange` (member, scope,
  namespace, jti, kid; never the assertion). `GET /api/developer/me/namespaces`
  (account token) lists the namespaces `/cli/authorize` would offer, as
  `{namespaces: [...]}`.
- **Application**: `GET|POST /api/developer/me/application` (account or
  publisher token) or the website form `/developer/apply`. Real-name fields;
  `field_sources` marks each field `user` or `agent-draft`. The GET answer
  also lists the account's frozen namespaces as `namespaces: [{namespace,
  frozen_at, frozen_reason}]`.
- **Admin queue**: `/admin/developers`, `GET /api/admin/developers`,
  `POST /api/admin/developers/{member_id}/approve|reject|revoke` (a reason is
  required to reject or revoke). Revoking, in one transaction, revokes every
  token of the account, freezes its namespaces, yanks all of their versions in
  every channel and revokes their publisher keys, and blocks the digest of
  every version they published with reason `qualification-revoked`.
- **Unfreeze**: `/admin/namespaces` lists frozen namespaces;
  `POST /admin/namespaces/{namespace}/unfreeze` (admin session + CSRF) and
  `POST /api/admin/namespaces/{namespace}/unfreeze` (`X-Admin-Token`, closed
  when `REGISTRY_ADMIN_TOKEN` is unset) take `{reason, restore_versions=false}`.
  The namespace goes back to the account that owned it, never another one
  (the body has no account field; an extra field is refused). Refused with
  `NOT_FOUND` (404), `NOT_FROZEN`, `OWNER_NOT_APPROVED` (the owner must be an
  approved developer now) or `OVER_ALLOWANCE` (the owner already has the
  per-account number of unfrozen namespaces) (409), or `REASON_REQUIRED`
  (400). Old publisher tokens and keys stay revoked: the owner issues a new
  token and registers a new key. Versions stay yanked and digests blocked
  unless `restore_versions`, which removes only the `qualification-revoked`
  digest entries this freeze added (per its `namespace.freeze` audit row) and
  un-yanks only the versions it yanked whose digest is then unblocked; a
  version yanked or a digest blocked for another reason stays, and so does a
  digest that a version of another, still frozen namespace has. Only the
  latest freeze is undone: a block left by an earlier freeze that was unfrozen
  without restoring stays (fail-closed); remove it on the blocklist if wanted.
  Audited as `namespace.unfreeze` with the reason and what was restored.
- **Own data**: `GET /api/publisher/me`, `PUT /api/publisher/me/key`,
  `GET /api/publisher/me/versions` (`?extension=&version=`).
- **Namespace members** (0.2.40, publisher token): `GET /api/publisher/me/members`
  returns `{namespace, your_role, members: [{member_id, role, added_by,
  added_at}]}`, the owner first; `POST /api/publisher/me/members`
  `{member_id, role: "publisher"}` and `DELETE /api/publisher/me/members/{member_id}`
  are the owner's only (403 `OWNER_ONLY`). The added account must be an approved
  developer (409 `QUALIFICATION_REQUIRED`); 422 `ROLE_INVALID` for any role but
  `publisher`, 409 `MEMBER_INVALID` for the owner or an existing member.
  A publisher gets a publish token for the namespace through `/cli/authorize`
  like the owner; the token is tied to it (`publisher_token.navide_member_id`),
  stops working (401 `TOKEN_REVOKED`) once the account is removed (removal also
  revokes it) or its qualification is no longer approved, and audits as
  `member:<its id>`. Testplace's developer endpoints (invites, codes, revoke,
  promote) take the owner's token only; a publisher may still publish with
  `?channel=testplace`. Revoking a member's qualification also revokes its
  tokens and login codes in every namespace. A publisher's `PUT /api/publisher/me/key` may only confirm
  the namespace's current key: a different key is 409 `KEY_EXISTS`, a first key
  or `replace` is 403 `OWNER_ONLY`. Audited as `namespace-member.add` and
  `namespace-member.remove` (with the number of tokens revoked).
- **Local-install trust**: `GET /api/trust/local-install` returns a separate
  root-signed document (`kind: local-install-trust`) with the keys of approved
  and first-party publishers (replaced or revoked ones as `revoked`) and the
  blocked package digests (blocklist kind `digest`) as `[{digest, reason}]`.
  `reason` is one of `security`, `admin` (the default for an admin entry),
  `qualification-revoked` or `developer-withdrawn`; the app disables, warns
  about or only labels an installed copy by it. The document also lists the
  digest of every withdrawn Testplace build (revoked, yanked or withdrawn with
  the qualification) as `testplace-withdrawn`, computed from the versions
  rather than stored as a blocklist entry: only the digest, never the package
  id or version (R-MED-3), no publish refusal, not on the public removed list,
  and an existing blocklist entry for the same digest keeps its own reason.
  The existing trust metadata is unchanged: released Apps reject any new
  field in it.
- **Errors**: new and changed JSON errors carry `detail: {code, message}` —
  `TOKEN_MISSING|INVALID|REVOKED|EXPIRED` (401), `TOKEN_SCOPE`,
  `QUALIFICATION_REQUIRED`, `NAMESPACE_FROZEN`, `DIGEST_BLOCKED` (403), yank
  `NOT_OWNER` (403) and `NOT_FOUND` (404).
- **Audit**: every application, decision, revocation, claim, token issue or
  revoke, key change, submission, yank and blocklist change is a
  `registry_audit` row naming the actor; `GET /api/admin/audit` reads it.

| Variable | Default | Meaning |
|---|---|---|
| `REGISTRY_AUTH_URL` | _(unset)_ | navide-auth base, e.g. `https://cloud.navide.dev/navide-auth`. |
| `REGISTRY_AUTH_SECRET` / `_FILE` | _(unset)_ | This registry's navide-auth client secret (≥ 32 chars; equals navide-auth's `REGISTRY_CONNECT_SECRET`, never the Discourse secret). |
| `REGISTRY_AUTH_UPSTREAM` | _(unset)_ | navide-auth's address as this container reaches it, e.g. `http://172.17.0.1:18790`. Set, the storefront and the console serve the sign-in page on their own host (needs host routing, and `REGISTRY_AUTH_URL` ending in `/navide-auth`). Unset, the browser goes to `REGISTRY_AUTH_URL`. |
| `REGISTRY_ACCOUNT_UPSTREAM` | _(unset)_ | navide-server's address as this container reaches it, e.g. `http://172.17.0.1:8080`. Set, the registry serves the Navide Cloud password-reset page (`/account/reset`, script-free) and relays its forms server to server to navide-server's `/api/account/*`, as JSON with no `Origin` and with `X-Forwarded-For` set to the visitor's address; navide-server must list this container's address in `NAVIDE_TRUST_PROXY` so its per-address limits key on the visitor. Unset, that page is `404`. |
| `REGISTRY_ACCOUNT_API_ORIGIN` | `https://server.navide.dev` | navide-server's public origin. The account-deletion page (`/account/delete`, always served, in English, 繁體中文 and 日本語 by `?lang=` or `Accept-Language`) calls its `/api/account/delete/*` straight from the browser, so navide-server must answer this console's origin by CORS (`NAVIDE_ACCOUNT_DELETE_URL`). The page allows only its own hashed script and connects only to this origin. A staging registry points it at the staging server. |
| `REGISTRY_AUTH_RETURN_URL` | _(unset)_ | Exact callback, e.g. `https://server.navide.dev/registry/auth/callback`; must be in navide-auth's `REGISTRY_RETURN_URLS`. |
| `REGISTRY_SESSION_SECRET` / `_FILE` | _(unset)_ | Signs the session and login-state cookies (≥ 32 chars, different from the auth secret). |
| `REGISTRY_ADMIN_MEMBER_IDS` | _(empty)_ | Comma-separated Navide member ids allowed into the review queue and blocklist UI. |
| `REGISTRY_COOKIE_SECURE` | `true` | `false` only for a plain-http local run (then http auth URLs are accepted). |
| `REGISTRY_STORE_ORIGIN` | _(unset)_ | Storefront origin, e.g. `https://marketplace.navide.dev`; set with `REGISTRY_DEVELOPER_ORIGIN` to turn on [host routing](#deployment-official-registry-at-servernavidedevregistry). |
| `REGISTRY_DEVELOPER_ORIGIN` | _(unset)_ | Developer console origin, e.g. `https://cloud.navide.dev`. |
| `REGISTRY_LEGACY_HOSTS` | _(empty)_ | Comma-separated hosts that keep the API under `REGISTRY_ROOT_PATH`, e.g. `server.navide.dev`; the first one is the API address the website shows. |
| `REGISTRY_LEGACY_REDIRECT_TO` | `https://navide.dev/` | Where website pages on a legacy host redirect. |
| `REGISTRY_LEGACY_ROBOTS_DISALLOW` | `false` | `true` makes the legacy `/robots.txt` disallow crawling. |
| `REGISTRY_CLOUD_ASSERTION_KEYS_FILE` | _(unset)_ | Path to Navide-Server's assertion public keys, `{"keys": [{"kid": "20261114", "public_key": "<Ed25519 SPKI PEM>"}]}`; list two during a rotation. Unset or missing turns `/api/cli/cloud-exchange` off (`404`); a malformed file, a bad `kid` (`[A-Za-z0-9_-]{1,64}`) or a non-Ed25519 key stops startup. Not secret, but kept out of Git. |
| `REGISTRY_REVIEW_NOTIFY_TO` | _(unset)_ | Admin address that gets one email per item entering a review queue (listing version, Testplace public code, Testplace promotion, developer application). The email holds only the kind, the package id, the submission time and the admin page link. Set with the next two, or leave all three unset to turn the email off. |
| `REGISTRY_REVIEW_NOTIFY_FROM` | _(unset)_ | Sender address; its domain must be a verified Amazon SES identity. |
| `REGISTRY_SES_REGION` | _(unset)_ | SES region. Credentials come from the host's instance role through boto3 (IMDSv2, so the hop limit must be at least 2 for a container); no key is configured. A failed send is logged and never affects the submission. |
| `REGISTRY_DECISION_NOTIFY` | `false` | `true` also emails the developer the outcome of each review (listing version, Testplace public code, Testplace promotion, developer application): approved or returned, the reason of a return, and the developer page link. The address is the contact email of the namespace owner's developer application; an admin-created namespace gets no email. Needs the three settings above. While the SES account is in the sandbox, only verified addresses receive it. |
| `REGISTRY_MIRROR_BASE_URL` | _(unset)_ | https base the package blobs are mirrored under, e.g. `https://dl.example.com/extensions` (no trailing `/`). Needs `REGISTRY_MIRROR_MANIFEST`; with both set, a public download of a non-yanked artifact the manifest lists with the digest the registry holds answers `302` to `<base>/<package_key>`. Every other download streams from storage, and Testplace downloads never redirect. |
| `REGISTRY_MIRROR_MANIFEST` | _(unset)_ | Path of the list of blobs verified on the mirror, e.g. `/data/mirror-verified.txt`: one `<package_key> <sha256>` line per blob, blank lines and `#` comments ignored. Read at startup and again when its mtime or size changes, so editing it needs no restart. A missing, unreadable or malformed file (one bad line voids it) lists nothing and logs a warning; a listed digest that differs from the registry's streams the download and logs a warning. Emptying or removing the file turns the redirect off. |

[uv]: https://docs.astral.sh/uv/
