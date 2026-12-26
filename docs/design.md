[English](en/design.md) | 日本語

# 設計ドキュメント

xangi-searchのアーキテクチャ、検索処理、API、データ保存について説明します。

## UIの文字と密度の基準（推奨）

本体のファイラーを基準に、画面を切り替えても一覧・操作の密度が変わりにくい既定値を使います。拡張名・アイコンは本体の拡張開発ガイドに合わせ、既存IDを自動改名しません。これは新規UI・保守時の推奨で、利用者指定と用途に合う表示を優先します。例外申請や必須SDKは不要です。

- 一覧の主文字・ボタン・ナビ・通常ラベル: 13px（`--xangi-font-ui`）。
- 日時・説明などの補足: 12px（`--xangi-font-caption`）。短い件数やバッジ: 11px（`--xangi-font-micro`）。主要情報を小さい文字へ押し込みません。
- 画面名: 18px（`--xangi-font-heading`）。節見出し: 16px（`--xangi-font-section`）。一覧を巨大な見出しで占有しません。
- 記事・メール・Markdown・会話など読む本文: 16px、行高1.6〜1.75（`--xangi-font-reading`）。長文の見出しは24/18/16pxを目安にします。
- コード・ファイル編集: 13px、等幅（`--xangi-font-code`）。グラフ等の主要数値は24px（`--xangi-font-metric`）。

UIの書体はInter、system sans-serif、Noto Sans JP等の日本語fallbackを同じ順で使います。ブラウザの文字拡大を妨げず、親iframeから全子要素へフォントを強制注入しません。各拡張が同名のCSS変数を持ち、単体でも同じ基準を使います。取り込んだレポートHTMLや外部プレビューの本文は書き換えません。

余白は4px単位、薄い境界・中立色と青の操作色、角丸6〜8pxを既存画面に合わせて使います。情報の配置・機能・読み順は維持します。スマホでは入力欄16px、操作領域44px程度を確保し、文字だけでタップ領域を決めません。画面名はPC/スマホとも18pxを基本にし、長文本文を画面幅だけで縮小しません。

PC/スマホ・明暗テーマで、実際のcomputed style、長いラベル、スクロール、フォーカス、入力と戻る操作を確認します。本体の中と単体の両方を確認し、未確認の実機条件を報告します。

## 概要

xangi-searchは、ワークスペース内のテキストファイルをローカルで検索する
[xangi](https://github.com/karaage0703/xangi) extensionです。検索自体にLLMは使いません。

```text
User / Agent → xangi → same-origin proxy → xangi-search → Workspace
```

## managed extension構成

`xangi-extension.json`はschema v2の`managed-http` runtimeと`workspace.search` capabilityを
宣言します。xangiがforegroundの`serve` processを起動し、次を管理します。

- ワークスペースのpath
- OSが自動割り当てするlocalhost port
- 実行時だけ使うBearer token
- 起動、停止、状態確認、doctor、更新、失敗時の復元

固定port、PID file、manifest内のURLは使いません。親processがstdinを閉じると子processも
終了します。ブラウザとAIエージェントはxangiのsame-origin proxy経由でアクセスします。

managed processはHTTP listenerを先にbindし、既存protocolの`ready` eventを出してから、
埋め込みmodelと`SearchIndex`をbackgroundで初期化します。この`ready`は「HTTPで状態確認
できる」というtransportの準備完了で、検索indexの準備完了とは別です。`GET /health`は
SQLiteを読まず、memory上の状態だけを返します。

- `initialization_phase`: `starting`、`initializing`、`loading_embedder`、
  `loading_index`、`ready`、`error`、`stopping`のいずれか
- `initialization_error`: 初期化失敗の内容。成功時は`null`
- `index_available`: 検索requestを処理できるindexがattach済みか
- `usable_snapshot`: 検索に使える既存snapshotまたは正常に更新したindexがあるか
- `ready`: 利用可能なsnapshotがあり、検索requestを処理できるか

利用可能なsnapshotが未準備の間も`/health`、`/ui`、`/settings`（GET）、`/file`は応答します。
検索、FACT、設定変更、reindexなどindex依存endpointはHTTP 503と`Retry-After: 2`を返すため、
呼び出し側はprocessを落とさず再試行できます。停止が初期化完了と競合した場合は、完成したindexを
attachせずcloseします。
503 responseの`phase`はmodel/index読込中のphaseに加え、初回reindex中を`initial_reindex`、
その失敗を`initial_reindex_failed`として区別します。

既存の利用可能なsnapshotは、起動時refreshの実行中も検索へ使います。refreshが失敗しても
`ready: true`を保ち、`degraded: true`と`last_reindex_error`で更新失敗を示します。新規DBは
最初のreindexが成功するまで`ready: false`です。

shutdown時は新しいreindexを受け付けず、初期化・reindex・自動更新threadの終了を待ってから
SQLiteをcloseします。これにより、初期化完了直後やreindex中の停止でもclose済みconnectionへ
workerが触れません。

## 検索処理

indexの正本はSQLiteです。標準のHybrid検索は、埋め込みによる意味検索とSQLite FTS5の
キーワード検索を統合します。Hybridのbase scoreはkeyword scoreを下限として、vector候補から
漏れた完全一致が意味検索だけの候補より下がらないようにします。vector依存がない場合は
HybridはKeyword検索へ縮退します。明示的なVector指定でencoderが利用不能ならエラーを返し、成功・0件として扱いません。

固定幅chunkの末尾がoverlap以下なら、その内容は直前chunkにすでに含まれるため独立chunkを
作りません。依存物、build生成物、runtime stateなどのdirectory除外規則はglob patternとして
一か所で宣言し、差分indexとgrep fallbackで共有します。root直下だけを除外するpatternは分けて
扱い、検索経路ごとの条件直書きを避けます。

ファイル探索・読み込み・`/file` での原文表示には同じファイルサイズ上限を使います。
本文モードの `.html` には抽出前に `html_body_max_kib`（既定2048 KiB）を適用し、
HTMLソースと他の形式には `source_max_kib`（既定1024 KiB）を適用します。

本文モードのHTMLは、標準ライブラリのパーサーでテキストに変換してから既存の固定幅chunkに分けます。
本文用の指紋には抽出方式のバージョンを含め、ソース用の指紋とは区別します。次の差分indexで
旧索引から本文へ移行し、ソースモードへ戻した場合もHTMLのchunk・FTS・ベクトルを再生成します。

検索結果が不足する場合は、範囲を制限したgrep fallbackを追加します。ディレクトリ重み、
最低関連度、任意の時間減衰を最終scoreへ反映します。埋め込み行列はmemoryへcacheし、queryごとに
SQLiteから全vectorを読み直しません。

検索中のSQLite読取transactionを固定し、DBのcommitとvector cacheの公開を同じlockで保護します。背景更新の途中でもスコアと本文を同じ世代から取得します。更新用embeddingの生成中は既存snapshotを検索できます。encoder競合時のHybridはキーワード再検索も有効にします。grepはrgの有無によらず文字列一致で検索し、補助結果をUI・検索agent・Preflightへ渡します。

起動時と設定された間隔で差分indexを行います。`SearchIndex`がattachされた時点で既存indexは
検索可能になり、起動時の更新はバックグラウンドで進めます。

既定の`intfloat/multilingual-e5-small`と同系列の`base`・`large`には、検索文へ
`query: `、文書・FACTへ`passage: `を付けます。instruct版・他モデル・ローカルpathには
この前置きを強制せず、モデル自身の設定を使います。

モデル名・前置き・最大入力長などをSQLiteの`embedding_metadata`へ保存します。
設定が異なる場合や旧版の記録がない場合は、検索受付前に保存済みchunkと有効FACTの
埋め込みを64件ずつ再生成します。本文・ID・アクセス履歴は保持し、全件成功時だけ
埋め込みと設定を同時確定します。失敗時は旧データへ戻して初期化エラーを返し、
次の起動で再試行します。初回更新は通常起動より時間がかかります。
キーワード専用起動では設定を変更せず、ベクトル検索の再開時に欠けた埋め込みも補います。
同名モデルの重み自体の差し替え検知は対象外です。独自embedderは安定した文字列の
`embedding_signature`を公開すると同じ移行処理を利用できます。

## FACT

FACTはSQLiteを基準に保存する構造化された事実です。追加、更新、無効化のたびにMarkdown snapshotを
書き出します。既定の出力先は`.xangi-search/facts.md`です。

出力先はワークスペース内の`.xangi-search/`配下の`.md`に限定します。シンボリックリンクを含む
出力先と、生成ファイルのヘッダーがない既存ファイルへの書き込みは拒否します。書き出しには
固有の一時ファイルを使い、既存の一時ファイルを上書きしません。

書込み失敗時はDB変更をrollbackし、後続操作へ持ち越しません。FACTのsnapshotは未確定の変更から生成し、出力成功後にDBと検索cacheを公開します。設定変更でもsnapshotの出力に成功してから設定を保存します。DBとファイルをまたぐ電源断・process強制終了に対する単一transactionは保証しません。

snapshot形式2は各FACTを1行のJSON recordとしてMarkdownに保存し、本文中の見出し・管理情報風の行・改行を保持します。旧形式の読込みは継続しますが、形式2の復元には対応版が必要です。空DBの復旧では設定された出力先を優先し、存在する空snapshotから旧ファイルへfallbackしません。encoderなしで本文を編集したら旧vectorを無効化し、encoder復帰時や再有効化時に不足分を生成します。

`XANGI_SEARCH_READ_ONLY=true`はサーバー生成時に固定します。認証後、PUT/DELETEと
`POST /agent`以外のPOSTを403で拒否します。GET、検索エージェント、起動時・定期索引更新は
維持します。ディスク全体を読み取り専用にする設定ではなく、検索に伴うアクセス統計も更新します。

## データ保存

ワークスペースごとに`.xangi-search/`へindexと設定を保存します。異なるワークスペースを使う
複数のxangi instanceは、index、process、portが分離されます。同じワークスペースを複数instanceで
同時更新する運用は対象外です。

## HTTP API

managed extensionとして起動した場合、全endpointで実行時Bearer tokenが必要です。通常は
xangiのproxyまたはextension APIを経由し、子processのportやtokenを直接扱いません。

| Method | Path | 用途 |
| --- | --- | --- |
| `GET` | `/health` | version、capability、index状態 |
| `GET` | `/ui` | 検索、FACT、設定のWeb UI |
| `GET` | `/search` | ファイル検索。`q`、`mode`、`k`、`s`、`forgetting`、`r2ag`、`context_chunks`、`context_results`に対応 |
| `GET` | `/file` | ワークスペース内の小さなtext fileを取得 |
| `POST` | `/agent` | xangiのagent backend契約 |
| `GET` / `PUT` | `/settings` | 設定の取得・更新 |
| `POST` | `/reindex` | 差分indexを非同期で開始 |
| `GET` / `POST` | `/facts` | FACTの一覧・追加 |
| `GET` | `/facts/similar` | 類似FACTの検索 |
| `GET` / `PUT` / `DELETE` | `/facts/{id}` | FACTの個別取得・更新・無効化。個別取得は無効化済みFACTも返す |

通常のservice responseは`schema_version: 1`を使用し、`/agent`はxangi契約の
`schemaVersion: 1`を使用します。`POST /reindex`は受付時にHTTP 202を返し、完了は
`GET /health`で確認します。

`context_chunks`は0〜2の整数です。0（既定）は従来どおり各ファイルの最上位チャンクだけを返します。1以上では検索順位を変えず、上位`context_results`件（既定・最大3）の各resultへ、同じファイルの前後チャンクを`context.chunks`として順番に追加します。検索と根拠確認を一往復へ束ねたいagent向けの任意指定で、通常の検索応答は増やしません。

## 更新

repository管理版はmanifestの`update.prepare`で`./scripts/prepare-update`を宣言します。
準備programは通常`uv sync --frozen --extra vector`、keyword-only構成では`uv sync --frozen`を
実行します。sourceの切り替え、起動確認、doctor、失敗時のrollbackはxangiが担当します。

workspace固有の`exclude_paths`は設定storeで検証し、index初期化・設定更新時に適用します。ディレクトリ走査の枝刈り、既存候補のフィルタ、grep補助検索に同じ相対パス境界判定を使います。起動・設定保存時に除外対象の既存チャンク・ベクトルを削除し、FACTと元ファイルは保持します。

設定storeはファイル不存在だけを初期状態と扱います。読み取り・JSON解析・値検証の失敗はSettingsLoadErrorとして呼び出し元へ伝播し、索引作成・補助検索を停止します。API更新は検証成功後だけ設定を保存します。

環境ファイル（`.env`、`.env.*`、`*.env`、大小文字・階層不問）は索引と両grep経路で常に除外します。設定画面の「検索から除外するパス」に相対パスを1行1件入力できます。起動時・設定保存時に既存本文・FTS・ベクトルも削除し、自動indexが無効でも適用します。元ファイルとFACTは保持し、除外解除後は「今すぐ更新」で再登録できます。重み0は候補選定後の調整なので、ログの候補占有を防ぐには除外設定を使います。DBの論理削除は、未使用ページ・バックアップ・過去ログからの完全消去を保証しません。

### 初期化グループ

manifestはstartup.exclusiveGroup=gpu、timeoutSeconds=120を宣言する。対応ホストは同じグループのモデル初期化を重ねない。healthのstartup.stateはモデルと索引の構築中initializing、構築完了complete、例外で終了failed。初期の再indexや利用可能なsnapshotとは別の状態で、ready=falseでも初期化完了を表せる。初期化の再試行やCPU切替は本変更に含まない。旧ホストは追加フィールドを無視する。

文書の時間減衰はmtimeだけで計算し、係数は `max(0.5, min(1, 1 - 経過日数/30))` です。検索取得による参照履歴更新は行いません。単独の数値・時刻・英数字識別子はkeyword/hybridで分割せず、境界まで一致する候補を使います。数値の桁区切りは同一視します。ディレクトリ重みは候補抽出後に掛かるため、候補に入らない資料は重みだけでは復活しません。
