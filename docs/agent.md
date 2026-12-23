# AIDP AI Agent の構築と削除

[共用 ALH](lakehouse.md) の AI 管理領域と業務スキーマを分けます。SQL Tool には確認した公開表・ビューの読取だけを許可します。[外部カタログ投入](catalog-loading.md)では Reader の接続を使い、LOAD のカタログ・資格情報は使いません。`inspect-catalog` で同期と権限を照合し、Spark の読取・書込と SQL Tool の回答を独立して検証します。権限不足なら同じ DB の専用カタログを提案します。

[選定表](../.agents/skills/aidp-demo/references/ai-selection.md)で AIDP Agent Flows を選んだ案件向けです。Codex が CANVAS の処理図を設計し、利用者と質問、根拠、回答例、送信先を確認します。例として「契約更新の優先順位を教えて」に対し、対象企業の利用率と未解決件数を読み、根拠付きで回答する流れを考えます。前週比較には前週のデータも必要です。

## 作成前の確認

- [Lakehouse の方式と監視](lakehouse.md)を確認します。既定の `aidp_new` は Terraform で vector_db_id を省略し、AIDP に DB を作成させます。指定済み DB の関連付けは `existing`、事前作成 DW 1 TB は `terraform_dw` として明示的に選びます。新規 DB の ADMIN は State に残ります。BYOL、公開範囲、mTLS、自動拡張、追加費用と削除範囲を確認します。
- 実行者には専用 Workspace で AI Compute、Agent、Deployment の一覧・取得・作成・削除、検証と配備、専用 Volume への書き込みが必要です。モデル利用、ツールが読む表の権限、推論先への通信も確認します。AI Compute は 1 OCPU・16 GB を候補とし、対応 Shape、レプリカ数と時間単価を対象環境で確認します。[AI Compute](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-compute.html)
- [SQL Tool](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/ai-agent-flows.html) には登録したカタログが必要です。Gold の Parquet パスだけでは参照できません。Volume、カタログ登録、モデル設定、APEX からの認証付き呼び出しは案件別の準備です。OCI Alloy では先に [agent 工程](compatibility.md)の根拠と確認日を記録します。

## Codex が用意する入力

案件の非公開仕様の `design.ai.canvas` に [CreateAgentDetails の diagram](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-agents-post.html) を入れます。対象版の定義に合わせて、開始、Agent、必要なツールの各ノードに設定を与えます。既存の承認済み定義を参考にする場合は GET の `diagram` を読み、他環境の識別子や秘密値を持ち込まないでください。

`nodes` と `edges` は各要素の `key` をキーとするオブジェクトです。辺に `srcNodeId`、`srcNodeOutput`、`destNodeId`、`destNodeInput` を指定します。[テストの最小例](../tests/test_agent.py)は構造確認用で、実機ではモデル、プロンプト、ツール、端子名などを対象環境に合わせて設定します。

非公開環境 JSON に次の項目を追加します。値は対象環境で確認して置き換えます。`model` と `destination` は承認表示用です。実行に使うノード設定との一致を確認します。

```json
{
  "agent": {
    "pathInfo": "<専用 Volume 内の保存先>",
    "shape": "<AI Compute の Shape>",
    "model": "<モデル名>",
    "destination": "<モデル提供元と送信先リージョン>"
  }
}
```

## 実行・検証・削除

1. 新しい `demo_id` で `python demo.py plan --spec "$SPEC" --env "$ENV"` を実行します。以降も両引数を付け、[通常の承認手順](../README.md#作成を承認する)でスタック作成、基盤作成と初回実行の許可を順に得ます。承認後に定義を変更すると実行を止めます。
2. 6項目の監視と `verify-db` で端末接続を確認します。既存 DB はここで終了します。新規 AI は実機で Spark の経路を検証し、`run` の提示内容に許可を得て `run --approve RUN_CODE` に進みます。Notebook 成功後に [AI Compute](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-clusters-post.html) と CANVAS を作成し、[検証](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-agents-agentkey-actions-validate-post.html)に成功した場合だけ[配備](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-agents-agentkey-deployments-actions-deploy-post.html)します。中断時は `status` と `resume` を使います。記録済みのキーを再利用し、応答不明時は同一トークンで再送します。24時間経過後は自動再送を止めます。
3. 結果の `agent.endpointUrl` と ACTIVE を確認します。次に [署名付き呼び出し](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aidug/invoke-deployed-agent.html)で合意した質問を試し、回答と根拠を照合します。実行者にはエンドポイントの USE 権限が必要です。配備成功と回答品質は別々に記録します。
4. `destroy-plan` でキーと専用データの削除範囲を提示し、明示的な承認後に `destroy --approve DELETE_CODE` を実行します。[Deployment](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-agents-agentkey-deployments-agentdeploymentkey-delete.html)、[Agent](https://docs.oracle.com/en/cloud/paas/ai-data-platform/aiwap/op-aidataplatforms-aidataplatformid-workspaces-workspacekey-agents-agentkey-delete.html)、AI Compute の順に削除を確認してから基盤の整理に進みます。未登録の Agent や配備を検出したら停止します。

## 実演時の経路と回答

開発時の CLI・SQLcl、準備時の Spark、実演時のブラウザーとサーバー、保守時のジョブを分ける。顧客向けは PC 常駐処理なしを優先する。ブラウザー以外の PC ワーカーを停止し、事前投入だけなら Spark も STOPPED のまま既知行を質問するまで、設計と実測を区別する。

### 接続表

[仕様例](../examples/rehearsal/plan.json) の routes に接続ごとの論理名、呼出主体、宛先、メソッド、認証、必要操作、保管先の種類、確認点、必須性を定義する。同じ宛先でも主体や操作が違えば別行にする。構築者と実行者について本体、Workspace、Agent、Deployment の GET、チャット POST、Tool、APEX 経由を個別に調べる。模擬の http には整数ステータス、通信断は network、未確認は省略。判定結果には論理名と状態だけを残す。接続成功だけでは値・権限範囲を保証しない。

別環境では DB から生成 AI に Resource Principal で成功。CANVAS は同方式では未確認で、専用 OCI ユーザーの署名鍵と DBMS_CLOUD Credential で成功した。選択前にメール要件、対話ログインの要否、鍵登録・更新・失効と削除責任を決める。鍵や HTTP 本文、実ユーザー名を試験票に入れない。

本体200でも内部404、条件復元後に GET 失敗でも POST 成功の例がある。署名時刻・主体、リージョン、対象・経路、IAM 条件、Workspace 内ロール、反映待ちの順に同一要求で比較する。404 で不存在と断定せず、再作成、全域 USE の追加はしない。

### 担当と最終回答

|方式|選択と根拠|制御・費用上の注意|
|---|---|---|
|単一 AI と Tool|簡単な照会を1担当に集約|選択漏れと取得値を確認|
|統括 AI と担当 AI|複数分野を動的に選択|担当漏れ、反復回数、推論費を計測|
|プログラム|規則で必須経路を決定|再現性が必要な計算向け。変更時に再試験|
|併用|必須の計算は固定し解釈は AI|待ち時間と根拠の受渡しを検査|

CANVAS 優先。roles で目的、参照先、選択条件、必須性、依存先、権限、期限秒、失敗時の扱い、出力を宣言する。各質問で選ぶ担当は steps.roles に明示。同じ段は並行可能で、模擬試験では到着順の異なる結果を照合する。必須担当とその依存先の欠落、期限超過、矛盾は保留。任意の欠落も表示。実環境では要求と担当の組で重複を排除し、必要な結果が揃ってから回答を確定する。

配備、ACTIVE、HTTP、Tool 実行、取得値、最終回答、業務上の意味を別々に調べる。案件側で応答を [模擬例](../examples/rehearsal/mock.json) の attempts に正規化する。要求IDを対応付けられない証跡は使わない。各 output と trace の tool_name、status、value を確認し、SQL エラーは error に正規化する。複数の呼出しを混ぜない。読取専用で通信断・429・502〜504 のときだけ最大1回の再試行を評価する。保存や外部実行を自動再送しない。

RAG は権限・案件・公開世代・基準日で検索前に限定し、候補、再順位、回答の引用番号、該当原文を確認する。再順位付け不能時に検索順を許すなら fallback に理由と方法を残す。引用と原文の文字一致後も、金額の出典、見込みと合意、主語、否定、単位は人が照合する。検索用の公開と外部実行は保存とは別の承認・検証を要する。
