# 環境ごとの確認台帳

確認日 2026-12-11。OCI は公開仕様とローカル検証の段階です。OCI Alloy は全工程が対象環境で未検証です。製品の提供、契約、認証経路は環境ごとに記録してください。

|工程キー|OCI での根拠・確認結果|Alloy で確認する対象|使えない場合の代替手順|
|---|---|---|---|
|infra|Oracle provider 8.29.0 で AIDP・ADB・Bucket の定義を validate|対象リージョンの提供サービス、Realm、サービス制限、見積もり、Terraform provider|提供元のプロビジョニング API に合わせて基盤アダプターを追加。既存リソースを今回の state に自動で取り込まない|
|storage|非公開バケット、合成入力の同一内容判定を実装|ネームスペース、サービスの HTTPS エンドポイント、利用者 と計算環境の読書き|提供元が認める外部ボリューム経由で同じ原本を読む|
|workbench|20260430 REST の Notebook、Cluster、Job/JobRun。Spark 3.5.8 で加工を実行|実 API バージョン、ワークスペース、Shape、ライブラリ、Credential Store|API が実際に非対応なら生成した ipynb を Workbench にインポートし、同じ対象で Job Run と DB 受領記録を確認する|
|transfer|ADB の Parquet COPY_DATA と resource principal は公式仕様。実機では一行プローブを先行|開発端末→ADB、AIDP→ADB の TLS、ADB→バケット、JDBC と Parquet 型|COPY_DATA が非対応なら Gold から JDBC staging に書き、同じ公開処理を呼ぶアダプターを追加。権限不足なら必要な読取権限を修正|
|apex|SQLcl 26.3.1 で APEXlang 26.1 / 26.2 の両方を validate|APEX 実版、SQLcl、ORDS の URL、利用者 からのログイン|別バージョン用の正式なアプリ export を作成し、対象対応の SQLcl で検証・インポート|
 
対象別の台帳には `環境 / 工程 / 確認状況（未確認・公開仕様確認・実機成功・実機失敗） / 根拠 URL または実行記録 / 確認日 / 代替手順` を追記します。プローブ失敗時は権限・ネットワーク障害と製品非対応を区別します。Alloy の OCI 互換手順を選択できる根拠が得られた工程だけ、環境 JSON の `procedures` に記録します。

```json
{"infra":{"mode":"oci-compatible","evidence":"利用先が示した資料または検証記録の場所","checked_on":"YYYY-MM-DD","status":"公開仕様確認","alternative":"提供元の基盤 API を利用"}}
```

この設定で対象の処理を試せます。成功判定は対象環境の実行記録を使います。手順を選べない工程は互換性調査として保留し、確認待ちだけを理由に 利用者 にコンソールでの代行構築を求めません。

## Oracle 公式の参照先

- [AIDP の Terraform リソース](https://registry.terraform.io/providers/oracle/oci/latest/docs/resources/ai_data_platform_ai_data_platform)・[ADB](https://docs.oracle.com/en-us/iaas/tools/terraform-provider-oci/latest/docs/r/database_autonomous_database.html)・[Object Storage](https://docs.oracle.com/en-us/iaas/tools/terraform-provider-oci/latest/docs/r/objectstorage_bucket.html)
- [AIDP Workbench REST の実行例](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/quick-start.html)・[API 一覧](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/rest-endpoints.html)・[Notebook](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/notebooks.html)・[Credential Store](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/credential-store.html)
- [ADB への実テーブルロード](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/load-data-cloud-copy.html)・[Parquet の COPY_DATA](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/dbms-cloud-subprograms.html)・[ADB 課金単位](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/autonomous-compute-models.html)
- [APEX の配備方式](https://docs.oracle.com/en/database/oracle/apex/26.1/aeadm/installing-an-application.html)・[APEXlang 配備設定](https://docs.oracle.com/en/database/oracle/apex/26.2/apxdc/understanding-apexlang-deployment-files.html)
