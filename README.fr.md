<h1 align="center">DeltaRAG</h1>

<p align="center">
  <strong>Un moteur de connaissance axé sur la maintenance, pour des documents qui ne cessent d'évoluer</strong>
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
  <strong>Français</strong> ·
  <a href="README.de.md">Deutsch</a> ·
  <a href="README.es.md">Español</a>
</p>

---
**DeltaRAG** est un moteur de connaissance qui place la maintenance au premier plan, conçu pour des documents qui ne cessent d'évoluer. Les piles de recherche habituelles dépensent du budget de modèle génératif à l'ingestion pour deviner l'usage futur du savoir, puis repaient à chaque révision d'une source. DeltaRAG garde l'ingestion déterministe et reporte la compréhension au moment de la requête : une modification locale ne retraite que les pages touchées, réutilise les vecteurs du texte inchangé et reconstruit les ancres de citation du contenu qui s'est déplacé.

Il sépare délibérément trois choses, car une révision réelle les fait diverger :

- **Identité du contenu** : ce que dit un passage. Le hachage BLAKE3 permet à un texte identique de réutiliser ses vecteurs d'une version à l'autre.
- **Emplacement de la preuve** : où ce passage est cité. Dans une étude de révision de 2 551 pages, 96,44 % des fragments réutilisés (6 769 / 7 019) ont changé de page ou de section ; réutiliser le contenu sans déplacer les citations invaliderait silencieusement chaque référence.
- **Temps de validité** : quand ce passage fait foi. Les partitions bi-temporelles écartent des réponses courantes le texte abrogé et celui qui n'est pas encore en vigueur.

L'ingestion ne requiert aucun modèle génératif. Le reranking en requête est optionnel, et un modèle externe peut piloter la recherche via MCP. Les services hébergés d'embedding et de reranking peuvent rester facturés.

**Périmètre.** Il s'agit d'une plateforme de recherche et d'une implémentation de référence, pas d'un produit d'entreprise généraliste. Elle est la plus forte là où un corpus est révisé en continu et où le coût de maintenance domine : normes techniques, réglementations, contrats, spécifications d'ingénierie, dépôts financiers. Elle ne cherche pas à gagner tous les benchmarks. Sur la partition complète ViDoRe TAT-DQA, la recherche par page à vecteur unique atteint 78,3 % de Page Recall@4 contre 88,3 % pour MaxSim multi-vecteurs ; les questions multi-sauts restent plus faibles que la pré-calcul par graphe ; et la maintenance incrémentale n'est pas toujours moins chère — sur un manuel de 696 pages fortement remis en page, elle a pris 1,6× plus de temps qu'une reconstruction complète. Ces limites sont mesurées et rapportées, pas dissimulées.

<p align="center">
  <img src="frontend/public/deltarag-cover.png" alt="DeltaRAG Cover" width="680" />
</p>

## Aperçu de Studio

Interface en anglais avec thème clair et documents d’exemple publics.

| Vue d’ensemble | Recherche historique |
| --- | --- |
| [![Vue d’ensemble](docs/screenshots/overview.jpg)](docs/screenshots/overview.jpg) | [![Recherche historique](docs/screenshots/historical-search.jpg)](docs/screenshots/historical-search.jpg) |
| **Plan en anneaux** | **Plan en carte arborescente** |
| [![Plan en anneaux](docs/screenshots/outline-ring.jpg)](docs/screenshots/outline-ring.jpg) | [![Plan en carte arborescente](docs/screenshots/outline-treemap.jpg)](docs/screenshots/outline-treemap.jpg) |
| **Comparaison de versions** | **Évaluations** |
| [![Comparaison de versions](docs/screenshots/version-comparison.jpg)](docs/screenshots/version-comparison.jpg) | [![Évaluations](docs/screenshots/benchmark.jpg)](docs/screenshots/benchmark.jpg) |

## Pourquoi DeltaRAG ?

| Capacité | RAG statique | GraphRAG / LightRAG | **DeltaRAG** |
| :--- | :--- | :--- | :--- |
| **Coût LLM d'indexation** | Faible / Nul | Élevé (extraction d'entités/relations à chaque mise à jour) | **0 jeton LLM** (mise en page déterministe + diff par hachage) |
| **Mises à jour incrémentales** | Ré-indexation & ré-embedding complets | Reconstruction totale / partielle du graphe | **93,33 % de réutilisation exacte des fragments** (saut de page Stage-0 + BLAKE3) |
| **Rappel de clauses obsolètes / supprimées** | Fragments fantômes fréquents | Entités orphelines dans le graphe | **0 % de rappel fantôme** (bascule atomique bi-temporelle à 3 partitions) |
| **Graphiques, tableaux & visuels PDF** | OCR avec perte / légendage VLM | Centré sur le texte | **Embeddings visuels sans OCR** (`visual_region` + CAS) |
| **Audit historique & voyage temporel** | Non pris en charge | Limité | **Point-in-Time (`at_time`)** & **Diff inter-versions** |
| **Contrôle d'accès multi-tenant** | Surcouche externe nécessaire | Espace de travail unique | **Isolation des espaces & RBAC par espace intégrés** |

---

## Architecture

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

## Résultats des évaluations

Mesures de DeltaRAG sur des jeux de test publics. Seule la dernière colonne de scores utilise le reclassement. Les gains comparent PoTAS avec et sans reclassement sur les mêmes requêtes et candidats. Les intervalles utilisent un bootstrap apparié, groupé par page annotée pour ViDoRe. [rapport d’évaluation](benchmarks/BENCHMARK_REPORT.md#full-corpus-retrieval-paired-comparison)

### Jeux de données complets

| Jeu de données et taille du test | nDCG / Recall | BM25 | Dense | RRF | PoTAS | PoTAS avec reclassement | Gain apparié de nDCG (IC à 95 %, points de pourcentage) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| BEIR SciFact · 5,183 documents / 300 requêtes | nDCG@10 / Recall@10 | 67.28% / 78.97% | 75.08% / 87.47% | 73.58% / 88.19% | 76.27% / 89.30% | 78.41% / 89.97% | +2.14 [+0.39, +3.97] |
| BEIR NFCorpus · 3,633 documents / 323 requêtes | nDCG@10 / Recall@10 | 31.05% / 15.08% | 37.36% / 18.61% | 37.88% / 18.64% | 38.38% / 18.96% | 39.94% / 18.79% | +1.56 [+0.66, +2.49] |
| ViDoRe TAT-DQA · 277 pages / 1,663 requêtes (sans OCR) | nDCG@5 / Recall@5 | — | — | — | 55.51% / 68.13% | 72.55% / 79.49% | +17.04 [+14.99, +19.15] |

### Ablations sur des sous-ensembles

| Benchmark | Protocole | Métrique clé | Résultat mesuré |
| :--- | :--- | :--- | ---: |
| BEIR SciFact | Ensemble de négatifs difficiles issus de BM25, 142 documents / 30 requêtes, PoTAS + reclassement | NDCG@10 / Recall@10 | 89.71% / 99.33% |
| BEIR NFCorpus | Ensemble de négatifs difficiles issus de BM25, 233 documents / 30 requêtes, PoTAS + reclassement | NDCG@10 / Recall@10 | 47.19% / 11.16% |
| ViDoRe TAT-DQA | 50 pages / 50 requêtes, sans OCR, Fast, sans reclassement | NDCG@5 / Recall@5 | 78.43% / 88.00% |
| ViDoRe TAT-DQA | 50 pages / 50 requêtes, sans OCR, Visual Accurate + reclassement | NDCG@5 / Recall@5 | 89.52% / 92.00% |

Lors d'une révision simulée d'un document Markdown réunissant 40 résumés d’articles de SciFact, 56 fragments sur 60 ont évité un nouveau calcul d'embedding (93.33 %, dont 3 fragments déplacés). La révision a pris 695.2 ms et l'ingestion initiale 5,234.1 ms (rapport de 7.53×). L'indexation a fonctionné sans modèle génératif. Les services d'embedding hébergés peuvent être facturés.

---

## Fonctionnalités clés

- **Diff incrémental exact** : saut rapide de pages PDF Stage-0 combiné au hachage exact BLAKE3, au hachage perceptuel visuel et à l'alignement d'ancres inter-versions (`reused`, `shifted`, `inserted`, `expired`).
- **Isolation bi-temporelle à trois partitions** : séparation stricte entre `chunks_active` (actif), `chunks_staged` (dates d'effet futures programmées) et `chunks_history` (versions archivées), prenant en charge les modes `latest`, `point_in_time` et `timeline_diff`.
- **Multimodal natif & multi-fournisseurs** : prise en charge native d'**Alibaba Cloud Bailian (DashScope)**, **Local vLLM** et des **API compatibles OpenAI** (avec sélection multi-modèles de chat et stockage chiffré des clés API).
- **Atelier DeltaRAG Studio** :
  - **Chat IA** : conversation agentique en streaming avec traces d'appels d'outils, blocs de raisonnement repliables, sélecteur multi-modèles, rendu média Markdown en ligne et citations cliquables ouvrant le panneau latéral.
  - **Explorateur de structure interactif (`/tree`)** : vues **Treemap** proportionnelle imbriquée et **Sunburst** concentrique pour la composition des collections, la densité visuelle et les diffs à 4 états.
  - **Atelier Diff (`/diff/:lineageId`)** : chronologie interactive des fragments avec flux delta animés, curseur temporel et comparaison côte à côte des régions visuelles.
  - **Playground de recherche (`/playground`)** : rappel multi-canal en direct et décomposition empilée des scores entre Vecteur Texte, Multimodal Visuel et BM25.
- **RBAC multi-tenant & gestion de profil** : isolation logique des collections et conversations par espace de travail, rôles spécifiques par espace (`admin` / `member` / `viewer` / `pending`), routes de paramètres protégées par rôle, gestion directe des membres et profil personnel (`/settings/profile`).
- **Écosystème MCP** : serveur MCP intégré à 10 outils (`list_collections`, `list_files`, `search_latest`, `routed_search`, `time_travel_search`, `compare_versions`, `browse_doc_tree`, `upsert_document`, `delete_document`, `web_fetch`) avec configuration en un clic pour **Grok Build**, **Claude Desktop**, **Claude Code**, **VS Code**, **Windsurf** et **Codex CLI**, plus agrégation de serveurs MCP externes et Skills personnalisés.

---

## Démarrage rapide

### Démarrer sur cette machine

```sh
pip install deltarag
deltarag
```

Le service écoute sur `http://127.0.0.1:8000` et enregistre SQLite dans `~/.deltarag`. Un fichier `deltarag.yaml` dans le répertoire courant, ou une variable `DELTARAG_*` déjà définie, conserve son propre stockage et son port. Studio est servi lorsque le paquet contient l’interface construite, ou lorsque `frontend/dist` est présent. La même wheel est jointe à la [version GitHub v0.3.8](https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.3.8).

### Ligne de commande

`deltarag` est la commande du paquet et utilise la même version que le service. Chaque commande accepte `--json` et `--quiet`.

```sh
deltarag kb create notes
deltarag sync ./docs --kb notes
deltarag search "lease timeout" --kb notes
deltarag doc history docs/lease.md --kb notes
deltarag version
deltarag mcp --print-config
```

`sync` laisse les fichiers en place et utilise le chemin relatif comme identifiant. Si les octets correspondent au condensé source enregistré, aucune nouvelle version n’est créée. `sync --pull` réécrit les fichiers texte et n’écrase pas un fichier local qui a aussi changé. Si les deux côtés ont changé, la commande se termine avec le code 3 et n’envoie rien. `--prune` exige `--yes`.

Connexion au cloud officiel, ou une invocation vers un serveur auto-hébergé :

```sh
deltarag login
deltarag --host https://rag.example.com login
deltarag context create team --host https://rag.example.com
deltarag context use team
deltarag kb list
deltarag logout
```

`login` sans `--host` utilise `https://app.deltarag.org`. `--host` doit être en HTTPS, sauf pour `127.0.0.1`, `localhost` et `::1`. Le navigateur ne s’ouvre que dans un terminal interactif. Sinon, passer `--api-key` ou définir `DELTARAG_API_KEY`. La clé va dans le trousseau du système, ou dans un fichier de mode `0600` sous `~/.deltarag/credentials/` si le trousseau est indisponible. Elle n’est pas écrite dans `contexts.json`. La connexion ne change pas le contexte courant.

`deltarag serve --port 8080` est le même Studio local qu’un `deltarag` sans argument, sur le port choisi. `--host` fixe l’adresse d’écoute. `deltarag mcp` parle à la bibliothèque locale même après une connexion distante. `deltarag eval CORPUS QUESTIONS` écrit `./deltarag-eval.json`. Les écritures distantes exigent le même majeur.mineur. `--allow-version-skew` passe outre cette vérification.

| Code de sortie | Sens |
| ---: | :--- |
| 0 | Succès |
| 1 | Argument invalide |
| 2 | Introuvable |
| 3 | Conflit |
| 4 | Non authentifié |
| 5 | Interdit |
| 6 | Serveur injoignable |
| 7 | Résultat partiel |
| 8 | Version de serveur incompatible |

### Mode léger en une commande

Un seul conteneur Docker sert Studio et l’API. SQLite et les pièces jointes sont stockés dans `./data/lite` par défaut.

Sous Linux, installez Docker Engine et le plug-in Docker Compose, puis exécutez la commande à la racine du dépôt. [Guide d’installation de Docker](https://docs.docker.com/compose/install/)

**Démarrage sans clonage (Docker)**

```sh
docker run -d --name deltarag -p 18080:8080 -v deltarag_data:/app/data ghcr.io/deltarag-studio/deltarag:latest
```

**Assistant interactif / Compose (Linux, macOS, WSL)**

```sh
sh scripts/deploy.sh --wizard
```

**Windows PowerShell**

```powershell
.\scripts\deploy.ps1 -Full -Components postgres
```

Ouvrez `http://127.0.0.1:18080` et utilisez `.bootstrap-token` du dossier de données pour créer le premier administrateur. Les ports hôtes Docker utilisent par défaut une plage sans conflit `+10000` (Studio `18080`, ParadeDB `15432`, Qdrant `16333`/`16334`, Redis `16379`, RustFS `19000`/`19001`, vLLM `18001`–`18003`, Ollama `21434`, services internes liés à `127.0.0.1`). Deux exemples multiversions sont disponibles hors ligne. Les quatre jeux BEIR/HotpotQA sont téléchargés depuis le tag GitHub correspondant au premier import, puis mis en cache.

### Mettre à jour, sauvegarder ou activer la mise à jour auto

`scripts/deploy.sh` et `scripts/deploy.ps1` couvrent **Lite (`--lite`), Full (`--full`), Demo (`--demo`), Demo sur Full (`--demo-full`) et Lite vers Full**, avec `--full --components postgres`, `--ollama`, `--proxy caddy|nginx --domain`, `--backup`, `--restore` et `--uninstall` (qui préserve les données par défaut) :

```bash
sh scripts/deploy.sh --upgrade --version latest
sh scripts/deploy.sh --full --components postgres
sh scripts/deploy.sh --full --domain rag.example.com --proxy caddy
sh scripts/deploy.sh --lite --ollama
sh scripts/deploy.sh --lite --backup

# Mise à jour automatique toutes les 60 min (sauvegarde préalable, rollback auto et coupe-circuit après 3 échecs)
sh scripts/deploy.sh --auto-update
# Facultatif : récupérer origin/main et le fusionner dans cette copie, sur le même calendrier
sh scripts/deploy.sh --auto-update --auto-sync
sh scripts/deploy.sh --auto-sync
sh scripts/deploy.sh --auto-update-status
sh scripts/deploy.sh --auto-update-disable
```

Sans `--version` (ou avec `--latest`), l’image `latest` est utilisée. La mise à jour automatique s’adapte à l’OS — macOS (`launchd`), Linux (`systemd --user` / `crontab`) et Windows PowerShell (`.\scripts\deploy.ps1 -AutoUpdate`). Utilisez `--plan` pour prévisualiser. `--auto-sync` récupère `origin/main` et le fusionne dans cette copie. Un arbre modifié, un HEAD détaché ou un conflit de fusion est laissé tel quel. `data/lite`, `data/dev`, `data/demo`, `data/demo-production` et `data/demo-full` sont ignorés par Git, afin que les bases, sauvegardes et clés d’un déploiement en cours ne comptent pas comme des modifications non validées.

En mode Full, ajoutez `docling` aux composants pour démarrer le sidecar officiel Docling Serve, uniquement sur le réseau Compose. L’image de l’application reste l’image standard. [Commandes](README.md#upgrade-auto-update-or-extend-a-deployment).

### Mode Démo en Ligne (coût API nul, bac à sable en 1 clic)

Avec `DELTARAG_DEMO_MODE=true`, l’onglet **Démo** est sélectionné par défaut à côté de la connexion et de l’inscription. Un clic ouvre le bac à sable en lecture seule avec son propre stockage, ses modèles simulés et ses données d’exemple. Les comptes ordinaires utilisent les données, les modèles et les règles d’inscription du déploiement.

```sh
./scripts/deploy.sh --demo

# Entrée démo à côté d’un déploiement Full (PostgreSQL/Qdrant/RustFS/Redis + bac à sable SQLite)
./scripts/deploy.sh --demo-full

./scripts/deploy.sh --demo --proxy caddy --domain demo.example.com
./scripts/deploy.sh --demo --proxy nginx
```

`--demo` est le bac à sable Lite en un seul conteneur. `--demo-full` laisse les comptes réels sur PostgreSQL/ParadeDB, Qdrant, RustFS et Redis et ajoute le même bac à sable à côté : le choix lorsque la production a déjà besoin des services d’entreprise. `deploy.ps1 -Demo` ne couvre que le bac à sable Lite.

Capturez un instantané de référence et planifiez les réinitialisations avec `./scripts/demo_reset.sh --snapshot` et `--reset`. [Guide du mode démo](docs/ONLINE_DEMO_MODE.md)


Les versions récentes (v0.2.5–v0.2.8) ajoutent les paramètres à trois portées, le mode démo en ligne, l’estimation multi-devises `/usage`, la visualisation SSE `/benchmark`, la recherche routée `routed_search`, la file asynchrone `ingest_jobs`, PostgreSQL RLS optionnel (19 tables), Jina AI & Bailian Chine/International, l’interface en 6 langues avec écrans squelettes et visualisation de base de données, le verrouillage optimiste CAS pour RBAC, les migrations versionnées et les options **Paramètres → Lab**. Rapports d’évaluation dynamique : [Exp 3](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md), [Exp 5](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md), [Exp 6](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md). [Documentation du déploiement et de l’API](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md)

### 1. Développement local (sans Docker)

Utilise par défaut SQLite (BM25 + scan vectoriel en mémoire) + CAS local + embedder mock afin d'explorer immédiatement sans service externe, puis basculez vers Bailian / vLLM / OpenAI directement dans **Paramètres → Modèles**.

Avec `uv`, Node.js, `pnpm` et `curl`, démarrez les deux serveurs de développement depuis la racine du projet sur macOS, Linux ou WSL.

```bash
./scripts/dev.sh
```

Ouvrez `http://127.0.0.1:5173/login`, créez le compte administrateur initial, puis importez les six jeux publics depuis **Jeux de données d'exemple** : BEIR SciFact, NFCorpus, FiQA-2018, HotpotQA, ViDoRe TAT-DQA et NIST FIPS 203. Préparez-les avec `uv run python benchmarks/prepare_studio_samples.py`.

### 2. Pile de production (Docker Compose)

Le service `app` construit Studio et le sert sur la même origine que FastAPI. La pile par défaut est ParadeDB. Le profil `enterprise` ajoute Qdrant, Redis et RustFS. Ne lancez pas un second `deltarag-api` pendant que Compose sert déjà l'API.

Le verrou d’écriture d’un même document est un bail en base. PostgreSQL peut exécuter plusieurs workers API. Les poussées Git d’une collection restent locales au processus et doivent viser un seul worker. SQLite Lite reste un seul écrivain par fichier de base. L’import GitHub est généralement disponible. Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark et Confluence Cloud sont en bêta : réponses limitées à 8 Mo, interrogation toutes les 5 minutes, la suppression à la source conserve la copie importée et son historique. WeChat iLink est en Preview. Les réglages d’analyse peuvent utiliser Docling, PyMuPDF, un conteneur MinerU ou le cloud officiel MinerU `https://mineru.net/api/v4`. La clé d’API du cloud est enregistrée dans les réglages et n’est plus affichée.

```bash
export DELTARAG_BOOTSTRAP_TOKEN='replace-with-your-private-token'
docker compose up -d --build --wait
```

Ouvrez `http://127.0.0.1:18080`. Saisissez le jeton lors de la création du premier administrateur.

Pour une version publiée, extrayez `deltarag-compose-vX.Y.Z.tar.gz` puis :

```bash
DELTARAG_BOOTSTRAP_TOKEN='<your-first-admin-token>' docker compose -f docker-compose.yml -f compose.ghcr.yml up -d --wait --pull always
```

Initialisation interactive :

```bash
uv run deltarag-setup
uv run deltarag-setup --yes --profile enterprise --start
```

### 3. Serveur MCP

```bash
# Transport Stdio (Grok Build, Claude Desktop, Windsurf, Cline)
uv run deltarag-mcp

# Transport Streamable HTTP
uv run deltarag-mcp --transport streamable-http --port 8001
```

---

## Configuration

DeltaRAG charge `deltarag.yaml` (si présent) et prend en charge les surcharges chiffrées gérées depuis l'interface dans `system_settings`. Variables d'environnement principales :

| Variable | Description |
| :--- | :--- |
| `DASHSCOPE_API_KEY` | Clé API Alibaba Cloud Bailian (DashScope) pour `qwen3-vl-*` et modèles de chat |
| `DELTARAG_ADMIN_TOKEN` | Jeton Bearer administrateur statique optionnel pour l'accès headless à l'API des paramètres |
| `DELTARAG_MASTER_KEY` | Clé maître Fernet optionnelle pour chiffrer les secrets fournisseurs stockés |
| `TAVILY_API_KEY` / `EXA_API_KEY` / `DEEPSEEK_API_KEY` | Clés optionnelles de recherche web pour le Chat IA, dont DeepSeek Search |

Consultez [deltarag.example.yaml](deltarag.example.yaml) pour le schéma complet.

### Instantanés de la configuration de la plateforme

Après connexion, les administrateurs de plateforme peuvent exporter la configuration actuelle au format JSON dans **Paramètres → À propos**. L’instantané exclut les identifiants et les données des espaces de travail. Un aperçu affiche les anciennes et les nouvelles valeurs avant la confirmation. L’importation prend en charge les réglages du Lab, de la recherche et de l’analyse des documents, ainsi que certains paramètres des modèles déjà configurés. L’aperçu indique les ressources et les réglages de déploiement et d’identité à configurer manuellement. Les identifiants de la plateforme cible sont conservés.

---

## Structure du projet

```text
DeltaRAG/
├── src/deltarag/
│   ├── auth.py               # RBAC multi-tenant, sessions, profil & propriété des espaces
│   ├── config.py             # Modèles de configuration Pydantic & chargeur YAML
│   ├── models.py             # Schémas API & domaine
│   ├── engine/               # Delta diff, recherche, sémantique TOC, moteur de chat, données d'exemple
│   ├── interfaces/           # API REST/SSE FastAPI & serveur FastMCP
│   ├── parsers/              # Stage-0 page skip, Docling, PyMuPDF et MinerU distant
│   ├── cli/                  # commande deltarag : bibliothèque locale, client distant, sync et eval
│   ├── providers/            # Fournisseurs DashScope, vLLM, compatibles OpenAI & mock
│   └── storage/              # Adaptateurs SQLite, PostgreSQL/pgvector, CAS, Qdrant/Redis/S3
├── frontend/                 # Interface Studio React 19 + Vite + TypeScript + Tailwind CSS v4
├── benchmarks/               # Harnais d'évaluation officiels BEIR, ViDoRe & Stage-0
├── tests/                    # Suite pytest automatisée (core, algorithmes, RBAC, chat, MCP)
├── docs/                     # Notes d'architecture, énoncé du problème & feuilles de route d'audit
├── CHANGELOG.md              # Historique des versions (Keep a Changelog + SemVer)
└── docker-compose.yml        # Pile d'infrastructure de production
```

---

## Tests & Qualité

```bash
# Tests unitaires et d'intégration backend
uv run pytest -q tests/

# Lint backend
uv run ruff check src/ tests/

# Vérification de types et build de production frontend
pnpm --dir frontend typecheck && pnpm --dir frontend build
```

---

## Feuille de route

DeltaRAG est en phase de consolidation. Les axes de recherche ci-dessous restent des affirmations vérifiables. La surface produit n'est plus entièrement gelée : le paquet Python officiel décrit dans [docs/design/deltarag-python-package.md](docs/design/deltarag-python-package.md) est livré en **v0.3.6**. Les autres changements produit restent limités aux corrections de défauts et à ce dont une expérience a besoin.

| Axe | Prochain jalon | Pourquoi c'est important |
| :--- | :--- | :--- |
| **Frontière de coût** | Cartographier le ratio coût incrémental/reconstruction selon la fraction modifiée × la dérive de mise en page, et indiquer où l'incrémental perd | Exp 7A montre déjà une perte de 1,6× sur un manuel fortement remis en page ; le résultat est la frontière, pas la moyenne |
| **Identité vs emplacement** | Rapporter ensemble le taux de réutilisation et la dérive des citations sur une partition tenue à l'écart | La dérive de 96,44 % est la thèse, et elle exige un chiffre qui n'a jamais servi au réglage |
| **LivingDocBench** | Exécuter le benchmark sans DeltaRAG installé, contre au moins deux systèmes externes | Un benchmark contre lequel l'implémentation de référence ne peut pas régler ses paramètres |
| **Baselines** | Promouvoir la reconstruction complète naïve et un pipeline incrémental hachage/CDC au rang de comparateurs de premier plan | Ne comparer qu'à des piles de graphe coûteuses surestime la contribution |
| **Paquet Python** | Fait en v0.3.6 : `pip install deltarag`, un seul moteur pour l'usage local et distant, avec CLI, synchronisation de répertoire, connexion par navigateur, MCP, Studio local et `deltarag eval`. Fait en v0.3.7 : `deltarag login --device`, et `sync --pull` d'un fichier original enregistré, y compris les binaires. Livré en v0.3.8 : un push Git importe chaque fichier pris en charge et refuse plus de 5000 fichiers, un échec d'ingestion est visible par le client, un texte identique ou un changement de fins de ligne ne crée pas de version, un commit non confirmé sort avec le code 7, un lien qui sort du répertoire est refusé, `deltarag eval` refuse le répertoire DeltaRAG, `deltarag doctor` signale la configuration, la sauvegarde et le fichier d'identifiants, et les notes de version indiquent la taille des paquets. Encore ouvert : trousseau et chemins Windows. Conception : [deltarag-python-package.md](docs/design/deltarag-python-package.md) | Un ordinateur portable et une instance hébergée partagent le même moteur de connaissances versionné. Git reste facultatif |
| **Produit** | Le paquet ci-dessus est livré en v0.3.6. Les autres changements de surface restent les corrections de défauts et le bac à sable de démonstration | Les fonctions sans lien avec les affirmations de recherche ci-dessus restent exclues |

Tant qu'un axe de recherche n'a pas produit de résultat vérifiable, restent hors périmètre : les nouveaux connecteurs, l'authentification au-delà du flux CLI du document de conception, les cibles de déploiement supplémentaires, et toute fonction de recherche qui ne se rattache à aucun axe. Le paquet Python est livré en v0.3.6. La connexion par code d'appareil et le pull des octets d'origine sont livrés en v0.3.7. Les vérifications Git, de synchronisation et de doctor de la v0.3.8 figurent dans la ligne du paquet Python. Les identifiants et chemins Windows restent à vérifier. Les quatre axes de recherche restent ouverts.

Tous les résultats, y compris négatifs, sont indexés dans [docs/ALPHA_AUDIT_AND_ROADMAP.md](docs/ALPHA_AUDIT_AND_ROADMAP.md), avec le protocole, les fichiers de preuve et les limites de chaque chiffre.

---

## Journal des modifications & Licence

- L'historique des versions est maintenu dans [CHANGELOG.md](CHANGELOG.md) selon [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) et [Semantic Versioning](https://semver.org/).
- Distribué sous licence [Apache License 2.0](pyproject.toml).
