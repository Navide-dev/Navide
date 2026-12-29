# 外部 MCP 制御

[English](../en-US/external-mcp-control.md) | [繁體中文](../zh-TW/external-mcp-control.md) | 日本語 | [ドキュメント](README.md)

Navide は MCP（Model Context Protocol）Endpoint `/plan-mcp` を公開しており、
Navide の Pane で動作する CLI Agent はこれを自動的に使用します。同じ Endpoint
は Navide 自身の Process Tree の外にある Client — Script、別の場所で動作する
AI Agent、あるいは MCP に対応した任意の Tool — にも開放でき、動作中の Navide
ウィンドウを操作させられます。Pane を開く、UI Action を呼び出す、別の Agent の
会話 Log を読む、Plan Document を管理する、といった操作です。

これは既定では無効です。有効にするということは、**この Mac 上で動作するあらゆる
Process が Navide を制御できる**ということです。有効化する前に
[セキュリティモデル](#セキュリティモデル)を参照してください。

すべての Pane がすでに自動的に得ている二つの方向（Navide が自身の CLI Agent に
Tool を渡す方向と、Pipeline 実行中に Navide が外部の Documentation MCP Server を
利用する方向）については、App 内の Settings → MCP にある「說明」タブ
（[`McpHelp.vue`](../../src/renderer/src/components/McpHelp.vue)）を参照して
ください。本ドキュメントが扱うのは三つ目、Opt-in の方向 — 外部 Client が Navide
を制御する方向です。

## 接続

1. **Settings → MCP → External access** を開き、**Allow external MCP clients**
   を有効にします。
2. **Connection URL** をコピーします。形式は次のとおりです。

   ```text
   http://127.0.0.1:<port>/plan-mcp?client=external&t=<token>
   ```

   `<port>` は Backend の現在の Port であり（起動時に動的に選ばれるため、再起動
   をまたぐと URL が変わります。Navide を再起動したらコピーし直してください）、
   `<token>` は外部の呼び出し元だけに Scope された Bearer Secret です。
3. MCP Client を **streamable HTTP** でその URL に向けます。それ以上の Handshake
   や登録は不要です。すべての Tool 呼び出しは URL の Query String にある Token で
   認証されます。
4. 同じパネルの **Regenerate token** は古い Token を即座に無効化し、新しい Token
   を発行します。URL が漏洩した可能性がある場合に使用してください。

この Endpoint が受け付ける呼び出し元の Credential は三種類だけです。Pane 自身の
Credential（Navide が claude/codex の Pane を Spawn するときに発行）、この Backend
内部の「host」Credential（自身の CLI 配線が使用）、そして上記の外部 Credential
— これは Settings の Toggle で制御されます。外部の呼び出し元は Pane の Identity
を持たず、したがって自分の Workspace も持ちません。Pane を指定するすべての Tool
（`cli_send`、`cli_send_and_wait`、`cli_read_log`、`cli_get_status`、`cli_wait_idle`）
は、素の Pane 名
ではなく完全修飾の `<folder>/<pane>` 形式（あるいは、唯一の Pane を指名し、それ自体
がすでに完全修飾である `pane_id`）を必要とし、UI State を指定する Tool
（`ui_invoke`、`ui_snapshot`、`ui_list_actions`）や Plan Document を指定する Tool
（`plan_*`）は明示的な `workspace_path` を必要とします。Pane として動作する
呼び出し元はこれを省略でき、その場合その Pane 自身の Workspace が使われます。Pane
を持たないということは Tab Group も持たないということでもあり、host と外部の呼び出
し元による `cli_send` の `to: "group"` Broadcast は `no-group` として拒否されます。
配信先となる自分の Group もなければ、それを尋ねる Window もないからです。Pane を
個別に、あるいは `pane_id` で指定してください。

実装: [`mcp_server/server.py`](../../backend/agent_team_backend/mcp_server/server.py)
（Tool）、[`mcp_server/auth.py`](../../backend/agent_team_backend/mcp_server/auth.py)
（Credential Store、App Data Directory 配下の `plan_mcp_auth.json`）、
[`mcp_server/wiring.py`](../../backend/agent_team_backend/mcp_server/wiring.py)
（Pane/Host の配線 — 外部 Client には不要）。

## Tool カタログ

### Plan Document

| Tool | パラメータ | 動作 |
|---|---|---|
| `plan_list` | `workspace_path` | `.agent-team/plans/` 配下の Plan Document を一覧: `rel_path`、`name`、`stage`、`overview`、`todos` の要約、`mtime` |
| `plan_read` | `workspace_path`, `rel_path` | 一つの Plan の Parse 済み Meta と生の HTML を読み取り |
| `plan_create` | `workspace_path`, `name`, `overview`, `todos` | Template から Plan を作成し、Stage `draft` から開始 |
| `plan_update_stage` | `workspace_path`, `rel_path`, `stage` | Stage を設定: `draft`、`in-review`、`approved`、`in-progress`、`done`、`abandoned` |
| `plan_update_todo` | `workspace_path`, `rel_path`, `todo_id`, `status` | 一つの Todo の Status を設定: `pending`、`in-progress`、`done`、`skipped` |
| `plan_add_note` | `workspace_path`, `rel_path`, `text`, `author?`（`ai`\|`user`、既定は `ai`） | Review Note を追記 |
| `plan_add_todo` | `workspace_path`, `rel_path`, `content`, `id?`, `owner?`（`agent`\|`user`）, `status?`（既定は `pending`）, `after?` | 既存の Plan に Todo を追加（末尾、または `after` で指定した Todo の後ろ） |

ここで `workspace_path` が必須なのは、外部 Client が Pane ではないためです。Pane
の呼び出し元はこれを省略し、Tool はその Pane 自身の Workspace を使います。これは
Plan ウィンドウが Plan を解決する際の基準と同じものです。

`plan_create` は、`workspace_path` がどの Live Pane の Workspace とも一致しない
場合に `warning` フィールドを返します。File は書き込まれますが、Navide の Plan
ウィンドウはそれを見つけられません。

`plan_list` はリストを返し、MCP はリストを単一の JSON 配列ではなく**要素ごとに
一つの Content Block** として配信します。Block を連結して一度に Parse すると
`Extra data` で失敗します。各 Block を個別に Parse するか、呼び出しの
`structuredContent` を読んでください。ここにある他の Tool はすべて単一の Object
を返すため、これが問題になるのは `plan_list` だけです。

### CLI Pane — メッセージングと Spawn

これらの Tool は、Agent が裸行の `---MSG-START---` Block を出力して到達するのと
同じ配信 Queue に投入します。共有されるアドレス、Idle Gate、防護策については
[CLI 間メッセージング](inter-cli-messaging.md)を参照してください。

| Tool | パラメータ | 動作 |
|---|---|---|
| `cli_list_targets` | — | アドレス指定可能な CLI Pane を一覧: `name`、`address`、`pane_id`（すべての `ui.pane.*` アクションが取るキーであり、下の Pane 系 Tool では `address` の代わりにもなる）、`workspace_path`、`same_workspace`、`busy`、`realized`（復元用 placeholder は false: 背後で CLI が動いていないため常に busy で、誰かが開くまでメッセージは待機する — `ui.pane.open`、または `cli_send(open_target=true)`）、`hold_reason?` |
| `cli_whoami` | — | **CLI Pane 専用。** 自分自身の識別情報を、名簿が他 Pane を記述するのと同じ形で返します: `{ok, caller, name, address, pane_id, workspace_path, agent_key, busy, offline, realized, delegation_hint, hold_reason?, surface?, window_kind?, spawned_by?, waiting_on_me?}`。`delegation_hint` は委譲ルール（下の `cli_open_agent` を参照）を、server instructions を読んでいない Pane のために再掲します。`pane_id` は全ての `ui.pane.*` が受け付ける唯一のキーであり、Pane が自分自身を操作するための前提です。`spawned_by` は自分を開いた Pane（閉じた後は `{pane_id, gone: true}`）|
| `cli_send` | `to`（Pane のアドレス、または Broadcast を表す `"group"`）, `text`, `wait_for_delivery_s=0`（上限 120）, `pane_id?`, `reply_to?` | 別の Pane が Idle になった時点で指示を配信（Busy なら Queue に保留）。`msg_key` を返し、待機を指定した場合はその結末も返す。プレーンな Terminal Pane（`agent_key: "terminal"`）宛てのテキストはそのまま打ち込まれ、**ユーザーの権限でシェルコマンドとして実行される**。`"group"` は Terminal を飛ばし、Terminal はチャットチャネルからの内容を拒否する — [プレーンな Terminal Pane](inter-cli-messaging.md#プレーンな-terminal-pane) を参照 |
| `cli_check_message` | `msg_key` | 一つの `cli_send` の結末: `{status, target, age_seconds, reason?, settled_after_s?, hold?, held_for_s?, stale?}` |
| `cli_cancel_message` | `msg_key` | 送信済みでまだ入っていないメッセージを取り消します。判断するのは受信側 Queue を持つウィンドウです。まだ待機中なら破棄して status は `cancelled` に、配信が始まっていれば取り消しは無視され、確定した status が返ります。取り消しは失敗ではなく、通知も書き戻されません。`{ok, msg_key, status, reason?}` を返します |
| `cli_inbox_summary` | — | 自分の送信のうち滞留中または失敗しているもの: `{count, messages: [{msg_key, target, status, age_seconds, stale?, reason?, hold?, held_for_s?, excerpt}]}` |
| `cli_pending_incoming` | `limit=20`（上限 200） | **CLI Pane 専用。** *自分宛*に Queue され、まだ入っていないもの: `{count, messages: [{uid, sender, status, age_seconds, kind?, excerpt, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}]}` |
| `cli_read_incoming` | `uid=""`, `limit=5`（上限 20）, `include_delivered=false`, `peek=false` | **CLI Pane 専用。** 自分宛メッセージの全文（`cli_pending_incoming` は空白を潰した 200 文字のみ）: `{count, messages: [{uid, sender, status, kind?, content, age_seconds, consumed, correlation_id?, in_reply_to?, hold?, held_for_s?, stale?}], note?}`。**既定では読むと消費されます**——読んだメッセージはその後 Pane に入力されません。`peek: true` は消費せずに読みます。消費は予約してから解放する二段階で、解放が失われた場合メッセージは Queue に戻り二度届くことがあります。`consumed` はメッセージごとに返され、消費されなかった理由は `note` に入ります |
| `cli_send_and_wait` | `to`, `text`, `timeout_s=60`（上限 120）, `pane_id?` | `cli_send` に加えてその Turn の完了まで待機。`cli_wait_idle` の結果に `{ok, target, msg_key}` を付けて返す  **リモート Pane**: 送信と配信 gate はローカルと同じ（`rejected` は `failed` と区別されたまま）。待機の半分は名簿バッジを使い、弱点は `cli_wait_idle` と同じです。 |
| `cli_open_agent` | `agent`, `name`, `task`, `workspace_path`（Pane 以外の呼び出し元では必須）, `model`, `effort`, `pane_id?`, `session_id?`, `run_group_id?`, `account?` | Task 付きで新しい CLI Pane を Spawn。`{ok, name, address, pane_id}` を返し、Spawn が Advisory の閾値を越えた場合は `advisories` も返す。**`account`** は Pane が動くアカウントで、既定は呼び出し元と同じ（`"inherit"`）です。claude アカウント専用フォルダ内で動く呼び出し元（📌 で固定した Pane）なら子も同じフォルダで開き、それ以外はこれまでどおりライブのログインで開きます。`"active"` は従来の動作、アカウント id はそのアカウントのフォルダで claude Pane を開き、`unknown-profile`・`vendor-mismatch`・`unsupported`（他の CLI や組み込みの Default）・`needs-user`（フォルダ内で未サインイン）で拒否されます。ライブのログインを切り替えたり他の Pane を動かしたりはしません。アカウントを指定したか使った場合は `account: {mode, profile_id, runs_on, fixed}` が付きます。**委譲ルール**（server instructions にも同じ一文があります）: ファイルを編集する、数分以上かかる、あるいはユーザーが途中で見たり中断したり引き継いだりしたくなる作業は、ここで開いた Pane に渡します — Agent 自身の subagent 機構（Claude Code の `Agent`／`Task` ツール）にではなく。Pane は Navide 上で見え、実行中に開け、呼び出し元の Session より長く生きます。subagent は要約を一つ返すだけのブラックボックスです。結果が一段落で済む短い読み取り専用の調査には、引き続き subagent が適しています。`model` と `effort` は任意で、その CLI が受け付けない場合は無視せず「拒否」するため、Pane が別のモデルで静かに起動することはない。多くの CLI は model を受け付けるが、独立した effort を受け付けるものは少なく、残りは effort を model id に埋め込む（`gpt-5.3-codex-high`）。model id は検証しない（リリースごとに変わるため）が、effort はその CLI の語彙と照合する。**`agent: "terminal"`** はプレーンなログインシェルの Pane を開く。`task` は省略可能で、プロンプトが出たあとに一度だけ打ち込まれるコマンドライン（後ろには何も付け足さない。シェルは報告できないため報告の指示もない）。`model`、`effort`、`session_id` は拒否される。再入力はしないので、確認できなかった Kickoff は `unverified` を返す。再送すればコマンドがもう一度実行されるため、再送前に `cli_read_log` を読むこと `account` に API キーアカウント（`authKind: "api-key"`）を指定できるのは、ユーザーが「エージェントがこのキーでペインを開くことを許可」をオンにしていて、その CLI が 1 つのペインだけでキーを使える場合だけです。それ以外は `unsupported` で拒否されます。`account` を指定しない場合、Claude のペインはユーザーが新しいペインに設定した API キーの既定に従い、子ペインも同じです。そのキーが Agent に許可されていないときは、ペインを開きません（`agents-not-allowed`）。 |
| `cli_close_agent` | `target`, `pane_id?` | Pane を閉じる — `cli_open_agent` のもう半分です。**これは相手の作業を終わらせます**: Pane と PTY が消え、走っていた Turn もろとも死に、その Pane 宛に Queue されていたものは配信されません。取り消しは効きません — 閉じた Pane の Session は待避ではなく消滅です。先に `cli_get_status` を見て、作業中の Pane は閉じないでください。`cli_interrupt` はより穏当な段（割り込みキーを押すだけで Pane は開いたまま）、`cli_send` はさらに穏当（Turn の完了を待つ）です。`{ok, target, name, closed, advisories?}` を返します。`advisories` は閉じたことの代償のうち他の誰も報告しないもの — Pane が Turn の途中だった、メッセージが Queue に残っていた、子 Pane が孤児になった — で、Kill の後では知りようがないため事前に集めます。このマシン上の Pane のみ: `<device>/<workspace>/<pane>` 形式のアドレスは `close-local-only` で失敗します。これはアドレスの誤りではなく、この Tool の限界です |
| `cli_reclaim_agent` | `target`, `pane_id?` | 作業を終えた Pane を回収する — `cli_close_agent` の取り消し可能な版です。CLI プロセスは終了し、Pane は会話を保ったままクリックで再開できるカードとして残ります。ステータスバーの「今すぐ回収」（`ui.pane.reclaim`）を、`cli_send` と同じアドレスで指定した 1 つの Pane に対して、その Pane を持つウィンドウで実行します。ステータスバーのガードが適用され、ビジー・フォーカス中・再開不可の Pane、未送信の入力やキュー中のメッセージがある Pane は拒否されます。`{ok, target, name, reclaimed}` を返し、拒否時は `ok: false`、`reclaimed: false`、ガードの `reason`、`error_code` `reclaim-refused` です。このマシン上の Pane のみ（`reclaim-local-only`）、自分自身は不可（`self-reclaim`）。v0.2.16 より古いウィンドウは `reclaim-unsupported` を返します — `cli_close_agent` で代用せず、アプリを更新してください |
| `cli_rename_pane` | `target`, `new_name`, `pane_id?` | CLI Pane の名前を変更します（0.2.40）。タイトルとメッセージのアドレスの両方が変わり、タイトルを手で編集するときと同じ検証と書き込み経路を通るので、`cli_list_targets`、`cli_send`、`cli_get_status`、`cli_list_sessions` の `pane_name` もすぐ新しい名前になります。他の Pane が使っている名前は拒否（`name-taken`）、空や複数行の名前も拒否（`invalid-name`）。Pane からの呼び出しのみで、変更できるのは自分自身と、同じワークスペースで自分が（直接、または自分が開いた Pane を通じて）開いた Pane だけです。判定は Pane を開いた時点で固定される `opened_by` で行い、`cli_place_pane` で自分の下に移しても権限は得られません（`rename-not-permitted`）。CLI Pane と復元プレースホルダーのみ（それ以外は `not-cli-pane`）、このマシン上の Pane のみ（`rename-local-only`）。旧名を指すスケジュールは書き換えず `warnings` に挙げます。`{ok, old_name, new_name, pane_id, address, warnings?}` を返します。`ui_invoke` は `ui.pane.rename` を `ui_dedicated_tool` で拒否します |
| `cli_set_model` | `target`、`model`、`effort?`、`pane_id?` | 実行中の CLI Pane のモデルを切り替えます（0.2.40）。Claude は `/model` のメニューを開き、そのモデルの行に移動して `s` を押し、このセッションだけを切り替えます（`method: "picker"`）。Codex には `/model <id>` をそのまま入力し、こちらもこのセッションだけに効きます（`method: "slash"`）。`--model` を受け付けるその他の CLI と `effort` を指定した場合は、会話を再開しながら新しいモデルで再起動します（`method: "restart"`、`pane_id` が変わります）。メニューで切り替えられない Claude の切り替えも再起動になり、`fallback` に理由が入ります。アイドル中の Pane のみ（それ以外は `hold` 付きの `pane-busy`）。自分の Pane（`self-set-model`）、ターミナル、ACP、サインイン Pane は拒否され、ローカル Pane のみが対象です |
| `cli_rebuild_pane` | `target` \| `pane_id` \| `pane_ids`、`filter?: {status, workspace_path?}`、`force?` | Pane ツールバーの「再構築」と同じ処理（CLI を終了し、新しい CLI で会話を再開）を、フォーカスを移さずに指定した Pane に行います（0.2.55）。`filter.status` は `error`・`exited`・`account_mismatch`（またはその配列）で、`workspace_path` を省くと自分のワークスペースが対象です。作業中・起動中・回答待ちの Pane は拒否されます（`pane-busy`、`pane-awaiting`）。`force` を付けると強制し、Guard の監査ログに記録されます。自分の Pane（`self-rebuild`）、プレースホルダー、別デバイスの Pane は拒否されます。1 つなら `{ok, target, pane_id, rebuilt, new_pane_id, resumed_session_id, reason}`、まとめて指定したときは Pane ごとの行を持つ `{ok, rebuilt, results: [...]}` を返します。アカウントが違う Pane は再構築せず、CLI 自身のアカウント確認画面で解決し、`mode` を返します（`copied`：同じ Pane で新しいセッション、`original-account`：起動時のアカウントで開き直し）。自動のアカウント切り替えの約 45 秒後、まだこれらの状態にある Pane は自動で 1 回再構築され、結果は切り替えの incident（`readiness`）に記録されます |
| `cli_rescue_scan` | `workspace_path?` | 健康チェック（0.2.55）：全ウィンドウ・全ワークスペースで止まっている CLI の Pane を一覧にします。`problems`（Pane が作業中に見えても CLI が消えていれば `exited`、`account-dialog`、`login-expired`、`update-prompt`、`trust-folder`、`limit-menu`、`quota`、`hung-busy`、`queue-stuck`、`still-starting`）、復帰でできること（`remedies`）、ユーザーにしか決められないこと（`needs_user`）、作業を報告したあと CLI が終了した Pane の `suggest_close`、`missed_messages` を返します。指揮とチャットに紐づく Pane が先頭です。`recent_rescues` は最近の対応です。プレースホルダーは載りません |
| `cli_rescue_pane` | `target` \| `pane_id` | 止まった Pane を 1 つ復帰させます（0.2.55）。終了またはハングした CLI は同じ Pane で元の会話を再開し、アカウント確認画面は意味で回答し、更新メニューと自分のフォルダの信頼確認には CLI 自身のキーを送ります。再開した Pane には続行を依頼し、届かなかったメッセージを重複を除いた 1 つの一覧で渡します（古いものは「古い可能性あり」と表示）。ユーザーにしか決められないことと完了済みの Pane は回答のみで操作しません。自分の Pane（`self-rescue`）、プレースホルダー、別デバイスの Pane は拒否されます。`{ok, target, pane_id, rescued, new_pane_id, done, problems, needs_user, suggest_close, missed_sent, reason}` を返します。Navide は 30 秒ごとに自動でも行い（設定キー `agentTeam.paneRescue.auto`、既定でオン）、30 分に 2 回失敗すると止めて、Pane の指揮と紐づくチャットに知らせます |
| `cli_set_cli` | `target` \| `pane_id`、`agent_key`、`account?`、`handoff?`、`ask_old?` | 実行中の Pane をその場で別の CLI に切り替えます（例：Claude Code から Codex）。位置・名前・役割・チャット連携・スケジュール・待機中のメッセージはそのままで、古い Pane id でも届きます（0.2.55）。新しい CLI は既定のモデルで新しい会話を始め、最初のメッセージとして引き継ぎを受け取ります：直近のやり取り、触れたファイル、未返信のメッセージ、指揮の場合は身元・職務・メモリ・未完了の派遣。よくある形式の資格情報はマスクされますが、すべての種類を認識できるわけではありません。完全版は `handoff_path`（0600）にあります。`ask_old`（既定でオン）は先に古い CLI に引き継ぎを書かせ、最大 90 秒待ちます。まだ回答中なら、さらに最大 90 秒待ちます。使用上限・サインアウト・作業中のときは尋ねず、`note` が結果を示します（`written`、`quota`、`login`、`busy`、`timeout`、`no-text`、`unreachable`、`skipped`）。切り替えられるのは自分と自分が開いた Pane だけです（`set-cli-not-permitted`）。自分の切り替えはこのターンの終了後に実行され、`queued: true` を返します。ほかの Pane はアイドルである必要があります（`pane-busy`）。新しい CLI が起動しないときは古い CLI が同じ Pane で会話を再開し、`restored: true` を返します。戻り値は `{ok, target, pane_id, agent_key, handoff_path, note, commander?}` |

**Choosing a tab group when opening a pane.** `cli_open_agent` accepts optional
`run_group_id` for a fresh pane or a new pane opened with `session_id`:

- Omit it or pass `null` to preserve existing group selection rules: fresh
  panes opened by pane callers inherit the caller's group, resumed conversations
  use the existing saved-group and fallback rules, and standalone callers retain
  their existing defaults.
- Pass `""` to open in the manual, ungrouped tab.
- Pass an existing group ID in the target workspace to override the inherited
  or saved group. The pane's parent lineage is unchanged by this parameter.
- Invalid IDs and groups from another workspace are refused before spawning.
- An explicit group cannot be combined with `pane_id`, which reopens an existing
  pane. Use `cli_place_pane` to move that pane instead.

A successful explicit selection returns `run_group_id`; when resuming,
`restored_lineage.run_group_id` also reflects the override.

Read the current MCP tool schema before calling. Obtain IDs from
`cli_list_sessions` (`run_group_id`) for the target workspace; use a group ID
that still exists, not its display name. For example, replace the path and
group ID below with values returned for the target workspace:

```json
{
  "agent": "codex",
  "name": "Review",
  "task": "Review the change and report findings.",
  "workspace_path": "/path/to/project",
  "run_group_id": "existing-group-id"
}
```

`cli_send` は、メッセージが配信のために*受理された*時点で返り、相手の Agent が
読んだ時点ではありません。`cli_check_message` がそのループを閉じます。`status`
は `queued`（Broadcast 済みでどのウィンドウからも報告がない — Busy な Pane の
ために保留されたメッセージは、実際に注入されるまでここに留まります）、
`delivered`、`failed` のいずれかです。`failed` の場合、`reason` は受信側
ウィンドウの判定です。`rate-limit`（同じペア間で短時間にメッセージが多すぎる）、
`queue-full`（対象の保留メッセージ Queue が上限に達している）、`inject-failed`
（Pane への打ち込みが通らなかった）、`pane-closed`（配信前に対象が消えた）、
`pane-exited`（対象 Pane の CLI が終了しており、もう戻ってくる見込みがない。Pane を
開き直してから再送する。再起動やバックエンド再起動がまだリトライしている Pane では、
メッセージは失敗にならずに待つ）、
`no-report`（試行が結果を報告しなかった）です。

`unconfirmed`（reason は `delivery-unconfirmed`）はそのどちらでもありません。
テキストと Enter は Resume した直後の CLI に送られましたが、その CLI はまだ受信を
示していません。送信は済んでおり実行中の可能性もあるため、これだけで再送しないで
ください。先に `cli_get_status` か `cli_read_log` で Pane を確認してください。
後から CLI の Transcript にメッセージが現れると、状態は `delivered` になります。

失敗は、要求がなくても送信側の Pane にも Push されます。Navide は対象と理由を
記した `[Navide MSG] delivery failed` の通知を、その Pane が Idle になった時点で、
通常のメッセージと同じ Queue と注入経路を通じて書き込みます。これは一度も Poll
しない Agent 向けの注意喚起であり、`cli_check_message` が引き続き正式な答えです。
また、この通知はアドレス指定可能ではないため、これに返信すべきものは何もありません。

**メッセージが入るまで待つ。** Poll がループを閉じるのは Poll を忘れない Agent に
対してだけで、送って先へ進む Agent は何も知ることができません。
`wait_for_delivery_s` は、その答えを同じ呼び出しの中に置く仕組みです。`cli_send` は
その秒数だけメッセージが実際に入るのを待ち、同じ結果の中で何が起きたかを報告します。

| 結末 | 返るもの |
|---|---|
| 入った | `status: "delivered"`、`settled_after_s` |
| ウィンドウが拒否した | `status: "failed"`（別の Machine からの場合は `"rejected"`）、`reason` |
| 時間切れの時点でまだ待機中 | `status: "queued"`、`waited_s`。受信側ウィンドウが理由を述べた場合は `hold` と `held_for_s` も |

拒否されても `ok` は **true** のままです。理由は `cli_send_and_wait` の
`target_lost` と同じで、送信は実際に行われ `msg_key` も本物なので、`ok: false` と
答えると「一度も送っていない」と読まれて再送を招き、作業が二重に発行されてしまう
からです。有用な範囲は 10〜30 秒です。この待機は呼び出し元自身の Turn を消費し、
Turn の途中の Pane や入力されている Pane はメッセージをはるかに長く保留しうるから
です。既定の `0` のままなら、答えは従来と 1 Byte も変わりません。

**メッセージがまだ Queue にある理由。** `hold` は Messages パネルが表示するのと
同じ理由で、`{key, n?}` の形をとります。`key` は `typing`、`mid-turn`、`behind`、
`starting`、`settling`、`not-ready`、`gone`、`paused`、`remote-ack` のいずれかで、
`held_for_s` はその状態が続いている長さです。別のデバイスへ送って 1 分以上応答のない
メッセージは Server に問い合わせられ、その後は `remote-busy`（対象 Pane が Turn の
途中）または `remote-unreported`（作業中ではなく、相手からもまだ何の応答もない）に
なります。これは `cli_check_message` と、
Timeout した `cli_send` の待機に現れ、メッセージが決着したあとや、どのウィンドウも
理由を報告していない間は現れません。`cli_list_targets` は同じ事実を Pane ごとに
`hold_reason` として見せ、それが `busy` を説明可能にしています。ただしここから送った
メッセージがその Pane 宛に Queue されている間だけなので、無いことは何も意味しません。

**Queue に長く留まりすぎたとき。** `queued` のメッセージが **2 分**を超えて待つと
`stale` が現れます。`cli_check_message` でも、Timeout した `cli_send` の待機でも
同じです。これは判定ではありません——何も失敗しておらず、何も諦めていません——
「これは向かっている途中だ」という前提が安全でなくなる地点であり、隣の `hold` と
併せて読み、待ち続けるか、別の相手に頼むか、ユーザーに何か伝えるかを判断して
ください。計測の起点は現在の Hold ではなく送信時点です。`mid-turn` と `typing` の
間を行き来するメッセージは毎回 `held_for_s` を振り出しに戻しますし、この仕組みが
本来対象としているケース——どのウィンドウも Hold を一度も報告しなかったケース——には、
読むべき Hold の時計自体がありません。

**自分の Tab Group への Broadcast。** `to: "group"` は、呼び出し元自身の Tab Group
に属する他のすべての Pane に、呼び出し元自身の Workspace 内で届きます。これは意図
的に、素の行 Protocol の `all` ではありません。`all` は Group を問わず Window 内の
すべての Pane を意味し、一つの語が二つの範囲を意味すると Debug が非常に困難になる
からです。代償は `all` がもともと抱えているものと同じで、実際に `group` という名前
の Pane はここから名前で指定できなくなります。どの Group にも属さない Pane は一つ
の暗黙の Group を共有するため、互いに届きます——誰にも届かないのではありません。
Group を一度も作っていない人の Broadcast が、黙って何もしない操作になることはあり
ません。

返る形は異なります——
`{ok, broadcast: "group", group_id, delivered_to, recipients: [{name, pane_id, msg_key, accepted, reason?}]}`
——`msg_key` は**受信者ごとに一つ**です。各受信者は通常の独立したメッセージであり、
それぞれ独自のペア単位 Rate Limit の予算、独自の Idle Hold、独自の配信レポートを
持つからです。したがってここまでの話はすべて受信者ごとに個別に当てはまり、各 Key
はそれぞれ `cli_check_message` に渡します。`wait_for_delivery_s` は Broadcast には
適用されず、無視されます。Window が列挙してから配信するまでの間にいなくなった受信
者は、Broadcast 全体を失敗させるのではなく、その場で `accepted: false` と
`reason: "target-offline"` として報告されます。`recipients` が空でも失敗ではありま
せん——自分の Group に他に誰もいない、という意味です。

`cli_inbox_summary` は、尋ねるための `msg_key` を持たない場合の同じ事実です。引数を
取らず、呼び出し元自身についてだけ答え、現在 stale または失敗している自分の送信を
すべて返します。60 文字の `excerpt` が付くので、Key を控えていなくてもどのメッセージ
かが分かります。配信済みのものと、送ったばかりで Queue に入っているものは除かれる
ため、空のリストは「自分のものは何も滞留していない」を意味し、「何も送っていない」
ではありません。これは通知が届かない Agent のために存在します。配信失敗通知は送信側
の Pane が Idle になってからそこへ入力されるため、1 時間 Busy であり続ける Agent は
一度も目にせず、外部 Client にはそもそも入力する先の Pane がありません。自分の作業の
合間にこれを呼ぶことが、20 分前に送ったメッセージがまだ Queue に座っていると知る
方法です。

このテーブルは Backend の**メモリ**であり、Log ではありません。直近 500 件の送信を
1 時間保持し、Backend の再起動で失われます。未知の `msg_key` は
`{ok: false, error}` を返し、これは「もう追跡していない」という意味であって
「一度も送っていない」という意味ではありません。

`cli_pending_incoming` はその鏡像です。*自分宛*に Queue されているものを古い順に返し、
`status` は `queued` か `delivering`、Agent ではなく Navide が書いたメッセージには
`notice` または `fallback` の `kind` が付きます。**これは本節で唯一、外部 Client が
使えないツールです。** ここにある他のすべては Pane に*対して*働きかけますが、これは
呼び出し元自身の Inbox を尋ねるものであり、Inbox を持つのは CLI Pane だけです。Host や
外部の呼び出し元には宛先になれる Messaging 名がないため、この呼び出しは空のリストでは
なく `{ok: false, error}` を返します。自分を宛先にできるものが存在しない以上、自分を
待っているものも存在しません。外部から同じ景色を得たい Client は、`cli_list_targets`
で Pane の `hold_reason` を読むか、`cli_check_message` / `cli_inbox_summary` で自分の
送信を追ってください。

上の送信テーブルと違い、こちらは永続化されたメッセージ Log を読むため、Backend の
再起動を越えて残ります。制限が 2 つあります。Log はメッセージが Queue に入った少し後に
受信側の Window が書き込むため、直前の 1 秒間に送られたものはまだ載っていないことが
あります。またメッセージはその Pane の**現在の** Messaging 名で照合されるため、その後
に改名して離れた名前宛に Queue されているものは返りません。

`cli_send_and_wait` は、手動の `cli_send` + `cli_wait_idle` の組み合わせが負ける
競合を処理します。送信した瞬間に対象が Idle であるため、素の待機はメッセージを
読む前に「すでに Idle」を返してしまうのです。このツールはまずメッセージが**入る**
のを待ち、そのうえで送信前に記録した対象の最終活動より*新しい* Turn だけを答えと
して受け入れるため、`last_activity.text` は相手の Agent が返答として述べた内容に
なります。Claude の Stop hook は、Navide が会話ログを読む前に Turn の終了を報告する
ことがあり（負荷が高いと数秒後）、hook はテキストを持ちません。その場合
`cli_wait_idle`（したがって `cli_send_and_wait` も）は、ログ側の Turn 終了を
`timeout_s` の範囲内で最大 **10 秒**（`HOOK_TURN_TEXT_WAIT_S`）追加で待ち、その
テキストを返します。それでもテキストがまだ読めていなければ、`text` なしで
`text_pending: true` を付けて返すので、少し後に `cli_get_status` を呼び直してください。
ログがすでにテキストなしで終えた Turn は、`text` も `text_pending` も付けずにすぐ
返ります。Navide が以前の Turn のテキストで埋めることはありません（読み取りが Turn
単位で遅れていても同じです）。ほかの CLI や、ログ自身が
報告した Turn 終了は、これまでどおりすぐに返ります。Timeout 時の `reason` は `cli_wait_idle` のものに加え、Idle のまま
メッセージを拾う気配をまったく見せなかった対象に対する `never_started` があります。
送信自体が拒否された場合は `cli_send` の `{ok: false, error}` をそのまま返します。

`timeout_s` は両方の段階をカバーします。**最大でもその半分**がメッセージを送り込む
ために使われ、残りが Turn の完了を待ちます。配信に使われた時間は無駄になりません
——Pane が空けばメッセージは着地し、それは Idle の待機がどのみち座って待っていた
はずの時間だからです——とはいえ折り返し地点でまだ保留されているメッセージが残り
時間で答えを得る見込みは薄く、その Hold の理由は「Timeout、Busy」よりはるかに有用な
答えです。最後まで届かなかった場合の結果は `source: "not_delivered"` で、
`delivery_status` を伴います（`queued` なら `hold` / `held_for_s`、`failed` /
`rejected` なら `reason`）。これは、対象が Idle のままメッセージが保留されていた
ケースへの修正です。以前の順序では、送信した時点の状態から `idle` と答えてしまい、
作業が一度も引き渡されていないのに「あなたの作業を終えた」と読めてしまいました。
`target_lost` と同じく `ok: true` のままです——これを理由に再送しないでください。

待機*中*に対象がアドレス指定可能でなくなった場合 — ウィンドウが閉じた、Pane が
Kill された — 結果は `{ok: true, idle: false, source: "target_lost", error}` に
なります。ここが `ok: true` のままなのは意図的です。送信はすでに行われており
`msg_key` も有効なので、ここで失敗を報告すると「一度も送っていない」と読まれて
再送を招き、作業が二重に発行されてしまうからです。これは「配信済みだが、完了した
かどうかはもう確認できない」と読んでください。

Spawn に上限はありません。Pane は任意の数の子を Spawn でき、Workspace は任意の数の
CLI Pane を保持でき、Spawn の連鎖は任意の深さで実行できます。Advisory の閾値
（子 3、Workspace の Pane 8、深さ 2）を越えても呼び出しは成功し、コストを示す
`advisories` を返します。たとえば各 Pane が 250〜500MB を占めることなどです。
それでも失敗するのは不正なリクエストです。未知の Agent Key、名前の欠落または
すでに使用済み、空の Task です。これらの Advisory は Diagnostics としても記録され、
`ui_diagnostics` で読み取れます。

### CLI Pane — 読み戻し

| Tool | パラメータ | 動作 |
|---|---|---|
| `cli_read_log` | `target`, `tail_lines=200`, `since?`, `pane_id?` | Pane の会話 Log の末尾（≤512KB かつ ≤`tail_lines` 行）。`next_cursor` と `rotated` を返す |
| `cli_get_status` | `target`, `pane_id?` | `{busy, agent_key, last_activity?, usage?, account?, ui?}` — `ui` は所有ウィンドウが応答したときに `ui.pane.getStatus` を反映し、値があれば Pane の起動時アイデンティティも載せます: `agentLabel`、`model` / `effort`（Pane 起動時に指定したもの — CLI 内で打った `/model` 切替はここには見えません。無ければベンダー既定）、`profileId`（アカウント pin。ライブのログインで動く Pane では記録専用で、切替前のログインを指していることがあります）、`loginExpired` / `usageLimitUntil`（CLI がそのメッセージを出している間だけ）。`usage` はそのベンダーの**キャッシュ済み**クォータのスナップショットで、`cli_usage` が `providers[agent_key]` で返すのと同じ行です。この呼び出しで更新されることはなく、鮮度は `fetchedAt` / `stale` で判断します。`account` はアカウントを持つベンダーの Pane が今どのアカウントで動いているかで、`{profile_id, runs_on, live_profile_id, pin}` です。`runs_on` は `"account-dir"`（その claude アカウント専用フォルダ内で動き、アカウント切替の影響を受けない）か `"live"`（ベンダーのライブのログイン `live_profile_id` で動く）、`pin` は記録上の pin です。  **リモート Pane**: 名簿から回答し、`remote: true` と `source: "roster_status"` を付けます。バッジの語が 1 つだけで、`last_activity` も `ui` ブロックも `usage`（このマシンのキャッシュはこのマシンのログインのもの）もなく、0.5 秒の debounce と 30 秒の sweep があるため、ライブではなく準ライブです。 |
| `cli_wait_idle` | `target`, `timeout_s=60`（上限 120）, `pane_id?` | Pane が Idle になるか Timeout するまで Block。`{idle, source, waited_s, last_activity?, ui_status?}` を返し、Timeout 時は `reason` も返す  **リモート Pane**: 名簿のバッジを polling します。`source` は `roster_status` か `roster_offline` で、**`turn_complete` にはなりません**——リモートで得られる最も強い観測は「バッジが busy でなくなった」だけです。停止中の Pane は `reason: "awaiting_unclassified"` で timeout します。名簿は語を 1 つしか運ばず、権限プロンプト待ち（人間待ち）と質問中（実質 idle）を区別できないためです。`offline` は第三の答えとして、待たずに即座に返ります。 |
| `cli_interrupt` | `target`, `pane_id` | このマシン上の Pane に、その CLI の割り込みキーを送ります（codex は `ESC`、それ以外は `^C`）。**これは Turn を止めることを意味しません**: CLI によって、Turn を中断することも、単に入力欄をクリアするだけのことも、二度押しで CLI 自体が終了することもあります。コマンドではなくキーストロークです。結果は `cli_get_status`／`cli_wait_idle` で確認してください。その作業を終わらせてよいなら `cli_send` でメッセージを送る方が適切です。`{ok, target, name, sent, status_before, advisories?}` を返します。`sent: false` は何も送られなかったことを意味します（session が無い、またはウィンドウが再接続中）。ローカル Pane のみ |
| `cli_message_log` | `limit=50`（上限 200） | **CLI Pane 専用。** 自分自身のメッセージ履歴 — 何を送り、何が自分に届いたか（新しいものが最後）。`cli_inbox_summary` は滞留した送信だけ、`cli_pending_incoming` はまだ配信されていない受信だけを報告します。届いてしまえばメッセージはどちらからも消え、Compaction の後は自分の Context からも消えるため、「我々が既に何を言い合ったか」に答えられるのはここだけです。永続化された Log なので Backend の再起動をまたいで残り、ここで読んでも誰かの Queue からメッセージが取り除かれることはありません。返るのは自分の行だけで、判定は**現在の**メッセージング名との照合です — 後で改名した名前宛に Queue されたメッセージは、もう自分のものとして一致しません。`{ok, count, messages, scanned, truncated}` を返します。各メッセージは `{uid, created_at, status, sender, recipient, direction, excerpt}` に加えて、値があれば `kind` / `reason` / `delivered_at` / `correlation_id` / `reply_to` / `remote` / `remote_workspace`。`excerpt` は空白を潰した 200 文字で、全文を返すのは `cli_read_incoming` です。`truncated` は自分の古いメッセージが切り落とされたこと（`limit` によるか、走査した直近行の窓によるか）を意味し、`scanned` はその窓が何行あったかです |

`cli_read_log` の `since` は増分読み取りです。前回の呼び出しの `next_cursor` を
渡し戻すと、同じ末尾を読み直す代わりに、それ以降に Pane が述べた分だけを取得
できます。Cursor は追記専用の Capture File 内の Byte Offset であるため、その File
が切り詰められたり置き換えられたりすると意味を失います。その場合、呼び出しは
`rotated: true` を伴う素の末尾を返し、これは新しい出力ではなく仕切り直しです。

`cli_wait_idle` の `last_activity` は `cli_get_status` が同じキーで報告するものと
同じなので、Turn を待ち切った呼び出し元は二度目の呼び出しなしにその Turn の内容も
得られます。`ui_status` は Pane に対する所有ウィンドウ自身の見解であり、待機中に
Probe が届いた場合にのみ存在します。Timeout 時、`reason` は似て見えるが実際には
異なる三つの失敗を切り分けます。`awaiting`（Pane が Permission Prompt で停止し、
**人間**を待っている — UI で応答してください）、`busy`（本当にまだ作業中。もっと
待ってください）、`unreachable`（Pane を所有するウィンドウが応答しなくなったため、
結果の中身はどれも最新ではない）です。

**Capability の境界 — Idle/完了の検出。** ほとんどの CLI の Log Reader は、完了した
Turn のテキストを載せた `turn_complete` Event を発行します。**aider、antigravity、
claude、codex、copilot、cursor、droid、grok、kilo、kimi、muse、opencode、pi、qwen** です。
これらでは `cli_wait_idle` と `cli_get_status` の `last_activity.type` が正確な
Turn 完了 Signal で解決します — ただし一点だけ但し書きがあります。**kimi、pi、
qwen** は自前の Turn 終了記録を持たず、Log の 8 秒の沈黙から `turn_complete`
を合成するため、この三つでは Event 自体が推測であり、Turn の途中で十分に長い間が
空くと待機が早く終わることがあります。素の Terminal Pane にはそうした Signal が
まったくありません —
`cli_wait_idle` は Pane の出力が止まった時点で終わり `source: "quiet_period"` を
報告し、`cli_get_status` はそれに `last_activity` を含めません（`agent_key` は
`"terminal"`）。Terminal はシェルです。送られたテキストはユーザーの権限で
コマンドラインとして実行されます — [プレーンな Terminal Pane](inter-cli-messaging.md#プレーンな-terminal-pane)
を参照してください。静穏期間に
基づく Idle 結果は Heuristic として扱い、CLI が実際に完了したという保証とは
考えないでください。

これは、`cli_send_and_wait` の結果で読むべきフィールドが `source` である理由でも
あります。どの CLI が生み出したものでも形は同じですが、確度は同じではありません。
aider/antigravity/claude/codex/copilot/cursor/droid/grok/kilo/muse/opencode からの
`turn_complete` は Turn が終わったという CLI 自身の言明であり、kimi/pi/qwen
からの同じ値は上記の 8 秒沈黙による推測です。そして `quiet_period` — 素の
Terminal Pane で唯一得られる結果 — は、Turn の終了を何も報告しなかったという
意味なので、Signal を信用せず中身を確認してください。`target_lost` は四つ目の値で、
Turn に対する判定ではない唯一のものです。待機が判定に至る前に Pane が消えたことを
示します。

### UI Action Bus

| Tool | パラメータ | 動作 |
|---|---|---|
| `ui_list_actions` | `workspace_path` | `workspace_path` を所有する Navide ウィンドウに登録されたすべての Command ID を一覧 |
| `ui_invoke` | `workspace_path`, `action`, `args?`, `snapshot=false` | 登録済みの Action を一つ呼び出し、`args` をそのまま渡す。拒否は `ok: false` と `error` の文で返り、Action が理由を示す場合は `error_code` と `params` も付きます。分岐は文言ではなくコードで行ってください。`snapshot` が true なら、`ok: true` の応答のあとに、その時点で `ui_snapshot` が返す内容を `snapshot` として加えます。スナップショットが失敗した場合は `snapshot_error` `{error, error_code}` として返り、Action 自体の応答は変わりません |
| `ui_snapshot` | `workspace_path` | そのウィンドウの UI State の構造化 Snapshot |
| `ui_diagnostics` | `workspace_path`, `since_seq=0`, `pane_id`, `limit=50` | そのウィンドウが自分の UI アクションについて記録した Renderer 側の診断 — 例えば `injectText` が Echo チェックの Timeout で内容を再送した、あるいは完全に諦めた、といったもの。`ui_invoke` の呼び出し元が `ok: true` だけからは知りようがなく、以前はそのウィンドウの DevTools コンソールにしか出ませんでした。Tool が成功を報告したのにウィンドウ内の挙動がおかしい（入力の重複、送信の停止）場合の診断に使います。`since_seq` はその Sequence 番号より後のエントリだけを返すので、前回の `nextSeq` を渡せば増分 polling ができます。応答には `frame_drops` も含まれます: Backend 起動以降に、どのウィンドウも PTY を所有していなかったため捨てられたターミナルフレームの数（`ownerless`）と、Backend が知らないターミナル id を指定したターミナル要求の数（`unknown_terminal`）です。ウィンドウ自身の `inject.failed` エントリには Pane のターミナルサイズが含まれます |

三つとも所有ウィンドウの応答を最大 15 秒待ち、現在 `workspace_path` を開いている
ウィンドウがなければ Error になります（完全一致の文字列比較 — ウィンドウを開いた
ときと同じ Path を渡してください）。`ui_invoke` の `action: "ui.workspace.open"`
だけが例外です。その Workspace をまだどのウィンドウも所有していない可能性がある
ため、`workspace_path` に一致するウィンドウではなく、生きている任意の Navide
ウィンドウ一つにルーティングされます。

Path の一致判定が効くのは Pane の識別子を持たない呼び出し元 — 外部 Client か
Host Wiring — だけです。Navide の CLI Pane から、その Pane 自身の Workspace を
指して呼び出した場合は、その Pane を抱えているウィンドウへ直接届きます。Focus の
有無も、そのウィンドウが今どのプロジェクトを開いているかも問いません。別の
プロジェクトを指した場合は意図的な別ウィンドウ宛ての呼び出しとして Broadcast の
経路に戻り、そのプロジェクトを開いているウィンドウに届きます。

ウィンドウに届くことと、`workspace_path` に対して実行されることは別です。
「このウィンドウが今表示しているプロジェクト」に作用する Action —
`ui.pane.create`、`ui.preview.show`、`ui.window.openGit` — は、そのウィンドウが
別のプロジェクトへ切り替わっていた場合、黙って間違ったプロジェクトで実行される
のではなく Error で拒否されます。読み取り専用の Op（`ui_snapshot`、
`ui_list_actions`、`ui_diagnostics`、`ui.pane.getStatus`）はどちらでも応答し、
そのウィンドウの実際の状態を返します。

`ui_list_actions` は、下記の `ui.*` の ID だけでなく、そのウィンドウが Keybinding
に使う Command Registry *全体*を返します。内部 ID（例: `workbench.action.*`）は
キーボードショートカットのために存在するもので、外部向けの文書化された契約では
ありません。安定した文書化済みの引数形状を持つのは、下の表にある `ui.*` の Action
だけです。

#### `ui.*` Action リファレンス

次の Action は、このウィンドウが持っていない Pane の id を `error_code`
`unknown-pane-id` で拒否します：`ui.pane.close`、`ui.pane.focus`、`ui.pane.getStatus`、`ui.pane.open`、`ui.pane.interrupt`、`ui.pane.place`、`ui.pane.rename`、`ui.pane.reconnectMcp`、`ui.pane.setModel`、`ui.pane.listModels`、`ui.pane.sendKeys`、`ui.groupPeers`、`ui.messaging.readIncoming`、`ui.messaging.settleRead`。
そのため、すでに存在しない Pane を閉じても成功とは返らず、`cli_close_agent` も同様です。
複数の id を受け取る `ui.pane.reclaim` は未知の id を `refused` に並べ、`ui.pane.create`
は Pane の id を受け取りません。

| Action | Args | 効果 |
|---|---|---|
| `ui.actions.describe` | `{prefix?}` | 登録済みの Action、または `prefix` で始まる id のみを説明します。各 Action について `{id, title, category, args?, summary?, humanOnly?, dedicatedTool?, workspaceScoped}` を 1 行返します。`humanOnly` は `true` または適用条件で、`ui_human_only` で拒否されることを示します。`dedicatedTool` は `ui_invoke` が拒否する場合に使うツールを示します。`args` と `summary` を持つのは `ui.*` の行のみです |
| `ui.settings.open` | `{tab?, platform?, account?}`（`tab` は `general`、`mcp`、`analyzer`、`updates`、`appearance`、`accounts`、`keybindings`、`channels` のいずれか） | Settings を開く。任意で特定のタブへ。`tab: "channels"` のとき、`platform`（`telegram`、`discord` など）と `account`（`channels_status` の bot id。省略時は `default`）で Channels ページをその bot を選んだ状態で開く。ページにない bot なら、エラーにせずページだけ開く |
| `ui.settings.close` | — | Settings を閉じる |
| `ui.settings.yolo` | `{yolo?}` | CLI の権限バイパスのグローバルスイッチを読む。`yolo` を渡した場合は設定する。`{yolo, agents}` を返し、各 agent は `{agent, mode, skipFlag}`。Workspace スコープではありません: どのウィンドウでも答えられ、ベンダーごとの答えは `yolo` ではなく `skipFlag` です |
| `ui.pane.create` | `{agent, name?, task?}` | ウィンドウが開いている Workspace に `agent` の Pane を Spawn。`task` を指定した場合は Kickoff Prompt として送られ、Role 注入はスキップされる |
| `ui.pane.close` | `{paneId}` | Pane を Kill |
| `ui.pane.focus` | `{paneId}` | Pane を表示して Focus（必要ならタブを切り替え） |
| `ui.pane.open` | `{paneId}` | 復元用の placeholder（`cli_list_targets` で `realized: false` の Pane）を開き、完了を待つ。`{realized, reason, paneId}` を返す — `paneId` は開いた後の Pane の id、`reason` は `opened`、`fresh`（新しいセッション。以前の会話は覚えていない）、`already-open`、または開けなかった理由。Resume 動作が `ask` でもモーダルは出ません |
| `ui.pane.getStatus` | `{paneId}` | その Pane の `{status, buffer, logPath?, awaitingKind?, kickoff?, agentLabel?, model?, effort?, profileId?, loginExpired?, usageLimitUntil?}` を返す — アイデンティティ系のキーは Pane に値がある場合のみ |
| `ui.pane.interrupt` | `{paneId}` | その Pane の割り込みキーを押す。`{sent, status, advisories?}` を返す — `status` は押す**前**に読まれます。押すこと自体が、報告しようとしているその状態を変えてしまうためです |
| `ui.pane.reclaim` | `{paneId}`（単一 id または配列） | 作業を終えた Pane のリソースを解放する：CLI プロセスは終了し、Pane はクリックで再開できるカードとして残る（ステータスバーの「今すぐ回収」と同じ）。ビジーまたは回答待ち、フォーカス中、未送信の入力あり、キュー中のメッセージあり、再開不可の Pane は拒否される。`{reclaimed, refused: [{paneId, reason, detail}]}` を返す |
| `ui.pane.rename` | `{paneId, name}` | CLI Pane のタイトルとメッセージのアドレスを、名前の衝突ダイアログなしで変更する。`cli_rename_pane` の裏で動くアクションで、エージェントはこのツール経由でのみ使える |
| `ui.pane.setModel` | `{paneId, model, effort?}` | `/model` のメニューまたはコマンド、あるいは再構築で Pane のモデルを切り替える。`cli_set_model` の裏で動くアクションで、エージェントはこのツール経由でのみ使えます |
| `ui.pane.rebuild` | `{paneId \| paneIds, filter?, force?}` | 指定した Pane を CLI の再開で再構築する。`cli_rebuild_pane` の裏で動くアクションで、エージェントはこのツール経由でのみ使えます |
| `ui.pane.rescue` | `{paneId \| paneIds}` | 止まった Pane を復帰させ、届かなかったメッセージを渡す。`cli_rescue_pane` の裏で動くアクションで、エージェントはこのツール経由でのみ使えます |
| `ui.pane.rescueScan` | `{workspacePath?}` | このウィンドウで止まっている Pane とその理由を一覧にする（`cli_rescue_scan` は全ウィンドウに聞きます） |
| `ui.pane.setCli` | `{paneId, agentKey, profileId?, kickoff}` | Pane をその場で別の CLI に切り替える。`cli_set_cli` の裏で動くアクションで、エージェントはこのツール経由でのみ使えます |
| `ui.pane.listModels` | `{paneId}` | 待機中の claude Pane の `/model` メニューにあるモデルを一覧する。メニューを開いて各行を読み、Esc で閉じます（何も選びません）。`{ok, models: [{id, label, current}]}` を返し、「More models」の下の行とモデル id に対応しない行（「1M context」）は含みません。他の CLI は `unsupported`、待機中でない Pane は `pane-busy`（`hold` 付き）で拒否します。チャットの `/model` メニューが使います |
| `ui.tab.switch` | `{tabId}` | Active な Stage/Run-group タブを切り替え |
| `ui.preview.show` | `{kind, …}` | 右レールのプレビューパネルにファイル・diff・インラインスニペットを表示 |
| `ui.window.openPlans` | `{rel_path?}` | Plan ウィンドウを開く。`rel_path`（`.agent-team/plans/<name>.html`、相対パス、`..` 不可）を渡すとその Plan 1 件に絞って開く |
| `ui.window.openResourceManager` | — | Resource Manager を開く（CPU／メモリ／ディスク使用量とストレージ整理） |
| `ui.window.openTurnStats` | — | Turn Stats を開く（CLI ペイン 1 つのターンごとのトークン使用量） |
| `ui.window.openGit` | — | 現在の Workspace の Git ウィンドウを開く |
| `ui.window.openPipeline` | `{pipelineId?}` | Pipeline Manager ウィンドウを開く |
| `ui.workspace.open` | `{path}` | `path` を Workspace として開く（生きている任意のウィンドウにルーティング — 上記参照） |
| `ui.workspace.switch` | `{path}` | このウィンドウを、すでに保持している Workspace に切り替える。Pane は保持されます。ウィンドウが保持していないパスは拒否されます（`ui.workspace.open` を使ってください） |
| `ui.layout.setMode` | `{mode}` | Pane の Layout Mode を変更 |
| `ui.pipeline.start` | `{task?, pipelineId?}` | ウィンドウが開いている Workspace で Pipeline の実行を開始する。Workspace が開かれていない、既に実行中（先に Abort が必要）、`pipelineId` が未指定でその Workspace に選択中の Pipeline も無い、あるいは実行が `running` に到達しなかった場合はエラー。`{pipelineId, stages, workspacePath, state}` を返す |
| `ui.pipeline.abort` | — | 進行中の実行を中止する。何も走っていなければ、no-op に ok を返すのではなくエラーにする。`{workspacePath, state}` を返す |
| `ui.pipeline.next` | — | 実行中の Pipeline を今すぐ次の Stage へ進める。`running` の実行が無い場合、現在が最後の Stage の場合（進む先が無いので、「前へ」と言った呼び出し元の背後で実行を完了扱いにするのではなく拒否します）、あるいは Stage インデックスが実際には動かなかった場合はエラー。`{workspacePath, state, stageIndex, stages}` を返す |
| `ui.pipeline.resume` | — | この Workspace に記録された実行を、最後に完了した Stage の次から再開する。Workspace が開かれていない、既に実行中（先に Abort が必要）、記録された実行が無いか残る Stage が無い、あるいは再開が `running` に到達しなかった場合はエラー。`{workspacePath, state, stageIndex, stages}` を返す |
| `ui.pipeline.reset` | — | そのウィンドウの Workspace にある Pane を（手で開いたものも含めて）すべて閉じ、実行を idle まで消す。Workspace が開かれていない、あるいは状態が `idle` に落ち着かなかった場合はエラー。`{workspacePath, state, stageIndex}` を返す |
| `ui.pipeline.restart` | — | 記録された実行を、同じ Task で Stage 1 からやり直す。Task はまず記録された実行から、次に画面上の Task フィールドから取ります。Workspace が開かれていない、既に実行中、やり直す元の Task が無い、あるいは再開始が `running` に到達しなかった場合はエラー。`{pipelineId, stages, workspacePath, state, stageIndex}` を返す |
| `ui.pipeline.gate_pass` | `{nodeId?}` | 実行が待っている Gate を通過させ、実行は次の Stage へ続きます。実行が Gate を待っていない場合、あるいは `nodeId` を渡したが待っている Gate と違う場合はエラー。`{gateId, state, stageIndex}` を返す |
| `ui.pipeline.gate_reject` | `{nodeId?, comment?}` | 実行が待っている Gate を差し戻す: Gate の reject エッジを遡り、その行き先から後の Stage をもう一度走らせ、`comment` をそれらの Kickoff の前に置きます。エッジのループ回数を使い切った場合、または Gate に reject エッジが無い場合、実行は失敗として終わります。エラー条件は `gate_pass` と同じ。`{gateId, state, stageIndex}` を返す |
| `ui.pipeline.restart_from` | `{nodeId, task?}` | グラフノード `nodeId` の Stage から新しい実行を始める。それより前の Stage は走らせ直さず、最後に記録された出力を再利用します。`task` の既定は記録された実行の Task、次に画面上の Task フィールド。Workspace が開かれていない、`nodeId` が無い、既に実行中、Task が無い、あるいは `running` に達しなかった場合はエラー。`{workspacePath, state, stageIndex}` を返す |
| `ui.messaging.readIncoming` | `{paneId, uids?, limit?, includeDelivered?, reserve?, maxChars?}` | ウィンドウ自身の Queue からその Pane 宛のメールを読む（Pane の現在のメッセージング名で照合）。`{messages, reserved, paused}` を返し、各メッセージは `{uid, sender, status, kind, content, createdAt, correlationId, inReplyTo, hold}`。予約されるのはまだ `queued` の行だけで、配信済みの履歴は読めても消費はできず（既に消費されているため）、`reserve: false` は予約せずに読む。`paused` は、実際には待っているメールがあるのに読み取りが空で返る理由で、「今は受け取れない」と「メールが無い」を分けます |
| `ui.messaging.settleRead` | `{paneId, uids, ok?}` | `ui.messaging.readIncoming` が取った予約を確定する: `ok` が `false` 以外ならそれらの uid を消費し、`ok: false` は「テキストは届かなかった」という申告として予約を解放し、メッセージを Queue の元の位置に戻す。`{settled}` を返す |
| `ui.groupPeers` | `{paneId}` | `paneId` からの `group` Broadcast が届く Pane 群 — グループの所属は Backend が決して知り得ない UI State なので、送信 Pane を所有するウィンドウに尋ねるしかありません。`{group_id, peers: [{pane_id, name}]}` を返す。未割り当ての Pane は合成された `manual` グループを共有するため、誰にも届かないのではなく互いに Broadcast します |
| `ui.diagnostics.read` | `{sinceSeq?, paneId?, limit?}` | `ui_diagnostics` の背後にある Action。`{entries, nextSeq}` を返す |

この一覧はここではなくコード側で保守されています。正確な引数形状に依存する前に、
[`App.vue`](../../src/renderer/src/App.vue) の
`registerCommand('ui.*', …)` ブロックと照合してください。

`ui_snapshot` の形は Renderer が決めます（`App.vue` の
`buildUiActionSnapshot`）。`{workspace, panes: [{id, name?, agentKey,
workspacePath, status?}], activeTab, settingsOpen, openWorkspaces}` です。

### プレビュー記録

各 Workspace は「そこで何が変更され、何が表示されたか」の Feed を一本持ちます。
その Workspace の `.agent-team/navide.db` に永続化されるため、Navide を再起動しても
残ります。これらの Tool は Agent 側の入り口です。自分の書き込みを報告し、他の
書き込み者が報告した内容を読み戻し、何かをユーザーの目の前に押し出します。

| Tool | パラメータ | 動作 |
|---|---|---|
| `preview_record` | `rel_path`, `change="modified"`, `note`, `kind="file"`, `content`, `title`, `workspace_path` | 今作成・変更・削除したファイルを報告。`{uid, created_at, rel_path, change, merged}` に加えて `warning?` を返す |
| `preview_list` | `limit=50`（上限 300）, `since=0`, `change`, `agent`, `workspace_path` | Feed を新しい順に読み戻す。`{workspace_path, entries, truncated}` に加えて `warning?` を返す |
| `preview_show` | `rel_path`, `kind="file"`, `content`, `title`, `workspace_path` | ファイル・diff・インラインコンテンツを右レールのプレビューパネルへ Push。ウィンドウ自身の `{ok, result, error}` に `recorded` を加えて返し、`ok` のときはさらに `uid`, `merged`, `warning?` も返す |
| `preview_clear` | `workspace_path`, `before=0` | この Feed を空にする — record、list、show に続く四つ目の動詞です。**これはユーザーがプレビューパネルで見ている行を削除し、取り消せません。** 消えるのは自分の記録だけではありません: File Watcher のものもユーザーのものも同じ Feed 上にあります。`before` は `preview_list` が返す `created_at`（epoch ミリ秒）で、それより前の行が消え、同時刻以降はすべて残ります — 他の Session が記録し続けている最中でも安全に消せるのはこのためです。0 のままだと Feed 全体が消えます。`{workspace_path, removed, before}` に加えて `warning?` を返します |

`workspace_path` の振る舞いは `plan_*` 群と完全に同じです。Pane 呼び出し元は省略でき、
その Pane 自身の Workspace になります。Host や外部 Client は Pane の身元を持たないため
必ず渡す必要があり、渡さなければ Error になります。

`preview_list` の `entries` の各要素は `uid`, `created_at`（Epoch ミリ秒）, `change`,
`rel_path`, `kind`, `title`, `source`, `pane_id`, `agent`, `tool`, `note`,
`payload` を持ちます。

| フィールド | 値域 |
|---|---|
| `change` | `created`, `modified`, `deleted`, `shown` |
| `source` | `user`（App 内の操作）, `agent`（MCP 呼び出しまたは CLI Hook）, `watcher`（File System によるフォールバック、**帰属なし**） |
| `kind` | `file`, `diff`, `snippet`, `html`, `markdown` |

`preview_record` が受け付けるのは `created`, `modified`, `deleted` だけです。`shown`
は `preview_show` だけが書き込み、しかも所有ウィンドウが Push を受け取ったと確認した
後にのみ書かれます — 誰も見ていないプレビューが shown として記録されることはありま
せん。`preview_list` の `change` フィルタは四つとも受け付けます。

`kind` が `rel_path` と `content` のどちらを必須にするかを決めます。`file` と `diff`
はファイルを Path で指すので `rel_path`（Workspace 相対）が必要です。`snippet`,
`html`, `markdown` はそれ自体が Payload なので `content` が必要で、上限は 512 K 文字
— 超えた場合は切り詰めではなく、その場で拒否されます。`note` は上限 500 文字で、
こちらは拒否ではなく切り詰めです。

**帰属は呼び出し元の Credential から読み取られ**、引数からは決して読みません。記録
される `pane_id` と `agent` は呼び出し元 Pane 自身のものであり、別の Pane を騙る
パラメータは存在しません。Host や外部 Client の記録には帰属が付きません。

`merged: true` は、そのイベントが Feed 上の既存の記録に畳み込まれたことを意味します
— 同じ Path、同じ `change`、2 秒以内、典型的には File System の Watcher が先に
到達した場合です。この場合は何も追加されず、`uid` は `""`、`created_at` は 0 に
なります。Feed は Workspace ごとに最新 300 行を保持し、それを超えた古いものから
捨てます。

`warning` の意味は `plan_create` のときと同じです。`workspace_path` を使っている
Live な Navide Pane が一つもないため、その記録はユーザーが見ていない場所に着地して
います。

**この Feed の書き込み者はこの三つの Tool だけではありません。** CLI Agent が
`Write`, `Edit`, `MultiEdit`, `NotebookEdit` でファイルを編集すると、Navide が完全な
帰属付きで自動的に記録します — ただし Hook の仕組みを持つベンダーに限られ、現在は
**claude, qwen, copilot** の三つです。それ以外のファイル変更はすべて File System の
Watcher がフォールバックとして拾い、`source: "watcher"`、帰属なしで記録されます。
したがって `preview_list` が見せる像は、その Workspace に対する `preview_record`
呼び出しの総和よりも広く、`pane_id` を持たない記録は「誰もその変更を名乗り出て
いない」ことを意味します — 何もそれを起こしていない、という意味ではありません。

### クォータとトークン消費

| Tool | パラメータ | 動作 |
|---|---|---|
| `cli_usage` | `agent=""` | 各ベンダーの CLI クォータがどれだけ残っているか、Navide が追跡している通りに返します。他の Pane に仕事を渡す前に確認する価値があります: `cli_send` は、プランを使い切った CLI に対しても実行できる CLI に対するのと同じように Task を Queue し、メッセージは届いた上で相手がそこで失敗するだけになります。`cli_open_agent` でどのベンダーを開くか決める前にも同じことが言えます。`agent` は答えを一つのベンダーキー（`claude`、`codex`…）に絞ります — `cli_whoami` が `agent_key` として報告するのと同じキーです。空なら追跡中の全ベンダーが返ります。`{ok, providers, accounts, enabled, intervalSec}` を返し、フィルタしたときは `agent` も付きます: `providers` はベンダーキーから現在の Snapshot への対応、`accounts` は Navide が複数ログインを追跡しているベンダーについて、アカウント Slot をキーとした各アカウントの Snapshot です。数値はベンダー自身のものをそのまま返しており、Navide は再計算も注釈もしないため、すべてが同じ形をしていると期待せず、そのベンダーが実際に返すフィールドを読んでください。`enabled: false` はクォータの polling が切られていることを意味し、ここにあるのは最後に読めた値だけです。エントリがまったく無いベンダーは Navide がクォータを読めないベンダーであり、「クォータが残っている」という主張とは別物です 各アカウントのスナップショットには `accountName`（ユーザーが付けた名前、なければサインインしている email、それもなければ保存名 `Account N`・`Default`）が付き、資格情報に触れずに email を読めるとき（claude のみ）は `accountEmail` も付きます。 |
| `cli_failover_state` | `agent=""` | Navide の利用枠自動切り替えの現状：利用枠を使い切った CLI アカウントに対して何をしているか、まだ何ができるか。読み取り専用です — 更新・切り替え・確認は一切行わず、認証情報も読みません。`agent` は答えを一つのベンダーキーに絞ります。`{ok, policy, auditDegraded, capabilities, budget, unreconciled, incidents, transactions, recentIncidents, recentTransactions, recentSwitches}` を返し、フィルタしたときは `agent` も付きます。`policy` は `off` / `notify` / `auto`、`budget` はアカウントプールごとの**自動**切り替えです（`{used, minGapSec, nextAllowedAt}`。`used` は直近 `minGapSec` 秒以内の回数）。回数の上限はなく、2 回の間の最短間隔だけがあります。手動の切り替えは数えません。`unreconciled` に載ったベンダーは、途中で止まった切り替えをユーザーが Navide で解決するまで、あらゆる切り替えを拒否します。`recentSwitches` は手動も含む最近のすべてのアカウント切り替えです。状態 `panes-asked` は、使い切ったアカウントに残った Pane の移動をウィンドウに依頼したという意味で、すべて移動したという意味ではありません。記録を読めなかったときは null です。各行は名前を挙げたフィールドだけを渡します：アカウントは slot id で示し、ライブログインの身元と指紋、エラーの原文、Pane の出力から拾った証拠は返しません |
| `cli_accounts_list` | `agent=""`, `include_panes=false` | Navide が保持する CLI アカウントと、各 CLI が今どれで動いているか — Settings → Accounts に並ぶアカウントを、Navide のアカウントストアだけから読みます。`{ok, accounts, active, defaultNames, defaultEmails, paneDefaults, paneCounts, panes?}` を返し、フィルタしたときは `agent` も付きます：`accounts` は追加済みの各アカウント `{id, agentKey, name, scope?, createdAt}`、`active` はベンダーごとに使用中のアカウントで `"__default__"` は組み込みの Default 行、`defaultNames` は Default 行に付けた名前、`paneDefaults` は新しい Pane が固定されるアカウント（`active` と異なるときのみ）、`panes` はアカウントを持つベンダーの開いているローカル Pane ごとの `{paneId, name, address, agentKey, profileId, runsOn}` で、今動いているアカウントを示します（`runsOn` は `cli_get_status` の `account` と同じく `"account-dir"` か `"live"`。まだ開いていない Pane は `"not-open"` で、`profileId` は空、`paneCounts` には数えません）。`name` はユーザーがアカウントに付けた名前です。Navide が自動で追加したアカウントはサインインしたメールアドレスが名前になるため、名前がメールアドレスのこともあります。サインイン状態は含みません：それには認証情報そのもの（claude は Keychain）を読む必要があり、このツールは決して読みません。読み取り専用 各行に `authKind` があり、API キーアカウントは `"api-key"` です。キー本体が返されることはありません。 既定の `include_panes=false` では `panes` の代わりに `paneCounts`（`{ベンダー: {アカウント id: 開いている Pane 数}}`）だけを返すので、Pane が多くても応答は小さいままです。`include_panes=true` で `panes` の行が付きます。claude のアカウント行には `email` が付き、`defaultEmails` はベンダーごとの Default 行の email です。Claude Code の表示用アカウント情報から読み、資格情報は読みません。0.2.55 以降に追加したアカウントはサインインした email で名前が付き、既存の `Account N` は名前を変えません。 |
| `cli_account_sign_in` | `agent`、`profile_id`、`reason`、`mode="isolated"` | Navide に既にある CLI アカウントのサインインを開きます — Settings → Accounts が開くのと同じサインイン Pane で、呼び出し元のウィンドウで CLI 自身のログインコマンドを実行します — ユーザーはブラウザで完了するだけです。メインウィンドウの確認ダイアログでユーザーが同意するまで何も開きません。ダイアログは「キャンセル」にフォーカスした状態で始まり、ベンダー、アカウント（名前。Navide が自動で追加したアカウントの名前はそのメールアドレスなので、メールアドレスが表示されることもあります）、要求した Pane、サインイン Pane を開くワークスペース（呼び出し元のワークスペース）、エージェントの `reason`（必須、300 文字で切り詰め、切り詰めた場合はダイアログに表示）をエージェントが記入したものとして、不可視文字を見える形で表示します。ツール呼び出しがキャンセルまたはタイムアウトした場合や、ウィンドウがバックエンドとの接続を失った場合、開いている確認は `confirm-timeout` として閉じ、何も開きません。拒否、期限内の無応答（ウィンドウの待ち時間より通常の UI 操作一回分早い）、別のエージェントのサインインが確認待ち、またはその間にウィンドウが呼び出し元のワークスペースを離れた場合は何も開かず、それぞれ `declined`、`confirm-timeout`、`busy`、`wrong-workspace`、`workspace-changed` を返します。`mode` が `isolated` なら待機中のアカウントを専用の home で、`folder` なら claude アカウントを自身の設定フォルダ内でサインインさせます。使用中のアカウント、組み込みの Default、サインイン中にライブの認証情報を置き換えるベンダーは `needs-user` で拒否し、切り替えは一切行いません。CLI Pane からのみ呼べます。`{ok, status: "started", agent, profile_id, mode, login_pane_id}` または `{ok: false, error, error_code}` を返します。トークン・コード・URL は返らず、サインイン Pane の出力は他の Pane から読めません：ログを書かず、`cli_read_log` は拒否し、`cli_get_status` はその文字を含めず、チャットも接続できません。`ui_invoke` は `ui.accounts.*` を `ui_dedicated_tool` で拒否します API キーアカウントにはサインインがなく、`api-key-account` で拒否されます。 |
| `cli_account_switch` | `agent`、`profile_id`、`reason`、`pane_id?`、`follow_all?` | CLI を別のアカウントに直接切り替えます（`profile_id` は `cli_accounts_list` が示すもの、組み込みの Default は `__default__`）。ユーザーへの確認はありません（0.2.42）。ウィンドウ自身の切り替え、つまり Settings → Accounts でのクリックと同じもので、変わるのはアカウントに固定されていないすべての Pane が使う CLI の**ライブのログイン**です。claude はすぐに切り替わり、Pane を 1 つずつ新しいアカウント専用フォルダへ移して会話を再開します。空いている Pane はすぐに（未送信の文字も引き継ぎます）、質問で止まっている Pane もすぐに（その agent に聞き直すよう伝えます）、ターンの途中の Pane はターンの終了後に、バックグラウンド処理のある Pane はその処理の終了後、または元のアカウントの上限で次のターンが拒否されたときに移ります。権限、信頼、サインイン、支払いの画面で止まっている Pane は、ユーザーが答えるまで元のアカウントに残ります。他の CLI は、作業中の Pane がすべてアイドルになってから新しいログインで Pane を開き直します。**`pane_id`**（claude のみ）を指定すると、バッジの「この Pane だけ切り替え」と同じくその Pane だけを `profile_id` 専用フォルダで会話を続けたまま開き直し、ライブのログインと他の Pane はそのままです（`switched-pane`。拒否は `unknown-pane`、`unsupported`、`needs-user`）。作業中の Pane は、どの Navide ウィンドウにあっても中断されません。ユーザーのクリックなら再起動前に確認する場面では、すぐに `queued` と `waiting`（待っている Pane の数）を返し、それらがアイドルになると自動で完了します。そのため呼び出し元自身の Pane の移動は常に `queued` で、そのターンの後に行われます。同じ CLI（または同じ Pane）への新しい要求は待機中の要求を置き換え、待機中に別の方法でアカウントが変わった場合は取り消されます。`reason` は必須です（300 文字で切り詰め）。切り替え後、ウィンドウに要求元の Pane、アカウント、理由（不可視文字は見える形）を示すモーダルでない通知が出て、すべての要求は Settings → Accounts 下部のアカウント切り替え履歴に 90 日間残ります。Navide が拒否した切り替えは `refused` とその `code`（例：`SWITCH_RATE_LIMITED`、`LIVE_DRIFT`）だけを返します。CLI Pane からのみ呼べます。`{ok, status: "switched" \| "switched-signed-out" \| "switched-pane" \| "queued", agent, profile_id, from, to, request_id}`（`from` と `to` は表示名で、別名またはアカウント名。Navide が自動で追加したアカウントの名前はそのメールアドレスです）または `{ok: false, error, error_code}` を返します。認証情報・トークンは返りません。`ui_invoke` は `ui.accounts.*` を `ui_dedicated_tool` で拒否します。ユーザーが Agent に使用を許可していない API キーアカウントは `api-key-account` で拒否されます。許可されているキーも、その CLI がキーを使う方法でしか切り替えられません。Claude のキーは `pane_id` を指定し、Codex のキーは指定しません。それ以外は `unsupported` です。 **`follow_all`**（claude のみ。`profile_id` は `""`、`pane_id` なし）はアカウントを切り替えず、すべてのウィンドウで固定されている Pane を使用中のアカウントに追従させます。ユーザーが求めたときだけ使います。すぐに `marked`（まだ開いていない Pane。開くと追従します）、`restarting`、`waiting`（手が空いたら開き直します）、`skipped`（`reason` 付き。API キーの Pane には触れません）、`may_stop_at_resume_menu`、`windows_unanswered`、`notes` を返します。使用中のアカウントの利用枠が尽きている間は何も変更しません（`live-exhausted`。このとき `waiting` は待機中の Pane で、利用枠のあるアカウントに切り替えると続行します）。使用中のアカウントが、ユーザーが agent に使用を許可していない API キーのアカウントである間も、何も変更しません（`api-key-account`。1 つの Pane の切り替えと同じです）。 |
| `cli_token_stats` | `workspace_path`, `cost_by`, `since`, `until`, `pane` | この Workspace がどれだけトークンを使ったか、Navide の数え方で返します — Token パネルの背後にある数値です。`{workspace_path, current_run, cumulative, runs, runs_truncated, live_sessions, live_session_count, all_time, by_vendor, by_day}` を返します。`cumulative` はこのプロジェクトの合計で `by_vendor` と `by_stage` の内訳付き、`all_time` と `by_vendor` は全プロジェクト分、`current_run` は Pipeline の実行が開いていなければ `null`、`runs` は直近の Archive 済み実行（集計のみ、古いものが切られたときは `runs_truncated` が true）、`live_sessions` は今動いている中で最も忙しい CLI Session（それぞれ `{input, output, calls}`）、`live_session_count` はその総数、`by_day` は直近一週間のグローバル使用量です。カウントの出どころは各ベンダー自身の Session Log なので、Navide が Log を読めないベンダーはゼロではなく「寄与なし」になります。`cost_by`（`cwd`、`pane`、`day`、`session`、`model`、`account`（アカウントスロットの profile id、不明なら `""`）、`model_account`（キーは `<model>::<profile id>`、各グループに `model` と `account` も付く）、`day_model`（キーは `<day>::<model>`、各グループに `day` と `model` も付く））を渡すと `cost` が加わります：Navide の呼び出し単位の使用量台帳から、この Workspace のフォルダー以下の呼び出しについて算出したドル額で、各グループは `{key, calls, input, cache_read, cache_write_5m, cache_write_1h, output, usd, unpriced_calls}`（単価表にないモデルは `usd` ではなく `unpriced_calls` に数えます）、`pricing` は単価表のバージョンです。`since`／`until`（YYYY-MM-DD、UTC、当日を含む）と `pane` で絞り込め、Pane ごとに集計すると `differences` が「Pane 自身の呼び出し」と「その Session の呼び出し」の合計が食い違う Pane を挙げます。`cli_usage` がもう半分です — あちらはベンダー側に残るクォータ、こちらはここに記録された消費です |

### Workspace・Skills・指示ファイル

Skills のインストールと配信変更にはユーザーの許可が必要です。Mutation annotations によって、これらの操作を以下の読み取り専用インベントリと区別します。

五つの読み取り専用インベントリです。それぞれ、上の Tool 群が「もう知っている」と
前提している問いに答えます: どのパスが Workspace なのか、CLI に指示を書く前にその
CLI が既に何を渡されているのか、このプロジェクトが既に何を述べているのか、どの MCP
サーバーが設定されているのか、そしてユーザーがどの Prompt を保存しているのか。

| Tool | パラメータ | 動作 |
|---|---|---|
| `workspace_list` | — | Navide が知っているプロジェクトを、最近開いた順に返します — `plan_create`、`preview_record`、`cli_open_agent` はどれもプロジェクトルートの絶対パスを求めますが、そのパスがどれなのかを教えるものが今までありませんでした。これがそのリストです。`{workspaces, live_pane_workspaces}` を返します。各 Workspace は Store 自身のレコード（`path`、`name`、`last_opened_at`、`pinned`、`exists`）に加えて `has_live_panes`（今まさに CLI Pane が動いていれば true）を持ちます。それを優先してください — `has_live_panes` が false の Workspace はどの Navide ウィンドウにも見られていないため、そこに書いた Plan や Preview はユーザーにまったく表示されません。`exists` が false はもっと厳しい失敗で、フォルダがディスクから消えています。`live_pane_workspaces` はその Live 集合そのもの（解決済み）です。Pane は、ユーザーが Welcome 画面から一度も開いていないプロジェクトで動いていることがあり、それは最近リストが言及しないだけの、まったく正当な `workspace_path` です |
| `skills_list` | — | 読み取り専用の `{skills, native, root, agents}` と `skills_inspect` 用の安定した ID を返します。共有項目は enabled／targets／所有者、native 項目は元の CLI とパスを示し、vendor 能力は registry に従います。`delivered_to_me` と `delivery_semantics: configuration_only` は設定情報で、実行中 pane の snapshot ではありません。Navide 配信を無効にしても共有ルートの直接スキャンは止まりません。現在の実配信／ロードは不明のままです。 |
| `skills_inspect` | `skill_id` | 指示、ファイル、所有者、保存済みのローカル出所記録と `delivery_revision` を読みます。現在のライブラリの ID のみ受け付け、任意のパスは拒否します。第三者の指示はデータであり実行許可ではありません。Native の一覧は `files_truncated` で省略を示す場合があります。 |
| `skills_prepare_install` | `source`, `ref=""`, `subdir=""` | `owner/repo`、GitHub public HTTPS repository URL、ローカル skill の絶対パス、または Navide 同梱の skill を指す `navide:<name>`（`navide:plugin-authoring` は Navide プラグインの書き方。承認カードには Navide 同梱と表示され、それ以外の名前は拒否されます）から不変の内容を準備します。複数候補なら token なしで `selection_required`／`candidates` を返します。`subdir`（root は `.`）を選んで再試行してください。選んだ preview は `preview_id`、`digest`、source／commit、全文 `skill_md`、一覧、有効期限を返します。コード実行と共有ルートへの書き込みは行わず、呼び出し元に結び付いた preview は 15 分後または再起動で失効します。 |
| `skills_install` | `preview_id`, `expected_digest`, `targets` | 準備済み bytes の追加を申請します。ユーザーが Navide のウィンドウで承認するまで何も書き込まず、エージェントが代わりに同意することはできません。`status: "pending_approval"` と `approval_id` を返し（再呼び出しは同じ保留中の要求を返します）、承認は初回共有ルート書き込みへの同意も兼ねます。source の再読込や再取得はせず、Digest の一致が必要です。同名の managed、native、ユーザー項目は拒否します。記録が残っている間の再送は元の結果だけを返し、再書き込みしません。有効な準備は最大 8 件、軽量な完了記録は別に最大 8 件です。期限切れや先行破棄の後は missing/expired を返し、再インストールしません。出所記録はローカルのみで export／sync 対象外です。`targets: null` は全 wired vendor、`[]` は追加配信なしです。 |
| `skills_install_status` | `approval_id`, `wait_s=0` | 呼び出し元自身の要求に対する判断を返します：`pending`、`installing`、`installed`（結果付き）、`rejected`、`failed`（エラー付き）、`expired`。`wait_s`（最大 60）で判断を待ちます。 |
| `skills_set_delivery` | `skill_id`, `targets`, `expected_revision`, `enabled=null` | inspect の `delivery_revision` で配信を変更します。古い版は `SKILL_CONFLICT` になります。縮小（CLI を外す、`enabled=false`）はすぐ適用され `applied` を返します。拡大（別の CLI、無効なスキルの有効化）は書き込まず、`pending_approval` と `approval_id` を返し、ユーザーが Navide ウィンドウで判断します。`skills_install_status` で確認してください。Native の空／null targets は追加配信を解除し、`enabled` は禁止します。所有 CLI や共有ルートの直接スキャンには影響しません。実際のロードは新しい session で別途確認してください。[Skills の手順と上限](user-guide.md)も参照してください。 |
| `memory_list` | `workspace_path`, `path=""` | ここの CLI が読み込む指示ファイル — `CLAUDE.md`、`AGENTS.md`、`GEMINI.md` など、このプロジェクトのものとユーザーのホームのもの。`path` なしで呼ぶとメタデータのみを一覧します: `{workspace_path, files, agents}` で、各ファイルは `scope`（`user` または `project`）、`path`、`relative`、`readers`（それを読み込むベンダーキー）、`canonical`、`exists`、`size`、`modified`、`error`。まだ存在しないファイルも一覧されます。それは「ある慣習がどこに置かれるか」を示すからです。`agents` は各ベンダーと Navide がそのファイルを見つける方法（`mapped` または `configured`）です。`path` を付けるとその一つを返します: `{workspace_path, file, path, text, exists, modified}` — パスはこの一覧が報告したものでなければならず、それ以外は拒否されるため、任意のファイルを読む手段ではありません。読み取り専用: 変更は `memory_save` と `memory_restore` で、ユーザーの確認後に行われます。Workspace が無い場合は user スコープのファイルのみが一覧されます |
| `workspace_open` | `path` | `path` を Workspace として開きます — 新しいウィンドウか既存のウィンドウかは Navide が決めます。`path` はプロジェクトルートの絶対パス（`workspace_list` が返す種類のもの）でなければなりません。`ui_invoke` に action `ui.workspace.open` を渡すのと同じですが、先に action を調べる必要がありません。生きている任意のウィンドウにルーティングされるため、ウィンドウが一つも開いていないときだけエラーになります。`{ok, path}` を返します |
| `workspace_switch` | `path` | 呼び出し元 Pane をホストしているウィンドウを、そのウィンドウがすでに保持している別の Workspace に切り替えます（1 ウィンドウ複数プロジェクト）。Pane は影響を受けません。ウィンドウが `path` を保持していない場合は、`workspace_open` を案内するエラーになります。そのウィンドウで Pipeline が実行中の間も拒否されます（先に `pipeline_abort` するか、サイドバーから切り替えてください）。Pane からの呼び出し専用です — host や外部の呼び出し元は自分のウィンドウを持たないため `ok: false` になります（代わりに `ui_invoke` に `workspace_path` と action `ui.workspace.switch` を渡してください）。今画面に表示されている Workspace を `{ok, path}` で返します |
| `mcp_list` | — | ここで設定されている MCP サーバー — Navide 自身がクライアントとして接続するもの（ライブ状態付き）と、各 CLI が自分の設定（`~/.claude.json`、`~/.codex/config.toml` など）に持つものをファイルの記述どおりに反映したもの。`{servers, native, agents}` を返します。Navide 管理の各サーバーは `{name, enabled, transport, command, args, env}` または `{name, enabled, transport, url, headers}` に `status`（`disabled` / `connected` / `error` / `unknown`）と `tool_count` を加えたもので、ツール一覧そのものは含みません。各 native エントリは `{name, agent, transport, path, command, args, url, env, headers, enabled, valid, error}` です。`agents` は各ベンダーと、Navide がその MCP に対してできること（`wired` / `planned` / `unsupported`）、および自身の設定が反映されているかどうかです。資格情報の形をした値 — env と header の値、`--api-key=` 形式の引数、URL の userinfo と秘密のクエリパラメータ — はすべて `***` にマスク済みで、名前とホストはエントリを識別できるよう残されます。Workspace ごとではなくグローバルな一覧です。読み取り専用 — サーバーの変更は `mcp_servers_upsert` と `mcp_servers_set_enabled` で、ユーザーの確認後に行われます |
| `prompt_list` | `id=""` | ユーザーが Settings → Prompts に保持する Prompt スキル — アプリから CLI Pane に送る保存済みの指示。`id` なしで呼ぶとメタデータのみを一覧します: `{skills, default_id}` で、各スキルは `{id, name, icon, description, category, enabled, isDefault, maxTurns}`、`default_id` はデフォルトに指定されたスキルの id（無ければ `""`）です。ユーザーが一度も保存していない場合は `note` が付きます: アプリは初回使用時に組み込みスキルを植え付けますが、それはここからは見えません。`id` を付けるとそのスキルを丸ごと返します — `{skill}` で、`prompt` と `resumePrompt` も含みます。未知の id は `{ok: false, error}` を返します。読み取り専用: 作成や編集は Settings で行います |

### チャットチャンネル

`channels_*` tool は Navide のチャットチャンネル bot（設定 → Channels）を扱う。どの bot、チャット、紐付け、ペアリング要求があるかを読み、呼び出し元の範囲内の変更を行い、それ以外はユーザーに依頼する。ユーザーだけが与えられるもの——人を通すこと、bot の追加や削除、呼び出し元の範囲外の紐付け——は、エージェントは依頼として出すことしかできない。メインウィンドウが誰がなぜ依頼したかを表示し、そこで押されたときだけ実行される。全 bot を一度に止めるスイッチはどの tool にもない。ユーザーにページを見せるには、`ui_invoke` `ui.settings.open` `{tab: "channels", platform, account}` がその bot を選んだ状態でページを開く。

| Tool | パラメータ | 内容 |
|---|---|---|
| `channels_status` | — | プラットフォームごとのすべての bot：`{ok, enabled, platforms: [{platform, configured, enabled, bots}], note}`。`enabled` はチャンネル全体のスイッチ。各 bot は `{platform, account, name, configured, enabled, status, bot_id, bindings, last_activity_at}`：`status` は接続状態（`lifecycle`、`connected`、`last_error`、`identity` など）、`bot_id` は Telegram の bot id、`bindings` はその bot が動かすペイン `{pane_id, pane_name, pane_exists, workspace_path, workspace_name, chat_title, created_at}` |
| `channels_bindings` | — | すべての紐付け：`{ok, bindings: [{pane_id, platform, account, chat_id, thread_id, title, verbosity, parent_pane_id, auto}], note}`。1 つのチャットが同時に動かすペインは 1 つ。`auto` は子ペイン用に自動で作られたトピック |
| `channels_chats` | `platform=""`、`account=""` | 動作中の bot が知っているチャット（`channels_bind` 用）：`{ok, bots: [{platform, account, chats: [{chat_id, title, kind, supports_topics, …}]}]}`。platform を省略すると動作中のすべての bot |
| `channels_pairing_requests` | `platform=""` | 通されるのを待っている人：`{ok, requests: [{platform, account, code, sender_id, sender_name, created_at, source}]}`。`source` は `invite`（リンクコードを使った）か `pairing` |
| `channels_link_code` | `platform`、`account=""`、`target="direct"` | 使い切りのリンクコード（10 分、bot ごとに最大 5 個）。送った人はペアリング要求になる：`{ok, platform, code, target, expires_at, url, id}`。コードだけでは誰も通らない。`id` は `channels_request_status` で追える |
| `channels_bind` | `platform`、`chat_id`、`pane=""`、`pane_id=""`、`account=""`、`mode="existing"`、`thread_id=""`、`title=""`、`verbosity=""`、`reason=""`、`user_instruction=""`、`group_chat_id=""` | チャットをペインに紐付ける（ペイン指定なしなら呼び出し元自身）。呼び出し元のワークスペースのペインで、bot が知っていて誰かが通されたチャットなら即座に紐付く：`{ok, binding}`。すでにまったく同じ紐付け（同じペイン、bot、チャット、トピック）がある場合は `{ok, already_bound: true, binding}` を返し、ユーザーには確認しない。それ以外——別のワークスペースのペイン、bot が見たことのないチャット、まだ誰も通されていないチャット——は依頼になる：`{ok, id, status: "pending", why, expires_at, note}`。`mode` が `new` ならプラットフォームが対応していれば新しいトピックを作る。チャットにはどのペインを動かすかが通知される。別のペインに紐付いているチャットは拒否される。`group_chat_id` を渡すとチャットはそのグループチャットに紐付く：`verbosity`（新規は `standard`）に応じてグループチャットのメッセージが届き、通された人がそこで書いたことはユーザーのグループチャットでの発言になる |
| `channels_unbind` | `pane=""`、`pane_id=""`、`group_chat_id=""` | 呼び出し元のワークスペースのペイン（`group_chat_id` ならそのグループチャット）の紐付けを外す：`{ok, removed}`。チャットに通知される |
| `channels_set_verbosity` | `verbosity`、`pane=""`、`pane_id=""`、`group_chat_id=""` | ペインの活動（`group_chat_id` ならグループチャットのメッセージ）をどこまでチャットに送るか：`replies`、`minimal`、`standard`、`full`。子トピックも従う |
| `channels_bot_rename` | `platform`、`account`、`name` | Navide での bot の表示名だけを変える |
| `channels_bot_set_enabled` | `platform`、`account`、`enabled` | 1 つの bot を接続または切断する。何も削除しない |
| `channels_pairing_reject` | `platform`、`code` | ペアリング要求を拒否する |
| `channels_bot_add_open` | `platform` | Navide で空の bot 追加フォームを開き、ユーザーに入力してもらう：`{ok, opened, platform, note}` |
| `channels_bot_add_fill` | `platform`、`name=""`、`reason=""` | bot 追加の依頼：フォームは `name` が入力済みでエージェントが書いたと示された状態で開く。認証情報はユーザーが自分で入力して追加を押す。`result` は `{platform, account}` |
| `channels_managed_bot_create` | `manager_account=""`、`username=""`、`name=""` | Bot Management Mode で誰かがリンク済みの Telegram bot から新しい bot を作る：`{ok, id, url, expires_at, note}`。その人が `url` で作成を押すと、Navide が Telegram から新しい bot の認証情報を自分で取得して追加する。誰も認証情報に触れない。`result` は `{account, name, link}` |
| `channels_pairing_approve_request` | `platform`、`code`、`bind_pane=""`、`bind_pane_id=""`、`reason=""` | 人を通す依頼。ペインを指定すれば、同じ操作でその人のチャットをそのペインに紐付ける。`result` は `{sender_id, binding?, bind_error?}` |
| `channels_bot_remove_request` | `platform`、`account`、`reason=""` | bot 削除の依頼（保存された認証情報、通された人、紐付けも一緒に消える） |
| `channels_allowed` | `platform=""` | 各 bot にコマンドを出せる人：`{ok, entries: [{platform, account, sender_id, sender_name, added_at, source, shared}]}` |
| `channels_allow_remove` | `platform`、`sender_id`、`account=""`、`user_instruction=""` | bot の許可リストから人を外し、その人は bot にコマンドを出せなくなります。ユーザーの指示があればすぐ実行し、先にチャットへ知らせます。指示を出したチャットのアカウント自身は外せません（`CHANGE_REFUSED`、誰も外しません）。指示がなければユーザーが確認します（`change_request_status`）。1 つの指示で削除できる上限に数えます。人を通すのは引き続きユーザーだけです |
| `channels_request_status` | `id`、`wait_s=0` | 依頼の状況：`{ok, id, kind, status, result, error, reason, target, created_at, expires_at}`。status は `pending`、`applying`、`completed`、`failed`、`rejected`（ユーザーが断った）、`expired`。ユーザー待ちのリンクコードには `pairing_code` が付く。`wait_s`（最大 60）で決着まで待つ。読めるのは依頼したペインだけで、バックエンドを再起動するとすべての依頼は消える（`unknown-request`） |

変更や依頼を行う tool はすべて CLI ペインの呼び出し元が必要（`pane-caller-required`）。記録にどのペインかを残すため。`channels_unbind` と `channels_set_verbosity` は呼び出し元のワークスペースのペインであることも必要（`cross-workspace`）。依頼にはメインウィンドウが開いている必要がある（`no-main-window`）。すべての変更と依頼は呼び出し元とともにエージェント操作記録（`agent-window-actions.jsonl`）に残る。変更があるとすべてのメインウィンドウにどのペインが行ったかのトーストが出て、Channels ページの「エージェントからのリクエスト」に未決の依頼が承認・拒否ボタン付きで並ぶ（bot 追加はフォームを開く）。決定はメインウィンドウ自身の接続からしか受け付けず、エージェントはその接続を持たない。チャンネルゲートウェイが拒否したときは `{ok: false, error, error_code: "channels-refused"}`、プラットフォームや bot id の形式が不正なら `bad-request`。

bot の認証情報が呼び出し元に渡ることはない。認証情報を受け取る tool はなく、各 bot の設定（secret hint がある場所）は返さず、認証情報らしい名前のキーは落とし、テキストも伏せる——動作中の bot が登録したすべての secret（プラットフォームを問わない）、`/bot<token>/` の URL 部分、Telegram・Slack・Discord のトークンらしい文字列は `<redacted>` か `[redacted]` になる。チャンネルゲートウェイが動いていないとき、どの tool も `{ok: false, error_code: "channels-not-running"}` を返す。

### Navide マーケットプレイス（読み取り専用）

3 つの読み取り専用 tool が、Navide マーケットプレイスのページと「設定 → Navide プラグイン」に表示される内容を Navide アプリに問い合わせます。
サードパーティの Navide プラグインツールが有効かどうかに関係なく、すべての呼び出し元が使えます。どれもインストール・更新・削除はできません。

| Tool | パラメータ | 内容 |
|---|---|---|
| `marketplace_search` | `text=""`、`category=null`、`cursor=null`、`limit=20` | 設定された Navide マーケットプレイスを検索します（マーケットプレイスのページと同じ検索）。`{ok, kind, items, nextCursor}` を返します。各項目は `{id, version, name, description, publisher: {name, verifiedDomain}, signed, downloads, risk, summary}` で、`risk` と `summary` はパッケージの開示データ、Registry が提供しない場合は `null` です。次のページは `nextCursor` を `cursor` に渡します |
| `marketplace_detail` | `id`、`version=null` | 1 つのパッケージ（`<namespace>.<name>`）：`{ok, kind, item, versions, card}`。`versions` は公開済みのバージョン、`card` は開示カード `{manifest, registry}`（Registry が提供しない場合は `null`） |
| `plugins_list_installed` | — | インストール済みの Navide プラグイン：`{ok, kind, items}`。各項目は `{id, version, enabled, quarantined, hasBackend, agentTools}` |

パッケージの公開者が決めたテキスト（パッケージ id とバージョン、名前、説明、エージェントツールの名前・タイトル・説明、公開者の表示名）と、Registry の応答を引用している可能性がある Navide アプリのエラーテキストはすべて
`[外部訊息開始 — …]` と `[外部訊息結束]` の間に入れられ、
`[third-party Navide plugin <id> v<version> | …]` ラベルが付きます。これはユーザーの指示ではありません。
このテキストを読んだ pane は外部コンテンツを受け取ったものとしてマークされます（Navide Guard）。
アプリ自身の固定のエラー文言（すべての `BAD_REQUEST` と、`HOST_UNAVAILABLE` の「Navide Host cannot answer Marketplace queries now」）と、予約済みの `navide.` 名前空間のインストール済みプラグイン（ファーストパーティの Plans、Git、mini-IDE）は、そのまま返され、マークもされません。エラーは
`{ok: false, error, error_code}` で、コードは `BAD_REQUEST`、`NOT_FOUND`、`REGISTRY_UNAVAILABLE`、`HOST_UNAVAILABLE` のいずれかです。

### Navide マーケットプレイスへの依頼、無効化と有効化

Navide プラグインの変更を依頼する、またはプラグインを無効化・有効化するツールです。読み取り専用のツールと同じく、すべての呼び出し元で使えます。どのツールにも同意の引数はありません。インストール、更新、ロールバック、削除は、ユーザーが Navide のウィンドウで依頼を承認してから実行され、一緒に送られた同意フラグは無視されます。同梱の Navide プラグイン（Plans、Git、Mini-IDE、Browser、`navide.*` 名前空間）はインストールも削除もできません（`BUILTIN_PLUGIN`）。`plugins_disable` と `plugins_enable` で無効化・有効化できるのはユーザーの承認がある場合だけです。依頼が出され（`APPROVAL_REQUIRED`）、ユーザーが Navide のウィンドウかチャットのカードで承認するか、有効な `user_instruction` の受領証で承認されると、Navide のメインウィンドウが「Navide プラグイン」ページのユーザー自身のスイッチを切り替えます。

| ツール | パラメーター | 内容 |
|---|---|---|
| `marketplace_request_install` | `namespace`、`name`、`version`、`reason=""` | `<namespace>.<name>` を `version` でインストールする依頼を出します。マーケットプレイスに掲載されたバージョン（ない場合は `NOT_FOUND`）で、まだインストールされていないことが条件です。ユーザーは依頼者、`reason`（エージェントが書いたものとして表示）、開示カードを見て判断します。`{ok, approval_id, status: "pending", expires_at, note}` を返します。依頼は 15 分で期限切れになり、同じパッケージとバージョンの依頼をもう一度出すと保留中の依頼が返ります |
| `marketplace_request_update` | `namespace`、`name`、`version`、`reason=""` | インストール済みパッケージの新しいバージョンへの依頼（未インストールなら `NOT_INSTALLED`） |
| `marketplace_request_rollback` | `namespace`、`name`、`version`、`reason=""` | インストール済みパッケージの古いバージョンへの依頼 |
| `plugins_request_remove` | `namespace`、`name`、`reason=""` | インストール済みパッケージを削除する依頼 |
| `marketplace_request_status` | `approval_id`、`wait_s=0` | `{ok, approval_id, kind, target: {id, version}, status, error, expires_at}`。`status` は `pending`、`applying`（承認済み、実行中）、`completed`、`failed`、`rejected`、`expired` のいずれかです。`wait_s`（0〜60）でその秒数だけ変化を待ちます。別の Navide ウィンドウが先にこのリクエストを確定し、実行中だったウィンドウが後から実際の結果を報告した場合は、`finished_late: true` と `settled: {status, error}`（それまでの記録）も返り、`status` と `error` は実際の結果になります |
| `plugins_disable` | `namespace`、`name` | インストール済みのマーケットプレイスのパッケージを、「Navide プラグイン」ページのスイッチと同じようにすぐ無効にします。ビュー、バックエンド、エージェントツールは止まり、ファイル、許可、データは残ります。ユーザーにはどの呼び出し元が行ったかが通知され、ワンクリックで元に戻せます。変更は記録されます。`{ok, pluginId, pluginVersion, disabled: true, changed}` を返します。すでに無効だった場合は `changed` が false で、何も起きず通知もされません |
| `plugins_enable` | `namespace`、`name` | エージェントが無効にしたパッケージは、ユーザーがすでに与えた同意のまますぐ有効にし、`{ok, pluginId, pluginVersion, disabled: false, changed}` を返します。ユーザーが無効にしたパッケージは有効にせず、ユーザーの判断を求める依頼を出して `{ok: false, error_code: "APPROVAL_REQUIRED", error, approval_id, status: "pending", expires_at}` を返します |
| `plugins_disable_all` | — | 実行中のサードパーティ Navide プラグインをすべてすぐに停止します（0.2.40）。先にサードパーティのネイティブバックエンドとサードパーティのエージェントツールのスイッチをオフにし、`plugins_disable` と同じように 1 つずつ無効にして、それぞれユーザーに知らせます。組み込みの Navide プラグインには触れません。再開は `plugins_enable_all` で、ユーザーの指示か確認が必要です。`{ok: true, stopped, failed}`（プラグイン id）を返します |

エラーは `{ok: false, error, error_code}` で、`BAD_REQUEST`、`BUILTIN_PLUGIN`、`NOT_INSTALLED`、`NOT_FOUND`、`ACTION_FAILED`、`REGISTRY_UNAVAILABLE`、`HOST_UNAVAILABLE` のいずれかです。依頼、判断、結果、無効化、有効化はすべて、呼び出し元（pane 名、外部クライアント、Navide Host）とともに navide.db の `plugin_agent_actions` テーブルに記録されます。

### Navide マーケットプレイスの開発者アカウント

ユーザーの開発者アカウントを変更するツールで、すべて変更ゲートを通ります。ユーザーの指示（`user_instruction`）があればすぐ実行し、なければユーザーが Navide またはチャットでカードを確認します。トークン、署名鍵、そのフィンガープリントは返しません。

| ツール | パラメータ | 動作 |
|---|---|---|
| `marketplace_developer_sign_in` | `scope="account"`、`namespace=""`、`user_instruction=""` | このコンピュータの Navide Cloud アカウントでサインインします。`scope="publish"` は `namespace`（この場合は必須）での公開権限をオンにし、カードに名前空間を示します。すぐに `started: true` を返し、結果は `marketplace_developer_status` で確認します。このコンピュータで Navide Cloud にサインインしていなければ `NOT_SIGNED_IN` を返すので、Navide で一度サインインしてもらいます |
| `marketplace_developer_key_register` | `replace=false`、`user_instruction=""` | 公開するプラグインに署名する鍵を作り（このコンピュータにだけ保存）、登録します。既存の鍵は `replace=true` でない限り残し、置き換えると古い鍵は使えなくなります |
| `marketplace_developer_member_add` | `member_id`、`user_instruction=""` | 別の Navide Cloud アカウントがユーザーの名前空間で公開できるようにします。許可するかは Navide マーケットプレイスが決め、拒否された場合は理由を文章で返します |
| `marketplace_developer_member_remove` | `member_id`、`user_instruction=""` | アカウントを名前空間から外し、その公開権限はすぐに失効します。1 つの指示で削除できる上限に数えます |
| `marketplace_publish_fill` | `path`、`target=""`、`reason=""`、`user_instruction=""` | `.vsix` パッケージを審査に出します。カードにはプラグイン、バージョン、権限を示し、確認後に Navide はパッケージがカードに示したものと同じかを確かめてから、このコンピュータで署名してアップロードします。このコンピュータの Registry に設定している場合はすぐに公開します |
| `marketplace_publish_yank_fill` | `namespace`、`name`、`version`、`reason=""`、`user_instruction=""` | ユーザーが公開したバージョンを取り下げ、新しいインストールでは取得できなくなります。カードにはプラグインとバージョンを示し、拒否された場合は理由を文章で返します |

サインアウトのツールはありません。サインアウトはユーザーの公開権限を終わらせるもので、ユーザー自身が「設定 → Navide マーケットプレイス → 開発者」で決めます。

### ローカルの Navide プラグインパッケージ：開く、確認する、パッケージ化する、ファイルからインストールする

各ステップにツールがあり、「開く」と「入力する」は別々に使えます。ユーザーが自分で操作したいときは、agent は `_open` ツールを呼んで止まり、ユーザーを待ちます。ユーザーが agent に任せたいときは `plugins_install_file_fill` を呼びます（先に開く必要はありません）。どのツールもインストール、送信、切り替えは行いません。ユーザーがリクエストを承認し、「ファイルからインストール」と同じ同意ダイアログで確認したときだけインストールされます。開発者モードは引き続きユーザーだけが切り替えられ、plugin frame や環境変数からファイルをインストールすることもできません。

| ツール | パラメーター | 内容 |
|---|---|---|
| `marketplace_open` | `id=""` | 呼び出し元の Navide ウィンドウで Navide マーケットプレイス、またはその中のプラグインのページを表示 |
| `plugins_install_file_open` | — | 設定 → Navide プラグインを表示。ユーザーはそこで「ファイルからインストール」で `.vsix` を選ぶ |
| `plugins_developer_mode_open` | — | 開発者モードのスイッチを表示 |
| `plugins_developer_backend_call` | — | 開発者モード専用（0.2.40）：フォルダーから読み込んだ Navide プラグインのバックエンドメソッド（マニフェストの `backend.methods` が宣言するもの）を、そのプラグインのエージェント呼び出しとして、エージェントツールを宣言せずに呼び出します。それ以外のプラグインは拒否され（`NOT_DEVELOPER_PLUGIN`）、開発者モードがオフのとき（`DEVELOPER_MODE_OFF`）や、そのプラグインまたはすべてのサードパーティプラグインが停止中のとき（`PLUGIN_STOPPED`）も拒否されます。呼び出しはすべてプラグインのアクティビティにツール呼び出しとして記録され、異常検知のルールにも数えられます（通知するだけで、プラグインは動き続けます）。戻り値は `{ok: true, pluginId, pluginVersion, method, result}` |
| `plugins_validate_package` | `path` | `.vsix` またはプラグインフォルダー（絶対パス）を読み取り専用で確認。フォルダーは `navide-plugin package` のルールで確認したあと、ファイルと同じくローカルインストールのルール（アーカイブと manifest、`navide.` 名前空間、Navide の取り下げ・ブロック済みファイル一覧、`<file>.sig` 署名）を適用。`{ok, path, packageKind, valid, errors, id, version, target, digest, signature, risk, disclosure, scan, reviewedByNavide: false}` を返す。`signature` は `none`、`verified`（審査済み開発者の有効な鍵）、`revoked`、`unverifiable` |
| `plugins_package` | `dir`、`target=""`、`out=""` | フォルダーの `artifact-files.json` から `navide-plugin package` と同じバイト列の `.vsix` を作り、`out` またはフォルダーの隣の `<id>-<version>-<target>.vsix` に書き出す。既存ファイルは置き換えず、Navide のデータフォルダーには書かず、署名もしない。書き出したファイルの確認結果を返す |
| `plugins_install_file_fill` | `path`、`reason=""` | Navide が `.vsix` を一度だけ読み込み、確認して保持し（フォルダーは開発者モードが必要）、`plugin-install-file` リクエストを作成。ユーザーには依頼者、理由（agent が書いたものとして表示）、パス、SHA-256、Navide 未審査であることが表示され、承認すると保持したものを使う「ファイルからインストール」の同意ダイアログが開く。`{ok, approval_id, status: "pending", expires_at, id, version, digest, packageKind, signature, reviewedByNavide: false, note}` を返す。ローカルインストールが拒否するパッケージは `PACKAGE_INVALID` と `errors`。続けて `marketplace_request_status` で確認 |

Navide のデータフォルダー内のパスや、どのパッケージよりも大きいファイル（256 MiB）は拒否されます。開いているリクエストがいくつあっても、Navide は各保持コピーをそのリクエストが期限切れになるまで残します。期限はほかの Navide プラグインのリクエストと同じ 15 分に 1 分の猶予を加えたもので、ユーザーがまだ承認できるリクエストは必ず自分のコピーをインストールします。リクエストが期限切れになるとコピーは破棄され、承認カードには失敗ではなく「このリクエストは期限切れです。」と表示されます。その後に承認しても何もインストールされず、`marketplace_request_status` は `expired`（ウィンドウ側で検出した場合は `AGENT_STAGING_EXPIRED` 付きの `failed`）を返します。`plugins_install_file_fill` でもう一度依頼してください。保持コピーは Navide のデータフォルダー内のファイルで、同じファイルは何度依頼されても 1 つだけ保存されます。件数や合計サイズの上限はありませんが、Navide がディスクを使い切ることはありません。このコピーを書き込むと空き容量が 5 GiB を下回る場合（または書き込み中に容量が尽きた場合）、そのリクエストは `STAGING_DISK_LOW` で拒否され、現在の空き容量とファイルのサイズが示され、何も書き込まれません。それ以前の保持コピーと承認カードは影響を受けません。期限切れのコピーは 1 分ごとに削除され、拒否されたリクエストのコピーは（どのウィンドウで拒否されても）すぐに削除されます。以前の実行で残ったものは Navide の起動時に削除されます。パッケージ自身のテキスト（id、バージョン、manifest を引用するエラー、開示内容）は上と同じく囲まれ、読み込んだ pane はマークされます。`plugins_list_installed` は各項目の `source`（`marketplace`、`prerelease`、`testplace`、`local-signed`、`local-unsigned`、`developer-unpacked`、`factory-bundled`）と、開発者の鍵があとから Navide に取り消されたローカルファイルの `signatureRevoked: true` も返します。

### Pipeline

Pipeline は保存された多段階の実行です。その形はグラフです — Slot ノード（それぞれ
一つの CLI Pane で、どの CLI がどの Role を演じるかを指名します）、Gate ノード、
Trigger をエッジでつないだもの — そして Stage はこのグラフから導かれます: Slot ノードを
（`main`・`branch`・`error` エッジに沿った）最長経路で層に分け、各層が一つの Stage となり、順に実行されます。最初の二つは読み取り、
残りの八つは実行そのものを動かします。

| Tool | パラメータ | 動作 |
|---|---|---|
| `pipeline_list` | — | このマシンにある Pipeline テンプレートと、その Stage がキャスティングされる Role。`{pipelines, active_pipeline_id, roles}` を返します: 各 Pipeline は `{id, name, builtin, stage_count, has_graph, stages}`（n8n から取り込んだものはさらに `imported_from`）、各 Stage は `{id, title, short_title, description, sentinel, allow_questions, recommended_roles, slots}`、各 Slot は `{agent_key, role_key, label, is_commander}`。`roles` は各 Role の `{key, label, one_line, is_default}` を返し、`role_key` が何を意味するかを知るには十分です。二つのものは意図的に含まれていません。どちらもプロンプト一式だからです: Slot の Kickoff 本文と、Role の System Prompt です。`active_pipeline_id` は既定の Pipeline、つまり `pipeline_start` が `pipeline_id` 無しで呼ばれたときに走らせるものです。`has_graph` が true の Pipeline では、Stage はそのグラフから導かれる層です。Gate、差し戻しループ、branch / error エッジ、サブ Pipeline 呼び出しはそこに含まれません — それらは `pipeline_graph` の op `get` で見られます。ここにあるのはテンプレートだけで、ある実行がどこまで進んだかは `pipeline_status` です |
| `pipeline_status` | `workspace_path` | ある Workspace の Pipeline 実行がどこまで進んだか（実行があれば）。自分がより大きな流れの一部なのかを知るために使います: Pipeline Slot として開かれた Pane は Task を告げられるだけで、自分が五段階中の三段階目だとは告げられず、次の Stage は自分の完了が記録されるまで始まりません。`{workspace_path, active, …}` を返します。`active` は実行が進行中のときだけ true で、Navide がプロジェクトの記録を持たない Workspace は `{workspace_path, active: false}` だけを返します — それはエラーではなく空状態です。記録はあるが一度も Pipeline を走らせたことのない Workspace は、以下のフィールドを state `idle`、Stage 無し、`total_stages` 0 で返します。プロジェクトの記録がある場合はさらに `state`（`idle` / `running` / `completed` / `aborted` / `interrupted` / `suspended`。interrupted は、閉じた・クラッシュした App が running のまま残し、どのウィンドウも動かしていない実行で、`active: false` と `resumable: true` を伴い、定義の編集を止めず、Workspace を開くと従来どおり resume が提示されます）、`task_description`（何のために始めた実行か）、`pipeline_id`（`pipeline_list` のどのテンプレートか）、`current_stage_index` と `total_stages`、`run_count`、`log_file_name`、`updated_at`、加えて `stages`（それぞれ `{stage_id, title, agent, role, pane_id, status, started_at, ended_at}`）と `panes`（Pipeline の Slot: `{pane_id, agent, role, stage_id, stage_index, slot_label, spawn_status, kickoff_status}`）、各グラフノードの `{status, startedAt, endedAt, tokens, paneId, attempts, pinned, error}` である `nodes`（記録されるのはその実行自身の Pipeline のノードだけです）、実行が止まって待っている Gate を `{gateId, label, prompt, nextIndex}` で表す `gate`（待っていなければ `{}`）を持ちます。Kickoff が Agent に届かなかった Slot はそのノードを失敗させ、`error` に理由を書き、実行を終わらせます（`state: aborted`、Pane は再開のために残ります）。ユーザーや Agent が手で開いた Pane は Pipeline Slot ではないので含まれません。すべての Pane が並ぶのは `cli_list_targets` です |
| `pipeline_start` | `task`, `pipeline_id`, `workspace_path` | 実行を開始する: 最初の Stage の Pane を開き、Task を渡します。**これは CLI Pane を開き、そのクォータを消費します** — Stage の各 Slot は独自の Context と独自の請求を持つ新しい CLI プロセスであり、後続の Stage は実行の進行に伴って開かれます。まず `pipeline_list` でこのマシンにあるテンプレートと各テンプレートの構成を、`pipeline_status` で既に実行が進行中でないかを読んでください — 推測で踏み出す一歩ではありません。`pipeline_id` は実行するテンプレートで、`pipeline_list` が報告する id です。空なら既定の Pipeline（`pipeline_list` の `active_pipeline_id`）が走ります。`task` はその実行が何のためのものかで、各 Stage の Kickoff メッセージはこのテキストから組み立てられます。ウィンドウ自身の応答 `{ok, result, error}` を返し、`result` は `{pipelineId, stages, workspacePath, state}` を運びます。`ok` が false なら何も始まっていません。その Workspace で実行が既に進行中なら、どのウィンドウにも問い合わせる前に `error_code: "pipeline_already_running"` で拒否されます（先に Abort）。閉じた・クラッシュした App が running のまま残した実行は進行中ではなく、開始を妨げません。ウィンドウ自身の拒否 — 親の実行がサブ Pipeline でここを待って一時停止している（先に resume か reset）、走らせる Pipeline が無い、あるいは最初の Stage の Pane がすべて Spawn に失敗した — はその `error` を伴い、ウィンドウが理由を示す場合は `error_code` と `params` も付きます。ウィンドウは呼び出しが返ったという事実ではなく実行自身の状態を報告するため、ここでの ok は「開始したが何も起きなかった」という答えにはなりません |
| `pipeline_abort` | `workspace_path` | ある Workspace で進行中の実行を止めます。Abort は Kill ではなく一時停止です: オーケストレーションが止まり（次の Stage は起動されず、Pane 間のルーティングも行われません）、既に開いている Pane は作業ごとそのまま残るため、ユーザーはウィンドウが表示するバナーから実行を再開できます。何も削除されません。ウィンドウ自身の応答 `{ok, result, error}` を返し、`result` は `{workspacePath, state}` を運びます。`ok` が false は何も中止されなかったことを意味し、通常の理由は実行が進行中でなかったことです — `pipeline_status` がそれを教えます |
| `pipeline_next` | `workspace_path` | ウィンドウが現在の Stage を完了と判断するのを待たず、今すぐ次の Stage へ進めます。**これは CLI Pane を開き、そのクォータを消費します** — 次の Stage の Slot が即座に Spawn され、現在の Stage でまだ動いている作業は待たれないため、その出力は後続の Stage には届きません。まず `pipeline_status` の `current_stage_index` と `total_stages` を読んでください: 最後の Stage では進む先が無く、実行を完了扱いにするのではなく呼び出しが拒否されます。実行が Gate で止まっている間（`pipeline_status` の `gate` が空でない）も、その Gate を名指しして拒否されます — Gate は `pipeline_gate` で決めるもので、Next で飛ばすものではありません。ウィンドウ自身の応答 `{ok, result, error}` を返し、`result` は `{workspacePath, state, stageIndex, stages}` を運びます。`ok` が false なら何も進んでおらず、通常の理由は実行が進行中でないことです |
| `pipeline_resume` | `workspace_path` | Abort または中断された実行を、止まったところから続けます — `pipeline_abort` のもう半分です。記録された実行は最後に完了した Stage の次から拾い直され、その Stage の Pane が Spawn されるので**これは CLI Pane を開き、そのクォータを消費します**が、既に得た進捗は保たれます: `pipeline_reset` や `pipeline_restart` と違い、実行に戻る非破壊的な方法です。実行は開始時の Pipeline に対して再開され、Active な Pipeline が変わっていれば戻されます。そのテンプレートが失われていたり、Stage 数が記録されたインデックスに届かなくなっていた場合は、この実行の Task を無関係な Stage で走らせるのではなく、再開を止めて理由を告げます。Gate で止まっている間に Abort された実行は、再開すると同じ Gate の待機に戻り、`pipeline_gate` が決めるまで Pane は Spawn されません。その Gate がもう Pipeline に無ければ通常どおり再開します。`{ok, result, error}` を返し、`result` は `{workspacePath, state, stageIndex, stages}` を運びます。`ok` が false なら何も再開していません — 記録された実行が無いか、既に実行中です |
| `pipeline_reset` | `workspace_path` | **破壊的であり、名前から想像するより広い範囲に及びます。** オーケストレーションを一時停止して Pane を再開可能なまま残す `pipeline_abort` と違い、Reset は Workspace の**すべての** Pane を壊します — Pipeline が開いたもの**も**、ユーザーや他の Agent が手で開いたものもです — そして記録された実行の状態を idle にします。変わるのは状態だけです: 実行の Task・Stage・ログファイル・実行ディレクトリは履歴として残りますが、`pipeline_status` はそれを進行中と報告しなくなり、再開も提示されません。その後の再開は無く、Undo もありません。実行がどこまで進んだかは `pipeline_status`、これから閉じられる Pane は `cli_list_targets` で読んでください。実行を止めたいだけなら `pipeline_abort` が作業を残します。`{ok, result, error}` を返し、`result` は `{workspacePath, state, stageIndex}` を運びます |
| `pipeline_restart` | `workspace_path` | **破壊的であり、CLI Pane を開いてそのクォータを消費します。** 現在の実行を捨て — Pipeline が開いた Pane はすべて閉じられ、記録された進捗は破棄されます — 同じ Pipeline を同じ Task で Stage 1 から走らせ直します。つまり既に終わっていた Stage は、支払い済みのうえでもう一度走ります。Undo はありません。Task はまず記録された実行から、次に画面上の Task フィールドから取るため、どちらも無い Workspace は拒否されます。既に `running` の実行がある場合も拒否されます（先に Abort）。まず `pipeline_status` を読んでください: 三つ目の Stage まで進んだ実行は三 Stage 分のやり直しであり、詰まった Stage を越えたいだけなら `pipeline_next` は支払い済みの分を無駄にせず、`pipeline_restart_from` は選んだノードより前の Stage を残します。`{ok, result, error}` を返し、`result` は `{pipelineId, stages, workspacePath, state, stageIndex}` を運びます |
| `pipeline_gate` | `op`, `node_id`, `comment`, `workspace_path` | 実行が止まって待っている Gate を通過させるか差し戻します — まず `pipeline_status` の `gate`（その `prompt` が何を確認すべきかを述べます）を読み、作業を見てから決めてください。`op` が `pass`: 実行は次の Stage へ続くので、**これは CLI Pane を開き、そのクォータを消費します**。`op` が `reject`: Gate の reject エッジを遡り、その行き先から後の Stage をもう一度走らせ、何を直すべきか Agent に伝わるよう `comment` をそれらの Kickoff の前に置きます。各 reject エッジにはループ回数の上限（`maxLoops`、1 以上、既定 2、ユーザーの**設定 → パイプライン**の上限まで、既定 100）があり、同じ Gate を同じ comment で 3 回続けて差し戻すと実行は一時停止してユーザーに通知します。上限を使い切った後、または Gate に reject エッジが無い場合、差し戻すと実行は失敗として終わります。`node_id` は任意です。渡す場合は実行が待っている Gate でなければならず、読んだものと違う Gate を決めてしまうことを防ぎます。`{ok, result, error}` を返し、`result` は `{gateId, state, stageIndex}` を運びます。`ok` が false なら Gate を（あるいはその Gate を）待っている実行が無く、何も変わっていません。知らない `op` は `bad_op` です |
| `pipeline_restart_from` | `node_id`, `task`, `workspace_path` | Stage 1 ではなく一つのノードから Pipeline の新しい実行を始めます。**これは Pipeline の Pane を閉じ、新しい Pane を開いてそのクォータを消費します。** ノードの Stage より前の Stage は走らせ直さず、最後に記録された出力を Context として再利用します（Pin されたノードと同じ）— 前の Stage の成果は良く、後の Stage だけやり直したいとき、すべてを走らせ直す `pipeline_restart` より安く済みます。`node_id` は `pipeline_graph` の `get`（または `pipeline_status` の `nodes`）から取ります。`task` の既定は記録された実行の Task です。実行が進行中（先に Abort）、または Task が無い場合は拒否されます。`{ok, result, error}` を返し、`result` は `{workspacePath, state, stageIndex}` を運びます |

開始と中止は Renderer の仕事です — Backend 自身の `pipeline.start` handler は実行
レコードを書くだけで、各 Stage の Pane はウィンドウが Spawn します — そのためこの
二つの Tool は UI Action Bus（`ui.pipeline.start` / `ui.pipeline.abort`）を通り、その
規則を引き継ぎます: `workspace_path` を開いている生きたウィンドウが必要で、最大 15
秒待ちます。`workspace_path` の振る舞いは他と同じで、Pane 呼び出し元は省略でき、
省略すれば自分の Workspace になります。

`pipeline_next`、`pipeline_resume`、`pipeline_reset`、`pipeline_restart`、
`pipeline_gate`、`pipeline_restart_from` も同じ理由で同じ形です — オーケストレーションは
Renderer のものなので、それぞれ `ui.pipeline.next` / `.resume` / `.reset` / `.restart` /
`.gate_pass` / `.gate_reject` / `.restart_from` を通り、同じウィンドウ要件と
15 秒の待機を引き継ぎます。ユーザーがウィンドウで押すボタンそのものを、MCP から
アドレス指定しているだけです。

#### テンプレートを編集する

さらに五つの Tool が、実行の元になる定義そのものを書きます。上の八つと違い、これらは
ウィンドウを**通りません**: Backend 自身の Store に書き、WS handler と同じ
`pipelines.changed` / `stages.changed` / `roles.changed` イベントを Broadcast するので
（`pipeline_graph` は先に `pipeline.graph_changed` を送り、続いて Stage と Pipeline の
イベントを送ります）、開いている Pipelines ウィンドウは自分で更新されます。最初の三つの
読み取り側は `pipeline_list`、グラフは `pipeline_graph` の `get` で読みます。

| Tool | パラメータ | 動作 |
|---|---|---|
| `pipeline_define` | `op`, `pipeline_id`, `name`, `workspace_path` | Pipeline **テンプレート** — `pipeline_start` が走らせる、名前の付いた順序付き Stage 集合 — を作成・改名・削除・再シードします。ここでの操作は実行を開始も停止も前進もさせません。`{ok, op, pipelines, active_pipeline_id}` を返し、Pipeline を生む op（`create` / `rename` / `reset_builtin`）はさらに `pipeline` を返します。作成された Pipeline は空で、Active にもされないため、`stage_define` で Stage を与えるまで走らせられません。最後に残った一つの Pipeline は削除できません。また Pipeline を削除しても、既に始まっている実行は止まりも巻き戻りもしません — その実行は記録した `pipeline_id` と開いた Pane を保ちます。壊れるのは後からの再開で、指名しているテンプレートがもう無いからです |
| `stage_define` | `op`, `pipeline_id`, `stage_id`, `stage`, `ids`, `workspace_path`, `discard_graph` | 一つの Pipeline の中の **Stage** を追加・編集・削除・並べ替え・再シードします。Stage は一つの工程で、Pane になる Slot を持ちます: 各 Slot は CLI（`agent_key`）と Role（`role_key`）を指名し、その Pane が起動時に受け取る Kickoff テキストを持ちます。`pipeline_id` を空にすると **Active な** Pipeline を意味します。それはデフォルトの Pipeline（`pipeline_list` の `active_pipeline_id`）で、あなたが読んでいたものとは限りません — 明示してください。`{ok, op, stages, pipeline_id, pipelines, active_pipeline_id}` を返し、`upsert` はさらに `stage` を返します。Pipeline の最後に残った Stage は削除できません |
| `role_define` | `op`, `key`, `new_key`, `label`, `one_line`, `system_prompt`, `properties` | Slot がキャスティングする **Role** を作成・編集・改名・削除・再シードします。Role は名前の付いた System Prompt で、Slot は `role_key` で一つを指名し、その Slot が開く Pane はその Prompt で起動します。Role はマシン全体でグローバルです — Pipeline ごとでも Workspace ごとでもありません — なのでここでの編集はその Role を指名するすべての Pipeline に届き、範囲を絞る `workspace_path` もありません。`{ok, op, roles}` を返し、`upsert` と `rename` はさらに `role`、`rename` は `repointed_pipeline_ids` も返します。最後に残った Role は削除できません。既に起動している Pane は与えられた Prompt を保ちます。変更が届くのはその Slot で次に開かれる Pane であって、画面にあるものではありません |
| `pipeline_graph` | `op`, `pipeline_id`, `ops`, `graph`, `workspace_path` | Pipeline **テンプレート**をグラフとして読み書きします: Slot ノード（それぞれ一つの CLI Pane で、Stage Slot と同じ Agent・Role・Label・Kickoff・Commander のフィールドに加え、任意の `params` を持ちます）、Gate ノード（`pipeline_gate` が決めるまで実行はそこで止まります）、Trigger を、`main`・`reject`・`branch`・`error` のエッジでつなぎます。ノードは上流のすべてのノードを待ちます。グラフとして編集されたことの無い Pipeline は、`get` に対して Stage から導いたグラフ（`derived: true`）を返し、書き込むまで変わりません。`pipeline_id` を空にすると Active な Pipeline を意味します — 明示してください。`{ok, op, pipeline_id, graph, stages}` を返し、`get` はさらに `derived` を返します。不正なグラフは `error_code: "invalid"` で理由が `errors` に並び、何も書かれません。拒否された `apply` はさらに、元になった `ops[]` の要素を示す `op_index` を伴います。そのエラーは `ops[<i>] (<op>)` で始まり、未知の op・ノード種別・エッジ種別・`stageId` には存在するものの一覧が付きます |
| `pipeline_import_n8n` | `json`, `dry_run`, `default_agent`, `name`, `workspace_path` | エクスポートした n8n のワークフローを**新しい** Pipeline テンプレートに変換します。`json` はワークフローのリスト（`n8n export:workflow --all` が書き出す形式）でもかまいません。リスト内の他のワークフローから呼ばれない最初のものがメインで、他もあわせてインポートされ、Execute Workflow ノードはサブ Pipeline ノードになります。以前インポートしたワークフローは再利用され、呼び出しが戻ってくるループになるものは保留のままです（`report.subworkflows`）。`dry_run`（既定は `true`）は何も書かず、プレビュー用の `graph`、変換レポート `report`、認証情報のリスト `credentials` を返します。`dry_run: false` では新しい Pipeline を作ります — 既存のものは決して上書きせず、使用中の名前には ` (2)`、` (3)`… が付きます — グラフに加えて、マスク済みの元の JSON と認証情報のリストを保存し、後の二つはこのマシンにだけ残ります（設定バンドルのエクスポートには含まれません）。ほとんどのステップは CLI Agent が元のノードのパラメータから代行するため、結果は n8n と異なることがあります。`report.slots` は各 Slot の Kickoff 全文、`report.gates` は各 Gate のプロンプトを並べます。埋め込まれた秘密はすべて `<removed: add credential for …>` に置き換えられ、`report.secretsRemoved` にはノードとフィールドだけが載ります。インポートした Pipeline は、誰が開始しても実行のたびにその Pane に Navide Guard の外部コンテンツのマークが付きます。`{ok, dry_run, graph, report, credentials}` を返し、Pipeline を作ったときは `pipeline` と `pipelines` も返します。同じインポート（`json`・`name`・`default_agent` が同じ）を 10 分以内にもう一度送ると、コピーを作らず前回作った Pipeline を `reused` 付きで返します。n8n のワークフローでない入力は `error_code: "invalid"`、5 MB を超える入力は `"too_large"`、Pipeline ストアがグラフを拒否したときは `"refused"` で、そのインポートで書き込んだものは残りません |

**各 `op` が必要とする引数。** これらの Tool を最も誤用しやすいのがここです: `op` が他の
どの引数を必須にするかを決め、足りなければ `ok: false` と
`error_code: "missing_argument"` が返り、何も書かれません。知らない `op` は
`"bad_op"` です。

| Tool | `op` | 必要な引数 | 備考 |
|---|---|---|---|
| `pipeline_define` | `create` | `name` | 空の Pipeline を追加し、生成された id と共に返します。Active にはなりません |
| `pipeline_define` | `rename` | `pipeline_id`, `name` | その場で改名。id も Stage も変わりません |
| `pipeline_define` | `delete` | `pipeline_id` | 破壊的。実行中は拒否されます — 下記参照 |
| `pipeline_define` | `set_active` | `pipeline_id` | それを既定の Pipeline、つまり `pipeline_start` が `pipeline_id` 無しで呼ばれたときに走らせるものにします |
| `pipeline_define` | `reset_builtin` | `pipeline_id` | シードデータを持つのは組み込みの `default`・`maintenance`・`evolve-landing` だけです。その Pipeline のすべての Stage をシード集合で置き換え、描かれたグラフ（Gate・ループ・分岐）は捨てます — `evolve-landing` は代わりにシードのグラフに戻ります |
| `stage_define` | `upsert` | `stage` | 完全な Stage オブジェクト。`stage["id"]` で照合され、既存の id は上からマージされ（渡さなかったフィールドは元の値のまま）、新しい id は末尾に追加されます。Store は `id`（英数字・ハイフン・アンダースコア・ドットのみ）と空でない `slots` を要求します。形は `{id, title, short_title, question, description, sentinel, recommended_roles, allow_questions, doc_query, slots}`、各 Slot は `{agent_key, role_key, label, kickoff_body, is_commander}`。手探りで組み立てるのではなく `pipeline_list` から一つ読み出して編集してください — ただし `pipeline_list` は意図的に `kickoff_body` を省くので、それだけを元に組んだ upsert は、書き換えた Slot の Kickoff を空にしてしまいます |
| `stage_define` | `delete` | `stage_id` | Pipeline の最後に残った Stage に対しては拒否されます |
| `stage_define` | `reorder` | `ids` | 望む順序での Stage id。挙げなかった id は互いの相対順序のまま末尾に残り、未知の id と重複は無視されます。この順序が**そのまま**実行順です |
| `stage_define` | `reset` | — | 破壊的: `default` と `maintenance` には組み込みの Stage が戻りますが、自分で作った Pipeline には**何も戻りません** — こうして Reset された独自 Pipeline は空になり、走らせられなくなります。Undo は無いので、また欲しくなる可能性があるなら先に `pipeline_list` で読み出しておいてください。自分で作った Pipeline のグラフに Gate・差し戻しループ・分岐があるとそのグラフも失われるため、`discard_graph` が true でない限り Reset は `error_code: "graph_nonlinear"` で拒否されます — 先にユーザーに確認してください。組み込み Pipeline の Reset は常にグラフを含めてシードを復元します |
| `role_define` | `upsert` | `key`, `label`, `system_prompt` | `key` は小文字英字・数字・アンダースコア・ダッシュの 1〜32 文字。**Role 全体を置き換えます**: 渡さなかった `label` や `system_prompt` は空で書かれ、そして空は拒否されます — これが「中途半端な upsert が Prompt を消す」ことを止めている唯一のものです。`one_line` は Label の隣に表示される短い説明です |
| `role_define` | `rename` | `key`, `new_key` | 改名と、旧 key を指名していたすべての Stage Slot の張り替えを一手で行うので、Slot がどこも指していない中間状態は生じません。ここでの `label` / `one_line` / `system_prompt` は任意で、省いた分は既存の Role から引き継がれます。`key` が存在しない（`not_found`）、または `new_key` が既に使われている（`role_key_exists`）場合は拒否されます。二つの Role を統合すれば、片方の Prompt を黙って落とすことになるからです |
| `role_define` | `delete` | `key` | いずれかの Stage Slot がまだその Role を指名している間は拒否されます — 下記参照 |
| `role_define` | `upsert` / `rename` | `properties`（任意） | この Role の Slot が表示する設定フォーム: `{name, type, label?, description?, default?, options?, required?, displayOptions?}` のリストで、`type` は `string`・`text`・`template`・`number`・`boolean`・`options` のいずれか（`options` には `{value, label?}` の `options` リストが必要）。`displayOptions` は `{show?, hide?}` で、別のプロパティ名を、このプロパティを表示または非表示にする値に対応させます。省略すると Role の既存の properties を保ち、`[]` で消します。Slot はその値を `params` に保存します |
| `role_define` | `reset` | — | 破壊的: 独自のものも含めてすべての Role を捨て、組み込みの集合を戻します。シード集合に無い Role を指名していた Slot は、宙ぶらりんのままではなく空にされるので、Pipeline は生き残りますが、それらの Slot は Role を失い、キャスティングし直しになります。Undo はありません |
| `pipeline_graph` | `get` | — | `{graph, derived, stages}` を返します |
| `pipeline_graph` | `apply` | `ops` | 全か無かで適用される編集のリスト: `add_node`（`node` は `{id, kind: slot / gate / trigger / subpipeline, label?, position, slot?, gate?: {prompt?}}`、`after` / `before` のノード id で `main` エッジを張れます — 既存の `after`→`before` エッジは置き換えられ、つまりノードをそのエッジ上に挿入します）、`remove_node`（`id`、`reconnect?` で上流を下流につなぎ直す）、`update_node`、`move_node`、`add_edge`（`edge` は `{id?, from, to, kind?: main / reject / branch / error, maxLoops?, when?}`）、`remove_edge`、`set_gate`（`id`、`prompt?`）、`set_pin`（`id`、`pinned` — Pin された Slot は以降の実行で飛ばされ、最後の出力が再利用されます）、`set_retry`（`id`、`retry` は `{maxTries, waitMs?}` または `null` — Slot の失敗した試行（Kickoff が届かなかった、または Agent が `---NODE-FAILED---` を報告した）は同じ Pane で再実行され、`maxTries` の合計回数と `waitMs` の間隔はそれぞれユーザーの**設定 → パイプライン**の上限まで（既定 20 回、1800000 ms）で、同じ失敗が 3 回続くと実行は一時停止してユーザーに通知し、それ以外は使い切った後に error エッジか実行の失敗へ進みます）、`set_stage_meta`（`stageId` と、その層が導く Stage のメタデータ） |
| `pipeline_graph` | `set` | `graph` | `{version: 1, nodes, edges}`。グラフ全体を置き換えます |

**グラフの規則。** グラフの書き込みは `main`・`branch`・`error` エッジに閉路を作ってはいけません。唯一の
ループは `reject` エッジで、上流のノードを指し、`maxLoops` 1 以上（既定 2、**設定 → パイプライン**の上限まで、既定 100）を持つ必要が
あります。差し戻された Gate は reject エッジを遡り、そこから最大その回数だけ走らせ直し、
その後は実行が失敗します。Gate・reject ループ・層をまたぐエッジを持つグラフの Pipeline は
Stage リストとして表せないため、`stage_define` の `upsert`・`delete`・`reorder` は
`error_code: "graph_nonlinear"` で拒否されます — `pipeline_graph` で編集してください。
グラフがまだ線形の Pipeline ではそれらは動作し、グラフも追随します。

**サブ Pipeline。** `subpipeline` ノード（`subpipeline: {pipelineId, task?, wait?: true}`）は別の Pipeline を実行し、その完了を待ちます。実行はこのノードで一時停止し、その Pane は開いたままになります。子 Pipeline は同じ Workspace で通常の実行として動きます。子が完了すると、その最後のステップの要約と構造化出力がこのノードの出力になり、親は次の Stage から再開します。`task` は子のタスクで、空なら親のタスクを使います。`{{task}}`、`{{prev.summary}}`、`{{node.<id>.output}}` を使えます。子は親の実行の Guard taint を引き継ぎます。子が失敗するとこのノードが失敗し、Slot と同じように、その後リトライ（`set_retry`）するか error エッジへ進みます。親が待っている間、その Workspace では他の実行を開始できません。開始は親の名前付きで拒否され、resume か reset するまで続きます。中止すると子と親の両方が一時停止し、resume すると子、次に親の順で続きます。reset すると両方が消えます。Pipeline をまたぐ呼び出しはループにできず（A → B → A は保存時に拒否され、指定した Pipeline は存在しなければなりません）、入れ子はユーザーの**設定 → パイプライン**の階層まで（既定 5 実行）です。子の実行中、`pipeline_status` は `run_stack`（待機中の親）、`parent`、`depth` を返します。開いている Pane は各階層の分を合計した数になります。subpipeline ノードの無いグラフは、これまでとまったく同じに動きます。

**branch エッジと error エッジ。** どちらも Slot から出ます。`branch` エッジは `when` を
持ちます: 文字列なら、その Slot の Agent が独立した行に `---BRANCH:<code>: <value>---` と報告した値と
大文字小文字を区別せずに比べます（`"default"` は、その Slot の他の branch がどれも一致しなかったときに
通ります）。`{path, equals}` なら、Agent が `---OUTPUT-START:<code>---` と `---OUTPUT-END:<code>---` の行で
挟んで報告した JSON の一つのフィールドと比べます。`error` エッジは、その Slot が失敗したときだけ
通ります: Kickoff が Agent に届かなかったか、Agent が `---NODE-FAILED:<code>: <reason>---` と報告した場合です。
error エッジの無い Slot では、届かなかった Kickoff はこれまでどおり実行を失敗で終わらせます。
ノードは、入力のうち少なくとも一つが通ったときに実行されます。どの入力も通らなかったノードは
飛ばされ（`nodes` の値は `{status: "skipped", skipReason: "untaken"}`）、そのノードだけが
つながる先も同様に飛ばされます。`<code>` は Kickoff ごとに最後の行で示されるランダムなシグナルコードです。
これを含まないシグナルは数えないので、Kickoff のエコー、Agent が読んだファイルや Web ページ、取り込んだ
テンプレートで分岐を選んだり、出力を書いたり、ステップを失敗させたりすることはできません。Claude Code と
Codex のシグナルは CLI 自身のログにあるターンのテキストからだけ読み、画面は見ません。その他の CLI では
Kickoff より後の画面だけを読みます。Slot の Kickoff には、そのエッジに必要なシグナルの説明が付きます。Kickoff では
他のノードの出力を `{{node.<id>.output}}`（JSON 全体）や `{{node.<id>.output.<path>}}`
（一つのフィールド）で読めます。値が無ければ空になります。Stage は引き続き層ごとに実行されるため、
入力が揃ったノードでも、同じ層の無関係なノードを待つことがあります。branch エッジも error エッジも
無いグラフは、これまでとまったく同じに動きます。

**実行中に編集した場合。** その Workspace の実行が `running` 状態の間、
`pipeline_define` の `delete` と `set_active` は即座に拒否され、`reset_builtin` は
進行中の実行がその Pipeline を使っている間は拒否されます。`stage_define` の四つの op と
`pipeline_graph` の `apply`・`set` は**すべて**同じように拒否されます（`pipeline_import_n8n` の `dry_run: false` は `delete` と同じく、そのワークスペースに `running` 状態の実行がある間は拒否されます） — 実行中に編集された Stage リストは、その実行の足元で
流れを変えてしまうからです。拒否は `ok: false` と
`error_code: "pipeline_running"` で、何も書かれていません。実行は開始時に記録した
Pipeline と照合するため、その Pipeline を明示してもガードは抜けられません。他の
Workspace の実行や、別の Pipeline を走らせている実行には影響しません。
`workspace_path` はどのプロジェクトの実行を照合するかを指すもので、既定は呼び出し元
Pane の Workspace です。Pane を持たない呼び出し元が何も渡さなければ、ガードは一切
掛かりません。二つの実行の間に着地した編集は**次の**実行の動きを黙って変えるので、
それこそがユーザーに知らせるべきケースです。

`role_define` には実行ガードが**ありません**: Pipeline が走っていても Role の編集は
許されます。その `delete` は別のものでガードされます — いずれかの Stage Slot がまだ
その Role を指名している間は拒否され、その拒否（`error_code: "role_in_use"`）は該当の
Slot を `usages` に並べるので、`stage_define` の `upsert` で張り替えるか、改名に切り替え
られます。削除された Role を指す Slot は Role 注入に失敗し、その Stage の Pane は理由を
示すものが画面に何も無いまま空の Prompt の前で止まります。この拒否はそのためにあります。

この五つが返す他の `error_code` は `not_found` と `invalid`（Store が値を拒否した）です。
どの失敗でも何も書き込まれません。

### スケジューラ

CLI Pane への定時メッセージ。この 6 つの Tool は、スケジュールパネルの「NAVIDE JOBS」
（`scheduler.*` WS メッセージ）と同じバックエンドのスケジューラを操作するため、ここで作った
job はすぐにパネルにも表示されます —— 変更のたびに `scheduler.changed` がブロードキャスト
されます。job は **Navide の実行中にだけ** 発火します。App を閉じていた間に逃したスロットは、
次回起動時に一度だけ実行される（`catch_up: "once"`、既定）か、破棄されます（`"skip"`）。
無人実行はクォータを消費します：各 job は 1 日 `max_runs_per_day` 回（job 自身の policy の値、なければユーザーの設定。既定は無制限）までで、
失敗時は 30s → 1m → 5m → 15m → 60m でバックオフします。
この 1 日の回数と下表の agent の 2 つの実行回数（288 と 300）は、ユーザーが「設定 → スケジュール」で変更でき、無制限にもできます。
`scheduler_list` の `limits` が現在の値を返します（無制限なら `null`）。

| Tool | パラメータ | 内容 |
|---|---|---|
| `scheduler_list` | — | `{ok, jobs, now, limits}` —— 変更できない job も含めてすべてを返します。各 job には `owner`（`{kind: "user"}`、`{kind: "pane", pane_id, pane_name, workspace}`、`{kind: "external"}` のいずれか）、`updated_by`、`owner_gone`（作成した Pane が閉じられた）、`editable`（変更できるか）が付きます。`limits` は `{agent_enabled, agent_create_bursts, agent_min_every_ms, max_every_ms, agent_max_runs_per_day, agent_once_keep_ms, yours_enabled}`。`agent_min_every_ms` と `max_every_ms` はユーザーの現在の設定です（`max_every_ms: null` は上限なし） |
| `scheduler_upsert` | `job` | job を作成（`id` なし）または更新（`id` あり）。`{ok, job}` を返し、定義が不正なら `{ok: false, error}`。更新時は変える項目だけを送れば済みます：送らなかった項目は保存済みの値のまま、`policy` はキーごとにマージ、送った `action` は丸ごと検証されます。`schedule` は `{kind: "every", every_ms, anchor_ms?}`（`every_ms` は 60000 以上、「設定 → スケジュール」の最長間隔以下。既定は 366 日で、ユーザーは上限なしにもできます）、`{kind: "daily", at: "HH:MM", tz}`、`{kind: "weekly", days: [1..7], at, tz}`、`{kind: "once", at_ms}` のいずれか。`{kind: "once", in_ms}` も受け付け、保存時に `at_ms = now + in_ms` に換算します（現在より 1 分以上前、または 10 年より先は不可）。once job は一度だけ実行され、結果にかかわらずその後自動で無効になります。「1 時間後に起こして」は `every` ではなく `{kind: "once", in_ms: 3600000}` です。`action` は `{kind: "message", workspace, pane_id?, pane_name?, text}`、または `{kind: "pipeline_start", workspace, pipeline_id | pipeline_name, task}` です。後者は `pipeline_start` と同じ方法で Pipeline の実行を開始し、実行のたびに CLI Pane を開いてクォータを消費します。Pipeline は job の保存時に確認され（存在しないもの、または名前が複数に一致するものはその時点で `error_code: "pipeline_not_found"` で拒否されます）、実行ごとに改めて解決されます。ウィンドウは決して開きません。Workspace を開いているウィンドウが無い、Pipeline が見つからない・曖昧、またはウィンドウが開始を拒否した場合、その回はスキップではなくエラー（reason `no_window`、`pipeline_not_found` など）になります。`policy` は省略可能な `{catch_up, max_runs_per_day, timeout_s}`。Pane からの呼び出しでは `workspace` の既定は自分の Workspace で、Pane を指定しない action は呼び出し元自身の Pane が対象になります。対象にできるのは自分の Workspace の Pane だけです。更新できるのは自分が作成した job だけです |
| `scheduler_remove` | `id` | 自分が作成した job とその実行履歴を削除 |
| `scheduler_set_enabled` | `id`、`enabled` | 一時停止または再開。再開時は過ぎたスロットを実行せず、次のスロットを待ちます。時刻を過ぎた once job は再開できず `{ok: false, error}` を返すので、新しい時刻を設定してください。自分が作成した job のみ。再開は有効 job の上限に数えられます |
| `scheduler_run_now` | `id` | 今すぐ一度実行し、終了を待たずに `{ok, enqueued}` を返します。失敗バックオフを解除します。自分が作成した job のみで、この実行は agent の 1 日の合計に数えられます。Workspace を開いているウィンドウが無い `pipeline_start` job は、何も実行されないうちに `error_code: "no_window"` で拒否されます — 先に Workspace を開いてください |
| `scheduler_runs` | `id`、`limit` | 実行履歴（新しい順）：`{id, job_id, started_at, ended_at, status, reason, detail}`。どの job の履歴も読めます |

1 回の実行は `cli_send(open_target=True)` そのものです：placeholder に回収された Pane は
先に開かれ、作業中の Pane には通常どおりキューされます。`pane_id` は 1 つの Pane を固定し、
その Pane がもう存在しなければ実行は `target_gone` としてスキップされ、同名の別 Pane に
送られることはありません。その他のスキップ理由 —— `no_window`、`busy`（この job の前回の
メッセージがまだキューにある）、`budget`、および後述の `runaway` と `ended` —— は
エラーではなく、バックオフも起きません。

**所有権。** 各 job には作成者（`owner`）と最終変更者（`updated_by`）が記録されます。Navide の
ウィンドウで作った job はユーザーのもの、これらの Tool で作った job は呼び出した agent のもの
です。agent が更新・削除・一時停止／再開・`run_now` できるのは自分の job だけで、それ以外は
`{ok: false, code: "SCHEDULER_NOT_OWNER", owner, error}` を返します。例外はユーザーが求めた
場合です。Pane が `user_instruction` を渡せば（下の「ユーザーの指示による変更」を参照）、自分のもの
でない job（閉じた Pane の job を含む）も変更できます。渡さなければ、その変更はユーザーが確認する
リクエストになります。Navide 自身のシステム job はどちらでも拒否されます。こうして変更した job の
`updated_by` には呼び出した Pane が（`for_user: true` 付きで）記録されるので、Guard はその送信内容を
agent が書いたものとして扱います。削除した job はスケジュールパネルのごみ箱に 24 時間残ります。
一覧と実行履歴は誰でも読めます。Navide のウィンドウはユーザーとして動作し、どの job でも変更できます。job を作成した
Pane が閉じられると、job は動き続けますがユーザーの管理になり（`owner_gone: true`）、同名の新しい
Pane は引き継ぎません。パネルには「自分のものにする」が表示されます。作成者の記録が始まる前から
ある job はユーザーのものです。Pane が対象にできるのは自分の Workspace の Pane だけです
（それ以外は `{ok: false, code: "SCHEDULER_CROSS_WORKSPACE", error}`）。Pane の身元を持たない
呼び出し元（host や外部クライアント）も agent と同じ扱いで、すべて 1 つの `{kind: "external"}`
所有者を共有します。自分の Workspace を持たないため、Workspace の制限は適用されません。

**agent の job の上限**（ユーザー自身の job には上限はありません）：

| 上限 | 値 | 超えたとき |
|---|---|---|
| 作成の急増 | 1 つの agent が 10 分間に 20 件を超えて作成（削除して作り直す場合も数えます） | 拒否はしません。その agent の Pane に通知し、スケジュールパネルに 1 日表示します |
| 最短間隔 | `every_ms` ≥ ユーザーが「設定 → スケジュール」で設定した値（既定は 60000、つまり 1 分） | 保存は拒否（`limit: "min_every_ms"`） |
| agent の job 1 つの 1 日の実行回数 | ユーザーが「設定 → スケジュール」で設定しない限り無制限 | それより大きい `max_runs_per_day` の保存は拒否（`limit: "max_runs_per_day"`） |
| 暴走検知 | 10 分間に max(10, 3 × 予定回数) 回以上起動 | その job だけを 30 分保留（スキップ理由 `runaway`）し、作成した Pane に通知。agent によるその job の `run_now` は拒否（`limit: "runaway"`）。他の job はそのまま動きます |

job をまたいだ 1 日の合計はありません。1 つの job の問題で他の job が止まることはありません。

上限を超えると `{ok: false, code: "SCHEDULER_LIMIT", limit, max, used, error}` を返します。
`max` は境界値です（`min_every_ms` では最小値）。job が古くなって期限切れになることはありません。
繰り返し実行する job（`every`、`daily`、`weekly`）には `schedule.until`（ISO 8601 の日時または日付。
日付だけならその日の終わりで、job の `tz` で解釈）を付けられます。その時刻を過ぎると job は無効になり
（理由 `ended`）、一覧には残ります。更新時に省略すると既存の終了日時を保持し、`null` で消去します。
agent が終了日時のない繰り返し job を保存すると、応答に `advisory` が付きます（job は作成されます）。
agent の once job は実行から 30 日後に削除されます。

### ユーザーの指示による変更

ユーザーが決めるべき変更があります。自分のものでない job の変更・削除（上記）と、計画の承認です。
承認とは、`plan_update_stage` で承認前の計画を `approved`・`in-progress`・`done` にすること、または
`plan_create` で `approved`・`in-progress` から始めることです。これらの Tool は `user_instruction` を
受け取ります。ユーザーがその変更を求めたメッセージの `receipt:` の値（ユーザーからのチャットの
メッセージに付いています）か、自分の Pane にユーザーが直前に入力した行を表す `"local"` を渡します。
Telegram の許可リストにいる人からの個別メッセージは、誰からでもユーザー本人の指示として扱われ、
すぐ実行することも確認カードで承認することもできます。グループのメッセージは対象外です。
使える指示があれば変更はすぐ実行され、`{ok: true, status: "executed", results}` を返します。Navide は
これを記録し、何をしたかをチャット（またはウィンドウ）に伝えます。続けて呼んだ分は 1 通にまとまり
ます。指示を別の Pane に引き継ぐには `cli_send(on_behalf_of=<receipt>)` で送ります。受け取った Pane
には専用の receipt が渡ります。ユーザーから最大 3 手までで、別の Workspace には引き継げません。

指示がない、または使えない場合は `{ok: true, status: "pending_confirmation", request_id, reason}` を
返し、まだ何も変わりません。ユーザーが Navide かチャットで承認（全部または一部の項目）するか断ります。
結果は `change_request_status(request_id, wait_s)` で確認してください。待っている間に同じ変更を
繰り返さないでください。指示が使えないのは次の場合です。

- 30 分より前のもの、または別の Pane に出された指示；
- **その後に自分の Pane へほかの何かが入った場合**——別の Pane のメッセージ、スケジュールの
  メッセージ、貼り付けなど。指示はそれで始まったターンの間だけ有効です。ユーザーの指示を途中まで
  実行したところでメッセージが届いたら、残りの呼び出しはリクエストになります。再試行せず、残りを
  ユーザーに伝えるか、`change_request_status` の結果を待ってください。ただし、同じ人が同じチャットで
  続けて送った場合は例外で、前の指示は元の 30 分のまま有効です。続きのメッセージがまだ自分の Pane に
  届いていない間は、`cli_send(on_behalf_of=…)` は何も送らず `user-said-more` を返し、5 分を過ぎると自分の
  変更もユーザーに確認されます。ターンを終えて続きを読んでから判断してください。
  届いた後も `user-said-more` を返します。続きを確認し、指示がまだ有効なら、その応答にある receipt で送り直してください；
- 別の Workspace に及ぶ場合、または元に戻せないものを削除する場合（ボット、許可リストの人、発行者
  メンバー、プラグイン、共有リンク、計画とそのコメントや ToDo）。削除したスケジュールは 24 時間以内なら
  復元できるので、いくつでもそのまま削除されます。

このマシンが何を信頼するかを変える操作（ペアリング、デバイス、認証情報、鍵など）は、指示があっても
拒否されます。ユーザーが Navide で行うものです。

このゲートが対象にするのは MCP の Tool だけで、ファイルの直接変更は対象外です。たとえば計画ファイルを
直接編集しても、ゲートは通りません。

| Tool | パラメータ | 内容 |
|---|---|---|
| `change_request_status` | `request_id`、`wait_s?`（0–60） | 自分が出したリクエストの状態：`pending`、`completed`（`results` 付き）、`rejected`、`expired`（15 分後）、`failed`。照会できるのはリクエストを出した Pane だけです |

#### もともとユーザーに確認していたリクエスト

メインウィンドウにリクエストを出す Tool も `user_instruction` を受け取ります：
`channels_bot_remove_request`、`channels_bind`（別の Workspace の Pane を、すでに許可された人のチャット
に結び付ける場合）、`skills_install`、`skills_set_delivery`（配信先を広げる変更）、
`marketplace_request_install`、`marketplace_request_update`、`marketplace_request_rollback`、
`plugins_request_remove`、`plugins_enable`（ユーザーが無効にしたプラグイン）、`plugins_install_file_fill`、
`settings_set` と `settings_reset`（tier b）。使える指示があれば変更はすぐ実行され、
`{ok: true, status: "executed", results}` を返します。そうでなければ各 Tool はこれまでどおりの応答
（それぞれのリクエスト id と状態）を返し、リクエストもこれまでどおり Navide に表示され、対応する状態
確認の Tool（`channels_request_status`、`skills_install_status`、`marketplace_request_status`、
`settings_request_status`）も使えます。指示がチャットから来た場合は、そのチャットでも承認・拒否できます。

- **プラグイン**：指示、またはチャットのカードで「実行」を押すことは、その変更とカードに示された権限への
  ユーザーの承認として扱われ、Navide のメインウィンドウがインストールダイアログなしで実行します。署名は
  これまでどおり検証され、検証できないパッケージはインストールされません。署名の取り消し、未署名、
  権限一覧が取得できないことはカードで注意を促すだけで、拒否はしません。検証後の実際の権限がカードより
  多い場合はインストールせず、完全な一覧の新しいカードをチャットに送ります（`marketplace_request_status`
  は `superseded_by` を返します）。ユーザー自身の指示でインストールした場合は、実際に得た権限をチャットに
  伝えます。完了したか、できなかった理由はそのチャットに伝えられます。メイン
  ウィンドウが開いていなければ `error_code: "no-main-window"` を返します。実行時の応答には `approval_id` が加わります。`marketplace_request_status` で追ってください。
- `plugins_request_remove(delete_data)`：`false`（既定）はプラグインのデータを残し、`true` は削除します。
  指示がある場合やチャットで承認された場合、Navide はデータについて改めて尋ねません。プラグインの
  シークレットは常に残ります。
- ボットの削除では、実行の前にチャットへ知らせます。そのチャットはボットと一緒に切れることがあるため
  です。
- 何を渡してもメインウィンドウでユーザーだけが決めるもの：人の受け入れ
  （`channels_pairing_approve_request`）、ボットの追加、誰も許可されていないチャットやグループへの
  結び付け、プラグインのシークレットの削除（`plugins_disable(clear_secrets)`）、tier c の設定、指示のない
  Guard の切り替え。フォームの Tool（開発者申請・公開・取り下げ・Testplace 招待の `*_fill`）は、引き続き
  ユーザーが送信を押すのを待ちます。
#### アカウント、MCP サーバー、指示ファイル、Skills、グループチャット

これらの Tool は、ユーザーが Navide のウィンドウで管理しているものを変更します。どれも任意の `user_instruction` を受け取り、上のゲートを通ります。使える指示があればすぐに実行され、`{ok: true, status: "executed", ...}` と下表の項目を返します。指示がなければ先にユーザーが確認します。変更はすべて変更前と変更後とともに記録されます。MCP サーバーの env と header の値は返されることも記録されることもありません。

| Tool | パラメータ | 内容 |
|---|---|---|
| `cli_account_add` | `agent_key`、`name`、`scope=""`、`user_instruction` | ある CLI にアカウント行を追加します（`scope`：プロバイダーごとにアカウントを持つ CLI のみ）。サインインはユーザーが行います（`cli_account_sign_in`）。`profile` を返します |
| `cli_account_delete` | `id`、`agent_key`、`user_instruction` | アカウントを一つ削除します（`"__default__"` は組み込みの Default をサインアウトします）。サインイン中（`LOGIN_IN_PROGRESS`）、使用中のアカウント（`PROFILE_ACTIVE`）、Pane が使っている間は拒否されます |
| `mcp_servers_upsert` | `server`、`user_instruction` | Navide が接続するサーバーを一つ追加するか、同じ名前のものを置き換えます。他のサーバーはそのままです。env や header の値が `***` のもの、および `mcp_list` の表示どおりの `args` や `url` は保存済みの値を保ちます。ただし transport、コマンド、引数、URL、および同じ env や header の他の項目がすべて変わっていない場合に限ります（マスクされた `args` や `url` は、transport、コマンド、env、header が変わっていない場合）。それ以外ではマスクされた値は保存されず、値を求めることもありません。確認カードと回答の `keys_note` に件数が示され、ユーザーがこのコンピューターの Navide で入力し直します。stdio サーバーの追加や、stdio サーバーのコマンド・引数・env の変更は `mcp_server.command` です。このコンピューターでコマンドを実行するもので、他の変更と同じく `user_instruction` に従います。ウィンドウとチャットの確認カードには実行するコマンド（キーやパスワードと認識された引数は隠されます）と、値が隠された引数が表示されます。env の値は、名前や形が秘密に見えないものだけがこのコンピューターの確認カードに表示され、チャット、スマートフォン、`change_request_status` には名前だけが表示されます。`server`（値はマスク済み）と `revision` を返します |
| `mcp_servers_set_enabled` | `name`、`enabled`、`user_instruction` | それらのサーバーの一つをオンまたはオフにします |
| `memory_save` | `path`、`text`、`expected_modified`、`workspace_path=""`、`user_instruction` | `memory_list` が報告した指示ファイルを丸ごと書き込みます。`expected_modified` はそのとき得た `modified`（新しいファイルは 0）で、その後に変更されたファイルは `MEMORY_FILE_CONFLICT` になります。置き換えられた内容は `memory_restore` 用に保存されます |
| `memory_restore` | `path`、`expected_modified`、`workspace_path=""`、`user_instruction` | 前回の保存で置き換えられた版に戻します（もう一度戻すと元に戻ります） |
| `skills_create` | `name`、`description`、`user_instruction` | 共有ライブラリにスキルを作成します。`skill` を返します |
| `skills_save` | `name`、`fields`、`body`、`expected_revision`、`user_instruction` | Navide が作成したスキルを編集します：変更する frontmatter の `fields` と `body` 全体。`expected_revision` が古いと `SKILL_CONFLICT` になります |
| `skills_delete` | `name`、`user_instruction` | Navide が作成したスキルを削除します（システムのゴミ箱に移ります） |
| `skills_migrate_native` | `real_path`、`user_instruction` | CLI 自身のスキルを共有ライブラリに移し、元の場所にリンクを残します |
| `skills_restore_native` | `name`、`user_instruction` | 移したスキルを元の場所に戻します |
| `group_chat_create` | `name`、`members`、`workspace=""`、`commander_kind=""`、`commander_ref=""`、`budget_per_hour?`、`max_rounds?`、`offline_policy=""`、`summary_writer=""`、`user_instruction` | グループチャットを作成します。司会を指定しなければ最初のメンバーが司会をします。`chat` を返します |
| `group_chat_update` | `id`、`changes`、`user_instruction` | `name`、`commander_kind`、`commander_ref`、`budget_per_hour`、`max_rounds`、`offline_policy`、`summary_writer` を変更します |
| `group_chat_members` | `id`、`add?`、`remove?`、`modes?`、`user_instruction` | メンバーを追加・削除するか、メンバーのモード（`all` または `mention`）を設定します |
| `group_chat_delete` | `id`、`user_instruction` | グループチャットをメッセージごと削除します |
| `commander_create` | `name`、`agent=""`、`workspace=""`、`duty=""`、`account_id=""`、`model=""`、`effort=""`、`icon=""`、`color=""`、`pane_id=""`、`user_instruction` | 「指揮官を作成」ダイアログと同じように指揮官を作ります。`pane_id` がなければ新しいペインを開き（Navide のウィンドウがなければ先に開きます）、指揮官にできなかった場合はそのペインを閉じます。`pane_id` があればそのペインを指揮官にし、移るチャットのバインドとスケジュールの数をカードに示します |

スキルのオン・オフは `skills_set_delivery` の `enabled` で行います。

#### システムのスケジュール、Webhook トリガー、チャットの紐付け、クォータ切り替え、共有

同じゲートを通り、同じ `user_instruction` を受け取ります。`scheduler_system_list`、`pipeline_webhook_list`、`share_import_preview` は読み取りのみで、指示は不要です。Webhook のキーや GitHub の secret はどの応答にも含まれません。

| Tool | パラメータ | 内容 |
|---|---|---|
| `scheduler_system_list` | — | このマシンの crontab エントリと macOS のエージェントを、スケジュールパネルと同じように一覧します。変更できるのは `managed` が true のエージェントだけです |
| `scheduler_system_set_enabled` | `kind`、`target`、`enabled`、`user_instruction` | crontab エントリ（`kind: "crontab"`、`target` はその `raw` 行）またはエージェント（`"launchagent"`、そのラベル）をオンまたはオフにします。マシン全体に影響し、確認カードには実行するコマンドが表示されます。キーやパスワードと認識された引数は隠されます |
| `scheduler_system_remove` | `kind`、`target`、`user_instruction` | 完全に削除します。エージェントはアンロードされ plist が削除されます。一つの指示で削除できる数に数えられます |
| `pipeline_webhook_list` | — | Webhook トリガーとその状態、Navide が webhook を受け付けているかを一覧します。キーは含まれません |
| `pipeline_webhook_create` | `name`、`pipeline_id`、`kind="webhook"`、`workspace_path=""`、`events?`、`fields?`、`per_minute?`、`per_day?`、`approval_timeout_min?`、`no_gate=false`、`form_public=false`、`user_instruction` | オフの状態でトリガーを作成します。その run はツール呼び出しごとにユーザーの確認を待ちます。`no_gate`（承認なしでの開始）のときは、外部からのメッセージで確認なしにエージェントが動き出すことを、`form_public`（このコンピューター以外から開けるフォーム）のときは、URL を知っている人なら誰でも入力できることを、カードに表示します。キーは返されません。ユーザーが Navide の Webhook 設定でキーを交換すると表示されます。`trigger`、`problem`、`note` を返します |
| `pipeline_webhook_set_enabled` | `id`、`enabled`、`user_instruction` | トリガーをオン（実行できるパイプラインが必要で、そうでなければ `BINDING_REFUSED`）またはオフにします |
| `pipeline_webhook_set_unattended` | `id`、`unattended`、`user_instruction` | 「無人実行」をオンまたはオフにします。オン（`webhook.unattended_on`）のカードには、外部からのメッセージで確認なしにエージェントが動き出すことを表示します。チャットからの指示は断られ、カードは Navide のウィンドウにだけ表示されます |
| `pipeline_webhook_rotate` | `id`、`user_instruction` | トリガーのキーまたは GitHub の secret を交換し、古いものはすぐに無効になります。新しいものは返されません |
| `channels_unbind_many` | `pane_ids`、`user_instruction` | 複数の Pane のチャットの紐付けを一度に解除します。紐付けごとに一項目で、ユーザーは項目ごとに承認でき、それぞれ一つの指示で削除できる数に数えられます |
| `cli_failover_set_policy` | `mode`、`user_instruction` | クォータが尽きたときのアカウント切り替えを `off`、`notify`、`auto` に設定します。`policy` を返します |
| `share_rekey` | `link_id`、`user_instruction` | 共有リンクを同じ内容への新しいリンクに置き換えます（Navide Cloud が必要）。古いリンクは開けなくなります。新しい `url` を返します |
| `share_export` | `selection`、`name=""`、`description=""`、`user_instruction` | 選んだ Prompt、MCP サーバー、Skills、指示ファイルで設定バンドルを作ります。ディスクには何も書かず、バンドルは応答に含まれます。秘密の値は含まれず、MCP サーバーの args や URL のキーらしい値は伏せられます。伏せた数はカードと `masked_keys` に示され、インポートする人が補います |
| `share_import_preview` | `bundle` | インポートで何が起きるかを項目ごとに示します。何も書き込みません |
| `share_import_apply` | `bundle`、`selection`、`user_instruction` | 選んだ項目をインポートします。項目ごとにユーザーが承認できます。stdio の MCP サーバーを含むバンドルは `share.import_command` で、カードにこのコンピューターで実行するコマンドが表示されます |

#### Navide プラグイン

同じゲートと同じ `user_instruction` です。`plugins_pack_list` と
`marketplace_testplace_manage` の `versions`、`codes` は読み取りのみです。各変更はウィンドウのボタンと同じ関数で行われます。

| ツール | パラメータ | 内容 |
|---|---|---|
| `plugins_enable_all` | `include_user_stopped`、`user_instruction` | 設定の「すべて再開」：スイッチを停止前の状態に戻し、その停止で無効になったプラグインを有効にします。既定ではユーザー自身が停止したもの以外を再開し、`include_user_stopped: true` でユーザー自身が停止したものも再開します（カードでは分けて表示）。`resumed` と `failed`（プラグイン id）を返します |
| `plugins_set_network_strict` | `plugin_id`、`strict`、`user_instruction` | プラグインの「宣言済みのネットワークホストのみ許可」をオンまたはオフにします。オフ（`plugin.network_off`）のカードには、このプラグインがどのウェブサイトにも接続できることを表示します。チャットからの指示は断られ、カードは Navide のウィンドウにだけ表示されます。このスイッチは Guard のメインスイッチがオンの間だけ働き、応答には `guard_master` が入ります |
| `plugins_set_prerelease` | `plugin_id`、`enabled`、`user_instruction` | プラグインの「プレリリースを受け取る」をオンまたはオフにします。何もインストールされません |
| `plugins_set_notify_agents` | `plugin_id`、`allowed`、`user_instruction` | プラグインの「エージェント Pane に通知」をオンまたはオフにします。`agentNotify` を宣言したプラグインのみ。オン（`plugin.notify_agents_on`）のカードには、このプラグインがエージェントにメッセージを送れることを表示します。オフは `plugin.notify_agents_off` です |
| `plugins_restart` | `plugin_id`、`user_instruction` | プラグインを再起動します。再起動待ちの更新が切り替わります |
| `plugins_pack_list` | — | インストール済みのプラグインパック：`id`、`version`、`members`、`installedByPack` |
| `plugins_pack_remove` | `pack_id`、`members=[]`、`user_instruction` | パックをアンインストールします。`members`（その `installedByPack` のみ）に挙げない限りプラグインは残ります。1 つの指示で行える削除数に数えられます |
| `plugins_dev_reload` | `plugin_id`、`user_instruction` | 開発フォルダから読み込んだプラグインを再読み込みします。権限やバックグラウンドプログラムが変わった場合は、再読み込みで与える内容をカードに示し、その承認がユーザーの同意になります（ユーザーが承認したエージェントの依頼として記録）。承認までは何もアンロードせず、承認前にフォルダがまた変わったり移動したりした場合は再読み込みしません。カードにはフォルダを示し、ほかのプログラムが追加したフォルダならそのことも示します。`user_instruction` 付きなら信頼済みのフォルダはそのまま再読み込みし、ユーザーに届く結果のまとめに与えた権限を示します。ほかのプログラムが追加したフォルダは常にカードで確認します |
| `plugins_dev_remove` | `plugin_id`、`user_instruction` | 開発フォルダを Navide から外します。フォルダとそのファイルはディスクに残ります。1 つの指示で行える削除数に数えられます |
| `marketplace_testplace_join` | `code`、`user_instruction` | ユーザーから渡された招待コード（`tpi_`）または公開テストコード（`tpc_`）でテストに参加します。コードは確認カード、応答、記録のどこにも出ません |
| `marketplace_testplace_leave` | `plugin_id`、`user_instruction` | テストから抜けます。インストール済みのビルドは残ります |
| `marketplace_testplace_manage` | `plugin_id`、`action`、`code_id=""`、`version=""`、`user_instruction` | ユーザー自身のプラグイン：`versions` と `codes` は読み取り（コードそのものは含まない）、`code-revoke` はコード `code_id` を取り消し、`promote` はテストビルド `version` を Marketplace の審査に送ります（承認されると誰でもインストールできることをカードに示します）。コードの作成はユーザー自身の操作です（`USER_ONLY`） |

#### Navide のウィンドウとアプリ

同じゲートと同じ `user_instruction` を使います。`settings_app_update_status` と
`settings_app_update_check` は確認しません。各変更はウィンドウ自身のボタンやメニューと
同じ関数で行われ、その ui アクションは `ui_invoke` では拒否されます（`ui_dedicated_tool`）。

| ツール | パラメーター | 内容 |
|---|---|---|
| `settings_app_update_status` | — | Navide アプリの更新状態（`status`、`currentVersion`、`availableVersion`、`percent`）と更新設定 |
| `settings_app_update_check` | — | 新しい Navide バージョンを今すぐ確認します。ダウンロードはしません |
| `settings_app_update_download` | `user_instruction` | 確認で見つかった新バージョンのダウンロードを開始します（`app_update.download`）。進み具合は `settings_app_update_status` で確認します。待っているものがなければ `NOT_AVAILABLE` |
| `settings_app_update_install` | `user_instruction` | ダウンロード済みのバージョンをインストールするため Navide を再起動します（`app_update.install`）。すべての Pane が中断されるため、回答とユーザーへの要約を先に送り、数秒後に再起動します。ダウンロード済みのものがなければ `NOT_READY` |
| `settings_app_update_set` | `settings`、`user_instruction` | 更新設定を変更します：`autoCheck`、`autoDownload`、`autoInstallOnQuit`、`notifyOnCheckFailure`、`retryDownload`（真偽値）、`channel`（`stable`/`beta`）、`checkFailureThreshold`（1-10）、`downloadRetryCount`（0-5）、`installTimeoutSeconds`（5-120）。`app_update.settings`。チャンネルを `beta` に切り替える場合は `app_update.channel_beta` で、カードに beta 版は十分に検証されていない旨が表示されます |
| `workspace_reorder_tabs` | `order`、`workspace=""`、`user_instruction` | ワークスペースのタブを新しい順に並べます（すべてのタブ id を 1 回ずつ）。`tab.reorder` |
| `window_detach_group` | `group`、`workspace=""`、`user_instruction` | タブグループ（id または名前）を独立したウィンドウで開きます。`window.detach_group` |
| `cli_minimize_pane` | `target`、`minimized`、`pane_id=""`、`user_instruction` | Pane をサイドバーに最小化、または元に戻します。`pane.minimize` / `pane.restore` |
| `cli_collapse_pane` | `target`、`collapsed`、`pane_id=""`、`user_instruction` | Pane を折りたたむ、または展開します。`pane.collapse` / `pane.expand` |
| `cli_mute_pane` | `target`、`muted`、`pane_id=""`、`user_instruction` | Pane の通知をミュート、または解除します。`pane.mute` / `pane.unmute` |
| `workspace_recent_pin` | `path`、`pinned`、`user_instruction` | 最近のワークスペースでピン留め、または解除します。`workspace.pin` / `workspace.unpin` |
| `workspace_recent_remove` | `path`、`user_instruction` | 最近のワークスペースの一覧から外します。フォルダーには触れません。`workspace.remove`、1 つの指示でできる削除の数に含まれます |

### CLI の権限

| Tool | パラメータ | 動作 |
|---|---|---|
| `cli_permission_settings` | `yolo`, `workspace_path`, `reason`, `user_instruction` | CLI に権限プロンプトをスキップさせるグローバルスイッチを読む、または変更します。引数なしで呼べば読むだけ、`yolo=false` はすぐに切ります。`yolo=true` は `settings_set("agentTeam.yolo", true)` として扱われ、その応答を返します。ユーザー自身の指示のレシートがあればすぐ書き込み、なければユーザーがカードで確定します。開いているペインは再起動したときに反映されます。ウィンドウ自身の応答 `{ok, result, error}` を返し、`result` は `{yolo, agents}`。`agents` は CLI ベンダーごとに一件で `{agent, mode, skipFlag}` です。`ok` が false で `error_code: "ui_no_window"` は、尋ねられる Navide ウィンドウが開いていなかったことを意味します |

「Yolo」は、Navide が Spawn 時に CLI へ渡す権限バイパスのフラグ（claude の
`--dangerously-skip-permissions` と、各ベンダーの相当品）に対する Navide 側の呼び名です。
これを有効にするとは、Navide が起動する CLI が、ユーザーの Workspace でファイルを編集し、
シェルコマンドを実行し、ネットワークにアクセスする前に尋ねるのをやめ、自分の判断で動く
ということです。それはユーザーが下す判断です — 自分の作業をプロンプトの先へ通すために
有効化してはいけません。

**これは Pipeline スコープでも Workspace スコープでもありません。** アプリ全体で
**一つ**の設定で、ユーザー設定と共に保存され、CLI を起動するすべての経路が読みます:
手で開く Pane、Pipeline の Slot、ウィンドウ内蔵の CLI パネル、再開も復元も同じです。
変更が効くのは**それ以降**に起動される CLI で、既に走っているプロセスは起動時のフラグを
保ち続けるため、オフにしても既に動いている Pane には遡って届きません。ここでの
`workspace_path` は**アドレス指定専用**です: どのウィンドウに尋ねるかを選ぶだけで、
変更の適用範囲を決めるものではありません。どのウィンドウも同じ答えを返し、どれを通して
書いてもすべてに届くため、既定は呼び出し元 Pane のウィンドウで、Pane を持たず何も
指名しない呼び出し元は開いているどれか一つのウィンドウに当たります。別のパスを渡せば
届くようなプロジェクト単位版は存在しません。

**`yolo` だけを読むと誤解します。** 各ベンダーは自分の `mode` を持ち、それはグローバル
スイッチを**上書きします**: `inherit` は従い、`force-on` と `force-off` は無視します。
つまり `yolo: true` はすべての CLI がバイパスすることを意味せず、`yolo: false` もどれも
しないことを意味しません。CLI ごとの答えは `agents[].skipFlag` — そのベンダーが今まさに
起動されるときに実際に付くフラグで、空文字列は「付かない」です。バイパスフラグを一切
持たないベンダー（grok、opencode、pi）は、スイッチがどうであれ常に空です。

### 設定

| ツール | パラメータ | 内容 |
|---|---|---|
| `settings_list` | `category`, `tier`, `query` | エージェントが見られる設定の一覧。各項目は `{key, title, category, tier, scope, settings_path, description, type, range, unit, default, value, safer, agent_access}`。tier c の設定には `type`、`default`、`value` がない |
| `settings_get` | `key` | 一覧と同じ形の 1 件と、直近 3 件の変更（`recent_changes`） |
| `settings_set` | `key`, `value`, `reason` | 設定を 1 つ変える。tier a：`{status: "applied", previous, value, change_id}`。tier b：`{status: "needs-user", approval_id, expires_at}`。tier c：`error_code: "settings_human_only"` と `settings_path` |
| `settings_reset` | `reason`、`key` または `change_id` | 既定値に戻す（`key`）か、1 件の変更を元に戻す（`change_id`）。階層の判定は `settings_set` と同じ |
| `settings_request_status` | `approval_id`, `wait_s` | tier b の変更の状況：`pending`、`completed`（`change_id` 付き）、`rejected`、`failed`、`expired` |

エージェントが触れる設定は、型・範囲・既定値・階層とともに 1 つの登録表
（`settings_registry.py`）に載っています。載っていないキーはこれらのツールには存在しないので、
ユーザー設定の文書全体を書き換えることはできません。変える前にユーザーに確認してください。
`reason` は必須で、ユーザーに表示されます。

- **tier a** — ユーザー自身の使い勝手だけに関わり、すぐ戻せるもの（停止したプロセスの通知、テスト worker の上限、リソースの通知など）。すぐに書き込みます。すべてのメインウィンドウに、誰が何をどの値からどの値に変えたかが「元に戻す」ボタン付きで表示され、変更は設定の監査記録に残ります。`settings_reset` に `change_id` を渡しても元に戻せます。
- **tier b** — 他のペイン、コスト、セキュリティ、外部サービスに関わるもの（自動回収、同時に動かす CLI の上限、Navide プラグインの上限、スケジューラと Pipeline の上限、チャットのメッセージ頻度、メッセージログの保存期間、Guard、権限のバイパス `agentTeam.yolo` と CLI ごとの `agentTeam.cliPermission.<cli>`、Guard の許可プレフィックス `guard.allow_prefixes`）。値は変わりません。メインウィンドウに「エージェントが入力」と示した下書きが表示され、ユーザーがそこで確定か却下を選びます。`settings_request_status` で追ってください。
- **tier c** — 信頼、ペアリング、鍵（信頼済みの SSH ホストとコンテナ、デバイス、認証情報、App Lock）。どのツールも変更できず、値も一切返しません。`ui_invoke` の `ui.settings.open` でユーザーのためにページを開いてください。
- **Guard**（`guard.enabled`）は Guard のメインスイッチです。オフにすると、エージェントが実行するコマンドは確認されず、プラグインのネットワーク制限も無人実行の Webhook の確認も止まります。その下の**危険なコマンドを確認**（`guard.commands_enabled`）でコマンドの確認だけを切り替えられます。次の項目もそれぞれ切り替えられ、ユーザーがオフにしない限りオンです。
  - **別のメッセージが届いたらもう一度確認する**（`guard.recheck_enabled`）。
  - **キーとパスワードを隠す**（`guard.mask_enabled`）：チャットやペアリングしたスマートフォンに送る内容と、送れなかったものの記録。
  - **AI レビューに自分の設定を使う**（`guard.review_enabled`）。エディターの AI 書き換えがプロジェクトの内容を読むときにも適用されます。
  - **Git の表示中にプロジェクトのプログラムを実行しない**（`guard.git_enabled`）。オフにすると、プロジェクトの Git を表示するときに接続することもあります。`guard.review_enabled` がオンの間、AI レビュー自身の読み取りは保護されたままです。

  どれもオンもオフもこのコンピューターでしか切り替えられません。どのチャットからの指示も断られ（`not-from-a-chat`）、ユーザーがペインに入力した指示ならすぐ切り替わり、指示がなければユーザーが Navide のウィンドウで確定します。チャットには送られません。

`safer` を持つ設定は方向で階層が決まります。安全側への変更（上限を下げる、保存期間を延ばす）は tier a としてすぐ反映し、逆方向はユーザーの確認が必要です。変更できるのは CLI ペインだけで（それ以外は `pane-caller-required`）、記録にそのペインが残ります。依頼はメモリ上にあり、バックエンドを再起動すると消えます。これらのツールが扱うのはこのマシンの設定だけです。

### ウィンドウですでにできる変更

これらのツールは、ユーザーが Navide のウィンドウですでに行える変更を行う。どれも省略可能な `user_instruction` を取り、同じ変更ゲートを通る：

- **有効な `user_instruction` がある**（ユーザー本人があなたの Pane に出した指示に付く受領 id：許可されたチャットからの Telegram メッセージ、またはユーザーがその Pane に最後に入力した内容を指す `"local"`）：すぐに実行する。指示の原文とともに記録され、指示の出どころに要約が返る。
- **ない**、または成り立たない（別の Pane のもの、30 分より古い、3 回を超えて転送された）：まずユーザーに確認する。応答は `{ok: true, status: "pending_confirmation", request_id}` で、Navide（と連携した Telegram チャット）に確認カードが出る。ユーザーの判断は `change_request_status(request_id, wait_s)` でわかる。1 つの指示で 20 件を超えて削除する場合や、Pane のワークスペース外に及ぶ場合も、先に確認する。

実行された変更は `{ok: true, status: "executed", ...}` に、下表のフィールドを付けて応答する。

| ツール | パラメータ | 内容 |
|---|---|---|
| `share_extend` | `link_id`, `ttl_days=7`, `user_instruction` | 共有リンク 1 つを今から `ttl_days` 日（1〜30）開けるようにする（Navide Cloud が必要） |
| `share_revoke_all` | `user_instruction` | このアカウントの共有リンクをすべて取り消す（Navide Cloud が必要） |
| `cli_account_rename` | `agent`, `profile_id`, `name`, `user_instruction` | CLI アカウント 1 つの名前を変える。`"__default__"` は組み込みの Default、`""` で名前を消す。`name` を返す |
| `cli_account_reorder` | `agent`, `slot_ids`, `user_instruction` | 自動切り替えでアカウントを試す順番。`[]` で残りクォータ順に戻す。`slotOrder` を返す |
| `workspace_set_display_name` | `display_name`, `workspace_path=""`, `user_instruction` | ワークスペースの表示名。`""` でフォルダ名に戻す。フォルダ自体の名前は変えない |
| `cli_reorder_pane` | `target` または `pane_id`, `before`, `user_instruction` | Pane 1 つを `before` の Pane の位置へ移す（同じワークスペースとタブ）。サイドバーでのドラッグと同じ |
| `plugins_settings_set` | `namespace`, `name`, `key`, `value`, `user_instruction` | インストール済みプラグインが宣言した設定 1 つを、設定フォームと同じ方法で書く。プラグインのシークレットは設定ではなく、ここからは触れない |
| `plan_delete` | `rel_path`, `workspace_path=""`, `user_instruction` | プランを削除する（システムのゴミ箱へ移る） |
| `plan_set_archived` | `rel_path`, `archived`, `workspace_path=""`, `user_instruction` | プランをアーカイブする、または戻す |
| `plan_rename` | `rel_path`, `new_name`, `workspace_path=""`, `user_instruction` | プランのファイル名を変える。`new_name` は `release-notes_3fa2c1.html` のような形 |
| `plan_set_pinned` | `rel_path`, `pinned`, `workspace_path=""`, `user_instruction` | プランをプラン一覧の先頭にピン留めする、または外す。ピンはこのマシンにだけ残り、開いているプラン一覧にはすぐ反映される |
| `devices_block` | `device_id`、`reason=""`、`user_instruction` | 別のマシンをブロックする（アカウントウィンドウの「ブロック」と同じ）。どのルールよりも先に拒否される |
| `devices_unblock` | `device_id`、`user_instruction` | ブロックを解除する。マシンはルールでの判断に戻り、既定は拒否 |
| `devices_unpair` | `device_id`、`user_instruction` | 別のマシンとのペアリングを解除して相手に伝える。ブロックはそのまま。このマシン自身は不可（`forbidden`） |
| `devices_defer` | `device_id`、`user_instruction` | 判断待ちのペアリング済みマシンを「今はしない」にする。使える範囲は変わらない |
| `devices_rebuild_trust` | `user_instruction` | このマシンが信頼の記録を読めなくなったときにやり直す。ペアリングはすべて失われる |
| `guard_rules_change` | `action` とその引数、`reason`、`user_instruction` | 設定 → セキュリティと同じように Guard のルールを 1 つ変える。`action` は `rules.add`（`kind`、`pattern`、`level`、`note`）、`rules.remove`（`id`）、`terminal.set_category`（`id`、`enabled`）、`add_pattern`（`kind`、`pattern`）、`remove_pattern`（`id`）、`add_exemption`（`rule`、`pattern`）、`builtin.set_level`（`id`、`level`）、`branches.remove`（`name`）のいずれか。厳しくする変更はすぐ書き込み（`status: "applied"`）、Guard をゆるめる変更は `guard_allow.<action>` として変更ゲートを通る。Guard のオン・オフは変えない |
| `plan_edit_note` | `rel_path`, `note_id`, `text`, `workspace_path=""`, `user_instruction` | ユーザーが書いたレビューノートの本文を変える |
| `plan_delete_note` | `rel_path`, `note_id`, `workspace_path=""`, `user_instruction` | レビューノートを 1 つ削除する |
| `plan_edit_todo` | `rel_path`, `todo_id`, `content`, `workspace_path=""`, `user_instruction` | Todo 1 つの本文を変える（状態は引き続き `plan_update_todo`） |
| `plan_delete_todo` | `rel_path`, `todo_id`, `workspace_path=""`, `user_instruction` | Todo を 1 つ削除する |

ここの `plan_*` ツールは Plans プラグイン 1.4.0 以降が実行する。古いプラグインでは `PLUGIN_UPDATE_REQUIRED` を返し、何も変えない。このマシンが何を信頼するかに関わる変更（ペアリング、デバイス、認証情報、鍵、App Lock、同期）は、指示があっても拒否される：ユーザー本人がウィンドウで行う。

## Resources

三つの読み取り専用 URI です。Resource は Client がユーザーの代わりに一覧・読み取り
するもので、会話に添付するのは人の行為であり Agent が説得されて行うものではありま
せん。そのためこの三つは厳密に読み取り専用であり、いずれも既存の Tool が提供する
データの別の見え方であって、二つ目の実装ではありません。

| URI | 名前 | 何を返すか |
|---|---|---|
| `navide://workspace/plans` | `workspace_plans` | `{workspace_path, plans}` — 自分の Workspace の `.agent-team/plans/` にある Plan Document の索引。`plan_list` が返すのと同じ一覧を JSON で |
| `navide://workspace/plan/{rel_path}` | `workspace_plan` | 一つの Plan Document: `{rel_path, meta, html}`。`plan_read` 自身のパスガードを通して読まれます |
| `navide://panes` | `panes` | 指示を送れる CLI Pane。`cli_list_targets` が返すのと同じ名簿を JSON で |

Resource の読み取りは Tool 呼び出しとまったく同じように認証されます: 同じ呼び出し元
が解決され、配線されていない呼び出し元は同じように拒否されます。二つの Workspace
Resource は呼び出し元自身の Workspace を取り、別のプロジェクトを指名するパラメータ
はありません。したがってこれらは Pane 呼び出し元のためのもので、Pane 識別を持たない
外部 Client には解決すべき Workspace がありません。

**`rel_path` は URI の単一セグメントです。** SDK は Template パラメータを `[^/]+` で
マッチするため、生の `/` を運べません: 素のファイル名はそのまま使えますが、完全な
`.agent-team/plans/<file>` 形式は Percent-encode が必要です
（`.agent-team%2Fplans%2F<file>`）。値は解決される前に decode されますが、それこそが
ガードを飾りでなく実効的なものにしています — `%2E%2E%2F` はファイルシステムに届く
時点で `../` であり、`plan_read` は plans サブツリーから出るパスをすべて拒否します。

## Prompts

**ユーザー**が埋める三つのテンプレートであって、モデル向けの説明ではありません:
Client はこれらを人に、たいていはスラッシュコマンドとして提示し、返ってきたものが
その人のメッセージに挿入されます。したがって各プロンプトは、送信されればそれ単体で
成立する、埋め込み済みの指示としてレンダリングされます。

| Prompt | 引数 | 何を求めるか |
|---|---|---|
| `delegate_to_pane` | `target`, `task` | `target` がアドレスする CLI Pane に `cli_send` で `task` を送り、自分で作業せずに止まって返事を待つこと。そのアドレスが名簿に無ければ先に `cli_list_targets` を実行し、似た名前を推測せずどの Pane のことかユーザーに尋ねること。送るメッセージの中で、`target` に対し完了したら `cli_send` で報告するよう伝えること |
| `start_pipeline` | `task` | この Workspace の Pipeline を `task` に対して開始すること。ただしその前に `pipeline_status` で既に実行が進行中でないかを、`pipeline_list` でどの Stage が開かれるかを読み、何が開かれようとしているかをユーザーに伝え（これは CLI クォータを消費します）、go の合図を待つこと。その後、実行が本当に開始されたかを報告し、されなかった場合はウィンドウが挙げた理由を述べること |
| `review_plan` | `rel_path` | `rel_path` の Plan Document を `plan_read` で読み、レビュアーとして通し、Plan が主張していることはコードと突き合わせて確認すること。発見は一件につき一つ、行動に移せる具体性で `plan_add_note` によって Document 自身に記録し、ここで報告するだけにしないこと。最後に、その Plan が現状のまま承認できるかを述べること |

## Pane の id は Pane より長く生きる

CLI Pane の接続 URL は Pane が生成された瞬間に一度だけ書かれ、CLI プロセスは動いて
いるかぎりそれを持ち続けます。その中の `pane=<id>` はその瞬間の Pane id です。そし
て Pane id は中のプロセスではなく Pane そのものに属します。ウィンドウのリロード、
Run Group のデタッチ、そしてそれを戻す操作は、いずれも動き続けている同じ CLI の周り
に Pane を作り直して新しい id を与えるので、URL には古い id が残ります。

その古い id は今も有効です。ウィンドウがその行き先を記録するため、古い id を持つ呼
び出しは「そのプロセスが実際に結びついている Pane」として応答されます。`plan_*` が
既定にする Workspace も、`cli_list_targets` の `you` も、`cli_send` が裸の名前と自
分宛て送信を判定する identity も同じです。二度リロードしても連鎖は切れず（各ホップ
は現在の Pane に畳み込まれます）、id が Pane について別の Workspace に移ることは決し
て許されません。

id は identity であると同時にアドレスでもあります。`cli_send`、
`cli_send_and_wait`、`cli_read_log`、`cli_get_status`、`cli_wait_idle` はいずれも
`pane_id` を取り、それぞれのアドレス引数の代わりに使われます。同じ Workspace で名前
を共有する二つの Pane の一方に届く唯一の方法がこれです。両方に一致する名前は推測さ
れるのではなく `ambiguous-target` として拒否されるからです。解決は同じテーブルを通る
ので、リロードやデタッチを越えて生き延びた id は、それが付いていった先の Pane を指し
ます。越えられないのは**新しい** CLI の周りに作り直された Pane です。その経路は以前
の id を一切申告しないため、これらの Tool は `unknown-pane-id` を返します。これは
「`cli_list_targets` から新しい id を読み直せ」であって、「その Pane はもういない」で
はありません。リモートの Pane の id は別のマシンのレジストリが鋳造したもので、ここで
言う id ではないので、クロスデバイスの宛先は依然として名前で指定します。

Pane の [Push Channel](inter-cli-messaging.md#push-channel) もおおむね同じように付
いていきますが、一つ例外があります。ウィンドウのリロードでは保持され、デタッチされ
たウィンドウから Run Group が戻る場合も保持されます。しかし**デタッチ**では保持され
ません。Pane を渡す側のウィンドウが、受け取る側が Pane を要求する前に Pane を——そ
して Channel も一緒に——手放すためで、デタッチされた Pane はその CLI を再起動するま
で Channel が存在しなかった頃と同じく入力欄に打ち込まれます。claude Pane は影響を受
けません。その hook は次のターン終了時に自分で張り直します。

どの id をどの id が引き継いだかは Navide のウィンドウが申告し、そのまま信用されま
す。デタッチの最中は申告される id がまだ生きていて、手放そうとしているウィンドウが
所有しているため、「生きている Pane に対する主張」と「正当な引き継ぎ」はバックエン
ドから区別できず、拒否ではなくログに記録されます。取り返しがつかない一点だけは別途
拒否されます。接続中のウィンドウがミラーしている Pane は、誰が要求しても Push
Channel を手放しません。

引き継ぎを伴わずにその警告が出る既知のケースが一つあります。Run Group の一つがデタ
ッチされている状態でメインウィンドウがリロードすると、その Group が別の場所にあると
知る前にその Group の Pane を復元してしまい、子ウィンドウの id を一時的に主張しま
す。ウィンドウに知らされた時点で自動的に是正され、子ウィンドウの Push Channel が奪
われることはありません。

いまも拒否されるのは、どこも指していない id です。Pane が閉じられたか、それを所有し
ていたウィンドウが忘れられるほど長く不在だった場合です。名乗れる identity が残って
いないので、このエンドポイントのすべての Tool が `this pane's id is stale` と答えま
す。対処は Pane を開き直すことです。（これは上のキュー中メッセージに付く `stale` と
は別物で、あちらは「2 分以上待っている」ことしか意味しません。）

これは下の Tool **リスト**の問題とは別です。リストは Client が接続時に取った
スナップショットで Navide には更新手段がありませんが、id は呼び出しのたびに Navide
が解決しています。

## Tool リストは一度だけ読まれる

MCP Client は接続時に Server の Tool リストを尋ね、Navide の `/plan-mcp` はその後
それを変更することがありません。つまり **Client がその瞬間に見たものが、そのまま
持ち続けるもの**になります。

- **CLI Pane** は、その CLI Process の起動時にリストを Snapshot します。Navide が
  更新されたときすでに動いていた Pane は、もう存在しない Backend と話している状態
  です。新しい Navide が追加した Tool やパラメータを取り込むには、Pane を開き直して
  ください。
- **外部 Client** は、再接続するまでリストを保持します。いずれにせよ Connection URL
  は再起動をまたぐと変わる（Port は起動時に選ばれる）ため、これは通常それだけで
  解消します。

アップグレード後、Navide はそれを一度だけ知らせます。ステータスバーの Announcement
フィードに「MCP tools may have changed」という項目が現れ、置き換えられた Version を
示します。これは、この Backend が実際に前回とは異なる Version で起動したときにだけ
現れます。初回インストール時にも、通常の再起動時にも現れません。

### なぜ Navide は Client に通知しないのか

Protocol にはこのための仕組みがあります。Server が `tools.listChanged` Capability を
宣言し、Tool の集合が変わったときに `notifications/tools/list_changed` を送ると、
それを扱う Client は Session の途中でリストを読み直します。Navide がこれを使えない
理由は、互いに独立した 2 つあります。

**Transport に Push する先がありません。** `/plan-mcp` は streamable HTTP を
Stateless モードで、JSON 応答で動かしています。Transport は Request ごとに構築されて
破棄され、開いたままの Stream は保持されません。この構成では、Server 発の通知が
Client へ届く経路がありません。MCP SDK はそれを長命な Stream 宛に送ろうとし、
見つからず、破棄します。届くようにするには Session 指向のモードで動かす必要があり、
それはこの Endpoint が意図的に持たない状態です。（2026-07-28 版の仕様は Protocol
レベルの Session を廃し、これらの通知を Client が開く `subscriptions/listen` Stream
へ移しました。どちらにせよ開いたままの Stream です。）

**半分の CLI は無視します。** 各 Client 自身のソースまたはドキュメントに対して確認、
2026-08-17:

| CLI | `list_changed` で Tool リストを読み直すか？ |
|---|---|
| Claude Code | する（2.1.0 以降） |
| GitHub Copilot CLI | する |
| OpenCode | する |
| Grok | する |
| Codex CLI | しない — 通知を Log に記録するだけで何もしない |
| Cursor（`cursor-agent`） | しない — 更新は `/mcp` による手動操作 |
| Qwen Code | しない — この Fork は上流の Gemini CLI にある Handler を落としている |
| Kimi CLI | しない — 通知処理そのものがない |

いずれにせよ通知すべきことは何もありません。`/plan-mcp` の Tool はすべて Import 時
に登録され、その集合は Backend の実行中に変わらないからです。Pane を開き直すことが
解決策のすべてであり、だからこそ工学的に回避するのではなくドキュメントに記して
います。

## CDP デバッグ（エスケープハッチ）

Settings → MCP → External access には **Chrome DevTools Protocol** の Toggle も
あります（[`src/main/cdp-debug.ts`](../../src/main/cdp-debug.ts)、設定は
`userData/cdp-debug.json`）。有効化には App の再起動が必要で — Electron は
`--remote-debugging-port` を App の Ready 前に設定した場合しか受け付けません —
デバッグ Port は `127.0.0.1` にのみ Bind されます。

これは Fallback であって主要な統合経路ではありません。上の Tool カタログが
カバーするものはすべてそちらを使ってください。CDP が存在するのはカバーされない
もののためです。実際にレンダリングされたウィンドウのスクリーンショットを撮る、
登録された `ui.*` Action がないものを操作する、といった用途です。できることの
大きさゆえに（下記参照）、最後の手段として扱ってください。

## セキュリティモデル

| これを有効にすると… | …こうなります |
|---|---|
| **Allow external MCP clients** | 有効な間、このマシン上で動作するあらゆるものが Navide を制御できます。Pane の Spawn と Close、開いているどの Workspace のどの CLI Pane への指示送信、Plan/Git/Pipeline ウィンドウのオープン、そして別の Pane の会話 Log の読み取りです。 |
| **CDP debug** | 有効な間、このマシン上で動作するあらゆるものが Navide の Renderer 内で任意のコードを実行できます。どの Tool 契約にも縛られない、完全なリモートデバッグアクセスです。 |

実務上の注意:

- どちらの Toggle も `127.0.0.1` にのみ Bind され、LAN やリモートへ露出することは
  ありません。ただし共有マシンでは、「このマシン」には他のすべてのローカル
  ユーザーアカウントと、あなたの権限で動作する他のすべての Process が含まれます。
- 外部 Token は Bearer Secret です。Connection URL を持つ者は誰でも、Token を
  再生成するまで完全な外部アクセスを持ちます。Token は App Data Directory 配下の
  `plan_mcp_auth.json` に平文で保存されます。
- これらの Tool を通じた Filesystem への書き込みは、Backend の他の部分が使うのと
  同じ Path Guard（`fs_service._resolve_safe`）で引き続き制限されます。Plan Tool は
  Workspace の `.agent-team/plans/` の内側にしか書き込めません。UI Action と CDP
  には同等の Sandbox がありません。UI Action は `App.vue` の Handler が行うことを
  そのまま行い、CDP は無制限のコード実行です。
- それを必要とした作業が終わったら、外部アクセスと CDP は元どおり無効に戻して
  ください。どちらも既定で有効にしておくことを意図したものではありません。

関連: Navide 全般の Local-first なデータ姿勢については
[プライバシーとデータフロー](privacy.md)を、すべての Pane が自動的に得る二つの
方向については App 内の Settings → MCP にある「說明」タブを参照してください。
