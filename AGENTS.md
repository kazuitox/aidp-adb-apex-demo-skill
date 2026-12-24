# Repository Guidelines

## デモ要件の確認

回答・進捗報告・レビューはすべて日本語で記述してください。AIDP・ADB・APEX で作りたいデモの要件をチャットや添付メモで受け取ったら、誰が何を見て何を判断するかを整理し、相談を始めます。業務上の仮定とその確認状況は仕様に残してください。詳しい手順は [START.md](START.md) を参照してください。サンプルは `examples/renewal.md`、標準仕様は `specs/renewal.json`、設備保全は `specs/maintenance.json` です。

## 実装と配置

`demo.py` が開発・構築の入口です。`pipeline/samples.py` はローカル Spark と AIDP に共通の業務処理です。業務別の入口は `scenarios/<template>.py` に置きます。ヒアリングでは題材を決め打ちせず、条件値は合意した顧客仕様から渡します。`infra/` に Terraform、`db/` に ADB の公開処理、`app/` と `app-26.1/` に APEX 26.2 と 26.1 のソースを置きます。画面を変えるときは両方の実テーブル参照を確認します。`env/` に顧客別ルールや秘密値を含めません。

## データの扱い

新規案件は[テストデータ設計](docs/test-data.md)に従い、利用者に方法と件数・期間の3案を提示します。合意後に AIDP 内で合成し、欠損・重複・参照整合性・期待値を検証します。練習2題では AIDP Notebook 内で Oracle GitHub から直接取得した CSV の SHA-256 を照合し。標準経路は[OS の資格情報ストアと PAR](docs/gold-transfer.md)です。公開サンプル・承認済み非機密合成データだけを対象とし、Gold 1個に ObjectRead を5分間発行します。成否にかかわらず即時失効を試み、確認後に公開します。URL・DB パスワードを Notebook や進捗に残しません。PC での生成や中継、ADB へのバケット読取権限の追加は行いません。ステージングと公開処理を分け、空の結果、再実行、障害時の前回結果の維持を確認してください。

## 開発と検証

[README.md](README.md) に従って Python 環境を準備し、`python -m unittest discover -s tests -v` を実行します。テストは `tests/test_*.py` に置きます。ルール変更時は同じ入力で正常、追加、再実行、条件変更の結果を比較します。APEX は対象版の SQLcl で `apex validate -input app` または `apex validate -input app-26.1` を実行してください。

Python は4スペース、モジュールと関数は snake_case を使います。Terraform は `terraform -chdir=infra fmt` で整形します。

## 変更の共有と実環境

コミットには変更対象と内容を書き、PR には目的と再現手順、確認した環境・結果を記載します。画面に変更があれば公開サンプルの画面画像を添えてください。

1デモ1スタックで管理します。リージョンとコンパートメントを確認し、新規の最小構成と課金範囲を提示します。スタック作成・基盤作成・削除はそれぞれ明示的な承認後に実行します。削除は [運用手順](docs/operations.md) に従い、専用リソースの削除確認後にスタックを削除します。両方の作成承認時に ADMIN パスワードが Terraform State に保存され、State 取得者が読めることを説明します。進捗と認証情報をリポジトリに保存しません。実機の検証結果は環境別に記録し、Alloy の根拠と代替手順は `docs/compatibility.md` を参照します。
