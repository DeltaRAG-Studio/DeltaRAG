const release = { version: "v0.3.0-rc.1", date: "2026-12-08", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "新增平台、工作区和个人连接器，支持导入文档与目录、定期同步，并在上游拒绝访问时停止同步。",
      "每个新账号拥有个人工作区，API 密钥权限受账号和工作区规则约束。OAuth 新账号进入工作台后确认协议。",
      "HTTP MCP 和 Studio 对话支持通过图片与文档检索。微信支持扫码连接。",
      "Full 可选官方 Docling Serve，完成 PostgreSQL 与双时态 PDF 检索验收。",
    ],
  },
  en: {
    ...release,
    items: [
      "Import and sync external documents with platform, workspace, or personal connectors. Sync stops when upstream access is denied.",
      "New accounts own a personal workspace. Account and workspace permissions bound API keys. First-time OAuth users accept the terms in Studio.",
      "Search with images and documents over HTTP MCP and from Studio chat. Link WeChat by QR code.",
      "Full deployments can run the official Docling Serve image. PostgreSQL and bitemporal PDF retrieval passed RC validation.",
    ],
  },
  ja: {
    ...release,
    items: [
      "プラットフォーム、ワークスペース、個人用コネクターで外部文書を取り込み、同期できます。",
      "新規アカウントに個人用ワークスペースを作成します。OAuth の初回ログイン後に Studio で利用規約を確認できます。",
      "HTTP MCP と Studio チャットで画像や文書を使って検索できます。WeChat は QR コードで接続できます。",
      "Full 構成では公式の Docling Serve イメージを利用できます。",
    ],
  },
};
