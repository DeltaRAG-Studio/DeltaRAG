const release = { version: "v0.3.8", date: "2026-12-17", tag: "Current" };

export const rcReleaseNotes = {
  zh: {
    ...release,
    items: [
      "相同的 Markdown，包括只改行尾，保持当前文档版本。标题、格式、元数据、有效期或嵌入模型变了仍会升版。",
      "Git 推送会导入全部受支持文件。超过 5000 个受支持文件时整库拒绝，不导入也不删除。入库失败时推送返回 HTTP 500。",
      "目录同步在版本没有确认时以退出码 7 结束，该文件的清单不前进。指向目录外的符号链接会在上传前停下。",
      "`deltarag doctor` 报告配置文件、SQLite 备份提示，以及凭据文件是否只限所有者读取。钥匙串写入失败时，密钥落到权限 0600 的本地文件。",
      "`deltarag eval` 拒绝把 DeltaRAG 主目录当作评估目录。发布说明会写上 wheel 和源码包的字节数。",
    ],
  },
  en: {
    ...release,
    items: [
      "Repeating the same Markdown, including a line-ending-only change, keeps the current document version. A title, format, metadata, validity, or embedding-model change still creates a version.",
      "A Git push imports every supported file. A repository with more than 5000 supported files is refused as a whole. A push whose ingest fails returns HTTP 500.",
      "A directory sync exits 7 when a bound file was written but its version was not confirmed. A symlink that points outside the directory stops the sync before any upload.",
      "deltarag doctor reports the config file, a SQLite backup hint, and whether the credential file is owner-only. A keychain write failure stores the key in a mode 0600 file.",
      "deltarag eval refuses the DeltaRAG home. Release notes record the byte size of the wheel and the source archive.",
    ],
  },
  ja: {
    ...release,
    items: [
      "同じ Markdown は、改行だけの変更を含めて、現在の文書バージョンを保ちます。タイトル、形式、メタデータ、有効期間、埋め込みモデルが変わったときは版が増えます。",
      "Git の push は対応ファイルをすべて取り込みます。対応ファイルが 5000 を超えるリポジトリは全体を拒否します。取り込みに失敗した push は HTTP 500 を返します。",
      "バインドしたファイルは書けても版が確定しないとき、ディレクトリ同期は終了コード 7 で終わり、そのファイルのマニフェストは進みません。ディレクトリの外を指すシンボリックリンクはアップロード前に拒否します。",
      "deltarag doctor は設定ファイル、SQLite のバックアップ、資格情報ファイルが所有者だけ読めるかを報告します。キーチェーンへの書き込みに失敗すると、権限 0600 のファイルに保存します。",
      "deltarag eval は DeltaRAG のホームを評価ディレクトリに使えません。リリースノートには wheel とソースアーカイブのバイト数を記録します。",
    ],
  },
};
