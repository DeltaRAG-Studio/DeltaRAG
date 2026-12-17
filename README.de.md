<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>Eine „Wartung zuerst“-Wissens-Engine für Dokumente, die sich ständig ändern</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/github/v/release/DeltaRAG-Studio/DeltaRAG?label=release&amp;color=111827&amp;style=flat-square" alt="Latest GitHub release" />
  <img src="https://img.shields.io/badge/python-3.11.5%20--%203.13-3776AB?style=flat-square" alt="Python 3.11.5-3.13" />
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
**DeltaRAG** ist eine Wissens-Engine, die die Wartung an die erste Stelle setzt – für Dokumente, die sich ständig ändern. Übliche Retrieval-Stacks geben beim Einlesen Budget für generative Modelle aus, um vorherzusehen, wie das Wissen später genutzt wird, und zahlen erneut, sobald eine Quelle überarbeitet wird. DeltaRAG hält das Einlesen deterministisch und verschiebt das Verstehen auf die Abfragezeit: Eine lokale Änderung verarbeitet nur die betroffenen Seiten neu, verwendet Vektoren für unveränderten Text weiter und baut Zitationsanker für Inhalte neu auf, die ihre Position gewechselt haben.

Drei Dinge werden bewusst getrennt gehalten, weil sie bei einer echten Überarbeitung auseinanderfallen:

- **Inhaltsidentität** – was eine Passage aussagt. BLAKE3-Hashing lässt identischen Text seine Vektoren über Versionen hinweg wiederverwenden.
- **Evidenzposition** – wo diese Passage zitiert wird. In einer Überarbeitungsstudie über 2.551 Seiten wechselten 96,44 % der wiederverwendeten Chunks (6.769 / 7.019) Seite oder Abschnitt; Inhalte ohne Zitationsmigration wiederzuverwenden würde jeden Verweis still ungültig machen.
- **Gültigkeitszeit** – wann die Passage maßgeblich ist. Bi-temporale Partitionen halten überholten und noch nicht wirksamen Text aus aktuellen Antworten heraus.

Das Einlesen benötigt kein generatives Modell. Reranking zur Abfragezeit ist optional, und ein externes Modell kann das Retrieval über MCP steuern. Gehostete Embedding- und Reranking-Dienste können weiterhin berechnet werden.

**Umfang.** Dies ist eine Forschungsplattform und Referenzimplementierung, kein universelles Unternehmensprodukt. Am stärksten ist sie dort, wo ein Korpus laufend überarbeitet wird und die Wartungskosten dominieren: technische Normen, Vorschriften, Verträge, technische Spezifikationen, Finanzberichte. Sie versucht nicht, jeden Benchmark zu gewinnen. Auf dem vollständigen ViDoRe TAT-DQA-Split erreicht seitenweises Single-Vector-Retrieval 78,3 % Page Recall@4 gegenüber 88,3 % für Multi-Vector-MaxSim; Multi-Hop-Fragen bleiben schwächer als Graph-Vorberechnung; und inkrementelle Wartung ist nicht immer günstiger – bei einem 696-seitigen Handbuch mit starkem Layout-Umbruch dauerte sie 1,6× länger als ein vollständiger Neuaufbau. Diese Grenzen werden gemessen und berichtet, nicht verborgen.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Studio-Ansichten

Englische Oberfläche im hellen Design mit öffentlichen Beispieldokumenten.

| Übersicht | Historische Suche |
| --- | --- |
| [![Übersicht](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![Historische Suche](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **Gliederung als Ringdiagramm** | **Gliederung als Treemap** |
| [![Gliederung als Ringdiagramm](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![Gliederung als Treemap](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **Versionsvergleich** | **Benchmarks** |
| [![Versionsvergleich](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![Benchmarks](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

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
  Input["PDF / DOCX / Markdown / Images"] --> Skip["Stage-0 Page Skip\n& Docling / PyMuPDF Parser"]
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
  Fuse --> MCP["MCP Server (10 Tools)\nGrok Build · Claude · Windsurf · VS Code"]
```

---

## Benchmark-Ergebnisse

DeltaRAG-Messungen auf öffentlichen Testdatensätzen. Nur die letzte Ergebnisspalte nutzt Reranking. Die Differenzen vergleichen PoTAS mit und ohne Reranking bei identischen Anfragen und Kandidaten. Die Intervalle basieren auf gepaartem Bootstrap, bei ViDoRe gruppiert nach annotierter Seite. [Benchmark-Bericht](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### Vollständige Datensätze

| Datensatz und Testumfang | nDCG / Recall | BM25 | Dense | RRF | PoTAS | PoTAS mit Reranking | Gepaarter nDCG-Gewinn (95%-KI, Prozentpunkte) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 Dokumente / 300 Anfragen | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 Dokumente / 323 Anfragen | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 Seiten / 1,663 Anfragen (ohne OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### Ablationen auf Teilmengen

| Benchmark | Protokoll | Kernmetrik | Gemessenes Ergebnis |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | BM25-Pool mit schwierigen Negativbeispielen, 142 Dokumente / 30 Anfragen, PoTAS + Reranking | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | BM25-Pool mit schwierigen Negativbeispielen, 233 Dokumente / 30 Anfragen, PoTAS + Reranking | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 Seiten / 50 Anfragen, ohne OCR, Fast, ohne Reranking | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 Seiten / 50 Anfragen, ohne OCR, Visual Accurate + Reranking | NDCG@5 / Recall@5 | 89.52% / 92.00% |

Bei einer künstlichen Revision eines Markdown-Dokuments aus 40 SciFact-Abstracts entfiel das erneute Embedding für 56 von 60 Chunks (93.33%, darunter 3 verschobene). Die Revision dauerte 695.2 ms, der Erstimport 5,234.1 ms (Verhältnis 7.53×). Die Indexierung nutzte kein generatives Modell. Gehostete Embedding-Dienste können Kosten verursachen.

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
- **MCP-Ökosystem**: Integrierter 10-Tool-MCP-Server (`list_collections`, `list_files`, `search_latest`, `routed_search`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `upsert_document`, `delete_document`, `web_fetch`) mit Ein-Klick-Setup für **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf** und **Codex CLI** sowie Aggregation externer MCP-Server und benutzerdefinierter Skills.

---

## Schnellstart

### Auf diesem Rechner starten

```sh
pip install deltarag
deltarag
```

Der Dienst lauscht auf `http://127.0.0.1:8000` und legt SQLite unter `~/.deltarag` ab. Eine vorhandene `deltarag.yaml` im Arbeitsverzeichnis oder bereits gesetzte `DELTARAG_*`-Variablen behalten Speicherort und Port. Studio wird ausgeliefert, wenn das Paket die gebaute Oberfläche enthält oder `frontend/dist` vorhanden ist. Dasselbe Wheel hängt auch am [GitHub-Release v0.3.8](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8).

### Kommandozeile

`deltarag` ist der Befehl des Pakets und verwendet dieselbe Version wie der Dienst. Jeder Befehl akzeptiert `--json` und `--quiet`.

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "lease timeout" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` lässt Dateien an ihrem Ort und verwendet den relativen Pfad als Dokument-ID. Stimmen die Bytes mit dem gespeicherten Quell-Digest überein, entsteht keine neue Version. `sync --pull` schreibt Textdateien zurück und überschreibt keine lokale Datei, die sich ebenfalls geändert hat. Haben sich beide Seiten geändert, endet der Befehl mit Code 3 und lädt nichts hoch. `--prune` verlangt `--yes`.

Anmeldung an der offiziellen Cloud, oder ein einzelner Aufruf gegen einen eigenen Server:

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

`login` ohne `--host` verwendet `https://app.deltarag.org`. `--host` muss HTTPS sein, außer für `127.0.0.1`, `localhost` und `::1`. Ein Browser öffnet sich nur in einem interaktiven Terminal. Sonst `--api-key` übergeben oder `DELTARAG_API_KEY` setzen. Der Schlüssel liegt im System-Schlüsselbund oder, wenn der nicht verfügbar ist, in einer Datei mit Modus `0600` unter `~/.deltarag/credentials/`. Er wird nicht in `contexts.json` geschrieben. Die Anmeldung wechselt den aktuellen Context nicht.

`deltarag serve --port 8080` ist dasselbe lokale Studio wie ein bloßes `deltarag`, auf dem angegebenen Port. `--host` setzt die Listen-Adresse. `deltarag mcp` spricht auch nach einer entfernten Anmeldung nur mit der lokalen Bibliothek. `deltarag eval CORPUS QUESTIONS` schreibt `./deltarag-eval.json`. Schreiben auf einen entfernten Server verlangt dieselbe Major.Minor-Version. `--allow-version-skew` setzt diese Prüfung außer Kraft.

| Exit-Code | Bedeutung |
| ---: | :--- |
| 0 | Erfolg |
| 1 | Ungültiges Argument |
| 2 | Nicht gefunden |
| 3 | Konflikt |
| 4 | Nicht authentifiziert |
| 5 | Keine Berechtigung |
| 6 | Server nicht erreichbar |
| 7 | Teilergebnis |
| 8 | Inkompatible Serverversion |

### Start im schlanken Modus

Ein Docker-Container stellt Studio und API bereit. SQLite und Anhänge liegen standardmäßig unter `./data/lite`.

Unter Linux Docker Engine und das Docker-Compose-Plug-in installieren und den Befehl im Hauptverzeichnis des Repositorys ausführen. [Docker-Installationsanleitung](https://docs.docker.com/compose/install/)

**Schnellstart ohne Klonen (Docker)**

```sh
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest
```

**Interaktiver Assistent / Compose (Linux, macOS, WSL)**

```sh
sh scripts/deploy.sh --wizard
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1 -Full -Components postgres
```

Öffne `http://127.0.0.1:18080` und verwende `.bootstrap-token` aus dem Datenverzeichnis für das erste Administratorkonto. Alle Standard-Host-Ports nutzen einen konfliktfreien `+10000`-Bereich (Studio `18080`, ParadeDB `15432`, Qdrant `16333`/`16334`, Redis `16379`, RustFS `19000`/`19001`, vLLM `18001`–`18003`, Ollama `21434`; interne Dienste binden standardmäßig nur an `127.0.0.1`). Zwei Beispiele mit mehreren Versionen stehen offline bereit. Vier kompakte BEIR/HotpotQA-Pakete werden beim ersten Import vom passenden GitHub-Tag geladen und im Datenverzeichnis zwischengespeichert.

### Upgrade, Backup, Auto-Update & Lebenszyklus

`scripts/deploy.sh` und `scripts/deploy.ps1` unterstützen **Lite (`--lite`), Full (`--full`), Demo (`--demo`), Demo auf Full (`--demo-full`) und Lite-to-Full**, inklusive `--full --components postgres`, `--ollama`, `--proxy caddy|nginx --domain`, `--backup`, `--restore` und datenerhaltendem `--uninstall`:

```bash
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --components postgres
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy
sh scripts/deploy.sh --lite --ollama
sh scripts/deploy.sh --lite --backup

# Auto-Update alle 60 Min. (Pre-Upgrade-Backup, automatischer Rollback & Schutzschalter nach 3 Fehlschlägen)
sh scripts/deploy.sh --auto-update
# Optional: im selben Zeitplan origin/main holen und in diesen Checkout mergen
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

Ohne `--version` (oder mit `--latest`) wird `latest` geladen. Auto-Update nutzt je nach System macOS `launchd`, Linux `systemd --user` / `crontab` oder unter Windows PowerShell den Task Scheduler (`.\scripts\deploy.ps1 -AutoUpdate`). `--plan` zeigt die Auswahl vorab an. `--auto-sync` holt `origin/main` und führt es in diesen Checkout zusammen. Ein schmutziger Arbeitsbaum, ein losgelöster HEAD oder ein Merge-Konflikt bleibt unverändert. `data/lite`, `data/dev`, `data/demo`, `data/demo-production` und `data/demo-full` sind von Git ausgenommen, damit Datenbanken, Sicherungen und Schlüssel eines laufenden Deployments nicht als uncommittete Änderungen gelten.

Für Docling im Full-Modus ergänze die Komponenten um `docling`. Das startet den offiziellen Docling-Serve-Sidecar nur im Compose-Netz; das App-Image bleibt das Standard-Image. [Befehle](README.md#upgrade-auto-update-or-extend-a-deployment).

### Online-Demo-Modus (keine API-Kosten, 1-Klick-Sandbox)

Mit `DELTARAG_DEMO_MODE=true` erscheint neben Anmeldung und Registrierung der standardmäßig ausgewählte Tab **Demo**. Ein Klick öffnet die schreibgeschützte Sandbox mit eigenem Speicher, Mock-Modellen und vorbereiteten Beispieldaten. Reguläre Konten verwenden weiterhin die Daten, Modelle und Registrierungsregeln der Bereitstellung.

```sh
./scripts/deploy.sh --demo

# Demo-Einstieg neben einer Full-Bereitstellung (PostgreSQL/Qdrant/RustFS/Redis + SQLite-Sandbox)
./scripts/deploy.sh --demo-full

./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx
```

`--demo` ist die Lite-Sandbox im Einzelcontainer. `--demo-full` lässt reguläre Konten auf PostgreSQL/ParadeDB, Qdrant, RustFS und Redis laufen und stellt dieselbe Sandbox daneben - die Wahl, wenn die Produktion die Enterprise-Backends bereits braucht. `deploy.ps1 -Demo` deckt nur die Lite-Sandbox ab.

Geplante Snapshot-Resets erfolgen über `./scripts/demo_reset.sh --snapshot` und `--reset`. [Online-Demo-Dokumentation](docs/ONLINE_DEMO_MODE.md)


Aktuelle Versionen (v0.2.5–v0.2.8) ergänzen dreistufige Einstellungen, Online-Demo-Modus, Mehrwährungs-Kostenschätzung (`/usage`), Live-SSE-Pipeline (`/benchmark`), `routed_search`, persistente asynchrone `ingest_jobs`, optionales PostgreSQL RLS (19 Tabellen), Jina AI & Bailian China/International, 6-sprachige Studio-UI mit Skeleton-Ladeansichten und Datenbank-Visualisierung, CAS-gesichertes RBAC, versionierte Schema-Migrationen sowie Lab-Schalter. Dynamische Evaluierungen: [Exp 3](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md), [Exp 5](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md), [Exp 6](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md). [Bereitstellung und API](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. Lokale Entwicklung (ohne Docker)

Startet standardmäßig mit eingebettetem SQLite (In-Process BM25 + Vektor-Scan) + lokalem CAS + Mock-Embedder für sofortiges Ausprobieren ohne externe Dienste; wechseln Sie anschließend unter **Einstellungen → Modelle** direkt zu Bailian / vLLM / OpenAI.

Mit `uv`, Node.js, `pnpm` und `curl` starten Sie auf macOS, Linux oder WSL beide Entwicklungsserver aus dem Projektverzeichnis.

```bash
./scripts/dev.sh
```

Öffnen Sie `http://127.0.0.1:5173/login`, erstellen Sie das initiale Admin-Konto und importieren Sie über **Beispieldatensätze** die sechs öffentlichen Samples: BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA und NIST FIPS 203. Vorbereitung: `uv run python benchmarks/prepare_studio_samples.py`.

### 2. Produktions-Stack (Docker Compose)

Der Dienst `app` baut Studio und liefert es auf demselben Origin wie FastAPI aus. Standard ist ParadeDB. Das Profil `enterprise` startet zusätzlich Qdrant, Redis und RustFS. Starten Sie kein zweites `deltarag-api`, solange Compose die API bereits bereitstellt.

Dieselbe Dokumentenschreibsperre ist ein Datenbank-Lease. PostgreSQL kann mehrere API-Worker betreiben. Git-Pushes einer Sammlung bleiben prozesslokal und sollen an einen Worker gehen. Lite-SQLite bleibt ein Schreiber pro Datenbankdatei. Der GitHub-Import ist allgemein verfügbar. Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark und Confluence Cloud sind Beta: Antworten bis 8 MB, Abfrage alle 5 Minuten, eine gelöschte Quelle behält die importierte Kopie und den Verlauf. WeChat iLink ist Preview. Die Parser-Einstellungen können Docling, PyMuPDF, einen MinerU-Container oder die offizielle MinerU-Cloud `https://mineru.net/api/v4` verwenden. Der Cloud-API-Schlüssel wird in den Einstellungen gespeichert und nicht wieder angezeigt.

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Öffnen Sie `http://127.0.0.1:18080`. Geben Sie das Token beim Anlegen des ersten Administrators ein.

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

### Momentaufnahme der Plattformkonfiguration

Plattformadministratoren können nach der Anmeldung unter **Einstellungen → Über** die aktuelle Konfiguration als JSON exportieren. Zugangsdaten und Arbeitsbereichsdaten sind ausgenommen. Vor dem Import zeigt eine Vorschau die alten und neuen Werte. Nach der Bestätigung werden Lab-, Such- und Parser-Einstellungen sowie ausgewählte Parameter bereits eingerichteter Modelle übernommen. Die Vorschau listet Plattformressourcen und Einstellungen für Bereitstellung und Identität auf, die manuell eingerichtet werden müssen. Die Zugangsdaten des Zielsystems bleiben erhalten.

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
│   ├── parsers/              # Stage-0 Page-Skip, Docling, PyMuPDF und entferntes MinerU
│   ├── cli/                  # deltarag-Befehl: lokale Bibliothek, Remote-Client, Sync und Eval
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

## Roadmap

DeltaRAG befindet sich in einer Konsolidierungsphase. Die Forschungsspuren unten bleiben überprüfbare Aussagen. Die Produktoberfläche ist nicht mehr vollständig eingefroren: das offizielle Python-Paket in [docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) wurde in **v0.3.6** geliefert. Weitere Produktänderungen bleiben auf Fehlerbehebungen und das beschränkt, was ein Experiment benötigt.

| Spur | Nächster Meilenstein | Warum sie zählt |
| :--- | :--- | :--- |
| **Kostengrenze** | Das Verhältnis von inkrementellen zu Neuaufbau-Kosten über Änderungsanteil × Layout-Drift abbilden und benennen, wo inkrementell verliert | Exp 7A zeigt bereits einen 1,6×-Verlust bei einem stark umbrochenen Handbuch; die Grenze, nicht der Mittelwert, ist der Befund |
| **Identität vs. Position** | Wiederverwendungsquote und Zitationsdrift gemeinsam auf einem Hold-out-Split berichten | Die 96,44 %-Drift ist die These und braucht eine Zahl, die nie zum Tuning diente |
| **LivingDocBench** | Den Benchmark ohne installiertes DeltaRAG gegen mindestens zwei externe Systeme fahren | Ein Benchmark, gegen den die Referenzimplementierung nicht tunen kann |
| **Baselines** | Naiven Voll-Neuaufbau und eine Hash/CDC-Inkrementalpipeline zu erstklassigen Vergleichen befördern | Nur teure Graph-Stacks zu vergleichen überzeichnet den Beitrag |
| **Python-Paket** | Erledigt in v0.3.6: `pip install deltarag`, eine Engine für lokalen und entfernten Betrieb, mit CLI, Verzeichnissync, Browser-Anmeldung, MCP, lokalem Studio und `deltarag eval`. Erledigt in v0.3.7: `deltarag login --device` und `sync --pull` einer gespeicherten Originaldatei, auch für Binärdateien. Erledigt in v0.3.8: ein Git-Push importiert jede unterstützte Datei und lehnt mehr als 5000 Dateien ab, ein Ingest-Fehler erreicht den Client, gleicher Text oder reine Zeilenenden ändern die Version nicht, ein unbestätigter Commit endet mit Code 7, ein Symlink nach außerhalb wird abgelehnt, `deltarag eval` lehnt das DeltaRAG-Home ab, `deltarag doctor` meldet Konfiguration, Backup und Zugangsdatei, und die Release-Notes nennen die Paketgrößen. Offen: Windows-Schlüsselbund und Pfade. Entwurf: [deltarag-python-package.md](docs/design/deltarag-python-package.md) | Ein Laptop und eine gehostete Instanz nutzen dieselbe versionierte Wissensengine. Git bleibt optional |
| **Produkt** | Das Paket oben wurde in v0.3.6 geliefert. Weitere Änderungen der Oberfläche bleiben Fehlerbehebungen und die Demo-Sandbox | Funktionen außerhalb der Forschungsaussagen oben bleiben ausgeschlossen |

Bis eine der Forschungsspuren ein überprüfbares Ergebnis liefert, bleiben folgende Punkte außerhalb des Umfangs: neue Connectoren, Authentifizierung jenseits des CLI-Ablaufs im Paketentwurf, weitere Deployment-Ziele und Retrieval-Funktionen, die sich keiner Spur zuordnen lassen. Das Python-Paket wurde in v0.3.6 geliefert. Gerätecode-Anmeldung und das Zurückschreiben der Originalbytes wurden in v0.3.7 geliefert. Die Git-, Sync- und Doctor-Prüfungen von v0.3.8 stehen in der Zeile zum Python-Paket. Windows-Zugangsdaten und Pfade sind noch offen. Die vier Forschungsspuren bleiben offen.

Alle Ergebnisse – auch die negativen – sind in [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md) indexiert, jeweils mit Protokoll, Evidenzdateien und den Grenzen der Aussage.

---

## Changelog & Lizenz

- Der Versionsverlauf wird in [CHANGELOG.md](CHANGELOG.md) gemäß [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) und [Semantic Versioning](https://semver.org/) gepflegt.
- Lizenziert unter der [Apache License 2.0](pyproject.toml).
