<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>LLM-freie inkrementelle multimodale RAG-Engine mit bi-temporaler Drei-Partitionen-Isolation, mandantenfähigem RBAC &amp; MCP-Integration</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11%20--%203.13-3776AB?style=flat-square" alt="Python 3.11-3.13" />
  <img src="https://img.shields.io/badge/frontend-React%2019%20%2B%20Vite-61DAFB?style=flat-square" alt="React 19 + Vite" />
  <img src="https://img.shields.io/badge/MCP-Stdio%20%26%20HTTP-10B981?style=flat-square" alt="MCP Ready" />
  <img src="https://img.shields.io/badge/license-Apache--2.0-2563EB?style=flat-square" alt="Apache-2.0 License" />
</p>
<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="README.zh-TW.md">繁體中文</a> ·
  <a href="README.ja.md">日本語</a> ·
  <a href="README.fr.md">Français</a> ·
  <strong>Deutsch</strong> ·
  <a href="README.es.md">Español</a>
</p>

---
**DeltaRAG** ist eine produktionsorientierte inkrementelle multimodale Retrieval-Engine samt Workbench für sich schnell ändernde, visuell komplexe Dokumentbestände (PDFs, Finanzberichte, technische Spezifikationen, Richtlinien und Runbooks). Im Gegensatz zu statischen RAG-Pipelines oder token-intensiven Graph-Frameworks (GraphRAG / LightRAG) benötigt DeltaRAG **null LLM-Tokens bei der Indexierung** und bietet dennoch exakte Chunk-Wiederverwendung, strikte Versionsisolation sowie Zero-OCR-Bildretrieval.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Studio-Ansichten

Englische Oberfläche im hellen Design mit öffentlichen Beispieldokumenten.

| Übersicht | Historische Suche |
| --- | --- |
| [![Übersicht](docs/screenshots/overview.png)](docs/screenshots/overview.png) | [![Historische Suche](docs/screenshots/historical-search.png)](docs/screenshots/historical-search.png) |
| **Gliederung als Ringdiagramm** | **Gliederung als Treemap** |
| [![Gliederung als Ringdiagramm](docs/screenshots/outline-ring.png)](docs/screenshots/outline-ring.png) | [![Gliederung als Treemap](docs/screenshots/outline-treemap.png)](docs/screenshots/outline-treemap.png) |

[Versionsvergleich](docs/screenshots/version-comparison.png)

## Warum DeltaRAG?

| Fähigkeit | Statisches RAG | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **LLM-Indexierungskosten** | Niedrig / Keine | Hoch (Entitäts-/Relationsextraktion pro Update) | **0 LLM-Tokens** (deterministisches Layout + Hash-Diff) |
| **Inkrementelle Dokument-Updates** | Vollständiges Re-Embedding & Re-Indexing | Vollständiger / teilweiser Graph-Neuaufbau | **93,33 % exakte Chunk-Wiederverwendung** (Stage-0 Page-Skip + BLAKE3) |
| **Abruf veralteter / gelöschter Klauseln** | Häufige Geister-Chunks | Verwaiste Graph-Entitäten | **0 % Geister-Recall** (atomarer bi-temporaler 3-Partitionen-Wechsel) |
| **Diagramme, Tabellen & PDF-Grafiken** | Verlustbehaftetes OCR / VLM-Captioning | Textzentriert | **Zero-OCR visuelle Embeddings** (`visual_region` + CAS) |
| **Historische Audits & Zeitreisen** | Nicht unterstützt | Eingeschränkt | **Point-in-Time (`at_time`)** & **Versionsübergreifender Diff** |
| **Mandantenfähige Zugriffskontrolle** | Externer Wrapper erforderlich | Einzelner Arbeitsbereich | **Integrierte Workspace-Isolation & RBAC pro Workspace** |

---

## Architektur

```mermaid
flowchart LR
  Input["PDF / DOCX / Markdown / Images"] --> Skip["Stage-0 Page Skip\n& Docling / MinerU Parser"]
  Skip --> Diff["Exact Delta Diff Engine\nBLAKE3 + Perceptual Hash + Anchor Align"]
  Diff --> Hot["chunks_active\n(CURRENT · Hot HNSW + BM25)"]
  Diff --> Staged["chunks_staged\n(Future valid_from)"]
  Diff --> Cold["chunks_history\n(Superseded · Bi-Temporal Audit)"]
  Diff --> CAS["Content-Addressed Blob Store\n(Local CAS / RustFS S3)"]

  Query["Query (Text + Image + Temporal Mode)"] --> Recall["Multi-Channel Recall\nDense Text · Visual Multimodal · BM25"]
  Hot --> Recall
  Cold --> Recall
  Recall --> Fuse["PoTAS / RRF Fusion\n+ TOC Tree Boost + Reranker"]
  Fuse --> Studio["DeltaRAG Studio UI\nAI Chat · Playground · Treemap · Diff"]
  Fuse --> MCP["MCP Server (6 Tools)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## Verifizierte Benchmark-Highlights

Gemessen auf offiziellen Industrie-Benchmarks mit `qwen3-vl-embedding` (1024d) + `qwen3-vl-rerank` bei **0 LLM-Indexierungstokens** (vollständige Ablationstabellen in [benchmarks/BENCHMARK_REPORT.md](benchmarks/BENCHMARK_REPORT.md)):

| Benchmark | Protokoll | Kernmetrik | Gemessenes Ergebnis |
| :--- | :--- | :--- | ---: |
| **BEIR SciFact** (NeurIPS 2021) | Accurate · PoTAS + Rerank | NDCG@10 / Recall@10 | **89.71%** / **99.33%** |
| **BEIR NFCorpus** (NeurIPS 2021) | Accurate · Abgestufte medizinische Qrels | MRR@10 / NDCG@10 | **92.22%** / **47.19%** |
| **ViDoRe TAT-DQA** (ICLR 2025) | **Zero-OCR** rein visuelle PDF-Seiten | NDCG@5 / Recall@5 | **89.52%** / **92.00%** |
| **Inkrementelles Delta-Update** | 40-Paper SciFact Kompendium (`v1 → v2`) | Wiederverwendungsrate / Speedup | **93.33%** / **7.53x schneller** |
| **Bi-temporales Isolations-Audit** | Soft-Delete + Point-in-Time-Wiederherstellung | Veraltete Geister / Zukunftslecks | **0.0%** / **0** |

---

## Hauptfunktionen

- **Exakter inkrementeller Delta-Diff**: Stage-0 PDF-Seiten-Fast-Skip kombiniert mit exaktem BLAKE3-Content-Hashing, perzeptuellem Bild-Hashing und versionsübergreifender Anker-Ausrichtung (`reused`, `shifted`, `inserted`, `expired`).
- **Bi-temporale Drei-Partitionen-Isolation**: Strikte Trennung zwischen `chunks_active` (aktiv), `chunks_staged` (geplante zukünftige Gültigkeitsdaten) und `chunks_history` (archivierte Versionen) für die Modi `latest`, `point_in_time` und `timeline_diff`.
- **Nativ multimodal & Multi-Provider**: Erstklassige Unterstützung für **Alibaba Cloud Bailian (DashScope)**, **Local vLLM** und **OpenAI-kompatible APIs** (inkl. Mehrfach-Chatmodell-Auswahl und verschlüsselter API-Key-Speicherung).
- **DeltaRAG Studio Workbench**:
  - **KI-Chat**: Agentischer Streaming-Chat mit Tool-Call-Traces, einklappbaren Reasoning-Blöcken, Multi-Modell-Umschalter, Inline-Markdown-Medienrendering und klickbaren Dokumentzitaten in der Seitenleiste.
  - **Interaktiver Struktur-Explorer (`/tree`)**: Verschachtelte proportionale **Treemap**- und konzentrische **Sunburst**-Ansichten für Kollektionszusammensetzung, visuelle Dichte und 4-Zustands-Versionsdiffs.
  - **Diff-Workbench (`/diff/:lineageId`)**: Interaktive Chunk-Zeitachse mit animierten Delta-Flüssen, Scrubber und Side-by-Side-Vergleich visueller Regionen.
  - **Retrieval Playground (`/playground`)**: Live-Mehrkanal-Recall und gestapelte Score-Aufschlüsselung über Text-Vektor, visuelles Multimodal-Embedding und BM25.
- **Mandantenfähiges RBAC & Profilverwaltung**: Logische Workspace-Isolation für Collections und Chats, Workspace-spezifische Rollenüberschreibungen (`admin` / `member` / `viewer` / `pending`), rollengeschützte Einstellungsrouten, direkte Mitgliederverwaltung sowie Profil-/Avatar-/Passwortverwaltung (`/settings/profile`).
- **MCP-Ökosystem**: Integrierter 6-Tool-MCP-Server (`search_latest`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `list_documents`, `upsert_text`) mit Ein-Klick-Setup für **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf** und **Codex CLI** sowie Aggregation externer MCP-Server und benutzerdefinierter Skills.

---

## Schnellstart

### Start im schlanken Modus

Ein Docker-Container stellt Studio und API bereit. SQLite und Anhänge liegen standardmäßig unter `./data/lite`.

Unter Linux Docker Engine und das Docker-Compose-Plug-in installieren und den Befehl im Hauptverzeichnis des Repositorys ausführen. [Docker-Installationsanleitung](https://docs.docker.com/compose/install/)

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

Öffne `http://127.0.0.1:8080`. Für das erste Administratorkonto verwende `.bootstrap-token` aus dem Datenverzeichnis. Die vollständige Installation nutzt `--full` oder `-Full`.

v0.2.4 ergänzt die Nutzungsübersicht für Personen und Arbeitsbereiche, Retrieval-Benchmarks pro Anfrage, API-Schlüssel mit Berechtigungsumfang, Wissensimport und -export, Markdown-Bearbeitung und geteilte Unterhaltungen. Die Infoseite zeigt Hinweise zur verfügbaren Version. Wissensdatenbanken bündeln Eigenschaften und Zugriffsrechte in einem Einstellungsdialog. [Bereitstellung und API](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. Lokale Entwicklung (ohne Docker)

Startet standardmäßig mit eingebettetem SQLite + FTS5 + lokalem CAS + Mock-Embedder für sofortiges Ausprobieren ohne externe Dienste; wechseln Sie anschließend unter **Einstellungen → Modelle** direkt zu Bailian / vLLM / OpenAI.

```bash
# 1. Backend-Abhängigkeiten installieren (Python 3.12 via uv)
uv sync --python 3.12 --extra dev

# Optional: IBM Docling Voll-Parser (PDF/DOCX/PPTX) & PostgreSQL-Treiber aktivieren
uv sync --python 3.12 --extra docling --extra postgres

# 2. FastAPI-Backend mit Hot-Reload starten
uv run uvicorn deltarag.interfaces.api:app --reload --port 8000

# 3. React + Vite Studio UI installieren & starten
pnpm --dir frontend install
pnpm --dir frontend dev
```

Öffnen Sie `http://localhost:5173`, erstellen Sie das initiale Admin-Konto und importieren Sie über **Beispieldatensätze** die sechs öffentlichen Samples: BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA und NIST FIPS 203. Vorbereitung: `uv run python benchmarks/prepare_studio_samples.py`.

### 2. Produktions-Stack (Docker Compose)

Der Dienst `app` baut Studio und liefert es auf demselben Origin wie FastAPI aus. Standard ist ParadeDB. Das Profil `enterprise` startet zusätzlich Qdrant, Redis und RustFS. Starten Sie kein zweites `deltarag-api`, solange Compose die API bereits bereitstellt.

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Öffnen Sie `http://127.0.0.1:8080`. Geben Sie das Token beim Anlegen des ersten Administrators ein.

Für ein veröffentlichtes Release `deltarag-compose-vX.Y.Z.tar.gz` entpacken und starten:

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

Interaktive Einrichtung:

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
```

### 3. MCP-Server

```bash
# Stdio-Transport (Grok Build, Claude Desktop, Windsurf, Cline)
uv run deltarag-mcp

# Streamable-HTTP-Transport
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## Konfiguration

DeltaRAG lädt `deltarag.yaml` (sofern vorhanden) und unterstützt verschlüsselte UI-Überschreibungen in `system_settings`. Wichtige Umgebungsvariablen:

| Variable | Beschreibung |
| :--- | :--- |
| `DASHSCOPE_API_KEY` | Alibaba Cloud Bailian (DashScope) API-Schlüssel für `qwen3-vl-*` und Chatmodelle |
| `DELTARAG_ADMIN_TOKEN` | Optionaler statischer Admin-Bearer-Token für Headless-Zugriff auf die Einstellungs-API |
| `DELTARAG_MASTER_KEY` | Optionaler Fernet-Master-Key zur Verschlüsselung gespeicherter Provider-Secrets |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | Optionale Websuche-Schlüssel für den KI-Chat, einschließlich DeepSeek Search |

Das vollständige Schema finden Sie in [deltarag.example.yaml](deltarag.example.yaml).

---

## Projektstruktur

```text
DeltaRAG/
├── src/deltarag/
│   ├── auth.py               # Mandantenfähiges RBAC, Sessions, Profil & Workspace-Zuordnung
│   ├── config.py             # Pydantic-Konfigurationsmodelle & YAML-Loader
│   ├── models.py             # API- & Domänenschemata
│   ├── engine/               # Delta-Diff, Retrieval, TOC-Semantik, Chat-Engine, Demo-Seed
│   ├── interfaces/           # FastAPI REST/SSE API & FastMCP-Server
│   ├── parsers/              # Stage-0 Page-Skip, Docling- & MinerU-Layout-Parser
│   ├── providers/            # DashScope-, vLLM-, OpenAI-kompatible & Mock-Provider
│   └── storage/              # SQLite-, PostgreSQL/pgvector-, CAS-, Qdrant/Redis/S3-Adapter
├── frontend/                 # React 19 + Vite + TypeScript + Tailwind CSS v4 Studio UI
├── benchmarks/               # Offizielle BEIR-, ViDoRe- & Stage-0-Evaluationssuiten
├── tests/                    # Automatisierte pytest-Suite (Core, Algorithmen, RBAC, Chat, MCP)
├── docs/                     # Architekturnotizen, Problemstellung & Audit-Roadmaps
├── CHANGELOG.md              # Versionsverlauf (Keep a Changelog + SemVer)
└── docker-compose.yml        # Produktions-Infrastrukturstack
```

---

## Tests & Qualität

```bash
# Backend-Unit- und Integrationstests
uv run pytest -q tests/

# Backend-Linting
uv run ruff check src/ tests/

# Frontend-Typprüfung & Produktions-Build
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## Changelog & Lizenz

- Der Versionsverlauf wird in [CHANGELOG.md](CHANGELOG.md) gemäß [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) und [Semantic Versioning](https://semver.org/) gepflegt.
- Lizenziert unter der [Apache License 2.0](pyproject.toml).
