# 隱私與資料流

[English](../en-US/privacy.md) | 繁體中文 | [日本語](../ja-JP/privacy.md) | [文件中心](README.md)

Navide 採用 **Local-first**，但不代表所有情況都完全離線。Electron 應用程式、Python Backend、Terminal Session、私有專案智慧、Workspace 狀態與調度邏輯都在你的機器上執行；當你啟用或使用外部服務時，資料可能離開裝置。

## Navide 保存在本機的資料

依照啟用功能，Navide 會儲存：

- `<workspace>/.agent-team/` 中的個人私有專案智慧與 Run Artifact
- 應用程式資料目錄中的 Role、Pipeline、Recent Workspace、UI Setting、Analyzer Setting 與 AI Provider Setting
- 應用程式資料目錄中的 Host 管理 Plugin Storage Partition；它們依驗證過的 Plugin／Package 及（Workspace Scope）驗證過的 Workspace 分隔，不會傳送給 Navide 或 Plugin Registry
- 從本機 CLI Log 衍生的 Token Attribution 與 Deduplication Metadata
- 本機 `navide.db` 裡的第三方 Navide 外掛活動紀錄（`plugin_activity`）：哪個外掛、哪個 `namespace.method`、時間、workspace、被允許／拒絕／失敗、workspace 內的相對路徑（workspace 外的路徑只記 `<outside-workspace>`，從不存檔案內容），shell 呼叫只記執行檔與子指令。明細保留 7 天，之後只留每日計數 90 天。內建的 Plans、Git、Mini-IDE 不記錄。這些資料不會離開這台電腦
- 本機 `navide.db` 裡，分格離線時聊天室訊息的預覽（`channels.wake_kept`，重啟後改存 `channels.wake_lost`）：綁定的聊天室在分格不在線上時傳來的每則訊息，前 40 個字，用來告訴聊天室哪幾則沒有送進去。照原樣存放、不做遮罩，所以訊息開頭若是機密也會一併存下。訊息送進分格或聊天室已被告知後刪除；聊天室解除綁定或 bot 被移除時也會刪除；bot 停用期間會保留到它再次啟動。這些資料不會離開這台電腦
- 選用的 AI Provider API Key；它會儲存在受限制檔案權限保護的本機設定檔中（受支援系統上為 `0600`）
- Claude Code 與 Codex 的 API key 帳號：金鑰本身，以及每個帳號的本機紀錄（帳號名稱、金鑰末四碼、每月預算備註與自動切換的選擇）。各金鑰存放在哪裡，見[憑證](#憑證)
- 應用程式資料夾中 `workbench.json` 裡的動作按鈕，以及你接受過的 Repository `.navide/workbench.json` 版本。兩者都不會寫入 Repository

Navide 預設不收集任何使用情形，也不要求建立 Navide 帳號。匿名使用統計與當機回報只在你自己打開後才會送出，見[匿名使用統計與當機回報](#匿名使用統計與當機回報)。

解除安裝 Navide 外掛會在 Cleanup 成功後刪除該外掛的本機 Storage；之後重新
安裝不會還原。內建 Git 外掛的 Preference 使用同樣驗證過的 Package／Workspace
Storage Partition；升級時可以將前一個 Active Snapshot 複製到新的 Candidate，
並保留舊 Snapshot 作為 Rollback。

## 私有專案智慧

`.agent-team/` 屬於本機 Workspace 的個別使用者。它排除於 Git，也不是用來同步人類團隊狀態。內容可能包含私人 Prompt、Task Context、Session Identifier、Agent Output、Run Event、Handoff、Token Summary 與未來的 Coordination Metadata。

不要從 `.gitignore` 移除 `.agent-team/`，也不要將它作為刻意撰寫專案文件的替代品。如果必須分享 Artifact，請只檢查並 Export 必要的 Specification、Decision、Report、Patch 或 Evidence。

未來的可攜功能應使用具有 Redaction 與 Selection Control 的明確本機 Export／Import。Navide 絕不能無聲地把私有專案智慧轉換成雲端或 Repository 狀態。

## App 會連到哪些地方、怎麼關

| 連線 | 目的地 | 什麼時候 | 怎麼關 |
|---|---|---|---|
| 更新檢查 | dl.navide.dev；連不上時改連 GitHub | 預設開啟 | 「自動檢查更新」，在 設定 › 系統 › 更新 或 設定 › 系統 › 隱私與網路 |
| Navide 市集信任狀態刷新 | server.navide.dev/registry，或你核准的 self-hosted Registry | 有安裝 Navide 市集的 Navide 外掛時，App 啟動時及每 15 分鐘；預設開啟 | 設定 › 系統 › 隱私與網路 的「Navide 市集信任狀態刷新」。關掉後，安裝或更新 Navide 外掛時仍會即時檢查一次信任狀態 |
| Navide Cloud 連線 | 你登入的 Navide Cloud 伺服器 | 只在你登入後；送出 App 版本、裝置名稱與裝置 ID | 登出即停止 |
| 你自己按下的操作 | Navide 市集搜尋、分享連結、Skills 安裝 | 只在你按下時 | 不需要 |
| 匿名使用統計與當機回報 | server.navide.dev/telemetry/v1 | 預設關閉；只在你同意後 | 設定 › 系統 › 隱私與網路 的「匿名使用統計」與「當機回報」 |

## 匿名使用統計與當機回報

Navide 預設不收集任何資料。第一次啟動不會詢問：設定 › 系統 › 隱私與網路 的「分享給 Navide（預設關閉）」裡的兩個開關，在你打開前都維持關閉。

- **匿名使用統計**，每週一次：功能使用次數、各種 CLI 的呼叫次數、用過的分格數，以及分成四組的錯誤次數，數字都以區間表示；另含 App 版本、更新頻道、作業系統與架構。
- **當機回報**，當機後下一次啟動時：當機種類、原因、結束代碼、固定的錯誤代碼、App 版本、作業系統、架構與次數。

永遠不送：任何內容、prompt 或回覆、檔案內容、路徑、repo／工作區／分格名稱、Navide 外掛名稱、帳號、email、主機名稱、裝置識別碼、金鑰或 token、錯誤訊息原文、stack、minidump。

每份資料都附一個隨機的安裝 ID，和你的帳號或裝置無關，用來刪除已送出的資料；刪除後會換一個新的。

打開任一開關前，Navide 會先顯示將要送出的確切內容，和實際送出的逐位元組相同，按「同意並開啟」才會開啟；之後隨時可以按「預覽內容」再看一次。按「刪除已送出的資料」，就能在 App 內立即刪除伺服器現行資料中已送出的內容；關掉開關時也會問你要不要一併刪除。

資料只透過 HTTPS 送到 `https://server.navide.dev/telemetry/v1`，不經過 CDN，存放在日本東京。伺服器的負載平衡器不保留存取紀錄。伺服器保存使用統計 12 個月、當機回報 90 天，到期後刪除。
<!-- TODO(q27): IP retention pending infra/log review -->
自動備份保留 7 天，部署前建立的資料庫快照 30 天後自動刪除。你刪除資料後，所有副本會在 30 天內移除。

Navide 手機 App 不送任何統計。

## 可能對外通訊的功能

| 功能 | 可能接收者 | 涉及資料 |
|---|---|---|
| Coding Agent CLI | CLI 供應商或設定的模型 Provider | Prompt、選取的 Context、Tool Result 與供應商定義的 Telemetry |
| Cloud AI（Inline 編輯與 Code Review） | Anthropic、OpenAI、Google、Groq、DeepSeek、Mistral、xAI 或自訂 Endpoint | 選取的程式碼、Prompt 與 Model Parameter |
| API key 帳號 | 發行該金鑰的廠商（Anthropic 或 OpenAI） | 金鑰本身，由 CLI 呼叫時送出，按「測試金鑰」時也會送出。見[憑證](#憑證) |
| Context7 Injection | Context7 及其 MCP Distribution／Runtime 相依套件 | 偵測到的 Library Name 與文件查詢 |
| Web Search | Search Provider | 搜尋查詢文字 |
| Git Operation 與 Issue Detection | 設定的 Git Host，透過本機 `git`、`gh` 或 `glab` CLI | Repository／Issue 資料，以及由 CLI 或 Host Account Flow 處理的憑證 |
| Update Check | dl.navide.dev；連不上時改連 GitHub Releases | 應用程式版本與一般網路 Metadata。預設開啟；見[App 會連到哪些地方](#app-會連到哪些地方怎麼關) |
| Navide Cloud 登入 | 你登入的 Navide Cloud 伺服器 | 本機主機名稱，用作裝置名稱 |
| Plugin Registry Trust Refresh | 所選的 Official Registry，或明確核准的 self-hosted Registry | 已安裝 marketplace plugin 的 namespace/name；Refresh 不會傳送 Plugin Source 或 Archive。預設開啟；可在 設定 › 系統 › 隱私與網路 關閉 |
| 匿名使用統計與當機回報 | server.navide.dev/telemetry/v1 | 預設關閉；見[匿名使用統計與當機回報](#匿名使用統計與當機回報) |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP Server | 設定的 MCP Server 與它使用的服務 | 完全取決於該 Server 的 Tool 與設定 |
| 聊天頻道 | 分格綁定的聊天平台（Telegram、Slack、Discord 等）與該聊天室的所有成員 | 對聊天室傳來訊息的回覆；鏡像詳細度高於「只回覆聊天室」時，另含本機輸入、每回合結果、委派內容與子分格。遮蔽只涵蓋該頻道自己的機器人憑證，指令或結果中的 API 金鑰等其他機密會原樣送出 |

傳送私人程式碼或受規範資料前，請先閱讀各 Provider 政策。

### 跨裝置訊息

登入 Navide 帳號並對另一台裝置上的分格發送訊息時，訊息本文在離開本機前，會
先用該裝置的公開金鑰封裝。Navide 的中繼（relay）只負責儲存與轉送，無法讀取
內容——它沒有對應的私密金鑰。

中繼*看得到*的是訊息周邊的 Metadata：發送端與接收端的裝置 id、兩端的
workspace 標籤與分格名稱、投遞狀態與時間戳記。它也保存 Session 目錄，裝置
才能因此找到彼此。

Workspace 的絕對檔案系統路徑**不會**公開。過去曾經會：Session 目錄原樣帶著
`workspacePath`，實際上就是包含你帳號名稱的完整本機路徑。現在裝置改為公佈加鹽
（salted）的摘要。鹽值每次安裝各自產生，存放在本機的憑證保險庫，絕不離開這台
機器——因此摘要足以把同一個 workspace 的分格歸在一起，中繼或其他裝置卻無法
把它還原成路徑。這裡只用不加鹽的摘要並不夠，因為路徑很短、結構又高度固定，
會被字典攻擊攻破。

Workspace 的*標籤*（資料夾的 basename）與分格名稱仍然看得到。它們是遠端
agent 必須輸入的 `<device>/<workspace>/<pane>` 位址的兩個部分，隱藏它們等於
取消以名稱進行的跨裝置定址，而不是保護它。要再縮減，需要使用者自訂的別名。

Production Git Package 透過 Host-owned argv Allowlist 在本機執行 `git`、`gh`
與 `glab`。Navide 不會代理這些服務，也不會將 Repository 上傳到 Navide。
當本機 CLI 執行 Remote Operation 或 Issue Query 時，GitHub 或 GitLab 仍可能
依照設定的 Remote、CLI Login 與 Provider Policy 收到資料。Git Account
Credential 保留在 Host 保護的本機 Account Store 或 CLI 自己的 Credential
Flow，不會寫入 Plugin Renderer Storage。隔離的 v2 Git Renderer 只會取得非
Secret 的 Account Metadata 與 Workspace Binding State。Remote Git Operation
送往 Backend 前，才由 Host 注入綁定的 Credential。即使 Workspace 沒有綁定
Host Account，v2 仍可使用由 Host 擁有的 Interactive Credential Flow：Host
會為該次 Operation 建立不透明且綁定 Instance 的 Owner，只把 Git Prompt
轉送給發起它的 Git View，並在接受回覆前驗證 Request Ownership。輸入的
Secret 只在這次 Exchange 中暫存，絕不保存到 Plugin Storage；來自其他 View
或其他 Workspace 的 Credential Response 會被拒絕。

只要仍有已安裝的 marketplace plugin，Navide 會在 App 啟動時及每 15
分鐘，將該 Plugin 的 namespace/name 傳送給所選的 Registry。這個 Request
用來取得已簽署的 Trust Metadata，讓 Navide 偵測遭撤銷的 Publisher 或
Package，並隔離已安裝的 Plugin。目的地由設定的 Registry URL 決定：使用
Official URL 時，會使用 App Pin 的 Official Registry；使用 self-hosted URL
時，則只使用使用者明確核准的 URL 與 Root。這個 Refresh 不會上傳 Plugin
Source、Package Archive 或 Workspace File。

Navide 會在 Plugin Installation 旁的本機資料中保留最新的已簽署 Trust
Snapshot，讓重新啟動後仍能進行檢查；Registry 自己的 Request Log 則由該
Registry 決定保存方式。在 設定 › 系統 › 隱私與網路 關掉「Navide 市集信任狀態刷新」，
或移除已安裝的 marketplace plugin，這項資料流就會停止；安裝或更新 Navide 外掛時仍會
即時檢查一次信任狀態。其他外部服務資料流仍由各自的設定控制。

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active 分格 process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## 憑證

Agent CLI 憑證保留在各 CLI 自己的設定中，API key 帳號例外，見下方說明。如果在 Navide 輸入 Cloud AI Key，Navide 會把它保存在本機，供 AI 功能（Inline 編輯、Code Review）使用。設定 Export 會遮蔽 API Key 與 Token。

**API key 帳號**（Claude Code 和 Codex）。金鑰只存在這台電腦：

| 金鑰 | 存放位置 |
|---|---|
| macOS 上的 Claude Code | 你的登入鑰匙圈裡的一個項目 |
| Linux 上的 Claude Code | Navide 資料夾裡僅限本人讀取的檔案，沒有加密，也不在鑰匙圈 |
| Windows 上的 Claude Code | 這一版不支援 |
| macOS、Linux 上的 Codex | Navide 資料夾內該帳號資料夾裡僅限本人讀取的 `auth.json`，沒有加密，也不在鑰匙圈 |
| Windows 上的 Codex | 同一個檔案，以你的 Windows 帳號用 DPAPI 加密 |
| Codex 帳號使用中時 | 同時也在 Codex 自己的 `auth.json`，僅限本人讀取、沒有加密，Codex 從這裡讀取 |

Navide 的本機帳號紀錄只有名稱、金鑰最後四碼、每月預算備註和自動切換設定，沒有金鑰本身。

金鑰只會送到一個地方，就是發行它的廠商：

- CLI 每次呼叫時送出，對象是 CLI 設定的位址。預設是 Claude Code 送到 Anthropic、Codex 送到 OpenAI。Claude API key 帳號的資料夾會複製一份你的 Claude `settings.json`，所以你在那裡設定的其他端點也會收到金鑰。
- **測試金鑰**會向 `api.anthropic.com` 或 `api.openai.com` 送一次列出模型的請求，確認廠商接受這把金鑰。只有你按下按鈕時才會送。

金鑰不經 Navide Cloud，也不在雲端同步、設定匯出、分享包或 Navide 訊息裡：沒有 MCP 工具會回傳金鑰，`cli_accounts_list` 只會標示哪些是 API key 帳號。

**分格裡的程式取得得到金鑰。**Claude 分格透過帳號資料夾裡的小程式 `navide-api-key-helper` 取得金鑰。這個小程式本身不含金鑰，但執行時會印出金鑰，所以在該分格執行的程式或 Agent 也能執行它。Codex 的 `auth.json` 則是任何以你的身分執行的程式都讀得到。不要假設金鑰對分格裡執行的東西是隱藏的。刪除帳號會把金鑰從這台電腦移除；要到廠商後台撤銷，金鑰才會失效。

**可攜憑證**（貼入的值，例如 `claude setup-token` 印出的 token）已在 Navide 0.2.32 移除。用過的裝置在第一次啟動 0.2.32 時，會清除加密存著的值、加密它的金鑰，以及舊版從雲端同步拉下來的副本；沒用過的裝置什麼都不會動。

帳號憑證與金鑰不會離開你的機器：設定 → 同步沒有「憑證與金鑰」區段，舊版留下開著的憑證開關一律視為關閉，Navide Cloud 也會拒收任何版本送來的憑證記錄。MCP 設定若你開啟同步，只同步裝了哪些 server（名稱、傳輸方式、指令、參數、網址、開關，以及環境變數與標頭的名稱）；環境變數與標頭的值，以及網址或參數裡的憑證（`user:password@` 部分、`api_key=` 查詢值、`ghp_…` 之類的 token、`--token` 後面的值）都不會離開你的機器，會以空值送出，每台機器各自填寫。會同步的部分先在你的機器加密才上傳，伺服器沒有解密金鑰。

本機檔案權限可以降低同一部電腦其他使用者意外存取的機會，但無法防範 Malware、遭入侵的使用者帳號、無限制 Agent、Backup，或具有同等權限的 Process。

## Agent 權限

除非外部 CLI 提供並啟用自己的 Sandbox，Agent 會以目前使用者的作業系統權限執行。Navide 目前尚未提供完整 Workspace Sandbox。

YOLO Mode 可能略過 CLI Confirmation 或 Sandbox 保護。只應在可信任、已使用版本控制的 Workspace 中使用，並於執行後檢查 Command 與 Diff。

## 為 Agent CLI 開啟的本機連接埠與檔案

有些 CLI 會透過終端機輸入以外的管道接收 CLI 之間的訊息。Navide 在啟動時，會給這些分格該管道所需的東西，全都在這台機器上：由 CLI 自己提供服務、僅限 loopback 的 HTTP 連接埠（`opencode`、`kilo`），或是 Navide 應用程式資料目錄中、由 CLI 監看的每分格檔案。這裡的任何東西都不會離開這台機器。

`opencode` 分格的連接埠沒有密碼，因為該 CLI 自己的介面無法對它自己的伺服器進行驗證。因此任何以你的身分執行的程序，都能操控那個分格。`kilo` 分格的連接埠則由放在其環境變數中的每分格金鑰保護。

`qwen` 分格的檔案會以明文保存傳給它的每則訊息。分格關閉時該檔案會被移除，後端若被中斷而留下檔案，下次啟動 Navide 時也會一併移除。

`claude` 分格的管道則改為該 CLI 自己設定檔中的一個 hook。它帶有 Navide 保存在應用程式資料目錄、僅限本人讀取的單一檔案中的金鑰，用來標示這個 hook 是這台機器安裝的；其他使用者讀不到，也絕不離開這台機器。

這些管道都是逐 CLI 的，可在 Settings → CLI Agents → Push channels 關閉，關閉後傳給那些分格的訊息會像以前一樣打進終端機。完整的取捨請見 [CLI 之間的訊息](inter-cli-messaging.md)。

## Context Handoff

跨 Agent Handoff 可能包含 Task Context 與先前 Stage Output。自動 Secret Scrubbing 目前還不是完整安全邊界。不要把憑證放進 Prompt、Generated Plan、Log，或可能交給其他 Agent 的檔案。

## 移除本機資料

停止所有 Active Session 後，可以從 Workspace 的 `.agent-team/` 目錄移除私有專案智慧。刪除它可能會移除 Resumability、Run History、Attribution 與累積 Context，但不會刪除原始碼 Repository。整個應用程式的設定與歷史位於 Navide Application Data Directory。刪除前請備份需要保留的設定。

回報 Vulnerability 請依照英文版 [Security Policy](../../SECURITY.md) 私下進行。

## Token Monitor local records

Token Monitor reads local Claude transcripts to summarize turn timestamps, session identifiers, models, and token counts. Its in-memory cache contains these summaries rather than prompt or response text. Local transcript records are not assigned to the current account because their account ownership cannot be verified.

Successful observations from the existing Claude quota polling service are saved in the application data directory as `claude-quota-history.sqlite3`. Records contain an account-slot identifier, observation time, plan type, quota percentages, and reset-window metadata; they contain no credentials or conversation text. Recording prunes observations older than 180 days and limits the database to 50,000 samples. This history is local to this installation and is not uploaded by Token Monitor. Opening or refreshing the monitor adds no external API or CLI requests; the existing usage service retains its own polling behavior.

### 透過 MCP 安裝 Skills

準備 GitHub public skill 時，Navide 將 repository、ref 與一般連線 metadata 傳給 `api.github.com`，再從 `codeload.github.com` 下載解析後的確切 commit archive。來源可用 `owner/repo` 或 HTTPS `github.com/owner/repo` URL；私人 repository、任意下載 URL 與 redirect 會拒絕。取得時不加入 GitHub 授權憑證、不上傳本機 skill 內容；系統 proxy 設定仍可能生效。本機套件準備只讀取指定 skill 目錄，不發 GitHub 請求。

準備好的 bytes 保存在 backend 記憶體，15 分鐘後或重啟時失效，同時最多 8 份有效套件，另在記憶體保留最多 8 份輕量完成重試收據。安裝使用已檢視的快照，不重讀來源，寫入既有共用 Skills 根目錄，且不執行腳本或 plugin hooks。收據仍保留時，重試只回傳原結果而不再寫入；它沿用原 preview 到期時間，也可能提早被淘汰。到期或淘汰後重送回傳 missing/expired，不重新安裝。Inspect／prepare 會把 skill 文字、檔案資訊與來源路徑回傳給請求的 coding agent，其模型供應商可能依 CLI 自身資料政策接收這些結果；套件中應避免放入秘密資料。

開啟 Skills sync 時，符合限制的安裝內容與投遞設定可透過既有流程傳到配對裝置。選定套件與 Skills 內容 export 使用相同限制：64 檔、每檔 256 KiB、總量 512 KiB；符合限制不保證同步已完成。後端產生的來源、digest 與時間紀錄存於本機 Navide marker，編輯與重啟後保留，但不進入 export／Skills sync。

### 透過 MCP 查詢 Navide 市集

`marketplace_search` 與 `marketplace_detail` 會讓 Navide App 向設定的 Registry 送出和 Navide 市集頁面相同的請求：搜尋文字、分類與頁數，或套件名稱。`plugins_list_installed` 不對外送出任何東西，只讀取本機的清單。三者都把結果（公開的上架資料，以及已安裝 Navide 外掛的 id、版本與狀態）回傳給發出請求的 coding agent，其設定的模型供應商可能依該 CLI 自己的資料政策收到這些內容。

### 透過 MCP 對 Navide 市集提出請求

使用 `marketplace_request_install`、`_update`、`_rollback` 時，Navide 應用程式會用和 `marketplace_detail` 相同的方式查詢套件；所有請求工具都會讀取本機的已安裝清單。請求連同提出請求的分格名稱、workspace 和 agent 寫的理由，會留在後端記憶體中，直到被決定或過期，並在 Navide 視窗顯示給使用者。`plugins_disable` 與 `plugins_enable` 不會對外送出任何資料。每一次請求、決定、停用和啟用都會記在本機的 navide.db（`plugin_agent_actions`：外掛、動作、呼叫端類型、分格 id、分格名稱、workspace、結果），保留 30 天，之後只留最新的 10,000 筆。
