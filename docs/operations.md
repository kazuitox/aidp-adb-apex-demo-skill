# OCI 実行時の担当と操作

AIDP の AI 機能は [1デモ・1スタック・1 ALH](lakehouse.md) を標準とします。作成後の `inspect-catalog` で同一 DB の経路を確認します。削除前に A 全削除、B 切離し保持、C 退避、D 維持から実現可能な方針を確認します。適用開始後の aidp_new は `alh_retention` が `delete` の場合のみ削除計画に進み、実行には別途承認が必要です。

## 作成計画と承認

AI 採用時は [Lakehouse の方式・監視・復旧](lakehouse.md)を優先します。既定 Master Catalog Compute 最低230 AIDP Units/時と、Spark・AI Compute、Generative AI の推論、DB とバックアップを分けて提示します。既存 DB の場合は関連付け・読取だけです。

利用者と OCI リージョン、コンパートメント名と OCID、使用プロファイルを確認します。新規デモには固有の `demo_id` を使い、Resource Manager の専用スタックと端末の進捗を分けます。AIDP、ADB、非公開バケット、AIDP Compute、APEX アプリを新規作成します。既存リソースは利用者が明示的に指定した場合に再利用を検討し、対象の識別子と利用権限を確認します。ネットワーク、コンパートメントなど、管理者が用意する前提環境は作成計画と分けて示します。

デモのデータ量と対象リージョンの提供条件に合わせ、デモが動作する最小構成を選びます。現行の候補は ADB 2 ECPU・通常20 GB（自動拡張なし）／AI Agent 利用時は Lakehouse 1 TB（AIDP 主導では CPU 自動拡張あり・BYOL・公開・ACL なし・mTLS 必須を想定）、AIDP Spark のドライバーとワーカー各1台（各1 OCPU・16 GB、アイドル30分で停止）です。ADB の構成は有償 ECPU の公開下限、AIDP の構成は Oracle の公式例に基づきます。対象リージョンで利用できる Shape とサービス制限を確認します。[ADB の構成](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/autonomous-provision.html) · [AIDP Compute の構成例](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/quick-start.html)

初回の `plan` で専用スタックの作成先を提示し、許可を得て `plan --approve STACK_CODE` を実行します。Resource Manager の Plan の結果を見せ、作成先、リソース名と仕様、課金範囲について明示的な承認を得てから `apply` と初回 `run` を実行します。対象や構成を変更する場合は再提示します。同じデモの再開や再実行には、そのデモの保存済みリソースを使います。

AIDP AI Agent を採用した場合は[追加構成と権限](agent.md)も確認します。すべてのコマンドで同じ案件仕様と環境設定を指定します。

## 作成前に揃えるもの

|担当|対象|必要な操作・確認方法|
|---|---|---|
|利用者|OCI CLI プロファイル|API キー方式の指定プロファイルを選ぶ。対象を限定し `oci db autonomous-database list --compartment-id "$COMPARTMENT_OCID" --profile DEFAULT --limit 1` で疎通を確認。list の成功は create 権限の証明にはならない|
|環境管理者|Resource Manager|対象コンパートメントのスタック・ジョブの作成、参照、削除、構成・Plan・state の取得、各サービスの対象リソース作成・参照・削除を許可。State に ADMIN パスワードが保存されるため取得権限を構築担当者に限定|
|環境管理者|専用コンパートメント、サービス上限|対象に限定して 利用者 に AIDP・ADB・バケット作成・参照を付与。AIDP で workspace、cluster、notebook、job を使えるようにする|
|ネットワーク管理者|接続経路|利用者 端末→AIDP/Storage/ORDS は HTTPS、利用者 端末および AIDP Compute→ADB は接続記述子内の TCPS ポート。通常と事前作成 DW では両方の許可済み出口 CIDR を指定。自動作成では ACL なしの想定を事前に確認。専用出口がない環境では workspace のプライベート接続、DNS、ルーティングを先に設計する。全アドレス許可には広げない|
|環境管理者|専用バケット|AIDP の実行主体に原本・各層の読書きと必要な一覧・削除権限を付与。ADB にバケット読取権限を付ける工程はない|
|実行者|AIDP Compute|練習2題ではドライバーから raw.githubusercontent.com:443 への名前解決と HTTPS を確認。失敗時は Job Run の直接取込セルのログを確認し、経路または固定版の整合性を解決後に再実行。ドライバーとワーカーで Oracle JDBC Thin を利用できること、通常は SERVER / LOW、自動作成では mTLS / LOW でドライバー・ワーカーの接続を確認。Credential Store に AIDP_DEMO の資格情報を登録|
|実行者|片付け|AIDP の実行停止と各資産の削除、バケット内オブジェクト・PAR・未完了アップロードの一覧、デモファイルの削除、ADB・AIDP・バケットの一覧参照権限を確認|

## 資格情報の確認と再開

- スタック作成前と基盤作成前に、CLI の「認証情報の注意」を利用者に提示します。Terraform の `random_password.admin` が生成する ADMIN パスワードは、Resource Manager の Terraform State に保存されます。[スタック・ジョブの読取権限](https://docs.oracle.com/ja-jp/iaas/Content/Identity/policyreference/resourcemanagerpolicyreference.htm)で過去の State も取得できる場合があります。State や Plan の原文をログ、チャット、Git に貼り付けないでください。
- 実行時はスタック、所有タグ、構成、生成時のデモ識別子を照合し、ADMIN をメモリ内で使います。Terraform の出力や進捗には含めません。以前の Vault 方式のスタックを新方式へ自動移行しません。旧版の再実行には元の版と設定を使い、新規デモには別の `demo_id` を選びます。
- 初回の `run` で Python が `AIDP_DEMO` と `DEMO_VIEWER` を別々に生成します。OS の資格情報ストアで `aidp-demo-<instance>` を検索し、アカウント名で選びます。サービス名は転送認証の停止案内と実行結果に表示されます。macOS は「キーチェーンアクセス」、Linux は Secret Service 対応の管理画面で確認します。
- 最初に Credential Store への登録が必要なときは、下記の手順で `AIDP_DEMO` だけを登録します。ブラウザーでの閲覧には `DEMO_VIEWER` を使います。値は利用者が端末上で扱い、チャットに渡しません。OS のストアが使えないときは平文ファイルへ切り替えません。作成時の PC・OS ユーザーでロックを解除し、`resume` します。紛失した値の自動再生成は行いません。

## 公開と再実行

新規 AI デモは[外部カタログの準備・投入・復旧](catalog-loading.md)を先に確認します。専用 Spark の停止と権限照合を行い、同一入力は同じバッチで照合します。カタログ投入用と Agent 参照用の OS 資格情報も削除計画に含めます。Terraform の管理対象は変わりません。

### 従来の JDBC 経路

合成案件は[承認したデータ設計](test-data.md)の生成コードと選択した規模を Notebook に含めます。練習2題では固定した取得先・SHA-256 を含めます。AIDP が実行ごとに `runs/<UUID>/raw/` に合成または公開 CSV の原本を保存し、同じ配下に Bronze、Silver、Gold を保存します。JDBC の書き込みは1パーティション、1バッチ最大1,000行です。転送用ファイルは作りません。

Spark は集計（A）、明細（E）、確認行（P）を実行固有のバッチ ID で DEMO_STAGE に追加します。DEMO_PUBLISH は P が1件であること、集計・明細の件数と指標を確認し、実テーブルと受領記録をまとめて更新します。0件への更新も同じ手順です。失敗バッチは公開されず、再実行には新しい ID を使います。デモごとに同時実行を避けてください。

旧ローカル Terraform 環境の操作には元のコードと state を使います。新規スタックには別の `demo_id` を使ってください。既存の IAM 設定や権限は自動削除しません。JDBC 失敗時は Job Runs の該当セル、ドライバー、許可 CIDR、資格情報、テーブル定義を確認します。PC へのデータ退避は行いません。

## 実際に停止したとき

CLI は進捗をリポジトリ外に保存します。例として専用 AIDP にデモ用資格情報が存在しなかったときの案内です。

> ⚠ 手動操作が必要です。構築を一時停止しています
> 完了済み工程　接続、スキーマ
> 操作対象　今回の AIDP → Authorization and Access → Credential Store
> 手順　Secret Token を作成し、環境設定の credential_name と credential_key を使う。値には OS 資格情報ストアの今回のサービスにある AIDP_DEMO のパスワードを設定し、ジョブを実行する利用者に利用権限を付ける。
> 再開方法　表示された `python demo.py resume ...` を実行する。資格情報の存在を照会し、Notebook 内の実接続と確認行の書き込みで値と権限を検証する。

応答断では同じ進捗から resume します。最終失敗や tainted の場合は診断と復旧計画の承認を先に行い、再 Apply、置換、untaint、State 編集を自動実行しません。Notebook のポーリングが中断された場合は、既存の Job Run ID を使って再開します。公開に失敗しても、直前の ADB のアラートと根拠は同じ世代を参照します。ステージングに残った失敗バッチは本番表示に含まれません。

## 費用と片付け

課金対象は ADB の 2 ECPU とストレージ（通常20 GB、AI Agent 利用時は Lakehouse 1 TB）・バックアップ、AIDP と実行中の計算資源（ドライバーとワーカー各 1 OCPU/16 GB）、Object Storage の保管・要求・転送などです。自動終了の設定はクラスターのアイドル時間30分です。単価・契約枠は OCI または Alloy の対象契約で確認してください。

自動作成 DB は AIDP 削除時に環境ごと失われる想定です。意思決定履歴・APEX・AI 資産の保持、退避、切離しを承認前に確認します。関連不明なら削除しません。既存 DB は切離しを別途承認し、元の DB を保持します。スタック削除後に専用 Wallet と専用資格情報だけを削除します。

### 削除の流れ

1. `destroy-plan` は読み取り専用です。端末の進捗、スタック OCID、Terraform 構成と変数、state、実リソースの OCID・コンパートメント・タグ（`DemoOwner` と `DemoInstance`）を照合します。デモ専用 AIDP と ADB は配下の全データを含めて削除します。共用データを置かないでください。
2. 一覧と削除後に残るものを提示して許可を得ます。`destroy --approve DELETE_CODE` は同じ対象を再照合し、記録した Job Run のキャンセルと終了確認、採用時の Deployment・Agent・AI Compute の削除確認、Job・Notebook・Spark Compute の整理を行います。アプリ、スキーマ、ワークスペース、専用の資格情報は親サービスの削除対象に含みます。
3. 専用バケットでは既知の `runs/<実行ID>/` 以下の原本・各層を ETag 条件付きで削除します。未登録のファイル、変更、バージョン管理、レプリケーション、未完了アップロード、事前認証済みリクエストがある場合は停止します。所有者を確認し、差分がある場合は再度 `destroy-plan` で承認を得ます。
4. ADMIN の生成記録だけが残った場合も含め、対象を確認し、Resource Manager の Destroy を実行します。成功後に state と各サービスの一覧で削除を確認し、最後にスタックを削除して一覧で確認します。Plan だけのスタックは Apply 履歴がないことを確認し、スタックのみ削除します。
5. 削除を確認できない場合はスタックを保持します。`status` と Resource Manager のジョブログで失敗原因を確認します。通信中断時は同じ環境・仕様・進捗で `resume` し、保存したジョブ ID を追跡します。部分削除で対象が変わった場合は残存分を再提示します。実行中には他の端末やコンソールから同じスタックを変更しないでください。

スタック削除確認後、承認されたデモ専用の OS 資格情報だけを消去します。失敗時は同じ端末で再開します。対象外は既存の IAM・ネットワーク、他のスタック、端末の進捗や画面画像です。進捗は削除確認が終わるまで同じ `--state` に保持します。ローカルに Terraform state を保存せず、構成 ZIP には `main.tf` と `.terraform.lock.hcl` のみを含めます。削除完了までは残存リソースの料金が発生します。

[Resource Manager の Destroy](https://docs.oracle.com/en-us/iaas/Content/ResourceManager/Tasks/create-job-destroy.htm) · [バケットの削除条件](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/managingbuckets_topic-To_delete_a_bucket.htm)

## 稼働中の版を守る

|方式|選ぶ条件|切戻し・費用|
|---|---|---|
|退避後に上書き|停止を許容し復元試験済み|アプリと DB 処理を同時復元。退避保管費|
|新アプリと専用処理、原本共用|同じデモの別版を並行確認|旧版の入口へ戻す。ジョブと推論の重複に注意|
|独立環境|別デモ、権限や保持を隔離|別スタックの費用と個別の削除承認|

1. アプリ ID・別名・版、受付先、ジョブ、キュー、記録表、共有依存、件数と更新時刻を記録する。退避と復元手順、旧版の保持・停止、費用を提示する。
2. 並行版では [実演試験](verification.md#実演の模擬試験) の plan に任意の release を追加できる。old は app、version、alias、job、queue、records、shared（共有名配列）。new は app、alias、job、queue、records と照合用 expected_app、expected_version。照合例は [test_release](../tests/test_rehearsal.py)。この照合は入力された台帳だけを使う。実際の配備前には対象環境から再取得し、所有・接続先・名前・旧版との分離が不明なら止める。
3. 検証用の書込みは専用キューと専用表に限定する。旧版のアプリ定義、ジョブ状態・実行回数、受付件数と記録件数を試験前後で比較する。差異があれば切替を止め、通常利用との区別を調査する。
4. 共有資産と旧版を片付け対象に含めない。版だけの撤去にスタック全体の Destroy を使わない。保持対象に影響する場合は停止する。検証用の専用資産も対象確認と別途承認が必要。
