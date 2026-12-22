# 新規 AI デモで外部カタログから ALH に投入する

対象は新規 `aidp_new` の専用 ALH。通常の練習、既存スタック、明示した JDBC と `terraform_dw` は従来経路を保持する。`existing` は読取まで。方式は提案して合意後に設定し、失敗時に JDBC、別 DB、別ユーザーへ自動変更しない。CLI は書込方式の指定がなければ従来どおり JDBC を使う。

## 何を確認できたか

別の OCI 環境では NO AUTHENTICATION の表所有者と専用接続主体を分けた。CREATE SESSION と表 SELECT で読取成功。INSERT 追加で PLS-00201、DBMS_CLOUD の直接 EXECUTE 追加後も ORA-20000 / ORA-01031。DWROLE と共有 DATA_PUMP_DIR の直接 READ・WRITE を追加した組合せで DB 単体と Spark の追記に成功。投入ユーザーへの個別 CREATE TABLE、追加クォータ、表 UPDATE・DELETE、ADB へのバケット IAM 追加は今回不要だった。最小権限は未確定。

DB 単体で1→2件、手動 PAR 失効後の別ジョブで2→3件、再実行は3件。SQLcl で3ユニーク ID と全値、ロード2件の各 COMPLETED、手動 PAR 残存ゼロ、Spark STOPPED を確認した。Connector が COPY_DATA を呼んだログがあり、履歴に CSV・PAR の特徴があった。内部配置や全バージョンの仕様は断定しない。今回の新コード、並行投入、本公開、APEX、SQL Tool、直接 JDBC mTLS、Terraform 経路、Alloy は別試験。

[Oracle External Catalogs](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/external-catalogs.html) は接続に CREATE SESSION、対象 SELECT、ディレクトリ READ・WRITE、INSERT に DWROLE を案内している。読取試験の成功だけから他環境の必要権限を判断しない。読取用には書込ロールを付けず、不足なら接続設計を再確認する。UPDATE と DDL は非対応。pushdown.sql の INSERT も別試験で DATA_ACCESS_LAYER_0069。表作成・MERGE は DB 側で行う。

## 起動前の一括確認と承認

全コマンドに同じ `--env "$ENV" --spec "$SPEC"` を付ける。既存の[作成・費用・保持承認](lakehouse.md)を先に行う。通常の非公開バケットは原本と各層用。通常のカタログ投入には利用者発行 PAR、診断用バケット、ADB の追加バケット読取 IAM、Spark 向け Wallet 配布、JDBC 用 Credential Store を要求しない。

1. `inspect-ai` で6項目・所有証跡と実測条件を確認する。端末での認証確認の許可後に `verify-db` で SINGLE Wallet、ADMIN、SQLcl、APEX を確認する。`inspect-catalog` で同じ DB の自動カタログを確認。接続主体が安全に分離され、同期と対象表の読取・追記実績があれば再利用を優先。管理者接続や権限不明なら専用カタログを提案する。
2. 非公開環境 JSON に下記の `spark_routes.write` を指定する。最初は key 未確定でも準備可能。`catalog-setup` は DB 辞書を読み、対象、作成予定、既存・不足の直接権限、直接ロール経由、デフォルト状態、クォータと SQL をまとめる。未確認や過大権限は調査する。多段ロールや PUBLIC を含む全実効権限の監査ではない。対象はデモ ID 由来の専用ユーザーだけ。
3. 所有者 DATA 100M、DB 保管費、DWROLE の広い権限と共有ディレクトリの影響、APEX と Reader の参照範囲、端末資格情報の作成を提示する。利用者が承認したら `catalog-setup --approve CODE`。DDL は自動コミットのため中断後は差分を再計画し、所有不明なら停止。差分承認を run の許可に使わない。最小権限の調査を明示依頼されたときだけ `"diagnostic_grants":["INSERT"]` 等で不足1項目を選ぶ。通常はこの設定を省く。
4. カタログ作成・同期が必要なら別途許可を得る。Workbench の Master Catalog から同じ ALH への External Catalog を作成する。接続主体は出力された `D_<DEMO_ID>_LOAD`。OS 資格情報ストアの該当デモの CATALOG_LOAD を使い、実行者が Workbench の安全な入力欄で設定する。必要な場合のみ接続用 Wallet を所定の機密経路で登録する。接続試験後に Refresh し、所有者の DEMO_STAGE を確認する。CLI はカタログや資格情報を自動登録しない。手動操作時は完了済み工程、対象、操作、再開方法を明示する。
5. `inspect-catalog` の key・表示名、実際の接続先・主体・証跡を記録する。例の山括弧を置換し、秘密値は入れない。確認不能は空欄にして停止する。専用経路の初回だけ、追記実績がなくても承認後の同じ Notebook で確認できる。自動経路は `auto_catalog` と read・write の実績が必要。広い権限を承認した投入ユーザーを SQL Tool に使わない。

```json
{
  "spark_routes": {"write": {"kind":"dedicated_catalog","key":"<key>","publish":"admin_plsql"}},
  "catalog_checks": {
    "<key>": {
      "key":"<key>", "catalog":"<表示名>", "aidp":"<AIDP OCID>", "adb":"<ALH OCID>",
      "binding":"<関連の確認記録>", "checked_on":"<YYYY-MM-DD>", "method":"<接続方式>",
      "user":"D_<DEMO_ID>_LOAD", "schema":"D_<DEMO_ID>_OWNER", "table":"DEMO_STAGE",
      "operation":"append", "grants":"<差分確認記録>", "objects":"<可視表確認記録>",
      "schema_probe":"<同期確認記録>", "broad_grants_reviewed":true
    }
  }
}
```

6. `run` の見積もり、対象、ADMIN による公開呼出し、停止までの Spark 費用を示し、承認後に `run --approve CODE`。Spark は既知行→列順→不足分 append / insertInto→別読取→同じ ID の SKIP を1ジョブで検証。表所有者はログイン不可。投入主体にはステージだけ、APEX 解析用 AIDP_DEMO と Agent 用 READ には公開表の SELECT を分ける。Agent には Reader で別途読取接続を設定・検証する。SQL ノードを含む場合は `spark_routes.write.reader_key` に別カタログのキーを指定し、Reader の確認記録に sql_tool の試験結果を残す。CANVAS 内の実際の接続設定も別途照合する。APEX 閲覧者は DEMO_VIEWER。
7. STOPPED 後に SQLcl で件数・一意数・合計、Python で期待 ID と値を照合し、端末から制御用 PL/SQL を呼ぶ。業務行の中継はしない。標準3題の1対象1明細を前提とし、多明細は案件別集計と受入条件を実装する。PK、ステージと受領履歴のロック、件数・値検証、受領 MERGE を単一トランザクションで実行。空なら公開表を空にし受領を記録。同じスナップショットの異なる内容は停止。過去バッチによる巻き戻しは行わない。ステージと履歴は専用 ALH 内に保持し、容量・削除対象に含める。

## 障害時の順序

- `status` で工程と対象を確認する。処理中・応答断は同じ仕様の `resume`。作成応答不明時は保存済みの同一要求とトークンだけで23時間以内に再照合。期限外や不一致なら再送せず実行履歴を調査する。終端失敗後の新規ジョブは原因解消・再承認後。公開応答断時は成功ランを再利用し受領履歴で二重公開を防ぐ。
- 専用 Spark は成功・終端失敗時に停止要求から STOPPED まで確認。停止失敗は `stop-spark` または `resume`。稼働中ランや作成結果不明時は先に照合する。他の Compute は停止しない。停止後も ALH、Master Catalog、AI Compute、保管費を確認する。
- Spark を再起動する前に `load-history` と `catalog-setup`。OWNER_NAME は接続主体と異なるため、表所有者・表・時刻・操作 ID・状態・行数・ログ表有無を確認。FILE_URI_LIST は表示しない。[Oracle ロード履歴](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/load-data-cloud-monitor.html)
- PLS-00201 は DBMS_CLOUD の直接 EXECUTE、ORA-01031 は DWROLE の既定状態、直接 READ/WRITE・INSERT を確認。ORA-01950 は所有者クォータ、HTTP は期限・対象・到達性、行拒否は CSV・列順・桁、表不明は同期と大文字小文字を確認する。権限を都度追加して Spark を再起動しない。

## 別承認の COPY_DATA 再現試験

通常の転送と分離する。Spark 停止中だけ、別承認で用意した同一コンパートメントの非公開・複製なし・バージョン管理無効の専用バケットを使用する。DemoOwner と DemoInstance は現スタックと同じ値、Purpose は CopyProbe。環境 JSON に `probe_bucket` と `probe_bucket_id` を設定する。既存の原本バケットは不可。

`probe-copy` の対象、固定 CSV、通信料、単一オブジェクト読取 PAR の発行と即時失効、DB 履歴に URL が残るリスクを説明し、別承認で `probe-copy --approve CODE`。投入ユーザーでバインドした [COPY_DATA](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/dbms-cloud-subprograms.html) を実行する。失敗・中断でも失効と一覧照合を行う。強制終了や応答断は `recover-copy` を最優先し、未確認なら再発行しない。[PAR は5分で期限切れになる設定](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/usingpreauthenticatedrequests.htm)とする。URL、Wallet、SQL 生ログをチャットや進捗に残さない。

試験行・CSV は `cleanup-copy` の別承認後に `cleanup-copy --approve CODE` で回収する。今回の ID と ETag を照合する。専用診断バケット・権限は自動削除しない。所有・残存物・利用者の削除承認を別途確認する。診断資産の整理前には Destroy を進めない。
