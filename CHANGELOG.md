# Changelog

All notable changes to **DeltaRAG** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.6] - 2026-12-07

### Added

- **Research-backed RAG engine optimizations (from Exp 3, Exp 6, and LivingDocBench).**
  - **CJK-aware FastCDC Gear masks** ([src/deltarag/engine/hasher.py](src/deltarag/engine/hasher.py)): Added lightweight CJK density detection in `fastcdc_split_cjk_safe` using denser Gear masks (`7/1`) for CJK-dominant blocks while preserving English behavior bit-for-bit (`14,552/14,552` SciFact chunks identical). Raised Chinese technical document head/mid/tail edit exact reuse from `34.92% / 48.41% / 87.14%` to **`97.06% / 94.23% / 97.06%`** (median chunk length `1,593 → 929` chars).
  - **Churn-aware Qdrant segment compaction thresholds** ([src/deltarag/config.py](src/deltarag/config.py), [src/deltarag/storage/adapters.py](src/deltarag/storage/adapters.py), [src/deltarag/storage/qdrant_projection.py](src/deltarag/storage/qdrant_projection.py)): Added `qdrant_deleted_threshold` (default `0.1`, env `DELTARAG_QDRANT_DELETED_THRESHOLD`) and `qdrant_vacuum_min_vector_number` (default `256`, env `DELTARAG_QDRANT_VACUUM_MIN_VECTOR_NUMBER`), applied on collection creation and reconciled idempotently via `PATCH /collections/{col}` to prevent lazy-delete tombstone buildup under high bi-temporal churn ([tests/test_qdrant_optimizers.py](tests/test_qdrant_optimizers.py)).
  - **Engine regression suites** ([tests/test_exp6_engine_regressions.py](tests/test_exp6_engine_regressions.py), [tests/test_qdrant_optimizers.py](tests/test_qdrant_optimizers.py)): Added deterministic regression coverage for CJK FastCDC reuse, duplicate-template CSR parity, cross-page vector reuse with fresh citation metadata, and Qdrant optimizer reconciliation.
- **Online Demo Mode (`DELTARAG_DEMO_MODE=true`).** Added a zero-API-cost, public-safe sandbox built on Lite (SQLite + local CAS) and Mock multimodal models ([src/deltarag/engine/demo_mode.py](src/deltarag/engine/demo_mode.py), [docs/ONLINE_DEMO_MODE.md](docs/ONLINE_DEMO_MODE.md)):
  - **Hard-pinned zero-cost sandbox:** `enforce_demo_config()` overrides environment variables and persisted runtime settings to lock `embedding=mock`, `reranker=mock`, `llm=none`, `web_search=none`, `web_fetch=none`, `profiles=[]`, `mcp_stdio_enabled=false`, `allow_local_provider_urls=false`, and `allow_open_signup=false`.
  - **Automatic multi-version seeding:** Startup idempotently initializes RBAC and seeds four knowledge bases with realistic multi-month `valid_from` spacing for human-friendly time-travel testing — `default` (DeltaCloud SLA `v1→v2`, Privacy Policy `v1→v3`, Q3 multimodal benchmark chart & shifted topology `v1→v2`), `finance-reports` (Q2→Q3 reports, visual revenue charts, and scheduled `+30d` Q4 guidance in `chunks_staged`), `operations-50p-pdf` (50→52 page PDF across 5 revisions with Stage-0 page-skip, reflow, deletion, and scheduled v5), and optional `official-samples` (BEIR) — plus an immutable showcase conversation with tool traces and a pre-computed `deltarag_core` BEIR benchmark run.
  - **1-click viewer entry & Studio UX:** Added `POST /api/v1/auth/demo-login` (with bounded session pruning and per-IP sliding-window `DemoRateLimiter`), a 1-click live demo card on `/login`, a top demo banner with scenario quick-jumps, read-only guards on `/settings/profile` and the pinned showcase chat, demo-aware zero-LLM retrieval chat formatting with clickable document citations and visual thumbnails, and viewer access to `deltarag_core` benchmarks.
  - **Public deployment & reset tooling:** Added [docker-compose.demo.yml](docker-compose.demo.yml) with optional `caddy` ([deploy/demo/Caddyfile](deploy/demo/Caddyfile)) and `nginx` ([deploy/demo/nginx.conf](deploy/demo/nginx.conf)) rate-limiting reverse proxies, plus atomic snapshot/restore reset script [scripts/demo_reset.sh](scripts/demo_reset.sh).
- **Universal deployment launcher upgrades & cross-OS auto-update.** Extended [scripts/deploy.sh](scripts/deploy.sh) and [scripts/deploy.ps1](scripts/deploy.ps1) across Lite, Full, Demo, and Lite-to-Full deployments:
  - Added `--demo`, `--proxy <caddy|nginx>`, and `--domain <host>` (automatically enabling `DELTARAG_COOKIE_SECURE=true` for public HTTPS domains).
  - Added `--latest` (`--upgrade --version latest`) and `.deployment-version` tracking across all deployment modes.
  - Added background auto-update (`--auto-update`, `--auto-update-status`, `--auto-update-disable`, `--auto-update-once`, `--interval <min>` defaulting to `5` minutes, `--scheduler`) polling GitHub Releases (zero-quota redirect probe with REST API fallback), strictly validating tags, guarding concurrent ticks with an atomic PID lock, generating a self-contained `.autoupdate-runner.sh` wrapper, adapting to **macOS `launchd`**, **Linux `systemd --user` timer / `crontab`**, and **Windows Task Scheduler** (`-AutoUpdate` in `deploy.ps1`), and requiring explicit interactive user confirmation (`--yes` for non-interactive automation).
- **PDF heading-context guard.** Added [src/deltarag/parsers/pdf_heading_context.py](src/deltarag/parsers/pdf_heading_context.py) and unit tests ([tests/test_pdf_heading_context.py](tests/test_pdf_heading_context.py)) to detect when skipped PDF pages would inherit stale parent headings or omit heading context for dirty pages, triggering a safe full-layout fallback while reusing the already-computed new page fingerprints.
- **Usage cost estimation, pricing catalog & multi-currency analytics (`/usage`).** Added per-model and per-source cost estimation backed by `models.dev` (`cost.input`/`cost.output`), OpenRouter (`pricing.prompt`/`pricing.completion`), curated built-in vendor list prices (DashScope, DeepSeek, OpenAI, Anthropic, Gemini, Zhipu, Moonshot, Voyage, Jina, Cohere), and zero-cost local provider detection (`vllm`, `ollama`, `mock`) in [src/deltarag/engine/pricing.py](src/deltarag/engine/pricing.py), [src/deltarag/model_catalog.py](src/deltarag/model_catalog.py), and [src/deltarag/engine/usage.py](src/deltarag/engine/usage.py):
  - Added cached live FX conversion across 11 mainstream currencies (`CNY`, `USD`, `EUR`, `GBP`, `JPY`, `HKD`, `TWD`, `SGD`, `KRW`, `CAD`, `AUD`) with offline/demo reference fallbacks and exchange-rate badge.
  - Added an Estimated Cost KPI card, Cost metric mode on the interactive daily timeline chart, Cost/Token toggles on Source and Model breakdown cards, a dedicated Model Cost & Unit Pricing Matrix ([frontend/src/components/usage/ModelPricingCard.tsx](frontend/src/components/usage/ModelPricingCard.tsx)), a Cost column on the member attribution table, and bounded max-height/max-width scroll containers across every `/usage` card.
- **Anti-black-box live RAG pipeline visualizer on `/benchmark`.** Added real-time SSE streaming (`GET /api/v1/benchmark/runs/{run_id}/stream`), per-stage indexing/retrieval telemetry (`parse_ms`, `diff_ms`, `embed_ms`, `tree_prior_ms`, `recall_ms`, `rerank_ms`, `fused_candidates`, candidate `rrf` & text snippets), and an interactive visual pipeline inspector ([src/deltarag/engine/benchmark.py](src/deltarag/engine/benchmark.py), [src/deltarag/interfaces/routers/benchmark.py](src/deltarag/interfaces/routers/benchmark.py), [frontend/src/hooks/useBenchmarkStream.ts](frontend/src/hooks/useBenchmarkStream.ts), [frontend/src/components/benchmark/RagPipelineVisualizer.tsx](frontend/src/components/benchmark/RagPipelineVisualizer.tsx)) featuring live 4-stage indexing & 5-stage retrieval flow diagrams, millisecond waterfall bars, clickable per-query quality sparklines, auto-replay stepping, candidate multi-signal score decomposition, missed-doc highlighting, and filterable trace inspection.
- **Demo mode & deploy regression tests.** Added [tests/test_demo_mode.py](tests/test_demo_mode.py), [tests/test_usage_pricing_and_overview_reuse.py](tests/test_usage_pricing_and_overview_reuse.py), [frontend/src/lib/currency.test.ts](frontend/src/lib/currency.test.ts), and expanded [frontend/src/stores/authStore.test.ts](frontend/src/stores/authStore.test.ts) covering zero-cost config pinning, 50-page PDF seeding, historical time-travel, visual blob ACLs, rate limiting, mutation/admin-token lockouts, MCP path sanitization, `deploy.sh` planning/consent/up-to-date checks, usage pricing/FX conversion, and collection-wide reuse aggregation.
- **Promotional & showcase assets.** Added bilingual poster templates, capture scripts, and animated promo video renderer under `promo/`.

### Changed

- **Pareto-optimal default rerank candidate budget (`top_n_candidates: 12 → 8`).** Unified `DEFAULT_RERANK_CANDIDATES = 8` across [src/deltarag/config.py](src/deltarag/config.py), [src/deltarag/models.py](src/deltarag/models.py), [src/deltarag/engine/retrieval.py](src/deltarag/engine/retrieval.py), [src/deltarag/engine/service.py](src/deltarag/engine/service.py), [deltarag.example.yaml](deltarag.example.yaml), and Studio settings forms based on Exp 3 Pareto sweep results (~30% lower cross-modal rerank cost at `¥2.53/1k` vs `¥3.59/1k`, lower Docling P95 latency `1,855 ms` vs `2,766 ms`, and higher region Hit@4 `69.44%` vs `68.06%`). Explicit user-configured values remain fully respected.
- **All seven localized READMEs.** Updated `README.md`, `README.zh-CN.md`, `README.zh-TW.md`, `README.ja.md`, `README.de.md`, `README.es.md`, and `README.fr.md` to use `--upgrade --version latest` (replacing `v0.2.4`) and document Online Demo Mode (`--demo`, `--proxy caddy|nginx`, `demo_reset.sh`) and 5-minute cross-OS auto-update (`--auto-update`).
- **Single update modal without confetti & About copy cleanup (`/settings/about`).** Removed the bottom-right update toast from [frontend/src/hooks/useUpdateWatcher.tsx](frontend/src/hooks/useUpdateWatcher.tsx) and removed `ConfettiBurst` from [frontend/src/components/release/WhatsNewDialog.tsx](frontend/src/components/release/WhatsNewDialog.tsx) so the `"v{version}更新了这些内容"` release-notes dialog (without confetti) is the sole update popup; updated `/settings/about` auto-check copy in [frontend/src/i18n/messages.ts](frontend/src/i18n/messages.ts).
- **Knowledge base card action layout (`/kb`).** Moved Manage (`Settings2`) and Delete (`Trash2`) buttons on [frontend/src/components/kb/KnowledgeBaseCard.tsx](frontend/src/components/kb/KnowledgeBaseCard.tsx) to the top-right header row of each card for cleaner visual balance.
- **Login footer decluttering & Lab settings alignment (`/login`, `/settings/lab`).** Removed redundant brand/tagline/license text from the `/login` bottom bars in [frontend/src/pages/LandingPage.tsx](frontend/src/pages/LandingPage.tsx) (keeping a centered Benchmark Report link on the left and `Terms · Privacy` on the right), and refactored [frontend/src/components/settings/LabTab.tsx](frontend/src/components/settings/LabTab.tsx) into the standard flat divided-section layout used by sibling settings pages while replacing browser-only claims in [frontend/src/i18n/messages.ts](frontend/src/i18n/messages.ts) with explicit per-toggle scope badges (ready for workspace and platform-wide experiments).
- **Demo mode security hardening across routers.** Locked registration, profile/password/avatar mutations, global/scoped settings, provider key pool, external MCP, `web_fetch`, IM channels, OAuth/Passkey/SMTP flows, public conversation sharing, editor AI assist, API key minting, `activate-staged`, and host MCP harness installation (`mcp-install`) with `403` in demo mode; sanitized host filesystem paths in `GET /api/v1/system/mcp-config` and capped demo chat message length, turns, and multimodal query image uploads.

### Fixed

- **Non-deterministic CSR index ordering on duplicate template lines.** Sorted CSR intersection row indices (`inter_blk.sort_indices()`) and added deterministic index tie-breakers in Stage A SPLIT/MERGE candidate sorting in [src/deltarag/engine/diff_engine.py](src/deltarag/engine/diff_engine.py), raising real NIST FIPS 203 node agreement vs naive pairwise matching from `92.97%` to **`100.00%`** (edge F1 `0.9326 → 1.0000`) and `N = 500` diff edges from `2 → 0`.
- **Stale bounding-box inheritance on cross-page exact reuse.** Fixed [src/deltarag/engine/diff_engine.py](src/deltarag/engine/diff_engine.py) carrying over an old chunk's `bbox` when a reused exact-content chunk in the new revision has `bbox=None`, ensuring exact content vectors remain 100% reused (`0` text re-embeds) while citation `page_num`, `bbox`, `section_path`, and `reading_order` strictly reflect the new revision ([tests/test_pdf_heading_context.py](tests/test_pdf_heading_context.py)).
- **Usage pricing contract test alignment.** Updated [tests/test_storage_contract.py](tests/test_storage_contract.py) to verify both legacy usage counters and the new pricing fields (`cost_usd`, `input_cost_usd`, `output_cost_usd`, `priced_tokens`, `unpriced_tokens`) plus `by_day` breakdown.
- **Stale hardcoded version badge on `/login`.** Replaced the hardcoded `v0.2` badges on desktop and mobile headers in [frontend/src/pages/LandingPage.tsx](frontend/src/pages/LandingPage.tsx) with `v{APP_VERSION}` from [frontend/src/components/settings/aboutContent.ts](frontend/src/components/settings/aboutContent.ts) so `/login` stays synchronized with `/settings/about`.
- **Overview average incremental reuse ratio showing `—` (`/overview`).** Fixed two root causes where `/overview` only inspected the 15 most recent commits (missing older `v2+` incremental revisions) and ignored cross-document embedding-cache reuse on `v1` commits: added collection-wide reuse aggregation (`avg_reuse_ratio`, `incremental_commits`, `total_commits`, `reuse_scope`) to `CollectionInfo` in [src/deltarag/storage/base.py](src/deltarag/storage/base.py), [src/deltarag/storage/sqlite.py](src/deltarag/storage/sqlite.py), [src/deltarag/storage/postgres.py](src/deltarag/storage/postgres.py), and [frontend/src/pages/OverviewPage.tsx](frontend/src/pages/OverviewPage.tsx).
- **Stale parent headings & duplicate fingerprint scans on PDF fallback.** Fixed skipped PDF pages retaining stale parent section paths (e.g., old arXiv headers) in [src/deltarag/parsers/docling_parser.py](src/deltarag/parsers/docling_parser.py), and reused same-write page fingerprints on fallback so ColPali fallback parse median latency dropped from `2,972.3 ms` to `2,338.6 ms` (`-21.3%`) with exact snapshot equivalence.

### Evaluation

- **Exp 3 formal end-to-end real-PDF multimodal retrieval.** Evaluated 9 frozen public PDFs (financial tables, architecture diagrams, UI screenshots), 216 blind-reviewed queries across 18 arms (`3,888` query runs per backend) using `dashscope/qwen3-vl-embedding` + `qwen3-vl-rerank` with `0` ingestion LLM tokens and vector Pareto plots ([docs/MULTIMODAL_E2E_PILOT_2026-12-06.md](docs/MULTIMODAL_E2E_PILOT_2026-12-06.md), [docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md](docs/MULTIMODAL_E2E_FORMAL_2026-12-06.md), `benchmarks/run_multimodal_e2e.py`).
  - **Docling 2.156.0** passed the primary region-vs-page gate: region citation Hit@4 `69.44%` vs `3.70%` (`+65.74pp [+50.46, +80.09]`), page Recall@4 `85.11%` vs `78.55%` (`+6.56pp [-0.31, +14.81]`), and page nDCG@4 `+5.90pp [+0.44, +11.82]` with Pareto sweet spot at `budget = 8` (`¥2.53 / 1k queries`, P95 `1,855 ms`).
  - **MinerU 2.7.6** improved region Hit@4 (`66.20%` vs `4.17%`, `+62.04pp`) and point-estimate page Recall@4 (`+4.40pp`) but missed the `-3pp` CI lower-bound guard (`-7.18pp`) due to fewer cropped financial-table regions (`135` vs Docling's `172`).
- **Exp 6 core engine ablations, 25K text-dilution visual reservation, and 100-round high-churn HNSW stress tests.** Completed full empirical evaluation with vector PDF figures and machine-readable archives ([docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md](docs/EXP6_ABLATION_AND_CHURN_2026-12-06.md), `benchmarks/evidence/exp6-ablation-churn-2026-12-06/`):
  - **Sub-A (`w/o FastCDC` & `w/o CSR`):** FastCDC achieved `99.48%` exact reuse on FIPS 203 head edits vs `4.38%` for sliding windows (with `34.5%` fewer SciFact chunks and `76.05%` Recall@10, zero retrieval loss); chunked CSR + connected-component Hungarian delivered `11.0×–118.4×` speedup across 5 real PDFs (`474.2 s → 5.5 s` / `86.0×` at `N = 4,000`) and `-63.8%` peak memory.
  - **Sub-B (High text dilution up to `25,000` real BEIR chunks / `151.4:1` text:visual ratio):** Proved Naive RRF relies heavily on visual slot reservation (`+5.09pp ~ +8.80pp` region Hit@4, 95% CI strictly `> 0`, rescuing `14–20` visual hits), whereas PoTAS per-modality calibration independently eliminates cross-modal suppression (outperforming RRF by `+13.89pp ~ +20.37pp` even at `0.66%` visual share).
  - **Sub-C (100-round high-churn PostgreSQL/Qdrant/SQLite & Exp 1 PG `10K` scale):** On real Docker PostgreSQL (`pgvector` HNSW) at 82.2% soft-deleted churn, single-table Post-Filter Recall@10 collapsed to `78.1%` with `58.0%` candidate starvation and `6.33×` index bloat (`77.74 MB`), while DeltaRAG three-partition isolation sustained `97.1%–99.1%` Recall@10, `0%` starvation, `0%` ghost/future leak, `100%` time-travel accuracy, and `1.13×` index size. On PG `0 → 10,000` background documents, fixed 50-page incremental revisions stayed nearly constant at `243.8–257.7 ms` P50 (`4.86 ops/s` mixed concurrent load, `0` errors / `0` ghosts).
- **LivingDocBench NIST FIPS 203–205 public revisions.** Extended Stage-0 benchmarks to three official NIST draft→final PDF pairs (`914/914` strict assertions passed over 3 repeats; [docs/LIVINGDOCBENCH_NIST_PILOT_2026-12-06.md](docs/LIVINGDOCBENCH_NIST_PILOT_2026-12-06.md)). Embedding cache and chunk reuse reduced embedded items by `13.4%–16.8%` with exact snapshot equivalence; controlled local edits achieved `-51.2%` median latency via page skipping.
- **Cross-page exact reuse & PDF fallback cost.** Measured exact-text reuse and citation shifts on arXiv RAG Survey (`19.3%`) and ColPali (`82.9%`, `56/56` strict checks) and verified `-21.3%` fallback parse reduction ([docs/LIVINGDOCBENCH_CROSS_PAGE_REUSE_2026-12-06.md](docs/LIVINGDOCBENCH_CROSS_PAGE_REUSE_2026-12-06.md), [docs/LIVINGDOCBENCH_PDF_FALLBACK_COST_2026-12-06.md](docs/LIVINGDOCBENCH_PDF_FALLBACK_COST_2026-12-06.md)).
- **Real PDF parser comparison (Docling 2.156.0 vs MinerU 2.7.6).** Benchmarked full, incremental, and forced-fallback parsing on ColPali and 50-page controlled revisions (`21.18 s → 1.95 s` on Docling; `31.26 s → 4.69 s` on MinerU; [docs/LIVINGDOCBENCH_REAL_PDF_PARSERS_2026-12-06.md](docs/LIVINGDOCBENCH_REAL_PDF_PARSERS_2026-12-06.md)), documenting MinerU's 1-chunk drift on ColPali as an open verification item.

## [0.2.5] - 2026-12-06

### Added

- **Scoped settings for Models, MCP, and Skills.** Resources now carry `platform`, `workspace`, and `personal` ownership with policy enforcement, `If-Match` version-checked writes, effective-settings resolution, and per-scope defaults across `/api/v1/me/settings/*`, `/api/v1/workspaces/{id}/settings/*`, and `/api/v1/platform/settings/*`. See [settings RBAC design](docs/SETTINGS_RBAC_DESIGN.md).
- **Encrypted provider API key pool & rotation.** Platform administrators can manage multiple encrypted credentials per upstream endpoint/model (`/api/v1/platform/settings/provider-keys`) with automatic rotation and failover across DashScope, OpenAI-compatible, vLLM, and streaming chat requests.
- **Independent model purpose routing.** Configure dedicated models for conversation titles, follow-up suggestions, and editor writing assistance, backed by strict structured system prompts and fallback parsing.
- **GitHub Skills import.** Import skill definitions directly from public GitHub repository archives into the active settings scope.
- **Streamable HTTP MCP client & discovery refresh.** Added paginated Streamable HTTP `tools/list` discovery, automatic refresh of older empty tool catalogs, pinned public HTTPS transport for SSRF protection, and workspace-scoped MCP access checks.
- **Editor upgrades.** Added a collapsible document outline, a DeepSeek-style conversational AI writing sidebar with live selection counts and replace/insert/copy actions, inline collection-owned CAS image uploads with a caption dialog, and compact toolbar draft controls.
- **Full-corpus retrieval benchmarks & evidence.** Published paired full-split retrieval evaluations with 95% bootstrap confidence intervals across BEIR SciFact (`78.41%` nDCG@10, 5,183 docs / 300 queries), BEIR NFCorpus (`39.94%` nDCG@10, 3,633 docs / 323 queries), and ViDoRe TAT-DQA (`72.55%` nDCG@5, 277 pages / 1,663 queries), together with reproduction scripts and machine-readable artifacts in `benchmarks/evidence/full-retrieval-2026-12-06/`.
- **Platform Lab settings (`/settings/lab`).** Added a platform-scoped Lab tab (off by default) to opt into experimental UI previews such as the full-viewport straight-beam ASCII rainbow sign-in stage, alongside live repository star badges on Landing and About.
- **Lite-to-PostgreSQL migration & deploy upgrades.** Added `scripts/migrate_lite.py` and `docker-compose.transition.yml` to migrate a stopped Lite SQLite database into PostgreSQL, and expanded `scripts/deploy.sh` and the release workflow.

### Changed

- **Usage & Benchmark Studio pages.** Redesigned `/usage` with interactive SVG bar/area timelines, token/call switching, donut breakdowns, and workspace header scoping; aligned `/benchmark` with Studio components, `OptionSelect` pickers, dual baseline bars, and collapsible per-query traces.
- **Chat & Documents ergonomics.** Deep-thinking and tool-call blocks automatically collapse once completed; sidebar title regeneration appears cleanly on hover; `/documents` prevents row wrapping and rebalances column widths for version, active chunks, timestamps, and actions; `/editor` stretches symmetrically to fill the workspace viewport.
- **Login page & benchmark details.** Restored separate Login / Register tabs with a smooth sliding switcher and v0.2.4 classic benchmark cards carrying full-corpus figures and a click-to-inspect detail dialog.
- **Component & design-system consistency.** Standardized dropdowns on searchable `OptionSelect` (`icon + label + description + search`), replaced native browser prompts with official `<Dialog>` / `<ConfirmDialog>` and `<Switch>` components, auto-checked Multimodal for vision-capable KB embeddings, and added smooth sliding tab transitions in the KB Manage dialog.

### Fixed

- **ASCII prism geometry & memory efficiency.** Switched rainbow dispersion rays to strictly straight-line optics, replaced per-cell `rgba()` allocations with precomputed palette tables, added triangle bounding-box culling, capped DPR and frame cadence, and explicitly released canvas GPU backing buffers on unmount.
- **Model-purpose structured output.** Constrained title, follow-up, and writing prompts so model outputs parse reliably without spurious `"no usable title"` errors.
- **UI & caching bugs.** Fixed upward `OptionSelect` positioning inside dialogs, corrected the VS Code icon on `/settings/mcp`, and added `Cache-Control: no-cache` on SPA `index.html` responses to prevent stale-asset blank screens after rebuilds.

## [0.2.4] - 2026-12-06

### Added

- **Conversation sharing.** Share a read-only transcript publicly or with selected workspaces. Workspace shares can optionally allow cloning into the visitor’s own account. Public links are read-only. Revocation takes effect immediately, and deleting a conversation removes its shares.
- **Tiptap editor.** Open Markdown or plain-text documents from the document list. Edit the current revision with formatting and AI assistance, save a local draft, or submit as a new document version. Drafts are scoped to the person, workspace, and document.
- **Bilingual terms and privacy pages.** Studio records the accepted terms version and time when users create accounts.
- **Workspace API keys and tool endpoints.** Create and revoke keys with explicit scopes for search, time travel, outlines, document listing, version comparison, ingestion, archive or purge, web fetch, and benchmarks. The API settings page can copy an AI-ready calling guide with the instance URL, authorization, request examples, and degradation handling. Copied text contains no plaintext key.
- **Knowledge-base interoperability.** Discover OKF import and JSON/ZIP export, NLWeb synchronous list queries, and OpenAI-shaped vector-store search through the integration manifest. See [interoperability](docs/KNOWLEDGE_BASE_INTEROP_2026-12-06.md).
- **Token usage and retrieval benchmarks.** Usage reports model, source, member, and date. Provider-reported counts and estimates are distinguished and async ingestion retains its initiator. Benchmarks support DeltaRAG Core, BEIR, uploaded datasets, and read-only runs against the knowledge base selected in the header. The latter use a query and relevance-label JSON file against the existing index. Runs show document-level rankings, latency, per-query traces, and compatible baseline scores. See [usage and benchmarks](docs/USAGE_BENCHMARK_API_DEPLOY_2026-12-06.md).
- **Single-container Docker launchers.** Linux, macOS and Windows launchers start Studio and the API together with SQLite, local attachments, and bootstrap protection for the first administrator.
- **Release information and credits.** About shows release notes for an available update, preserves the last known update after a failed check, and credits upstream projects. Browser tab titles follow the current page, settings tab, and language.

### Changed

- **Navigation and settings context.** The sidebar orders Overview, People, Documents, Usage, Settings, Knowledge Bases, Outline, Search, Benchmarks, then Chat. The tour follows that sequence before introducing header upload, including in short windows. People uses the workspace switcher. Benchmarks use the knowledge-base switcher. Settings displays workspace context for team and API settings, the user’s avatar and name for Profile and IM, and DeltaRAG for platform settings.
- **Login and profile layout.** The desktop sign-in page keeps the split optical showcase with a roughly 30% smaller, centered ASCII prism. Its description and metric cards sit closer to the animation. Profile separates avatar actions, file guidance, and color selection so controls wrap on narrow displays.
- **Knowledge-base management.** General settings and access controls share one Manage dialog. New bases respect the resolved model’s visual capabilities when selecting defaults. Model and option menus stay usable inside dialogs.
- **Retrieval health.** REST, MCP and Studio expose vector readiness, per-channel counts and degradation reasons, distinguishing an empty search from unavailable or unfinished retrieval. Model usage is recorded for retrieval and chat, including provider-reported counts when available. See [retrieval health](docs/RETRIEVAL_DEGRADATION_2026-12-06.md).
- **Documentation.** Seven localized READMEs place Studio screenshots below the cover and explain deployment. Added the RAG decision and reproducible weak-layout diagnostic and acceptance reports.

### Fixed

- **Sign-in and registration.** Incorrect credentials stay on the sign-in form. Existing password and OAuth accounts can sign in without accepting registration terms again. New accounts require explicit consent, and configured email verification still applies.
- **Release celebration.** Installed-version confetti launches inward and upward from both viewport bottom corners, runs for three seconds, and respects reduced-motion preferences.
- **Document editing and data boundaries.** The Edit label remains visible in narrower desktop layouts. Refetches preserve drafts in progress, viewers cannot edit protected documents, and pending accounts cannot read workspace-only shares.
- **Update-check fallback.** If an upstream result contains a tag without release notes, the matching tagged changelog section supplies the notes.

### Evaluation

- **Weak-structure retrieval stays on the stable implementation.** In [the frozen acceptance run](docs/WEAK_RETRIEVAL_CLOSEOUT_2026-12-06.md), a targeted reranker improved mixed-layout Recall@5 from 4/27 to 10/27 and the public holdout from 11/36 to 18/36. It reduced form Recall@5 from 28/40 to 26/40 and displaced SS-4 line 12 from first place, so the candidate remains offline. Ordinary retrieval still defaults to one hop.

## [0.2.3] - 2026-12-06

### Added
- **Historical navigation at a snapshot**. `browse_doc_tree` on REST (`GET /api/v1/collections/{name}/lineages/{lineage_id}/tree`), the service layer, and MCP now accept `at_time` / `at_tx_time` as an alternative to `version`. The tree resolves the visible revision across the active, staged, and history partitions and recomputes section cross-references from that revision's outline, so historical navigation and `time_travel_search` answer from the same `(valid_time, tx_time)` facts. Storage gained `get_lineage_chunks_at` for SQLite and PostgreSQL plus version-scoped TOC vector loading.
- **Opt-in historical tree boost**. REST search and MCP `time_travel_search` accept `historical_tree_boost`. It applies the existing TOC soft-scoping prior only to candidates already visible in the snapshot and reuses the query embedding, so no extra embedding call is made. Off by default. On the FIPS 203 draft→final pair, section Hit@5 moved from 26/40 to 27/40, MRR from 0.480 to 0.514, wrong-revision hits stayed at 0, and local P95 went from 92.54 ms to 89.51 ms.
- **Staged revision page reuse**. Page-level skipping now also covers revisions that target the staged partition, so scheduled revisions reuse unchanged pages instead of re-parsing the whole document. A controlled 52-page PDF reused 51 pages and still surfaced the new evidence after the validity boundary.
- **Studio showcase**. README files in all seven languages gained a screenshot section: overview, historical search, outline ring, outline treemap, and version comparison. A new five-panel revision-navigation benchmark and a historical TOC evaluation document the measurements, with replay scripts `benchmarks/run_revision_navigation.py` and `benchmarks/run_historical_toc.py`.

### Changed
- **Tree explorer**. Removed the leader-line callout: focus details now live in the right-hand panel with its own filter box, shares are computed from visible weight and render `<0.1%` for tiny slices, the sunburst expands sections only for the selected document, and chart targets are keyboard-activatable with `aria-pressed` and accessible labels. Delta badges add `split` and `merged`.
- **Model settings**. The additional-model pool now sits inside each role section (embedding, rerank, chat) and is labelled "Additional models". Adding a model rejects duplicates against the default, utility, and extra chat models and against siblings on the same endpoint; the catalogue inherits the section's role instead of showing a role switcher.
- **Chat composer**. Pill controls collapse to icon-only below a 650px container so they stay on one row on narrow screens, with tooltips carrying the full labels.
- **Landing page**. The ASCII prism canvas is larger and vertically centred, and the tagline and benchmark tiles are constrained for wider layouts.
- **Release checks**. Moved into `ReleaseChecker`: a 30-minute success cache, concurrent-call dedupe, GitHub 429 fallback to the public `/releases/latest` redirect, stale-result marking, and an About note when cached metadata is shown.

### Fixed
- **Numbered sentences misread as headings**. A numbered line ending in a period is no longer promoted to a heading unless it is bold or clearly larger, which fixes section boundaries in revision navigation.
- Consolidated PostgreSQL TOC vector decoding into a single helper (no behaviour change).

### Validation

- **Retrieval freeze.** Ordinary search defaults to one hop. In the 360-question FullWiki check, opt-in adaptive retrieval recovered the same 149 complete evidence chains as fixed two-hop retrieval with 654 searches versus 720. Single-hop retrieval recovered 125. The three previously missed chains passed their separate regression check. [Benchmark and fixtures](docs/FULLWIKI_BRIDGE_RELEASE_CHECK.md)
- **Docker acceptance.** Studio and the API were built from source. HTTP checks covered administrator registration, ingestion of two document revisions, latest-version search and session persistence after a container restart. PostgreSQL/ParadeDB, Qdrant, RustFS and Redis passed live integration checks. The HTTP test used mock embeddings. [Acceptance report](docs/WEAK_RETRIEVAL_RELEASE_ACCEPTANCE.md)

### Known limitations

- **Mixed-layout PDFs.** Direct body search combined with in-section retrieval matched the stable baseline at 4/27 for body Recall@5, below the required improvement. Although 24/27 evidence passages were present in the index, only four reached the top five. The candidate was excluded from the frozen implementation. Form Recall@5 held at 28/40 and SS-4 line 12 ranked first.
- **Character aliases.** On 38 controlled questions grounded in published cast credits, adaptive retrieval recovered 18 complete chains using aliases and 31 using character entry titles.

## [0.2.2] - 2026-12-06

### Added
- **Model pool with multi-vendor models**. `/settings/models` now manages a pool of embedding, rerank, and chat models from different providers. Each entry carries its own endpoint, key, vector width, vision support, thinking support, context window, batch/top-N/timeout settings, and can be tested, edited, removed, marked as the role default, or imported from the catalogue. Chat resolves the provider/base URL/key per selected pooled model, so one conversation can switch between vendors.
- **Model catalogue (`模型大全`)**. A curated built-in catalogue (embedding widths, vision support, rerank capability) is enriched live from `models.dev` and OpenRouter (context window, modalities, reasoning support, release dates) with a 6-hour cache and offline fallback. `GET /api/v1/system/model-catalog` supports search, role/provider filters, and explicit refresh; the Studio panel adds any entry to the pool in one click.
- **Per-knowledge-base model bindings**. Collections now record `embedding_profile_id`, `rerank_profile_id`, provider/model, vector width, and a multimodal flag. `/kb` gained a New knowledge base dialog (shared with the sidebar), model badges on each card, and a binding editor. Embedding models and widths are immutable once vectors exist — switching requires clearing and rebuilding; rerankers stay switchable. Multimodal bases reject non-vision embedding/rerank models at creation, binding, and ingest time.
- **Heterogeneous federated search**. `search` and `search_multi` resolve the embedder/reranker per knowledge base, embedding the query once per distinct embedding model and fusing heterogeneous result sets by rank so scores from different vector spaces never mix.
- **Hourly release checks**. `GET /api/v1/system/check-update` now returns the release notes body and tag. Studio probes GitHub once an hour in the background, shows a clickable toast when a newer release exists, and opens a release-notes dialog (no confetti) with a **View details** button to the GitHub release. `/settings/about` adds an opt-out auto-check toggle, the last-checked time, and keeps the manual check.

### Fixed
- **TOC vector backfill race**. Serialized TOC backfill jobs behind a lock so the background embedding worker and micro-batches can no longer double-claim the same job and leave a version without TOC vectors.
- **Thinking parameter leakage**. Chat turns now disable reasoning parameters for pooled models that do not support thinking, and resolve DashScope profiles through the compatible-mode endpoint.

## [0.2.1] - 2026-12-05

### Added
- **Knowledge bases page**. Added `/kb` to manage the current workspace's knowledge bases: rename, edit the description, delete, and open a base's documents. Cards show the creator's avatar and name. The page header switches workspaces.
- **Chat in the sidebar**. Renamed AI Chat to Chat and moved it below Settings. The expanded sidebar lists the 20 most recent conversations by time, and a new-chat button sits on the Chat item. The in-page conversation drawer is gone; the chat page keeps New chat and adds Export for the current thread as TXT, JSON, or Markdown, with user and AI messages optional. Quick jump can search any conversation. The empty chat screen rotates a larger set of starter prompts.
- **DeepSeek web search**. Settings can use the DeepSeek Search API (`POST /v1/tools/search`) as a web-search provider.
- **BEIR FiQA-2018 sample**. Added a sixth public Studio sample for financial QA retrieval, prepared with the existing BEIR importer.
- **Clear knowledge base data**. Administrators can confirm a permanent purge of the selected knowledge base's documents and versions from Parsing & Search settings while keeping the knowledge base and conversations. Fresh documents use the active embedding model.
- **Public Studio samples**. Added HotpotQA distractor questions and the official NIST FIPS 203 revision pair. BEIR and ViDoRe cards show source links, reference questions, and expected evidence. The default sample catalog uses upstream data.
- **Installable Studio**. Added a web app manifest, app icons, installation controls, an offline fallback, and client-update prompts. Search, uploads, and chat still use live APIs.
- **Batch document upload**. Added a multi-file drop queue with per-file progress and retry for failed uploads. Matching document IDs continue to create incremental revisions.
- **Ollama compatibility**. Studio can list installed Ollama models, test the connection, and configure text embeddings or streaming chat. Docker Compose includes an optional Ollama profile.
- **Cross-backend and frontend regression tests**. SQLite and PostgreSQL share core storage contract tests. Studio covers session recovery, chat streaming, chunk diffs, math rendering, and PWA state.
- **Interactive setup (`deltarag-setup`) and vLLM launch profile**: Added `uv run deltarag-setup` to write `deltarag.yaml` and start the local or enterprise stack, a Compose `vllm` profile (embedding `:8001`, rerank `:8002`, chat `:8003`), and a chat-embeddings request body that matches current vLLM (`messages`, `continue_final_message`, `add_special_tokens`) with a text `input` fallback. On Apple Silicon the setup keeps mock embeddings and can start PyPI `vllm-metal` as a chat server on `:8003`; that package does not serve embeddings.
- **GitHub Releases Update Check & CI/CD Workflows**: Bound `/api/v1/system/check-update` and `/settings/about` to `DeltaRAG-Studio/DeltaRAG` with Star CTA and default-collapsed historical changelog; added GitHub Actions CI (`ci.yml`, including live Docker integration tests for PostgreSQL/ParadeDB, Redis, Qdrant, and RustFS) and tag-triggered GitHub Release publishing (`release.yml`).
- **First-Registration Interactive Onboarding Tour**: Added a spotlight-guided product tour (`OnboardingTour`) launching automatically after first registration and replayable from the user menu or `/settings/about`.
- **Diff Workbench Quick Document Switcher**: Added a searchable document selector dropdown directly next to "Back to Documents" on `/diff/:lineageId`.
- **Multi-Language Documentation**: Added synchronized README translations in Simplified Chinese (`README.zh-CN.md`), Traditional Chinese (`README.zh-TW.md`), Japanese (`README.ja.md`), French (`README.fr.md`), German (`README.de.md`), and Spanish (`README.es.md`) alongside the default English `README.md`.
- **Persistent Recoverable Async Embedding Queue (`embedding_jobs`)**: Transactional enqueueing inside `commit_delta` across SQLite and PostgreSQL (`FOR UPDATE SKIP LOCKED`), jittered exponential retry/backoff, `PENDING` / `READY` / `FAILED` status tracking, startup recovery worker, and persisted version-level TOC vector backfill.
- **Physical Tenant Ownership & Blob ACLs**: Added non-destructive `collections.tenant_id`, `chat_conversations.(tenant_id, owner_user_id)` (filtering before `LIMIT`), and many-to-many `blob_acl` authorization across SQLite and PostgreSQL.

### Changed
- **Knowledge base switcher**. The header switcher now only changes the active knowledge base. It shows a truncated description and no longer deletes a base from the menu.
- **Mobile Studio layouts**. Updated navigation, chat history and jump controls, document cards, diff timelines and inspectors, and settings layouts for small screens. Reorganized the About page around the product summary, update check, and release notes.
- **API route modules**. Split route registration by responsibility and centralized request authorization helpers while preserving route paths and HTTP methods.
- **Reproducible Docker services**. Shared vLLM configuration across model roles, pinned default images to multi-platform digests, and made CI start the same enterprise Compose profile.
- **46.6x Faster Cross-Version Evolution Alignment**: Replaced $O(N \times M)$ Python loops in `DeltaDiffEngine._two_stage_evolution_align` with exact chunked `int32` SciPy CSR token matrix multiplication, single-pass BLAS batched cosine, and bipartite connected-component dummy-slack Hungarian matching — cutting NIST FIPS 203 draft→final alignment from `12,696 ms` to `272 ms` (`14,945 ms` → `2,625 ms` total wall time).
- **Two-Phase Federated Multi-Collection Search (`search_multi`)**: Deduplicated query embedding (1 embed per request) and replaced N× per-collection reranks with a single global budgeted rerank call, eliminating score-scale mixing on fallback.

### Fixed
- Refresh embedding compatibility warnings after clearing a knowledge base and show warnings for the signed-in workspace.
- **Knowledge base names**. Support Unicode names and spaces in knowledge base routes and derive compatible Qdrant collection names.
- **PostgreSQL embedding dimensions**. Store shorter vectors in the existing indexes with zero padding and restore their original dimensions when reading them back.
- **SPA Catch-All HTTP 405 / 307 Distortion**: Replaced `@app.get("/{full_path:path}")` with a post-routing `StarletteHTTPException` 404 handler so unmatched `/api/*` non-GET requests return proper `404`, wrong verbs return `405` with `Allow`, and trailing slashes preserve `307` redirects.
- **Scoped-Document Retrieval Score Integrity**: Stopped assigning synthetic `vector_score = 0.0` to vectorless / `PENDING` / `FAILED` chunks during `lineage_ids`-scoped retrieval (`benchmarks/run_stage0.py --public --strict` now passes **166/166**).

### Security
- Bind Docker service ports to loopback by default and document credential changes for remote access.
- Updated diff and Vitest, and resolved legacy KaTeX dependencies to the patched renderer used by Studio.
- Closed cross-collection `lineage_id` IDOR on `/lineages/{lineage_id}/versions`, `/diff`, and `/tree`.
- Enforced `allowed_collections` intersection inside `execute_mcp_tool` so LLM tool arguments (`collections` / `"*"`) can never widen outside the active workspace.
- Protected `/blobs/{blob_path:path}` with tenant/resource-scoped ACL verification (`doc_chunk`, `chat_attachment`, `avatar`), authenticated avatar uploads prior to CAS writes with image magic-byte sniffing, restricted `PATCH /api/v1/auth/profile` against untrusted external avatar URLs, validated `PATCH /api/v1/chat/conversations/{id}` target collection ownership, gated `/api/v1/system/activate-staged` + global settings to platform admins, hid tenant metadata from unauthenticated `/api/v1/auth/status`, and fixed path-traversal prefix checks in `LocalCAS` and SPA static serving using `Path.is_relative_to`.

### Planned
- PostgreSQL Row-Level Security (RLS) physical tenant partitioning for enterprise deployments.

---

## [0.2.0] - 2026-12-05

### Added
- **Multi-Tenant Workspace Isolation & Fine-Grained RBAC**:
  - Logical workspace data isolation for collections, documents, search, and AI chat conversations across SQLite and PostgreSQL.
  - Per-workspace role overrides (`tenant_roles`), multi-workspace member assignment (`tenant_ids`), and member-scoped private conversation visibility (`conversation_owners`).
  - Admin user management APIs (`POST /api/v1/admin/users`, `PATCH /api/v1/admin/users/{id}`, `DELETE /api/v1/admin/users/{id}`) and full workspace CRUD (`POST / PATCH / DELETE /api/v1/tenants/{id}`) with confirmation dialogs and live member/KB counters.
  - Role-gated Settings sub-routes (`/settings/profile`, `/settings/models`, `/settings/engine`, `/settings/mcp`, `/settings/skills`, `/settings/teams`, `/settings/about`) enforcing role permissions across both UI and API.
- **Personal Profile & Account Security (`/settings/profile`)**:
  - Self-service profile editing (`PATCH /api/v1/auth/profile`) for display name, job title, bio, and avatar badge color.
  - Custom avatar image upload (`POST /api/v1/auth/profile/avatar`) stored in CAS with automatic MIME detection.
  - Password rotation (`POST /api/v1/auth/change-password`) with optional multi-device session revocation.
  - Sidebar user menu entry for **Profile** and live custom avatar rendering across the shell and member lists.
- **About Page (`/settings/about`)**:
  - Dedicated project overview page displaying version (`v0.2.0`), tech stack, core architecture pillars, release highlights, and update-check placeholder ready for GitHub Releases.
- **Multi-Chat-Model Configuration**:
  - Support for configuring multiple selectable chat models (`llm.extra_models`) in `/settings/models` and switching between them in the AI Chat composer.
- **Interactive Document Visualizations & Reader**:
  - Nested proportional **Treemap** and concentric **Sunburst** explorer on `/tree` for collection structure, visual-region density, and 4-state version diffs.
  - Interactive cross-version chunk timeline (`LineageRiverCanvas`) with animated delta transitions on `/diff/:lineageId`.
  - Multi-channel retrieval pipeline & stacked score-attribution breakdown on `/playground`, expanded to 8 one-click preset queries.
  - Built-in **Document Reader** drawer for full Markdown/visual preview directly from Documents, Search Playground, and clickable AI Chat citations.
- **Official Brand Icons & UI Polish**:
  - Integrated `@lobehub/icons` for MCP harnesses (**Grok Build**, Claude Desktop, Claude Code, VS Code, Windsurf, Codex CLI, Cline), model providers, web search providers, and models.
  - Interactive frameless ASCII optical prism canvas on the Login/Register page and animated flowing rainbow prism artwork on `/overview`.

### Changed
- Renamed all **Cursor** MCP harness references to **Grok Build**.
- Replaced cramped container widths on `/overview`, `/documents`, `/playground`, and `/tree` with responsive full-width studio layouts, and rebuilt the `/documents` table with non-wrapping headers, status filter tabs, and readable chunk badges.
- Enforced global viewport height bounds (`max-h-[86vh]`) and scrollable bodies on all modal dialogs, including a pinned header/footer layout for the Sample Datasets modal.
- Updated Settings header breadcrumb to display a workspace switcher instead of a single knowledge base collection.
- Updated `seed_demo_documents(dataset="all")` to include available official benchmark datasets (`beir_scifact`, `beir_nfcorpus`, `vidore_tatdqa`) alongside curated multi-version fixtures.
- Unified Settings section dividers with flexbox gaps to prevent border overlap with form controls.
- Standardized package version to `0.2.0` across `pyproject.toml`, `src/deltarag/__init__.py`, and Studio UI.

### Fixed
- Fixed AI Chat Markdown rendering when models wrap image/document citations (e.g. `` `![caption](blobs/...)` ``) inside inline backticks or emit relative `blobs/` paths, ensuring both new and historical messages render media inline.
- Fixed `Authorization: Bearer` precedence over stale session cookies in API authentication resolution.
- Fixed empty-state vertical alignment on the AI Chat welcome screen and default-collapsed thinking blocks when opening historical conversations.
- Fixed light/dark theme contrast across overview hero cards, upload buttons, auth showcase, and form controls.

### Security
- Enforced RBAC `settings:write` permission checks on `/api/v1/system/settings` and extension mutation endpoints when multi-tenant auth is initialized.
- Added immediate session revocation when an administrator deactivates or deletes a user account.

---

## [0.1.0] - 2026-12-04

### Added
- **Core Incremental Multimodal RAG Engine**:
  - Stage-0 PDF page-stream fast skip and Docling / MinerU layout extraction.
  - Exact content-hash (`xxHash64` / `BLAKE3`) and perceptual visual hash (`pHash`) delta diffing with cross-version anchor alignment.
  - Three-partition bi-temporal storage (`chunks_active`, `chunks_staged`, `chunks_history`) supporting SQLite + FTS5 and PostgreSQL + pgvector + ParadeDB BM25.
  - Local Content-Addressed Storage (CAS) with optional RustFS/S3 object store, Qdrant vector store, and Redis cache/event bus adapters.
- **Hybrid Retrieval & Providers**:
  - Dense text + zero-OCR multimodal visual recall + BM25 lexical search with RRF / PoTAS fusion, TOC tree boosting, and cross-encoder reranking.
  - Providers for Alibaba Cloud Bailian (DashScope `qwen3-vl-*`), local vLLM, OpenAI-compatible endpoints, and zero-dependency local Mock mode.
- **Interfaces & Benchmarks**:
  - FastAPI REST/SSE backend (`deltarag-api`), 6-tool FastMCP server (`deltarag-mcp`), and React + Vite Studio workbench.
  - Official benchmark evaluation suite covering BEIR SciFact, BEIR NFCorpus, ViDoRe TAT-DQA, and Stage-0 regression checks.

[Unreleased]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.5...HEAD
[0.2.5]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.4...v0.2.5
[0.2.4]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.3...v0.2.4
[0.2.3]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.2.0
[0.1.0]: https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.1.0
