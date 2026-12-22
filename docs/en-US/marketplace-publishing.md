# Publishing to the Navide Marketplace

This guide takes a plugin from an empty directory to a listing on the Navide
Marketplace (`https://marketplace.navide.dev`; the developer console is
`https://cloud.navide.dev`, and the API the App and the CLI talk to stays
at `https://server.navide.dev/registry`). Every step uses one tool,
the `navide-plugin` CLI from `@navide/plugin-sdk`.

```text
init → validate → package → test on a local registry
     → sign in with Navide Cloud → claim a namespace → keygen + register key
     → navide-plugin login → sign → publish → review → listed
```

For what a plugin can do at runtime, see the
[Plugin Developer Spec v2](plugin-development-v2.md). For the exact archive and
manifest rules the Registry enforces, see
[`marketplace/registry/FORMAT.md`](../../marketplace/registry/FORMAT.md).

## Prerequisites

- **Node.js 20 or newer** and npm (or pnpm).
- **A Navide account with a verified email** — the same one you use for the
  Navide forum and Navide Cloud. Publishing signs in through it; the CLI never
  asks for your password.
- **For local testing only:** a checkout of the Navide repository and
  [uv](https://docs.astral.sh/uv/), to run a throwaway Registry.

### Install the CLI

The packages are distributed only as GitHub Release files, not through npm or
PyPI. Install them from the newest `plugin-packages-*` release,
[`plugin-packages-1.0.5`](https://github.com/Navide-dev/Navide/releases/tag/plugin-packages-1.0.5)
(its notes list each file's SHA-256), the same files Navide's own plugins
build against:

```bash
R=https://github.com/Navide-dev/Navide/releases/download/plugin-packages-1.0.5
npm install --save-dev $R/navide-plugin-contracts-1.0.5.tgz $R/navide-plugin-sdk-1.0.5.tgz
npx navide-plugin
```

Before a project exists, run the CLI straight from the release:
`npx --yes --package $R/navide-plugin-contracts-1.0.5.tgz --package $R/navide-plugin-sdk-1.0.5.tgz navide-plugin init …`
(see [Build for Navide](build-for-navide.md#1-five-minutes-to-a-running-plugin),
which also lists the tarballs' SHA-256 sums to check before the first install).
The packages keep one shared 1.x version with a
[twelve-month compatibility commitment](plugin-development-v2.md#compatibility-commitment-1x);
a new version is a new `plugin-packages-<version>` release. To try an
unreleased build, pack them from a Navide checkout instead:

```bash
# in the Navide checkout
pnpm install
scripts/publish-public-packages.sh        # dry run: builds and packs into dist/npm/

# in your plugin project
npm init -y
npm install --save-dev <checkout>/dist/npm/navide-plugin-contracts-<version>.tgz \
  <checkout>/dist/npm/navide-plugin-sdk-<version>.tgz
npx navide-plugin
```

The last command prints the usage of every command. The rest of this guide
writes `navide-plugin`; run it as `npx navide-plugin` (or through a
`package.json` script) inside a project that installed the tarballs. Outside
one, `npx navide-plugin` looks the name up on npm, where Navide publishes
nothing. The `init` templates write a `package.json` that installs them, and
[From zero to a listing](build-for-navide.md#from-zero-to-a-listing) runs
every step of this guide in order.

> The Registry repository also contains an older Python `navide-plugin`
> (`marketplace/registry/registry/cli.py`). It is deprecated for plugin
> authors and prints a notice saying so; it stays only for Navide's own
> first-party release scripts. Both CLIs read the same credentials file and
> produce signatures the Registry verifies the same way.

## 1. Create a plugin

```bash
navide-plugin init acme-hello --id acme.hello
```

`--id` is `<namespace>.<name>`: lowercase letters, digits and hyphens. The
namespace is the one you will claim on the Marketplace, and the id never
changes once published. `--name "Acme Hello"` sets the display name (default:
derived from the id). `init` refuses a directory that is not empty.

`--template vue` writes a complete, buildable project instead of the no-build
scaffold below: a Vue 3 view (Vite, `@navide/plugin-sdk`), a Python backend
over Backend Wire v1 with one method, one agent tool that calls it, a vitest
suite that drives the backend over stdio, and npm scripts — `build` (the view,
staged into `dist/package` with `.navide-build-complete` written last),
`build:backend` (PyInstaller, one executable for this machine), `check`
(`validate` and `scan` on `dist/package`), `test`, `package`. The id's last
segment, without hyphens, becomes the agent tool prefix, so it must be 2–16
lowercase letters or digits. [Build for Navide](build-for-navide.md) walks
through it in five minutes.

It writes a frontend-only plugin that validates and packages as is:

```text
acme-hello/
├── manifest.json          # Manifest v2: id, version 0.1.0, one main view
├── frontend/main/index.html
├── frontend/main/main.js
├── README.md              # shown on your listing page
├── artifact-files.json    # the exact files that go into the package
├── package.json           # installs the navide-plugin CLI from the release; never packaged
└── .gitignore             # keeps node_modules, *.key, *.vsix and *.sig out of Git
```

The same files are in the repository as
[`examples/hello-plugin`](../../examples/hello-plugin/). In the folder,
`npm install` installs the CLI and `npm run check` / `npm run package` run
the two commands of the next section.

Edit `manifest.json` — `marketplace.description`, `marketplace.license`,
`permissions`, views — following FORMAT.md. Keep `permissions` to what the
plugin actually calls; the reviewer sees every permission you request.

For a real project with a build step (TypeScript, Vite, Vue), keep your source
elsewhere and let the build write a staging directory such as `dist/package`
with this same shape; the
[Recommended source project](plugin-development-v2.md#recommended-source-project)
shows one. Every file the package contains must be listed in
`artifact-files.json` — the packager never zips a directory recursively, so
source files, keys and `node_modules` cannot slip in.

> **Every view must report that it has mounted.** Navide waits 10 seconds
> after a view's HTML loads; at install and update time a view that has not
> reported ready fails the package. The scaffold's `main.js` reports ready
> itself with `window.nav.ready()`, the call
> `createPluginViewRuntimeClient().ready()` makes, so it installs as written.
> Once a view has a build step, bundle it with `@navide/plugin-sdk` and call
> `createPluginViewRuntimeClient().ready()` after mounting instead; the SDK
> factories are described under
> [SDK interface](plugin-development-v2.md#sdk-interface). Navide never calls a
> `definePlugin` activation function.

## 2. Validate and package

```bash
navide-plugin validate acme-hello
navide-plugin package acme-hello
```

`package` writes `acme.hello-0.1.0-universal.vsix` (`--out` picks another
path). The archive is deterministic: packaging the same files again gives the
same bytes and therefore the same digest.

### Packages with a native backend: one package per target

A frontend-only plugin is published once, as `universal`. A plugin with a
`backend` is published once per platform target — `darwin-arm64`,
`linux-x64`, `linux-arm64`, `win32-x64`, `win32-arm64` are the targets Navide
ships for — and each package contains the one executable built for that
target:

```bash
navide-plugin package dist/package --target darwin-arm64
```

The SDK packages a backend only for the machine it runs on (`--target` must
equal the host's `<platform>-<arch>`), so build and package each target on a
machine of that platform, for example a CI matrix with one runner per target.
Write `backend.entry` without an extension (`backend/acme-hello`); on
`win32-*` targets the package must contain `backend/acme-hello.exe` instead.
See FORMAT.md, "Targets and backend entry".

### Test a native backend before publishing

A backend runs in Navide only inside the OS sandbox, after the user allows it,
and only answers the methods and events it declares. Publishing one also needs
an administrator to allow your namespace for native backends, a verified
publisher domain, `engines.navide` of at least `>=0.2.14`, and a non-empty
`backend.methods`. A backend package may also declare `shell: "allowlist"`
(shown to users as high risk, including that git/gh/glab can contact network
hosts and send workspace data); it then needs `engines.navide` of at least
`>=0.2.25`. `shell: "full"` is not available with a backend. See
[plugin-development-v2.md](plugin-development-v2.md), "Third-party backends".

`dev-backend` runs your built backend the same way, so what works here works
in Navide:

```bash
# one call, then exit (exit code 1 when the call fails)
navide-plugin dev-backend dist/package --call files.search --args '{"query":"todo"}'

# subscribe first, then watch events arrive while the call runs
navide-plugin dev-backend dist/package --subscribe files.indexProgress --call files.index

# interactive: type `<method> [json]`, `:subscribe <event>`, or `:quit`
navide-plugin dev-backend dist/package
```

- It uses the exact sandbox profile Navide uses: `sandbox-exec` on macOS;
  `bwrap` on Linux, and a clear refusal when bubblewrap or unprivileged user
  namespaces are unavailable; Windows is not supported yet.
- The backend's `HOME` and `TMPDIR` are a private data directory, by default
  `.navide-dev/<package directory name>/data` beside the package directory
  (`dist/.navide-dev/package/data` for `dist/package`), or `--data <directory>`.
  It is never inside the package directory, so a build cannot package it, and
  `validate` refuses any `.navide-dev` entry. It is also the only writable
  place. The backend has no network access and cannot read your home folder.
- Calls to methods, and subscriptions to events, that `manifest.json` does not
  declare are refused before they reach the backend, as in Navide.
- The Host bridge is served locally (0.2.39) when you name a workspace:
  `--workspace <directory>` answers the backend's `navide/host/call` requests
  under **the same admission rules Navide's Host applies** — the `filesystem`
  port only when the manifest declares `fs`, inside that directory only
  (`WORKSPACE_SCOPE_VIOLATION` outside it, symbolic links included), reads
  always and writes only with `--allow-writes` (your stand-in for the
  per-workspace write prompt a user answers in Navide); the `shell` port only
  when it declares `shell: "allowlist"`, running git, gh, glab and the declared
  executables through the same public command policy as the Host broker, in
  that directory and the way the broker runs them (git, gh and glab in a
  throw-away home with global and system Git config off, prompts, pagers and
  editors disabled, git's program-selecting keys overridden, and a workspace
  `.git/config` that selects a program refused; a declared executable as you
  run it from a terminal); gh and glab see your own sign-in only with
  `--provider-auth`, and its token values are redacted from what the backend
  reads. A shell command never needs `--allow-writes`: in Navide the shell
  grant is its own consent, separate from the per-workspace file-write
  prompt. `agents` ports answer `BACKEND_UNAVAILABLE` (there are no
  agents in dev-backend); every other port, and anything the manifest does not
  declare, is `CAPABILITY_DENIED` with reason `undeclared`. A request the
  local bridge refuses is one Navide refuses too. Without `--workspace`
  every request is denied (reason `no-workspace`), as before.
- Each bridge request is printed (`← bridge filesystem.read_file {...} →
  allowed` or `→ denied CAPABILITY_DENIED (undeclared): ...`) and appended to
  `<data>/activity.jsonl` as a row in the shape of Navide's Activity page
  (`plugin_activity`: `at`, `plugin_id`, `plugin_version`, `workspace`,
  `source`, `address`, `outcome`, `denied_reason`, `fs_path`,
  `shell_command`), so what you see here is what a user would see in Settings
  → Navide Plugins → Activity.
- Results print as `← result`, events as `← event`, and the backend's stderr
  as `[backend]` lines. When the backend ends, `• backend exited` means exit
  code 0 and `× backend exited` means it failed or was killed.

**Hot module replacement (assessed for 0.2.39, not built).** Developer Mode
already reloads a loaded folder on change, re-opens each view hidden and
checks its readiness before swapping, and restarts the backend only when
`backend` changed; a Vite dev server can serve a view's entry (its origin is
admitted by the network policy). What HMR would add is in-page state across
an edit, which needs the dev server's HMR client inside the plugin frame (a
WebSocket to the dev origin, allowed by the C1 policy), the view's own state
restore (`createPluginViewState` covers the stored part), and a rule for a
changed `manifest.json` (still a full reload with consent). The gain is
seconds per edit; the cost is a second reload path next to the folder reload,
so it waits for the SDK's in-memory Host mock (batch 3, E4), which gives a
view a far faster loop than any reload: run it in vitest against the mock.

## 3. Test against a local registry

A local Registry exercises the same publish checks as the Marketplace without
an account. From the Navide checkout:

```bash
node -p 'require("crypto").randomBytes(24).toString("base64url")' > /tmp/navide-registry-admin-token
REGISTRY_DATA_DIR=/tmp/navide-registry REGISTRY_ADMIN_TOKEN="$(cat /tmp/navide-registry-admin-token)" \
  uv --project marketplace/registry run uvicorn registry.app:app --port 8787
```

In another terminal, from your plugin project, create a key and register
yourself as a local publisher (on a local Registry the admin token stands in
for the Navide Cloud steps in section 4):

```bash
navide-plugin keygen --out-dir keys --name acme
export NAVIDE_PLUGIN_TOKEN="$(node -p 'require("crypto").randomBytes(24).toString("base64url")')"
node -e 'const fs=require("fs");process.stdout.write(JSON.stringify({name:"acme",token:process.env.NAVIDE_PLUGIN_TOKEN,public_key:fs.readFileSync("keys/acme.pub","utf8")}))' \
  | curl -sS -X POST http://127.0.0.1:8787/api/publishers \
      -H @<(printf 'X-Admin-Token: %s\n' "$(cat /tmp/navide-registry-admin-token)") \
      -H "Content-Type: application/json" --data-binary @-

navide-plugin sign acme.hello-0.1.0-universal.vsix --key keys/acme.key
navide-plugin publish acme.hello-0.1.0-universal.vsix --registry http://127.0.0.1:8787 \
  --signature acme.hello-0.1.0-universal.vsix.sig
curl -sS "http://127.0.0.1:8787/api/extensions?q=hello"
```

`publish` reads the token from `NAVIDE_PLUGIN_TOKEN`, so it never appears on
a command line; the throwaway Registry's admin token stays in
`/tmp/navide-registry-admin-token` and reaches curl through a header file for
the same reason.

A publisher created with the admin token is trusted, so its versions are
listed at once; a namespace claimed on the Marketplace is reviewed first
(section 5). A package with a native backend still meets the Marketplace's
package rules here (`backend.methods`, no `shell: "full"`, the minimum
`engines.navide`), so a refusal shows up locally rather than on the
Marketplace. The two publisher gates a local Registry cannot run, the admin
allowlist and a verified domain, are named in the `notices` of the publish
response. To install from the local Registry in a development build of
Navide, point the app at it as described under **Registry endpoints** in the
[Plugin development guide](plugin-development.md#packaging-and-publishing). A
packaged build honors those settings only while Developer Mode is on
(Settings → Navide Plugins); with it off it uses the Navide Marketplace.

This is one way to try a package inside Navide before publishing; the others are
Settings → Navide Plugins → **Install from File…**, which works in any
build and installs the file you pick as an unreviewed local package (it never
updates automatically), and Developer Mode → **Load from folder…**, which runs
your working folder with its view and backend and reloads it as you edit
(`navide-plugin dev <folder>` opens that same consent from a terminal; see
[The `navide-plugin dev` command](plugin-development-v2.md#the-navide-plugin-dev-command)). The development-build variable
`AGENT_TEAM_PLUGIN_DEV_PATH` writes no capability grant, so it cannot open a
Manifest v2 view and refuses a backend. A Registry or file install
grants the declared permissions and storage for that exact version as soon as
you approve it; it takes effect without **Restart Plugin** or relaunching Navide.

## 4. Publish to the Marketplace

### Apply for developer qualification

Only an approved developer can claim a namespace or get a publish token.
Apply once per Navide account, at **Developer application**
(`/developer/apply`) or from Navide. The application is real-name (legal
name, contact email, country, the namespace you intend to claim, what you
will publish); reviewers and you see those details, the Marketplace shows
only your display name. Review checks who is publishing and that you can be
reached, never which permissions your plugins ask for. A rejection comes with
a reason and you can apply again.

Revoking a qualification freezes every namespace of the account, revokes all
of its tokens and signing keys, takes every version down and blocks their
package digests as `qualification-revoked`. The reason is shown on each
namespace's dashboard. A frozen namespace keeps its name: it stays in your
account and no other account can claim it. It does not count toward the three
namespaces an account can hold, and a later approval does not unfreeze it, so
to publish again you claim a new namespace.

#### Namespaces claimed before developer qualification existed

A namespace you claimed before qualification existed keeps publishing for a
30-day grace period while you apply. Your namespace's dashboard shows the
deadline and warns in the last seven days.

- Your **first** application, submitted **before** the deadline, pauses the
  period until it is decided. If it is approved, the grace period no longer
  applies. If it is rejected, the period resumes with the days it had left.
- Nothing else pauses it. An application submitted after the deadline, or a
  new application after a rejection, leaves the clock running. This includes
  an account whose application was rejected before the grace period began:
  its next application is a re-application and does not pause the period.
- When the period runs out with no approved qualification and no paused
  application, publishing is refused at once and the namespace is reclaimed
  within minutes: it is frozen, its tokens and signing key are revoked, every
  version is taken down and their digests are blocked as
  `qualification-revoked`. The dashboard shows when and why.
- A reclaimed namespace is **not** released and is **not** unfrozen by a later
  approval. It stays in your account and no other account can claim its name,
  but it no longer counts toward the three namespaces an account can hold.
  After approval, claim a new namespace.

### Sign in and claim a namespace

1. Open <https://cloud.navide.dev/publish> and sign in with your
   Navide account, and make sure your developer qualification is approved
   (above).
2. Open **Claim a namespace** (`/publisher/claim`), check a name and claim it.
   Namespaces are first come, first served; reserved words (`navide`,
   `official`, …) and look-alikes of an existing namespace are refused, and an
   account holds at most three, not counting frozen ones. The namespace must equal the first segment of
   your plugin id and its `publisher` field.

### Namespace members

The owner of a namespace (the account that claimed it) can let other approved
developers publish under it (0.2.40). In Navide, sign in as a publisher in
Settings → Navide Marketplace → Developer and add the other account's Navide
Cloud account id under **Namespace members**. A publisher member signs in as a
publisher in its own Navide, or with `navide-plugin login`, and picks the
namespace; it can then publish and yank versions, but cannot change the
members or the signing key. It signs with the namespace's key, the owner's.
Removing a member stops its publish tokens for the namespace at once.

### Create and register your signing key

```bash
navide-plugin keygen --out-dir keys --name acme
```

This writes `keys/acme.key` (private, owner-only, never overwritten) and
`keys/acme.pub`. Paste the contents of `keys/acme.pub` into **Signing key** on
your namespace's dashboard (`/publisher/acme`) and press **Save public key**.
Keep `acme.key` out of Git and out of your package; anyone holding it can sign
submissions for your namespace.

A publisher has one signing key at a time. Signing in as a publisher from
Navide's Settings → Navide Plugins → Developer creates a second key, kept in
that computer's secure storage, and offers to register it — but it never
replaces a key the dashboard already holds by itself (0.2.39): the Registry
answers that a key is registered, the dashboard key keeps publishing, and
Settings shows the registered key's fingerprint with a button to **use this
Navide's key instead**. Press it only if you mean to publish from Navide from
now on; packages signed with the CLI key are refused afterwards until you
save that key on the dashboard again. (Before 0.2.39 the sign-in replaced
the key silently and the next CLI publish failed with `403 invalid package
signature`.)

### Log in from the CLI

```bash
navide-plugin login
```

The CLI opens the Marketplace in your browser and waits. Pick the namespace,
press **Authorize**, and the browser hands a one-time code back to the CLI on
a `127.0.0.1` port; the CLI exchanges it (with a PKCE verifier) for a publish
token valid for 30 days. The token is stored in
`~/.config/navide-plugin/credentials.json` (mode `0600`;
`$XDG_CONFIG_HOME` or `$NAVIDE_PLUGIN_CONFIG_DIR` move it). On a machine
without a browser, add `--no-browser` and open the printed URL yourself — the
browser must run on the same machine, because the code returns to
`127.0.0.1`.

```bash
navide-plugin whoami     # namespace and token expiry
navide-plugin logout     # forget the stored token
```

`whoami` reads the token `publish` would send: `NAVIDE_PLUGIN_TOKEN` first,
then the stored login. For `NAVIDE_PLUGIN_TOKEN` it asks the Registry
(`GET /api/publisher/me`) whose token it is; for a stored login it answers
offline, as before.

`logout` only deletes the local copy. To invalidate a token on the Registry,
revoke it under **Publisher tokens** on the dashboard. For CI, create a token
there and pass it as `NAVIDE_PLUGIN_TOKEN` instead of logging in.

Commands that talk to a Registry use `--registry`, then
`$NAVIDE_REGISTRY_URL`, then `https://server.navide.dev/registry`. For that
Official Registry, `login` opens its sign-in page on
`https://cloud.navide.dev`; any other Registry serves its own. `login` and
`publish` send your token, so they refuse a plain `http://` Registry unless it
is on loopback (`127.0.0.1`, `localhost`, `[::1]`); `--insecure-http`
overrides that for a local development host and prints a warning.

### Sign and publish

```bash
navide-plugin sign acme.hello-0.1.0-universal.vsix --key keys/acme.key
navide-plugin publish acme.hello-0.1.0-universal.vsix \
  --signature acme.hello-0.1.0-universal.vsix.sig
```

The signature is an Ed25519 signature over the package's SHA-256 digest; the
Registry checks it against the key you registered and refuses the upload with
`403 invalid package signature` if they do not match. `publish` takes the
token from `NAVIDE_PLUGIN_TOKEN`, then `login`. A `--token` argument still
works, but it is visible to other processes and kept in shell history, so
`publish` warns when you use it.

To publish from Navide instead, where you are already signed in, hand the
package to its publish form. The CLI reads and stores no token; you review and
submit in the Navide window:

```bash
navide-plugin publish acme.hello-0.1.0-universal.vsix --via-navide
```

It opens `navide://publish?path=<absolute path>[&target=<target>]` and prints
the link; `--no-browser` only prints it. `--registry`, `--token`,
`--signature` and `--insecure-http` do not apply: the form chooses them.

### Check the scan and the review

`navide-plugin scan` runs the Registry's publish-time static scan locally, on
a `.vsix` or on a staging directory (scanned exactly as `package` would build
it), and compares what it finds with what the manifest declares, the same way
users see it on the disclosure card. `--json` prints the report.

```bash
navide-plugin scan acme.hello-0.1.0-universal.vsix
```

After publishing, `navide-plugin status` lists your namespace's versions with
their review state (pending, approved, rejected with the reviewer's reason, or
yanked) and, once a version is approved, its risk level and anything the scan
found that the manifest does not declare. Name one plugin or version to narrow
it: `navide-plugin status acme.hello@0.1.0`. It reads the token like
`whoami`.

For a backend plugin, sign and publish each target's package with its target:

```bash
navide-plugin publish acme.hello-0.1.0-darwin-arm64.vsix --target darwin-arm64 \
  --signature acme.hello-0.1.0-darwin-arm64.vsix.sig
```

A successful upload answers `201` with `"review_status":"pending"`.

## 5. Review

Every version from a claimed namespace is reviewed by a person before it is
public. Until then it is invisible to search, the listing page and the Navide
app. The reviewer sees:

- **Signature** — whether the upload carried a valid publisher signature.
- **Name similarity** — your extension's name compared with existing ones. A
  near-copy of another extension's name blocks approval; a merely similar name
  is shown as a warning.
- **Secret scan** — the package contents are scanned for API keys, tokens and
  private key blocks (AWS, GitHub, Slack, Google, Stripe, Anthropic, OpenAI,
  npm, PEM private keys). Findings list the file and line only, never the
  value. A finding is not approved unless the reviewer marks it a false
  positive, so remove real secrets and publish a new version.
- **Permissions** — every `permissions` entry, with sensitive ones flagged.
- **Size** — against the 200 MiB limit.

The target is a decision within **3 business days**; there is no automatic
approval. Approval signs the version with the Registry key and lists it.
A rejection carries a reason, shown next to the version under **Versions &
review status** on your dashboard; fix it and publish a new version (a
version number, once used, cannot be reused).

All targets of one version are decided together. If you upload another target
while a version waits, the reviewer reloads and decides on the full set.

### How Navide labels the source

Navide shows where every installed Navide plugin came from, as a badge in the
installed list and on Marketplace results and detail pages, and as a fixed
**Source and review** row on every disclosure card. Only a Registry-signed
version reads as reviewed (**Reviewed**, or **Pre-release (reviewed)**). A
package installed from a local file or a developer folder is labelled as
such, its scan line reads "Not scanned (only Navide plugins installed from the
Navide Marketplace are scanned by Navide)", and an unsigned one shows its
publisher as **Self-declared**. No source is ever called verified or safe on
these labels.

## 6. Pre-releases

A version with a SemVer pre-release suffix is a pre-release:

```json
"version": "0.2.0-beta.1"
```

Pre-releases go through the same review. They never become the
`latest_version` while a stable version exists; the Registry reports the
newest one as `latest_prerelease_version` until a newer stable version is
published, and Navide installs it only for users who turn on **Get
pre-releases** for your extension. Build metadata (`1.0.0+build.7`) does not make a
version a pre-release.

A publish may name its channel with `?channel=stable` or
`?channel=pre-release`; it must match the version (`400` otherwise). Leaving
it out derives the channel from the version as above. `?channel=testplace`
publishes an invite-only test build that expires after 90 days (see
[Testplace](#testplace) below); it needs a publisher token of a namespace
whose developer qualification is approved. Public listings, details and
downloads never include a testplace version. Its
Registry envelope carries `channel` and `expiresAt` inside the signature, so
an App released before Testplace refuses it, and a current App refuses it
after it expires (`TESTPLACE_EXPIRED`) or when the channel is one it does not
know (`CHANNEL_UNSUPPORTED`).

A user who has not installed your Navide plugin yet can pick **Install *version*
(pre-release)** on its Marketplace page. That installs the newest pre-release and
turns on **Get pre-releases** for your Navide plugin only; Install keeps taking
the stable version. A Navide plugin with only pre-releases is installed this
way. Navide labels a pre-release **Pre-release (reviewed)**, never unreviewed.
`navide-plugin publish` says so when the Registry records a pre-release.

### Pre-release, Testplace or a local install

Pick by who should get the build and whether it must be reviewed first.
Testplace needs Navide 0.2.27 or later on the tester's side.

| | Pre-release | Testplace | Local install |
|---|---|---|---|
| Who can install it | Everyone who turns on **Get pre-releases** for your Navide plugin, or picks **Install *version* (pre-release)** | Only the testers you invite (no limit on how many) | Anyone you send the `.vsix` file to |
| Review | Same review as a stable version | Automated scan only for invited testers; a public test code adds a light human review | None; Navide does not scan it |
| Signed by the Navide Marketplace | Yes | Yes | No (your publisher signature at most) |
| Label in Navide | **Pre-release (reviewed)** | **Test build, no human review, expires *date*** | **Local file**, with "not reviewed by Navide" |
| Expires | No | After 90 days; the Navide plugin is turned off and its data kept | No |
| How users get it | The Navide Marketplace, as an update or with **Install *version* (pre-release)** | The Navide Marketplace, after accepting the invitation | **Install from file**, after a separate consent |

繁體中文：

| | 預覽版 | Testplace | 本機安裝 |
|---|---|---|---|
| 誰能安裝 | 對你的 Navide 外掛打開「接收預覽版」，或選「安裝 *版本*（預覽版）」的所有人 | 只有你邀請的測試者（人數沒有上限） | 你把 `.vsix` 檔案寄給的任何人 |
| 審核 | 和正式版相同的審核 | 受邀測試者只跑自動掃描；公開測試碼另有輕量人工審核 | 沒有；Navide 不會掃描 |
| Navide 市集簽章 | 有 | 有 | 沒有（最多只有發佈者自己的簽章） |
| Navide 裡的標記 | 「預覽版（已審核）」 | 「測試版，沒有人工審核，*日期* 到期」 | 「本機檔案」，並註明未經 Navide 審核 |
| 到期 | 不會 | 90 天後到期；Navide 外掛會停用、資料保留 | 不會 |
| 使用者怎麼取得 | 從 Navide 市集更新，或選「安裝 *版本*（預覽版）」 | 接受邀請後從 Navide 市集安裝 | 另外同意後「從檔案安裝」 |

日本語：

| | プレリリース版 | Testplace | ローカルインストール |
|---|---|---|---|
| インストールできる人 | その Navide プラグインで「プレリリースを受け取る」をオンにした人、または「*バージョン* をインストール（プレリリース）」を選んだ人全員 | 招待したテスターのみ（人数の上限なし） | `.vsix` ファイルを受け取った人なら誰でも |
| 審査 | 正式版と同じ審査 | 招待テスターは自動スキャンのみ。公開テストコードには簡易な人による審査が加わります | なし。Navide はスキャンしません |
| Navide マーケットプレイスの署名 | あり | あり | なし（あっても発行者自身の署名のみ） |
| Navide での表示 | 「プレリリース版（審査済み）」 | 「テスト版。人による審査なし。*日付* に期限切れ」 | 「ローカルファイル」、Navide の審査を受けていない旨を表示 |
| 有効期限 | なし | 90 日後。Navide プラグインは無効になり、データは残ります | なし |
| 入手方法 | Navide マーケットプレイスからの更新、または「*バージョン* をインストール（プレリリース）」 | 招待を受け入れたあと Navide マーケットプレイスから | 別途同意したうえで「ファイルからインストール」 |

### Testplace

Testplace hands a build to the testers you pick before it is reviewed for
the Marketplace. Only a namespace whose developer qualification is approved
can use it, and testers sign in to Navide Cloud: nobody else can see or
download the build, and it never appears in search or listings.

```sh
navide-plugin publish acme.files-1.3.0.vsix --channel testplace
navide-plugin testplace invite add acme.files alice@example.com "Bob (QA)"
navide-plugin testplace invite list acme.files
```

- `publish --channel testplace` runs the automatic checks only (a likely
  credential or a name too close to another Navide plugin refuses the build)
  and signs it with an expiry 90 days out.
- `invite add` creates one single-use join token per label and prints each
  once. A label is your own note (for example the address you send it to); it
  is never shown to the tester. Send the token yourself; the tester pastes it
  in Navide while signed in to Navide Cloud. There is no limit on the number
  of invites or testers; revoking one (`invite revoke`) removes that tester's
  access.
- `code create --max-testers <n>` opens a public test code for up to `n`
  testers, any positive number you choose. The first code of a Navide plugin waits for a light review by
  Navide; later ones open at once. `code revoke` stops new joins; testers who
  already joined keep their access.
- `revoke <id> <version>` withdraws a test build early. A yank does the same.
  Only the build's testers are told, never the public:
  - a tester who is online and signed in to Navide Cloud has it turned off
    within 15 minutes, and is never offered to keep it after it expires;
  - a tester who is offline or not signed in can keep running it until it
    expires, at most 90 days after it was published.

  A build that is actually malicious is handled by Navide's existing takedown
  and blocklist, not by a revoke.
- Two things still expire. A test build expires 90 days after it is published;
  its testers lose it then unless you publish a newer one or promote it.
  Testers sign in with a Navide Cloud account token that lasts 30 days, after
  which they sign in again in Navide.
- `promote <id> <version>` sends the same package to Marketplace review. When
  it is approved it becomes an ordinary stable or pre-release version (by its
  SemVer), and testers keep it without reinstalling.

## 7. Navide Plugin Packs

A Navide Plugin Pack installs a set of plugins together. It is a manifest with
`extensionPack` and nothing else to run:

```json
{
  "schemaVersion": 2,
  "apiVersion": "^1.0.0",
  "id": "acme.starter-pack",
  "name": "Starter Pack",
  "version": "1.0.0",
  "publisher": "acme",
  "permissions": {},
  "marketplace": { "description": "Acme's starter plugins.", "license": "MIT" },
  "extensionPack": ["acme.hello"]
}
```

With `{"files": ["manifest.json"]}` as its `artifact-files.json`, it packages,
signs and publishes like any frontend-only plugin (as `universal`). A pack has
no views, backend or permissions, lists 1–20 members, may not list itself, and
may not contain another pack. Navide confirms each member separately, with
that member's own permissions. Packs are listed under the `extension-packs`
category.

## 8. Yank a version

Yanking withdraws a version on every target: Navide no longer installs it or
updates to it, and it accepts no further targets. Copies already installed are
not removed. In Navide, use the yank button on Settings → Navide Marketplace
→ Developer; from a terminal, the CLI reads `NAVIDE_PLUGIN_TOKEN` or the token
`login` stored:

```bash
navide-plugin yank acme.hello@0.2.0-beta.1 --yes
navide-plugin yank acme.hello@0.3.0 --yes --channel testplace   # the Testplace build of that version
```

Without `--yes` it only says what the yank would do.

A yank cannot be undone; publish a new version instead.

## 9. How users report an extension

Anyone signed in with a Navide account can report a listing with **Report it**
on the extension's page on the Marketplace website
(`/extensions/<namespace>/<name>/report`); a signed-out visitor is sent to
sign in first and then returned to the form. A report names one reason —
malware, impersonation, spam, broken, or other — with optional details. A
member keeps at most one open report per extension and files at most 5
reports an hour.

Reports appear under **Reports from users** on your dashboard with their
status and the moderator's resolution; the reporter's identity is not shown.
Moderators handle them in the admin queue (`/admin/reports`) and either
dismiss a report or act on it: yank the version, or block the package or the
publisher. Removals, and why, are listed publicly at
<https://marketplace.navide.dev/removed>.

## 10. Re-listing Navide's own plugins at a release

The App bundles four first-party Navide plugins — `navide.git`,
`navide.mini-ide`, `navide.plans` and `navide.browser` — and they version
independently of the App (`src/main/plugins/officialPluginVersions.ts`). A user
who installed one from the Marketplace keeps that copy until a newer version
is listed there, so every App release that bumps one of them also lists the new
version on the Marketplace. This is a release step, done after the App release
is out, and each run needs the user's go: listing is public and cannot be
undone, only yanked (see [8. Yank a version](#8-yank-a-version)).

```bash
NAVIDE_REGISTRY_URL=https://server.navide.dev/registry \
NAVIDE_PUBLISHER_KEY=<path-to>/plugin_publisher.key \
NAVIDE_PLUGIN_TOKEN=<navide publisher token> \
scripts/publish-first-party-plugins.sh --from-run <run id> --repo Navide-dev/navide-<name> \
  --id <plugin id> --version <version> [--target "<targets>"] [--yes]
```

Each first-party plugin is built and packed by its own repository's CI
(`Navide-dev/navide-git`, `navide-mini-ide`, `navide-browser`, `navide-plans`).

- `navide.git` and `navide.mini-ide` are frontend-only and are listed once, as
  `universal` (`--package <vsix> --id <plugin id> --target universal --version <version>`).
- `navide.plans` and `navide.browser` carry a native backend and are listed
  per target, from their packaging run with `--from-run`.
- Only list a plugin whose version changed. A version that is already listed
  answers `409`.
- `navide.browser` is listed for the first time with 0.2.39.

The publisher key and token stay on the maintainer's machine; the CI
workflows only build and pack. The registry side of this (registering the
`navide` publisher, per-target artifacts) is in
`marketplace/registry/README.md`, "Publishing first-party plugins".

## Troubleshooting

| Message | Cause and fix |
|---|---|
| `navide-plugin: ... is not a safe package-relative path` / `is outside the frontend/assets/backend package boundary` | A path in `artifact-files.json` escapes the package layout. Keep files under `frontend/`, `assets/` or `backend/`, plus `manifest.json` and `README.md`. |
| `... is source-only or secret material` | A `.ts`, `.vue`, `.map`, `package.json`, lock file, `node_modules`, `tests`, `.env` or key file is listed. Ship build output only. |
| `manifest references '...', but that file does not exist` | A view `entry`, icon or the backend entry is missing from the staging directory. |
| `manifest references '...', but artifact-files.json does not list it` | The file is there but not in the `files` array; add it. |
| `package entry '...' is listed in artifact-files.json but does not exist` | The `files` array names a file the staging directory does not have; build it or remove it from the list. |
| `package entry '...' is dev-backend data (.navide-dev)` | `navide-plugin dev-backend` data was listed; remove it from `artifact-files.json`. |
| `static scan found network hosts the manifest does not declare: ...` (Registry, public channel) | Your manifest declares `permissions.network.hosts`, and the code names other hosts (the card would show them red). Add them to the declaration, or remove the code that reaches them; `navide-plugin scan` lists them first. |
| `backend package target '...' must match the build host target '...'` | Package each backend target on a machine of that platform and architecture. |
| `frontend-only package target must be 'universal'` | Drop `--target` for a plugin without a backend. |
| `private key must have owner-only permissions` | `chmod 600 keys/acme.key`. |
| `EEXIST: file already exists` from `keygen` | `keygen` never replaces a key. Use the existing one, or another `--name`. |
| `publish needs NAVIDE_PLUGIN_TOKEN or navide-plugin login` | Run `navide-plugin login`, or set `NAVIDE_PLUGIN_TOKEN`. |
| `refusing to send a publish token to http://... over plain http` | Use the Registry's `https://` URL. Plain http is accepted only for a loopback Registry, or with `--insecure-http` on a local development host. |
| `401 invalid publisher token` | The token expired (30 days) or was revoked. Run `navide-plugin login` again; `whoami` shows the expiry. |
| `403 package signature is required` / `403 invalid package signature` | Sign the exact file you upload with the key whose `.pub` is on your dashboard. Re-packaging after signing changes the digest — sign again. |
| `403 publisher 'x' is not entitled to namespace 'y'` | The plugin id's namespace is not the one the token belongs to. Log in again and pick the right namespace, or fix the id. |
| `409 ...` on publish | That version and target already exist (or the version is universal and you sent a platform target, or the reverse). Bump the version. |
| `login state mismatch` / `login timed out waiting for the browser` | Start `navide-plugin login` again and finish in the browser within 5 minutes; the authorize page must be opened on the same machine. |
| The authorize page says you need a namespace | Claim one first (section 4). |
| The version is not in search | It is waiting for review (`review_status: pending`) or was rejected; check **Versions & review status**. |

## Command reference

```text
navide-plugin init <directory> --id <namespace.name> [--name <display name>] [--template default|vue]
navide-plugin validate <directory> [--target <target>]
navide-plugin scan <package.vsix | directory> [--target <target>] [--json]
navide-plugin package <directory> [--target <target>] [--out <file>]
navide-plugin keygen [--out-dir <directory>] [--name <name>]
navide-plugin sign <package> --key <private-key> [--out <signature>]
navide-plugin verify <package> --key <public-key> --signature <signature>
navide-plugin login [--registry <url>] [--label <label>] [--no-browser] [--insecure-http]
navide-plugin whoami [--registry <url>]
navide-plugin status [<namespace.name>[@<version>]] [--registry <url>] [--json]
navide-plugin logout [--registry <url>]
navide-plugin publish <package> [--registry <url>] [--target <target>] [--signature <file-or-value>] [--channel testplace] [--insecure-http]
navide-plugin publish <package.vsix> --via-navide [--target <target>] [--no-browser]
navide-plugin yank <namespace.name>@<version> --yes [--channel testplace] [--registry <url>]
navide-plugin testplace invite add <namespace.name> <label>... | invite list <namespace.name> | invite revoke <namespace.name> <invite-id>
navide-plugin testplace code create <namespace.name> --max-testers <n> | code list <namespace.name> | code revoke <namespace.name> <code-id>
navide-plugin testplace versions <namespace.name> | revoke <namespace.name> <version> [--reason <text>] | promote <namespace.name> <version>
navide-plugin dev-backend <directory> [--call <method>] [--args <json>] [--subscribe <event,...>] [--data <directory>] [--workspace <directory>] [--allow-writes] [--provider-auth]
```
