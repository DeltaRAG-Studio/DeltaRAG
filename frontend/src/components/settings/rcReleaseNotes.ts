const release = { version: "v0.3.5", date: "2026-12-15", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "PostgreSQL 部署可以运行多个 API 进程。同一文档的写入使用数据库租约。Lite 仍是单写入者，同一集合的 Git 推送仍由一个进程处理。",
      "设置页只显示当前用户可以访问的内容。演示访客可以保存自己的对话模型，并随沙箱一起重置。生产环境中的成员设置会保留在部署数据库里。",
      "具名章节按查询当时的目录解析，显式的条款重编号会在目标快照和相邻时态快照之间被跟上。",
      "深色模式下，打开的开关在悬停时保持强调色。Full 演示的自动升级会备份 PostgreSQL。可选的仓库同步会拉取并合并 origin/main。",
    ],
  },
  en: {
    ...release,
    items: [
      "A PostgreSQL deployment can run more than one API process. Same-document writes share a database lease. Lite stays one writer, and Git pushes for one collection stay on one process.",
      "Settings shows only the tabs the signed-in user can open. Demo visitors can save a personal chat model that resets with the sandbox. Members in a normal deployment keep theirs in the deployment database.",
      "Named section references resolve against the queried snapshot, and explicit clause renumbering is followed within that snapshot and across adjacent bitemporal snapshots.",
      "A checked switch keeps its accent color on hover in dark mode. Full demo auto-upgrade backs up PostgreSQL. Optional repository sync fetches and merges origin/main.",
    ],
  },
  ja: {
    ...release,
    items: [
      "PostgreSQL 構成では複数の API プロセスを実行できます。同一文書の書き込みはデータベースのリースを共有します。Lite は単一ライターのままで、一つのコレクションへの Git プッシュも一つのプロセスが扱います。",
      "設定画面には、サインイン中のユーザーが開ける項目だけを表示します。デモの訪問者は自分の対話モデルを保存でき、サンドボックスのリセットとともに消去されます。通常のデプロイではメンバーの設定がデータベースに残ります。",
      "名前付き節は照会時点のアウトラインに対して解決され、明示的な条項番号の振り直しは対象スナップショットと隣接する時点のスナップショットをまたいで追跡されます。",
      "ダークモードでオンのスイッチは、ホバー中もアクセント色のままです。Full デモの自動更新は PostgreSQL をバックアップします。任意のリポジトリ同期は origin/main を取得してマージします。",
    ],
  },
};
