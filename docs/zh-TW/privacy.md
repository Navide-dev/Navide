# 隱私與資料流

[English](../en-US/privacy.md) | 繁體中文 | [日本語](../ja-JP/privacy.md) | [文件中心](README.md)

〔2026-12-30〕更正：本頁原本寫設定 Export 會遮蔽 API Key 與 Token。實際上會遮住的是常見寫法，不是每一種都認得出來。如果你分享過匯出的檔案，請檢查裡面有沒有金鑰或 Token。

Navide 採用 **Local-first**，但不代表所有情況都完全離線。Electron 應用程式、Python Backend、Terminal Session、私有專案智慧、Workspace 狀態與調度邏輯都在你的機器上執行；當你啟用或使用外部服務時，資料可能離開裝置。

## Navide 保存在本機的資料

依照啟用功能，Navide 會儲存：

- `<workspace>/.agent-team/` 中的個人私有專案智慧與 Run Artifact
- 應用程式資料目錄中的 Role、Pipeline、Recent Workspace、UI Setting 與 Analyzer Setting
- 應用程式資料目錄中的 Host 管理 Plugin Storage Partition；它們依驗證過的 Plugin／Package 及（Workspace Scope）驗證過的 Workspace 分隔，不會傳送給 Navide 或 Plugin Registry
- 從本機 CLI Log 衍生的 Token Attribution 與 Deduplication Metadata
- 本機 `navide.db` 裡的第三方 Navide 外掛活動紀錄（`plugin_activity`）：哪個外掛、哪個 `namespace.method`、時間、workspace、被允許／拒絕／失敗、workspace 內的相對路徑（workspace 外的路徑只記 `<outside-workspace>`，不存檔案內容），shell 呼叫只記執行檔與子指令。明細保留 7 天，之後只留每日計數 90 天。內建的 Plans、Git、Mini-IDE 不記錄。這些資料不會送出這台電腦
- 本機 `navide.db` 裡，分格離線時聊天室訊息的預覽（`channels.wake_kept`，重啟後改存 `channels.wake_lost`）：綁定的聊天室在分格不在線上時傳來的每則訊息，前 40 個字，用來告訴聊天室哪幾則沒有送進去。照原樣存放、不做遮罩，所以訊息開頭若是機密也會一併存下。訊息送進分格或聊天室已被告知後刪除；聊天室解除綁定或 bot 被移除時也會刪除；bot 停用期間會保留到它再次啟動。告訴聊天室時，預覽會送回那個聊天室
- 如果你在 Navide 0.1.70 或更早的版本輸入過 Cloud AI 的 API Key，這些金鑰可能還留在這台電腦上。App 已經不再使用它們，App 裡也沒有刪除它們的按鈕。不需要的金鑰，請到供應商的後台撤銷
- API key 帳號：金鑰本身，以及每個帳號的本機紀錄（帳號名稱、金鑰末四碼、每月預算備註與自動切換的選擇）。各金鑰存放在哪裡，見[憑證](#憑證)
- 應用程式資料夾中 `workbench.json` 裡的動作按鈕，以及你接受過的 Repository `.navide/workbench.json` 版本。兩者都不會寫入 Repository

Navide 預設不收集任何使用情形，也不要求建立 Navide 帳號。匿名使用統計與當機回報只在開關打開後才會送出，見[匿名使用統計與當機回報](#匿名使用統計與當機回報)。

移除 Navide 外掛時，它存在這台電腦上的資料會刪除；外掛後端的資料和金鑰，你可以選擇保留，
重新安裝時再用。內建的外掛只能停用，資料會保留。升級時會保留上一版的資料，用來退回舊版。

## 私有專案智慧

`.agent-team/` 屬於本機 Workspace 的個別使用者。它排除於 Git，也不是用來同步人類團隊狀態。內容可能包含私人 Prompt、Task Context、Session Identifier、Agent Output、Run Event、Handoff、Token Summary 與未來的 Coordination Metadata。

不要從 `.gitignore` 移除 `.agent-team/`，也不要將它作為刻意撰寫專案文件的替代品。如果必須分享 Artifact，請只檢查並 Export 必要的 Specification、Decision、Report、Patch 或 Evidence。

未來的可攜功能應使用具有 Redaction 與 Selection Control 的明確本機 Export／Import。Navide 不應在沒有告知你的情況下，把私有專案智慧轉換成雲端或 Repository 狀態。

## App 會連到哪些地方、怎麼關

| 連線 | 目的地 | 什麼時候 | 怎麼關 |
|---|---|---|---|
| 更新檢查 | dl.navide.dev；連不上時改連 GitHub | 預設開啟 | 「自動檢查更新」，在 設定 › 系統 › 更新 或 設定 › 系統 › 隱私與網路 |
| Navide 市集信任狀態刷新 | server.navide.dev/registry，或你核准的 self-hosted Registry | App 啟動時及每 15 分鐘，沒有安裝市集外掛時也會；預設開啟 | 設定 › 系統 › 隱私與網路 的「Navide 市集信任狀態刷新」。關掉後，安裝或更新 Navide 外掛時仍會即時檢查一次信任狀態，打開設定時也仍會連線 |
| Navide Cloud 連線 | 你登入的 Navide Cloud 伺服器 | 只在你註冊、登入時，以及登入後。註冊和登入時送出電子郵件和密碼，註冊時也送出顯示名稱。連線時送出 App 版本、裝置名稱與裝置 ID，以及開著的分格的名稱、狀態等資料，伺服器也看得到你的 IP 位址。見[跨裝置訊息](#跨裝置訊息) | 登出即停止 |
| 市集開發者帳號同步 | server.navide.dev/registry，或你核准的 self-hosted Registry | 只在你登入 Navide Cloud 後；App 開啟後和每 5 分鐘檢查一次，權杖沒有或快到期時才連線，送出能證明是哪個帳號的資料 | 登出 Navide Cloud。「Navide 市集信任狀態刷新」的開關不影響這項 |
| MCP `context7` | npm 套件來源，以及 Context7 使用的服務 | 預設啟用。App 啟動時，以及 MCP 設定變更後，Navide 會執行 `npx -y @upstash/context7-mcp`；套件不在這台電腦時，會先下載再執行。電腦沒有 Node.js 時不會啟動 | 設定 › Agent 資產 › MCP，點開 `context7`，關掉「已啟用」 |
| 你自己按下的操作 | Navide 市集搜尋、分享連結、Skills 安裝 | 只在你按下時 | 不需要 |
| 匿名使用統計與當機回報 | server.navide.dev/telemetry/v1 | 預設關閉；打開後才送 | 設定 › 系統 › 隱私與網路 的「匿名使用統計」與「當機回報」 |

## 匿名使用統計與當機回報

使用統計和當機回報預設關閉。目前我們的伺服器還沒有啟用接收。0.2.60 起，啟用接收前 App 不會送出，之後也不會補送這段期間的內容。0.2.59 在你打開開關後會嘗試傳送，但伺服器不會接收，也不會保存內容；沒送出的內容會留在你的電腦裡，App 之後會再嘗試傳送。

第一次啟動不會詢問：設定 › 系統 › 隱私與網路 的「分享給 Navide（預設關閉）」裡的兩個開關，預設都是關閉。Guard 關閉時，Agent 和你允許連進來的外部程式也可以直接打開，打開後會通知你。

- **匿名使用統計**，每週一次：功能使用次數、各種 CLI 的呼叫次數、用過的分格數，以及分成四組的錯誤次數，數字都以區間表示；另含 App 版本、更新頻道、作業系統與架構。
- **當機回報**，當機後下一次啟動時：當機種類、原因、結束代碼、固定的錯誤代碼、App 版本、作業系統、架構與次數。

不會送出：任何內容、prompt 或回覆、檔案內容、路徑、repo／工作區／分格名稱、Navide 外掛名稱、帳號、email、主機名稱、裝置識別碼、金鑰或 token、錯誤訊息原文、stack、minidump。

傳送時會附上安裝 ID，用來辨認要刪除哪些資料。

你在設定頁打開匿名使用統計前，Navide 會先顯示將要送出的確切內容，和實際送出的逐位元組相同；打開當機回報前，顯示的是範例。在設定頁要按「同意並開啟」才會開啟；由 Agent 或外部程式打開時，不會先顯示內容。之後隨時可以按「預覽內容」再看一次，沒有待送的當機回報時顯示範例。目前還沒有啟用接收，所以伺服器上沒有這些資料。在 App 關閉使用統計或當機回報時選「一併刪除」，也會刪掉這台電腦上還沒送出的統計和當機回報。使用統計如果還開著，之後會再產生新的。

資料只透過 HTTPS 送到 `https://server.navide.dev/telemetry/v1`，不經過 CDN。伺服器的負載平衡器不保留存取紀錄。
<!-- TODO(q27): IP retention pending infra/log review -->

Navide 手機 App 不送任何統計。

## 可能對外通訊的功能

| 功能 | 可能接收者 | 涉及資料 |
|---|---|---|
| Coding Agent CLI | CLI 供應商或設定的模型 Provider | Prompt、選取的 Context、Tool Result 與供應商定義的 Telemetry |
| API key 帳號 | CLI 設定的服務，預設是發行該金鑰的廠商 | 金鑰本身，由 CLI 呼叫時送出。Claude Code 和 Codex 的金鑰，按「測試金鑰」時也會送給 Anthropic 或 OpenAI。見[憑證](#憑證) |
| 編輯器的 AI 改寫與 AI 審查 | Claude Code 設定的服務，預設是 Anthropic；由這台電腦上的 Claude Code 送出 | 選取的程式碼與你的指示；AI 審查送出的是程式碼差異 |
| Context7 Injection | Context7 及其 MCP Distribution／Runtime 相依套件 | 偵測到的 Library Name 與文件查詢 |
| Web Search | Search Provider | 搜尋查詢文字 |
| Git Operation 與 Issue Detection | 設定的 Git Host，透過本機 `git`、`gh` 或 `glab` CLI | Repository／Issue 資料，以及由 CLI 或 Host Account Flow 處理的憑證 |
| Update Check | dl.navide.dev；連不上時改連 GitHub Releases | 應用程式版本與一般網路 Metadata。預設開啟；見[App 會連到哪些地方](#app-會連到哪些地方怎麼關) |
| Navide Cloud 登入 | 你登入的 Navide Cloud 伺服器 | 電子郵件、密碼、顯示名稱、IP 位址、本機主機名稱（用作裝置名稱），以及開著的分格的名稱、狀態等資料，見[跨裝置訊息](#跨裝置訊息) |
| Plugin Registry Trust Refresh | 所選的 Official Registry，或明確核准的 self-hosted Registry | 已安裝 marketplace plugin 的 namespace/name；Refresh 不會傳送 Plugin Source 或 Archive。預設開啟；可在 設定 › 系統 › 隱私與網路 關閉 |
| 匿名使用統計與當機回報 | server.navide.dev/telemetry/v1 | 預設關閉；見[匿名使用統計與當機回報](#匿名使用統計與當機回報) |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP Server | 設定的 MCP Server 與它使用的服務 | 完全取決於該 Server 的 Tool 與設定 |
| 聊天頻道 | 分格綁定的聊天平台（Telegram、Slack、Discord 等）與該聊天室的所有成員 | 對聊天室傳來訊息的回覆；鏡像詳細度高於「只回覆聊天室」時，另含本機輸入、每回合結果、委派內容與子分格。Guard 總開關和「遮住金鑰和密碼」都開啟時，會遮蔽常見服務的金鑰，以及網址裡的帳號密碼；不是每一種金鑰和密碼都認得出來，請不要只靠它。任一個關閉時，這些內容會照原文送出。正在使用的聊天機器人，憑證仍會遮。分格傳到聊天的檔案，內容不會遮蔽 |
| 手機 App | Navide Cloud 伺服器與你配對的手機 | 確認卡、權限提示和回覆的內容，以及電腦設定；要 Guard 總開關和「遮住金鑰和密碼」都開啟，才會先遮住認得出來的金鑰和密碼，不是每一種都認得出來。送到手機的內容會經過我們的伺服器。權限提示、提問、分格回覆、確認卡和設定不能加密就不送；電腦不接受沒有加密的手機訊息和回答。分格名稱、狀態等資料不加密，伺服器讀得到。以上是 0.2.60 起的做法；電腦還是 0.2.59 時，確認卡和設定沒有加密，伺服器讀得到，權限提示、提問和分格回覆有些情況下也讀得到 |

編輯器的 AI 補全（按下才會送）、產生提交訊息（按 ✦，或開著自動提交時自動執行）和流程的分析器，預設連到這台電腦上的 Ollama；位址改成別台時，開著的檔案內容、程式碼差異和分格的輸出會送到那台。

傳送私人程式碼或受規範資料前，請先閱讀各 Provider 政策。

### 跨裝置訊息

你登入後，傳訊息給另一台電腦的分格時，訊息內容會先加密才離開本機。
還沒拿到對方的加密金鑰時（例如對方是舊版本）不會加密，伺服器讀得到。還沒和對方的
電腦配對時，Navide 使用伺服器提供的金鑰加密；配對並核對六位數字後，就使用你
核對過的那把。還沒配對時，對方會拒收，但訊息仍會留在伺服器上一段時間。重
要的內容，請先配對再傳。如果是用 0.2.3 或更早的版本配對的，請先把兩台電腦都更新
到最新版，在兩台都連線時解除配對，再重新配對，才會這樣。Navide 不會上傳你裝置的
私鑰。伺服器上的電腦之間的訊息，會保存一段時間，被對方拒收的訊息也
一樣；對方的電腦不在線上或已不存在時，訊息不會保存在伺服器上；刪除帳號時會提早刪
除。兩台電腦上的訊息紀錄不會跟著刪。自動備份只保留一段時間。更新前另外做的備份會
留得比較久，刪除後才會消失。這些備份裡可能還有你已刪除的資料。

- 登入後，伺服器看得到開著的分格的專案資料夾名稱、分格的名稱與編號、使用的
  CLI 和狀態。
- 傳訊息時，還看得到你的帳號、兩端的電腦、專案資料夾名稱、分格的名稱與編號，訊息的
  大小、編號、簽章和時間，以及送達狀態和失敗原因。

兩台電腦配對時交換的資料，傳到伺服器的途中有加密，但我們的伺服器讀得到，包括：配對
的步驟、兩台電腦的公鑰、帳號和電腦的編號、時間、有沒有送達和失敗原因，以及確認身分用
的編號、隨機碼和簽章。裡面沒有你寫的訊息。配對完成後，用來同步資料的金鑰會另外加密再
交給你自己帳號的另一台電腦。

Workspace 的絕對檔案系統路徑**不會**公開。過去曾經會：伺服器上的分格清單原樣帶著
`workspacePath`，實際上就是包含你帳號名稱的完整本機路徑。現在裝置改為公佈加鹽
（salted）的摘要。鹽值每次安裝各自產生，存放在本機的憑證保險庫，不會送到伺服器或
其他裝置——因此摘要足以把同一個 workspace 的分格歸在一起，伺服器或其他裝置卻無法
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
Secret 只在這次 Exchange 中暫存，不會保存到 Plugin Storage；來自其他 View
或其他 Workspace 的 Credential Response 會被拒絕。

只要仍有已安裝的 marketplace plugin，Navide 會在 App 啟動時及每 15
分鐘，將該 Plugin 的 namespace/name 傳送給所選的 Registry。這個 Request
用來取得已簽署的 Trust Metadata，讓 Navide 偵測遭撤銷的 Publisher 或
Package，並隔離已安裝的 Plugin。目的地由設定的 Registry URL 決定：使用
Official URL 時，會使用 App Pin 的 Official Registry；使用 self-hosted URL
時，則只使用使用者明確核准的 URL 與 Root。這個 Refresh 不會上傳 Plugin
Source、Package Archive 或 Workspace File。

同一輪 Refresh 還會做下面的事。裝的是測試版外掛時，會確認它有沒有被收回，這個要求會帶你帳號的登入權杖。
Navide 會下載下架清單，在你的電腦上比對從檔案安裝的外掛，不會送出你裝了什麼。Navide 也會檢查 App 內建官方
外掛的新版，送出內建外掛的名稱；有新版而且權限沒有變多時會直接下載，下次開啟時換上。後面這兩件事，沒有安裝
marketplace plugin 時也會進行。

Navide 會在 Plugin Installation 旁的本機資料中保留最新的已簽署 Trust
Snapshot，讓重新啟動後仍能進行檢查；Registry 自己的 Request Log 則由該
Registry 決定保存方式。在 設定 › 系統 › 隱私與網路 關掉「Navide 市集信任狀態刷新」，
這些定期連線和背景的外掛更新提醒都會停止；安裝或更新外掛時（從檔案安裝也算），以及打開設定時，
仍會連到 Registry。其他外部服務資料流仍由各自的設定控制。

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active 分格 process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## 憑證

Agent CLI 憑證保留在各 CLI 自己的設定中，有兩種例外：在 Navide 加入或切換 CLI 帳號時，各帳號的登入憑證會存在這台電腦；API key 帳號見下方說明。設定 Export 時，常見寫法的 API Key 與 Token 會遮住，不是每一種都認得出來。分享前請先檢查檔案。

**API key 帳號**（Claude Code、Codex 和其他支援的 CLI）。金鑰存在這台電腦：

| 金鑰 | 存放位置 |
|---|---|
| macOS 上支援的 CLI | 你的登入鑰匙圈裡的一個項目 |
| Linux 上的 Claude Code 和其他 CLI（Codex 除外） | Navide 資料夾裡僅限本人讀取的檔案，沒有加密，也不在鑰匙圈 |
| Windows 上支援的 CLI | Navide 資料夾裡的檔案，以你的 Windows 帳號用 DPAPI 加密 |
| Linux 上的 Codex | 系統的 Secret Service（鑰匙圈）；沒有或無法使用時，存在 Navide 資料夾裡僅限本人讀取的檔案，沒有加密 |
| Codex 帳號使用中時 | 同時也在 Codex 自己的 `auth.json`，僅限本人讀取、沒有加密，Codex 從這裡讀取 |
| 分格使用某些 CLI（例如 Codex、Pi、MiniMax Code）的金鑰時 | 可能也會寫在該分格自己的資料夾裡，僅限本人讀取、沒有加密 |

Navide 的本機帳號紀錄只有名稱、金鑰最後四碼、每月預算備註和自動切換設定，沒有金鑰本身。

金鑰由 CLI 送到它設定的服務，預設是發行金鑰的廠商：

- CLI 每次呼叫時送出，對象是 CLI 設定的位址。預設是 Claude Code 送到 Anthropic、Codex 送到 OpenAI，其他 CLI 送到它自己的服務或你選的供應商。Claude API key 帳號的資料夾會複製一份你的 Claude `settings.json`，所以你在那裡設定的其他端點也會收到金鑰。
- **測試金鑰**會向 `api.anthropic.com` 或 `api.openai.com` 送一次列出模型的請求，確認廠商接受這把金鑰。只有你按下按鈕時才會送。其他 CLI 的金鑰不會送出測試。

現在的版本不會把存著的金鑰放進雲端同步、設定匯出、分享包或 Navide 訊息，存著的金鑰也不經 Navide Cloud：沒有 MCP 工具會回傳金鑰，`cli_accounts_list` 只會標示哪些是 API key 帳號。

**分格裡的程式取得得到金鑰。**Claude 分格透過帳號資料夾裡的小程式 `navide-api-key-helper` 取得金鑰。這個小程式本身不含金鑰，但執行時會印出金鑰，所以在該分格執行的程式或 Agent 也能執行它。Codex 的 `auth.json` 則是任何以你的身分執行的程式都讀得到。其他 CLI 的金鑰大多放在分格的環境變數裡，以你的身分執行的其他程式也讀得到。不要假設金鑰對分格裡執行的東西是隱藏的。刪除帳號會把金鑰從這台電腦移除；要到廠商後台撤銷，金鑰才會失效。

**可攜憑證**（貼入的值，例如 `claude setup-token` 印出的 token）已在 Navide 0.2.32 移除。用過的裝置在第一次啟動 0.2.32 時，會清除加密存著的值、加密它的金鑰，以及舊版從雲端同步拉下來的副本；沒用過的裝置什麼都不會動。

現在的版本不會把存著的 CLI 帳號登入憑證和金鑰上傳到 Navide 的伺服器。寫進對話、技能、提示詞，或 MCP 參數、網址裡的金鑰，會跟著那份內容走。設定 → 同步沒有「憑證與金鑰」區段，舊版留下開著的憑證開關視為關閉，Navide Cloud 也會拒收任何版本送來的憑證記錄。MCP 設定若你開啟同步，只同步裝了哪些 server（名稱、傳輸方式、指令、參數、網址、開關，以及環境變數與標頭的名稱）；環境變數與標頭的值不會同步。網址裡的 `user:password@` 和 `?api_key=`，參數裡的 `ghp_…` 和 `--token` 後面的值，會先清空再同步。指令和網址路徑裡的不會清空。清空後仍可能含有金鑰的 MCP 和提示詞，要你確認才同步。不是每一種都認得出來，沒認出來的會加密後同步；請把金鑰填在環境變數或標頭。每台機器各自填寫。會同步的部分先在你的機器加密才上傳。但項目的名稱、類別、時間和來源電腦沒有加密，伺服器讀得到。

本機檔案權限可以降低同一部電腦其他使用者意外存取的機會，但無法防範 Malware、遭入侵的使用者帳號、無限制 Agent、Backup，或具有同等權限的 Process。

## Agent 權限

除非外部 CLI 提供並啟用自己的 Sandbox，Agent 會以目前使用者的作業系統權限執行。Navide 目前尚未提供完整 Workspace Sandbox。

YOLO Mode 可能略過 CLI Confirmation 或 Sandbox 保護。只應在可信任、已使用版本控制的 Workspace 中使用，並於執行後檢查 Command 與 Diff。

## 為 Agent CLI 開啟的本機連接埠與檔案

有些 CLI 會透過終端機輸入以外的管道接收 CLI 之間的訊息。Navide 在啟動時，會給這些分格該管道所需的東西，全都在這台機器上：由 CLI 自己提供服務、僅限 loopback 的 HTTP 連接埠（`opencode`、`kilo`），或是 Navide 應用程式資料目錄中、由 CLI 監看的每分格檔案。CLI 收到訊息後，會和你輸入的內容一樣，送給它的供應商或你設定的模型服務。

`opencode` 分格的連接埠沒有密碼，因為該 CLI 自己的介面無法對它自己的伺服器進行驗證。因此任何以你的身分執行的程序，都能操控那個分格。`kilo` 分格的連接埠則由放在其環境變數中的每分格金鑰保護。

`qwen` 分格的檔案會以明文保存傳給它的每則訊息。分格關閉時該檔案會被移除，後端若被中斷而留下檔案，下次啟動 Navide 時也會一併移除。

`claude` 分格的管道則改為該 CLI 自己設定檔中的一個 hook。它帶有 Navide 保存在應用程式資料目錄、僅限本人讀取的單一檔案中的金鑰，用來標示這個 hook 是這台機器安裝的；其他使用者讀不到，Navide 也不會把它上傳到伺服器。

這些管道都是逐 CLI 的，可在 Settings → CLI Agents → Push channels 關閉，關閉後傳給那些分格的訊息會像以前一樣打進終端機。完整的取捨請見 [CLI 之間的訊息](inter-cli-messaging.md)。

## Context Handoff

跨 Agent Handoff 可能包含 Task Context 與先前 Stage Output。自動 Secret Scrubbing 目前還不是完整安全邊界。不要把憑證放進 Prompt、Generated Plan、Log，或可能交給其他 Agent 的檔案。

## 移除本機資料

停止所有 Active Session 後，可以從 Workspace 的 `.agent-team/` 目錄移除私有專案智慧。刪除它可能會移除 Resumability、Run History、Attribution 與累積 Context，但不會刪除原始碼 Repository。整個應用程式的設定與歷史位於 Navide Application Data Directory。刪除前請備份需要保留的設定。

## 查詢、更正或刪除你的資料

想查詢、更正或刪除你的資料，請寄信到 navide.dev@gmail.com。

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
