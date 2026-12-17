const release = { version: "v0.3.7", date: "2026-12-17", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "可能出现 Markdown 的弹窗会渲染标题、列表、强调、链接和公式。普通句子仍按纯文本显示。",
      "`deltarag -v`、`-V` 和 `--version` 只打印客户端版本。`deltarag man` 和 `deltarag help 主题` 打印手册。命令发出的请求带上 `deltarag-cli` 用户代理。",
      "远程 `search` 返回索引新鲜度和降级原因，并接受 `--at-time` 与 `--as-known-at`。文档历史里的时钟用来查看过去的快照。",
      "`deltarag login --device` 在本机收不到浏览器回调时使用。终端显示短码，你在已登录的浏览器里确认。",
      "`sync --pull` 在服务保存了原始字节时写回原文件，包括二进制文件。之后的文本更新不再用旧文件覆盖。",
    ],
  },
  en: {
    ...release,
    items: [
      "Dialogs that can contain Markdown now render headings, lists, emphasis, links, and math. A plain sentence stays plain text.",
      "deltarag -v, -V, and --version print only the client version. deltarag man and deltarag help TOPIC print the manual. CLI requests send a deltarag-cli user agent.",
      "Remote search reports index freshness and degradations, and accepts --at-time and --as-known-at. Clocks from document history select a past snapshot.",
      "deltarag login --device is for a machine that cannot receive the browser callback. The terminal shows a short code, and you approve it in a browser where you are already signed in.",
      "sync --pull writes the original file back when the server stored those bytes, including binary files. A later text edit does not restore the old file.",
    ],
  },
  ja: {
    ...release,
    items: [
      "Markdown になり得るダイアログは、見出し、リスト、強調、リンク、数式を描画します。普通の文はそのまま表示します。",
      "deltarag -v、-V、--version はクライアントのバージョンだけを表示します。deltarag man と deltarag help トピック はマニュアルを表示します。CLI のリクエストは deltarag-cli の User-Agent を送ります。",
      "リモートの search は索引の新しさと劣化理由を返し、--at-time と --as-known-at を受け付けます。過去のスナップショットは文書履歴の時刻で選びます。",
      "deltarag login --device は、このマシンがブラウザのコールバックを受け取れないときに使います。端末に短いコードが出て、ログイン済みのブラウザで承認します。",
      "sync --pull は、サーバーが元のバイト列を保存しているとき、バイナリを含めてそのファイルを書き戻します。その後のテキスト更新は古いファイルで上書きしません。",
    ],
  },
};
