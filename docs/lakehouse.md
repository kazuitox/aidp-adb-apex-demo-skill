# AI 機能と Lakehouse の作成・復旧

## 方式を選んで承認する

1デモ1スタック。新規案件の非公開環境 JSON で `agent` を使うときに `lakehouse_mode` を選ぶ。未指定時は AI ありで `aidp_new`、AI なしで `standard`。既存環境に新しい方式を適用しない。方式変更は新規の demo_id とスタックで計画する。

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

## 作成後の確認

以下は承認を得た実機試験の手順。全コマンドに同じ `--env "$ENV" --spec "$SPEC"` を付ける。承認コードは対話で明示的な許可を得た段階だけ使用する。

1. `plan` → スタック承認 → `plan --approve STACK_CODE` → 基盤承認 → `apply --approve PLAN_CODE`。新規 AI 方式では DB を別リソースとして作らない。
2. `status` は保存済みの記録、`inspect-ai` は SDK と Workbench の読取診断。AIDP と既定 Workspace の ACTIVE、CREATE_AI_DATA_PLATFORM と ENABLE_AI_FEATURES の SUCCEEDED、AI READY、Lakehouse AVAILABLE の全6項目と仕様を照合する。AI 機能の READY は Agent 配備成功を意味しない。
3. 自動 DB は Apply 前後の一覧差分、対象コンパートメント、AIDP 作成後の時刻、単一の新規 DW 候補、両作業要求を照合する。さらに作業要求の DB 作成記録または DB 作成 Audit の principal / caller と AIDP OCID の一致を要求する。名前の末尾は根拠に使わない。監査反映待ちは再照合し、候補複数、同名、関連証跡なしなら進めない。監査主体がサービス名だけの環境でも推測しない。
4. 認証確認の許可後に `verify-db`。mTLS では OS 資格情報ストアに専用パスワード、Git 外の `~/.local/share/aidp-demo-wallets/<instance>/` に SINGLE ZIP と必要な2ファイルを保存する。ディレクトリ700、ファイル600。Python Thin は config_dir と wallet_location、SQLcl は set cloudconfig を使用。TCPS 1522 LOW、ADMIN、SELECT 1、APEX 版と VALID、APEX_ADMINISTRATOR_ROLE、APEX_INSTANCE_ADMIN を個別記録。管理画面は同一オリジンでログインし Create Workspace の表示だけ確認する。英語 UI を想定。`verify_admin_ui: false` の場合は未確認とする。
5. 新規 AI の `run` は追加実行の確認内容を提示する。モデル送信・料金・Spark 接続の証跡を確認し、許可後に同じ条件で `run --approve RUN_CODE`。既存 DB は読取までで終了する。

## Spark の検証ゲート

端末の Wallet と Spark 用の配布方式は独立して検証する。PC パス、共有領域、Notebook 埋込み、broadcast、addFile による Wallet 配布は禁止。検証用に限定したユーザー・表の作成、権限付与や書込にも事前承認を得る。

|経路|必要な証拠|
|---|---|
|外部カタログ CATALOG|対象表の既知行読取。追記の許可と対応を別途確認。成功しても公開プロシージャの実行証明にはならない|
|直接 JDBC|専用 Compute のドライバー・全 Executor に同一の機密ファイルを読取専用で安全に配置できること。Thin、Oracle PKI 等の対応、LOW・TCPS とサーバー名検証、実ワーカーのタスク ID、試験 ID ごとの1件追記・再実行後の独立照合|

配布 API の実機確認は未完了。実績が取れた場合のみ環境 JSON の `spark_mtls` に `mode`（JDBC）、`aidp`・`adb`（対象 OCID）、`wallet_dir`（対象 Compute 専用の /opt 配下）、`secure_mount`・`driver`・`executor`・`write_replay`（実証記録への参照）、`checked_on` を記録する。証跡がなければ公開を保留する。実行時もドライバー接続と Spark JDBC 読取を検証してからステージングし、検証済みバッチだけ公開する。失敗時は前回結果を保持する。

## 復旧と削除

- 途中の COMPONENT_FAILURE ログだけで中止しない。応答断は `resume` で同じジョブと作業要求を追跡する。SDK 作成結果が不明なら所有タグを照合し、再作成しない。最終 FAILED、tainted、所有不明は別途復旧計画を提示する。再 Apply、置換、untaint、State 編集、ACL 緩和、SDK への無断切替は禁止。
- `destroy-plan` の前に、保持するテーブル、APEX、意思決定履歴、Workspace、AI 資産、バックアップ・切離し要否を確認する。既存 DB は AI 無効化と切離しを別途承認し、DISABLED と DB AVAILABLE を確認するまで SDK 作成の AIDP も削除しない。[無効化で AI 資産が失われる](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-feature-enablement.html)ため自動切離しはしない。
- 削除の明示承認後だけ `destroy --approve DELETE_CODE` を使う。自動 DB には単独削除を送らない。対象 DB が連動終了しなければスタックを保持する。既存 DB の保持を確認し、スタック削除後は専用 Wallet と専用の資格情報だけを消す。既存 ADMIN は削除しない。

## 2026-12-22 の根拠と限界

シカゴでの別試験では Python SDK 2.195.0 の新規作成から約37秒で DB が作成要求され、8分57秒で AI READY。途中の COMPONENT_FAILURE は4回。端末から Python と SQLcl、APEX 26.2.2 管理画面まで成功。事前作成 DW を指定した試行は本体 ACTIVE、有効化は ACCESS で失敗。原因は ACL または DB 指定単独と断定できない。

[Provider 8.29.0](https://github.com/oracle/terraform-provider-oci/blob/v8.29.0/internal/service/ai_data_platform/ai_data_platform_ai_data_platform_resource.go) の Create は設定された属性のみ代入する。[Go SDK 65.124.0 の型](https://github.com/oracle/oci-go-sdk/blob/v65.124.0/aidataplatform/create_ai_data_platform_details.go)と[送信処理](https://github.com/oracle/oci-go-sdk/blob/v65.124.0/common/http.go)から、未指定の任意フィールドは JSON から除かれると判断した。Provider の取得処理から自動 DB ID は確定できない。is_enable_ai_feature は ForceNew、更新時の vectorDbAdminCred とスキーマの vector_db_admin_cred も不一致。新規 Terraform 経路、監査関連付け、Spark mTLS、Agent、APEX 配備、連動削除の自動化は実機未検証。Alloy は独立して確認する。
