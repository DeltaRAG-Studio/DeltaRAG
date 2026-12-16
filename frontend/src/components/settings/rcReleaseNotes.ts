const release = { version: "v0.3.6", date: "2026-12-16", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "`pip install deltarag` 同时安装服务和 `deltarag` 命令，版本与服务相同。不带参数仍在本机打开 Studio。",
      "命令行可以管理本地或远程知识库：`kb`、`doc`、`search`、`sync`、`context`、`login`、`mcp` 和 `eval`。不带 `--host` 的登录打开官方云。自建地址用 `--host`。",
      "`sync` 把相对路径当作文档编号。文件字节与已保存的源摘要一致时不会产生新版本。两边都改过的文件退出冲突，并且不会上传。",
      "远程写入要求主版本和次版本与本包一致。密钥放在系统钥匙串，没有钥匙串时写入权限为 0600 的本地文件，不会写进 context 文件。",
      "解析设置可以连接官方 MinerU 云或 MinerU 容器。只有云服务需要 API Key，并且加密保存。已连接的 MinerU 和演示模式会出现在基础设施列表里。",
      "工作区 SSO 增加了显示名、作用域、认证方式、声明、邮箱域和强制 SSO。所有者仍可保留密码登录。快照检索可以按该版本上的文档元数据过滤。",
    ],
  },
  en: {
    ...release,
    items: [
      "pip install deltarag installs the service and the deltarag command at the same version. With no arguments it still opens local Studio.",
      "The command manages a local or remote library: kb, doc, search, sync, context, login, mcp, and eval. Login without --host uses the official cloud. --host is the self-hosted address.",
      "sync uses the relative path as the document id. Matching source bytes do not create a new version. A file changed on both sides exits as a conflict and is not uploaded.",
      "Remote writes require the same major.minor. Keys go to the system keychain, or to a mode 0600 file when the keychain is unavailable. They are not written into the context file.",
      "Parser settings can use the official MinerU cloud or a MinerU container. Only the cloud asks for an API key, and that key is stored encrypted. Connected MinerU and demo mode appear in the infrastructure list.",
      "Workspace SSO adds display name, scopes, authentication method, claims, email domains, and force SSO. The owner can still keep password sign-in. Snapshot search can filter metadata stored on that version.",
    ],
  },
  ja: {
    ...release,
    items: [
      "pip install deltarag はサービスと deltarag コマンドを同じバージョンで入れます。引数なしでは引き続きローカルの Studio を開きます。",
      "コマンドはローカルまたはリモートのライブラリを扱います。kb、doc、search、sync、context、login、mcp、eval です。--host を省略すると公式クラウドにログインし、--host は自前のアドレスです。",
      "sync は相対パスを文書 ID にします。バイト列が保存済みのソースダイジェストと一致すれば新しい版は作りません。双方が変更したファイルは競合で終了し、アップロードしません。",
      "リモートへの書き込みはメジャーとマイナーが一致している必要があります。鍵はシステムキーチェーンへ、使えないときは権限 0600 のファイルへ保存し、context ファイルには書きません。",
      "解析設定は公式 MinerU クラウドまたは MinerU コンテナに接続できます。API キーが要るのはクラウドだけで、暗号化して保存します。接続中の MinerU とデモモードはインフラ一覧に出ます。",
      "ワークスペース SSO に表示名、スコープ、認証方式、クレーム、メールドメイン、強制 SSO を追加しました。所有者はパスワードログインを残せます。スナップショット検索はその版のメタデータで絞り込めます。",
    ],
  },
};
