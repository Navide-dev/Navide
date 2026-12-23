# プライバシーとデータフロー

[English](../en-US/privacy.md) | [繁體中文](../zh-TW/privacy.md) | 日本語 | [ドキュメント](README.md)

Navide は **Local-first** ですが、常に完全オフラインという意味ではありません。Electron Application、Python Backend、Terminal Session、非公開の Project Intelligence、Workspace State、Orchestration Logic はお使いのマシン上で動作します。外部 Service を有効化または利用すると、データが端末外へ送られる場合があります。

## Navide がローカルに保存するデータ

有効な機能に応じて、Navide は次を保存します。

- `<workspace>/.agent-team/` 内の、ユーザーごとに非公開の Project Intelligence と Run Artifact
- Application Data Directory 内の Role、Pipeline、Recent Workspace、UI Setting、Analyzer Setting、AI Provider Setting
- Application Data Directory 内の Host 管理 Plugin Storage Partition。認証済みの Plugin/Package ごとに分離され、Workspace Scope では認証済み Workspace ごとに分離されます。Navide や Plugin Registry へ送信されません
- Local CLI Log から得た Token Attribution と Deduplication Metadata
- Local の `navide.db` 内の、サードパーティ Navide Plugin の Activity Log（`plugin_activity`）：Plugin、`namespace.method`、時刻、Workspace、許可／拒否／失敗、Workspace 相対の File Path（Workspace 外の Path は `<outside-workspace>` のみ。File の内容は保存しません）、Shell 呼び出しは実行ファイルと Subcommand のみ。詳細は 7 日間、その後は日ごとの件数のみ 90 日間保持します。同梱の Plans、Git、Mini-IDE は記録しません。この端末の外へは送信されません
- Local の `navide.db` 内の、pane がオフラインの間に届いたチャットメッセージのプレビュー（`channels.wake_kept`、再起動をまたぐ場合は `channels.wake_lost`）：バインドされたチャットから pane がオフラインの間に届いた各メッセージの先頭 40 文字で、送られなかったメッセージをチャットに伝えるために使います。マスクせずにそのまま保存するため、メッセージの先頭に機密があればそれも保存されます。メッセージが pane に送られた時、またはチャットに伝えた時点で削除し、チャットのバインド解除や bot の削除時にも削除します。bot が無効の間は、再び起動するまで保持します。この端末の外へは送信されません
- 任意の AI Provider API Key。制限された File Permission（対応 System では `0600`）で保護された Local Settings File に保存
- Claude Code と Codex の API キーアカウント：キー本体と、各アカウントのローカル記録（アカウント名、キーの末尾 4 文字、月間予算メモ、自動切り替えの選択）。キーの保存先は [認証情報](#認証情報) を参照
- アプリのデータフォルダー内の `workbench.json` にあるアクションボタンと、あなたが承認した Repository の `.navide/workbench.json` のバージョン。どちらも Repository には書き込まれません

Navide は既定では利用状況を何も収集せず、Navide Account も必要としません。匿名の利用統計とクラッシュレポートは、あなたがオンにした場合にのみ送信されます。[匿名の利用統計とクラッシュレポート](#匿名の利用統計とクラッシュレポート)を参照してください。

## 非公開の Project Intelligence

`.agent-team/` は、その Local Workspace を使う個々のユーザーに属します。Git から除外され、人間の Team Member 間で State を同期するためのものではありません。Private Prompt、Task Context、Session Identifier、Agent Output、Run Event、Handoff、Token Summary、将来の Coordination Metadata が含まれる場合があります。

`.agent-team/` を `.gitignore` から削除したり、意図的に作成した Project Documentation の代わりとして公開したりしないでください。Artifact を共有する必要がある場合は、必要な Specification、Decision、Report、Patch、Evidence だけを Review して Export してください。

将来の Portability Feature では、Redaction と Selection Control を伴う明示的な Local Export/Import を使用すべきです。Navide は Private Project Intelligence を暗黙に Cloud または Repository State へ変えてはなりません。

## アプリの接続先とオフにする方法

| 接続 | 接続先 | タイミング | オフにする方法 |
|---|---|---|---|
| アップデートの確認 | dl.navide.dev（接続できない場合は GitHub） | 既定でオン | 「更新を自動で確認」。設定 › システム › アップデート または 設定 › システム › プライバシーとネットワーク |
| Navide マーケットプレイスの信頼状態の更新 | server.navide.dev/registry、または承認した self-hosted Registry | Navide マーケットプレイスの Navide プラグインがインストールされている間、起動時と 15 分ごと。既定でオン | 設定 › システム › プライバシーとネットワーク の「Navide マーケットプレイスの信頼状態の更新」。オフでも、Navide プラグインのインストールや更新時には信頼状態をその場で一度確認します |
| Navide Cloud 接続 | サインイン先の Navide Cloud サーバー | サインインした後のみ。アプリのバージョン、デバイス名、デバイス ID を送信 | サインアウトすると停止します |
| 自分で開始する操作 | Navide マーケットプレイスの検索、共有リンク、Skills のインストール | 押したときのみ | 不要 |
| 匿名の利用統計とクラッシュレポート | server.navide.dev/telemetry/v1 | 既定でオフ。同意した後のみ | 設定 › システム › プライバシーとネットワーク の「匿名の利用統計」と「クラッシュレポート」 |

## 匿名の利用統計とクラッシュレポート

Navide は既定では何も収集しません。初回起動時に確認は表示されず、設定 › システム › プライバシーとネットワーク の「Navide と共有（初期設定はオフ）」にある 2 つのスイッチは、あなたがオンにするまでオフのままです。

- **匿名の利用統計**（週 1 回）：機能の利用回数、CLI の種類ごとの呼び出し回数、使用した pane の数、4 つのグループに分けたエラー回数。数値はすべて範囲で表します。加えて、アプリのバージョン、アップデートチャンネル、OS、アーキテクチャ。
- **クラッシュレポート**（クラッシュ後の次回起動時）：クラッシュの種類、理由、終了コード、固定のエラーコード、アプリのバージョン、OS、アーキテクチャ、回数。

送信しないもの：あらゆる内容、プロンプトや応答、ファイルの内容、パス、リポジトリ／ワークスペース／pane の名前、Navide プラグイン名、アカウント、メールアドレス、ホスト名、デバイス識別子、キーやトークン、エラーメッセージの本文、スタック、minidump。

各レポートには、アカウントやデバイスとは無関係なランダムのインストール ID が含まれ、送信済みのデータの削除に使われます。削除後は新しい ID に置き換わります。

どちらかのスイッチをオンにする前に、送信される内容そのもの（実際に送信されるものとバイト単位で同一）が表示され、「同意してオンにする」を押したときだけオンになります。「内容をプレビュー」でいつでも確認できます。「送信済みのデータを削除」を押すと、アプリ内からサーバーの現行データにある送信済みのデータをすぐに削除できます。スイッチをオフにするときも、一緒に削除するかどうかを確認します。

データは HTTPS でのみ `https://server.navide.dev/telemetry/v1` に送られ、CDN を経由せず、日本の東京に保存されます。サーバーのロードバランサーはアクセスログを保持しません。サーバーは利用統計を 12 か月、クラッシュレポートを 90 日間保持した後に削除します。
<!-- TODO(q27): IP retention pending infra/log review -->
自動バックアップは 7 日間保持され、デプロイ前に作成したデータベースのスナップショットは 30 日後に自動で削除されます。データを削除すると、すべてのコピーが 30 日以内に削除されます。

Navide のモバイルアプリは統計を一切送信しません。

## 外部と通信する可能性がある機能

| 機能 | 送信先の可能性 | 関係するデータ |
|---|---|---|
| Coding Agent CLI | CLI Vendor または設定された Model Provider | Prompt、選択した Context、Tool Result、Provider 定義の Telemetry |
| Cloud AI（Inline 編集と Code Review） | Anthropic、OpenAI、Google、Groq、DeepSeek、Mistral、xAI、Custom Endpoint | 選択したコード、Prompt、Model Parameter |
| API キーアカウント | キーを発行したベンダー（Anthropic または OpenAI） | キー本体。CLI の呼び出し時と「キーをテスト」を押したときに送られます。[認証情報](#認証情報)を参照 |
| Context7 Injection | Context7 と MCP Distribution/Runtime Dependency | 検出された Library Name と Documentation Query |
| Web Search | Search Provider | Search Query Text |
| Git Operation と Issue Detection | 設定された Git Host。Local `git`、`gh`、`glab` CLI 経由 | Repository/Issue Data と、CLI または Host Account Flow が扱う Credential |
| Update Check | dl.navide.dev（接続できない場合は GitHub Releases） | Application Version と通常の Network Metadata。既定でオン。[アプリの接続先](#アプリの接続先とオフにする方法)を参照 |
| Navide Cloud へのサインイン | サインイン先の Navide Cloud サーバー | このマシンのホスト名（デバイス名として使用） |
| Plugin Registry Trust Refresh | 選択した Official Registry、または明示的に承認した self-hosted Registry | インストール済み marketplace plugin の namespace/name。Refresh では Plugin Source や Archive を送信しない。既定でオン。設定 › システム › プライバシーとネットワーク でオフにできる |
| 匿名の利用統計とクラッシュレポート | server.navide.dev/telemetry/v1 | 既定でオフ。[匿名の利用統計とクラッシュレポート](#匿名の利用統計とクラッシュレポート)を参照 |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP Server | 設定された MCP Server と、それが利用する Service | Server の Tool と Configuration に全面的に依存 |
| チャットチャンネル | pane を紐付けたチャットプラットフォーム（Telegram、Slack、Discord など）とそのチャットの全メンバー | チャットから送られたメッセージへの返信。ミラーの詳細度が「チャットへの返信のみ」より上なら、ローカル入力、各ターンの結果、委任内容、子 pane も含む。マスクされるのはそのチャンネル自身のボット認証情報だけで、プロンプトや結果に含まれる API キーなどの秘密情報はそのまま送信される |

Private Code や規制対象 Data を送信する前に、各 Provider の Policy を確認してください。

### デバイス間メッセージ

Navide アカウントにサインインして別のデバイス上の pane 宛にメッセージを送ると、
メッセージ本文は送信前にそのデバイスの公開鍵で封印されます。Navide の Relay は
それを保存して転送するだけで、読み取ることはできません。対応する秘密鍵を持って
いないためです。

Relay が*見える*のは、メッセージの周辺にある Metadata です。送信側と受信側の
Device id、両端の Workspace ラベルと pane 名、配信状態、タイムスタンプです。
Session Directory も保持しており、これによってデバイス同士が互いを見つけます。

Workspace の絶対ファイルシステムパスは公開**されません**。以前は公開されていました。
Session Directory が `workspacePath` をそのまま持っており、実際にはアカウント名を
含むローカルパス全体でした。現在、デバイスは代わりに Salt 付きの Digest を公開
します。Salt はインストールごとに生成され、ローカルの Credential Vault に保存され、
マシンの外へ出ることはありません。そのため Digest は同じ Workspace の pane を
まとめるには十分安定していながら、Relay や他のデバイスがそれをパスに戻すことは
できません。Salt なしの Digest では不十分です。パスは短く構造が非常に規則的なので、
辞書攻撃で破られてしまうためです。

Workspace の*ラベル*（フォルダーの basename）と pane 名は引き続き読めます。これらは、
リモートの agent が入力する必要のある `<device>/<workspace>/<pane>` アドレスの
2 つの部分であり、隠すと名前によるデバイス間のアドレス指定そのものがなくなって
しまい、保護にはなりません。さらに減らすには、ユーザーが選ぶ別名が必要です。

Production Git Package は Host 所有の argv Allowlist を通して `git`、`gh`、`glab`
をローカルで実行します。Navide がこれらの Service を Proxy したり、Repository
を Navide へ Upload したりすることはありません。Local CLI が Remote Operation
または Issue Query を実行すると、設定された Remote、CLI Login、Provider Policy
に従って GitHub または GitLab が Data を受け取る場合があります。Git Account
Credential は Host の保護された Local Account Store または CLI 自身の Credential
Flow に残り、Plugin Renderer Storage には書き込まれません。分離された v2 Git
Renderer が受け取るのは非 Secret の Account Metadata と Workspace Binding State
だけです。Remote Git Operation では、Host が Backend 呼び出しの直前に Bound
Credential を注入します。Workspace に Host Account の Binding がない場合でも、v2
は Host 所有の Interactive Credential Flow を使用できます。Host は Operation ごとに
Opaque で Instance-bound な Owner を作成し、Git の Prompt を発行元の正確な Git
View に転送し、Response を受け入れる前に Request Ownership を検証します。入力
された Secret はその Exchange の間だけ保持され、Plugin Storage には保存されません。
別の View または別の Workspace からの Credential Response は拒否されます。

インストール済みの marketplace plugin がある間、Navide は Application 起動時と
15 分ごとに、その Plugin の namespace/name を選択した Registry へ送信します。
これは、署名済みの Trust Metadata を取得し、Revoke された Publisher や Package を
検出してインストール済み Plugin を隔離するためです。送信先は設定した Registry URL
で決まります。Official URL を使う場合は App に Pin された Official Registry を、
self-hosted URL を使う場合はユーザーが明示的に承認した URL と Root だけを使います。
この Refresh で Plugin Source、Package Archive、Workspace File を Upload することは
ありません。

Navide は、再起動後の Check に使うため、最新の署名済み Trust Snapshot を Plugin
Installation とともにローカルに保持します。Registry 自身の Request Log の保持は、
その Registry の管理に委ねられます。設定 › システム › プライバシーとネットワーク
で「Navide マーケットプレイスの信頼状態の更新」をオフにするか、インストール済みの
marketplace plugin をすべて削除すると、この Data Flow は停止します。Navide プラグインの
インストールや更新時には、信頼状態をその場で一度確認します。その他の外部
Service の Data Flow は、それぞれの設定に従います。

Navide Plugin の Uninstall は、Cleanup が成功した後にその Plugin の Local Storage
を削除します。後で再インストールしても復元されません。同梱の Git Plugin の
Preference も、認証済みの Package と Workspace Storage Partition を使用します。
Upgrade 時には、以前の Active Snapshot を新しい Candidate に複製し、Rollback 用に
旧 Snapshot を保持する場合があります。

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active pane process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## 認証情報

Agent CLI の Credential は各 CLI の Configuration に残ります（API キーアカウントは例外で、下記のとおりです）。Cloud AI Key を Navide に入力すると、AI 機能（Inline 編集、Code Review）で利用できるようローカル保存されます。Settings Export では API Key と Token を Redact します。

**API キーアカウント**（Claude Code と Codex）。キーはこのコンピューターにのみ保存されます。

| キー | 保存場所 |
|---|---|
| macOS の Claude Code | ログインキーチェーンの項目 |
| Linux の Claude Code | Navide のデータフォルダー内の所有者のみ読める File。暗号化されておらず、キーチェーンでもありません |
| Windows の Claude Code | このバージョンでは利用できません |
| macOS と Linux の Codex | Navide のデータフォルダー内のアカウント用フォルダーにある所有者のみ読める `auth.json`。暗号化されておらず、キーチェーンでもありません |
| Windows の Codex | 同じ File を、Windows アカウント用に DPAPI で暗号化 |
| Codex のアカウントが使用中のとき | Codex 自身の `auth.json` にも保存されます。所有者のみ読める File で暗号化されておらず、Codex はここから読み取ります |

Navide のローカルのアカウント記録にあるのは、名前、キーの末尾 4 文字、毎月の予算メモ、自動切り替えの設定だけで、キー本体はありません。

キーの送信先は、発行元のベンダーだけです。

- CLI は呼び出しのたびに、CLI に設定された宛先へキーを送ります。既定では Claude Code は Anthropic、Codex は OpenAI です。Claude の API キーアカウントのフォルダーには Claude の `settings.json` のコピーが置かれるため、そこで別のエンドポイントを設定していれば、そのエンドポイントにも送られます。
- **キーをテスト** は、ベンダーがキーを受け付けるかを確認するため、`api.anthropic.com` または `api.openai.com` にモデル一覧のリクエストを 1 回送ります。ボタンを押したときにだけ実行されます。

キーは Navide Cloud を経由せず、Cloud 同期、設定のエクスポート、共有バンドル、Navide のメッセージにも含まれません。MCP Tool がキーを返すことはなく、`cli_accounts_list` が示すのはどのアカウントが API キーアカウントかだけです。

**ペイン内のプログラムはキーを取得できます。**Claude のペインは、アカウント用フォルダーにある小さなヘルパー `navide-api-key-helper` を通じてキーを取得します。ヘルパー自体はキーを持ちませんが、実行するとキーを出力するため、そのペインで動くプログラムや Agent も実行できます。Codex の `auth.json` は、あなたの権限で動くものなら何でも読めます。ペインで動くものからキーが隠されているとは考えないでください。アカウントを削除するとキーはこのコンピューターから消えますが、ベンダーの管理画面で失効させるまでキーは有効です。

**Portable Credential**（`claude setup-token` が出力する Token などを貼り付けるもの）は Navide 0.2.32 で廃止されました。使っていた Device では、0.2.32 の初回起動時に暗号化して保存していた値、その暗号化に使った Key、旧バージョンがクラウド同期から取得したコピーを消去します。使っていない Device には何もしません。

アカウントの Credential と Key はご自身の Machine から出ることはありません。Settings → Sync に 「認証情報とキー」セクションはなく、古いビルドでオンのまま残った「認証情報とキー」のスイッチはオフとして扱われ、Navide Cloud はどのバージョンから送られた Credential の Record も受け付けません。MCP 設定は、同期を有効にした場合、どの Server をインストールしたか（名前、Transport、Command、引数、URL、オン/オフ、環境変数と Header の名前）だけを同期します。環境変数と Header の値、および URL や引数に含まれる Credential（`user:password@` の部分、`api_key=` のクエリ値、`ghp_…` などの Token、`--token` の次の値）はご自身の Machine から出ることはなく、空のまま送られ、各 Machine で入力します。同期される内容は Machine 上で暗号化してからアップロードされ、サーバーは復号キーを持ちません。

Local File Permission は、同じ Machine 上の他 User による偶発的 Access を減らしますが、Malware、Compromised User Account、Unrestricted Agent、Backup、同等権限の Process からは保護しません。

## Agent の権限

External CLI が独自 Sandbox を提供して有効化しない限り、Agent は現在のユーザーの OS 権限で実行されます。Navide は現在、完全な Workspace Sandbox を提供していません。

YOLO Mode は CLI の Confirmation または Sandbox Protection を回避する場合があります。信頼でき、Version Control された Workspace でのみ使用し、後から Command と Diff を確認してください。

## Agent CLI のために開くローカルポートとファイル

一部の CLI は、ターミナル入力とは別の経路で CLI 間メッセージを受け取ります。Navide は起動時に、その経路に必要なものをそれらの pane に渡します。すべてこのマシン上のものです。CLI 自身が提供する loopback 限定の HTTP ポート（`opencode`、`kilo`）、または CLI が監視する、Navide のアプリケーションデータディレクトリ内の pane ごとのファイルです。ここにあるものは何もマシンの外へ出ません。

`opencode` pane のポートにはパスワードがありません。その CLI 自身のインターフェースが、自身のサーバーに対して認証できないためです。そのため、あなたの権限で動いている任意のプロセスがその pane を操作できます。`kilo` pane のポートは、その環境変数で渡される pane ごとの秘密情報で保護されます。

`qwen` pane のファイルには、送られた各メッセージのテキストが平文で保存されます。pane を閉じると削除され、バックエンドが中断されて残ったファイルは、次回の Navide 起動時に削除されます。

`claude` pane の経路は、代わりにその CLI 自身の設定ファイルにある hook です。この hook には、Navide がアプリケーションデータディレクトリ内の所有者のみ読めるファイルに保管している秘密情報が含まれ、これがその hook をこのマシンがインストールしたものと示します。ほかのユーザーは読めず、マシンの外へ出ることもありません。

これらはすべて CLI ごとで、Settings → CLI Agents → Push channels でオフにできます。オフにすると、それらの pane へのメッセージは従来どおりターミナルに入力されます。トレードオフの全体は [CLI 間メッセージ](inter-cli-messaging.md) を参照してください。

## Context Handoff

Agent 間の Handoff には Task Context と前 Stage の Output が含まれる場合があります。Automatic Secret Scrubbing は、まだ完全な Security Boundary ではありません。他の Agent へ渡される可能性がある Prompt、Generated Plan、Log、File に Credential を置かないでください。

## ローカルデータの削除

Active Session を停止した後、Workspace の `.agent-team/` Directory から Private Project Intelligence を削除できます。削除すると Source Repository は残りますが、Resumability、Run History、Attribution、蓄積 Context が失われる場合があります。Application 全体の Setting と History は Navide Application Data Directory にあります。保持したい Configuration は削除前に Backup してください。

Vulnerability の報告については、[Security Policy（英語）](../../SECURITY.md)を参照してください。

## Token Monitor local records

Token Monitor reads local Claude transcripts to summarize turn timestamps, session identifiers, models, and token counts. Its in-memory cache contains these summaries rather than prompt or response text. Local transcript records are not assigned to the current account because their account ownership cannot be verified.

Successful observations from the existing Claude quota polling service are saved in the application data directory as `claude-quota-history.sqlite3`. Records contain an account-slot identifier, observation time, plan type, quota percentages, and reset-window metadata; they contain no credentials or conversation text. Recording prunes observations older than 180 days and limits the database to 50,000 samples. This history is local to this installation and is not uploaded by Token Monitor. Opening or refreshing the monitor adds no external API or CLI requests; the existing usage service retains its own polling behavior.

### MCP による Skills インストール

GitHub public skill の準備では、repository、ref と通常の接続 metadata を `api.github.com` に送り、解決した commit の archive を `codeload.github.com` から取得します。入力は `owner/repo` または HTTPS の `github.com/owner/repo` URL です。Private repository、任意のダウンロード URL、redirect は拒否します。GitHub の認証情報を追加せず、取得時にローカル skill 内容をアップロードしません。システムの proxy 設定は適用される場合があります。ローカルの準備は指定した skill ディレクトリだけを読み、GitHub へ接続しません。

準備した bytes は backend メモリに保持され、15 分後または再起動時に失効します。有効なパッケージは最大 8 件で、メモリには別に最大 8 件の軽量な完了記録を保持します。インストールは確認済み snapshot を使用し、元のファイルを再読込せず既存の共有 Skills ルートに書き込みます。スクリプトや plugin hooks は実行しません。記録が残っている間の再送は元の結果だけを返し、再書き込みしません。記録は元の preview の期限で失効するか、それより先に破棄される場合があります。その後の再送は missing/expired を返し、再インストールしません。Inspect／prepare は skill の文章、ファイル情報、出所パスを要求した coding agent に返すため、CLI 自身のデータポリシーに従いモデルプロバイダーへ送られる可能性があります。パッケージに秘密情報を含めないでください。

Skills sync が有効なら、条件を満たす内容と配信設定を既存フローでペアリング済みデバイスへ同期できます。選んだパッケージは Skills 内容 export と同じ上限（64 ファイル、各 256 KiB、合計 512 KiB）を使用しますが、上限内であることは同期完了を保証しません。Backend が生成した source、digest、時刻の記録はローカルの Navide marker に残り、編集や再起動後も保持されます。Export／Skills sync には含まれません。

### MCP による Navide マーケットプレイスの照会

`marketplace_search` と `marketplace_detail` は、Navide マーケットプレイスのページと同じリクエスト（検索テキスト、カテゴリ、ページ、またはパッケージ名）を Navide アプリから設定済みの Registry に送らせます。`plugins_list_installed` は外部に何も送らず、ローカルの一覧を読むだけです。3 つとも結果（公開されている掲載データと、インストール済み Navide プラグインの id・バージョン・状態）を要求元の coding agent に返し、その CLI のデータポリシーに従って、設定されたモデルプロバイダーがそれを受け取る場合があります。

### MCP による Navide マーケットプレイスへの依頼

`marketplace_request_install`、`_update`、`_rollback` を使うと、Navide アプリは `marketplace_detail` と同じ方法でパッケージを照会します。依頼ツールはすべてローカルのインベントリを読みます。依頼は、依頼した pane の名前とワークスペース、エージェントの理由とともに、判断されるか期限切れになるまでバックエンドのメモリに保持され、Navide のウィンドウでユーザーに表示されます。`plugins_disable` と `plugins_enable` は外部に何も送りません。依頼、判断、無効化、有効化はすべて navide.db にローカルで記録され（`plugin_agent_actions`：プラグイン、操作、呼び出し元の種類、pane ID、pane 名、ワークスペース、結果）、30 日間保持され、その後は最新の 10,000 行が残ります。
