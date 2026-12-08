const release = { version: "v0.3.0", date: "2026-12-09", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "长文档对齐不再为万级切片分配巨大的临时矩阵。历史目录加权、视觉名额保底和目录差分路由默认开启；同步上传仍返回 200。",
      "从 v0.2.9 原地升级会保留文档、历史、向量和对话，并为既有账号补建个人工作区。未绑定工作区的旧 IM 渠道会提示重新保存。",
      "GitHub 连接器为正式可用。其余连接器为 Beta，微信 iLink 为 Preview。PostgreSQL 部署请使用单个 API 副本。",
    ],
  },
  en: {
    ...release,
    items: [
      "Large-document alignment no longer allocates a huge temporary matrix. Historical tree boost, visual reservation, and tree-diff routing are on by default. Synchronous upload still returns 200.",
      "An in-place upgrade from v0.2.9 keeps documents, history, vectors, and chats, and gives existing accounts a personal workspace. An old IM channel without a workspace asks you to save it again.",
      "GitHub import is generally available. The other connectors are Beta, and WeChat iLink is Preview. Run PostgreSQL with one API replica.",
    ],
  },
  ja: {
    ...release,
    items: [
      "長い文書の照合は、巨大な一時行列を作らなくなりました。履歴ツリー加重、視覚予約、tree-diff ルーティングは既定でオンです。同期アップロードは 200 のままです。",
      "v0.2.9 からのその場アップグレードは文書、履歴、ベクトル、会話を残し、既存アカウントに個人ワークスペースを作ります。",
      "GitHub 取り込みは一般提供です。他のコネクタは Beta、WeChat iLink は Preview です。PostgreSQL は API レプリカ 1 つで運用してください。",
    ],
  },
};
