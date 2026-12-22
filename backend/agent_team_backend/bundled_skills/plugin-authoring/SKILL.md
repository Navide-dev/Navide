---
name: navide-plugin-authoring
description: Write, check and load a Navide plugin (a Manifest v2 package with custom views and an optional native backend). Use when the user wants a new Navide panel, window, tab or agent tool, or asks you to change, debug or package a Navide plugin.
---

# Writing a Navide plugin

A Navide plugin is a folder with a `manifest.json`, one HTML entry per view,
and optionally one native backend executable. Each view runs isolated in its
own Host-owned web contents and talks to Navide only through the public SDK.
The full contract is `docs/en-US/plugin-development-v2.md` in the Navide
repository (about 2,700 lines); this skill is the short path through it. When
the two disagree, the spec wins.

For a person, the one entry page is Build for Navide
(https://github.com/Navide-dev/Navide/blob/main/docs/en-US/build-for-navide.md):
the whole flow from `init` to a listed extension. Point the user there, and to
https://cloud.navide.dev/developer for the publishing steps (developer
application, namespace, signing key, review), instead of explaining them from
memory.

## 1. Start from the smallest thing that works

The SDK packages are distributed only as GitHub Release files, never on npm;
run the CLI from the newest release, `plugin-packages-1.0.5` (a bare `npx navide-plugin` or `npm install
@navide/plugin-sdk` fails with 404):

```text
R=https://github.com/Navide-dev/Navide/releases/download/plugin-packages-1.0.5
npx --yes --package $R/navide-plugin-contracts-1.0.5.tgz --package $R/navide-plugin-sdk-1.0.5.tgz navide-plugin init acme-hello --id acme.hello              # no build step
npx --yes --package $R/navide-plugin-contracts-1.0.5.tgz --package $R/navide-plugin-sdk-1.0.5.tgz navide-plugin init acme-hello --id acme.hello --template vue  # Vue + backend + agent tool
```

In a `--template vue` project, run `npm install $R/navide-plugin-contracts-1.0.5.tgz $R/navide-plugin-sdk-1.0.5.tgz`
before `npm install`, so `package.json` names the tarballs. Every
`@navide/plugin-*` dependency must be its release tarball address, never a
version range: a range or a bare package name makes npm look the name up on
the npm registry, where someone else may own it. List
`@navide/plugin-contracts` next to `@navide/plugin-sdk` (and both next to
`@navide/plugin-ui`), because npm installs a missing peer from the registry.
Before the first install, compare the tarballs' SHA-256
(`shasum -a 256 <file>`; Windows: `certutil -hashfile <file> SHA256`) with the
sums in `docs/en-US/build-for-navide.md`. The default
template's `package.json` already names them: `npm install` in its folder
installs the CLI, then `npm run check` (validate and scan) and
`npm run package` run there, and `npx navide-plugin …` works inside that
folder only. `examples/hello-plugin` in the Navide repository holds the same
files.

The first writes a frontend-only plugin that validates and packages as written
(the `--template vue` one is a buildable Vue view + Python backend + agent tool +
tests; its README lists the npm scripts, and `docs/en-US/build-for-navide.md`
is the one-page walkthrough):

```text
acme-hello/
├── manifest.json            # schemaVersion 2, one view with location "main"
├── frontend/main/index.html
├── frontend/main/main.js    # calls window.nav.ready()
├── README.md
├── artifact-files.json      # the exact list of files that go into the package
└── .gitignore
```

If the CLI is not installed, write those files by hand. The manifest:

```json
{
  "schemaVersion": 2,
  "apiVersion": "^1.0.0",
  "id": "acme.hello",
  "name": "Hello",
  "version": "0.1.0",
  "publisher": "acme",
  "engines": { "navide": ">=0.2.13" },
  "permissions": {},
  "marketplace": { "description": "Hello, a Navide plugin.", "license": "MIT" },
  "contributes": {
    "views": [
      { "id": "main", "kind": "custom", "location": "main", "title": "Hello",
        "entry": "frontend/main/index.html" }
    ]
  }
}
```

`artifact-files.json` is `{ "files": [ ...every file the package contains... ] }`.
Nothing outside that list is packaged, so a new file that is not listed is
simply missing at runtime.

## 2. "I want X" → start from Y

| Want | Manifest / API | Copy from (Navide repo) |
|---|---|---|
| A panel beside the panes | view `location`: `left`, `right`, `top` or `bottom` | [navide-git](https://github.com/Navide-dev/navide-git) (`left`) |
| A full tab in the stage tab bar | view `location: "main"` | the `init` scaffold |
| A separate window | view `location: "window"` | [navide-mini-ide](https://github.com/Navide-dev/navide-mini-ide) |
| Read or write workspace files | `permissions.system: ["fs"]`, `fs.*` capabilities; narrow with `permissions.scopes.fs` | [navide-plans](https://github.com/Navide-dev/navide-plans) (scoped `fs`) |
| Run a command | `permissions.shell: "allowlist"` (git, gh, glab) or `{"mode": "allowlist", "executables": ["npm"]}` for other executables, then `shell.run` | [navide-git](https://github.com/Navide-dev/navide-git); spec, "Declared executables" |
| Call a web API from the view | `permissions.network: {"hosts": ["api.example.com"]}`, then `fetch` in the view | spec, "Network hosts" |
| Call a web API from the backend (0.2.53) | add `"backend": true` to `permissions.network`, then the bridge port `network` (`fetch`, `websocket_open`) | spec, "Backend network" |
| Drive an AI CLI pane | `permissions.system: ["aiCli"]` | [navide-git](https://github.com/Navide-dev/navide-git) |
| Open real web pages | `permissions.system: ["web"]` (disclosed as high risk) | [navide-browser](https://github.com/Navide-dev/navide-browser) |
| Remember settings or view state | `createPluginViewState(key, fallback)` from `@navide/plugin-sdk` (keeps state across reloads), or `storage.get` / `storage.set`; no permission to declare | spec, "SDK interface" and "Host-managed storage partitions" |
| Logic that outlives the view | `backend` (one native executable, Backend Wire v1) | [navide-plans](https://github.com/Navide-dev/navide-plans) |
| A tool agents can call | `backend.methods` + `backend.agentTools`; with no backend, `contributes.agentTools` (`view` instead of `method`) served by the view with `onAgentToolCall` | [navide-browser](https://github.com/Navide-dev/navide-browser); spec, "Agent tools" |

The capability catalog with every method, its schema and the permission it
needs is `docs/plugin-contracts/capabilities-v1.json`.

## 3. Rules that are easy to break

- **Call `ready()` after the view has mounted.** Use
  `createPluginViewRuntimeClient().ready()` (or `viewReady()`) from
  `@navide/plugin-sdk`; the no-build scaffold calls `window.nav.ready()`.
  Without it, within 10 seconds, the install's check fails and a folder
  load keeps the version that was running.
- **Use only the public packages**: `@navide/plugin-contracts`,
  `@navide/plugin-sdk`, `@navide/plugin-ui`. Never import Navide's renderer
  sources, and never call `window.nav` directly from built code.
- **Declare the smallest permissions.** `permissions.system` accepts only
  `fs`, `ui`, `aiCli`, `web`, `agents`, `agentMessages`, `agentNotify`
  (a notification into one agent pane, off until the user allows it),
  `agentConfirm` (ask the user to confirm a batch of an agent tool's actions
  on Navide's window card, 60 seconds; Navide 0.2.59+), `share`
  (publishing plan documents through the user's Navide Cloud account, asked
  every time; Navide 0.2.53+), `secrets` (the
  plugin's own API keys, encrypted on the device: the only place a key may
  live, never in code, manifest, tests or a commit); `permissions.shell`
  is `allowlist` (git, gh, glab), `full`, or
  `{"mode": "allowlist", "executables": ["npm", ...]}` to name more executables
  (each disclosed; one that runs any program is disclosed as highest risk);
  `permissions.network.hosts` names the hosts a view may connect to (none
  without it). An undeclared call rejects with `CAPABILITY_DENIED`, an
  undeclared host is refused by the view's policy. Storage needs no
  declaration.
- **Navide never calls `activate`.** `definePlugin(...)` exists for types and
  tests only; put real start-up code in the view's own script.
- **A backend is one self-contained executable** at `backend.entry` (no
  `.py`, no interpreter, no extension on POSIX). Method names are lower-case
  dotted (`acme.files.search`); camelCase is refused at activation.
- **Agent tool names** start with the prefix derived from the plugin id's
  last segment with `-` removed (`acme.dev-map` → `devmap_`).
- **View titles and the plugin name** are 1–80 characters, no newlines or
  angle brackets; at most 16 views.

## 4. The loop: write → check → load → try

1. Write or edit the folder. With a build step (TypeScript, Vite, Vue), keep
   the source elsewhere and let the build write a staging folder such as
   `dist/package` with the shape above and its own `artifact-files.json`.
2. Check it: call the `plugins_validate_package` tool with the folder's
   absolute path (or run `npx navide-plugin validate <folder>`). Fix every
   error before going on; it is read-only. Then run
   `npx navide-plugin scan <folder>`: it lists what the code does that the
   manifest does not declare (shown in red to users); keep that list empty.
3. Load it into Navide. Loading code from a folder needs **Developer Mode**,
   which only the user can turn on: call `plugins_developer_mode_open`, tell
   the user what you want to load and why, and stop. Once it is on, call
   `plugins_install_file_fill` with the folder path and a one-line `reason`;
   the user approves it in Navide's main window. You cannot approve it
   yourself.
4. Let the user try it. A loaded folder reloads by itself when its files
   change, so later edits only need step 2 again. Before the running version
   is replaced, the new views must call `ready()` in a hidden check; if they
   do not, the running version stays and the card shows why. With a build
   step, make the build write `.navide-build-complete` into the folder last:
   the folder then reloads only when that file is written again, never in
   the middle of a build.
5. To hand it over as a file, call `plugins_package` (or
   `npx navide-plugin package <folder>`); install a `.vsix` the same way with
   `plugins_install_file_fill`. Signing and publishing to the Marketplace are
   the user's decision; see section 4 of `docs/en-US/build-for-navide.md` and
   https://cloud.navide.dev/developer.

## 5. When something fails

- `plugins_validate_package` lists manifest and package errors by field.
- A refused capability rejects with a `PluginError` whose `code` says why;
  Settings → Navide Plugins → Disclosure overview → the plugin → Activity
  lists every refused call.
- A backend's stderr and restarts are in Navide's main log on lines starting
  with `[plugin-backend]`. `npx navide-plugin dev-backend <folder> --call
  <method>` runs a built backend alone in Navide's sandbox, with every Host
  request refused; add `--workspace <dir>` (and `--allow-writes`) to have its
  Host requests answered under Navide's own rules. Every request is listed in
  `<data>/activity.jsonl`.
- A view's console is reachable through Chrome DevTools Protocol (Settings →
  MCP → External access); ask the user before turning it on, because while it
  is on anything on the machine can run code in Navide.
