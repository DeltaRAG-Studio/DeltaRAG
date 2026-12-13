const release = { version: "v0.3.4", date: "2026-12-13", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "Full 部署可通过 --demo-full 开放演示入口。演示沙箱使用独立的数据库、模型和密钥。",
      "按快照绑定引用现支持多文档搜索和历史目录浏览。即使新版复用全部片段，也能在核验后引用对应版次并保留来源版本。",
      "实验室新增跨条款证据补全和历史检索证据提示，默认关闭。跨条款补全可能产生额外的向量编码费用。",
      "MCP 工具返回可识别的错误码和处理建议。修复了从 Lite 迁移至 PostgreSQL 时任务表和迁移记录导致的失败。",
    ],
  },
  en: {
    ...release,
    items: [
      "Full deployments can enable an isolated demo sandbox with --demo-full.",
      "Snapshot citations now cover multi-document search and historical tree browsing, including revisions that reuse every chunk. Verified citations preserve the source version.",
      "Lab adds optional cross-clause evidence selection and historical evidence warnings. Both default to off. Clause selection may incur extra embedding charges.",
      "MCP tools return coded errors with recovery guidance. Lite-to-PostgreSQL migration now handles ingestion jobs and the migration ledger.",
    ],
  },
  ja: {
    ...release,
    items: [
      "Full 構成でも --demo-full で独立したデモ環境を有効にできます。",
      "スナップショット引用が複数文書の検索と過去の目次の閲覧に対応しました。すべての断片を再利用した改訂でも、検証後に該当する版を引用し、元の版を保持します。",
      "実験室に条項間の根拠補完と履歴検索の根拠に関する注意を追加しました。どちらも既定では無効です。条項間の補完には追加の埋め込み料金が発生する場合があります。",
      "MCP ツールがエラーコードと対処方法を返すようになりました。Lite から PostgreSQL への移行時に取り込みジョブと移行履歴が原因で発生するエラーを修正しました。",
    ],
  },
};
