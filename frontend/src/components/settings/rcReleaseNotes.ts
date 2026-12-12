const release = { version: "v0.3.2", date: "2026-12-12", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "MCP 与 REST 支持列出可访问的知识库和文档。限定单篇文档的自动文本检索可选择启用按查询意图分路。",
      "文档时空视图扩大画布，支持旋转、平移与触控板捏合缩放。基准页优先展示研究证据，内置样例标为冒烟测试。",
      "平台自定义 OAuth 需在升级后重新审核并保存配置。用户应通过密码或通行密钥登录后重新关联。",
    ],
  },
  en: {
    ...release,
    items: [
      "MCP and REST can list readable knowledge bases and documents. Intent routing is available as an opt-in for automatic single-document text search.",
      "The document atlas uses a larger canvas and supports orbit, pan, and trackpad pinch. Benchmarks open on research evidence and label the built-in smoke test.",
      "Review and re-save platform custom OAuth providers after upgrading. Users can sign in with a password or passkey and re-link their accounts.",
    ],
  },
  ja: {
    ...release,
    items: [
      "MCP と REST でアクセス可能なナレッジベースと文書を一覧できます。単一文書の自動テキスト検索では、クエリの意図に応じたルーティングを有効にできます。",
      "文書の時空間アトラスは描画領域が広がり、回転、移動、トラックパッドのピンチに対応しました。ベンチマークは研究結果を最初に表示し、内蔵サンプルはスモークテストと表示します。",
      "更新後はプラットフォームのカスタム OAuth 設定を確認して保存し直してください。利用者はパスワードかパスキーでログインし、アカウントを再連携できます。",
    ],
  },
};
