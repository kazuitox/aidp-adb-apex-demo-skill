# OS の資格情報ストアと短時間の PAR で Gold を取り込む

対象は公開サンプルと、利用者が承認した非機密の合成データです。実データ、個人情報、機密情報には使いません。合成データに含める名称や自由記述も確認します。実行前に発行範囲、必要な権限、URL が漏れた場合の影響を説明し、合意を得てください。PAR 発行を禁止する環境では停止します。

## どこで何を実行するか

1. 端末の CLI が OS の資格情報ストアから DB 用の `AIDP_DEMO` を取り出します。APEX 閲覧用の `DEMO_VIEWER` は別のパスワードです。AIDP にこれらの値、Wallet、PAR URL を渡しません。ADMIN は従来どおり Terraform State に残るため、過去のジョブを含めて State の取得者を制限します。
2. AIDP Notebook が非公開の専用バケットの `runs/<実行ID>/gold/transfer/` に集計 A、根拠 E、確認行 P をまとめた Parquet を1個出力します。空の結果も P を1件含みます。小規模デモを想定した単一ファイルです。
3. ジョブ成功・専用 Spark 停止後、端末がバケットの OCID、名前、namespace、コンパートメント、所有タグ、非公開設定、バージョン管理・レプリケーションの無効化を確認します。対象が一意でない場合や既存 PAR がある場合は発行しません。
4. 端末がその1オブジェクトに限り `ObjectRead` の事前認証済リクエスト（PAR）を発行します。有効期間は5分です。端末から ADB への接続で URL をバインド変数として渡し、ADB が HTTPS で Object Storage から直接読み込みます。`DBMS_CLOUD.COPY_DATA` は `credential_name => NULL`、取込先は `DEMO_STAGE`、不正行の許容数は0です。端末は転送ファイルをダウンロードしません。結果照合では ID や指標を端末から参照します。
5. 成否にかかわらず直ちに削除を試み、一覧で失効を確認します。対象の ETag・サイズを再照合し、同じバッチの P、件数、対象 ID、指標を確認してから `DEMO_PUBLISH` を実行します。集計・明細・受領記録を同じトランザクションで更新します。正常な0件は空に更新し、検証失敗時には前回の公開結果を維持します。ステージへの取込と公開は別々に確定します。

## 権限と通信

|主体|必要な権限・経路|
|---|---|
|実行 PC の OCI プロファイル|専用バケットの参照、オブジェクト一覧と読取（`OBJECT_INSPECT`、`OBJECT_READ`）、PAR の作成・一覧・削除（`PAR_MANAGE`）。対象コンパートメントとバケットに限定します。IAM は管理者が事前設定します。|
|AIDP 実行主体|専用バケットの原本と各層に必要な一覧・読書き・削除。練習では GitHub への HTTPS。Gold 転送のための DB 接続や PAR 発行権限は不要です。|
|実行 PC から ADB|TLS または端末専用の mTLS。スキーマ準備時に ADMIN が `AIDP_DEMO` に `EXECUTE ON DBMS_CLOUD` を付与します。取込・公開は同ユーザーで行います。標準経路では DWROLE や共有 DATA_PUMP_DIR への権限を自動追加しません。環境固有の不足権限は実行前に確認してください。|
|ADB から Object Storage|対象サービスへの HTTPS。ADB にバケットの恒常的な読取権限を付与しません。この転送のための動的グループ、Resource Principal、Vault、AIDP Credential Store の設定は不要です。|

**DB 権限の確認**　[別の OCI 環境の検証記録](catalog-loading.md)では、表所有者と投入ユーザーを分けた構成で、DBMS_CLOUD の EXECUTE を追加しても ORA-01031 が発生しました。DWROLE と共有 DATA_PUMP_DIR の READ・WRITE を追加した組合せで成功しています。今回の標準構成は表所有者が直接取り込むため、同じ権限が必要かどうかは未確定です。対象環境では非機密の少量データで取込と失効を先に検証します。権限不足の場合は DBA と対象権限・影響を確認し、追加付与は別途承認を得ます。

Notebook 単体では公開まで完了しません。実行と再開には同じ端末・OS ユーザーの資格情報と進捗が必要です。OS ストアが使えない場合は停止します。平文ファイルやチャットに値を移さないでください。

## 漏えいと障害への対応

- PAR は有効期間中、URL を知る人が繰り返し読めます。バケットが非公開でも同様です。URL は進捗・Notebook・生成資料に書かず、OCI SDK や DB の例外全文を表示しません。SQL のバインドだけでは DB 内のロード履歴、監査、トレース、プロキシログへの記録を排除できません。参照者を限定し、デバッグログや画面共有に URL を含めないでください。
- 漏えいの疑いがあれば実行を止め、対象の PAR 名・ID とオブジェクトを照合して直ちに失効させ、影響範囲を調べます。URL をチケットに貼らないでください。ETag 照合は書換え対策の一部です。発行前の改変や一時的な差替えを完全には検出できないため、バケットの書込主体を限定します。
- `status` の `gold_par.pending` が true なら同じ設定の `resume` を最優先します。通常の再実行と削除は停止します。発行直後に応答を失った場合も名前・対象・権限を照合し、一意に特定できるものだけを削除します。対象不明なら期限と一覧を再確認します。別の PAR は削除しません。`recover-copy` は外部カタログの診断専用です。
- `loaded` なら同じファイルを再照合し、再取込せず公開を試みます。受領済みの同一バッチ・スナップショットは再公開しません。`issuing` または `copying` のまま応答を失った場合、同じ COPY を自動再送しません。失効確認後にロードの終了・受領記録・残存行を確認し、原因を解消して新しい `run` を承認します。取り残したステージ行はバッチ ID で分離されます。無関係な行を一括削除しないでください。
- 転送用ファイルは各層とともに専用バケットに残ります。PAR の失効はファイルの削除とは別です。デモ終了後は[削除手順](operations.md#削除の流れ)に従います。

障害調査は対象スキーマで必要な列だけを参照します。

```sql
select id, status, rows_loaded, start_time from user_load_operations
 where table_name = 'DEMO_STAGE' order by id desc fetch first 10 rows only;
select batch_id, snapshot, published_at from demo_receipt;
select kind, count(*) from demo_stage where batch_id = :batch_id group by kind;
```

## 旧設定と検証範囲

新規設定では `spark_routes.write` を省略します。旧 `credential_name` と `credential_key` は使いません。旧版で実行中のジョブを途中移行せず、その版で終端を確認します。明示した `jdbc` を新経路に自動変換しません。移行前に上記の権限・経路とデータ区分を確認し、設定から旧指定を外します。旧 Credential Store の登録は依存先を調べて管理者が整理します。明示した[外部カタログ](catalog-loading.md)は独立した経路です。既存 DB の読取専用制約も維持します。

ローカル Spark でファイル出力、模擬試験で発行・失効・再開・DB 呼出順序を確認しています。OCI と OCI Alloy では環境ごとに PAR の URL 形式、対象からの到達性、DB 権限、Parquet の列対応、成功・失敗・期限切れ後の読取拒否、公開結果、履歴の閲覧範囲を実機確認してください。検証記録に URL は含めません。

[Oracle の PAR 仕様と必要権限](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/usingpreauthenticatedrequests.htm) ・ [DBMS_CLOUD](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/dbms-cloud-subprograms.html) ・ [ロード履歴](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/load-operations-views.html)
