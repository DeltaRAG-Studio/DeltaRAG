# Changelog

All notable changes to **DeltaRAG** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.8] - 2026-12-17

### Added

- A Git push imports every supported file. A repository with more than 5000 supported files is refused as a whole: nothing is imported and nothing is deleted.
- The GitHub Release notes record the byte size of each wheel and archive. Optional extras are not separate wheels.

### Changed

- Text file identity uses normalized line endings and whitespace. A directory sync or a Git update that only changes line endings keeps the current document version. A text file whose saved digest is still the raw file hash is imported once more, then stays stable.
- `deltarag eval` refuses `--keep-home` when that directory is the DeltaRAG home or already contains `deltarag.db`. Omitting the option still uses a new temporary directory.
- Repeating the same Markdown, including a line-ending-only change, keeps the current document version. A metadata, title, format, validity, or embedding-model change still creates a version.
- `deltarag doctor` reports the config file it found, suggests a SQLite backup when a database exists, and warns when the credential file is readable by other users. A keychain write failure stores the key in a mode 0600 file.

### Fixed

- A directory sync whose bound file was written but whose version was not confirmed exits 7. That file's manifest entry stays unchanged.
- A symlink that points outside the synced directory stops the sync before any upload.
- A Git push whose ingest fails, or whose report contains file errors, returns HTTP 500. The body says ingest did not finish and does not include the internal exception.

## [0.3.7] - 2026-12-17

### Added

- Dialogs that can contain Markdown render headings, lists, emphasis, links, and math. A plain sentence stays plain text. Release notes, the What's New list, skill prompts, the thinking box, and retrieval snippets use the same renderer.
- `deltarag -v`, `-V`, and `--version` print the client version and do not contact a server. `deltarag man` and `deltarag help TOPIC` print the manual for a command. `deltarag version` still reports the server.
- `deltarag login --device` starts an RFC 8628 device-code login. The terminal prints a short code and a verification URL. You approve that code in a browser where you are already signed in. The command polls until the server issues one API key. A second poll does not issue another key. Browser login remains the default. Schema migration 10 stores the device grant.
- `sync --pull` writes the original file bytes back when the server stored them, locally and against a remote library, including binary files. Uploading a file stores those bytes in the content-addressed store and records `source_blob_uri` on the document lineage (schema migration 11). A later text update clears that pointer, so an older file does not overwrite the Markdown. A binary file with no stored original is reported and is not replaced with empty text. The document list includes `has_source_blob`. `GET /api/v1/tools/source` returns the stored bytes to a caller with `docs:read`.

### Changed

- Every CLI HTTP request sends `User-Agent: deltarag-cli/<version>`. When an edge answers HTTP 403 with a browser-signature block, the login error says to update the CLI and try again.
- Remote `search` returns `index_freshness`, `degradations`, and the hit list. It accepts `--at-time`, `--as-known-at`, and `--lineage`. `--version` on a remote search tells you to copy the clocks from `deltarag doc history`.

## [0.3.6] - 2026-12-16

### Added

- `pip install deltarag` installs the service and the `deltarag` command together. The command reports `deltarag.__version__`, the same version as the running service. With no arguments it still starts Studio on `http://127.0.0.1:8000` and stores SQLite in `~/.deltarag`.
- Local and remote libraries share one command:
  - `context list`, `use`, `show`, `create`, and `delete` select a local home directory or a remote host. Login does not switch the current context. `--host` applies to one invocation and is not written into `contexts.json`.
  - `kb`, `doc`, `search`, and `sync` follow the current context. `sync` leaves files in place and uses the relative path as the document id. A file whose bytes match the stored source digest does not create a new version, so a second sync of an unchanged tree uploads nothing. `sync --pull` writes text files back and refuses to overwrite a local file that has also changed. `--prune` requires `--yes`. Pull and prune cannot be combined.
  - `doc` adds, updates, reads one version, lists history, diffs two versions, restores an older version as a newer one, and deletes. `--purge` is separate from a soft delete.
  - `search` accepts `--kb`, `--top-k`, `--version`, `--lineage`, `--at-time`, and `--as-known-at`.
  - `login` without `--host` opens a browser against the official cloud `https://app.deltarag.org`. `--host` is the self-hosted address and must be HTTPS, except for `127.0.0.1`, `localhost`, and `::1`. DeltaRAG is the authorization server for this command: PKCE S256, a loopback callback, and a one-time code. The consent page does not ask for a password. A non-interactive shell passes `--api-key` or `DELTARAG_API_KEY`. An old server without the authorize endpoint tells the user to pass an API key.
  - `logout` revokes the key on the server when the server answers, then deletes the local copy. A network failure still removes the local key.
  - `whoami`, `doctor`, `version`, `serve`, and `mcp`. `mcp --print-config` prints a client configuration and does not print the key. `version --host` also prints the server version and whether a read is compatible.
  - `eval CORPUS QUESTIONS` writes `./deltarag-eval.json` with the package version, server version, corpus and question fingerprints, parser, chunking, embedding, reranker, retrieval settings, and metrics. On a remote context the host must be passed explicitly. Uploading a remote corpus requires a terminal or `DELTARAG_EVAL_UPLOAD=1`.
- Human errors go to stderr as `error: <code>: <sentence>`. `--json` writes `{"ok":false,"error":{"code","message"}}` to stdout. Exit codes are 0 success, 1 invalid argument, 2 not found, 3 conflict, 4 unauthorized, 5 forbidden, 6 unavailable, 7 partial, and 8 incompatible.
- Saved API keys use the system keychain when it is available. Otherwise they are stored in `~/.deltarag/credentials/keys.json` with mode `0600`. `doctor` warns when that file store is in use. `DELTARAG_API_KEY` overrides the saved key for the current process and is not written to disk.
- Remote library calls use the tools API and do not fall back to the local database. Writes read `GET /api/v1/system/health` and require the same major.minor as this package unless `--allow-version-skew` is set. A dead host exits 6 and leaves the local document version unchanged. When both the local file and the remote document have changed, sync exits 3 before any upload and before saving the manifest.
- Tool routes can create, rename, and delete a collection, read one document, and read its history. Text ingest accepts `source_digest` and `expect_version`. A version conflict returns HTTP 409. Collection delete refuses the name `default`.
- Snapshot search can filter attributes stored on the queried document version. Keyword fields accept `eq` and `in`. Date fields accept `gte` and `lt`. A revision that omits metadata keeps the previous version's attributes. Schema migration 6 stores those attributes, migration 7 indexes them, and migration 8 stores `source_digest` on each document lineage.
- Parser settings can call the official MinerU cloud at `https://mineru.net/api/v4` or a MinerU container. The cloud API key is saved encrypted and is never returned by the settings API. A container address does not ask for a key. A cloud call without a key falls back to Docling and records that fallback. `DELTARAG_MINERU_URL` overrides the base URL. A connected MinerU service, and demo mode when it is enabled, appear in the infrastructure list without embedding credentials in the displayed address.
- Workspace SSO settings add a display name, scopes, authentication method, prompt, email claim, username claim, allowed email domains, a verified-email requirement, force SSO, and a switch that lets the owner keep password sign-in. The owner can still sign in with a password when that switch is on. The new controls use the existing switch and select components.

### Changed

- Health, MCP client info, and `deltarag version` read the package version. `SystemHealth.version` no longer defaults to `0.2.1`.
- A directory binding writes Studio and MCP edits back to the source file, skips the Git mirror for that binding, and sends the expected document version. SQLite waits up to 5 seconds on a busy lock so the command and `serve` can share one database file.
- `deltarag mcp` drops `DELTARAG_API_KEY` before starting, so a saved remote login does not point the local MCP server at the remote workspace.

### Fixed

- The published lockfile records 0.3.6, matching `pyproject.toml`, so the PyPI workflow can install the package it verifies.
- `deltarag serve --port` (and `-p`) sets the local listen port after the config file is loaded, so a `deltarag.yaml` port does not keep the old value. When the process stops, it clears the loopback-owner flag it set for that process.
- CLI login stores the one-time authorization code in the database, so another API worker can redeem it. Creating the API key runs inside that workspace, which PostgreSQL row-level security requires. The consent page uses the Studio surface instead of an unstyled form.

## [0.3.5] - 2026-12-15

### Added

- Same-document writes take a database lease shared by every API process. Deadlines use the database clock, a lost lease is acquired again before the write fails, and waiting backs off instead of polling on a fixed interval. A PostgreSQL deployment can run more than one API worker. Git pushes for one collection still use a process-local lock. Lite SQLite remains one writer per database file.
- Deployments can optionally sync the local checkout with GitHub `main`. `scripts/deploy.sh --auto-sync` fetches `origin/main` and merges it on the auto-update schedule. A dirty tree or a merge conflict is left unchanged, and a second run waits instead of merging at the same time. Combine `--auto-sync` with `--auto-update` to sync the repository and then refresh the image.

### Changed

- Settings opens on a tab the signed-in user can use and hides the rest, including in demo mode.
- Demo visitors can save a personal chat model and choose it as their conversation default. Those settings live in the demo sandbox and are cleared by the existing sandbox reset. Members in a normal deployment keep their chat models in the deployment database.

### Fixed

- Named section references resolve against the unique outline of the queried snapshot. Explicit renumbering is followed inside the visible target snapshot and across adjacent bitemporal snapshots.
- A checked switch keeps the accent color when the pointer hovers over it in dark mode.
- `--demo-full` auto-upgrade backs up PostgreSQL with `pg_dump`. It no longer looks for a SQLite file the Full demo stack does not have. Auto-update status names release tags that were held back after three failed upgrades.
- `demo_reset.sh` treats `DELTARAG_DEMO_SANDBOX_DIR` as the reset target even when `DELTARAG_DEMO_DATA_DIR` is also set, and keeps that sandbox's snapshot beside it.

## [0.3.4] - 2026-12-13

### Added

- Settings → About now links directly to [deltarag.org](https://deltarag.org) alongside the GitHub repository.
- `--demo-full` brings the demo entry to Full deployments. Production workspaces use PostgreSQL/ParadeDB, Qdrant, RustFS and Redis. The sandbox uses its own SQLite database, mock models and master key under `/app/data/demo-sandbox`. Both demo modes still exclude vLLM and Ollama. [Online demo guide](docs/ONLINE_DEMO_MODE.md)
- Lab adds optional cross-clause evidence selection for direct, fast, point-in-time text searches with `top_k=4`. It scores up to 24 candidates with their provision openings and prioritizes explicit references between numbered English provisions. Additional embedding charges may apply. [Scope and evaluation](docs/CLAUSE_SELECTION.md)
- Lab adds optional historical evidence warnings in Studio, chat and MCP. The `evidence_gaps` field flags missing literal references, quoted phrases and, for enumerated passages, groups of English terms. The check keeps all candidates and makes no additional model calls. An empty list does not guarantee complete evidence.

### Changed

- Snapshot citation binding now covers multi-document search and historical tree browsing. It checks revision membership, content and location at both query timestamps and preserves the source revision in `origin_version`. SQLite and PostgreSQL can resolve the eligible revision without loading every historical outline. Binding and both new Lab options remain off by default.
- All ten MCP tools now return expected failures as tool errors with one of seven documented codes and a recovery message. Clients can distinguish retryable failures from invalid requests and access errors. [Error codes and recovery](docs/MCP_READONLY_QUERY.md)
- Added reproducible checks for historical citations, cross-clause coverage and lexical warnings, with [cross-domain results](benchmarks/evidence/historical-transfer.json) for license terms, manual excerpts and archived financial evidence.

### Fixed

- A revision that reused every chunk could still cite the earlier revision. With binding enabled, verified results now cite the eligible edition. Unverified snapshots and documents with more than 512 visible chunks retain their original citations.
- Lite-to-PostgreSQL migration now copies `ingest_jobs` after `collections` and skips the backend-specific `schema_migrations` ledger. These tables previously blocked migration from v0.3.x Lite databases.
- MCP instructions read the running package version and describe all ten tools. The architecture diagrams in all seven READMEs now show the same tool count.

## [0.3.3] - 2026-12-12

### Added

- Enterprise workspace single sign-on (SSO) preview supports customer-managed OpenID Connect (OIDC) providers. Workspace administrators can configure the provider and invite new members. Existing accounts link explicitly. Enterprise sessions are scoped to their workspace. [Setup and recovery guide](docs/ENTERPRISE_OIDC.md)
- Opt-in formal knowledge bases require published documents and an explicit, timezone-aware effective date on every write, including revisions. Studio exposes the publication controls when creating a knowledge base, uploading a file, or saving an edit.
- Exp 10 adds verified snapshot citations with the original source version preserved, exact identifier ranking, structural recall recovery, adaptive reranking, adaptive outline weighting, and an embedding bypass for unique single-result queries. Ingestion can reuse eligible leaf text vectors for outline retrieval. Single-document chat and federated requests share the same retrieval policies. [Exp 10 runtime guide](docs/EXP10_RUNTIME.md)
- Studio search adds a document selector, a single-result option, and explicit intent routing. Optional intent routing and bounded outline reranking can also run in chat. Routed REST requests can merge section and text evidence into one result list. [Retrieval and ingestion guide](docs/RETRIEVAL_RUNTIME.md)
- Optional PDF ingestion estimates the cost of reusing pages versus reparsing the document and records the decision in the revision receipt. Optional terminology tracking records potentially affected reused chunks and attaches definitions from the same effective-time and recorded-time snapshot.
- Optional PostgreSQL index maintenance tracks churn, coordinates concurrent rebuilds through a shared lock, and records outcomes. Platform administrators can inspect its status in Lab or through the API.

### Changed

- Search, chat, REST tools, and MCP inherit the platform fusion strategy when the caller omits it. Short-lived, scoped text embedding and reranking caches are enabled for new configurations. Explicit overrides are honored.
- Manual PostgreSQL compaction requires a platform administrator because the active indexes are shared. The automated rebuild remains opt-in.
- Open signup defaults to closed. First-admin setup and invitation-based onboarding remain available. Explicit signup policies survive restarts.
- Supported Python versions are 3.11.5 through 3.13. CI adds optional-dependency checks and regression coverage for deployment plans and workspace isolation.

### Fixed

- Knowledge base names and aliases are resolved within the active workspace. Repeated creation and alternate selectors respect the same access controls. Existing legacy identifiers remain stable.
- Document archive permission is separate from permanent deletion. Purges require the appropriate permissions and remain scoped to the active workspace. A tool key granted archive access cannot permanently delete documents.
- Workspace removal revokes affected enterprise sessions and links. Invitation acceptance checks email verification. Bootstrap access to workspace content and blobs honors the listener and identity context, and pending passkey challenges are bounded.
- Messaging channel credentials are encrypted at rest, with atomic migration and rotation. Callback denials are handled consistently. Git HTTP returns distinct responses for invalid requests, missing repositories, and unavailable service.
- Chat attachment previews enforce per-workspace quotas, deduplicate stored previews, and reclaim space after the last reference is removed. Public conversation shares render external images as alt text and Mermaid diagrams as source.
- Public health checks use sampled state and avoid live provider probes and storage scans. Concurrent administrator probes are coalesced.

### Research

- Exp 9 measures intent routing on 33 questions from 11 held-out PDFs, improving evidence hits from 12 to 18. Additional diagnostics cover definition changes, explicit acronyms, and false positives from wording-only edits. The content and citation score-fusion arm did not meet its non-inferiority threshold. [Intent routing](docs/EXP9_INTENT_CLOSEOUT_2026-12-12.md) · [Terminology holdout](docs/EXP9_TERM_HOLDOUT_2026-12-12.md)
- Exp 10 closes independent AI review across 39 revision families with per-query evidence, three index rebuilds per provider, reranking cost estimates, and a targeted structural comparison. Product replay through the chat retrieval entry point matches the single-collection results for both providers, with 143/143 first-place hits and 0/162 citation version errors per provider. Human validation remains separate. [Research report](docs/EXP10_CLOSEOUT.md) · [Replay evidence](docs/RETRIEVAL_RUNTIME.md#验证记录)

## [0.3.2] - 2026-12-12

### Added

- MCP `list_collections` and `list_files` let clients discover readable knowledge bases and documents, including stable document identifiers and current versions. REST exposes the same discovery through `GET /api/v1/tools/collections` and `GET /api/v1/tools/files`. Both surfaces require `docs:read` and apply workspace and knowledge-base access controls.
- `intent_routing: true` enables experimental routing for automatic text retrieval scoped to a single document. Exact section references use the visible outline, content questions use hybrid retrieval, and mixed questions can return both. The Exp 5 runner compares opt-in routing with the default on paired queries and records routes, citation recall, section hits, and latency. See the [benchmark runner](https://github.com/DeltaRAG-Studio/DeltaRAG/blob/v0.3.2/benchmarks/README.md#查询意图分路实验).
- Added a reproducible Codex MCP image-query check covering page citations for current and historical document versions.
- Signed-in platform administrators can export the current platform configuration as JSON from **Settings → About**. Imports show old and new values before confirmation and apply supported Lab, retrieval engine, parser, and existing model settings. Destination credentials are preserved. Deployment, identity, and platform resource settings are listed for manual setup.
- Studio can show structured section changes between the current visible revision and its predecessor for a selected document in the search playground’s **Timeline** mode. The result includes the revision pair, section paths, and available page numbers.
- Added opt-in chapter reranking to Studio and routed REST and MCP retrieval (`outline_rerank: true`). The model selects visible outline nodes from up to two documents, and the index supplies versioned citation pages. Chapter citations appear alongside the original body results.
- `./scripts/dev.sh` starts the FastAPI API and Vite Studio with hot reload, using separate local storage for accounts and the demo sandbox. Demo is enabled by default for local preview.

### Changed

- The Documents atlas gives the canvas the dialog's available space. It moves filters into a compact toolbar and opens details only when a chunk is selected. Mouse and trackpad controls support orbit, pan, cursor-centered zoom, and view presets. Filtering preserves the plot's coordinate scale.
- Studio opens the benchmark page on research evidence. The retrieval tab labels the 10-document, 12-query built-in dataset as a smoke test and displays the actual scores, ideal-ranking count, and mock embedding status.
- The READMEs and Studio lead with the document maintenance problem and state the evaluated limits of retrieval and version isolation. The overview cover drops its tagline badge. The roadmap prioritizes update-cost boundaries, citation identity, held-out evaluation, and external baselines.
- The prism sign-in style is enabled by default. Platform administrators can still switch to the classic layout in Lab, and saved preferences are respected.
- Enabling Online Demo Mode adds a default-selected **Demo** tab to the sign-in page alongside **Sign in** and **Sign up**. Visitors can enter a read-only sandbox in one click. Regular accounts keep their existing signup policy, data, and model configuration. Demo snapshots and resets apply only to sandbox data.

### Fixed

- Studio text search now inherits the platform Lab default for historical outline weighting. Explicit per-query overrides are still honored.

### Security

- Platform custom OAuth and OpenID Connect (OIDC) use validated public HTTPS endpoints, PKCE, and explicit account linking. OIDC providers also require the issuer and signing keys. **Before upgrading, keep a working password or passkey sign-in.** Administrators must review and re-save existing custom providers, and users must explicitly re-link. See the [upgrade instructions](https://github.com/DeltaRAG-Studio/DeltaRAG/blob/v0.3.2/docs/PLATFORM_CUSTOM_OAUTH.md#upgrading-an-existing-custom-provider).
- REST and MCP now bound search input and concurrency before embedding or corpus scans. File ingest enforces the 100 MiB file limit during multipart reception, including requests without `Content-Length`. See [request budgets](https://github.com/DeltaRAG-Studio/DeltaRAG/blob/v0.3.2/docs/REQUEST_BUDGETS.md).

### Research

- Exp 9 reports five representation arms, eight mutation types, and separate labels for representation invalidation, semantic impact, and citation drift. Fixed-weight fusion of separate content and context embeddings missed the preregistered page-recall noninferiority margin in all four document families. Renaming headings allowed reuse of body vectors, while term redefinitions exposed a dependency-invalidation gap. The report includes per-family costs, timing repeats, and the weight sweep. The four families were used during development. See [Exp 9](https://github.com/DeltaRAG-Studio/DeltaRAG/blob/v0.3.2/docs/EXP9_CONTENT_CITATION_DECOUPLING_2026-12-12.md).
- ColQwen2 v1.0 reached 81.10% page Recall@4 on the frozen Exp 3 corpus. On the full ViDoRe TAT-DQA split (277 pages, 1,663 queries), it reached 88.3% page Recall@4 and 80.6% nDCG@5, versus 78.3% and 72.55% for the reranked DeltaRAG arm. The comparison uses a shared scoring protocol and the pages the baseline encoded.
- Exp 2 adds PostgreSQL fault recovery under concurrent load. Across nine writer termination rounds, PostgreSQL recovered in 2.103 s median and 2.300 s P95 under the two-second test lease. All 623 acknowledged background versions remained readable. The release also archives the Graphiti baseline runs and their execution limitations.

## [0.3.1] - 2026-12-09

### Added

- A `deltarag` console command starts a local stack without a checkout. It keeps an existing `deltarag.yaml` or `DELTARAG_*` variables, otherwise stores SQLite and attachments in `~/.deltarag`, serves Studio from `frontend/dist` or the bundled copy, and opens the browser. The built Studio is packaged inside the wheel under `deltarag/studio`, so installing the wheel from the release is enough to run the interface.
- Every knowledge base exposes a Git smart HTTP remote at `/git/{collection}.git`. An API key with `docs:read` can clone and pull; `ingest:write` can also push. Browser session cookies are rejected, so opening the URL does not clone the library. A push to `main` ingests the supported files, uses the repository-relative path as the document id, turns a later push of the same path into a new version, and archives a path that left `main` while keeping its history. Single files are capped at 100 MB and each push at 200 files. Uploads, text edits, and deletes made in Studio are mirrored into the repository.
- Studio shows the database as a 3D space-time atlas: `history`, `active`, and `staged` partitions sit on separate depth planes, with a modality filter, zoom, and an entry into the document reader. It opens from Documents and from the demo bar (`/documents?atlas=1`).
- The connector catalog reports a `site_url` per provider. The editor shows the provider icon and a link to the page that issues the credential for GitHub, Google Drive, Microsoft Graph, Notion, Feishu/Lark, and Confluence Cloud.
- New research artifacts: Exp 8 two-tier hybrid rerank and Exp 8B outline rerank over the whole bookmark skeleton, official PageIndex 0.8.8 and LightRAG 1.5.8 baselines on the frozen revision set, a LivingDocBench v2 batch of five 10-K/10-K-A restatements, a ColPali baseline dry run, and the RAGFlow incremental-update boundary review. Each has a readable report, machine-readable evidence, and protocol tests.

### Changed

- The benchmark pipeline visualizer and the research study replay open in large dialogs instead of expanding inline. The pipeline dialog opens automatically when a run starts, and the replay table renders inside the dialog it belongs to.
- The sign-in benchmark card keeps BEIR SciFact, BEIR NFCorpus, and ViDoRe TAT-DQA and adds the outline rerank result: Section Hit@5 89.23% on the 65 section questions over the five LivingDocBench v1 PDF pairs, with zero ingest LLM tokens and 26.27% of PageIndex's query tokens. The dialog now shows the metric, scale, and pipeline of whichever study is selected, and links the separate experiment report.
- The release workflow builds the Studio bundle before packing the Python wheel, so the published wheel and the interface come from one build. The storage note in every README references v0.3.1.

## [0.3.0] - 2026-12-09

### Added

- In-place upgrade coverage from a v0.2.9-shaped database. Existing documents, history, stored vectors, and conversations stay in place; each existing account receives a personal workspace without changing its other memberships.
- An unbound IM channel saved before workspace binding returns HTTP 409 with an instruction to open the channel, choose a knowledge base, and save. Studio shows the same instruction.
- Search responses can include `section_changes`. Studio lists those section changes above the hits. The `/diff` outline still uses the existing `toc_diff` statuses.

### Changed

- Large-document alignment no longer builds the Python CSR scan that stalled 500–700 page revisions. Heading alignment uses a vectorized matrix, a minimum parent-token ratio, and chunked BLAS cosine similarity. Directory diff can use chunk lineage when snapshots are available. Callers that only pass the two outlines keep the previous result shape.
- Historical Merkle tree boost, RRF visual slot reservation without rerank, and tree-diff change routing are on by default. Async ingest stays off, so `upsert-file` still returns HTTP 200 and a `DiffReceipt`. The queue remains on `upsert-file-async`.
- Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark, and Confluence Cloud are labeled Beta. WeChat iLink is labeled Preview. GitHub remains the generally available connector. Beta limits are an 8 MB response cap, a five-minute default poll, and retention of imported copies after a source deletion.
- PostgreSQL deployments should run one API worker and one replica. The same-document write lock is process-local; a distributed lock is planned for v0.4.0.
- The MinerU parser option is labeled as a benchmark fallback. Production parsing delegates to Docling or PyMuPDF.
- Members can create a team workspace when the platform policy allows it. Pending, banned, and demo sessions cannot. Deleting a workspace and changing platform policy stay with platform administrators.
- `scripts/deploy.sh` upgrades a v0.2.9 Full deployment that selected Docling onto the official Docling Serve image, takes a backup first, and restarts the previous image if the new deployment does not become ready.

### Fixed

- Auto-update on the POSIX and Windows launchers holds when the published release is not strictly newer than the running tag. A deployment already on v0.3.0, or on a pinned prerelease, is not rolled back to an older release.

## [0.3.0-rc.1] - 2026-12-08

### Added

- New accounts own a personal workspace. Password and OAuth registrations preserve explicitly invited memberships, and existing accounts receive a personal workspace while retaining their memberships.
- Platform administrators can pause or ban accounts and workspaces, restore their access, and designate a verified appeal email for the sign-in and access screens.
- Read-only connectors for GitHub documentation, Google Drive, SharePoint, OneDrive, Notion, Feishu/Lark, and Confluence Cloud. Configure them at platform, workspace, or personal scope. Import selected files and folders, display their source in Documents, and optionally poll for new and updated files.
- Streamable HTTP MCP search accepts bounded image and document attachments. Studio chat uses the same query preparation and visual search for its current turn's uploads.
- WeChat iLink self-binding with a QR code, in-app verification code entry, and background direct-message replies scoped to the linked account and selected knowledge base.
- A reproducible LivingDocBench candidate check for ICH Q9(R1), comparing full rebuild, full parsing with an embedding cache, and incremental indexing across two real PDF revisions.

### Changed

- Full's optional `docling` component uses the pinned official Docling Serve image alongside the standard DeltaRAG image. DeltaRAG releases no longer build a separate Docling image.
- Remote Docling parsing retains PDF page provenance and local region cropping. Partial or failed PDF conversions fall back to PyMuPDF with a separate page-cache identity.
- Every signed-in account can manage its workspace API keys. Each key is bounded by the account type, workspace role, collection access, and workspace policies. Reductions take effect on existing keys.

### Fixed

- Stop scheduled connector imports when the upstream provider denies access. Keep rate-limited requests retryable and preserve previously imported document versions.
- First-time OAuth sign-in reaches Studio before asking the user to accept the Terms of Service and Privacy Policy. Existing accounts continue to sign in directly.
- Generate Codex MCP configuration for the running Studio address and read its bearer key from the environment. Historical MCP search includes source page numbers for both single-base and multi-base queries.
- Accept both `/mcp` and `/mcp/` without redirecting POST requests. Standalone Streamable HTTP uses the same bearer authentication and origin checks as Studio. Chat tools now check knowledge-base permissions within the active workspace.
- Scope sign-in throttling to each account and source, so failed attempts from one source do not lock out other sources. Replace a deleted personal workspace while preserving its owner's isolation.
- Serialize same-document writes, return retryable conflicts, bound text-ingest requests, move parsing off the request event loop, and preserve queued uploads on Windows with cleanup for failed submissions.
- Verify Telegram and Feishu webhooks, enforce workspace and knowledge-base permissions for channel replies, and generate callback links from the Studio address. Re-save existing channels to bind them to their workspace.
- Verify public model probe destinations before connecting, hide upstream error bodies, and keep collection-conflict responses free of workspace information.
- Reject overlapping requests for the same chat conversation and let platform administrators reclaim SQLite space with `POST /api/v1/collections/{name}/compact?reclaim_space=true`.

## [0.2.9] - 2026-12-08

### Added

- Optional native Docling parsing in Full deployments via the `docling` component, with separate versioned container images and persistent model caching.
- Studio shows the active PDF parser and indicates when the MinerU option delegates to a fallback.
- A shared SQLite and PostgreSQL baseline for PDF upload, lexical searchability and vector readiness (DR-RM-02, #10).
- Paired parser and retrieval-stage evidence on the frozen public QASPER holdout.
- Japanese Studio localization with browser detection, persisted language selection, and Japanese formatting.
- A sign-in skeleton for the route bundle and session check, using the Studio skeleton components.
- LivingDocBench intake for public PDF revisions with byte verification and draft page diffs.
- A platform-only `/settings/users` page for searching, creating, editing, and deleting workspaces and managing users across tenants.
- A research panel on `/benchmark` with verified LivingDocBench and QASPER result replay, downloadable reports, and local reproduction commands.
- RRF and PoTAS fusion selection for live benchmark runs, plus official source links for full BEIR corpora.
- Separate benchmark evidence archive and SHA-256 checksum file for release downloads.

### Changed

- Adopted Studio styling across SMTP test, verification, password reset, and invitation emails. The SMTP test now confirms delivery in its own message.
- Updated the Chinese Alibaba Cloud Bailian label to 「国际版」 and refreshed the README showcase with six English light-theme screenshots.
- Download the four compact BEIR and HotpotQA Overview packs on first import from the matching GitHub tag and cache them after SHA-256 verification. The dynamic examples and DeltaRAG Core continue to run offline.
- Move bulk archived research results out of the Python source distribution. Keep the pinned Exp 6 evidence used by the offline LivingDocBench scorecard.
- Keep tool calls open through the current reply. Collapse thinking when it finishes and open existing conversations with both timelines collapsed.

### Fixed

- Restored the colorful confetti in the installed-version release dialog, respecting reduced-motion settings.
- Repaired LivingDocBench's offline rebuild baseline after the storage layer began verifying the collection's embedding binding on commit.
- Corrected the workspace deletion confirmation to identify the knowledge bases and conversations that are deleted.

## [0.2.8] - 2026-12-07

### Added

- **6-language Studio i18n (`zh-CN`, `zh-TW`, `en`, `de`, `fr`, `es`).** Added full Traditional Chinese (`zh-TW`), German (`de`), French (`fr`), and Spanish (`es`) UI localization ([frontend/src/i18n/locales/](frontend/src/i18n/locales/), [frontend/src/i18n/index.ts](frontend/src/i18n/index.ts)) with browser language auto-detection, locale-aware default currencies (`CNY` / `TWD` / `EUR` / `USD`), and a unified `<LocaleSwitcher />` dropdown across Studio, `/login`, `/legal/*`, and the command palette.
- **Industry-standard Skeleton UI across Studio (including left sidebar & chat history).** Added shimmer skeleton primitives and layout-matched skeletons in [frontend/src/components/ui/Skeleton.tsx](frontend/src/components/ui/Skeleton.tsx) (`AuthBootSkeleton`, `SidebarSkeleton`, `SidebarChatListSkeleton`, `PageSkeleton`, `KpiCardsSkeleton`, `TableRowsSkeleton`, `CardGridSkeleton`, `SettingsSkeleton`, `VisualizationSkeleton`) respecting `prefers-reduced-motion` across route/shell Suspense transitions, auth boot, sidebar chat loading, `/overview`, `/documents`, `/kb`, `/people`, `/usage`, `/diff`, `/tree`, and `/settings/*`.
- **Platform-persisted `/login` visual style toggle in `/settings/lab`.** Moved the `login_prism_stage` toggle from browser `localStorage` into backend database `LabConfig` (default off, Platform Admin only; non-admin access returns `403`, exposed publicly via `GET /api/v1/auth/status`).
- **Dual-mode Database Visualization on `/documents`.** Added metadata-only `GET /api/v1/collections/{name}/visualize` ([src/deltarag/storage/visualization.py](src/deltarag/storage/visualization.py), SQLite & PostgreSQL parity with balanced `active`/`staged`/`history` sampling) and [frontend/src/components/documents/DatabaseVisualization.tsx](frontend/src/components/documents/DatabaseVisualization.tsx) featuring a zero-occlusion **2D Bi-Temporal Partition & Lineage Matrix** (default precision view with version delta bars and TOC/chunk inspector) plus an interactive **3D/4D Space-Time Atlas** (drag-threshold orbit/zoom Canvas projection with `ResizeObserver` and passive-safe wheel zoom).
- **Static vs. Dynamic sample dataset categories & bundled out-of-the-box samples.** Added `category: "static" | "dynamic"` to sample datasets ([src/deltarag/engine/public_samples.py](src/deltarag/engine/public_samples.py), [src/deltarag/engine/public_sample_catalog.py](src/deltarag/engine/public_sample_catalog.py)), bundled 4 compact BEIR/HotpotQA static packs (`src/deltarag/engine/bundled_samples/`) and 2 offline multi-version dynamic datasets (`dynamic_sla_policy`, `dynamic_architecture_rfc`) directly inside the Python package and Docker image (eliminating the fresh-server "all 0 sample datasets" issue), and added separate `dataset=static` / `dataset=dynamic` batch import actions on `/overview` ([tests/test_sample_dataset_categories.py](tests/test_sample_dataset_categories.py)).
- **Built-in vs. External Skills in Chat Tools & Skills modal with RBAC isolation.** Split [frontend/src/components/chat/ToolsSkillsModal.tsx](frontend/src/components/chat/ToolsSkillsModal.tsx) into **Built-in Skills** and **External Skills** with scope badges (`platform` / `workspace` / `personal`) for skills configured in `/settings/skills`, backed by verified RBAC filtering across `GET /api/v1/chat/meta` and `POST /api/v1/chat/stream` ([tests/test_chat_skill_scopes.py](tests/test_chat_skill_scopes.py)).
- **Alibaba Cloud Bailian (DashScope) China Mainland vs. International regions.** Added region-aware endpoint routing and exact-host credential isolation between China Mainland (`dashscope.aliyuncs.com`, `DASHSCOPE_API_KEY`) and International (`dashscope-intl.aliyuncs.com`, `DASHSCOPE_INTL_API_KEY`) across [src/deltarag/dashscope_endpoints.py](src/deltarag/dashscope_endpoints.py), [src/deltarag/engine/resource_scopes.py](src/deltarag/engine/resource_scopes.py), [tests/test_dashscope_regions.py](tests/test_dashscope_regions.py), and `/settings/models`.
- **Dedicated HTTP error pages (`401`, `403`, `404`, `500`).** Added [frontend/src/pages/ErrorPage.tsx](frontend/src/pages/ErrorPage.tsx) with localized status explanations, requested path context, and contextual recovery actions across `/401`, `/403`, `/404`, `/500`, unmatched `*` routes, and restricted `/settings/*` tabs.
- **Versioned database schema migrations & bi-temporal history indexes.** Added [src/deltarag/storage/migrations.py](src/deltarag/storage/migrations.py) recording migration version and SHA-256 checksums in `schema_migrations` across SQLite and PostgreSQL (`001_initial_schema`, `002_history_bitemporal_indexes`), plus composite bi-temporal indexes on `chunks_history` (5-column B-tree in SQLite, GiST composite range index in PostgreSQL) and corrected the `sql/001_init.sql` HNSW partitioning comment ([tests/test_schema_migrations.py](tests/test_schema_migrations.py)).
- **Low-barrier, hardened deployment overhaul & Studio `/mcp` Streamable HTTP.**
  - Added zero-clone 1-command `docker run` Quickstart and interactive deployment wizard ([scripts/deploy_wizard.sh](scripts/deploy_wizard.sh), `--wizard`) across all localized READMEs.
  - Extended [scripts/deploy.sh](scripts/deploy.sh), [scripts/deploy.ps1](scripts/deploy.ps1), [scripts/deploy_ops.sh](scripts/deploy_ops.sh), and [scripts/deploy_ops.ps1](scripts/deploy_ops.ps1) with direct `--full --components postgres[,...]`, first-class `--ollama` ([docker-compose.ollama.yml](docker-compose.ollama.yml)), universal `--proxy caddy|nginx --domain` across Lite/Full/Demo ([docker-compose.proxy.yml](docker-compose.proxy.yml), [deploy/caddy/Caddyfile](deploy/caddy/Caddyfile), [deploy/nginx/nginx.conf](deploy/nginx/nginx.conf)), preflight checks (Docker, Compose v2, port conflict, disk space, fast `--vllm` GPU check), `--backup` / `--restore` / safe `--uninstall` (data preserved unless `--purge-data`), automatic pre-upgrade backup + rollback on failure, and Windows `deploy.ps1` parity ([tests/test_deploy_script.py](tests/test_deploy_script.py)).
  - Mounted Streamable HTTP `/mcp` directly on Studio API with Workspace API Key authorization ([src/deltarag/interfaces/mcp_http_transport.py](src/deltarag/interfaces/mcp_http_transport.py)).

### Changed

- **Conflict-free default Docker host ports (`+10000` scheme).** Shifted all default published Docker host ports away from common service ports while keeping container-internal networking standard: Studio `18080`, ParadeDB `15432`, Qdrant `16333`/`16334`, Redis `16379`, RustFS `19000`/`19001`, vLLM `18001`/`18002`/`18003`, and Ollama `21434` (all remain overridable via environment variables or `--port`).
- **Safer public deployment & auto-update defaults.** Pinned internal backing services (`paradedb`, `rustfs`, `qdrant`, `redis`) in [docker-compose.yml](docker-compose.yml) to `${DELTARAG_INTERNAL_BIND_HOST:-127.0.0.1}` so public `--bind 0.0.0.0` never exposes database/cache ports; auto-generated strong random credentials in `$DATA_DIR/.env.deploy` (plus Redis `--requirepass`) for non-loopback/domain binds; raised default auto-update interval from `5` to `60` minutes with a 3-strike failed-tag circuit breaker.
- **Streamlined `/login` OAuth sign-in flow.** Removed the redundant third-party signup terms hint and agreement checkbox from the Login tab in [frontend/src/pages/LandingPage.tsx](frontend/src/pages/LandingPage.tsx) while keeping explicit consent on the Register tab.

### Fixed

- **Passkey registration & login `Internal Server Error` (`500`).** Fixed `hashlib.compare_digest` → `hmac.compare_digest` in [src/deltarag/interfaces/routers/identity.py](src/deltarag/interfaces/routers/identity.py), updated `parse_authenticator_data` in [src/deltarag/webauthn.py](src/deltarag/webauthn.py) to properly handle modern authenticators with `flags & 0x80` CBOR extension data and validate COSE public keys, and mapped malformed base64/CBOR payloads to HTTP `400` ([tests/test_passkeys.py](tests/test_passkeys.py)).
- **Unsaved SMTP draft test-email error on `/settings/others`.** Updated `POST /api/v1/identity/smtp/test`, [frontend/src/api/client.ts](frontend/src/api/client.ts), and [frontend/src/components/settings/OthersTab.tsx](frontend/src/components/settings/OthersTab.tsx) to accept and test the in-memory form draft (while preserving any already-saved password when omitted) without requiring saving first.
- **Proxy-aware HTTPS/SSL detection & SMTP verification gate (`/settings/others`, `/settings/mcp`).** Added [src/deltarag/interfaces/request_origin.py](src/deltarag/interfaces/request_origin.py) recognizing `public_base_url`, trusted-proxy `X-Forwarded-Proto` / `X-Forwarded-Host` / `Forwarded` / `X-Forwarded-Ssl` / `CF-Visitor`, and same-host HTTPS `Origin`/`Referer` headers (wiring into `identity.py`, `mcp_config.py`, and Studio `HTTPS / SSL` badges). Gated `require_verification` and `allow_password_reset` on `smtp_enabled` in both [src/deltarag/identity.py](src/deltarag/identity.py) and [frontend/src/components/settings/OthersTab.tsx](frontend/src/components/settings/OthersTab.tsx).
- **MCP authorization & host-path leak hardening (`/settings/mcp`).** Required authentication on `GET /api/v1/system/mcp-config`, redacted host filesystem paths (`<path-to-DeltaRAG>`, `~/.cursor/...`) and disabled `can_local_install` / `shared_db_credentials` for non-Platform-Admin callers, and enforced strict platform/workspace/personal RBAC checks across [src/deltarag/interfaces/routers/mcp_config.py](src/deltarag/interfaces/routers/mcp_config.py), [src/deltarag/interfaces/routers/external_mcp.py](src/deltarag/interfaces/routers/external_mcp.py), and [src/deltarag/interfaces/routers/scoped_settings.py](src/deltarag/interfaces/routers/scoped_settings.py) ([tests/test_mcp_security_and_ssl.py](tests/test_mcp_security_and_ssl.py)).
- **Multi-writer RBAC concurrency & password login brute-force protection.** Upgraded RBAC state persistence ([src/deltarag/auth.py](src/deltarag/auth.py), [src/deltarag/storage/rbac_state.py](src/deltarag/storage/rbac_state.py)) to optimistic CAS (`compare_and_put_setting` with up to 8 conflict retries), and added sliding-window login brute-force lockout (`429` + `Retry-After`) via [src/deltarag/interfaces/login_limiter.py](src/deltarag/interfaces/login_limiter.py) ([tests/test_login_rate_limit.py](tests/test_login_rate_limit.py)).
- **Custom per-knowledge-base embedding dimensions ignored or reverting to `1024`.** Kept the global default and PostgreSQL `pgvector` cap at `1024d` (preserving HNSW index compatibility and benchmark comparability), and fixed [src/deltarag/engine/service.py](src/deltarag/engine/service.py), [src/deltarag/providers/](src/deltarag/providers/), and [frontend/src/components/kb/KnowledgeBaseModelFields.tsx](frontend/src/components/kb/KnowledgeBaseModelFields.tsx) so custom MRL/per-KB dimensions (both with global models and bound profiles) are validated, persisted across restarts/clears, honored by sync/async embedding and retrieval engines, and locked once vectors exist ([tests/test_collection_embedding_dimensions.py](tests/test_collection_embedding_dimensions.py)).

## [0.2.7] - 2026-12-07

### Added

- **Unified routed retrieval (Stage 3 closeout).** Added zero-LLM deterministic routing across single-document Merkle TOC drill-down and corpus-wide hybrid recall via [src/deltarag/engine/routed_retrieval.py](src/deltarag/engine/routed_retrieval.py), REST `POST /api/v1/collections/{name}/retrieve`, Scoped Tools `POST /api/v1/tools/routed-search`, and MCP `routed_search` ([tests/test_routed_retrieval.py](tests/test_routed_retrieval.py)). Supports `auto`, `corpus_hybrid`, `tree_drilldown`, and `blended` modes with transparent routing signals, cross-collection IDOR validation, full bi-temporal `(valid_time, tx_time)` snapshot parity, and retrieval health reporting. Based on Exp 5 findings, `auto` routes single-document queries without an explicit `section_path` to `blended` rather than pure tree-only fallback.
- **Durable async file parsing & stage latency telemetry (`ingest_jobs`).** Decoupled heavy PDF/file parsing from HTTP upload requests via [src/deltarag/engine/ingest_jobs.py](src/deltarag/engine/ingest_jobs.py), [src/deltarag/storage/ingest_jobs.py](src/deltarag/storage/ingest_jobs.py), and [sql/001_init.sql](sql/001_init.sql) ([tests/test_async_ingest_jobs.py](tests/test_async_ingest_jobs.py)):
  - Added `POST /api/v1/collections/{name}/documents/upsert-file-async` (`202 Accepted`), `GET /api/v1/collections/{name}/ingest-jobs`, and `GET /api/v1/collections/{name}/ingest-jobs/{job_id}`, with Studio upload UI tracking queued/running/committed job status.
  - Persists crash-recoverable job leases (`QUEUED → PARSING → COMMITTED → READY / FAILED`) and reports per-job and collection-level P50/P95 metrics for `parse_ms`, `commit_visible_ms`, `vector_ready_ms`, `not_ready_duration_ms`, `reparsed_pages`, `skipped_pages`, and `embedded_items`. On 5 rounds of 50-page PDF updates (`benchmarks/run_async_ingest.py`), `v2` skipped `48/50` pages with `2.45 ms` P50 `202` enqueue return.
- **Optional PostgreSQL Row-Level Security (RLS) across 19 tenant tables.** Added [src/deltarag/storage/tenant_context.py](src/deltarag/storage/tenant_context.py), [src/deltarag/storage/postgres_rls.py](src/deltarag/storage/postgres_rls.py), [src/deltarag/interfaces/request_tenant.py](src/deltarag/interfaces/request_tenant.py), [sql/002_rls.sql](sql/002_rls.sql), and [docs/POSTGRES_RLS_DESIGN.md](docs/POSTGRES_RLS_DESIGN.md) ([tests/test_postgres_rls.py](tests/test_postgres_rls.py)):
  - Supports opt-in `DELTARAG_POSTGRES_RLS_ENABLED=true` and non-superuser `DELTARAG_POSTGRES_RLS_ROLE` with fail-closed `ENABLE + FORCE ROW LEVEL SECURITY` (`USING` & `WITH CHECK`), pool-safe `set_config` / `RESET` cleanup on connection return, REST/MCP/worker context binding, superuser role health warnings (`rls_enforced` / `rls_warning`), and enterprise CI live-PG tests.
- **Jina AI cloud multimodal Embedding & Reranker provider (`provider="jina"`).** Added [src/deltarag/providers/jina.py](src/deltarag/providers/jina.py) connecting directly to `https://api.jina.ai/v1` (`JINA_API_KEY`) with catalog metadata, key pool support, pricing (`$0.05/1M`), test-connection probes, and Studio `/settings/models` integration across 6 models: `jina-embeddings-v4` (multimodal text+image, 32K context, default 1024d Matryoshka, asymmetric `retrieval.query` / `retrieval.passage` tasks), `jina-embeddings-v3`, `jina-reranker-m0` (multimodal reranker), `jina-reranker-v3.5`, `jina-reranker-v3`, and `jina-reranker-v2-base-multilingual`.
- **Platform-persisted Research Lab toggles (`/settings/lab`, all off by default).** Added `LabConfig` persisted via `GET/PUT /api/v1/system/settings` (Platform Admin only, read-only in Demo Mode) and exposed 5 opt-in switches in [frontend/src/components/settings/LabTab.tsx](frontend/src/components/settings/LabTab.tsx): `routed_retrieval_default`, `historical_tree_boost_default`, `async_ingest_pipeline`, `tree_diff_change_routing` (zero-LLM Merkle `tree_diff` change router raising Exp 5 offline `cross_version_diff` macro F1 from `0%` to `19.05%`), and `rrf_visual_slot_reservation_no_rerank`.
- **Dynamic Document Benchmark specification & Real-World Scenario research.** Added [docs/LIVINGDOCBENCH_SPEC.md](docs/LIVINGDOCBENCH_SPEC.md), [benchmarks/fixtures/livingdocbench-v1-catalog.json](benchmarks/fixtures/livingdocbench-v1-catalog.json), [benchmarks/livingdocbench_registry.py](benchmarks/livingdocbench_registry.py), [benchmarks/run_livingdocbench.py](benchmarks/run_livingdocbench.py) (6-dimension dynamic scorecard), and evidence-backed industry scenario analysis in [docs/REAL_WORLD_SCENARIOS_2026-12-07.md](docs/REAL_WORLD_SCENARIOS_2026-12-07.md).

### Changed

- **Platform Admin vs. Workspace Admin copy consistency.** Clarified first-time setup, pending-approval, invite-only, legal terms, and global admin role labels across `/login`, `/settings/teams` ([frontend/src/components/settings/RbacTab.tsx](frontend/src/components/settings/RbacTab.tsx)), [frontend/src/pages/LegalPage.tsx](frontend/src/pages/LegalPage.tsx), [frontend/src/i18n/messages.ts](frontend/src/i18n/messages.ts), and [src/deltarag/auth.py](src/deltarag/auth.py) to distinguish **Platform Admin** from per-workspace **Workspace Admin** overrides.
- **Factual, zero-hype README synchronization across all 7 languages.** Updated `README.md`, `README.zh-CN.md`, `README.zh-TW.md`, `README.ja.md`, `README.fr.md`, `README.de.md`, and `README.es.md` with Exp 3 / Exp 5 / Exp 6 positive and negative results, honest parser status (Docling/PyMuPDF; MinerU benchmarked separately and not yet wired natively in production; Docker image defaults to PyMuPDF), accurate SQLite in-process BM25 description (removing inaccurate FTS5 wording), PostgreSQL `1024d` vector cap, 8 MCP tools, Jina AI, and Docker-to-host vLLM notes.
- **Scoped settings & default fusion alignment.** Restricted workspace/personal scoped model forms to approved HTTPS cloud hosts, synced frontend `api.search()` and `search_multimodal` default `fusion_mode` to `potas`, aligned the vLLM chat preset model to `Qwen/Qwen2.5-7B-Instruct`, and added `routed_search` to `GET /api/v1/system/mcp-config`.

### Fixed

- **Docker container connectivity to host-local vLLM & Ollama.** Added `extra_hosts: ["host.docker.internal:host-gateway"]` to `docker-compose.yml`, `docker-compose.lite.yml`, and `docker-compose.transition.yml`, and introduced [src/deltarag/providers/local_net.py](src/deltarag/providers/local_net.py) to bypass proxy env vars (`trust_env=False`) on local/private endpoints and transparently fall back from container loopback to `host.docker.internal` when `allow_local_provider_urls=true` (while pinning public IPs and blocking local fallback when disabled).
- **Critical security audit findings (P0/P1).**
  - Blocked viewer and public Demo Mode write bypasses targeting non-existent collection names in `assert_collection_access`, enforced `reject_in_demo_mode` on all document mutation/seed endpoints, and added a 100 MiB upload size cap (`413`).
  - Protected `GET /api/v1/system/infrastructure` and `GET /api/v1/system/health?probe=true` with Platform Admin authentication while redacting Redis/PostgreSQL credentials and hiding provider endpoints from bare `/health`.
  - Fixed `/blobs/{blob_path}` to enforce per-collection `collection_acl` on `doc_chunk` and committed `editor_image` assets (keeping uncommitted editor uploads uploader-only and preserving shared CAS blobs referenced across workspaces), and served `.svg` files with `Content-Security-Policy: default-src 'none'; sandbox` and `X-Content-Type-Options: nosniff`.
  - Added 5-attempt lockout and active-account checks to 6-digit password-reset codes (`consume_password_code`), and hardened `DemoRateLimiter` to trust `X-Forwarded-For` only when `DELTARAG_TRUSTED_PROXY_IPS` is explicitly configured.
- **Silent Qdrant `<1024d` zero-recall & ParadeDB BM25 crashes.** Fixed [src/deltarag/storage/qdrant_projection.py](src/deltarag/storage/qdrant_projection.py) matching `collections.embedding_dim` when slicing zero-padded `VECTOR(1024)` rows (plus uniform `<= 1024d` PG validation across all providers); escaped Tantivy query operators in PostgreSQL BM25 with graceful fallback to prevent HTTP 500s on natural punctuation; omitted embedding blobs from SQLite BM25 and PG `point_in_time` lexical scans; moved blocking CAS writes in `chat_stream.py`/`auth.py` to `asyncio.to_thread`; added `trust_env=False` to RustFS/Qdrant pings; and fixed `scripts/deploy.sh --full` / `deploy.ps1 -Full` to activate `--profile enterprise` and preserve configured storage backends on upgrade.

### Evaluation

- **Exp 5 formal evaluation: DeltaRAG Merkle TOC + Routed Search vs. PageIndex & Flat Hybrid RAG.** Evaluated 5 real multi-version public PDF pairs (441 pages, 72 verified queries × 6 arms + `N = 1 → 50` multi-doc scaling, 462 records) using `dashscope/qwen3-vl-*` + `deepseek-v4.1-flash-1017` with 10,000-draw paired Bootstrap 95% CIs and two vector PDF figures ([docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md](docs/EXP5_TREE_VS_PAGEINDEX_2026-12-07.md), `benchmarks/evidence/exp5-tree-vs-pageindex-2026-12-07/`):
  - `deltarag_toc_hybrid` significantly improved MRR@5 over `flat_hybrid` (`+3.67pp [+0.26, +7.54]`, historical PIT Section Hit@1 `33.3% → 58.3%`), with `0` LLM tokens, `0.0%` ghost recall (vs `20.0%` ghost recall and `8.3%` wrong-revision hits on unversioned mixed PageIndex), and `26.1×` lower query cost at 5 docs (`¥0.66` vs `¥17.15/1k`) scaling to `93.9×` lower at 50 docs (`¥0.56` vs `¥52.34/1k`, where PageIndex consumed `25,882` LLM tokens/query).
  - Honestly documented version-aware PageIndex's small-corpus structural accuracy advantage (`93.85%` Section Hit@5 / `78.46%` Page Recall@5 vs DeltaRAG blended `58.46%` / `61.54%`) and applied the findings back into `auto → blended` routing and the opt-in `tree_diff_change_routing` lab toggle.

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

[Unreleased]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.8...HEAD
[0.3.8]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.7...v0.3.8
[0.3.7]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.6...v0.3.7
[0.3.6]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.5...v0.3.6
[0.3.5]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.4...v0.3.5
[0.3.4]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.3...v0.3.4
[0.3.3]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.3.0...v0.3.1
[0.2.5]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.4...v0.2.5
[0.2.4]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.3...v0.2.4
[0.2.3]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.2...v0.2.3
[0.2.2]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/DeltaRAG-Studio/DeltaRAG/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.2.0
[0.1.0]: https://github.com/DeltaRAG-Studio/DeltaRAG/releases/tag/v0.1.0
