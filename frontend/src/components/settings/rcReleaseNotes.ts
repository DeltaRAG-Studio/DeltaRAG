const release = { version: "v0.3.3", date: "2026-12-12", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "企业工作区单点登录（SSO）预览版支持客户自管的 OIDC 提供方，管理员可配置并邀请成员，企业会话限定在本工作区。",
      "可选的正式知识库要求文档先发布，并在每次写入和修订时记录带时区的生效时间；Studio 在建库、上传和保存时提供发布控件。",
      "Exp 10 检索升级：引用保留原始来源版本，支持精确标识符排序、结构召回恢复、自适应重排与大纲权重，单结果查询可绕过向量检索。",
      "开放注册默认关闭；归档权限与永久删除分离；消息渠道凭据加密存储；公开健康检查不再探测外部服务。",
    ],
  },
  en: {
    ...release,
    items: [
      "Enterprise workspace SSO preview supports customer-managed OIDC providers. Administrators configure the provider and invite members, and enterprise sessions stay scoped to their workspace.",
      "Opt-in formal knowledge bases require published documents and an explicit, timezone-aware effective date on every write and revision. Studio exposes the publication controls when creating a knowledge base, uploading, or saving an edit.",
      "Exp 10 retrieval: citations keep the original source version, with exact identifier ranking, structural recall recovery, adaptive reranking and outline weighting, and an embedding bypass for unique single-result queries.",
      "Open signup now defaults to closed, archive access is separate from permanent deletion, messaging channel credentials are encrypted at rest, and public health checks no longer probe live providers.",
    ],
  },
  ja: {
    ...release,
    items: [
      "エンタープライズワークスペースのシングルサインオン（SSO）プレビューが顧客管理型の OIDC プロバイダーに対応しました。管理者がプロバイダーを設定してメンバーを招待でき、エンタープライズセッションは該当ワークスペースに限定されます。",
      "オプションの正式ナレッジベースでは、文書の公開と、書き込み・改訂ごとのタイムゾーン付き発効日時の記録が必須になります。Studio はナレッジベース作成、アップロード、保存時に公開コントロールを表示します。",
      "Exp 10 の検索改善：引用に元のソース版を保持し、識別子の厳密ランキング、構造リコール回復、適応型リランキングとアウトライン重み付け、単一結果クエリの埋め込みバイパスを追加しました。",
      "オープン登録は既定で無効になり、アーカイブ権限と完全削除は分離され、メッセージチャネルの認証情報は暗号化保存され、公開ヘルスチェックは外部プロバイダーを確認しません。",
    ],
  },
};
