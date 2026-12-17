<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <strong>日本語</strong> ·
  <a href="README.fr.md">Français</a> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.es.md">Español</a>
</p>

<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>変化し続ける文書のための「保守優先」ナレッジエンジン</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="MCP 対応" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0" />
</p>

---

**DeltaRAG** は、改訂され続ける文書のための「保守優先」ナレッジエンジンです。一般的な検索スタックは、入庫時に生成モデルの予算を投じて知識が将来どう使われるかを先回りし、原本が改訂されるたびにまた支払います。DeltaRAG は入庫を決定的な処理に保ち、理解をクエリ時に先送りします。局所的な編集では影響を受けるページだけを再処理し、変更されていない本文のベクトルは再利用し、内容が移動した場合は引用アンカーだけを再構築します。

三つの事柄を意図的に分離しています。実際の改訂では、それらが食い違うからです。

- **内容の同一性**：その一節が何を述べているか。BLAKE3 の内容ハッシュにより、完全に同一の本文はバージョンをまたいでベクトルを再利用できます。
- **証拠の位置**：その一節がどこで引用されるか。2,551 ページの実改訂研究では、再利用した 7,019 チャンクのうち 6,769（96.44%）がページまたは節を移動しました。内容だけ再利用して引用を移さなければ、すべての参照が無言で無効になります。
- **有効時間**：その一節がいつ権威を持つか。二時間軸パーティションにより、廃止済みおよび未発効の本文は現在の回答から排除されます。

入庫に生成モデルは不要です。クエリ時のリランキングは任意で、外部モデルが MCP 経由で検索を駆動することもできます。ホスト型の埋め込み・リランキングサービスには料金がかかる場合があります。

**範囲。** これは研究プラットフォーム兼リファレンス実装であり、汎用のエンタープライズ製品ではありません。コーパスが継続的に改訂され、保守コストが支配的な場面——技術標準、法規、契約、工学仕様、財務開示——で最も力を発揮します。あらゆるベンチマークで勝つことは目指していません。ViDoRe TAT-DQA の全量分割では、ページ単位の単一ベクトル検索は Page Recall@4 78.3%、マルチベクトル MaxSim は 88.3% です。マルチホップ質問はグラフ事前計算より依然弱く、増分保守も常に安いわけではありません——レイアウトが大きく流動した 696 ページのマニュアルでは、全量再構築より 1.6 倍遅くなりました。これらの境界は測定され、隠さず報告されます。

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG カバー" width="680" />
</p>

## Studio の画面

公開サンプル文書を使った、英語・ライトテーマの画面です。

| 概要 | 履歴検索 |
| --- | --- |
| [![概要](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![履歴検索](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **目次のリング図** | **目次のツリーマップ** |
| [![目次のリング図](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![目次のツリーマップ](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **バージョン比較** | **ベンチマーク** |
| [![バージョン比較](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![ベンチマーク](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## DeltaRAG を選ぶ理由

| 比較項目 | 従来の静的 RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **インデックス時の LLM コスト** | 低 / なし | 非常に高い（更新ごとにエンティティ抽出） | **生成モデル不要** |
| **ドキュメントの差分更新** | 全量再分割・再埋め込み | グラフの部分/全体再構築 | **未変更ページのスキップとチャンク再利用** |
| **旧版・削除条項の誤召回** | 古いチャンクが混入しやすい | 孤立ノードが残留しやすい | **二時間軸による旧版の除外** |
| **図表・テーブル・PDF ページ** | OCR や VLM 要約による劣化 | テキスト主体 | **OCR 不要のビジュアル埋め込み**（`visual_region` + CAS） |
| **履歴監査・タイムトラベル** | 非対応 | 限定的 | **任意時点の再現（`at_time`）**と**バージョン間 Diff** |
| **マルチテナント権限管理** | 外部実装が必要 | 単一ワークスペース前提 | **ワークスペース隔離＋ワークスペース別 RBAC 権限** |

---

## アーキテクチャ

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / 画像"] --> Skip["Stage-0 ページスキップ\n& Docling / PyMuPDF 解析"]
  Skip --> Diff["厳密差分エンジン\nBLAKE3 + 知覚ハッシュ + アンカー整合"]
  Diff --> Hot["chunks_active\n(現行ホット表 · HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(予約発効 valid_from)"]
  Diff --> Cold["chunks_history\n(履歴コールド表 · 二時間軸監査)"]
  Diff --> CAS["コンテンツアドレス保存 CAS\n(ローカル / RustFS S3)"]

  Query["クエリ (テキスト + 画像 + 時間モード)"] --> Recall["マルチチャネル召回\nテキストベクトル · ビジュアル · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF 統合\n+ 目次ツリー加点 + リランク"]
  Fuse --> Studio["DeltaRAG Studio UI\nAI チャット · 検索検証 · 構造図 · Diff"]
  Fuse --> MCP["MCP Server (10 ツール)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## ベンチマーク結果

公開テストセットでの DeltaRAG の実測値です。スコアの右端の列のみリランクを使用しています。差分は同じクエリと候補集合で PoTAS のリランク有無を比較しています。信頼区間は対応のあるブートストラップで求め、ViDoRe は正解ページ単位で再抽出しています。 [ベンチマークレポート](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### 全件評価

| データセットと評価規模 | nDCG / Recall | BM25 | Dense | RRF | PoTAS | PoTAS（リランクあり） | nDCG の対応あり差分（95% CI、ポイント） |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 文書 / 300 クエリ | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 文書 / 323 クエリ | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 ページ / 1,663 クエリ (OCR なし) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### サブセットのアブレーション

| ベンチマーク | 評価条件 | 指標 | 実測値 |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | BM25 ハードネガティブ候補集合, 142 文書 / 30 クエリ, PoTAS + リランク | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | BM25 ハードネガティブ候補集合, 233 文書 / 30 クエリ, PoTAS + リランク | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 ページ / 50 クエリ, OCR なし, Fast、リランクなし | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 ページ / 50 クエリ, OCR なし, Visual Accurate + リランク | NDCG@5 / Recall@5 | 89.52% / 92.00% |

SciFact の論文要旨 40 本をまとめた Markdown 文書を人工的に改訂したところ、移動した 3 チャンクを含む 56/60 チャンク（93.33%）で再埋め込みを省略しました。初回取り込みの 5,234.1 ms に対し、改訂は 695.2 ms（比率 7.53 倍）でした。インデックス構築時に生成モデルを使用していません。ホスト型の埋め込みサービスには料金がかかる場合があります。

---

## 主な機能

- **厳密インクリメンタル差分**：Stage-0 ページスキップ、BLAKE3 コンテンツハッシュ、画像知覚ハッシュおよびアンカー整合により未変更部分を 0 コストで再利用。
- **3 パーティション二時間軸隔離**：`chunks_active`・`chunks_staged`・`chunks_history` を原子的に分離し、`latest`・`point_in_time`・`timeline_diff` 検索を提供。
- **マルチモーダル＆マルチプロバイダー**：Alibaba Bailian (DashScope)、ローカル vLLM、OpenAI 互換 API に対応。複数チャットモデルの登録・切替と暗号化キー保存をサポート。
- **DeltaRAG Studio UI**：AI チャット（ツール実行ログ・図表インライン表示・引用プレビュー）、Treemap / Sunburst 構造ビュー、バージョン推移タイムライン、検索チャネル寄与度可視化。
- **マルチテナント RBAC とプロフィール管理**：ワークスペース別データ隔離、ワークスペース単位のロール上書き、ロール別設定画面制御、および `/settings/profile`（アバター・自己紹介・パスワード変更）。
- **MCP 連携**：10 種の標準 MCP ツール（`list_collections`、`list_files`、`search_latest`、`routed_search`、`time_travel_search`、`compare_versions`、`browse_doc_tree`、`upsert_document`、`delete_document`、`web_fetch`）を **Grok Build**、**Claude Desktop**、**Claude Code**、**VS Code**、**Windsurf**、**Codex CLI** へ簡単に接続可能。

---

## クイックスタート

### このマシンで直接起動

```sh
pip install deltarag
deltarag
```

既定では `http://127.0.0.1:8000` で待ち受け、SQLite は `~/.deltarag` に置きます。作業ディレクトリに `deltarag.yaml` がある場合、または `DELTARAG_*` をすでに設定している場合は、その保存先とポートが優先されます。パッケージにビルド済みの画面が含まれるとき、または `frontend/dist` があるときは Studio も配信します。同じ wheel は [v0.3.8 GitHub Release](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8) にも付いています。

### コマンドライン

`deltarag` はパッケージのコマンドで、サービスと同じバージョンを使います。どのコマンドも `--json` と `--quiet` を受け取れます。

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "lease timeout" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` はファイルを動かさず、相対パスを文書 ID にします。バイト列が保存済みのソースダイジェストと一致すれば、新しい版は作りません。`sync --pull` はテキストを書き戻し、ローカル側も変わっているファイルは上書きしません。双方が変更していると終了コード 3 で、アップロードしません。`--prune` には `--yes` が必要です。

公式クラウドへログインするか、その一回だけ自前のサーバを指定します。

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

`--host` のない `login` は `https://app.deltarag.org` を使います。`--host` は HTTPS である必要があり、例外は `127.0.0.1`、`localhost`、`::1` です。ブラウザを開くのは対話端末だけです。それ以外は `--api-key` を渡すか `DELTARAG_API_KEY` を設定します。鍵はシステムキーチェーンへ、使えないときは `~/.deltarag/credentials/` のモード `0600` のファイルへ保存します。`contexts.json` には書きません。ログインは現在の context を切り替えません。

`deltarag serve --port 8080` は引数なしの `deltarag` と同じローカル Studio を、指定したポートで開きます。`--host` は待受アドレスです。`deltarag mcp` はリモートにログインしたあとでもローカルライブラリだけを話します。`deltarag eval CORPUS QUESTIONS` は `./deltarag-eval.json` を書きます。リモートへの書き込みは、このパッケージと同じメジャーとマイナーが必要です。`--allow-version-skew` でその確認を飛ばせます。

| 終了コード | 意味 |
| ---: | :--- |
| 0 | 成功 |
| 1 | 引数が無効 |
| 2 | 見つからない |
| 3 | 競合 |
| 4 | 未認証 |
| 5 | 権限がない |
| 6 | サーバに到達できない |
| 7 | 部分的な結果 |
| 8 | サーバのバージョンが非互換 |

### 軽量モードで起動

単一の Docker コンテナが Studio と API を提供します。SQLite と添付ファイルの既定の保存先は `./data/lite` です。

Linux では Docker Engine と Docker Compose プラグインをインストールし、リポジトリのルートで実行します。 [Docker のインストールガイド](https://docs.docker.com/compose/install/)

**Linux**

```sh
# クローン不要の 1 コマンド起動（競合を避けるポート 18080 を使用）
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest

# リポジトリ直下での対話型デプロイウィザード
sh scripts/deploy.sh --wizard
```

**macOS / Git Bash / WSL**

```sh
./scripts/deploy.sh --wizard
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1 -Full -Components postgres
```

`http://127.0.0.1:18080` を開き、データディレクトリの `.bootstrap-token` を使って最初のプラットフォーム管理者を登録します。既定の Docker ホストポートは競合回避のため `+10000` 帯に変更されています（Studio `18080`、ParadeDB `15432`、Qdrant `16333`/`16334`、Redis `16379`、RustFS `19000`/`19001`、vLLM `18001`–`18003`、Ollama `21434`、依存サービスは `127.0.0.1` のみ公開）。複数版の動的サンプル 2 件はオフラインで利用できます。BEIR/HotpotQA のサンプル 4 件は、初回のインポート時に対応する GitHub タグから取得してキャッシュします。

Full モードのコンポーネントに `docling` を加えると、公式 Docling Serve sidecar（内部ネットワークのみ、ホストポートなし）で版面解析します。アプリイメージは標準のままです。[コマンド](README.md#upgrade-auto-update-or-extend-a-deployment)。

### 更新・自動更新とライフサイクル管理

`scripts/deploy.sh` と `scripts/deploy.ps1` は **Lite（`--lite`）・Full（`--full`）・Demo（`--demo`）・Full 上の Demo（`--demo-full`）・Lite→Full 移行**に対応し、`--full --components postgres`、`--ollama`、`--proxy caddy|nginx --domain`、`--backup`、`--restore`、データ保持型 `--uninstall` を備えています：

```bash
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --components postgres
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy
sh scripts/deploy.sh --lite --ollama
sh scripts/deploy.sh --lite --backup

# 60 分ごとに GitHub Release を検知して自動更新（更新前バックアップ・失敗時ロールバック・3 回失敗で自動スキップ）
sh scripts/deploy.sh --auto-update
# 任意: 同じスケジュールで origin/main を取得してこのチェックアウトへマージ
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

`--version` を省略（または `--latest` を指定）すると `latest` を取得します。自動更新は OS に応じて macOS `launchd`、Linux `systemd --user` / `crontab`、Windows PowerShell タスクスケジューラ（`.\scripts\deploy.ps1 -AutoUpdate`）へ自動対応します。`--plan` で事前確認できます。`--auto-sync` は `origin/main` を取得してこのチェックアウトへマージします。未コミットの変更、detached HEAD、マージ競合がある場合はチェックアウトをそのまま残します。`data/lite`、`data/dev`、`data/demo`、`data/demo-production`、`data/demo-full` は Git の対象外なので、稼働中のデータベース、バックアップ、鍵は未コミットの変更になりません。

### オンラインデモモード（API コストゼロ・ワンクリック体験）

`DELTARAG_DEMO_MODE=true` にすると、ログイン画面にログインと新規登録に加えて **デモ** タブが表示され、既定で選択されます。ワンクリックで、独立したストレージ、模擬モデル、サンプルデータを備えた読み取り専用の環境に入れます。通常のアカウントには、デプロイ先のデータ、モデル、登録ポリシーが適用されます。

```sh
./scripts/deploy.sh --demo

# Full 構成のままデモ入口を併設（本番 PostgreSQL/Qdrant/RustFS/Redis + SQLite サンドボックス）
./scripts/deploy.sh --demo-full

./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx
```

`--demo` は単一コンテナの Lite サンドボックスです。`--demo-full` は本番アカウントに PostgreSQL/ParadeDB・Qdrant・RustFS・Redis を使わせたまま、同じサンドボックスを併設します。本番がすでにエンタープライズ構成を必要とする場合の選択肢です。`deploy.ps1 -Demo` は Lite サンドボックスのみです。

定期リセットには `./scripts/demo_reset.sh --snapshot` / `--reset` を使用できます。[オンラインデモモード詳細](docs/ONLINE_DEMO_MODE.md)


最近のリリース（v0.2.5–v0.2.8）では、3階層スコープ設定、オンラインデモモード、多通貨 `/usage` コスト見積り、`/benchmark` ライブ SSE パイプライン可視化、統合ルーティング検索 `routed_search`、永続非同期解析 `ingest_jobs`、オプションの PostgreSQL RLS（19 テーブル）、Jina AI・百煉（中国本土/海外）対応、6 言語 UI・スケルトン UI・DB 可視化、RBAC CAS 楽観ロックとスキーママイグレーション、「設定 → Lab」の実験フラグを追加しました。動的ドキュメント評価は [Exp 3](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md)・[Exp 5](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md)・[Exp 6](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md) を参照してください。 [デプロイと API の詳細](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

macOS、Linux、WSL では、`uv`、Node.js、`pnpm`、`curl` をインストールし、リポジトリのルートで次のコマンドを実行します。

```bash
./scripts/dev.sh
```

起動後は `http://127.0.0.1:5173/login` を開きます。Ctrl+C で両方のサーバーを停止できます。

本番構成。`app` が Studio をビルドし、FastAPI と同一オリジンで配信します。既定は ParadeDB です。`enterprise` profile は Qdrant、Redis、RustFS を追加します。Compose が API を提供しているときは、別途 `deltarag-api` を起動しません。

同一文書の書き込みはデータベースのリースで共有されます。PostgreSQL では複数の API ワーカーを動かせます。同じコレクションへの Git push はプロセス内ロックのままなので、一つのワーカーに送ってください。Lite の SQLite はデータベースファイルごとに書き込みプロセスを一つにしてください。GitHub 取り込みは一般提供です。Google Drive、SharePoint、OneDrive、Notion、Feishu/Lark、Confluence Cloud は Beta です。応答は 8 MB まで、ポーリングは既定 5 分、ソースを削除しても取り込んだ複製と履歴は残ります。WeChat iLink は Preview です。解析設定では Docling、PyMuPDF、MinerU コンテナ、または公式 MinerU クラウド `https://mineru.net/api/v4` を使えます。クラウドの API キーは設定に保存され、再度は表示されません。

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

ブラウザで `http://127.0.0.1:18080` を開きます。最初のプラットフォーム管理者作成時にこのワンタイムトークンを入力します。

公開済みリリースは `deltarag-compose-vX.Y.Z.tar.gz` を展開して起動します。

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

対話セットアップ：

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
```

MCP サーバー起動：

```bash
uv run deltarag-mcp
# Streamable HTTP の場合
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## プラットフォーム設定のスナップショット

プラットフォーム管理者でログインし、**設定 → この製品について** から現在の設定を JSON でエクスポートできます。認証情報とワークスペースのデータは含まれません。インポート時は新旧の値を確認し、承認後に変更を適用します。Lab、検索、パーサーの設定と、移行先で設定済みのモデルの一部のパラメーターに対応しています。手動で設定する必要があるデプロイ、認証、プラットフォームリソースの項目はプレビューに表示されます。移行先の認証情報は保持されます。

---

## ロードマップ

DeltaRAG は現在、収束フェーズにあります。以下の研究トラックは、検証可能な主張のままです。製品面は完全には凍結しません。[docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) の公式 Python パッケージは **v0.3.6** で届いています。それ以外の製品変更は、欠陥修正と実験に必要な範囲に限られます。

| トラック | 次のマイルストーン | なぜ重要か |
| :--- | :--- | :--- |
| **コスト境界** | 変更率 × レイアウト流動性の上で増分/全量コスト比を走査し、増分が不利になる領域を示す | Exp 7A はレイアウトが大きく流動したマニュアルで 1.6 倍の不利をすでに示している。結論は平均ではなく境界 |
| **同一性と位置** | 調整に使っていないホールドアウト分割で、再利用率と引用ドリフト率を同時に報告する | 96.44% というドリフト率が中心命題であり、調整に使われていない数値が必要 |
| **LivingDocBench** | DeltaRAG をインストールしていない環境で、少なくとも 2 つの外部システムを評価する | リファレンス実装が自分の試験問題に合わせて調整できないようにする |
| **ベースライン** | 素朴な全量再構築とハッシュ/CDC 増分パイプラインを正式な比較対象に昇格させる | 高価なグラフ構成との比較だけでは貢献を過大評価する |
| **Python パッケージ** | v0.3.6 で完了: `pip install deltarag`。ローカルとリモートで同一エンジンを使い、CLI、ディレクトリ同期、ブラウザログイン、MCP、ローカル Studio、`deltarag eval` を含む。v0.3.7 で完了: `deltarag login --device` と、サーバーが元のバイト列を保存しているときの `sync --pull`（バイナリを含む）。v0.3.8 で完了: Git は対応ファイルを一度に取り込み、5000 ファイルを超えるリポジトリは拒否する。取り込み失敗はクライアントに返り、同じ本文や改行だけの変更は版を増やさない。未確認のコミットは終了コード 7、ディレクトリ外のシンボリックリンクは拒否、`deltarag eval` は DeltaRAG のホームを拒否し、`deltarag doctor` は設定ファイルとバックアップと資格情報ファイルを報告し、リリースノートにパッケージサイズを記録する。未了: Windows のキーチェーンとパスの確認。設計: [deltarag-python-package.md](docs/design/deltarag-python-package.md) | ノート PC とホストされたインスタンスは、同じバージョン付き知識エンジンを共有する。Git は任意のまま |
| **製品** | 上記パッケージは v0.3.6 で届いた。それ以外の製品面の変更は、欠陥修正とデモサンドボックスに限る | 上記の研究上の主張と無関係な機能は、引き続き対象外 |

いずれかの研究トラックが検証可能な結果を出すまで、次は対象外です。新しいコネクタ、パッケージ設計の CLI フローを超える認証、追加の配備先、および上記トラックに対応しない検索機能。Python パッケージは v0.3.6 で届きました。デバイスコードログインと元バイト列の pull は v0.3.7 で届きました。v0.3.8 の Git、同期、doctor の確認は上の Python パッケージの行にあります。Windows の資格情報とパスの確認は未了です。4 つの研究トラックも未了です。

すべての結果（否定的な結果を含む）は [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md) に索引され、各数値のプロトコル・証拠ファイル・適用限界が添えられています。

---

## テスト・変更履歴・ライセンス

```bash
uv run pytest -q tests/
uv run ruff check src/ tests/
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

- 変更履歴は [CHANGELOG.md](CHANGELOG.md)（Keep a Changelog / SemVer 準拠）を参照してください。
- ライセンス：[Apache License 2.0](pyproject.toml)
