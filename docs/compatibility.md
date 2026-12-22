# 環境ごとの確認台帳

共用 ALH は別試験で SDK 作成・端末認証・管理 UI、専用外部カタログの少量読取・追記・再実行と SQLcl 照合、Spark STOPPED まで確認済みです。新コードでの Terraform 作成、権限差分適用、業務表の同期、分散 Spark 本公開、SQL Tool、APEX 配備、保持・削除は OCI 実機未検証です。Alloy では各工程の確認日・根拠・代替手順を独立して記録します。[検証順序](lakehouse.md)

更新日 2026-12-22。OCI の既存実機記録と今回のローカル検証を分けます。OCI Alloy は全工程が対象環境で未検証です。製品の提供、契約、認証経路は環境ごとに記録してください。

|工程キー|OCI での根拠・確認結果|Alloy で確認する対象|使えない場合の代替手順|
|---|---|---|---|
|resource_manager|専用 Stack、Terraform 1.5.x、保存した Plan からの Apply、state 読取。SDK 模擬試験のみ|対応版・OCI Provider 8.29.0・Random Provider 3.7.2・ADMIN を含む State の取得権限・ZIP と Plan JSON の形式|提供元の対応版を確認し、変更した構成を再検証|
|cleanup|対象の照合、事前整理、Destroy と削除確認。実機未検証|AIDP の管理データ削除、空バケット、Destroy 後の state、削除済み表示|残存対象とログを確認し、確認できるまでスタックを保持|
|infra|Oracle provider 8.29.0 で AIDP・ADB・Bucket の定義を validate|対象リージョンの提供サービス、Realm、サービス制限、見積もり、Terraform provider|提供元のプロビジョニング API に合わせて基盤アダプターを追加。既存リソースを今回の state に自動で取り込まない|
|storage|2026-12-17 固定 CSV の取得・ハッシュ検証はローカル成功。AIDP 実機未確認|raw.githubusercontent.com への HTTPS、ネームスペース、サービスの HTTPS エンドポイント、計算環境の読書き|提供元が認める外部ボリューム経由で同じ原本を読む|
|workbench|20260430 REST の Notebook、Cluster、Job/JobRun。Spark 3.5.8 で加工を実行|実 API バージョン、ワークスペース、Shape、ライブラリ、Credential Store|API が実際に非対応なら生成した ipynb を Workbench にインポートし、同じ対象で Job Run と DB 受領記録を確認する|
|wallet|2026-12-22 既存実機記録で SINGLE、TCPS 1522、ADMIN、APEX 26.2.2 管理画面まで確認。今回の自動化は模擬試験|Wallet API、端末の保管、SQLcl、接続経路|対応した秘密管理方式を検証するまで保留|
|agent|2026-12-22 [実機記録](lakehouse.md)で Python SDK の新規作成は READY。Terraform 新規方式は validate と模擬試験のみ。Agent 実行は未検証|Lakehouse 26ai、AI Compute、CANVAS、モデル、Volume、検証・配備・削除権限|利用可能な ADB 機能や一括処理を再提案し合意後に変更|
|transfer|[専用外部カタログの実績と制約](catalog-loading.md)を参照。従来方式は AIDP から ADB に Spark JDBC で直接書き込み。Oracle 実機未検証|ドライバー・ワーカーの JDBC ライブラリ、mTLS 機密配布と実行証跡、外部カタログとの差、TLS、Credential Store、型変換と再実行|提供元が認める JDBC ドライバーと接続経路を確認。未対応なら公開を保留し、PC 中継は行わない|
|apex|SQLcl 26.3.1 で APEXlang 26.1 / 26.2 の両方を validate|APEX 実版、SQLcl、ORDS の URL、利用者 からのログイン|別バージョン用の正式なアプリ export を作成し、対象対応の SQLcl で検証・インポート|
 
対象別の台帳には `環境 / 工程 / 確認状況（未確認・公開仕様確認・実機成功・実機失敗） / 根拠 URL または実行記録 / 確認日 / 代替手順` を追記します。プローブ失敗時は権限・ネットワーク障害と製品非対応を区別します。Alloy の OCI 互換手順を選択できる根拠が得られた工程だけ、環境 JSON の `procedures` に記録します。

```json
{"infra":{"mode":"oci-compatible","evidence":"利用先が示した資料または検証記録の場所","checked_on":"YYYY-MM-DD","status":"公開仕様確認","alternative":"提供元の基盤 API を利用"}}
```

この設定で対象の処理を試せます。成功判定は対象環境の実行記録を使います。手順を選べない工程は互換性調査として保留し、確認待ちだけを理由に 利用者 にコンソールでの代行構築を求めません。

## Oracle 公式の参照先

- [AIDP の Terraform リソース](https://registry.terraform.io/providers/oracle/oci/latest/docs/resources/ai_data_platform_ai_data_platform)・[ADB](https://docs.oracle.com/en-us/iaas/tools/terraform-provider-oci/latest/docs/r/database_autonomous_database.html)・[Object Storage](https://docs.oracle.com/en-us/iaas/tools/terraform-provider-oci/latest/docs/r/objectstorage_bucket.html)
- [AIDP Workbench REST の実行例](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/quick-start.html)・[API 一覧](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/rest-endpoints.html)・[Notebook](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/notebooks.html)・[Credential Store](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/credential-store.html)
- [AIDP の Oracle JDBC 読書き](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/internal-sources.html)・[Spark JDBC の書き込み設定](https://spark.apache.org/docs/3.5.8/sql-data-sources-jdbc.html)・[ADB 課金単位](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/autonomous-compute-models.html)
- [APEX の配備方式](https://docs.oracle.com/en/database/oracle/apex/26.1/aeadm/installing-an-application.html)・[APEXlang 配備設定](https://docs.oracle.com/en/database/oracle/apex/26.2/apxdc/understanding-apexlang-deployment-files.html)
