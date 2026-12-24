# AIDP・ADB・APEX デモ構築 Skill

お客様から伺った業務課題をもとに、AI を活用して短期間で動くデモを作成するための Codex Skill です。

業務シナリオの検討から、テストデータの作成、クラウド環境の構築、データ加工、AI の活用、業務アプリケーションの開発までを支援します。Oracle AI Data Platform（AIDP）でデータを加工し、Autonomous Database（ADB）に保存した結果を Oracle APEX の画面で確認します。

デモの準備にかかる時間を短縮し、お客様との対話で得たフィードバックをデータや業務ルール、画面に反映しやすくすることを重視しています。

## この Skill の開発方針

お客様向けのデモを準備する際、担当者が OCI のネットワークやアクセス権限を自由に変更できるとは限りません。次の打ち合わせまでに環境の準備に使える時間も限られています。

この Skill では、利用者に付与された OCI の権限と利用可能なサービスを確認し、その範囲で業務シナリオを実現する方法を検討します。環境構築の負担を減らし、**実際に動くデモを見ながら、お客様と業務課題の解決策を検討する時間を増やすこと**が目的です。

例えば、契約更新のデモでは、次のような問いをお客様と一緒に検討します。

- 契約情報とサービスの利用履歴を組み合わせると、どの顧客に解約の兆候が見えるか。
- AI がその兆候を根拠とともに要約すると、営業担当者の確認作業をどこまで減らせるか。
- 抽出条件を変えると、今週連絡すべき顧客や対応の優先順位はどう変わるか。

## 設計上のトレードオフ

デモを短期間で作成するため、標準構成では次の方針を採用しています。

| 設計方針 | 目的 | 利用上の制約 |
| --- | --- | --- |
| DB に Public Endpoint を利用 | 専用ネットワークの設計・構築にかかる作業を減らす | 公開接続が許可された環境を想定。Private 構成では接続経路の設計と実機検証が必要 |
| デモに必要な規模でリソースを用意 | 準備時間と利用費用を抑える | 本番のデータ量や同時利用者数での性能は別途評価が必要 |
| 新規の AIDP AI デモでは Autonomous AI Lakehouse（ALH）1台を AI・業務データ・APEX で共用 | DB の台数と接続設定を減らす | 障害や削除の影響が複数の用途に及ぶため、分離やデータ保持の要件を事前に確認 |
| 公開サンプルや合成データを利用 | お客様の実データの提供を待たずに検討を始める | 実データでの分析結果や AI の回答品質は別途検証が必要 |
| 端末の OS 資格情報ストアと短時間の読取専用 PAR を利用 | AIDP への DB パスワード登録と ADB への恒常的なバケット読取権限の付与を省く | 端末から取込を制御する必要があり、PAR の URL を知る人は失効まで対象ファイルを読める |
| Terraform、OCI SDK、REST API、SQLcl を併用 | 基盤の構築からデータ加工やアプリ配備まで、工程に応じてツールを使い分ける | Terraform が管理する範囲は基盤の一部。後続の処理は各ツールで実行結果を確認 |
| 一部の設定は利用者や環境管理者が実施 | 環境ごとの権限や認証方式に対応する | IAM の設定や、利用経路に応じて資格情報・外部カタログの登録が必要 |
| デモ専用の環境を用意し、利用後に承認を得て削除 | 継続的な運用負担や費用を抑える | 残したいデータやアプリは削除前に保存方法を確認 |

デモ用途でも、所属組織のセキュリティポリシーとサービスの利用条件を満たす必要があります。構築前に、[必要な OCI 権限](#oci-の-iam-アカウントと権限)、[DB の公開範囲と認証方式](docs/lakehouse.md#費用公開範囲)、[新規 DB の ADMIN パスワードを含む Terraform State の取得権限](#作成を承認する)を確認してください。

> [!IMPORTANT]
> **この Skill が提案・構築するのは、限られた権限と時間の中で業務シナリオを実演するための構成です。本番環境への適用は想定していません。**
>
> 本番導入やお客様固有の環境での技術検証には、ネットワーク、セキュリティ、性能、可用性、運用、製品のサポート範囲を含め、個別の要件に基づく設計と検証が必要です。デモの構築実績や所要時間だけで、本番環境での実現可否や構築工数を判断することはできません。
>
> Agent API による自動配備は模擬試験の段階です。各工程の確認範囲は[検証記録](docs/verification.md)を参照してください。

## OCI Alloy での利用について

OCI パブリッククラウドで動作を確認した機能や構築手順も、**OCI Alloy で利用する場合は、対象の Alloy 環境で別途検証が必要です。**

## デモの作成例

![定額制サービスの解約率に悩むお客様向けに分析デモを依頼する例。Codex がダミーデータを使った解約リスクの分析を提案し、AIDP が自動作成する ALH 1台を AI・業務データ・Gold・APEX で共用します。](docs/images/getting-started.svg)

**OCI の作成先や認証設定が未定でも、相談を始められます。** 秘密鍵やパスワードはチャットや添付メモに含めないでください。

練習するには、このリポジトリを Codex で開き、チャットに次の一文を貼り付けてください。

```text
$aidp-demo 標準の練習を始めてください。契約更新の要件例をもとに、デモの内容を相談したいです。
```

## 目次

1. [どんな環境ができるか](#どんな環境ができるか)
2. [練習用デモを選ぶ](#練習用デモを選ぶ)
3. [デモの相談を始める](#デモの相談を始める)
4. [AI 機能の選び方](#ai-機能の選び方)
5. [PC に用意するもの](#pc-に用意するもの)
6. [OCI の IAM アカウントと権限](#oci-の-iam-アカウントと権限)
7. [OCI に構築する](#oci-に構築する)
8. [デモの説明用 HTML スライド](#デモの説明用-html-スライド)
9. [デモ終了後に環境を削除する](#デモ終了後に環境を削除する)
10. [技術資料](#技術資料)

## どんな環境ができるか

![練習用デモ。AIDP が公式 CSV を加工し、ADB が非公開バケットの Gold を短時間の PAR で取得。](docs/images/architecture.svg)

練習用のデータは **AIDP が Oracle 公式 GitHub から直接取得**します。標準構成では、実行 PC が OS の資格情報ストアを使って ADB に接続し、ADB が Object Storage から Gold を直接取り込みます。PC は CSV や Gold ファイルを中継しません。

**対象は公開サンプルと承認済みの非機密の合成データです。** 実行 PC は Gold の Parquet 1個に読取専用の事前認証済リクエスト（PAR）を5分間だけ発行します。URL を知る人は失効まで読めるため、取込の成否にかかわらず直ちに削除を試み、失効を確認してから公開します。DB のロード履歴などに URL が残る可能性があります。

AIDP Credential Store への DB パスワード登録は不要です。Notebook の完了後も、実行 PC の CLI が取込と失効を制御します。ローカル Spark と模擬試験の範囲、実機での確認項目、旧 JDBC 設定の移行方法は[Gold の転送と復旧](docs/gold-transfer.md)をご覧ください。

| 新規作成するもの | 現在の構成案 |
| --- | --- |
| Resource Manager | 1デモにつき専用スタック1件。Terraform で以下の基盤を管理 |
| AIDP | 既定ワークスペース、Spark ドライバーとワーカー各1台（各1 OCPU・16 GB、専用 Spark は処理後に停止確認、アイドル上限30分）、Notebook、ジョブ |
| Object Storage | 非公開バケット1個。原本と Bronze・Silver・Gold を保存 |
| ADB・APEX | 通常は 2 ECPU・20 GB・自動拡張なし。AIDP の AI 機能用 Lakehouse は 2 ECPU・1 TB・CPU 自動拡張ありを想定。解析スキーマ、実テーブル、APEX ワークスペースとアプリ |

実際の仕様と課金範囲は対象リージョンの提供条件と作成計画で確認します。[データ加工の詳細](#oracle-公式サンプルを-aidp-から直接取り込む)

## 練習用デモを選ぶ

| | 契約更新リスク管理（標準） | 設備保全 |
| --- | --- | --- |
| 誰が何を決めるか | 営業担当者が今週連絡する顧客を選ぶ | 保全担当者が作業指示のない設備の確認順を決める |
| 初回 | 7月27日週は Account B・H の2社。年間経常収益（ARR）は計375万米ドル | 最新点検で不具合があり、作業指示のない4設備 |
| データを変えた後 | 8月3日週は Account H の1社。ARR は195万米ドル | A0006 に練習用の指示を追加すると3設備 |
| 初回の条件を変える例 | 「120日を90日にして」で1社に | 「供給先が1,000以上の設備だけに絞って」で2設備に |
| 関連ファイル | [要件例](examples/renewal.md)・[実行仕様](specs/renewal.json) | [要件例](examples/maintenance.md)・[実行仕様](specs/maintenance.json) |

設備保全を試す場合は、次の一文で始めます。

```text
$aidp-demo 設備保全の練習を始めてください。
```

## デモの相談を始める

チャットに直接書くか、要件をまとめたメモを添付してください。**誰が、何を見て、何を判断するか**を伝えると、Codex が必要なデータ、加工方法、画面で見せる変化を提案します。

```text
$aidp-demo 営業担当者が今週連絡すべき顧客を選ぶデモを作りたいです。
契約更新が近い顧客の利用状況と問い合わせ状況を、同じ画面で確認したいです。
```

### テストデータの方法と規模を選ぶ

**手元にデータがなくても始められます。** Codex が画面の期待結果から必要な表、項目、関連性、通常時と変化後のデータを提案します。新規案件では AIDP 内での合成を第一候補にし、利用可能な既存データや公式サンプルも検討します。

例えば「動画配信サービスで、視聴時間が減り問い合わせも残っている顧客を探したい」と伝えると、次のように **件数と期間の3案** を比較できます。

|案|顧客数|期間|視聴実績・問い合わせ集計|原本の合計|用途|
|---|---:|---|---:|---:|---|
|A|100人|3か月|各300行|700行|短時間で動作を確認|
|B（この例の推奨）|1,000人|6か月|各6,000行|13,000行|半年分の通常月と直近月の違いを説明|
|C|5,000人|12か月|各60,000行|125,000行|年間のデータを使った加工規模を説明|

合計には顧客マスタを含みます。B は通常月の履歴を保ちながら C より処理量を抑えられます。例では視聴時間が前月比40%以上減り、未解決の問い合わせが2件以上の顧客が **2人 → 4人 → 再実行でも4人** になります。

「B で、その方法で生成してください」のように回答します。別の規模も指定できます。**生成方法と規模に同意した後**、OCI の作成承認を別途行い、AIDP Notebook が固定シードで原本を生成します。PC はデータを生成・中継しません。

月次の増減と事象件数の照合は実装済みです。別のデータ構造や機械学習が必要な場合は、Codex が案件に合わせて生成・加工・画面・検証処理を追加します。[設計と実行手順](docs/test-data.md)・[未承認の要件例](examples/monthly-facts.json)

## AI 機能の選び方

「契約更新リスクの理由を毎週一覧に載せたい」「その場で前週との差を質問したい」など、利用者の操作と期待する回答を伝えてください。Codex は[選定表](.agents/skills/aidp-demo/references/ai-selection.md)に沿って、必要な履歴や明細がどこに残るかを確認し、推奨案、代替案、費用、データ送信先を説明します。**利用者が選んでから実装します。** 練習用デモは AI を使わずに動きます。

| 見せたい場面 | 構成に応じた候補 |
| --- | --- |
| 毎週の加工時に理由を一括生成 | AIDP Gold で `query_model()` を実行 |
| 画面から前週との差を質問 | 必要な履歴を ADB に保存して Select AI で集計 |
| 複数のツールで根拠を調べて回答 | AIDP Agent Flows。処理の流れを図で説明できる **CANVAS** を優先 |

### AIDP の AI 機能を使う場合

新規の Agent・RAG・ナレッジベースは **1デモ・1スタック・1 ALH** が標準です。AIDP が作成する Autonomous AI Lakehouse（ALH）に業務データと Gold を格納し、同じ DB の APEX で表示します。ALH は1台分の費用がかかります。

```mermaid
flowchart TB
  RM[Resource Manager / Terraform] -->|作成| A[AIDP]
  RM -->|作成| O[Object Storage]
  A -->|自動作成| DB
  A --> S[Spark]
  O <-->|原本・Bronze・Silver・Gold| S
  subgraph DB[Autonomous AI Lakehouse 1台]
    M[AI 管理領域・ベクトル]
    B[ステージ表] -->|PL/SQL 公開| G[Gold・業務表・履歴]
    G --> P[同じ DB の APEX]
  end
  O -->|標準は短時間の PAR で取得| B
  S -.->|明示選択時は外部カタログで追記| B
  A -->|AI 機能| M
  A -.->|検証済みの外部カタログで参照| G
```

Agent を伴わない AIDP の AI 機能は環境 JSON で `"aidp_ai": true` を指定します。これは基盤の選択です。RAG の索引やデータ連携は案件別に設計します。ADB 側だけの AI 利用では自動で有効にしません。

作成後に `python demo.py inspect-catalog --env "$ENV" --spec "$SPEC"` で既存カタログを調べます。読取、書込、SQL Tool の判定は独立です。保持方針が未定なら共用 ALH の削除を停止します。[接続・費用・保持の手順](docs/lakehouse.md)を確認してください。

### Spark を起動する前に確認すること

標準の Gold 転送は OS の資格情報ストアと PAR を使います。新規 AI デモで同じ ALH の外部カタログから追記する場合は、次の手順で経路を明示します。

|順序|操作|
|---|---|
|1. 接続と権限|作成後に `verify-db`、`inspect-catalog`、`catalog-setup`。Spark を起動せず、接続先・直接権限・ロール・クォータ・不足 SQL をまとめて確認|
|2. 利用者が承認|DWROLE と共有ディレクトリの影響を確認し、承認した差分だけ適用。既存カタログを安全に使えなければ専用接続を準備|
|3. 1ジョブで確認|既知行の読取、ステージ追記、再読取、同じ入力の SKIP を確認し、専用 Spark を停止|
|4. ALH 内で公開|SQLcl と Python で照合後、PL/SQL が受領履歴と公開表を更新。APEX は公開結果を参照|

[設定例と診断・復旧手順](docs/catalog-loading.md)に従って投入方式を明示してください。別環境で外部カタログの少量追記まで成功しています。新しい自動処理全体は実機未検証です。外部カタログ経路での診断用 PAR は別承認です。

### AIDP AI Agent を選んだ場合

```mermaid
flowchart LR
  A[構成と費用を承認] --> B[Lakehouse と AIDP を準備]
  B --> C[AI Compute と CANVAS を作成]
  C --> D{API 検証}
  D -->|成功| E[配備して ACTIVE を確認]
  D -->|失敗| F[配備を保留]
  E --> G[質問例で回答を確認]
```

Terraform は業務用や APEX 用の DB を追加しません。AI を使わない練習2題は従来の構成です。

|選択|DB の扱い|
|---|---|
|新規 AI（推奨）|AIDP が 26ai DW を作成。所有関係と6項目を照合してから接続を検証|
|既存 Lakehouse を明示指定|SDK で新規 AIDP と関連付け、読み取りまで。既存 DB への公開やアプリ配備は含まない|
|事前作成 DW を明示指定|Terraform が先に DW 1 TB を作る。AI 有効化失敗の実績あり|

自動作成の過去の実測は BYOL、公開エンドポイント、接続元 ACL なし、mTLS 必須でした。ライセンス適用資格、CPU 自動拡張、既定 Master Catalog Compute 最低230 AIDP Units/時、Spark・AI Compute・Generative AI 推論の費用を作成前に確認します。自動作成 DB は AIDP 削除に連動して終了する可能性があります。

[方式・承認・復旧手順](docs/lakehouse.md)に沿って `inspect-ai`、`verify-db` を使います。新規 AI の `run` は追加実行の承認後に進みます。SDK の実機成功と Terraform のローカル検証を区別します。AIDP Spark の mTLS は未検証で、端末の Wallet は転送しません。

[設定例・必要な権限・検証範囲](docs/agent.md)を参照してください。Agent API は模擬試験の段階です。APEX からの呼び出しや回答品質の確認は案件ごとに行います。

## PC に用意するもの

**相談だけなら、Codex でこのリポジトリを開けば始められます。** OCI に構築する場合は次の準備も必要です。

| ツール・設定 | 用途と準備 |
| --- | --- |
| Codex と Git | リポジトリを取得し、ルートフォルダを Codex で開く。同梱の [`$aidp-demo`](.agents/skills/aidp-demo/SKILL.md) を使う |
| Python 3.9〜3.11 | 構築用スクリプト、OCI Python SDK、Oracle DB ドライバーなどを [requirements.txt](requirements.txt) から導入 |
| OCI API 署名キーとプロファイル | **必須**。IAM ユーザーに公開鍵を登録し、PC の `~/.oci/config` でプロファイル（例 `DEFAULT`）と秘密鍵の場所を指定 |
| OCI CLI | **推奨**。`oci setup config` で初期設定、`oci --version` で導入確認。構築処理は Python SDK が同じ設定を読み込むため、設定済みなら CLI 本体は省略可能 |
| OS の資格情報ストア | 構築時に Python の `keyring` で macOS キーチェーンまたは Linux Secret Service を使用。同じ PC・OS ユーザーで再開・削除します |
| SQLcl と対応する Java 実行環境 | APEX の検証・配備に使用。対象版の `apex validate` と `apex import` に対応する SQLcl を用意 |
| Playwright と Chromium | APEX にログインし、表示の照合とスクリーンショットの取得に使用 |

Terraform は OCI Resource Manager が実行します。PC への Terraform の導入は不要です。画面を新規作成・変更する場合は [Oracle の APEX Skill](#apex-画面を新規作成変更する) も用意します。

<details>
<summary>PC のセットアップと認証設定を確認する</summary>

macOS・Linux での例です。取得済みの場合はリポジトリのルートから始めます。

```sh
git clone https://github.com/kazuitox/aidp-adb-apex-demo-skill.git
cd aidp-adb-apex-demo-skill
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
```

SQLcl は `sql` または `sqlcl` が PATH にあれば検出されます。別の場所にある場合は `SQLCL_BIN` に実行ファイルの絶対パスを設定します。

[Oracle の API 署名キー設定](https://docs.oracle.com/en-us/iaas/Content/Identity/access/to_get_the_config_file_snippet_for_an_API_signing_key.htm)に従い、`user`、`tenancy`、`fingerprint`、`key_file`、`region` を確認します。秘密鍵やパスワードをチャットやリポジトリに貼り付けないでください。

</details>

## OCI の IAM アカウントと権限

**推奨は、デモ専用コンパートメントに操作範囲を限定した IAM グループに所属するユーザーです。** API 署名キーを使用でき、環境の作成から削除までを担当できるようにします。テナンシ全体の管理者権限を利用者に付与する必要はありません。

### 利用者のグループに必要な操作

管理者に次の表を渡してください。権限名は現行処理をカバーする設定例です。`manage` は広い権限を含むため、共有環境では対象と許可操作をさらに絞ってください。

| 対象と Oracle 公式資料 | IAM の設定例 | 用途 |
| --- | --- | --- |
| [Resource Manager](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/resourcemanagerpolicyreference.htm) | `manage orm-stacks`、`manage orm-jobs` | スタックの作成・削除、Plan・Apply・Destroy の実行、構成・Plan・state の取得 |
| [AIDP](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/iam-policies-oracle-ai-data-platform.html) | `manage ai-data-platforms` | インスタンスの作成・参照・削除 |
| [ADB](https://docs.oracle.com/en-us/iaas/autonomous-database-serverless/doc/autonomous-database-iam-policies.html) | `manage autonomous-databases` | データベースの作成・接続情報の取得・削除 |
| [Object Storage](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/objectstoragepolicyreference.htm) | `manage buckets`、オブジェクトの `OBJECT_INSPECT`・`OBJECT_DELETE` | バケットの作成・削除、事前認証リクエストや未完了アップロードの確認、デモファイルの一覧・削除 |

**Terraform State には ADB の ADMIN パスワードが保存されます。** スタックとジョブの State 読取権限を構築担当者に限定してください。閲覧だけの参加者には、構築者の IAM 権限や秘密鍵を共有せず、APEX の閲覧用アカウントを使います。

### 管理者と確認すること

| 担当 | 準備するもの |
| --- | --- |
| OCI 管理者 | リージョン、コンパートメント OCID、Object Storage の namespace、サービス上限。[AIDP サービス用ポリシー](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/iam-policies-oracle-ai-data-platform.html)を利用者の権限とは別に設定 |
| AIDP 管理者 | 実行者に Workbench のワークスペース、計算環境、Notebook、ジョブの操作を許可。AIDP の実行主体に専用バケットの一覧・読書き・必要な削除を許可 |
| OCI 管理者 | 標準経路の実行者に専用バケットの参照、オブジェクト一覧・読取、PAR の作成・一覧・削除を許可。対象を限定し、PAR の利用可否を事前に確認 |
| ネットワーク管理者 | PC から OCI API・Workbench・APEX へ HTTPS、PC から ADB へ TLS、ADB から Object Storage へ HTTPS。練習時は AIDP から GitHub へ HTTPS。通常構成では PC の出口 CIDR を限定し、自動作成時の公開範囲と外部カタログ利用時の接続経路は別途確認 |

[管理者向けの事前準備と接続経路](docs/operations.md#作成前に揃えるもの)も確認してください。AI では作業要求・Audit の読取、SINGLE Wallet 生成権限、AIDP サービス主体の DB 連携権限も確認します。上記の IAM・ネットワーク設定は専用スタックの作成対象に含まれません。

## OCI に構築する

### 構築の流れ（外部カタログを選んだ AI Agent の例）

**Terraform が担当するのは、②の OCI 基盤の作成までです。** Codex は利用者の PC で `demo.py` を実行し、工程に応じて操作先を切り替えます。

| 工程 | Codex がどこに、何を依頼するか |
| --- | --- |
| ② OCI 基盤 | OCI の Terraform 実行サービス「Resource Manager」に構成ファイルを登録します。承認後、専用スタック1件で AIDP、既定 Workspace、Object Storage のバケットを作成します。AIDP が ALH を1台自動作成し、AI・業務データ・Gold・APEX で共用します。 |
| ③ Notebook とジョブ | Codex がデモ仕様から Notebook を生成し、AIDP の REST API を呼び出して Spark の計算環境を作成し、Notebook を登録します。続いてジョブを登録・起動すると、AIDP がデータを加工し、外部カタログで Gold を共用 ALH に追記し、停止確認後に DB で公開します。 |
| ④ AI Agent | Agent を採用した場合は、Codex が AIDP の REST API で専用の計算環境と Agent を作成します。処理フローの検証に成功すると、Agent を配備して呼び出し先 URL を取得します。 |
| ⑤ APEX 画面 | Codex が PC 上の Oracle のコマンドラインツール「SQLcl」でアプリを検証し、③で同じ ALH に準備した APEX ワークスペースに取り込みます。ブラウザーでログインして件数と明細を確認します。 |

![解約リスク分析の構築例。① 要件を確認し、② 専用スタックで AIDP とバケットを作成。AIDP が共用 ALH を1台自動作成。③④ Codex が AIDP の API で Notebook、ジョブ、Agent を構築し、⑤ SQLcl で APEX アプリを配備する。](docs/images/lifecycle.svg)

[図を大きく開く](docs/images/lifecycle.svg) · [構築の承認手順](#作成を承認する) · [中断時の再開方法](#中断したとき) · [削除の手順](#デモ終了後に環境を削除する)

②では**スタック作成と基盤構築を別々に承認**します。この図は外部カタログを選んだ新規 AI デモの構築例です。標準経路の③では、Spark の停止後に PC から短時間の PAR を発行し、ADB が Gold を取得します。外部カタログの接続権限と Agent の業務データ参照は対象環境で検証します。AI を使わない練習デモでは Terraform が通常の ADB を作成し、④を省き、⑤で ADB のデータを参照する画面を配備します。APEX から Agent を呼び出す機能とテスト質問による回答確認は、案件ごとに実装・検証します。

初回は OS の資格情報ストアと、利用する転送方式の権限・接続経路を確認します。

### 構築を依頼する

```text
$aidp-demo 契約更新リスク管理を OCI に構築したいです。
作成先と必要なリソース、スペック、課金範囲を先に見せてください。
```

**OCI パブリッククラウドでの一連の構築手順は実機検証が未完了です。** [検証記録](docs/verification.md)と[環境別の確認台帳](docs/compatibility.md)を確認してください。デモごとに固有の `demo_id`（英小文字で始まる英小文字・数字4〜12文字）を使います。

### 作成を承認する

**1デモにつき Resource Manager の専用スタックを1件**使います。環境を作るときは次の2段階で承認します。デモ終了後の削除には別途承認が必要です。

| 段階 | 利用者が確認すること | 承認後の処理 |
| --- | --- | --- |
| 1. スタック作成 | リージョン、コンパートメント、デモ名、State を取得できる人 | 専用スタックを作成し、Terraform Plan を取得 |
| 2. 基盤構築 | リソース名、最小構成の仕様、課金範囲、計算環境、APEX、パスワードの保存先 | 承認した計画で基盤を作成 |

> **承認前の確認**　OCI Vault は使用しません。新規 DB では Terraform がデモごとに ADB の ADMIN パスワードを生成し、Resource Manager の Terraform State に保存します。スタックや過去のジョブの State を取得できる人はパスワードを読み取れます。接続条件を満たせば DB 管理者として操作できます。両段階の「認証情報の注意」を確認し、State を共有しないでください。

新規 AI デモの外部カタログ経路では、基盤構築後に `catalog-setup` の差分と `run` の実行を別々に承認します。投入・参照・APEX 解析用の資格情報は専用ユーザー作成時に、閲覧者の資格情報は初回実行時に OS 資格情報ストアに保存します。

標準の PAR 経路では発行範囲と履歴への URL 残存リスクを確認してから実行します。初回の `run` で解析スキーマ `AIDP_DEMO` と APEX 閲覧者 `DEMO_VIEWER` のパスワードを別々に生成し、PC の OS 資格情報ストアに保存します。値はチャットや環境ファイルに記載しません。[資格情報の確認方法](docs/operations.md#資格情報の確認と再開)

原則として AIDP、ADB、非公開バケットを新規作成します。再実行時は同じデモ環境を使います。既存資産の利用を指定された場合は対象を確認します。CLI は既存スタックを自動で取り込みません。

<details>
<summary>環境設定と承認コマンドを確認する</summary>

`env/oci.json` を非公開の環境ファイルにコピーし、リージョン、コンパートメント OCID、namespace、許可 CIDR を記入します。リージョン変更時は両サービスの endpoint も合わせてください。既存の設定ファイルは上書きしないでください。

初回は次の各段階で結果を利用者に見せ、許可を得てから次のコマンドへ進みます。コードは直前の出力の「承認コード」に置き換えてください。Codex に依頼した場合、許可を受けた Codex がコードを入力します。

```sh
cp -n env/oci.json env/oci.local.json
```

設定を記入してから次を実行します。`doctor` は ADB・AIDP・バケットの一覧を読み取れるかを確認します。作成・削除や State 取得、Notebook 実行の権限は各工程で確認します。

```sh
python demo.py doctor --env env/oci.local.json
python demo.py plan --env env/oci.local.json
```

リージョン、コンパートメント、デモ名を確認し、専用スタックの作成を許可したら、次のコマンドで Terraform Plan を取得します。作成済みスタックの再計画は `plan` だけで実行できます。

```sh
python demo.py plan --env env/oci.local.json --approve STACK_CODE
```

デモを実現できる最小構成を選び、Plan に表示されたリソース名、CPU・メモリ・容量・台数・自動拡張、後続の Compute と APEX、課金範囲を確認します。構築の承認後に、その Plan を適用します。変更時は再計画して承認を得ます。

```sh
python demo.py apply --env env/oci.local.json --approve PLAN_CODE
```

</details>

### デモを実行する

初回、変化後、同じ入力の再実行の順で確認します。実行結果の「閲覧用資格情報」でサービス名を確認し、OS 資格情報ストアにある **DEMO_VIEWER** のパスワードでログインします。要確認件数と指標合計を見て、対象 ID を選び判定根拠を確認します。

<details>
<summary>実行コマンドと別の題材への切り替え</summary>

契約更新の例です。最後の2行では、判定条件を90日に変更して初回と比較します。保存先は未使用のファイル名を指定します。

```sh
python demo.py run --env env/oci.local.json --scenario baseline
python demo.py run --env env/oci.local.json --scenario updated
python demo.py run --env env/oci.local.json --scenario updated
python change_rule.py specs/renewal.json /tmp/renew90.json '120日を90日にして'
python demo.py run --env env/oci.local.json --scenario baseline --spec /tmp/renew90.json
```

設備保全では専用の別環境設定と固有の `demo_id` を用意し、各コマンドで `--spec specs/maintenance.json` を指定します。再開時は中断時と同じ仕様を使います。

</details>

### 中断したとき

ジョブ送信後は AIDP が ADB 公開まで実行します。端末を切断した場合は `resume` でジョブの結果確認と APEX 配備・検証を続けます。

`resume` は接続先と実リソースを再確認し、中断時の仕様・シナリオで続けます。`status` は保存状態を表示します。Gold の PAR が失効未確認の場合は同じ環境で `resume` を実行します。[取込結果が不明なときの対応](docs/gold-transfer.md#漏えいと障害への対応)も確認してください。

## デモの説明用 HTML スライド

### 質問から承認・保存までを練習する

「試作品の出荷条件を決めるデモを作りたい。入金日を変えて試算し、担当者が承認した提案だけを保存して、根拠を再表示したい」と伝えてください。以下は架空の案件で9手順を再生する例です。OCI の認証や実際の書き込みは不要です。

```sh
CASE=examples/rehearsal
python demo.py rehearse --spec "$CASE/plan.json" --mock "$CASE/mock.json" \
  --output ./rehearsal-preview --include guide business engineering report history
```

新規フォルダの `index.html` を開きます。再実行時は別の出力先を指定するか、`--output` を省きます。模擬承認の結果はその場で照合し、終了時に破棄します。[失敗例と検証範囲](docs/verification.md#実演の模擬試験)・[接続と回答の確認](docs/agent.md#実演時の経路と回答)

### 標準の4枚


APEX の画面検証が完了すると、次の4枚を画像付きの HTML ファイルにまとめます。

1. **デモシナリオ**で、誰が何を判断するかと今回の件数を紹介します。
2. **環境構成図**で、リージョン、計算環境、ストレージ、ADB、APEX と選択した投入経路を示します。
3. **データの流れ**で、合成データや公開 CSV を原本から Gold、ADB、画面まで追います。
4. **APEX の実画面**で、検証時のスクリーンショットと操作の順番を示します。

左右キーでページを送り、「印刷」で PDF に保存できます。環境の削除後も閲覧できます。共有前に業務要件、環境名、画像に写っている内容を確認してください。

<details>
<summary>スライドと検証結果の保存先</summary>

既定の保存先は `~/.local/state/aidp-demo/` です。

実機では `<環境>/<demo_id>/` に `slides-<実行ID>.html` と `result-*.json` が保存されます。JSON には画面 URL、ログイン名、期待値、実測値、根拠の件数、画面画像の場所、スライドの保存先（`slides`）が入ります。

</details>

## デモ終了後に環境を削除する

Codex に「`$aidp-demo` このデモの削除対象を見せてください」と依頼します。専用スタックと各 OCID、AIDP の実行履歴、バケットの件数、削除するデータと維持する資産を確認します。

**専用の ADB と AIDP に保存したデータも削除されます。** 共用 ALH では APEX・業務データ・AI 資産が一緒に失われる可能性があります。[保持方針](docs/lakehouse.md#復旧と削除)を先に確認してください。全削除を選んだ場合のみ環境 JSON に `"alh_retention": "delete"` を指定します。 対象一覧を確認し、明示的に削除を許可した場合に限り実行します。

<details>
<summary>削除対象の確認と承認コマンド</summary>

```sh
python demo.py destroy-plan --env env/oci.local.json
```

承認後、`DELETE_CODE` を直前の出力の削除用コードに置き換えます。

```sh
python demo.py destroy --env env/oci.local.json --approve DELETE_CODE
```

</details>

実行中のデモジョブ停止、登録済みの AIDP 資産とバケット内データの整理、Destroy、削除確認、スタック削除、デモ専用の OS 資格情報の削除までを順に実行します。中断時は `status` で工程を確認し、表示された `resume` コマンドで再開します。対象に差分があれば、改めて一覧を確認して承認します。[削除と再開の詳細](docs/operations.md#費用と片付け)

---

## 技術資料

[開発ガイド](AGENTS.md) · [OCI の運用手順](docs/operations.md) · [環境別の確認台帳](docs/compatibility.md) · [検証記録](docs/verification.md)

### APEX 画面を新規作成・変更する

画面を新しく作るときや既存画面を変更するときは、Oracle の APEX Skill を追加で使います。デモの相談や、同梱の練習用アプリをそのまま配備する場合は、APEX Skill の導入は不要です。

1. APEX Skill が未導入の場合は、Codex に「`$skill-installer` で https://github.com/oracle/skills/tree/main/apex の `apex` フォルダ一式を、この Codex 環境にインストールしてください」と依頼します。バージョン選択や検証・配備の手順も含まれるため、サブフォルダごと導入します。
2. Codex で `$apex` が利用できることを確認し、`$aidp-demo` に作りたい画面を伝えます。Codex が配備先の APEX バージョンを確認し、対応する APEXlang の手順を使います。配備先が未定なら、編集中のアプリの `.apex/apexlang.json` にある `mmdVersion` を開発時の基準にします。

同梱ソースは APEX 26.2 用が [app/](app/)、26.1 用が [app-26.1/](app-26.1/) です。導入した Skill の構成は Oracle の公開リポジトリで確認できます。[Oracle APEX Skill](https://github.com/oracle/skills/tree/main/apex)

### Oracle 公式サンプルを AIDP から直接取り込む

<details>
<summary>取得元・判定条件・各層の処理を見る</summary>

練習2題の `run` では AIDP Notebook のドライバーが [oracle-aidp-samples](https://github.com/oracle-samples/oracle-aidp-samples) から題材ごとに3つの CSV を HTTPS で取得します。[固定コミットと SHA-256](pipeline/sources.json) を検証し、失敗時は公開を停止します。PC での中継や手動アップロードはありません。

- [Weekly Business Review](https://github.com/oracle-samples/oracle-aidp-samples/tree/main/ai/agent-hub/agent-samples/weekly-business-review/sample_data) の契約更新、利用状況、サポート情報（各15行）を顧客と週で結合します。対象週に更新まで120日以内、利用増減率が負、未解決エスカレーション2件以上をすべて満たす顧客を抽出します。既存のリスク評価とは別の練習用判定です。2週分を毎回読み、指定週だけを公開します。欠落した顧客は改善と判定しません。
- [Utility Operator](https://github.com/oracle-samples/oracle-aidp-samples/tree/main/ai/agent-flows/visual-flow/utility-operator/data/Database_Tables) の設備25件、点検60件、作業指示40件を使います。最新点検に不具合があり、完了済みも含め作業指示が一度もない設備を供給先数順に示します。追加の指示は Silver でのみ生成します。供給先数の合計は延べ数です。

|処理|実行内容|
|---|---|
|取込・Bronze|専用バケットの `runs/<実行ID>/raw/` に CSV の原文を保存し、Bronze に文字列のまま Parquet で保存|
|Silver|重複行を除去し、型を統一して対象週または最新点検を照合|
|Gold|判定ルールで絞り、対象別の指標と根拠を Parquet で保存|
|ADB・APEX|ADB が短時間の PAR と DBMS_CLOUD.COPY_DATA で DEMO_STAGE に取り込み、失効確認と件数・指標の照合後に集計・根拠・受領記録を一括更新。APEX から実テーブルを参照|

練習用の標準経路では AIDP のドライバーから `raw.githubusercontent.com:443` への DNS・HTTPS、専用バケットの読書き、ADB から Object Storage への HTTPS が必要です。ADB への恒常的なバケット読取権限は不要です。

</details>
