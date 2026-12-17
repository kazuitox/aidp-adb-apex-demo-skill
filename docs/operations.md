# OCI 実行時の担当と操作

## 作成前に揃えるもの

|担当|対象|必要な操作・確認方法|
|---|---|---|
|利用者|OCI CLI プロファイル|API キー方式の指定プロファイルを選ぶ。対象を限定し `oci db autonomous-database list --compartment-id "$COMPARTMENT_OCID" --profile DEFAULT --limit 1` で疎通を確認。list の成功は create 権限の証明にはならない|
|環境管理者|専用コンパートメント、サービス上限|対象に限定して 利用者 に AIDP・ADB・バケット作成・参照、許可する Vault secret の読取を付与。AIDP で workspace、cluster、notebook、job を使えるようにする|
|環境管理者|Oracle Vault|対象 ADB の ADMIN、解析スキーマ CARD_DEMO、閲覧用 DEMO_VIEWER の3つの独立した強いパスワードを Vault に準備し、Secret OCID を渡す。ADB サービスが ADMIN secret を使えるようにする。テンプレートには値を記入しない|
|ネットワーク管理者|接続経路|利用者 端末→AIDP/Storage/Vault/ORDS は HTTPS、利用者 端末および AIDP Compute→ADB は接続記述子内の TCPS ポート。両方の許可済み出口 CIDR を指定。専用出口がない環境では workspace のプライベート接続、DNS、ルーティングを先に設計する。全アドレス許可には広げない|
|環境管理者|専用バケット|AIDP の実行主体に原本・各層の読書きと必要な一覧・削除権限を付与。ADB にバケット読取権限を付ける工程はない|
|実行者|AIDP Compute|ドライバーとワーカーで Oracle JDBC Thin を利用できること、ADB の SERVER / LOW 接続先を名前解決して TLS 接続できることを確認。Credential Store に CARD_DEMO の資格情報を登録|

## 公開と再実行

`run` は仕様と生成コードを含む Notebook を送信します。AIDP が実行ごとに `runs/<UUID>/raw/` に原本を作り、同じ配下に Bronze、Silver、Gold を保存します。JDBC の書き込みは1パーティション、1バッチ最大1,000行です。転送用ファイルは作りません。

Spark は集計（A）、明細（E）、確認行（P）を実行固有のバッチ ID で DEMO_STAGE に追加します。DEMO_PUBLISH は P が1件であること、集計・明細の件数と金額を確認し、実テーブルと受領記録をまとめて更新します。0件への更新も同じ手順です。失敗バッチは公開されず、再実行には新しい ID を使います。デモごとに同時実行を避けてください。

既存環境では旧版の実行を完了してから新版で `run` してください。既存の IAM 設定や権限は自動削除しません。JDBC 失敗時は Job Runs の該当セル、ドライバー、許可 CIDR、資格情報、テーブル定義を確認します。PC へのデータ退避は行いません。

## 実際に停止したとき

CLI は進捗をリポジトリ外に保存します。例として専用 AIDP にデモ用資格情報が存在しなかったときの案内です。

> ⚠ 手動操作が必要です。構築を一時停止しています
> 完了済み工程　接続、スキーマ
> 操作対象　今回の AIDP → Authorization and Access → Credential Store
> 手順　Secret Token を作成し、環境設定の credential_name と credential_key を使う。値にはデモ専用 CARD_DEMO の Vault パスワードを設定し、ジョブを実行する利用者に利用権限を付ける。
> 再開方法　表示された `python demo.py resume ...` を実行する。資格情報の存在を照会し、Notebook 内の実接続と確認行の書き込みで値と権限を検証する。

Terraform が途中で失敗した場合は同じ state から再度 plan を作り、差分を確認した上で apply します。Notebook のポーリングが中断された場合は、既存の Job Run ID を使って再開します。公開に失敗しても、直前の ADB のアラートと根拠は同じ世代を参照します。ステージングに残った失敗バッチは本番表示に含まれません。

## 費用と片付け

課金対象は ADB の 2 ECPU とストレージ 20 GB・バックアップ、AIDP と実行中の計算資源（ドライバーとワーカー各 1 OCPU/16 GB）、Object Storage の保管・要求・転送などです。自動終了の設定はクラスターのアイドル時間30分です。単価・契約枠は OCI または Alloy の対象契約で確認してください。

削除は別操作です。デモの Terraform 作業ディレクトリにある `terraform state list` の3リソースと `terraform output -json` の OCID・バケット名を対象にします。コンパートメントと DemoOwner タグを照合し、Job Run が終了していることを確かめてください。バケットは、この実行が保存した原本、各層、Notebook の実行出力の所有を確認してから個別に削除します。所有を判別できないファイルがあれば保持してください。空バケットを確認後にこの state で `terraform plan -destroy -out=remove.tfplan` を表示し、対象の確認と削除の明示指示を受けてから適用します。バケットを強制的に空にする設定、コンパートメントの一括削除はありません。既存の Vault・IAM・ネットワークはこの state に含まれません。実行終了後も ADB やバケットを残した期間の料金は別途発生します。
