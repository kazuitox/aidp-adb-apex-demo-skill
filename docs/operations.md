# OCI 実行時の担当と操作

## 作成前に揃えるもの

|担当|対象|必要な操作・確認方法|
|---|---|---|
|利用者|OCI CLI プロファイル|API キー方式の指定プロファイルを選ぶ。対象を限定し `oci db autonomous-database list --compartment-id "$COMPARTMENT_OCID" --profile DEFAULT --limit 1` で疎通を確認。list の成功は create 権限の証明にはならない|
|環境管理者|専用コンパートメント、サービス上限|対象に限定して 利用者 に AIDP・ADB・バケット作成、オブジェクト読書き、許可する Vault secret の読取を付与。AIDP で workspace、cluster、notebook、job を使えるようにする|
|環境管理者|Oracle Vault|対象 ADB の ADMIN、解析スキーマ CARD_DEMO、閲覧用 DEMO_VIEWER の3つの独立した強いパスワードを Vault に準備し、Secret OCID を渡す。ADB サービスが ADMIN secret を使えるようにする。テンプレートには値を記入しない|
|ネットワーク管理者|接続経路|利用者 端末→AIDP/Storage/Vault/ORDS は HTTPS、利用者 端末および AIDP Compute→ADB は接続記述子内の TCPS ポート。両方の許可済み出口 CIDR を指定。専用出口がない環境では workspace のプライベート接続、DNS、ルーティングを先に設計する。全アドレス許可には広げない|
|環境管理者|バケットと ADB の動的グループ|利用者/AIDP の実行主体は当該バケットのオブジェクト読書き。ADB のリソースプリンシパルは読取。ADB OCID を Terraform output で確認し、その ADB を対象に IAM を付与。既存の動的グループ・IAM・ネットワークは作成・削除の対象外|

ADB 読取ポリシーの例は `Allow dynamic-group <ADBのグループ> to read objects in compartment <対象> where target.bucket.name = '<demo_id>-demo'` です。実行主体とスコープは管理者が対象環境で確認します。[ADB の resource principal](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/resource-principal.html)・[AIDP の Workspaces](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/workspaces.html)

## 実際に停止したとき

CLI は進捗をリポジトリ外に保存します。例として専用 AIDP にデモ用資格情報が存在しなかったときの案内です。

> ⚠ 手動操作が必要です。構築を一時停止しています
> 完了済み工程　接続、スキーマ、原本格納
> 操作対象　今回の AIDP → Authorization and Access → Credential Store
> 手順　Secret Token を作成し、環境設定の credential_name と credential_key を使う。値にはデモ専用 CARD_DEMO の Vault パスワードを設定し、ジョブを実行する利用者に利用権限を付ける。
> 再開方法　表示された `python demo.py resume ...` を実行する。資格情報の存在を照会し、Notebook 内の実接続と1行転送で値と権限を検証する。

Terraform が途中で失敗した場合は同じ state から再度 plan を作り、差分を確認した上で apply します。Notebook のポーリングが中断された場合は、既存の Job Run ID を使って再開します。公開に失敗しても、直前の ADB のアラートと根拠は同じ世代を参照します。ステージングに残った失敗バッチは本番表示に含まれません。

## 費用と片付け

課金対象は ADB の 2 ECPU とストレージ 20 GB・バックアップ、AIDP と実行中の計算資源（ドライバーとワーカー各 1 OCPU/16 GB）、Object Storage の保管・要求・転送などです。自動終了の設定はクラスターのアイドル時間30分です。単価・契約枠は OCI または Alloy の対象契約で確認してください。

削除は別操作です。デモの Terraform 作業ディレクトリにある `terraform state list` の3リソースと `terraform output -json` の OCID・バケット名を対象にします。コンパートメントと DemoOwner タグを照合し、Job Run が終了していることを確かめてください。バケットは、この実行が保存した原本、Notebook の実行出力、転送ファイルの所有を確認してから個別に削除します。所有を判別できないファイルがあれば保持してください。空バケットを確認後にこの state で `terraform plan -destroy -out=remove.tfplan` を表示し、対象の確認と削除の明示指示を受けてから適用します。バケットを強制的に空にする設定、コンパートメントの一括削除はありません。既存の Vault・IAM・ネットワークはこの state に含まれません。実行終了後も ADB やバケットを残した期間の料金は別途発生します。
