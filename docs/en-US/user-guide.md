# User Guide

English | [繁體中文](../zh-TW/user-guide.md) | [日本語](../ja-JP/user-guide.md) | [Documentation](README.md)

## Product model

Navide is designed for one engineer directing multiple AI agents. The primary interaction is not always editing a file; it is setting an outcome, coordinating sessions, observing progress, handling meaningful exceptions, and accepting verified results.

Daily work moves through three loops:

1. **Genesis** uses a pipeline to turn an idea into a first working prototype.
2. **Evolution** repeatedly develops, tests, fixes, and refines an existing project through one or more agent sessions.
3. **Intervention** lets the engineer inspect or directly change the result through Diff, editor, terminal, diagnostics, Git, and review tools.

The current Pipeline implements the Genesis loop. Manual panes and maintenance mode provide the early Evolution workflow. The editor and review surfaces provide Intervention.

## Runtime mental model

Navide has three levels of work:

1. A **workspace** is the project folder and the boundary for project state, run history, and Git operations.
2. A **pane** is a live terminal session running an agent CLI or a plain shell.
3. A **pipeline** is an ordered set of configurable stages. Each stage contains one or more parallel slots, and each slot chooses an agent and role.

## Workspaces

The welcome screen lists recent workspaces, supports pinning, and marks missing folders. Opening a workspace restores its UI state and eligible sessions. Before switching or closing a workspace, finish or abort active work that must not be interrupted.

Navide stores private, per-user project intelligence under `.agent-team/` inside the workspace. This directory is excluded from Git and must not be treated as shared team state. It can contain task context, session metadata, run history, handoffs, and token information that belong to the individual engineer's local workflow.

Source code and explicitly shared documentation remain the repository's team-visible truth. If information from `.agent-team/` must be shared, turn it into an intentional artifact such as a specification, architecture decision, test report, issue, commit, or pull request.

## Manual agent panes

Use manual spawn for exploration, maintenance, or an Evolution task that does not need a full Genesis pipeline.

- Choose an agent and role.
- Review the launch command before spawning.
- Use a plain Terminal pane when no agent is needed.
- Minimize a pane to keep its PTY alive without occupying the main layout.
- Rebuild or resume only after Navide has detected a reusable session ID.

In Auto, Spotlight, and Fullscreen layouts, the triangle button to the right of refresh (toolbar order: **+ → refresh → ▾/▸**) folds or unfolds the current tab's descendant-card families. It uses the same behavior as the triangle beside a parent's outlined descendant count. If any eligible family is open, it collapses all; when all are closed, it expands all, including nested families previously closed individually. Eligible parents have descendants and are not minimized.

Folding hides descendant cards while keeping their top-level parent cards, descendant counts, and the main terminal visible. Each tab's family state is independent and stays only in the current window's memory. The bulk button is disabled in Grid or when the tab has no eligible parent families.

A parent's descendant count includes every pane it spawned, and each of them can be reached by unfolding the family, even when a descendant is minimized or lives on another tab or in another project. Such a row carries a location hint (**Minimized to sidebar**, **Tab: name**, **Project: name**; long names are cut short with the full text on hover). Unfolding only changes the list. Clicking a descendant's row switches to its project and tab, restores it if minimized, and focuses it, the same way the left agent list does. Cmd/Ctrl-click and Shift-click on such a row only add it to the selection, in the list's order, without switching tabs or restoring anything. The bulk button still acts only on the current tab's parents that are not minimized. When spawned panes are busy, the parent card in Auto and Fullscreen shows a readable summary on its second line (Spotlight thumbnails show only the location hint), such as **1 child pane · Running**, naming the most urgent status among its descendants and how many are in it.

A new empty Codex pane waits for your input without sending an artificial session-discovery message. Its session ID may become available only after the first real user or configured task turn; until then, Rebuild remains unavailable. The same applies to a fresh rebuild or restore. If Codex asks to review the Navide session hook, review it in Codex; YOLO mode does not approve hooks. Existing shared session homes may need that trusted hook to associate the new conversation with its pane.

Select multiple pane headers with Cmd/Ctrl-click or Shift-click, then right-click a selected pane to open the batch menu. Its groups contain Interrupt/Rebuild, Minimize/Restore/Reclaim, notification controls, and Remove. **Restore selected** also opens selected panes that have not yet been opened or were reclaimed. Pane and project overflow menus stay within the window; long menus scroll so their final actions remain reachable.

**Reclaim selected (N)** shows how many selected panes are eligible, releases their CLI processes, and keeps click-to-resume placeholders. It skips protected panes, including running panes, the focused pane, panes awaiting an answer or holding unsent text, and panes without a resumable session. The action stays visible but is disabled when none of the selected panes can be reclaimed. **Mute selected notifications** mutes the entire selection, including a mix of muted and unmuted panes; when every selected pane is muted, **Unmute selected notifications** restores notifications for all of them. These batch actions affect only the selected panes.

Supported built-in agent keys cover these coding CLIs: Aider, Antigravity CLI, Claude Code, Codex, Copilot CLI, Cursor CLI, Devin CLI, Droid, Goose, Grok CLI, Hermes Agent, Kilo Code, Kimi Code, Kiro CLI, MiniMax Code, Muse Code, OpenCode, OpenClaw, Pi, Qwen Code. The exact CLI behavior and provider billing remain controlled by each external tool.

For Kimi Code panes, Navide gives the CLI a 100 ms escape-sequence reassembly window so arrow-key navigation remains reliable through the embedded terminal. An existing `PI_TUI_ESC_TIMEOUT` environment value still takes precedence.

For Claude Code panes, Navide sets `MCP_TIMEOUT=120000` so the Navide tools still connect when many panes start at once and the backend answers slowly. An existing `MCP_TIMEOUT` value still takes precedence.

### Remote container panes (experimental)

Off by default. Turn it on in **Settings → General → Experimental features → Remote container panes**; the **+** menu then shows **Remote container…**.

A remote container pane runs Claude Code or Codex inside a Docker container on another machine: Navide runs `ssh` to the host and `docker exec` into the container, with the same typing, colors and resizing as a local pane.

- **Host** is a name your own ssh configuration already knows. Navide uses your ssh setup as it is; it does not read or change `~/.ssh`, add keys to your agent, or store any key or password. It remembers only the host name and the container name.
- **List containers** shows the host's containers. A stopped container, or one whose network mode Navide cannot reach, cannot be chosen.
- **Test connection** checks each hop: the host, the container, the CLI inside it, and the Navide tools tunnel.
- **Navide tools** (pane messages, plans) reach the container through an `ssh -R` reverse tunnel to this computer. With host networking the container dials `127.0.0.1`; with a bridge network it dials the bridge gateway, which needs `GatewayPorts clientspecified` in the host's `sshd_config` (test again a minute after changing it: the connection test reuses one ssh connection for up to 60 seconds). Other containers on that bridge can reach the tunnel port too; they still need the pane's token. The pane's tool token is passed on the pane's first input line with echo off, never on a command line.
- **Sign in inside the container.** A remote pane has no account switching and no automatic quota failover: both work by copying this computer's sign-in files into the CLI, which would send your credentials to another machine. On first open a card walks you through `/login` (Claude Code) or the device code (Codex CLI). The sign-in lives in the container and is lost when the container is rebuilt.
- **SSH agent forwarding stays off**, and environment variables other than what `ssh` itself needs are removed from the connection, so no `SendEnv` rule can carry a local API key.
- **Disconnects:** when the connection drops or the pane closes, the CLI in the container stops (Navide records its process in a file under the container's `/tmp`, so the container needs `sh` and a writable `/tmp`), and the pane shows **Reconnect**, which opens a new session in the same container. Long-running work that must survive a disconnect needs `tmux` or similar inside the container.
- Only Claude Code and Codex are supported in remote panes. Listing and testing share one ssh connection for up to 60 seconds; each pane has a connection of its own, so closing a pane releases its tunnel at once. Windows hosts of Navide never share connections (Windows OpenSSH has no ControlMaster).

### SSH Remote panes (experimental)

A terminal or CLI pane that runs on another machine over `ssh`: a login shell, or Claude Code, Codex or another supported CLI started in a folder you choose there.

With **Settings → General → Experimental features → Remote container panes** on, the **+** menu shows **SSH Remote…** below **Terminal**.

- **Host** is a host name, an IP address or a name from your ssh configuration. **User** is optional; empty, ssh uses your configuration. **Port** is 22 unless you change it.
- **Private key path** is optional. Navide saves only the path and passes it to `ssh -i`; it never reads, copies or uploads the key.
- **Recent connections** keeps the last eight targets (host, user, port, key path) on this computer only. They are not part of Navide Cloud sync or an exported settings bundle.
- **SSH agent forwarding stays off** (`ForwardAgent=no`, never `-A`), and environment variables other than what `ssh` itself needs are removed, so no `SendEnv` rule can carry a local API key.
- **Remote folder** is where the pane starts on the host; `~` (your home there) unless you change it. **Open** chooses a terminal or a CLI.
- **A CLI on the host uses its own sign-in there.** Sign in on the remote host yourself; Navide sends no local account, key or credential. SSH panes do not take part in account switching or automatic quota failover, and the pane header says so.
- **Claude Code and Codex get Navide's tools** (messages to other panes, plans). For that, Navide sends the pane its own tool token through the SSH connection, typed in with echo off and never put on a command line; it is made for that pane only and stops working when the pane closes. Other CLIs run without Navide's tools, and the pane header says so.
- **Connect** checks the host once with a non-interactive `ssh` call. When it answers, Navide opens a terminal pane running your login shell there. When it does not, the dialog says why in plain words: the host can't be reached, the key was refused, or the host can't be verified. After a key or host-key refusal, **Open anyway** opens the pane so `ssh` itself can ask for the key's passphrase or the host's fingerprint.
- **Dropped connections reconnect on their own.** When `ssh` loses the link, the pane checks the host again after 2, 5, 15, 30 and 60 seconds and shows the reason each try failed; a refused key or host key stops the retries. **Reconnect** tries at once. Typing `exit` ends the pane without reconnecting.
- **SSH panes are restored after Navide restarts**, connecting again to the same host and folder. After a reconnect or restart, a Claude Code or Codex pane tries to resume its own conversation, never another one in the same folder; when that conversation can't be found, it starts a new one and the pane says so. Other CLIs start a new conversation.
- **Run in tmux on the host** (off by default) keeps the work running while the connection is down. Ticked, and when the host has tmux, the pane runs in a tmux session of its own there, and a reconnect or restart returns to that same screen; closing the pane ends the session. Navide uses a tmux server of its own (`tmux -L navide`), so your own tmux sessions and settings are untouched. The cost: after such a reattach, Navide's tools in a CLI stop working until you restart the CLI, because its tool token ends with the connection. On a host without tmux the box changes nothing.

### CLI risk observations

An active agent pane can show one yellow or red risk pill. Open its popover to inspect the backend's evidence and observation times; multiple findings share that popover. Disk findings apply to the vendor's active panes, while network findings belong to the observed pane's process tree, including its CLI, MCP servers and tools. Reclaimed placeholders show no risk pill.

- **Yellow network:** a sampled numeric IP and port fall outside a complete, current expected-address snapshot. The count is from the last sample, and “observed since” describes sampled observations, not connection duration. Legitimate tools, proxies and different DNS answers can produce a mismatch.
- **Yellow disk:** after a successful baseline, a file first observed following prior absence qualifies within 24 hours if it exceeds 100 MiB and bounded content inspection does not recognize its format. Files already in the baseline are excluded; timestamps and familiar extensions alone do not establish that a file is new or recognized.
- **Red disk:** a previously flagged path was successfully observed present, then absent, then present again with opaque content in the same 100 MiB size class. This does not identify who removed or recreated it, or establish that its contents are the same.

**Ignore** persists for the displayed vendor/IP across all ports, or vendor/canonical file path, including later severity changes. **Allow this IP** adds only the displayed exact IP for that vendor across all ports; it does not allow an inferred hostname or certify the destination. Both decisions apply across that vendor's panes and survive restart. Disk **Reveal in folder** opens the existing native folder action so you can inspect the file.

Observations use existing resource requests: normally every 30 seconds, or every 2 seconds while the resource panel is open. Disk attempts, including failed attempts, are throttled to once per five minutes per active vendor. Work finishes in the backend and appears in a later response; opening Storage is unnecessary. Descendant discovery and polling can delay network evidence, and short-lived connections or file replacement between samples can be missed.

Default network declarations currently cover Claude Code and Codex; other vendors have no expected-address comparison. Captured proxy or provider-endpoint overrides disable that comparison. Network observation covers established TCP on macOS and Linux; Windows network observation and UDP/QUIC are unsupported. Disk roots are declared per vendor, with Aider unsupported; symlinks beneath a resolved data root are skipped. Roots use the captured pane home and declared environment overrides; later changes inside CLI settings, command arguments or shell startup scripts can fall outside that snapshot. Failed or incomplete collection, unavailable declarations and expired DNS must not be read as a clean result. Historical findings can remain visible as stale evidence. **No pill is not an assurance of safety.**

These observations help you inspect local activity; they do not prove exfiltration or unlawful intent. Navide does not automatically block a connection, pause a CLI or delete a file. See [Privacy and Data Flows](privacy.md#cli-risk-observation-data) for local reads, retained metadata and DNS requests.

## Pipelines

The included pipeline covers requirements, planning, design, implementation, security review, and testing. Stages, slots, roles, kickoff prompts, questions, and completion sentinels are edited in the **Pipeline Manager** (Window ▸ Pipeline Manager, or the **Manage Pipelines** button in the sidebar's Pipeline tab). Its **Swimlane** and **Canvas** views edit the same pipeline as a graph of steps; **Executions** shows the runs and their controls. Pipelines are kept on this computer with Navide's settings, not in the workspace; **Export Settings Bundle** in Settings copies them to another computer.

### Starting a run

A run starts from the sidebar (type the task and choose **▶ Run Pipeline**) or from the editor's toolbar (fill **Task for this run** and choose **▶ Run Pipeline**), a command, a scheduled job, or a CLI through the MCP tool `pipeline_start`. Starting from the editor runs the pipeline you are editing without making it the default one. When the button is off, its tooltip says why: no task, no open workspace, a pipeline with no steps, or no connection to the backend. Only one run goes at a time in a workspace: starting another while one is running is refused with "A pipeline is already running in this workspace. Abort it first."

- **Abort** pauses the run: Navide stops driving it but leaves its panes open, so you can resume it later. Abort from the sidebar or the editor asks first ("Abort this run?").
- The **Recover** menu in **Executions**, and in a step's Inspector, lists the ways to carry on, each with what it does: **Resume** continues the stopped run at its first unfinished stage, with its panes and context; **Start Over** closes the run's panes and runs the same task again from the first stage; **Reset** clears the run and closes every pane in this window, including panes you opened yourself. The step's Inspector adds **Retry This Step** and **Rerun from Here**. Recovery always acts on the latest run of the pipeline: while you look at an earlier run, the menu is off and **Show Latest Run** goes back to it. The sidebar banner also offers **Resume**.
- **Reset** asks first, names the panes that will close and marks the ones the run did not open.

When a run or an edit is refused, the message says why in the UI language (for example "This pipeline is running, so it cannot be changed right now. Abort or finish the run first."), and **Details** shows the backend's own text. A step that fails shows its reason in the step's **Output** tab and at the top of **Executions**.

### Steps, links and branches

- **Approval gate.** Add one from the palette to pause the run between two steps; its **What to check** text tells the reviewer what to look at. While the run waits, the editor shows a banner with **Review**, and the gate offers **Approve and Continue** or **Send Back**, with an optional note for the agents. The sidebar's Next does not move past a gate.
- **Reject loop.** In the Canvas view, drag from a step's bottom handle to a step upstream. **Send Back** then re-runs the work from that step, with your note in front of its kickoff. A loop runs at most the number shown on its **↺ max** pill (2 by default, up to 10). When a gate has no loop, or its loop is used up, **Send Back** asks first ("End the run?"), because it ends the run as failed; the panes stay open.
- **Branch and error links.** In a step's Inspector, **Leads to** lists its links: choose the **Link type** and the step it goes to, then **Add Link**. On the Canvas you can also draw a link from one step to another and select it. A link's type is **Always** (the default), **Branch (if…)** or **On error**. A branch link runs only when the step reports the **Branch value** set on it; the step's agent reports it with the signal line its kickoff describes (`---BRANCH:…: <value>---`), the match ignores case, and a branch link whose value is `default` runs when no other branch of that step matched. An error link runs only when its step failed after its retries (the agent reported `---NODE-FAILED---`, or its task never reached it); the run then carries on down that link instead of stopping. Draw two links out of one step to branch, and two into one step to join.
- **Retry on failure.** In a step's Inspector, **Retry on failure** runs a failed try again on the same step, up to the tries you set, waiting the time you set before each retry. If the step fails the same way 3 times in a row, the run pauses and tells you instead. The most tries, the longest wait, the most send-backs per loop and the deepest sub-pipeline nesting are in **Settings → General → Pipelines** (20 tries, 30 minutes, 100 send-backs and 5 levels by default; each can be set to no limit). A try fails when its task never reached the agent or the agent reported a failure. Once a run has stopped, **Retry This Step** runs a failed step again: the run resumes at it, or restarts from it when later steps already ran.
- **Sub-pipeline.** Add one from **Flow control** in the palette and choose **Pipeline to run**: the run pauses there, runs that pipeline in the same workspace, and carries on with its result; its panes stay open meanwhile. **Task for that run** is optional; empty, it is this run's task. Sub-pipelines nest at most as deep as **Settings → General → Pipelines** allows (5 by default), and one that would end up calling itself is refused.
- **Command.** Add one from **Flow control** to run a command line on this machine with no agent and no pane — a script, a check, an `ssh` to another host. It runs through your shell in **Working directory** (empty: the workspace; otherwise an absolute path or `~/…`), and is stopped with everything it started after **Timeout**, counted from when it starts, not from when it began waiting for its turn. When the line itself ends, anything it left running in the background is stopped too (on Windows only a timeout or an abort does that, and even then only the processes still in the command's tree: one it started that detached from it, or whose parent already exited, can be left running). Exit code 0 passes; anything else fails the step, which then retries or takes its error link like any step. JSON it prints between a line `---OUTPUT-START---` and a line `---OUTPUT-END---` is its output; without one, the end of what it printed is. A block that is not valid JSON (`NaN` and `Infinity` are not) counts as none. To take a branch link, print an object whose `branch` is the link's **Branch value**, such as `{"branch": "pass"}`. Command steps of one layer run at the same time, at most **Most command steps at once** in **Settings → General → Pipelines** (8 by default); that count is shared by every workspace and window of the app, not set per run. The line is run as written: `{{...}}` placeholders in it are not filled in, so an earlier step's output cannot change what runs. It must be one line, with no control characters or invisible marks (such as right-to-left overrides or zero-width spaces), so the line you approve is all of it; the Inspector shows it wrapped, with its length. The last 3 lines a command prints to standard error go into the run log and the step's error message, so do not print passwords, tokens or other secrets there. A command step runs only after you press **Approve this command** in its Inspector, which shows the exact line and the folder it runs in; its card is marked until then, and changing either asks again. The approval covers that exact line in that actual folder, the one the path leads to once every link in it is followed: the same pipeline in another workspace, or a link that now leads elsewhere, asks again. On Windows a command step cannot run in a network folder (`\\server\share`, or a drive mapped to one). The approval also locks each file the line names directly, such as `qc.py` in `python3 qc.py; echo done` or `sub/y.py` in `cd sub && python3 y.py` (a regular file under 4 MB; not a compiled program a command starts with, such as `python3`): the Inspector lists them as **Also locked**, and if one changes the step is refused, its card says which file changed, and you approve again. When the line itself shows that this is not all it runs, the Inspector says so and why before you approve: the line names no file of yours, a variable, command substitution or wildcard decides what runs, an interpreter or a shell is given code or a module (`-c`, `-e`, `-m`) or fed by a pipe (`… | sh`), a file is 4 MB or larger, the line cannot be split, or a `cd` or a prefix such as `env -C` leads to a folder that cannot be told. You can still approve it, but what is not locked can change without asking you again. It says nothing of what a program on the line goes on to run by itself: `python3 x.py && npm run build` locks `x.py` and does not mention the build script in `package.json`. Nor does it recognize every way a tool takes code (`npm exec -c`, `make --eval`, `git -c core.pager=…`, a line for `ssh`), so read the line itself. Do not name a file the command itself rewrites as an argument: after `python3 qc.py --out report.json` has written `report.json`, the next run is refused and asks for a new approval. Let the script choose the path, or redirect to it: the target of a redirect (`> report.txt`, `>> log`, `2> err`) is not locked. Files those scripts import or source, what a folder holds and a program found through `PATH` are never locked, and a file swapped between this check and the start of the line is not caught. **Review unapproved commands** in the Inspector first lists every command step of the pipeline not yet approved, each with its whole line, its folder, the files it locks or why it locks none, and whether a script changed since you approved it; nothing is approved until you press **Approve these** under the list. Only what the list shows is approved: a line, folder or script that changes while the list is open is marked and left unapproved. Lines with a warning come first, each warning on its own card; the count above the list and on the button is of what will be approved. An agent can add command steps but cannot approve them, and a line is run only for a run whose pipeline has a command step with that exact line and working directory. Every run also passes your terminal command protection, like a line typed into a terminal. Steps and gates go in the order drawn, so a gate after a check waits until the check is done. A pipeline of command steps alone, with no agent step, runs too: it starts no pane and completes once its last command step is done. Stopped halfway, it resumes at the first command step that did not finish. **Abort** and **Reset** stop every command step still running, with everything it started, and any still waiting for its turn never starts; an aborted step shows as aborted. A command step keeps running when the window loses its connection to the backend or is closed, for as long as it takes or until its **Timeout**; only **Abort**, **Reset**, a new run in the same workspace or quitting Navide stops it earlier. Once connected again the window takes its result back instead of running it again (if the backend itself restarted meanwhile, the step fails; on macOS and Linux the restarted backend first stops the commands the old one left running, on Windows they can keep running).
- **Freeze Output (pin).** In the Inspector, a frozen step is skipped on later runs and its last output is reused.
- **Rerun from Here (restart from).** In the Inspector of a step, once the pipeline has a run that is not running, this starts a new run at that step and keeps the output of the steps before it — cheaper than **Start Over**, which re-runs everything.

Resetting the steps of a pipeline you created (⋯ ▸ **Reset to Defaults** in the Pipeline Manager) asks first. When the pipeline has gates, loops or branches drawn on it, the confirmation says those are deleted too and cannot be brought back.

### Importing and scheduling

- **Import from n8n** in the Pipeline Manager (on the pipeline list, or in a pipeline's ⋯ menu) turns an n8n workflow into a new pipeline, with a preview of every step before anything is written. See [Import from n8n](import-from-n8n.md).
- **Schedule a run.** In **Turn Stats ▸ Schedule**, choose **+ New**, set **Action** to **Start a pipeline**, and pick the workspace, the pipeline and the task. A pipeline that does not exist is refused when the job is saved. Each run opens that pipeline's CLI panes and spends their quota; it never opens a window, so a run whose workspace no window has open fails and says so. A failed job shows its reason and a **Repair** button, which does not run again while the workspace is still not open.

### Built-in pipelines

The built-in pipelines are shown under their name in the UI language until you rename one. A third built-in, **Proposal Landing Pipeline** (id `evolve-landing`), is the path an approved self-evolution proposal takes once you or a commander pane dispatches it: an implementation step, a read-only review step, a CI check step that reports the workflow run's jobs and neither reruns nor merges, and an approval gate only you pass. It is a template: nothing starts it, it is never made the active pipeline, and it has no merge, publish, plugin-load, skill-delivery or schedule step. Navide adds it once to an existing pipeline list; if you delete it, it is not added back. **Reset** restores its stages and its gate.

A stage can run multiple slots in parallel. Navide advances based on configured completion signals and agent state. Always review generated changes and test results; automated completion indicates workflow progress, not correctness.

## Manager and worker coordination

One slot can act as the global manager. The manager receives cross-stage context, delegates work to workers, handles worker questions, and signals stage completion through Navide's routing protocol.

Use a manager when a task benefits from decomposition or parallel ownership. For small tasks, a single-agent stage is usually cheaper and easier to inspect.

## Automation modes

- **YOLO** passes CLI-specific flags that bypass approval or trust prompts where supported. Some CLIs may already execute tools without a confirmation gate.
- **Full Auto** lets the analyzer answer agent questions from available task context.
- **Strict** asks for confirmation at selected timeout or progression boundaries.
- **Continuous** keeps the pipeline moving according to its configured automation behavior.
- **Local Analyzer** enables local intent classification and related automation.

Start conservatively. YOLO and Full Auto can cause agents to modify files or execute commands without another user confirmation.

## Management by exception

Navide's long-term operating philosophy is to let agents continue through reversible, observable work and return attention to the engineer only when human judgment adds value. Current automation modes are early controls, not a complete policy engine.

Intervene when:

- Requirements have materially different valid interpretations
- Architecture or product choices have lasting consequences
- Sessions conflict over ownership, files, or technical direction
- Tests and stated acceptance criteria disagree
- Credentials, payments, deployment, publication, destructive operations, or external systems are involved
- The result requires subjective product or quality judgment

Routine exploration, reversible edits, local tests, diagnostics, and repairs should eventually proceed without approval noise while remaining visible and interruptible.

## History and token tracking

History is an append-only timeline for pipeline, stage, pane, question, analyzer, handoff, and warning events. Run history is stored under `.agent-team/runs/` and can be filtered or exported.

Token Stats parses compatible local CLI logs and attributes usage to workspaces, panes, stages, and runs. It is an observability feature, not a provider invoice. Provider-side usage and billing remain authoritative.

### Token Monitor

Open **Window → Token Monitor** for a separate window showing local Claude turn history over 14, 30, or 90 days. Reopening the command focuses the existing monitor. The existing **Turn Stats** modal remains available for inspecting one pane. Model filters, per-turn trends, and per-turn averages and medians summarize the selected local records.

Transcript records have **unknown account attribution**: a shared local Claude history cannot establish which signed-in account produced a turn. Other devices, web conversations, and subagent logs are outside this view. Missing history is not zero usage; partial scan coverage and errors are shown. Large histories are bounded, and refresh can reuse a scan for 60 seconds.

Quota history records successful observations for the active Claude account slot through the existing usage polling service. It starts accumulating when those observations are available; it cannot reconstruct earlier quota windows. Disabled polling and an empty history are displayed explicitly. Opening the monitor does not make extra provider requests. Observed tokens and quota percentages do not establish an official token allowance, throttling, effort level, or separate thinking-token usage.

### Account quota in Turn Stats

Open **Window → Turn Stats**, or use the TOKENS panel entry. **Pane usage**
shows one session; **Account quota** shows activity attributed locally to an
account across panes and models. Saved and historical accounts remain available
without an open pane, including removed profiles and a separate Unknown bucket.
Opening history and **Refresh history** read local records only. A provider
retry follows the existing polling policy; disabled polling stays disabled.

The current provider value belongs to the selected account and window. Its
cached, stale, failed, or disabled state and observation time are separate from
the history-read time. **All accounts** shows aggregate local activity and no
single-account current percentage. Model-window quota percentages and all-model
local tokens describe different populations.

Cycles default to the last 30 days, with 90-day and custom UTC-date ranges.
Membership uses reset time in the half-open range, including ongoing cycles
when the range reaches the present. Tables and charts show at most 50 records
per page; summaries and eligible/excluded average counts cover the entire range.
Select a cycle with its button or chart to inspect source evidence, full local
and UTC timestamps, breakdown, changed readings, and last reconciliation.
The local-token-per-percentage-point ratio is total divided by a nonzero
observed peak, not a provider allowance or price estimate.

Only ended cycles with trusted limit evidence and usable local detail enter
the completed-cycle average. A CLI limit can coexist with an earlier provider
peak below 100%; legacy timestamps remain inspectable and unverified. Missing
or partial detail appears as a gap, while an observed zero remains zero. Local
totals use five-minute slices without boundary prorating. Late data can
reconcile retained ended cycles; saved finalized totals survive slice expiry.

Month and Year retain **UTC calendar** buckets. A date range selects whole
intersecting buckets, whose expanded boundaries are displayed. Tokens use event
time; cycle counts use their start time, or reset when the start is unknown.
Window filters affect cycle statistics only, and overlapping quota windows are
never added together as account consumption. Account shares refer to the same
period's observed local activity and stay unavailable when coverage is incomplete.

**Export selected range** exports all selected records in one consistent
response, up to 10,000 rows; narrow the range if it exceeds that limit. CSV
includes identity, evidence, coverage, eligibility, UTC timestamps and time-zone
metadata. Partial/unavailable numeric token cells are empty; a known zero is `0`.

## Git and review

Navide includes a factory installation of the official Git package. Its active package version supplies both the embedded left view and the dedicated Git window. Bundled Git cannot be removed; disable it in Extensions instead (see below). A verified Marketplace version takes precedence when present. The view supports repository discovery, working-tree inspection, staging, commits, branches, remotes, issues, and related workflows; multi-repository workspaces can switch between discovered repositories. Discovery scans run without blocking the backend and return partial results after a bounded scan period on slow filesystems. Repository operations stay local to Navide's Host/backend boundary, and GitHub/GitLab issue detection uses the configured `gh` or `glab` CLI when available. If the selected Git package cannot load, mount, or report ready, the Git tab says so, shows why, and offers Reinstall built-in Git; opening the tab again also retries it. Security, trust, or permission denials do not trigger fallback.

Review changes before committing, especially after automated or parallel runs. Navide does not make an agent-generated change safe merely because it appears in the Git panel.

## Editor and AI terminal

The editor uses Monaco and provides file editing, diagnostics, plan rendering, diffs, conflicts, and AI-assisted workflows. The right-side AI panel embeds a real coding-agent CLI terminal (the same agents as the main window) and injects editor context when it starts.

These tools are the Intervention surface of the wider engineering environment. Navide's goal is eventually to provide the complete professional workflow without requiring a traditional IDE as the user's primary environment.

## Skills through Navide MCP

An authorized agent can use the same library as **Settings → Skills**:

1. Call `skills_list`, then pass a returned ID to `skills_inspect` for instructions, files, ownership, provenance and the current `delivery_revision`.
2. Call `skills_prepare_install` with `owner/repo`, an HTTPS `github.com/owner/repo` URL, or an absolute local skill folder (`~` is expanded). For GitHub, pass `ref` and `subdir` separately; `subdir: "."` selects the repository root. Multiple candidates return `selection_required` and `candidates` without an installable preview ID. Choose a path and prepare again. Private repositories, arbitrary URLs and GitHub tree URLs are unsupported.
3. Review the full instructions, file inventory, script warnings, source and digest. Call `skills_install` with the preview ID, exact digest and explicit targets. This only files a request: the user approves or rejects it in the Navide window, which also grants the first shared-root write, and `skills_install_status` reports the outcome. An agent cannot approve on the user's behalf. Installation rejects any same-name managed, user-owned or native skill. It exclusively creates the destination and publishes `SKILL.md` after attachments and metadata, so discovery does not see an incomplete package; this is not an atomic directory rename.
4. For later delivery changes, call `skills_set_delivery` with the skill ID and latest `delivery_revision`. Stale revisions fail without replacing another client's decision. A change that only removes CLIs or turns the skill off applies at once; one that reaches another CLI or turns the skill on waits for your approval in the Navide window, like an install. This workflow adds skills; it does not update or refetch an existing installation.

Prepared bytes belong to the authenticated caller and expire after 15 minutes or backend restart. Installation uses those bytes without rereading the local source or fetching GitHub again. A permission retry can reuse an unexpired preview. While its retry receipt remains available, replay returns the original result without writing again. There are at most eight active preparations plus a separate cache of at most eight lightweight completed retry receipts. Successful installation releases package bytes and the active slot. Receipts expire at the original preview deadline; when the cache fills, the oldest successful installation receipt is evicted first. Retry after expiry or eviction returns missing/expired without reinstalling. GitHub downloads are capped at 64 MiB compressed, 128 MiB expanded and 4,096 entries; a selected skill is limited to 512 files, 8 MiB per file and 32 MiB total, and prepared previews share a 64 MiB memory budget. Repository housekeeping — `.gitignore`, `.gitkeep` and `.DS_Store` files, and everything under `.git/` and `.github/` — is left out of the installation and listed under `excluded` in the preview; it does not count toward the limits. Any other dotfile, the `.navide` marker included, rejects the source. Unsafe paths, links, special files, reserved metadata and invalid manifests are rejected rather than omitted.

For shared skills, `targets: null` selects all wired vendors and `targets: []` stops Navide's extra delivery. For native skills, targets opt other CLIs in; an empty list or `null` clears those extra routes. CLIs that read the shared root themselves may discover a skill regardless of Navide's targets or enabled switch. These settings are not an isolation boundary.

`materialized_in_current_session: null` and `loaded_in_current_session: null` mean current-session materialization and loading are unknown. The compatibility field `delivered_to_me` also describes configuration. Start a new CLI session after changing delivery and verify loading there; an installation or routing response is not evidence that a running CLI loaded new content.

A local provenance receipt records the source, prepared digest and timestamps, survives edits, toggles and restart, and is available through inspection. Its digest describes the installed snapshot, not any subsequent local edits. The management marker and provenance are excluded from existing export and Skills sync; provenance is not preserved across devices. With Skills sync enabled, eligible content and delivery decisions can still propagate through the existing sync flow. Sync carries a skill's files only while its encrypted record fits the 512 KiB sync record limit (in practice at most 64 files, 256 KiB per file and 512 KiB total before encoding); a larger installed skill stays on this device, its enabled and delivery settings still sync, and the Skills page marks it as too large to sync. Matching package limits do not prove that synchronization completed.

Open Skills views refresh after successful backend mutations and reconnects, preserving unsaved content and its original revision so stale saves still conflict. Direct edits by other filesystem tools require manual refresh. Preparation and installation never run bundled scripts or plugin hooks; later skill use remains subject to the CLI's tools and authorization.

## Settings and portability

**Settings → Language** is a separate page after Appearance in the sidebar. Choose one of 11 languages: English, Traditional Chinese and Japanese, plus Simplified Chinese, Korean, Spanish, French, German, Brazilian Portuguese, Russian and Vietnamese, which are marked Beta (machine-translated and awaiting native review; a string a Beta language lacks shows in English). This user-level preference applies to every workspace. On first launch, when no language preference has been saved, Navide follows the system language if it is one of these (a Chinese system picks Traditional Chinese for Taiwan, Hong Kong and Macau and Simplified Chinese otherwise) and uses English for any other system language. Language changes also reach the onboarding screen, native Navide menu labels, and standalone Plans and Token Monitor windows. Operating-system menu roles and externally supplied content may retain their own language.

Settings cover roles, pipelines, MCP servers, analyzer behavior, AI providers, appearance, keyboard shortcuts, and the separate **Execution Policy** tab.

### MCP servers

When Navide stops an MCP server (on quit, on a reload, or when the server fails to start), it also ends every process that server started that is still running, including a program the server opened for you, such as a browser it launched. A server that can run shell commands or drive the desktop (one that reports a shell tool such as `PowerShell` or `execute_command`, or a known package such as `windows-mcp`) shows a High-risk access tag on its card and a notice in its details saying what it can do. Navide does not block it: Navide Guard grades that server's command, file, registry and process tools with the same rules as the built-in shell.

### Execution Policy

The **Execution Policy** tab shows the read-only Host default, lets you create or edit one global `full`, `allowlist`, or `denylist` user policy, and keeps first-level system namespaces separate from top-level shell executable names. Full mode requires an explicit high-risk confirmation. For an open workspace it also shows the untrusted repository recommendation and lets you explicitly choose the Host default, user policy, or an accepted repository policy. Corrupt global policy state has a separately confirmed rebuild that preserves workspace source selections; an unsafe or unavailable policy directory instead requires manual remediation.

### Navide plugins

The Extensions view shows a package's Manifest Permissions and exact package-version Grant separately from the selected agent Execution Policy. A Navide plugin installed from the Navide Marketplace can be **Disabled** there: Navide stops it and no longer loads its views or backend, including after a restart, while its files, Grant and stored data are kept. The row shows a Disabled badge and an **Enable** button, which restores it under the same Grant. Updating, rolling back and removing still work while it is disabled, and an update keeps it disabled. The bundled Plans, Git and Mini-IDE packages cannot be removed, but each can be **Disabled** on its Bundled row. A disabled built-in shows no tab, window or legacy recovery view, and agents cannot reach it: with Plans disabled the `plan_*` MCP tools leave the tool list and a call answers `PLUGIN_TOOL_UNAVAILABLE`, no plan assets are provisioned into workspaces and phone feedback on shared plans is refused; with Mini-IDE disabled, opens that only the Mini-IDE can serve are shown disabled while opens to an external default editor keep working. Its Grant and stored data are kept and **Enable** turns everything back on. An agent CLI that read its tool list while Plans was disabled sees the `plan_*` tools again once it reconnects or restarts; Navide cannot push the change to it. Phone feedback refused while Plans is disabled is not kept for later. The switches are saved with a backup copy: a damaged file is rebuilt from the backup (Extensions says so), and if both are unreadable Plans, Git and Mini-IDE stay disabled until you choose **Reset switches**. A Git or Mini-IDE that an earlier version removed comes back Disabled, and its row says that the earlier removal deleted its stored data.

### Installing from a file

**Install from File…** installs a Navide plugin package file you pick yourself. Navide has not reviewed such a package and it is not signed, so its author cannot be confirmed: the dialog says so, shows the publisher as self-declared and the package as not scanned, and asks you to acknowledge the risk before you can consent. A file install never updates automatically. What you approve takes effect at once, without **Restart** or relaunching Navide: a first install is active as soon as you approve it, and an approved update (or an agent's automatic update that discloses exactly what the running version does) switches right away. The dialog says so before you approve: the plugin's open views reload; a view that saves its state through the Navide SDK comes back where it was, and anything else not saved in them is lost. Right before switching, Navide checks again that the new version's views start; if they do not, the running version keeps running. While a switch is under way, the plugin's panels say so instead of going blank. Each switch is recorded in the announcements with **Back to** the previous version. A file update keeps the file version it replaced, and going back to it asks for your consent again. If a switch fails, the previous version keeps running and the update stays staged: for an update you approved, Settings → Navide Plugins shows the reason at once with **Restart** and **Discard**, and the announcements list it with **Apply now** the next time Navide starts; for an agent's automatic update, the announcements show the reason with **Apply now** right away. Replacing an installed Navide plugin of the same id, in either direction, is asked first, and the replacement starts with no permissions, native backend consent, file-change permissions or agent tool approvals from the version it replaced; when the source changes, its stored data (native backend data and view storage) is kept aside rather than handed over, and going back to the Navide Marketplace version offers to take it back (off by default); **Switch back to the Navide Marketplace version** on its row does the reverse.

### Developer Mode

**Developer Mode**, off by default, lets you load a Navide plugin you are developing from a folder: inside Navide it can be turned on only on this page and every change made there is recorded, a banner stays above the list and every launch reminds you while it is on. Another program running as you, an agent CLI included, can also change the settings file (Navide Guard grades an agent's write to it as critical), but Navide keeps a signature of every entry it writes itself: an entry it did not write is not applied. The switch stays off and the folder is not loaded, the banner and the launch reminder say so and the activity log records it, until you turn the switch on again on this page or consent to that folder again. The same happens after upgrading from before 0.2.28 or when the signature file is missing: you turn the switch on once more and consent to each folder again. See plugin-development-v2.md for the limits. A folder is asked about again whenever its declared permissions or backend change, not when you edit its files, its native backend program included. In a packaged build it is also what allows a self-hosted Registry (`AGENT_TEAM_MARKETPLACE_URL`); with it off, a Navide plugin installed from one is not loaded and the page says so.

**Settings → CLI Agents** presents one card per agent. Use search and the All, Enabled, or Needs Attention filters to find an agent, or toggle its enabled state. To reorder agents, choose **All** and clear the search, then drag cards using the grip to the left of each title. Reordering is disabled while a filter or search is active. At least one agent must stay enabled. Choose **Manage** to open that agent’s drawer, with Overview, Launch, Permissions, Push, and Install sections stacked on one scrolling page. Changes use the existing automatic persistence; there is no separate Save step. Close the drawer, or press Escape, to return to the cards before closing Settings.

The Install section manages the installed coding CLIs: version, install method, duplicate installations, the result of the CLI's own last update, and buttons that run that CLI's official update and diagnostic commands in a terminal. Resume on Open can restore one CLI, the first Grid page, or the active tab; the Grid-page choice follows the Grid preset even when the saved layout was not Grid. Navide surfaces and runs vendor commands; it never updates a CLI itself. Exported settings redact API keys and tokens. Review MCP commands and environment variables before enabling third-party servers.

**Accounts** keeps one card per CLI account, signed in through the CLI's own sign-in. Navide 0.2.32 removed the portable credential a card could hold (a pasted value such as the one `claude setup-token` prints): on a device that used it, the update erased the stored values, and new Claude panes use Claude's own sign-in, which may be a different account with its own quota.

**Naming an account.** Every account can carry a name you choose, the built-in Default included: hover its card in Accounts and click the pencil, or use the pencil on a row of the quota badge's account list. That name leads wherever the account is shown — the pane header, the account list, the cards, switch notices and Turn Stats — and the signed-in identity stays beside it; clearing the field returns the card to its generated name (Account 1, Account 2…). For the CLIs whose credentials carry no identity, a name you give is the only way to tell two accounts apart. The name belongs to the account slot, not to the login: if that slot is later signed in with a different email, the name stays as it was.

The pane header's quota badge now names the account its figure was read for, in its own section in front of the percentage: your name for the account, or the part of the signed-in email before `@` when you have not named it. The figure alone takes the warning and out-of-quota colours, the whole badge stays dashed while a reading is in flight, and the full address is in the tooltip. A narrow pane shortens the section to the name's first character. An account with no name, no identity and no second account of that CLI to be told apart from adds nothing to the badge, which then looks exactly as it did before. The figure belongs to the CLI's current account, which for a pane started before an account switch is not necessarily the account that pane is still running on.

**Switching accounts when a CLI runs out of quota.** When the active account of a CLI hits its usage limit, Navide files one incident for it — however many panes or windows saw it — and acts on the account-switch policy: **Off** (nothing happens), **Notify** (the default: an announcement lists the other accounts of that CLI you could switch to, each tagged with the reliability of its reading — fresh headroom, expected reset, an older reading, or unknown — and names why the rest are excluded, such as signed out, still exhausted, or already tried), or **Auto** (Navide makes one attempt with the best candidate). Automatic switches of one CLI credential pool are at least ten minutes apart, with no cap on how many; switches you make yourself do not count. Any failure — no eligible account, a credential that could not be moved, a pane that could not resume, or a new account that turns out to be exhausted too — ends that incident with the reason shown; Navide never tries the next account on its own, never switches back on its own, and never re-sends work a pane may already have done. After the original account's reset time the announcement says it is *expected* to have recovered; switching back is a button you press.

Claude Code switches without restarting anything, because it re-reads its credential on every request. Every other CLI keeps the credential in memory, so its affected panes are asked first: a pane that is mid-turn, waiting on a permission prompt, or has unsent input is never stopped — the switch waits until every affected pane is safely idle, then stops them, moves the credential, and resumes each conversation on its own session. A pane that cannot be resumed stops the switch before anything moves. Aider and MiniMax Code cannot resume a conversation, so a switch asks you to confirm a new one instead. Afterwards, three results are shown separately: whether the account switched, whether each conversation resumed, and whether the new account's quota was verified — the last only from a fresh reading of that account (or a turn it completed); if nothing arrives within two minutes the announcement says *switched, quota unconfirmed*. If the credentials moved but the account record could not be saved, further switches of that CLI are refused until you confirm which account is live; nothing is overwritten in the meantime. Likewise, when the live credential no longer matches the active account's copy, a switch is refused: for a CLI whose credential names its account, Navide tells the two apart by itself (a token refresh is not a different account); for one whose credential carries no identity, it asks you to confirm that the live credential is still the active account's, and that confirmation only applies to the exact state you were shown.

Signing in a new account is isolated for Claude Code, Codex, Grok, Kimi, Pi, Droid, and MiniMax Code: the sign-in pane uses a private home, and the active account and its running panes are untouched. The other CLIs keep a single credential store, so their sign-in temporarily replaces the live credential; Navide snapshots the active account first, parks the new sign-in into its own account card when it completes, and restores the active account — also when the sign-in is abandoned. While such a sign-in is pending, Navide refuses to open other panes of that CLI, and it refuses to start one while other panes of that CLI are running. The account-switch layouts of every CLI were read from the vendor's own code; no CLI has yet been round-tripped between two real accounts inside Navide, and MiniMax Code's support is the newest.

**A second Claude Code account: open new panes in its folder.** To use another Claude Code account alongside the current one, sign it in once with **Sign In to Its Own Folder** on its card in Settings → Accounts, then press **Open New Panes in Its Folder**. New panes then run in that account's own folder, and the live login and every open pane stay as they are; **Follow the Current Account Again** undoes it. Prefer this to **Switch to This Account**: a switch moves every pane on the live login at once, and the account you switch back to later is restored from the copy taken when you last switched away from it. Panes that kept running on that account may have renewed its login since, so the copy can need one more sign-in. Navide watches the live login for a few minutes after a Claude Code switch, reading only, and tells you in the window and in your bound chats when it cannot sign in; one `/login` in any pane on the live login fixes it for all of them. A pane's **Login expired** badge also clears by itself once that pane finishes a turn again, or when a switch moves the pane onto another login.

**API key accounts.** Claude Code and Codex can also run on an API key, billed by usage instead of a subscription's quota. In Settings → Accounts choose **+ Add account**, then **Paste an API key**. **Test key** asks the vendor whether the key works, and after saving only its last four characters are shown. If an organization's login policy for that CLI is set, the account cannot be added. Cloud services and custom endpoints are listed as coming soon.

- **Claude Code.** Not available on Windows in this first version. **Use for new panes** starts new panes on the key, each in the account's own folder; panes already open keep their account until they restart. The key never replaces your live login.
- **Codex.** Available on macOS, Linux and Windows, but not yet tested with a real key, so please report any problems. Codex has one live credential, so switching to its key is an ordinary account switch: it applies to every Codex pane and restarts them. A key in use cannot be replaced or deleted until you switch to another account.
- **Agents.** An agent cannot pick an API key account: `cli_open_agent`, `cli_account_switch` and `cli_account_sign_in` refuse one. Once you set new panes to an API key, though, the panes agents open follow that default, and so do their child panes.
- **Spending.** The real limit is the one in the vendor's console, so set it first. The monthly API credits included with a Claude Max or Ultra plan do not pay for panes on an API key: Anthropic does not apply them to interactive Claude Code. The monthly budget note is not a hard limit, and in this version it only saves the amount: Navide does not track spending or alert you. The quota badge has no spend figure, and bills are the vendor's.
- **When quota runs out.** An API key account is used only after you turn on **Switch to this account automatically when quota runs out** for it, with the account-switch policy on **Auto**. Subscription accounts are tried first. For Claude Code, once none is left, panes on the live login reopen on the key, busy panes stay where they are, and the move counts toward the automatic-switch limit. A subscription account signed in only in its own folder takes the panes first when its quota reading is current and has room. Without such a reading, Navide may still switch to the API key. When subscription quota returns, Navide only tells you; switching back is yours to do.
- **Deleting.** Deleting removes the key from this computer. It stays valid at the vendor until you revoke it there. An account a pane is using cannot be deleted.
- **Going back to an older Navide.** An older version does not know this kind of account: clicking one clears the current login, and switching back to your original account restores it. Delete API key accounts before you downgrade.

Where each key is kept and where it is sent is in [Privacy and Data Flows](privacy.md#credentials).

These credentials **never leave this machine**: account credentials and keys stay local, so the **Sync** section (Settings → Sync) has no Credentials & Keys row, and a Credentials & Keys switch an older build left on is treated as off. The Sync section shows the sync key's id — the key that encrypts your synced assets, not a CLI credential — and offers to rotate it if you suspect it leaked: every record is re-sealed and paired devices receive the new key.

**App Lock** (Settings → App Lock) puts a lock screen over every Navide window and unlocks with a 4-to-12-digit PIN, or first with Touch ID on a Mac or Windows Hello on Windows 11. Windows 10 and Linux unlock with the PIN only, and the page says so. It is a privacy screen, not access control: agents, terminals, chat channels, MCP tools, remote devices and schedules keep running underneath, and someone at the computer who knows how can still get past it. While it is up, the application menu is greyed out except for hiding, quitting, the window controls and the editing keys the PIN box needs, and keys never reach the windows underneath, so neither a click nor a shortcut works the App behind it. That includes Toggle Developer Tools: DevTools cannot be opened while locked, and DevTools already open is left as it is. Lock with **Lock Now** (⌘⌥L, or Ctrl+Alt+L on Windows and Linux), or automatically after idle time, when the screen locks, when the computer sleeps, or when Navide starts (off by default). A forgotten PIN is reset after Touch ID or Windows Hello; without either, quit Navide and delete `app-lock.json` from Navide's data folder, which removes App Lock and its PIN and nothing else.

`.agent-team/` is not currently a portability mechanism. Any future migration between machines should use an explicit local export/import flow with redaction and retention controls rather than Git synchronization.

### Build your own Navide plugin

Anyone can make a Navide plugin and list it on the Navide Marketplace. **Settings → Navide Marketplace → Developer** walks you through the steps in the app; [Build for Navide](https://github.com/Navide-dev/Navide/blob/main/docs/en-US/build-for-navide.md) is the guide, with every command.

1. **Create it from the template.** `navide-plugin init acme-hello --id acme.hello` writes a plugin with no build step; `--template vue` writes a Vue view, a small backend and an agent tool. The developer packages are distributed only as GitHub Release files, not through npm: the guide shows the one-line `npx` command that runs them from the newest `plugin-packages` release.
2. **Load it without publishing.** Turn on [Developer Mode](#developer-mode) and choose **Load from Folder…**. A loaded folder reloads by itself when you save.
3. **Validate and package it.** `navide-plugin validate` and `navide-plugin package` run the checks the Navide Marketplace runs before review and write a `.vsix` file. An agent in a pane can run the same checks with `plugins_validate_package` and `plugins_package`; neither installs anything.
4. **Apply as a developer, once.** Sign in on the Developer page and fill in the real-name application; a person reviews it.
5. **Submit for review.** Claim a namespace, register a signing key, then sign the package and submit it with `navide-plugin publish` or Navide's publish form. A person reviews each version (a target of 3 business days) before it is listed.

Steps 1–3 stay on your computer. Nothing is sent in steps 4–5 until you press the button or run the command yourself, including when an agent fills a form for you.

### Navide plugin commands

A Navide plugin can declare commands. They appear in **Settings → Shortcuts** under the plugin's name; a suggested key is bound only when you accept it, and a key already taken is shown as taken. A command runs only when you press its key, and agents cannot run it. See [Keybindings](keybindings.md).

### Action buttons

**Settings → Layout → Action buttons** adds a button that runs one action or several in order, at the right end of the stage tabs. A step that fails stops the rest, and a button that closes or resets something asks first. Navide draws every button, and its tooltip says where it came from. Buttons are stored in `workbench.json` in the app's data folder and stay on this machine. The bar is empty until you add one, and can be hidden.

A repository can suggest buttons, a layout and Navide plugins in `.navide/workbench.json`. Nothing in that file applies by itself: **Settings → Layout** shows what each button really runs, and you accept the exact content you reviewed. Acceptance stays on this computer, never in the repository. A project without the file looks and behaves exactly as before.

- **A change stops everything.** If the file changes after you accepted it, none of it applies until you review it again, so buttons can disappear after `git pull`. You get one reminder per version of the file.
- **Buttons run only what a button may run.** A step has no arguments, and a step naming an action no button may run disables that button. Buttons from a project are marked and their tooltip names the project.
- **The layout changes only when you press Apply**, and a suggested plugin only opens its Marketplace page.

```json
{
  "schemaVersion": 1,
  "layoutMode": "grid",
  "plugins": [{ "id": "acme.runner", "version": "^1.0.0" }],
  "buttons": [{ "id": "plans", "label": "Plans", "steps": [{ "action": "ui.window.openPlans" }] }]
}
```

