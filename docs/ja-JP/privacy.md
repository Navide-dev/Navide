# プライバシーとデータフロー

[English](../en-US/privacy.md) | [繁體中文](../zh-TW/privacy.md) | 日本語 | [ドキュメント](README.md)

〔2026-12-30〕訂正：このページでは、Settings Export で API Key と Token が Redact されると記載していました。実際に伏せられるのはよくある形式のもので、すべての種類を認識できるわけではありません。Export した File を共有したことがある場合は、Key や Token が含まれていないか確認してください。

Navide は **Local-first** ですが、常に完全オフラインという意味ではありません。Electron Application、Python Backend、Terminal Session、非公開の Project Intelligence、Workspace State、Orchestration Logic はお使いのマシン上で動作します。外部 Service を有効化または利用すると、データが端末外へ送られる場合があります。

## Navide がローカルに保存するデータ

有効な機能に応じて、Navide は次を保存します。

- `<workspace>/.agent-team/` 内の、ユーザーごとに非公開の Project Intelligence と Run Artifact
- Application Data Directory 内の Role、Pipeline、Recent Workspace、UI Setting、Analyzer Setting
- Application Data Directory 内の Host 管理 Plugin Storage Partition。認証済みの Plugin/Package ごとに分離され、Workspace Scope では認証済み Workspace ごとに分離されます。Navide や Plugin Registry へ送信されません
- Local CLI Log から得た Token Attribution と Deduplication Metadata
- Local の `navide.db` 内の、サードパーティ Navide Plugin の Activity Log（`plugin_activity`）：Plugin、`namespace.method`、時刻、Workspace、許可／拒否／失敗、Workspace 相対の File Path（Workspace 外の Path は `<outside-workspace>` のみ。File の内容は保存しません）、Shell 呼び出しは実行ファイルと Subcommand のみ。詳細は 7 日間、その後は日ごとの件数のみ 90 日間保持します。同梱の Plans、Git、Mini-IDE は記録しません。この端末の外へは送信されません
- Local の `navide.db` 内の、pane がオフラインの間に届いたチャットメッセージのプレビュー（`channels.wake_kept`、再起動をまたぐ場合は `channels.wake_lost`）：バインドされたチャットから pane がオフラインの間に届いた各メッセージの先頭 40 文字で、送られなかったメッセージをチャットに伝えるために使います。マスクせずにそのまま保存するため、メッセージの先頭に機密があればそれも保存されます。メッセージが pane に送られた時、またはチャットに伝えた時点で削除し、チャットのバインド解除や bot の削除時にも削除します。bot が無効の間は、再び起動するまで保持します。チャットに伝えるとき、プレビューはそのチャットに送り返されます
- Navide 0.1.70 以前のバージョンで Cloud AI の API Key を入力したことがある場合、そのキーがこのコンピューターに残っていることがあります。アプリはこれらのキーをもう使用せず、アプリ内に削除するためのボタンもありません。不要なキーは、プロバイダーの管理画面で失効させてください
- API キーアカウント：キー本体と、各アカウントのローカル記録（アカウント名、キーの末尾 4 文字、月間予算メモ、自動切り替えの選択）。キーの保存先は [認証情報](#認証情報) を参照
- アプリのデータフォルダー内の `workbench.json` にあるアクションボタンと、あなたが承認した Repository の `.navide/workbench.json` のバージョン。どちらも Repository には書き込まれません

Navide は既定では利用状況を何も収集せず、Navide Account も必要としません。匿名の利用統計とクラッシュレポートは、オンになっている場合にのみ送信されます。[匿名の利用統計とクラッシュレポート](#匿名の利用統計とクラッシュレポート)を参照してください。

## 非公開の Project Intelligence

`.agent-team/` は、その Local Workspace を使う個々のユーザーに属します。Git から除外され、人間の Team Member 間で State を同期するためのものではありません。Private Prompt、Task Context、Session Identifier、Agent Output、Run Event、Handoff、Token Summary、将来の Coordination Metadata が含まれる場合があります。

`.agent-team/` を `.gitignore` から削除したり、意図的に作成した Project Documentation の代わりとして公開したりしないでください。Artifact を共有する必要がある場合は、必要な Specification、Decision、Report、Patch、Evidence だけを Review して Export してください。

将来の Portability Feature では、Redaction と Selection Control を伴う明示的な Local Export/Import を使用すべきです。Navide は Private Project Intelligence を暗黙に Cloud または Repository State へ変えてはなりません。

## アプリの接続先とオフにする方法

| 接続 | 接続先 | タイミング | オフにする方法 |
|---|---|---|---|
| アップデートの確認 | dl.navide.dev（接続できない場合は GitHub） | 既定でオン | 「更新を自動で確認」。設定 › システム › アップデート または 設定 › システム › プライバシーとネットワーク |
| Navide マーケットプレイスの信頼状態の更新 | server.navide.dev/registry、または承認した self-hosted Registry | 起動時と 15 分ごと。マーケットプレイスのプラグインをインストールしていなくても行います。既定でオン | 設定 › システム › プライバシーとネットワーク の「Navide マーケットプレイスの信頼状態の更新」。オフでも、Navide プラグインのインストールや更新時には信頼状態をその場で一度確認し、設定を開いたときも引き続き接続します |
| Navide Cloud 接続 | サインイン先の Navide Cloud サーバー | 登録時とサインイン時、およびサインインしている間のみ。登録とサインインのときにメールアドレスとパスワードを送信し、登録時には表示名も送信します。接続時にはアプリのバージョン、デバイス名、デバイス ID と、開いている pane の名前や状態などの情報を送信し、サーバーにはあなたの IP アドレスも見えます。[デバイス間メッセージ](#デバイス間メッセージ)を参照 | サインアウトすると停止します |
| マーケットプレイス開発者アカウントの同期 | server.navide.dev/registry、または承認した self-hosted Registry | Navide Cloud にサインインしている間のみ。アプリの起動後と 5 分ごとに確認し、トークンがないとき、または期限が近いときだけ接続して、どのアカウントかを証明するデータを送信します | Navide Cloud からサインアウトする。「Navide マーケットプレイスの信頼状態の更新」のスイッチはこれに影響しません |
| MCP サーバー `context7` | npm のパッケージ配布元と、Context7 が使うサービス | 既定で有効。起動時と MCP 設定の変更後に、Navide が `npx -y @upstash/context7-mcp` を実行します。パッケージがこのコンピューターにない場合は、ダウンロードしてから実行します。Node.js がないコンピューターでは起動しません | 設定 › エージェント資産 › MCP で `context7` を開き、「有効」をオフにする |
| 自分で開始する操作 | Navide マーケットプレイスの検索、共有リンク、Skills のインストール | 押したときのみ | 不要 |
| 匿名の利用統計とクラッシュレポート | server.navide.dev/telemetry/v1 | 既定でオフ。オンにした後のみ | 設定 › システム › プライバシーとネットワーク の「匿名の利用統計」と「クラッシュレポート」 |

## 匿名の利用統計とクラッシュレポート

利用統計とクラッシュレポートは既定でオフです。現在、当社のサーバーはまだ受信を有効にしていません。0.2.60 からは、受信を有効にするまでアプリは送信せず、それまでの内容を後から送信することもありません。0.2.59 では、スイッチをオンにするとアプリは送信を試みますが、サーバーは受信せず、内容も保存しません。送信されなかった内容はあなたのコンピューターに残り、アプリは後でもう一度送信を試みます。

初回起動時に確認は表示されず、設定 › システム › プライバシーとネットワーク の「Navide と共有（初期設定はオフ）」にある 2 つのスイッチは、既定でオフです。Guard がオフのときは、エージェントや、あなたが接続を許可した外部プログラムも直接オンにでき、オンにした後に通知します。

- **匿名の利用統計**（週 1 回）：機能の利用回数、CLI の種類ごとの呼び出し回数、使用した pane の数、4 つのグループに分けたエラー回数。数値はすべて範囲で表します。加えて、アプリのバージョン、アップデートチャンネル、OS、アーキテクチャ。
- **クラッシュレポート**（クラッシュ後の次回起動時）：クラッシュの種類、理由、終了コード、固定のエラーコード、アプリのバージョン、OS、アーキテクチャ、回数。

送信しないもの：あらゆる内容、プロンプトや応答、ファイルの内容、パス、リポジトリ／ワークスペース／pane の名前、Navide プラグイン名、アカウント、メールアドレス、ホスト名、デバイス識別子、キーやトークン、エラーメッセージの本文、スタック、minidump。

送信時にはインストール ID を付けます。どのデータを削除するかを特定するために使います。

設定画面で匿名の利用統計をオンにする前には、送信される内容そのもの（実際に送信されるものとバイト単位で同一）が表示されます。クラッシュレポートをオンにする前に表示されるのは例です。設定画面では「同意してオンにする」を押したときだけオンになります。エージェントや外部プログラムがオンにする場合は、内容は事前に表示されません。「内容をプレビュー」でいつでも確認でき、送信待ちのクラッシュレポートがないときは例が表示されます。まだ受信を有効にしていないため、これらのデータは当社のサーバーにありません。アプリで利用統計またはクラッシュレポートをオフにするときに「一緒に削除」を選ぶと、このコンピューターにある未送信の統計とクラッシュレポートも削除されます。利用統計がまだオンの場合は、後で新しい統計が作成されます。

データは HTTPS でのみ `https://server.navide.dev/telemetry/v1` に送られ、CDN を経由しません。サーバーのロードバランサーはアクセスログを保持しません。
<!-- TODO(q27): IP retention pending infra/log review -->

Navide のモバイルアプリは統計を送信しません。

## 外部と通信する可能性がある機能

| 機能 | 送信先の可能性 | 関係するデータ |
|---|---|---|
| Coding Agent CLI | CLI Vendor または設定された Model Provider | Prompt、選択した Context、Tool Result、Provider 定義の Telemetry |
| API キーアカウント | CLI に設定されたサービス。既定ではキーを発行したベンダー | キー本体。CLI の呼び出し時に送られます。Claude Code と Codex のキーは、「キーをテスト」を押したときに Anthropic または OpenAI にも送られます。[認証情報](#認証情報)を参照 |
| エディターの AI 書き換えと AI レビュー | Claude Code に設定されたサービス（既定では Anthropic）。このコンピューターの Claude Code が送信 | 選択したコードとあなたの指示。AI レビューではコードの差分 |
| Context7 Injection | Context7 と MCP Distribution/Runtime Dependency | 検出された Library Name と Documentation Query |
| Web Search | Search Provider | Search Query Text |
| Git Operation と Issue Detection | 設定された Git Host。Local `git`、`gh`、`glab` CLI 経由 | Repository/Issue Data と、CLI または Host Account Flow が扱う Credential |
| Update Check | dl.navide.dev（接続できない場合は GitHub Releases） | Application Version と通常の Network Metadata。既定でオン。[アプリの接続先](#アプリの接続先とオフにする方法)を参照 |
| Navide Cloud へのサインイン | サインイン先の Navide Cloud サーバー | メールアドレス、パスワード、表示名、IP アドレス、このマシンのホスト名（デバイス名として使用）と、開いている pane の名前や状態などの情報。[デバイス間メッセージ](#デバイス間メッセージ)を参照 |
| Plugin Registry Trust Refresh | 選択した Official Registry、または明示的に承認した self-hosted Registry | インストール済み marketplace plugin の namespace/name。Refresh では Plugin Source や Archive を送信しない。既定でオン。設定 › システム › プライバシーとネットワーク でオフにできる |
| 匿名の利用統計とクラッシュレポート | server.navide.dev/telemetry/v1 | 既定でオフ。[匿名の利用統計とクラッシュレポート](#匿名の利用統計とクラッシュレポート)を参照 |
| Skills package retrieval | GitHub API and codeload | Requested repository/ref and normal network metadata; downloads a public archive without uploading local skill contents |
| CLI risk DNS lookups | Operating system resolver and its configured upstream service | Declared expected hostnames and configured allowed hostnames |
| MCP Server | 設定された MCP Server と、それが利用する Service | Server の Tool と Configuration に全面的に依存 |
| チャットチャンネル | pane を紐付けたチャットプラットフォーム（Telegram、Slack、Discord など）とそのチャットの全メンバー | チャットから送られたメッセージへの返信。ミラーの詳細度が「チャットへの返信のみ」より上なら、ローカル入力、各ターンの結果、委任内容、子 pane も含みます。Guard のメインスイッチと「キーとパスワードを隠す」が両方オンのときは、よく使われるサービスのキーと、URL に含まれるアカウント名とパスワードをマスクします。すべての種類のキーやパスワードを認識できるわけではないため、この機能だけに頼らないでください。どちらかがオフのときは、これらの内容をそのまま送信します。使用中のチャットボットの認証情報は、引き続きマスクします。pane がチャットに送るファイルの中身はマスクしません |
| Navide のモバイルアプリ | Navide Cloud サーバーと、ペアリングしたスマートフォン | 確認カード、権限の確認、返信の内容と、コンピューターの設定。認識できたキーとパスワードを先にマスクするのは、Guard のメインスイッチと「キーとパスワードを隠す」が両方オンのときだけです。すべての種類を認識できるわけではありません。スマートフォンに送る内容は当社のサーバーを経由します。権限の確認、質問、pane の返信、確認カード、設定は、暗号化できない場合は送信しません。コンピューターは、スマートフォンからのメッセージと回答のうち、暗号化されていないものを受け付けません。pane の名前や状態などのデータは暗号化されず、サーバーが読めます。これは 0.2.60 以降の動作です。コンピューターが 0.2.59 のままの場合、確認カードと設定は暗号化されず、サーバーが読めます。権限の確認、質問、pane の返信も、読める場合があります |

エディターの AI 補完（操作したときだけ送信）、コミットメッセージの生成（✦ を押したとき、または自動コミットがオンの間は自動で実行）、パイプラインのアナライザーは、既定ではこのコンピューターの Ollama に接続します。アドレスを別のマシンに変更すると、開いているファイルの内容、コードの差分、ペインの出力がそのマシンに送信されます。

Private Code や規制対象 Data を送信する前に、各 Provider の Policy を確認してください。

### デバイス間メッセージ

サインインした後、別のコンピューターの pane にメッセージを送ると、メッセージの内
容は暗号化されてからこのコンピューターを離れます。相手の暗号鍵
をまだ受け取っていないとき（相手が旧バージョンの場合など）は暗号化されず、
サーバーが読めます。相手のコンピューターとまだペアリングしていないとき、Navide
はサーバーが提供する鍵で暗号化します。ペアリングして 6 桁の数字を確認した後は、
確認したその鍵を使います。ペアリングするまでは、相手は受信を拒否しますが、
メッセージはサーバーに一定期間残ります。重要な内容は、先に
ペアリングしてから送ってください。0.2.3 以前のバージョンでペアリングした場合は、
2 台のコンピューターを両方とも最新バージョンに更新し、両方が接続しているときに
ペアリングを解除してから、もう一度ペアリングした場合にのみ、このようになります。
Navide がデバイスの秘密鍵をアップロードすることはありません。サーバー上にある
コンピューター間のメッセージは、一定期間保存されます。
アカウントを削除した場合は、それより早く削除されます。相手に受信を拒否された
メッセージも同じです。相手のコンピューターがオフラインのとき、またはすでに存在し
ないときは、メッセージはサーバーに保存されません。2 台のコンピューターにある
メッセージの記録は、一緒には削除されません。自動バックアップは一定期間だけ保存さ
れます。更新前に別途作成したバックアップはそれより長く保存され、削除されるまで残
ります。これらのバックアップには、あなたが削除したデータが残っていることがありま
す。

- サインインすると、サーバーには、開いている pane のプロジェクトフォルダー名、
  pane の名前と ID、使用中の CLI と pane の状態が見えます。
- メッセージを送るときは、さらに、あなたのアカウント、両端のコンピューター、
  プロジェクトフォルダー名、pane の名前と ID、メッセージのサイズ、ID、署名、時刻、
  配信状態と失敗の理由が見えます。

2 台のコンピューターがペアリングするときに交換するデータは、サーバーに届くまでの
通信では暗号化されますが、当社のサーバーは読めます。これには、ペアリングの手順、
2 台のコンピューターの公開鍵、アカウントとコンピューターの ID、時刻、届いたかどうかと
失敗の理由、相手のコンピューターの確認に使う ID、ランダムな値、署名が含まれます。あなたが書いた
メッセージは含まれません。ペアリングの完了後、データの同期に使う鍵は別途暗号化して
から、あなた自身のアカウントのもう一方のコンピューターに渡されます。

Workspace の絶対ファイルシステムパスは公開**されません**。以前は公開されていました。
サーバー上の pane の一覧が `workspacePath` をそのまま持っており、実際にはアカウント名を
含むローカルパス全体でした。現在、デバイスは代わりに Salt 付きの Digest を公開
します。Salt はインストールごとに生成され、ローカルの Credential Vault に保存され、
サーバーや他のデバイスには送信されません。そのため Digest は同じ Workspace の pane を
まとめるには十分安定していながら、サーバーや他のデバイスがそれをパスに戻すことは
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

同じ Refresh では、次のことも行います。テスト版のプラグインの場合は、取り下げられていないかを確認し、このリクエストにはあなたの Account のサインイントークンが付きます。Navide は取り下げ一覧をダウンロードし、ファイルからインストールしたプラグインとこのコンピューター上で照合します。何をインストールしているかは送信しません。Navide は App に内蔵された公式プラグインの新しいバージョンも確認し、その名前を送信します。新しいバージョンがあり、権限が増えていない場合はすぐにダウンロードし、次回の起動時に適用します。取り下げ一覧のダウンロードと、内蔵された公式プラグインの確認は、marketplace plugin をインストールしていなくても行われます。

Navide は、再起動後の Check に使うため、最新の署名済み Trust Snapshot を Plugin
Installation とともにローカルに保持します。Registry 自身の Request Log の保持は、
その Registry の管理に委ねられます。設定 › システム › プライバシーとネットワーク
で「Navide マーケットプレイスの信頼状態の更新」をオフにすると、これらの定期的な接続と、バックグラウンドの
プラグイン更新の通知は停止します。プラグインのインストールや更新時（ファイルからのインストールを含む）と、
設定を開いたときは、引き続き Registry に接続します。その他の外部
Service の Data Flow は、それぞれの設定に従います。

Navide プラグインを削除すると、このコンピューターに保存されたそのプラグインのデータも削除されます。
プラグインのバックエンドのデータとキーは残すことを選べ、再インストール後にまた使えます。同梱の
プラグインは無効にすることしかできず、データは残ります。アップグレード時には、元のバージョンに
戻せるように前のバージョンのデータを残します。

## CLI risk observation data

For vendors with declarations, the backend samples numeric endpoints of established TCP sockets attributed to active pane process trees and inventories declared local data roots. Format checks read at most 64 KiB from each candidate file locally. This feature does not intercept packets, decrypt TLS or upload file contents. Read buffers are used for format recognition; file contents and tokens are not stored in the risk records.

The local `navide.db` retains baseline and file-membership metadata, paths, sizes/classes, presence and absence observation times, network endpoint findings and counts, availability, and Ignore/Allow decisions. An allowed exact IP is also retained in that vendor's UI settings. Metadata can reveal local paths and contacted IPs even though it contains no copied file contents.

Building the expected-address snapshot performs forward DNS lookups for declared expected hostnames and any configured allowed hostnames through the operating system resolver. That resolver, and its configured upstream service, can receive those names. Numeric IP allowances need no hostname lookup. The feature does not infer destination names with reverse DNS; an address match or mismatch cannot establish traffic contents or intent.

## 認証情報

Agent CLI の Credential は各 CLI の Configuration に残ります。例外は 2 つあります。Navide で CLI アカウントを追加または切り替えると、各アカウントのサインイン用の認証情報がこのコンピューターに保存されます。API キーアカウントについては下記のとおりです。Settings Export では、よくある形式の API Key と Token は伏せられますが、すべての種類を認識できるわけではありません。共有する前に File を確認してください。

**API キーアカウント**（Claude Code、Codex と、対応するその他の CLI）。キーはこのコンピューターに保存されます。

| キー | 保存場所 |
|---|---|
| macOS の対応 CLI | ログインキーチェーンの項目 |
| Linux の Claude Code とその他の CLI（Codex を除く） | Navide のデータフォルダー内の所有者のみ読める File。暗号化されておらず、キーチェーンでもありません |
| Windows の対応 CLI | Navide のデータフォルダー内の File。Windows アカウント用に DPAPI で暗号化 |
| Linux の Codex | システムの Secret Service（キーリング）。ない場合や使えない場合は、Navide のデータフォルダー内の所有者のみ読める File に保存します。暗号化はされません |
| Codex のアカウントが使用中のとき | Codex 自身の `auth.json` にも保存されます。所有者のみ読める File で暗号化されておらず、Codex はここから読み取ります |
| ペインで一部の CLI（Codex、Pi、MiniMax Code など）のキーを使うとき | そのペイン専用のフォルダーにも書き込まれることがあります。所有者のみ読める File で、暗号化されていません |

Navide のローカルのアカウント記録にあるのは、名前、キーの末尾 4 文字、毎月の予算メモ、自動切り替えの設定だけで、キー本体はありません。

キーは、CLI に設定されたサービスへ CLI が送ります。既定では、キーを発行したベンダーです。

- CLI は呼び出しのたびに、CLI に設定された宛先へキーを送ります。既定では Claude Code は Anthropic、Codex は OpenAI、その他の CLI はその CLI 自身のサービスか、選んだプロバイダーです。Claude の API キーアカウントのフォルダーには Claude の `settings.json` のコピーが置かれるため、そこで別のエンドポイントを設定していれば、そのエンドポイントにも送られます。
- **キーをテスト** は、ベンダーがキーを受け付けるかを確認するため、`api.anthropic.com` または `api.openai.com` にモデル一覧のリクエストを 1 回送ります。ボタンを押したときにだけ実行されます。その他の CLI のキーは、テストでは送信されません。

現在のバージョンは、保存されているキーを Cloud 同期、設定のエクスポート、共有バンドル、Navide のメッセージに含めず、Navide Cloud 経由でも送信しません。MCP Tool がキーを返すことはなく、`cli_accounts_list` が示すのはどのアカウントが API キーアカウントかだけです。

**ペイン内のプログラムはキーを取得できます。**Claude のペインは、アカウント用フォルダーにある小さなヘルパー `navide-api-key-helper` を通じてキーを取得します。ヘルパー自体はキーを持ちませんが、実行するとキーを出力するため、そのペインで動くプログラムや Agent も実行できます。Codex の `auth.json` は、あなたの権限で動くものなら何でも読めます。その他の CLI のキーの多くはペインの環境変数に入り、あなたの権限で動く他のプログラムも読めます。ペインで動くものからキーが隠されているとは考えないでください。アカウントを削除するとキーはこのコンピューターから消えますが、ベンダーの管理画面で失効させるまでキーは有効です。

**Portable Credential**（`claude setup-token` が出力する Token などを貼り付けるもの）は Navide 0.2.32 で廃止されました。使っていた Device では、0.2.32 の初回起動時に暗号化して保存していた値、その暗号化に使った Key、旧バージョンがクラウド同期から取得したコピーを消去します。使っていない Device には何もしません。

現在のバージョンは、保存されている、CLI アカウントのサインイン用の認証情報とキーを Navide のサーバーにアップロードしません。会話、スキル、プロンプト、または MCP の引数や URL に書き込んだキーは、その内容が送られる先に、一緒に送られます。Settings → Sync に 「認証情報とキー」セクションはなく、古いビルドでオンのまま残った「認証情報とキー」のスイッチはオフとして扱われ、Navide Cloud はどのバージョンから送られた Credential の Record も受け付けません。MCP 設定は、同期を有効にした場合、どの Server をインストールしたか（名前、Transport、Command、引数、URL、オン/オフ、環境変数と Header の名前）だけを同期します。環境変数と Header の値は同期されません。URL の `user:password@` と `?api_key=`、引数の `ghp_…` と `--token` の後の値は、空にしてから同期します。Command と URL のパスに含まれるものは空にしません。それでもキーが含まれている可能性のある MCP とプロンプトは、確認するまで同期されません。すべての種類を認識できるわけではなく、認識されなかったものは暗号化して同期されるため、キーは環境変数か Header に入力してください。各 Machine で入力します。同期される内容は Machine 上で暗号化してからアップロードされます。ただし、項目の名前、種類、時刻、送信元のコンピューターは暗号化されず、サーバーが読めます。

Local File Permission は、同じ Machine 上の他 User による偶発的 Access を減らしますが、Malware、Compromised User Account、Unrestricted Agent、Backup、同等権限の Process からは保護しません。

## Agent の権限

External CLI が独自 Sandbox を提供して有効化しない限り、Agent は現在のユーザーの OS 権限で実行されます。Navide は現在、完全な Workspace Sandbox を提供していません。

YOLO Mode は CLI の Confirmation または Sandbox Protection を回避する場合があります。信頼でき、Version Control された Workspace でのみ使用し、後から Command と Diff を確認してください。

## Agent CLI のために開くローカルポートとファイル

一部の CLI は、ターミナル入力とは別の経路で CLI 間メッセージを受け取ります。Navide は起動時に、その経路に必要なものをそれらの pane に渡します。すべてこのマシン上のものです。CLI 自身が提供する loopback 限定の HTTP ポート（`opencode`、`kilo`）、または CLI が監視する、Navide のアプリケーションデータディレクトリ内の pane ごとのファイルです。CLI が受け取ったメッセージは、あなたが入力した内容と同じように、CLI のベンダーまたは設定したモデルプロバイダーに送られます。

`opencode` pane のポートにはパスワードがありません。その CLI 自身のインターフェースが、自身のサーバーに対して認証できないためです。そのため、あなたの権限で動いている任意のプロセスがその pane を操作できます。`kilo` pane のポートは、その環境変数で渡される pane ごとの秘密情報で保護されます。

`qwen` pane のファイルには、送られた各メッセージのテキストが平文で保存されます。pane を閉じると削除され、バックエンドが中断されて残ったファイルは、次回の Navide 起動時に削除されます。

`claude` pane の経路は、代わりにその CLI 自身の設定ファイルにある hook です。この hook には、Navide がアプリケーションデータディレクトリ内の所有者のみ読めるファイルに保管している秘密情報が含まれ、これがその hook をこのマシンがインストールしたものと示します。ほかのユーザーは読めません。また、Navide はそれをサーバーにアップロードしません。

これらはすべて CLI ごとで、Settings → CLI Agents → Push channels でオフにできます。オフにすると、それらの pane へのメッセージは従来どおりターミナルに入力されます。トレードオフの全体は [CLI 間メッセージ](inter-cli-messaging.md) を参照してください。

## Context Handoff

Agent 間の Handoff には Task Context と前 Stage の Output が含まれる場合があります。Automatic Secret Scrubbing は、まだ完全な Security Boundary ではありません。他の Agent へ渡される可能性がある Prompt、Generated Plan、Log、File に Credential を置かないでください。

## ローカルデータの削除

Active Session を停止した後、Workspace の `.agent-team/` Directory から Private Project Intelligence を削除できます。削除すると Source Repository は残りますが、Resumability、Run History、Attribution、蓄積 Context が失われる場合があります。Application 全体の Setting と History は Navide Application Data Directory にあります。保持したい Configuration は削除前に Backup してください。

## データの照会、訂正、削除

ご自身のデータの照会、訂正、削除をご希望の場合は、navide.dev@gmail.com までメールでご連絡ください。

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
