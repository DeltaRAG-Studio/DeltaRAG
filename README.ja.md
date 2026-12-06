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
  <strong>LLM 不要のインクリメンタル・マルチモーダル RAG エンジン：3 パーティション二時間軸隔離・マルチテナント RBAC・MCP 統合</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11%20--%203.13-3776AB?style=flat-square" alt="Python 3.11-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="MCP 対応" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0" />
</p>

---

**DeltaRAG** は、頻繁に改訂される図表・PDF 中心のドキュメント群（財務報告書、技術仕様書、コンプライアンス規定、運用手順書など）に向けて設計されたインクリメンタル・マルチモーダル検索エンジン兼スタジオです。静的 RAG や大量の LLM トークンを消費するグラフ型フレームワーク（GraphRAG / LightRAG）とは異なり、**インデックス構築時の LLM トークン消費ゼロ**で正確なチャンク再利用、厳格なバージョン隔離、OCR 不要のビジュアル文書検索を実現します。

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG カバー" width="680" />
</p>

## Studio の画面

公開サンプル文書を使った、英語・ライトテーマの画面です。

| 概要 | 履歴検索 |
| --- | --- |
| [![概要](docs/screenshots/overview.png)](docs/screenshots/overview.png) | [![履歴検索](docs/screenshots/historical-search.png)](docs/screenshots/historical-search.png) |
| **目次のリング図** | **目次のツリーマップ** |
| [![目次のリング図](docs/screenshots/outline-ring.png)](docs/screenshots/outline-ring.png) | [![目次のツリーマップ](docs/screenshots/outline-treemap.png)](docs/screenshots/outline-treemap.png) |

[バージョン比較](docs/screenshots/version-comparison.png)

## DeltaRAG を選ぶ理由

| 比較項目 | 従来の静的 RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **インデックス時の LLM コスト** | 低 / なし | 非常に高い（更新ごとにエンティティ抽出） | **0 LLM トークン**（決定的レイアウト解析＋ハッシュ差分） |
| **ドキュメントの差分更新** | 全量再分割・再埋め込み | グラフの部分/全体再構築 | **93.33% の厳密チャンク再利用**（Stage-0 ページスキップ＋BLAKE3） |
| **旧版・削除条項の誤召回** | 古いチャンクが混入しやすい | 孤立ノードが残留しやすい | **ゴースト召回 0%**（3 パーティション原子切替） |
| **図表・テーブル・PDF ページ** | OCR や VLM 要約による劣化 | テキスト主体 | **OCR 不要のビジュアル埋め込み**（`visual_region` + CAS） |
| **履歴監査・タイムトラベル** | 非対応 | 限定的 | **任意時点の再現（`at_time`）**と**バージョン間 Diff** |
| **マルチテナント権限管理** | 外部実装が必要 | 単一ワークスペース前提 | **ワークスペース隔離＋ワークスペース別 RBAC 権限** |

---

## アーキテクチャ

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / 画像"] --> Skip["Stage-0 ページスキップ\n& Docling / MinerU 解析"]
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
  Fuse --> MCP["MCP Server (6 ツール)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## 公式ベンチマーク結果

`qwen3-vl-embedding` (1024d) + `qwen3-vl-rerank` を用いた公式ベンチマーク実測（インデックス時 LLM トークン **0**、詳細は [benchmarks/BENCHMARK_REPORT.md](benchmarks/BENCHMARK_REPORT.md)）：

| ベンチマーク | 評価条件 | 指標 | 実測値 |
| :--- | :--- | :--- | ---: |
| **BEIR SciFact** (NeurIPS 2021) | Accurate · PoTAS + リランク | NDCG@10 / Recall@10 | **89.71%** / **99.33%** |
| **BEIR NFCorpus** (NeurIPS 2021) | Accurate · 段階的関連度評価 | MRR@10 / NDCG@10 | **92.22%** / **47.19%** |
| **ViDoRe TAT-DQA** (ICLR 2025) | **OCR ゼロ** 純ビジュアル財務 PDF | NDCG@5 / Recall@5 | **89.52%** / **92.00%** |
| **インクリメンタル差分更新** | SciFact 40 論文集 (`v1 → v2`) | 再利用率 / 高速化 | **93.33%** / **7.53 倍高速** |
| **二時間軸隔離監査** | 論理削除＋過去時点タイムトラベル | ゴースト召回 / 未来漏洩 | **0.0%** / **0** |

---

## 主な機能

- **厳密インクリメンタル差分**：Stage-0 ページスキップ、BLAKE3 コンテンツハッシュ、画像知覚ハッシュおよびアンカー整合により未変更部分を 0 コストで再利用。
- **3 パーティション二時間軸隔離**：`chunks_active`・`chunks_staged`・`chunks_history` を原子的に分離し、`latest`・`point_in_time`・`timeline_diff` 検索を提供。
- **マルチモーダル＆マルチプロバイダー**：Alibaba Bailian (DashScope)、ローカル vLLM、OpenAI 互換 API に対応。複数チャットモデルの登録・切替と暗号化キー保存をサポート。
- **DeltaRAG Studio UI**：AI チャット（ツール実行ログ・図表インライン表示・引用プレビュー）、Treemap / Sunburst 構造ビュー、バージョン推移タイムライン、検索チャネル寄与度可視化。
- **マルチテナント RBAC とプロフィール管理**：ワークスペース別データ隔離、ワークスペース単位のロール上書き、ロール別設定画面制御、および `/settings/profile`（アバター・自己紹介・パスワード変更）。
- **MCP 連携**：6 種の標準 MCP ツールを **Grok Build**、**Claude Desktop**、**Claude Code**、**VS Code**、**Windsurf**、**Codex CLI** へ簡単に接続可能。

---

## クイックスタート

### 軽量モードで起動

単一の Docker コンテナが Studio と API を提供します。SQLite と添付ファイルの既定の保存先は `./data/lite` です。

Linux では Docker Engine と Docker Compose プラグインをインストールし、リポジトリのルートで実行します。 [Docker のインストールガイド](https://docs.docker.com/compose/install/)

**Linux**

```sh
sh scripts/deploy.sh
```

**macOS / Git Bash / WSL**

```sh
./scripts/deploy.sh
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1
```

`http://127.0.0.1:8080` を開き、データディレクトリの `.bootstrap-token` を使って最初の管理者を登録します。完全な構成で起動するには `--full` または `-Full` を指定します。

v0.2.4 では、個人とワークスペースの使用量、クエリごとの検索ベンチマーク、権限を指定できる API キー、知識データの交換、Markdown 編集、会話の共有が利用できます。「概要」には利用可能な更新のリリースノートが表示され、ナレッジベースの基本設定とアクセス権限は同じダイアログで管理できます。 [デプロイと API の詳細](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

```bash
# 1. バックエンド依存関係をインストール (Python 3.12 + uv)
uv sync --python 3.12 --extra dev
# オプション: Docling フル解析 & PostgreSQL ドライバ
uv sync --python 3.12 --extra docling --extra postgres

# 2. FastAPI バックエンドをホットリロード起動
uv run uvicorn deltarag.interfaces.api:app --reload --port 8000

# 3. React + Vite フロントエンドを起動
pnpm --dir frontend install
pnpm --dir frontend dev
```

本番構成。`app` が Studio をビルドし、FastAPI と同一オリジンで配信します。既定は ParadeDB です。`enterprise` profile は Qdrant、Redis、RustFS を追加します。Compose が API を提供しているときは、別途 `deltarag-api` を起動しません。

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

ブラウザで `http://127.0.0.1:8080` を開きます。最初の管理者作成時にこのワンタイムトークンを入力します。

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

## テスト・変更履歴・ライセンス

```bash
uv run pytest -q tests/
uv run ruff check src/ tests/
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

- 変更履歴は [CHANGELOG.md](CHANGELOG.md)（Keep a Changelog / SemVer 準拠）を参照してください。
- ライセンス：[Apache License 2.0](pyproject.toml)
