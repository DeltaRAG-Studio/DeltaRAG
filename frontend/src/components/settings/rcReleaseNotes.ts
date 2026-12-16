const release = { version: "v0.3.7", date: "2026-12-16", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "`deltarag` 命令与服务使用同一版本，覆盖本地和远程库、浏览器 OAuth 登录、同步和评测。不带 `--host` 时登录官方云。",
      "解析设置可以保存官方 MinerU 云的 API Key。直连容器时不需要填写。已连接的 MinerU 和演示模式会出现在基础设施列表里。",
      "工作区 SSO 增加了管理员可填的选项，所有者仍可用密码登录。",
      "快照检索可以按文档元数据过滤。",
    ],
  },
  en: {
    ...release,
    items: [
      "The deltarag command uses the service version and covers local and remote libraries, browser OAuth login, sync, and eval. Login without --host uses the official cloud.",
      "Parser settings can store an API key for the official MinerU cloud. A container address does not ask for one. Connected MinerU and demo mode appear in the infrastructure list.",
      "Workspace SSO has the extra admin options, and the owner can still sign in with a password.",
      "Snapshot search can filter on document metadata.",
    ],
  },
  ja: {
    ...release,
    items: [
      "deltarag コマンドはサービスと同じバージョンを使い、ローカルとリモートのライブラリ、ブラウザ OAuth ログイン、同期、評価を扱います。--host を省略すると公式クラウドにログインします。",
      "解析設定では公式 MinerU クラウドの API キーを保存できます。コンテナ直結では不要です。接続中の MinerU とデモモードはインフラ一覧に出ます。",
      "ワークスペース SSO に管理者向けの追加項目があり、所有者はパスワードでもログインできます。",
      "スナップショット検索は文書メタデータで絞り込めます。",
    ],
  },
};
