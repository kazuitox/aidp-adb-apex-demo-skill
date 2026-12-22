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
