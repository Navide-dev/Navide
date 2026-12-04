# Troubleshooting

English | [繁體中文](../zh-TW/troubleshooting.md) | [日本語](../ja-JP/troubleshooting.md) | [Documentation](README.md)

## The app does not start

1. Confirm Bun (the version pinned in `.bun-version`), Python 3.12+, and uv 0.11+.
2. Reinstall locked dependencies:

   ```bash
   bun install --frozen-lockfile
   uv --project backend sync --locked
   ```

3. Start from a terminal with `bun run dev` and inspect the first backend or Electron error.
4. Run `bun run typecheck` to distinguish environment problems from source errors.
5. If `node_modules` was ever installed with pnpm or npm as well, delete it and run `bun install --frozen-lockfile` again; do not mix `bun install` and `pnpm install` in one `node_modules`.
6. If a frontend test run looks wrong, check that you ran `bun run test:run`: bare `bun test` runs Bun's own test runner instead of Vitest.

## Backend health stays unavailable

- Confirm another process is not blocking local loopback communication.
- Check whether operating-system security software (Gatekeeper, SmartScreen or Defender, an endpoint agent) denied the packaged Python backend.
- In development, run `uv --project backend run python -m agent_team_backend` separately to expose startup errors.

## An agent CLI is missing

- Run the CLI's version command in a normal interactive terminal.
- Restart Navide after installation so it receives the updated `PATH`.
- Complete the CLI's own authentication flow before spawning it in Navide.
- Confirm the executable name: Settings → CLI Agents lists every supported CLI, shows the resolved path of each detected one, and offers the vendor's install command for a missing one.

## A CLI reports that its own auto-update failed

A pane may show a vendor message such as `✘ Auto-update failed`. Several panes updating the same CLI at once can collide, because a CLI's installation directory is shared across every pane and profile.

- Open Settings → CLI Agents. A failed update is reported there with the time, the versions involved, and which config home recorded it.
- Use the update action on that row. It runs the CLI's own update command (for example `claude update`, `codex update`, `agy update`, `grok update`) in a terminal; Navide never updates a CLI itself. A CLI without an update subcommand links to its vendor documentation instead.
- Set Auto-update to Manual for that CLI if collisions repeat. Navide then passes the vendor's own opt-out variable to every spawn, and you update from this panel instead.
- A running session keeps the binary it started with; restart the pane after an update.

## A pane remains on “detecting session”

Codex and Antigravity rely on log or database discovery to bind a new CLI session to a Navide pane. (Grok Build panes start with their own session id and never wait here.)

For Codex, open `/hooks` to inspect pending hook reviews. An MCP startup failure or a third-party `SessionEnd` timeout warning needs separate investigation and does not by itself indicate a session ID collision. Codex 0.154 queues `SessionStart` for the first turn; opening the TUI alone does not guarantee that event has run.

Some Codex builds treat the `SessionStart` hook Navide passes on the command line as an unreviewed hook and raise **Hooks need review** on every pane. A version number does not say which do — 0.155 does not here, 0.154 was reported doing so — so Navide observes instead: the first pane that shows the screen records it, every later Codex pane opens without that hook, and the Pipeline Log says so.

- Navide does **not** write your `~/.codex/config.toml`, and does **not** pass `--dangerously-bypass-hook-trust` — that flag would also exempt the hooks in your own `hooks.json` from review.
- Dropping the hook costs only a shortcut for matching a pane to its session. Sessions are still identified from logs and markers, so nothing stops working.
- If the screen is already up, answer it for that pane (`2` = trust all and continue) or close the pane; it will not block again.

- Send a normal message so the CLI persists the pane marker.
- Confirm the CLI can write to its normal session directory.
- Do not immediately rebuild or resume before the first session is detected.
- If detection never completes, preserve the pane output and relevant backend log before filing an issue.

## Claude Code panes

- **"Adding a new directory: …/runtime/skills-views/claude — This session hasn't worked here before"** is Claude Code (2.1.32x and later) asking about the folder Navide delivers skills through. Navide records it as trusted before the pane starts (convenience feature `claude.skills-trust`, see [Convenience features](convenience-features.md)); when that record could not be written, Navide answers "Yes, add it" for that folder only, for that session, and logs it in `ui_diagnostics` as `spawn.startup-prompt-answered`. The same dialog about any other folder is left to you: the pane shows as waiting, its task and messages wait instead of being typed into it, and `cli_open_agent` answers `kickoff: "blocked-by-prompt"` with the prompt for `cli_answer_prompt`, which can only refuse it ("deny" is "No, exit", which closes Claude Code): adding a folder trusts it for the session, so accept it yourself in the pane.


- **"Do you trust the contents of this directory?"** Navide answers it for every Grok pane it starts, when it asks about the pane's own workspace, and shares the answer with your other Grok panes through `~/.grok/trusted_folders.toml` (convenience feature `grok.folder-trust`, see [Convenience features](convenience-features.md)); only the workspace a pane was opened in, or a folder inside it, is shared to `~/.grok`. A prompt still on screen shows the pane as waiting, and messages wait instead of being typed into it. Trusting a folder lasts, so an agent or a chat relay can only refuse it (`cli_answer_prompt` "deny", which is Grok's "No, quit"); accept it yourself in the pane.
- **A notice says the Grok in a pane is not the official version.** The `grok` on your `PATH` is another program with the same name (for example the community `grok-cli`); the details are in the backend log. Install the official CLI with `curl -fsSL https://x.ai/cli/install.sh | bash`.
- **Credits show as unavailable.** Grok Build does not report its credits to other programs; type `/usage` in the Grok pane.
- **A slash command sent while Grok is working runs later.** Grok Build queues it until the current turn ends, so a reply you wait for with `cli_send_and_wait` may belong to the earlier turn.
- **Turns end slowly.** Grok Build imports your `~/.claude` hooks, skills and MCP servers by default, and runs Claude's stop hooks at the end of every turn. If you do not want that, add this to `~/.grok/config.toml`:

  ```toml
  [compat.claude]
  hooks = false
  ```

## Resume does not work

- Verify that the pane previously reached a detected session state.
- Confirm the original CLI still has the session in its own history.
- Check that the workspace path has not changed.
- A CLI upgrade may change resume syntax or session storage; include CLI and Navide versions in a bug report.

## Codex conversations are missing from History

- Codex rollout files in the pane's isolated `~/.codex-panes/<session_home_id>/sessions` directory are separate from Navide's history metadata. A missing History entry does not mean the original conversation file was deleted.
- History search covers loaded entries. Load more entries to continue searching older conversations, even when the current search has no results; content search runs again for the newly loaded entries.
- To resume a known conversation outside Navide, use its original `CODEX_HOME` and exact session ID. Do not choose the latest session when several conversations share that home.
- A removed Codex entry with no **Session** line has no resume id, so History shows no **Resume** button. The common causes were a **Hooks need review** screen swallowing the session marker at startup and a restart that reopened the pane as a fresh conversation without one. The rollout still exists — find it by time and `cwd` under `sessions/` and run `codex resume <id>` with that `CODEX_HOME`.

## Token Stats is empty or duplicated

- Token tracking depends on provider log formats and only sees usage after the CLI writes compatible records.
- Confirm that Navide has associated the CLI session with the current workspace and pane.
- Compare with the provider dashboard for billing; Navide's display is operational telemetry.
- If duplication persists, report the CLI version, session ID if safe, and a redacted example record.

## Local analyzer is unavailable

- For Ollama, verify that the service is running and the configured model exists.
- For a GGUF model, verify the file path, architecture support, and available memory.
- Analyzer failure should degrade optional automation rather than prevent normal manual terminal use.

## macOS permissions block a workflow

Open **System Settings → Privacy & Security** and inspect Automation, Files and Folders, Accessibility, and Full Disk Access. Grant only permissions required for the specific CLI and workspace. Restart the affected application after changing permissions.

## Windows blocks the first launch

The Windows installer is not code-signed, so SmartScreen shows "Windows protected your PC" with the publisher listed as unknown. Choose **More info → Run anyway**. This is expected for every Navide installer until Windows code signing ships; it is not a sign of a tampered download — verify the file came from the GitHub release page if in doubt.

## The Linux AppImage does not start

- Make it executable first: `chmod +x Navide-<version>-x86_64.AppImage`. The AppImage bundles its own FUSE runtime, so no `libfuse` package is needed.
- If you installed the `.deb`, launch `navide` from a terminal to see the startup error; updates for that package come from `apt`, not the in-app updater.

## Copy and paste behave oddly in a terminal pane

- While a CLI has mouse reporting on, a plain drag is forwarded to the program and selects nothing. Hold **Option** (macOS) or **Shift** (Windows/Linux) while dragging to force a text selection.
- **Edit → Copy**, the pane's right-click **Copy**, and **⌘C / Ctrl+C** all copy the terminal selection. A terminal selection is invisible to the operating system, so a third-party accessibility or clipboard utility running in the background — Typeless and similar tools that intercept the Edit menu or the pasteboard — can swallow the copy. If a copy silently does nothing, quit that utility (or exclude Navide in **System Settings → Privacy & Security → Accessibility**) and try again.
- To insert a newline without submitting in a CLI pane, press **Shift+Enter**, **Ctrl+Enter**, or **⌘Enter**. In a plain shell pane only Shift+Enter does this — Ctrl+Enter keeps submitting, because that is what a shell expects. Plain Enter always submits.

## Context7 or documentation injection fails

Documentation injection is best-effort. Check the MCP configuration, package runtime, and network access. A failed fetch should not block a manual task; disable the integration if the workspace must remain offline.

### An MCP server stays "starting" or fails to start

A local (stdio) MCP server started through `npx` or `uvx` downloads its package the first time it runs, before it can answer Navide's handshake (`initialize`). Navide keeps waiting while the server's process is running, so a slow first download is not treated as a failure:

- **Settings → MCP** shows the server as **starting**. After 15 seconds (`SLOW_START_NOTE_AFTER` in `backend/agent_team_backend/mcp_manager.py`) it adds a note saying how long it has waited and that a first `npx`/`uvx` run may be downloading the package. The page refreshes itself until the server connects or fails.
- If the process exits before answering, the start fails at once and the reason gives its exit code.
- If the process keeps running but never answers, Navide gives up after **300 seconds** (`STDIO_INIT_HARD_CAP`, same file). The cap is a safety net, not a limit on a slow server. Remote (`http`/`sse`) servers keep a 15-second handshake.
- Servers start in parallel, so one slow server does not hold up the others.

A failed server shows **Failed to start:** with the reason. It is tried again the next time the MCP configuration is reloaded, for example when you save a change in Settings → MCP.

What a stdio server prints on stderr (npm's download messages, a crash) goes to `logs/mcp-<name>.log` in Navide's data folder. The file stays on this computer, readable by your user account only (0600). Only the latest start is kept: each start empties it, and within one run it grows as long as the server keeps printing, with no size cap. A name with characters other than letters, digits, `_`, `.` and `-`, or with capitals, becomes a safe file name plus a short hash of the name, so two servers never share a file. Removing a server from Settings → MCP deletes its file; switching it off keeps it. Settings → MCP shows its last lines as **Last lines the server printed**. That text is the server's own output and may contain whatever the server chose to print. Navide itself writes nothing of the server's configuration there, and no `env` or `headers` values. A start error an agent reads through the `mcp_list` tool has any URL in it masked, like the configured URL.

## Git authentication prompts do not complete

- Verify the remote with `git remote -v`.
- Test the same fetch or push in a normal terminal.
- Prefer your existing SSH agent or credential-manager setup.
- Never paste access tokens into issue reports or terminal screenshots.

## Plans falls back to the legacy view

If the Plans window cannot start its package backend, or the backend keeps exiting, Navide shows the previous Plans view for that workspace instead. It is marked **Legacy recovery** and a line gives the reason, for example `forced`, `storage-migration-failure`, or the backend's own start-up error. Your plans are ordinary files in the workspace's `.agent-team/plans/` folder; the fallback does not convert or delete them. Above it a **Plans could not start** panel shows the reason and three actions: **Retry Plans v2** tries the new view again, at most twice per session; **Repair Storage Record** appears only for `storage-migration-failure`; **Reinstall from Navide Marketplace** opens the Plans page in Navide Marketplace, where you install it again. The legacy view is removed in 0.2.54; the panel stays.

- **Force the legacy view** to check whether the new Plans backend causes a problem. Quit Navide, start it with `NAVIDE_PLANS_RECOVERY=legacy` in its environment (on macOS, `open --env NAVIDE_PLANS_RECOVERY=legacy -a Navide`), and reproduce the issue. Only the Plans view changes. While it is forced, **Retry** refuses and says why. To try the new view again, quit Navide and start it without the variable.
- **Do not edit Plans state.** Plans filter, sort, and collapse preferences live in the app's user-data folder under `plugin-storage-v2/`. `plans-lifecycle.json` there records which package version the legacy view falls back to. Leave these files alone; the legacy view only reads the earlier preferences and never overwrites the current ones.
- **For a bug report**, capture the Plans plugin version (Settings → Navide Plugins), the **Legacy recovery** reason line, the Plans lines in `main.log`, and `plans-lifecycle.json` before and after a restart. Do not include credentials, tokens, or other stored data.
- **Acceptance check.** With the legacy view forced, it opens the same workspace and lists and opens its plans. After you remove the variable and restart, the Plans tab shows the normal view with no **Legacy recovery** label. If `_template.html` is missing from the plans folder, creating a plan fails with an explicit `BACKEND_UNAVAILABLE` error until Navide restores its plan files; it never writes a simplified plan document.

## Filing a useful bug

Include:

- Navide commit or version
- Operating system version and architecture
- Agent CLI name and version
- Reproduction steps
- Expected and actual behavior
- Redacted logs or screenshots

Use the repository's [bug report template](https://github.com/Navide-dev/Navide/issues/new?template=bug_report.yml). Report vulnerabilities privately according to the [Security Policy](../../SECURITY.md).
