const release = { version: "v0.3.1", date: "2026-12-09", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "新增 deltarag 命令：pip 安装后直接启动本地栈，Studio 随包发布，SQLite 与附件落在 ~/.deltarag；有 deltarag.yaml 或 DELTARAG_* 变量时沿用原配置。",
      "每个知识库新增 Git 远端：clone、pull、push 即可入库，同一路径的后续提交自动成为新版本，从 main 消失的路径归档并保留历史；演示模式关闭该端点。",
      "文档页的数据库可视化改为三维时空图谱弹窗，基准页的检索流水线与研究回放改为大尺寸弹窗；连接器编辑器补上官方图标与申请凭证入口。",
    ],
  },
  en: {
    ...release,
    items: [
      "New `deltarag` command: install from PyPI and start a local stack without a checkout. Studio ships inside the package, SQLite and attachments live in ~/.deltarag, and an existing deltarag.yaml or DELTARAG_* variable keeps its own settings.",
      "Every knowledge base now has a Git remote: clone, pull, and push to ingest. A later commit to the same path becomes a new version, and a path removed from main is archived with its history. Demo mode closes the endpoint.",
      "Database visualization opens as a 3D space-time atlas dialog, the benchmark pipeline and research replay open in larger dialogs, and the connector editor shows each provider's icon and credential page.",
    ],
  },
  ja: {
    ...release,
    items: [
      "新しい deltarag コマンドを追加しました。pip でインストールしてそのままローカル構成を起動でき、Studio はパッケージに同梱、SQLite と添付は ~/.deltarag に置かれます。deltarag.yaml や DELTARAG_* 変数がある場合はその設定を使います。",
      "各ナレッジベースに Git リモートを追加しました。clone、pull、push で取り込め、同じパスの次のコミットは新しい版になります。main から消えたパスは履歴を残してアーカイブされます。デモモードではこのエンドポイントを閉じます。",
      "文書ページのデータベース可視化は 3D 時空間アトラスのダイアログに、ベンチマークのパイプラインと研究リプレイは大きなダイアログになりました。コネクタ編集画面には各プロバイダーの公式アイコンと認証情報の取得先を表示します。",
    ],
  },
};
