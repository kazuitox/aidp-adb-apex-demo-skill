# AIDP・ADB・APEX デモ構築

このキットは、AIDP でデータを加工し、ADB に結果を保存して、APEX の画面で見せるデモを作るためのものです。

## デモの相談を始める

Codex でこのフォルダを開き、`$aidp-demo` に続けて、どんなデモを作りたいかを伝えてください。**誰が、何を見て、何を判断するか**が分かると、必要なデータや画面を一緒に決められます。分かっていることをチャットに書くか、ヒアリングメモを添付してください。OCI の作成先が未定でも、相談とローカル検証を進められます。

> `$aidp-demo` 在庫補充のデモを作りたいです。店長が APEX の画面で欠品しそうな商品を確認し、今日どの商品を補充するか決められるようにしたいです。

練習には、実装済みのカード決済デモを使えます。[カード決済の要件例](examples/customer-memo.md) · [ヒアリングの進め方](START.md)

## カード決済デモの処理の流れ

|段階|処理と保存先|確認できるもの|
|---|---|---|
|原本|仕様から再生成する JSON Lines を専用の非公開バケットへ格納|架空の取引 ID、カード ID、UTC 時刻、円建て金額|
|Bronze → Silver|AIDP Spark が原文・出所を保存し、日時とカード ID を正規化。完全重複は除去、矛盾した同一 ID はエラー|カード別件数、入力ファイル|
|Gold|同じカードの時間窓を走査し、根拠が重なる窓を統合。集計と明細を Parquet に保存|アラート、件数、合計金額、構成取引|
|ADB → APEX|最終 Notebook が同一経路で一行の Parquet を試験転送。成功後に実データを staging へ COPY_DATA し、集計・明細・受領記録を1トランザクションで入替|APEX の件数、調査候補と根拠。ログイン後の表示と ADB を照合|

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

1. [運用手順](docs/operations.md) の権限と経路を確認します。`env/oci.json` を非公開の環境ファイルにコピーし、対象コンパートメント、namespace、許可 CIDR、Vault secret の OCID を記入します。リージョンを変えたら両サービスの endpoint も合わせます。
2. Terraform 1.6 以降（1.x）、OCI API キーのプロファイル、SQLcl、Chromium を準備します。`SQLCL_BIN` と `TERRAFORM_BIN` で CLI の場所を指定できます。Python の環境で `python -m playwright install chromium` を実行します。
3. 次の順で進めます。`plan` は対象・作成予定の3リソース・実行時の課金範囲を返します。利用者 がその内容を確認して作成を依頼した後に `apply` を使います。

```sh
cp env/oci.json env/oci.local.json
# 対象値を記入後
python demo.py doctor --env env/oci.local.json
python demo.py plan --env env/oci.local.json
python demo.py apply --env env/oci.local.json
python demo.py run --env env/oci.local.json --scenario normal
python demo.py run --env env/oci.local.json --scenario burst
python demo.py run --env env/oci.local.json --scenario burst
python demo.py run --env env/oci.local.json --scenario burst --spec /tmp/card-four-min.json
```

初回は AIDP の専用インスタンス・既定ワークスペースの作成後に Credential Store を確認します。登録が必要な場合は CLI が対象名と再開方法を表示します。`resume` は接続先と実リソースを再確認し、中断時の仕様・シナリオで続けます。`status` は保存状態を表示します。

実行結果は既定で `~/.local/state/aidp-demo/<環境>/<demo_id>/` に保存します。各回の `result-*.json` に画面 URL、ログイン名、期待値、実測値、確認した根拠 ID、画面画像の場所が入ります。画面では DEMO_VIEWER でログインし、「アラート件数」「調査候補」「根拠となる取引」を順に見せます。調査候補のアラート ID をクリックすると、そのアラートの根拠取引に絞り込めます。

## OCI Alloy と検証状況

顧客の仕様は `specs/`、環境値は `env/`、環境別の実行可否と代替手順は [互換性台帳](docs/compatibility.md) で管理します。Alloy 側の設定は空のテンプレートから開始します。ローカル検証の実測値と実環境で残っている受入項目は [検証記録](docs/verification.md) に記載しています。
