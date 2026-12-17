# AIDP・ADB・APEX デモ構築

このキットは、AIDP でデータを加工し、ADB に結果を保存して、APEX の画面で見せるデモを作るためのものです。

## デモの相談を始める

Codex でこのフォルダを開き、`$aidp-demo` に続けて、どんなデモを作りたいかを伝えてください。**誰が、何を見て、何を判断するか**が分かると、必要なデータや画面を一緒に決められます。分かっていることをチャットに書くか、ヒアリングメモを添付してください。OCI の作成先が未定でも、相談とローカル検証を進められます。

> `$aidp-demo` 在庫補充のデモを作りたいです。店長が APEX の画面で欠品しそうな商品を確認し、今日どの商品を補充するか決められるようにしたいです。

練習には、実装済みのカード決済デモを使えます。[カード決済の要件例](examples/customer-memo.md) · [ヒアリングの進め方](START.md)

## APEX 画面を新規作成・変更する

画面を新しく作るときや既存画面を変更するときは、Oracle の APEX Skill を追加で使います。デモの相談や、同梱のカード決済アプリをそのまま配備する場合は、APEX Skill の導入は不要です。

1. APEX Skill が未導入の場合は、Codex に「`$skill-installer` で https://github.com/oracle/skills/tree/main/apex の `apex` フォルダ一式を、この Codex 環境にインストールしてください」と依頼します。バージョン選択や検証・配備の手順も含まれるため、サブフォルダごと導入します。
2. Codex で `$apex` が利用できることを確認し、`$aidp-demo` に作りたい画面を伝えます。Codex が配備先の APEX バージョンを確認し、対応する APEXlang の手順を使います。配備先が未定なら、編集中のアプリの `.apex/apexlang.json` にある `mmdVersion` を開発時の基準にします。

同梱ソースは APEX 26.2 用が [app/](app/)、26.1 用が [app-26.1/](app-26.1/) です。導入した Skill の構成は Oracle の公開リポジトリで確認できます。[Oracle APEX Skill](https://github.com/oracle/skills/tree/main/apex)

## カード決済デモの処理の流れ

**AIDP でテストデータを生成し、Gold を Spark JDBC で ADB に直接書き込みます。** クラウド実行では PC に原本や Gold を中継しません。PC は構築、ジョブの開始・監視、APEX の配備と画面確認を担当します。

```text
AIDP Notebook   合成データ生成 → Bronze → Silver → Gold
                    └── 原本と各層を Object Storage に保存
                                                  ↓ Spark JDBC
ADB             DEMO_STAGE → DEMO_PUBLISH → 集計・明細テーブル → APEX
```


|段階|処理と保存先|確認できるもの|
|---|---|---|
|原本|AIDP 内で仕様から JSON Lines を再生成し、専用バケットの runs/実行ID/raw/ に保存|架空の取引 ID、カード ID、UTC 時刻、円建て金額|
|Bronze → Silver|AIDP Spark が原文・出所を保存し、日時とカード ID を正規化。完全重複は除去、矛盾した同一 ID はエラー|カード別件数、入力ファイル|
|Gold|同じカードの時間窓を走査し、根拠が重なる窓を統合。集計と明細を Parquet に保存|アラート、件数、合計金額、構成取引|
|ADB → APEX|Gold と確認用1行を JDBC で DEMO_STAGE に追加。ADB が件数・金額を確認し、集計・明細・受領記録を1トランザクションで入替|APEX の件数、調査候補と根拠。ログイン後の表示と ADB を照合|

ADB 用のバケット読取ポリシーや動的グループは不要です。AIDP には専用バケットの読書きと、ドライバー・ワーカーから ADB への TLS 接続が必要です。0件のときも確認用の行で接続と書き込みを検証します。失敗時に PC 経由の転送に切り替える処理はありません。

## ローカルで検知条件を確かめる

Python 3.9～3.11、Spark 3.5 用 JDK 17 を用意し、リポジトリのルートで実行します。検証時は Python 3.9.6、Spark 3.5.8、JDK 21 を使用しました。ローカルでは Spark と Parquet は実処理、公開先は SQLite です。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py notebook --scenario burst
python demo.py local --scenario normal
python demo.py local --scenario burst
python demo.py local --scenario burst
python change_rule.py specs/card.json /tmp/card-four-min.json '5分を4分にして'
python demo.py local --scenario burst --spec /tmp/card-four-min.json
python -m unittest discover -s tests -v
```

固定仕様では通常の16取引で0件、5分ちょうどにまたがる6取引の追加で1件・6明細、再実行でも1件・6明細です。入力を固定した4分ルールでは0件です。各回の JSON に期待値と突き合わせる取引 ID が出ます。受入用の変更後仕様は新しいパスに保存してください。

## OCI に構築する

1. [運用手順](docs/operations.md) の権限と経路を確認します。`env/oci.json` を非公開の環境ファイルにコピーし、利用者と確認したリージョン・コンパートメントの OCID、namespace、許可 CIDR、Vault secret の OCID を記入します。リージョンを変えたら両サービスの endpoint も合わせます。
2. **1デモにつき Resource Manager の専用スタックを1件**作ります。新規デモは固有の `demo_id`（小文字英字で始まる英小文字・数字4〜12文字）を使います。AIDP、ADB、非公開バケットを新規作成し、同じデモの再実行時には同じ環境を使います。既存資産の利用を指定された場合は先に対象を確認します。CLI は既存スタックを自動で取り込みません。
3. PC に OCI API キーのプロファイル、Python 環境、SQLcl、Chromium を準備します。`SQLCL_BIN` で SQLcl の場所を指定できます。`python -m playwright install chromium` でブラウザーを準備します。Terraform の実行と state の管理は Resource Manager、AIDP と APEX の設定は PC の Python と SQLcl が担当します。

### 作成を承認する

初回は次の各段階で結果を利用者に見せ、許可を得てから次のコマンドへ進みます。コードは直前の出力の「承認コード」に置き換えてください。Codex に依頼した場合、許可を受けた Codex がコードを入力します。

```sh
cp env/oci.json env/oci.local.json
# 対象値を記入後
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

### デモを実行する

```sh
python demo.py run --env env/oci.local.json --scenario normal
python demo.py run --env env/oci.local.json --scenario burst
python demo.py run --env env/oci.local.json --scenario burst
python demo.py run --env env/oci.local.json --scenario burst --spec /tmp/card-four-min.json
```

ジョブ送信後は AIDP が ADB 公開まで実行します。端末を切断した場合は `resume` でジョブの結果確認と APEX 配備・検証を続けます。

初回は AIDP の専用インスタンス・既定ワークスペースの作成後に Credential Store を確認します。登録が必要な場合は CLI が対象名と再開方法を表示します。`resume` は接続先と実リソースを再確認し、中断時の仕様・シナリオで続けます。`status` は保存状態を表示します。

実行結果は既定で `~/.local/state/aidp-demo/<環境>/<demo_id>/` に保存します。各回の `result-*.json` に画面 URL、ログイン名、期待値、実測値、根拠の件数、画面画像の場所が入ります。画面では DEMO_VIEWER でログインし、「アラート件数」「調査候補」「根拠となる取引」を順に見せます。調査候補のアラート ID をクリックすると、そのアラートの根拠取引に絞り込めます。

## デモの説明用 HTML スライド

`run` は APEX の画面検証に成功すると、実行結果と同じフォルダに `slides-<実行ID>.html` を出力します。結果 JSON の `slides` に保存先が入ります。画像を埋め込んだ単一ファイルなので、デモ環境を削除した後もブラウザーで開けます。共有前に業務要件、環境名、画面に写っている内容を確認してください。

1. **デモシナリオ**で、誰が何を判断するかと今回の件数を紹介します。
2. **環境構成図**で、リージョン、計算環境、ストレージ、ADB、APEX と JDBC の接続経路を示します。
3. **データの流れ**で、合成した取引を原本から Gold、ADB、画面まで追います。
4. **APEX の実画面**で、検証時のスクリーンショットと操作の順番を示します。

左右キーまたは画面下のメニューでページを移動できます。「印刷」で全ページを PDF に保存できます。`python demo.py local --scenario burst` はローカル検証の結果から `local/<snapshot>/slides.html` を作成し、最後のページには画面例を表示します。

## デモ終了後に環境を削除する

Codex に「`$aidp-demo` このデモの削除対象を見せてください」と依頼します。CLI では次のコマンドで、専用スタックと各 OCID、AIDP の実行履歴、バケットの件数、削除するデータと維持する資産を確認します。

```sh
python demo.py destroy-plan --env env/oci.local.json
```

**専用の ADB と AIDP に保存したデータも削除されます。** 一覧を確認し、利用者が明示的に削除を許可したら、提示された削除用コードを指定します。

```sh
python demo.py destroy --env env/oci.local.json --approve DELETE_CODE
```

実行中のデモジョブ停止、登録済みの AIDP 資産とバケット内データの整理、Destroy、削除確認、スタック削除までを順に実行します。中断時は `status` で工程を確認し、表示された `resume` コマンドで再開します。対象に差分があれば、改めて一覧を確認して承認します。[削除と再開の詳細](docs/operations.md#費用と片付け)

## OCI Alloy と検証状況

顧客の仕様は `specs/`、環境値は `env/`、環境別の実行可否と代替手順は [互換性台帳](docs/compatibility.md) で管理します。Alloy 側の設定は空のテンプレートから開始します。ローカル検証の実測値と実環境で残っている受入項目は [検証記録](docs/verification.md) に記載しています。
