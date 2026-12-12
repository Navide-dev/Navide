# 使用指南

[English](../en-US/user-guide.md) | 繁體中文 | [日本語](../ja-JP/user-guide.md) | [文件中心](README.md)

## 產品模型

Navide 為一位工程師指揮多個 AI Agent 而設計。主要互動不一定是編輯檔案，而是設定成果、協調 Session、觀察進度、處理重要例外，並接受經過驗證的結果。

日常工作透過三種循環推進：

1. **Genesis** 使用 Pipeline，將想法轉化為第一個可運作 Prototype。
2. **Evolution** 透過一個或多個 Agent Session，反覆開發、測試、修正並微調現有專案。
3. **Intervention** 讓工程師透過 Diff、Editor、Terminal、Diagnostics、Git 與 Review Tool 檢查或直接修改成果。

目前 Pipeline 實作 Genesis 循環；Manual 分格與 Maintenance Mode 提供早期 Evolution 工作流；Editor 與 Review 介面提供 Intervention。

## Runtime 心智模型

Navide 有三個工作層級：

1. **Workspace** 是專案資料夾，也是 Project State、Run History 與 Git Operation 的邊界。
2. **分格**（分格＝視窗裡的一格，通常跑一個 agent）是執行 Agent CLI 或一般 Shell 的 Live Terminal Session。
3. **Pipeline** 是一組依序執行的可設定 Stage。每個 Stage 包含一個或多個平行 slot，每個 slot 選擇 Agent 與 Role。

## Workspace

Welcome Screen 會列出 Recent Workspace、支援 Pin，並標示遺失的 Folder。開啟 Workspace 時會恢復其 UI State 與符合條件的 Session。切換或關閉 Workspace 前，請先完成或中止不能被中斷的 Active Work。

Navide 將個人私有 Project Intelligence 儲存在 Workspace 內的 `.agent-team/`。這個目錄排除於 Git，不應視為團隊共用狀態。它可能包含屬於個人工程流程的 Task Context、Session Metadata、Run History、Handoff 與 Token Information。

原始碼與明確分享的文件仍然是 Repository 裡團隊可見的事實。如果需要分享 `.agent-team/` 中的資訊，應將它轉換為刻意建立的 Artifact，例如 Specification、Architecture Decision、Test Report、Issue、Commit 或 Pull Request。

## Manual Agent 分格

探索、維護或不需要完整 Genesis Pipeline 的 Evolution Task，可以使用 Manual Spawn。

- 選擇 Agent 與 Role。
- Spawn 前檢查 Launch Command。
- 不需要 Agent 時使用一般 Terminal 分格。
- 將分格最小化可以保留 PTY，同時避免占用主要 Layout。
- 只有 Navide 偵測到可重用 Session ID 後，才進行 Rebuild 或 Resume。

在 Auto、Spotlight 與 Fullscreen Layout 中，重新整理右側的三角形按鈕（工具列順序：**+ → 重新整理 → ▾/▸**）可收合或展開目前分頁的後代卡片群組，行為與父卡片後代數量外框旁的三角形相同。只要任何符合條件的群組仍展開，就會全部收合；全部收合時，則會展開所有群組，包含先前個別收合的巢狀群組。符合條件的父分格必須有後代且未最小化。

收合會隱藏後代卡片，保留最上層父卡片、後代數量與主終端機。各分頁的群組狀態互相獨立，僅保留於目前視窗的記憶體中。Grid Layout 或目前分頁沒有符合條件的父群組時，批次按鈕會停用。

父卡片的後代數量涵蓋它派生的所有分格；即使後代已最小化、位於其他分頁或其他工作區，展開群組後都找得到。這類列會附上位置提示（**已縮到側欄**、**分頁：名稱**、**工作區：名稱**；名稱過長時截斷，滑過可看完整文字）。展開只改變清單內容；點選後代列時，會沿用左側代理清單的流程，切換到它的工作區與分頁、必要時還原，再聚焦。對這類列按 Cmd/Ctrl 或 Shift 點選，只會依清單順序加入選取，不切換分頁，也不還原。批次按鈕仍只作用於目前分頁且未最小化的父分格。派生的分格有狀態需要注意時，Auto 與 Fullscreen 的父卡片第二列會顯示可讀摘要（Spotlight 縮圖只顯示位置提示），例如 **1 個子分格執行中**，說明後代中最需要注意的狀態與其數量。

A new empty Codex 分格 waits for your input without sending an artificial session-discovery message. Its session ID may become available only after the first real user or configured task turn; until then, Rebuild remains unavailable. The same applies to a fresh rebuild or restore. If Codex asks to review the Navide session hook, review it in Codex; YOLO mode does not approve hooks. Existing shared session homes may need that trusted hook to associate the new conversation with its 分格.

Select multiple 分格 headers with Cmd/Ctrl-click or Shift-click, then right-click a selected 分格 to open the batch menu. Its groups contain Interrupt/Rebuild, Minimize/Restore/Reclaim, notification controls, and Remove. **Restore selected** also opens selected 分格 that have not yet been opened or were reclaimed. 分格 and project overflow menus stay within the window; long menus scroll so their final actions remain reachable.

**Reclaim selected (N)** shows how many selected 分格 are eligible, releases their CLI processes, and keeps click-to-resume placeholders. It skips protected 分格, including running 分格, the focused 分格, 分格 awaiting an answer or holding unsent text, and 分格 without a resumable session. The action stays visible but is disabled when none of the selected 分格 can be reclaimed. **Mute selected notifications** mutes the entire selection, including a mix of muted and unmuted 分格; when every selected 分格 is muted, **Unmute selected notifications** restores notifications for all of them. These batch actions affect only the selected 分格.

受支援的內建 Agent Key 涵蓋這些 coding CLI：Aider、Antigravity CLI、Claude Code、Codex、Copilot CLI、Cursor CLI、Devin CLI、Droid、Goose、Grok CLI、Hermes Agent、Kilo Code、Kimi Code、Kiro CLI、MiniMax Code、Muse Code、OpenCode、OpenClaw、Pi、Qwen Code。實際 CLI 行為與 Provider Billing 仍由各外部工具控制。

對 Kimi Code 分格，Navide 會提供 100 ms 的 Escape Sequence 重組時間，讓方向鍵在內嵌 Terminal 中仍能可靠導覽；若環境已有 `PI_TUI_ESC_TIMEOUT`，則仍以既有值為準。

對 Claude Code 分格，Navide 會設定 `MCP_TIMEOUT=120000`，讓大量分格同時啟動、後端回應變慢時，Navide 工具仍能連上；若環境已有 `MCP_TIMEOUT`，則仍以既有值為準。

### 遠端容器分格（實驗功能）

預設關閉。到 **設定 → 一般 → 實驗功能 → 遠端容器分格** 打開後，**＋** 選單會多出 **遠端容器…**。

遠端容器分格把 Claude Code 或 Codex 開在另一台電腦的 Docker 容器裡：Navide 用 `ssh` 連到主機、再 `docker exec` 進容器；打字、顏色、縮放和本機分格一樣。

- **主機**：填你自己的 ssh 設定已經認得的名稱。Navide 照你的 ssh 設定連線，不讀也不改 `~/.ssh`、不把金鑰加進 agent、不儲存任何金鑰或密碼；只記住主機名稱與容器名稱。
- **列出容器**：列出主機上的容器。已停止、或網路模式連不回來的容器不能選。
- **連線測試**：逐段檢查主機、容器、容器裡的 CLI、Navide 工具通道。
- **Navide 工具**（分格訊息、計畫書）經 `ssh -R` 反向隧道回到這台電腦。容器用 host 網路時連 `127.0.0.1`；用 bridge 網路時連 bridge gateway，主機的 `sshd_config` 需要 `GatewayPorts clientspecified`（改完隔一分鐘再測：連線測試會沿用同一條 ssh 連線最多 60 秒）。同一個 bridge 上的其他容器也連得到隧道的埠，但仍然需要分格的通行碼。分格的工具通行碼在關閉回顯後由第一行輸入傳入，不會出現在任何命令列。
- **在容器裡登入**：遠端分格沒有帳號切換與額度自動接續，因為這兩個功能會把本機的登入檔複製進 CLI，等於把憑證送到另一台電腦。第一次開啟時會有引導卡：Claude Code 用 `/login`，Codex CLI 用裝置代碼。登入資料存在容器裡，容器重建後要重新登入。
- **SSH agent 轉送保持關閉**；連線只保留 `ssh` 本身需要的環境變數，任何 `SendEnv` 設定都帶不走本機的 API 金鑰。
- **斷線**：連線中斷或關閉分格時，容器裡的 CLI 會停止（Navide 把它的程序記在容器 `/tmp` 底下的檔案，所以容器需要 `sh` 和可寫入的 `/tmp`），分格顯示 **重新連線**，會在同一個容器開新的工作階段。需要撐過斷線的長任務，請在容器裡用 `tmux` 之類的工具。
- 遠端分格只支援 Claude Code 與 Codex。列出容器與連線測試會共用一條 ssh 連線最多 60 秒；每個分格都用自己的連線，所以關閉分格會立刻釋放它的隧道。Windows 版 Navide 一律不共用連線（Windows 的 OpenSSH 沒有 ControlMaster）。

### SSH Remote 分格（實驗功能）

透過 `ssh` 在另一台電腦上執行的終端機或 CLI 分格：可以是登入 shell，也可以在你指定的資料夾裡啟動 Claude Code、Codex 或其他支援的 CLI。

到 **設定 → 一般 → 實驗功能 → 遠端容器分格** 打開後，**＋** 選單的 **終端機** 下方會多出 **SSH Remote…**。

- **主機**：主機名稱、IP 位址或 ssh 設定裡的名稱。**使用者** 可以不填，不填就沿用 ssh 設定。**連接埠** 預設 22。
- **私鑰路徑** 可以不填。Navide 只記住路徑、交給 `ssh -i` 使用，不會讀取、複製或上傳私鑰。
- **最近連線** 只存在這台電腦，最多八筆（主機、使用者、連接埠、私鑰路徑），不會進 Navide Cloud 同步，也不會被匯出的設定包帶走。
- **SSH agent 轉送保持關閉**（`ForwardAgent=no`，不帶 `-A`）；`ssh` 本身需要以外的環境變數都會移除，所以任何 `SendEnv` 設定都帶不走本機的 API key。
- **遠端資料夾** 是分格在主機上的起始位置，預設 `~`（那台主機上的家目錄）。**開啟** 選擇要開終端機還是 CLI。
- **遠端主機上的 CLI 使用它在那裡自己的登入。** 請自己在遠端主機登入；Navide 不會送出任何本機帳號、金鑰或憑證。SSH 分格不參與帳號切換，也不參與額度自動切換，分格標頭會標示這一點。
- **Claude Code 和 Codex 可以使用 Navide 的工具**（傳訊息給其他分格、計畫）。為此，Navide 會透過 SSH 連線把這個分格專屬的工具 token 送過去：在關閉回顯的狀態下輸入，不會出現在命令列上；token 只發給這個分格，分格關閉就失效。其他 CLI 執行時沒有 Navide 的工具，分格標頭也會標示。
- 按 **連線** 時，Navide 會先用不互動的 `ssh` 檢查主機一次。連得上就開一個在那台主機執行登入 shell 的終端機分格；連不上時，對話框會用白話說明原因：連不上主機、金鑰被拒，或主機驗證失敗。如果是金鑰或主機驗證被拒，可以按 **仍然開啟**，讓 `ssh` 在分格裡詢問私鑰密碼或主機指紋。
- **連線中斷會自動重新連線。** `ssh` 斷線後，分格會在 2、5、15、30、60 秒後重新檢查主機，並顯示每次失敗的原因；金鑰或主機驗證被拒就不再重試。按 **重新連線** 會立刻再試一次。在分格裡輸入 `exit` 結束後不會自動重連。
- **Navide 重新啟動後會還原 SSH 分格**，重新連到同一台主機和資料夾。斷線重連或重開後，Claude Code 或 Codex 分格會試著接續它自己的對話，不會接到同一資料夾裡的其他對話；找不到那段對話時會開新的對話，並在分格上提示。其他 CLI 會開始新的對話。
- **「在主機的 tmux 裡執行」**（預設不勾）可以讓斷線期間工作不中斷。勾選後，主機有 tmux 時，分格會在主機上自己的 tmux session 裡執行，斷線重連或重開後會接回原本的執行畫面；關閉分格時會結束那個 session。Navide 用自己的 tmux server（`tmux -L navide`），不會動到你自己的 tmux session 和設定。代價是：這樣接回之後，CLI 裡的 Navide 工具要重開 CLI 才能用，因為工具 token 會隨連線結束而失效。主機沒有 tmux 時，勾不勾都一樣。

### CLI risk observations

An active agent 分格 can show one yellow or red risk pill. Open its popover to inspect the backend's evidence and observation times; multiple findings share that popover. Disk findings apply to the vendor's active 分格, while network findings belong to the observed 分格's process tree, including its CLI, MCP servers and tools. Reclaimed placeholders show no risk pill.

- **Yellow network:** a sampled numeric IP and port fall outside a complete, current expected-address snapshot. The count is from the last sample, and “observed since” describes sampled observations, not connection duration. Legitimate tools, proxies and different DNS answers can produce a mismatch.
- **Yellow disk:** after a successful baseline, a file first observed following prior absence qualifies within 24 hours if it exceeds 100 MiB and bounded content inspection does not recognize its format. Files already in the baseline are excluded; timestamps and familiar extensions alone do not establish that a file is new or recognized.
- **Red disk:** a previously flagged path was successfully observed present, then absent, then present again with opaque content in the same 100 MiB size class. This does not identify who removed or recreated it, or establish that its contents are the same.

**Ignore** persists for the displayed vendor/IP across all ports, or vendor/canonical file path, including later severity changes. **Allow this IP** adds only the displayed exact IP for that vendor across all ports; it does not allow an inferred hostname or certify the destination. Both decisions apply across that vendor's 分格 and survive restart. Disk **Reveal in folder** opens the existing native folder action so you can inspect the file.

Observations use existing resource requests: normally every 30 seconds, or every 2 seconds while the resource panel is open. Disk attempts, including failed attempts, are throttled to once per five minutes per active vendor. Work finishes in the backend and appears in a later response; opening Storage is unnecessary. Descendant discovery and polling can delay network evidence, and short-lived connections or file replacement between samples can be missed.

Default network declarations currently cover Claude Code and Codex; other vendors have no expected-address comparison. Captured proxy or provider-endpoint overrides disable that comparison. Network observation covers established TCP on macOS and Linux; Windows network observation and UDP/QUIC are unsupported. Disk roots are declared per vendor, with Aider unsupported; symlinks beneath a resolved data root are skipped. Roots use the captured 分格 home and declared environment overrides; later changes inside CLI settings, command arguments or shell startup scripts can fall outside that snapshot. Failed or incomplete collection, unavailable declarations and expired DNS must not be read as a clean result. Historical findings can remain visible as stale evidence. **No pill is not an assurance of safety.**

These observations help you inspect local activity; they do not prove exfiltration or unlawful intent. Navide does not automatically block a connection, pause a CLI or delete a file. See [Privacy and Data Flows](privacy.md#cli-risk-observation-data) for local reads, retained metadata and DNS requests.

## Pipeline

內建 Pipeline 涵蓋 Requirements、Planning、Design、Implementation、Security Review 與 Testing。Stage、slot、Role、Kickoff Prompt、Question 與 Completion Sentinel 都在**流程管理**中編輯（Window ▸ 流程管理，或側欄 Pipeline 分頁的 **流程管理** 按鈕）。它的**泳道**與**畫布**檢視以步驟圖的形式編輯同一個 Pipeline；**執行紀錄**列出每一輪執行與其控制按鈕。Pipeline 存在這台電腦的 Navide 設定裡，不在工作區內；要搬到另一台電腦，請在設定用**匯出設定全集**。

### 啟動一輪執行

可以從側欄（輸入任務後按 **▶ 執行流程**）、編輯器工具列（填 **這次要執行的任務** 後按 **▶ 執行流程**）、指令、排程，或 CLI 透過 MCP 工具 `pipeline_start` 啟動。從編輯器啟動會執行正在編輯的那條 pipeline，不會把它改成預設流程。按鈕停用時，滑鼠移上去會說明原因：沒有任務、沒有開啟工作區、pipeline 還沒有步驟，或沒有連上後端。同一個工作區一次只跑一輪：已經有一輪在跑時再啟動會被拒絕，並顯示「這個 workspace 已有 pipeline 正在執行，請先中止它。」

- **中止**會暫停這一輪：Navide 停止推進，但留下它的分格，之後可以繼續。從側欄或編輯器中止時會先確認（「中止這次執行？」）。
- **執行紀錄**和步驟 Inspector 裡的**復原**選單列出接續的方式，每項都附說明：**繼續**會從停下那一輪第一個沒完成的階段接著跑，沿用它的分格和脈絡；**重新開始**會關掉這一輪的分格，用同一個任務從第一個階段重跑；**重設**會清掉這一輪，並關閉這個視窗裡所有分格，包括你自己開的。步驟的 Inspector 另外有**重試此步驟**和**從這裡重跑**。復原一律作用在這條 pipeline 最新的一輪：檢視較早的執行時選單會停用，按**顯示最新的執行**回到最新的一輪。側欄的橫幅也有**繼續**。
- **重設**會先確認，列出會被關閉的分格，並標出哪些「非這次執行開的」。

執行或編輯被拒絕時，訊息會用介面語言說明原因（例如「這條 pipeline 正在執行，目前無法修改。請先中止或等執行結束。」），**詳細**裡是後端的原始訊息。步驟失敗的原因會顯示在該步驟的**產出**分頁，以及**執行紀錄**的上方。

### 步驟、連線與分支

- **核准閘門（Gate）。** 從元件面板加入，讓執行在兩個步驟之間暫停；它的**要檢查什麼**說明審核者該看什麼。執行等待時，編輯器上方會出現帶**前往核准**的橫幅，閘門提供**核准並繼續**或**退回修改**，可附上給 agent 的意見。側欄的 Next 不會越過閘門。
- **退回迴圈（Loop）。** 在畫布檢視中，從步驟底部的把手拖到上游步驟。之後按**退回修改**，就會從那個步驟起重跑，並把你的意見放在它的 Kickoff 前面。迴圈最多重跑它 **↺ 最多** 標籤上的次數（預設 2，上限 10）。閘門沒有迴圈、或迴圈次數已用完時，**退回修改**會先確認（「要結束這次執行嗎？」），因為這會讓這一輪以失敗結束；分格會保留。
- **分支與錯誤連線。** 步驟 Inspector 的**連到**列出它的連線：選好**連線種類**和**連到的步驟**後按**新增連線**。也可以在畫布上從一個步驟拉一條連線到另一個步驟，再選取它。連線種類有**一律**（預設）、**分支（條件）**和**失敗時**。分支連線只有在步驟回報的值等於它的**分支值**時才會執行；步驟的 agent 會依 Kickoff 說明的訊號行（`---BRANCH:…: <值>---`）回報，比對不分大小寫；分支值設成 `default` 的連線，會在該步驟其他分支都沒對上時執行。錯誤連線只在步驟重試後仍失敗時執行（agent 回報 `---NODE-FAILED---`，或任務沒有送達）；這時執行不會停下，而是沿這條連線繼續。從一個步驟拉兩條線出去就是分支，兩條線拉進同一個步驟就是匯合。
- **失敗時重試。** 在步驟的 Inspector 設定**失敗時重試**：一次嘗試失敗（任務沒送進 agent，或 agent 回報失敗）時，會在同一個步驟再試，次數與每次重試前的等待照你的設定。同一個步驟連續 3 次以相同方式失敗時，這一輪會暫停並通知你。每步最多幾次、最長等待、退回迴圈最多幾次與子流程最多幾層，在**設定 → 一般 → 流程**調整（預設 20 次、30 分鐘、100 次、5 層，每項都可設為不限制）。執行停下後，**重試此步驟**會再跑一次失敗的步驟：從它接著跑，或在後面的步驟已經跑過時，從它重新開始。
- **子 Pipeline。** 從元件面板的**流程控制**加入，選**要執行的 Pipeline**：執行到這裡會暫停，在同一個工作區跑那條 pipeline，再帶著它的結果繼續；這段期間這一輪的分格會保留。**那一輪的任務**可以不填，不填就沿用這一輪的任務。子 Pipeline 最多巢狀幾層，在**設定 → 一般 → 流程**調整（預設 5 層），會繞回呼叫自己的設定會被拒絕。
- **指令。** 從元件面板的**流程控制**加入，在這台電腦上執行一行指令，不用 agent、也不開分格 —— 例如腳本、檢查，或用 `ssh` 連到另一台主機。它透過你的 shell 在**工作目錄**執行（留空是工作區；否則填絕對路徑或 `~/…`），超過**逾時**就會連同它啟動的所有程序一起停止；時間從指令開始執行起算，不含排隊等候。這一行自己結束時，留在背景的程序也會一併停止（Windows 上只有逾時或中止才會，而且只停得到還在這個指令程序樹裡的程序：它啟動後脫離的、或父程序已經結束的程序，可能會留下來繼續跑）。結束碼 0 為通過；其他都算這個步驟失敗，之後和其他步驟一樣重試或走錯誤連線。它在 `---OUTPUT-START---` 與 `---OUTPUT-END---` 兩行之間印出的 JSON 就是它的產出；沒有的話，就取印出內容的最後一段。區塊內容不是有效 JSON（`NaN`、`Infinity` 都不是）時，視為沒有這個區塊。要走分支連線，就印出一個物件，其中的 `branch` 等於那條連線的**分支值**，例如 `{"branch": "pass"}`。同一層的指令步驟會同時執行，最多幾個由**設定 → 一般 → 流程**的**同時執行的指令步驟上限**決定（預設 8）；這個名額是整個應用程式所有工作區與視窗共用的，不是每一輪各自計算。指令照寫的原樣執行：裡面的 `{{...}}` 不會被展開，前面步驟的產出改不了要執行的內容。指令只能是一行，不能含控制字元或看不見的符號（例如由右至左覆寫、零寬空白），確保你核准的那一行就是全部；Inspector 會換行顯示整行並標出字元數。指令印到標準錯誤（stderr）的最後 3 行會寫進執行紀錄和這個步驟的錯誤訊息，所以不要在那裡印出密碼、token 或其他密鑰。指令步驟要等你在它的 Inspector 按下**核准這個指令**才會執行，那裡會顯示確切的指令和執行的資料夾；核准之前卡片上會有標記，改了其中任何一項都要重新核准。核准綁定的是這一行指令，加上它實際執行的資料夾（路徑上的連結全部解析後的位置）：同一條 pipeline 換到另一個工作區，或路徑上的連結改指到別處，都會再問一次。核准也會鎖住指令直接點名的檔案，例如 `python3 qc.py; echo done` 裡的 `qc.py`，或 `cd sub && python3 y.py` 裡的 `sub/y.py`（小於 4 MB 的一般檔案；指令開頭那個編譯好的程式，例如 `python3`，則不鎖）：Inspector 會列在**一併鎖定**，其中任何一個改了，這個步驟就會被拒絕、卡片會標出哪個檔案改過，要重新核准。如果從這一行本身就看得出沒有鎖到它會執行的全部東西，Inspector 會在你核准之前說明原因：沒有點名任何你的檔案、由變數／命令替換／萬用字元決定執行什麼、直接給直譯器或 shell 程式碼或模組（`-c`、`-e`、`-m`），或用管線餵給它（`… | sh`）、檔案達到 4 MB、這一行無法解析，或無法判斷 `cd`、`env -C` 這類前綴會進到哪個資料夾。你仍然可以核准，但沒鎖到的部分改了不會再問你。這一行裡的程式自己接著執行的東西，Inspector 不會提醒：`python3 x.py && npm run build` 會鎖住 `x.py`，但不會提到 `package.json` 裡的 build 腳本。工具用自己的方式接收程式碼（`npm exec -c`、`make --eval`、`git -c core.pager=…`、交給 `ssh` 的那一行）也不是每一種都認得，所以請讀過整行。會被指令自己改寫的檔，請不要寫成參數：`python3 qc.py --out report.json` 寫過 `report.json` 之後，下一次執行就會被拒絕、要求重新核准。請讓腳本自己決定路徑，或用重導向：重導向的目標（`> report.txt`、`>> log`、`2> err`）不會被鎖。那些腳本再 import 或 source 的檔案、資料夾裡的內容、經由 `PATH` 找到的程式都不會被鎖；在檢查完到指令開始之間被換掉的檔案也抓不到。Inspector 的**檢視未核准的指令**會先列出這條 pipeline 裡所有還沒核准的指令步驟：每一條的完整指令、資料夾、鎖定的檔案或沒有鎖定的原因，以及腳本是否在核准後改過；要再按清單下方的**核准這幾個**才會核准。只會核准清單上顯示的內容：清單打開之後，指令、資料夾或腳本有變的那一條會被標示出來，不會核准。有警示的排在最前面，警示寫在各自的卡片上；清單上方與按鈕上的數字，就是真的會核准的數量。在 Windows 上，指令步驟不能在網路資料夾執行（`\\server\share`，或對應到它的磁碟機）。Agent 可以加入指令步驟，但不能核准；而且只有這一輪的 pipeline 裡確實有一個指令與工作目錄完全相同的指令步驟時，那一行才會執行。每次執行也都會經過終端機指令防護，和在終端機輸入一行指令一樣。步驟與閘門照畫的順序進行，所以檢查後面的閘門會等檢查完成。只有指令步驟、沒有 agent 步驟的 pipeline 也能執行：不會開任何分格，最後一個指令步驟完成就結束。中途停下時，會從第一個沒完成的指令步驟接著跑。**中止**和**重設**會停止所有還在執行的指令步驟和它們啟動的所有程序，還在排隊的就不會開始；被中止的步驟會顯示為已中止。視窗和後端的連線中斷、或視窗關掉時，指令步驟會繼續執行到它自己結束或**逾時**為止；只有**中止**、**重設**、在同一個工作區開始新的一輪，或結束 Navide，才會提早停止它。重新連上後，視窗會取回它的結果，不會再跑一次（如果期間後端本身重新啟動過，這個步驟會算失敗；在 macOS 和 Linux 上，重新啟動的後端會先停掉舊後端留下還在跑的指令，Windows 上則可能繼續執行）。
- **凍結產出（Pin）。** 在 Inspector 中凍結的步驟，之後的執行會跳過它並沿用它上次的產出。
- **從這裡重跑（Restart from）。** 在步驟的 Inspector 中，當這個 Pipeline 有一輪已停止的執行時，可從該步驟開始新的一輪，並保留前面步驟的產出 —— 比全部重跑的**重新開始**便宜。

在流程管理重設自己建立的 pipeline 的步驟（⋯ ▸ **還原預設值**）會先確認。如果這條 pipeline 畫了閘門、迴圈或分支，確認訊息會說明它們也會一併刪除、無法復原。

### 匯入與排程

- 流程管理裡的**從 n8n 匯入**（在 pipeline 清單上，或某條 pipeline 的 ⋯ 選單裡）會把 n8n workflow 轉成新的 pipeline，寫入前會先預覽每個步驟。見[從 n8n 匯入](import-from-n8n.md)。
- **排程執行。** 在**每輪消耗 ▸ 排程**按 **＋ 新增**，把**動作**設成**啟動 Pipeline**，再選工作區、pipeline 和任務。不存在的 pipeline 在儲存時就會被拒絕。每次執行都會開那條 pipeline 的 CLI 分格並消耗額度；它不會開視窗，所以工作區沒有被任何視窗開著時，那次執行會失敗並說明原因。失敗的排程會顯示原因與**修復**按鈕；工作區仍沒開著時，按修復也不會再跑一次。

### 內建 Pipeline

內建 pipeline 會以介面語言的名稱顯示，直到你改名為止。第三個內建範本 **提案落地流程**（id `evolve-landing`）是已核准的自我優化提案在你或指揮分格派工之後走的路：實作 → 唯讀審查 → CI 檢查（回報 workflow run 各 job 的結果，不 rerun、不合併）→ 只有你能通過的核准 gate。它只是範本：不會自動啟動、不會被設成目前使用的 pipeline，也沒有合併、上架、載入外掛、投遞 skill 或建立排程的步驟。Navide 只會把它加進既有的 pipeline 清單一次；你刪掉後不會再補回來。**重設**會還原它的步驟和 gate。

一個 Stage 可以平行執行多個 slot。Navide 會根據設定的 Completion Signal 與 Agent State 推進。務必檢查生成變更與測試結果；自動完成只代表工作流進度，不代表成果正確。

## Manager 與 Worker 協調

其中一個 slot 可以擔任 Global Manager。Manager 會接收跨 Stage Context、將工作分派給 Worker、處理 Worker Question，並透過 Navide Routing Protocol 發出 Stage Completion Signal。

需要拆解或平行 Ownership 的任務適合使用 Manager。小型任務通常使用 Single-agent Stage，成本較低也較容易檢查。

## Automation Mode

- **YOLO** 會在受支援時傳入略過 Approval 或 Trust Prompt 的 CLI-specific Flag。某些 CLI 可能原本就不會要求 Tool Confirmation。
- **Full Auto** 允許 Analyzer 根據可用 Task Context 自動回答 Agent Question。
- **Strict** 在特定 Timeout 或 Progression Boundary 要求確認。
- **Continuous** 根據設定的 Automation Behavior 持續推進 Pipeline。
- **Local Analyzer** 啟用本機 Intent Classification 與相關 Automation。

請從保守設定開始。YOLO 與 Full Auto 可能讓 Agent 在沒有再次取得使用者確認的情況下修改檔案或執行 Command。

## 例外管理

Navide 的長期運作哲學，是讓 Agent 在可逆、可觀察的工作中持續執行，只有人類判斷真正有價值時才將注意力交還給工程師。目前 Automation Mode 是早期控制方式，不是完整 Policy Engine。

以下情況應該介入：

- 需求存在多種實質不同但都合理的解釋
- 架構或產品選擇具有長期影響
- Session 在 Ownership、File 或技術方向上衝突
- Test 與明確 Acceptance Criteria 不一致
- 涉及 Credential、Payment、Deployment、Publication、Destructive Operation 或 External System
- 成果需要主觀產品或品質判斷

例行探索、可逆修改、本機測試、診斷與修正，未來應該能在沒有 Approval Noise 的情況下繼續，同時保持可見與可中斷。

## History 與 Token Tracking

History 是 Pipeline、Stage、分格、Question、Analyzer、Handoff 與 Warning Event 的 Append-only Timeline。Run History 儲存在 `.agent-team/runs/`，並可篩選或 Export。

Token Stats 解析相容的本機 CLI Log，將 Usage 歸屬到 Workspace、分格、Stage 與 Run。它是 Observability Feature，不是 Provider Invoice；Provider 端 Usage 與 Billing 才是最終依據。

### Token Monitor

開啟 **Window → Token Monitor**，會有一個獨立視窗顯示過去 14、30 或 90 天的本機 Claude 回合歷史。再次執行該指令會聚焦到已開啟的監看視窗。既有的 **Turn Stats** 對話框仍可用來檢視單一分格。模型篩選、每回合趨勢，以及每回合的平均值與中位數，會彙整所選的本機記錄。

Transcript 記錄的**帳號歸屬未知**：共用的本機 Claude 歷史無法確定某個回合是由哪個已登入帳號產生的。其他裝置、網頁對話與 subagent 的 Log 不在此檢視範圍內。缺少歷史不等於零用量；部分掃描覆蓋與錯誤都會顯示。大型歷史有上限，重新整理最多可重用掃描結果 60 秒。

額度歷史會透過既有的用量輪詢服務，記錄使用中 Claude 帳號槽位每次成功的觀測。它從這些觀測可用時才開始累積，無法重建更早的額度視窗。輪詢已停用與歷史為空都會明確顯示。開啟監看視窗不會額外向供應商發出請求。觀測到的 token 與額度百分比，不能用來判定官方的 token 配額、節流、effort 等級，或獨立的 thinking-token 用量。

### Turn Stats 的帳號額度

從 **Window → Turn Stats** 或 TOKENS 面板開啟。**分格用量**顯示單一
session；**帳號額度**顯示此 Navide 安裝歸屬到帳號的所有分格、所有模型活動。
即使沒有開啟分格，仍可查看保存帳號、歷史帳號、已移除帳號與獨立的 Unknown。
開啟歷史與「重新讀取歷史」只讀本機資料；供應商重試沿用既有輪詢政策，不會
自動啟用已停用的輪詢。

目前供應商讀值對應選取帳號與視窗，分別標示快取、過期、失敗或停用狀態與
觀測時間；歷史讀取時間另列。所有帳號檢視顯示彙總本機活動，不顯示單一帳號
的目前百分比。特定模型的額度百分比與所有模型的本機 token 範圍不同。

週期預設最近 30 天，可選 90 天或自訂 UTC 日期。依半開範圍內的重設時間
選取週期；範圍到達現在時包含進行中週期。表格與圖表每頁最多 50 筆，摘要
與符合／排除平均條件的筆數涵蓋整個範圍。使用週期按鈕或圖表查看證據來源、
完整本機及 UTC 時間、用量明細、變動讀值與重新核算時間。每觀測百分點的
本機 token 是總量除以非零觀測峰值，不代表供應商容量或價格。

平均只納入已結束、限額證據可信且本機明細可用的週期。CLI 限額訊息可與
較早、低於 100% 的供應商峰值並存；舊來源未知的時間仍可查看並標示未驗證。
缺失或部分明細呈現空缺，確實觀測到的零仍為零。本機用量採五分鐘切片，
邊界不按比例拆算；保存期限內的晚到資料可重新核算已結束週期，已保存的
最終總量不因來源切片到期而歸零。

月／年維持 **UTC 曆期**。日期範圍選取有交集的完整曆期，並顯示展開後邊界。
token 依事件時間，週期數依開始時間（未知時用重設時間）歸期。視窗篩選只
影響週期統計，不加總互相重疊的額度視窗。本機活動占比採同一曆期的資料，
覆蓋不完整時不捏造完整比例。

「匯出選取範圍」以單次一致回應匯出全部選取記錄，最多 10,000 筆，超過時
須縮小日期範圍。CSV 包含帳號身份、證據、覆蓋、平均資格、UTC 時間與時區。
部分／不可用的 token 數值留空；已知零值維持 `0`。

## Git 與 Review

Navide 內建官方 Git Factory Package。其 Active Package Version 會同時提供嵌入式左側 View 與獨立 Git Window。Bundled Git 不能移除，只能在 Extensions 停用（見下文）。若存在已驗證的 Marketplace Version，會優先使用該版本。Git View 支援 Repository Discovery、Working Tree Inspection、Staging、Commit、Branch、Remote、Issue 與相關工作流；Multi-repository Workspace 可以在偵測到的 Repository 間切換。Discovery Scan 不會阻塞 Backend，並會在慢速 Filesystem 上經過受限的掃描時間後回傳部分結果。Repository Operation 仍經由 Navide Host／Backend 邊界處理；GitHub 與 GitLab Issue Detection 在可用時使用設定的 `gh` 或 `glab` CLI。若選定的 Git Package 無法 Load、Mount 或回報 Ready，Git 分頁會明確說明並顯示原因，提供 **Reinstall built-in Git**；再次開啟分頁也會重試。Security、Trust 或 Permission Denial 不會觸發 Fallback。

Commit 前務必審查變更，特別是在 Automation 或 Parallel Run 之後。Agent 生成的變更不會因為顯示在 Git Panel 中就自動變得安全。

## Editor 與 AI Terminal

Editor 使用 Monaco，並提供 File Editing、Diagnostics、Plan Rendering、Diff、Conflict 與 AI-assisted Workflow。右側 AI 面板內嵌真實的 Coding Agent CLI Terminal（與主視窗相同的 Agent），啟動時會自動注入 Editor 情境。

這些工具是更大工程環境的 Intervention 介面。Navide 的目標，是最終提供完整專業工作流，而不必使用傳統 IDE 作為主要環境。

## 透過 Navide MCP 管理 Skills

已獲授權的 Agent 可使用與 **設定 → Skills** 相同的共用庫：

1. 呼叫 `skills_list`，再把回傳的 ID 傳給 `skills_inspect`，讀取指示、檔案、所有權、來源紀錄與目前的 `delivery_revision`。
2. 呼叫 `skills_prepare_install`，來源可用 `owner/repo`、HTTPS `github.com/owner/repo` URL 或本機 skill 資料夾的絕對路徑（支援展開 `~`）。GitHub 的 `ref` 與 `subdir` 分開提供；`subdir: "."` 選擇 repository 根目錄。多個候選會回傳 `selection_required` 與 `candidates`，不產生可安裝的 preview ID；選好路徑後重新 prepare。不支援私人 repository、任意 URL 或 GitHub tree URL。
3. 檢視完整指示、檔案清單、腳本警示、來源與 digest，再以 preview ID、相同 digest 及明確 targets 呼叫 `skills_install`。這只會送出請求：使用者在 Navide 視窗核准或拒絕（核准同時代表同意首次寫入共用根），結果以 `skills_install_status` 查詢；Agent 無法代使用者核准。任何同名受管、使用者或原生 skill 都會拒絕。安裝獨占建立目的目錄，寫完附件與 metadata 後才發布 `SKILL.md`，讓掃描不會讀到半套內容；這不是整個目錄的原子 rename。
4. 之後用 skill ID 與最新 `delivery_revision` 呼叫 `skills_set_delivery`。過時 revision 會失敗，不覆蓋其他呼叫端的決定。只移除 CLI 或停用 skill 的變更會立即套用；投遞給其他 CLI 或啟用 skill 的變更，要像安裝一樣在 Navide 視窗經你核准。此流程只新增 skill，不更新或重新取得既有安裝。

準備的 bytes 綁定已驗證的呼叫端，15 分鐘後或 backend 重啟時失效；安裝不重讀本機來源或再次下載。許可重試可沿用尚未到期的 preview；重試收據仍保留時，成功重送只回傳原結果，不重複寫入。同時最多 8 份有效準備，另有最多 8 份不含套件內容的輕量完成收據。安裝成功即釋放套件 bytes 與有效準備名額。收據沿用原 preview 到期時間；快取滿時，最早安裝成功的收據優先淘汰。到期或淘汰後重送回傳 missing/expired，不重新安裝。GitHub archive 限壓縮 10 MiB、展開 32 MiB、4,096 個 entries；選定 skill 限 64 檔、每檔 256 KiB、總量 512 KiB。不安全路徑、連結、特殊檔、保留 metadata 與無效 manifest 直接拒絕，不靜默略過。

共用 skill 的 `targets: null` 代表所有 wired vendor，`targets: []` 停止 Navide 額外投遞。原生 skill 的 targets 指定其他 CLI，空陣列或 `null` 清除額外路由。自行掃描共用根的 CLI 仍可能讀到 skill，不受 Navide targets 或啟用開關全面限制；這些設定不是隔離界線。

`materialized_in_current_session: null` 與 `loaded_in_current_session: null` 表示目前 session 的實際投遞與載入尚未驗證；相容欄位 `delivered_to_me` 也只表示設定。改投遞後開新 CLI session 並在其中確認，安裝或路由回覆不能證明執行中的 CLI 已載入新內容。

本機來源收據記錄來源、準備時 digest 與時間，編輯、切換及重啟後仍可由 inspect 取得。digest 代表安裝快照，不代表之後的本機編輯。管理 marker 與來源收據不進入既有 export／Skills sync，不保證跨裝置保存來源。開啟 Skills sync 時，符合限制的內容與投遞決定仍可透過既有流程同步；符合套件限制不等於同步已完成。

Skills 畫面在 backend 成功變更與重新連線後刷新，保留未儲存內容及原 revision，讓過時儲存繼續產生衝突。其他程式直接改檔案仍需手動刷新。準備與安裝不執行夾帶腳本或 plugin hooks；日後使用 skill 仍受 CLI 工具與授權規則控制。

## Settings 與可攜性

**設定 → 語言** 是側欄中位於「外觀」之後的獨立頁面。可選 11 種語言：English、繁體中文、日本語，以及標示 Beta 的简体中文、한국어、Español、Français、Deutsch、Português (Brasil)、Русский、Tiếng Việt（機器翻譯、待母語人士審校；Beta 語言缺少的字串會顯示英文）。這項使用者層級偏好套用到所有工作區。初次啟動且尚未儲存語言偏好時，系統語言在這 11 種之內就跟著系統（中文系統在台灣、香港、澳門用繁體中文，其他地區用简体中文），其他系統語言一律用英文。語言切換也會套用到初始設定畫面、Navide 原生選單標籤，以及獨立的 Plans 和 Token Monitor 視窗。作業系統提供的選單角色與外部內容可能保留各自的語言。

Settings 涵蓋 Role、Pipeline、MCP Server、Analyzer Behavior、AI Provider、Appearance、Keyboard Shortcut，以及獨立的 **Execution Policy** 分頁。

### MCP Server

Navide 停止 MCP Server 時（結束 Navide、重新載入，或 Server 啟動失敗），也會一併結束這個 Server 啟動、而且還在執行的所有程序，包括它替你開啟的程式，例如它開的瀏覽器。能執行 shell 指令或操控桌面的 Server（回報了 `PowerShell`、`execute_command` 這類 shell 工具，或是 `windows-mcp` 這類已知套件），卡片上會有「高風險權限」標籤，詳細資訊裡也會說明它能做什麼。Navide 不會擋它：Navide Guard 會用和內建 shell 相同的規則，判讀這個 Server 的指令、檔案、登錄檔和程序工具。

### 執行政策

**Execution Policy** 分頁會顯示唯讀的 Host 預設值，讓你建立或編輯一個全域的 `full`、`allowlist` 或 `denylist` 使用者政策，並將第一層系統命名空間與最上層 Shell 可執行檔名稱分開管理。完整模式需要明確的高風險確認。開啟工作區後，也會顯示不受信任的 Repository 建議，讓你明確選擇 Host 預設值、使用者政策或接受後的 Repository 政策。全域政策損壞時，可透過獨立確認的重建保留工作區來源選擇；政策資料夾不安全或無法使用時，則必須手動修復。

### Navide 外掛

Extensions 會將 Plugin 的 Manifest Permissions、精確 package-version Grant，以及目前選定 Agent 的 Execution Policy 分開顯示。從 Navide 市集安裝的 Navide 外掛可在該處**停用**：Navide 會停止它，之後（包含重新啟動後）不再載入它的畫面與後端，但保留檔案、Grant 與儲存的資料。該列會顯示「已停用」標籤與**啟用**按鈕，啟用後沿用同一份 Grant。停用期間仍可更新、回復與移除，更新後維持停用。內建的 Plans、Git 與 Mini-IDE 不能移除，但可在各自的內建列**停用**。停用後不顯示分頁、視窗或舊版復原畫面，agent 也無法使用：停用 Plans 時 `plan_*` MCP 工具從工具清單消失、呼叫會回 `PLUGIN_TOOL_UNAVAILABLE`、不再於工作區建立 Plan 範本檔，手機對分享計畫的回饋也會被拒絕；停用 Mini-IDE 時，只有 Mini-IDE 能開啟的項目會顯示為停用，預設編輯器為外部編輯器的開啟則照常運作。Grant 與儲存的資料都保留，按**啟用**即全部恢復。停用期間已讀過工具清單的 agent CLI，要重新連線或重新啟動後才會再看到 `plan_*` 工具；Navide 無法主動通知它。停用期間被拒絕的手機回饋不會保留。開關會連同一份備份儲存：檔案損壞時會用備份重建（擴充頁會顯示），兩份都無法讀取時 Plans、Git 與 Mini-IDE 維持停用，直到你按**重設**。舊版曾移除的 Git 或 Mini-IDE 會以「已停用」狀態回來，該列會說明當初的移除已刪除它儲存的資料。

### 從檔案安裝

**從檔案安裝…** 可以安裝你自己選的 Navide 外掛套件檔。這種套件沒有經過 Navide 審核，也沒有簽章，無法確認作者：對話框會寫明這一點，把發佈者標成「自稱」、掃描標成「未掃描」，你必須先勾選「了解風險」才能同意。從檔案安裝的 Navide 外掛不會自動更新。核准的內容會立即生效，不用按**重新啟動**、也不用重開 Navide：首次安裝核准後就啟用；核准的更新（以及 agent 觸發、揭露內容和目前版本完全相同的自動更新）會立刻切換。核准前對話框會先說明：這個外掛開著的畫面會重新載入；用 Navide SDK 保存狀態的畫面會回到原來的位置，其他沒存的內容會遺失。真正切換前，Navide 會再確認一次新版的畫面能正常啟動；不能的話，原本的版本照常執行。切換進行中，外掛的面板會顯示正在切換，不會變成一片空白。每次切換都會記錄在公告中心，附**退回**上一版的按鈕。從檔案更新時會保留被取代的檔案版本，退回到它需要你重新同意。切換失敗時會繼續執行原本的版本，更新保留暫存：如果是你核准的更新，「設定 → Navide 外掛」會當下顯示原因，並保留**重新啟動**和**捨棄**，下次啟動 Navide 時公告中心會列出它並附**立即套用**；如果是 agent 觸發的自動更新，公告中心會立即常駐一列說明原因，附**立即套用**。用同一個 id 取代已安裝的 Navide 外掛時（不論哪個方向）都會先詢問；取代後不沿用原本給的權限、原生後端同意、允許改檔的工作區和 agent 工具授權；來源改變時，它存的資料（原生後端資料和 view 儲存）會保留在一旁、不交給新版本，換回 Navide 市集版本時會詢問要不要接回（預設不接回）。該列的**換回 Navide 市集版本**可以反向換回。

### 開發者模式

**開發者模式**預設關閉，開啟後可以從資料夾載入你正在開發的 Navide 外掛：在 Navide 裡只能在這個頁面切換，在這裡的每次變更都會記錄；這個設定檔以你的身分執行的其他程式（包括 agent CLI）也能改（Navide Guard 會把 agent 寫入它評為 critical），但 Navide 會為自己寫入的每一項另存簽章：發現不是 Navide 寫入的項目時不會套用，開關維持關閉、資料夾不會載入，清單上方和啟動提醒會寫明，活動紀錄也會記一筆，要等你在這個頁面重新開啟開關、或對該資料夾重新同意才會生效。從 0.2.28 以前升級、或簽章檔不見時也一樣：開關要重新開啟一次，每個資料夾都要再同意一次。限制詳見 plugin-development-v2.md；開著的時候清單上方會常駐提醒，每次啟動也會提醒一次。資料夾的權限或後端宣告改變時才會重新詢問，改檔案（包括原生後端程式本身）不會。正式版也只有在開發者模式開啟時才會套用自架 Registry（`AGENT_TEAM_MARKETPLACE_URL`）；關閉時，從自架 Registry 安裝的 Navide 外掛不會載入，頁面會寫明原因。

**設定 → CLI Agents** 以每個 Agent 一張卡片呈現。使用搜尋及「全部」、「已啟用」或「需注意」篩選找到 Agent，切換啟用狀態。要調整順序，請選擇「全部」並清空搜尋，再使用卡片標題左側的拖曳把手調整順序；篩選或搜尋期間無法重新排序。至少必須保留一個已啟用的 Agent。選擇「管理」會開啟該 Agent 的側邊抽屜，總覽、啟動設定、權限、推送及安裝區段依序排列在同一個可捲動頁面。設定沿用自動儲存方式，不需要另外按下儲存。關閉抽屜或按 Escape 會先返回卡片，不會直接關閉整個設定視窗。

安裝區段管理已安裝的 Coding CLI：版本、安裝方式、重複安裝、該 CLI 上次自我更新的結果，以及在終端機執行該 CLI 官方更新與診斷指令的按鈕。開啟工作區時可設定恢復單一 CLI、第一個 Grid 頁面或目前分頁；即使上次不是 Grid layout，Grid 頁面仍會依 Grid preset 計算。Navide 只呈現並執行官方指令，不會自行更新 CLI。Exported Setting 會遮蔽 API Key 與 Token。啟用第三方 Server 前，請先檢查 MCP Command 與 Environment Variable。

**帳號**分頁為每個 CLI 帳號放一張卡片，用的是 CLI 自己的登入。Navide 0.2.32 移除了卡片上的可攜憑證（貼入的值，例如 `claude setup-token` 印出的 token）：用過的裝置在更新時會清除存著的值，新的 Claude 分格改用 Claude 自己的登入，可能是另一個帳號，額度也各自計算。

**為帳號命名。**每個帳號都能取一個你自己的名字，內建的 Default 也可以：在「帳號」分頁滑到卡片上按鉛筆，或在額度徽章的帳號清單那一列按鉛筆。這個名字會成為各處顯示帳號時的主要文字——分格標題列、帳號清單、卡片、切換通知與 Turn Stats——登入身分則留在它旁邊；把欄位清空就回到自動產生的名稱（Account 1、Account 2…）。對於憑證不帶身分的 CLI，你取的名字是唯一能分辨兩個帳號的方式。名字屬於帳號槽，不屬於登入身分：這個槽位之後改登別的 email 時，名字不會跟著變。

分格標題列的額度徽章現在會在百分比前面、以自己的一節標示這個數字是讀哪個帳號的：你取的名字，沒取名時則是登入 email 在 `@` 之前的那一段。警告與額度耗盡的顏色只染數字那一節，讀取進行中時整顆徽章維持虛線，完整位址放在 tooltip。分格很窄時，名稱那一節會縮成名字的第一個字。若一個帳號沒有名字、沒有身分，該 CLI 也沒有第二個帳號需要分辨，徽章就不會多出任何東西，外觀與先前完全相同。數字屬於該 CLI 目前使用中的帳號；對於在切換帳號之前就開好的分格，那不一定是它現在實際跑著的帳號。

**CLI 額度耗盡時切換帳號。**當某個 CLI 的使用中帳號撞到用量上限，Navide 會為它建立一個事件——不管有幾個分格或視窗看到——並依帳號切換策略處理：**關閉**（什麼都不做）、**通知**（預設：公告列出該 CLI 可切換的其他帳號，每個帳號標示讀數可信度——新鮮餘裕、預計已重置、較舊讀數、未知——並說明其餘帳號被排除的原因，例如未登入、仍在耗盡中、本輪已試過）、或**自動**（Navide 以最佳候選做一次嘗試）。自動切換每個 CLI 憑證池兩次至少間隔 10 分鐘，不限次數；你自己動手的切換不計入。任何失敗——沒有可用帳號、憑證搬不動、分格無法接續、或新帳號也已耗盡——都會結束該事件並顯示原因；Navide 不會自行改試下一個帳號、不會自動切回、也不會重送分格可能已做過的工作。原帳號的重置時間過後，公告只會說它*預計*已恢復；切回是你按下的按鈕。

Claude Code 每次請求都會重讀憑證，因此切換不需重啟任何東西。其他 CLI 把憑證留在記憶體裡，所以會先詢問受影響的分格：正在回合中、等待權限回覆、或有未送出輸入的分格絕不會被停止——切換會等到所有受影響的分格都安全閒置，再停止它們、搬動憑證、並讓每個對話在自己的 session 上接續。有分格無法接續時，切換會在動到任何東西之前停下。Aider 與 MiniMax Code 無法接續對話，因此切換會改請你確認開新對話。切換後三件事分開顯示：帳號是否已切換、每個對話是否已接續、新帳號的額度是否已驗證——最後一項只認該帳號的新讀數（或它完成的一個回合）；兩分鐘內沒有任何證據，公告會寫*已切換，額度未確認*。若憑證已搬動但帳號記錄存不下來，該 CLI 之後的切換都會被拒絕，直到你確認目前實際使用的是哪個帳號；在那之前不會覆寫任何東西。同樣地，當目前使用中的憑證與使用中帳號的備份不一致時，切換會被拒絕：憑證本身帶有帳號身份的 CLI，Navide 會自行分辨（token 更新不算換帳號）；憑證不帶身份的 CLI，則會請你確認目前的憑證仍屬於使用中的帳號，而這個確認只對你當時看到的那個狀態有效。

Claude Code、Codex、Grok、Kimi、Pi、Droid、MiniMax Code 的新帳號登入是隔離的：登入分格使用私有 home，使用中的帳號與執行中的分格不受影響。其他 CLI 只有一個憑證儲存位置，登入會暫時取代目前的憑證；Navide 會先為使用中的帳號留下快照，登入完成後把新登入停放到它自己的帳號卡片，再把使用中的帳號還原——登入被放棄時也一樣。這類登入進行中時，Navide 不會開啟該 CLI 的其他分格；該 CLI 有分格在執行時也不會開始這類登入。所有 CLI 的帳號切換版面都是從各家程式碼讀出來的；還沒有任何 CLI 在 Navide 裡以兩個真實帳號完成來回切換，而 MiniMax Code 的支援是最新加入的。

**第二個 Claude Code 帳號：新分格開在它自己的資料夾。**想同時用另一個 Claude Code 帳號，先在「設定 → 帳號」它的卡片上按**登入到帳號資料夾**登入一次，再按**新分格用這個帳號的資料夾**。之後新開的分格會在那個帳號自己的資料夾執行，目前的帳號和已開的分格都不會變；按**改回跟著目前帳號**可以取消。建議用這個方式，不要按**切換到此帳號**：切換會讓所有跟著目前帳號的分格一起換帳號，而之後切回來的帳號，是用上次切走時存下的那份還原的。這段期間還在用那個帳號的分格可能已經更新過登入，存下的那份就可能需要再登入一次。Claude Code 切換帳號後，Navide 會在幾分鐘內只讀地觀察目前的登入，發現登不進去時，會在視窗和綁定的聊天裡告訴你；在任一個跟著目前帳號的分格輸入一次 `/login`，所有分格就都恢復了。分格上的**登入過期**標記，也會在那個分格重新完成一個回合後，或切換帳號把它移到別的登入後，自動消失。

**API key 帳號。**Claude Code 和 Codex 也能用 API key 執行，按用量計費，不用訂閱額度。在「設定 → 帳號」按 **+ 新增帳號**，再選**貼上 API key**。**測試金鑰**會向廠商確認金鑰能不能用；儲存後只會顯示最後四碼。如果該 CLI 設了組織的登入政策，就無法新增。雲端服務和自訂端點目前標示為「即將推出」。

- **Claude Code。**第一版不支援 Windows。**用於新分格** 會讓新分格改用這把金鑰，各自在帳號自己的資料夾裡執行；已開啟的分格維持原帳號，直到重新啟動。金鑰不會取代你目前的登入。
- **Codex。**macOS、Linux、Windows 都能用，但尚未經真 key 實測，歡迎回報問題。Codex 只有一份使用中的憑證，切到金鑰就是一般的帳號切換，會套用到所有 Codex 分格並重新啟動它們。使用中的金鑰要先切到別的帳號，才能更換或刪除。
- **Agent。**Agent 不能自己選 API key 帳號，`cli_open_agent`、`cli_account_switch` 和 `cli_account_sign_in` 都會拒絕。但你把新分格設成 API key 後，Agent 開的分格會跟隨這個預設，子分格也會繼承。
- **花費。**真正的上限是官方後台的設定，建議先設好。每月預算備註不是硬上限，這一版也只會記下金額，Navide 不會統計花費或發出通知。額度徽章沒有花費數字，帳單以廠商為準。
- **額度用完時。**要先在 API key 帳號開啟**額度用完時可自動切到這個帳號**，且帳號切換策略設為**自動**，才會用到它。訂閱帳號優先。Claude Code 在訂閱帳號都不能用時，目前登入上的分格會重開到金鑰，忙碌中的分格留在原地，這次移動也計入自動切換次數上限。只在自己資料夾登入的訂閱帳號，若額度讀數是最新且還有額度，會優先接手這些分格；沒有這樣的讀數時，仍可能切到 API key。訂閱額度恢復時只會提示，要不要切回由你決定。
- **刪除。**刪除只會把金鑰從這台電腦移除，要到廠商那裡撤銷才會失效。有分格正在使用的帳號不能刪除。
- **降回舊版。**舊版不認得這種帳號，點下去會清掉目前的登入，切回原帳號可以恢復。建議降版前先刪除 API key 帳號。

每把金鑰存在哪裡、會送到哪裡，見[隱私與資料流](privacy.md#憑證)。

這些憑證**永遠不會離開這台機器**：帳號憑證與金鑰只留在本機，所以**同步**區段（設定 → 同步）沒有「憑證與金鑰」這一列，舊版留下開著的憑證開關一律視為關閉。同步區段會顯示同步金鑰的 id——用來加密你同步的資產，不是 CLI 憑證——並在你懷疑外洩時提供更換：所有記錄重新加密，已配對的裝置會收到新金鑰。

**App Lock**（設定 → App Lock）會用一張鎖定畫面蓋住所有 Navide 視窗，用 4～12 位數 PIN 解鎖；在 Mac 上可以先用 Touch ID，在 Windows 11 上可以先用 Windows Hello。Windows 10 與 Linux 只能用 PIN 解鎖，設定頁會註明。它是隱私遮罩，不是存取控制：底下的 agent、終端機、聊天頻道、MCP 工具、其他裝置與排程都照常執行，坐在電腦前、懂技術的人仍然可以繞過。鎖定期間，應用程式選單除了隱藏、結束、視窗控制和 PIN 輸入框需要的編輯鍵之外都會變灰，按鍵也不會送到底下的視窗，所以點選單或按快捷鍵都操作不到後面的 App。「切換開發者工具」也會變灰，鎖定時無法打開 DevTools；已經打開的 DevTools 維持原狀。可以用「立即鎖定」（⌘⌥L，Windows 與 Linux 是 Ctrl+Alt+L）手動上鎖，也可以在閒置一段時間、螢幕鎖定、電腦睡眠或 Navide 啟動時（預設關閉）自動上鎖。忘記 PIN 時，可以先用 Touch ID 或 Windows Hello 驗證再重設；兩者都沒有時，結束 Navide 後刪除 Navide 資料夾裡的 `app-lock.json`，這只會移除 App Lock 和它的 PIN，其他都不受影響。

`.agent-team/` 目前不是可攜機制。未來在不同裝置間移轉時，應使用具有 Redaction 與 Retention Control 的明確本機 Export／Import，而不是透過 Git 同步。

### 開發自己的 Navide 外掛

任何人都可以自己做 Navide 外掛，並上架到 Navide 市集。**設定 → Navide 市集 → 開發者**會在 App 裡一步步帶你做；完整指令在 [Build for Navide](https://github.com/Navide-dev/Navide/blob/main/docs/en-US/build-for-navide.md)（英文）。

1. **用範本建立。** `navide-plugin init acme-hello --id acme.hello` 會建立一個不用建置的外掛；加上 `--template vue` 則會建立 Vue 畫面、小型後端和一個 agent 工具。開發套件只以 GitHub Release 檔案發佈，不上 npm；指南裡有一行 `npx` 指令，直接從最新的 `plugin-packages` Release 執行。
2. **不上架就能載入試用。** 開啟[開發者模式](#開發者模式)，選 **從資料夾載入…**。載入的資料夾在你儲存後會自動重新載入。
3. **驗證並打包。** `navide-plugin validate` 和 `navide-plugin package` 跑的是 Navide 市集審核前的同一套檢查，並產生 `.vsix` 檔。分格裡的 agent 也能用 `plugins_validate_package` 和 `plugins_package` 跑同樣的檢查，兩者都不會安裝任何東西。
4. **申請開發者（一次就好）。** 在開發者頁登入，實名填寫申請，由專人審核。
5. **送審上架。** 認領命名空間、註冊簽章金鑰，再簽章並用 `navide-plugin publish` 或 Navide 的上架表單送出。每個版本都由專人審核（目標 3 個工作天），通過後才會上架。

第 1～3 步都只在你的電腦上進行。第 4～5 步要等你自己按下按鈕或執行指令才會送出，由 agent 代填表單時也一樣。

### Navide 外掛指令

Navide 外掛可以宣告指令，它們會列在**設定 → 快捷鍵**的外掛名稱底下；建議的按鍵要你接受才會綁定，已被佔用的按鍵會標示出來。指令只在你按下按鍵時執行，Agent 不能執行。

### 動作按鈕

在 **Settings → Layout → 動作按鈕** 可以新增一顆執行一個或依序執行多個動作的按鈕，它會放在舞台分頁列右端。某一步失敗就會停止；會關閉或重設東西的按鈕，按下時會先詢問。每顆按鈕都由 Navide 繪製，工具提示會標明來源。按鈕存在應用程式資料夾的 `workbench.json`，只留在這台電腦。新增之前按鈕列是空的，也可以隱藏。

專案可以在 `.navide/workbench.json` 建議按鈕、版面與 Navide 外掛。這個檔案不會自行生效：**Settings → Layout** 會列出每顆按鈕實際執行的動作，你接受的是自己看過的那份內容。接受紀錄只存在這台電腦，不會寫進專案。沒有這個檔案的專案，畫面與行為和原本完全一樣。

- **檔案一改就全部停用。** 接受之後檔案有變更，就全部不套用，要重新檢視才恢復，所以 `git pull` 之後按鈕可能消失。同一版內容只提醒一次。
- **按鈕只能執行按鈕允許的動作。** 步驟不能帶參數；只要有一步是按鈕不能執行的動作，那顆按鈕就會停用。來自專案的按鈕有標記，工具提示會寫出專案名稱。
- **版面要按「套用」才會改變**，建議的外掛只會開啟 Marketplace 頁面。

```json
{
  "schemaVersion": 1,
  "layoutMode": "grid",
  "plugins": [{ "id": "acme.runner", "version": "^1.0.0" }],
  "buttons": [{ "id": "plans", "label": "Plans", "steps": [{ "action": "ui.window.openPlans" }] }]
}
```

