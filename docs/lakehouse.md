# AI 機能と Lakehouse の作成・復旧

## 方式を選んで承認する

1デモ1スタック。新規案件の非公開環境 JSON で `agent` または `"aidp_ai": true`（RAG 等）を使うときに `lakehouse_mode` を選ぶ。未指定時は AI ありで `aidp_new`、AI なしで `standard`。既存環境に新しい方式を適用しない。方式変更は新規の demo_id とスタックで計画する。

|方式|Resource Manager が管理するもの|サービス・SDK の担当|
|---|---|---|
|standard|非公開バケット、AIDP、OLTP 20 GB・2 ECPU、ADMIN|従来の SERVER / LOW、許可 CIDR|
|aidp_new（AI 推奨）|バケット、AI 有効の AIDP、ADMIN|AIDP が新規 Lakehouse を作成。SDK で発見・監視し、連動終了を確認|
|terraform_dw（明示時のみ）|バケット、DW 1 TB・2 ECPU、ADMIN、作成済み DB を指定する AIDP|従来の AI 方式。許可 CIDR、拡張なし、LICENSE_INCLUDED。有効化失敗例あり|
|existing（明示時のみ）|バケットのみ|SDK が新規 AIDP を作成し、同一コンパートメントの指定済み Lakehouse に接続。既存 DB は管理・削除対象外|

既存方式は `"lakehouse_mode": "existing", "existing_adb_id": "<既存DBのOCID>"` を指定する。管理者が OS の資格情報ストアにサービス名 `aidp-existing-<既存DBのOCID>`、アカウント `ADMIN` を準備する。値は既存 DB への関連付けと接続検証だけに使う。既存 ADMIN を Terraform 変数、出力、State に渡さないため SDK 経路を分離した。利用者の許可なく既存 DB を選ばない。関連付けによるサービス側の構成変更は承認範囲に含める。業務スキーマの作成、公開、APEX 配備は別途設計・承認が必要で、この経路では実行しない。

### 費用・公開範囲

両作成承認で CLI の注意を全文提示する。新規 DB の ADMIN は Terraform State や過去ジョブの State 取得者に読める。State・Plan 原文、デバッグログ、鍵、Wallet は共有しない。既存 DB は既存契約と設定を確認する。

- [料金の計算例](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/pricing.html)に基づき、Default Master Catalog Compute は最低230 AIDP Units/時を見込む。対象地域・契約の現行料金、常時稼働時間、バックアップ、Object Storage、Spark、AI Compute、Generative AI 推論と送信先を確認する。
- AIDP 自動作成は過去の実測から 26ai DW・2 ECPU・1 TB、CPU 自動拡張あり、ストレージ自動拡張なし、Public Endpoint、接続元 ACL なし、mTLS 必須、BYOL を想定する。個別指定値ではない。拡張時の追加費用、保有ライセンスの適用資格と範囲、公開範囲を承認前に確認する。ライセンス込みの料金を前提にしない。条件が許容されなければ作成しない。実測と異なる場合は自動修正しない。
- 実行者には通常の権限に加え、対象 AIDP・Workspace、Work Request、ADB 一覧と詳細、必要時の OCI Audit 読取、対象の SINGLE Wallet 生成権限が必要。AIDP サービス主体の DB 作成・接続権限は管理者と別途確認する。

## 1デモ・1スタック・1 ALH

[Oracle AI Feature Management](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-feature-enablement.html) は AI とデータ処理・Gold の共用を想定している。[DB ユーザー作成](https://docs.oracle.com/en/cloud/paas/autonomous-database/serverless/adbsb/manage-users-create.html)に従い、業務領域には専用ユーザーと DATA クォータを割り当てる。

- 新規 AI デモの[外部カタログ経路](catalog-loading.md)は所有者、投入、Agent 参照、APEX を分離する。
- 従来の JDBC 版は専用 DB ごとに `AIDP_DEMO` が業務表・Gold・公開 PL/SQL を所有し、ロードと APEX 解析を兼ねる。DATA 100M、CREATE SESSION/TABLE/PROCEDURE。Workspace の閲覧者は `DEMO_VIEWER`。共用 ALH では初回の同名ユーザーや Workspace を流用せず、再開時は DB OCID・ユーザー ID・Workspace ID を照合する。ADMIN と AIDP 管理領域には業務表を置かず、内部メタデータや資格情報を編集しない。
- 案件に応じてデータマート、模擬業務表、RAG 文書・ベクトル、シミュレーション、意思決定・実行履歴を同じ DB に置く。分離が必要なら demo_id 由来の名前で所有者、ステージ追記と公開実行だけの Loader、公開ビュー SELECT だけの Reader、APEX 解析用 App を設計する。Agent に所有者の資格情報を渡さない。
- ALH の ECPU・自動拡張・ストレージ・バックアップは1台分。自動作成でも有料。Master Catalog、Spark、AI Compute、Object Storage、推論・Embedding・Rerank は利用量と契約単価で別計上する。BYOL、公開範囲、費用が未確認なら作成を保留する。
- 既存業務 DB 必須、独立した保持期間、ネットワーク境界、性能・可用性、負荷分散、本番再現、契約・技術制約がある場合だけ分離を比較する。まず1台の `terraform_dw` 等で解決できるか確認する。1台で成立しない理由、分離の利点、追加費用・通信設定・運用・削除と保持への影響を説明する。2台目は自動作成せず別途承認と設計が必要。既存 DB の DDL・権限変更・投入・配備・削除も各別承認が必要で、標準 CLI では実行しない。

## 作成後の確認

以下は承認を得た実機試験の手順。全コマンドに同じ `--env "$ENV" --spec "$SPEC"` を付ける。承認コードは対話で明示的な許可を得た段階だけ使用する。

1. `plan` → スタック承認 → `plan --approve STACK_CODE` → 基盤承認 → `apply --approve PLAN_CODE`。新規 AI 方式では DB を別リソースとして作らない。
2. `status` は保存済みの記録、`inspect-ai` は SDK と Workbench の読取診断。AIDP と既定 Workspace の ACTIVE、CREATE_AI_DATA_PLATFORM と ENABLE_AI_FEATURES の SUCCEEDED、AI READY、Lakehouse AVAILABLE の全6項目と仕様を照合する。AI 機能の READY は Agent 配備成功を意味しない。
3. 自動 DB は Apply 前後の一覧差分、対象コンパートメント、AIDP 作成後の時刻、単一の新規 DW 候補、両作業要求を照合する。さらに作業要求の DB 作成記録または DB 作成 Audit の principal / caller と AIDP OCID の一致を要求する。名前の末尾は根拠に使わない。監査反映待ちは再照合し、候補複数、同名、関連証跡なしなら進めない。監査主体がサービス名だけの環境でも推測しない。
4. 認証確認の許可後に `verify-db`。mTLS では OS 資格情報ストアに専用パスワード、Git 外の `~/.local/share/aidp-demo-wallets/<instance>/` に SINGLE ZIP と必要な2ファイルを保存する。ディレクトリ700、ファイル600。Python Thin は config_dir と wallet_location、SQLcl は set cloudconfig を使用。TCPS 1522 LOW、ADMIN、SELECT 1、APEX 版と VALID、APEX_ADMINISTRATOR_ROLE、APEX_INSTANCE_ADMIN を個別記録。管理画面は同一オリジンでログインし Create Workspace の表示だけ確認する。英語 UI を想定。`verify_admin_ui: false` の場合は未確認とする。
5. 新規 AI の `run` は追加実行の確認内容を提示する。モデル送信・料金・Spark 接続の証跡を確認し、許可後に同じ条件で `run --approve RUN_CODE`。既存 DB は読取までで終了する。

## 外部カタログを確認する

以下は読取診断用。投入には[専用ユーザーと対象表に紐付いた設定例](catalog-loading.md)を使う。

`inspect-catalog` は [Workbench の一覧・詳細 GET](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/api-catalog.html) で EXTERNAL の ADW/ALH 候補を列挙する。関連証跡と同期成功が揃えば [スキーマ一覧](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-schemas-get.html)と[テーブル一覧](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-tables-get.html)で AIDP_DEMO の可視性を調べる。DB の所有確認とは独立している。名前だけで自動作成と断定しない。接続プロパティの原文は保存しない。新規 AI の `verify-db` と `run` でも確認する。

1. 接続先 OCID、接続方式、実ユーザー、許可範囲、可視のスキーマ・表を照合する。必要なら業務スキーマ作成後に再調査する。同期が成功し新規表の既知行が見えるまで再利用しない。
2. 非公開環境 JSON の `catalog_checks` にカタログキー別の証跡を記録する。例の山括弧は実測値または非機密の検証記録 ID に置き換える。確認できない項目は省略する。認証情報を入れない。

```json
{
  "catalog_checks": {
    "<key>": {
      "aidp": "<AIDP OCID>", "adb": "<ALH OCID>", "checked_on": "<確認日>",
      "binding": "<関連根拠>", "method": "<接続方式>", "user": "<専用ユーザー>",
      "grants": "<権限照合>", "objects": "<可視表一覧>", "schema_probe": "<新規表確認>",
      "least_privilege": true, "read": "<Spark 読取試験>"
    }
  },
  "spark_routes": {"read": {"kind": "auto_catalog", "key": "<key>"}}
}
```

3. 書込の再実行試験は `write`、SQL Tool の権限・回答試験は `sql_tool` に別記する。API が返さない権限や実行結果は証跡の有無を判定するだけで自動実証しない。安全な自動カタログを優先し、不足時には同じ ALH に専用ユーザーとカタログを提案する。DB は増やさない。
4. `spark_routes.read` と `write` は独立に `auto_catalog` / `dedicated_catalog`（key 指定）、`jdbc` / `connector`（aidp、adb、checked_on、driver、executor と read または write_replay の証跡）を選択できる。これは経路の検証用。業務入力のカタログ読取と標準コネクタは案件別 Notebook で実装する。新規 AI のステージ投入は[外部カタログ](catalog-loading.md)を第一候補とする。明示した JDBC は維持し、いずれも PL/SQL で公開する。

## Spark の検証ゲート

端末の Wallet と Spark 用の配布方式は独立して検証する。PC パス、共有領域、Notebook 埋込み、broadcast、addFile による Wallet 配布は禁止。検証用に限定したユーザー・表の作成、権限付与や書込にも事前承認を得る。

|経路|必要な証拠|
|---|---|
|外部カタログ CATALOG|対象表の既知行読取。追記の許可と対応を別途確認。成功しても公開プロシージャの実行証明にはならない|
|直接 JDBC|専用 Compute のドライバー・全 Executor に同一の機密ファイルを読取専用で安全に配置できること。Thin、Oracle PKI 等の対応、LOW・TCPS とサーバー名検証、実ワーカーのタスク ID、試験 ID ごとの1件追記・再実行後の独立照合|

配布 API の実機確認は未完了。実績が取れた場合のみ環境 JSON の `spark_mtls` に `mode`（JDBC）、`aidp`・`adb`（対象 OCID）、`wallet_dir`（対象 Compute 専用の /opt 配下）、`secure_mount`・`driver`・`executor`・`write_replay`（実証記録への参照）、`checked_on` を記録する。証跡がなければ公開を保留する。実行時もドライバー接続と Spark JDBC 読取を検証してからステージングし、検証済みバッチだけ公開する。失敗時は前回結果を保持する。

## 復旧と削除

AI 無効化と Destroy を別の操作として扱う。[公式の無効化手順](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-feature-enablement.html)では新規 ALH に Detach and keep / Detach and delete があり、既存 ALH は保持のみ。AI 資産消失の影響と契約を確認する。[SDK DeleteAiDataPlatform](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/ai_data_platform/client/oci.ai_data_platform.AiDataPlatformClient.html) と Provider 8.29.0 の Delete は本体削除であり、強制削除フラグは保持指定に使わない。[本体削除の公式手順](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/get-started-oracle-ai-data-platform.html)にある選択対象は Master Catalog の管理データと全 Workspace のファイル類であり、ALH の保持を保証する記載はない。過去には ALH が連動終了した。今回の Terraform 経路の挙動は未検証。

|方針|非公開環境 JSON の alh_retention と実行条件|
|---|---|
|A 全削除|共用 ALH の保持不要を確認し `delete`。destroy-plan の対象を示し、別途承認後に実行|
|B 切離し保持| `keep`。無効化・切離しの可否を確認し別承認。保持 DB の可用性、費用、所有と今後の管理を確認。標準 Destroy は使わない|
|C 退避後削除| `export`。業務・履歴・APEX を対象外の保存先に退避し復元試験。確認後に A を再計画|
|D 環境維持| `stop`。対象 Compute ごとの停止可否、依存関係と残存料金を確認して別承認|

B〜D は検討手順であり自動実行しない。未指定・不明の場合も適用開始済みの aidp_new では事前整理から停止する。

- 途中の COMPONENT_FAILURE ログだけで中止しない。応答断は `resume` で同じジョブと作業要求を追跡する。SDK 作成結果が不明なら所有タグを照合し、再作成しない。最終 FAILED、tainted、所有不明は別途復旧計画を提示する。再 Apply、置換、untaint、State 編集、ACL 緩和、SDK への無断切替は禁止。
- `destroy-plan` の前に、保持するテーブル、APEX、意思決定履歴、Workspace、AI 資産、バックアップ・切離し要否を確認する。既存 DB は AI 無効化と切離しを別途承認し、DISABLED と DB AVAILABLE を確認するまで SDK 作成の AIDP も削除しない。[無効化で AI 資産が失われる](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-feature-enablement.html)ため自動切離しはしない。
- 削除の明示承認後だけ `destroy --approve DELETE_CODE` を使う。自動 DB には単独削除を送らない。対象 DB が連動終了しなければスタックを保持する。既存 DB の保持を確認し、スタック削除後は専用 Wallet と専用の資格情報だけを消す。既存 ADMIN は削除しない。

## 2026-12-22 の根拠と限界

シカゴでの別試験では Python SDK 2.195.0 の新規作成から約37秒で DB が作成要求され、8分57秒で AI READY。途中の COMPONENT_FAILURE は4回。端末から Python と SQLcl、APEX 26.2.2 管理画面まで成功。事前作成 DW を指定した試行は本体 ACTIVE、有効化は ACCESS で失敗。原因は ACL または DB 指定単独と断定できない。

[Provider 8.29.0](https://github.com/oracle/terraform-provider-oci/blob/v8.29.0/internal/service/ai_data_platform/ai_data_platform_ai_data_platform_resource.go) の Create は設定された属性のみ代入する。[Go SDK 65.124.0 の型](https://github.com/oracle/oci-go-sdk/blob/v65.124.0/aidataplatform/create_ai_data_platform_details.go)と[送信処理](https://github.com/oracle/oci-go-sdk/blob/v65.124.0/common/http.go)から、未指定の任意フィールドは JSON から除かれると判断した。Provider の取得処理から自動 DB ID は確定できない。is_enable_ai_feature は ForceNew、更新時の vectorDbAdminCred とスキーマの vector_db_admin_cred も不一致。新規 Terraform 経路、監査関連付け、Spark mTLS、Agent、APEX 配備、連動削除の自動化は実機未検証。Alloy は独立して確認する。

## 次回の実機試験

1. 別の新規 demo_id、専用スタック、リージョンとコンパートメントを提示する。ライセンス、ネットワーク、想定利用時間と費用、既存環境への影響、試験後の保持と削除方法を確認する。スタック作成と Apply を個別承認し、Terraform Plan の DB リソースが0件であることを確認する。
2. 作成後の6項目、DB 所有証跡と実測条件を確認する。Wallet で認証し、管理画面、カタログ一覧を確認する。業務スキーマ・試験表を作る場合は別途許可を得る。
3. 同期後の表を再検出し、Reader の参照と権限外アクセス拒否、SQL Tool の結果を確認する。分散 Spark は Driver と Worker を別々に確認し、正常・空・再投入・途中失敗で公開結果を照合する。APEX の解析スキーマ、実データ、画面の一致を確認する。
4. 保持と全削除の試験は別々に計画する。各試験の前に明示承認を得る。保持時は ALH・業務表・APEX の継続利用、全削除時は連動終了と課金資産の残存を確認する。
