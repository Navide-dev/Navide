# Public `web` Bridge port and the sandbox exemption — VM verification (0.2.53, G8)

The VM round for G8: the backend Bridge port `web` is public (any package
backend that declares `permissions.system: ["web"]`), the sandbox exemption is
decided by source (a `navide.*` package from the Official Registry or the App
bundle), and a third-party `backend.sandbox: "none"` is disclosed and refused.
Unit tests cover the launch specs, the bridge routing, the disclosure twins
and the card; a real host proves the end-to-end path and that the official
Browser is unchanged.

Run it on macOS, Linux and Windows, one VM at a time, as the release loop
schedules. On Windows it runs after the C1 AppContainer round
(`windows-sandbox-vm-verification.md`) and extends its section 2 (a backend in
the sandbox) and section 7 (unchanged surfaces). Anything marked **must** that
does not hold stops the round and is reported.

## 0. Build under test

1. An installer built from `feat/browser-port-0253` (or the integration branch
   once merged). On Windows, built with C1 (`NAVIDE_SANDBOX_REQUIRED=1`).
   Record the commit.
2. A clean user profile (or the VM's clean-base snapshot).
3. The acceptance plugin `probe-browser-port` from the 0.2.53 VM
   plugin-acceptance kit (pane "開發-VM外掛驗收套件-0253"), installed from a
   local package. It declares a native backend, `permissions.system:
   ["ui", "web"]`, `backend.sandbox: "none"`, and methods that call the `web`
   port (`list`, `create`, `cdp` with `Runtime.evaluate`, `setState`, `close`).

## 1. Install-time disclosure

1. Open the install card of `probe-browser-port`. **Must**: a highlighted
   block (`role="alert"`) titled "This Navide plugin asks to run without the
   sandbox" saying Navide runs it in the sandbox, and a highlighted line that
   its native backend can operate web pages with the user's sign-ins.
2. Switch the UI language to 繁體中文 and reopen. **Must**: 「此 Navide 外掛要求免沙盒」
   and the sign-in sentence in Chinese.
3. Install it. **Must**: the install is not refused; the dialog before the
   backend starts opens with "Warning: this Navide plugin asks to run without
   the sandbox." and lists the high-risk web line. Allow it.

## 2. The backend runs sandboxed and reaches `web`

1. Call the probe's `create` method (from its view or its agent tool) with a
   page such as `https://example.com`. **Must**: a view is created and `list`
   returns it.
2. Call `cdp` with `Runtime.evaluate` `document.title`. **Must**: the title
   comes back.
3. `close` the view. **Must**: `{ok: true}` and `list` is empty.
4. **Must**: the backend is in the platform sandbox. macOS: `ps -o command=
   -p <pid>` shows it under `sandbox-exec`. Linux: it runs under `bwrap`.
   Windows: C1 section 2's AppContainer check holds for this process.
5. **Must**: `main.log` has `[plugin-backend] <id> <version> asks for
   backend.sandbox "none"; third-party backends always run in the sandbox`
   for this start.
6. Revoke `web` (uninstall and reinstall a build of the probe without `web`).
   **Must**: every `web` call answers `CAPABILITY_DENIED`, and the rest of the
   probe still works.

## 3. Official Browser unchanged

1. Open the built-in Navide Browser, create a Space, navigate, take control
   and hand it back; run one Browser agent tool from a pane. **Must**: all
   behave as on 0.2.52.
2. **Must**: the Browser backend runs outside the sandbox and without the
   native-backend consent dialog, as before (on Windows it runs, with no
   `sandbox-unavailable`).
3. **Must**: the Browser's install card shows no sandbox warning.
4. Disable and re-enable Browser in Settings → Navide Plugins. **Must**: its
   backend and agent tools stop and come back.

## 4. Unchanged surfaces

1. Plans, Git and Mini-IDE open and work as before.
2. An existing third-party backend plugin without `web` (for example
   `probe-sandbox`) starts and runs as before.

## Report

Per platform: the commit, each item pass or fail, the Browser and probe PIDs
with their sandbox evidence, the `main.log` line, and screenshots of the card
warning (ego, profile "Default"). A failure stops the round and goes to Navide指揮.
